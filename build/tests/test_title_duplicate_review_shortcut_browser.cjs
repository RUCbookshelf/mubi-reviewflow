'use strict';
/* Task-level duplicate review in a real browser: the Ctrl/Cmd+Z shortcut,
   the explanations of the two primary actions and the pending summary line.
   The real frontend modules run against the stub-page harness of
   test_r10_u2_behavior_browser.cjs (api stubbed with real API shapes).
   Breaking each behaviour turns its test red:
   - the shortcut guard matches a hidden role=dialog overlay -> "shortcut" red;
   - a visible dialog or a focused input no longer keeps native undo -> red;
   - primary buttons lose their visible explanation -> "explanations" red;
   - task-level groups disappear from the summary line -> red.
   Run:
     REVIEWFLOW_PLAYWRIGHT=<path>/node_modules/playwright \
     PLAYWRIGHT_BROWSERS_PATH=<ms-playwright> \
     node --test build/tests/test_title_duplicate_review_shortcut_browser.cjs
*/
const assert = require('node:assert/strict'), fs = require('node:fs'), path = require('node:path');
const { test } = require('node:test');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');
const { loadScriptManifest, findWorkspaceModule, manifestFiles } = require('../script_manifest.cjs');
const root = path.resolve(__dirname, '../..'), frontend = path.join(root, 'custom_frontend');
const manifest = loadScriptManifest(root);
const workspace = findWorkspaceModule(root, manifest);
const exportHelpers = manifestFiles(manifest, ['import_export_workspace.js'])[0];
/* The pending summary line reads its count templates from the progress
   dictionary, so the page needs it besides the import dictionaries. */
const locales = manifestFiles(manifest, ['import_review_locale.js', 'import_export_locale.js',
  'import_review_refined_locale.js', 'import_guide_locale.js', 'workflow_locale.js', 'interface_locale.js',
  'workflow-progress-locale.js']);

// The import busy overlay exactly as index.html ships it: role=dialog and
// aria-modal=true stay in the markup while the overlay is hidden.
const overlayTag = fs.readFileSync(path.join(frontend, 'index.html'), 'utf8')
  .match(/<div id="importBusyOverlay"[^>]*>/)[0];

async function boot(browser) {
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  const errors = [];
    const html = '<!doctype html><html lang="en"><head><meta charset="utf-8"><style>:root{--bg:#f4f8f7;--surface:#fff;--ink:#172b32;--muted:#60757c;--primary:#2f6f6a;--border:#d5e3e1;--danger:#ac573e}[hidden]{display:none!important}body{margin:0;font:16px system-ui}</style></head><body><div id="appMain" class="view"><section class="page rf-import-page"><div id="review"></div></section></div></body></html>';
    /* 需要裸 localStorage（延后暂存徽标来自 localStorage）：file:// 与 about:blank
       都不是安全上下文，改用具名 http 地址（不发起真实网络请求，全部 api 走桩）。 */
    await page.route('http://r10u2.test/**', route => route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: html }));
    await page.goto('http://r10u2.test/');
    await page.evaluate(() => {
      window.localeRows = []; window.localeIndex = 1;
      window.RFLang = { get: () => ['zh', 'en', 'fr', 'ru', 'es', 'ja', 'pt', 'de', 'sr', 'ko'][localeIndex], register: rows => localeRows.push(...rows) };
      window.T = (s, ...args) => { const row = localeRows.findLast(r => r[1] === s || r[0] === s); return (row?.[localeIndex] || row?.[1] || s).replace(/\{(\d+)\}/g, (_, i) => args[i] ?? '{' + i + '}'); };
      window.el = (tag, attrs = {}) => { const x = document.createElement(tag); for (const [k, v] of Object.entries(attrs)) { if (k === 'text') x.textContent = v; else if (k === 'onclick') x.onclick = v; else x.setAttribute(k, v); } return x; };
      window.S = { page: 'import', task: { task_id: 'fixture' }, user: { username: 'owner' } };
      window.taskApi = () => '/fixture'; window.scrQ = () => ''; window.renderImportReport = () => {};
      window.refreshProgress = () => new Promise(r => setTimeout(r, 5)); window.toast = () => {}; window.go = async () => true;
      window.version = 1; window.calls = [];
      window.WorkflowControls = { scope: () => 'fixture', settings: () => ({ can_manage: true }), version: () => version, acceptImportVersion: v => version = v, refresh: async () => {}, error: () => {}, errorText: e => e.message };
  
      // —— 数据：两条待启用记录（ready），一条依赖阻塞，一条本地暂存元数据，一个候选组 ——
      const record = (id, reason, extra = {}) => ({ record_id: id, state: 'staged', attention_reason: reason, filename: 'FictionEdu.ris', row_index: 1, article: { title: 'Record ' + id, doi: '' }, original: { title: 'Record ' + id }, ...extra });
      window.recordData = [
        record('readyA', 'ready', { article: { title: 'Ready Alpha', doi: '10.test/ra' } }),
        record('readyB', 'ready', { article: { title: 'Ready Beta', doi: '10.test/rb' } }),
        record('dep1', 'dependency', { related_batch_id: 'other-batch', article: { title: 'Blocked Record', doi: '' } }),
        record('local1', 'metadata', { metadata: { action: null, before: { title: 'Local Meta' }, incoming: { title: 'Incoming Meta' }, stale: false }, article: { title: 'Local Meta', doi: '' } }),
      ];
      // 101 个 DOI 一致的候选组：批量弹窗必然触发「前 100 项」如实提示。
      window.groupData = Array.from({ length: 101 }, (_, i) => ({
        review_id: 'g' + i, status: 'pending', kind: 'title', bulk_eligible: true, bulk_ineligible_reason: null,
        members: [0, 1].map(j => ({ ref_type: 'record', ref_id: 'g' + i + '-' + j,
          record: { record_id: 'g' + i + '-' + j, state: 'staged', article: { title: 'Group ' + i, doi: '10.1234/group-' + i } } })),
      }));
      // 任务级 legacy 组（真实形状：成员只有 RIS 字段，无 ref_type/record）
      window.legacyGroups = ['Legacy Same Title Pair', 'Next Legacy Pair'].map((title, index) => ({
        review_id: 'L' + (index + 1), status: 'pending', normalized_title: title,
        members: (index===0?['a','b','c','d','e']:['a','b']).map(key => ({ zotero_key: 'lg-' + index + key, title }))
      }));
      window.legacyFailure = false;
  
      window.counts = () => ({ attention: recordData.filter(r => r.attention_reason !== 'completed').length, completed: 0, ready: recordData.filter(r => r.attention_reason === 'ready').length, needs_review: recordData.filter(r => ['duplicate', 'metadata', 'dependency', 'waiting'].includes(r.attention_reason)).length });
      window.summary = () => ({ batch_id: 'fixture-batch', id: 'fixture-batch', created_at: '2026-10-25T23:57:00',
        files: [{ filename: 'FictionEdu.ris' }], raw_source_records: recordData.length + 21, can_manage: true,
        undo: { available: window.undoAvailable }, policy_version: version });
      window.undoAvailable = false;
      window.api = async (url, options = {}) => {
        calls.push({ url, method: options.method || 'GET' });
        if (options.method === 'POST') {
          await new Promise(r => setTimeout(r, 20));
          if (url.endsWith('/undo')) { undoAvailable = false; return { ...summary(), review_updates: { records: [], candidates: [] } }; }
          const id = decodeURIComponent(url.split('/').pop());
          if (url.includes('title-duplicate-reviews')) {
            if (legacyFailure) throw Error('Legacy save failed');
            const legacyGroup = legacyGroups.find(group => group.review_id === id);
            const {decision,member_keys,keeper_key}=options.body;
            legacyGroup.status = {reopen:'pending',merge_selected:'undecided'}[decision]||decision;
            for(const member of legacyGroup.members){
              if(decision==='reopen')delete member.review_keeper;
              if(member_keys?.includes(member.zotero_key))member.review_keeper=keeper_key;
            }
            return { undo_available: true };
          }
          undoAvailable = true;
          const group = groupData.find(g => g.review_id === id);
          if (group) {
            group.status = options.body.status || 'duplicate';
            group.bulk_eligible = ['pending', 'undecided'].includes(group.status);
            group.bulk_ineligible_reason = group.bulk_eligible ? null : 'status';
          }
          // 裁决后成员记录转入 ready（与后端 review_projection 同义），并把它们
          // 并入 recordData 供后续页签/计数渲染。
          const changed = [];
          for (const m of group ? group.members : []) {
            let row = recordData.find(r => r.record_id === m.ref_id);
            if (!row) {
              row = { record_id: m.ref_id, state: 'staged', attention_reason: 'ready', filename: 'FictionEdu.ris', article: m.record.article, original: m.record.article };
              recordData.push(row);
            }
            row.attention_reason = 'ready';
            changed.push(row);
          }
          version++;
          return { ...summary(), review_updates: { records: changed, candidates: group ? [group] : [], review_counts: counts() } };
        }
        if (url.includes('/import-history')) return { pending_import_records: 0 };
        if (url.includes('title-duplicate')) return { groups: legacyGroups, total: legacyGroups.length, undo_available: false };
        const u = new URL(url, 'http://fixture'), offset = Number(u.searchParams.get('offset') || 0);
        if (url.includes('/candidates')) return { candidates: groupData.slice(offset, offset + 20), total: groupData.length, view_total: groupData.length };
        return { ...summary(), review_counts: counts(), records: recordData.slice(offset, offset + 20), view_total: recordData.length };
      };
      localStorage.setItem('rf_import_deferred:fixture:fixture-batch', JSON.stringify(['record:local1']));
    });
    for (const file of locales) await page.addScriptTag({ path: path.join(frontend, file) });
    const ui = fs.readFileSync(path.join(frontend, exportHelpers), 'utf8');
    await page.addScriptTag({ content: ui.slice(0, ui.indexOf(' UI.tabs=')) + '})();' });
    await page.evaluate(() => { ImportExportWorkspace.reviewHost = document.getElementById('review'); ImportExportWorkspace.importPolicy = () => {}; ImportExportWorkspace.showImport = () => {}; });
    for (const file of ['import_review.css', 'import_export_workspace.css', 'import_review_refined.css']) await page.addStyleTag({ path: path.join(frontend, file) });
    for (const file of ['import_review_model.js', 'import_review_updates.js', 'import_review_loading.js', workspace]) await page.addScriptTag({ path: path.join(frontend, file) });
  await page.evaluate(() => WorkflowImports.open('fixture-batch'));
  await page.waitForSelector('#wf-import-review nav.tabs [role=tab]');
  return { page, errors };
}

const undoPosts = page => page.evaluate(() => calls.filter(call => call.method === 'POST' && call.url.endsWith('/title-duplicate-undo')).length);
const explanations = page => page.evaluate(() => [...document.querySelectorAll('[data-legacy-scope] .main-panel .card-actions button')].slice(0, 2).map(button => ({
  text: button.textContent.trim(), disabled: button.disabled, title: button.title,
  description: (document.getElementById(button.getAttribute('aria-describedby'))?.textContent || '').trim(),
  descriptionVisible: !!document.getElementById(button.getAttribute('aria-describedby'))?.getClientRects().length,
})));
// Check two members, pick the first as retained record and confirm the merge.
async function mergeFirstPair(page, keeper, remaining) {
  const checks = page.locator('.main-panel input[type=checkbox]');
  await checks.nth(0).check();
  await checks.nth(1).check();
  await page.locator('.main-panel select').selectOption(keeper);
  await page.getByRole('button', { name: 'Merge selected duplicates', exact: true }).click();
  await page.locator('dialog[open]').getByRole('button', { name: 'Merge selected duplicates', exact: true }).click();
  await page.waitForFunction(remaining => document.querySelectorAll('.main-panel input[type=checkbox]').length === remaining
    && document.querySelector('#wf-import-review .compact-tools button.undo')?.disabled === false, remaining, { timeout: 10000 });
}

test('shortcut undoes a task-level review step while a hidden modal overlay is in the DOM', async () => {
  const browser = await chromium.launch({ headless: true });
  const { page, errors } = await boot(browser);
  try {
    await page.locator('#wf-review-tab-taskDuplicate').click();
    await mergeFirstPair(page, 'lg-0a', 3);
    await page.evaluate(tag => document.body.insertAdjacentHTML('beforeend', tag), overlayTag);
    const overlay = await page.evaluate(() => { const node = document.getElementById('importBusyOverlay');
      return { hidden: node.hidden, role: node.getAttribute('role'), modal: node.getAttribute('aria-modal'), laidOut: node.getClientRects().length }; });
    assert.deepEqual(overlay, { hidden: true, role: 'dialog', modal: 'true', laidOut: 0 });

    const before = await undoPosts(page);
    await page.evaluate(() => document.activeElement?.blur?.());
    await page.keyboard.press('Control+z');
    await page.waitForFunction(count => calls.filter(call => call.method === 'POST' && call.url.endsWith('/title-duplicate-undo')).length === count + 1, before, { timeout: 5000 });
    await page.waitForTimeout(400);
    assert.equal(await undoPosts(page), before + 1, 'exactly one undo request for one key press');

    // Arm the shortcut again: a visible dialog and a focused input keep native undo.
    await page.waitForFunction(() => !document.querySelector('#wf-import-review').hasAttribute('aria-busy'), null, { timeout: 10000 });
    await mergeFirstPair(page, 'lg-0c', 1);
    const armed = await undoPosts(page);
    await page.locator('#wf-import-review .compact-files button').first().click();
    await page.locator('#wf-import-review dialog[open]').waitFor();
    await page.keyboard.press('Control+z');
    await page.waitForTimeout(500);
    assert.equal(await undoPosts(page), armed, 'no workspace undo while a dialog is open');
    await page.locator('#wf-import-review dialog[open] button').first().click();
    await page.locator('.main-panel input[type=checkbox]').first().focus();
    await page.keyboard.press('Control+z');
    await page.waitForTimeout(500);
    assert.equal(await undoPosts(page), armed, 'no workspace undo while an input has focus');
    assert.equal(await page.evaluate(() => document.getElementById('importBusyOverlay').hidden), true, 'the overlay itself stays hidden');
    assert.deepEqual(errors, [], 'no pageerror');
  } finally {
    await browser.close();
  }
});

test('primary actions explain themselves and the summary line counts task-level groups', async () => {
  const browser = await chromium.launch({ headless: true });
  const { page, errors } = await boot(browser);
  try {
    const summary = await page.locator('#wf-import-review .compact-progress').innerText();
    assert.match(summary, /Needs your review\s*\d+ items/, 'batch items keep their own count and unit: ' + summary);
    assert.match(summary, /Task-level duplicate checks \(outside this batch\)\s*2 groups/, 'pending task-level groups are listed with the tab count and unit: ' + summary);
    await page.locator('#wf-review-tab-taskDuplicate').click();

    const none = await explanations(page);
    assert.equal(none.length, 2);
    assert.match(none[0].text, /Merge selected duplicates/);
    assert.match(none[1].text, /keep (all|remaining records)/);
    for (const [index, button] of none.entries()) {
      assert.ok(button.title, 'button ' + index + ' carries a hover explanation');
      assert.ok(button.descriptionVisible && button.description, 'button ' + index + ' shows its explanation in the card');
      assert.equal(button.title, button.description, 'hover text and visible text agree');
    }
    assert.equal(none[0].disabled, true, 'merging needs two selected records and a retained record');
    assert.equal(none[1].disabled, false, 'keeping records separate never needs a selection');
    assert.match(none[0].description, /at least two records/i);

    await page.locator('.main-panel input[type=checkbox]').first().check();
    const one = await explanations(page);
    assert.equal(one[0].disabled, true);
    assert.match(one[0].description, /one more record/i);
    await page.locator('.main-panel input[type=checkbox]').nth(1).check();
    const two = await explanations(page);
    assert.equal(two[0].disabled, true, 'a retained record still has to be chosen');
    assert.match(two[0].description, /primary record/i);
    await page.locator('.main-panel select').selectOption('lg-0a');
    const ready = await explanations(page);
    assert.equal(ready[0].disabled, false);
    assert.match(ready[0].description, /stay on the record they were saved for/i);
    assert.equal(ready[1].disabled, false);
    // Keyboard focus reaches the explanation through aria-describedby.
    await page.locator('.main-panel .card-actions button').first().focus();
    assert.equal(await page.evaluate(() => document.activeElement.getAttribute('aria-describedby')), 'wf-dup-merge-help');
    assert.deepEqual(errors, [], 'no pageerror');
  } finally {
    await browser.close();
  }
});
