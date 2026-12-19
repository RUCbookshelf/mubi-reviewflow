const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');
const { runInNewContext } = require('node:vm');

const html = readFileSync(path.join(__dirname, '../../custom_frontend/index.html'), 'utf8');

test('authentication card contains the remember control and inactive reset fields', () => {
  const form = html.match(/<form id="authForm">([\s\S]*?)<\/form>/)[1];
  assert.match(form, /id="authPass"[\s\S]*id="authRemember"[\s\S]*id="authErr"/);
  assert.match(html, /<button[^>]*class="text-button"[^>]*id="authForgot"[^>]*type="button"/);
  assert.match(form, /<fieldset[^>]*id="authResetFields"[^>]*hidden[^>]*disabled/);
  for (const id of ['authResetUser', 'authResetCode', 'authResetPass']) {
    assert.match(form, new RegExp(`<label[^>]*for="${id}"`));
    assert.match(form, new RegExp(`<input[^>]*id="${id}"[^>]*required`));
  }
});

test('auth vocabulary has ten translations including the exact backend error', () => {
  const keys = [
    '记住我', '忘记密码？', '重置码', '新密码（重置用）', '重置密码',
    '密码已重置，请用新密码登录', '请联系管理员获取重置码',
    '请运行安装目录的重置工具获取重置码', '用户名或重置码无效。',
  ];
  const rows = html.slice(html.indexOf('const rows = ['));
  for (const key of keys) {
    const line = rows.split(/\r?\n/).find(line => line.trim().startsWith(`["${key}",`));
    assert.ok(line, `Missing locale row: ${key}`);
    const values = JSON.parse(line.trim().replace(/,$/, ''));
    assert.equal(values.length, 10, key);
    assert.ok(values.every(value => typeof value === 'string' && value.trim()), key);
  }
});

test('remembered tokens take precedence and switching storage clears stale tokens', () => {
  const storage = () => {
    const values = new Map();
    return {
      getItem: key => values.get(key) ?? null,
      setItem: (key, value) => values.set(key, value),
      removeItem: key => values.delete(key),
    };
  };
  const localStorage = storage();
  const sessionStorage = storage();
  let offlineClears = 0;
  const window = { RFOfflineReading: { clear: () => { offlineClears++; } } };
  const code = ['clearStoredToken', 'restoreToken', 'saveToken'].map(name => {
    const match = html.match(new RegExp(`function ${name}\\([^\\n]*?\\) \\{[\\s\\S]*?\\n\\}`));
    assert.ok(match, `Missing token storage function: ${name}`);
    return match[0];
  }).join('\n');
  const { restoreToken, saveToken, clearStoredToken } = runInNewContext(
    "const TOKEN_KEY = 'rf_token'; let AUTH_TOKEN, authExpiryNoticeToken;\n" + code +
      '\n({ restoreToken, saveToken, clearStoredToken })',
    { localStorage, sessionStorage, window },
  );

  sessionStorage.setItem('rf_token', 'old-session');
  localStorage.setItem('rf_token', 'remembered');
  assert.equal(restoreToken(), 'remembered');

  saveToken('session-only');
  assert.equal(localStorage.getItem('rf_token'), null);
  assert.equal(restoreToken(), 'session-only');
  assert.equal(offlineClears, 0);

  saveToken('persisted', true);
  assert.equal(sessionStorage.getItem('rf_token'), null);
  assert.equal(restoreToken(), 'persisted');
  assert.equal(offlineClears, 1);

  saveToken('persisted', true);
  assert.equal(offlineClears, 1);

  sessionStorage.setItem('rf_token', 'other-session');
  clearStoredToken();
  assert.equal(restoreToken(), null);
});

function logoutPage({reorder = false} = {}) {
  const drafts = [
    'rf_team_rob_draft:t1|7|actor', 'rf_mp_evidence_draft:t1|7::links',
    'rf_analysis_rob_draft:t2|7', 'rf-arbitration-kept-draft',
    'rf_grade_draft_v1:older', 'rf_appraisal_draft_v1:other',
  ];
  const keep = ['rf_lang', 'rfpb_theme', 'rf.reading-note.v1:["draft"]', 'another_app_draft'];
  const makeStore = () => {
    const items = new Map([...keep, ...drafts].map(key => [key, 'content']));
    let reversed = false;
    return {
      get length() { return items.size; },
      key: i => [...items.keys()][reversed ? items.size - 1 - i : i] ?? null,
      getItem: key => items.get(key) ?? null,
      removeItem(key) {
        if (items.delete(key) && reorder) reversed = !reversed;
      },
    };
  };
  const box = {
    sessionStorage: makeStore(), localStorage: makeStore(),
    S: {user: {user_id: 7}, taskVersion: 1}, AUTH_TOKEN: 'current', TOKEN_KEY: 'rf_token',
    authExpiryNoticeToken: null, screenRequestVersion: 0, alRankVersion: 0, progressVersion: 0,
    analysisLoadGeneration: 0, analysisLoadTimer: 0, API_BASE: '', apiPendingWrites: 0,
    Event, clearInterval, crypto: require('node:crypto').webcrypto,
    T: message => message, toast() {}, closeTeamMemberMenus() {}, closeEvents() {},
    syncScreeningNotices() {}, setMobileNav() {}, FtPdf: {close() {}}, CbPdf: {close() {}},
    $: () => ({style: {}, replaceChildren() {}}),
    document: {dispatchEvent() {}, querySelector: () => ({removeAttribute() {}})},
    RFPendingScreening: {read: async () => null, compareAndSwap: async () => true},
    WorkflowControls: {guard: async () => true}, fetch: async () => ({status: 401}),
  };
  box.window = box;
  const source = html.slice(html.indexOf('class ApiError extends Error'), html.indexOf('/* ---------- 全局状态'));
  const {api, logout} = runInNewContext(source + '\n({api, logout})', box);
  function check(cleared, stores = [box.sessionStorage, box.localStorage]) {
    for (const store of stores) {
      for (const key of drafts) assert.equal(store.getItem(key), cleared ? null : 'content', key);
      for (const key of keep) assert.equal(store.getItem(key), 'content', key);
    }
  }
  return {box, logout, api, check};
}

test('Signing out clears application drafts across both stores only after logout is accepted', {timeout: 5000}, async () => {
  const {box, logout, check} = logoutPage();
  box.WorkflowControls.guard = async () => false;
  await logout();
  check(false);
  await logout(null, {token: 'earlier', force: true});
  check(false);
  box.WorkflowControls.guard = async () => true;
  box.RFPendingScreening.read = async () => ({pending: true});
  box.confirm = () => false;
  await logout();
  check(false);
  box.confirm = () => true;
  await logout();
  assert.equal(box.AUTH_TOKEN, null);
  check(true);
});

test('An expired session removes the same drafts even on a rejected write', {timeout: 5000}, async () => {
  for (const method of ['GET', 'POST']) {
    const {box, api, check} = logoutPage();
    box.WorkflowControls.guard = async () => method !== 'POST';
    await assert.rejects(api('/api/tasks', {method}), error => error.status === 401);
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(box.AUTH_TOKEN, null);
    check(true);
  }
  const other = logoutPage();
  Object.defineProperty(other.box, 'sessionStorage', {get() { throw new Error('denied'); }});
  await other.logout(null, {force: true});
  other.check(true, [other.box.localStorage]);
});

for (const action of ['manual', 'GET', 'POST']) {
  test(`Logout clears drafts even when deleting keys reorders storage (${action})`, {timeout: 5000}, async () => {
    const {box, logout, api, check} = logoutPage({reorder: true});
    box.WorkflowControls.guard = async () => false;
    await logout();
    check(false);
    assert.equal(box.AUTH_TOKEN, 'current');
    box.WorkflowControls.guard = async () => action !== 'POST';
    if (action === 'manual') {
      await logout();
    } else {
      await assert.rejects(api('/api/tasks', {method: action}), error => error.status === 401);
      await new Promise(resolve => setImmediate(resolve));
    }
    assert.equal(box.AUTH_TOKEN, null);
    check(true);
  });
}

test('Late login navigation does not ask to leave a workspace the user has already reached',async()=>{
  const text = html;
  const start = text.indexOf('// Resolve only known local destinations');
  const end = text.indexOf('window.RFWorkspaceShell?.refresh();', start);
  assert.ok(start > 0 && end > start);
  for (const [page, current, expected] of [
    ['analysis', 'analysis', []], ['bench', 'bench', []], ['analysis', 'home', ['analysis']],
    ['home', undefined, ['home']], ['analysis', undefined, ['analysis']]
  ]) {
    const calls = [];
    const window = {RFNavigation:{parse:()=>({page})}};
    runInNewContext(text.slice(start, end), {
      window, location:{hash:'#workspace/' + page}, S:{page:current},
      document:{body:{dataset:{workspace:current}},querySelectorAll:()=>[{dataset:{p:page}}]},
      go:p=>calls.push(p),toast:()=>assert.fail('a recognized route should not warn')
    });
    assert.deepEqual(calls, expected, 'navigating from ' + current + ' to ' + page);
  }
});
