const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

/* On a server, the team panel of a team task has one row: which references
   count as already settled when a new member joins. The owner picks one of
   three rules and is told the consequence first; everyone else only reads. */
const root = path.resolve(__dirname, '../..');
const html = fs.readFileSync(path.join(root, 'custom_frontend/index.html'), 'utf8');
const start = html.indexOf('const SETTLED_RULES = [');
const script = html.slice(start, html.indexOf('\nasync function refreshTeam(', start));
const panelStart = html.indexOf('async function refreshTeam() {');
const panelScript = html.slice(panelStart,
  html.indexOf('\n/* A task created before team features existed', panelStart));
const vocabulary = fs.readFileSync(path.join(root, 'custom_frontend/interface_locale.js'), 'utf8');

const CAPTION = '新成员免筛条件（已裁决文献均免筛）';
const RULES = [
  {value: 'any_screener', name: '认可单人筛选结果', note: '仅一人负责筛选时，该成员完成筛选即可。多人负责时，须全员完成且意见一致。'},
  {value: 'two_in_agreement', name: '至少两名筛选员意见一致（默认）', note: '负责该文献的筛选员须全部完成筛选且意见一致。仅有一名筛选员时，新成员仍需筛选。'},
  {value: 'adjudicated_only', name: '仅限已裁决的文献',
    note: '未经裁决的文献，即使原筛选员意见一致，新成员仍需筛选。'}];
const STRICTER = '是否将新成员免筛条件由「{0}」调整为「{1}」？不再符合条件的文献将重新列入待筛列表，仅限尚未提交筛选结果的成员处理。已提交的结果予以保留，无需重复提交。';
const LOOSER = '是否将新成员免筛条件由「{0}」调整为「{1}」？新条件立即生效，适用于所有历史记录。符合条件的文献无需重复筛选，已提交的结果予以保留。系统将补录缺失的完成记录。若同一文献存在相互矛盾且效力相同的记录，该文献将暂时无法操作，也不计入完成数。';
const SENT = {url: '/api/tasks/task-9/collaboration/settled-rule'};

/* Stands in for the page's own element helper: what the attributes say is what
   the node answers when it is asked for its value, id or text. */
function el(tag, attrs = {}, ...children) {
  const node = {tag, attrs, children: [], listeners: {}, textContent: attrs.text ?? '',
    hidden: 'hidden' in attrs, disabled: false, checked: false, dataset: {},
    value: attrs.value ?? '', id: attrs.id ?? '', type: attrs.type ?? '',
    addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); },
    replaceChildren(...items) { this.children = [...items]; },
    append(...items) { this.children.push(...items); },
    querySelector() { return null; },
    async change() { for (const handler of this.listeners.change || []) await handler(); }};
  for (const child of children.flat(Infinity)) if (child !== null && child !== undefined) node.children.push(child);
  return node;
}

/* Draws the row once, the way the panel does, with the team mutation helper
   standing in for the page's own one (it swallows a refusal, reloads the two
   lists and reports the outcome). */
async function open(data, options = {}) {
  const nodes = {'#teamSettledRule': el('div'), '#teamMessage': el('p')};
  const calls = [];
  const confirmations = [];
  const context = {el, T: (key, ...args) => args.length ? `${key}|${args.join('|')}` : key,
    $: selector => nodes[selector], S: {task: {task_id: 'task-9'}}, teamMutationTaskId: null,
    RFConfirm: async box => { confirmations.push(box.message); return options.confirm !== false; },
    api: async (url, init) => {
      calls.push({url, init});
      if (options.fail) throw options.fail;
      return options.answer || {};
    },
    loadTasks: async () => { calls.push({refreshed: 'tasks'}); },
    refreshTeam: async () => { calls.push({refreshed: 'team'}); },
    toast: (text, kind) => calls.push({toast: [text, kind]})};
  context.mutateTeamMember = async (taskId, action, successMessage) => {
    context.teamMutationTaskId = taskId;
    let failure = null;
    try { await action(); } catch (error) { failure = error; }
    finally { context.teamMutationTaskId = null; }
    await context.loadTasks();
    await context.refreshTeam();
    if (failure) nodes['#teamMessage'].textContent = failure.message;
    else calls.push({toast: [successMessage, 'inc']});
  };
  vm.createContext(context);
  vm.runInContext(script, context);
  context.renderSettledRule('task-9', data);
  return {box: nodes['#teamSettledRule'], message: nodes['#teamMessage'], calls, confirmations, context};
}

function radios(box) {
  return box.children.slice(1).map(row => row.children[0]);
}

function chosen(inputs) {
  return inputs.map(input => input.checked);
}

/* What the page hands out was made on its side of the fence; compare the content. */
const plain = value => JSON.parse(JSON.stringify(value));

async function pick(input) {
  input.checked = true;
  await input.change();
}

const PUT = rule => ({url: SENT.url, init: {method: 'PUT', body: {settled_rule: rule}}});
const WARN = {toast: ['免筛条件已更新，部分完成记录未能补录。系统将在下次成员名单变更时重试。', 'warn']};
const DONE = name => ({toast: [`已改为「{0}」|${name}`, 'inc']});
const RELOADED = [{refreshed: 'tasks'}, {refreshed: 'team'}];

const ownerView = rule => ({can_manage: true, legacy_registration: 'registered',
  settled_rule: {settled_rule: rule}});

test('the row names the setting and lists the three rules, each with one plain sentence, the current one chosen', async () => {
  const {box} = await open(ownerView('two_in_agreement'));
  assert.equal(box.hidden, false);
  assert.equal(box.children[0].attrs.text, CAPTION);
  const inputs = radios(box);
  assert.deepEqual(inputs.map(input => input.value), RULES.map(rule => rule.value));
  inputs.forEach((input, index) => {
    assert.equal(input.attrs.type, 'radio');
    const label = box.children[index + 1].children[1];
    assert.equal(label.children[0].attrs.text, RULES[index].name);
    assert.equal(label.children[1].attrs.text, RULES[index].note);
  });
});

test('the owner may pick another rule: the current one is chosen, the others are not, and nothing is disabled', async () => {
  const {box} = await open(ownerView('any_screener'));
  const inputs = radios(box);
  assert.deepEqual(chosen(inputs), [true, false, false]);
  assert.ok(inputs.every(input => input.disabled === false));
  assert.ok(inputs.every(input => input.listeners.change.length === 1));
});

test('a member who is not the owner sees the setting read-only, and a change never reaches the server', async () => {
  const {box, calls, confirmations} = await open({can_manage: false, legacy_registration: 'registered',
    settled_rule: {settled_rule: 'two_in_agreement'}});
  const inputs = radios(box);
  assert.ok(inputs.every(input => input.disabled === true));
  assert.deepEqual(chosen(inputs), [false, true, false]);
  await pick(inputs[2]);
  assert.deepEqual(calls, []);
  assert.deepEqual(confirmations, []);
  assert.deepEqual(chosen(inputs), [false, true, false], 'the choice stays on the current rule');
});

test('an owner whose old team libraries are not registered yet cannot change the rule either', async () => {
  const {box, calls} = await open({can_manage: true, legacy_registration: 'unregistered',
    settled_rule: {settled_rule: 'two_in_agreement'}});
  const inputs = radios(box);
  assert.ok(inputs.every(input => input.disabled === true));
  await pick(inputs[0]);
  assert.deepEqual(calls, []);
});

test('confirming sends the chosen rule and the change is reported', async () => {
  const {box, calls, confirmations} = await open(ownerView('two_in_agreement'),
    {answer: {settled_rule: 'adjudicated_only', catch_up: {committed: true}}});
  await pick(radios(box)[2]);
  assert.equal(confirmations.length, 1);
  assert.deepEqual(plain(calls), [PUT('adjudicated_only'), ...RELOADED, DONE('仅限已裁决的文献')]);
});

test('nothing is sent when the owner cancels, and the choice goes back to the current rule', async () => {
  const {box, calls, confirmations} = await open(ownerView('two_in_agreement'), {confirm: false});
  const inputs = radios(box);
  await pick(inputs[0]);
  assert.equal(confirmations.length, 1);
  assert.deepEqual(calls, []);
  assert.deepEqual(chosen(inputs), [false, true, false]);
});

test('making the rule stricter and making it looser each get their own account of what happens next', async () => {
  const stricter = await open(ownerView('any_screener'));
  await pick(radios(stricter.box)[2]);
  assert.deepEqual(stricter.confirmations, [`${STRICTER}|认可单人筛选结果|仅限已裁决的文献`]);
  const looser = await open(ownerView('adjudicated_only'));
  await pick(radios(looser.box)[0]);
  assert.deepEqual(looser.confirmations, [`${LOOSER}|仅限已裁决的文献|认可单人筛选结果`]);
  assert.notEqual(STRICTER, LOOSER);
  assert.ok(stripped(LOOSER).includes('无需重复筛选'));
  assert.ok(stripped(STRICTER).includes('无需重复提交'));
  assert.ok(stripped(STRICTER).includes('重新列入待筛列表，仅限尚未提交筛选结果的成员处理'));
});

function stripped(sentence) {
  return sentence.slice(sentence.indexOf('？') + 1);
}

test('a value that is not one of the three rules is not sent', async () => {
  const {calls, context} = await open(ownerView('two_in_agreement'));
  let restored = 0;
  await context.changeSettledRule('task-9', 'loose', 'two_in_agreement', () => { restored += 1; });
  await context.changeSettledRule('task-9', 'adjudicated_only', 'adjudicated_only', () => { restored += 1; });
  assert.deepEqual(calls, []);
  assert.equal(restored, 2);
});

test('a refused change is shown on the panel and the choice goes back to the current rule', async () => {
  const refused = Object.assign(new Error('只有负责人可以改这一项。'), {status: 403});
  const {box, message, calls} = await open(ownerView('two_in_agreement'), {fail: refused});
  const inputs = radios(box);
  await pick(inputs[2]);
  assert.deepEqual(plain(calls.filter(call => call.url)), [PUT('adjudicated_only')]);
  assert.equal(message.textContent, '只有负责人可以改这一项。');
  assert.deepEqual(chosen(inputs), [false, true, false]);
  assert.equal(calls.filter(call => call.toast).length, 0);
});

test('a change that went through although its follow-up records were not written is reported as a warning', async () => {
  const {box, calls} = await open(ownerView('two_in_agreement'),
    {answer: {settled_rule: 'any_screener', catch_up: {committed: false}}});
  await pick(radios(box)[0]);
  assert.deepEqual(plain(calls.filter(call => call.toast)), [WARN, DONE('认可单人筛选结果')]);
});

test('without the setting in the team data (a desktop, or the setting switched off) the row stays empty and hidden', async () => {
  for (const data of [{can_manage: true, legacy_registration: 'registered'},
    {can_manage: true, settled_rule: null}, {can_manage: true, settled_rule: {}}]) {
    const {box} = await open(data);
    assert.equal(box.hidden, true, JSON.stringify(data));
    assert.equal(box.children.length, 0, JSON.stringify(data));
  }
});

/* The same two pieces of page code, this time driven through the panel's own
   refresh, as a browser would. */
async function openPanel(mode) {
  let progress = {can_manage: true, legacy_registration: 'registered', owner_user_id: 'owner',
    active_screeners: [], active_screeners_status: 'ok', members: [],
    settled_rule: {settled_rule: 'two_in_agreement'}};
  /* The page ships the row hidden inside the panel. */
  const nodes = {'#teamPanel': el('section'), '#teamSettledRule': el('div', {hidden: ''}),
    '#teamMessage': el('p'), '#teamInvite': el('div'), '#teamList': el('div')};
  const calls = [];
  const context = {el, T: (key, ...args) => args.length ? `${key}|${args.join('|')}` : key,
    $: selector => nodes[selector], S: {task: {task_id: 'task-9'}}, teamMutationTaskId: null,
    teamVersion: 0, runtimeMode: mode, taskApi: () => '/api/tasks/task-9',
    document: {documentElement: {lang: 'en'}}, renderTeamRepair: () => {}, teamMemberRow: () => el('div'),
    renderOwnerRegistration: () => {}, window: {}, refreshArbitrationReadiness() {},
    RFConfirm: async () => true,
    api: async (url, init = {}) => {
      calls.push({url, init});
      if (url.endsWith('/team-progress')) return progress;
      if (url.endsWith('/business-role')) return {roles: []};
      assert.equal(url, SENT.url, `unexpected request: ${url}`);
      progress = {...progress, settled_rule: {settled_rule: init.body.settled_rule}};
      return {settled_rule: init.body.settled_rule, catch_up: {committed: true}};
    },
    loadTasks: async () => { calls.push({refreshed: 'tasks'}); },
    toast: (text, kind) => calls.push({toast: [text, kind]})};
  context.mutateTeamMember = async (taskId, action, successMessage) => {
    context.teamMutationTaskId = taskId;
    let failure = null;
    try { await action(); } catch (error) { failure = error; }
    finally { context.teamMutationTaskId = null; }
    await context.loadTasks();
    await context.refreshTeam();
    if (failure) nodes['#teamMessage'].textContent = failure.message;
    else calls.push({toast: [successMessage, 'inc']});
  };
  vm.createContext(context);
  vm.runInContext(`${script}\n${panelScript}`, context);
  return {panel: nodes['#teamPanel'], box: nodes['#teamSettledRule'], calls, context};
}

test('on a server the panel refresh draws the row, and after a change it is redrawn with the new rule', async () => {
  const {panel, box, calls, context} = await openPanel('server');
  await context.refreshTeam();
  assert.equal(panel.hidden, false);
  assert.equal(box.hidden, false);
  const inputs = radios(box);
  assert.deepEqual(chosen(inputs), [false, true, false]);
  await pick(inputs[2]);
  assert.deepEqual(plain(calls.filter(call => call.url === SENT.url)), [PUT('adjudicated_only')]);
  assert.deepEqual(chosen(radios(box)), [false, false, true], 'the row shows the rule the server now has');
  assert.deepEqual(plain(calls.filter(call => call.toast)), [DONE('仅限已裁决的文献')]);
});

test('on a desktop the panel never asks for the team data and the row stays hidden', async () => {
  const {box, calls, context} = await openPanel('desktop');
  await context.refreshTeam();
  assert.deepEqual(calls, []);
  assert.equal(box.hidden, true);
  assert.equal(box.children.length, 0);
});

test('when the team data can no longer be read the row is cleared and hidden', async () => {
  const {box, context} = await openPanel('server');
  await context.refreshTeam();
  assert.equal(box.hidden, false);
  context.api = async () => { throw new Error('任务数据暂时读不到。'); };
  await context.refreshTeam();
  assert.equal(box.hidden, true);
  assert.equal(box.children.length, 0);
});

test('the page holds the row inside the team panel, starting hidden', () => {
  const tag = html.match(/<div class="team-settled-rule" id="teamSettledRule" hidden role="group" aria-label="([^"]+)"><\/div>/);
  assert.ok(tag, 'the team panel must contain the hidden row');
  assert.equal(tag[1], CAPTION);
  assert.ok(html.indexOf('id="teamSettledRule"') > html.indexOf('id="teamPanel"'));
  assert.ok(html.indexOf('id="teamSettledRule"') < html.indexOf('id="teamMessage"'));
});

function arabicDictionary() {
  const window = {RFLang: {register() {}, get: () => 'zh-CN', set() {}}};
  vm.runInNewContext(fs.readFileSync(path.join(root, 'custom_frontend/arabic_locale.js'), 'utf8'),
    {window}, {filename: 'arabic_locale.js'});
  return Object.fromEntries(window.RFArabic.entries());
}

test('every sentence of the row is translated in the ten interface languages and in Arabic', () => {
  const arabic = arabicDictionary();
  const sentences = [CAPTION, STRICTER, LOOSER, '已改为「{0}」',
    '免筛条件已更新，部分完成记录未能补录。系统将在下次成员名单变更时重试。',
    ...RULES.flatMap(rule => [rule.name, rule.note])];
  assert.equal(sentences.length, 11);
  for (const source of sentences) {
    const row = dictionaryRow(source);
    assert.ok(row, `no dictionary row for: ${source}`);
    const cells = vm.runInNewContext(`[${row.trim().replace(/,$/, '')}]`)[0];
    assert.equal(cells.length, 10, source);
    assert.ok(cells.every(cell => typeof cell === 'string' && cell.trim()), source);
    assert.ok(typeof arabic[source] === 'string' && arabic[source].trim(), `no Arabic for: ${source}`);
  }
  for (const source of [STRICTER, LOOSER]) {
    const cells = vm.runInNewContext(`[${dictionaryRow(source).trim().replace(/,$/, '')}]`)[0];
    assert.ok(cells.every(cell => cell.includes('{0}') && cell.includes('{1}')), source);
  }
});

/* The one shared row that starts with this Chinese sentence. */
function dictionaryRow(source) {
  const rows = vocabulary.split('\n').filter(line => line.trim().startsWith(`["${source}",`));
  assert.equal(rows.length, 1, `exactly one dictionary row for: ${source}`);
  return rows[0];
}

test('every sentence the row shows comes from the shared dictionary, so the page never shows a Chinese fallback', () => {
  for (const match of script.matchAll(/T\('([^']+)'/g)) dictionaryRow(match[1]);
  assert.ok(script.includes('T(rule.name)') && script.includes('T(rule.note)'));
});

/* Changing the rule moves references in and out of every queue without touching the
   stage settings, so the page's own refresh has to fetch the open queue again for it.
   The refresh policy of workflow_controls.js runs here with everything around it replaced
   by stands that only record what it asks for. */
const controls = fs.readFileSync(path.join(root, 'custom_frontend/workflow_controls.js'), 'utf8');
const policyStart = controls.indexOf('  async function refreshPolicy(reason=');
assert.ok(policyStart > 0);
const refreshPolicySource = controls.slice(policyStart,
  controls.indexOf('  function pollNotice(', policyStart));

function openScreeningPage() {
  const reloads = [], settingsReads = [], toasts = [];
  const stage = {mode: 'all', source_ids: []};
  const answer = version => ({version, stages: {screen: {...stage}, fulltext: {...stage}}, submission_evidence: {}});
  let reply = answer(1);
  const S = {task: {task_id: 'task-9'}, user: {user_id: 1}, page: 'screen'};
  const W = {anyDirty: () => false, settingsDirty: () => false, clearRecovery() {}};
  const page = {S, W, window: {}, autoReload: false, deferredRefresh: false, refreshTicket: 0, editRevision: 0,
    settings: null, draft: null, pendingStages: new Set(), pendingPolicyReview: false, pendingPolicyRefresh: false,
    queues: {}, items: {}, stages: ['screen', 'fulltext'], loadBinaryReset() {}, policyEditor() {},
    renderCurrentTask() {}, retainDraft() {}, pendingWork: () => false, policyDraftDirty: () => false,
    T: text => text, loadReasons: async () => {},
    /* What the page holds for an element it asks for (the settings notice, the recovery box). */
    $: () => ({textContent: '', hidden: true, disabled: false}),
    policySignature: current => JSON.stringify(current.stages),
    stageSignature: (current, name) => JSON.stringify(current.stages[name]),
    scope: () => 'task-9|1', taskApi: () => '/api/tasks/task-9',
    api(url) {
      if (!url.endsWith('/workflow-settings')) return Promise.resolve([]);
      settingsReads.push(url);
      return Promise.resolve(reply);
    },
    automaticReload: async (stage, options) => { reloads.push([stage, options.scope]); },
    toast: (text, kind) => { toasts.push([text, kind]); }};
  vm.createContext(page);
  vm.runInContext(refreshPolicySource, page);
  return {page, S, W, reloads, settingsReads, toasts, answerWith: version => { reply = answer(version); }};
}

test('an open screening page fetches its queue again when the settled rule changes, though the stage settings did not', async () => {
  const f = openScreeningPage();
  await f.page.refreshPolicy('poll');
  await f.page.refreshPolicy('poll');
  assert.deepEqual(f.reloads, [], 'nothing changed: no second queue request');
  await f.page.refreshPolicy('settled-rule.changed');
  assert.deepEqual(f.reloads, [['screen', 'task-9|1']]);
  assert.equal(f.settingsReads.length, 3);
});

test('a settled rule change reloads only the queue that is open and only when a reload is asked for', async () => {
  const notAsked = openScreeningPage();
  await notAsked.page.refreshPolicy('poll');
  await notAsked.page.refreshPolicy('settled-rule.changed', false);
  assert.deepEqual(notAsked.reloads, []);
  const elsewhere = openScreeningPage();
  elsewhere.S.page = 'settings';
  await elsewhere.page.refreshPolicy('poll');
  await elsewhere.page.refreshPolicy('settled-rule.changed');
  assert.deepEqual(elsewhere.reloads, [], 'no queue is open on that page');
});

test('a settled rule change reloads the full-text queue too when that is the open one', async () => {
  const f = openScreeningPage();
  f.S.page = 'fulltext';
  await f.page.refreshPolicy('poll');
  await f.page.refreshPolicy('settled-rule.changed');
  assert.deepEqual(f.reloads, [['fulltext', 'task-9|1']]);
});

/* What the person is told: the team changed which references count as already settled, the draft is
   kept, and references that are already settled can no longer be voted on. */
const RULE_TOAST = '团队已更新新成员免筛条件。您的草稿已保留，筛选结果已确认的文献无法再次提交。';

test('with unsaved work on the page the person is told, in plain words, that the team changed the rule and the draft is kept', async () => {
  const f = openScreeningPage();
  f.W.anyDirty = () => true; // the page holds a decision that was not saved yet
  await f.page.refreshPolicy('poll');
  await f.page.refreshPolicy('settled-rule.changed');
  assert.deepEqual(f.toasts, [[RULE_TOAST, 'info']]);
});

test('the sentence about reviewing the workflow settings stays with the workflow settings', () => {
  const aboutSettings = 'Workflow changed. Your draft is retained. Refresh the policy, review the changes and retry.';
  // Inside the refresh policy it is left in one place: the notice of the settings page. It is no toast.
  assert.equal(refreshPolicySource.split(aboutSettings).length - 1, 1);
  assert.ok(!refreshPolicySource.includes(`toast(T('${aboutSettings}')`));
  // The rest of the page keeps it for a change of the workflow settings and for a refused save.
  assert.ok(controls.split(aboutSettings).length - 1 >= 3);
});

test('a page without unsaved work is not told anything when the rule changes', async () => {
  const f = openScreeningPage();
  await f.page.refreshPolicy('poll');
  await f.page.refreshPolicy('settled-rule.changed');
  assert.deepEqual(f.toasts, []);
  assert.deepEqual(f.reloads, [['screen', 'task-9|1']]);
});

/* Leaving a task while its settings are still being read. The read that comes
   back late belongs to a task the page is no longer in, so it says nothing:
   the page had already dropped it and started one for the task it is on.
   Before, it raised "The task changed. Reload the queue." and the page showed
   that as a warning the moment a task that was just built or just imported
   was entered. W.refresh of workflow_controls.js runs here with the read
   replaced by a stand the test holds and lets go; a read that ends without
   settings while the page is still in the same task is still reported. */
const refreshStart = controls.indexOf('  W.refresh=async(reason=');
assert.ok(refreshStart > 0);
const refreshSource = controls.slice(refreshStart, controls.indexOf('  W.guard=async()=>{', refreshStart));

function openRefreshingPage({fail = null, set = false} = {}) {
  const S = {task: {task_id: 'task-a'}, user: {user_id: 1}};
  let release;
  const waiting = new Promise(resolve => { release = resolve; });
  const page = {S, W: {}, settings: null, policyFlight: null, autoReload: null, nextPollAt: 0, pollFailures: 0,
    pollNotice() {}, T: text => text,
    scope: () => [S.task?.task_id, S.user?.user_id].join('|'),
    refreshPolicy: async () => {
      await waiting;
      if (fail) throw fail;
      if (set) page.settings = {version: 1};
    }};
  vm.createContext(page);
  vm.runInContext(refreshSource, page);
  /* What task-context-changed does when the page moves to another task: the
     read on its way is dropped and the settings are cleared. */
  const leave = () => { S.task.task_id = 'task-b'; page.policyFlight = null; page.settings = null; };
  return {W: page.W, page, leave, release: () => release()};
}

test('a settings read that comes back after the page left its task says nothing', {timeout: 5000}, async () => {
  const f = openRefreshingPage();
  const read = f.W.refresh('context', false);
  f.leave();
  f.release();
  await assert.doesNotReject(read);
});

test('a read that waited on another read of the task the page left says nothing either', {timeout: 5000}, async () => {
  const f = openRefreshingPage();
  const first = f.W.refresh('context', false);
  const waiter = f.W.refresh('entry', false);
  assert.equal(f.page.policyFlight?.scope, 'task-a|1');
  f.leave();
  f.release();
  await assert.doesNotReject(first);
  await assert.doesNotReject(waiter);
});

test('a read of the task the page left that fails says nothing', {timeout: 5000}, async () => {
  const f = openRefreshingPage({fail: new Error('boom')});
  const read = f.W.refresh('context', false);
  f.leave();
  f.release();
  await assert.doesNotReject(read);
});

test('a read of the task the page is still in that ends without settings is still reported', {timeout: 5000}, async () => {
  const f = openRefreshingPage();
  const read = f.W.refresh('context', false);
  f.release();
  await assert.rejects(read, /The task changed\. Reload the queue\./);
});

test('a failed read of the task the page is still in is still reported', {timeout: 5000}, async () => {
  const f = openRefreshingPage({fail: new Error('boom')});
  const read = f.W.refresh('context', false);
  f.release();
  await assert.rejects(read, /boom/);
});

test('a read that ends well for the task the page is still in gives the settings back', {timeout: 5000}, async () => {
  const f = openRefreshingPage({set: true});
  const read = f.W.refresh('context', false);
  f.release();
  assert.equal(await read, f.page.settings);
});

/* Two places of the page act right after a refresh returned. When the page left its task meanwhile
   the refresh now returns quietly, so those places must not go on with the task the page is in now:
   the queue open at the load of the page is not reloaded, and "Saved." is not said. */
test('after a refresh that came back on another task nothing more is done for that other task', () => {
  const load = controls.slice(controls.indexOf("window.addEventListener('load',"));
  assert.ok(load.includes('await W.refresh(\'bootstrap\',false);if(requested!==scope())return;'),
    'the queue open at the load of the page is reloaded only while the page is still in the same task');
  assert.ok(controls.includes('await W.refresh(\'saved\');if(current!==scope())return false;'),
    '"Saved." is said only for the task whose settings were saved');
});
