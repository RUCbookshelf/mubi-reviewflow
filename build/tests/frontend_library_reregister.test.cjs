const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

/* Someone's library file in a team task was replaced by another library, so the whole
   team workflow is paused. The team panel says whose library it is; the task owner (and
   only the owner) gets the button to look at the stocktake and confirm, after which the
   file is registered under its real identity. */
const root = path.resolve(__dirname, '../..');
const html = fs.readFileSync(path.join(root, 'custom_frontend/index.html'), 'utf8');
const start = html.indexOf('function renderTeamRepair(');
const script = html.slice(start, html.indexOf('\nasync function refreshTeam', start));
const vocabulary = fs.readFileSync(path.join(root, 'custom_frontend/interface_locale.js'), 'utf8');
const arabic = fs.readFileSync(path.join(root, 'custom_frontend/arabic_locale.js'), 'utf8');

const EXIT = '/api/tasks/task-9/collaboration/repair/source-reregister';
const MISMATCH = {user_id: 4, username: 'ada', issue: 'library_mismatch',
  registered_library_id: 'a'.repeat(32), current_library_id: 'b'.repeat(32)};
const NOTICE = '{0} 的库文件已更换，与登记信息不符。团队流程已暂停，需由任务负责人处理。|ada';
const READY = {status: 'ready', user_id: 4, username: 'ada', clashing_item_keys: []};

/* The page's own element builder: text, then the children that were given. */
function built(tag, attrs = {}, ...children) {
  const item = {tag, attrs, children: [], listeners: {}, textContent: '', disabled: false,
    addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); },
    replaceChildren(...items) { this.children = [...items]; },
    append(...items) { this.children.push(...items); },
    async click() { for (const handler of this.listeners.click || []) await handler(); }};
  if ('text' in attrs) item.textContent = attrs.text;
  for (const child of children.flat(Infinity)) if (child !== null && child !== undefined) item.append(child);
  return item;
}

function open(data, {confirm = true, stock = READY, fail = null, hooks = {}} = {}) {
  const box = built('div'), message = built('p');
  const calls = [], removed = [], asked = [];
  const dialog = {querySelector: selector => ({remove: () => removed.push(selector)})};
  const context = {el: built,
    T: (key, ...args) => key + (args.length ? '|' + args.join(',') : ''),
    $: selector => selector === '#teamRepair' ? box : message,
    S: {task: {task_id: 'task-9'}}, teamMutationTaskId: null,
    document: {getElementById: id => id === 'rf-confirm-dialog' ? dialog : null},
    RFConfirm: async options => {
      asked.push(options);
      if (hooks.whileAsking) hooks.whileAsking(context);
      return confirm;
    },
    api: async (url, options) => {
      calls.push(options === undefined ? {url} : {url, options});
      if (fail) throw fail;
      if (hooks.afterStocktake) hooks.afterStocktake(context);
      return stock;
    },
    refreshTeam: async () => { calls.push({refreshed: 'team'}); },
    toast: (text, kind) => calls.push({toast: [text, kind]}),
    /* The shared helper of the team panel: it reloads the lists and reports the outcome. */
    mutateTeamMember: async (taskId, action, successMessage) => {
      calls.push({mutating: taskId});
      try { await action(); } catch (failure) {
        calls.push({refused: failure.message});
        message.textContent = failure.message;
        return;
      }
      calls.push({refreshed: 'team'}, {toast: [successMessage, 'inc']});
    }};
  vm.createContext(context);
  vm.runInContext(script, context);
  context.renderTeamRepair('task-9', {can_manage: false, legacy_registration: null, ...data});
  return {box, message, calls, removed, asked, context};
}

function buttonOf(box) {
  return box.children.find(child => child.tag === 'button');
}

test('the owner sees whose library was replaced and gets the button to confirm', () => {
  const {box} = open({can_manage: true, source_mismatches: [MISMATCH]});
  assert.equal(box.hidden, false);
  const [notice, button] = box.children;
  assert.equal([notice.tag, notice.attrs.class, notice.textContent].join(' '), `p hint ${NOTICE}`);
  assert.equal(notice.attrs['data-library-replaced'], '4');
  assert.equal([button.tag, button.attrs.text].join(' '), 'button 确认并重新登记');
  assert.equal(button.attrs['data-library-reregister'], '4');
});

test('a member sees the sentence and nothing to click', () => {
  const {box} = open({can_manage: false, source_mismatches: [MISMATCH]});
  assert.equal(box.hidden, false);
  assert.equal(box.children.length, 1);
  assert.equal(box.children[0].textContent, NOTICE);
});

test('nothing is said when every library file matches its registration', () => {
  assert.equal(open({can_manage: false}).box.hidden, true);
  assert.equal(open({can_manage: true, source_mismatches: []}).box.hidden, true);
  /* Other kinds of mismatch are not named on the panel, as before. */
  const legacy = {...MISMATCH, issue: 'token_unparsed'};
  assert.equal(open({can_manage: true, source_mismatches: [legacy]}).box.hidden, true);
});

/* The team is paused just the same when a library file is missing or cannot be read, but this
   exit cannot deal with that (the server refuses it): the panel says so and offers no button. */
const MISSING = '{0} 的库文件缺失或无法读取。团队流程已暂停，请先恢复该文件。|ada';

test('a library file that is missing or cannot be read is named for everyone, with nothing to click', () => {
  for (const issue of ['not_regular_file', 'library_unverifiable']) {
    for (const can_manage of [false, true]) {
      const missing = {...MISMATCH, issue, current_library_id: null};
      const {box} = open({can_manage, source_mismatches: [missing]});
      assert.equal(box.hidden, false, issue);
      assert.equal(box.children.length, 1, `${issue} ${can_manage}`);
      const [notice] = box.children;
      assert.equal([notice.tag, notice.attrs.class, notice.textContent].join(' '), `p hint ${MISSING}`);
      assert.equal(notice.attrs['data-library-unavailable'], '4');
      assert.equal(notice.listeners.click, undefined);
    }
  }
});

test('a missing file and a replaced file are both named; only the replaced one gets the button', () => {
  const missing = {...MISMATCH, user_id: 7, username: 'grace', issue: 'not_regular_file'};
  const {box} = open({can_manage: true, source_mismatches: [missing, MISMATCH]});
  assert.deepEqual(box.children.map(child => child.tag), ['p', 'p', 'button']);
  assert.ok(box.children[0].textContent.endsWith('|grace'));
  assert.equal(box.children[1].textContent, NOTICE);
  assert.equal(box.children[2].attrs['data-library-reregister'], '4');
});

test('everyone with a replaced library is named, each with the owner button', () => {
  const second = {...MISMATCH, user_id: 7, username: 'grace'};
  const {box} = open({can_manage: true, source_mismatches: [MISMATCH, second]});
  assert.deepEqual(box.children.map(child => child.tag), ['p', 'button', 'p', 'button']);
  assert.ok(box.children[2].textContent.endsWith('|grace'));
});

test('the entry for an old team library is still offered next to the notice', () => {
  const {box} = open({can_manage: true, legacy_registration: 'unregistered',
    source_mismatches: [MISMATCH]});
  assert.deepEqual(box.children.map(child => child.attrs.text).slice(1), ['确认并重新登记',
    '登记旧团队库后，可继续配置团队角色。', '登记旧团队库']);
});

test('the stocktake is read first; cancelling the question sends nothing else', async () => {
  const {box, calls, asked} = await open({can_manage: true, source_mismatches: [MISMATCH]}, {confirm: false});
  const button = buttonOf(box);
  await button.click();
  assert.deepEqual(calls, [{url: EXIT + '?user_id=4'}]);
  assert.equal(asked.length, 1);
  assert.equal(asked[0].message, '是否将当前文件登记为 {0} 在此任务中的个人库？原登记将失效，系统会保留历史记录。|ada');
  assert.equal(button.disabled, false, 'the question can be asked again');
});

test('confirming re-registers the library and says that the team workflow resumed', async () => {
  const {box, calls} = await open({can_manage: true, source_mismatches: [MISMATCH]});
  await buttonOf(box).click();
  /* Objects made inside the page's realm have another prototype: compare them as text. */
  assert.equal(JSON.stringify(calls), JSON.stringify([{url: EXIT + '?user_id=4'}, {mutating: 'task-9'},
    {url: EXIT, options: {method: 'POST', body: {user_id: 4}}},
    {refreshed: 'team'}, {toast: ['已重新登记成员库，团队流程已恢复。', 'inc']}]));
});

test('nothing is confirmed once the person left the task while the question was open', async () => {
  const {box, calls} = await open({can_manage: true, source_mismatches: [MISMATCH]},
    {hooks: {whileAsking: context => { context.S.task = {task_id: 'task-10'}; }}});
  await buttonOf(box).click();
  assert.deepEqual(calls, [{url: EXIT + '?user_id=4'}]);
});

test('when the stocktake finds clashing records the dialog lists them, keeps only "Got it" and the button stays unusable', async () => {
  const {box, calls, asked, removed} = await open({can_manage: true, source_mismatches: [MISMATCH]},
    {stock: {...READY, status: 'blocked', clashing_item_keys: ['SR01', 'SR02']}});
  const button = buttonOf(box);
  await button.click();
  assert.equal(asked.length, 1);
  assert.equal(asked[0].title, '请先处理记录冲突');
  assert.equal(asked[0].message, '该库中有 {0} 条文献的完成记录与现有记录冲突。请先处理以下文献的冲突记录：{1}|2,SR01、SR02');
  assert.equal(asked[0].cancelLabel, '知道了');
  assert.equal(asked[0].danger, false);
  assert.deepEqual(removed, ['.rf-confirm-actions .btn:last-child'], 'the "Confirm" button is taken out');
  assert.deepEqual(calls, [{url: EXIT + '?user_id=4'}], 'nothing is sent to confirm');
  assert.equal(button.disabled, true);
});

test('a stocktake that cannot be read is reported and the button can be used again', async () => {
  const refusal = Object.assign(new Error('Only the task owner can re-register a library.'), {status: 403});
  const {box, message, calls, asked} = await open({can_manage: true, source_mismatches: [MISMATCH]}, {fail: refusal});
  const button = buttonOf(box);
  await button.click();
  assert.equal(message.textContent, 'Only the task owner can re-register a library.');
  assert.equal(button.disabled, false);
  assert.equal(asked.length, 0);
  assert.equal(calls.length, 1);
});

test('when the clash check could not be done the retryable refusal is reported and nothing is confirmed', async () => {
  /* The server refuses both steps with a retryable 503 when it could not check whether the
     library holds clashing completion records; the page only reports it. */
  const refusal = Object.assign(new Error(
    'The completion records of this library could not be checked right now. Try again later.'), {status: 503});
  const {box, message, calls, asked} = await open({can_manage: true, source_mismatches: [MISMATCH]}, {fail: refusal});
  const button = buttonOf(box);
  await button.click();
  assert.equal(message.textContent,
    'The completion records of this library could not be checked right now. Try again later.');
  assert.equal(button.disabled, false, 'the owner can try again later');
  assert.equal(asked.length, 0);
  assert.deepEqual(calls, [{url: EXIT + '?user_id=4'}], 'nothing is sent to confirm');
});

test('a file that went missing after the panel was drawn is said so and the panel is renewed', async () => {
  const {box, message, calls, asked} = await open({can_manage: true, source_mismatches: [MISMATCH]},
    {stock: {...READY, status: 'file_missing'}});
  await buttonOf(box).click();
  assert.equal(message.textContent, '{0} 的库文件缺失或无法读取，暂时无法重新登记。请先恢复该文件。|ada');
  assert.equal(asked.length, 0);
  assert.deepEqual(calls, [{url: EXIT + '?user_id=4'}, {refreshed: 'team'}]);
});

test('a library that matches again is not asked about; the panel is just renewed', async () => {
  const {box, calls, asked} = await open({can_manage: true, source_mismatches: [MISMATCH]},
    {stock: {...READY, status: 'consistent'}});
  await buttonOf(box).click();
  assert.equal(asked.length, 0);
  assert.deepEqual(calls, [{url: EXIT + '?user_id=4'}, {refreshed: 'team'}]);
});

test('the sentences of the notices, the question and the refusals are translated in the ten interface languages', () => {
  for (const source of [
    '{0} 的库文件已更换，与登记信息不符。团队流程已暂停，需由任务负责人处理。', '确认并重新登记',
    '请先处理记录冲突', '该库中有 {0} 条文献的完成记录与现有记录冲突。请先处理以下文献的冲突记录：{1}', '知道了',
    '是否将当前文件登记为 {0} 在此任务中的个人库？原登记将失效，系统会保留历史记录。',
    '已重新登记成员库，团队流程已恢复。', '{0} 的库文件缺失或无法读取，暂时无法重新登记。请先恢复该文件。',
    '{0} 的库文件缺失或无法读取。团队流程已暂停，请先恢复该文件。',
    '当前无需重新登记此库。', '只有任务负责人能重新登记库。',
    '暂时无法核对此库中的完成记录，请稍后重试。']) {
    const row = vocabulary.split('\n').find(line => line.trim().startsWith(`["${source}",`));
    assert.ok(row, `no dictionary row for: ${source}`);
    const cells = vm.runInNewContext(`[${row.trim().replace(/,$/, '')}]`)[0];
    assert.equal(cells.length, 10, source);
    assert.ok(cells.every(cell => typeof cell === 'string' && cell.trim()), source);
    assert.ok(arabic.includes(`'${source}':`), `no Arabic row for: ${source}`);
  }
});

test('the server sentences are registered by their English text as well', () => {
  for (const english of [
    'This library does not need to be re-registered now.',
    'This library holds completion records that clash with the existing ones. Deal with those records first.',
    'The library file is missing or cannot be read; this entry cannot deal with it.',
    'This library cannot be verified for another reason; this entry cannot deal with it.',
    'The library file changed again. Look at the stocktake once more.',
    'The list of record sources cannot be read right now. Try again later.',
    'The completion records of this library could not be checked right now. Try again later.',
    'Only the task owner can re-register a library.']) {
    assert.ok(vocabulary.split('\n').some(line => line.includes(`"${english}",`)), `not registered: ${english}`);
  }
});
