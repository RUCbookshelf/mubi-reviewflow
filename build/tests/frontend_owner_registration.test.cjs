const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

/* A task created before team features existed has no owner on record. On a server
   the team panel then offers a past participant of the task to register as its
   owner; for every other failure the panel stays as it was. */
const root = path.resolve(__dirname, '../..');
const html = fs.readFileSync(path.join(root, 'custom_frontend/index.html'), 'utf8');
const start = html.indexOf('function renderOwnerRegistration(');
const script = html.slice(start, html.indexOf('\nasync function removeTeamMember', start));
const vocabulary = fs.readFileSync(path.join(root, 'custom_frontend/interface_locale.js'), 'utf8');
const NO_OWNER = {messageKey: 'coding.collaboration_owner_unset'};

function element(tag, attrs = {}) {
  return {tag, attrs, children: [], listeners: {}, textContent: '', disabled: false,
    addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); },
    replaceChildren(...items) { this.children = [...items]; },
    append(...items) { this.children.push(...items); },
    async click() { for (const handler of this.listeners.click || []) await handler(); }};
}

async function open(error, {confirm = true, fail = null, hooks = {}} = {}) {
  const nodes = {'#teamRepair': element('div'), '#teamMessage': element('p')};
  const calls = [];
  const context = {el: element, T: (key) => key, $: selector => nodes[selector],
    S: {task: {task_id: 'task-9'}}, teamMutationTaskId: null,
    RFConfirm: async () => confirm,
    api: async (url, options) => {
      calls.push({url, options});
      if (fail) throw fail;
      if (hooks.afterRegistration) hooks.afterRegistration(context);
    },
    loadTasks: async () => {
      calls.push({refreshed: 'tasks'});
      if (hooks.whileReloading) hooks.whileReloading(context);
      if (hooks.taskListFails) throw hooks.taskListFails;
    },
    refreshTeam: async () => {
      calls.push({refreshed: 'team'});
      /* The real panel starts a successful redraw by clearing its message line. */
      nodes['#teamMessage'].textContent = '';
    },
    toast: (text, kind) => calls.push({toast: [text, kind]})};
  vm.createContext(context);
  vm.runInContext(script, context);
  context.renderOwnerRegistration('task-9', error);
  return {box: nodes['#teamRepair'], message: nodes['#teamMessage'], calls};
}

test('a task without an owner on record offers a past participant to register as its owner', async () => {
  const {box, calls} = await open(NO_OWNER);
  assert.equal(box.hidden, false);
  assert.equal(box.children.length, 1);
  const button = box.children[0];
  assert.equal(button.tag, 'button');
  assert.equal(button.attrs.text, '重新登记负责人');
  await button.click();
  assert.equal(JSON.stringify(calls), JSON.stringify([
    {url: '/api/tasks/task-9/collaboration/rebind', options: {method: 'POST', body: {confirm: true}}},
    {refreshed: 'tasks'}, {refreshed: 'team'}, {toast: ['已重新登记负责人。', 'inc']}]));
  assert.equal(button.disabled, true, 'after a registration the button has nothing left to do');
});

test('a second registration cannot be sent while the lists are still reloading', async () => {
  /* The server would refuse it although the first one succeeded, and the refusal
     would land on the panel next to the confirmation. */
  let disabledMeanwhile = null;
  const {box, calls} = await open(NO_OWNER, {hooks: {whileReloading: context => {
    disabledMeanwhile = context.$('#teamRepair').children[0].disabled;
  }}});
  const button = box.children[0];
  await button.click();
  assert.equal(disabledMeanwhile, true);
  assert.equal(calls.filter(call => call.url).length, 1);
});

test('the confirmation is still announced after the refreshed panel cleared its message line', async () => {
  const {box, message, calls} = await open(NO_OWNER);
  await box.children[0].click();
  assert.equal(message.textContent, '');
  assert.deepEqual(calls.filter(call => call.toast), [{toast: ['已重新登记负责人。', 'inc']}]);
});

test('nothing is sent when the person does not confirm', async () => {
  const {box, calls} = await open(NO_OWNER, {confirm: false});
  await box.children[0].click();
  assert.deepEqual(calls, []);
});

test('the lists are not reloaded when the person has left the task meanwhile', async () => {
  const {box, calls} = await open(NO_OWNER,
    {hooks: {afterRegistration: context => { context.S.task = {task_id: 'task-10'}; }}});
  await box.children[0].click();
  assert.equal(calls.filter(call => call.refreshed).length, 0);
  assert.deepEqual(calls.filter(call => call.toast), [{toast: ['已重新登记负责人。', 'inc']}]);
});

test('the server answer is shown when the registration is refused', async () => {
  const refused = Object.assign(new Error('仅任务参与者可重新登记属主。'), {status: 403});
  const {box, message, calls} = await open(NO_OWNER, {fail: refused});
  const button = box.children[0];
  await button.click();
  assert.equal(JSON.stringify(calls), JSON.stringify([
    {url: '/api/tasks/task-9/collaboration/rebind', options: {method: 'POST', body: {confirm: true}}}]));
  assert.equal(message.textContent, '仅任务参与者可重新登记属主。');
  assert.equal(button.disabled, false);
});

test('a list that fails to reload after a successful registration is reported, and the registration still confirmed', async () => {
  const {box, calls} = await open(NO_OWNER, {hooks: {taskListFails: new Error('任务列表暂时读不到。')}});
  await box.children[0].click();
  assert.deepEqual(calls.filter(call => call.toast), [
    {toast: ['任务列表暂时读不到。', 'warn']}, {toast: ['已重新登记负责人。', 'inc']}]);
});

test('any other failure of the team panel leaves it as it was', async () => {
  const {box} = await open({messageKey: 'storage_unavailable'});
  assert.equal(box.hidden, true);
  assert.equal(box.children.length, 0);
});

test('the three sentences of the button are translated in the ten interface languages', () => {
  for (const source of ['重新登记负责人',
    '此任务创建于团队功能推出前，尚未登记负责人。登记后，你将成为任务负责人，可管理任务和成员。原有参与者需经你重新邀请才能再次访问此任务。是否继续登记？',
    '已重新登记负责人。', '待找回', '此任务创建于团队功能推出前，尚未登记负责人。']) {
    const row = vocabulary.split('\n').find(line => line.startsWith(`["${source}",`));
    assert.ok(row, `no dictionary row for: ${source}`);
    const cells = vm.runInNewContext(`[${row.trim().replace(/,$/, '')}]`)[0];
    assert.equal(cells.length, 10, source);
    assert.ok(cells.every(cell => typeof cell === 'string' && cell.trim()), source);
  }
});

/* On a server the task list offers such a task to a past participant as a card on the
   home page; the card has one button, the same registration. */
const cardStart = html.indexOf('async function registerAsTaskOwner(');
const cardScript = html.slice(cardStart, html.indexOf('\nasync function repairTeamRegistration', cardStart));
const OLD_TASK = {task_id: 'task-9', name: 'Old task', owner_record: 'owner_missing', screeners: ['ada'],
  created_at: '2026-01-01T00:00:00Z', last_used_at: '2026-02-01T00:00:00Z', archived: false};
const REBIND = {url: '/api/tasks/task-9/collaboration/rebind', options: {method: 'POST', body: {confirm: true}}};

/* The page's own element builder: text, then the children that were given. */
function built(tag, attrs = {}, ...children) {
  const item = element(tag, attrs);
  item.dataset = {};
  item.querySelector = selector => {
    assert.equal(selector, '.row > button');
    return item.children.find(child => child.attrs.class === 'row')?.children.find(child => child.tag === 'button');
  };
  if ('text' in attrs) item.textContent = attrs.text;
  for (const child of children.flat(Infinity)) if (child !== null && child !== undefined) item.append(child);
  return item;
}

async function home({confirm = true, fail = null, hooks = {}} = {}) {
  const calls = [];
  const context = {el: built, T: key => key, S: {task: null, tasks: [OLD_TASK]}, teamMutationTaskId: null,
    RFConfirm: async () => {
      if (hooks.whileAsking) hooks.whileAsking(context);
      return confirm;
    },
    api: async (url, options) => {
      calls.push({url, options});
      if (fail) throw fail;
    },
    loadTasks: async () => {
      calls.push({refreshed: 'tasks'});
      if (hooks.taskListFails) throw hooks.taskListFails;
    },
    toast: (text, kind) => calls.push({toast: [text, kind]}),
    formatTaskDate: value => 'date:' + value};
  vm.createContext(context);
  vm.runInContext(cardScript, context);
  return {card: context.recoverableTaskCard(context.S.tasks[0]), context, calls};
}

test('a task to recover is a card with the mark, the explanation and only the button to register', async () => {
  const {card} = await home();
  assert.equal(card.attrs['data-owner-record'], 'owner_missing');
  assert.equal(card.children[0].textContent, 'Old task');
  const [mark, , explanation] = card.children[1].children;
  assert.equal([mark.tag, mark.attrs.class, mark.textContent].join(' '), 'span recover-mark 待找回');
  assert.equal(explanation, '此任务创建于团队功能推出前，尚未登记负责人。');
  assert.deepEqual(card.children[3].children.map(button => button.attrs.text), ['重新登记负责人']);
});

test('confirming on the card registers the owner, renews the list and says so', async () => {
  const {card, calls} = await home();
  const button = card.children[3].children[0];
  await button.click();
  assert.equal(JSON.stringify(calls), JSON.stringify([
    REBIND, {refreshed: 'tasks'}, {toast: ['已重新登记负责人。', 'inc']}]));
  assert.equal(button.disabled, true);
});

test('nothing is sent from the card when the person does not confirm', async () => {
  const {card, calls} = await home({confirm: false});
  await card.children[3].children[0].click();
  assert.deepEqual(calls, []);
});

test('the card registers nothing once the task stopped being a task to recover while the question was open', async () => {
  const {card, calls, context} = await home({hooks: {whileAsking: context => { context.S.tasks = []; }}});
  await card.children[3].children[0].click();
  assert.deepEqual(calls, []);
});

test('a refusal on the card is reported and the button can be used again', async () => {
  const refused = Object.assign(new Error('仅任务参与者可重新登记属主。'), {status: 403});
  const {card, calls} = await home({fail: refused});
  const button = card.children[3].children[0];
  await button.click();
  assert.equal(JSON.stringify(calls), JSON.stringify([REBIND, {toast: ['仅任务参与者可重新登记属主。', 'warn']}]));
  assert.equal(button.disabled, false);
});

test('when the server says the task already has an owner the list is renewed before the message', async () => {
  // Someone else registered first: the card goes away with the renewed list, and the message says why.
  const late = Object.assign(new Error('任务已登记协作属主，无需重新登记；如需变更属主请联系当前属主操作。'), {status: 409});
  const {card, calls} = await home({fail: late});
  const button = card.children[3].children[0];
  await button.click();
  assert.equal(JSON.stringify(calls), JSON.stringify(
    [REBIND, {refreshed: 'tasks'}, {toast: [late.message, 'warn']}]));
  assert.equal(button.disabled, false);
});

test('a list that fails to renew after registering from the card is reported, and the registration still confirmed', async () => {
  const {card, calls} = await home({hooks: {taskListFails: new Error('任务列表暂时读不到。')}});
  await card.children[3].children[0].click();
  assert.deepEqual(calls.filter(call => call.toast), [
    {toast: ['任务列表暂时读不到。', 'warn']}, {toast: ['已重新登记负责人。', 'inc']}]);
});

/* The task list itself: a task to recover is listed, but it is not one of the tasks to
   choose and it is never picked on its own. */
const listStart = html.indexOf('const isRecoverableTask = ');
const listScript = html.slice(listStart, html.indexOf('\nasync function pickTask', listStart));
const TO_RECOVER = {task_id: 'old', owner_record: 'owner_missing'};

async function listing(tasks) {
  const calls = [];
  const selector = {options: [], append(option) { this.options.push(option); }};
  const context = {el: built, T: key => key, S: {tasks: [], task: null, user: {}}, AUTH_TOKEN: 'token',
    taskListVersion: 0, window: {}, CustomEvent: class { constructor(type) { this.type = type; } },
    api: async () => ({tasks}),
    $: name => name === '#taskSel' ? selector : {},
    renderHub: () => calls.push('hub'),
    document: {dispatchEvent: event => calls.push(event.type)},
    pickTask: async (id, options) => calls.push({picked: id, silent: options.silent})};
  vm.createContext(context);
  vm.runInContext(listScript, context);
  return {context, selector, calls};
}

test('a task to recover is listed but not offered to open, and is never picked on its own', async () => {
  const {context, selector, calls} = await listing([TO_RECOVER, {task_id: 'open'}]);
  await context.loadTasks();
  assert.deepEqual(context.S.tasks.map(task => task.task_id), ['old', 'open']);
  assert.deepEqual(selector.options.map(option => option.attrs.value), ['open']);
  assert.deepEqual(calls, ['hub', 'reviewflow:task-list-changed', {picked: 'open', silent: true}]);
  calls.length = 0;
  await context.loadTasks();
  assert.deepEqual(calls, [], 'the same answer again changes nothing on the page');
});

test('when only tasks to recover are listed no task is picked', async () => {
  const {context, selector, calls} = await listing([TO_RECOVER]);
  await context.loadTasks();
  assert.deepEqual(selector.options, []);
  assert.deepEqual(calls.slice(-1), [{picked: null, silent: true}]);
});

test('the home page draws a task to recover as its own card, not as an ordinary task', async () => {
  const cards = [];
  const hubStart = html.indexOf('function renderHub() {');
  const hubScript = html.slice(hubStart, html.indexOf('\nfunction taskPath', hubStart));
  const context = {el: built, T: key => key,
    S: {tasks: [OLD_TASK, {task_id: 'task-10', name: 'Open task', screeners: []}]},
    $: name => name === '#hubGrid' ? {append: card => cards.push(card), textContent: ''} : {checked: false},
    formatTaskDate: () => ''};
  vm.createContext(context);
  vm.runInContext(cardScript + '\n' + hubScript, context);
  context.renderHub();
  assert.deepEqual(cards.map(card => card.attrs['data-owner-record']), ['owner_missing', undefined]);
  assert.deepEqual(cards[0].children[3].children.map(button => button.attrs.text), ['重新登记负责人']);
  assert.ok(cards[1].children.at(-1).children.length > 1, 'an ordinary task keeps its buttons');
  assert.equal(cards[0].listeners.click, undefined, 'a task awaiting owner registration cannot open on a card click');
  assert.equal(cards[1].listeners.click.length, 1);
  const primary = cards[1].children.at(-1).children[0];
  let opens = 0;
  primary.click = () => { opens++; };
  context.window = {};
  const [openCard] = cards[1].listeners.click;
  openCard({target: {closest: () => primary}});
  assert.equal(opens, 0, 'button clicks are not forwarded a second time');
  openCard({target: {closest: () => null}});
  assert.equal(opens, 1, 'the body of an ordinary card opens the task');
});

test('a task to recover cannot become the current task', async () => {
  const pickStart = html.indexOf('async function pickTask(');
  const pickScript = html.slice(pickStart, html.indexOf('\nfunction renderScreenerSel', pickStart));
  const nothing = () => ({value: '', hidden: false, style: {}});
  const context = {S: {tasks: [TO_RECOVER, {task_id: 'open'}], task: {task_id: 'open'}}, window: {},
    runtimeMode: 'server',
    isRecoverableTask: task => task.owner_record === 'owner_missing', $: nothing,
    rememberWorkspacePosition() {}, clearScreenAnimation() {}, syncScreeningNotices() {},
    renderScreenerSel() {}, renderHub() {}, refreshProgress() {}, refreshTeam() {},
    resetImportUI() {}, setMergeBusy() {}, go() {}, syncMergeServerLoad() {},
    FtPdf: {close() {}}, CbPdf: {close() {}}, mergeAbort: null, mergeBusy: false, mergeServerBusy: false,
    mergeLoadSeq: 0, screenRequestVersion: 0, alRankVersion: 0, progressVersion: 0, teamVersion: 0,
    CustomEvent: class { constructor(type) { this.type = type; } },
    Event: class { constructor(type) { this.type = type; } },
    document: {dispatchEvent() {}}};
  vm.createContext(context);
  vm.runInContext(pickScript, context);
  assert.equal(await context.pickTask('old', {silent: true}), true);
  assert.equal(context.S.task, null, 'a task to recover is not opened');
  assert.equal(await context.pickTask('open', {silent: true}), true);
  assert.equal(context.S.task.task_id, 'open');
});
