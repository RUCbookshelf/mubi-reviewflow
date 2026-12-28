'use strict';
/* The two import disclosures share a header with the tabs. The Python wrapper starts the app.
   REVIEWFLOW_IMPORT_GUIDE_URL=http://127.0.0.1:19831 \
   REVIEWFLOW_PLAYWRIGHT=<path>/node_modules/playwright PLAYWRIGHT_BROWSERS_PATH=<ms-playwright> \
   node --test --test-reporter=tap build/tests/test_import_page_checklist_layout_browser.cjs
*/
const assert = require('node:assert/strict');
const { test, before } = require('node:test');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const BASE = (process.env.REVIEWFLOW_IMPORT_GUIDE_URL || '').replace(/\/$/, '');
const PASSWORD = 'Checklist-Layout-2026';
const TABS = ['report', 'review', 'history'];
const RIS = [
  ['Writing feedback in school', 'Alpha, T', 2019, '10.5555/layout.1'],
  ['Writing feedback in school', 'Alpha, T', 2020, '10.5555/layout.2'],
  ['Writing feedback in school', 'Bravo, C', 2021, '10.5555/layout.3'],
  ['Peer assessment in primary classrooms', 'Delta, G', 2018, '10.5555/layout.4'],
  ['Reading comprehension and teacher questioning', 'Echo, H', 2017, '10.5555/layout.5'],
].flatMap(([title, author, year, doi], index) =>
  ['TY  - JOUR', `ID  - item-${index + 1}`, `TI  - ${title}`, `AU  - ${author}`, `PY  - ${year}`, `DO  - ${doi}`, 'ER  - ', '']).join('\n');

async function api(path, { method = 'GET', token, json, form } = {}) {
  const headers = {};
  if (token) headers.authorization = 'Bearer ' + token;
  let body;
  if (json) { headers['content-type'] = 'application/json'; body = JSON.stringify(json); }
  if (form) body = form;
  const response = await fetch(BASE + path, { method, headers, body });
  const text = await response.text();
  let parsed = null;
  try { parsed = JSON.parse(text); } catch (_) { /* non-JSON body */ }
  if (!response.ok) throw new Error(`${method} ${path} -> ${response.status} ${text.slice(0, 200)}`);
  return parsed;
}

let account = null;
before(async () => {
  assert.ok(BASE, 'REVIEWFLOW_IMPORT_GUIDE_URL must point at the isolated instance');
  const suffix = Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
  const username = 'tabrow' + suffix + '@example.test';
  const auth = await api('/api/auth/register', { method: 'POST', json: { username, password: PASSWORD } });
  const task = (await api('/api/tasks', { method: 'POST', token: auth.token, json: { name: 'Checklist layout ' + suffix } })).task_id;
  const form = new FormData();
  form.append('source_id', 'auto');
  form.append('file', new Blob([RIS], { type: 'text/plain' }), 'checklist.ris');
  await api(`/api/tasks/${task}/import`, { method: 'POST', token: auth.token, form });
  account = { username, password: PASSWORD, task, token: auth.token };
});

async function setLanguage(page, code) {
  const mobileTools = await page.evaluate(() => !!document.querySelector('.rfma-bottom-nav') && !document.getElementById('rf-app-language-button')?.offsetParent);
  if (mobileTools) {
    await page.locator('#rfmaAppTools').click();
    await page.waitForFunction(() => document.querySelector('dialog.rfma-more')?.open, null, { timeout: 10000 });
    await page.locator('#rf-app-language-button').click();
  } else {
    await page.locator('#rf-app-language-button').click();
  }
  await page.locator(`#rf-app-language-menu [data-language="${code}"]`).click();
  await page.waitForTimeout(800);
  return page.evaluate(() => document.documentElement.dir);
}

/* Phones: open the "more" sheet from the bottom bar and tap the import route. A task switch that is
   still settling can close the sheet again, so wait for it, retry once, then take the workspace router. */
async function navigateThroughBottomNav(page) {
  const isOpen = () => page.evaluate(() => !!document.querySelector('dialog.rfma-more')?.open);
  let last = '';
  for (let attempt = 1; attempt <= 2; attempt++) {
    try {
      if (!(await isOpen())) await page.locator('.rfma-bottom-nav [data-rfma-page="more"]').click({ timeout: 15000 });
      await page.waitForFunction(() => document.querySelector('dialog.rfma-more')?.open, null, { timeout: 10000 });
      await page.waitForTimeout(500);
      const route = page.locator('.rfma-more [data-rfma-route="import"]');
      await route.scrollIntoViewIfNeeded({ timeout: 10000 });
      await route.click({ timeout: 10000 });
      return 'bottom navigation';
    } catch (error) {
      last = String(error.message || error).split('\n')[0].slice(0, 60);
      if (await isOpen()) await page.evaluate(() => document.querySelector('dialog.rfma-more').close());
    }
  }
  await page.evaluate(() => go('import'));
  return 'workspace router (bottom navigation: ' + last + ')';
}

/* Open the navigation sheet without its slide-in animation, wait until the import button is really the
   topmost element and click it. Under load the sheet can still swallow the click, so retry once and then
   take the workspace router (the route the sheet button calls); the entry actually used is reported. */
async function navigateThroughSheet(page) {
  const button = page.locator('#appShell .nav button[data-nav="import"]').first();
  const open = async () => {
    await page.evaluate(() => window.RFNavigationSheet?.setOpen(true, { immediate: true }));
    await page.waitForFunction(() => {
      const b = document.querySelector('#appShell .nav button[data-nav="import"]');
      if (!b || document.getElementById('rfSheetContent')?.inert !== false) return false;
      const r = b.getBoundingClientRect();
      const top = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      return !!top && b.contains(top);
    }, null, { timeout: 15000 });
  };
  let last = '';
  for (let attempt = 1; attempt <= 2; attempt++) {
    try {
      await open();
      await button.click({ timeout: 10000 });
      return 'navigation sheet';
    } catch (error) {
      last = String(error.message || error).split('\n')[0].slice(0, 60);
    }
  }
  await page.evaluate(() => go('import'));
  return 'workspace router (sheet click: ' + last + ')';
}

/* Login -> home -> task -> real navigation -> import page, with the checklist shown. */
async function openImportPage(browser, viewport, lang) {
  const context = await browser.newContext({ viewport });
  const page = await context.newPage();
  await page.addInitScript(token => sessionStorage.setItem('rf_token', token), account.token);
  await page.goto(BASE + '/#workspace/home', { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => typeof S !== 'undefined' && S.user && S.tasks && S.tasks.length > 0, null, { timeout: 30000 });
  const dir = await setLanguage(page, lang);
  await page.evaluate(id => { const select = document.getElementById('taskSel'); select.value = id; select.dispatchEvent(new Event('change', { bubbles: true })); }, account.task);
  await page.waitForFunction(id => S.task && S.task.task_id === id, account.task, { timeout: 20000 });
  const mobile = await page.evaluate(() => !!document.querySelector('.rfma-bottom-nav'));
  // The entry actually used is reported in the test output as a comment line.
  const navigation = mobile ? await navigateThroughBottomNav(page) : await navigateThroughSheet(page);
  await page.waitForFunction(() => S.page === 'import' && document.getElementById('io-import-tabs'), null, { timeout: 20000 });
  await page.waitForFunction(() => { const guide = document.getElementById('rfImportGuide'); return guide && !guide.hidden; }, null, { timeout: 20000 });
  // The task-switch toast briefly covers the top-right corner; wait for it to go.
  await page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 10000 }).catch(() => {});
  await page.waitForTimeout(400);
  process.stderr.write('entry: ' + navigation + ' (' + viewport.width + 'x' + viewport.height + ' ' + lang + ') ' + String.fromCharCode(10));
  return { context, page, dir, navigation };
}

const TASK = '#rf-import-task-info';
const GUIDE = '#rfImportGuide';

async function assertDisclosureState(page, active = null) {
  for (const [id, body] of [[TASK, '.rf-import-info-body'], [GUIDE, '.rf-guide-body']]) {
    const details = page.locator('section.rf-import-page > .rf-import-head details' + id);
    await details.locator(body).waitFor({ state: active === id ? 'visible' : 'hidden', timeout: 3000 });
    assert.equal(await details.evaluate(el => el.open), active === id, id + ' open state');
  }
  assert.equal(await page.locator('body.rf-import-guide-open').count(), 0);
}

const layout = async page => {
  await page.locator('#io-import-tabs').scrollIntoViewIfNeeded();
  return page.evaluate(ids => {
    const header = document.querySelector('section.rf-import-page > .rf-import-head');
    const rect = el => el.getBoundingClientRect().toJSON();
    const guide = header.querySelector('#rfImportGuide');
    const summaries = [...header.querySelectorAll('details#rf-import-task-info > summary, details#rfImportGuide > summary')];
    const body = header.querySelector('details[open] .rf-import-info-body, details[open] .rf-guide-body');
    const tabs = ids.map(id => {
      const tab = header.querySelector('#io-import-tab-' + id);
      const box = rect(tab);
      const hits = [0.1, 0.3, 0.5, 0.7, 0.9].map(fx =>
        document.elementFromPoint(box.left + box.width * fx, box.top + box.height / 2)?.closest('[role="tab"]')?.id);
      return { id, ...box, hits };
    });
    return { tabs, summaries: summaries.map(rect), body: body && rect(body), width: innerWidth,
      rtl: document.documentElement.dir === 'rtl', position: getComputedStyle(guide).position };
  }, TABS);
};

function assertRowIsClear(info, label) {
  assert.equal(info.position, 'static', label + ': checklist belongs to the header');
  assert.equal(info.summaries.length, 2);
  for (const tab of info.tabs) {
    assert.deepEqual([...new Set(tab.hits)], ['io-import-tab-' + tab.id], label + ': ' + tab.id + ' tab is covered');
  }
  for (const box of info.summaries) {
    assert.ok(box.width && box.height && box.left >= -1 && box.right <= info.width + 1, label + ': summary fits');
    if (info.width >= 1280) {
      for (const tab of info.tabs) {
        assert.ok(box.top < tab.bottom && box.bottom > tab.top, label + ': summary shares the tab row');
        assert.ok(info.rtl ? box.right <= tab.left + 1 : box.left >= tab.right - 1, label + ': summary at inline end');
      }
    }
  }
  if (info.body) {
    const bottom = Math.max(...[...info.tabs, ...info.summaries].map(box => box.bottom));
    assert.ok(info.body.top >= bottom - 1, label + ': panel opens below the controls');
    assert.ok(info.body.left >= -1 && info.body.right <= info.width + 1, label + ': panel fits');
  }
}

async function pointerClickTab(page, id) {
  await page.evaluate(i => document.getElementById(i).scrollIntoView({ block: 'center' }), 'io-import-tab-' + id);
  await page.waitForTimeout(200);
  const box = await page.locator('#io-import-tab-' + id).boundingBox();
  await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
  await page.waitForTimeout(600);
  return page.evaluate(i => ({ selected: document.getElementById(i).getAttribute('aria-selected'), panelHidden: document.getElementById(i.replace('io-import-tab-', 'io-import-')).hidden, page: S.page }), 'io-import-tab-' + id);
}

async function showReportTab(page) {
  await page.evaluate(() => window.ImportExportWorkspace.showImport('report'));
  await page.waitForTimeout(400);
}

async function focusIs(page, selector) {
  return page.evaluate(s => { const el = document.querySelector(s); return !!el && document.activeElement === el; }, selector);
}

async function tabUntil(page, predicate, limit) {
  for (let presses = 1; presses <= limit; presses++) {
    await page.keyboard.press('Tab');
    await page.waitForTimeout(60);
    if (await page.evaluate(predicate)) return presses;
  }
  return 0;
}

test('the compact import header starts closed and every tab dismisses its panel', async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const { context, page } = await openImportPage(browser, { width: 1280, height: 800 }, 'zh-CN');
    await assertDisclosureState(page);
    assertRowIsClear(await layout(page), '1280x800 zh');
    assert.equal(await page.locator('section.rf-import-page > .page-heading:visible').count(), 0);
    assert.equal(await page.locator('.rf-import-head > .rf-import-mode-label').count(), 1);
    assert.equal(await page.locator('.rf-import-head ~ #io-import-read-only').count(), 1);
    assert.match(await page.locator(TASK + ' > summary').innerText(), /任务信息/);
    assert.match(await page.locator(GUIDE + ' > summary').innerText(), /导入待办/);
    for (const id of TABS) {
      const control = id === 'review' ? TASK : GUIDE;
      await page.locator(control + ' > summary').click();
      await assertDisclosureState(page, control);
      assertRowIsClear(await layout(page), id);
      const state = await pointerClickTab(page, id);
      assert.deepEqual(state, { selected: 'true', panelHidden: false, page: 'import' }, 'click on ' + id);
      await assertDisclosureState(page);
      await showReportTab(page);
    }
    await context.close();
  } finally { await browser.close(); }
});

test('right-to-left header keeps both disclosures at the inline end', async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const { context, page, dir } = await openImportPage(browser, { width: 1280, height: 800 }, 'ar');
    assert.equal(dir, 'rtl');
    await assertDisclosureState(page);
    for (const control of [GUIDE, TASK]) {
      await page.locator(control + ' > summary').click();
      await assertDisclosureState(page, control);
      assertRowIsClear(await layout(page), '1280x800 ar');
    }
    const state = await pointerClickTab(page, 'history');
    assert.deepEqual(state, { selected: 'true', panelHidden: false, page: 'import' });
    await assertDisclosureState(page);
    await context.close();
  } finally { await browser.close(); }
});

test('narrow desktop and tablet windows keep all import tabs clickable', async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    for (const viewport of [{ width: 1024, height: 768 }, { width: 800, height: 600 }]) {
      const { context, page } = await openImportPage(browser, viewport, 'en');
      await assertDisclosureState(page);
      await page.locator(GUIDE + ' > summary').click();
      await assertDisclosureState(page, GUIDE);
      assertRowIsClear(await layout(page), viewport.width + ' en');
      const state = await pointerClickTab(page, 'history');
      assert.deepEqual(state, { selected: 'true', panelHidden: false, page: 'import' });
      await assertDisclosureState(page);
      await context.close();
    }
  } finally { await browser.close(); }
});

test('task info and checklist are mutually exclusive and dismiss by pointer and keyboard', async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const { context, page } = await openImportPage(browser, { width: 1280, height: 800 }, 'zh-CN');
    await page.locator(TASK + ' > summary').click();
    await assertDisclosureState(page, TASK);
    assert.ok(await page.locator(TASK + ' .rf-import-info-body .context-bar').isVisible());
    assert.equal(await page.locator(TASK + ' .rf-import-info-body #io-import-mode').count(), 1);
    assert.ok(await page.locator(TASK + ' .rf-import-info-body > p').isVisible());
    await page.locator(GUIDE + ' > summary').click();
    await assertDisclosureState(page, GUIDE);
    await page.locator('#io-import-report .rf-import-library').click({ position: { x: 6, y: 6 } });
    await assertDisclosureState(page);

    await page.locator('#io-import-tabs [aria-selected="true"]').focus();
    for (const control of [TASK, GUIDE]) {
      const reached = await tabUntil(page, () => document.activeElement?.matches('.rf-import-head details > summary'), 6);
      assert.ok(reached && await focusIs(page, control + ' > summary'), 'Tab reaches ' + control);
      await page.keyboard.press('Enter');
      await assertDisclosureState(page, control);
      await page.keyboard.press('Space');
      await assertDisclosureState(page);
      await page.keyboard.press('Enter');
      await assertDisclosureState(page, control);
      await page.keyboard.press('Escape');
      await assertDisclosureState(page);
    }
    await context.close();
  } finally { await browser.close(); }
});

test('the keyboard reaches the history tab and Enter activates it', async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const { context, page } = await openImportPage(browser, { width: 1280, height: 800 }, 'zh-CN');
    await page.evaluate(() => document.activeElement?.blur?.());
    const presses = await tabUntil(page, () => !!document.activeElement?.closest('#io-import-tabs'), 60);
    assert.ok(presses > 0, 'Tab reaches the import tab row');
    assert.equal(await page.evaluate(() => document.activeElement?.getAttribute('aria-selected')), 'true', 'Tab lands on the selected tab');
    await page.keyboard.press('End');
    await page.waitForTimeout(400);
    let state = await page.evaluate(() => ({ focused: document.activeElement?.id, selected: document.getElementById('io-import-tab-history').getAttribute('aria-selected'), panelHidden: document.getElementById('io-import-history').hidden, page: S.page }));
    assert.deepEqual(state, { focused: 'io-import-tab-history', selected: 'true', panelHidden: false, page: 'import' }, 'End moves to the history tab');
    await page.keyboard.press('Enter');
    await page.waitForTimeout(400);
    state = await page.evaluate(() => ({ focused: document.activeElement?.id, selected: document.getElementById('io-import-tab-history').getAttribute('aria-selected'), panelHidden: document.getElementById('io-import-history').hidden, page: S.page }));
    assert.deepEqual(state, { focused: 'io-import-tab-history', selected: 'true', panelHidden: false, page: 'import' }, 'Enter keeps the history tab active');
    await page.keyboard.press('Home');
    await page.waitForTimeout(300);
    await page.keyboard.press('ArrowRight');
    await page.keyboard.press('ArrowRight');
    await page.waitForTimeout(400);
    assert.equal(await page.evaluate(() => document.getElementById('io-import-tab-history').getAttribute('aria-selected')), 'true', 'arrow keys walk to the history tab');
    await context.close();
  } finally { await browser.close(); }
});

test('mobile width keeps both disclosures and tabs within the viewport', async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const { context, page } = await openImportPage(browser, { width: 390, height: 844 }, 'zh-CN');
    await assertDisclosureState(page);
    for (const control of [TASK, GUIDE]) {
      await page.locator(control + ' > summary').click();
      await assertDisclosureState(page, control);
      assertRowIsClear(await layout(page), '390x844 zh');
    }
    const state = await pointerClickTab(page, 'history');
    assert.deepEqual(state, { selected: 'true', panelHidden: false, page: 'import' });
    await assertDisclosureState(page);
    await context.close();
  } finally { await browser.close(); }
});
