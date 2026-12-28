'use strict';
/*
 * * The coding review desk of a team task (custom_frontend/coding_review.js and its dictionary
 * custom_frontend/coding_review_locale.js): the entry button on the toolbar of the coding page and
 * who sees it, the dialog that opens and closes, what it says while there is nothing to review in
 * it, the name of a coder whose account cannot be found, the server's switch and an older server;
 * then the desk itself: the list of the records with its filters and its pages, the table of the
 * cells and the cards of a narrow window, the fetch of the coders' latest coding (what goes to the
 * server, what is said while it runs and when it is done or failed), and the review of one cell
 * (what goes to the server, the reason that is required, the two ways of saving, a value a coder
 * changed meanwhile, and keeping the result of the last review); then what works on many cells at
 * once: taking every cell the coders filled alike, the keys of the desk and where the focus goes,
 * and the dialog that freezes a version.
 *
 * The real script runs on a small fake page with the real dictionary; the server is answered from
 * fixed data and every request (its way, its body and its request number) is written down. What
 * the desk looks like on a real page with real data (where the button sits, the English interface,
 * the width of a phone, the right-to-left Arabic interface) is the business of
 * test_218_coding_freeze_browser.cjs.
 *
 * Run the same file against the code before the change with RF_CORE_REPO=<that tree>: the script
 * and its dictionary are missing there, so every test is red.
 */
const suite = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const root = process.env.RF_CORE_REPO || path.join(__dirname, '../..');
const read = name => fs.readFileSync(path.join(root, 'custom_frontend', name), 'utf8').replace(/\r\n/g, '\n');
/* Every test ends in time or is red: one that never settles is marked failed, it does not hold the suite. */
const test = (name, run) => suite(name, {timeout: 5000}, run);
const settle = () => new Promise(resolve => setImmediate(resolve));
const flush = async () => { for (let step = 0; step < 8; step += 1) await settle(); };
/* What the page script builds belongs to another realm: compare it as plain data. */
const plain = value => JSON.parse(JSON.stringify(value));

/* ---------- fixed data ---------- */
const ADJUDICATOR = {team: true, can_open: true, can_write: true, can_freeze: true,
  can_reference_in_analysis: true, is_owner: true, role: 'reconciler'};
const OWNER = {team: true, can_open: true, can_write: false, can_freeze: false,
  can_reference_in_analysis: false, is_owner: true, role: 'coder'};
const CODER = {team: true, can_open: false, can_write: false, can_freeze: false,
  can_reference_in_analysis: false, is_owner: false, role: 'coder'};
const PERSONAL = {team: false, can_open: true, can_write: true, can_freeze: true,
  can_reference_in_analysis: true, is_owner: true, role: null};
const CELLS = (total, coders) => ({coders, total, offset: 0, limit: 50, paused: false, policy_version: 1, items: []});
const NAMED = [{rater_id: '12', name: '张三'}, {rater_id: '15', name: '李四'}];
const SOURCES = [{id: 'src-a', name: 'Imported in March', active: true, reserved: false},
  {id: 'src-b', name: 'Old import', active: false, reserved: false}];
const OWNER_NOTICE = '任务负责人可查看核对进度和冻结记录。保存核对结果或冻结版本需要「裁决员」角色。';
const NO_CODERS = '暂无可核对的编码值。请确认团队中有成员担任「编码员」，且已在编码页保存编码。';
const NO_RECORDS = '暂无进入编码阶段的文献。';
const NOT_FETCHED = '尚未获取编码。请点击「获取最新编码」。';
const NO_ACCESS = '仅裁决员和任务负责人可打开编码核对台。';
const PICK_REQUIRED = '请选择一位编码员的编码值，或手动修改。';
const SAVED = '已保存核对结果。';
const STALE_INPUTS = '编码员在核对期间更新了编码值。当前单元格已刷新，请核对新值后再保存。';
const fetched = (updated, unchanged, skipped) => `编码获取完成。已更新 ${updated} 格，${unchanged} 格无变化，已跳过 ${skipped} 格。`;

/* A cell and a record of the coding queue, as GET …/coding/review/cells answers them: the
   latest record of every coder (with the moment it was saved, in UTC), and the result of the
   last review when there is one. */
const SEEN = (raterId, recordId, value, at = '2026-12-14T01:02:00Z') =>
  ({rater_id: String(raterId), record_id: recordId, version: 1, value, created_at: at});
const FIELD = (key, extra = {}) => ({field_key: key, name: key.toUpperCase(), dtype: 'text', options: [],
  multi_select: false, unit: null, status: 'not_started', raters: [], consensus: null, ...extra});
const RESULT = (value, rationale, recordIds) => ({id: 9, version: 1, value, rationale, reconciler_id: 3,
  reconciler_name: 'Boss', rater_record_ids: recordIds, created_at: '2026-12-14T01:03:00Z'});
const ITEM = (key, fields, extra = {}) => ({item_key: key, title: 'Report ' + key, year: 2026,
  status: 'not_started', unfilled_by_coder: {}, fields, ...extra});
const PAGE_OF = (items, total = items.length, offset = 0, coders = NAMED) =>
  ({coders, total, offset, limit: 50, paused: false, policy_version: 1, items});
/* One record with a cell the coders disagree on, a cell of one coder, a reviewed cell and an
   empty one; then a second record. */
const DEBATED = ITEM('K1', [
  FIELD('design', {name: 'Study design', dtype: 'choice', options: ['RCT', 'Cohort', 'Case report'], status: 'disagreement',
    raters: [SEEN(12, 501, 'RCT'), SEEN(15, 502, 'Cohort')]}),
  FIELD('size', {name: 'Sample size', dtype: 'numeric', unit: '人', status: 'pending_review', raters: [SEEN(12, 503, 120)]}),
  FIELD('notes', {name: 'Notes', status: 'consensus', raters: [SEEN(12, 504, 'ok'), SEEN(15, 505, 'ok')],
    consensus: RESULT('ok', 'Both wrote the same.', [504, 505])}),
  FIELD('later', {name: 'Later', status: 'not_started'}),
], {status: 'disagreement'});
const DESK = PAGE_OF([DEBATED, ITEM('K2', [FIELD('design', {status: 'not_started'})])]);
/* A queue of records for the pages of the list; the answer follows the offset and the limit asked for. */
const shelf = total => (request, path) => {
  const query = new URL('http://desk' + path).searchParams;
  const offset = Number(query.get('offset'));
  const limit = Number(query.get('limit'));
  const items = Array.from({length: Math.max(0, Math.min(limit, total - offset))},
    (_, index) => ITEM('K' + (offset + index + 1), [FIELD('f1')]));
  return {...PAGE_OF(items, total, offset), limit};
};

/* ---------- the fake page ---------- */
/* Where a node sits among the others (its parent and its next brother) is not among the properties
   a printer lists: a failed assertion prints its two sides with every getter run and as deep as the
   value goes, and through a parent the printer would reach every node again for every way to it.
   With the children as the only way on, it prints each node once. */
function node(tag) {
  const item = {
    tag, children: [], attrs: {}, listeners: {}, style: {}, open: false, returnValue: '',
    id: '', hidden: false, disabled: false, _text: '',
    get textContent() { return this._text + this.children.map(child => child.textContent).join(''); },
    set textContent(value) { this._text = String(value); this.children = []; },
    get className() { return [...this.classList.names].join(' '); },
    set className(value) { this.classList.names = new Set(String(value).split(/\s+/).filter(Boolean)); },
    classList: {names: new Set(),
      toggle(name, on) {
        if (on === undefined) on = !this.names.has(name);
        if (on) this.names.add(name); else this.names.delete(name);
        return on;
      },
      contains(name) { return this.names.has(name); }},
    append(...added) {
      for (let child of added.flat(Infinity)) {
        if (child === null || child === undefined) continue;
        /* A text among the children is a text node on a real page. */
        if (typeof child !== 'object') {
          const text = node('#text');
          text._text = String(child);
          child = text;
        }
        child.parentElement = this;
        this.children.push(child);
      }
    },
    after(added) {
      const at = this.parentElement;
      if (!at) return;
      added.parentElement = at;
      at.children.splice(at.children.indexOf(this) + 1, 0, added);
    },
    replaceChildren(...added) { this.children = []; this._text = ''; this.append(...added); },
    remove() {
      const at = this.parentElement;
      if (at) at.children.splice(at.children.indexOf(this), 1);
      this.parentElement = null;
    },
    setAttribute(name, value) {
      this.attrs[name] = String(value);
      if (name === 'class') this.className = String(value);
      else if (name === 'id') this.id = String(value);
      else if (name === 'hidden' || name === 'disabled') this[name] = true;
    },
    getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; },
    /* The nearest element above (or this one) a plain selector names: a tag or a class. The tag is
       read the way a real element keeps it too (``localName``, as ``live`` makes a node). */
    closest(selector) {
      for (let at = this; at; at = at.parentElement) {
        const name = selector.replace(/^\./, '');
        if (selector.startsWith('.') ? at.classList.contains(name) : (at.tag ?? at.localName) === name) return at;
      }
      return null;
    },
    addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); },
    /* What a control tells goes up to what holds it, as on a real page; the target stays the one
       the event started from. */
    dispatchEvent(event) {
      if (event.target === undefined) event.target = this;
      for (const handler of this.listeners[event.type] || []) handler(event);
      if (event.bubbles !== false && this.parentElement) this.parentElement.dispatchEvent(event);
      /* What reaches the body of the page reaches the listeners of the document. */
      else if (event.bubbles !== false && this.tag === 'body') document.dispatchEvent(event);
    },
    showModal() { this.open = true; },
    /* A dialog closes with the way that was chosen, and says it when it is closed. */
    close(result = '') {
      if (!this.open) return;
      this.open = false;
      this.returnValue = String(result);
      /* On a real page the word that a dialog closed arrives a step after it closed; ``lateClose``
         makes the fake page do the same. */
      if (this.lateClose) setImmediate(() => this.dispatchEvent({type: 'close'}));
      else this.dispatchEvent({type: 'close'});
    },
    focus() { document.activeElement = this; },
  };
  Object.defineProperties(item, {
    parentElement: {value: null, writable: true},
    firstElementChild: {get() { return this.children[0] || null; }},
    nextElementSibling: {
      get() { const at = this.parentElement; return at ? at.children[at.children.indexOf(this) + 1] || null : null; },
    },
  });
  return item;
}
/* The page's own el(): a class, a text, a listener named "on…", or an attribute. */
function el(tag, attrs, ...children) {
  const item = node(tag);
  for (const [name, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined) continue;
    if (name === 'class') item.className = value;
    else if (name === 'text') item.textContent = value;
    else if (name.startsWith('on') && typeof value === 'function') item.addEventListener(name.slice(2), value);
    else item.setAttribute(name, value);
  }
  item.append(...children);
  return item;
}
const find = (at, keep) => {
  for (const child of at.children) {
    if (keep(child)) return child;
    const below = find(child, keep);
    if (below) return below;
  }
  return null;
};
const all = (at, keep) => at.children.flatMap(child => [...(keep(child) ? [child] : []), ...all(child, keep)]);
let document = null;

/* Which review route a path asks for. The preview of a saved synthesis (the analysis page) has a
   route of its own: the desk keeps what it says about the frozen version the run cites. */
const routeOf = path => path.endsWith('/access') ? 'access' : path.includes('/reproduction') ? 'reproduction'
  : path.includes('/coding/review/cells?') ? 'cells'
  : path.endsWith('/coding/review/keys') ? 'keys'
    : path.endsWith('/coding/review/snapshot') ? 'snapshot' : path.endsWith('/coding/consensus/batch') ? 'batch'
    : path.endsWith('/coding/consensus') ? 'consensus' : path.endsWith('/coding/review/latest-consensus') ? 'latest'
      : path.includes('/coding/freezes/compare?') ? 'compare' : /\/coding\/freezes\/[^/?]+$/.test(path) ? 'version'
        : path.includes('/coding/freezes?') ? 'freezes' : path.endsWith('/coding/freezes') ? 'freeze' : 'other';

/* The coding page with its toolbar ("next" button, then the personal worklist button, as
 * coding_worklist.js puts it), the real dictionary and the real script. The server answers the
 * verdict with ``verdict``, the pages of the desk with ``cells``, the keys of the queue with ``keys``,
 * the fetch with ``snapshot``, the
 * saving with ``consensus``, the taking of many cells with ``batch``, the count of the freeze
 * dialog with ``latest``, the writing of a version with ``freeze``, the list of the versions
 * with ``freezes``, one version with ``version`` and the differences of two with ``compare``: each a
 * value, or a function of the request that answers it (or throws).
 * ``failures`` and ``hold`` are by route (``verdict`` for the access one): an error that is
 * thrown, or a function of the request that returns one (or nothing) and may count its calls; a
 * promise the request waits for. ``lang`` is 0 for the Chinese interface and 1 for the English
 * one, ``width`` the width of the window, ``sources`` the sources of the workflow (none: the page
 * has no workflow controls). ``reproduction`` is what the preview of a saved synthesis answers (the
 * analysis page). ``synthesis`` is the page's way of running or saving a synthesis: ``true`` for one
 * that only notes what it was asked (``saves`` holds ``[saveRun, codingFreezeId]`` for each call),
 * or a function of these two. ``worklist`` loads the real coding_worklist.js too, before the desk
 * (the order of the page), and is what the worklist's own route answers (``other`` answers every
 * other route); ``rendered`` counts the drawings of the coding page the worklist asks for. */
async function openPage({verdict = ADJUDICATOR, cells = DESK, keys = null, lang = 0, width = 1280, sources = SOURCES,
  snapshot = () => ({coders: NAMED, updated: 0, unchanged: 0, skipped: [], skipped_members: [], cleared: []}),
  consensus = () => ({}), batch = () => ({written: 0, cells: []}), latest = () => ({total_cells: 0, cells: []}),
  freeze = () => ({}), freezes = () => ({freezes: [], total: 0}), version = () => null, compare = () => null,
  reproduction = null, synthesis = null, worklist = null, other = null, failures = {}, hold = {}} = {}) {
  const script = read('coding_review.js');
  const locale = read('coding_review_locale.js');
  const calls = [];
  const requests = [];
  const toasts = [];
  const saves = [];
  const rendered = [];
  const answers = {verdict, cells, snapshot, consensus, batch, latest, freeze, freezes, version, compare, reproduction};
  /* The coding worklist's own route answers what ``worklist`` is, unless ``other`` says otherwise. */
  answers.other = other !== null ? other : worklist;
  /* Without an answer of its own, the bare keys endpoint answers the queue the ``cells`` answer
     describes (the one in force when it is asked): as many keys as it says the queue holds. */
  answers.keys = keys || ((request, path) => {
    const answer = answers.cells;
    const page = typeof answer === 'function' ? answer(request, path.replace(/keys$/, 'cells?offset=0&limit=1')) : answer;
    return {items: Array.from({length: page.total || 0}, (_, at) => ({item_key: 'K' + (at + 1), title: 'Report K' + (at + 1)}))};
  });
  const numbers = [];
  const dictionary = new Map();
  const body = node('body');
  const head = node('head');
  const next = el('button', {id: 'cbNext'});
  body.append(next);
  /* Without the real worklist a bare button stands where its trigger sits. */
  if (!worklist) next.after(el('button', {id: 'rfCodingWorklist'}));
  const listeners = {};
  document = {
    activeElement: null, head, body, createElement: node,
    getElementById: id => find(body, child => child.id === id),
    addEventListener(type, handler) { (listeners[type] ||= []).push(handler); },
    dispatchEvent(event) { for (const handler of listeners[event.type] || []) handler(event); },
  };
  const RFLang = {
    register(rows) {
      for (const row of rows) {
        for (const alias of row.aliases || []) dictionary.set(alias, row);
        if (!row.aliasOnly) { dictionary.set(row[0], row); dictionary.set(row[1], row); }
      }
    },
    /* The first slot is Chinese, the second English. */
    t(key, ...args) {
      const row = dictionary.get(String(key));
      const template = row ? row[lang] : String(key);
      return args.length ? template.replace(/\{(\d+)\}/g, (_, index) => args[index] ?? '{' + index + '}') : template;
    },
    get: () => lang === 1 ? 'en' : 'zh-CN',
  };
  /* The sentences of the coding worklist that the desk shows too ("关闭" is the one the whole page
     uses for the close button); they are in the page's own dictionaries, not in the desk's. */
  RFLang.register([
    ['关闭', 'Close'],
    ['取消', 'Cancel'],
    Object.assign(['状态', 'Status'], {aliases: ['coding_worklist.filter'], aliasOnly: true}),
    Object.assign(['上一页', 'Previous page'], {aliases: ['coding_worklist.previous'], aliasOnly: true}),
    Object.assign(['下一页', 'Next page'], {aliases: ['coding_worklist.next'], aliasOnly: true}),
    Object.assign(['第 {0}–{1} 条，共 {2} 条', '{0}–{1} of {2}'], {aliases: ['coding_worklist.range'], aliasOnly: true}),
    /* What the worklist itself asks for while it is loaded and relabelled (its own dictionary). */
    Object.assign(['团队编码核对（需权限）', 'Team coding review (authorized)'], {aliases: ['coding_worklist.shared'], aliasOnly: true}),
    ['数据提取与编码', 'Data extraction and coding'],
    Object.assign(['偏倚风险评估', 'Risk of bias assessment'], {aliases: ['appraisal.title'], aliasOnly: true}),
  ]);
  const page = {
    console, document, el, RFLang, URLSearchParams, setTimeout, clearTimeout,
    crypto: {randomUUID: () => { const id = 'req-' + (numbers.length + 1); numbers.push(id); return id; }},
    T: (key, ...args) => RFLang.t(key, ...args),
    S: {task: {task_id: 'T1'}, page: 'home', user: {user_id: 'u1'}},
    taskApi: () => '/api/tasks/' + page.S.task?.task_id,
    toast: (message, kind) => toasts.push([message, kind]),
    api: async (path, opts = {}) => {
      calls.push(path);
      const route = routeOf(path);
      const request = {path, route, method: opts.method || 'GET', body: opts.body === undefined ? null : plain(opts.body),
        requestId: opts.requestId || null};
      requests.push(request);
      /* The access route is the verdict of the entry. */
      const name = route === 'access' ? 'verdict' : route;
      const waiting = typeof hold[name] === 'function' ? hold[name](request) : hold[name];
      if (waiting) await waiting;
      const failure = typeof failures[name] === 'function' ? failures[name](request) : failures[name];
      if (failure) throw failure;
      const answer = answers[name];
      return typeof answer === 'function' ? answer(request, path) : answer;
    },
  };
  if (sources) {
    page.WorkflowControls = {settings: () => ({sources}), sourceLabel: source => source.name};
  }
  page.window = page;
  page.innerWidth = width;
  page.addEventListener = (type, handler) => { (listeners[type] ||= []).push(handler); };
  page.dispatchEvent = event => { for (const handler of listeners[event.type] || []) handler(event); };
  /* The page's own anRunSynthesis(saveRun, codingFreezeId), as index.html has it: the panel of the
     analysis calls it by name, and what the desk wraps is this. */
  if (synthesis) {
    page.anRunSynthesis = async (saveRun, codingFreezeId) => {
      saves.push([saveRun === undefined ? undefined : plain(saveRun), plain(codingFreezeId)]);
      return typeof synthesis === 'function' ? synthesis(saveRun, codingFreezeId) : {run_id: 'run-1'};
    };
  }
  /* What the coding worklist needs of the page: its lookup by selector, the workflow controls it
     asks, the context of the evidence, the coding queue and the drawing of the coding page. */
  if (worklist) {
    page.$ = selector => (selector === '#cbNext' ? next : null);
    page.WorkflowControls = {scope: () => 'task', selectedSource: () => null, guard: async () => true, errorText: error => error.message};
    page.WorkflowEvidence = {context: () => 'personal'};
    page.S.cbQueue = [{zotero_key: 'K1', title: 'Report K1'}, {zotero_key: 'K2', title: 'Report K2'}];
    page.S.cbIdx = 0;
    page.S.dims = [];
    page.renderBench = async () => { rendered.push(page.S.cbIdx); };
    page.document.querySelectorAll = () => [];
  }
  const context = vm.createContext(page);
  if (worklist) vm.runInContext(read('coding_worklist.js'), context, {filename: 'coding_worklist.js'});
  vm.runInContext(locale, context, {filename: 'coding_review_locale.js'});
  vm.runInContext(script, context, {filename: 'coding_review.js'});
  /* The worklist's dialog comes first into the body; the desk's dialogs are the others (the desk
     borrows the class of the worklist's dialog for its looks). */
  const isWorklist = child => child.tag === 'dialog' && child.classList.contains('wf-source-dialog') && !child.classList.contains('rf-coding-review');
  const dialog = find(body, child => child.tag === 'dialog' && !isWorklist(child));
  const headRow = dialog.children[0];
  const bodyBox = dialog.children[3];
  const listPane = bodyBox.children[3].children[0];
  const detail = bodyBox.children[3].children[1];
  /* The question with two ways out, and the dialog that freezes a version. */
  const askDialog = find(body, child => child.tag === 'dialog' && child.classList.contains('rf-coding-review-ask'));
  const freezeDialog = find(body, child => child.tag === 'dialog' && child.classList.contains('rf-coding-review-freeze'));
  const recordsDialog = find(body, child => child.tag === 'dialog' && child.classList.contains('rf-coding-review-records'));
  const worklistDialog = find(body, isWorklist);
  /* What the user presses on the keyboard: ``alt`` with a letter, or Esc on a dialog. */
  const key = async (target, name, extra = {}) => {
    const event = {type: 'keydown', key: name, altKey: true, prevented: false,
      preventDefault() { this.prevented = true; }, ...extra};
    target.dispatchEvent(event);
    await flush();
    return event;
  };
  const escape = target => {
    const event = {type: 'cancel', prevented: false, preventDefault() { this.prevented = true; }};
    target.dispatchEvent(event);
    return event;
  };
  /* Clicks and waits for what the click started; ``press`` only clicks. */
  const press = target => {
    assert.ok(target, 'the page does not have this control');
    for (const handler of (target.listeners.click || []).slice()) handler({currentTarget: target});
  };
  /* What the user does to a field of a form: a value is chosen or typed. */
  const change = async (target, value) => {
    if (value !== undefined) target.value = value;
    target.checked = true;
    target.dispatchEvent({type: 'change'});
    await flush();
  };
  const type = async (target, value) => {
    target.value = value;
    target.dispatchEvent({type: 'input'});
    await flush();
  };
  return {
    S: page.S, calls, requests, toasts, answers, failures, hold, desk: page.RFCodingReview, dictionary, numbers, document, saves,
    /* The page's request helper and its way of running a synthesis, as they are now (the desk wraps them). */
    api: (...args) => page.api(...args), anRunSynthesis: (...args) => page.anRunSynthesis(...args),
    entry: document.getElementById('rfCodingReviewEntry'),
    dialog, title: headRow.children[0], close: headRow.children[1], notice: dialog.children[1],
    coders: dialog.children[2], body: bodyBox, status: dialog.children[4],
    style: head.children[0].textContent,
    /* The parts of the desk, in the order the dialog holds them. */
    fetchButton: bodyBox.children[0].children[0], fetchedAt: bodyBox.children[0].children[1],
    adoptButton: bodyBox.children[0].children[2],
    statusFilter: bodyBox.children[1].children[0].children[1], sourceFilter: bodyBox.children[1].children[1].children[1],
    sourceWrap: bodyBox.children[1].children[1], pickerPane: bodyBox.children[2],
    searchBox: bodyBox.children[1].children[2],
    picker: bodyBox.children[2].children[0], position: bodyBox.children[2].children[1].children[1],
    previousRecord: bodyBox.children[2].children[1].children[0], nextRecord: bodyBox.children[2].children[1].children[2],
    listPane, list: listPane.children[0], range: listPane.children[1].children[1],
    previousPage: listPane.children[1].children[0], nextPage: listPane.children[1].children[2],
    detail, detailHead: detail.children[0], grid: detail.children[1], review: detail.children[2],
    /* Under the desk: the keys and the way to the freeze dialog (the dialog itself: its name
       box, the count, the warning, the sentence of the warning that cannot be undone, its buttons). */
    keysHint: dialog.children[5].children[0], freezeButton: dialog.children[5].children[1],
    recordsButton: dialog.children[5].children[2],
    askDialog, askTitle: askDialog.children[0], askText: askDialog.children[1], askNo: askDialog.children[2].children[0], askYes: askDialog.children[2].children[1],
    freezeDialog, freezeName: freezeDialog.children[2], freezeCounts: freezeDialog.children[4], freezeWarning: freezeDialog.children[5],
    freezeSend: freezeDialog.children[7].children[1], freezeStatus: freezeDialog.children[8],
    /* The dialog of the frozen versions and its three views: the list, one version, two compared.
       On the code of the start there is no such dialog, and then these parts are not there. */
    ...(recordsDialog ? {
    recordsDialog, recordsTitle: recordsDialog.children[0].children[0], recordsClose: recordsDialog.children[0].children[1],
    recordsStatus: recordsDialog.children[1], recordsListView: recordsDialog.children[2], recordsTable: recordsDialog.children[2].children[0],
    versionView: recordsDialog.children[3], versionHead: recordsDialog.children[3].children[0],
    compareButton: recordsDialog.children[3].children[1].children[0],
    previousVersion: recordsDialog.children[3].children[1].children[1], nextVersion: recordsDialog.children[3].children[1].children[2],
    versionPickerRow: recordsDialog.children[3].children[2], versionPicker: recordsDialog.children[3].children[2].children[0],
    previousReport: recordsDialog.children[3].children[2].children[1].children[0],
    versionPosition: recordsDialog.children[3].children[2].children[1].children[1],
    nextReport: recordsDialog.children[3].children[2].children[1].children[2],
    versionReportTitle: recordsDialog.children[3].children[3], versionTable: recordsDialog.children[3].children[4].children[0],
    compareView: recordsDialog.children[4], compareBaseWrap: recordsDialog.children[4].children[0].children[0],
    compareBase: recordsDialog.children[4].children[0].children[0].children[1],
    compareHeadWrap: recordsDialog.children[4].children[0].children[1],
    compareHead: recordsDialog.children[4].children[0].children[1].children[1],
    compareSummary: recordsDialog.children[4].children[1], compareKind: recordsDialog.children[4].children[2].children[1],
    compareNotice: recordsDialog.children[4].children[3], compareTable: recordsDialog.children[4].children[4].children[0],
    comparePager: recordsDialog.children[4].children[5], comparePrevious: recordsDialog.children[4].children[5].children[0],
    compareRange: recordsDialog.children[4].children[5].children[1], compareNext: recordsDialog.children[4].children[5].children[2]} : {}),
    active: () => document.activeElement,
    key, escape,
    fire: async type => { document.dispatchEvent({type}); await flush(); },
    resize: async width => { page.innerWidth = width; page.dispatchEvent({type: 'resize'}); await flush(); },
    press, change, type,
    click: async target => { press(target); await flush(); },
    sent: route => requests.filter(request => request.route === route),
    /* The coding worklist, when it is loaded: its trigger, its dialog, and the parts its shared mode
       touches. ``openDesk`` is the button of the desk once the worklist seated it. */
    ...(worklistDialog ? {
      worklistTrigger: document.getElementById('rfCodingWorklist'), rendered,
      worklist: {
        dialog: worklistDialog, title: worklistDialog.children[0], kind: worklistDialog.children[1].children[1],
        filter: worklistDialog.children[2].children[1],
        status: find(worklistDialog, child => child.tag === 'div').children[0],
        rows: find(worklistDialog, child => child.tag === 'div').children[1],
        get openDesk() { return worklistDialog.children.find(child => child.id === 'rf-coding-review-open') || null; },
        get order() { return plain(worklistDialog.children.map(child => child.tag + (child.className ? '.' + child.className : ''))); },
      }} : {}),
  };
}
/* The user comes to the coding page of the task and opens the desk. */
const enter = page => page.fire('reviewflow:workspace-changed');
async function openDesk(options) {
  const page = await openPage(options);
  page.S.page = 'bench';
  await enter(page);
  await page.click(page.entry);
  assert.equal(page.dialog.open, true, 'the desk opens');
  return page;
}
const texts = at => plain(at.children.map(child => child.textContent));
const buttonNamed = (at, text) => {
  const found = all(at, child => child.tag === 'button' && child.textContent === text);
  assert.equal(found.length, 1, 'one button reads "' + text + '"');
  return found[0];
};
const hasButton = (at, text) => all(at, child => child.tag === 'button' && child.textContent === text).length === 1;
const headRow = table => table.children[0].children[0];
const tableRows = page => page.grid.children[0].children[1].children;
const pickCell = (page, row) => page.click(tableRows(page)[row].children[0].children[0]);
const rationaleBox = page => find(page.review, child => child.tag === 'textarea');
const radios = page => all(page.review, child => child.tag === 'input' && child.attrs.type === 'radio');
const momentOf = text => {
  const date = new Date(text);
  const two = number => String(number).padStart(2, '0');
  return `${two(date.getMonth() + 1)}-${two(date.getDate())} ${two(date.getHours())}:${two(date.getMinutes())}`;
};

/* ---------- the dictionary ---------- */
test('every sentence of the desk is in its dictionary with ten languages, asked for by its own alias', () => {
  /* The rows sit inside one template text, between the code before it and the code after it. */
  const text = read('coding_review_locale.js');
  const rows = text.slice(text.indexOf('rows=`') + 'rows=`'.length, text.lastIndexOf('`.split(')).split('\n')
    .map(line => line.split('|'));
  assert.ok(rows.length >= 100, 'the dictionary holds the sentences of the whole desk: ' + rows.length);
  const keys = new Set();
  for (const [key, ...slots] of rows) {
    assert.equal(slots.length, 10, key + ' has ten languages');
    for (const [index, slot] of slots.entries()) {
      assert.ok(slot.trim(), key + ' language ' + index + ' is not empty');
      assert.ok(!/待翻|TODO/.test(slot), key + ' shows no placeholder');
    }
    for (const alias of key.split(',')) {
      assert.ok(!keys.has(alias), 'the alias is given once: ' + alias);
      keys.add(alias);
    }
  }
  /* Every sentence the script asks for is in the dictionary (the states of a cell are asked for
     by their prefix: "status." and the state). */
  const asked = new Set([...read('coding_review.js').matchAll(/label\('([\w.]+)'/g)].map(match => match[1]).filter(key => !key.endsWith('.')));
  assert.ok(asked.size >= 30, 'the script asks for its sentences by alias: ' + asked.size);
  for (const key of asked) assert.ok(keys.has(key), 'the script asks for "' + key + '" and the dictionary has it');
  assert.match(read('coding_review.js'), /label\('status\.' \+ state\)/, 'the states are asked for by their prefix');
  for (const state of ['all', 'disagreement', 'stale', 'pending_review', 'revision_mismatch', 'not_started', 'consensus']) {
    assert.ok(keys.has('status.' + state), 'the dictionary has the word of the state ' + state);
  }
  /* Every language carries its own sentence (a row whose wording is the same everywhere is named
     here), with the same blanks to fill in every language. */
  const SAME_EVERYWHERE = new Set(['agreement_kappa']);
  const blanks = text => [...text.matchAll(/\{(\d+)\}/g)].map(match => match[1]).sort().join(',');
  for (const [key, ...slots] of rows) {
    assert.ok(SAME_EVERYWHERE.has(key) || slots.slice(2).some(slot => slot !== slots[1]), key + ' is not left in English in the other languages');
    for (const [index, slot] of slots.entries()) assert.equal(blanks(slot), blanks(slots[0]), key + ' language ' + index + ' has the same blanks as the Chinese sentence');
  }
  assert.equal(rows.find(([key]) => key === 'entry_readonly')[3], 'Bureau de vérification du codage (lecture seule)');
  assert.equal(rows.find(([key]) => key === 'save_next')[6], '保存して次のセルへ', 'the slots are Chinese, English, French, Russian, Spanish, Japanese, Portuguese, German, Serbian, Korean');
  /* Arabic sits in its own file, under the very aliases the desk asks for. */
  const arabic = read('arabic_locale.js');
  for (const alias of keys) assert.match(arabic, new RegExp("^\\s*'coding_review\\." + alias + "': '[^']+'", 'm'), 'the Arabic of ' + alias + ' is registered under the alias');
  assert.match(arabic, /'coding_review\.entry': 'مكتب مراجعة الترميز'/);
  assert.match(arabic, /'coding_review\.save_next': 'حفظ والانتقال إلى الخانة التالية'/);
});

test('the page reads the switch once when it enters the app and loads the dictionary before the script', () => {
  const html = read('index.html');
  const enterApp = html.slice(html.indexOf('async function enterApp() {'), html.indexOf("\n  $('#rf-restart-button')"));
  assert.match(enterApp, /globalThis\.RFCodingReview\?\.setSwitch\(runtime\.coding_review_page !== false\);/,
    'an answer without the item, like an older server gives, shows the desk');
  /* The line of the catch: when the runtime cannot be read the desk is still shown (nothing is set). */
  const catchLine = enterApp.slice(enterApp.indexOf('} catch (_) {'));
  assert.doesNotMatch(catchLine, /RFCodingReview/, 'nothing is switched off when the runtime cannot be read');
  const tags = [...html.matchAll(/<script type="application\/x-reviewflow-workspace" data-rf-app src="\.\/(coding_review(?:_locale)?\.js)\?v=([^"]+)"><\/script>/g)]
    .map(match => [match[1], match[2]]);
  assert.deepEqual(tags.map(([name]) => name), ['coding_review_locale.js', 'coding_review.js'],
    'the dictionary is loaded before the script, each with a version token');
  for (const [, token] of tags) assert.match(token, /^\d{8}-[a-z0-9-]+$/, 'the form of a version token');
  const worklist = html.indexOf('src="./coding_worklist.js?v=');
  assert.ok(html.indexOf('src="./coding_review_locale.js?v=') > worklist, 'loaded after the worklist script');
});

/* ---------- who sees the button ---------- */
test('the adjudicator of a team task sees the button on the coding page, right after the personal worklist button', async () => {
  const page = await openPage();
  assert.equal(page.entry.hidden, true, 'nothing is shown before the server said who this is');
  assert.deepEqual(page.calls, [], 'nothing is asked while the coding page is not the one on screen');
  page.S.page = 'bench';
  await enter(page);
  assert.deepEqual(page.calls, ['/api/tasks/T1/coding/review/access']);
  assert.equal(page.entry.hidden, false);
  assert.equal(page.entry.textContent, '编码核对台');
  const toolbar = page.entry.parentElement.children.slice(0, 3);
  assert.deepEqual(plain(toolbar.map(item => item.id)), ['cbNext', 'rfCodingWorklist', 'rfCodingReviewEntry']);
  assert.equal(page.entry.className, 'btn b-out sm', 'the button looks like the one next to it');
  /* Loading another record of the same task does not ask again. */
  await page.fire('reviewflow:coding-form-loaded');
  assert.equal(page.calls.length, 1);
  assert.equal(page.entry.hidden, false);
});

test('a coder does not see the button, nor does a task that is not a team task, nor an account the server refuses', async () => {
  for (const [verdict, why] of [[CODER, 'a coder'], [PERSONAL, 'a personal task']]) {
    const page = await openPage({verdict});
    page.S.page = 'bench';
    await enter(page);
    assert.equal(page.entry.hidden, true, why);
    assert.equal(await page.desk.open(), false, why + ': the desk does not open');
    /* The verdict is asked for once for the button and once more for the opening; the page of the
       desk is not asked for. */
    assert.deepEqual(page.calls.map(call => call.split('/').pop()),
      ['access', 'access'], why + ': nothing else is asked for');
    assert.deepEqual(page.toasts, [[NO_ACCESS, 'warn']], why);
  }
  const refused = await openPage();
  refused.failures.verdict = Object.assign(new Error('Task access denied.'), {status: 403});
  refused.S.page = 'bench';
  await enter(refused);
  assert.equal(refused.entry.hidden, true, 'a refusal is a verdict without the desk');
  assert.deepEqual(refused.toasts, [], 'nothing is said while nobody asked for the desk');
});

test('the owner who is not an adjudicator sees the button marked read-only and the sentence for the owner at the top of the desk', async () => {
  const page = await openPage({verdict: OWNER});
  page.S.page = 'bench';
  await enter(page);
  assert.equal(page.entry.textContent, '编码核对台（只读）');
  await page.click(page.entry);
  assert.equal(page.dialog.open, true);
  assert.equal(page.notice.hidden, false);
  assert.equal(page.notice.textContent, OWNER_NOTICE);
  assert.equal(page.dialog.classList.contains('rf-readonly'), true);
  const adjudicator = await openPage();
  adjudicator.S.page = 'bench';
  await enter(adjudicator);
  await adjudicator.click(adjudicator.entry);
  assert.equal(adjudicator.notice.hidden, true, 'the adjudicator is not told what the owner is told');
  assert.equal(adjudicator.notice.textContent, '', 'the hidden sentence is not left in the page');
  assert.equal(adjudicator.dialog.classList.contains('rf-readonly'), false);
});

/* ---------- opening and closing ---------- */
test('opening the desk asks the verdict again, reads the first page and names the coders; the page is asked for by its address', async () => {
  const page = await openDesk();
  assert.deepEqual(page.calls, ['/api/tasks/T1/coding/review/access', '/api/tasks/T1/coding/review/access',
    '/api/tasks/T1/coding/review/cells?offset=0&limit=50']);
  assert.equal(page.title.textContent, '编码核对台');
  assert.equal(page.dialog.attrs['aria-labelledby'], page.title.id, 'the desk is named by its title');
  assert.equal(page.dialog.attrs.translate, 'no', 'the page\'s automatic translation leaves the desk alone: names and values are the users\' own words');
  assert.equal(document.activeElement, page.title, 'the focus is on the title when the desk opens');
  assert.equal(page.coders.textContent, '编码员：张三 · 李四');
  assert.equal(page.status.textContent, '', 'nothing is announced while there is nothing to announce');
  assert.equal(page.status.attrs.role, 'status', 'what the desk says is announced');
  assert.equal(page.close.textContent, '关闭');
  /* A second click while it is open asks nothing more. */
  const before = page.calls.length;
  await page.click(page.entry);
  assert.equal(page.calls.length, before);
});

test('the desk says it is loading until the page is read; it closes by its button and by the dialog itself (the Escape key)', async () => {
  const page = await openPage();
  page.S.page = 'bench';
  await enter(page);
  /* The page of the desk comes late: the desk is open meanwhile and says so. */
  let release;
  page.hold.cells = new Promise(resolve => { release = resolve; });
  page.press(page.entry);
  await flush();
  assert.equal(page.dialog.open, true);
  assert.equal(page.status.textContent, '正在载入…');
  assert.equal(page.coders.textContent, '', 'no coder is named before the page was read');
  assert.equal(page.list.children.length, 0, 'the list is empty before the page was read');
  release();
  await flush();
  assert.equal(page.status.textContent, '');
  assert.equal(page.list.children.length, 2, 'then the records are there');
  await page.click(page.close);
  assert.equal(page.dialog.open, false);
  /* Opening again works, and the dialog's own close (the Escape key) is heard the same way. */
  await page.click(page.entry);
  assert.equal(page.dialog.open, true);
  page.dialog.close();
  await flush();
  assert.equal(page.dialog.open, false);
  assert.equal(page.title.textContent, '编码核对台', 'the desk can be opened again after it was closed');
});

test('while the desk is loading, the sentence says so; when the page cannot be read the desk stays open and says why', async () => {
  const page = await openPage();
  page.failures.cells = Object.assign(new Error('共享库读不出来。'), {status: 503});
  page.S.page = 'bench';
  await enter(page);
  await page.click(page.entry);
  assert.equal(page.dialog.open, true, 'the desk is not left closed by a failed read');
  assert.equal(page.status.textContent, '无法读取核对台数据（共享库读不出来。）。');
  assert.equal(page.coders.textContent, '', 'no coder is named when nothing was read');
  assert.equal(page.list.children.length, 0, 'the list stays empty');
});

test('the desk says what is empty: no report in the coding stage (said once, whatever else is missing), or no value of any coder before the first fetch', async () => {
  const cases = [
    [CELLS(0, []), NO_RECORDS],
    [CELLS(0, NAMED), NO_RECORDS],
    [CELLS(6, []), NOT_FETCHED],
    [CELLS(6, NAMED), ''],
  ];
  for (const [cells, sentence] of cases) {
    const page = await openPage({cells});
    page.S.page = 'bench';
    await enter(page);
    await page.click(page.entry);
    assert.equal(page.status.textContent, sentence, JSON.stringify(plain(cells)));
    assert.equal(page.coders.textContent, cells.coders.length ? '编码员：张三 · 李四' : '', 'the line of the coders');
    assert.equal(page.list.children.length, 0, 'the list has no record');
    assert.equal(page.detail.textContent, '', 'nothing of a record is shown');
  }
  /* To the one who may only read, and after a fetch of this page, the other sentence stands. */
  const owner = await openDesk({verdict: OWNER, cells: CELLS(6, [])});
  assert.equal(owner.status.textContent, NO_CODERS);
  const after = await openDesk({cells: CELLS(6, [])});
  await after.click(after.fetchButton);
  assert.equal(after.status.textContent, fetched(0, 0, 0), 'an empty list sends nothing; the line says the fetch is done');
  await after.change(after.statusFilter, '');
  assert.equal(after.status.textContent, NO_CODERS, 'a fetch that brought no value says what the team needs');
  /* A filter that matches nothing is named as such. */
  const none = await openDesk();
  await none.change(none.statusFilter, 'revision_mismatch');
  none.answers.cells = PAGE_OF([]);
  await none.change(none.statusFilter, 'stale');
  assert.equal(none.status.textContent, '没有符合当前筛选条件的文献。');
});

test('a coder whose account cannot be found is named as a member who left, not by a bare number and not by someone else', async () => {
  const coders = [
    {rater_id: '12', name: '12'},
    {rater_id: '15', name: '  '},
    {rater_id: '9', name: 'wangwu'},
    {rater_id: 'legacy', name: 'legacy-name'},
    {rater_id: '7'},
  ];
  const page = await openPage({cells: PAGE_OF([], 3, 0, coders)});
  page.S.page = 'bench';
  await enter(page);
  await page.click(page.entry);
  assert.equal(page.coders.textContent,
    '编码员：成员 #12（已不在团队） · 成员 #15（已不在团队） · wangwu · legacy-name · 成员 #7（已不在团队）');
  assert.equal(page.status.textContent, '', 'the rest of the desk is not disturbed');
  assert.equal(page.desk.coderName({rater_id: 3, name: 'wangwu'}), 'wangwu');
});

test('a role taken away after the button appeared is honoured when the desk is opened: it does not open, the button goes and the user is told', async () => {
  const page = await openPage();
  page.S.page = 'bench';
  await enter(page);
  assert.equal(page.entry.hidden, false);
  page.answers.verdict = CODER;
  await page.click(page.entry);
  assert.equal(page.dialog.open, false);
  assert.equal(page.entry.hidden, true);
  assert.equal(page.calls.filter(call => call.includes('cells')).length, 0, 'the page of the desk is not asked for');
  assert.deepEqual(page.toasts, [[NO_ACCESS, 'warn']]);
  /* A server that cannot be reached for another reason is named, and the button stays. */
  const other = await openPage();
  other.S.page = 'bench';
  await enter(other);
  other.failures.verdict = Object.assign(new Error('服务器没有回答'), {status: 500});
  await other.click(other.entry);
  assert.equal(other.dialog.open, false);
  assert.equal(other.entry.hidden, false);
  assert.deepEqual(other.toasts, [['无法读取核对台数据（服务器没有回答）。', 'warn']]);
});

test('closing and opening again at once goes right: the word of the first closing does not call off the second opening', async () => {
  const page = await openPage();
  page.S.page = 'bench';
  await enter(page);
  await page.click(page.entry);
  assert.equal(page.dialog.open, true);
  /* The browser takes the "open" mark off the dialog at once and tells the page that it closed
     a step later; the second opening is asked for in between and its verdict comes later still. */
  page.dialog.open = false;
  let release;
  page.hold.access = new Promise(resolve => { release = resolve; });
  page.press(page.entry);
  await flush();
  page.dialog.dispatchEvent({type: 'close'});
  release();
  await flush();
  assert.equal(page.dialog.open, true, 'the desk that was asked for opens');
  assert.equal(page.list.children.length, 2, 'and it has read its page');
  assert.deepEqual(page.toasts, [], 'nothing is said against it');
});

test('the desk closes when the task changes and stays when another record of the same task is loaded', async () => {
  const page = await openPage();
  page.S.page = 'bench';
  await enter(page);
  await page.click(page.entry);
  assert.equal(page.dialog.open, true);
  await page.fire('reviewflow:coding-form-loaded');
  assert.equal(page.dialog.open, true);
  page.S.task = {task_id: 'T2'};
  /* The other task answers for itself: there this account is only a coder. */
  page.answers.verdict = CODER;
  await page.fire('reviewflow:task-context-changed');
  assert.equal(page.dialog.open, false);
  assert.deepEqual(page.calls.slice(-1), ['/api/tasks/T2/coding/review/access'], 'the new task is asked about itself');
  assert.equal(page.entry.hidden, true, 'the verdict of the task before does not stand for this one');
});

test('the English interface shows the English sentences on the button, in the desk and after a change of language', async () => {
  const page = await openPage({verdict: OWNER, lang: 1});
  page.S.page = 'bench';
  await enter(page);
  assert.equal(page.entry.textContent, 'Coding review desk (read-only)');
  await page.click(page.entry);
  const english = {
    title: page.title.textContent, notice: page.notice.textContent, coders: page.coders.textContent,
    status: page.status.textContent, close: page.close.textContent,
  };
  assert.deepEqual(english, {
    title: 'Coding review desk',
    notice: 'You are the task owner. You can view review progress and freezes; writing review results and freezing needs the adjudicator role.',
    coders: 'Coders: 张三 · 李四', status: '', close: 'Close',
  });
  assert.ok(!/[\u3400-\u9fff]/.test([english.title, english.notice, english.status, english.close].join('')), 'no Chinese sentence is left');
  await pickCell(page, 0);
  assert.equal(page.review.textContent, 'Review: Report K1 · Study design Cell 1 of 4Values the coders saved' +
    `张三: RCT (${momentOf('2026-12-14T01:02:00Z')})李四: Cohort (${momentOf('2026-12-14T01:02:00Z')})`,
    'the one who may only read sees what the coders saved and none of the controls');
  assert.deepEqual(texts(page.statusFilter), ['All statuses', 'Disagreement', 'Coders changed after review',
    'Not reviewed yet', 'Field changed; review again', 'Not started', 'Reviewed']);
  assert.deepEqual(texts(page.sourceFilter), ['All sources', 'Imported in March']);
  assert.deepEqual(texts(page.list), ['Report K1 · Disagreement', 'Report K2 · Not started']);
  assert.equal(page.range.textContent, '1–2 of 2');
});

/* ---------- the switch and an older server ---------- */
test('with the switch off there is no button, the desk does not open and nothing is asked of the review routes', async () => {
  const page = await openPage();
  page.desk.setSwitch(false);
  assert.equal(page.desk.isOn(), false);
  page.S.page = 'bench';
  await enter(page);
  assert.deepEqual(page.calls, [], 'not even the verdict is asked for');
  assert.equal(page.entry.hidden, true);
  await page.click(page.entry);
  assert.equal(page.dialog.open, false);
  assert.deepEqual(page.calls, []);
  /* What was shown before the switch came is taken back, and an open desk closes. */
  page.desk.setSwitch(true);
  await enter(page);
  assert.equal(page.entry.hidden, false);
  await page.click(page.entry);
  assert.equal(page.dialog.open, true);
  const before = page.calls.length;
  page.desk.setSwitch(false);
  assert.equal(page.dialog.open, false, 'an open desk closes');
  assert.equal(page.entry.hidden, true);
  await page.click(page.entry);
  assert.equal(page.calls.length, before, 'nothing more is asked');
  page.desk.setSwitch(true);
  await enter(page);
  assert.equal(page.entry.hidden, false, 'back on, the verdict is asked for again');
});

test('an older server whose answer has no such item shows the desk, and so does a page that was never told', async () => {
  /* The page hands the item over as ``runtime.coding_review_page !== false``. */
  const page = await openPage();
  page.desk.setSwitch(undefined);
  page.S.page = 'bench';
  await enter(page);
  assert.equal(page.entry.hidden, false);
  const never = await openPage();
  assert.equal(never.desk.isOn(), true, 'shown until the page is told otherwise');
  never.S.page = 'bench';
  await enter(never);
  await never.click(never.entry);
  assert.equal(never.dialog.open, true);
});

test('narrower than 900 pixels the dialog fills the window: the rule is in the style the script puts on the page and outlasts the page\'s mobile rule', async () => {
  const page = await openPage();
  const narrow = /@media\(max-width:900px\)\{([^{}]+)\{([^}]*)\}\}/.exec(page.style);
  assert.ok(narrow, 'the narrow rule is there');
  assert.deepEqual(plain(narrow[1].split(',')), ['dialog.rf-coding-review', 'body.rf-mobile-app-preview dialog.rf-coding-review:modal'],
    'the rule also names the dialog under the mobile preview of the page, where the page gives every modal dialog a margin');
  const declarations = Object.fromEntries(narrow[2].split(';').map(part => part.replace('!important', '').split(':')));
  assert.deepEqual(plain(declarations), {
    inset: '0', width: '100vw', height: '100dvh', 'max-width': 'none', 'max-height': 'none',
    margin: '0', border: '0', 'border-radius': '0', padding: '12px',
  });
  assert.equal((narrow[2].match(/!important/g) || []).length, 9, 'every declaration outlasts the same property set with "important" elsewhere');
  assert.ok(page.dialog.classList.contains('rf-coding-review'), 'the dialog is the one the rule names');
});

/* ---------- the list of the records ---------- */
test('the list names every record with its state, says the range of the page, and turns the pages by asking for the next fifty', async () => {
  const page = await openDesk({cells: shelf(120)});
  assert.deepEqual(texts(page.list), Array.from({length: 50}, (_, index) => `Report K${index + 1} · 尚无人填写`));
  assert.deepEqual(plain(page.list.children.map(line => line.children[0].children[0].attrs['data-status'])), Array(50).fill('not_started'));
  assert.equal(page.list.children[0].attrs['aria-current'], 'true', 'the record on screen is the current one');
  assert.equal(page.list.children[1].attrs['aria-current'], undefined, 'and only that one');
  assert.equal(page.range.textContent, '第 1–50 条，共 120 条');
  assert.equal(page.previousPage.disabled, true, 'there is no page before the first');
  assert.equal(page.nextPage.disabled, false);
  assert.equal(page.pickerPane.hidden, true, 'a wide window has the list, not the picker');
  assert.equal(page.listPane.hidden, false);
  /* The next page: asked for by its offset; the first record of it is the one on screen. */
  await page.click(page.nextPage);
  assert.equal(page.calls.at(-1), '/api/tasks/T1/coding/review/cells?offset=50&limit=50');
  assert.deepEqual(texts(page.list).slice(0, 1), ['Report K51 · 尚无人填写']);
  assert.equal(page.range.textContent, '第 51–100 条，共 120 条');
  assert.equal(page.detailHead.textContent, 'Report K51');
  await page.click(page.nextPage);
  assert.equal(page.calls.at(-1), '/api/tasks/T1/coding/review/cells?offset=100&limit=50');
  assert.equal(page.range.textContent, '第 101–120 条，共 120 条');
  assert.equal(page.nextPage.disabled, true, 'there is no page after the last');
  await page.click(page.previousPage);
  assert.equal(page.calls.at(-1), '/api/tasks/T1/coding/review/cells?offset=50&limit=50');
  assert.equal(page.calls.filter(call => call.includes('/cells?')).length, 4, 'nothing else is read for the pages');
  /* Choosing a record shows it. */
  await page.click(page.list.children[2].children[0]);
  assert.equal(page.detailHead.textContent, 'Report K53');
  assert.equal(page.list.children[2].attrs['aria-current'], 'true');
});

test('the filter of the state offers every state of a cell and asks the server with it; so does the filter of the source with the source', async () => {
  const page = await openDesk({cells: shelf(120)});
  assert.deepEqual(texts(page.statusFilter), ['全部状态', '有分歧', '编码员在核对后修改了编码', '尚未核对', '字段已变更，需重新核对', '尚无人填写', '已核对']);
  assert.equal(page.statusFilter.value, '', 'every state is shown at first');
  await page.change(page.statusFilter, 'disagreement');
  assert.equal(page.calls.at(-1), '/api/tasks/T1/coding/review/cells?offset=0&limit=50&status=disagreement');
  /* Only the sources that are active are offered; the one that is not is left out. */
  assert.deepEqual(texts(page.sourceFilter), ['全部来源', 'Imported in March']);
  await page.change(page.sourceFilter, 'src-a');
  assert.equal(page.calls.at(-1), '/api/tasks/T1/coding/review/cells?offset=0&limit=50&status=disagreement&source_id=src-a');
  await page.change(page.statusFilter, '');
  assert.equal(page.calls.at(-1), '/api/tasks/T1/coding/review/cells?offset=0&limit=50&source_id=src-a');
  await page.change(page.sourceFilter, '');
  assert.equal(page.calls.at(-1), '/api/tasks/T1/coding/review/cells?offset=0&limit=50');
  /* A page other than the first, then a filter: the list starts at the first page again. */
  await page.click(page.nextPage);
  await page.change(page.statusFilter, 'consensus');
  assert.equal(page.calls.at(-1), '/api/tasks/T1/coding/review/cells?offset=0&limit=50&status=consensus');
  /* Without the workflow of the page there is no filter of the source at all. */
  const bare = await openDesk({cells: shelf(120), sources: null});
  assert.equal(bare.sourceWrap.hidden, true);
});

/* ---------- the cells of the record ---------- */
test('the record on screen is a table: the field, a column for every coder with the value as it was saved, and the state of the cell', async () => {
  const page = await openDesk();
  assert.equal(page.detailHead.textContent, 'Report K1');
  const head = headRow(page.grid.children[0]);
  const rows = tableRows(page);
  assert.deepEqual(texts(head), ['字段', '张三', '李四', '状态'], 'the column of every coder, under the field');
  assert.deepEqual(texts(rows[0]), ['Study design', 'RCT', 'Cohort', '有分歧']);
  assert.deepEqual(texts(rows[1]), ['Sample size（人）', '120', '未填写', '尚未核对'], 'the one who did not save this cell shows it as not filled');
  /* A reviewed cell says its result under the row, with the reason; a cell nobody filled says nothing more. */
  assert.deepEqual(texts(rows[2]), ['Notes', 'ok', 'ok', '已核对']);
  assert.equal(rows[3].children[0].attrs.colspan, '4', 'the note goes under the whole row');
  assert.equal(rows[3].textContent, '上次核对结果为 ok');
  assert.deepEqual(texts(rows[4]), ['Later', '未填写', '未填写', '尚无人填写']);
  assert.equal(tableRows(page).length, 5, 'the empty cell has no note of its own');
  /* The field whose definition changed cannot be reviewed before the next fetch. */
  const changed = await openDesk({cells: PAGE_OF([ITEM('K9', [FIELD('design', {status: 'revision_mismatch',
    raters: [SEEN(12, 601, 'RCT')]})])])});
  await pickCell(changed, 0);
  assert.equal(changed.review.textContent, '核对：Report K9 · DESIGN 第 1 / 1 格编码员保存的值' +
    `张三：RCT（${momentOf('2026-12-14T01:02:00Z')}）字段已变更。请先点击「获取最新编码」，再核对当前单元格。`);
  assert.equal(changed.grid.textContent, '字段张三李四状态DESIGNRCT未填写字段已变更，需重新核对字段已变更。请先点击「获取最新编码」，再核对当前单元格。');
});

test('before a cell is picked the area says so; a record without any field says that the owner set up none', async () => {
  const page = await openDesk();
  assert.equal(page.review.textContent, '请选择一个单元格开始核对。');
  await pickCell(page, 0);
  assert.equal(page.review.children[0].textContent, '核对：Report K1 · Study design 第 1 / 4 格');
  const bare = await openDesk({cells: PAGE_OF([ITEM('K1', [])])});
  assert.equal(bare.grid.textContent, '任务负责人尚未设置编码字段。');
  assert.equal(bare.review.textContent, '');
});

test('narrower than 700 pixels every field is a card with its own button; between 700 and 900 the list is a picker', async () => {
  const page = await openDesk({width: 800});
  assert.equal(page.listPane.hidden, true, 'no list in a narrow window');
  assert.equal(page.pickerPane.hidden, false);
  assert.deepEqual(texts(page.picker), ['Report K1 · 有分歧', 'Report K2 · 尚无人填写']);
  assert.equal(page.picker.value, 'K1');
  assert.equal(page.position.textContent, '第 1 / 2 篇');
  assert.equal(page.previousRecord.disabled, true);
  assert.equal(page.nextRecord.disabled, false);
  await page.click(page.nextRecord);
  assert.equal(page.detailHead.textContent, 'Report K2');
  assert.equal(page.position.textContent, '第 2 / 2 篇');
  await page.change(page.picker, 'K1');
  assert.equal(page.detailHead.textContent, 'Report K1');
  assert.ok(page.grid.children[0].tag === 'table', 'at 800 the cells are still a table');
  /* A phone: one card per field. */
  await page.resize(390);
  const cards = page.grid.children;
  assert.equal(cards.length, 4);
  assert.equal(cards[0].textContent, 'Study design有分歧张三RCT李四Cohort核对当前单元格');
  assert.equal(cards[2].textContent, 'Notes已核对张三ok李四ok上次核对结果为 ok核对当前单元格');
  await page.click(buttonNamed(cards[1], '核对当前单元格'));
  assert.equal(page.review.children[0].textContent, '核对：Report K1 · Sample size 第 2 / 4 格');
  await page.resize(1280);
  assert.equal(page.listPane.hidden, false, 'wide again, the list is back');
  assert.equal(page.grid.children[0].tag, 'table');
});

test('the picker walks across the edge of a page: to the record before the first of a page the list turns back with it', async () => {
  const page = await openDesk({cells: shelf(120), width: 800});
  await page.click(page.nextPage);
  assert.equal(page.detailHead.textContent, 'Report K51');
  await page.click(page.previousRecord);
  assert.equal(page.calls.at(-1), '/api/tasks/T1/coding/review/cells?offset=0&limit=50');
  assert.equal(page.detailHead.textContent, 'Report K50', 'the last record of the page before is the one on screen');
  assert.equal(page.position.textContent, '第 50 / 120 篇');
});

/* ---------- fetching ---------- */
test('fetching asks for the keys of the whole queue once, then sends them a hundred at a time, each request with its own number; the result is told', async () => {
  let batch = 0;
  const page = await openDesk({cells: shelf(120), snapshot: () => {
    batch += 1;
    return {coders: NAMED, updated: batch, unchanged: 10 * batch, skipped: batch === 2 ? [{item_key: 'K7', field_key: 'f1', reason: 'x'}] : [],
      skipped_members: batch === 1 ? [{rater_id: '15', reason: 'library_unavailable'}] : [],
      cleared: batch === 1 ? [{item_key: 'K1', field_key: 'f1'}] : []};
  }});
  assert.equal(page.fetchButton.textContent, '获取最新编码');
  assert.equal(page.fetchButton.disabled, false);
  assert.equal(page.fetchedAt.textContent, '', 'nothing was fetched from this page yet');
  await page.click(page.fetchButton);
  /* The keys of the whole queue: one request to the bare keys endpoint, and no page of cells. */
  assert.deepEqual(page.sent('keys').map(request => [request.method, request.path, request.body]),
    [['GET', '/api/tasks/T1/coding/review/keys', null]]);
  assert.deepEqual(page.calls.filter(call => call.includes('limit=100')), [], 'the cells are not read for their keys any more');
  const sent = page.sent('snapshot');
  assert.equal(sent.length, 2, '120 records go out in two requests');
  assert.deepEqual(plain(sent.map(request => request.method)), ['POST', 'POST']);
  assert.deepEqual(plain(sent.map(request => request.body.item_keys.length)), [100, 20]);
  assert.deepEqual(plain(sent[0].body.item_keys.slice(0, 2)), ['K1', 'K2']);
  assert.deepEqual(plain(sent[1].body.item_keys), Array.from({length: 20}, (_, index) => 'K' + (101 + index)));
  for (const request of sent) assert.deepEqual(plain(Object.keys(request.body)), ['item_keys'], 'only the keys go out');
  assert.notEqual(sent[0].requestId, sent[1].requestId, 'every request has its own number');
  assert.match(sent[0].requestId, /^req-\d+$/, 'the number is the one the page made');
  /* The counts are added over the requests; the members left out are named. */
  assert.equal(page.status.textContent, fetched(3, 30, 1) + ' 未能获取 1 位成员的编码。可能是成员角色配置有误，或暂时无法读取其文献库。');
  assert.match(page.fetchedAt.textContent, /^数据截至 \d\d:\d\d$/);
  assert.equal(page.calls.at(-1), '/api/tasks/T1/coding/review/cells?offset=0&limit=50', 'the page is read again after the fetch');
  /* A cell a coder cleared since is marked, as long as this page remembers the task. */
  assert.equal(all(page.grid, child => child.classList.contains('rf-coding-review-note') && child.textContent === '编码员已清空此单元格').length, 1,
    'the cleared cell of the record on screen is marked');
  /* Fetching again: the keys are asked for again, and the requests get new numbers. */
  const first = sent[0].requestId;
  await page.click(page.fetchButton);
  assert.equal(page.sent('keys').length, 2, 'the queue is asked for its keys on every fetch');
  assert.equal(page.sent('snapshot').length, 4);
  assert.notEqual(page.sent('snapshot')[2].requestId, first);
});

test('the keys go out in the order of the queue, as the bare keys endpoint gives them', async () => {
  const page = await openDesk({keys: () => ({items: [{item_key: 'Z9', title: 'Last first'}, {item_key: 'A1', title: ''}, {item_key: 'M5', title: 'Middle'}]})});
  await page.click(page.fetchButton);
  assert.deepEqual(plain(page.sent('snapshot').map(request => request.body)), [{item_keys: ['Z9', 'A1', 'M5']}]);
  assert.equal(page.status.textContent, fetched(0, 0, 0));
});

test('while the fetch runs the line says how far it is and the button cannot be asked again', async () => {
  const page = await openDesk({cells: shelf(120)});
  let release;
  page.hold.snapshot = request => request.body.item_keys.length === 20 ? new Promise(resolve => { release = resolve; }) : null;
  page.press(page.fetchButton);
  await flush();
  assert.equal(page.status.textContent, '正在获取编码（100 / 120）…', 'the records done so far, of all of them');
  assert.equal(page.fetchButton.disabled, true);
  await page.click(page.fetchButton);
  assert.equal(page.sent('snapshot').length, 2, 'the click while it runs asked for nothing');
  release();
  await flush();
  assert.equal(page.status.textContent, fetched(0, 0, 0));
  assert.equal(page.fetchButton.disabled, false);
});

test('a fetch that stopped is sent on where it stopped: the request that failed keeps its number, and the list is not read again', async () => {
  let attempts = 0;
  const page = await openDesk({cells: shelf(250), failures: {snapshot: () => {
    attempts += 1;
    return attempts === 2 ? new Error('网络断了') : null;
  }}});
  await page.click(page.fetchButton);
  assert.equal(page.status.textContent, '获取编码未完成（网络断了）。重试不会重复写入。');
  const firstRun = page.sent('snapshot');
  assert.deepEqual(plain(firstRun.map(request => request.body.item_keys.length)), [100, 100], 'it stopped at the second request');
  assert.equal(page.fetchButton.disabled, false, 'it can be asked again');
  await page.click(page.fetchButton);
  const secondRun = page.sent('snapshot').slice(2);
  assert.deepEqual(plain(secondRun.map(request => request.body.item_keys.length)), [100, 50]);
  assert.equal(secondRun[0].requestId, firstRun[1].requestId, 'the request that failed goes out again with the number of its first attempt');
  assert.deepEqual(plain(secondRun[0].body), plain(firstRun[1].body));
  assert.notEqual(secondRun[1].requestId, firstRun[1].requestId, 'the request after it has its own number');
  assert.equal(page.sent('keys').length, 1, 'the keys were asked for once, before the first request');
  assert.equal(page.status.textContent, fetched(0, 0, 0));
});

test('an empty queue sends nothing at all when the fetch is asked for', async () => {
  const empty = await openDesk({cells: CELLS(0, [])});
  await empty.click(empty.fetchButton);
  assert.deepEqual(empty.sent('snapshot'), [], 'nothing is sent for an empty queue');
  assert.equal(empty.sent('keys').length, 1, 'the queue is looked at once');
});

test('a refusal while the desk is open makes it read-only: the controls that write go and it says why', async () => {
  const page = await openDesk();
  page.failures.snapshot = Object.assign(new Error('Forbidden'), {status: 403});
  await page.click(page.fetchButton);
  assert.equal(page.status.textContent, NO_ACCESS);
  assert.equal(page.fetchButton.hidden, true, 'no fetch for the one who may only read');
  assert.equal(page.entry.textContent, '编码核对台（只读）');
  await pickCell(page, 0);
  assert.equal(radios(page).length, 0);
  assert.equal(rationaleBox(page), null);
  assert.equal(hasButton(page.review, '保存当前单元格'), false);
});

/* ---------- reviewing one cell ---------- */
test('picking a cell shows what the coders saved, each with its moment, and the result of the last review; a reviewed cell can be reviewed again', async () => {
  const page = await openDesk();
  await pickCell(page, 2);
  assert.equal(page.review.textContent, '核对：Report K1 · Notes 第 3 / 4 格编码员保存的值' +
    `张三：ok（${momentOf('2026-12-14T01:02:00Z')}）李四：ok（${momentOf('2026-12-14T01:02:00Z')}）上次核对结果为 ok理由: Both wrote the same.` +
    ' 采纳 张三 的编码值: ok 采纳 李四 的编码值: ok 手动修改 理由（必填）保存当前单元格保存并转到下一格');
  /* The value of a list is read with commas. */
  assert.equal(page.desk.valueText(['a', 'b']), 'a, b');
  assert.equal(page.desk.valueText([]), '未填写');
  assert.equal(page.desk.valueText(0), '0', 'zero is a value');
  assert.deepEqual([page.desk.needsReview(FIELD('x', {status: 'pending_review', raters: [SEEN(12, 1, 'a')]})),
    page.desk.needsReview(FIELD('x', {status: 'consensus', raters: [SEEN(12, 1, 'a')]})),
    page.desk.needsReview(FIELD('x', {status: 'revision_mismatch', raters: [SEEN(12, 1, 'a')]}))],
  [true, false, false], 'a cell waits for a review when a coder saved it and it is neither reviewed nor changed in its definition');
});

test('saving sends exactly what the server takes: the cell, the value picked, the page as its source, the reason and the numbers of the records seen', async () => {
  const page = await openDesk();
  await pickCell(page, 0);
  /* Nothing is picked (two coders, two values): asked to pick first. */
  await page.click(buttonNamed(page.review, '保存当前单元格'));
  assert.equal(page.status.textContent, PICK_REQUIRED);
  assert.equal(page.sent('consensus').length, 0);
  await page.change(radios(page)[1], undefined);
  /* The reason is required: a blank one is no reason. */
  await page.click(buttonNamed(page.review, '保存当前单元格'));
  assert.equal(page.status.textContent, '请填写理由。');
  await page.type(rationaleBox(page), '   ');
  await page.click(buttonNamed(page.review, '保存当前单元格'));
  assert.equal(page.status.textContent, '请填写理由。');
  assert.equal(page.sent('consensus').length, 0, 'nothing went out for a missing reason');
  await page.type(rationaleBox(page), ' 李四 读得更细 ');
  await page.click(buttonNamed(page.review, '保存当前单元格'));
  const [sent] = page.sent('consensus');
  assert.equal(sent.path, '/api/tasks/T1/coding/consensus');
  assert.equal(sent.method, 'POST');
  assert.deepEqual(plain(sent.body), {item_key: 'K1', field_key: 'design', value: 'Cohort', source: {page: 'coding_review'},
    rationale: '李四 读得更细', rater_record_ids: [501, 502]});
  assert.deepEqual(plain(Object.keys(sent.body)), ['item_key', 'field_key', 'value', 'source', 'rationale', 'rater_record_ids'],
    'no field the server does not take goes along');
  assert.match(sent.requestId, /^req-\d+$/);
  assert.equal(page.status.textContent, SAVED);
  assert.equal(page.calls.at(-1), '/api/tasks/T1/coding/review/cells?offset=0&limit=50', 'the cell is read again');
  assert.equal(rationaleBox(page).value, '', 'the reason is not kept for the next cell');
});

test('the value typed by hand is the one saved, in the form of its field: a choice, several choices, a number and a text', async () => {
  const page = await openDesk();
  await pickCell(page, 0);
  await page.change(radios(page).at(-1), undefined);
  await page.type(rationaleBox(page), 'Neither fits');
  const choice = find(page.review, child => child.tag === 'select');
  assert.deepEqual(texts(choice), ['', 'RCT', 'Cohort', 'Case report']);
  await page.click(buttonNamed(page.review, '保存当前单元格'));
  assert.equal(page.status.textContent, PICK_REQUIRED, 'nothing typed is nothing picked');
  await page.change(choice, 'Case report');
  await page.click(buttonNamed(page.review, '保存当前单元格'));
  assert.equal(page.sent('consensus').at(-1).body.value, 'Case report');
  /* Several choices: the boxes that are ticked, as a list. */
  const several = await openDesk({cells: PAGE_OF([ITEM('K4', [FIELD('tags', {dtype: 'choice', multi_select: true,
    options: [{value: 'a', label: 'Label A'}, 'b'], status: 'pending_review', raters: [SEEN(12, 701, ['a'])]})])])});
  await pickCell(several, 0);
  await several.change(radios(several).at(-1), undefined);
  await several.type(rationaleBox(several), 'Only the second');
  const boxes = all(several.review, child => child.tag === 'input' && child.attrs.type === 'checkbox');
  assert.deepEqual(plain(boxes.map(box => box.value)), ['a', 'b']);
  boxes[1].checked = true;
  boxes[1].dispatchEvent({type: 'change'});
  await flush();
  await several.click(buttonNamed(several.review, '保存当前单元格'));
  assert.deepEqual(plain(several.sent('consensus')[0].body.value), ['b'], 'the one coder\'s value is not what is saved once a value is typed');
  const number = await openDesk({cells: PAGE_OF([ITEM('K5', [FIELD('size', {dtype: 'numeric', unit: '人', status: 'pending_review',
    raters: [SEEN(12, 801, 120)]})])])});
  await pickCell(number, 0);
  await number.type(rationaleBox(number), 'The coder counted');
  await number.click(buttonNamed(number.review, '保存当前单元格'));
  assert.equal(number.sent('consensus').at(-1).body.value, 120, 'the only coder\'s value is the one taken unless a value is typed');
  await number.change(radios(number).at(-1), undefined);
  await number.type(rationaleBox(number), 'Counted again');
  const counted = find(number.review, child => child.tag === 'input' && child.attrs.type === 'number');
  await number.type(counted, '3.5');
  await number.click(buttonNamed(number.review, '保存当前单元格'));
  assert.equal(number.sent('consensus').at(-1).body.value, 3.5, 'a number goes out as a number');
  await number.change(radios(number).at(-1), undefined);
  const text = await openDesk({cells: PAGE_OF([ITEM('K6', [FIELD('note', {status: 'pending_review', raters: [SEEN(12, 901, 'x'), SEEN(15, 902, 'y')]})])])});
  await pickCell(text, 0);
  await text.change(radios(text).at(-1), undefined);
  const box = find(text.review, child => child.tag === 'input' && child.attrs.type === 'text');
  await text.type(box, '  own words  ');
  await text.type(rationaleBox(text), 'r');
  await text.click(buttonNamed(text.review, '保存当前单元格'));
  assert.equal(text.sent('consensus')[0].body.value, 'own words', 'typed text is trimmed');
});

test('"save and go to the next cell" saves, then shows the next cell that waits for a review, in this record or in the next one', async () => {
  const page = await openDesk({cells: PAGE_OF([DEBATED,
    ITEM('K2', [FIELD('design', {status: 'not_started'}), FIELD('size', {name: 'Size two', status: 'pending_review', raters: [SEEN(12, 11, 5)]})], {status: 'pending_review'})])});
  await pickCell(page, 0);
  await page.change(radios(page)[0], undefined);
  await page.type(rationaleBox(page), 'r1');
  await page.click(buttonNamed(page.review, '保存并转到下一格'));
  assert.equal(page.status.textContent, SAVED);
  assert.equal(page.review.children[0].textContent, '核对：Report K1 · Sample size 第 2 / 4 格',
    'the second cell waits for a review; the third is reviewed already, the fourth empty');
  assert.equal(rationaleBox(page).value, '', 'the reason starts empty for the next cell');
  await page.type(rationaleBox(page), 'r2');
  await page.click(buttonNamed(page.review, '保存并转到下一格'));
  assert.equal(page.review.children[0].textContent, '核对：Report K2 · Size two 第 2 / 2 格', 'then the next record of the page');
  assert.equal(page.detailHead.textContent, 'Report K2');
  assert.equal(page.sent('consensus').length, 2);
  assert.deepEqual(plain(page.sent('consensus')[1].body.rater_record_ids), [503], 'with the numbers of the records seen');
  /* "Save" alone stays on the cell. */
  await page.type(rationaleBox(page), 'r3');
  await page.click(buttonNamed(page.review, '保存当前单元格'));
  assert.equal(page.sent('consensus').length, 3);
  assert.equal(page.review.children[0].textContent, '核对：Report K2 · Size two 第 2 / 2 格');
});

test('when a coder changed the value while the cell was reviewed, the cell is read again, what was typed stays and the coder picked is taken back', async () => {
  let refusals = 0;
  const page = await openDesk({failures: {consensus: () => {
    refusals += 1;
    return refusals === 1 ? Object.assign(new Error('stale'), {status: 409, errorCode: 'coding_consensus_inputs_stale'}) : null;
  }}});
  await pickCell(page, 0);
  await page.change(radios(page)[0], undefined);
  await page.type(rationaleBox(page), 'RCT it is');
  page.answers.cells = PAGE_OF([ITEM('K1', [
    FIELD('design', {name: 'Study design', dtype: 'choice', options: ['RCT', 'Cohort', 'Case report'], status: 'disagreement',
      raters: [SEEN(12, 511, 'Case report'), SEEN(15, 502, 'Cohort')]}),
  ], {status: 'disagreement'}), DESK.items[1]]);
  await page.click(buttonNamed(page.review, '保存当前单元格'));
  assert.equal(page.sent('consensus').length, 1, 'the refused save is not sent again by itself');
  assert.equal(page.status.textContent, STALE_INPUTS);
  assert.equal(rationaleBox(page).value, 'RCT it is', 'the reason stays');
  assert.equal(radios(page)[0].checked, false, 'the record picked is no longer the latest one');
  assert.ok(page.review.textContent.includes('张三：Case report（'), 'the new value is shown');
  /* The next attempt is a new request. */
  await page.change(radios(page)[0], undefined);
  await page.click(buttonNamed(page.review, '保存当前单元格'));
  assert.equal(page.sent('consensus').length, 2);
  assert.notEqual(page.sent('consensus')[1].requestId, page.sent('consensus')[0].requestId);
  assert.deepEqual(plain(page.sent('consensus')[1].body.rater_record_ids), [511, 502]);
  /* What was typed by hand stays picked as well. */
  const manual = await openDesk({failures: {consensus: () => Object.assign(new Error('stale'), {status: 409, errorCode: 'coding_consensus_inputs_stale'})}});
  await pickCell(manual, 0);
  await manual.change(radios(manual).at(-1), undefined);
  const choice = find(manual.review, child => child.tag === 'select');
  await manual.change(choice, 'Case report');
  await manual.type(rationaleBox(manual), 'typed');
  await manual.click(buttonNamed(manual.review, '保存当前单元格'));
  assert.equal(manual.status.textContent, STALE_INPUTS);
  assert.equal(radios(manual).at(-1).checked, true, 'what was typed is still what will be saved');
  assert.equal(find(manual.review, child => child.tag === 'select').value, 'Case report');
});

test('a save that did not go through for another reason is named, and sending it again keeps the number of its first attempt', async () => {
  let attempts = 0;
  const page = await openDesk({failures: {consensus: () => { attempts += 1; return attempts === 1 ? new Error('网络断了') : null; }}});
  await pickCell(page, 1);
  await page.type(rationaleBox(page), 'counted');
  await page.click(buttonNamed(page.review, '保存当前单元格'));
  assert.equal(page.status.textContent, '无法保存核对结果（网络断了）。');
  assert.equal(page.sent('consensus').length, 1);
  await page.click(buttonNamed(page.review, '保存当前单元格'));
  assert.equal(page.sent('consensus').length, 2);
  assert.equal(page.sent('consensus')[1].requestId, page.sent('consensus')[0].requestId, 'the same content goes out with the same number');
  assert.equal(page.status.textContent, SAVED);
  assert.equal(rationaleBox(page).value, '', 'what was saved is not left in the form');
});

test('for a cell the coders changed after its review, the result of that review can be kept: it is written once more with the records that are the latest', async () => {
  const page = await openDesk({cells: PAGE_OF([ITEM('K1', [
    FIELD('design', {name: 'Study design', dtype: 'choice', options: ['RCT', 'Cohort'], status: 'stale',
      raters: [SEEN(12, 601, 'RCT'), SEEN(15, 602, 'RCT')], consensus: RESULT('RCT', 'The first one was right.', [591, 592])}),
    FIELD('size', {status: 'pending_review', raters: [SEEN(12, 603, 44)]}),
    FIELD('notes', {status: 'consensus', raters: [SEEN(12, 604, 'ok'), SEEN(15, 605, 'ok')],
      consensus: RESULT('ok', 'Both the same.', [604, 605])}),
  ], {status: 'stale'})])});
  await pickCell(page, 0);
  assert.equal(hasButton(page.review, '沿用上次核对结果'), true);
  await page.click(buttonNamed(page.review, '沿用上次核对结果'));
  const [sent] = page.sent('consensus');
  assert.deepEqual(plain(sent.body), {item_key: 'K1', field_key: 'design', value: 'RCT', source: {page: 'coding_review'},
    rationale: 'The first one was right.', rater_record_ids: [601, 602]}, 'the latest records are cited, not the old ones');
  assert.equal(page.status.textContent, SAVED);
  /* A cell that is not stale does not offer it: neither one that waits for a review (the row
     after the note of the first) nor one that is reviewed and was not changed since (the row
     after that, then its note). */
  await pickCell(page, 2);
  assert.equal(page.review.children[0].textContent, '核对：Report K1 · SIZE 第 2 / 3 格');
  assert.equal(hasButton(page.review, '沿用上次核对结果'), false);
  await pickCell(page, 3);
  assert.equal(page.review.children[0].textContent, '核对：Report K1 · NOTES 第 3 / 3 格');
  assert.equal(hasButton(page.review, '沿用上次核对结果'), false, 'a reviewed cell the coders did not change has nothing to keep');
});

test('the one who may only read sees the cells and what the coders saved, and none of the controls that write', async () => {
  const page = await openDesk({verdict: OWNER});
  assert.equal(page.fetchButton.hidden, true);
  assert.equal(page.fetchButton.textContent, '获取最新编码', 'the button keeps its name for when it is shown');
  await pickCell(page, 0);
  assert.ok(page.review.textContent.includes('李四：Cohort'), 'the values are shown');
  assert.equal(radios(page).length, 0);
  assert.equal(rationaleBox(page), null);
  assert.equal(all(page.review, child => child.tag === 'button').length, 0);
});

/* ---------- the six corrections asked for after the second part ---------- */
test('what the page hides stays hidden: the desk carries a rule that outlasts its own display rules', async () => {
  const page = await openPage();
  assert.ok(page.style.includes('.rf-coding-review [hidden]{display:none!important}'),
    'the rule is in the style the script puts on the page (the picker row has a display rule of its own)');
});

test('the fetch takes the whole coding queue, whatever the filter of the list says', async () => {
  const page = await openDesk({cells: (request, path) => {
    const query = new URL('http://desk' + path).searchParams;
    if (!query.get('status')) return shelf(120)(request, path);
    return {...PAGE_OF([DEBATED], 1, 0), limit: Number(query.get('limit'))};
  }});
  await page.change(page.statusFilter, 'disagreement');
  await page.click(page.fetchButton);
  assert.deepEqual(page.sent('keys').map(request => request.path), ['/api/tasks/T1/coding/review/keys'],
    'the keys are asked for once, without the filter of the list');
  assert.deepEqual(page.calls.filter(call => call.includes('limit=100')), [], 'and no page of cells is read for them');
  assert.deepEqual(plain(page.sent('snapshot').map(request => request.body.item_keys.length)), [100, 20], 'every record of the queue goes out');
});

test('when the task changes while a fetch is on its way, the fetch stops: nothing more is sent, to either task', async () => {
  const page = await openDesk({cells: shelf(250)});
  let release;
  page.hold.snapshot = request => request.body.item_keys[0] === 'K101' ? new Promise(resolve => { release = resolve; }) : null;
  page.press(page.fetchButton);
  await flush();
  assert.equal(page.sent('snapshot').length, 2, 'the second request of three is on its way');
  /* The user goes to another task: the desk closes. */
  page.S.task = {task_id: 'T2'};
  page.answers.verdict = CODER;
  await page.fire('reviewflow:task-context-changed');
  assert.equal(page.dialog.open, false);
  release();
  await flush();
  assert.equal(page.sent('snapshot').length, 2, 'the third request is not sent any more');
  /* (The question of who the account is on the other task is the page's own, asked of every task.) */
  assert.deepEqual(page.requests.filter(request => request.route !== 'access' && request.path.startsWith('/api/tasks/T2/coding/review/')), [],
    'nothing of the fetch reaches the other task');
});

test('a save whose answer comes after the task changed reads nothing of the new task and leaves no request number behind', async () => {
  const page = await openDesk();
  await pickCell(page, 1);
  await page.type(rationaleBox(page), 'counted');
  let release;
  page.hold.consensus = () => new Promise(resolve => { release = resolve; });
  page.click(buttonNamed(page.review, '保存当前单元格'));
  await flush();
  assert.equal(page.sent('consensus').length, 1);
  page.S.task = {task_id: 'T2'};
  page.answers.verdict = CODER;
  await page.fire('reviewflow:task-context-changed');
  release();
  await flush();
  const reads = page.sent('cells');
  assert.ok(reads.every(request => request.path.startsWith('/api/tasks/T1/')), 'the list of the other task is not read');
  assert.equal(reads.length, 1, 'and the list of the old task is not read again either');
  /* Back on the first task: the same content saved again is a new request, with a new number. */
  page.hold.consensus = null;
  page.S.task = {task_id: 'T1'};
  page.answers.verdict = ADJUDICATOR;
  await enter(page);
  await page.click(page.entry);
  await pickCell(page, 1);
  await page.type(rationaleBox(page), 'counted');
  await page.click(buttonNamed(page.review, '保存当前单元格'));
  assert.equal(page.sent('consensus').length, 2);
  assert.notEqual(page.sent('consensus')[1].requestId, page.sent('consensus')[0].requestId, 'the number of the attempt that never came back is not used again');
});

test('the desk is drawn again only when the window crosses one of its two widths', async () => {
  const page = await openDesk();
  await pickCell(page, 0);
  const wide = rationaleBox(page);
  await page.resize(1100);
  assert.equal(rationaleBox(page), wide, 'a window that stays wide does not rebuild the review area: what is being typed keeps its focus');
  await page.resize(800);
  assert.notEqual(rationaleBox(page), wide, 'crossing 900 puts the picker in place of the list');
  const middle = rationaleBox(page);
  await page.resize(750);
  assert.equal(rationaleBox(page), middle, 'still between the two widths: nothing is rebuilt');
  await page.resize(600);
  assert.notEqual(rationaleBox(page), middle, 'crossing 700 turns the table into cards');
  assert.equal(page.grid.children[0].classList.contains('rf-coding-review-card'), true);
});

test('without any record in the queue the desk says one sentence and shows neither the pager nor the picker', async () => {
  const page = await openDesk({cells: CELLS(0, [])});
  assert.equal(page.status.textContent, NO_RECORDS, 'no second sentence when there is nothing in the queue');
  const pager = page.listPane.children[1];
  assert.equal(pager.hidden, true, 'no pager row');
  assert.equal(pager.textContent, '', 'and no "0–0 of 0" in it');
  const owner = await openDesk({verdict: OWNER, cells: CELLS(0, [])});
  assert.equal(owner.status.textContent, NO_RECORDS, 'the same to the one who may only read');
  const phone = await openDesk({cells: CELLS(0, []), width: 390});
  assert.equal(phone.pickerPane.hidden, true, 'no empty picker on a phone');
});

test('the English words for taking the value of a coder carry no apostrophe', async () => {
  const page = await openDesk({lang: 1});
  await pickCell(page, 0);
  assert.equal(radios(page)[0].parentElement.textContent, ' Use the value of 张三: RCT');
});

/* ---------- the third part: taking every agreed cell, the keys, the freeze dialog ---------- */

/* A cell every coder filled alike and nobody reviewed: it may be taken at once. */
const AGREE = (key, value, ids) => FIELD(key, {status: 'pending_review', raters: [SEEN(12, ids[0], value), SEEN(15, ids[1], value)]});
/* A record that waits for a review with five cells: two that may be taken, one the coders differ
   on, one only a coder filled, one reviewed already. */
const TAKEN = ITEM('K1', [AGREE('design', 'RCT', [601, 602]), AGREE('size', 120, [603, 604]),
  FIELD('later', {status: 'disagreement', raters: [SEEN(12, 605, 'a'), SEEN(15, 606, 'b')]}),
  FIELD('solo', {status: 'pending_review', raters: [SEEN(12, 607, 'x')]}),
  FIELD('notes', {status: 'consensus', raters: [SEEN(12, 608, 'ok'), SEEN(15, 609, 'ok')],
    consensus: RESULT('ok', 'Both wrote the same.', [608, 609])})], {status: 'pending_review'});
/* The list of the desk is the usual one; the taking reads the whole queue and gets ``queue`` for
   it (a hundred records a page): a page as it is (cut by the offset and the limit asked for), or a
   function that answers by itself. A state asked for keeps the records in that state only, as the
   server does: it is the state of the whole record. */
const waiting = (queue, list = DESK) => (request, path) => {
  const query = new URL('http://desk' + path).searchParams;
  if (query.get('limit') !== '100') return list;
  if (typeof queue === 'function') return queue(request, path);
  const offset = Number(query.get('offset'));
  const limit = Number(query.get('limit'));
  const state = query.get('status');
  const items = state ? queue.items.filter(item => item.status === state) : queue.items;
  return {...PAGE_OF(items.slice(offset, offset + limit), state ? items.length : queue.total, offset), limit};
};
/* A queue of records that each carry one cell every coder filled alike. */
const rows = total => (request, path) => {
  const query = new URL('http://desk' + path).searchParams;
  const offset = Number(query.get('offset'));
  const limit = Number(query.get('limit'));
  const items = Array.from({length: Math.max(0, Math.min(limit, total - offset))}, (_, index) =>
    ITEM('R' + (offset + index + 1), [AGREE('f1', 'same', [offset + index + 1, 5000 + offset + index])]));
  return {...PAGE_OF(items, total, offset), limit};
};
const cellTitle = page => page.review.children[0].textContent;
const ADOPT_ASK = '将采纳 {0} 个单元格中所有编码员一致的编码值，统一记录理由为“编码员取值一致，直接采纳”。已核对的单元格保持不变。';
const ADOPT_YES = '批量采纳一致的编码值';
const FREEZE_COUNTS = '共 55 篇文献 × 4 个字段 = 220 格。本版将纳入已有核对结果的 3 格，未核对的 217 格不计入本版。';
const FREEZE_STALE = '其中 1 格的编码值在核对后有变更，本版仍采用上次核对结果。';
const FREEZE_UNCERTAIN = '暂时无法确认冻结是否成功。冻结列表已刷新，如列表中已有新版本，请勿重复冻结。';
/* The desk with three reviewed cells (one of them changed by the coders since) on 55 records. */
const frozenQueue = () => (request, path) => {
  const query = new URL('http://desk' + path).searchParams;
  return query.get('limit') === '1' ? {...PAGE_OF([DEBATED], 55, 0), limit: 1} : DESK;
};
const REVIEWED = [{item_key: 'K1', field_key: 'notes', consensus_id: 11, is_stale: false},
  {item_key: 'K1', field_key: 'size', consensus_id: 12, is_stale: true},
  {item_key: 'K2', field_key: 'design', consensus_id: 13, is_stale: false}];

test('the reason written into every taken cell is the very sentence the question quotes, in each language and in Arabic', () => {
  const text = read('coding_review_locale.js');
  const rows = new Map(text.slice(text.indexOf('rows=`') + 'rows=`'.length, text.lastIndexOf('`.split(')).split('\n')
    .map(line => line.split('|')).map(row => [row[0], row.slice(1)]));
  const reason = rows.get('adopt_all_reason');
  const confirm = rows.get('adopt_all_confirm');
  assert.equal(reason.length, 10, 'the reason is its own row with ten languages');
  const quotes = [['“', '”'], ['«', '»'], ['„', '“'], ['「', '」'], ['"', '"']];
  const escape = text => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  confirm.forEach((sentence, index) => {
    /* Every quoted stretch of the question, in order; the reason is the last thing it quotes. */
    const quoted = quotes.flatMap(([open, shut]) => [...sentence.matchAll(new RegExp(escape(open) + '([^' + escape(open + shut) + ']+)' + escape(shut), 'g'))]
      .map(match => match[1].trim()));
    assert.equal(quoted.at(-1), reason[index], 'language ' + index + ': the last quoted sentence is the reason row, character for character');
    assert.ok(reason[index].trim(), 'language ' + index + ' has a reason');
  });
  const arabic = read('arabic_locale.js');
  const arabicReason = arabic.match(/'coding_review\.adopt_all_reason': '([^']+)'/);
  assert.ok(arabicReason, 'the Arabic of the reason is registered under the alias');
  assert.ok(arabic.match(/'coding_review\.adopt_all_confirm': '([^']+)'/)[1].includes('«' + arabicReason[1] + '»'),
    'the Arabic question quotes the Arabic reason');
});

test('taking every agreed cell asks first, saying how many cells and with what reason; declining writes nothing and the focus comes back', async () => {
  const page = await openDesk({cells: waiting({items: [TAKEN], total: 1})});
  assert.equal(page.adoptButton.textContent, ADOPT_YES);
  assert.equal(page.adoptButton.disabled, false);
  await page.click(page.adoptButton);
  assert.equal(page.askDialog.open, true, 'the question is open');
  assert.equal(page.askText.textContent, ADOPT_ASK.replace('{0}', '2'));
  assert.equal(page.askYes.textContent, ADOPT_YES);
  assert.equal(page.askNo.textContent, '取消');
  assert.equal(page.active(), page.askNo, 'the focus is on the way that changes nothing');
  assert.deepEqual(page.sent('batch'), [], 'nothing is written before the answer');
  await page.click(page.askNo);
  assert.equal(page.askDialog.open, false);
  assert.deepEqual(page.sent('batch'), []);
  assert.equal(page.dialog.open, true, 'the desk stays');
  assert.equal(page.active(), page.adoptButton, 'the focus comes back to the button that asked');
  assert.equal(page.adoptButton.disabled, false);
});

test('only the cells every coder filled alike and nobody reviewed are written, with one reason and nothing else in the request', async () => {
  const page = await openDesk({cells: waiting({items: [TAKEN], total: 1}),
    batch: request => ({written: request.body.cells.length, cells: []})});
  await page.click(page.adoptButton);
  await page.click(page.askYes);
  const sent = page.sent('batch');
  assert.equal(sent.length, 1);
  assert.equal(sent[0].method, 'POST');
  assert.equal(sent[0].path, '/api/tasks/T1/coding/consensus/batch');
  assert.deepEqual(plain(sent[0].body), {cells: [
    {item_key: 'K1', field_key: 'design', value: 'RCT', source: {page: 'coding_review'}, rater_record_ids: [601, 602]},
    {item_key: 'K1', field_key: 'size', value: 120, source: {page: 'coding_review'}, rater_record_ids: [603, 604]}],
    reason: '编码员取值一致，直接采纳'}, 'the cells that may be taken, the reason they all get, and no other field');
  assert.deepEqual(page.sent('cells').filter(request => request.path.includes('limit=100')).map(request => request.path),
    ['/api/tasks/T1/coding/review/cells?offset=0&limit=100'], 'the whole queue is read for them, a hundred records a page, without the filter of the list');
  assert.equal(page.status.textContent, '已采纳 2 格。');
  assert.equal(page.sent('cells').at(-1).path, '/api/tasks/T1/coding/review/cells?offset=0&limit=50', 'the list is read again when it is done');
  assert.equal(page.askDialog.open, false);
});

test('the cells are written 500 at a time, each request with its own number, and the result counts them all', async () => {
  const many = ITEM('M1', Array.from({length: 600}, (_, at) => AGREE('f' + at, 'same', [700 + at, 1700 + at])));
  const page = await openDesk({cells: waiting({items: [many], total: 1}),
    batch: request => ({written: request.body.cells.length, cells: []})});
  await page.click(page.adoptButton);
  assert.equal(page.askText.textContent, ADOPT_ASK.replace('{0}', '600'));
  await page.click(page.askYes);
  const sent = page.sent('batch');
  assert.deepEqual(sent.map(request => request.body.cells.length), [500, 100]);
  assert.deepEqual(sent.map(request => request.body.reason), ['编码员取值一致，直接采纳', '编码员取值一致，直接采纳']);
  assert.notEqual(sent[0].requestId, sent[1].requestId, 'each request has its own number');
  assert.equal(page.status.textContent, '已采纳 600 格。');
});

test('the taking reads every page of the records that wait for a review, whatever the filter of the list says', async () => {
  const page = await openDesk({cells: waiting(rows(150)), batch: request => ({written: request.body.cells.length, cells: []})});
  await page.change(page.statusFilter, 'disagreement');
  await page.click(page.adoptButton);
  assert.equal(page.askText.textContent, ADOPT_ASK.replace('{0}', '150'));
  await page.click(page.askYes);
  assert.deepEqual(page.sent('cells').filter(request => request.path.includes('limit=100')).map(request => request.path),
    ['/api/tasks/T1/coding/review/cells?offset=0&limit=100',
      '/api/tasks/T1/coding/review/cells?offset=100&limit=100'], 'the whole queue, two pages, whatever the filter of the list says');
  assert.equal(page.sent('batch')[0].body.cells.length, 150);
  assert.equal(page.status.textContent, '已采纳 150 格。');
});

test('a cell a coder cleared since the last fetch is left alone by the taking', async () => {
  const page = await openDesk({cells: waiting({items: [TAKEN], total: 1}),
    snapshot: () => ({coders: NAMED, updated: 2, unchanged: 0, skipped: [], skipped_members: [],
      cleared: [{item_key: 'K1', field_key: 'design'}]}),
    batch: request => ({written: request.body.cells.length, cells: []})});
  await page.click(page.fetchButton);
  assert.deepEqual(page.sent('keys').map(request => request.path), ['/api/tasks/T1/coding/review/keys'], 'the fetch still reads one keys request');
  await page.click(page.adoptButton);
  assert.equal(page.askText.textContent, ADOPT_ASK.replace('{0}', '1'), 'only the cell nobody cleared is left to take');
  await page.click(page.askYes);
  assert.deepEqual(plain(page.sent('batch')[0].body.cells.map(cell => cell.field_key)), ['size']);
});

test('the cells alike are taken from a record the coders disagree on in another cell, and from a record they changed after its review; those cells are not touched', async () => {
  /* A record whose state is "disagreement" because of one cell, and one whose state is "changed
     after review"; each holds cells every coder filled alike and nobody reviewed. */
  const MIXED = ITEM('K9', [AGREE('design', 'Cohort', [701, 702]),
    FIELD('size', {status: 'disagreement', raters: [SEEN(12, 703, 120), SEEN(15, 704, 80)]}),
    AGREE('notes', 'ok', [705, 706])], {status: 'disagreement'});
  const CHANGED = ITEM('K8', [AGREE('design', 'RCT', [711, 712]),
    FIELD('notes', {status: 'stale', raters: [SEEN(12, 713, 'new'), SEEN(15, 714, 'new')],
      consensus: RESULT('old', 'Before the change.', [1, 2])})], {status: 'stale'});
  const page = await openDesk({cells: waiting({items: [MIXED, CHANGED], total: 2}),
    batch: request => ({written: request.body.cells.length, cells: []})});
  await page.click(page.adoptButton);
  assert.equal(page.askText.textContent, ADOPT_ASK.replace('{0}', '3'), 'three cells alike, from two records that are not "waiting for a review" as a whole');
  await page.click(page.askYes);
  assert.deepEqual(plain(page.sent('batch')[0].body.cells.map(cell => [cell.item_key, cell.field_key, cell.value])),
    [['K9', 'design', 'Cohort'], ['K9', 'notes', 'ok'], ['K8', 'design', 'RCT']], 'the cells alike, and neither cell the coders differ on nor the one already reviewed');
});

test('a request that is refused stops the taking there: the progress was told, the list is read again, what was written is said, and asking again goes on from what is left', async () => {
  const many = ITEM('M1', Array.from({length: 600}, (_, at) => AGREE('f' + at, 'same', [700 + at, 1700 + at])));
  const written = new Set();
  let requests = 0;
  let release = null;
  const page = await openDesk({
    cells: waiting({get items() {
      return [ITEM('M1', many.fields.map((field, at) => written.has(at)
        ? {...field, status: 'consensus', consensus: RESULT('same', '编码员取值一致，直接采纳', field.raters.map(one => one.record_id))} : field))];
    }, total: 1}),
    batch: request => {
      requests += 1;
      if (requests === 2) return Promise.reject(Object.assign(new Error('A coder changed a cell'), {status: 409}));
      request.body.cells.forEach(cell => written.add(Number(cell.field_key.slice(1))));
      return {written: request.body.cells.length, cells: []};
    },
    hold: {batch: request => request.body.cells.length === 500 ? new Promise(resolve => { release = resolve; }) : null},
  });
  await page.click(page.adoptButton);
  await page.click(page.askYes);
  assert.equal(page.status.textContent, '正在采纳（0 / 600）…', 'the progress is told while the first request is on its way');
  assert.equal(page.adoptButton.disabled, true, 'the button waits');
  assert.equal(page.fetchButton.disabled, true, 'and so does the fetch');
  release();
  await flush();
  assert.equal(page.status.textContent, '批量采纳未完成（A coder changed a cell）。重试时仅处理剩余单元格。 已采纳 500 格。');
  assert.equal(page.adoptButton.disabled, false);
  assert.equal(page.sent('cells').at(-1).path, '/api/tasks/T1/coding/review/cells?offset=0&limit=50', 'the list is read again after the refusal');
  /* Asking again reads the cells anew: the 500 that were written are reviewed now. */
  await page.click(page.adoptButton);
  assert.equal(page.askText.textContent, ADOPT_ASK.replace('{0}', '100'));
  await page.click(page.askYes);
  assert.deepEqual(page.sent('batch').map(request => request.body.cells.length), [500, 100, 100]);
  assert.equal(page.status.textContent, '已采纳 100 格。');
});

test('when nothing can be taken it says so, asks nothing and writes nothing', async () => {
  const page = await openDesk();
  await page.click(page.adoptButton);
  assert.equal(page.askDialog.open, false);
  assert.equal(page.status.textContent, '暂无可批量采纳的编码值。');
  assert.deepEqual(page.sent('batch'), []);
});

test('a refusal of the right to write while cells are taken makes the desk read-only', async () => {
  const page = await openDesk({cells: waiting({items: [TAKEN], total: 1}),
    failures: {batch: Object.assign(new Error('Forbidden'), {status: 403})}});
  await page.click(page.adoptButton);
  await page.click(page.askYes);
  assert.equal(page.status.textContent, NO_ACCESS);
  assert.equal(page.adoptButton.hidden, true);
  assert.equal(page.freezeButton.hidden, true);
});

test('the one who may only read has neither the button that takes every cell nor the one that freezes, and the keys change nothing', async () => {
  const page = await openDesk({verdict: OWNER});
  assert.equal(page.adoptButton.hidden, true);
  assert.equal(page.freezeButton.hidden, true);
  await pickCell(page, 0);
  await page.key(page.dialog, '1');
  await page.key(page.dialog, 'm');
  await page.key(page.dialog, 's');
  assert.equal(radios(page).length, 0, 'no choice appears by key');
  assert.equal(rationaleBox(page), null, 'no box to type in appears by key');
  await page.key(page.dialog, 'j');
  assert.equal(cellTitle(page), '核对：Report K1 · Sample size 第 2 / 4 格', 'moving by key is allowed: it writes nothing');
  assert.deepEqual(page.requests.filter(request => ['batch', 'consensus', 'latest', 'freeze'].includes(request.route)), []);
});

test('while a fetch is on its way the taking waits, and the other way round', async () => {
  const page = await openDesk({cells: waiting({items: [TAKEN], total: 1})});
  let release = null;
  page.hold.snapshot = () => new Promise(resolve => { release = resolve; });
  await page.click(page.fetchButton);
  assert.equal(page.adoptButton.disabled, true, 'no taking while the fetch runs');
  page.press(page.adoptButton);
  await flush();
  assert.equal(page.askDialog.open, false);
  assert.equal(page.sent('cells').length, 1, 'the queue is not read for the taking while the fetch runs');
  release();
  await flush();
  assert.equal(page.adoptButton.disabled, false);
  page.hold.batch = () => new Promise(resolve => { release = resolve; });
  await page.click(page.adoptButton);
  await page.click(page.askYes);
  assert.equal(page.fetchButton.disabled, true, 'no fetch while cells are being taken');
  release();
  await flush();
  assert.equal(page.fetchButton.disabled, false);
});

test('when a fetch stopped half way, the desk says so when it is opened again, and the fetch goes on from where it stopped', async () => {
  const page = await openDesk({cells: shelf(250)});
  page.failures.snapshot = request => request.body.item_keys[0] === 'K101' ? Object.assign(new Error('Busy.'), {status: 503}) : null;
  await page.click(page.fetchButton);
  assert.equal(page.status.textContent, '获取编码未完成（Busy.）。重试不会重复写入。');
  await page.click(page.close);
  await page.click(page.entry);
  assert.equal(page.status.textContent, '上次未能获取全部编码。点击「获取最新编码」继续。');
  page.failures.snapshot = null;
  await page.click(page.fetchButton);
  assert.equal(page.sent('cells').length, 3, 'the queue is not read again: the page of the list, three times (opened twice, once more when it is done)');
  assert.equal(page.sent('keys').length, 1, 'the keys were asked for once, before the first request');
  const sent = page.sent('snapshot');
  assert.deepEqual(sent.map(request => request.body.item_keys.length), [100, 100, 100, 50], 'the second batch is the one that was sent again');
  assert.equal(sent[2].requestId, sent[1].requestId, 'the request that failed keeps its number when it is sent again');
  assert.notEqual(sent[3].requestId, sent[2].requestId, 'the batch after it has its own');
  assert.equal(page.status.textContent, fetched(0, 0, 0), 'the result counts the batches of both runs, as the job kept them');
  assert.equal(page.active(), page.fetchButton, 'the focus comes back to the button that started the fetch');
  assert.doesNotMatch(page.status.textContent, /上次未能获取全部编码/, 'and the sentence of the fetch that stopped is gone');
});

test('the keys of the desk are told under it, and no other shortcut of the page sits on Alt and the same letter or figure', () => {
  const files = fs.readdirSync(path.join(root, 'custom_frontend')).filter(name => /\.(js|html)$/.test(name) && name !== 'coding_review.js');
  assert.ok(files.length > 10, 'the scripts of the page were looked at: ' + files.length);
  for (const name of files) {
    const text = fs.readFileSync(path.join(root, 'custom_frontend', name), 'utf8');
    const clashes = [...text.matchAll(/altKey\s*&&\s*[^;\n]{0,80}?\bkey\s*===?\s*['"]([jkms1-9])['"]/gi)].map(match => match[1]);
    assert.deepEqual(clashes, [], name + ' has no shortcut on Alt and a key of the desk');
  }
});

test('the keys of the desk are told under it, and they work from the dialog only with Alt held down', async () => {
  const page = await openDesk();
  assert.equal(page.keysHint.textContent, '快捷键　Alt+J 下一格 · Alt+K 上一格 · Alt+1…9 采纳对应编码员的值 · Alt+M 手动修改 · Alt+S 保存并转到下一格');
  assert.equal(page.active(), page.title, 'the focus is on the title when the desk opens');
  await pickCell(page, 0);
  await page.type(rationaleBox(page), 'keep');
  for (const extra of [{altKey: false}, {altKey: true, ctrlKey: true}, {altKey: true, metaKey: true}, {altKey: true, isComposing: true}]) {
    const event = await page.key(page.dialog, 'j', extra);
    assert.equal(event.prevented, false);
  }
  assert.equal(cellTitle(page), '核对：Report K1 · Study design 第 1 / 4 格', 'without Alt alone the letter does nothing');
  assert.equal(page.askDialog.open, false);
});

test('Alt+J goes to the next cell and Alt+K to the previous one: through the fields of the record, then on to the next record', async () => {
  const page = await openDesk();
  await pickCell(page, 0);
  /* The first key comes with the focus on nothing in particular: the control that was clicked
     to pick the cell was drawn again and is gone. */
  await page.key(page.document.body, 'j');
  assert.equal(cellTitle(page), '核对：Report K1 · Sample size 第 2 / 4 格', 'the key is heard on the page, not only on a control of the desk');
  await page.key(page.dialog, 'k');
  assert.equal(cellTitle(page), '核对：Report K1 · Study design 第 1 / 4 格');
  const titles = [];
  for (let step = 0; step < 4; step += 1) {
    await page.key(page.dialog, 'j');
    titles.push(cellTitle(page));
  }
  assert.deepEqual(titles, ['核对：Report K1 · Sample size 第 2 / 4 格', '核对：Report K1 · Notes 第 3 / 4 格',
    '核对：Report K1 · Later 第 4 / 4 格', '核对：Report K2 · DESIGN 第 1 / 1 格']);
  assert.equal(page.active(), radios(page)[0], 'the focus is on the first choice of the cell the key went to');
  await page.key(page.dialog, 'k');
  assert.equal(cellTitle(page), '核对：Report K1 · Later 第 4 / 4 格');
  await page.key(page.dialog, 'j');
  assert.equal(cellTitle(page), '核对：Report K2 · DESIGN 第 1 / 1 格');
  await page.key(page.dialog, 'j');
  assert.equal(cellTitle(page), '核对：Report K2 · DESIGN 第 1 / 1 格', 'at the end of the last record the key stays');
});

test('a key that comes from the question lying over the desk is not a key of the desk', async () => {
  const page = await openDesk();
  await pickCell(page, 0);
  await page.type(rationaleBox(page), 'keep');
  page.escape(page.dialog);
  await flush();
  assert.equal(page.askDialog.open, true, 'the question lies over the desk');
  await page.key(page.askDialog, 'j');
  await page.key(page.askDialog, '1');
  assert.equal(cellTitle(page), '核对：Report K1 · Study design 第 1 / 4 格', 'the desk does not move from a key of the question');
  assert.equal(page.askDialog.open, true, 'and the question is not answered by the desk either');
});

test('Alt+J at the end of a page turns the list, and Alt+K from the first record of the new page turns it back', async () => {
  const page = await openDesk({cells: shelf(120)});
  await page.click(page.list.children[49].children[0]);
  await pickCell(page, 0);
  await page.key(page.dialog, 'j');
  assert.equal(page.detailHead.textContent, 'Report K51');
  assert.equal(page.range.textContent, '第 51–100 条，共 120 条');
  assert.equal(cellTitle(page), '核对：Report K51 · F1 第 1 / 1 格');
  await page.key(page.dialog, 'k');
  assert.equal(page.detailHead.textContent, 'Report K50');
  assert.equal(page.range.textContent, '第 1–50 条，共 120 条');
  assert.equal(cellTitle(page), '核对：Report K50 · F1 第 1 / 1 格');
});

test('what was typed stays with the record when a key moves to its next cell, as when a cell is picked with the mouse, and is gone when the move reaches another record', async () => {
  const page = await openDesk();
  await pickCell(page, 0);
  await page.type(rationaleBox(page), 'counted');
  await page.key(page.dialog, 'j');
  assert.equal(cellTitle(page), '核对：Report K1 · Sample size 第 2 / 4 格');
  assert.equal(rationaleBox(page).value, 'counted', 'the reason stays with the record');
  assert.equal(page.askDialog.open, false, 'moving by key asks nothing: only closing the desk asks');
  await page.key(page.dialog, 'j');
  await page.key(page.dialog, 'j');
  await page.key(page.dialog, 'j');
  assert.equal(cellTitle(page), '核对：Report K2 · DESIGN 第 1 / 1 格', 'the move reached the next record');
  assert.equal(rationaleBox(page).value, '', 'and the reason of the record before is gone, as it is when that record is clicked');
});

test('Alt and the number of a coder picks that coder’s value; Alt+M picks the manual box, empty, and puts the focus in it', async () => {
  const page = await openDesk();
  await pickCell(page, 0);
  assert.equal(radios(page)[0].checked, false, 'the coders differ: nothing is picked to begin with');
  await page.key(page.dialog, '2');
  assert.deepEqual(radios(page).map(control => control.checked), [false, true, false], 'the second coder’s value is picked');
  await page.key(page.dialog, '9');
  assert.deepEqual(radios(page).map(control => control.checked), [false, true, false], 'there is no ninth coder: nothing changes');
  await page.type(rationaleBox(page), 'second coder it is');
  await page.click(buttonNamed(page.review, '保存当前单元格'));
  assert.equal(page.sent('consensus')[0].body.value, 'Cohort', 'the value that was picked by key is the one saved');
  assert.equal(radios(page).length, 3, 'the cell stays on screen, reviewed');
  await page.key(page.dialog, 'm');
  const box = find(page.review, child => child.tag === 'select');
  assert.equal(box.value, '', 'the manual box is picked and empty');
  assert.equal(radios(page)[2].checked, true);
  assert.equal(page.active(), box, 'the focus is in it');
  await page.type(box, 'Cohort');
  await page.type(rationaleBox(page), 'typed by hand');
  await page.click(buttonNamed(page.review, '保存当前单元格'));
  assert.equal(page.sent('consensus')[1].body.value, 'Cohort', 'what was typed in the box is saved');
});

test('Alt+S saves the cell and goes to the next one, and the focus lands on its first choice; after a plain save it is on the first choice of the cell', async () => {
  const page = await openDesk();
  await pickCell(page, 0);
  await page.key(page.dialog, '1');
  await page.type(rationaleBox(page), 'first coder');
  await page.key(page.dialog, 's');
  const sent = page.sent('consensus');
  assert.equal(sent.length, 1);
  assert.equal(sent[0].body.value, 'RCT');
  assert.equal(sent[0].body.rationale, 'first coder');
  assert.equal(cellTitle(page), '核对：Report K1 · Sample size 第 2 / 4 格', 'the next cell that waits for a review');
  assert.equal(page.active(), radios(page)[0], 'the focus is on the first choice of the new cell');
  assert.equal(radios(page)[0].checked, true, 'the one coder’s value is the choice there');
  await page.type(rationaleBox(page), 'one coder');
  await page.click(buttonNamed(page.review, '保存当前单元格'));
  assert.equal(page.sent('consensus').length, 2);
  assert.equal(cellTitle(page), '核对：Report K1 · Sample size 第 2 / 4 格', 'a plain save stays on the cell');
  assert.equal(page.active(), radios(page)[0], 'and leaves the focus on its first choice, not on the button that was pressed');
});

test('while a cell is being saved the keys wait: Alt+S twice sends once', async () => {
  const page = await openDesk();
  await pickCell(page, 0);
  await page.key(page.dialog, '1');
  await page.type(rationaleBox(page), 'once');
  let release = null;
  page.hold.consensus = () => new Promise(resolve => { release = resolve; });
  await page.key(page.dialog, 's');
  await page.key(page.dialog, 's');
  assert.equal(page.sent('consensus').length, 1);
  release();
  await flush();
  assert.equal(page.sent('consensus').length, 1);
  assert.equal(page.status.textContent, SAVED);
});

test('Esc with a reason typed asks before the desk closes; without a reason it closes at once, and the close button asks the same', async () => {
  const page = await openDesk();
  assert.equal(page.escape(page.dialog).prevented, false, 'nothing typed: Esc is left to the dialog');
  await pickCell(page, 0);
  await page.type(rationaleBox(page), 'not yet');
  assert.equal(page.escape(page.dialog).prevented, true, 'something typed: Esc is held back');
  await flush();
  assert.equal(page.askDialog.open, true);
  assert.equal(page.askText.textContent, '理由尚未保存。关闭核对台后，未保存的理由将丢失。');
  assert.equal(page.askYes.textContent, '放弃保存并关闭');
  await page.click(page.askNo);
  assert.equal(page.dialog.open, true, 'declining keeps the desk and what was typed');
  assert.equal(rationaleBox(page).value, 'not yet');
  page.escape(page.dialog);
  await flush();
  await page.click(page.askYes);
  assert.equal(page.dialog.open, false, 'accepting closes the desk');
  await page.click(page.entry);
  await pickCell(page, 0);
  await page.type(rationaleBox(page), 'again');
  await page.click(page.close);
  assert.equal(page.askDialog.open, true, 'the close button asks the same');
  await page.click(page.askYes);
  assert.equal(page.dialog.open, false);
  await page.click(page.entry);
  await page.click(page.close);
  assert.equal(page.dialog.open, false, 'with nothing typed the button closes at once');
  assert.equal(page.askDialog.open, false);
});

test('the word that a question closed arrives a step late: it does not end the question asked again in between, and the way chosen does end it', async () => {
  const page = await openDesk();
  page.askDialog.lateClose = true;
  await pickCell(page, 0);
  await page.type(rationaleBox(page), 'keep');
  /* Esc asks; its safe way is taken by Enter at once, and before the word of that closing arrives
     Esc asks again (as a key pressed twice in quick succession does). */
  page.escape(page.dialog);
  page.press(page.askNo);
  page.escape(page.dialog);
  await flush();
  assert.equal(page.askDialog.open, true, 'the question is open again');
  await page.click(page.askYes);
  assert.equal(page.askDialog.open, false);
  assert.equal(page.dialog.open, false, 'the way that was chosen closes the desk');
});

/* A list of versions that answers like the server does: only the versions of the name asked for, the
   oldest first, the page that starts at ``offset`` with ``limit`` rows, and the number of versions of
   that name. Without a name it is the list of every version, ordered by name as the server orders it.
   ``rows`` is a function: what exists may change between two reads. */
function versionList(rows) {
  return request => {
    const url = new URL('http://server' + request.path);
    const name = url.searchParams.get('name');
    const offset = Number(url.searchParams.get('offset')) || 0;
    const limit = Number(url.searchParams.get('limit')) || 50;
    const ofName = rows().filter(row => name === null || row.name === name)
      .sort((one, other) => (name === null && one.name !== other.name ? (one.name < other.name ? -1 : 1) : one.version - other.version));
    return {freezes: ofName.slice(offset, offset + limit), total: ofName.length};
  };
}

test('the freeze dialog opens from the desk: it asks for the counts, says what goes into the version and what does not, warns about the cells coders changed since, and wants a name', async () => {
  const page = await openDesk({cells: frozenQueue(), latest: () => ({total_cells: 3, cells: REVIEWED})});
  assert.equal(page.freezeButton.textContent, '冻结当前版本…');
  await page.click(page.freezeButton);
  assert.equal(page.freezeDialog.open, true);
  assert.equal(page.sent('latest')[0].path, '/api/tasks/T1/coding/review/latest-consensus');
  assert.ok(page.calls.includes('/api/tasks/T1/coding/review/cells?offset=0&limit=1'), 'the records are counted without the filter of the list');
  assert.deepEqual(page.sent('freezes'), [], 'the versions are not read to open the dialog');
  assert.equal(page.freezeCounts.textContent, FREEZE_COUNTS);
  assert.equal(page.freezeWarning.hidden, false);
  assert.equal(page.freezeWarning.textContent, FREEZE_STALE);
  assert.equal(page.freezeDialog.children[6].textContent, '冻结后无法修改或删除。');
  assert.equal(page.freezeDialog.children[3].textContent, '使用相同名称再次冻结时，系统会在该名称下创建新版本。');
  assert.equal(page.freezeSend.textContent, '冻结');
  assert.equal(page.freezeSend.disabled, false);
  assert.equal(page.freezeStatus.textContent, '');
  assert.equal(page.freezeName.value, '');
  assert.equal(page.active(), page.freezeName, 'the focus is in the box of the name');
  await page.click(page.freezeSend);
  assert.equal(page.freezeStatus.textContent, '请输入版本名称。');
  assert.deepEqual(page.sent('freeze'), [], 'nothing is written without a name');
});

test('a name and a click write the version in one request, the name and the numbers of the reviewed cells; then the desk says which version it is; the versions of that name are counted once before the request', async () => {
  const page = await openDesk({cells: frozenQueue(), latest: () => ({total_cells: 3, cells: REVIEWED}),
    freeze: () => ({id: 7, name: 'First pass', version: 1, previous_freeze_id: null})});
  await page.click(page.freezeButton);
  await page.type(page.freezeName, '  First pass ');
  await page.click(page.freezeSend);
  const sent = page.sent('freeze');
  assert.equal(sent.length, 1);
  assert.equal(sent[0].method, 'POST');
  assert.equal(sent[0].path, '/api/tasks/T1/coding/freezes');
  assert.deepEqual(plain(sent[0].body), {name: 'First pass', consensus_ids: [11, 12, 13]});
  assert.deepEqual(page.sent('freezes').map(request => request.path), ['/api/tasks/T1/coding/freezes?name=First%20pass&offset=0&limit=1'],
    'the versions of that name are counted before the request, one row is enough; the list of every version is not read');
  assert.equal(page.freezeDialog.open, false);
  assert.equal(page.status.textContent, '已冻结：First pass · 第 1 版。');
});

test('without any review result nothing can be frozen; with more cells than a version holds it says so; nothing is sent either way', async () => {
  const none = await openDesk({latest: () => ({total_cells: 0, cells: []})});
  await none.click(none.freezeButton);
  assert.equal(none.freezeSend.disabled, true);
  assert.equal(none.freezeStatus.textContent, '暂无核对结果，无法冻结。');
  await none.click(none.freezeSend);
  assert.deepEqual(none.sent('freeze'), []);
  const many = await openDesk({latest: () => ({total_cells: 10001, cells: []})});
  await many.click(many.freezeButton);
  assert.equal(many.freezeSend.disabled, true);
  assert.equal(many.freezeStatus.textContent, '一次最多冻结 10000 格，请先冻结一部分。');
});

test('when the answer of the freeze is lost, the versions of that name say whether it was written: the version that came after the ones counted before the request is the result', async () => {
  let rows = [{id: 7, name: 'Earlier', version: 2}];
  const page = await openDesk({cells: frozenQueue(), latest: () => ({total_cells: 3, cells: REVIEWED}),
    freezes: versionList(() => rows),
    freeze: () => {
      rows = [{id: 7, name: 'Earlier', version: 2}, {id: 9, name: 'Second', version: 1}];
      return Promise.reject(Object.assign(new Error('无法连接服务…'), {status: 0}));
    }});
  await page.click(page.freezeButton);
  await page.type(page.freezeName, 'Second');
  await page.click(page.freezeSend);
  assert.deepEqual(page.sent('freezes').map(request => request.path),
    ['/api/tasks/T1/coding/freezes?name=Second&offset=0&limit=1', '/api/tasks/T1/coding/freezes?name=Second&offset=0&limit=1'],
    'the versions of that name are counted before the request; after the lost answer the row after them is read');
  assert.equal(page.freezeDialog.open, false);
  assert.equal(page.status.textContent, '已冻结：Second · 第 1 版。');
});

test('when the answer of the freeze is lost and no version came after the ones counted before, the dialog says that it could not be confirmed; the same content sent again keeps its number and the count of its first attempt', async () => {
  let lost = true;
  let rows = [{id: 7, name: 'Earlier', version: 2}];
  const page = await openDesk({cells: frozenQueue(), latest: () => ({total_cells: 3, cells: REVIEWED}),
    freezes: versionList(() => rows),
    freeze: () => lost ? Promise.reject(Object.assign(new Error('无法连接服务…'), {status: 0})) : {id: 8, name: 'Third', version: 1}});
  await page.click(page.freezeButton);
  await page.type(page.freezeName, 'Third');
  await page.click(page.freezeSend);
  assert.equal(page.sent('freezes').length, 2);
  assert.equal(page.freezeDialog.open, true, 'the dialog stays: the outcome is not known');
  assert.equal(page.freezeStatus.textContent, FREEZE_UNCERTAIN);
  assert.equal(page.freezeSend.disabled, false);
  assert.equal(page.freezeSend.textContent, '冻结');
  assert.equal(page.freezeName.value, 'Third', 'the name stays for another try');
  lost = false;
  await page.click(page.freezeSend);
  const sent = page.sent('freeze');
  assert.equal(sent.length, 2);
  assert.equal(sent[1].requestId, sent[0].requestId, 'the same content keeps the number of its first attempt');
  assert.equal(page.sent('freezes').length, 2, 'and its count: the versions are not counted again for the same content');
  assert.equal(page.freezeDialog.open, false);
  assert.equal(page.status.textContent, '已冻结：Third · 第 1 版。');
});

/* The list of the versions is ordered by name, a hundred on a page. A new version is on the first page
   only when its name is among the first hundred rows: with more versions than that in the task it was
   looked for in vain, and a version that was written was said to be unconfirmed (found with 101 versions
   of one name by the independent review). The versions of one name are asked for instead. */
const manyVersions = (count, name) => Array.from({length: count}, (_, at) => ({id: at + 1, name, version: at + 1}));
for (const [where, before, name, written] of [
  ['after a hundred versions of the same name', manyVersions(101, 'Bulk'), 'Bulk', {id: 900, name: 'Bulk', version: 102}],
  ['between names that sort before and after its own', [...manyVersions(101, 'A first half'), ...manyVersions(100, 'Z last half')], 'M middle', {id: 901, name: 'M middle', version: 1}],
  ['after a hundred versions of other names', manyVersions(153, 'Other'), 'Later', {id: 902, name: 'Later', version: 1}],
]) {
  test(`when the answer of the freeze is lost, a new version that is not on the first page of the list is still told as written: ${where}`, async () => {
    let rows = before;
    const page = await openDesk({cells: frozenQueue(), latest: () => ({total_cells: 3, cells: REVIEWED}),
      freezes: versionList(() => rows),
      freeze: () => { rows = [...before, written]; return Promise.reject(Object.assign(new Error('无法连接服务…'), {status: 0})); }});
    await page.click(page.freezeButton);
    await page.type(page.freezeName, name);
    await page.click(page.freezeSend);
    assert.equal(page.freezeDialog.open, false, 'the desk knows that the version was written');
    assert.equal(page.status.textContent, `已冻结：${written.name} · 第 ${written.version} 版。`);
    /* Not a page of a hundred rows, and no page after page: the row after the versions counted before. */
    const count = before.filter(row => row.name === name).length;
    assert.deepEqual(page.sent('freezes').map(request => request.path),
      [`/api/tasks/T1/coding/freezes?name=${encodeURIComponent(name)}&offset=0&limit=1`,
        `/api/tasks/T1/coding/freezes?name=${encodeURIComponent(name)}&offset=${count}&limit=1`]);
  });
}

test('the reads of the versions after a lost answer do not grow with the number of versions: three versions and three hundred ask the same two reads', async () => {
  const shape = async count => {
    const rows = manyVersions(count, 'Bulk');
    const page = await openDesk({cells: frozenQueue(), latest: () => ({total_cells: 3, cells: REVIEWED}),
      freezes: versionList(() => rows),
      freeze: () => Promise.reject(Object.assign(new Error('无法连接服务…'), {status: 0}))});
    await page.click(page.freezeButton);
    await page.type(page.freezeName, 'Bulk');
    await page.click(page.freezeSend);
    assert.equal(page.freezeStatus.textContent, FREEZE_UNCERTAIN);
    /* The same reads, only the number of the versions counted differs. */
    return page.sent('freezes').map(request => request.path.replace(/offset=\d+/, 'offset=N'));
  };
  const three = await shape(3);
  const threeHundred = await shape(300);
  assert.equal(three.length, 2);
  assert.deepEqual(threeHundred, three);
});

test('when the versions of that name cannot be counted before the request, a lost answer cannot be confirmed: the version is still asked for, and nothing is read after it', async () => {
  const page = await openDesk({cells: frozenQueue(), latest: () => ({total_cells: 3, cells: REVIEWED}),
    failures: {freezes: Object.assign(new Error('The store is busy'), {status: 503})},
    freeze: () => Promise.reject(Object.assign(new Error('无法连接服务…'), {status: 0}))});
  await page.click(page.freezeButton);
  await page.type(page.freezeName, 'Fourth');
  await page.click(page.freezeSend);
  assert.equal(page.sent('freeze').length, 1, 'the version was asked for all the same');
  assert.equal(page.sent('freezes').length, 1, 'counted once, before the request; nothing is read after the lost answer');
  assert.equal(page.freezeDialog.open, true);
  assert.equal(page.freezeStatus.textContent, FREEZE_UNCERTAIN);
});

test('after a lost answer, other content counts the versions of its own name again', async () => {
  /* The first name has a version already and nothing is written; the second name has none and its
     version is written. A count kept from the first name would look for a row after one version of the
     second name, and there is none. */
  let rows = [{id: 7, name: 'Earlier', version: 2}];
  const page = await openDesk({cells: frozenQueue(), latest: () => ({total_cells: 3, cells: REVIEWED}),
    freezes: versionList(() => rows),
    freeze: request => {
      if (request.body.name === 'Fresh') rows = [...rows, {id: 9, name: 'Fresh', version: 1}];
      return Promise.reject(Object.assign(new Error('无法连接服务…'), {status: 0}));
    }});
  await page.click(page.freezeButton);
  await page.type(page.freezeName, 'Earlier');
  await page.click(page.freezeSend);
  assert.equal(page.freezeStatus.textContent, FREEZE_UNCERTAIN, 'nothing was written after the version that exists');
  await page.type(page.freezeName, 'Fresh');
  await page.click(page.freezeSend);
  assert.equal(page.freezeDialog.open, false);
  assert.equal(page.status.textContent, '已冻结：Fresh · 第 1 版。');
  assert.deepEqual(page.sent('freezes').map(request => request.path), [
    '/api/tasks/T1/coding/freezes?name=Earlier&offset=0&limit=1', '/api/tasks/T1/coding/freezes?name=Earlier&offset=1&limit=1',
    '/api/tasks/T1/coding/freezes?name=Fresh&offset=0&limit=1', '/api/tasks/T1/coding/freezes?name=Fresh&offset=0&limit=1']);
  assert.notEqual(page.sent('freeze')[1].requestId, page.sent('freeze')[0].requestId, 'other content has a number of its own');
});

test('a refusal of the freeze is told in the dialog and nothing more is read; a refusal of the right to write closes it and makes the desk read-only', async () => {
  const page = await openDesk({cells: frozenQueue(), latest: () => ({total_cells: 3, cells: REVIEWED}),
    freeze: () => Promise.reject(Object.assign(new Error('Name already used by a version that is open.'), {status: 409}))});
  await page.click(page.freezeButton);
  await page.type(page.freezeName, 'Again');
  await page.click(page.freezeSend);
  assert.equal(page.freezeDialog.open, true);
  assert.equal(page.freezeStatus.textContent, '冻结失败（Name already used by a version that is open.）。');
  assert.equal(page.sent('freezes').length, 1, 'the list of the versions is not read again for a refusal');
  assert.equal(page.freezeSend.disabled, false);
  const refused = await openDesk({latest: () => ({total_cells: 1, cells: [REVIEWED[0]]}),
    freeze: () => Promise.reject(Object.assign(new Error('Forbidden'), {status: 403}))});
  await refused.click(refused.freezeButton);
  await refused.type(refused.freezeName, 'No');
  await refused.click(refused.freezeSend);
  assert.equal(refused.freezeDialog.open, false);
  assert.equal(refused.status.textContent, NO_ACCESS);
  assert.equal(refused.freezeButton.hidden, true);
});

test('Esc and the buttons do not close the freeze dialog while the version is being written; the cancel button closes it otherwise and writes nothing', async () => {
  const page = await openDesk({cells: frozenQueue(), latest: () => ({total_cells: 3, cells: REVIEWED})});
  await page.click(page.freezeButton);
  await page.click(page.freezeDialog.children[7].children[0]);
  assert.equal(page.freezeDialog.open, false, 'cancelled before anything was sent');
  assert.deepEqual(page.sent('freeze'), []);
  await page.click(page.freezeButton);
  await page.type(page.freezeName, 'Fourth');
  let release = null;
  page.hold.freeze = () => new Promise(resolve => { release = resolve; });
  await page.click(page.freezeSend);
  assert.equal(page.freezeSend.textContent, '正在冻结，请勿关闭窗口。');
  assert.equal(page.freezeSend.disabled, true);
  assert.equal(page.freezeDialog.children[0].children[1].disabled, true, 'the close button waits');
  assert.equal(page.escape(page.freezeDialog).prevented, true, 'Esc is held back while the request is on its way');
  release();
  await flush();
  assert.equal(page.freezeDialog.open, false);
  assert.equal(page.freezeSend.textContent, '冻结');
  assert.equal(page.freezeSend.disabled, false);
});

test('when the task changes while a version is being written, both dialogs close and nothing more is read or written', async () => {
  const page = await openDesk({cells: frozenQueue(), latest: () => ({total_cells: 3, cells: REVIEWED})});
  await page.click(page.freezeButton);
  await page.type(page.freezeName, 'Fifth');
  let release = null;
  page.hold.freeze = () => new Promise(resolve => { release = resolve; });
  await page.click(page.freezeSend);
  const reads = page.sent('cells').length;
  assert.equal(page.sent('freeze').length, 1);
  page.S.task = {task_id: 'T2'};
  page.answers.verdict = CODER;
  await page.fire('reviewflow:task-context-changed');
  assert.equal(page.freezeDialog.open, false);
  assert.equal(page.dialog.open, false);
  release();
  await flush();
  assert.equal(page.sent('cells').length, reads, 'no list is read after the answer');
  assert.deepEqual(page.requests.filter(request => request.route !== 'access' && request.path.startsWith('/api/tasks/T2/')), []);
  assert.equal(page.freezeDialog.open, false);
});

/* ---------- the fourth part, first half: the search of the titles ---------- */

const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
/* The server's answer to a page of the list with a search: the records of the desk whose title
   holds the words, without regard to case; without words, all of them. */
const searched = (request, path) => {
  const words = (new URL('http://desk' + path).searchParams.get('q') || '').toLowerCase();
  const items = DESK.items.filter(item => !words || item.title.toLowerCase().includes(words));
  return {...PAGE_OF(items, items.length), limit: Number(new URL('http://desk' + path).searchParams.get('limit'))};
};

test('a search of the titles waits for a pause in the typing, then asks once with the words; the range counts what was found', async () => {
  const page = await openDesk({cells: searched});
  assert.equal(page.searchBox.attrs.placeholder, '搜索题名', 'the box says what it is for');
  assert.equal(page.searchBox.attrs['aria-label'], '搜索题名', 'and says so to the screen readers');
  await page.type(page.searchBox, 'Report K');
  await page.type(page.searchBox, 'Report K2');
  await pause(120);
  assert.equal(page.sent('cells').length, 1, 'nothing is asked while the typing goes on');
  await pause(320);
  assert.deepEqual(page.sent('cells').map(request => request.path),
    ['/api/tasks/T1/coding/review/cells?offset=0&limit=50', '/api/tasks/T1/coding/review/cells?offset=0&limit=50&q=Report+K2'],
    'one request, after the pause, with the words');
  assert.equal(page.range.textContent, '第 1–1 条，共 1 条', 'the range counts what was found');
  assert.equal(page.list.children.length, 1);
  assert.equal(page.detailHead.textContent, 'Report K2', 'the first of what was found is on screen');
});

test('the search goes with the state and the source, after them; words made of spaces only are no search', async () => {
  const page = await openDesk({cells: searched});
  await page.change(page.statusFilter, 'disagreement');
  await page.change(page.sourceFilter, 'src-a');
  await page.type(page.searchBox, '  report  ');
  await pause(360);
  assert.equal(page.sent('cells').at(-1).path, '/api/tasks/T1/coding/review/cells?offset=0&limit=50&status=disagreement&source_id=src-a&q=report',
    'the words are trimmed of their spaces and follow the filters');
  /* Turning a page of what was found asks with the words again. */
  await page.type(page.searchBox, 'eport');
  await pause(360);
  assert.equal(page.sent('cells').at(-1).path, '/api/tasks/T1/coding/review/cells?offset=0&limit=50&status=disagreement&source_id=src-a&q=eport');
  await page.type(page.searchBox, '   ');
  await pause(360);
  assert.equal(page.sent('cells').at(-1).path, '/api/tasks/T1/coding/review/cells?offset=0&limit=50&status=disagreement&source_id=src-a',
    'spaces only: the list is asked for as before, without q');
});

test('nothing found says so under the filters and shows no pager; the box keeps its words when the desk is drawn again and when the fetch is done', async () => {
  const page = await openDesk({cells: searched});
  await page.type(page.searchBox, 'nothing like this');
  await pause(360);
  assert.equal(page.status.textContent, '没有符合当前筛选条件的文献。', 'not "no report reached the coding stage": the words are what filters here');
  assert.equal(page.list.children.length, 0);
  assert.equal(page.listPane.children[1].hidden, true, 'no pager row');
  const box = page.searchBox;
  await page.fire('reviewflow:language-changed');
  assert.equal(page.searchBox, box, 'the box is not made again when the desk is drawn');
  assert.equal(page.searchBox.value, 'nothing like this', 'and keeps its words');
  await page.click(page.fetchButton);
  assert.equal(page.sent('cells').at(-1).path, '/api/tasks/T1/coding/review/cells?offset=0&limit=50&q=nothing+like+this', 'the fetch reads the list as it is searched');
  assert.equal(page.searchBox.value, 'nothing like this');
  assert.equal(page.status.textContent, fetched(0, 0, 0));
});

test('a page that comes back after a newer one was asked for is dropped', async () => {
  let release = null;
  const page = await openDesk({cells: searched});
  page.hold.cells = request => request.path.endsWith('q=old') ? new Promise(resolve => { release = resolve; }) : null;
  await page.type(page.searchBox, 'old');
  await pause(360);
  assert.equal(page.sent('cells').length, 2, 'the first search is on its way');
  await page.type(page.searchBox, 'Report K1');
  await pause(360);
  assert.equal(page.detailHead.textContent, 'Report K1', 'the newer search is on screen');
  release();
  await flush();
  assert.equal(page.detailHead.textContent, 'Report K1', 'the older answer, of a search that found nothing, does not overwrite it');
  assert.equal(page.list.children.length, 1);
});

test('a desk that opens again starts without a search, and a search that was still waiting is not asked for on a closed desk; Enter asks at once', async () => {
  const page = await openDesk({cells: searched, lang: 1});
  assert.equal(page.searchBox.attrs.placeholder, 'Search titles');
  await page.type(page.searchBox, 'Report K2');
  await page.click(page.close);
  await pause(360);
  assert.equal(page.sent('cells').length, 1, 'nothing is asked for a desk that is closed');
  await page.click(page.entry);
  assert.equal(page.searchBox.value, '', 'the box starts empty');
  assert.equal(page.sent('cells').at(-1).path, '/api/tasks/T1/coding/review/cells?offset=0&limit=50', 'and the list is not searched');
  await page.type(page.searchBox, 'Report K1');
  page.searchBox.dispatchEvent({type: 'keydown', key: 'Enter', preventDefault() {}});
  await flush();
  assert.equal(page.sent('cells').at(-1).path, '/api/tasks/T1/coding/review/cells?offset=0&limit=50&q=Report+K1', 'Enter asks at once, without the pause');
  await pause(360);
  assert.equal(page.sent('cells').length, 3, 'and not once more when the pause is over');
});

test('while an input method is still putting the words together nothing is looked for; the whole words are looked for after the pause, and the Enter that ends the composition does not ask at once', async () => {
  const page = await openDesk({cells: searched});
  page.searchBox.dispatchEvent({type: 'compositionstart'});
  for (const part of ['rep', 'repo', 'Report']) {
    page.searchBox.value = part;
    page.searchBox.dispatchEvent({type: 'input'});
    await pause(320);
  }
  assert.equal(page.sent('cells').length, 1, 'the half words are not looked for, however long the pause');
  page.searchBox.dispatchEvent({type: 'keydown', key: 'Enter', isComposing: true, preventDefault() {}});
  await flush();
  assert.equal(page.sent('cells').length, 1, 'the Enter that ends the composition does not ask at once');
  page.searchBox.value = 'Report K1';
  page.searchBox.dispatchEvent({type: 'compositionend'});
  page.searchBox.dispatchEvent({type: 'input'});
  await pause(360);
  assert.deepEqual(page.sent('cells').map(request => request.path),
    ['/api/tasks/T1/coding/review/cells?offset=0&limit=50', '/api/tasks/T1/coding/review/cells?offset=0&limit=50&q=Report+K1'],
    'one request, after the pause, with the whole words');
  assert.equal(page.detailHead.textContent, 'Report K1');
  /* Some browsers tell the end of the composition after their last input event, some before it. */
  const other = await openDesk({cells: searched});
  other.searchBox.dispatchEvent({type: 'compositionstart'});
  other.searchBox.value = 'Report K2';
  other.searchBox.dispatchEvent({type: 'input'});
  other.searchBox.dispatchEvent({type: 'compositionend'});
  await pause(360);
  assert.equal(other.sent('cells').at(-1).path, '/api/tasks/T1/coding/review/cells?offset=0&limit=50&q=Report+K2', 'looked for in that order too');
});

/* ---------- the fourth part, second half: the frozen versions ---------- */

/* The versions as the server lists them: by name, the oldest version of a name first. */
const VERSIONS = [
  {id: 1, name: 'Draft', version: 1, previous_freeze_id: null, frozen_by: 'u9', frozen_by_display: 'Boss',
    created_at: '2026-12-14T01:00:00.000Z', content_sha256: '111111aaaa', n_records: 10, n_items: 4, n_fields: 3},
  {id: 3, name: 'Draft', version: 2, previous_freeze_id: 1, frozen_by: 'u9', frozen_by_display: 'Boss',
    created_at: '2026-12-14T02:00:00.000Z', content_sha256: '333333bbbb', n_records: 12, n_items: 4, n_fields: 3},
  {id: 2, name: 'Final', version: 1, previous_freeze_id: null, frozen_by: 'u10', frozen_by_display: 'Ada',
    created_at: '2026-12-14T03:00:00.000Z', content_sha256: '222222cccc', n_records: 9, n_items: 3, n_fields: 3}];
/* A frozen cell: its value, its reason, and the field as it was defined when the result was written. */
const FROZEN = (item, field, name, value, rationale) => ({id: 100, item_key: item, field_key: field, version: 1, value, rationale,
  source: {page: 'coding_review', _reviewflow_field: {field_key: field, name}}, rater_record_ids: [501, 502],
  created_at: '2026-12-14T01:03:00.000Z'});
const FIRST = {id: 1, name: 'Draft', version: 1, previous_freeze_id: null, frozen_by: 'u9', created_at: '2026-12-14T01:00:00.000Z',
  content_sha256: '111111aaaa', records: [
    FROZEN('K1', 'design', 'Study design', 'Cohort', 'Both wrote the same.'),
    FROZEN('K1', 'arm', 'Arm', 'Treatment', 'Per protocol.'),
    FROZEN('K1', 'size', 'Sample', 120, 'Counted.'),
    FROZEN('K2', 'design', 'Study design', 'RCT', 'Second look.')]};
const SECOND = {...FIRST, id: 3, version: 2, previous_freeze_id: 1, content_sha256: '333333bbbb', records: FIRST.records.slice(0, 1)};
const SIDE = (id, name, version) => ({id, name, version, created_at: '2026-12-14T01:00:00.000Z', frozen_by: 'u9', frozen_by_display: 'Boss'});
const HALF = (value, rationale) => ({value, rationale, consensus_id: 100});
const DIFFERENCE = (item, field, change, base, head) => ({item_key: item, field_key: field, change, base, head});
const COMPARE = {base: SIDE(1, 'Draft', 1), head: SIDE(3, 'Draft', 2), same_chain: true,
  summary: {unchanged: 8, changed: 2, added: 1, removed: 1}, truncated: false, total_changes: 4, cells: [
    DIFFERENCE('K1', 'design', 'changed', HALF('Cohort', 'Both wrote the same.'), HALF('RCT', 'Checked again.')),
    DIFFERENCE('K1', 'arm', 'added', null, HALF('Control', 'New cell.')),
    DIFFERENCE('K2', 'design', 'removed', HALF('RCT', 'Second look.'), null),
    DIFFERENCE('K2', 'size', 'changed', HALF(6, 'First count.'), HALF(12, 'Counted twice.'))]};
const listedVersions = {freezes: () => ({freezes: VERSIONS, total: VERSIONS.length}), version: request => request.path.endsWith('/3') ? SECOND : FIRST};
const groupsOf = page => page.recordsTable.children.slice(1);
const rowButton = row => find(row, child => child.tag === 'button');
const versionRows = page => page.versionTable.children[1].children;
/* The rows of the differences: the body of the table (its head, when there is one, is the first child). */
const differences = page => find(page.compareTable, child => child.tag === 'tbody')?.children || [];
/* The names of the columns of the differences: null while there is no difference on show. */
const differenceHead = page => texts(find(page.compareTable, child => child.tag === 'thead')?.children[0] || {children: []});

test('the list of the frozen versions groups them by name with the newest first, marks the latest of each name, says which version superseded the others, and shows every number and word of a row as the server gave them', async () => {
  const page = await openDesk(listedVersions);
  assert.equal(page.recordsButton.textContent, '冻结记录', 'the way to the versions sits under the desk');
  await page.click(page.recordsButton);
  assert.equal(page.recordsDialog.open, true, 'the dialog opens over the desk');
  assert.equal(page.recordsTitle.textContent, '冻结记录');
  assert.equal(page.recordsClose.textContent, '关闭');
  assert.deepEqual(page.sent('freezes').map(request => request.path), ['/api/tasks/T1/coding/freezes?offset=0&limit=100'], 'the list is read once, a hundred at a time');
  assert.equal(page.recordsListView.hidden, false);
  assert.equal(page.versionView.hidden, true, 'only the list is on screen');
  assert.equal(page.compareView.hidden, true);
  assert.deepEqual(texts(headRow(page.recordsTable)), ['名称', '版本', '冻结人', '时间', '规模', '校验码']);
  const groups = groupsOf(page);
  assert.equal(groups.length, 2, 'one group for each name');
  assert.equal(groups[0].children.length, 2, 'both versions of the first name');
  assert.equal(groups[0].children[0].children.length, 6);
  assert.equal(groups[0].children[0].children[0].textContent, 'Draft', 'the name stands once, over its versions');
  assert.equal(groups[0].children[0].children[0].attrs.rowspan, '2');
  assert.equal(groups[0].children[1].children.length, 5, 'the versions after the first have no cell of the name');
  assert.equal(groups[0].children[0].children[1].textContent, '第 2 版 最新', 'the newest first, marked as the latest');
  assert.equal(groups[0].children[1].children[0].textContent, '第 1 版 已有第 2 版', 'an older version names the one that superseded it');
  assert.deepEqual(texts(groups[0].children[0]).slice(2), ['Boss', momentOf(VERSIONS[1].created_at), '4 篇 · 3 个字段 · 12 格', '333333…']);
  assert.deepEqual(texts(groups[0].children[1]).slice(1), ['Boss', momentOf(VERSIONS[0].created_at), '4 篇 · 3 个字段 · 10 格', '111111…']);
  assert.equal(groups[0].children[0].children[5].attrs.title, VERSIONS[1].content_sha256, 'the whole checksum is at hand');
  assert.deepEqual(texts(groups[1].children[0]).slice(1), ['第 1 版 最新', 'Ada', momentOf(VERSIONS[2].created_at), '3 篇 · 3 个字段 · 9 格', '222222…']);
  assert.equal(page.recordsStatus.textContent, '');
  assert.equal(page.active(), page.recordsTitle, 'the focus is on the title');
  assert.match(page.style, /@media\(max-width:700px\)\{\.rf-coding-review-versions th:last-child,\.rf-coding-review-versions td:last-child\{display:none\}\}/,
    'narrower than 700px the checksum column is not shown');
});

test('a list longer than a page is read to its last page before the versions are grouped and marked', async () => {
  const many = Array.from({length: 120}, (_, at) => ({...VERSIONS[at % 2], id: at + 1, name: 'Set ' + Math.floor(at / 2), version: at % 2 + 1}));
  const page = await openDesk({freezes: request => {
    const offset = Number(new URL('http://desk' + request.path).searchParams.get('offset'));
    return {freezes: many.slice(offset, offset + 100), total: many.length};
  }});
  await page.click(page.recordsButton);
  assert.deepEqual(page.sent('freezes').map(request => request.path),
    ['/api/tasks/T1/coding/freezes?offset=0&limit=100', '/api/tasks/T1/coding/freezes?offset=100&limit=100'], 'page after page');
  const rows = groupsOf(page).flatMap(group => group.children);
  assert.equal(groupsOf(page).length, 60, 'sixty names');
  assert.equal(rows.length, 120, 'and their hundred and twenty versions');
  assert.equal(all(page.recordsTable, child => child.tag === 'span' && child.textContent === '最新').length, 60, 'one latest mark for each name');
  assert.equal(all(page.recordsTable, child => child.tag === 'span' && child.textContent === '已有第 2 版').length, 60, 'every other version names the one that superseded it');
  assert.equal(rowButton(groupsOf(page)[59].children[0]).textContent, '第 2 版', 'the last page is the last group');
  assert.equal(groupsOf(page)[59].children[0].children[1].textContent, '第 2 版 最新', 'in that group too the newest is first and marked');
  assert.equal(groupsOf(page)[59].children[1].children[0].textContent, '第 1 版 已有第 2 版', 'and the older one names the version that superseded it');
});

test('a task without frozen versions says so, and a list that cannot be read says why', async () => {
  const page = await openDesk({freezes: () => ({freezes: [], total: 0})});
  await page.click(page.recordsButton);
  assert.equal(page.recordsTable.children.length, 1, 'the head of the list alone, without a row');
  assert.equal(page.recordsStatus.textContent, '暂无冻结记录。');
  const failed = await openDesk({failures: {freezes: new Error('The store is busy')}});
  await failed.click(failed.recordsButton);
  assert.equal(failed.recordsDialog.open, true, 'the dialog stays open');
  assert.equal(failed.recordsStatus.textContent, '无法读取核对台数据（The store is busy）。');
  const refused = await openDesk({failures: {freezes: Object.assign(new Error('Task access denied.'), {status: 403})}});
  await refused.click(refused.recordsButton);
  assert.equal(refused.recordsStatus.textContent, '仅裁决员和任务负责人可打开编码核对台。');
});

test('a version opens from its row: who froze it and when, how big it is and its checksum; then one report at a time with the value and the reason of every cell, a field renamed since with its old name in brackets; and the ways to the version before it and after it', async () => {
  const page = await openDesk(listedVersions);
  await page.click(page.recordsButton);
  await page.click(rowButton(groupsOf(page)[0].children[1]));
  assert.deepEqual(page.requests.slice(-3).map(request => request.path),
    ['/api/tasks/T1/coding/freezes/1', '/api/tasks/T1/coding/review/cells?offset=0&limit=1', '/api/tasks/T1/coding/review/keys'],
    'the version, the names the fields carry now, and the titles of the reports');
  assert.equal(page.recordsListView.hidden, true);
  assert.equal(page.versionView.hidden, false);
  assert.equal(page.compareView.hidden, true);
  assert.equal(page.recordsTitle.textContent, '冻结详情');
  assert.equal(page.versionHead.textContent, ['Draft · 第 1 版', 'Boss 冻结', momentOf(FIRST.created_at), '2 篇 · 3 个字段 · 4 格', '校验码 111111…'].join(' · '));
  assert.equal(page.versionHead.title, FIRST.content_sha256, 'the whole checksum is at hand');
  assert.deepEqual(texts(headRow(page.versionTable)), ['字段', '核对结果', '理由']);
  assert.equal(page.versionReportTitle.textContent, 'Report K1', 'the title of the report, from the queue');
  assert.deepEqual(texts(page.versionPicker), ['Report K1', 'Report K2']);
  assert.equal(page.versionPosition.textContent, '第 1 / 2 篇');
  assert.equal(page.previousReport.disabled, true);
  assert.equal(page.nextReport.disabled, false);
  assert.deepEqual(texts(versionRows(page)[0]), ['Study design', 'Cohort', 'Both wrote the same.']);
  assert.deepEqual(texts(versionRows(page)[1]), ['Arm', 'Treatment', 'Per protocol.'], 'a field the queue no longer has is named as it was frozen');
  assert.deepEqual(texts(versionRows(page)[2]), ['Sample size（冻结时的名称为“Sample”）', '120', 'Counted.'], 'a field renamed since carries its name of now and the one it had when frozen');
  await page.click(page.nextReport);
  assert.equal(page.versionReportTitle.textContent, 'Report K2');
  assert.equal(page.versionPicker.value, 'K2');
  assert.equal(page.versionPosition.textContent, '第 2 / 2 篇');
  assert.equal(page.nextReport.disabled, true);
  assert.deepEqual(texts(versionRows(page)[0]), ['Study design', 'RCT', 'Second look.']);
  assert.equal(page.sent('version').length, 1, 'turning a report reads nothing');
  await page.change(page.versionPicker, 'K1');
  assert.equal(page.versionReportTitle.textContent, 'Report K1', 'the picker goes to its report');
  /* The version before it and after it. */
  assert.equal(page.previousVersion.textContent, '上一版');
  assert.equal(page.previousVersion.hidden, true, 'the first version has none before it');
  assert.equal(page.nextVersion.hidden, false);
  await page.click(page.nextVersion);
  assert.equal(page.sent('version').at(-1).path, '/api/tasks/T1/coding/freezes/3');
  assert.equal(page.versionHead.textContent, ['Draft · 第 2 版', 'Boss 冻结', momentOf(VERSIONS[1].created_at), '1 篇 · 1 个字段 · 1 格', '校验码 333333…'].join(' · '));
  assert.equal(page.previousVersion.hidden, false);
  assert.equal(page.nextVersion.hidden, true);
  assert.equal(page.versionPickerRow.hidden, true, 'one report only: no picker');
  assert.equal(page.compareButton.textContent, '与其他版本对比');
  assert.equal(page.compareButton.disabled, false, 'two versions at least: the comparison can open');
});

test('the owner who may only read opens the versions as well, and their words follow the language of the page', async () => {
  const page = await openDesk({...listedVersions, verdict: OWNER, lang: 1});
  assert.equal(page.freezeButton.hidden, true, 'the owner may not freeze');
  assert.equal(page.recordsButton.hidden, false, 'but sees the versions that were frozen');
  await page.click(page.recordsButton);
  assert.equal(page.recordsTitle.textContent, 'Frozen versions');
  assert.deepEqual(texts(headRow(page.recordsTable)), ['Name', 'Version', 'Frozen by', 'Time', 'Size', 'Checksum']);
  assert.equal(groupsOf(page)[0].children[0].children[1].textContent, 'Version 2 Latest');
  assert.equal(groupsOf(page)[0].children[1].children[0].textContent, 'Version 1 Superseded by version 2');
  assert.equal(groupsOf(page)[0].children[0].children[4].textContent, '4 records · 3 fields · 12 cells');
  await page.click(rowButton(groupsOf(page)[0].children[1]));
  assert.equal(page.recordsTitle.textContent, 'Frozen version');
  assert.equal(page.versionHead.textContent, ['Draft · version 1', 'Frozen by Boss', momentOf(FIRST.created_at), '2 records · 3 fields · 4 cells', 'Checksum 111111…'].join(' · '));
  assert.deepEqual(texts(versionRows(page)[2]), ['Sample size (named “Sample” when frozen)', '120', 'Counted.']);
  assert.deepEqual(texts(versionRows(page)[0]), ['Study design', 'Cohort', 'Both wrote the same.'], 'a field whose name did not change carries no bracket');
  assert.deepEqual(texts(headRow(page.versionTable)), ['Field', 'Final value', 'Reason']);
  assert.equal(page.compareButton.textContent, 'Compare with another version');
  assert.equal(page.versionPosition.textContent, 'Record 1 of 2');
  const table = page.versionTable;
  await page.fire('reviewflow:language-changed');
  assert.equal(page.recordsDialog.open, true, 'the dialog stays open');
  assert.equal(page.versionTable, table, 'a change of language draws the view on screen again');
  assert.deepEqual(texts(versionRows(page)[2]), ['Sample size (named “Sample” when frozen)', '120', 'Counted.']);
});

test('the version on screen is compared with the one before it under the same name; the four numbers are told and every difference is listed with its two values; one kind only and a page at a time; a list the server cut says so with its true total', async () => {
  let answer = COMPARE;
  const page = await openDesk({...listedVersions, compare: request => answer});
  await page.click(page.recordsButton);
  await page.click(rowButton(groupsOf(page)[0].children[0]));
  assert.equal(page.sent('version')[0].path, '/api/tasks/T1/coding/freezes/3');
  await page.click(page.compareButton);
  assert.deepEqual(page.sent('compare').map(request => request.path), ['/api/tasks/T1/coding/freezes/compare?base=1&head=3'],
    'the earlier side is the version before it under the same name');
  assert.equal(page.recordsTitle.textContent, '与其他版本对比');
  assert.equal(page.versionView.hidden, true);
  assert.equal(page.compareView.hidden, false);
  assert.equal(page.compareBaseWrap.children[0].textContent, '旧版本');
  assert.equal(page.compareHeadWrap.children[0].textContent, '新版本');
  assert.equal(page.compareBase.value, '1');
  assert.equal(page.compareHead.value, '3');
  assert.deepEqual(texts(page.compareBase), ['Draft · 第 1 版', 'Draft · 第 2 版', 'Final · 第 1 版'], 'every version can be chosen, oldest first');
  assert.deepEqual(texts(page.compareHead), ['Draft · 第 1 版', 'Draft · 第 2 版', 'Final · 第 1 版']);
  assert.equal(page.compareSummary.textContent, '未变更 8 格 · 已修改 2 格 · 新增 1 格 · 已移除 1 格');
  assert.equal(page.compareNotice.hidden, true);
  assert.equal(page.compareNotice.textContent, '');
  assert.deepEqual(texts(page.compareKind), ['全部', '已修改', '新增', '已移除']);
  assert.deepEqual(texts(differences(page)[0]), ['已修改', 'Report K1 · Study design', 'Cohort', '→', 'RCT', 'Checked again.']);
  assert.deepEqual(texts(differences(page)[1]), ['新增', 'Report K1 · arm', '—', '→', 'Control', 'New cell.'], 'a field the queue no longer has is named by its key');
  assert.deepEqual(texts(differences(page)[2]), ['已移除', 'Report K2 · Study design', 'RCT', '→', '—', ''], 'a removed cell has no new value and no reason of its own');
  assert.deepEqual(texts(differences(page)[3]), ['已修改', 'Report K2 · Sample size', '6', '→', '12', 'Counted twice.'], 'the report by its title, the field by its name of now');
  assert.deepEqual(differenceHead(page), ['种类', '文献 · 字段', '旧值', '', '新值', '理由'],
    'a head names the columns: the kind, the report and the field, the old value, the new one and the reason (the arrow has no name)');
  assert.deepEqual(find(page.compareTable, child => child.tag === 'thead').children[0].children.map(cell => [cell.tag, cell.attrs?.scope ?? null]),
    [['th', 'col'], ['th', 'col'], ['th', 'col'], ['th', null], ['th', 'col'], ['th', 'col']], 'the cells of the head are heads of columns');
  assert.deepEqual(differences(page).map(row => row.children[5].attrs?.['data-label']), ['理由', '理由', '理由', '理由'],
    'the reason of every difference carries its word, which the card of a phone shows in front of it');
  assert.equal(page.comparePager.hidden, true, 'one page: no pager');
  assert.equal(page.recordsStatus.textContent, '');
  assert.match(page.style, /\.rf-coding-review-diff td:nth-child\(1\),\.rf-coding-review-diff td:nth-child\(n\+3\):nth-child\(-n\+5\)\{white-space:nowrap;overflow-wrap:normal\}/,
    'the kind and the two values of a difference are never broken in the middle');
  assert.match(page.style, /\.rf-coding-review-diff td:nth-child\(6\)\{overflow-wrap:normal\}/, 'the reason wraps at its spaces only');
  assert.match(page.style, /\.rf-coding-review-diff\{min-width:560px\}/, 'on a phone the table of the differences keeps the width it needs');
  assert.match(page.style, /@media\(max-width:700px\)\{\.rf-coding-review-diff\{min-width:0\}\.rf-coding-review-diff thead\{display:none\}\.rf-coding-review-diff tbody\{display:block\}\.rf-coding-review-diff tbody tr\{display:grid;grid-template-columns:minmax\(0,1fr\) auto minmax\(0,1fr\)/,
    'narrower than 700px a difference is a card of its own with the old value, the arrow and the new value on one line, and nothing scrolls sideways');
  assert.match(page.style, /\.rf-coding-review-diff td:nth-child\(-n\+2\),\.rf-coding-review-diff td:nth-child\(6\)\{grid-column:1\/-1\}/,
    'the kind, the report and the field, and the reason take the whole width of the card');
  assert.match(page.style, /\.rf-coding-review-diff td:nth-child\(6\)::before\{content:attr\(data-label\) " ";color:var\(--muted\)\}/,
    'the card says "reason" in front of the sentence');
  await page.change(page.compareKind, 'added');
  assert.equal(differences(page).length, 1);
  assert.deepEqual(texts(differences(page)[0]), ['新增', 'Report K1 · arm', '—', '→', 'Control', 'New cell.']);
  assert.equal(page.sent('compare').length, 1, 'the kind is chosen among the differences that came; nothing is asked again');
  await page.change(page.compareKind, '');
  assert.equal(differences(page).length, 4);
  /* Another version on the earlier side is compared with again. */
  answer = {...COMPARE, base: SIDE(2, 'Final', 1), same_chain: false};
  await page.change(page.compareBase, '2');
  assert.equal(page.sent('compare').at(-1).path, '/api/tasks/T1/coding/freezes/compare?base=2&head=3');
  assert.equal(page.compareSummary.textContent, '未变更 8 格 · 已修改 2 格 · 新增 1 格 · 已移除 1 格');
  /* The same version on both sides is not compared. */
  await page.change(page.compareBase, '3');
  assert.equal(page.sent('compare').length, 2, 'nothing is asked of two sides that are the same version');
  assert.equal(page.compareSummary.textContent, '');
  assert.equal(differences(page).length, 0, 'nothing is asked of two sides that are the same version');
  assert.equal(page.compareNotice.hidden, false);
  assert.equal(page.compareNotice.textContent, '所选版本相同。');
  /* Two versions that hold the same. */
  answer = {...COMPARE, summary: {unchanged: 12, changed: 0, added: 0, removed: 0}, cells: [], total_changes: 0};
  await page.change(page.compareBase, '1');
  assert.equal(page.compareSummary.textContent, '未变更 12 格 · 已修改 0 格 · 新增 0 格 · 已移除 0 格');
  assert.equal(page.compareNotice.textContent, '两个版本的内容完全一致。');
  assert.equal(differences(page).length, 0);
  assert.equal(page.comparePager.hidden, true);
  assert.equal(page.compareRange.textContent, '');
  /* A long list: fifty differences on a page; when the server cut its list, the true total is told. */
  const cells = Array.from({length: 2000}, (_, at) => DIFFERENCE('K1', 'f' + at, 'changed', HALF(at, 'One.'), HALF(at + 1, 'Two.')));
  answer = {...COMPARE, summary: {unchanged: 0, changed: 2300, added: 0, removed: 0}, cells, truncated: true, total_changes: 2300};
  await page.change(page.compareBase, '2');
  assert.equal(page.compareSummary.textContent, '未变更 0 格 · 已修改 2300 格 · 新增 0 格 · 已移除 0 格');
  assert.equal(page.compareNotice.textContent, '差异较多，仅显示前 2000 条（共 2300 条）。');
  assert.equal(differences(page).length, 50);
  assert.equal(page.compareRange.textContent, '第 1–50 条，共 2000 条');
  assert.equal(page.comparePager.hidden, false);
  assert.equal(page.comparePrevious.disabled, true);
  assert.equal(page.compareNext.disabled, false);
  await page.click(page.compareNext);
  assert.equal(page.compareRange.textContent, '第 51–100 条，共 2000 条');
  assert.deepEqual(texts(differences(page)[0]), ['已修改', 'Report K1 · f50', '50', '→', '51', 'Two.']);
  assert.equal(page.sent('compare').length, 4, 'turning a page reads nothing');
});

test('an answer of the comparison that comes back after a newer one was asked for is dropped; on a page read from right to left the arrow points the other way; when the task changes the dialog closes with the desk', async () => {
  let release = null;
  const page = await openDesk({...listedVersions,
    compare: request => request.path.includes('base=2')
      ? {...COMPARE, cells: [], total_changes: 0, summary: {unchanged: 99, changed: 0, added: 0, removed: 0}} : COMPARE,
    hold: {compare: request => request.path.includes('base=2') ? new Promise(resolve => { release = resolve; }) : null}});
  await page.click(page.recordsButton);
  await page.click(rowButton(groupsOf(page)[0].children[0]));
  await page.click(page.compareButton);
  assert.equal(differences(page).length, 4);
  await page.change(page.compareBase, '2');
  assert.equal(page.sent('compare').length, 2);
  assert.equal(page.recordsStatus.textContent, '正在载入…', 'the newer answer is waited for');
  await page.change(page.compareBase, '1');
  assert.equal(page.recordsStatus.textContent, '');
  release();
  await flush();
  assert.equal(page.compareSummary.textContent, '未变更 8 格 · 已修改 2 格 · 新增 1 格 · 已移除 1 格', 'the older answer does not overwrite the newer one');
  assert.equal(differences(page).length, 4);
  /* From right to left the old value stands on the right: the arrow points from it to the new one. */
  page.document.documentElement = {dir: 'rtl'};
  await page.change(page.compareKind, 'added');
  assert.deepEqual(texts(differences(page)[0]), ['新增', 'Report K1 · arm', '—', '←', 'Control', 'New cell.']);
  delete page.document.documentElement;
  /* The task on the page changes: the desk closes, and the dialog of the versions with it. */
  page.S.task = {task_id: 'T2'};
  await page.fire('reviewflow:task-context-changed');
  assert.equal(page.recordsDialog.open, false);
  assert.equal(page.dialog.open, false);
  assert.deepEqual(page.requests.filter(request => request.path.startsWith('/api/tasks/T2/') && request.route !== 'access'), [],
    'nothing of the versions is asked of the new task');
});

test('the question before every agreed cell is taken is headed by what it asks; the question before a typed reason is lost keeps the heading of the desk', async () => {
  const page = await openDesk({cells: waiting({items: [TAKEN], total: 1})});
  await page.click(page.adoptButton);
  assert.equal(page.askDialog.open, true);
  assert.equal(page.askTitle.textContent, '是否批量采纳所有编码员一致的编码值？');
  await page.click(page.askNo);
  await pickCell(page, 0);
  await page.type(rationaleBox(page), 'not yet');
  await page.escape(page.dialog);
  await flush();
  assert.equal(page.askTitle.textContent, '编码核对台', 'the other question still carries the heading of the desk');
  const english = await openDesk({cells: waiting({items: [TAKEN], total: 1}), lang: 1});
  await english.click(english.adoptButton);
  assert.equal(english.askTitle.textContent, 'Accept all matching cells?');
});

test('the Arabic of the desk has a row for every sentence of the desk, names the filter as feminine, and gives the range of the pager a row of its own', () => {
  const desk = read('coding_review_locale.js');
  const keys = desk.slice(desk.indexOf('rows=`') + 'rows=`'.length, desk.lastIndexOf('`.split(')).split('\n')
    .map(line => line.split('|')[0]).filter(Boolean);
  const arabic = read('arabic_locale.js');
  const missing = keys.flatMap(key => key.split(',')).filter(alias => !arabic.includes("'coding_review." + alias + "':"));
  assert.deepEqual(missing, [], 'every sentence of the desk is in the Arabic file');
  assert.ok(arabic.includes("'coding_review.empty': 'لا توجد تقارير تطابق هذه التصفية.'"), 'the filter is feminine: هذه التصفية');
  assert.equal(arabic.includes('هذا التصفية'), false, 'the masculine form is gone');
  assert.ok(arabic.includes("'coding_worklist.range': '{0}–{1} من {2}'"), 'the range of the pager speaks Arabic');
});

/* ---------- the analysis page: saving a synthesis with a frozen version ---------- */
/* Four versions of two names, the oldest first as the server lists them. */
const VERSION = (id, name, version, created_at) => ({id, name, version, created_at, content_sha256: 'abcdef1234567890',
  frozen_by_display: '张三', reports: 3, fields: 4, cells: 12});
const CITED = [VERSION(11, 'Final', 1, '2026-12-01T08:00:00'), VERSION(12, 'Final', 2, '2026-12-10T08:00:00'),
  VERSION(21, 'Pilot', 1, '2026-12-12T09:30:00'), VERSION(22, 'Pilot', 2, '2026-12-13T09:30:00')];
const LISTED = {freezes: CITED, total: 4};
/* The panel that saves a synthesis, as analysis_reproduction.js makes it: the explanation, then the
   save button, which saves through the page's anRunSynthesis. */
const savePanel = page => {
  const content = el('div', {class: 'analysis-r-content'});
  const save = el('button', {type: 'button', class: 'btn b-go', text: 'save',
    onclick: () => { save.disabled = true; return page.anRunSynthesis(true); }});
  content.append(el('p', {text: 'explanation'}), save);
  return {dialog: el('dialog', {class: 'analysis-r-dialog'}, el('h2', {id: 'analysis-r-title'}), content, el('div', {class: 'row'})),
    content, save};
};
/* The panel that shows a saved run: the facts of the run. */
const factsPanel = (rows = [['run', 'run-1'], ['studies', '4']]) => {
  const content = el('div', {class: 'analysis-r-content'});
  const facts = el('dl', {class: 'analysis-r-facts'}, ...rows.flatMap(([title, value]) => [el('dt', {text: title}), el('dd', {text: value})]));
  content.append(el('p', {class: 'hint'}), facts);
  return {dialog: el('dialog', {class: 'analysis-r-dialog'}, content), content, facts};
};
const citeBlockOf = content => content.children.find(child => child.classList.contains('rf-coding-review-cite'));
const citeParts = content => {
  const block = citeBlockOf(content);
  return block ? {block, select: block.children[0].children[1], note: block.children[2]} : {};
};
const optionsOf = select => select.children.filter(child => child.tag === 'option').map(child => child.attrs.value + '=' + child.textContent);
const choose = async (select, value) => { select.value = value; select.dispatchEvent({type: 'change'}); await flush(); };
/* The last two nodes of a list of facts, as a real page names a tag (``localName``) or a node of
   the fake page (``tag``). */
const lastFact = facts => plain(facts.children.slice(-2).map(node => [node.tag ?? node.localName, node.textContent, node.attrs.translate]));
/* Nodes as a real page has them: the tag sits in ``localName`` and there is no ``tag`` at all. */
const live = item => {
  for (const node of [item, ...all(item, () => true)]) {
    Object.defineProperty(node, 'localName', {value: node.tag, enumerable: false});
    delete node.tag;
  }
  return item;
};

test('saving a synthesis offers the frozen versions above the save button: "none", then the names by the version frozen last in each, the newest of a name first; the version frozen last of all is chosen to begin with', async () => {
  const page = await openPage({freezes: LISTED, synthesis: true});
  const panel = savePanel(page);
  assert.equal(await page.desk.dressReproduction(panel.dialog), true, 'the choice was added');
  const {block, select, note} = citeParts(panel.content);
  assert.deepEqual(plain(panel.content.children.map(child => child.tag + (child.className ? '.' + child.className : ''))),
    ['p', 'div.rf-coding-review-cite', 'button.btn b-go'], 'the choice sits between the explanation and the save button');
  assert.equal(panel.save.disabled, false, 'the save button can be used again');
  assert.equal(select.id, 'rf-coding-review-cite');
  assert.equal(block.children[0].children[0].textContent, '引用的编码冻结版本');
  assert.deepEqual(optionsOf(select), ['=不引用', '22=Pilot · 第 2 版 · 12-13 09:30', '21=Pilot · 第 1 版 · 12-12 09:30',
    '12=Final · 第 2 版 · 12-10 08:00', '11=Final · 第 1 版 · 12-01 08:00']);
  assert.equal(select.value, '22', 'the version frozen last of all is chosen to begin with');
  assert.equal(block.children[1].textContent, '本次分析仅将冻结版本记录为编码已定稿的凭证，计算结果不受影响。');
  assert.equal(note.attrs.role, 'note');
  assert.equal(note.hidden, true, 'nothing is said about the version chosen to begin with');
  assert.equal(note.textContent, '');
  assert.deepEqual(page.calls.map(call => call.split('/').pop()), ['access', 'freezes?offset=0&limit=100'],
    'the verdict and the versions are asked for once each');
  /* Dressing again adds nothing. */
  assert.equal(await page.desk.dressReproduction(panel.dialog), false);
  assert.equal(citeBlockOf(panel.content), block);
  /* The words are those of the interface. */
  const english = await openPage({freezes: LISTED, lang: 1});
  const other = savePanel(english);
  await english.desk.dressReproduction(other.dialog);
  const parts = citeParts(other.content);
  assert.equal(parts.block.children[0].children[0].textContent, 'Coding freeze cited');
  assert.deepEqual(optionsOf(parts.select), ['=None', '22=Pilot · version 2 · 12-13 09:30', '21=Pilot · version 1 · 12-12 09:30',
    '12=Final · version 2 · 12-10 08:00', '11=Final · version 1 · 12-01 08:00']);
  assert.equal(parts.block.children[1].textContent, 'The freeze is recorded as evidence that coding was final at that time; it does not change the calculation.');
  /* A version whose number is not the highest of its name is not chosen to begin with, even when
     it was frozen last of all: the newest version of a name is, the one frozen last of them. */
  const odd = await openPage({freezes: {freezes: [VERSION(31, 'Odd', 2, '2026-12-01T08:00:00'), VERSION(32, 'Odd', 1, '2026-12-20T08:00:00')], total: 2}});
  const strange = savePanel(odd);
  await odd.desk.dressReproduction(strange.dialog);
  const parts2 = citeParts(strange.content);
  assert.deepEqual(optionsOf(parts2.select), ['=不引用', '31=Odd · 第 2 版 · 12-01 08:00', '32=Odd · 第 1 版 · 12-20 08:00']);
  assert.equal(parts2.select.value, '31', 'the newest version of the name is chosen to begin with');
  assert.equal(parts2.note.hidden, true);
});

test('a version that is not the newest of its name says which one is newer; the newest one, and "none", say nothing', async () => {
  const page = await openPage({freezes: LISTED});
  const panel = savePanel(page);
  await page.desk.dressReproduction(panel.dialog);
  const {select, note} = citeParts(panel.content);
  await choose(select, '21');
  assert.equal(note.hidden, false);
  assert.equal(note.textContent, '该名称下已有更新版本（第 2 版）。');
  await choose(select, '11');
  assert.equal(note.hidden, false);
  assert.equal(note.textContent, '该名称下已有更新版本（第 2 版）。', 'the number is that of the newest version of the chosen one: its own name');
  await choose(select, '12');
  assert.equal(note.hidden, true, 'the newest of its name');
  assert.equal(note.textContent, '');
  await choose(select, '');
  assert.equal(note.hidden, true, '"none" cites nothing, so nothing is said');
  const english = await openPage({freezes: LISTED, lang: 1});
  const other = savePanel(english);
  await english.desk.dressReproduction(other.dialog);
  const parts = citeParts(other.content);
  await choose(parts.select, '11');
  assert.equal(parts.note.textContent, 'A newer version 2 exists for this name.');
});

test('the synthesis is saved with the number of the chosen version; "none", and a run that is not saved, go without one', async () => {
  const page = await openPage({freezes: LISTED, synthesis: true});
  const panel = savePanel(page);
  await page.desk.dressReproduction(panel.dialog);
  const {select} = citeParts(panel.content);
  await choose(select, '12');
  page.press(panel.save);
  await flush();
  assert.deepEqual(page.saves, [[true, 12]], 'the version chosen goes with the save, by its number');
  await choose(select, '');
  page.press(panel.save);
  await flush();
  assert.deepEqual(page.saves, [[true, 12], [true, null]], '"none" saves without a version');
  await page.anRunSynthesis();
  await page.anRunSynthesis(false);
  assert.deepEqual(page.saves.slice(-2), [[undefined, null], [false, null]], 'a run that is not saved is asked for as before');
  /* Without a choice (no version yet) the save is the one of the page: without a version. */
  const bare = await openPage({synthesis: true});
  const plainPanel = savePanel(bare);
  await bare.desk.dressReproduction(plainPanel.dialog);
  bare.press(plainPanel.save);
  await flush();
  assert.deepEqual(bare.saves, [[true, null]]);
});

test('no choice is added, and the save goes on as before, when the server does not let this account cite a version, when the task is not a team task, when there is no version, when the switch is off, or when the server refuses or fails', async () => {
  const cases = [
    ['the owner who is not an adjudicator', {verdict: OWNER}, ['access']],
    ['a personal task', {verdict: PERSONAL}, ['access']],
    ['no version yet', {freezes: {freezes: [], total: 0}}, ['access', 'freezes?offset=0&limit=100']],
    ['the access route refuses', {failures: {verdict: Object.assign(new Error('Task access denied.'), {status: 403})}}, ['access']],
    ['the versions cannot be read', {failures: {freezes: Object.assign(new Error('boom'), {status: 500})}}, ['access', 'freezes?offset=0&limit=100']],
  ];
  for (const [why, options, asked] of cases) {
    const page = await openPage(options);
    const panel = savePanel(page);
    assert.equal(await page.desk.dressReproduction(panel.dialog), false, why);
    assert.equal(citeBlockOf(panel.content), undefined, why);
    assert.equal(panel.save.disabled, false, why + ': the save button is usable');
    assert.equal(panel.content.children.length, 2, why + ': the panel is as it was');
    assert.deepEqual(page.calls.map(call => call.split('/').pop()), asked, why);
  }
  const off = await openPage();
  off.desk.setSwitch(false);
  const panel = savePanel(off);
  assert.equal(await off.desk.dressReproduction(panel.dialog), false, 'the switch is off');
  assert.equal(panel.save.disabled, false);
  assert.deepEqual(off.calls, [], 'nothing is asked while the switch is off');
  /* A panel whose save button has not come yet (the scope is not chosen), or no panel at all. */
  const page = await openPage({freezes: LISTED});
  const waiting = savePanel(page);
  waiting.save.remove();
  assert.equal(await page.desk.dressReproduction(waiting.dialog), false, 'nothing to wait for');
  assert.equal(await page.desk.dressReproduction(null), false);
  assert.deepEqual(page.calls, []);
});

test('the preview of a saved run ends with the frozen version it cites: taken from the answer the page itself got (read once more only when nothing was kept for the run on screen) — name, number and the moment it was frozen (the digest when the moment cannot be known); nothing without a version, or with the switch off', async () => {
  const cited = {run_id: 'run-9', provenance: {coding_freeze: {id: 12, name: 'Final', version: 2, content_sha256: 'abcdef123456'}}};
  const RUN = [['run', 'run-9'], ['studies', '4']];
  const ROW = [['dt', '引用的编码冻结版本', null], ['dd', 'Final · 第 2 版 · 12-10 08:00', 'no']];
  const PREVIEW = '/api/tasks/T1/analysis/runs/run-9/reproduction?language=r';
  /* The page read the preview of the run, as it does before it shows the facts, and the choice
     was made before: the row is there at once, and nothing more is asked for it. */
  const page = await openPage({reproduction: cited, freezes: LISTED, synthesis: true});
  await page.desk.dressReproduction(savePanel(page).dialog);
  await page.api(PREVIEW);
  const asked = page.calls.length;
  const panel = factsPanel(RUN);
  assert.equal(await page.desk.dressReproduction(panel.dialog), true, 'the row was added');
  assert.deepEqual(page.calls.slice(asked), [], 'the answer the page got is what the row is made of: nothing is read again');
  assert.deepEqual(lastFact(panel.facts), ROW);
  assert.equal(panel.facts.children.length, 6, 'the four facts of the run and the two of the version');
  assert.equal(await page.desk.dressReproduction(panel.dialog), false, 'dressing again adds no second row');
  assert.equal(page.calls.length, asked, 'and still nothing more');
  assert.deepEqual(plain(page.desk.looks()).slice(-2),
    ['the choice of 4 frozen versions was added above the save button', 'the run run-9 cites version 12: the row was added']);
  assert.deepEqual(plain(page.desk.faults()), []);
  /* Nothing was kept for the run on screen (a panel filled another way): the preview is read
     once for it — for that run, not for one whose answer came before. */
  const readAgain = page.calls.length;
  const again = factsPanel([['run', 'run-1'], ['studies', '4']]);
  assert.equal(await page.desk.dressReproduction(again.dialog), true);
  assert.deepEqual(page.calls.slice(readAgain), ['/api/tasks/T1/analysis/runs/run-1/reproduction?language=r'],
    'the preview of the run on screen is read, not the one read before');
  /* The moment is not in the preview. When the versions were not read for this page (a run opened
     from the history) they are read for the row: nothing is shown until they came, and a second look
     in the meantime adds nothing. */
  let release = null;
  const slow = await openPage({reproduction: cited, freezes: LISTED, hold: {freezes: () => new Promise(resolve => { release = resolve; })}});
  await slow.api(PREVIEW);
  const waiting = factsPanel(RUN);
  const pending = slow.desk.dressReproduction(waiting.dialog);
  await flush();
  assert.equal(waiting.facts.children.length, 4, 'no row while the versions are on their way');
  assert.equal(await slow.desk.dressReproduction(waiting.dialog), false, 'a second look in the meantime adds nothing');
  release();
  assert.equal(await pending, true);
  assert.deepEqual(lastFact(waiting.facts), ROW);
  /* A list that cannot be read leaves the digest; the panel says nothing about it, and what went
     wrong is kept where the page can read it. */
  const refused = await openPage({reproduction: cited, failures: {freezes: Object.assign(new Error('denied'), {status: 403})}});
  const digest = factsPanel(RUN);
  assert.equal(await refused.desk.dressReproduction(digest.dialog), true);
  assert.deepEqual(lastFact(digest.facts), [['dt', '引用的编码冻结版本', null], ['dd', 'Final · 第 2 版 · abcdef…', 'no']]);
  assert.deepEqual(refused.toasts, []);
  assert.deepEqual(plain(refused.desk.faults()), ['the versions could not be read for the moment of version 12: denied']);
  /* The panel went on to something else while the versions were on their way: no row is put anywhere. */
  let letGo = null;
  const gone = await openPage({reproduction: cited, freezes: LISTED, hold: {freezes: () => new Promise(resolve => { letGo = resolve; })}});
  const left = factsPanel(RUN);
  const late = gone.desk.dressReproduction(left.dialog);
  /* The run was read and the versions are on their way. */
  await flush();
  assert.equal(typeof letGo, 'function', 'the versions are asked for');
  left.facts.remove();
  letGo();
  assert.equal(await late, false);
  assert.equal(left.facts.children.length, 4);
  /* A run whose preview cannot be read: no row, nothing said, and what went wrong is kept. */
  const unreadable = await openPage({failures: {reproduction: Object.assign(new Error('lost'), {status: 500})}});
  const lost = factsPanel();
  assert.equal(await unreadable.desk.dressReproduction(lost.dialog), false);
  assert.equal(lost.facts.children.length, 4);
  assert.deepEqual(plain(unreadable.desk.faults()), ['the saved run run-1 could not be read for the frozen version it cites: lost']);
  assert.deepEqual(unreadable.toasts, []);
  /* A run that cites no version, and a panel while the switch is off, get no row (and the switch
     reads nothing). */
  const plainRun = await openPage({reproduction: {run_id: 'run-9', provenance: {}}});
  const nothing = factsPanel(RUN);
  assert.equal(await plainRun.desk.dressReproduction(nothing.dialog), false);
  assert.equal(nothing.facts.children.length, 4);
  assert.equal(plain(plainRun.desk.looks()).at(-1), 'the run run-9 cites no frozen version: no row');
  const page2 = await openPage({reproduction: cited, freezes: LISTED});
  page2.desk.setSwitch(false);
  const before = page2.calls.length;
  assert.equal(await page2.desk.dressReproduction(factsPanel(RUN).dialog), false);
  assert.equal(page2.calls.length, before, 'nothing is read while the switch is off');
  /* The row speaks the language of the interface. */
  const english = await openPage({reproduction: cited, freezes: LISTED, lang: 1});
  const other = factsPanel(RUN);
  await english.desk.dressReproduction(other.dialog);
  assert.deepEqual(lastFact(other.facts), [['dt', 'Coding freeze cited', null], ['dd', 'Final · version 2 · 12-10 08:00', 'no']]);
});

test('the panel is made of real elements, whose tag sits in localName and not in tag: the choice is added above the save button and the row of the version at the end of the facts', async () => {
  const cited = {run_id: 'run-1', provenance: {coding_freeze: {id: 22, name: 'Pilot', version: 2, content_sha256: 'abcdef123456'}}};
  const page = await openPage({reproduction: cited, freezes: LISTED, synthesis: true});
  const panel = savePanel(page);
  live(panel.dialog);
  assert.equal('tag' in panel.save, false, 'the nodes carry no tag of their own, as the elements of a real page');
  assert.equal(panel.save.localName, 'button');
  assert.equal(await page.desk.dressReproduction(panel.dialog), true, 'the choice was added on real elements');
  const {select, note} = citeParts(panel.content);
  assert.equal(select.value, '22');
  assert.equal(note.hidden, true);
  assert.equal(page.saves.length, 0);
  panel.save.listeners.click.forEach(handler => handler({currentTarget: panel.save}));
  await flush();
  assert.deepEqual(page.saves, [[true, 22]], 'the save on a real button takes the version chosen');
  const facts = factsPanel();
  live(facts.dialog);
  assert.equal(facts.facts.localName, 'dl');
  await page.api('/api/tasks/T1/analysis/runs/run-1/reproduction?language=r');
  const asked = page.calls.length;
  assert.equal(await page.desk.dressReproduction(facts.dialog), true, 'the row was added on real elements');
  assert.deepEqual(page.calls.slice(asked), [], 'from the answer the page got; nothing is read again');
  assert.deepEqual(lastFact(facts.facts), [['dt', '引用的编码冻结版本', null], ['dd', 'Pilot · 第 2 版 · 12-13 09:30', 'no']]);
  assert.equal(await page.desk.dressReproduction(facts.dialog), false, 'a second look adds no second row');
  assert.equal(facts.facts.children.length, 6);
  /* A real panel of the history (a list of runs, no facts and no save button) is left alone. */
  const history = live(el('dialog', {class: 'analysis-r-dialog'}, el('div', {class: 'analysis-r-content'}, el('ul', {}, el('li', {}, el('strong', {text: 'run-1'}))))));
  assert.equal(await page.desk.dressReproduction(history), false);
  assert.deepEqual(plain(page.desk.faults()), []);
});

test('the request helper of the page is wrapped for what a preview says about the cited version only: every call goes out once with what it carried and every answer comes back as it came; the saving of a synthesis passes through the desk too', async () => {
  const cited = {run_id: 'run-9', provenance: {coding_freeze: {id: 12, name: 'Final', version: 2}}};
  const page = await openPage({cells: DESK, reproduction: cited, synthesis: true});
  const cells = await page.api('/api/tasks/T1/coding/review/cells?offset=0&limit=50');
  assert.equal(cells.total, DESK.total, 'the answer of another route comes back as it is');
  const preview = await page.api('/api/tasks/T1/analysis/runs/run-9/reproduction?language=r');
  assert.equal(preview, cited, 'the preview comes back as it is, the very answer');
  const options = {method: 'POST', body: {measure: 'MD', effect_refs: [{result_id: 7}]}};
  assert.equal(await page.api('/api/tasks/T1/analysis/dependent-gls/runs', options), null, 'a call the page makes itself comes back as it came');
  const sent = page.sent('other').at(-1);
  assert.equal(sent.method, 'POST');
  assert.deepEqual(sent.body, {measure: 'MD', effect_refs: [{result_id: 7}]}, 'with the body the page made, untouched');
  assert.equal(page.calls.length, 3, 'each call goes out once');
  await page.anRunSynthesis();
  await page.anRunSynthesis(false);
  await page.anRunSynthesis(true);
  assert.deepEqual(page.saves, [[undefined, null], [false, null], [true, null]],
    'every call to save a synthesis reaches the page, with a version or nothing as its second argument');
});

test('what goes wrong while a panel of the analysis is dressed is kept where the page can read it, and nothing is said to the user', async () => {
  const page = await openPage({failures: {verdict: Object.assign(new Error('boom'), {status: 500})}, synthesis: true});
  const panel = savePanel(page);
  assert.equal(await page.desk.dressReproduction(panel.dialog), false);
  assert.equal(panel.save.disabled, false, 'the save button is free again');
  assert.deepEqual(plain(page.desk.looks()), []);
  assert.deepEqual(plain(page.desk.faults()), ['the choice of a frozen version could not be made: boom']);
  assert.deepEqual(page.toasts, []);
  assert.equal(await page.desk.dressReproduction({children: []}), false, 'a node that is no panel');
  assert.equal(await page.desk.dressReproduction(null), false);
  assert.equal(plain(page.desk.faults()).length, 1, 'nothing else went wrong');
  /* Why there is no choice is kept too, for the one who looks. */
  const owner = await openPage({verdict: OWNER, synthesis: true});
  await owner.desk.dressReproduction(savePanel(owner).dialog);
  assert.deepEqual(plain(owner.desk.looks()), ['no choice: this account may not cite a frozen version here']);
  const bare = await openPage({synthesis: true});
  await bare.desk.dressReproduction(savePanel(bare).dialog);
  assert.deepEqual(plain(bare.desk.looks()), ['no choice: the task has no frozen version']);
});

/* ---------- the shared mode of the coding worklist ---------- */
test('the shared mode of the coding worklist is offered to whom the desk opens, with the button that opens the desk and closes the worklist; not to a coder, not on a personal task, not to an account the server refuses, not while the verdict is unknown', async () => {
  const page = await openPage();
  let words = 0;
  page.document.addEventListener('reviewflow:coding-review-verdict', () => { words += 1; });
  page.S.page = 'bench';
  assert.equal(page.desk.sharedAllowed(), false, 'nothing is offered before the server said who this is');
  let closed = 0;
  const button = page.desk.worklistButton(() => { closed += 1; });
  assert.equal(page.desk.worklistButton(() => { closed += 1; }), button, 'the worklist gets this very button, whoever asks again');
  assert.equal(button.id, 'rf-coding-review-open');
  assert.equal(button.textContent, '打开核对台');
  assert.equal(button.parentElement, null, 'the worklist seats the button where it wants it');
  assert.equal(closed, 0, 'taking the button closes nothing');
  await enter(page);
  assert.equal(page.desk.sharedAllowed(), true, 'an adjudicator of a team task is offered the shared mode');
  assert.equal(page.desk.fromWorklist(), true, 'and the desk can be opened from the worklist');
  assert.equal(words, 1, 'the word that the verdict arrived goes out');
  await page.click(button);
  assert.equal(closed, 1, 'the worklist is closed');
  assert.equal(page.dialog.open, true, 'and the desk opens');
  for (const [verdict, why] of [[CODER, 'a coder'], [PERSONAL, 'a personal task']]) {
    const other = await openPage({verdict});
    other.S.page = 'bench';
    await enter(other);
    assert.equal(other.desk.sharedAllowed(), false, why);
    assert.equal(other.desk.fromWorklist(), false, why);
  }
  const refused = await openPage();
  refused.failures.verdict = Object.assign(new Error('Task access denied.'), {status: 403});
  refused.S.page = 'bench';
  await enter(refused);
  assert.equal(refused.desk.sharedAllowed(), false, 'an account the server refuses');
  const owner = await openPage({verdict: OWNER, lang: 1});
  owner.S.page = 'bench';
  await enter(owner);
  assert.equal(owner.desk.sharedAllowed(), true, 'the owner who only reads the desk is offered it too');
  assert.equal(owner.desk.worklistButton(() => {}).textContent, 'Open the coding review desk');
});

test('with the switch off, or on a server without the desk, the shared mode is as it was before the desk: offered, and the desk is not opened from a record', async () => {
  const off = await openPage();
  off.S.page = 'bench';
  off.desk.setSwitch(false);
  assert.equal(off.desk.sharedAllowed(), true, 'with the switch off');
  assert.equal(off.desk.fromWorklist(), false, 'but the desk cannot be opened from the worklist');
  assert.equal(await off.desk.openAt('K1'), false, 'the desk does not open');
  assert.equal(off.dialog.open, false);
  assert.deepEqual(off.calls, [], 'nothing is asked of the review routes');
  const notFound = () => Object.assign(new Error('Not Found'), {status: 404});
  const old = await openPage();
  old.failures.verdict = notFound();
  old.S.page = 'bench';
  await enter(old);
  assert.equal(old.entry.hidden, true, 'on a server without the desk its button is not shown, as before');
  assert.equal(old.desk.sharedAllowed(), true, 'the shared mode is offered there as before');
  assert.equal(old.desk.fromWorklist(), false, 'but the desk cannot be opened from it there');
  assert.equal(await old.desk.openAt('K1'), false, 'and the desk is not opened from it');
  assert.deepEqual(old.toasts, []);
  /* A refusal that comes after a "not found" is a refusal. */
  old.failures.verdict = Object.assign(new Error('Task access denied.'), {status: 403});
  await old.fire('reviewflow:task-context-changed');
  assert.equal(old.desk.sharedAllowed(), false, 'the "not found" is forgotten once the server says who this is');
  old.failures.verdict = notFound();
  await old.fire('reviewflow:task-context-changed');
  assert.equal(old.desk.sharedAllowed(), true, 'and remembered again when the route is not there');
});

test('the desk opened on a record of the coding queue turns to the page that holds the record and chooses it; when the desk does not open it says so', async () => {
  const page = await openPage({cells: shelf(120)});
  page.S.page = 'bench';
  assert.equal(await page.desk.openAt('K75'), true);
  assert.equal(page.dialog.open, true, 'the desk opens');
  assert.deepEqual(page.sent('cells').map(request => request.path), ['/api/tasks/T1/coding/review/cells?offset=0&limit=50',
    '/api/tasks/T1/coding/review/cells?offset=50&limit=50'], 'the page of the opening, then the page that holds the 75th record');
  assert.deepEqual(page.sent('keys').map(request => request.path), ['/api/tasks/T1/coding/review/keys']);
  assert.equal(page.statusFilter.value, '', 'without a filter');
  assert.equal(page.position.textContent, '第 75 / 120 篇');
  assert.equal(page.detailHead.textContent, 'Report K75', 'the record is the one on screen');
  assert.equal(await page.desk.openAt('K1'), false, 'the desk is open already: it did not open anew');
  await page.click(page.close);
  assert.equal(page.dialog.open, false);
  /* A record that is not in the queue: the desk opens on its first page, as it always does. */
  assert.equal(await page.desk.openAt('K999'), true);
  assert.equal(page.dialog.open, true);
  assert.ok(page.sent('cells').at(-1).path.endsWith('offset=0&limit=50'));
  await page.click(page.close);
  /* The queue cannot be read: the desk opens all the same, on its first page. */
  const blind = await openPage({cells: shelf(120), failures: {keys: Object.assign(new Error('boom'), {status: 500})}});
  blind.S.page = 'bench';
  assert.equal(await blind.desk.openAt('K75'), true);
  assert.equal(blind.dialog.open, true);
  /* Without the right to open it: false, and the sentence of the desk. */
  const coder = await openPage({cells: shelf(120), verdict: CODER});
  coder.S.page = 'bench';
  assert.equal(await coder.desk.openAt('K75'), false);
  assert.equal(coder.dialog.open, false);
  assert.deepEqual(coder.toasts, [[NO_ACCESS, 'warn']]);
  assert.deepEqual(coder.sent('cells'), [], 'no page is read for a desk that does not open');
});

/* ---------- the coding worklist: its shared mode ---------- */
/* Two records of the coding queue as the shared worklist lists them. */
const QUEUE = {offset: 0, total: 2, paused: false, items: [
  {zotero_key: 'K1', title: 'Report K1', status: 'pending_review', fields: []},
  {zotero_key: 'K2', title: 'Report K2', status: 'disagreement', fields: []}]};
const SHARED = 'coding=数据提取与编码|appraisal=偏倚风险评估|shared=团队编码核对（需权限）';
const PERSONAL_MODES = 'coding=数据提取与编码|appraisal=偏倚风险评估';
const modesOf = select => optionsOf(select).join('|');
const openWorklist = async page => {
  page.S.page = 'bench';
  await enter(page);
  await page.click(page.worklistTrigger);
  assert.equal(page.worklist.dialog.open, true, 'the worklist opens');
};
const rowNamed = (page, title) => find(page.worklist.rows, child => child.tag === 'button' && child.textContent === title);

test('the button of the worklist and the button of the desk are one group at the end of the save row: a narrow panel wraps them together, the desk button never alone', async () => {
  const page = await openPage({worklist: QUEUE});
  const group = page.worklistTrigger.parentElement;
  assert.equal(group.tag, 'span');
  assert.equal(group.className, 'rf-coding-elsewhere', 'the group is marked for the style sheet');
  const row = group.parentElement;
  assert.deepEqual(plain(row.children.slice(0, 2).map(item => item.id || item.tag)), ['cbNext', 'span'],
    'the group comes right after the "next" button, inside the row of the save bar');
  assert.deepEqual(plain(group.children.map(item => item.id)), ['rfCodingWorklist', 'rfCodingReviewEntry'],
    'the two ways elsewhere are the only ones in the group, the desk after the worklist');
  assert.equal(page.entry.parentElement, group);
  assert.equal(page.worklistTrigger.nextElementSibling, page.entry, 'the desk button follows the worklist button');
  assert.equal(page.worklistTrigger.className, 'btn b-out sm');
  assert.equal(page.entry.className, 'btn b-out sm', 'the button looks like the one next to it');
  /* Both still open what they open. */
  page.S.page = 'bench';
  await enter(page);
  assert.equal(page.entry.hidden, false);
  await page.click(page.worklistTrigger);
  assert.equal(page.worklist.dialog.open, true, 'the worklist opens');
  page.worklist.dialog.close();
  await page.click(page.entry);
  assert.equal(page.dialog.open, true, 'the desk opens');
});

test('the style sheet keeps the two ways elsewhere of the coding page as one piece that wraps as a whole and never runs past the row', () => {
  const css = read('workspace_layouts.css');
  const rule = css.split('\n').find(line => line.startsWith('.rf-coding-savebar .rf-coding-elsewhere{'));
  assert.ok(rule, 'the rule of the group is there');
  assert.match(rule, /display:inline-flex/, 'the two buttons sit side by side');
  assert.match(rule, /flex-wrap:wrap/, 'a phone narrower than the group wraps it inside, it does not run past the row');
  assert.match(rule, /max-width:100%/, 'the group is never wider than the row');
  assert.match(rule, /min-width:0/, 'the group may be made narrower');
  assert.doesNotMatch(rule, /flex:none|flex-shrink:0|white-space:nowrap/, 'the group is not kept at its whole width whatever the row');
  const words = css.split('\n').find(line => line.startsWith('.rf-coding-savebar .rf-coding-elsewhere .btn{'));
  assert.ok(words, 'the rule of the words of the two buttons is there');
  assert.match(words, /white-space:nowrap/, 'the name of a button is not broken in the middle');
  const phone = css.split('\n').find(line => /^@media\(max-width:760px\)\{\.rf-coding-savebar \.rf-coding-elsewhere\{display:contents\}\}$/.test(line));
  assert.ok(phone, 'a phone keeps its footer as it was: the group is not a box there');
  const html = fs.readFileSync(path.join(root, 'custom_frontend', 'index.html'), 'utf8').replace(/\r\n/g, '\n');
  assert.match(html, /\.\/workspace_layouts\.css\?v=\d{8}-[a-z0-9-]+/, 'the style sheet is loaded with a version token');
  assert.match(html, /\.\/coding_worklist\.js\?v=\d{8}-[a-z0-9-]+/, 'the worklist script is loaded with a version token');
});

test('the coding worklist offers its shared mode to whom the desk opens, seats the button of the desk in that mode, and a record clicked opens the desk on that record', async () => {
  const page = await openPage({worklist: QUEUE});
  assert.deepEqual(plain(page.worklistTrigger.parentElement.children.map(item => item.id)),
    ['rfCodingWorklist', 'rfCodingReviewEntry'], 'the desk puts its button after the worklist\'s, as before');
  assert.equal(page.worklist.openDesk.id, 'rf-coding-review-open', 'the button of the desk was seated when the desk said it is there');
  assert.deepEqual(page.worklist.order, ['h3', 'label', 'label', 'button.btn b-out sm', 'div', 'div.row'], 'under the two selects');
  await openWorklist(page);
  assert.equal(page.worklist.kind.value, 'coding', 'the worklist opens in the coding mode');
  assert.equal(modesOf(page.worklist.kind), SHARED, 'the adjudicator of a team task is offered the shared mode');
  assert.equal(page.worklist.openDesk.hidden, true, 'the button of the desk is not shown in the coding mode');
  assert.equal(page.worklist.openDesk.textContent, '打开核对台');
  assert.match(page.calls.at(-1), /^\/api\/tasks\/T1\/workspace-worklist\?workspace=coding&offset=0&limit=50$/, 'the coding mode asks for the personal list');
  /* The shared mode: the list is read as the shared one, and the button of the desk shows. */
  await page.change(page.worklist.kind, 'shared');
  assert.equal(modesOf(page.worklist.kind), SHARED, 'the choice keeps the mode it was put in');
  assert.equal(page.worklist.openDesk.hidden, false);
  assert.match(page.calls.at(-1), /workspace=coding&offset=0&limit=50&scope=shared$/, 'the shared mode asks for the shared list');
  assert.deepEqual(texts(page.worklist.rows).map(text => text.replace(/ · .*$/, '')), ['Report K1', 'Report K2'], 'the records are listed');
  /* A record clicked: the worklist closes and the desk opens on that record. */
  await page.click(rowNamed(page, 'Report K2'));
  assert.equal(page.worklist.dialog.open, false, 'the worklist is closed');
  assert.equal(page.dialog.open, true, 'the desk opens');
  assert.equal(page.detailHead.textContent, 'Report K2', 'on the record clicked');
  assert.deepEqual(page.rendered, [], 'the coding page is not redrawn behind it');
  /* The button of the desk: it closes the worklist and opens the desk. */
  await page.click(page.close);
  await page.click(page.worklistTrigger);
  await page.change(page.worklist.kind, 'shared');
  await page.click(page.worklist.openDesk);
  assert.equal(page.worklist.dialog.open, false);
  assert.equal(page.dialog.open, true);
  /* While the worklist is open in the shared mode the right goes (the server refuses): the mode
     falls back to the coding one and the list is read again. */
  await page.click(page.close);
  await page.click(page.worklistTrigger);
  await page.change(page.worklist.kind, 'shared');
  page.failures.verdict = Object.assign(new Error('Task access denied.'), {status: 403});
  const before = page.calls.length;
  await page.fire('reviewflow:task-context-changed');
  assert.equal(modesOf(page.worklist.kind), PERSONAL_MODES, 'the shared mode is no longer offered');
  assert.equal(page.worklist.kind.value, 'coding', 'the list falls back to the coding mode');
  assert.equal(page.worklist.openDesk.hidden, true);
  assert.deepEqual(page.calls.slice(before).map(call => call.split('/').pop()),
    ['access', 'workspace-worklist?workspace=coding&offset=0&limit=50'], 'the verdict, then the coding list');
  const english = await openPage({worklist: QUEUE, lang: 1});
  await openWorklist(english);
  assert.equal(modesOf(english.worklist.kind), SHARED.replace('数据提取与编码', 'Data extraction and coding').replace('偏倚风险评估', 'Risk of bias assessment').replace('团队编码核对（需权限）', 'Team coding review (authorized)'));
  assert.equal(english.worklist.openDesk.textContent, 'Open the coding review desk');
});

test('a coder, a personal task and an account the server refuses get neither the shared mode nor the button of the desk; with the switch off, or on a server without the desk, the shared mode is as before and a record opens as before', async () => {
  for (const [options, why] of [[{verdict: CODER}, 'a coder'], [{verdict: PERSONAL}, 'a personal task']]) {
    const page = await openPage({worklist: QUEUE, ...options});
    await openWorklist(page);
    assert.equal(modesOf(page.worklist.kind), PERSONAL_MODES, why);
    assert.equal(page.worklist.openDesk.hidden, true, why);
  }
  const refused = await openPage({worklist: QUEUE});
  refused.failures.verdict = Object.assign(new Error('Task access denied.'), {status: 403});
  await openWorklist(refused);
  assert.equal(modesOf(refused.worklist.kind), PERSONAL_MODES, 'an account the server refuses');
  /* The switch off: the option is there, as before the desk, and a record opens on the coding page. */
  const off = await openPage({worklist: QUEUE});
  off.desk.setSwitch(false);
  await openWorklist(off);
  assert.equal(modesOf(off.worklist.kind), SHARED, 'with the switch off the option is offered as before');
  await off.change(off.worklist.kind, 'shared');
  assert.equal(off.worklist.openDesk.hidden, true, 'the button of the desk is not shown while the desk cannot be opened');
  await off.click(rowNamed(off, 'Report K2'));
  assert.equal(off.worklist.dialog.open, false);
  assert.equal(off.dialog.open, false, 'the desk does not open while the switch is off');
  assert.deepEqual(off.rendered, [1], 'the record opens on the coding page, as before the desk');
  assert.equal(off.S.cbIdx, 1);
  /* A server without the desk ("not found" for its route): the same as before. */
  const old = await openPage({worklist: QUEUE});
  old.failures.verdict = Object.assign(new Error('Not Found'), {status: 404});
  await openWorklist(old);
  assert.equal(modesOf(old.worklist.kind), SHARED, 'on a server without the desk the option is offered as before');
  await old.change(old.worklist.kind, 'shared');
  assert.equal(old.worklist.openDesk.hidden, true, 'no button of the desk on a server without the desk');
  await old.click(rowNamed(old, 'Report K2'));
  assert.equal(old.worklist.dialog.open, false);
  assert.equal(old.dialog.open, false, 'the desk is not opened from it');
  assert.deepEqual(old.rendered, [1], 'the record opens on the coding page, as before the desk');
});

/* ---------- the analysis page: the two models that take effects with a design ---------- */
/* The panel that saves one of the two models (``model``), as analysis_complex_runs.js makes it:
   the note of the scope, the line of what is unavailable, the form — hidden until its effects are
   read, unless ``read`` says they are — whose last row holds the save button, and the line of the
   status. The save button makes the request of that script itself, through the request helper of
   the page; what the server said when it did not go is written in the status, as that script does.
   ``request`` is the very object that script hands to the helper. */
const modelPanel = (page, { model = 'dependent-gls', read = true } = {}) => {
  const request = { measure: 'MD', construct_confirmed: true, effect_refs: [{ result_id: 7, effect_version_id: 3 }] };
  const errors = [];
  const status = el('div', {role: 'status', class: 'analysis-run-status'});
  const save = el('button', {type: 'button', class: 'btn b-go', text: 'save',
    onclick: async () => {
      try { await page.api('/api/tasks/T1/analysis/' + model + '/runs', {method: 'POST', body: request}); }
      catch (error) { errors.push(error); status.textContent = error.message; }
    }});
  const row = el('div', {class: 'row'}, save);
  const form = el('fieldset', {class: 'analysis-run-form'}, el('ol', {class: 'analysis-run-effects'}, el('li')), el('p', {class: 'hint', text: 'order'}), row);
  form.hidden = !read;
  const content = el('div', {class: 'analysis-r-content'}, el('p', {class: 'hint', text: 'C · MD'}), el('p', {role: 'alert'}), form, status);
  const dialog = el('dialog', {class: 'analysis-r-dialog'}, el('h2', {id: 'analysis-complex-title'}), content, el('div', {class: 'row'}, el('button')));
  dialog.showModal();
  return {dialog, content, form, row, save, status, request, errors};
};
const shape = node => plain(node.children.map(child => (child.tag ?? child.localName) + (child.className ? '.' + child.className : '')));
const lastPost = page => plain(page.requests.at(-1));

test('the panel of one of the two models that take effects with a design gets the choice right above the row of its save button, once the form is shown: the version frozen last of all is chosen to begin with, and nothing is asked while the form is hidden', async () => {
  const page = await openPage({freezes: LISTED});
  /* The effects are not read yet: the form is hidden, nothing is asked. */
  const panel = modelPanel(page, {read: false});
  assert.equal(await page.desk.dressReproduction(panel.dialog), false, 'nothing is added to a form that is hidden');
  assert.deepEqual(page.calls, [], 'nothing is asked while the form is hidden');
  assert.equal(panel.save.disabled, false);
  /* The effects came: the form is shown, and the choice goes right above the row of the button. */
  panel.form.hidden = false;
  assert.equal(await page.desk.dressReproduction(panel.dialog), true, 'the choice was added');
  assert.deepEqual(shape(panel.form), ['ol.analysis-run-effects', 'p.hint', 'div.rf-coding-review-cite', 'div.row'],
    'the row of the save button is still the last one; the choice is right before it');
  const {block, select, note} = citeParts(panel.form);
  assert.equal(select.id, 'rf-coding-review-cite');
  assert.deepEqual(optionsOf(select), ['=不引用', '22=Pilot · 第 2 版 · 12-13 09:30', '21=Pilot · 第 1 版 · 12-12 09:30',
    '12=Final · 第 2 版 · 12-10 08:00', '11=Final · 第 1 版 · 12-01 08:00']);
  assert.equal(select.value, '22', 'the version frozen last of all is chosen to begin with');
  assert.equal(block.children[1].textContent, '本次分析仅将冻结版本记录为编码已定稿的凭证，计算结果不受影响。');
  assert.equal(note.hidden, true);
  assert.equal(panel.save.disabled, false, 'the save button can be used again');
  assert.deepEqual(page.calls.map(call => call.split('/').pop()), ['access', 'freezes?offset=0&limit=100'], 'asked for once each');
  assert.equal(await page.desk.dressReproduction(panel.dialog), false, 'dressing again adds nothing');
  assert.equal(shape(panel.form).filter(name => name === 'div.rf-coding-review-cite').length, 1);
  await choose(select, '21');
  assert.equal(note.textContent, '该名称下已有更新版本（第 2 版）。', 'a version that is not the newest of its name says so');
  /* The other model; and the words are those of the interface. */
  for (const [lang, model, title, none] of [[0, 'multilevel-reml', '引用的编码冻结版本', '=不引用'], [1, 'dependent-gls', 'Coding freeze cited', '=None'],
    [1, 'multilevel-reml', 'Coding freeze cited', '=None']]) {
    const other = await openPage({freezes: LISTED, lang});
    const made = modelPanel(other, {model});
    assert.equal(await other.desk.dressReproduction(made.dialog), true, model);
    const parts = citeParts(made.form);
    assert.equal(parts.block.children[0].children[0].textContent, title);
    assert.equal(optionsOf(parts.select)[0], none);
    assert.equal(parts.select.value, '22');
  }
  /* The panel is made of real elements, whose tag sits in localName and not in tag. */
  const real = await openPage({freezes: LISTED});
  const made = modelPanel(real);
  live(made.dialog);
  assert.equal('tag' in made.save, false);
  assert.equal(await real.desk.dressReproduction(made.dialog), true, 'the choice was added on real elements');
  assert.deepEqual(shape(made.form), ['ol.analysis-run-effects', 'p.hint', 'div.rf-coding-review-cite', 'div.row']);
  assert.equal(citeParts(made.form).select.value, '22');
  /* Nothing is added when the server does not let this account cite a version, when the task has
     no version, or with the switch off: the panel is as it was. */
  const owner = await openPage({verdict: OWNER, freezes: LISTED});
  const kept = modelPanel(owner);
  assert.equal(await owner.desk.dressReproduction(kept.dialog), false);
  assert.deepEqual(shape(kept.form), ['ol.analysis-run-effects', 'p.hint', 'div.row']);
  const bare = await openPage();
  bare.desk.setSwitch(false);
  const shut = modelPanel(bare);
  assert.equal(await bare.desk.dressReproduction(shut.dialog), false);
  assert.deepEqual(bare.calls, []);
  assert.deepEqual(plain(page.desk.faults()), []);
});

test('the request of the two models goes out with the number of the version chosen in their panel, as a copy that leaves the request of the other script untouched; "none", a panel that went, and any other request go without', async () => {
  const page = await openPage({freezes: LISTED});
  const panel = modelPanel(page);
  await page.desk.dressReproduction(panel.dialog);
  const {select} = citeParts(panel.form);
  await page.click(panel.save);
  assert.deepEqual(lastPost(page), {path: '/api/tasks/T1/analysis/dependent-gls/runs', route: 'other', method: 'POST',
    body: {measure: 'MD', construct_confirmed: true, effect_refs: [{result_id: 7, effect_version_id: 3}], coding_freeze_id: 22}, requestId: null},
    'the version chosen to begin with goes with the save, by its number');
  assert.equal('coding_freeze_id' in panel.request, false, 'the request of the other script is not touched');
  assert.deepEqual(panel.errors, []);
  await choose(select, '12');
  await page.click(panel.save);
  assert.equal(lastPost(page).body.coding_freeze_id, 12, 'the version chosen goes with the save');
  assert.deepEqual(lastPost(page).body.effect_refs, panel.request.effect_refs, 'the rest of the request is the same');
  await choose(select, '');
  await page.click(panel.save);
  assert.equal('coding_freeze_id' in lastPost(page).body, false, '"none" saves without a version');
  /* The other model. */
  const multi = modelPanel(page, {model: 'multilevel-reml'});
  await page.desk.dressReproduction(multi.dialog);
  await page.api('/api/tasks/T1/analysis/multilevel-reml/runs?x=1', {method: 'post', body: {measure: 'MD'}});
  assert.equal(lastPost(page).body.coding_freeze_id, 22, 'the choice of the panel dressed last goes with the other model');
  assert.equal(citeParts(panel.form).select.value, '', 'and not the choice of the panel before, which said none');
  /* The panel went: its choice is not asked any more. */
  multi.dialog.close();
  await page.api('/api/tasks/T1/analysis/multilevel-reml/runs', {method: 'POST', body: {measure: 'MD'}});
  assert.equal('coding_freeze_id' in lastPost(page).body, false);
  /* What is not the saving of one of the two models passes as it came, choice open or not: a body
     that is not a plain object, another route, a read. */
  const again = modelPanel(page);
  await page.desk.dressReproduction(again.dialog);
  await page.api('/api/tasks/T1/analysis/dependent-gls/runs', {method: 'POST', body: new URLSearchParams({q: 'x'})});
  assert.deepEqual(lastPost(page).body, {}, 'a body that is not a plain object is not touched');
  await page.api('/api/tasks/T1/coding/consensus', {method: 'POST', body: {item_key: 'K1'}});
  assert.equal('coding_freeze_id' in lastPost(page).body, false, 'another route is not touched');
  await page.api('/api/tasks/T1/analysis/dependent-gls/runs', {method: 'GET'});
  assert.equal(lastPost(page).body, null, 'a read is not touched');
  /* The verdict and the versions thrice, the three saves, the other model twice, and the three
     calls that pass as they came: each once. */
  assert.equal(page.requests.length, 14, 'every call goes out once');
  assert.equal(page.calls.length, 14);
  assert.deepEqual(plain(page.desk.faults()), []);
});

test('when the server refuses a save that cited a version, the choice goes from the panel that is open and what the server said is passed on to the page; a save refused that cited nothing leaves the choice where it is', async () => {
  const refused = {other: request => request.method === 'POST' && request.body && request.body.coding_freeze_id
    ? Object.assign(new Error('Task coding access denied.'), {status: 403}) : null};
  const page = await openPage({freezes: LISTED, failures: refused});
  const panel = modelPanel(page);
  await page.desk.dressReproduction(panel.dialog);
  await page.click(panel.save);
  assert.deepEqual(panel.errors.map(error => [error.message, error.status]), [['Task coding access denied.', 403]], 'what the server said is passed on');
  assert.equal(panel.status.textContent, 'Task coding access denied.', 'the page says it, in its own way');
  assert.deepEqual(shape(panel.form), ['ol.analysis-run-effects', 'p.hint', 'div.row'], 'the choice is gone from the panel');
  assert.equal(await page.desk.dressReproduction(panel.dialog), false, 'and it does not come back while the panel is open');
  assert.equal(page.calls.filter(call => call.endsWith('/access')).length, 1, 'the verdict is not asked again for it');
  /* The save can go on without a version. */
  await page.click(panel.save);
  assert.equal('coding_freeze_id' in lastPost(page).body, false);
  assert.deepEqual(panel.errors.length, 1, 'the save without a version went through');
  assert.equal(plain(page.desk.looks()).at(-1), 'the choice of a frozen version was taken away: the server refused the version it cited');
  /* The synthesis of the page is saved by the page itself, with the number in its request: refused
     the same way, the choice goes from its panel too. */
  const synthesis = await openPage({freezes: LISTED, synthesis: true, failures: refused});
  const saved = savePanel(synthesis);
  await synthesis.desk.dressReproduction(saved.dialog);
  await assert.rejects(synthesis.api('/api/tasks/T1/analysis/runs', {method: 'POST', body: {measure: 'MD', coding_freeze_id: 22}}),
    {status: 403, message: 'Task coding access denied.'});
  assert.equal(citeBlockOf(saved.content), undefined, 'the choice is gone from the panel of the synthesis');
  /* Refused for another reason (not found), or a save that cited nothing: the choice stays. */
  const kept = await openPage({freezes: LISTED, failures: {other: () => Object.assign(new Error('Coding freeze not found.'), {status: 404})}});
  const panel4 = modelPanel(kept);
  await kept.desk.dressReproduction(panel4.dialog);
  await kept.click(panel4.save);
  assert.equal(shape(panel4.form).includes('div.rf-coding-review-cite'), true, 'a refusal that is not about the role leaves the choice');
  const other = await openPage({freezes: LISTED, failures: refused});
  const panel5 = modelPanel(other);
  await other.desk.dressReproduction(panel5.dialog);
  await choose(citeParts(panel5.form).select, '');
  await other.click(panel5.save);
  assert.equal(shape(panel5.form).includes('div.rf-coding-review-cite'), true, 'a save that cited nothing leaves the choice');
  assert.deepEqual(plain(page.desk.faults()), []);
});

test('a second look at a panel while the versions are read for its choice adds no second choice: not to the panel of one of the two models, not to the one of the synthesis', async () => {
  let release = null;
  const page = await openPage({freezes: LISTED, hold: {freezes: () => new Promise(resolve => { release = resolve; })}});
  const panel = modelPanel(page);
  const pending = page.desk.dressReproduction(panel.dialog);
  await flush();
  assert.equal(panel.save.disabled, true, 'the save button waits while it is found out whether a version can be cited');
  assert.equal(await page.desk.dressReproduction(panel.dialog), false, 'a second look in the meantime adds nothing');
  assert.equal(page.calls.filter(call => call.endsWith('/freezes?offset=0&limit=100')).length, 1, 'the versions are read once');
  release();
  assert.equal(await pending, true);
  assert.equal(shape(panel.form).filter(name => name === 'div.rf-coding-review-cite').length, 1, 'one choice');
  assert.equal(panel.save.disabled, false);
  let go = null;
  const other = await openPage({freezes: LISTED, hold: {freezes: () => new Promise(resolve => { go = resolve; })}});
  const saved = savePanel(other);
  const waiting = other.desk.dressReproduction(saved.dialog);
  await flush();
  assert.equal(await other.desk.dressReproduction(saved.dialog), false);
  go();
  assert.equal(await waiting, true);
  assert.equal(shape(saved.content).filter(name => name === 'div.rf-coding-review-cite').length, 1);
  assert.deepEqual(shape(saved.content), ['p', 'div.rf-coding-review-cite', 'button.btn b-go']);
});

/* ---------- the help page: the card on the desk and the coding freezes ---------- */
test('the help page gets a card on the desk and the coding freezes before the example of a deployment, with its link in the contents; its heading and its sentences are in ten languages and in Arabic, and its words follow the language of the page', async () => {
  const help = read('help_locale.js');
  /* The rows of the help dictionary, as its tests read them: a line that is a list. */
  const rows = help.split('\n').filter(line => line.trim().startsWith('[')).map(line => vm.runInNewContext(line.trim().replace(/,$/, '')));
  const heading = '编码核对与冻结';
  const sentences = [heading,
    '团队任务的编码页右下角设有「编码核对台」按钮。个人任务不提供此功能。',
    '编码员独立填写编码值，彼此无法查看对方的编码。',
    '裁决员点击「获取最新编码」，将各编码员已保存的最新编码值载入核对台。',
    '逐格核对时，可采纳某位编码员的值或手动修改，填写理由后保存。',
    '如果所有编码员在某些单元格中填写的值一致，可点击「批量采纳一致的编码值」一次完成这些单元格的核对。',
    '完成核对后，点击「冻结当前版本…」并输入版本名称。冻结后无法修改或删除该版本。如需修改，请在修改后重新冻结为新版本。',
    '未担任裁决员的任务负责人只能查看核对进度、各编码员的编码值和冻结记录，无法执行核对或冻结操作。',
    '在分析页保存分析时，可在「引用的编码冻结版本」中选择一个版本，也可不引用。',
    '冻结版本仅作为凭证记录在本次分析中，不影响计算结果。'];
  const mine = sentences.map(sentence => rows.find(row => row[0] === sentence));
  assert.deepEqual(mine.map(row => !!row), sentences.map(() => true), 'the heading and every sentence of the card are rows of the help dictionary');
  for (const row of mine) {
    assert.equal(row.length, 10, row[0] + ': ten languages');
    assert.deepEqual(plain(row.map(slot => !!String(slot).trim())), Array(10).fill(true), row[0] + ': no slot is empty');
  }
  /* Every sentence of the card speaks Arabic. */
  const arabic = read('arabic_locale.js');
  assert.deepEqual(sentences.filter(sentence => !arabic.includes("'" + sentence + "': ")), [], 'each sentence has its Arabic');
  assert.equal(arabic.includes("'编码核对与冻结': 'مراجعة الترميز والتجميد'"), true);
  /* The card is made by the script of the help page when the page is ready, out of the sentences
     it registered, and its words follow a change of the language. */
  const listeners = {};
  const words = new Map();
  let language = 0;
  const RFLang = { register(list) { for (const row of list) words.set(row[0], row); }, has: () => false,
    t: key => words.get(key)?.[language] ?? key };
  const reading = el('div');
  const deployment = el('article', {id: 'helpDeployment'});
  reading.append(el('article', {id: 'traceHelp'}), deployment);
  deployment.before = function (added) {
    const at = this.parentElement;
    added.parentElement = at;
    at.children.splice(at.children.indexOf(this), 0, added);
  };
  const contents = el('nav', {class: 'help-contents'}, el('a', {href: '#helpOffline', text: '个人离线使用'}));
  document = {
    addEventListener(type, handler) { (listeners[type] ||= []).push(handler); },
    getElementById: id => ({helpDeployment: deployment, helpTopicCodingReview: reading.children.find(child => child.id === id) || null})[id] || null,
    querySelector: selector => selector === '.help-contents' ? contents : null,
  };
  new Function('window', 'document', 'RFLang', 'el', 'T', help)({RFLang}, document, RFLang, el, RFLang.t);
  assert.equal(words.size > sentences.length, true, 'the dictionary of the help holds more than the card');
  assert.equal(document.getElementById('helpTopicCodingReview'), null, 'no card before the page is ready');
  for (const ready of listeners.DOMContentLoaded) ready();
  assert.deepEqual(reading.children.map(child => child.id), ['traceHelp', 'helpTopicCodingReview', 'helpDeployment'], 'the card stands right before the example of a deployment');
  assert.deepEqual(contents.children.map(child => child.attrs.href), ['#helpOffline', '#helpTopicCodingReview'], 'the contents of the help name the card');
  const card = document.getElementById('helpTopicCodingReview');
  const shown = () => [card.children[0].textContent, ...card.children[1].children.map(item => item.textContent), contents.children[1].textContent];
  /* The heading, the nine sentences, and the words of the link in the contents. */
  assert.deepEqual(shown(), [...sentences, heading]);
  language = 1;
  for (const changed of listeners['reviewflow:language-changed']) changed();
  assert.deepEqual(shown(), plain([...mine.map(row => row[1]), mine[0][1]]), 'in English every word of the card and of its link is the English one');
  assert.equal(shown().some(text => /[\u3400-\u9fff]/.test(text)), false);
  language = 0;
  for (const changed of listeners['reviewflow:language-changed']) changed();
  assert.deepEqual(shown(), [...sentences, heading]);
});
