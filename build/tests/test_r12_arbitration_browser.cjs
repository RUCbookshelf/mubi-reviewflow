'use strict';
/*
 * r12 真实浏览器验收（裁决员筛选开关 + 仲裁页「从服务器加载全员决策」）。
 *
 * 真实后端 + 真实 Chromium；账号/任务/文献用 API 准备（同 r12 服务端测试的种子口径），
 * 所有**被验收的动作**都走页面点击：邀请成员、成员卡开关、初筛/复筛决策、暂停阶段、
 * 服务器加载、逐条冲突仲裁、保存、最近记录、导出、CSV 上传。
 *
 * 运行（Git Bash 内联前缀）：
 *   REVIEWFLOW_PLAYWRIGHT=E:/rf214-playwright/node_modules/playwright \
 *   PLAYWRIGHT_BROWSERS_PATH=C:/Users/example/AppData/Local/ms-playwright \
 *   REVIEWFLOW_R12_URL=http://127.0.0.1:19711 \
 *   REVIEWFLOW_R12_DESKTOP_URL=http://127.0.0.1:19712 \
 *   node build/tests/test_r12_arbitration_browser.cjs
 *
 * 门控文件 build/tests/test_r12_browser_acceptance.py 负责起停两个隔离实例（server /
 * desktop）并在未配置 Playwright 时如实 skip。
 *
 * 覆盖（与验收单 1~7 对齐）：
 *  1) 负责人邀请两名筛选员与一名裁决员；裁决员成员卡出现「允许参与筛选」开关且默认关；
 *  2) 裁决员初筛/复筛页看到引导说明（非裸 403/空白），真实写入被 403 结构化拒绝；
 *  3) 两名筛选员做出含冲突决定；独立筛选未暂停时点「从服务器加载全员决策」→ 防泄盲引导，
 *     页面与响应均不含成员决定内容；
 *  4) 暂停阶段后一键加载：κ + 逐条冲突表 → 处理冲突 → 保存 → 最近记录可取回 → 导出可用；
 *     刷新后状态正确；stage2 同路径；
 *  5) 开关打开 → 裁决员可筛选并保存；关闭 → 恢复引导且已保存决定不丢；
 *  6) server 模式 CSV 上传回退可合并并保存；desktop 模式服务器入口隐藏/禁用、CSV 不变；
 *  7) en 下新文案已翻译；390px 视口仲裁页按钮行不溢出。
 *
 * 注意：Playwright 1.64 的 page.waitForFunction 不 await 异步判定函数，本文件的
 * waitFor() 用显式轮询（page.evaluate 逐次 await），避免异步条件静默假绿。
 */
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const SERVER = (process.env.REVIEWFLOW_R12_URL || '').replace(/\/$/, '');
const DESKTOP = (process.env.REVIEWFLOW_R12_DESKTOP_URL || '').replace(/\/$/, '');
const ARTIFACTS = process.env.REVIEWFLOW_R12_ARTIFACTS || (process.env.RF_R9_TMP_ROOT||"E:/rf214tmp")+"/r14/arbit/artifacts";
const TMP = process.env.REVIEWFLOW_R12_TMP || path.join(process.env.TEMP || '.', 'rf_r12_browser');
/* 每个进程随机生成本次运行的临时账号口令；不落任何可用凭据字面量。 */
const PASSWORD = process.env.REVIEWFLOW_R12_PASSWORD || crypto.randomBytes(18).toString('base64url');

if (!SERVER) {
  console.error('缺少 REVIEWFLOW_R12_URL（server 模式隔离实例地址）');
  process.exit(2);
}
fs.mkdirSync(ARTIFACTS, { recursive: true });
fs.mkdirSync(TMP, { recursive: true });

const GUIDANCE_ZH = '你尚未获得参与本任务筛选的权限，请联系任务负责人开启「允许参与筛选」后再试。';
const TOGGLE_OFF_ZH = '允许参与筛选（已关闭）';
const TOGGLE_ON_ZH = '允许参与筛选（已开启）';

const RIS = `TY  - JOUR
TI  - Study Alpha
AU  - Ada
DO  - 10.9999/r12b.1
PY  - 2020
ER  -

TY  - JOUR
TI  - Study Beta
AU  - Bob
DO  - 10.9999/r12b.2
PY  - 2021
ER  -

TY  - JOUR
TI  - Study Gamma
AU  - Cal
DO  - 10.9999/r12b.3
PY  - 2022
ER  -

TY  - JOUR
TI  - Study Delta
AU  - Dee
DO  - 10.9999/r12b.4
PY  - 2023
ER  -
`;
const ARTICLE_COUNT = 4;

const failures = [];
let checks = 0;

async function check(name, fn) {
  try {
    await fn();
    checks += 1;
    console.log('PASS', name);
  } catch (error) {
    failures.push({ name, message: (error && error.stack) || String(error) });
    console.log('FAIL', name);
    console.log(String((error && error.stack) || error).split('\n').slice(0, 12).join('\n'));
  }
}

function cjk(text) {
  return /[\u3400-\u9fff\uf900-\ufaff]/.test(String(text || ''));
}

/* ---------- HTTP 准备（账号 / 任务 / 文献 / 导出的决策 CSV） ---------- */

async function http(base, route, { method = 'GET', token, body } = {}) {
  const headers = {};
  if (token) headers.Authorization = 'Bearer ' + token;
  let payload;
  if (body instanceof FormData) payload = body;
  else if (body !== undefined) { headers['Content-Type'] = 'application/json'; payload = JSON.stringify(body); }
  const response = await fetch(base + route, { method, headers, body: payload });
  const text = await response.text();
  let data;
  try { data = JSON.parse(text); } catch { data = text; }
  return { status: response.status, data, text };
}

async function requireOk(base, route, options) {
  const result = await http(base, route, options);
  if (result.status < 200 || result.status >= 300) {
    throw new Error(`${options?.method || 'GET'} ${route} -> ${result.status}: ${result.text.slice(0, 400)}`);
  }
  return result.data;
}

async function registerOrLogin(base, username) {
  const registered = await http(base, '/api/auth/register', {
    method: 'POST', body: { username, password: PASSWORD },
  });
  if (registered.status >= 200 && registered.status < 300) return registered.data;
  const logged = await http(base, '/api/auth/login', {
    method: 'POST', body: { username, password: PASSWORD },
  });
  if (logged.status !== 200) throw new Error(`无法注册/登录 ${username}: ${logged.status} ${logged.text.slice(0, 300)}`);
  return logged.data;
}

async function prepareInstance(base, { owner, taskName }) {
  const account = await registerOrLogin(base, owner);
  const token = account.token;
  const tasks = await requireOk(base, '/api/tasks?include_archived=true', { token });
  let task = (tasks.tasks || []).find(item => item.name === taskName);
  if (!task) task = await requireOk(base, '/api/tasks', { method: 'POST', token, body: { name: taskName } });
  const taskId = task.task_id;
  if ((await requireOk(base, '/api/runtime')).mode === 'server') {
    await requireOk(base, `/api/tasks/${taskId}/collaboration/business-role/${account.user.id}`, {
      method: 'PUT', token, body: { business_role: 'reconciler' },
    });
  }
  let articles = await requireOk(base, `/api/tasks/${taskId}/articles`, { token });
  if (!articles.articles || !articles.articles.length) {
    const form = new FormData();
    form.append('file', new Blob([RIS], { type: 'text/plain' }), 'r12b.ris');
    await requireOk(base, `/api/tasks/${taskId}/import`, { method: 'POST', token, body: form });
    const deadline = Date.now() + 20000;
    while (Date.now() < deadline) {
      articles = await requireOk(base, `/api/tasks/${taskId}/articles`, { token });
      if ((articles.articles || []).length >= ARTICLE_COUNT) break;
      await new Promise(resolve => setTimeout(resolve, 200));
    }
  }
  const keys = (articles.articles || []).map(item => item.zotero_key).sort();
  assert.equal(keys.length, ARTICLE_COUNT, '隔离任务必须恰有四篇合成文献');
  return { token, taskId, keys, userId: account.user && account.user.id };
}

/* ---------- 浏览器辅助 ---------- */

async function waitFor(page, predicate, label, { timeout = 20000, interval = 150, arg } = {}) {
  const deadline = Date.now() + timeout;
  let last;
  while (Date.now() < deadline) {
    try {
      last = await page.evaluate(predicate, arg);
      if (last) return last;
    } catch (error) { last = 'evaluate: ' + error.message; }
    await page.waitForTimeout(interval);
  }
  throw new Error(`等待超时（${label}）：${JSON.stringify(last)}`);
}

async function openAs(browser, base, token, hash, { viewport = { width: 1440, height: 1000 }, language = null, taskId = null } = {}) {
  const expectedTask = taskId || TASK_ID;
  const context = await browser.newContext({ viewport, acceptDownloads: true });
  const page = await context.newPage();
  const pageErrors = [];
  const net = [];
  page.r12Net = net;
  page.on('pageerror', error => pageErrors.push(error.message));
  page.on('response', async response => {
    const pathname = new URL(response.url()).pathname;
    if (!/(workflow-settings|work-queue|progress)$/.test(pathname)) return;
    let version = null;
    try { version = (JSON.parse(await response.text()) || {}).version ?? null; } catch (_) { /* binary/HTML */ }
    net.push({ pathname, status: response.status(), version });
  });
  if (language) await page.addInitScript(code => localStorage.setItem('rf_lang', code), language);
  await page.addInitScript(value => sessionStorage.setItem('rf_token', value), token);
  await page.goto(base + '/#' + hash);
  try {
    await page.waitForFunction(id => typeof S !== 'undefined' && S.task && S.task.task_id === id, expectedTask, { timeout: 25000 });
  } catch (error) {
    const diagnostic = await page.evaluate(() => ({
      screener: typeof S !== 'undefined' ? S.screener : null,
      page: typeof S !== 'undefined' ? S.page : null,
      settingsVersion: window.WorkflowControls?.settings()?.version ?? null,
      body: (document.querySelector('#scrBody') || {}).innerText?.slice(0, 200) || '',
    })).catch(() => null);
    throw new Error(`页面未就绪（${hash}）：${error.message}\n诊断：${JSON.stringify(diagnostic)}\n网络：${JSON.stringify(net.slice(-8))}`);
  }
  await page.waitForTimeout(1200);
  page.r12Errors = pageErrors;
  return page;
}

async function nav(page, destination, { timeout = 20000 } = {}) {
  /* go() 在工作流刷新守卫拒绝时返回 false 且完全不导航（index.html go() 首行）。
     旧钉忽略返回值 + 固定 500ms：英文分支首次导航被守卫暂缓后，后续交互落在
     未显示的页面上超时（交付报告 19/20 病灶）。现取 go() 返回值，按界面状态
     等待目标页 section.page[data-p] 挂 .on（导航成功的可见标志），被暂缓
     （false）时自动重试直到超时。 */
  const deadline = Date.now() + timeout;
  let last = null;
  while (Date.now() < deadline) {
    last = await page.evaluate(target => go(target), destination);
    if (last === true) {
      const visible = await waitFor(page, section => {
        const node = document.querySelector(`section.page[data-p="${section}"]`);
        return !!(node && node.classList.contains('on'));
      }, `目标页可见（${destination}）`, { timeout: 5000, arg: destination });
      if (visible) return true;
    }
    await page.waitForTimeout(200);
  }
  throw new Error(`导航失败（go()=${JSON.stringify(last)}：false=被刷新守卫暂缓、undefined=目标页不存在；${destination}）`);
}

async function goHomeTab(page, tab) {
  await page.locator(`#wf-tab-${tab}`).click();
  await page.waitForTimeout(400);
}

async function inviteMember(page, username, role) {
  await page.locator('#teamInviteName').fill(username);
  await page.locator('#teamInviteRole').selectOption(role);
  const [response] = await Promise.all([
    page.waitForResponse(item => item.url().includes('/collaboration/invite')
      && item.request().method() === 'POST', { timeout: 15000 }),
    page.locator('#teamInviteBtn').click(),
  ]);
  assert.ok([200, 201].includes(response.status()),
    `邀请 ${username} 失败：${response.status()} ${(await response.text()).slice(0, 200)}`);
  await waitFor(page, name => Array.from(document.querySelectorAll('#teamList .team-member'))
    .some(row => row.textContent.includes(name)), `成员 ${username} 出现在团队面板`, { timeout: 15000, arg: username });
}

async function screeningToggleState(page, username) {
  const row = page.locator('#teamList .team-member', { hasText: username });
  const trigger = row.locator('.team-more');
  if (!(await row.locator('.team-member-menu').isVisible())) {
    await trigger.click();
    await page.waitForTimeout(250);
  }
  const toggle = row.locator('.team-screening-toggle');
  const count = await toggle.count();
  if (!count) return { present: false };
  return {
    present: true,
    checked: await toggle.getAttribute('aria-checked'),
    label: (await toggle.innerText()).trim(),
    disabled: await toggle.isDisabled(),
  };
}

async function clickToggle(page, username) {
  const row = page.locator('#teamList .team-member', { hasText: username });
  await row.locator('.team-more').click();
  await waitFor(page, name => {
    const hit = Array.from(document.querySelectorAll('#teamList .team-member'))
      .find(node => node.textContent.includes(name));
    return !!(hit && hit.querySelector('.team-screening-toggle'));
  }, `成员菜单展开（${username}）`, { timeout: 10000, arg: username });
  const before = await row.locator('.team-screening-toggle').getAttribute('aria-checked').catch(() => null);
  await row.locator('.team-screening-toggle').click();
  /* 状态等待（原固定 1800ms）：保存落库后开关状态翻转，翻转完成才返回。 */
  await waitFor(page, arg => {
    const hit = Array.from(document.querySelectorAll('#teamList .team-member'))
      .find(node => node.textContent.includes(arg[0]));
    const node = hit && hit.querySelector('.team-screening-toggle');
    const state = node && node.getAttribute('aria-checked');
    return !!(state && state !== arg[1]);
  }, `筛选开关状态翻转（${username}）`, { timeout: 15000, arg: [username, before] });
}

async function setStageModes(page, modes) {
  await nav(page, 'home');
  await goHomeTab(page, 'tasks');
  await waitFor(page, () => document.querySelectorAll('#wf-policy select[aria-label]').length >= 3,
    '工作流阶段下拉出现', { timeout: 20000 });
  const selects = page.locator('#wf-policy select[aria-label]');
  for (let index = 0; index < modes.length; index += 1) {
    await selects.nth(index).selectOption(modes[index]);
  }
  const [response] = await Promise.all([
    page.waitForResponse(item => new URL(item.url()).pathname.endsWith('/workflow-settings')
      && item.request().method() === 'PUT', { timeout: 15000 }),
    page.getByRole('button', { name: '保存当前任务的流程设置' }).click(),
  ]);
  assert.equal(response.status(), 200,
    `阶段模式保存失败：${response.status()} ${(await response.text()).slice(0, 200)}`);
}

async function stageModesFromApi(base, token, taskId) {
  const settings = await requireOk(base, `/api/tasks/${taskId}/workflow-settings`, { token });
  return ['screen', 'fulltext', 'coding'].map(stage => settings.stages[stage].mode);
}

async function screenDecide(page, kind, reason) {
  if (kind === 'exclude') {
    await page.locator('#excReason').selectOption(reason || '人群不符');
  }
  /* 状态等待（原固定 650ms）：先等筛选保存响应（POST /decisions）成功落库，
     再等换卡状态（S.scrIdx 前进或当前条目键变化；原本就是末篇时直接满足）。
     保存未完成不进行下一步交互。 */
  const before = await page.evaluate(() => ({
    idx: typeof S !== 'undefined' && Number.isInteger(S.scrIdx) ? S.scrIdx : -1,
    key: ((typeof S !== 'undefined' && Array.isArray(S.articles) && S.articles[S.scrIdx]) || {}).zotero_key || '',
  }));
  const [response] = await Promise.all([
    page.waitForResponse(item => new URL(item.url()).pathname.endsWith('/decisions')
      && item.request().method() === 'POST', { timeout: 15000 }),
    page.locator(kind === 'include' ? '#btnInc' : '#btnExc').click(),
  ]);
  assert.equal(response.status(), 200,
    `筛选保存响应失败（${kind}）：${response.status()} ${(await response.text()).slice(0, 200)}`);
  await waitFor(page, state => {
    if (typeof S === 'undefined' || !Array.isArray(S.articles)) return false;
    const article = S.articles[S.scrIdx] || {};
    const advanced = S.scrIdx !== state.idx || (article.zotero_key || '') !== state.key;
    const wasLast = state.idx >= S.articles.length - 1;
    return advanced || wasLast;
  }, `筛选保存后换卡（${kind}）`, { timeout: 15000, arg: before });
  return response;
}

async function fulltextDecide(page, kind, reason) {
  if (kind === 'exclude') {
    await page.locator('#ftReason').selectOption(reason || '人群不符');
  }
  /* 状态等待（原固定 650ms，同 screenDecide）：团队任务的保存常要半秒以上，
     保存未完成时页面会忽略下一次判定点击。先等保存响应（POST /stage2/decisions）
     成功，再等页面把这条决定写进 S.ftDec；保存未完成不进行下一步交互。 */
  const key = await page.evaluate(() => (S.ftQueue || [])[S.ftIdx]?.zotero_key || '');
  const [response] = await Promise.all([
    page.waitForResponse(item => new URL(item.url()).pathname.endsWith('/stage2/decisions')
      && item.request().method() === 'POST', { timeout: 15000 }),
    page.locator(kind === 'include' ? '#ftInc' : '#ftExc').click(),
  ]);
  assert.equal(response.status(), 200,
    `复筛保存响应失败（${kind}）：${response.status()} ${(await response.text()).slice(0, 200)}`);
  await waitFor(page, target => !!(S.ftDec || {})[target], `复筛保存写入页面（${key}）`,
    { timeout: 15000, arg: key });
}

/* 按「与筛选计划一致的当前文献」做决定，避免依赖队列顺序。 */
async function decideScreenPlan(page, plan) {
  const expected = Object.keys(plan).length;
  await waitFor(page, count => typeof S !== 'undefined' && Array.isArray(S.articles)
    && S.articles.length >= count && document.querySelector('#btnInc'), '初筛队列就绪',
    { timeout: 25000, arg: expected });
  const seen = new Set();
  for (let guard = 0; guard < 12; guard += 1) {
    const current = await page.evaluate(() => {
      const article = S.articles && S.articles[S.scrIdx];
      return article ? article.zotero_key : null;
    });
    if (!current) break;
    if (!(current in plan)) break;
    if (seen.has(current)) break;
    seen.add(current);
    await screenDecide(page, plan[current]);
  }
  assert.deepEqual([...seen].sort(), Object.keys(plan).sort(), '初筛计划中的每篇都必须经页面点击完成');
}

async function decideFulltextPlan(page, plan) {
  await waitFor(page, () => typeof S !== 'undefined' && Array.isArray(S.ftQueue) && S.ftQueue.length
    && document.querySelector('#ftInc'), '复筛队列就绪', { timeout: 25000 });
  const queue = await page.evaluate(() => (S.ftQueue || []).map(item => item.zotero_key));
  for (const key of queue) {
    if (!(key in plan)) continue;
    await page.evaluate(target => {
      const index = (S.ftQueue || []).findIndex(item => item.zotero_key === target);
      if (index >= 0) S.ftIdx = index;
      renderFtDoc();
    }, key);
    await page.waitForTimeout(300);
    await fulltextDecide(page, plan[key]);
  }
}

async function resolveAllConflicts(page) {
  const selects = page.locator('#confBody select');
  const count = await selects.count();
  for (let index = 0; index < count; index += 1) {
    await selects.nth(index).selectOption('include');
  }
  return count;
}

async function serverLoad(page) {
  const responses = [];
  const listener = async response => {
    if (response.url().includes('/screening-arbitrations/server-merge')) {
      responses.push({ status: response.status(), body: await response.text().catch(() => '') });
    }
  };
  page.on('response', listener);
  await page.locator('#mergeServerLoad').click();
  /* 等待按钮自己结束忙碌态并把结果写进状态行（比固定 sleep 稳）。 */
  await page.waitForTimeout(150);
  await waitFor(page, () => typeof mergeBusy !== 'undefined' && mergeBusy === false
    && (document.querySelector('#mergeSaveStatus') || {}).textContent.trim().length > 0,
    '服务器加载结束', { timeout: 20000 });
  page.off('response', listener);
  return { status: await page.locator('#mergeSaveStatus').innerText(), responses };
}

/* ---------- 主流程 ---------- */

let TASK_ID = '';

(async () => {
  const server = await prepareInstance(SERVER, { owner: 'r12bowner', taskName: 'r12-browser-acceptance' });
  TASK_ID = server.taskId;
  const s1 = await registerOrLogin(SERVER, 'r12bs1');
  const s2 = await registerOrLogin(SERVER, 'r12bs2');
  const adj = await registerOrLogin(SERVER, 'r12badj');
  const keys = server.keys;
  const [K0, K1, K2, K3] = keys;

  const browser = await chromium.launch({ headless: true });
  let adjPage = null;
  try {
    const ownerPage = await openAs(browser, SERVER, server.token, 'workspace/home');

    /* ===== 1. 负责人邀请 + 成员卡开关默认关 ===== */
    await check('1 负责人经页面邀请两名筛选员与一名裁决员', async () => {
      await goHomeTab(ownerPage, 'tasks');
      await waitFor(ownerPage, () => {
        const panel = document.getElementById('teamPanel');
        return panel && !panel.hidden;
      }, '团队面板可见');
      await inviteMember(ownerPage, 'r12bs1', 'coder');
      await inviteMember(ownerPage, 'r12bs2', 'coder');
      await inviteMember(ownerPage, 'r12badj', 'reconciler');
      const rows = await ownerPage.locator('#teamList .team-member').count();
      assert.equal(rows, 4, '负责人 + 两名筛选员 + 一名裁决员');
    });

    await check('1 裁决员成员卡显示「允许参与筛选」开关且默认关', async () => {
      await goHomeTab(ownerPage, 'tasks');
      const state = await screeningToggleState(ownerPage, 'r12badj');
      assert.equal(state.present, true, '裁决员成员卡必须出现筛选参与开关');
      assert.equal(state.checked, 'false', '新授权的裁决员默认关');
      assert.equal(state.disabled, false, '负责人可操作开关');
      assert.equal(state.label, TOGGLE_OFF_ZH);
    });

    /* ===== 2. 裁决员初筛/复筛页引导 + 结构化 403 ===== */
    await check('2 裁决员初筛页显示引导说明（非裸 403/空白）', async () => {
      adjPage = await openAs(browser, SERVER, adj.token, 'workspace/screen');
      await waitFor(adjPage, expected => document.querySelector('#scrScreeningNotice:not([hidden])')?.textContent.includes(expected.guidance)
        && S.articles?.length >= expected.count, '裁决员初筛队列与权限引导就绪',
        { timeout: 25000, arg: { count: ARTICLE_COUNT, guidance: GUIDANCE_ZH } });
      const body = (await adjPage.locator('#scrScreeningNotice:visible').innerText()).trim();
      assert.ok(body.length > 20, '初筛页不能是空白：' + JSON.stringify(body));
      assert.equal(await adjPage.evaluate(() => S.screeningEnabled), false);
      assert.ok(body.includes(GUIDANCE_ZH), '初筛页必须显示「允许参与筛选」引导说明：' + body.slice(0, 200));
      assert.ok(!/^\s*403\s*$/.test(body) && !/Forbidden/i.test(body), '不得是裸 403');
      await adjPage.screenshot({ path: path.join(ARTIFACTS, 'r12-screen-guidance.png'), fullPage: false });
    });

    await check('2 裁决员初筛页真实写入被 403 结构化拒绝', async () => {
      const posts = [];
      const listener = async response => {
        const request = response.request();
        if (request.method() === 'POST' && /\/api\/tasks\/[^/]+\/decisions$/.test(new URL(response.url()).pathname)) {
          posts.push({ status: response.status(), body: await response.text().catch(() => '') });
        }
      };
      adjPage.on('response', listener);
      await adjPage.locator('#btnInc').click();
      await adjPage.waitForTimeout(1200);
      adjPage.off('response', listener);
      assert.equal(posts.length, 1, '点击纳入必须触发一次真实写入');
      assert.equal(posts[0].status, 403, '被关闭的裁决员写入必须是 403：' + posts[0].body.slice(0, 300));
      const detail = JSON.parse(posts[0].body).detail;
      assert.equal(detail.error_code, 'screening_not_enabled');
      assert.equal(detail.message_key, 'team.screening_not_enabled');
      assert.equal(detail.message, GUIDANCE_ZH);
      assert.ok(!posts[0].body.includes(K0), '拒绝响应不得泄露文献键');
      const toastText = (await adjPage.locator('.toast').allInnerTexts()).join(' | ');
      assert.ok(toastText.includes(GUIDANCE_ZH), '页面须以引导文案提示，而不是裸露 403：' + toastText);
    });

    await check('2 裁决员复筛页显示引导说明（非裸 403/空白）', async () => {
      await nav(adjPage, 'fulltext');
      await waitFor(adjPage, () => {
        const node = document.querySelector('#ftScreeningNotice');
        return node && !node.hidden && node.textContent.trim().length > 10;
      }, '复筛页引导说明可见', { timeout: 20000 });
      const notice = (await adjPage.locator('#ftScreeningNotice').innerText()).trim();
      assert.equal(notice, GUIDANCE_ZH);
      const pageText = await adjPage.locator('section.page[data-p="fulltext"]').innerText();
      assert.ok(!/^\s*403\s*$/.test(pageText) && !/Forbidden/i.test(pageText), '复筛页不得是裸 403');
      await adjPage.screenshot({ path: path.join(ARTIFACTS, 'r12-fulltext-guidance.png'), fullPage: false });
    });

    /* ===== 3. 两名筛选员做出含冲突的决定；未暂停时防泄盲 ===== */
    await check('3 两名筛选员经页面点击做出含冲突的初筛与复筛决定', async () => {
      const s1Page = await openAs(browser, SERVER, s1.token, 'workspace/screen');
      const s2Page = await openAs(browser, SERVER, s2.token, 'workspace/screen');
      await decideScreenPlan(s1Page, { [K0]: 'include', [K1]: 'include', [K2]: 'include', [K3]: 'include' });
      await decideScreenPlan(s2Page, { [K0]: 'exclude', [K1]: 'include', [K2]: 'include', [K3]: 'include' });
      const counts = {
        s1: await s1Page.evaluate(() => Object.keys(S.decisions).sort()),
        s2: await s2Page.evaluate(() => Object.keys(S.decisions).sort()),
      };
      assert.deepEqual(counts.s1, keys);
      assert.deepEqual(counts.s2, keys);
      /* K0 初筛有冲突，不能进入复筛。K3 双方初筛纳入，留作单人复筛项。
         复筛也必须在暂停之前完成。 */
      await nav(s1Page, 'fulltext');
      await decideFulltextPlan(s1Page, { [K1]: 'exclude', [K2]: 'include', [K3]: 'include' });
      await nav(s2Page, 'fulltext');
      await decideFulltextPlan(s2Page, { [K1]: 'include', [K2]: 'exclude' });
      for (const [page, account, expected] of [[s1Page, s1, [K1, K2, K3]], [s2Page, s2, [K1, K2]]]) {
        const queue = await page.evaluate(() => S.ftQueue.map(item => item.zotero_key).sort());
        assert.deepEqual(queue, [K1, K2, K3], '复筛队列只应包含初筛终局纳入的文献');
        assert.deepEqual(await page.evaluate(() => Object.keys(S.ftDec).sort()), expected);
        const persisted = await requireOk(SERVER, `/api/tasks/${TASK_ID}/stage2/decisions`, { token: account.token });
        assert.deepEqual(persisted.decisions.map(row => row.zotero_key).sort(), expected);
      }
      await s1Page.context().close();
      await s2Page.context().close();
    });

    await check('3 独立筛选未暂停：服务器加载显示防泄盲引导且不含成员决定', async () => {
      await nav(adjPage, 'merge');
      await adjPage.locator('#mergeStage').selectOption('stage1');
      await adjPage.waitForTimeout(300);
      const { status, responses } = await serverLoad(adjPage);
      assert.ok(status.includes('双盲保护'), '必须显示防泄盲引导：' + status);
      assert.equal(responses.length, 1);
      assert.equal(responses[0].status, 409);
      for (const key of keys) {
        assert.ok(!responses[0].body.includes(key), '409 响应不得携带成员判定（文献键）');
        assert.ok(!(await adjPage.locator('body').innerText()).includes(key), '页面不得出现未解锁的文献键');
      }
      assert.ok(!/"decision_/.test(responses[0].body));
      assert.ok(!/"include"|"exclude"/.test(responses[0].body), '409 响应不得含判定值');
      const table = await adjPage.locator('#mergeCard').evaluate(node => node.style.display);
      assert.equal(table, 'none', '防泄盲时不得显示冲突表');
      await adjPage.screenshot({ path: path.join(ARTIFACTS, 'r12-double-blind.png'), fullPage: false });
    });

    /* ===== 4. 暂停后一键加载 / 仲裁 / 保存 / 最近 / 导出 / 刷新 / stage2 ===== */
    await check('4 负责人经页面暂停全部筛选阶段', async () => {
      await setStageModes(ownerPage, ['paused', 'paused', 'paused']);
      const modes = await stageModesFromApi(SERVER, server.token, TASK_ID);
      assert.deepEqual(modes, ['paused', 'paused', 'paused']);
    });

    let stage1RecordId = null;
    await check('4 暂停后一键加载显示 κ 与逐条冲突表', async () => {
      await nav(adjPage, 'merge');
      await adjPage.locator('#mergeStage').selectOption('stage1');
      await adjPage.waitForTimeout(300);
      const { status, responses } = await serverLoad(adjPage);
      assert.equal(responses.length, 1);
      assert.equal(responses[0].status, 200, '暂停后应可加载：' + responses[0].body.slice(0, 200));
      assert.ok(status.includes('已从服务器加载 2 位筛选员的决策'), status);
      const metrics = await adjPage.locator('#mergeMetrics').innerText();
      assert.ok(/κ/.test(metrics), '必须显示 κ：' + metrics);
      const body = await adjPage.locator('#confBody').innerText();
      assert.ok(body.includes(K0), '冲突表必须逐条列出文献键');
      assert.equal(await adjPage.locator('#confBody select').count(), 1, '两名筛选员在初筛应恰有一条冲突');
      await adjPage.screenshot({ path: path.join(ARTIFACTS, 'r12-merge-loaded.png'), fullPage: true });
    });

    await check('4 处理冲突并保存仲裁记录', async () => {
      await adjPage.locator('#confBody select').first().selectOption('exclude');
      await adjPage.locator('#confBody input').first().fill('证据不足，按排除处理');
      await adjPage.locator('#mergeSave').click();
      await waitFor(adjPage, () => document.querySelector('#mergeSaveStatus').textContent.includes('已保存'),
        '保存成功提示', { timeout: 15000 });
      const status = await adjPage.locator('#mergeSaveStatus').innerText();
      assert.match(status, /仲裁记录 #\d+ 已保存；0 条仍待仲裁/);
      stage1RecordId = Number((status.match(/#(\d+)/) || [])[1]);
      assert.ok(stage1RecordId > 0);
    });

    await check('4 「最近的仲裁记录」能取回且导出可用', async () => {
      await adjPage.locator('#mergeLatest').click();
      await waitFor(adjPage, () => document.querySelector('#mergeSaveStatus').textContent.includes('最近记录'),
        '最近记录提示', { timeout: 15000 });
      const status = await adjPage.locator('#mergeSaveStatus').innerText();
      assert.match(status, new RegExp(`最近记录 #${stage1RecordId}：`));
      assert.equal(await adjPage.locator('#mergeDownload').evaluate(node => node.hidden), false);
      const [download] = await Promise.all([
        adjPage.waitForEvent('download', { timeout: 10000 }),
        adjPage.locator('#mergeDownload').click(),
      ]);
      const file = await download.path();
      const payload = JSON.parse(fs.readFileSync(file, 'utf8'));
      assert.equal(payload.id, stage1RecordId);
      assert.equal(payload.stage, 'stage1');
      assert.deepEqual(payload.records.map(row => row.zotero_key).sort(), keys);
    });

    await check('4 刷新后仲裁页状态正确（加载/最近记录仍可用）', async () => {
      await adjPage.reload();
      await adjPage.waitForFunction(id => typeof S !== 'undefined' && S.task && S.task.task_id === id, TASK_ID, { timeout: 20000 });
      await adjPage.waitForTimeout(1200);
      await nav(adjPage, 'merge');
      const { status } = await serverLoad(adjPage);
      assert.ok(status.includes('已从服务器加载 2 位筛选员的决策'), status);
      assert.ok(/κ/.test(await adjPage.locator('#mergeMetrics').innerText()));
      await adjPage.locator('#mergeLatest').click();
      await waitFor(adjPage, () => document.querySelector('#mergeSaveStatus').textContent.includes('最近记录'),
        '刷新后最近记录提示');
      assert.match(await adjPage.locator('#mergeSaveStatus').innerText(), new RegExp(`最近记录 #${stage1RecordId}：`));
    });

    await check('4 复筛（stage2）走同一路径：加载/冲突/保存/最近记录', async () => {
      await nav(adjPage, 'merge');
      await adjPage.locator('#mergeStage').selectOption('stage2');
      await adjPage.waitForTimeout(400);
      const { status } = await serverLoad(adjPage);
      assert.ok(/已从服务器加载/.test(status), status);
      assert.ok(/κ/.test(await adjPage.locator('#mergeMetrics').innerText()), 'stage2 必须显示 κ');
      const conflicts = await adjPage.locator('#confBody select').count();
      assert.equal(conflicts, 2, 'stage2 应有两处冲突');
      await resolveAllConflicts(adjPage);
      await adjPage.locator('#mergeSave').click();
      await waitFor(adjPage, () => document.querySelector('#mergeSaveStatus').textContent.includes('已保存'), 'stage2 保存提示');
      const saved = await adjPage.locator('#mergeSaveStatus').innerText();
      /* 两个冲突都已裁决，单人复筛的 K3 仍未决。 */
      assert.match(saved, /仲裁记录 #\d+ 已保存；1 条仍待仲裁/);
      await adjPage.locator('#mergeLatest').click();
      await waitFor(adjPage, () => document.querySelector('#mergeSaveStatus').textContent.includes('最近记录'), 'stage2 最近记录');
      const latest = await requireOk(SERVER, `/api/tasks/${TASK_ID}/screening-arbitrations/latest?stage=stage2`,
        { token: adj.token });
      assert.match(await adjPage.locator('#mergeSaveStatus').innerText(), new RegExp(`最近记录 #${latest.id}：3 条，1 条待仲裁`));
      assert.deepEqual(Object.fromEntries(latest.records.map(row => [row.zotero_key, row.arbitration_status])),
        { [K1]: 'adjudicated', [K2]: 'adjudicated', [K3]: 'unresolved' });
      assert.equal(await adjPage.locator('#mergeDownload').evaluate(node => node.hidden), false);
    });

    /* ===== 5. 开关打开 → 可筛选；关闭 → 引导恢复且决定不丢 ===== */
    /* 团队规矩默认那一档：两个人意见一致的文献就算定下来了，裁决过的也算。到这一步，这个任务
       初筛的四篇都已经定下来（三篇两人一致、一篇裁决生效），所以后来才获准参与筛选的裁决员
       在初筛没有可筛的：服务器拒绝对已定下来的文献写入，新打开的页面显示初筛已完成。复筛还有
       一篇只有一个人投过（K3），裁决员在那里能保存。 */
    await check('5 负责人打开开关后裁决员获得筛选权；初筛已定下来的文献只读', async () => {
      await setStageModes(ownerPage, ['all', 'all', 'all']);
      await goHomeTab(ownerPage, 'tasks');
      await clickToggle(ownerPage, 'r12badj');
      const state = await screeningToggleState(ownerPage, 'r12badj');
      assert.equal(state.checked, 'true');
      assert.equal(state.label, TOGGLE_ON_ZH);

      await nav(adjPage, 'screen');
      await waitFor(adjPage, () => S.screeningEnabled === true, '裁决员筛选权恢复', { timeout: 20000 });
      const noticeGone = await waitFor(adjPage, () => {
        const text = (document.querySelector('#scrScreeningNotice:not([hidden])') || {}).textContent || '';
        return !text.includes('允许参与筛选');
      }, '初筛引导消失');
      assert.equal(noticeGone, true);
      /* 初筛四篇都已经定下来：列表里每一篇都是「已完成、不可写」。 */
      await waitFor(adjPage, count => Array.isArray(S.articles) && S.articles.length === count
        && S.articles.every(article => article.completed === true && article.writable === false
          && article.reason === 'stage_completed_read_only'),
      '初筛每一篇都已定下来', { timeout: 20000, arg: ARTICLE_COUNT });
      /* 直接向服务器写也被拒：结构化的 409，带翻译键，只点名被拒的那一篇。 */
      const refused = await fetch(SERVER + `/api/tasks/${TASK_ID}/decisions`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + adj.token },
        body: JSON.stringify({ zotero_key: K1, decision: 'include' }),
      });
      assert.equal(refused.status, 409, '已定下来的文献必须拒绝新的筛选决定');
      const refusal = (await refused.json()).detail;
      assert.equal(refusal.code, 'stage_completed_read_only');
      assert.equal(refusal.message_key, 'team.stage_completed_read_only');
      assert.deepEqual(refusal.item_keys, [K1]);
      const after = await requireOk(SERVER, `/api/tasks/${TASK_ID}/decisions`, { token: adj.token });
      assert.equal(after.total, 0, '被拒的决定不能留下来');
    });

    await check('5 新打开的页面：初筛显示已完成；复筛里还没定下来的那一篇能保存', async () => {
      const fresh = await openAs(browser, SERVER, adj.token, 'workspace/screen');
      try {
        await waitFor(fresh, count => typeof S !== 'undefined' && S.screeningEnabled === true
          && Array.isArray(S.articles) && S.articles.length === count, '新页面的初筛队列就绪',
        { timeout: 25000, arg: ARTICLE_COUNT });
        /* 没有留给这位裁决员的初筛文献：不显示可判的卡片，显示已完成。 */
        await waitFor(fresh, () => S.scrIdx === -1, '初筛没有留给这位裁决员的文献', { timeout: 15000 });
        assert.equal(await fresh.locator('#btnInc').count(), 0, '初筛页不应再有可判的卡片');
        assert.ok((await fresh.locator('#scrBody').innerText()).includes('初筛已完成'),
          '初筛页应显示已完成');

        await nav(fresh, 'fulltext');
        await waitFor(fresh, key => Array.isArray(S.ftQueue)
          && S.ftQueue.some(item => item.zotero_key === key && item.completed === false && item.writable === true),
        '复筛里还没定下来的那一篇在队列里', { timeout: 25000, arg: K3 });
        const others = await fresh.evaluate(key => (S.ftQueue || []).filter(item => item.zotero_key !== key)
          .every(item => item.completed === true && item.writable === false), K3);
        assert.equal(others, true, '复筛里其余的文献都已定下来、只读');
        await decideFulltextPlan(fresh, { [K3]: 'include' });
        assert.deepEqual(await fresh.evaluate(() => Object.keys(S.ftDec || {})), [K3]);
        const saved = await requireOk(SERVER, `/api/tasks/${TASK_ID}/stage2/decisions`, { token: adj.token });
        assert.deepEqual(saved.decisions.map(row => [row.zotero_key, row.decision]), [[K3, 'include']],
          '裁决员在复筛保存的决定在服务器上');
      } finally {
        await fresh.context().close();
      }
    });

    await check('5 关闭开关后引导恢复且已保存决定不丢', async () => {
      await setStageModes(ownerPage, ['all', 'all', 'all']).catch(() => {});
      await goHomeTab(ownerPage, 'tasks');
      await clickToggle(ownerPage, 'r12badj');
      const state = await screeningToggleState(ownerPage, 'r12badj');
      assert.equal(state.checked, 'false');

      await adjPage.reload();
      await adjPage.waitForFunction(id => typeof S !== 'undefined' && S.task && S.task.task_id === id, TASK_ID, { timeout: 20000 });
      await adjPage.waitForTimeout(1600);
      await waitFor(adjPage, expected => {
        const text = (document.querySelector('#scrScreeningNotice:not([hidden])') || {}).textContent || '';
        return text.includes(expected);
      }, '关闭后初筛页恢复引导', { timeout: 20000, arg: GUIDANCE_ZH });
      const body = (await adjPage.locator('#scrScreeningNotice:visible').innerText()).trim();
      assert.ok(body.includes(GUIDANCE_ZH), '关闭后初筛页必须恢复引导：' + body.slice(0, 200));
      const decisions = await requireOk(SERVER, `/api/tasks/${TASK_ID}/stage2/decisions`, { token: adj.token });
      assert.deepEqual(decisions.decisions.map(row => row.zotero_key), [K3], '已保存的裁决员决定不得因关闭开关而丢失');
      await nav(adjPage, 'fulltext');
      await waitFor(adjPage, () => Object.keys(S.ftDec || {}).length === 1,
        '复筛决定重新载入', { timeout: 20000 });
      assert.deepEqual(await adjPage.evaluate(() => Object.keys(S.ftDec || {})), [K3],
        '页面重新载入后应仍能看到已保存决定');
    });

    /* ===== 6. CSV 上传回退（server）与 desktop 模式 ===== */
    await check('6 服务器模式 CSV 上传仍能合并；已生效的裁决改不了，没有可保存的行', async () => {
      const csvFiles = [];
      for (const [name, account] of [['r12bs1', s1], ['r12bs2', s2]]) {
        const response = await fetch(SERVER + `/api/tasks/${TASK_ID}/export/decisions`, {
          headers: { Authorization: 'Bearer ' + account.token },
        });
        assert.equal(response.status, 200, '导出决策 CSV 失败：' + name);
        const file = path.join(TMP, `${name}.csv`);
        fs.writeFileSync(file, Buffer.from(await response.arrayBuffer()));
        csvFiles.push(file);
      }
      await nav(adjPage, 'merge');
      await adjPage.locator('#mergeStage').selectOption('stage1');
      await adjPage.waitForTimeout(300);
      await adjPage.setInputFiles('#mergeFiles', csvFiles);
      await waitFor(adjPage, key => Array.isArray(S.merge?.merged) && S.merge.merged.some(row => row.zotero_key === key),
        'CSV 合并完成', { timeout: 20000, arg: K0 });
      assert.equal(await adjPage.evaluate(() => Object.keys(S.merge.summary.participation).length), 2,
        '两份决策 CSV 都并进来了');
      /* 表里唯一有冲突的那一篇（K0），前面的仲裁已经在团队流程里生效：行是只读的，
         结论照生效的那一个显示；保存按钮不能用，旁边说一句没有可保存的行。 */
      const merged = await adjPage.evaluate(() => (S.merge.merged || [])
        .map(row => ({ key: row.zotero_key, status: row.status, finalized: row.finalized === true })));
      const conflicts = merged.filter(row => row.status === 'conflict');
      assert.equal(conflicts.length, 1, '上传的 CSV 应产生一条冲突行');
      assert.equal(conflicts[0].key, K0);
      assert.equal(conflicts[0].finalized, true, '这一条的仲裁已生效');
      const row = adjPage.locator('#confBody tr[data-finalized="true"]');
      assert.equal(await row.count(), 1, '已生效的行要标出来');
      assert.equal(await row.locator('select').isDisabled(), true, '已生效的行改不了');
      assert.equal(await row.locator('select').inputValue(), 'exclude', '结论照生效的那一个显示');
      assert.equal(await adjPage.locator('#mergeSave').isDisabled(), true, '没有可保存的行');
      assert.match(await adjPage.locator('#mergeSaveStatus').innerText(), /没有可保存的记录/);
    });

    await check('6 desktop 模式服务器加载入口隐藏/禁用，CSV 流程不变', async () => {
      if (!DESKTOP) throw new Error('缺少 REVIEWFLOW_R12_DESKTOP_URL');
      const desktop = await prepareInstance(DESKTOP, { owner: 'r12bd-owner', taskName: 'r12-desktop-acceptance' });
      const page = await openAs(browser, DESKTOP, desktop.token, 'workspace/merge', { taskId: desktop.taskId });
      const buttonHidden = await page.locator('#mergeServerLoad').evaluate(node => node.hidden);
      const buttonDisabled = await page.locator('#mergeServerLoad').isDisabled();
      assert.ok(buttonHidden || buttonDisabled, '桌面模式必须隐藏或禁用服务器加载入口');
      const hint = page.locator('#mergeServerHint');
      assert.equal(await hint.evaluate(node => node.hidden), false, '桌面模式应显示离线提示');
      assert.ok((await hint.innerText()).includes('服务器全员决策仅在联网团队模式下可用'));

      const csvFiles = [];
      for (const name of ['r12bs1', 'r12bs2']) {
        const file = path.join(TMP, name + '.csv');
        assert.ok(fs.existsSync(file), '复用 server 实例导出的 CSV：' + file);
        csvFiles.push(file);
      }
      await page.setInputFiles('#mergeFiles', csvFiles);
      await waitFor(page, () => document.querySelector('#mergeSaveStatus').textContent.includes('已合并'),
        '桌面 CSV 合并完成', { timeout: 20000 });
      assert.match(await page.locator('#mergeSaveStatus').innerText(), /已合并 2 份决策 CSV/);
      const conflicts = await page.locator('#confBody select').count();
      assert.ok(conflicts >= 1);
      await page.locator('#confBody select').first().selectOption('include');
      await page.locator('#mergeSave').click();
      await waitFor(page, () => document.querySelector('#mergeSaveStatus').textContent.includes('已保存'),
        '桌面 CSV 保存完成', { timeout: 15000 });
      await page.context().close();
    });

    /* ===== 7. en 导航成功与目标页可见（第 21 条：19/20 病灶的对症钉） ===== */
    await check('7 en 导航成功且目标页可见（守卫暂缓自动重试）', async () => {
      const enNav = await openAs(browser, SERVER, adj.token, 'workspace/screen', { language: 'en' });
      assert.equal(await nav(enNav, 'merge'), true, 'go 必须成功返回 true');
      assert.equal(await enNav.evaluate(() => {
        const node = document.querySelector('section.page[data-p="merge"]');
        return !!(node && node.classList.contains('on'));
      }), true, '目标页必须挂 .on 可见');
      await enNav.context().close();
    });

    /* ===== 7. en 文案 + 390px 布局 ===== */
    await check('7 en 下开关/引导/服务器加载文案均已翻译', async () => {
      const enOwner = await openAs(browser, SERVER, server.token, 'workspace/home', { language: 'en' });
      await goHomeTab(enOwner, 'tasks');
      const state = await screeningToggleState(enOwner, 'r12badj');
      assert.equal(state.present, true);
      assert.equal(state.label, 'Allow screening participation (off)');
      assert.ok(!cjk(state.label), '开关英文文案不得残留中文');
      await enOwner.context().close();

      const enAdj = await openAs(browser, SERVER, adj.token, 'workspace/screen', { language: 'en' });
      await waitFor(enAdj, () => {
        const text = (document.querySelector('#scrScreeningNotice:not([hidden])') || {}).textContent || '';
        return text.includes('You do not have permission to screen this task yet');
      }, 'en 初筛引导说明', { timeout: 25000 });
      const notice = (await enAdj.locator('#scrScreeningNotice:visible').innerText()).trim();
      assert.ok(notice.includes('You do not have permission to screen this task yet'),
        '初筛引导说明必须英文：' + notice.slice(0, 200));
      assert.ok(!cjk(notice.split('\n')[0]), '引导文案不得残留中文：' + notice.split('\n')[0]);
      await nav(enAdj, 'merge');
      const buttonLabel = (await enAdj.locator('#mergeServerLoad').innerText()).trim();
      assert.equal(buttonLabel, '⇣ Load all screener decisions from server');
      assert.ok(!cjk(buttonLabel));
      const { status } = await serverLoad(enAdj);
      assert.ok(status.includes('Double-blind protection'), '防泄盲引导必须英文：' + status);
      assert.ok(!cjk(status), '防泄盲引导不得残留中文：' + status);
      /* 成功加载文案同样必须是英文（暂停后一键加载）。 */
      await setStageModes(ownerPage, ['paused', 'paused', 'paused']);
      await nav(enAdj, 'merge');
      const loaded = await serverLoad(enAdj);
      /* 这个任务里有冲突的文献都已经有生效的裁决，所以后面跟一句「没有可保存的」。 */
      assert.match(loaded.status,
        /^Loaded decisions from \d+ screeners on the server\. There is nothing to save: every reference with a conflict already has an adjudication in effect\.$/,
        '服务器加载成功文案必须英文：' + loaded.status);
      assert.ok(!cjk(loaded.status));
      await enAdj.context().close();
    });

    await check('7 390px 视口下仲裁页按钮行不溢出', async () => {
      const mobile = await openAs(browser, SERVER, adj.token, 'workspace/merge', { viewport: { width: 390, height: 844 } });
      await mobile.waitForTimeout(600);
      const layout = await mobile.evaluate(() => {
        const row = document.querySelector('#mergeServerLoad').parentElement;
        const box = row.getBoundingClientRect();
        const controls = [...row.querySelectorAll('button, span, select, label')]
          .filter(node => getComputedStyle(node).display !== 'none' && node.getBoundingClientRect().width > 0)
          .map(node => {
            const rect = node.getBoundingClientRect();
            return { id: node.id || node.className, left: rect.left, right: rect.right, top: rect.top };
          });
        return {
          rowLeft: box.left, rowRight: box.right, rowWidth: box.width,
          scrollWidth: row.scrollWidth, clientWidth: row.clientWidth,
          docScrollWidth: document.documentElement.scrollWidth, innerWidth: window.innerWidth,
          controls,
        };
      });
      assert.ok(layout.docScrollWidth <= layout.innerWidth + 1,
        `页面不得横向溢出：${layout.docScrollWidth} > ${layout.innerWidth}`);
      assert.ok(layout.scrollWidth <= layout.clientWidth + 1,
        `按钮行不得溢出：scrollWidth=${layout.scrollWidth} clientWidth=${layout.clientWidth}`);
      for (const control of layout.controls) {
        assert.ok(control.left >= layout.rowLeft - 0.5 && control.right <= layout.rowRight + 0.5,
          `控件 ${control.id} 越界：${control.left}..${control.right} vs ${layout.rowLeft}..${layout.rowRight}`);
      }
      await mobile.screenshot({ path: path.join(ARTIFACTS, 'r12-merge-390.png'), fullPage: true });
      await mobile.context().close();
    });

    /* 页面无脚本错误（403 属预期业务响应，不算脚本错误）。 */
    const pageErrors = [ownerPage, adjPage].filter(Boolean).flatMap(page => page.r12Errors || []);
    await check('0 全程无未捕获脚本错误', async () => {
      assert.deepEqual(pageErrors, [], '页面不得有脚本错误：' + pageErrors.join(' | '));
    });
  } finally {
    await browser.close();
  }

  console.log(`R12 arbitration browser acceptance: ${failures.length ? 'FAIL' : 'PASS'} (${checks} checks)`);
  console.log(JSON.stringify({ checks, errors: failures.length }));
  if (failures.length) {
    for (const failure of failures) console.log('FAILED', failure.name, '\n', failure.message.split('\n').slice(0, 6).join('\n'));
    process.exit(1);
  }
})().catch(error => {
  console.error('R12 arbitration browser acceptance: CRASH');
  console.error(error && error.stack || error);
  console.log(JSON.stringify({ checks, errors: failures.length + 1 }));
  process.exit(1);
});
