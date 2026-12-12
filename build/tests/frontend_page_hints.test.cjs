'use strict';
/* Sentences that tell what happens on the page. The page code runs here with the document replaced by
   stands that only record what they are asked for.
   - The team appraisal card answers for the task version it was drawn under. Once the page is on
     another version its buttons send nothing; the card then says that the task was updated, by itself
     when the page looks at the task again and on a click.
   (The other sentences have their own sections further down.) */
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
