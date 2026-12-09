const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

/* Two tasks may share a name. The notice "you were removed from team task X" must
   look at the task the server named (its id), not at whether some task of that
   name is still listed. */
const root = path.resolve(__dirname, '../..');
const html = fs.readFileSync(path.join(root, 'custom_frontend/index.html'), 'utf8');
const start = html.indexOf("    source.addEventListener('tasks-changed', event => {");
const script = html.slice(start, html.indexOf('\n    /* R6-C2/#31', start));

function connect(tasks) {
  const handlers = {}, toasts = [];
  const source = {addEventListener: (type, handler) => { handlers[type] = handler; }};
  const context = {source, taskEvents: source, AUTH_TOKEN: 'token', token: 'token',
    eventRefresh: Promise.resolve(), loadTasks: async () => {}, S: {tasks},
    toast: (message, kind) => toasts.push({message, kind}), T: (text, ...args) => text,
    lastNotice: null, Date};
  vm.createContext(context);
  vm.runInContext(script, context);
  const notice = change => handlers['tasks-changed']({data: JSON.stringify(change)});
  const settle = async () => { for (let turn = 0; turn < 6; turn++) await Promise.resolve(); };
  return {notice, settle, toasts, context};
}

const otherTaskOfTheSameName = [{task_id: 'task-a', name: '系统综述'}];

test('being removed from one of two tasks of the same name is still announced', async () => {
  const page = connect(otherTaskOfTheSameName);
  page.notice({type: 'tasks-changed', reason: 'revoked', task_id: 'task-b', task_name: '系统综述'});
  await page.settle();
  assert.deepEqual(page.toasts, [{message: '你已被移出团队任务“{0}”', kind: 'warn'}]);
});

test('losing one of several roles in a task that is still listed is not announced as a removal', async () => {
  const page = connect(otherTaskOfTheSameName);
  page.notice({type: 'tasks-changed', reason: 'revoked', task_id: 'task-a', task_name: '系统综述'});
  await page.settle();
  assert.deepEqual(page.toasts, []);
});

test('a notice from a server that does not name the task by id still goes by the name', async () => {
  const page = connect([{task_id: 'task-a', name: '系统综述'}]);
  page.notice({type: 'tasks-changed', reason: 'revoked', task_name: '另一个任务'});
  await page.settle();
  assert.equal(page.toasts.length, 1);
  const again = connect([{task_id: 'task-a', name: '系统综述'}]);
  again.notice({type: 'tasks-changed', reason: 'revoked', task_name: '系统综述'});
  await again.settle();
  assert.deepEqual(again.toasts, []);
});

test('being invited is announced and a repeated notice within two seconds is not shown twice', async () => {
  const page = connect([]);
  page.notice({type: 'tasks-changed', reason: 'invited', task_id: 'task-c', task_name: '系统综述'});
  await page.settle();
  page.notice({type: 'tasks-changed', reason: 'invited', task_id: 'task-c', task_name: '系统综述'});
  await page.settle();
  page.notice({type: 'tasks-changed', reason: 'invited', task_id: 'task-d', task_name: '系统综述'});
  await page.settle();
  assert.equal(page.toasts.length, 2);
});
