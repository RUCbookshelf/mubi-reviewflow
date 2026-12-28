'use strict';
/* Sentences that tell what happens on the page. The page code runs here with the document replaced by
   stands that only record what they are asked for.
   - The team appraisal card answers for the task version it was drawn under. Once the page is on
     another version its buttons send nothing; the card then says that the task was updated, by itself
     when the page looks at the task again and on a click.
   - A change of the rule for which references count as already settled gets a toast of its own.
   - The personal note button of the screening card is not left grey after the second card.
   - While only the front of a topic order is ready, the waiting line above the card says so next
     to its updating words.
   - The Russian confirmation of a looser settled rule spells one verb correctly. */
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const repo = process.env.RF_CORE_REPO || path.join(__dirname, '../..');
const read = name => fs.readFileSync(path.join(repo, 'custom_frontend', name), 'utf8');

/* A node that answers what it was asked for; nothing of the page's own element helper is needed. */
function makeNode(tag, attrs = {}, ...children) {
  const node = { tag, children: [], isConnected: true, textContent: '' };
  node.append = (...added) => { for (const child of added) if (child) node.children.push(child); };
  node.replaceChildren = (...added) => { node.children = added.filter(Boolean); };
  node.click = () => { if (!node.disabled && node.onclick) node.onclick({ preventDefault() {} }); };
  Object.assign(node, attrs);
  if (attrs.text != null) node.textContent = attrs.text;
  node.append(...children);
  return node;
}
const walk = (node, visit) => {
  if (!node || typeof node !== 'object') return;
  visit(node);
  for (const child of node.children || []) walk(child, visit);
};
const allNodes = root => { const found = []; walk(root, node => found.push(node)); return found; };
const findButton = (root, label) => allNodes(root).find(node => node.tag === 'button' && node.textContent === label);
const statusOf = root => allNodes(root).find(node => node.role === 'status');
const textOf = root => allNodes(root).map(node => node.textContent || '').join(' ');
const tick = async (turns = 4) => { for (let turn = 0; turn < turns; turn++) await new Promise(resolve => setTimeout(resolve, 0)); };
const between = (source, start, end) => {
  const at = source.indexOf(start);
  assert.ok(at >= 0, start);
  const to = source.indexOf(end, at);
  assert.ok(to > at, end);
  return source.slice(at, to);
};
function arabicDictionary() {
  const window = { RFLang: { register() {}, get: () => 'zh-CN', set() {} } };
  vm.runInNewContext(read('arabic_locale.js'), { window }, { filename: 'arabic_locale.js' });
  return Object.fromEntries(window.RFArabic.entries());
}
/* Every sentence of a page must exist in the ten interface languages and in Arabic. */
function translatedEverywhere(sentence) {
  const arabic = arabicDictionary();
  assert.ok(typeof arabic[sentence] === 'string' && arabic[sentence].trim(), `no Arabic for: ${sentence}`);
  return arabic;
}

/* ------------------------------------------------------------------ *
 * Team appraisal card: the page moved on to another version of the task.
 * ------------------------------------------------------------------ */
const appraisal = read('appraisal_workspace.js');
const UPDATED = '任务已更新，请刷新';
/* The card, the list of the cards on screen, and the lines that let the page's task refresh in. */
const teamSlice = between(appraisal, '  function teamActions()', '  window.AppraisalWorkspace = Object.freeze(');

function appraisalHarness() {
  const calls = [], events = {};
  const S = { task: { task_id: 'task-1' }, taskVersion: 3, user: { user_id: 7 }, screener: 'ada' };
  const held = [];
  const page = {
    el: makeNode, S, canTeam: true, toolId: 'rob2', runtimeMode: 'server', permissionRequest: null,
    showTab() {},
    node: (tag, text, attrs, ...children) => makeNode(tag, { ...(attrs || {}), text }, ...children),
    T: text => text,
    tr: (tag, key, attrs) => page.node(tag, key, attrs),
    button: (key, onclick) => makeNode('button', { text: key, onclick }),
    statusLine: () => makeNode('p', { class: 'hint', role: 'status', text: '' }),
    endpoint: () => '/api/tasks/task-1/appraisal',
    scope: () => [S.task.task_id, S.taskVersion, S.user?.user_id, S.screener].join('|'),
    queryTool: id => '?tool=' + id,
    unavailable: 'appraisal.unavailable',
    resultMessage: (data, fallback) => (data && data.message_key) || fallback,
    RFServerMessage: () => null,
    agreementResult: data => makeNode('div', { text: 'agreement ' + data.mark }),
    gradeResult: data => makeNode('div', { text: 'grade ' + data.mark }),
    api: route => new Promise(resolve => { calls.push({ route }); held.push(resolve); }),
    fileResponse: async route => { calls.push({ route }); },
    document: {
      addEventListener: (type, handler) => { events[type] = handler; },
      createElement: () => ({ textContent: '' }), head: { append() {} },
      querySelectorAll: () => [],
    },
  };
  vm.createContext(page);
  vm.runInContext(teamSlice, page);
  return {
    page, calls, events,
    teamActions: () => vm.runInContext('teamActions()', page),
    cardsOnScreen: () => vm.runInContext('teamCards.size', page),
    answer: data => { held.shift()(data); },
    buttons: card => allNodes(card).filter(node => node.tag === 'button'),
  };
}

test('while the page is on the task version the card was drawn under, its buttons work and the card says nothing', async () => {
  const h = appraisalHarness();
  const card = h.teamActions();
  findButton(card, 'appraisal.agreement').click();
  await tick();
  assert.deepEqual(h.calls.map(call => call.route), ['/api/tasks/task-1/appraisal/agreement?tool=rob2']);
  h.answer({ available: true, mark: 'now' });
  await tick();
  assert.ok(textOf(card).includes('agreement now'), 'the answer is drawn into the card');
  assert.equal(statusOf(card).textContent, '');
});

test('once the page is on another version of the task, a click sends nothing and the card says that the task was updated', async () => {
  const h = appraisalHarness();
  const card = h.teamActions();
  h.page.S.taskVersion += 1; // the page moved on after the card was drawn
  assert.equal(statusOf(card).textContent, '', 'nothing is said before anyone asks');
  for (const button of h.buttons(card)) button.click();
  await tick();
  assert.deepEqual(h.calls, [], 'nothing is asked of the server');
  assert.equal(statusOf(card).textContent, UPDATED);
});

test('the card says so by itself when the page looks at the task again, and a card drawn under the new version works', async () => {
  const h = appraisalHarness();
  const card = h.teamActions();
  h.page.S.taskVersion += 1;
  h.events['reviewflow:workflow-changed']();
  assert.equal(statusOf(card).textContent, UPDATED, 'said when the server reports a change in the task');
  const other = appraisalHarness();
  const second = other.teamActions();
  other.page.S.taskVersion += 1;
  other.events['reviewflow:workspace-changed']();
  assert.equal(statusOf(second).textContent, UPDATED, 'said when a workspace is entered');
  // A page that was refreshed draws the card under the version it is on: the buttons work again.
  const fresh = h.teamActions();
  findButton(fresh, 'appraisal.export').click();
  await tick();
  assert.deepEqual(h.calls.map(call => call.route), ['/api/tasks/task-1/appraisal/export?tool=rob2']);
  assert.equal(statusOf(fresh).textContent, '');
});

test('a card that was taken off the page is forgotten at the next look', () => {
  const h = appraisalHarness();
  const card = h.teamActions();
  assert.equal(h.cardsOnScreen(), 1);
  card.isConnected = false;
  h.teamActions();
  assert.equal(h.cardsOnScreen(), 1, 'only the card that is on screen is looked at');
});

test('an answer that arrives after the task moved on is not drawn, and the card says why', async () => {
  const h = appraisalHarness();
  const card = h.teamActions();
  findButton(card, 'appraisal.agreement').click();
  await tick();
  assert.equal(statusOf(card).textContent, 'appraisal.loading');
  h.page.S.taskVersion += 1;
  h.answer({ available: true, mark: 'late' });
  await tick();
  assert.ok(!textOf(card).includes('agreement late'), 'the late answer is not drawn');
  assert.equal(statusOf(card).textContent, UPDATED);
});

test('the sentence of the updated task is translated in the ten interface languages and in Arabic', () => {
  const rows = read('assessment_tables_locale.js').split('\n').filter(line => line.startsWith('task_updated|'));
  assert.equal(rows.length, 1, 'one row of the appraisal dictionary');
  const cells = rows[0].trim().split('|').slice(1);
  assert.equal(cells.length, 10);
  assert.equal(cells[0], UPDATED);
  assert.ok(cells.every(cell => cell.trim()), 'ten languages, none empty');
  const arabic = translatedEverywhere(UPDATED);
  assert.notEqual(arabic[UPDATED], cells[1], 'Arabic has its own sentence');
});

/* ------------------------------------------------------------------ *
 * A change of the rule for which references count as already settled, on a page that holds unsaved work.
 * The toast itself is exercised in frontend_settled_rule.test.cjs; here it is the sentence.
 * ------------------------------------------------------------------ */
const RULE_TOAST = '团队已更新新成员免筛条件。您的草稿已保留，筛选结果已确认的文献无法再次提交。';

/* One dictionary row that starts with a Chinese sentence, the way the interface dictionaries write them. */
function dictionaryCells(fileName, sentence) {
  const rows = read(fileName).split('\n').filter(line => line.trim().startsWith(`["${sentence}",`));
  assert.equal(rows.length, 1, `exactly one dictionary row for: ${sentence}`);
  const cells = vm.runInNewContext(`[${rows[0].trim().replace(/,$/, '')}]`)[0];
  assert.equal(cells.length, 10, sentence);
  return cells;
}

test('the toast for a change of the settled rule is one sentence in the ten interface languages and in Arabic, and says the three things', () => {
  const cells = dictionaryCells('workflow_locale.js', RULE_TOAST);
  assert.ok(cells.every(cell => typeof cell === 'string' && cell.trim()), 'ten languages, none empty');
  const arabic = translatedEverywhere(RULE_TOAST);
  // The team changed the rule, the draft is kept, and references that are already settled can no longer be voted on.
  for (const [text, words] of [[cells[0], ['团队已更新新成员免筛条件', '草稿已保留', '无法再次提交']],
    [cells[1], ['The team changed', 'Your draft is kept', 'no longer be voted on']],
    [arabic[RULE_TOAST], ['الفريق', 'مسودتك', 'التصويت']]]) {
    for (const word of words) assert.ok(text.includes(word), `${word} is missing from: ${text}`);
  }
  // The screening page has no entry called "refresh the policy"; the toast does not send anyone there.
  for (const text of [...cells, arabic[RULE_TOAST]]) {
    assert.ok(!/刷新策略|Refresh the policy|Actualisez la politique|Обновите политику|Actualice la política|方針を更新|Atualize a política|Richtlinie|Освежите политику|정책을 새로 고치고|السياسة/.test(text), text);
  }
});

/* ------------------------------------------------------------------ *
 * The personal note button of the screening card.
 * ------------------------------------------------------------------ */
const workspace = read('reading_workspace.js');
const html = fs.readFileSync(path.join(repo, 'custom_frontend/index.html'), 'utf8');
/* The one line of the screening page that greys out every control of the card while the next article loads. */
const greyLine = /\n[ \t]*(body\.querySelectorAll\('button,input,select'\)\.forEach\(control=>control\.disabled=true\);)/.exec(html);
assert.ok(greyLine, 'the screening page still greys out the card while the next article loads');
const lineStarting = prefix => {
  const rows = workspace.split('\n').filter(row => row.trimStart().startsWith(prefix));
  assert.equal(rows.length, 1, prefix);
  return rows[0];
};
/* The note button's helpers and dialog as the page has them, and the one that hands the button to a card. */
const noteScript = [lineStarting('const notePrefix = '), lineStarting('const currentKey = '),
  lineStarting('const titleOf = '), lineStarting('const button = '),
  between(workspace, '  function noteKey(view) {', '  window.WorkflowControls?.registerDraft(')].join('\n');
const mountLine = between(workspace, 'mountScreenNote(row){', '\n  };');

/* What the note needs of an element: it opens and closes, listens, and a click reaches its handler. */
function dom(tag, attrs = {}, ...children) {
  const node = { tag, attrs, children: [], listeners: {}, open: false, hidden: 'hidden' in attrs, disabled: false,
    classList: { names: new Set(), toggle(name, on) { if (on) this.names.add(name); else this.names.delete(name); } } };
  node.append = (...added) => { for (const child of added) if (child) node.children.push(child); };
  node.setAttribute = (name, value) => { node[name] = value; };
  node.addEventListener = (type, handler) => { (node.listeners[type] ||= []).push(handler); };
  node.showModal = () => { node.open = true; };
  node.close = () => { node.open = false; for (const handler of node.listeners.close || []) handler(); };
  node.focus = () => {};
  node.click = () => { if (!node.disabled && node.attrs.onclick) node.attrs.onclick(); };
  node.append(...children);
  return node;
}

function noteHarness() {
  const store = new Map();
  const pageState = { page: 'screen', user: { user_id: 7, username: 'ada' }, task: { task_id: 'task-1' } };
  // The note asks the view's source whose it is and whether the page is still on screen; this page answers
  // through the state below, as the source of the screening page does.
  const view = { stage: 'screen', active: null, source: {
    showing: () => pageState.page === 'screen',
    owner: () => ({userId: pageState.user?.user_id, username: pageState.user?.username, taskId: pageState.task?.task_id}),
  } };
  const page = {
    el: dom, window: {}, document: { body: { append() {} } },
    T: (key, ...args) => args.length ? key.replace(/\{(\d+)\}/g, (_, index) => args[index]) : key,
    S: pageState,
    localStorage: { getItem: key => store.has(key) ? store.get(key) : null,
      setItem: (key, value) => store.set(key, String(value)), removeItem: key => store.delete(key) },
    views: new Map([['screen', view]]),
  };
  vm.createContext(page);
  vm.runInContext(noteScript, page);
  // The button of the screening card, made the way the reading workspace makes it.
  const note = vm.runInContext("button('btn b-out sm rf-note-trigger', () => openNote(views.get('screen')))", page);
  view.note = note;
  view.noteLabel = dom('span', { class: 'rf-note-label' });
  return { page, view, note, store,
    ...vm.runInContext('({noteDialog, noteArticle, noteField, updateNotes, saveNote})', page) };
}

/* Cards the way the screening page draws them one after another: while an article loads every control
   on the card is greyed out (the page's own line), then the new card is drawn and the note button is
   handed to it. */
function screeningCards() {
  const h = noteHarness();
  const body = { controls: [], querySelectorAll() { return this.controls; },
    replaceChildren() { this.controls = []; } };
  const mount = vm.runInContext('({' + mountLine + '}).mountScreenNote', h.page);
  h.nextCard = key => {
    vm.runInNewContext(greyLine[1], { body });
    body.replaceChildren();
    const row = dom('div', { class: 'row scr-decisions' }, dom('button', { id: 'btnInc' }), dom('button', { id: 'btnExc' }));
    body.controls = [...row.children];
    h.view.active = { zotero_key: key, title: 'Study ' + key };
    h.updateNotes(h.view);
    mount(row);
    body.controls.push(h.note);
    return row;
  };
  return { ...h, body, mount };
}

test('the screening page greys out the note button together with the rest of the card while the next article loads', () => {
  const h = screeningCards();
  h.nextCard('K1');
  assert.equal(h.note.disabled, false, 'the first card is drawn into an empty card: nothing greys the button out');
  vm.runInNewContext(greyLine[1], { body: h.body });
  assert.equal(h.note.disabled, true, 'from then on the button sits on the card and is greyed out with it');
});

test('the note button can be clicked on every card one after another: it opens the note of the article on that card and saves it', async () => {
  const h = screeningCards();
  for (const key of ['K1', 'K2', 'K3', 'K4']) {
    h.nextCard(key);
    assert.equal(h.note.disabled, false, `card ${key}: the button is not grey`);
    assert.equal(h.note.hidden, false, `card ${key}: the button is shown`);
    h.note.click();
    assert.equal(h.noteDialog.open, true, `card ${key}: the note dialog opens`);
    assert.equal(h.noteArticle.textContent, 'Study ' + key, `card ${key}: the dialog names the article on the card`);
    h.noteField.value = 'note on ' + key;
    assert.equal(await h.saveNote(), true, `card ${key}: the note is saved`);
    assert.equal(h.noteDialog.open, false, `card ${key}: the dialog closes`);
    assert.equal(h.store.size, Number(key.slice(1)), `card ${key}: one stored note per card so far`);
  }
});

test('the button says that a note is saved for an article that has one, and not for the others', async () => {
  const h = screeningCards();
  h.nextCard('K1');
  h.note.click();
  h.noteField.value = 'keep this';
  assert.equal(await h.saveNote(), true);
  assert.equal(h.note.title, 'reading.note_saved');
  assert.ok(h.note.classList.names.has('has-note'));
  h.nextCard('K2');
  assert.equal(h.note.title, 'reading.note', 'another article has no note yet');
  h.nextCard('K1');
  assert.equal(h.note.disabled, false);
  assert.equal(h.note.title, 'reading.note_saved', 'back on the first article the button says the note is there');
  h.note.click();
  assert.equal(h.noteDialog.open, true);
  assert.equal(h.noteField.value, 'keep this', 'the saved note is in the dialog');
});

/* ------------------------------------------------------------------ *
 * While only the front of a large topic order is ready, the waiting line above the screening card
 * keeps "updating the ranking" and says next to it that the rest follows the import order.
 * The line itself is exercised in screen_reader_e10.test.cjs; here it is the sentence and the page.
 * ------------------------------------------------------------------ */
const CLUSTER_LINE = '列表前部的文献已按主题排序，其余文献暂按导入顺序排列。';

test('the sentence about the rest of a topic order is translated in the ten interface languages and in Arabic', () => {
  const cells = dictionaryCells('workflow_locale.js', CLUSTER_LINE);
  assert.ok(cells.every(cell => typeof cell === 'string' && cell.trim()), 'ten languages, none empty');
  translatedEverywhere(CLUSTER_LINE);
});

test('the page hands that sentence to the line while only the front of the order is in, and the updating words otherwise', () => {
  const notice = between(html, 'function alRankNotice() {', 'async function watchALRank(');
  assert.ok(notice.includes(`'${CLUSTER_LINE}'`), 'the sentence is named where the line is told what to say');
  assert.ok(notice.includes("'排序更新中…'"), 'and so are the updating words');
  const reader = read('screen_reader.js');
  const line = between(reader, '  function ranking(on){', '  /* ---- F28');
  assert.ok(line.includes("el('span',{text:T('排序更新中…')})"), 'the line always carries the updating words');
  assert.ok(line.includes('el(\'span\',{class:\'rf-screen-ranking-detail\',hidden:\'\'})'), 'and a place for the added sentence');
});

/* ------------------------------------------------------------------ *
 * The confirmation asked before the settled rule is made looser: one Russian word is spelled correctly.
 * ------------------------------------------------------------------ */
const LOOSER_QUESTION = '是否将新成员免筛条件由「{0}」调整为「{1}」？新条件立即生效，适用于所有历史记录。符合条件的文献无需重复筛选，已提交的结果予以保留。系统将补录缺失的完成记录。若同一文献存在相互矛盾且效力相同的记录，该文献将暂时无法操作，也不计入完成数。';

test('the Russian confirmation of a looser settled rule spells the verb correctly', () => {
  const vocabulary = read('interface_locale.js');
  assert.ok(!vocabulary.includes('отбираять'), 'the misspelling is gone from the dictionary');
  const cells = dictionaryCells('interface_locale.js', LOOSER_QUESTION);
  assert.ok(cells[3].includes('больше не нужно отбирать тем'), cells[3]);
  assert.equal(cells.filter(cell => cell.includes('отбираять')).length, 0);
});
