const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

/* Someone's library file in a team task cannot be read (it is not a library file any more, or it is
   damaged). Team progress still answers: that person gets a zero-progress row that carries a
   library_state marker, and the team panel names them with the sentence it already has for a library
   that is missing or unreadable. A member who simply has no progress yet is not said to have a
   broken library. */
const root = path.resolve(__dirname, '../..');
const html = fs.readFileSync(path.join(root, 'custom_frontend/index.html'), 'utf8');
const start = html.indexOf('function renderTeamRepair(');
const script = html.slice(start, html.indexOf('\nasync function refreshTeam', start));
const vocabulary = fs.readFileSync(path.join(root, 'custom_frontend/interface_locale.js'), 'utf8');
const arabic = fs.readFileSync(path.join(root, 'custom_frontend/arabic_locale.js'), 'utf8');

const NOTICE = '团队流程暂停：{0} 的库文件现在不在了或者读不出来。先把文件恢复好。|ada';
const ROW = {user_id: 4, username: 'ada', stage1: {completed: 0, total: 0, updated_at: null},
  stage2: {completed: 0, total: 0, updated_at: null}, coding: {completed: 0, total: 0, updated_at: null}};
const UNREADABLE_ROW = {...ROW, library_state: 'file_unreadable'};
const MISSING_ROW = {...ROW, library_state: 'file_missing'};
const UNREADABLE_ENTRY = {user_id: 4, username: 'ada', issue: 'library_unverifiable',
  registered_library_id: 'a'.repeat(32), current_library_id: null};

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

function open(data) {
  const box = built('div');
  const context = {el: built,
    T: (key, ...args) => key + (args.length ? '|' + args.join(',') : ''),
    $: selector => box, S: {task: {task_id: 'task-9'}}, teamMutationTaskId: null,
    document: {getElementById: () => null},
    RFConfirm: async () => true,
    api: async () => { throw new Error('the panel does not call anything to say this'); },
    refreshTeam: async () => {},
    toast: () => {},
    mutateTeamMember: async () => {}};
  vm.createContext(context);
  vm.runInContext(script, context);
  context.renderTeamRepair('task-9', {can_manage: false, legacy_registration: null, ...data});
  return box;
}

test('a member whose library cannot be read is named once, for the owner and for members', () => {
  for (const can_manage of [false, true]) {
    const both = open({can_manage, members: [UNREADABLE_ROW], source_mismatches: [UNREADABLE_ENTRY]});
    assert.equal(both.hidden, false);
    assert.equal(both.children.length, 1, 'one sentence, no button, nothing said twice');
    const [notice] = both.children;
    assert.equal([notice.tag, notice.attrs.class, notice.textContent].join(' '), `p hint ${NOTICE}`);
    assert.equal(notice.attrs['data-library-unavailable'], '4');
    assert.equal(notice.listeners.click, undefined);
  }
});

test('the marker on the progress row is enough when the mismatch list does not have the member', () => {
  const box = open({members: [UNREADABLE_ROW], source_mismatches: []});
  assert.equal(box.hidden, false);
  assert.equal(box.children.length, 1);
  assert.equal(box.children[0].textContent, NOTICE);
});

test('the mismatch list alone still names the member, as before', () => {
  const box = open({members: [ROW], source_mismatches: [UNREADABLE_ENTRY]});
  assert.equal(box.hidden, false);
  assert.equal(box.children.length, 1);
  assert.equal(box.children[0].textContent, NOTICE);
});

test('nothing is said about a member who only has no progress yet', () => {
  const newcomers = [
    {members: [ROW], source_mismatches: []},
    {members: [MISSING_ROW], source_mismatches: []},
    {members: [{...ROW, library_state: 'readable'}], source_mismatches: []},
    {members: [], source_mismatches: []},
    {}];
  for (const data of newcomers) {
    for (const can_manage of [false, true]) {
      const box = open({can_manage, ...data});
      assert.equal(box.hidden, true, `${can_manage} ${JSON.stringify(data)}`);
    }
  }
});

test('a replaced library keeps its own sentence and the exit for the owner', () => {
  const replaced = {...UNREADABLE_ENTRY, issue: 'library_mismatch', current_library_id: 'b'.repeat(32)};
  const box = open({can_manage: true, members: [ROW], source_mismatches: [replaced]});
  assert.equal(box.hidden, false);
  const [notice, button] = box.children;
  assert.equal(notice.attrs['data-library-replaced'], '4');
  assert.equal(button.attrs['data-library-reregister'], '4');
});

test('the new sentence for a member whose own library file is damaged is in both dictionaries', () => {
  const sentence = '筛选库文件读不出来（不是有效的库文件或者已经损坏），请恢复原来的库文件后重试。';
  const line = vocabulary.split('\n').find(item => item.startsWith(`["${sentence}",`));
  assert.ok(line, 'the ten-language row');
  const cells = JSON.parse(line.trim().replace(/,$/, ''));
  assert.equal(cells.length, 10, 'Chinese and nine translations');
  assert.equal(cells[0], sentence);
  assert.match(cells[1], /^The screening library file cannot be read/);
  for (const cell of cells.slice(1)) assert.ok(cell.length > 20, cell);
  assert.ok(arabic.includes(`'${sentence}': '`), 'the Arabic row');
  /* The page still has the sentence for a library that is only missing or unreadable. */
  assert.ok(vocabulary.includes('["团队流程暂停：{0} 的库文件现在不在了或者读不出来。先把文件恢复好。",'));
  assert.ok(arabic.includes("'团队流程暂停：{0} 的库文件现在不在了或者读不出来。先把文件恢复好。': '"));
});
