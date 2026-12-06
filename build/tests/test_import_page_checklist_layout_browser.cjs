'use strict';
/* Import page: the floating import checklist must leave every import tab visible and clickable.
   Runs against an isolated instance of the real app that the pytest wrapper starts:
     REVIEWFLOW_IMPORT_GUIDE_URL=http://127.0.0.1:19831 \
     REVIEWFLOW_PLAYWRIGHT=<path>/node_modules/playwright PLAYWRIGHT_BROWSERS_PATH=<ms-playwright> \
     node --test --test-reporter=tap build/tests/test_import_page_checklist_layout_browser.cjs
   Breaking each behaviour turns its test red:
   - the expanded checklist covers the right end of the tab row -> "expanded" red;
   - the right-to-left layout is not covered, or the checklist covers the start of the heading or of the
     context row there -> "right-to-left" red;
   - narrower desktop windows are not covered -> "narrow desktop" red;
   - the checklist no longer collapses and expands, by pointer and by keyboard -> "collapse" red;
   - the keyboard can no longer reach the history tab -> "keyboard" red;
   - the mobile in-flow checklist regresses -> "mobile" red.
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

const layout = async page => {
  await page.evaluate(() => document.getElementById('io-import-tabs').scrollIntoView({ block: 'center' }));
  await page.waitForTimeout(250);
  return page.evaluate(ids => {
  const owner = el => !el ? 'offscreen' : el.closest('#rfImportGuide') ? 'checklist' : (el.closest('[role="tab"]')?.id || el.tagName.toLowerCase());
  const rect = el => { const b = el.getBoundingClientRect(); return { left: b.left, top: b.top, right: b.right, bottom: b.bottom, width: b.width, height: b.height }; };
  const guide = document.getElementById('rfImportGuide');
  return { guide: { open: guide.open, hidden: guide.hidden, position: getComputedStyle(guide).position, ...rect(guide) },
    row: rect(document.getElementById('io-import-tabs')),
    tabs: ids.map(id => { const tab = document.getElementById('io-import-tab-' + id); const b = tab.getBoundingClientRect();
      return { id, ...rect(tab), hits: [0.1, 0.3, 0.5, 0.7, 0.9].map(fx => owner(document.elementFromPoint(b.left + b.width * fx, b.top + b.height / 2))) }; }) };
  }, TABS);
};

function assertRowIsClear(info, label) {
  const g = info.guide;
  for (const tab of info.tabs) {
    assert.deepEqual([...new Set(tab.hits)], ['io-import-tab-' + tab.id], `${label}: the ${tab.id} tab is covered at ${tab.hits.join(', ')}`);
    const under = g.left < tab.right && g.right > tab.left && g.top < tab.bottom && g.bottom > tab.top;
    assert.equal(under, false, `${label}: the checklist rectangle overlaps the ${tab.id} tab`);
  }
}

/* The checklist floats at the end of the line: the right corner from left to right, the left corner from
   right to left, where the heading and the context row start. Every text of theirs stays clear of it. */
async function assertStartOfPageIsClear(page, info, label) {
  const g = info.guide;
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.waitForTimeout(250);
  const texts = await page.evaluate(() => {
    const rect = el => { const b = el.getBoundingClientRect(); return { left: b.left, top: b.top, right: b.right, bottom: b.bottom }; };
    const page = document.querySelector('section.rf-import-page');
    const leaves = root => [...root.querySelectorAll('*')].filter(el => !el.children.length && el.textContent.trim());
    return [...page.querySelectorAll('.page-heading h2,.page-heading p'), ...leaves(page.querySelector('.context-bar'))]
      .map(el => ({ text: el.textContent.trim().slice(0, 40), ...rect(el) }));
  });
  assert.ok(texts.length >= 3, `${label}: the heading and the context row were not found (${texts.length} texts)`);
  for (const text of texts) {
    const under = g.left < text.right && g.right > text.left && g.top < text.bottom && g.bottom > text.top;
    assert.equal(under, false, `${label}: the checklist rectangle covers "${text.text}"`);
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

test('expanded checklist leaves every import tab clickable at 1280x800 in Chinese', async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const { context, page } = await openImportPage(browser, { width: 1280, height: 800 }, 'zh-CN');
    const info = await layout(page);
    assert.equal(info.guide.open, true, 'the checklist starts expanded');
    assertRowIsClear(info, '1280x800 zh');
    assert.ok(info.guide.left >= 640, `the checklist sits at the right edge from left to right (left edge ${info.guide.left})`);
    await assertStartOfPageIsClear(page, info, '1280x800 zh');
    for (const id of TABS) {
      const state = await pointerClickTab(page, id);
      assert.deepEqual(state, { selected: 'true', panelHidden: false, page: 'import' }, `click on the ${id} tab`);
      await showReportTab(page);
    }
    assert.equal((await layout(page)).guide.open, true, 'clicking the tabs leaves the checklist expanded');
    await context.close();
  } finally { await browser.close(); }
});

test('right-to-left layout leaves every import tab clickable and the start of the page visible at 1280x800', async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const { context, page, dir } = await openImportPage(browser, { width: 1280, height: 800 }, 'ar');
    assert.equal(dir, 'rtl', 'the Arabic interface is right-to-left');
    const info = await layout(page);
    assertRowIsClear(info, '1280x800 ar');
    assert.ok(info.guide.right <= 640, `the checklist sits at the left edge from right to left (right edge ${info.guide.right})`);
    await assertStartOfPageIsClear(page, info, '1280x800 ar');
    const state = await pointerClickTab(page, 'history');
    assert.deepEqual(state, { selected: 'true', panelHidden: false, page: 'import' }, 'click on the history tab');
    await showReportTab(page);
    const first = await pointerClickTab(page, 'report');
    assert.deepEqual(first, { selected: 'true', panelHidden: false, page: 'import' }, 'click on the report tab');
    await context.close();
  } finally { await browser.close(); }
});

test('narrower desktop windows leave every import tab clickable while the checklist is expanded', async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    for (const viewport of [{ width: 1024, height: 768 }, { width: 800, height: 600 }]) {
      const { context, page } = await openImportPage(browser, viewport, 'en');
      const info = await layout(page);
      assertRowIsClear(info, `${viewport.width}x${viewport.height} en`);
      const state = await pointerClickTab(page, 'history');
      assert.deepEqual(state, { selected: 'true', panelHidden: false, page: 'import' }, `click on the history tab at ${viewport.width}x${viewport.height}`);
      await context.close();
    }
  } finally { await browser.close(); }
});

test('the checklist still collapses and expands by pointer and by keyboard, and the collapsed capsule leaves the row clickable', async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const { context, page } = await openImportPage(browser, { width: 1280, height: 800 }, 'zh-CN');
    const summary = page.locator('#rfImportGuide > summary');
    assert.equal(await page.evaluate(() => document.getElementById('rfImportGuide').open), true, 'expanded at first');
    await summary.click();
    await page.waitForTimeout(500);
    assert.equal(await page.evaluate(() => document.getElementById('rfImportGuide').open), false, 'a pointer click collapses the checklist');
    assertRowIsClear(await layout(page), 'collapsed');
    let state = await pointerClickTab(page, 'history');
    assert.deepEqual(state, { selected: 'true', panelHidden: false, page: 'import' }, 'click on the history tab with the capsule');
    await showReportTab(page);
    // Keyboard only: Tab from the tab row reaches the summary, Enter expands it again.
    await page.evaluate(() => document.querySelector('#io-import-tabs [aria-selected="true"]').focus());
    const presses = await tabUntil(page, () => document.activeElement === document.querySelector('#rfImportGuide > summary'), 80);
    assert.ok(presses > 0, 'Tab reaches the checklist summary');
    assert.equal(await page.evaluate(() => document.getElementById('rfImportGuide').open), false, 'still collapsed when the summary gets focus');
    await page.keyboard.press('Enter');
    await page.waitForTimeout(500);
    assert.equal(await page.evaluate(() => document.getElementById('rfImportGuide').open), true, 'Enter on the summary expands the checklist');
    assert.ok(await focusIs(page, '#rfImportGuide > summary'), 'focus stays on the summary');
    assertRowIsClear(await layout(page), 'expanded by keyboard');
    state = await pointerClickTab(page, 'history');
    assert.deepEqual(state, { selected: 'true', panelHidden: false, page: 'import' }, 'click on the history tab after the keyboard expand');
    await showReportTab(page);
    await page.locator('#rfImportGuide > summary').focus();
    await page.keyboard.press('Space');
    await page.waitForTimeout(500);
    assert.equal(await page.evaluate(() => document.getElementById('rfImportGuide').open), false, 'Space on the summary collapses the checklist again');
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

test('mobile width keeps the checklist in flow and the tabs clickable', async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const { context, page } = await openImportPage(browser, { width: 390, height: 844 }, 'zh-CN');
    const info = await layout(page);
    assert.equal(info.guide.position, 'static', 'the checklist is part of the page flow on phones');
    assertRowIsClear(info, '390x844 zh');
    const state = await pointerClickTab(page, 'history');
    assert.deepEqual(state, { selected: 'true', panelHidden: false, page: 'import' }, 'click on the history tab on a phone');
    await context.close();
  } finally { await browser.close(); }
});
