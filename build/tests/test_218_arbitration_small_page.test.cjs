const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

/* The small conflict-adjudication page work: the page is named conflict
   adjudication everywhere (no blind wording left in what people read), a
   guidance page replaces the error card while screening is not fully paused
   (structured refusal of the new server and the one sentence of an old server
   alike, with a check-again button), the team panel adds the not-yet-in-effect
   count in brackets only when it is above zero, and a member who is not an
   arbitrator gets one sentence plus a back button instead of an error. */
const root = path.resolve(__dirname, '../..');
const read = name => fs.readFileSync(path.join(root, 'custom_frontend', name), 'utf8');
const html = read('index.html');
const reader = read('arbitration_reader.js');
const vocabulary = read('interface_locale.js');
const arabicSource = read('arabic_locale.js');
const navigation = read('navigation_registry.js');

test('the page is named conflict adjudication in the navigation, the heading and the reader card button', () => {
  assert.ok(navigation.includes("label:'冲突裁决'"), 'the navigation registry carries the new label');
  assert.ok(!navigation.includes('盲裁决'), 'no blind label left in the navigation registry');
  assert.ok(html.includes('data-nav="arbitration"'), 'the sidebar keeps the arbitration entry');
  assert.ok(html.includes('</svg> 冲突裁决</button>'), 'the sidebar button speaks the new name');
  assert.ok(html.includes('<h2 id="rf-arbitration-title" tabindex="-1">冲突裁决</h2>'), 'the page heading speaks the new name');
  assert.ok(html.includes('<button class="btn b-out" id="mergeSession" type="button" hidden>冲突裁决阅读卡</button>'), 'the reader-card button speaks the new name');
  assert.ok(reader.includes("heading.textContent = T('冲突裁决');"), 'the reader sets the new heading');
});

test('no blind wording is left anywhere people can read, and the disclosure line sits under the heading', () => {
  for (const [name, source] of [['index.html', html], ['arbitration_reader.js', reader],
    ['interface_locale.js', vocabulary], ['arabic_locale.js', arabicSource], ['navigation_registry.js', navigation]]) {
    assert.equal(source.includes('盲裁决'), false, `盲裁决 left in ${name}`);
    assert.equal(/Blind adjudication/i.test(source), false, `Blind adjudication left in ${name}`);
  }
  assert.ok(html.includes('<p class="hint" id="rf-arbitration-note">裁决前不显示两位筛选员的选择和理由。</p>'),
    'the disclosure line sits under the page heading');
});

const NEW_SENTENCES = [
  '冲突裁决',
  '冲突裁决阅读卡',
  '裁决前不显示两位筛选员的选择和理由。',
  '以下筛选阶段尚未暂停：{0}',
  '只有任务负责人能暂停筛选阶段。',
  '您是任务负责人，请在任务流程设置中暂停上述阶段。',
  '您不是任务负责人。请联系负责人暂停上述阶段，再返回本页。',
  '重新检查',
  '（其中 {0} 条暂未生效）',
  '您在此任务中没有裁决员权限。',
  '返回'];

function dictionaryRow(source) {
  const rows = vocabulary.split('\n').filter(line => line.trim().startsWith(`["${source}",`));
  assert.equal(rows.length, 1, `exactly one dictionary row for: ${source}`);
  return rows[0];
}

function arabicDictionary() {
  const window = {RFLang: {register() {}, get: () => 'zh-CN', set() {}}};
  vm.runInNewContext(arabicSource, {window}, {filename: 'arabic_locale.js'});
  return Object.fromEntries(window.RFArabic.entries());
}

test('every new sentence is translated in the ten interface languages and in Arabic', () => {
  const arabic = arabicDictionary();
  for (const source of NEW_SENTENCES) {
    const row = dictionaryRow(source);
    const cells = vm.runInNewContext(`[${row.trim().replace(/,$/, '')}]`)[0];
    assert.equal(cells.length, 10, source);
    assert.ok(cells.every(cell => typeof cell === 'string' && cell.trim()), source);
    assert.ok(typeof arabic[source] === 'string' && arabic[source].trim(), `no Arabic for: ${source}`);
  }
  const en = vm.runInNewContext(`[${dictionaryRow('冲突裁决').trim().replace(/,$/, '')}]`)[0];
  assert.equal(en[1], 'Conflict adjudication');
  for (const source of ['以下筛选阶段尚未暂停：{0}', '（其中 {0} 条暂未生效）']) {
    const cells = vm.runInNewContext(`[${dictionaryRow(source).trim().replace(/,$/, '')}]`)[0];
    assert.ok(cells.every(cell => cell.includes('{0}')), source);
  }
});

/* ---- The arbitration reader driven the way the page drives it. ---- */

function el(tag, attrs = {}, ...children) {
  const node = {tag, attrs, children: [], listeners: {}, textContent: attrs.text ?? '',
    hidden: 'hidden' in attrs, disabled: attrs.disabled != null, id: attrs.id ?? '',
    classList: {add() {}, remove() {}}, setAttribute(name, value) { this.attrs[name] = value; },
    removeAttribute() {},
    addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); },
    removeEventListener() {},
    append(...items) { for (const item of items.flat(Infinity))
      if (item !== null && item !== undefined) this.children.push(item); },
    prepend(item) { this.children.unshift(item); },
    replaceChildren(...items) { this.children = [...items]; },
    before(item) { this.before_node = item; },
    contains() { return false; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    closest() { return null; },
    focus() {},
    async click() { if (this.attrs.onclick) await this.attrs.onclick({}); }};
  for (const child of children) if (child !== null && child !== undefined) node.children.push(child);
  return node;
}

/* Starts the reader on a team task and lets the session request end with the
   given error (or with data). Everything around the module is a stand. */
function openReader(failure, options = {}) { /* options.shouldFail: () => boolean */
  const nodes = {};
  for (const id of ['mergeSession', 'rf-arbitration-reader', 'rf-arbitration-title',
    'rf-arbitration-body', 'rf-arbitration-footer', 'mergeStage']) nodes[id] = el('div', {id});
  nodes['mergeStage'].value = 'stage1';
  const calls = [], homes = [];
  const S = {task: {task_id: 'task-9'}, user: {user_id: 7}, page: 'arbitration'};
  const context = {el, S, runtimeMode: 'server', mergeBusy: false, taskApi: () => '/api/tasks/task-9',
    document: {getElementById: id => nodes[id], addEventListener() {},
      querySelectorAll: () => [], activeElement: null,
      body: el('body')},
    window: {WorkflowControls: {settings: () => ({task_kind: 'team'})}, RFModalActive: () => false},
    AbortController: class { constructor() { this.signal = {}; } abort() {} },
    URL: {revokeObjectURL() {}, createObjectURL: () => 'blob:x'},
    URLSearchParams,
    screenTitle: () => el('h3'), DEC_LABEL: {include: '纳入', exclude: '排除'},
    RFServerMessage: key => (key === 'team.arbitration_seal_pending' ? 'sealed' : null),
    toast: (text, kind) => calls.push({toast: [text, kind]}),
    go: async page => { homes.push(page); return true; },
    api: async (url, init = {}) => {
      calls.push({url, init});
      if (url.includes('/reason-library')) return {entries: []};
      if (failure && (!options.shouldFail || options.shouldFail())) throw failure;
      return options.data || {items: [], summary: {decided: 0, total: 0, remaining: 0}, status: 'open'};
    },
    T: (key, ...args) => args.length
      ? key.replace(/\{(\d+)\}/g, (_, index) => args[+index] ?? '') : key};
  vm.createContext(context);
  vm.runInContext(reader, context, {filename: 'arbitration_reader.js'});
  return {nodes, calls, homes, context,
    sync: () => context.window.RFArbitrationReader.sync()};
}

const PAUSE_TEXT = '独立筛选尚未全部暂停，无法加载全员决策。请先暂停所有筛选阶段，或等待独立筛选完成后再进入合并仲裁。';
const refusal = params => Object.assign(new Error(PAUSE_TEXT),
  {name: 'ApiError', status: 409, errorCode: 'arbitration_screening_not_paused',
   params: params || {stages: ['screen', 'fulltext'], who_can_pause: 'owner', can_pause: true}});

async function openWithRefusal(failure) {
  const open = openReader(failure);
  await open.sync();
  /* run() renders twice (before and after the failure); wait for the second one. */
  await new Promise(resolve => setImmediate(resolve));
  return open;
}

/* The failure the stand answers with is only the page's answer when the session
   was really asked for: otherwise the page shows some error of its own making. */
function askedForSession(open) {
  assert.ok(open.calls.some(call => call.url.includes('/screening-arbitrations/session?')),
    'the session was asked for before the failure was shown');
}

function guideParagraphs(open) {
  const guide = open.nodes['rf-arbitration-body'].children.find(node => node.attrs.id === 'rf-arbitration-guide');
  assert.ok(guide, 'the guidance section is on the page');
  return guide;
}

test('with screening not fully paused the page guides instead of alerting: the missing stages are named', async () => {
  const open = await openWithRefusal(refusal());
  askedForSession(open);
  const guide = guideParagraphs(open);
  assert.ok(guide.children[0].textContent.includes('以下筛选阶段尚未暂停：'), guide.children[0].textContent);
  assert.ok(guide.children[0].textContent.includes('文献初筛'), 'stage screen is named in words');
  assert.ok(guide.children[0].textContent.includes('文献复筛'), 'stage fulltext is named in words');
  assert.equal(guide.children[1].textContent, '只有任务负责人能暂停筛选阶段。');
  assert.equal(guide.children[2].textContent, '您是任务负责人，请在任务流程设置中暂停上述阶段。');
  assert.ok(!open.nodes['rf-arbitration-body'].children.some(node => node.attrs.role === 'alert'),
    'the guidance is not an error card');
  assert.equal(guide.children.filter(node => node.tag === 'article').length, 0,
    'the guidance page carries no reference cards (judge first, show later)');
});

test('a member who cannot pause the stages themselves is told to ask the owner', async () => {
  const open = await openWithRefusal(refusal({stages: ['screen'], who_can_pause: 'owner', can_pause: false}));
  const guide = guideParagraphs(open);
  assert.ok(guide.children[0].textContent.includes('文献初筛'), 'only the open stage is named');
  assert.ok(!guide.children[0].textContent.includes('文献复筛'), 'the paused stage is not named');
  assert.equal(guide.children[2].textContent, '您不是任务负责人。请联系负责人暂停上述阶段，再返回本页。');
});

test('check again opens the session anew and enters the page once the stages are paused', async () => {
  const state = {paused: false};
  const open = openReader(refusal(), {shouldFail: () => !state.paused});
  await open.sync();
  await new Promise(resolve => setImmediate(resolve));
  const before = open.calls.length;
  const guide = guideParagraphs(open);
  const button = guide.children[guide.children.length - 1];
  assert.equal(button.textContent, '重新检查');
  state.paused = true;
  await button.click();
  assert.ok(open.calls.length > before, 'the session was asked for again');
  assert.ok(!open.nodes['rf-arbitration-body'].children.some(node => node.attrs.id === 'rf-arbitration-guide'),
    'the guidance page is gone once the stages are paused');
});

test('an old server that only answers with the original sentence shows that sentence with check again, not an error', async () => {
  const open = await openWithRefusal(Object.assign(new Error(PAUSE_TEXT), {name: 'ApiError', status: 409}));
  const guide = guideParagraphs(open);
  assert.ok(guide.children[0].textContent.includes('独立筛选尚未全部暂停'),
    'the old-server sentence is shown');
  assert.ok(!open.nodes['rf-arbitration-body'].children.some(node => node.attrs.role === 'alert'),
    'not shown as an alert');
  const button = guide.children[guide.children.length - 1];
  assert.equal(button.textContent, '重新检查', 'the check-again button is there too');
});

test('another failure is still shown as an error with its reload button', async () => {
  const open = await openWithRefusal(Object.assign(new Error('会话坏了。'), {name: 'ApiError', status: 500}));
  askedForSession(open);
  assert.equal(open.nodes['rf-arbitration-body'].children.find(node => node.attrs.role === 'alert')?.textContent,
    '会话坏了。', 'the error card carries the failure the server answered with');
  assert.equal(open.nodes['rf-arbitration-body'].children.find(node => node.attrs.id === 'rf-arbitration-guide'),
    undefined);
});

/* ---- A member who is not an arbitrator (deep link, old bookmark). ---- */

async function openWithForbidden() {
  const open = openReader(Object.assign(new Error('仅任务属主或仲裁员可以保存仲裁结果。'),
    {name: 'ApiError', status: 403}));
  await open.sync();
  await new Promise(resolve => setImmediate(resolve));
  return open;
}

test('a member who is not an arbitrator reads one sentence and a back button instead of an error', async () => {
  const open = await openWithForbidden();
  askedForSession(open);
  const body = open.nodes['rf-arbitration-body'];
  const note = body.children.find(node => node.attrs.id === 'rf-arbitration-not-arbiter');
  assert.ok(note, 'the note section is on the page');
  assert.equal(note.children[0].textContent, '您在此任务中没有裁决员权限。');
  assert.ok(!body.children.some(node => node.attrs.role === 'alert'), 'not shown as an error');
  const back = note.children[note.children.length - 1];
  assert.equal(back.textContent, '返回');
  await back.click();
  assert.deepEqual(open.homes, ['home'], 'back returns to the home page');
});

/* ---- The team panel bracket for the not-yet-in-effect count. ---- */

const panelStart = html.indexOf('function teamMemberRow(');
const panelScript = html.slice(panelStart, html.indexOf('function renderTeamRepair(', panelStart));

function teamRow(member) {
  const context = {el,
    T: (key, ...args) => args.length
      ? key.replace(/\{(\d+)\}/g, (_, index) => args[+index] ?? '') : key,
    teamMemberIdentity: () => el('div'), teamMemberActions: () => el('div')};
  vm.createContext(context);
  vm.runInContext(panelScript, context, {filename: 'teamMemberRow'});
  return context.teamMemberRow('task-9', member, 7, false, [], true);
}

const arbiter = member => ({roles: ['reconciler'], user_id: 7, arbitration: member,
  stage1: {}, stage2: {}, coding: {}});

test('the arbitrator row adds the bracket only when the not-yet-in-effect count is above zero', () => {
  const withPending = teamRow(arbiter({
    stage1: {completed: 3, total: 10, not_in_effect: 2},
    stage2: {completed: 1, total: 4, not_in_effect: 0}}));
  const counts = withPending.children.filter(node => node.tag === 'span');
  assert.equal(counts.length, 3);
  const first = counts[0].children.map(node => node.textContent).join('');
  assert.ok(first.includes('3 / 10'), first);
  assert.ok(first.includes('（其中 2 条暂未生效）'), 'the bracket names the count');
  const second = counts[1].children.map(node => node.textContent).join('');
  assert.ok(second.includes('1 / 4') && !second.includes('暂未生效'), 'a zero count shows no bracket');
  const third = counts[2].children.map(node => node.textContent).join('');
  assert.ok(!third.includes('暂未生效'), 'no field, no bracket');
});

test('a member who also codes keeps the screening counts and never shows the bracket', () => {
  const coder = teamRow({roles: ['reconciler', 'coder'], user_id: 8,
    stage1: {completed: 5, total: 9}, stage2: {completed: 2, total: 9},
    coding: {completed: 1, total: 3},
    arbitration: {stage1: {completed: 1, total: 2, not_in_effect: 1},
                  stage2: {completed: 0, total: 2, not_in_effect: 0}}});
  const joined = coder.children.filter(node => node.tag === 'span')
    .map(node => node.children.map(child => child.textContent).join('')).join('|');
  assert.ok(joined.includes('5 / 9') && !joined.includes('暂未生效'), joined);
});
