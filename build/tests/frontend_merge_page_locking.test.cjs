'use strict';
/*
 * Three small things of the merge arbitration page and of the team panel:
 *  - a reference whose adjudication is already in effect is locked in the table: its conclusion is
 *    greyed out with a note, it is left out of the save, the save button says so when nothing can be
 *    saved, and a refusal that still comes back names the references;
 *  - "two identical decision packages" is shown in the language of the interface and names both
 *    screeners, wherever the refusal shows;
 *  - the team panel has one line for the owner of a team task: can adjudication start, and if not,
 *    what is missing, with a way to the pause controls for whoever may pause.
 * When the server's switch is off (no marks on the rows, the check answers 404) the page shows nothing
 * new.
 *
 * The pieces are cut out of custom_frontend/index.html and run on a small fake page with the real
 * dictionaries; the requests are answered by the test.
 *
 * Run the same file against the code before the change with RF_CORE_REPO=<that tree>: the markers are
 * missing there, so every test is red.
 */
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const repo = process.env.RF_CORE_REPO || path.join(__dirname, '../..');
const read = name => fs.readFileSync(path.join(repo, 'custom_frontend', name), 'utf8').replace(/\r\n/g, '\n');
const html = read('index.html');
const between = (start, end, source = html) => {
  const at = source.indexOf(start);
  assert.ok(at >= 0, 'start marker: ' + start);
  const to = source.indexOf(end, at);
  assert.ok(to > at, 'end marker: ' + end);
  return source.slice(at, to);
};
const line = start => between(start, '\n');
const plain = value => JSON.parse(JSON.stringify(value));
const CJK = /[\u3400-\u9fff]/;
const BASE = '/api/tasks/t1';
const NOTE = '该文献的裁决已生效，无法直接修改。如需调整，请使用「更正已生效裁决」。';
const NOTHING = '所有冲突文献的裁决均已生效，没有可保存的记录。';
const NAMED = '以下文献的裁决已生效，无法直接修改：';
const SAME_PACKAGE = 'bob 与 alice 的决策包内容相同；请检查是否重复导入';
const INTRO = '暂时无法开始裁决。';
const SENTENCES = {
  task_not_registered: '此任务的团队设置尚未完成。',
  team_arbitration_roster_unavailable: '需参与筛选的成员不足两人。',
  arbitration_screening_not_paused: '请先暂停所有筛选阶段，再开始裁决。',
  no_conflicts: '当前没有需要裁决的筛选分歧。',
  team_arbitration_state_unavailable: '暂时无法读取团队数据，请稍后重试。'
};

/* ---------- a small fake page ---------- */
const IDS = ['mergeStage', 'mergePick', 'mergeServerLoad', 'mergeServerHint', 'mergeLatest', 'mergeDownload',
  'mergeFiles', 'mergeFilesHint', 'slotWrap', 'mergeMetrics', 'mergeCard', 'onlyConflict', 'mergeSave',
  'mergeSaveStatus', 'confHead', 'confBody', 'mergePrev', 'mergeNext', 'mergePageInfo', 'teamPanel',
  'teamMessage', 'teamInvite', 'teamRepair', 'teamSettledRule', 'teamArbitrationReadiness', 'teamList'];
function element(tag) {
  return {
    tag, children: [], attrs: {}, listeners: {}, style: {}, dataset: {}, parentElement: null,
    hidden: false, disabled: false, required: false, checked: false, className: '', files: [],
    focused: false, scrolled: false, _text: '', _value: '',
    get textContent() {
      return this._text + this.children.map(child => typeof child === 'string' ? child : child.textContent).join('');
    },
    set textContent(value) { this._text = String(value); this.children = []; },
    get value() { return this._value; },
    set value(value) { this._value = String(value); },
    append(...nodes) {
      for (const node of nodes.flat(Infinity)) if (node !== null && node !== undefined) {
        if (typeof node === 'object') node.parentElement = this;
        this.children.push(node);
      }
    },
    replaceChildren(...nodes) { this._text = ''; this.children = []; this.append(...nodes); },
    closest() { return null; },
    click() {},
    focus() { this.focused = true; },
    scrollIntoView() { this.scrolled = true; },
    /* Tag names, comma separated; nested nodes included. */
    querySelectorAll(selector) {
      const names = selector.split(',').map(part => part.trim());
      const found = [];
      const visit = node => {
        for (const child of node.children) {
          if (typeof child === 'string') continue;
          if (names.includes(child.tag)) found.push(child);
          visit(child);
        }
      };
      visit(this);
      return found;
    },
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; },
    /* A boolean attribute is what makes a control disabled on a real page. */
    setAttribute(name, value) {
      this.attrs[name] = String(value);
      if (['disabled', 'hidden', 'required'].includes(name)) this[name] = true;
    },
    addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); },
    dispatchEvent(event) { for (const handler of this.listeners[event.type] || []) handler(event); },
  };
}
const settle = () => new Promise(resolve => setTimeout(resolve, 0));
const fire = async (node, type = 'click', extra = {}) => {
  assert.ok(node, 'the page does not have this control');
  for (const handler of (node.listeners[type] || []).slice()) await handler({ currentTarget: node, target: node, ...extra });
  await settle();
};
const json = call => (typeof call.body === 'string' ? JSON.parse(call.body) : call.body);

/* ---------- the dictionary, filled by the page's real dictionary files ---------- */
const LANGUAGE_INDEX = { 'zh-CN': 0, en: 1, fr: 2, ru: 3, es: 4, ja: 5, pt: 6, de: 7, sr: 8, ko: 9 };
function dictionary() {
  const words = new Map();
  const state = { code: 'zh-CN' };
  /* Placeholders are replaced by name only; a list is never expanded into a sentence. */
  const interpolate = (template, args) => template.replace(/\{(\d+|[A-Za-z_][\w]*)\}/g, (token, name) => {
    const named = args[0];
    const value = /^\d+$/.test(name) ? args[+name]
      : named && typeof named === 'object' && Object.hasOwn(named, name) ? named[name] : undefined;
    return ['string', 'number', 'boolean'].includes(typeof value) ? String(value) : token;
  });
  return {
    state,
    register(entries) {
      for (const entry of entries) {
        const [zh, en] = entry;
        const previous = words.get(zh) || words.get(en);
        const row = Array.from({ length: 10 }, (_, index) => entry[index] || previous?.[index] || en);
        if (entry.aliasOnly) {
          for (const alias of entry.aliases || []) words.set(alias, row);
          continue;
        }
        for (const value of row) if (value) words.set(value, row);
        words.set(zh, row);
        words.set(en, row);
        for (const alias of entry.aliases || []) words.set(alias, row);
      }
    },
    has: key => words.has(key),
    t(template, ...args) {
      const key = String(template);
      const row = words.get(key) || words.get(key.trim());
      const text = row?.[LANGUAGE_INDEX[state.code]] ?? row?.[1] ?? key;
      return args.length ? interpolate(text, args) : text;
    },
    get: () => state.code,
    set: code => { state.code = code; },
  };
}

/* ---------- what the server answers ---------- */
const answer = (status, body) => ({ status, body });
const refusal = (status, payload) => answer(status, { detail: payload });
const packageRefusal = (labels = ['alice', 'bob']) => ({
  error_code: 'arbitration_packages_identical', message_key: 'team.arbitration_packages_identical',
  params: labels === null ? {} : { labels }, details: SAME_PACKAGE, message: SAME_PACKAGE });
function mergeAnswer(rows) {
  return { summary: { agreement_rate: 0.5, n_agree: rows.length - 2, n_conflict: 1, participation: { alice: 3, bob: 3 } },
    pairwise_kappa: [], light_kappa: null, merged: rows };
}
const conflict = (key, extra = {}) => ({
  zotero_key: key, title: 'Title ' + key, status: 'conflict', decision: 'conflict',
  decision_alice: 'include', decision_bob: 'exclude', ...extra });
const inEffect = (key, decision = 'include') => conflict(key, { finalized: true, finalized_decision: decision, decision });
const open = key => conflict(key, { finalized: false });
const agreed = key => ({ zotero_key: key, title: 'Title ' + key, status: 'agree', decision: 'include',
  decision_alice: 'include', decision_bob: 'include', finalized: false });
const SAVED = { id: 7, records: [], workflow: {} };
const PROGRESS = { team: true, can_manage: true, owner_user_id: 1, members: [], grants: [], active_screeners: [],
  legacy_registration: null };
const READY = { stage: 'stage1', ready: true, registered: true, required_screeners: { ok: true, count: 2 },
  screening: { paused: true, not_paused_stages: [], who_can_pause: 'owner', can_pause: true },
  conflicts: { count: 2 }, missing: [] };
const notReady = (missing, { canPause = true } = {}) => ({ ...READY, ready: false, missing,
  screening: { ...READY.screening, paused: !missing.includes('arbitration_screening_not_paused'),
    not_paused_stages: missing.includes('arbitration_screening_not_paused') ? ['fulltext', 'coding'] : [],
    can_pause: canPause } });
const OFF = () => refusal(404, { error_code: 'arbitration_readiness_off',
  message_key: 'team.arbitration_readiness_off', message: '裁决前提检查暂未开放。' });

/* answers: what the server answers instead of the defaults, keyed by a text the request address must
 * hold (the first match wins); task: the selected task (null: none); language: of the interface. */
function harness({ answers = {}, task = { task_id: 't1' }, language = 'zh-CN' } = {}) {
  const nodes = Object.fromEntries(IDS.map(id => ['#' + id, element('div')]));
  nodes['#mergeStage'].value = 'stage1';
  nodes['#wf-policy select'] = element('select');
  const document = { body: element('body'), documentElement: { lang: 'zh' }, createElement: tag => element(tag) };
  const calls = [];
  const toasts = [];
  const RFLang = dictionary();
  RFLang.set(language);
  const sandbox = {
    console, document, performance: { now: () => 0 }, setTimeout, clearTimeout,
    setInterval: () => 1, clearInterval() {},
    FormData, Blob, File, AbortController, URLSearchParams, crypto: { randomUUID: () => 'request-1' },
    RFLang,
    S: { user: { username: 'owner' }, task, merge: null, mergeChoices: {}, mergePage: 0, mergeFiles: null,
      mergeServerSource: false, mergeTaskId: null, mergeStage: 'stage1' },
    runtimeMode: 'server', AUTH_TOKEN: 'token', API_BASE: '', apiPendingWrites: 0, authExpiryNoticeToken: null,
    teamVersion: 0, teamMutationTaskId: null,
    toast: (text, kind) => toasts.push([text, kind]),
    logout() {}, renderTeamRepair() {}, renderSettledRule() {}, renderOwnerRegistration() {},
    teamMemberRow: () => element('div'),
    $: selector => nodes[selector] || null,
  };
  sandbox.window = sandbox;
  sandbox.taskApi = () => '/api/tasks/' + encodeURIComponent(sandbox.S.task?.task_id ?? '');
  const defaults = [
    ['/screening-arbitrations/server-merge', () => answer(200, mergeAnswer([inEffect('K1'), open('K2'), agreed('K3')]))],
    ['/screening-arbitrations/server-save', () => answer(201, SAVED)],
    ['/screening-arbitrations/readiness', () => answer(200, READY)],
    ['/screening-arbitrations', () => answer(201, SAVED)],
    ['/api/merge/decisions', () => answer(200, mergeAnswer([inEffect('K1'), open('K2'), agreed('K3')]))],
    ['/team-progress', () => answer(200, PROGRESS)],
    ['/screening-arbitrations/readiness', () => answer(200, READY)],
  ];
  sandbox.fetch = async (url, init = {}) => {
    const call = { url: String(url), method: (init.method || 'GET').toUpperCase(), body: init.body };
    calls.push(call);
    const custom = Object.entries(answers).find(([needle]) => call.url.includes(needle));
    const make = custom ? custom[1] : defaults.find(([needle]) => call.url.includes(needle))?.[1];
    if (!make) throw new Error('unexpected request ' + call.method + ' ' + call.url);
    const reply = await make(call);
    return { ok: reply.status < 400, status: reply.status, headers: { get: () => null }, json: async () => reply.body };
  };
  const context = vm.createContext(sandbox);
  vm.runInContext([
    line('function T(tpl, ...args) {'),
    between('const SERVER_MESSAGE_SOURCES = Object.freeze({', '/* ---------- XSS 安全的 DOM 构造器'),
    between('function el(tag, attrs, ...children) {', '/* ---------- API 层'),
    between('class ApiError extends Error {', 'function clearStoredToken()'),
    line('const DEC_LABEL = '),
    between('/* ---------- 合并仲裁（真实上传） ---------- */', '/* ---------- PRISMA（真实引擎） ---------- */'),
    between('const ARBITRATION_READINESS_SENTENCES = Object.freeze({', '/* 团队流程暂停的原因之一'),
    between('async function refreshTeam() {', '\n/* A task created before team features existed'),
  ].join('\n'), context, { filename: 'page.js' });
  /* The same two dictionary files the page loads, in the order it loads them. */
  for (const file of ['interface_locale.js', 'server_messages_locale.js']) {
    vm.runInContext(read(file), context, { filename: 'custom_frontend/' + file });
  }
  const body = nodes['#confBody'];
  const rowOf = key => body.children.find(row => row.children[0]?.textContent === key);
  const boxOf = (row, tag) => row.children.at(-1).querySelector(tag);
  const choose = async (key, decision, reason = '') => {
    const row = rowOf(key);
    const select = boxOf(row, 'select'), input = boxOf(row, 'input');
    select.value = decision;
    await fire(select, 'change');
    input.value = reason;
    await fire(input, 'input');
  };
  const teamLine = () => nodes['#teamArbitrationReadiness'];
  /* What the line is made of: its sentences and buttons, without the spaces between them. */
  const pieces = () => teamLine().children.filter(child => typeof child !== 'string');
  return {
    nodes, calls, toasts, context, rowOf, boxOf, choose,
    status: () => nodes['#mergeSaveStatus'].textContent,
    load: () => fire(nodes['#mergeServerLoad']),
    upload: async files => { nodes['#mergeFiles'].files = files; await fire(nodes['#mergeFiles'], 'change'); },
    save: () => fire(nodes['#mergeSave']),
    /* The team refresh asks for the line without waiting for it; let that answer land too. */
    refresh: async () => { await sandbox.refreshTeam(); await settle(); },
    line: teamLine, pieces,
    texts: () => pieces().map(child => child.textContent),
    said: () => pieces().filter(child => child.tag !== 'button').map(child => child.textContent),
    sent: needle => calls.filter(call => call.url.includes(needle)),
  };
}
const files = () => [new File(['a'], 'alice.csv'), new File(['b'], 'bob.csv')];

/* ---------- the merge table: references whose adjudication is in effect ---------- */

test('a reference whose adjudication is in effect is greyed out, shows the decision in effect and says why', async () => {
  const page = harness();
  await page.load();
  const row = page.rowOf('K1');
  assert.equal(row.dataset.finalized, 'true');
  const select = page.boxOf(row, 'select'), reason = page.boxOf(row, 'input');
  assert.equal(select.disabled, true, 'the conclusion cannot be picked again');
  assert.equal(reason.disabled, true, 'the reason cannot be typed again');
  assert.equal(select.value, 'include', 'the conclusion in effect is the one shown');
  assert.equal(row.textContent.includes(NOTE), true, 'the row says why: ' + row.textContent);
  assert.equal(page.rowOf('K2').dataset.finalized, undefined, 'a conflict still open is not locked');
  assert.equal(page.boxOf(page.rowOf('K2'), 'select').disabled, false);
  assert.equal(page.rowOf('K2').textContent.includes(NOTE), false);
});

test('a locked reference cannot be chosen: typing into its boxes remembers nothing for it', async () => {
  const page = harness();
  await page.load();
  await page.choose('K1', 'exclude', 'try');
  assert.deepEqual(plain(page.context.S.mergeChoices), {}, 'nothing is remembered for a locked reference');
  await page.choose('K2', 'include');
  assert.deepEqual(Object.keys(page.context.S.mergeChoices), ['K2']);
  assert.equal(page.status().includes(NOTHING), false, 'one conflict is still open');
  assert.equal(page.nodes['#mergeSave'].disabled, false);
});

test('the save leaves out the references in effect, from the server table and from an uploaded table', async () => {
  const page = harness();
  await page.load();
  await page.choose('K2', 'include', 'because');
  /* Even a choice that got into the table's memory some other way is not sent for a locked reference. */
  page.context.S.mergeChoices.K1 = { decision: 'exclude', rationale: 'must not be sent' };
  await page.save();
  const [call] = page.sent('/server-save');
  assert.ok(call, 'the save went to the server');
  const sent = json(call);
  assert.deepEqual(sent.resolutions, [{ zotero_key: 'K2', decision: 'include', rationale: 'because' }]);
  assert.deepEqual(Object.keys(sent.votes_seen), ['K2'], 'the votes are sent for the open reference only');
  assert.equal(sent.stage, 'stage1');
  assert.equal(sent.server_source, true);

  const uploaded = harness();
  await uploaded.upload(files());
  await uploaded.choose('K2', 'exclude', 'why');
  uploaded.context.S.mergeChoices.K1 = { decision: 'include', rationale: '' };
  await uploaded.save();
  const [form] = uploaded.sent('t1/screening-arbitrations');
  assert.ok(form.body instanceof FormData, 'the upload save resends the files');
  assert.deepEqual(JSON.parse(form.body.get('resolutions')), [{ zotero_key: 'K2', decision: 'exclude', rationale: 'why' }]);
  assert.equal(form.body.get('stage'), 'stage1');
});

test('the count of conflicts to resolve at the top leaves out the references in effect', async () => {
  const count = page => page.nodes['#mergeMetrics'].children.at(-1).children[0].textContent;
  /* The server counts every reference the screeners disagree about, in effect or not. */
  const twoConflicts = rows => {
    const base = mergeAnswer(rows);
    return { ...base, summary: { ...base.summary, n_conflict: 2 } };
  };
  const rows = [inEffect('K1'), inEffect('K2', 'exclude'), agreed('K3')];
  const fromServer = harness({ answers: { '/server-merge': () => answer(200, twoConflicts(rows)) } });
  await fromServer.load();
  assert.equal(count(fromServer), '0', 'nothing is left to adjudicate');

  /* Without the marks (the switch is off, an old server) the count is the server's own. */
  const unmarked = rows.map(({ finalized, finalized_decision, ...row }) => row);
  const bare = harness({ answers: { '/server-merge': () => answer(200, twoConflicts(unmarked)) } });
  await bare.load();
  assert.equal(count(bare), '2');

  const partly = harness({ answers: { '/server-merge': () => answer(200,
    twoConflicts([inEffect('K1'), open('K2'), agreed('K3')])) } });
  await partly.load();
  assert.equal(count(partly), '1', 'one conflict is still open');
});

test('when every conflicting reference is in effect the save button is disabled and the line beside it says so', async () => {
  const rows = [inEffect('K1'), inEffect('K2', 'exclude'), agreed('K3')];
  const fromServer = harness({ answers: { '/server-merge': () => answer(200, mergeAnswer(rows)) } });
  await fromServer.load();
  assert.equal(fromServer.nodes['#mergeSave'].disabled, true);
  assert.equal(fromServer.status(), '已从服务器加载 2 位筛选员的决策。 ' + NOTHING);
  const sent = fromServer.calls.length;
  await fromServer.save();
  assert.equal(fromServer.calls.length, sent, 'a disabled save sends nothing');
  assert.equal(fromServer.boxOf(fromServer.rowOf('K2'), 'select').value, 'exclude');

  const uploaded = harness({ answers: { '/api/merge/decisions': () => answer(200, mergeAnswer(rows)) } });
  await uploaded.upload(files());
  assert.equal(uploaded.nodes['#mergeSave'].disabled, true);
  assert.equal(uploaded.status(), '已合并 2 份决策 CSV。 ' + NOTHING);
});

test('a refusal that still comes back names the references, by title where the table knows them', async () => {
  const page = harness({ answers: { '/server-save': () => refusal(409, {
    error_code: 'arbitration_item_finalized', message_key: 'team.arbitration_item_finalized',
    params: { zotero_keys: ['K1', 'K9'] }, message: '该条目的仲裁已生效，不能改判。' }) } });
  await page.load();
  await page.choose('K2', 'include');
  await page.save();
  assert.equal(page.status(), '该条目的仲裁已生效，不能改判。 ' + NAMED + 'K1（Title K1）、K9');
});

test('other refusals are shown as before, without a list', async () => {
  const noKeys = harness({ answers: { '/server-save': () => refusal(409, { error_code: 'arbitration_item_finalized',
    message_key: 'team.arbitration_item_finalized', params: {}, message: '该条目的仲裁已生效，不能改判。' }) } });
  await noKeys.load();
  await noKeys.save();
  assert.equal(noKeys.status(), '该条目的仲裁已生效，不能改判。');

  const other = harness({ answers: { '/server-save': () => refusal(409, { error_code: 'something_else',
    message_key: 'team.something_else', params: { zotero_keys: ['K1'] }, message: '别的拒绝。' }) } });
  await other.load();
  await other.save();
  assert.equal(other.status(), '别的拒绝。');
});

test('without the marks nothing is locked and nothing new is said', async () => {
  const rows = [conflict('K1'), conflict('K2'), agreed('K3')];
  const page = harness({ answers: { '/server-merge': () => answer(200, mergeAnswer(rows)) } });
  await page.load();
  for (const key of ['K1', 'K2']) {
    const row = page.rowOf(key);
    assert.equal(row.dataset.finalized, undefined);
    assert.equal(page.boxOf(row, 'select').disabled, false, key + ' can still be decided');
    assert.equal(page.boxOf(row, 'input').disabled, false);
    assert.equal(row.textContent.includes(NOTE), false);
  }
  await page.choose('K1', 'include');
  await page.save();
  assert.deepEqual(json(page.sent('/server-save')[0]).resolutions, [{ zotero_key: 'K1', decision: 'include', rationale: '' }]);
  assert.equal(page.nodes['#mergeSaveStatus'].dataset.allLocked, undefined);

  /* References that agree only: the save stays enabled, as it was. */
  const agreedOnly = harness({ answers: { '/server-merge': () => answer(200, mergeAnswer([agreed('K1'), agreed('K2')])) } });
  await agreedOnly.load();
  assert.equal(agreedOnly.nodes['#mergeSave'].disabled, false);
  assert.equal(agreedOnly.status().includes(NOTHING), false);
});

test('the uploaded decision files are merged for the selected task and stage, and as before with no task', async () => {
  const page = harness();
  page.nodes['#mergeStage'].value = 'stage2';
  await page.upload(files());
  const [call] = page.sent('/api/merge/decisions');
  assert.equal(call.url, '/api/merge/decisions?stage=stage2&task_id=t1');
  assert.equal(call.method, 'POST');

  const noTask = harness({ task: null });
  await noTask.upload(files());
  assert.equal(noTask.sent('/api/merge/decisions')[0].url, '/api/merge/decisions', 'the old request, nothing added');
});

/* ---------- two identical decision packages ---------- */

test('two identical decision packages are named in the language of the interface wherever it shows', async () => {
  const upload = harness({ answers: { '/api/merge/decisions': () => refusal(400, packageRefusal()) } });
  await upload.upload(files());
  assert.equal(upload.status(), '合并失败：' + SAME_PACKAGE);
  assert.equal(upload.context.S.merge, null);

  const load = harness({ answers: { '/server-merge': () => refusal(400, packageRefusal()) } });
  await load.load();
  assert.equal(load.status(), '无法加载全员决策：' + SAME_PACKAGE);
  assert.deepEqual(load.toasts[0], ['无法加载全员决策：' + SAME_PACKAGE, 'warn']);

  const save = harness({ answers: { '/server-save': () => refusal(400, packageRefusal()) } });
  await save.load();
  await save.choose('K2', 'include');
  await save.save();
  assert.equal(save.status(), SAME_PACKAGE);

  const uploadSave = harness({ answers: { 't1/screening-arbitrations': () => refusal(400, packageRefusal(['one', 'two'])) } });
  await uploadSave.upload(files());
  await uploadSave.choose('K2', 'include');
  await uploadSave.save();
  assert.equal(uploadSave.status(), 'two 与 one 的决策包内容相同；请检查是否重复导入');
});

test('the sentence of the identical packages follows the language of the interface', async () => {
  const english = harness({ language: 'en', answers: { '/server-merge': () => refusal(400, packageRefusal()) } });
  await english.load();
  assert.ok(english.status().endsWith('bob and alice submitted identical decision packages; check whether the same file was imported twice'),
    english.status());
  assert.equal(CJK.test(english.status()), false, 'no Chinese left: ' + english.status());

  const russian = harness({ language: 'ru', answers: { '/server-save': () => refusal(400, packageRefusal()) } });
  await russian.load();
  await russian.choose('K2', 'include');
  await russian.save();
  assert.equal(russian.status(), 'Пакеты решений bob и alice полностью совпадают; проверьте, не импортирован ли один и тот же файл дважды');
});

test('when the server sends only its own sentence it is shown as it is', async () => {
  const off = harness({ answers: { '/server-merge': () => refusal(400, SAME_PACKAGE) } });
  await off.load();
  assert.equal(off.status(), '无法加载全员决策：' + SAME_PACKAGE);

  const noNames = harness({ answers: { '/server-save': () => refusal(400, packageRefusal(null)) } });
  await noNames.load();
  await noNames.choose('K2', 'include');
  await noNames.save();
  assert.equal(noNames.status(), SAME_PACKAGE);
  assert.equal(noNames.status().includes('{'), false, 'no placeholder is left in the text');
});

/* ---------- the team panel: can adjudication start ---------- */

test('the owner of a team task sees that adjudication can start now', async () => {
  const page = harness();
  await page.refresh();
  assert.equal(page.line().hidden, false);
  assert.deepEqual(page.texts(), ['可以开始裁决。']);
  const [ask] = page.sent('/readiness');
  assert.equal(ask.url, BASE + '/screening-arbitrations/readiness?stage=stage1');
  assert.equal(ask.method, 'GET');
  assert.equal(page.nodes['#teamMessage'].textContent, '');
});

test('each thing that is missing gets its own sentence, in the order the server gives', async () => {
  for (const [code, text] of Object.entries(SENTENCES)) {
    const page = harness({ answers: { '/readiness': () => answer(200, notReady([code])) } });
    await page.refresh();
    assert.deepEqual(page.said(), [INTRO, text], code);
    assert.equal(page.line().textContent, INTRO + ' ' + text + (page.pieces().some(child => child.tag === 'button') ? ' 前往暂停筛选' : ''),
      'the sentences are separated by a space, in every language');
    assert.equal(page.line().hidden, false, code);
  }
  const all = Object.keys(SENTENCES);
  const page = harness({ answers: { '/readiness': () => answer(200, notReady(all)) } });
  await page.refresh();
  assert.deepEqual(page.said(), [INTRO, ...all.map(code => SENTENCES[code])]);
});

test('only whoever may pause gets the way to the pause controls, and it leads to the stage controls', async () => {
  const page = harness({ answers: { '/readiness': () => answer(200, notReady(['arbitration_screening_not_paused'])) } });
  await page.refresh();
  const [button] = page.line().children.filter(child => child.tag === 'button');
  assert.ok(button, 'the owner may pause, so there is a button');
  assert.equal(button.textContent, '前往暂停筛选');
  assert.equal(button.attrs.type, 'button');
  assert.equal(page.nodes['#wf-policy select'].focused, false);
  await fire(button);
  assert.equal(page.nodes['#wf-policy select'].focused, true, 'the first stage control has the focus');
  assert.equal(page.nodes['#wf-policy select'].scrolled, true, 'and is brought into view');

  const other = harness({ answers: { '/readiness': () => answer(200,
    notReady(['arbitration_screening_not_paused'], { canPause: false })) } });
  await other.refresh();
  assert.equal(other.line().children.some(child => child.tag === 'button'), false, 'no button for someone who may not pause');
  assert.deepEqual(other.said(), [INTRO, SENTENCES.arbitration_screening_not_paused]);

  /* The button belongs to that one sentence: another thing missing does not repeat it. */
  const both = harness({ answers: { '/readiness': () => answer(200,
    notReady(['team_arbitration_roster_unavailable', 'arbitration_screening_not_paused'])) } });
  await both.refresh();
  assert.equal(both.line().children.filter(child => child.tag === 'button').length, 1);
  assert.equal(both.line().children.at(-1).tag, 'button');
});

test('when the check is not offered or cannot be read the line is not shown and nothing fails', async () => {
  const replies = [
    ['the switch is off', () => OFF()],
    ['not allowed', () => refusal(403, '当前账号不是该任务的参与者。')],
    ['busy', () => refusal(503, '筛选员决策库暂时无法读取，请稍后重试。')],
    ['not a yes or no', () => answer(200, { ready: 'yes' })],
    ['not a list of codes', () => answer(200, { ready: false, missing: 'task_not_registered' })],
    ['a code the page does not know', () => answer(200, { ready: false, missing: ['a_code_the_page_does_not_know'] })],
    ['no answer at all', () => { throw new TypeError('Failed to fetch'); }],
  ];
  for (const [name, reply] of replies) {
    const page = harness({ answers: { '/readiness': reply } });
    await page.refresh();
    assert.equal(page.line().hidden, true, name + ': the line stays hidden');
    assert.equal(page.nodes['#teamMessage'].textContent, '', name + ': nothing is reported as an error');
  }
  /* A line that was shown goes away when the check stops being offered. */
  const answers = { '/readiness': () => answer(200, READY) };
  const page = harness({ answers });
  await page.refresh();
  assert.equal(page.line().hidden, false);
  answers['/readiness'] = OFF;
  await page.refresh();
  assert.equal(page.line().hidden, true);
});

test('the line is asked for the owner of a team task only', async () => {
  const personal = harness({ answers: { '/team-progress': () => answer(200, { ...PROGRESS, team: false }) } });
  await personal.refresh();
  assert.equal(personal.sent('/readiness').length, 0, 'a task without a team does not ask');
  assert.equal(personal.line().hidden, true);

  const member = harness({ answers: { '/team-progress': () => answer(200, { ...PROGRESS, can_manage: false }) } });
  await member.refresh();
  assert.equal(member.sent('/readiness').length, 0, 'a member who does not manage the team does not ask');
  assert.equal(member.line().hidden, true);
});

test('the line is asked again every time the panel refreshes, also when the team counts did not change', async () => {
  let reply = notReady(['arbitration_screening_not_paused']);
  const page = harness({ answers: { '/readiness': () => answer(200, reply) } });
  await page.refresh();
  assert.deepEqual(page.said(), [INTRO, SENTENCES.arbitration_screening_not_paused]);
  /* Pausing the stages changes nothing in the team counts, so the panel itself is not drawn again. */
  reply = READY;
  await page.refresh();
  assert.equal(page.sent('/team-progress').length, 2);
  assert.equal(page.sent('/readiness').length, 2);
  assert.deepEqual(page.texts(), ['可以开始裁决。']);
});

test('an answer that belongs to a task the user has left is dropped', async () => {
  const waiting = [];
  const page = harness({ answers: { '/readiness': call => new Promise(resolve => waiting.push({ call, resolve })) } });
  const first = page.refresh();
  await settle();
  assert.equal(waiting.length, 1);
  page.context.S.task = { task_id: 't2' };
  const second = page.refresh();
  await settle();
  assert.equal(waiting.length, 2);
  assert.equal(waiting[1].call.url, '/api/tasks/t2/screening-arbitrations/readiness?stage=stage1');
  assert.equal(page.line().hidden, true, 'the line of the task left is not shown under the new one');
  waiting[1].resolve(answer(200, notReady(['no_conflicts'])));
  await second;
  waiting[0].resolve(answer(200, READY));
  await first;
  await settle();
  assert.deepEqual(page.said(), [INTRO, SENTENCES.no_conflicts], 'the line is the one of the task shown now');
});

test('when the team data can no longer be read the line goes away', async () => {
  const page = harness();
  await page.refresh();
  assert.equal(page.line().hidden, false);
  page.context.api = async () => { throw new Error('任务数据暂时读不到。'); };
  await page.refresh();
  assert.equal(page.line().hidden, true);
});

test('on an English interface the line is in English', async () => {
  const page = harness({ language: 'en', answers: { '/readiness': () => answer(200,
    notReady(['task_not_registered', 'arbitration_screening_not_paused'])) } });
  await page.refresh();
  assert.deepEqual(page.texts(), ['Adjudication cannot start yet. What is still missing:',
    'The task has not finished its team setup.',
    'Screening is not fully paused yet; it has to be paused before adjudication.', 'Go to pause screening']);
  assert.equal(page.line().textContent, 'Adjudication cannot start yet. What is still missing: '
    + 'The task has not finished its team setup. '
    + 'Screening is not fully paused yet; it has to be paused before adjudication. Go to pause screening');
  assert.equal(CJK.test(page.line().textContent), false, page.line().textContent);
});

/* ---------- the dictionary ---------- */

test('the sentence of the identical packages is registered by its key in ten languages with the same two placeholders', () => {
  const words = dictionary();
  vm.runInNewContext(read('server_messages_locale.js'), { window: { RFLang: words }, RFLang: words });
  assert.equal(words.has('team.arbitration_packages_identical'), true, 'the key is registered');
  for (const code of Object.keys(LANGUAGE_INDEX)) {
    words.set(code);
    const text = words.t('team.arbitration_packages_identical', { earlier: 'first', later: 'second' });
    assert.ok(text.includes('second') && text.includes('first'), code + ': ' + text);
    assert.equal(text.includes('{'), false, code + ': a placeholder was left');
    /* Japanese keeps its own script, kanji included. */
    if (!['zh-CN', 'ja'].includes(code)) assert.equal(CJK.test(text), false, code + ': ' + text);
  }
  /* The page turns the list of two names into the two the sentence needs. */
  const page = harness();
  const say = (key, params) => page.context.window.RFServerMessage(key, params);
  assert.equal(say('team.arbitration_packages_identical', { labels: ['alice', 'bob'] }), SAME_PACKAGE);
  assert.equal(say('team.arbitration_packages_identical', { labels: ['only-one'] }), null, 'not two names: no keyed sentence');
  assert.equal(say('team.arbitration_packages_identical', {}), null);
  assert.equal(say('team.arbitration_packages_identical'), null);
  assert.equal(say('team.arbitration_item_finalized', { zotero_keys: ['K1'] }), '该条目的仲裁已生效，不能改判。',
    'the other keyed sentence is not touched');
});

test('the page loads the changed dictionaries under new version tokens', () => {
  const token = name => new RegExp('src="\\./' + name + '\\?v=([^"]+)"').exec(html)?.[1];
  assert.notEqual(token('interface_locale.js'), '20261211-settled-rule-loosening', 'the token of the interface dictionary changed');
  assert.notEqual(token('server_messages_locale.js'), '20261212-removed-routes', 'the token of the server sentences changed');
  assert.notEqual(token('arabic_locale.js'), '20261212-removed-routes', 'the token of the Arabic dictionary changed');
  assert.match(read('arabic_locale.js'), /\{later\} و\{earlier\}/);
});
