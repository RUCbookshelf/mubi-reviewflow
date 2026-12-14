'use strict';
/*
 * The coding review desk of a team task, its shell (custom_frontend/coding_review.js and its
 * dictionary custom_frontend/coding_review_locale.js): the entry button on the toolbar of the
 * coding page and who sees it, the dialog that opens and closes, what it says while there is
 * nothing to review in it, the name of a coder whose account cannot be found, the server's switch
 * and an older server.
 *
 * The real script runs on a small fake page with the real dictionary; the server is answered from
 * fixed data and every request is written down. What the desk looks like on a real page (where the
 * button sits, the English interface, the width of a phone) is the business of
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
const OWNER_NOTICE = '你是任务负责人，可以查看核对进度和冻结记录；写核对结果、冻结需要“裁决员”角色。';
const NO_CODERS = '还没有可核对的编码值：团队里要有角色为“编码员”的成员，并且他们已经在编码页保存过。';
const NO_RECORDS = '还没有进入编码阶段的文献。';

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
      for (const child of added.flat(Infinity)) {
        if (child === null || child === undefined) continue;
        if (typeof child === 'object') child.parentElement = this;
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
    dispatchEvent(event) { for (const handler of this.listeners[event.type] || []) handler(event); },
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
let document = null;

/* The coding page with its toolbar ("next" button, then the personal worklist button, as
 * coding_worklist.js puts it), the real dictionary and the real script. The server answers the
 * verdict with ``verdict`` and the first page of the desk with ``cells``; ``lang`` is 0 for the
 * Chinese interface and 1 for the English one. */
async function openPage({verdict = ADJUDICATOR, cells = CELLS(3, NAMED), lang = 0} = {}) {
  const script = read('coding_review.js');
  const locale = read('coding_review_locale.js');
  const calls = [];
  const toasts = [];
  const answers = {verdict, cells};
  const failures = {};
  /* A request waits for one of these promises when there is one. */
  const hold = {access: null, cells: null};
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
  /* "关闭" is the sentence the whole page uses for the close button; it is in the page's own dictionary. */
  RFLang.register([['关闭', 'Close']]);
  const page = {
    console, document, el, RFLang,
    T: (key, ...args) => RFLang.t(key, ...args),
    S: {task: {task_id: 'T1'}, page: 'home', user: {user_id: 'u1'}},
    taskApi: () => '/api/tasks/' + page.S.task?.task_id,
    toast: (message, kind) => toasts.push([message, kind]),
    api: async path => {
      calls.push(path);
      const failure = path.endsWith('/access') ? failures.verdict : path.includes('/coding/review/cells?') ? failures.cells : null;
      if (path.endsWith('/access') && hold.access) await hold.access;
      if (path.includes('/coding/review/cells?') && hold.cells) await hold.cells;
      if (failure) throw failure;
      return path.endsWith('/access') ? answers.verdict : answers.cells;
    },
  };
  page.window = page;
  const context = vm.createContext(page);
  vm.runInContext(locale, context, {filename: 'coding_review_locale.js'});
  vm.runInContext(script, context, {filename: 'coding_review.js'});
  const dialog = find(body, child => child.tag === 'dialog');
  const headRow = dialog.children[0];
  /* Clicks and waits for what the click started; ``press`` only clicks. */
  const press = target => {
    assert.ok(target, 'the page does not have this control');
    for (const handler of (target.listeners.click || []).slice()) handler({currentTarget: target});
  };
  return {
    S: page.S, calls, toasts, answers, failures, hold, review: page.RFCodingReview, dictionary,
    entry: document.getElementById('rfCodingReviewEntry'),
    dialog, title: headRow.children[0], close: headRow.children[1], notice: dialog.children[1],
    coders: dialog.children[2], body: dialog.children[3], status: dialog.children[4],
    style: head.children[0].textContent,
    fire: async type => { document.dispatchEvent({type}); await flush(); },
    press,
    click: async target => { press(target); await flush(); },
  };
}
/* The user comes to the coding page of the task. */
const enter = page => page.fire('reviewflow:workspace-changed');

/* ---------- the dictionary ---------- */
test('every sentence of the desk is in its dictionary with ten languages, asked for by its own alias', () => {
  /* The rows sit inside one template text, between the code before it and the code after it. */
  const text = read('coding_review_locale.js');
  const rows = text.slice(text.indexOf('rows=`') + 'rows=`'.length, text.lastIndexOf('`.split(')).split('\n')
    .map(line => line.split('|'));
  assert.ok(rows.length >= 90, 'the dictionary holds the sentences of the whole desk: ' + rows.length);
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
  /* Every sentence the script asks for is in the dictionary. */
  const asked = new Set([...read('coding_review.js').matchAll(/label\('([\w.]+)'/g)].map(match => match[1]));
  assert.ok(asked.size >= 8, 'the script asks for its sentences by alias: ' + asked.size);
  for (const key of asked) assert.ok(keys.has(key), 'the script asks for "' + key + '" and the dictionary has it');
  /* A language not translated yet shows the English sentence: the English slot and the eight after it. */
  const first = rows.find(([key]) => key.split(',')[0] === 'entry_readonly');
  assert.equal(first[1], '编码核对台（只读）');
  assert.deepEqual(plain(first.slice(2)), Array(9).fill('Coding review desk (read-only)'));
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
    assert.equal(await page.review.open(), false, why + ': the desk does not open');
    /* The verdict is asked for once for the button and once more for the opening; the page of the
       desk is not asked for. */
    assert.deepEqual(page.calls.map(call => call.split('/').pop()),
      ['access', 'access'], why + ': nothing else is asked for');
    assert.deepEqual(page.toasts, [['现在打不开核对台：需要“裁决员”角色，或者是任务的负责人。', 'warn']], why);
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
test('opening the desk asks the verdict again, reads the first page and names the coders and the records', async () => {
  const page = await openPage({cells: CELLS(38, NAMED)});
  page.S.page = 'bench';
  await enter(page);
  assert.equal(page.dialog.open, false);
  await page.click(page.entry);
  assert.equal(page.dialog.open, true);
  assert.deepEqual(page.calls, ['/api/tasks/T1/coding/review/access', '/api/tasks/T1/coding/review/access',
    '/api/tasks/T1/coding/review/cells?offset=0&limit=50']);
  assert.equal(page.title.textContent, '编码核对台');
  assert.equal(page.dialog.attrs['aria-labelledby'], page.title.id, 'the desk is named by its title');
  assert.equal(document.activeElement, page.title, 'the focus is on the title when the desk opens');
  assert.equal(page.coders.textContent, '编码员：张三 · 李四');
  assert.equal(page.status.textContent, '共 38 篇文献。');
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
  release();
  await flush();
  assert.equal(page.status.textContent, '共 3 篇文献。');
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
});

test('the desk says what is empty: no report in the coding stage, no value of any coder, or both', async () => {
  const cases = [
    [CELLS(0, []), [NO_RECORDS, NO_CODERS].join(' ')],
    [CELLS(0, NAMED), NO_RECORDS],
    [CELLS(6, []), ['共 6 篇文献。', NO_CODERS].join(' ')],
    [CELLS(6, NAMED), '共 6 篇文献。'],
  ];
  for (const [cells, sentence] of cases) {
    const page = await openPage({cells});
    page.S.page = 'bench';
    await enter(page);
    await page.click(page.entry);
    assert.equal(page.status.textContent, sentence, JSON.stringify(plain(cells)));
    assert.equal(page.coders.textContent, cells.coders.length ? '编码员：张三 · 李四' : '', 'the line of the coders');
    assert.equal(page.body.children.length, 0, 'the body holds nothing it cannot fill');
  }
});

test('a coder whose account cannot be found is named as a member who left, not by a bare number and not by someone else', async () => {
  const coders = [
    {rater_id: '12', name: '12'},
    {rater_id: '15', name: '  '},
    {rater_id: '9', name: 'wangwu'},
    {rater_id: 'legacy', name: 'legacy-name'},
    {rater_id: '7'},
  ];
  const page = await openPage({cells: CELLS(3, coders)});
  page.S.page = 'bench';
  await enter(page);
  await page.click(page.entry);
  assert.equal(page.coders.textContent,
    '编码员：成员 #12（已不在团队） · 成员 #15（已不在团队） · wangwu · legacy-name · 成员 #7（已不在团队）');
  assert.equal(page.status.textContent, '共 3 篇文献。', 'the rest of the desk is not disturbed');
  assert.equal(page.review.coderName({rater_id: 3, name: 'wangwu'}), 'wangwu');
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
  assert.deepEqual(page.toasts, [['现在打不开核对台：需要“裁决员”角色，或者是任务的负责人。', 'warn']]);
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
  assert.equal(page.status.textContent, '共 3 篇文献。', 'and it has read its page');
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
    coders: 'Coders: 张三 · 李四', status: '3 reports in all.', close: 'Close',
  });
  assert.ok(!/[\u3400-\u9fff]/.test([english.title, english.notice, english.status, english.close].join('')), 'no Chinese sentence is left');
});

/* ---------- the switch and an older server ---------- */
test('with the switch off there is no button, the desk does not open and nothing is asked of the review routes', async () => {
  const page = await openPage();
  page.review.setSwitch(false);
  assert.equal(page.review.isOn(), false);
  page.S.page = 'bench';
  await enter(page);
  assert.deepEqual(page.calls, [], 'not even the verdict is asked for');
  assert.equal(page.entry.hidden, true);
  await page.click(page.entry);
  assert.equal(page.dialog.open, false);
  assert.deepEqual(page.calls, []);
  /* What was shown before the switch came is taken back, and an open desk closes. */
  page.review.setSwitch(true);
  await enter(page);
  assert.equal(page.entry.hidden, false);
  await page.click(page.entry);
  assert.equal(page.dialog.open, true);
  const before = page.calls.length;
  page.review.setSwitch(false);
  assert.equal(page.dialog.open, false, 'an open desk closes');
  assert.equal(page.entry.hidden, true);
  await page.click(page.entry);
  assert.equal(page.calls.length, before, 'nothing more is asked');
  page.review.setSwitch(true);
  await enter(page);
  assert.equal(page.entry.hidden, false, 'back on, the verdict is asked for again');
});

test('an older server whose answer has no such item shows the desk, and so does a page that was never told', async () => {
  /* The page hands the item over as ``runtime.coding_review_page !== false``. */
  const page = await openPage();
  page.review.setSwitch(undefined);
  page.S.page = 'bench';
  await enter(page);
  assert.equal(page.entry.hidden, false);
  const never = await openPage();
  assert.equal(never.review.isOn(), true, 'shown until the page is told otherwise');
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
