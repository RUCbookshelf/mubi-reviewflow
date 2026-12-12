'use strict';
/*
 * Opening a stage page asks the server for the whole decisions list. The server can answer
 * "not changed since <version>": the page now sends the version it remembered with the request
 * and, on such an answer (an empty decisions list and the same version back), keeps the table it
 * already holds - no clearing, no rebuilding, not even a new object (the switch-then-save rollback
 * recognises the held table by its reference). Alongside the version the page remembers the
 * catalog revision of the answer (the titles are read from the article catalog at answer time)
 * and sends it back as catalog_revision whenever the answer carried an integer one. An answer
 * without a version (switch off, old server, unreadable ledger) is never remembered, so the next
 * open asks for the whole list again, exactly as before; an answer without an integer catalog
 * revision is asked with the version alone. Whether the pair still matches is the server's call -
 * the page adds no judgement of its own. The two fetches that are out of scope (the batch dialog
 * and the merge review) keep going out without a version.
 *
 * The page script is cut out of custom_frontend/index.html between its start and end markers and
 * run on a small fake page: the requests are answered by the test.
 *
 * Run the same file against the code before the change with RF_CORE_REPO=<that tree>: the markers
 * are missing there, so every test is red.
 */
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const repo = process.env.RF_CORE_REPO || path.join(__dirname, '../..');
const read = name => fs.readFileSync(path.join(repo, 'custom_frontend', name), 'utf8');
const html = read('index.html');
const between = (start, end, source = html) => {
  const at = source.indexOf(start);
  assert.ok(at >= 0, 'start marker: ' + start);
  const to = source.indexOf(end, at);
  assert.ok(to > at, 'end marker: ' + end);
  return source.slice(at, to);
};

/* ---------- a small fake page ---------- */
function node(tag) {
  return {
    tag, children: [], attrs: {}, listeners: {}, isConnected: true, parentElement: null,
    hidden: false, disabled: false, value: '', dataset: {}, style: {}, _text: '',
    classList: { add() {}, remove() {}, contains: () => false, toggle() {} },
    get textContent() { return this._text + this.children.map(child => child.textContent).join(''); },
    set textContent(value) { this._text = String(value); this.children = []; },
    append(...items) {
      for (const child of items.flat(Infinity)) if (child !== null && child !== undefined) {
        child.parentElement = this; this.children.push(child);
      }
    },
    replaceChildren(...items) { this.children = []; this._text = ''; this.append(...items); },
    setAttribute(name, value) { this.attrs[name] = String(value); },
    getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; },
    removeAttribute(name) { delete this.attrs[name]; },
    addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); },
    focus() {}, showModal() { this.open = true; }, close() { this.open = false; },
    querySelector: () => null, querySelectorAll: () => [], closest: () => null,
    remove() { this.isConnected = false; },
  };
}
function el(tag, attrs, ...children) {
  const item = node(tag);
  if (attrs) for (const [name, value] of Object.entries(attrs)) {
    if (value === null || value === undefined) continue;
    if (name === 'class') item.attrs.class = value;
    else if (name === 'text') item.textContent = value;
    else if (name.startsWith('on') && typeof value === 'function') item.addEventListener(name.slice(2), value);
    else item.setAttribute(name, value);
  }
  item.append(...children);
  return item;
}

/* The parts of the page script, cut out when a harness first needs them. The version memory the
   two loaders share sits between loadFulltext and the "S.ftDec = {}" line, so it travels with the
   loadFulltext segment that other suites cut out of the page. */
const pageScript = () => [
  between('async function loadScreen(', 'async function skipFormalScreening('),
  between('async function loadFulltext(', '\nS.ftDec = {};'),
];

function harness({ screener = 'u', keys = ['A', 'B'] } = {}) {
  const elements = {};
  const $ = selector => elements[selector] ||= node('div');
  for (const selector of ['#scrBody', '#pdfEmptyText']) $(selector);
  const S = {
    user: { username: 'u' }, task: { task_id: 'task' }, taskVersion: 1, screener, page: 'screen',
    articles: [], articlesBase: [], decisions: {}, screenEditingKey: null, screenLoadedTask: null,
    screenSkippedKeys: new Set(), scrIdx: 0,
    al: { mode: 'import', available: false, orderKeys: [], scores: {}, pendingKeys: new Set(),
      rankedDecisions: new Set(), rankRetryAfter: 0, pending: false },
    ftQueue: [], ftDec: {}, ftDecisionRows: {}, ftSkippedKeys: new Set(), ftIdx: 0,
    fulltextLoadedTask: null, fulltextPositionScope: null, ftUndoSaved: null,
    ftNotRetrieved: null, ftCanEditRetrieval: false,
  };
  const sent = [], staged = [], toasts = [], renders = { screen: 0, fulltext: 0, pdf: 0 };
  const controls = {
    renderAllowed: () => true, order: () => 'import',
    queue: () => ({ queue: keys.map(key => ({ zotero_key: key, title: 'Study ' + key, completed: false })), skipped_pending: 0 }),
  };
  const context = {
    S, console, el, $,
    window: { WorkflowControls: controls, WorkspaceUndo: { sync() {} }, RFReadingWorkspace: { sync() {}, lastPosition: () => null } },
    WorkflowControls: controls,
    T: (template, ...args) => template.replace(/\{(\d+)\}/g, (_, index) => args[index] ?? ''),
    toast: (message, kind) => toasts.push([kind, message]),
    taskApi: () => '/api/tasks/task', scrQ: () => '?screener=u',
    api: route => new Promise((resolve, reject) => {
      sent.push(route);
      const answer = staged.shift();
      if (answer === undefined) reject(new Error('the test staged no answer for ' + route));
      else resolve(answer);
    }),
    refreshProgress: async () => {},
    clearScreenAnimation() {}, stopALRankWait() {},
    renderALChrome() {},
    renderScreen: async () => { renders.screen++; },
    renderFtDoc: async () => { renders.fulltext++; },
    openFtPdf: async () => { renders.pdf++; },
    nextUndecided: () => S.articles.findIndex(article => !article.completed && !S.decisions[article.zotero_key]),
    nzArticle: article => article,
    curFt: () => S.ftQueue[S.ftIdx] || null,
    workspacePositions: new Map(), workspacePositionKey: () => 'position',
    screenRequestVersion: 0, fulltextLoadVersion: 0, ftRenderVersion: 0,
  };
  vm.createContext(context);
  for (const code of pageScript()) vm.runInContext(code, context);
  return { context, S, sent, staged, toasts, renders, give: answer => staged.push(answer) };
}

/* ---------- answers ---------- */
const full = (version, keys, catalog) => ({
  decisions: keys.map(key => ({ zotero_key: key, decision: 'include', exclusion_reason: '', title: 'Study ' + key })),
  total: keys.length, version,
  ...(catalog === undefined ? {} : { catalog_revision: catalog }),
});
const notChanged = (version, total, catalog) => ({
  decisions: [], total, version,
  ...(catalog === undefined ? {} : { catalog_revision: catalog }),
});
const keysOf = table => Object.keys(table).sort();
const plain = value => JSON.parse(JSON.stringify(value));
const SCREEN = '/api/tasks/task/decisions?screener=u';
const FULLTEXT = '/api/tasks/task/stage2/decisions?screener=u';

test('first open asks for the whole list and remembers the version of the answer', async () => {
  const x = harness();
  x.give(full(7, ['A', 'B']));
  await x.context.loadScreen();
  assert.deepEqual(x.sent, [SCREEN], 'the first open carries no since');
  assert.deepEqual(keysOf(x.S.decisions), ['A', 'B']);
  assert.equal(x.S.screenLoadedTask, 'task');
  assert.deepEqual(x.toasts, []);
  x.give(full(7, ['A', 'B']));
  await x.context.loadScreen();
  assert.deepEqual(x.sent, [SCREEN, SCREEN + '&since=7'], 'the recorded version goes out as since');
});

test('not changed keeps the very same table object with all of its rows', async () => {
  const x = harness();
  x.give(full(7, ['A', 'B']));
  await x.context.loadScreen();
  const table = x.S.decisions;
  const before = plain(table);
  x.give(notChanged(7, 2));
  await x.context.loadScreen();
  assert.equal(x.sent[1], SCREEN + '&since=7');
  assert.ok(x.S.decisions === table, 'the held table object is kept, not replaced');
  assert.deepEqual(keysOf(x.S.decisions), ['A', 'B'], 'no row was lost');
  assert.deepEqual(plain(x.S.decisions), before, 'no row was touched');
  assert.deepEqual(x.toasts, []);
  assert.equal(x.renders.screen, 2, 'the page rendered again from the kept table');
  /* Nothing else on the page reads anything out of a "not changed" answer: the progress bar and
     the scope line come from their own endpoints, so keeping the table is the whole update. */
});

test('a different version means the whole list: clear, refill, remember the new version', async () => {
  const x = harness();
  x.give(full(7, ['A', 'B']));
  await x.context.loadScreen();
  const table = x.S.decisions;
  x.give(full(9, ['A', 'B', 'C']));
  await x.context.loadScreen();
  assert.ok(x.S.decisions !== table, 'a whole answer replaces the table, as before');
  assert.deepEqual(keysOf(x.S.decisions), ['A', 'B', 'C']);
  x.give(notChanged(9, 3));
  await x.context.loadScreen();
  assert.equal(x.sent[2], SCREEN + '&since=9', 'the new version is the one remembered');
});

test('an answer without a version or with an unreadable one is never asked about again', async () => {
  const without = harness();
  without.give({ decisions: [{ zotero_key: 'A', decision: 'include', exclusion_reason: '', title: 'Study A' }], total: 1 });
  await without.context.loadScreen();
  assert.deepEqual(keysOf(without.S.decisions), ['A']);
  without.give(full(7, ['A', 'B']));
  await without.context.loadScreen();
  assert.equal(without.sent[1], SCREEN, 'no version in the last answer, so no since');

  const unreadable = harness();
  unreadable.give({ decisions: [], total: 0, version: null });
  await unreadable.context.loadScreen();
  unreadable.give(full(3, ['A']));
  await unreadable.context.loadScreen();
  assert.equal(unreadable.sent[1], SCREEN, 'a null version is not remembered either');
  assert.deepEqual(keysOf(unreadable.S.decisions), ['A']);
});

test('a smaller version is taken as it comes: whole list, no complaint', async () => {
  const x = harness();
  x.give(full(7, ['A', 'B']));
  await x.context.loadScreen();
  x.give(full(5, ['A']));
  await x.context.loadScreen();
  assert.equal(x.sent[1], SCREEN + '&since=7');
  assert.deepEqual(keysOf(x.S.decisions), ['A'], 'the whole answer replaces the table');
  assert.deepEqual(x.toasts, [], 'no error about the version going backwards');
  x.give(notChanged(5, 1));
  await x.context.loadScreen();
  assert.equal(x.sent[2], SCREEN + '&since=5', 'and the smaller version is the one remembered');
});

test('without the table in hand there is no since', async () => {
  // the table left the page's hands while task, screener and stage all still match (the account
  // signed out and back in: logout replaces S.decisions with a fresh empty object)
  const picked = harness();
  picked.give(full(7, ['A', 'B']));
  await picked.context.loadScreen();
  picked.S.decisions = {};
  picked.give(full(2, []));
  await picked.context.loadScreen();
  assert.equal(picked.sent[1], SCREEN, 'a fresh empty object is not the table that was remembered');

  // another screener: the scope of the memory does not match
  const other = harness();
  other.give(full(7, ['A']));
  await other.context.loadScreen();
  other.S.screener = 'someone-else';
  other.give(full(7, ['A']));
  await other.context.loadScreen();
  assert.equal(other.sent[1], SCREEN);

  // another task picked while working on the fulltext stage: pickTask does not clear
  // S.ftDecisionRows, but the memory is paired with task and screener, so it still does not ask
  const fulltext = harness();
  fulltext.give(full(6, ['A']));
  await fulltext.context.loadFulltext();
  assert.equal(fulltext.sent[0], FULLTEXT);
  fulltext.S.task = { task_id: 'task2' };
  fulltext.S.decisions = {};
  fulltext.give(full(2, []));
  await fulltext.context.loadFulltext();
  assert.equal(fulltext.sent[1], FULLTEXT, 'the rows of another task still in S.ftDecisionRows are not trusted');
});

test('a decision saved in place keeps asking with the version of the last answer', async () => {
  const x = harness({ keys: ['A', 'B', 'C'] });
  x.give(full(7, ['A', 'B']));
  await x.context.loadScreen();
  // what the background save does: write the row into the held table and keep the object
  x.S.decisions.C = { zotero_key: 'C', decision: 'include', exclusion_reason: '', reason: '', criterion: null };
  x.give(full(8, ['A', 'B', 'C']));
  await x.context.loadScreen();
  assert.equal(x.sent[1], SCREEN + '&since=7', 'the version of the last answer goes out, not a made-up newer one');
  const table = x.S.decisions;
  assert.deepEqual(keysOf(table), ['A', 'B', 'C'], 'the table matches the whole answer');
  x.give(notChanged(8, 3));
  await x.context.loadScreen();
  assert.equal(x.sent[2], SCREEN + '&since=8', 'and the answer of the whole list is remembered');
});

test('an empty table from a versioned answer is still a held table', async () => {
  const x = harness({ keys: [] });
  x.give(full(4, []));
  await x.context.loadScreen();
  x.give(notChanged(4, 0));
  await x.context.loadScreen();
  assert.equal(x.sent[1], SCREEN + '&since=4', 'an empty table is asked about with its version all the same');
  assert.deepEqual(keysOf(x.S.decisions), []);
  assert.deepEqual(x.toasts, []);
});

test('the catalog revision is remembered with the version and both tokens go out together', async () => {
  const x = harness();
  x.give(full(7, ['A', 'B'], 3));
  await x.context.loadScreen();
  assert.deepEqual(x.sent, [SCREEN]);
  x.give(notChanged(7, 2, 3));
  await x.context.loadScreen();
  assert.equal(x.sent[1], SCREEN + '&since=7&catalog_revision=3', 'both recorded tokens go out');
  x.give(full(9, ['A', 'B', 'C'], 4));
  await x.context.loadScreen();
  assert.equal(x.sent[2], SCREEN + '&since=7&catalog_revision=3', 'the stale question still carries the old pair');
  x.give(notChanged(9, 3, 4));
  await x.context.loadScreen();
  assert.equal(x.sent[3], SCREEN + '&since=9&catalog_revision=4', 'the whole answer refreshed both tokens');
});

test('an answer without an integer catalog revision is asked with the version alone', async () => {
  // the shape the very first answers had: a version but no catalog token at all
  const without = harness();
  without.give(full(7, ['A', 'B']));
  await without.context.loadScreen();
  without.give(full(7, ['A', 'B']));
  await without.context.loadScreen();
  assert.equal(without.sent[1], SCREEN + '&since=7', 'no catalog token in the answer, so only since goes out');

  const unreadable = harness();
  unreadable.give({ decisions: full(8, ['A']).decisions, total: 1, version: 8, catalog_revision: null });
  await unreadable.context.loadScreen();
  unreadable.give(notChanged(8, 1));
  await unreadable.context.loadScreen();
  assert.equal(unreadable.sent[1], SCREEN + '&since=8', 'a null catalog token is not remembered either');
});

test('a whole answer with the same version but a moved catalog refill the table', async () => {
  // the server answers in full whenever the pair does not match; the page only
  // remembers what the answer carried - judging is the server's job
  const x = harness();
  x.give(full(7, ['A', 'B'], 3));
  await x.context.loadScreen();
  x.give(full(7, ['A', 'B'], 4));
  await x.context.loadScreen();
  assert.equal(x.sent[1], SCREEN + '&since=7&catalog_revision=3', 'the question carried the recorded pair');
  assert.deepEqual(keysOf(x.S.decisions), ['A', 'B'], 'the whole answer refilled the table');
  x.give(notChanged(7, 2, 4));
  await x.context.loadScreen();
  assert.equal(x.sent[2], SCREEN + '&since=7&catalog_revision=4', 'the fresh pair is the one asked with next');
});

test('screen and fulltext keep their two tokens apart', async () => {
  const x = harness({ keys: ['A', 'B'] });
  x.give(full(7, ['A', 'B'], 3));
  await x.context.loadScreen();
  x.give(full(5, ['A'], 30));
  await x.context.loadFulltext();
  assert.deepEqual(x.sent, [SCREEN, FULLTEXT]);
  x.give(notChanged(7, 2, 3));
  await x.context.loadScreen();
  assert.equal(x.sent[2], SCREEN + '&since=7&catalog_revision=3', 'the screen pair is intact');
  x.give(notChanged(5, 1, 30));
  await x.context.loadFulltext();
  assert.equal(x.sent[3], FULLTEXT + '&since=5&catalog_revision=30', 'each stage asks with its own pair');
});

test('screen and fulltext keep their versions apart and the two fetches out of scope stay without since', async () => {
  const x = harness({ keys: ['A', 'B'] });
  x.give(full(7, ['A', 'B']));
  await x.context.loadScreen();
  x.give(full(5, ['A']));
  await x.context.loadFulltext();
  assert.deepEqual(x.sent, [SCREEN, FULLTEXT]);
  x.give(notChanged(7, 2));
  await x.context.loadScreen();
  assert.equal(x.sent[2], SCREEN + '&since=7', 'the screen memory is intact');
  x.give(notChanged(5, 1));
  await x.context.loadFulltext();
  assert.equal(x.sent[3], FULLTEXT + '&since=5', 'a screen hit did not disturb the fulltext memory');
  x.give(full(9, ['A', 'B']));
  await x.context.loadScreen();
  assert.equal(x.sent[4], SCREEN + '&since=7');
  x.give(notChanged(5, 1));
  await x.context.loadFulltext();
  assert.equal(x.sent[5], FULLTEXT + '&since=5', 'a whole screen answer did not disturb the fulltext memory either');

  // the batch dialog of the reading workspace and the merge review fetch on their own, without a
  // version; these two places are out of scope for this change and must stay as they are
  const batch = between('async function openBatchScreening(', 'const reviewed = new Map', read('reading_workspace.js'));
  assert.ok(batch.includes("api(route)"), 'the batch dialog segment is the one that fetches the list');
  assert.ok(!batch.includes('since'), 'the batch dialog does not send a version');
  const merge = between('async function savedWorkFor(members){', 'const keeperFields', read('unified_import_workspace.js'));
  assert.ok(merge.includes("'/decisions'+scrQ()"), 'the merge review segment is the one that fetches the list');
  assert.ok(!merge.includes('since'), 'the merge review does not send a version');
});
