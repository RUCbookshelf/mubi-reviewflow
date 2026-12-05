'use strict';
/* Real-browser nail (Playwright · a fixture page loads the **real**
 * custom_frontend/workspace_undo.js; only the network and the main-app globals
 * are stubbed).
 *
 * An undo request can fail *after* the server committed it — in the incident
 * the post-commit bookkeeping write answered 500 while the undo was already
 * persisted.  The page must then show the committed state at once: the status
 * is re-read, the restored article is reopened, the progress counts are
 * refreshed and the success toast is shown — instead of staying on the old
 * counts behind a "failed" toast.  A request that really did not apply (network
 * failure) or was refused (409) is still reported as failed and reopens
 * nothing.
 *
 * run: node build/tests/test_undo_failed_receipt_resync_browser.cjs
 */
const assert = require('node:assert/strict');
const path = require('node:path');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const frontend = path.join(__dirname, '..', '..', 'custom_frontend');
const FIXTURE = `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>.rf-undo-kbd{font-size:.75rem}</style></head><body>
<section class="page on" data-p="screen">
  <div class="row scr-status"><span class="chip" id="scrPos">#1 / 2</span></div>
  <div class="card" id="scrCard"><div id="scrBody"></div></div>
</section>
<section class="page" data-p="fulltext"><div class="row"><span id="ftDocLabel"></span></div></section>
<section class="page" data-p="bench"><div class="row"><button class="btn" id="cbSave">保存</button></div></section>
</body></html>`;
const PENDING = {entry_id: 7, zotero_key: 'k2', access_context: 'personal'};
const NEXT = {entry_id: 5, zotero_key: 'k1', access_context: 'personal'};
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

(async () => {
  const browser = await chromium.launch({headless: true});
  const context = await browser.newContext({viewport: {width: 1280, height: 900}});
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));

  /* A real http origin: localStorage/sessionStorage throw on opaque origins. */
  await page.route('http://undo-receipt.local/**', route =>
    route.fulfill({status: 200, contentType: 'text/html; charset=utf-8', body: FIXTURE}));
  await page.goto('http://undo-receipt.local/fixture.html', {waitUntil: 'domcontentloaded'});

  /* Main-app contract stubs: only the network and the global state. */
  await page.evaluate(() => {
    window.lang = 'zh';
    window.$ = (s, r) => (r || document).querySelector(s);
    window.T = text => String(text);
    window.el = (tag, attrs, ...children) => {
      const node = document.createElement(tag);
      if (attrs) for (const [k, v] of Object.entries(attrs)) {
        if (v === null || v === undefined) continue;
        if (k === 'class') node.className = v;
        else if (k === 'text') node.textContent = v;
        else if (k.startsWith('on') && typeof v === 'function') node.addEventListener(k.slice(2), v);
        else node.setAttribute(k, v);
      }
      for (const c of children.flat(Infinity)) if (c !== null && c !== undefined) node.append(c);
      return node;
    };
    window.toast = msg => (window.toasts ||= []).push(String(msg));
    window.apiPendingWrites = 0;
    window.taskApi = () => '/api/tasks/t1';
    window.scrQ = () => '';
    window.screenRequestVersion = 0;
    window.alRankVersion = 0;
    /* The server: a POST undo is committed first; whether the client ever
     * sees a receipt is decided by the scenario. */
    window.__server = {latest: null, afterApply: null, apply: true, failWith: 500, message: '',
      progressCalls: 0, reopenCalls: [], apiCalls: [], errorDialogs: 0};
    window.api = async (url, opts) => {
      window.__server.apiCalls.push((opts && opts.method) || 'GET');
      if (opts && opts.method === 'POST') {
        if (window.__server.apply) window.__server.latest = window.__server.afterApply;
        const error = new Error(window.__server.message);
        if (window.__server.failWith !== null) error.status = window.__server.failWith;
        throw error;
      }
      return {latest: window.__server.latest};
    };
    window.refreshProgress = async () => { window.__server.progressCalls++; };
    window.WorkflowControls = {
      settings: () => ({}), guard: async () => true, version: () => 1,
      error: () => { window.__server.errorDialogs++; },
      reopen: async (stage, key, access) => { window.__server.reopenCalls.push({stage, key, access}); return true; },
    };
    window.WorkflowEvidence = {syncBusy: () => {}};
    window.S = {
      user: {username: 'fixture', user_id: 1}, task: {task_id: 't1', name: 'T'}, screener: 'fixture',
      page: 'screen', articles: [{zotero_key: 'k1', title: 'A'}, {zotero_key: 'k2', title: 'B'}],
      scrIdx: 0, screenEditingKey: null, screenLoadedTask: 't1', fulltextLoadedTask: 't1',
    };
  });
  await page.addScriptTag({path: path.join(frontend, 'workspace_undo.js')});
  await page.waitForFunction(() => window.WorkspaceUndo);

  const scenario = async config => {
    await page.evaluate(cfg => {
      const server = window.__server;
      Object.assign(server, {latest: cfg.latest, afterApply: cfg.afterApply, apply: cfg.apply,
        failWith: cfg.failWith, message: cfg.message, progressCalls: 0, reopenCalls: [], apiCalls: [], errorDialogs: 0});
      window.toasts = [];
    }, config);
    await page.evaluate(() => window.WorkspaceUndo.refresh('screen'));
    await page.waitForFunction(() => !window.WorkspaceUndo.isBusy());
    const button = page.locator('[data-undo-stage="screen"]');
    await button.click();
    await sleep(40);  // undo() awaits the guard before it reports busy
    await page.waitForFunction(() => !window.WorkspaceUndo.isBusy(), null, {timeout: 10000});
    await sleep(40);
    return page.evaluate(() => ({toasts: window.toasts.slice(), server: window.__server,
      disabled: document.querySelector('[data-undo-stage="screen"]').disabled}));
  };
  let passed = 0;
  const check = async (name, fn) => { await fn(); passed++; console.log('PASS', name); };

  await check('committed undo + 500 receipt: page realigns at once (reopen, counts, success toast)', async () => {
    const out = await scenario({latest: PENDING, afterApply: NEXT, apply: true, failWith: 500,
      message: '服务暂时无法完成请求，请稍后重试。'});
    assert.deepEqual(out.server.reopenCalls, [{stage: 'screen', key: 'k2', access: 'personal'}],
      'the restored article must be reopened so the page shows the committed state');
    assert.ok(out.server.progressCalls >= 1, 'the progress counts must be re-read immediately');
    assert.deepEqual(out.server.apiCalls, ['GET', 'GET', 'POST', 'GET'], 'status → undo → status re-read');
    assert.ok(out.toasts.includes('已恢复上次保存前的状态'), 'toasts: ' + JSON.stringify(out.toasts));
    assert.ok(!out.toasts.some(text => text.startsWith('撤销失败：')), 'a committed undo must not be reported as failed: ' + JSON.stringify(out.toasts));
    assert.equal(out.disabled, false, 'the next pending entry stays undoable');
  });

  await check('committed undo + 500 receipt, nothing left: button disabled afterwards', async () => {
    const out = await scenario({latest: NEXT, afterApply: null, apply: true, failWith: 500,
      message: '服务暂时无法完成请求，请稍后重试。'});
    assert.deepEqual(out.server.reopenCalls, [{stage: 'screen', key: 'k1', access: 'personal'}]);
    assert.ok(out.server.progressCalls >= 1);
    assert.ok(out.toasts.includes('已恢复上次保存前的状态'), JSON.stringify(out.toasts));
    assert.equal(out.disabled, true, 'no entry is pending any more');
  });

  await check('request never applied (network failure): reported as failed, nothing reopened', async () => {
    const out = await scenario({latest: PENDING, afterApply: NEXT, apply: false, failWith: null, message: 'Failed to fetch'});
    assert.deepEqual(out.server.reopenCalls, [], 'an undo that did not happen must not reopen anything');
    assert.equal(out.server.progressCalls, 0);
    assert.ok(out.toasts.some(text => text.startsWith('撤销失败：')), JSON.stringify(out.toasts));
    assert.ok(!out.toasts.includes('已恢复上次保存前的状态'), JSON.stringify(out.toasts));
    assert.equal(out.disabled, false, 'the entry is still pending');
  });

  await check('refused (409): reported as failed, nothing reopened', async () => {
    const out = await scenario({latest: PENDING, afterApply: NEXT, apply: false, failWith: 409,
      message: 'Undo history changed. Reload and try again.'});
    assert.deepEqual(out.server.reopenCalls, []);
    assert.equal(out.server.progressCalls, 0);
    assert.ok(out.toasts.some(text => text.startsWith('撤销失败：')), JSON.stringify(out.toasts));
    assert.ok(!out.toasts.includes('已恢复上次保存前的状态'), JSON.stringify(out.toasts));
    assert.equal(out.server.errorDialogs, 1, 'the workflow dialog still explains the refusal');
  });

  await browser.close();
  assert.deepEqual(errors, [], 'page errors: ' + JSON.stringify(errors));
  console.log(`PASS ${passed} scenarios`);
})().catch(error => { console.error('FAIL', error && error.stack || error); process.exit(1); });
