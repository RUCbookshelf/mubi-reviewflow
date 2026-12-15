'use strict';
/*
 * Team consensus review of risk of bias: the shell of its card in the analysis page, the banner of
 * each role, the notice and the button on top of the personal tool in a team task, the way the
 * navigation treats a tool of team tasks only (listed or not, and where its address leads), the
 * button of the appraisal workspace, and the switch of the page.
 *
 * What runs here is the page's own code: navigation_registry.js and analysis_rob_shared.js whole,
 * applyRoute, refreshOffer, refreshNavigation and refreshCatalog cut out of analysis_navigation.js,
 * and the dictionary file, on a small page built by hand; the requests are answered by the test
 * with what the routes in custom_backend answer. The rest is read from the files as they are.
 *
 * Run the same file against the code before the change with RF_CORE_REPO=<that tree>: the tool,
 * the card and the script are missing there, so every test is red.
 */
const suite = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const repo = process.env.RF_CORE_REPO || path.join(__dirname, '../..');
const read = name => fs.readFileSync(path.join(repo, 'custom_frontend', name), 'utf8').replace(/\r\n/g, '\n');
const between = (start, end, source) => {
  const at = source.indexOf(start);
  assert.ok(at >= 0, 'start marker: ' + start);
  const to = source.indexOf(end, at);
  assert.ok(to > at, 'end marker: ' + end);
  return source.slice(at, to);
};
/* What the page scripts build comes from another realm: compare it as plain data. */
const plain = value => JSON.parse(JSON.stringify(value));
const settle = () => new Promise(resolve => setImmediate(resolve));
const flush = async () => { for (let i = 0; i < 12; i += 1) await settle(); };
/* Every test ends in time or is red: one that never settles is marked failed, it does not hold the suite. */
const test = (name, run) => suite(name, {timeout: 5000}, run);

const TOOL = 'team-rob';
const VIEW = ['overview', 'compare', 'consensus', 'chart', 'sensitivity', 'export'];

/* ---------- a small page ----------
 * nameIn: the property an element names its tag in. A real page has localName (and tagName) and no
 * "tag"; the page built by hand here names it in tag unless a test asks for localName only. */
function node(nameIn, tag) {
  const item = {
    children: [], attrs: {}, dataset: {}, listeners: {}, style: {}, open: false,
    id: '', value: '', title: '', hidden: false, disabled: false, tabIndex: 0,
    get textContent() { return this._text + this.children.map(child => typeof child === 'string' ? child : child.textContent).join(''); },
    set textContent(value) { this._text = String(value); this.children = []; },
    _text: '',
    get className() { return [...this.classList.names].join(' '); },
    set className(value) { this.classList.names = new Set(String(value).split(/\s+/).filter(Boolean)); },
    classList: {names: new Set(),
      toggle(name, on) { if (on === undefined) on = !this.names.has(name); if (on) this.names.add(name); else this.names.delete(name); return on; },
      add(...names) { for (const name of names) this.classList.names.add(name); },
      remove(...names) { for (const name of names) this.classList.names.delete(name); },
      contains(name) { return this.classList.names.has(name); }},
    setAttribute(name, value) {
      this.attrs[name] = String(value);
      if (name === 'class') this.className = String(value);
      else if (name === 'hidden') this.hidden = true;
      else if (['id', 'title', 'tabindex'].includes(name)) this[name === 'tabindex' ? 'tabIndex' : name] = String(value);
      else if (name.startsWith('data-')) this.dataset[name.slice(5).replace(/-([a-z])/g, (_, letter) => letter.toUpperCase())] = String(value);
    },
    removeAttribute(name) { delete this.attrs[name]; },
    getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; },
    append(...added) {
      for (const child of added.flat(Infinity)) {
        if (child === null || child === undefined) continue;
        if (typeof child !== 'string') child.parentElement = this;
        this.children.push(child);
      }
    },
    prepend(...added) { this.children.unshift(...added.filter(child => child != null)); },
    after(...added) {
      if (!this.parentElement) return;
      const at = this.parentElement;
      at.children.splice(at.children.indexOf(this) + 1, 0, ...added.filter(child => child != null));
      for (const child of added) if (child && typeof child !== 'string') child.parentElement = at;
    },
    replaceChildren(...added) { this.children = []; this._text = ''; this.append(...added); },
    focus() { this.focused = true; },
    addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); },
    /* The word of an element reaches the element and then those around it, as on a page. */
    dispatchEvent(event) {
      event.target = this;
      for (let at = this; at; at = at.parentElement) {
        event.currentTarget = at;
        for (const handler of (at.listeners[event.type] || []).slice()) handler(event);
        if (event.cancelBubble) break;
      }
      return true;
    },
    closest(selector) {
      for (let at = this; at; at = at.parentElement) {
        const want = selector.replace(/^\[|\]$/g, '').split('=');
        if (want[0] in at.attrs && (want[1] === undefined || at.attrs[want[0]] === want[1].replace(/"/g, ''))) return at;
      }
      return null;
    },
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; },
    querySelectorAll(selector) {
      const found = [];
      const visit = current => {
        for (const child of current.children) {
          if (typeof child === 'string') continue;
          const part = selector.split(',')[0].trim();
          const ok = part[0] === '#' ? child.id === part.slice(1) : child[nameIn] === part;
          if (ok) found.push(child);
          visit(child);
        }
      };
      visit(this);
      return found;
    },
  };
  item[nameIn] = tag;
  Object.defineProperties(item, {parentElement: {value: null, writable: true}});
  return item;
}

/* ---------- the real dictionary of the review, read through a T() of the page's kind ---------- */
const LANGUAGES = ['zh', 'en', 'fr', 'ru', 'es', 'ja', 'pt', 'de', 'sr', 'ko'];
function dictionary() {
  const context = {rows: new Map(), RFLang: {register(pairs) { for (const row of pairs) for (const alias of row.aliases || []) context.rows.set(alias, row); }}};
  vm.runInNewContext(read('analysis_rob_shared_locale.js'), context, {filename: 'analysis_rob_shared_locale.js'});
  return context.rows;
}
function translateFrom(rows, language) {
  return (key, ...args) => {
    const row = rows.get(key);
    const text = row ? row[LANGUAGES.indexOf(language)] : key;
    return args.length ? text.replace(/\{(\d+)\}/g, (_, index) => args[index]) : text;
  };
}

/* ---------- the registry, as the page loads it ---------- */
function registryPage() {
  const context = {window: {}, document: {getElementById: () => null}};
  vm.runInNewContext(read('navigation_registry.js'), context, {filename: 'navigation_registry.js'});
  return context;
}

/* ---------- what the server answers ----------
 * team: what team-progress says about the task (custom_backend.main: "team" is whether the task was
 * latched as a team task; "owner_user_id" is the task owner). me: what the catalog of the review
 * says about the one who asks (custom_backend.rob_shared_api.shared_catalog: "me" with user_id,
 * username, is_owner, can_submit, can_reconcile; the owner reads everything whatever the owner's
 * role, so can_reconcile is true for the owner). ownerRole: the business role the owner chose for
 * the owner's own account (GET …/collaboration/business-role lists a row with "role" per account).
 * refused: the catalog answers 403 (an account with no role). */
const CATALOG = '/analysis/risk-of-bias/v2/shared/catalog';
function serverFor({team = true, teamFails = false, me = null, ownerRole = null, refused = false, hold = () => null} = {}) {
  const calls = [];
  const state = {ownerRole};
  const api = async url => {
    calls.push(url);
    const gate = hold(url);
    if (gate) await gate.promise;
    if (url.endsWith('/team-progress')) {
      if (teamFails) throw Object.assign(new Error('Task collaboration state is unavailable.'), {status: 503});
      return {members: [], team, legacy_registration: null, can_manage: true, owner_user_id: 1, grants: []};
    }
    if (url.endsWith('/collaboration/business-role')) {
      return {roles: [{user_id: 1, username: 'owner', participant: true, role: state.ownerRole,
        config: state.ownerRole ? 'ok' : 'unconfigured', conflict: false, grants: []}]};
    }
    if (url.endsWith(CATALOG)) {
      if (refused) throw Object.assign(new Error('Task RoB access denied.'), {status: 403, messageKey: 'analysis.rob.rob_access_denied'});
      return {me, required_assessors: 2, assessor_count: me?.can_reconcile ? 2 : 0, assessors: [], mappings: [], studies: [], strata: []};
    }
    throw new Error('unexpected request ' + url);
  };
  return {api, calls, state};
}

/* ---------- the review on the small page ----------
 * nameIn: how the elements of the page name their tag ("tag" or "localName").
 * runtime: what the page knows when the app was entered: "on" (the server's switch is on), "off",
 * "older" (an older server whose /api/runtime has no item for it: the page is not told).
 * me: what the catalog says about the one who asks; the test may change it on the way (a role that
 * the owner changes while the page is open). */
function makeEl(make) {
  return (tag, attrs, ...children) => {
    const item = make(tag);
    for (const [name, value] of Object.entries(attrs || {})) {
      if (value === null || value === undefined) continue;
      if (name === 'class') item.className = value;
      else if (name === 'text') item.textContent = value;
      else if (name.startsWith('on')) item.addEventListener(name.slice(2), value);
      else item.setAttribute(name, value);
    }
    item.append(...children);
    return item;
  };
}
async function harness({nameIn = 'tag', runtime = 'on', language = 'zh', me = null, ownerRole = null, ...server} = {}) {
  const make = tag => node(nameIn, tag);
  const elements = {};
  const document = {
    body: make('body'), listeners: {},
    getElementById: id => elements[id] || null,
    addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); },
    dispatchEvent(event) { for (const handler of (this.listeners[event.type] || []).slice()) handler(event); return true; },
  };
  const personal = make('div'); personal.id = 'anJumpRob';
  const heading = make('b'); heading.textContent = 'Risk of bias';
  const panel = make('details'); panel.id = 'anRobSensitivityPanel';
  const summary = make('summary'); summary.textContent = 'Sensitivity';
  const firstHint = make('p'); firstHint._text = 'first hint';
  panel.append(summary, firstHint);
  personal.append(heading, make('div'));
  const host = make('div'); host.id = 'anJumpTeamRob';
  const ownHeading = make('b'); ownHeading.textContent = 'Team';
  host.append(ownHeading);
  elements.anJumpRob = personal; elements.anJumpTeamRob = host; elements.anRobSensitivityPanel = panel;
  document.body.append(personal, host);

  const registry = registryPage();
  const rows = dictionary();
  const S = {page: 'analysis', user: {user_id: me?.user_id ?? 1, username: me?.username ?? 'zhang'}, task: {task_id: 't1'}};
  const route = {page: 'analysis', group: 'data', tool: 'studies'};
  const effects = {refreshOffer: 0, navigate: [], applied: [], rendered: [], replaced: [], go: []};
  const sandbox = {
    console, document, S,
    CustomEvent: class { constructor(type, init) { this.type = type; this.detail = init?.detail; } },
    location: {hash: '#workspace/analysis/data/studies'},
    history: {replaceState: (state, title, url) => effects.replaced.push(url), pushState: (state, title, url) => effects.replaced.push(url)},
    el: makeEl(make),
    T: translateFrom(rows, language),
    runtimeMode: 'server',
    taskApi: () => '/api/tasks/' + S.task.task_id,
    go: async page => { effects.go.push(page); S.page = page; return true; },
    window: null,
  };
  sandbox.window = sandbox;
  sandbox.window.AnalysisRobShared = undefined;
  sandbox.window.RFNavigation = registry.window.RFNavigation;
  sandbox.window.RFAnalysisWorkspace = {
    currentRoute: () => route,
    refreshOffer: () => { effects.refreshOffer += 1; },
    applyRoute: next => { effects.applied.push(plain(next)) },
  };
  sandbox.window.RFWorkspaceShell = {navigate: async next => { effects.navigate.push(plain(next)); }};
  const real = serverFor({me, ownerRole, ...server});
  sandbox.api = real.api;
  vm.createContext(sandbox);
  vm.runInContext(read('analysis_rob_shared.js'), sandbox, {filename: 'analysis_rob_shared.js'});
  const shared = sandbox.window.AnalysisRobShared;
  if (runtime !== 'older') shared.setSwitch(runtime !== 'off');
  effects.refreshOffer = 0;
  await flush();
  const fire = (type, detail) => document.dispatchEvent(new sandbox.CustomEvent(type, {detail}));
  const show = async tool => {
    route.tool = tool;
    fire('reviewflow:analysis-view-changed', {...route});
    await flush();
  };
  return {
    sandbox, shared, effects, calls: real.calls, document, host, personal, elements, rows, S, route, fire, show, me,
    ownerRole: role => { real.state.ownerRole = role; },
    byId: id => [personal, host, document.body, panel].map(root => root.querySelector('#' + id)).find(Boolean) || elements[id] || null,
    banner: () => host.querySelector('#anTeamRobBanner'),
    tabs: () => host.querySelector('#anTeamRobTabs'),
    tabKeys: () => host.querySelector('#anTeamRobTabs').children.map(tab => tab.dataset.anTeamTab),
    tabNames: () => host.querySelector('#anTeamRobTabs').children.map(tab => tab.textContent),
    status: () => host.querySelector('#anTeamRobStatus').textContent,
    panel: () => host.querySelector('#anTeamRobPanel'),
    notice: () => personal.querySelector('#anRobTeamNotice'),
  };
}

/* ---------- the registry ---------- */
test('the review is a tool of the analysis page right after the personal tool, for team tasks only', () => {
  const {window: page} = registryPage();
  const tools = page.RFNavigation.tools;
  const at = tools.findIndex(tool => tool.id === TOOL);
  assert.ok(at >= 0, 'the registry knows the tool of the team review');
  assert.equal(tools[at - 1].id, 'risk-of-bias', 'it comes right after the personal tool');
  assert.deepEqual(plain({...tools[at], keywords: undefined}), {id: TOOL, group: 'data', label: '团队共评', view: 'anJumpTeamRob', teamOnly: true});
  assert.equal(tools.filter(tool => tool.teamOnly).length, 1, 'no other tool is marked teamOnly');
  assert.deepEqual(plain(page.RFNavigation.parse('#workspace/analysis/data/' + TOOL)), {page: 'analysis', group: 'data', tool: TOOL});
  assert.equal(page.RFNavigation.href(page.RFNavigation.routeFor(tools[at])), '#workspace/analysis/data/' + TOOL);
});

test('a tool of team tasks only is listed once the task is known to be a team task, and can still be gone to until then', () => {
  const {window: page} = registryPage();
  const registry = page.RFNavigation, tool = registry.tool(TOOL), other = registry.tool('risk-of-bias');
  const states = [
    {shared: undefined, listed: false, reachable: false},
    {shared: {isOn: () => true, teamTask: () => null}, listed: false, reachable: true},
    {shared: {isOn: () => true, teamTask: () => true}, listed: true, reachable: true},
    {shared: {isOn: () => true, teamTask: () => false}, listed: false, reachable: false},
    {shared: {isOn: () => false, teamTask: () => true}, listed: false, reachable: false},
    {shared: {isOn: () => false, teamTask: () => null}, listed: false, reachable: false},
  ];
  for (const state of states) {
    page.AnalysisRobShared = state.shared;
    assert.equal(registry.listed(tool), state.listed, 'listed ' + JSON.stringify(state));
    assert.equal(registry.reachable(tool), state.reachable, 'reachable ' + JSON.stringify(state));
    assert.equal(registry.listed(other), true, 'the personal tool is always listed');
    assert.equal(registry.reachable(other), true, 'the personal tool can always be gone to');
    assert.equal(registry.offered(registry.tools).includes(tool), state.listed, 'offered ' + JSON.stringify(state));
    assert.equal(registry.offered(registry.tools).includes(other), true);
  }
});

/* ---------- the card ---------- */
test('a coder sees the banner of a coder and one tab, and nothing is asked until the card is on screen', async () => {
  const page = await harness({me: {user_id: 7, username: 'zhang', is_owner: false, can_submit: true, can_reconcile: false}});
  assert.equal(page.shared.teamTask(), true, 'the server said this is a team task');
  assert.equal(page.calls.filter(url => url.endsWith(CATALOG)).length, 0, 'nothing is asked of the review while another tool is on screen');
  await page.show(TOOL);
  assert.deepEqual(page.calls, ['/api/tasks/t1/team-progress', '/api/tasks/t1' + CATALOG]);
  assert.equal(page.banner().textContent, '你是编码者：先独立完成自己的评估。你看不到别人的评估，别人也看不到你的；核对员汇总后才会并排比较。');
  assert.equal(page.banner().hidden, false);
  assert.deepEqual(page.tabKeys(), ['mine']);
  assert.deepEqual(page.tabNames(), ['我的评估']);
  assert.equal(page.shared.role(), 'coder');
  assert.equal(page.status(), '');
  assert.equal(page.panel().hidden, false);
  assert.equal(page.panel().textContent, '这里还没有内容。');
});

test('an adjudicator sees the banner of an adjudicator and the tabs of the whole review', async () => {
  const page = await harness({me: {user_id: 8, username: 'li', is_owner: false, can_submit: false, can_reconcile: true}});
  await page.show(TOOL);
  assert.equal(page.banner().textContent, '你是核对员：可以看所有人的评估，并排比较后录一份共识。');
  assert.deepEqual(page.tabKeys(), VIEW);
  assert.deepEqual(page.tabNames(), ['进展总览', '并排核对', '共识记录', '图表', '敏感性分析', '导出']);
  assert.equal(page.shared.role(), 'reconciler');
  assert.equal(page.host.querySelector('#anTeamRobOwnerHint').hidden, true, 'the hint of an owner who assesses too is not for the adjudicator');
});

test('the owner sees everything but records no consensus; an owner who is an assessor as well starts on the owner\'s own assessments; an owner who is the adjudicator is told so', async () => {
  const catalog = {user_id: 1, username: 'owner', is_owner: true, can_submit: false, can_reconcile: true};
  const plain1 = await harness({ownerRole: null, me: {...catalog}});
  await plain1.show(TOOL);
  assert.equal(plain1.banner().textContent, '你是负责人，可以查看全部进展、出图、做敏感性分析和导出。要录共识或写评估，请先在成员管理里给自己选对应角色。');
  assert.deepEqual(plain1.tabKeys(), VIEW, 'no tab of the owner\'s own assessments without the role');
  assert.equal(plain1.host.querySelector('#anTeamRobOwnerHint').hidden, true);
  assert.equal(plain1.shared.role(), 'owner');
  assert.deepEqual(plain1.calls, ['/api/tasks/t1/team-progress', '/api/tasks/t1/collaboration/business-role', '/api/tasks/t1' + CATALOG],
    'the catalog lets the owner read everything whatever the role, so the owner\'s own role is asked for as well');
  const assessor = await harness({ownerRole: 'coder', me: {...catalog, can_submit: true}});
  await assessor.show(TOOL);
  assert.equal(assessor.banner().textContent, plain1.banner().textContent, 'the banner of the owner');
  assert.deepEqual(assessor.tabKeys(), ['mine', ...VIEW]);
  assert.equal(assessor.host.querySelector('#anTeamRobOwnerHint').hidden, false, 'why the others\' assessments stay folded is said');
  assert.equal(assessor.host.querySelector('#anTeamRobOwnerHint').textContent, '你本人也是评估者，所以你有权限看到所有人的评估。下面默认只显示你自己的。');
  const adjudicator = await harness({ownerRole: 'reconciler', me: {...catalog}});
  await adjudicator.show(TOOL);
  assert.equal(adjudicator.banner().textContent, '你是核对员：可以看所有人的评估，并排比较后录一份共识。');
  assert.deepEqual(adjudicator.tabKeys(), VIEW);
  assert.equal(adjudicator.shared.role(), 'reconciler');
});

test('a member with no role is told so and gets no tab', async () => {
  const page = await harness({refused: true});
  await page.show(TOOL);
  assert.equal(page.banner().textContent, '你在这个团队里还没有角色。请找负责人在成员管理里给你选「编码者」或「核对员」。');
  assert.equal(page.banner().hidden, false);
  assert.deepEqual(page.tabKeys(), []);
  assert.equal(page.shared.role(), 'none');
  assert.equal(page.status(), '', 'the refusal is said by the banner, not as an error');
  assert.equal(page.panel().hidden, true);
});

test('the banner waits for the server: nothing is asked while it is unknown whether this is a team task, and the late answer of a task left behind is dropped', async () => {
  let release;
  const gate = {promise: new Promise(resolve => { release = resolve; })};
  const page = await harness({hold: url => url.endsWith('/team-progress') ? gate : null,
    me: {user_id: 7, username: 'zhang', is_owner: false, can_submit: true, can_reconcile: false}});
  assert.equal(page.shared.teamTask(), null, 'not said yet');
  await page.show(TOOL);
  assert.equal(page.calls.filter(url => url.endsWith(CATALOG)).length, 0, 'the catalog is not asked for yet');
  assert.equal(page.status(), '正在载入团队共评…');
  assert.equal(page.effects.refreshOffer, 0);
  release();
  await flush();
  assert.equal(page.shared.teamTask(), true);
  assert.equal(page.effects.refreshOffer, 1, 'the navigation lists the tools again once it is said');
  assert.equal(page.banner().textContent.startsWith('你是编码者'), true);
  assert.equal(page.calls.filter(url => url.endsWith(CATALOG)).length, 1);
});

test('a task that is not a team task: no tab and nothing is asked of the review; the notice on the personal tool stays away', async () => {
  const page = await harness({team: false, me: {user_id: 1, username: 'owner', is_owner: true, can_submit: true, can_reconcile: true}});
  assert.equal(page.shared.teamTask(), false);
  assert.equal(page.shared.teamEntry(), false);
  assert.equal(page.notice().hidden, true);
  assert.equal(page.elements.anRobSensitivityPanel.querySelector('#anRobTeamSensitivityNote').hidden, true);
  await page.show(TOOL);
  assert.equal(page.calls.filter(url => url.endsWith(CATALOG)).length, 0, 'the navigation turns this visit away; nothing is asked before');
  assert.equal(page.banner().hidden, true);
  assert.equal(page.shared.role(), null);
});

test('when the team state cannot be read the review is not offered', async () => {
  const page = await harness({teamFails: true});
  assert.equal(page.shared.teamTask(), false);
  assert.equal(page.shared.teamEntry(), false);
  assert.equal(page.notice().hidden, true);
});

test('the address of each request is fixed when its action starts, and the answer of a task left behind is dropped', async () => {
  let release;
  const gate = {promise: new Promise(resolve => { release = resolve; })};
  const page = await harness({hold: url => url.endsWith(CATALOG) ? gate : null,
    me: {user_id: 7, username: 'zhang', is_owner: false, can_submit: true, can_reconcile: false}});
  await page.show(TOOL);
  assert.equal(page.status(), '正在载入团队共评…');
  page.S.task = {task_id: 't2'};
  page.route.tool = 'studies';
  page.fire('reviewflow:analysis-view-changed', {...page.route});
  page.fire('reviewflow:task-context-changed', 't2');
  await flush();
  release();
  await flush();
  assert.equal(page.banner().hidden, true, 'the answer of the first task does not reach the page');
  assert.equal(page.shared.role(), null);
  assert.deepEqual(page.calls.filter(url => url.endsWith(CATALOG)), ['/api/tasks/t1' + CATALOG], 'it went to the task it was asked for');
  assert.equal(page.shared.teamTask(), true, 'the second task was asked about on its own');
});

/* ---------- the switch of the page ---------- */
test('with the switch off nothing of the review is offered, the notice stays away and nothing is asked of the review', async () => {
  const page = await harness({runtime: 'off', me: {user_id: 8, username: 'li', is_owner: false, can_submit: false, can_reconcile: true}});
  assert.equal(page.shared.isOn(), false);
  assert.equal(page.shared.teamTask(), true, 'the task is a team task all the same');
  assert.equal(page.shared.teamEntry(), false);
  assert.equal(page.notice().hidden, true);
  await page.show(TOOL);
  assert.equal(page.calls.filter(url => url.endsWith(CATALOG)).length, 0, 'the navigation turns this visit away; nothing is asked before');
  assert.equal(page.banner().hidden, true);
  assert.equal(await page.shared.open(), false, 'the button of the review does nothing');
});

test('an older server whose answer has no item for the switch shows the review', async () => {
  const page = await harness({runtime: 'older', me: {user_id: 8, username: 'li', is_owner: false, can_submit: false, can_reconcile: true}});
  assert.equal(page.shared.isOn(), true);
  assert.equal(page.shared.teamEntry(), true);
  assert.equal(page.notice().hidden, false);
  await page.show(TOOL);
  assert.equal(page.banner().textContent, '你是核对员：可以看所有人的评估，并排比较后录一份共识。');
});

test('turning the switch while another tool is on screen asks nothing of the review', async () => {
  const page = await harness({me: {user_id: 7, username: 'zhang', is_owner: false, can_submit: true, can_reconcile: false}});
  page.shared.setSwitch(false);
  page.shared.setSwitch(true);
  await flush();
  assert.equal(page.calls.filter(url => url.endsWith(CATALOG)).length, 0, 'the catalog is asked only while the card is on screen');
  assert.equal(page.shared.teamEntry(), true);
});

test('the switch turned off while the review is on screen tells the navigation, which turns the visit away', async () => {
  const page = await harness({me: {user_id: 8, username: 'li', is_owner: false, can_submit: false, can_reconcile: true}});
  await page.show(TOOL);
  assert.equal(page.banner().hidden, false);
  const told = page.effects.refreshOffer;
  page.shared.setSwitch(false);
  assert.equal(page.effects.refreshOffer, told + 1, 'the navigation lists the tools again');
  assert.equal(page.shared.role(), null, 'what was read is dropped');
  assert.equal(page.notice().hidden, true);
  page.shared.setSwitch(true);
  await flush();
  assert.equal(page.effects.refreshOffer, told + 2);
  assert.equal(page.shared.role(), 'reconciler', 'back on, the review is read again');
});

/* ---------- the personal tool in a team task ---------- */
test('in a team task the personal tool says on top that its records are personal and offers the way to the review', async () => {
  const page = await harness({team: true});
  const notice = page.notice();
  assert.equal(notice.hidden, false);
  assert.equal(notice.textContent, '个人记录：只保存在你自己的工作库里，团队其他人看不到，团队的分析也不用它。去团队共评');
  assert.equal(page.personal.children.indexOf(notice), 1, 'right after the heading of the card, above the form');
  const button = notice.querySelector('button');
  assert.equal(button.textContent, '去团队共评');
  await button.dispatchEvent({type: 'click'});
  await flush();
  assert.deepEqual(page.effects.navigate, [{page: 'analysis', group: 'data', tool: TOOL}]);
  const note = page.elements.anRobSensitivityPanel.querySelector('#anRobTeamSensitivityNote');
  assert.equal(note.hidden, false);
  assert.equal(note.textContent, '这里用的是你个人的旧版判断。要用团队共识做排除，请到「团队共评」的敏感性分析。');
  assert.deepEqual(page.elements.anRobSensitivityPanel.children.map(child => child === note ? 'note' : child.localName || child.tag), ['summary', 'note', 'p']);
});

test('the same on elements that name their tag in localName only, as a real page does', async () => {
  const page = await harness({nameIn: 'localName', me: {user_id: 8, username: 'li', is_owner: false, can_submit: false, can_reconcile: true}});
  assert.equal('tag' in page.personal, false, 'these elements have no "tag"');
  assert.equal(page.notice().hidden, false);
  assert.equal(page.personal.children.indexOf(page.notice()), 1, 'the notice follows the heading found by its localName');
  await page.show(TOOL);
  assert.equal(page.banner().textContent, '你是核对员：可以看所有人的评估，并排比较后录一份共识。');
  assert.deepEqual(page.tabKeys(), VIEW);
});

test('the tabs: a click chooses the tab, the arrow keys move, and a tab that is no longer there gives way to the first', async () => {
  const page = await harness({ownerRole: 'reconciler', me: {user_id: 1, username: 'owner', is_owner: true, can_submit: false, can_reconcile: true}});
  await page.show(TOOL);
  const tabs = page.tabs();
  const chosen = () => tabs.children.map(tab => tab.getAttribute('aria-selected'));
  assert.deepEqual(chosen(), ['true', ...VIEW.slice(1).map(() => 'false')]);
  await tabs.children[2].dispatchEvent({type: 'click'});
  assert.deepEqual(chosen(), VIEW.map(key => key === 'consensus' ? 'true' : 'false'));
  assert.equal(page.panel().getAttribute('aria-labelledby'), 'anTeamRobTab-consensus');
  const key = (tab, name) => {
    const event = {type: 'keydown', key: name, preventDefault() { this.prevented = true; }};
    tab.dispatchEvent(event);
    return event;
  };
  assert.equal(key(tabs.children[2], 'ArrowRight').prevented, true, 'the key is taken by the tabs');
  assert.equal(tabs.children[3].focused, true, 'the focus follows the key');
  assert.equal(tabs.children[3].getAttribute('aria-selected'), 'true');
  key(tabs.children[3], 'End');
  assert.equal(tabs.children[VIEW.length - 1].getAttribute('aria-selected'), 'true');
  key(tabs.children[VIEW.length - 1], 'ArrowRight');
  assert.equal(tabs.children[0].getAttribute('aria-selected'), 'true', 'around the end');
  /* The owner is given the role of an assessor while the page is open (the owner changes it in the
     team panel): the tab on screen is still there, the one of the owner's own assessments comes first. */
  await tabs.querySelector('#anTeamRobTab-sensitivity').dispatchEvent({type: 'click'});
  page.ownerRole('coder'); page.me.can_submit = true;
  page.fire('reviewflow:team-role-changed', {task_id: 't1'});
  await flush();
  assert.deepEqual(page.tabKeys(), ['mine', ...VIEW]);
  assert.equal(tabs.querySelector('#anTeamRobTab-sensitivity').getAttribute('aria-selected'), 'true', 'the tab on screen stays');
  assert.equal(page.banner().textContent.startsWith('你是负责人'), true, 'the banner follows the role');
  await tabs.querySelector('#anTeamRobTab-mine').dispatchEvent({type: 'click'});
  page.ownerRole(null); page.me.can_submit = false;
  page.fire('reviewflow:team-role-changed', {task_id: 't1'});
  await flush();
  assert.deepEqual(page.tabKeys(), VIEW, 'no role to assess: no tab of the owner\'s own');
  assert.equal(page.host.querySelector('#anTeamRobOwnerHint').hidden, true);
  assert.equal(tabs.querySelector('#anTeamRobTab-overview').getAttribute('aria-selected'), 'true', 'the tab that is no longer there gives way to the first');
  assert.equal(page.banner().textContent.startsWith('你是负责人'), true);
});

/* ---------- the language ---------- */
test('on an English interface the card and the notice speak English', async () => {
  const page = await harness({language: 'en', me: {user_id: 8, username: 'li', is_owner: false, can_submit: false, can_reconcile: true}});
  await page.show(TOOL);
  assert.equal(page.banner().textContent, 'You are the adjudicator: you can see everyone\'s assessments, compare them side by side and record a consensus.');
  assert.deepEqual(page.tabNames(), ['Progress', 'Compare side by side', 'Consensus records', 'Charts', 'Sensitivity analysis', 'Export']);
  assert.equal(page.host.querySelector('#anTeamRobLede').textContent.startsWith('The team assesses risk of bias together'), true);
  assert.equal(page.notice().textContent, 'Personal records: they live only in your own workspace, other members cannot see them, and team analyses do not use them.Open team consensus review');
});

/* ---------- the dictionary ---------- */
test('every sentence of the review is in the dictionary with ten languages, and is registered under its key only', () => {
  const rows = dictionary();
  assert.ok(rows.size >= 70, 'the sentences of the plan are all there: ' + rows.size);
  for (const [key, row] of rows) {
    assert.match(key, /^robTeam\.[a-z_]+$/, key);
    assert.equal(row.length, 10, key + ': ten languages');
    assert.ok(row.every(part => typeof part === 'string' && part.trim()), key + ': no empty language');
    assert.equal(row[2], row[1], key + ': the other languages hold the English sentence until the translations are written');
    assert.equal(row.aliasOnly, true, key + ': registered under its key only');
    assert.deepEqual(plain(row.aliases), [key]);
  }
  const pinned = {
    'robTeam.coder_banner': ['你是编码者：先独立完成自己的评估。你看不到别人的评估，别人也看不到你的；核对员汇总后才会并排比较。',
      'You are a coder: complete your own assessments first. You cannot see anyone else\'s, and they cannot see yours; the adjudicator compares them afterwards.'],
    'robTeam.reconciler_banner': ['你是核对员：可以看所有人的评估，并排比较后录一份共识。',
      'You are the adjudicator: you can see everyone\'s assessments, compare them side by side and record a consensus.'],
    'robTeam.owner_banner': ['你是负责人，可以查看全部进展、出图、做敏感性分析和导出。要录共识或写评估，请先在成员管理里给自己选对应角色。',
      'You are the task owner: you can view all progress, chart, run sensitivity analyses and export. To record a consensus or write an assessment, give yourself the matching role in member management first.'],
    'robTeam.no_role': ['你在这个团队里还没有角色。请找负责人在成员管理里给你选「编码者」或「核对员」。',
      'You have no role in this team yet. Ask the task owner to choose Coder or Adjudicator for you in member management.'],
    'robTeam.personal_notice': ['个人记录：只保存在你自己的工作库里，团队其他人看不到，团队的分析也不用它。',
      'Personal records: they live only in your own workspace, other members cannot see them, and team analyses do not use them.'],
    'robTeam.go_team': ['去团队共评', 'Open team consensus review'],
  };
  for (const [key, [zh, en]] of Object.entries(pinned)) assert.deepEqual(plain(rows.get(key).slice(0, 2)), [zh, en], key);
});

/* ---------- the analysis page: where the address of the review leads ---------- */
function navigationPage() {
  const registry = registryPage();
  const nav = read('analysis_navigation.js');
  const effects = {rendered: [], catalog: 0, listed: 0, announced: 0, replaced: []};
  const state = {tool: null};
  const context = {
    registry: registry.window.RFNavigation, state,
    history: {replaceState: (owner, title, url) => effects.replaced.push(url)},
    location: {hash: '#workspace/analysis/data/' + TOOL},
    renderTool: (tool, options) => { effects.rendered.push([tool.id, plain(options)]); state.tool = tool; },
    openCatalog: () => { effects.catalog += 1; },
    refreshNavigation: () => { effects.listed += 1; },
    announceRoute: () => { effects.announced += 1; },
    console,
  };
  vm.createContext(context);
  vm.runInContext(between('  function applyRoute(route,options={}){', '  // Compatibility for existing internal callers', nav)
    + '\n' + between('  function activate(view,restoreScroll=false){', '  function viewFor(id){', nav), context, {filename: 'navigation-routes.js'});
  return {registry: registry.window, context, effects, state};
}
const teamRoute = registry => registry.routeFor(registry.tool(TOOL));

test('the address of the review on a task that is not a team task leads to the personal tool, and the address follows', () => {
  const page = navigationPage();
  const registry = page.registry.RFNavigation;
  page.registry.AnalysisRobShared = {isOn: () => true, teamTask: () => false};
  page.context.applyRoute({...teamRoute(registry), anchor: 'anTeamRobTabs'}, {restoreScroll: true});
  assert.deepEqual(page.effects.rendered, [['risk-of-bias', {restoreScroll: true}]], 'the anchor into the review is not carried over');
  assert.deepEqual(page.effects.replaced, ['#workspace/analysis/data/risk-of-bias']);
  assert.equal(page.effects.catalog, 0);
});

test('with the switch off the address of the review leads to the personal tool as well', () => {
  const page = navigationPage();
  const registry = page.registry.RFNavigation;
  page.registry.AnalysisRobShared = {isOn: () => false, teamTask: () => true};
  page.context.applyRoute(teamRoute(registry));
  assert.deepEqual(page.effects.rendered, [['risk-of-bias', {}]]);
  assert.deepEqual(page.effects.replaced, ['#workspace/analysis/data/risk-of-bias']);
});

test('while it is not known yet whether this is a team task the review is shown as asked, and the address stays', () => {
  const page = navigationPage();
  const registry = page.registry.RFNavigation;
  page.registry.AnalysisRobShared = {isOn: () => true, teamTask: () => null};
  page.context.applyRoute(teamRoute(registry), {focus: true});
  assert.deepEqual(page.effects.rendered, [[TOOL, {focus: true}]]);
  assert.deepEqual(page.effects.replaced, []);
});

test('on a team task the review is shown, and the other tools are gone to as before', () => {
  const page = navigationPage();
  const registry = page.registry.RFNavigation;
  page.registry.AnalysisRobShared = {isOn: () => true, teamTask: () => true};
  page.context.applyRoute(teamRoute(registry));
  assert.deepEqual(page.effects.rendered.map(([id]) => id), [TOOL]);
  page.context.applyRoute(registry.routeFor(registry.tool('studies')), {restoreScroll: true});
  assert.deepEqual(page.effects.rendered[1], ['studies', {restoreScroll: true}]);
  page.context.applyRoute({page: 'analysis', group: 'data'});
  assert.equal(page.effects.catalog, 1);
  page.context.activate('anJumpTeamRob', true);
  assert.deepEqual(page.effects.rendered[2], [TOOL, {restoreScroll: true}], 'the old way of opening a view goes the same way');
  assert.deepEqual(page.effects.replaced, []);
});

test('when the answer comes that this is not a team task while the review is on screen, the visit is turned away', () => {
  const page = navigationPage();
  const registry = page.registry.RFNavigation;
  page.registry.AnalysisRobShared = {isOn: () => true, teamTask: () => null};
  page.context.applyRoute(teamRoute(registry));
  assert.deepEqual(page.effects.rendered.map(([id]) => id), [TOOL]);
  page.registry.AnalysisRobShared = {isOn: () => true, teamTask: () => false};
  page.context.refreshOffer();
  assert.equal(page.effects.listed, 1, 'the tools are listed again');
  assert.equal(page.effects.announced, 1);
  assert.deepEqual(page.effects.rendered.map(([id]) => id), [TOOL, 'risk-of-bias'], 'and the review gives way');
  assert.deepEqual(page.effects.replaced, ['#workspace/analysis/data/risk-of-bias']);
  page.context.refreshOffer();
  assert.equal(page.effects.rendered.length, 2, 'a tool that may stay is not drawn again');
});

/* ---------- the analysis page: the lists of tools ---------- */
function listsPage() {
  const registry = registryPage();
  const nav = read('analysis_navigation.js');
  const make = tag => node('tag', tag);
  const fake = (extra = {}) => Object.assign(make('div'), extra);
  const T = (text, ...args) => args.length ? text.replace(/\{(\d+)\}/g, (_, index) => args[index]) : text;
  const links = registry.window.RFNavigation.tools.map(tool => fake({dataset: {anTool: tool.id}, setAttribute() {}, removeAttribute() {}}));
  const panels = registry.window.RFNavigation.groups.map(group => {
    const holder = fake();
    return fake({dataset: {anGroupPanel: group.id}, closest: () => holder, holder});
  });
  const buttons = registry.window.RFNavigation.groups.map(group => fake({dataset: {anGroup: group.id}}));
  const sections = registry.window.RFNavigation.groups.map(group => ({
    dataset: {category: group.id}, hidden: false,
    heading: fake(), note: fake(),
    items: registry.window.RFNavigation.methods(group.id).map(tool => ({hidden: false, dataset: {catalogTool: tool.id}, span: fake(), querySelector: () => ({})})),
    querySelector: function (selector) { return selector === '[data-catalog-group]' ? this.heading : this.note; },
    querySelectorAll: function () { return this.items; },
  }));
  const context = {
    registry: registry.window.RFNavigation, T, h: makeEl(make), console,
    state: {catalog: true, catalogGroup: null, catalogReturn: null, tool: null},
    search: fake(), catalogSearch: fake(), clearSearch: fake(), noMatch: fake(), navTitle: fake(), allButton: fake(),
    catalogTitle: fake(), catalogDescription: fake(), catalogCount: fake(), catalogEmpty: fake(), beginnerPath: fake(), returnButton: fake(),
    links, groupPanels: panels, groupButtons: buttons, catalogSections: sections,
  };
  vm.createContext(context);
  vm.runInContext(between('  function matches(tool,term){', "  nav.addEventListener('click'", nav), context, {filename: 'navigation-lists.js'});
  return {registry: registry.window, context, links, panels, buttons, sections};
}

test('on a task that is not a team task the review is in no list of the analysis page and is not counted', () => {
  const page = listsPage();
  const registry = page.registry.RFNavigation;
  const index = registry.tools.findIndex(tool => tool.id === TOOL);
  const data = page.sections.findIndex(section => section.dataset.category === 'data');
  page.registry.AnalysisRobShared = {isOn: () => true, teamTask: () => false};
  page.context.refreshNavigation();
  assert.equal(page.links[index].hidden, true, 'the link of the side list');
  assert.equal(page.links.filter(link => link.hidden).length, 1, 'and no other link');
  assert.equal(page.sections[data].items.filter(item => item.hidden).length, 1, 'the entry of the catalog');
  assert.equal(page.context.catalogCount.textContent, '共 ' + (registry.tools.length - 1) + ' 个方法入口');
  assert.equal(page.context.allButton.children[1].textContent, String(registry.tools.length - 1), 'the count of every tool');
  assert.equal(page.buttons[data].children[1].textContent, String(registry.methods('data').length - 1), 'the count of the section "data"');
  page.registry.AnalysisRobShared = {isOn: () => true, teamTask: () => null};
  page.context.refreshNavigation();
  assert.equal(page.links[index].hidden, true, 'not listed while it is not known yet');
});

test('on a team task the review is in both lists and is counted', () => {
  const page = listsPage();
  const registry = page.registry.RFNavigation;
  const index = registry.tools.findIndex(tool => tool.id === TOOL);
  const data = page.sections.findIndex(section => section.dataset.category === 'data');
  page.registry.AnalysisRobShared = {isOn: () => true, teamTask: () => true};
  page.context.refreshNavigation();
  assert.equal(page.links[index].hidden, false);
  assert.equal(page.links[index].textContent, '团队共评');
  assert.equal(page.links.filter(link => link.hidden).length, 0);
  assert.equal(page.context.catalogCount.textContent, '共 ' + registry.tools.length + ' 个方法入口');
  assert.equal(page.context.allButton.children[1].textContent, String(registry.tools.length));
  assert.equal(page.buttons[data].children[1].textContent, String(registry.methods('data').length));
});

/* ---------- what is read from the files as they are ---------- */
test('the page has the card of the review after the personal tool, loads its dictionary and its script, and reads the switch once', () => {
  const html = read('index.html');
  const card = /<div class="card" id="anJumpRob">[\s\S]*?\n  <\/div>\n  <div class="card" id="anJumpTeamRob"><b>团队共评<\/b><\/div>\n/.exec(html);
  assert.ok(card, 'an empty card of the review right after the card of the personal tool');
  assert.match(html, /src="\.\/analysis_rob_editor\.js\?v=[^"]+"><\/script>\n<script type="application\/x-reviewflow-workspace" data-rf-app src="\.\/analysis_rob_shared_locale\.js\?v=([^"]+)"><\/script>\n<script type="application\/x-reviewflow-workspace" data-rf-app src="\.\/analysis_rob_shared\.js\?v=([^"]+)"><\/script>/);
  const enter = between('async function enterApp() {', "\n  $('#rf-restart-button')", html);
  assert.match(enter, /globalThis\.AnalysisRobShared\?\.setSwitch\(runtime\.team_rob_page !== false\);/,
    'the page is told the switch once it enters the app');
  const unreadable = /\} catch \(_\) \{ runtimeMode = 'desktop';[^\n]*\}\n/.exec(html);
  assert.ok(unreadable, 'the page has its way for an answer that cannot be read');
  assert.doesNotMatch(unreadable[0], /AnalysisRobShared/, 'when the answer cannot be read the page is not told: the review is shown');
  assert.match(html, /if\(index===8\)window\.RFWorkspaceShell\?\.navigate\?\.\(\{page:'analysis',group:'data',tool:window\.AnalysisRobShared\?\.teamEntry\?\.\(\)===true\?'team-rob':'risk-of-bias'\}\)/,
    'the step of the home page leads to the review in a team task');
});

test('the name of the review is translated in the ten languages of the navigation, and into Arabic', () => {
  const rows = read('navigation_locale.js').split('\n').filter(line => line.includes("'团队共评'"));
  assert.equal(rows.length, 1);
  assert.match(rows[0], /^\s*\['团队共评','Team consensus review','[^']+','[^']+','[^']+','[^']+','[^']+','[^']+','[^']+','[^']+'\],$/);
  assert.match(read('arabic_locale.js'), /'团队共评': '[^']+'/);
});

test('the menu of the breadcrumb offers the review only when it is listed, and the appraisal workspace has the button next to the way to the personal tool', () => {
  const shell = read('workspace_shell.js');
  assert.match(shell, /menuLabel:'切换分析方法',items:registry\.offered\(registry\.methods\(tool\.group\)\)\.map\(/);
  const appraisal = read('appraisal_workspace.js');
  assert.match(appraisal, /const entry = window\.AnalysisRobShared\?\.teamEntry\?\.\(\) === true\s*\n\s*\? \[button\('robTeam\.go_team', \(\) => window\.AnalysisRobShared\.open\(\)\)\] : \[\];/);
  assert.match(appraisal, /button\('polish\.open_legacy_rob',[^\n]*\n\s*\.\.\.entry,\n\s*recommendationCards\(\), linkedTools\(\)\);/,
    'the button comes right after the way to the personal tool, and nothing (not a null) when there is none');
  assert.match(appraisal, /document\.addEventListener\('reviewflow:team-rob-offer-changed', \(\) => render\(\)\);/);
});
