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
    '这个任务创建于团队功能上线之前，还没有负责人。登记后你成为它的负责人，可以管理成员和任务。继续吗？',
    '已重新登记负责人。']) {
    const row = vocabulary.split('\n').find(line => line.startsWith(`["${source}",`));
    assert.ok(row, `no dictionary row for: ${source}`);
    const cells = vm.runInNewContext(`[${row.trim().replace(/,$/, '')}]`)[0];
    assert.equal(cells.length, 10, source);
    assert.ok(cells.every(cell => typeof cell === 'string' && cell.trim()), source);
  }
});
