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
 * changed meanwhile, and keeping the result of the last review).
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
const OWNER_NOTICE = '你是任务负责人，可以查看核对进度和冻结记录；写核对结果、冻结需要“裁决员”角色。';
const NO_CODERS = '还没有可核对的编码值：团队里要有角色为“编码员”的成员，并且他们已经在编码页保存过。';
const NO_RECORDS = '还没有进入编码阶段的文献。';
const NOT_FETCHED = '还没有取过数：点「取最新编码」。';
const NO_ACCESS = '现在打不开核对台：需要“裁决员”角色，或者是任务的负责人。';
const PICK_REQUIRED = '先选一位编码员的值，或者手改。';
const SAVED = '已保存核对结果。';
const STALE_INPUTS = '编码员的值在你核对期间更新了。这一格已刷新，请看过新值再保存。';
const fetched = (updated, unchanged, skipped) => `已取数：${updated} 格有更新，${unchanged} 格没变化，${skipped} 格跳过。`;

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
    tag, children: [], attrs: {}, listeners: {}, style: {}, open: false,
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
    addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); },
    /* What a control tells goes up to what holds it, as on a real page. */
    dispatchEvent(event) {
      for (const handler of this.listeners[event.type] || []) handler(event);
      if (event.bubbles !== false) this.parentElement?.dispatchEvent(event);
    },
    showModal() { this.open = true; },
    close() {
      if (!this.open) return;
      this.open = false;
      this.dispatchEvent({type: 'close'});
    },
    focus() { document.activeElement = this; },
  };
  Object.defineProperties(item, {
    parentElement: {value: null, writable: true},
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

/* Which review route a path asks for. */
const routeOf = path => path.endsWith('/access') ? 'access' : path.includes('/coding/review/cells?') ? 'cells'
  : path.endsWith('/coding/review/snapshot') ? 'snapshot' : path.endsWith('/coding/consensus') ? 'consensus' : 'other';

/* The coding page with its toolbar ("next" button, then the personal worklist button, as
 * coding_worklist.js puts it), the real dictionary and the real script. The server answers the
 * verdict with ``verdict``, the pages of the desk with ``cells``, the fetch with ``snapshot`` and
 * the saving with ``consensus``: each a value, or a function of the request that answers it (or
 * throws). ``failures`` and ``hold`` are by route (``verdict`` for the access one): an error that
 * is thrown, or a function of the request that returns one (or nothing) and may count its calls;
 * a promise the request waits for. ``lang`` is 0 for the Chinese interface and 1 for the English
 * one, ``width`` the width of the window, ``sources`` the sources of the workflow (none: the page
 * has no workflow controls). */
async function openPage({verdict = ADJUDICATOR, cells = DESK, lang = 0, width = 1280, sources = SOURCES,
  snapshot = () => ({coders: NAMED, updated: 0, unchanged: 0, skipped: [], skipped_members: [], cleared: []}),
  consensus = () => ({}), failures = {}, hold = {}} = {}) {
  const script = read('coding_review.js');
  const locale = read('coding_review_locale.js');
  const calls = [];
  const requests = [];
  const toasts = [];
  const answers = {verdict, cells, snapshot, consensus};
  const numbers = [];
  const dictionary = new Map();
  const body = node('body');
  const head = node('head');
  const next = el('button', {id: 'cbNext'});
  body.append(next);
  next.after(el('button', {id: 'rfCodingWorklist'}));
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
    Object.assign(['状态', 'Status'], {aliases: ['coding_worklist.filter'], aliasOnly: true}),
    Object.assign(['上一页', 'Previous page'], {aliases: ['coding_worklist.previous'], aliasOnly: true}),
    Object.assign(['下一页', 'Next page'], {aliases: ['coding_worklist.next'], aliasOnly: true}),
    Object.assign(['第 {0}–{1} 条，共 {2} 条', '{0}–{1} of {2}'], {aliases: ['coding_worklist.range'], aliasOnly: true}),
  ]);
  const page = {
    console, document, el, RFLang, URLSearchParams,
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
  const context = vm.createContext(page);
  vm.runInContext(locale, context, {filename: 'coding_review_locale.js'});
  vm.runInContext(script, context, {filename: 'coding_review.js'});
  const dialog = find(body, child => child.tag === 'dialog');
  const headRow = dialog.children[0];
  const bodyBox = dialog.children[3];
  const listPane = bodyBox.children[3].children[0];
  const detail = bodyBox.children[3].children[1];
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
    S: page.S, calls, requests, toasts, answers, failures, hold, desk: page.RFCodingReview, dictionary, numbers,
    entry: document.getElementById('rfCodingReviewEntry'),
    dialog, title: headRow.children[0], close: headRow.children[1], notice: dialog.children[1],
    coders: dialog.children[2], body: bodyBox, status: dialog.children[4],
    style: head.children[0].textContent,
    /* The parts of the desk, in the order the dialog holds them. */
    fetchButton: bodyBox.children[0].children[0], fetchedAt: bodyBox.children[0].children[1],
    statusFilter: bodyBox.children[1].children[0].children[1], sourceFilter: bodyBox.children[1].children[1].children[1],
    sourceWrap: bodyBox.children[1].children[1], pickerPane: bodyBox.children[2],
    picker: bodyBox.children[2].children[0], position: bodyBox.children[2].children[1].children[1],
    previousRecord: bodyBox.children[2].children[1].children[0], nextRecord: bodyBox.children[2].children[1].children[2],
    listPane, list: listPane.children[0], range: listPane.children[1].children[1],
    previousPage: listPane.children[1].children[0], nextPage: listPane.children[1].children[2],
    detail, detailHead: detail.children[0], grid: detail.children[1], review: detail.children[2],
    fire: async type => { document.dispatchEvent({type}); await flush(); },
    resize: async width => { page.innerWidth = width; page.dispatchEvent({type: 'resize'}); await flush(); },
    press, change, type,
    click: async target => { press(target); await flush(); },
    sent: route => requests.filter(request => request.route === route),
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
  assert.equal(page.status.textContent, '没能读取核对台的数据：共享库读不出来。');
  assert.equal(page.coders.textContent, '', 'no coder is named when nothing was read');
  assert.equal(page.list.children.length, 0, 'the list stays empty');
});

test('the desk says what is empty: no report in the coding stage, no value of any coder before the first fetch, or both', async () => {
  const cases = [
    [CELLS(0, []), [NO_RECORDS, NOT_FETCHED].join(' ')],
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
  assert.equal(none.status.textContent, '当前筛选下没有文献。');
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
  assert.deepEqual(other.toasts, [['没能读取核对台的数据：服务器没有回答', 'warn']]);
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
  assert.deepEqual(texts(page.list), Array.from({length: 50}, (_, index) => `Report K${index + 1} · 没人填`));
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
  assert.deepEqual(texts(page.list).slice(0, 1), ['Report K51 · 没人填']);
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
  assert.deepEqual(texts(page.statusFilter), ['全部状态', '有分歧', '核对后编码员又改了', '还没核对', '字段改过，需重核', '没人填', '已核对']);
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
  assert.deepEqual(texts(rows[1]), ['Sample size（人）', '120', '没填', '还没核对'], 'the one who did not save this cell shows it as not filled');
  /* A reviewed cell says its result under the row, with the reason; a cell nobody filled says nothing more. */
  assert.deepEqual(texts(rows[2]), ['Notes', 'ok', 'ok', '已核对']);
  assert.equal(rows[3].children[0].attrs.colspan, '4', 'the note goes under the whole row');
  assert.equal(rows[3].textContent, '上次定下的值：ok');
  assert.deepEqual(texts(rows[4]), ['Later', '没填', '没填', '没人填']);
  assert.equal(tableRows(page).length, 5, 'the empty cell has no note of its own');
  /* The field whose definition changed cannot be reviewed before the next fetch. */
  const changed = await openDesk({cells: PAGE_OF([ITEM('K9', [FIELD('design', {status: 'revision_mismatch',
    raters: [SEEN(12, 601, 'RCT')]})])])});
  await pickCell(changed, 0);
  assert.equal(changed.review.textContent, '核对：Report K9 · DESIGN 第 1 / 1 格编码员保存的值' +
    `张三：RCT（${momentOf('2026-12-14T01:02:00Z')}）字段改过：先点「取最新编码」，再核对这一格。`);
  assert.equal(changed.grid.textContent, '字段张三李四状态DESIGNRCT没填字段改过，需重核字段改过：先点「取最新编码」，再核对这一格。');
});

test('before a cell is picked the area says so; a record without any field says that the owner set up none', async () => {
  const page = await openDesk();
  assert.equal(page.review.textContent, '点一个格子开始核对。');
  await pickCell(page, 0);
  assert.equal(page.review.children[0].textContent, '核对：Report K1 · Study design 第 1 / 4 格');
  const bare = await openDesk({cells: PAGE_OF([ITEM('K1', [])])});
  assert.equal(bare.grid.textContent, '负责人还没有设置编码字段。');
  assert.equal(bare.review.textContent, '');
});

test('narrower than 700 pixels every field is a card with its own button; between 700 and 900 the list is a picker', async () => {
  const page = await openDesk({width: 800});
  assert.equal(page.listPane.hidden, true, 'no list in a narrow window');
  assert.equal(page.pickerPane.hidden, false);
  assert.deepEqual(texts(page.picker), ['Report K1 · 有分歧', 'Report K2 · 没人填']);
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
  assert.equal(cards[0].textContent, 'Study design有分歧张三RCT李四Cohort核对这一格');
  assert.equal(cards[2].textContent, 'Notes已核对张三ok李四ok上次定下的值：ok核对这一格');
  await page.click(buttonNamed(cards[1], '核对这一格'));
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
test('fetching reads the records of the list a hundred at a time, then sends their keys a hundred at a time, each request with its own number; the result is told', async () => {
  let batch = 0;
  const page = await openDesk({cells: shelf(120), snapshot: () => {
    batch += 1;
    return {coders: NAMED, updated: batch, unchanged: 10 * batch, skipped: batch === 2 ? [{item_key: 'K7', field_key: 'f1', reason: 'x'}] : [],
      skipped_members: batch === 1 ? [{rater_id: '15', reason: 'library_unavailable'}] : [],
      cleared: batch === 1 ? [{item_key: 'K1', field_key: 'f1'}] : []};
  }});
  assert.equal(page.fetchButton.textContent, '取最新编码');
  assert.equal(page.fetchButton.disabled, false);
  assert.equal(page.fetchedAt.textContent, '', 'nothing was fetched from this page yet');
  await page.click(page.fetchButton);
  /* The list as it is filtered: here everything, read with a hundred records a page. */
  assert.deepEqual(page.calls.filter(call => call.includes('limit=100')),
    ['/api/tasks/T1/coding/review/cells?offset=0&limit=100', '/api/tasks/T1/coding/review/cells?offset=100&limit=100']);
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
  assert.equal(page.status.textContent, fetched(3, 30, 1) + ' 1 位成员的编码没有取到（他们的角色没有配置好，或者他们的文献库现在读不了）。');
  assert.match(page.fetchedAt.textContent, /^数据截至 \d\d:\d\d$/);
  assert.equal(page.calls.at(-1), '/api/tasks/T1/coding/review/cells?offset=0&limit=50', 'the page is read again after the fetch');
  /* A cell a coder cleared since is marked, as long as this page remembers the task. */
  assert.equal(all(page.grid, child => child.classList.contains('rf-coding-review-note') && child.textContent === '编码员后来清空了这一格').length, 1,
    'the cleared cell of the record on screen is marked');
  /* Fetching again: new numbers. */
  const first = sent[0].requestId;
  await page.click(page.fetchButton);
  assert.equal(page.sent('snapshot').length, 4);
  assert.notEqual(page.sent('snapshot')[2].requestId, first);
});

test('while the fetch runs the line says how far it is and the button cannot be asked again', async () => {
  const page = await openDesk({cells: shelf(120)});
  let release;
  page.hold.snapshot = request => request.body.item_keys.length === 20 ? new Promise(resolve => { release = resolve; }) : null;
  page.press(page.fetchButton);
  await flush();
  assert.equal(page.status.textContent, '正在取数（100 / 120）…', 'the records done so far, of all of them');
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
  assert.equal(page.status.textContent, '取数没完成：网络断了。再试一次不会重复写入。');
  const firstRun = page.sent('snapshot');
  assert.deepEqual(plain(firstRun.map(request => request.body.item_keys.length)), [100, 100], 'it stopped at the second request');
  assert.equal(page.fetchButton.disabled, false, 'it can be asked again');
  await page.click(page.fetchButton);
  const secondRun = page.sent('snapshot').slice(2);
  assert.deepEqual(plain(secondRun.map(request => request.body.item_keys.length)), [100, 50]);
  assert.equal(secondRun[0].requestId, firstRun[1].requestId, 'the request that failed goes out again with the number of its first attempt');
  assert.deepEqual(plain(secondRun[0].body), plain(firstRun[1].body));
  assert.notEqual(secondRun[1].requestId, firstRun[1].requestId, 'the request after it has its own number');
  assert.equal(page.calls.filter(call => call.includes('limit=100')).length, 3, 'the keys were read once: three pages of a hundred');
  assert.equal(page.status.textContent, fetched(0, 0, 0));
});

test('with a filter on, only the records of the filter are fetched; an empty list sends nothing at all', async () => {
  const page = await openDesk({cells: (request, path) => {
    const query = new URL('http://desk' + path).searchParams;
    if (query.get('status') === 'disagreement') return {...PAGE_OF([DEBATED], 1, 0), limit: Number(query.get('limit'))};
    return shelf(120)(request, path);
  }});
  await page.change(page.statusFilter, 'disagreement');
  await page.click(page.fetchButton);
  assert.deepEqual(page.calls.filter(call => call.includes('limit=100')),
    ['/api/tasks/T1/coding/review/cells?offset=0&limit=100&status=disagreement'], 'the keys are read under the filter too');
  assert.deepEqual(plain(page.sent('snapshot').map(request => request.body)), [{item_keys: ['K1']}]);
  const empty = await openDesk({cells: CELLS(0, [])});
  await empty.click(empty.fetchButton);
  assert.deepEqual(empty.sent('snapshot'), [], 'nothing is sent for an empty list');
  assert.deepEqual(empty.calls.filter(call => call.includes('limit=100')), ['/api/tasks/T1/coding/review/cells?offset=0&limit=100'],
    'the list is looked at once');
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
  assert.equal(hasButton(page.review, '保存这一格'), false);
});

/* ---------- reviewing one cell ---------- */
test('picking a cell shows what the coders saved, each with its moment, and the result of the last review; a reviewed cell can be reviewed again', async () => {
  const page = await openDesk();
  await pickCell(page, 2);
  assert.equal(page.review.textContent, '核对：Report K1 · Notes 第 3 / 4 格编码员保存的值' +
    `张三：ok（${momentOf('2026-12-14T01:02:00Z')}）李四：ok（${momentOf('2026-12-14T01:02:00Z')}）上次定下的值：ok理由: Both wrote the same.` +
    ' 用张三的: ok 用李四的: ok 手改 理由（必填）保存这一格保存并下一格');
  /* The value of a list is read with commas. */
  assert.equal(page.desk.valueText(['a', 'b']), 'a, b');
  assert.equal(page.desk.valueText([]), '没填');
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
  await page.click(buttonNamed(page.review, '保存这一格'));
  assert.equal(page.status.textContent, PICK_REQUIRED);
  assert.equal(page.sent('consensus').length, 0);
  await page.change(radios(page)[1], undefined);
  /* The reason is required: a blank one is no reason. */
  await page.click(buttonNamed(page.review, '保存这一格'));
  assert.equal(page.status.textContent, '请先写理由。');
  await page.type(rationaleBox(page), '   ');
  await page.click(buttonNamed(page.review, '保存这一格'));
  assert.equal(page.status.textContent, '请先写理由。');
  assert.equal(page.sent('consensus').length, 0, 'nothing went out for a missing reason');
  await page.type(rationaleBox(page), ' 李四 读得更细 ');
  await page.click(buttonNamed(page.review, '保存这一格'));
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
  await page.click(buttonNamed(page.review, '保存这一格'));
  assert.equal(page.status.textContent, PICK_REQUIRED, 'nothing typed is nothing picked');
  await page.change(choice, 'Case report');
  await page.click(buttonNamed(page.review, '保存这一格'));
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
  await several.click(buttonNamed(several.review, '保存这一格'));
  assert.deepEqual(plain(several.sent('consensus')[0].body.value), ['b'], 'the one coder\'s value is not what is saved once a value is typed');
  const number = await openDesk({cells: PAGE_OF([ITEM('K5', [FIELD('size', {dtype: 'numeric', unit: '人', status: 'pending_review',
    raters: [SEEN(12, 801, 120)]})])])});
  await pickCell(number, 0);
  await number.type(rationaleBox(number), 'The coder counted');
  await number.click(buttonNamed(number.review, '保存这一格'));
  assert.equal(number.sent('consensus').at(-1).body.value, 120, 'the only coder\'s value is the one taken unless a value is typed');
  await number.change(radios(number).at(-1), undefined);
  await number.type(rationaleBox(number), 'Counted again');
  const counted = find(number.review, child => child.tag === 'input' && child.attrs.type === 'number');
  await number.type(counted, '3.5');
  await number.click(buttonNamed(number.review, '保存这一格'));
  assert.equal(number.sent('consensus').at(-1).body.value, 3.5, 'a number goes out as a number');
  await number.change(radios(number).at(-1), undefined);
  const text = await openDesk({cells: PAGE_OF([ITEM('K6', [FIELD('note', {status: 'pending_review', raters: [SEEN(12, 901, 'x'), SEEN(15, 902, 'y')]})])])});
  await pickCell(text, 0);
  await text.change(radios(text).at(-1), undefined);
  const box = find(text.review, child => child.tag === 'input' && child.attrs.type === 'text');
  await text.type(box, '  own words  ');
  await text.type(rationaleBox(text), 'r');
  await text.click(buttonNamed(text.review, '保存这一格'));
  assert.equal(text.sent('consensus')[0].body.value, 'own words', 'typed text is trimmed');
});

test('"save and go to the next cell" saves, then shows the next cell that waits for a review, in this record or in the next one', async () => {
  const page = await openDesk({cells: PAGE_OF([DEBATED,
    ITEM('K2', [FIELD('design', {status: 'not_started'}), FIELD('size', {name: 'Size two', status: 'pending_review', raters: [SEEN(12, 11, 5)]})], {status: 'pending_review'})])});
  await pickCell(page, 0);
  await page.change(radios(page)[0], undefined);
  await page.type(rationaleBox(page), 'r1');
  await page.click(buttonNamed(page.review, '保存并下一格'));
  assert.equal(page.status.textContent, SAVED);
  assert.equal(page.review.children[0].textContent, '核对：Report K1 · Sample size 第 2 / 4 格',
    'the second cell waits for a review; the third is reviewed already, the fourth empty');
  assert.equal(rationaleBox(page).value, '', 'the reason starts empty for the next cell');
  await page.type(rationaleBox(page), 'r2');
  await page.click(buttonNamed(page.review, '保存并下一格'));
  assert.equal(page.review.children[0].textContent, '核对：Report K2 · Size two 第 2 / 2 格', 'then the next record of the page');
  assert.equal(page.detailHead.textContent, 'Report K2');
  assert.equal(page.sent('consensus').length, 2);
  assert.deepEqual(plain(page.sent('consensus')[1].body.rater_record_ids), [503], 'with the numbers of the records seen');
  /* "Save" alone stays on the cell. */
  await page.type(rationaleBox(page), 'r3');
  await page.click(buttonNamed(page.review, '保存这一格'));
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
  await page.click(buttonNamed(page.review, '保存这一格'));
  assert.equal(page.sent('consensus').length, 1, 'the refused save is not sent again by itself');
  assert.equal(page.status.textContent, STALE_INPUTS);
  assert.equal(rationaleBox(page).value, 'RCT it is', 'the reason stays');
  assert.equal(radios(page)[0].checked, false, 'the record picked is no longer the latest one');
  assert.ok(page.review.textContent.includes('张三：Case report（'), 'the new value is shown');
  /* The next attempt is a new request. */
  await page.change(radios(page)[0], undefined);
  await page.click(buttonNamed(page.review, '保存这一格'));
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
  await manual.click(buttonNamed(manual.review, '保存这一格'));
  assert.equal(manual.status.textContent, STALE_INPUTS);
  assert.equal(radios(manual).at(-1).checked, true, 'what was typed is still what will be saved');
  assert.equal(find(manual.review, child => child.tag === 'select').value, 'Case report');
});

test('a save that did not go through for another reason is named, and sending it again keeps the number of its first attempt', async () => {
  let attempts = 0;
  const page = await openDesk({failures: {consensus: () => { attempts += 1; return attempts === 1 ? new Error('网络断了') : null; }}});
  await pickCell(page, 1);
  await page.type(rationaleBox(page), 'counted');
  await page.click(buttonNamed(page.review, '保存这一格'));
  assert.equal(page.status.textContent, '没能保存核对结果：网络断了');
  assert.equal(page.sent('consensus').length, 1);
  await page.click(buttonNamed(page.review, '保存这一格'));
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
  assert.equal(hasButton(page.review, '仍然用上次的核对结果'), true);
  await page.click(buttonNamed(page.review, '仍然用上次的核对结果'));
  const [sent] = page.sent('consensus');
  assert.deepEqual(plain(sent.body), {item_key: 'K1', field_key: 'design', value: 'RCT', source: {page: 'coding_review'},
    rationale: 'The first one was right.', rater_record_ids: [601, 602]}, 'the latest records are cited, not the old ones');
  assert.equal(page.status.textContent, SAVED);
  /* A cell that is not stale does not offer it: neither one that waits for a review (the row
     after the note of the first) nor one that is reviewed and was not changed since (the row
     after that, then its note). */
  await pickCell(page, 2);
  assert.equal(page.review.children[0].textContent, '核对：Report K1 · SIZE 第 2 / 3 格');
  assert.equal(hasButton(page.review, '仍然用上次的核对结果'), false);
  await pickCell(page, 3);
  assert.equal(page.review.children[0].textContent, '核对：Report K1 · NOTES 第 3 / 3 格');
  assert.equal(hasButton(page.review, '仍然用上次的核对结果'), false, 'a reviewed cell the coders did not change has nothing to keep');
});

test('the one who may only read sees the cells and what the coders saved, and none of the controls that write', async () => {
  const page = await openDesk({verdict: OWNER});
  assert.equal(page.fetchButton.hidden, true);
  assert.equal(page.fetchButton.textContent, '取最新编码', 'the button keeps its name for when it is shown');
  await pickCell(page, 0);
  assert.ok(page.review.textContent.includes('李四：Cohort'), 'the values are shown');
  assert.equal(radios(page).length, 0);
  assert.equal(rationaleBox(page), null);
  assert.equal(all(page.review, child => child.tag === 'button').length, 0);
});
