'use strict';
/* The flow figure of a task: layout and language can be chosen, and the preview,
   the downloads and the manuscript all show the same task, snapshot and counts.
   Real browser against a real isolated instance (desktop mode, synthetic tasks):

   - the reconciliation block previews the figure (compact by default), the
     extended layout lists each exclusion reason, the language follows the
     interface unless it is chosen; the preview opens large;
   - SVG, PNG and PDF downloads carry the chosen layout and language;
   - a frozen snapshot is drawn as frozen; after a switch of task the preview is
     the figure of the open task;
   - the manuscript panel has the same two options and its preview and Word file
     follow them;
   - Chinese, English and Arabic, at desk and phone widths. The Arabic interface
     lists the two figure languages and says that it gets the English figure.
   In the Chinese and in the English interface the downloaded PNG, PDF and Word
   files are kept next to the SVG of the same figure: the Python wrapper makes
   the same files directly with the server's own functions and compares.

   build/tests/test_prisma_figure_options_browser.py starts the instance and runs
   this file; on its own:
     REVIEWFLOW_FIGURE_URL=http://127.0.0.1:19443 \
     REVIEWFLOW_FIGURE_FILES=<dir for the downloads and screenshots> \
     node build/tests/prisma_figure_options_browser.cjs                */
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const zlib = require('node:zlib');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const BASE = (process.env.REVIEWFLOW_FIGURE_URL || '').replace(/\/$/, '');
const FILES = process.env.REVIEWFLOW_FIGURE_FILES || '';
/* A fresh password for every run; no usable credential is written down. */
const PASSWORD = crypto.randomBytes(18).toString('base64url');
/* Task names must be unique for an account, so each run adds its own mark. */
const RUN = crypto.randomBytes(3).toString('hex');
const NAME_A = 'Figure options: sought task ' + RUN;
const NAME_B = 'Figure options: studies task ' + RUN;
const DESK = { width: 1280, height: 800 };
const PHONE = { width: 390, height: 844 };
const BLOCK = '.rf-prisma-reconciliation';
const LAYOUT = `${BLOCK} .rf-prisma-figure-options label:nth-child(1) select`;
const LANGUAGE = `${BLOCK} .rf-prisma-figure-options label:nth-child(2) select`;
const PANEL = '#rfManuscriptPanel';
const PNG_SIGNATURE = '\x89PNG\r\n\x1a\n';
const TEXT = {
  'zh-CN': {
    preview: '流程图预览', compact: '紧凑版式', extended: '扩展版式', chinese: '中文',
    current: '当前纳入集合', snapshot: '冻结版本',
    compactHint: '四个框：识别、初筛、全文评估、纳入。',
    extendedHint: '按来源分列，并列出排除理由与数量、未取得全文数。',
    generate: '生成并下载', markdown: 'Markdown 预览', layout: '流程图版式', language: '流程图语言',
  },
  en: { preview: 'Diagram preview', compact: 'Compact' },
};
if (!BASE) {
  console.error('REVIEWFLOW_FIGURE_URL is missing (the address of the isolated instance)');
  process.exit(2);
}
let checks = 0;
const failures = [];

async function check(name, run) {
  try {
    await run();
    checks += 1;
    console.log('PASS', name);
  } catch (error) {
    failures.push({ name, message: (error && error.stack) || String(error) });
    console.log('FAIL', name);
    console.log(String((error && error.stack) || error).split('\n').slice(0, 10).join('\n'));
  }
}

/* ---------- preparation through the API ---------- */

async function call(route, { method = 'GET', token, body, headers = {} } = {}) {
  const init = { method, headers: { ...headers } };
  if (token) init.headers.Authorization = 'Bearer ' + token;
  if (body instanceof FormData) init.body = body;
  else if (body !== undefined) { init.headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(body); }
  const response = await fetch(BASE + route, init);
  const text = await response.text();
  let data;
  try { data = JSON.parse(text); } catch { data = text; }
  return { status: response.status, data, text };
}

async function ok(route, options) {
  const result = await call(route, options);
  if (result.status < 200 || result.status >= 300) {
    throw new Error(`${options?.method || 'GET'} ${route} -> ${result.status}: ${result.text.slice(0, 300)}`);
  }
  return result.data;
}

function ris(titles) {
  return titles.map((title, position) =>
    ['TY  - JOUR', `ID  - figopt-${position}`, `TI  - ${title}`, 'AU  - Synthetic, Author',
     'PY  - 2024', `DO  - 10.9999/figopt.${position + 1}`, 'ER  - ', ''].join('\n')).join('\n');
}

/* One synthetic task with a frozen snapshot. ``plan``: records, screeningExcluded,
   notRetrieved (the last report sought), included, excludedFulltext. The first two
   included reports belong to one study, every other one to a study of its own. */
async function seedTask(token, name, plan) {
  const titles = Array.from({ length: plan.records }, (_, index) => `${name} report ${String(index + 1).padStart(2, '0')}`);
  const task = await ok('/api/tasks', { method: 'POST', token, body: { name } });
  const base = '/api/tasks/' + task.task_id;
  const form = new FormData();
  form.append('file', new Blob([ris(titles)], { type: 'text/plain' }), 'search.ris');
  await ok(base + '/import', { method: 'POST', token, body: form });
  let keyOf = new Map();
  const deadline = Date.now() + 20000;
  while (Date.now() < deadline) {
    const articles = (await ok(base + '/articles', { token })).articles || [];
    keyOf = new Map(articles.map(article => [article.title, article.zotero_key]));
    if (keyOf.size >= plan.records) break;
    await new Promise(resolve => setTimeout(resolve, 200));
  }
  if (keyOf.size < plan.records) throw new Error(`only ${keyOf.size} of ${plan.records} reports were imported`);
  const settings = await ok(base + '/workflow-settings', { token });
  const source = settings.sources.find(item => item.name === 'search.ris');
  await ok(base + '/sources/' + source.id, { method: 'PUT', token, body: {
    name: 'search.ris', active: true, source_type: 'database', expected_version: settings.version } });
  /* Every recorded change raises the version of the workflow settings, so each
     decision reads the current one first. */
  const decide = async (route, key, decision, reason) => ok(base + route, { method: 'POST', token, body: {
    zotero_key: key, decision, reason, notes: '', tags: null,
    expected_policy_version: (await ok(base + '/workflow-settings', { token })).version } });
  const keys = titles.map(title => keyOf.get(title));
  const sought = keys.slice(plan.screeningExcluded);
  for (const key of keys.slice(0, plan.screeningExcluded)) await decide('/decisions', key, 'exclude', 'out of scope');
  for (const key of sought) await decide('/decisions', key, 'include', '');
  const record = async (key, status) => {
    const preview = await ok(base + '/review-corrections/preview', { method: 'POST', token, body: {
      kind: 'set_retrieval', scope: { report_id: key },
      options: { status, attempt_date: null, evidence: 'synthetic' } } });
    if (!preview.can_commit) throw new Error('the retrieval record cannot be committed: ' + JSON.stringify(preview).slice(0, 300));
    await ok(base + '/review-corrections/commit', { method: 'POST', token,
      headers: { 'Idempotency-Key': crypto.randomBytes(12).toString('hex') },
      body: { preview_id: preview.preview_id, context_version: preview.context_version } });
  };
  const missing = plan.notRetrieved ? sought[sought.length - 1] : null;
  for (const key of sought) await record(key, key === missing ? 'not_retrieved' : 'retrieved');
  const included = sought.slice(0, plan.included);
  const excludedFulltext = sought.slice(plan.included, plan.included + plan.excludedFulltext);
  for (const key of included) await decide('/stage2/decisions', key, 'include', '');
  for (const [index, key] of excludedFulltext.entries()) {
    await decide('/stage2/decisions', key, 'exclude', index % 2 ? 'wrong population' : 'wrong study design');
  }
  await ok(base + '/analysis/studies', { method: 'POST', token, body: { id: 'S-1', label: 'Study one', reports: included.slice(0, 2) } });
  for (const [index, key] of included.slice(2).entries()) {
    await ok(base + '/analysis/studies', { method: 'POST', token, body: { id: 'S-' + (index + 2), label: 'Study ' + (index + 2), reports: [key] } });
  }
  const capabilities = await ok(base + '/review-corrections/capabilities', { token });
  const frozen = await ok(base + '/prisma-metrics/snapshots', { method: 'POST', token,
    headers: { 'Idempotency-Key': crypto.randomBytes(12).toString('hex') },
    body: { context_version: capabilities.context_version, mode: 'reviewer', manual_cells: [] } });
  if (!frozen.snapshot_id) throw new Error('the snapshot has no ID: ' + JSON.stringify(frozen).slice(0, 300));
  return { taskId: task.task_id, name, snapshotId: frozen.snapshot_id };
}

/* ---------- the browser ---------- */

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
  throw new Error(`waited in vain for ${label}: ${JSON.stringify(last)}`);
}

async function nav(page, destination, { timeout = 20000 } = {}) {
  const deadline = Date.now() + timeout;
  let last = null;
  while (Date.now() < deadline) {
    last = await page.evaluate(target => go(target), destination);
    if (last === true) {
      const visible = await waitFor(page, section => {
        const node = document.querySelector(`section.page[data-p="${section}"]`);
        return !!(node && node.classList.contains('on'));
      }, `the visible page ${destination}`, { timeout: 5000, arg: destination }).catch(() => null);
      if (visible) return;
    }
    await page.waitForTimeout(200);
  }
  throw new Error(`could not open the page ${destination} (go() returned ${JSON.stringify(last)})`);
}

/* A user waits for the application to finish loading before acting; the test does
   the same (no request for a moment), so that it does not run ahead of the start-up. */
async function settle(page) {
  let lastRequest = Date.now();
  page.on('request', () => { lastRequest = Date.now(); });
  const deadline = Date.now() + 15000;
  while (Date.now() < deadline && Date.now() - lastRequest < 1000) await page.waitForTimeout(100);
}

async function openWorkspace(browser, token, language, viewport) {
  const context = await browser.newContext({ viewport, locale: language, acceptDownloads: true,
    extraHTTPHeaders: { 'Accept-Language': language } });
  const page = await context.newPage();
  page.scriptErrors = [];
  page.on('pageerror', error => page.scriptErrors.push(error.message));
  await page.addInitScript(([sessionToken, code]) => {
    sessionStorage.setItem('rf_token', sessionToken);
    localStorage.setItem('rf_lang', code);
  }, [token, language]);
  await page.goto(BASE + '/#workspace/home', { waitUntil: 'domcontentloaded' });
  await waitFor(page, () => typeof S !== 'undefined' && S.user && Array.isArray(S.tasks) && S.tasks.length,
    'the list of tasks', { timeout: 60000 });
  await settle(page);
  return page;
}

async function switchTask(page, taskId) {
  await waitFor(page, id => document.getElementById('taskSel')?.querySelector(`option[value="${id}"]`) !== null,
    'the task in the selector', { arg: taskId });
  await page.evaluate(id => {
    const select = document.getElementById('taskSel');
    select.value = id;
    select.dispatchEvent(new Event('change', { bubbles: true }));
  }, taskId);
  await waitFor(page, id => typeof S !== 'undefined' && S.task && S.task.task_id === id, 'the selected task', { arg: taskId });
}

const toPrisma = async (page, taskId) => { await switchTask(page, taskId); await nav(page, 'prisma'); };

/* The block has two button rows whatever the interface language: the first one
   holds the buttons that load the counts, the second one the downloads. */
async function loadCounts(page) {
  await page.evaluate(() => document.querySelector('.rf-prisma-reconciliation > .rf-prisma-actions button').click());
  return waitFor(page, () => document.querySelector('.rf-prisma-figure-open:not([hidden])') ? true : null, 'the figure preview');
}
async function openSnapshot(page, snapshotId) {
  await page.evaluate(id => {
    const row = document.querySelector('.rf-prisma-reconciliation > .rf-prisma-actions');
    row.querySelector('input').value = id;
    row.querySelectorAll('button')[1].click();
  }, snapshotId);
}
async function downloadFigure(page, label, name) {
  const waiting = page.waitForEvent('download', { timeout: 30000 });
  await page.evaluate(text => {
    const button = [...document.querySelectorAll('.rf-prisma-reconciliation .rf-prisma-actions[role="group"] button')]
      .find(node => node.textContent.trim() === text);
    if (!button) throw new Error('no download button reading ' + text);
    button.click();
  }, label);
  const file = await waiting;
  const target = path.join(FILES, name);
  await file.saveAs(target);
  return { name: file.suggestedFilename(), bytes: fs.readFileSync(target) };
}

/* The preview is the SVG itself in a data address; its metadata element says
   which task, snapshot, layout and language it was drawn for. */
const DECODE_PREVIEW = `(() => {
  const image = document.querySelector('.rf-prisma-figure');
  if (!image || !image.src.startsWith('data:image/svg+xml')) return null;
  const svg = decodeURIComponent(image.src.slice(image.src.indexOf(',') + 1));
  const match = /<metadata id="reviewflow-figure">([\\s\\S]*?)<\\/metadata>/.exec(svg);
  if (!match) return null;
  return { svg, meta: JSON.parse(match[1].replaceAll('&quot;', '"')),
    width: Number(/<svg[^>]*\\swidth="(\\d+)"/.exec(svg)[1]) };
})()`;
const readPreview = page => page.evaluate(DECODE_PREVIEW);
/* Wait until the preview is a figure of the given width drawn for the given facts. */
const previewIs = (page, expected) => waitFor(page, `(() => {
  const state = ${DECODE_PREVIEW};
  if (!state) return null;
  const wanted = ${JSON.stringify(expected)};
  return (wanted.width === state.width && Object.entries(wanted.meta || {}).every(([key, value]) => state.meta[key] === value))
    ? state : null;
})()`, `a figure ${JSON.stringify(expected)}`, { timeout: 30000 });

const textsOf = svg => [...svg.matchAll(/>([^<>]+)<\/text>/g)].map(match => match[1]);
const missingTexts = (svg, expected) => {
  const texts = textsOf(svg);
  return expected.filter(item => !texts.includes(item));
};
const stateOf = page => page.evaluate(selector => ({
  caption: (document.querySelector('.rf-prisma-figure-note')?.textContent || '').replace(/\s+/g, ' ').trim(),
  hints: [...document.querySelectorAll('.rf-prisma-figure-hint')].filter(node => !node.hidden).map(node => node.textContent.trim()),
  options: [...document.querySelectorAll('.rf-prisma-figure-options label')].map(label => ({
    name: label.querySelector('span').textContent.trim(),
    choices: [...label.querySelectorAll('option')].map(option => option.textContent.trim()) })),
  status: (document.querySelector(selector + ' > .hint[role="status"]')?.textContent || '').trim(),
}), BLOCK);

const pngSize = bytes => {
  if (bytes.subarray(0, 8).toString('latin1') !== PNG_SIGNATURE) throw new Error('not a PNG');
  return { width: bytes.readUInt32BE(16), height: bytes.readUInt32BE(20) };
};
/* The files inside a Word document (a zip archive written entry by entry). */
function zipEntries(bytes) {
  const entries = new Map();
  let at = 0;
  while (at + 30 <= bytes.length && bytes.readUInt32LE(at) === 0x04034b50) {
    const method = bytes.readUInt16LE(at + 8), size = bytes.readUInt32LE(at + 18);
    const nameLength = bytes.readUInt16LE(at + 26), extraLength = bytes.readUInt16LE(at + 28);
    const name = bytes.subarray(at + 30, at + 30 + nameLength).toString('utf8');
    const start = at + 30 + nameLength + extraLength;
    const data = bytes.subarray(start, start + size);
    if (!name.endsWith('/')) entries.set(name, method === 8 ? zlib.inflateRawSync(data) : data);
    at = start + size;
  }
  return entries;
}

async function shot(page, name) {
  if (!FILES) return;
  await page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 12000 }).catch(() => {});
  await page.screenshot({ path: path.join(FILES, name + '.png'), fullPage: false });
}

async function openLarge(page) {
  await page.evaluate(() => document.querySelector('.rf-prisma-figure-open').click());
  await page.waitForSelector('dialog.rf-prisma-figure-dialog[open]', { timeout: 10000 });
  return page.evaluate(() => {
    const dialog = document.querySelector('dialog.rf-prisma-figure-dialog');
    const box = dialog.querySelector('.rf-prisma-figure-large').getBoundingClientRect();
    return { overflow: dialog.scrollWidth - dialog.clientWidth,
      inside: box.left >= 0 && box.right <= window.innerWidth && box.top >= 0 && box.bottom <= window.innerHeight,
      caption: dialog.querySelector('.hint').textContent.trim() };
  });
}
const closeLarge = page => page.evaluate(() => document.querySelector('dialog.rf-prisma-figure-dialog button').click());

/* The figure inside the Markdown preview of the manuscript panel, by width. */
const MANUSCRIPT_FIGURE = width => `(() => {
  for (const image of document.querySelectorAll('.rf-ms-preview img[src^="data:image/svg+xml;base64,"]')) {
    const bytes = Uint8Array.from(atob(image.src.slice(image.src.indexOf(',') + 1)), char => char.charCodeAt(0));
    const svg = new TextDecoder().decode(bytes);
    if (svg.includes('width="${width}"')) return svg;
  }
  return null;
})()`;
const clickPanel = (page, label) => page.evaluate(name => {
  const button = [...document.querySelectorAll('#rfManuscriptPanel button')].find(node => node.textContent.trim() === name);
  if (!button) throw new Error('no button reading ' + name);
  button.click();
}, label);

(async () => {
  if (FILES) fs.mkdirSync(FILES, { recursive: true });
  const account = await ok('/api/auth/register', { method: 'POST', body: {
    username: 'figopt' + crypto.randomBytes(4).toString('hex'), password: PASSWORD } });
  const token = account.token;
  /* Task A: 16 records, 3 excluded at screening, 13 sought, 1 not retrieved, 12 assessed,
     6 included reports of 5 studies, 6 excluded at full text.
     Task B: 12 records, all sought and retrieved, 12 assessed, 9 included reports of 8 studies. */
  const sought = await seedTask(token, NAME_A, { records: 16, screeningExcluded: 3, notRetrieved: true, included: 6, excludedFulltext: 6 });
  const studies = await seedTask(token, NAME_B, { records: 12, screeningExcluded: 0, notRetrieved: false, included: 9, excludedFulltext: 3 });
  const browser = await chromium.launch();

  /* ---------- Chinese, desk width ---------- */
  {
    const page = await openWorkspace(browser, token, 'zh-CN', DESK);
    const text = TEXT['zh-CN'];
    await check('zh desk: while the figure loads, and when it cannot be made, no empty frame of the preview stays on the page', async () => {
      await toPrisma(page, sought.taskId);
      const frame = page.locator('.rf-prisma-figure-open');
      const note = () => page.evaluate(() => document.querySelector('.rf-prisma-figure-note')?.textContent || '');
      /* The request of the figure is held back: the page says that it loads, and nothing of the
         frame is to be seen (seen or not seen as a visitor would, never the attribute alone). */
      let release = null;
      await page.route('**/figures/prisma-flow?*', route => new Promise(resolve => {
        release = () => resolve(route.continue().catch(() => {}));
      }));
      await page.evaluate(() => document.querySelector('.rf-prisma-reconciliation > .rf-prisma-actions button').click());
      await waitFor(page, () => /正在载入/.test(document.querySelector('.rf-prisma-figure-note')?.textContent || ''), 'the sentence of loading');
      if (!/正在载入/.test(await note())) throw new Error(await note());
      if (await frame.isVisible()) throw new Error('the empty frame of the preview is on the page while the figure loads');
      const box = await frame.evaluate(node => { const rect = node.getBoundingClientRect(); return [rect.width, rect.height]; });
      if (box[0] !== 0 || box[1] !== 0) throw new Error('the frame holds a place while the figure loads: ' + box.join('x'));
      release();
      await waitFor(page, () => document.querySelector('.rf-prisma-figure-open:not([hidden])') ? true : null, 'the figure preview');
      await page.unroute('**/figures/prisma-flow?*');
      if (!(await frame.isVisible())) throw new Error('the frame is on the page once the figure is in');
      /* A figure that cannot be made: the page says so, and again no frame is to be seen. */
      await page.route('**/figures/prisma-flow?*', route => route.fulfill({ status: 500, body: 'the figure cannot be made now' }));
      await page.evaluate(() => document.querySelector('.rf-prisma-figure-options select').dispatchEvent(new Event('change', { bubbles: true })));
      await waitFor(page, () => !/正在载入/.test(document.querySelector('.rf-prisma-figure-note')?.textContent || ''), 'the sentence of the failure');
      if (!/失败|错误|无法|500/.test(await note())) throw new Error(await note());
      if (await frame.isVisible()) throw new Error('the empty frame of the preview is on the page after the figure failed');
      await page.unroute('**/figures/prisma-flow?*');
      /* The preview is asked for again and comes back, as it does for a visitor who changes an option. */
      await page.evaluate(() => document.querySelector('.rf-prisma-figure-options select').dispatchEvent(new Event('change', { bubbles: true })));
      await waitFor(page, () => document.querySelector('.rf-prisma-figure-open:not([hidden])') ? true : null, 'the figure preview');
    });
    await check('zh desk: the reconciliation block previews the compact figure of this task in the interface language', async () => {
      await toPrisma(page, sought.taskId);
      await loadCounts(page);
      const { meta } = await previewIs(page, { width: 800, meta: { task_id: sought.taskId, layout: 'compact', language: 'zh-CN' } });
      if (meta.snapshot_id !== sought.snapshotId) throw new Error(JSON.stringify(meta));
      const state = await stateOf(page);
      if (!state.caption.startsWith(`${text.preview} · ${text.compact} · ${text.chinese} · ${text.current}`)) throw new Error(state.caption);
      if (state.hints.join('|') !== text.compactHint) throw new Error(JSON.stringify(state.hints));
      if (state.options[1].choices.join('|') !== `跟随界面语言|English|${text.chinese}`) throw new Error(JSON.stringify(state.options));
      await shot(page, 'zh-desk-compact');
    });
    await check('zh desk: the extended layout lists every exclusion reason and the reports not retrieved', async () => {
      await page.selectOption(LAYOUT, 'extended');
      const { svg } = await previewIs(page, { width: 1040, meta: { layout: 'extended' } });
      const missing = missingTexts(svg, ['n = 13', 'n = 1', 'n = 12', 'out of scope: n = 3', 'wrong study design: n = 3',
        'wrong population: n = 3', 'n = 6', 'n = 5']);
      if (missing.length) throw new Error('missing ' + missing.join(', ') + ' in ' + JSON.stringify(textsOf(svg)));
      if ((await stateOf(page)).hints.join('|') !== text.extendedHint) throw new Error(JSON.stringify((await stateOf(page)).hints));
      await page.evaluate(() => document.querySelector('.rf-prisma-figure-options').scrollIntoView({ block: 'start' }));
      await shot(page, 'zh-desk-extended-small');
    });
    await check('zh desk: selecting the small figure opens it large and the close button closes it', async () => {
      const large = await openLarge(page);
      if (!(large.inside && large.overflow <= 1 && large.caption.includes(text.extended))) throw new Error(JSON.stringify(large));
      await shot(page, 'zh-desk-extended-large');
      await closeLarge(page);
      await waitFor(page, () => !document.querySelector('dialog.rf-prisma-figure-dialog[open]'), 'the closed large figure');
    });
    await check('zh desk: English is an explicit choice and the extended figure stays extended', async () => {
      await page.selectOption(LANGUAGE, 'en');
      const { svg, meta } = await previewIs(page, { width: 1040, meta: { language: 'en', layout: 'extended' } });
      const missing = missingTexts(svg, ['Reports sought for retrieval', 'n = 13', 'Reports not retrieved', 'n = 1']);
      if (missing.length) throw new Error('missing ' + missing.join(', '));
      if (!(await stateOf(page)).caption.includes(` · ${text.extended} · English · `)) throw new Error((await stateOf(page)).caption);
      await openLarge(page);
      await shot(page, 'extended-english-large');
      await closeLarge(page);
    });
    await check('zh desk: SVG, PNG and PDF downloads carry the chosen layout and language', async () => {
      const svg = await downloadFigure(page, 'SVG', 'extended-en.svg');
      if (svg.name !== 'prisma-flow.extended.svg') throw new Error(svg.name);
      const meta = JSON.parse(/<metadata id="reviewflow-figure">([\s\S]*?)<\/metadata>/.exec(svg.bytes.toString('utf8'))[1].replaceAll('&quot;', '"'));
      if (meta.layout !== 'extended' || meta.language !== 'en' || meta.task_id !== sought.taskId) throw new Error(JSON.stringify(meta));
      const png = await downloadFigure(page, 'PNG', 'extended-en.png');
      if (png.name !== 'prisma-flow.extended.png' || pngSize(png.bytes).width !== 1560) throw new Error(png.name + ' ' + JSON.stringify(pngSize(png.bytes)));
      const pdf = await downloadFigure(page, 'PDF', 'extended-en.pdf');
      if (pdf.name !== 'prisma-flow.extended.pdf' || !pdf.bytes.subarray(0, 8).toString('latin1').startsWith('%PDF-1.')) throw new Error(pdf.name);
      await page.selectOption(LAYOUT, 'compact');
      await page.selectOption(LANGUAGE, 'zh-CN');
      await previewIs(page, { width: 800, meta: { layout: 'compact', language: 'zh-CN' } });
      const compact = await downloadFigure(page, 'SVG', 'compact-zh.svg');
      if (compact.name !== 'prisma-flow.zh-CN.svg') throw new Error(compact.name);
      const status = (await stateOf(page)).status;
      if (!status.endsWith(` · ${text.compact} · ${text.chinese}`)) throw new Error(status);
    });
    await check('zh desk: a frozen snapshot is previewed and named as that snapshot', async () => {
      await openSnapshot(page, sought.snapshotId);
      await waitFor(page, id => (document.querySelector('.rf-prisma-figure-note')?.textContent || '').includes(id),
        'the caption of the frozen snapshot', { arg: sought.snapshotId });
      const { meta } = await previewIs(page, { width: 800, meta: { snapshot_id: sought.snapshotId } });
      if (meta.layout !== 'compact' || meta.review_status !== 'current') throw new Error(JSON.stringify(meta));
      const caption = (await stateOf(page)).caption;
      if (!caption.includes(`${text.snapshot} · ${sought.snapshotId}`) || caption.includes(text.current)) throw new Error(caption);
    });
    await check('zh desk: after a switch of task the preview is the figure of the open task', async () => {
      await switchTask(page, studies.taskId);
      await waitFor(page, () => !document.querySelector('.rf-prisma-figure-open'), 'the emptied block');
      await loadCounts(page);
      const { meta } = await previewIs(page, { width: 800, meta: { task_id: studies.taskId } });
      if (meta.task_id !== studies.taskId) throw new Error(JSON.stringify(meta));
      await page.selectOption(LAYOUT, 'extended');
      const { svg } = await previewIs(page, { width: 1040, meta: { task_id: studies.taskId, layout: 'extended' } });
      const missing = missingTexts(svg, ['n = 12', 'n = 9', 'n = 8']);
      if (missing.length) throw new Error('missing ' + missing.join(', ') + ' in ' + JSON.stringify(textsOf(svg)));
      await openLarge(page);
      await shot(page, 'studies-extended-large');
      await closeLarge(page);
    });
    await check('zh desk: no script error on the way', async () => {
      if (page.scriptErrors.length) throw new Error(JSON.stringify(page.scriptErrors));
      /* Nothing may stay open behind the test: not the large figure, and not the
         prompt about unsaved changes (it has its own known start-up race). */
      const stray = await page.evaluate(() => !!document.querySelector('dialog.wf-dirty-dialog[open], dialog.rf-prisma-figure-dialog[open]'));
      if (stray) throw new Error('a dialog stayed open');
    });
    await page.context().close();
  }

  /* ---------- the manuscript panel (Chinese, desk width) ---------- */
  {
    const page = await openWorkspace(browser, token, 'zh-CN', DESK);
    const text = TEXT['zh-CN'];
    const layoutSelect = `${PANEL} select[aria-label="${text.layout}"]`;
    const languageSelect = `${PANEL} select[aria-label="${text.language}"]`;
    await check('zh manuscript: the panel has the two figure options and its preview follows them', async () => {
      await switchTask(page, sought.taskId);
      await nav(page, 'analysis');
      /* The analysis page shows one tool at a time; the manuscript is one of them. */
      await page.evaluate(() => document.querySelector('[data-an-view="rfManuscriptPanel"]').click());
      await page.waitForSelector(PANEL, { state: 'visible', timeout: 20000 });
      const options = await page.evaluate(selector => [...document.querySelectorAll(selector)].map(select => ({
        value: select.value, choices: [...select.options].map(option => option.textContent.trim()) })), `${layoutSelect}, ${languageSelect}`);
      if (options.length !== 2 || options[0].value !== 'compact' || options[1].value !== '') throw new Error(JSON.stringify(options));
      await clickPanel(page, text.markdown);
      /* The manuscript is written in English, so its figure is English unless asked otherwise. */
      await waitFor(page, MANUSCRIPT_FIGURE(800), 'the compact figure in the manuscript preview', { timeout: 60000 });
      await page.selectOption(layoutSelect, 'extended');
      await page.selectOption(languageSelect, 'zh-CN');
      await page.evaluate(() => document.querySelector('#rfManuscriptPanel .rf-ms-controls').scrollIntoView({ block: 'center' }));
      await shot(page, 'zh-manuscript-panel-options');
      await clickPanel(page, text.markdown);
      const svg = await waitFor(page, MANUSCRIPT_FIGURE(1040), 'the extended Chinese figure in the manuscript preview', { timeout: 60000 });
      const missing = missingTexts(svg, ['n = 13', 'n = 1']);
      if (missing.length || !textsOf(svg).some(value => /[\u4e00-\u9fff]/.test(value))) throw new Error(JSON.stringify(textsOf(svg).slice(0, 6)));
      const status = await page.evaluate(() => document.querySelector('#rfManuscriptPanel .rf-ms-status').textContent.trim());
      if (!status.includes(`流程图：${text.extended} · ${text.chinese}`)) throw new Error(status);
      await page.evaluate(selector => {
        for (const image of document.querySelectorAll(selector)) {
          if (atob(image.src.slice(image.src.indexOf(',') + 1)).includes('width="1040"')) { image.scrollIntoView({ block: 'center' }); return; }
        }
      }, '.rf-ms-preview img[src^="data:image/svg+xml;base64,"]');
      await shot(page, 'zh-manuscript-preview-figure');
      /* The figure as the server wrote it into the manuscript, for the comparison
         the Python wrapper makes with the Word file. */
      if (FILES) fs.writeFileSync(path.join(FILES, 'manuscript-extended-zh.svg'), svg);
    });
    await check('zh manuscript: the Word file carries the chosen figure', async () => {
      const waiting = page.waitForEvent('download', { timeout: 60000 });
      await clickPanel(page, text.generate);
      const file = await waiting;
      const target = path.join(FILES, 'manuscript-extended-zh.docx');
      await file.saveAs(target);
      if (!file.suggestedFilename().endsWith('-manuscript.docx')) throw new Error(file.suggestedFilename());
      const media = [...zipEntries(fs.readFileSync(target))].filter(([name]) => name.startsWith('word/media/'));
      const figures = media.filter(([, bytes]) => bytes.subarray(0, 8).toString('latin1') === PNG_SIGNATURE)
        .map(([name, bytes]) => ({ name, ...pngSize(bytes) }));
      const figure = figures.find(item => item.width === 1560 && item.height > 1100);
      if (!figure) throw new Error(JSON.stringify(figures));
      fs.writeFileSync(path.join(FILES, 'manuscript-extended-zh.figure.png'), media.find(([name]) => name === figure.name)[1]);
    });
    await check('zh manuscript: no script error on the way', async () => {
      if (page.scriptErrors.length) throw new Error(JSON.stringify(page.scriptErrors));
      /* Nothing may stay open behind the test: not the large figure, and not the
         prompt about unsaved changes (it has its own known start-up race). */
      const stray = await page.evaluate(() => !!document.querySelector('dialog.wf-dirty-dialog[open], dialog.rf-prisma-figure-dialog[open]'));
      if (stray) throw new Error('a dialog stayed open');
    });
    await page.context().close();
  }

  /* ---------- English and Arabic, desk width ---------- */
  for (const language of ['en', 'ar']) {
    const page = await openWorkspace(browser, token, language, DESK);
    await check(`${language} desk: the options and the preview follow the interface language`, async () => {
      await toPrisma(page, sought.taskId);
      await loadCounts(page);
      const { meta } = await previewIs(page, { width: 800, meta: { language: 'en', layout: 'compact' } });
      if (meta.task_id !== sought.taskId) throw new Error(JSON.stringify(meta));
      const state = await stateOf(page);
      if (state.options[0].choices.length !== 2 || state.options[1].choices.length !== 3) throw new Error(JSON.stringify(state.options));
      if (language === 'en') {
        if (state.hints.length !== 1 || !state.caption.includes(`${TEXT.en.preview} · ${TEXT.en.compact} · English`)) throw new Error(JSON.stringify(state));
      } else {
        /* The Arabic interface has no figure of its own: it lists the two languages and says so. */
        if (state.hints.length !== 2 || !state.hints[1].includes('بالإنجليزية')) throw new Error(JSON.stringify(state.hints));
        if (!state.options[1].choices.some(choice => /[A-Za-z]/.test(choice))) throw new Error(JSON.stringify(state.options));
      }
      await page.evaluate(() => document.querySelector('.rf-prisma-figure-options').scrollIntoView({ block: 'start' }));
      await shot(page, `${language}-desk-compact`);
    });
    if (language === 'en') {
      /* The English interface downloads the same three kinds of file; the Python
         wrapper compares them with what the server makes directly. */
      await check('en desk: SVG, PNG and PDF downloads are kept next to their figure', async () => {
        await downloadFigure(page, 'SVG', 'en-ui-compact-en.svg');
        const png = await downloadFigure(page, 'PNG', 'en-ui-compact-en.png');
        const pdf = await downloadFigure(page, 'PDF', 'en-ui-compact-en.pdf');
        if (pngSize(png.bytes).width !== 1560) throw new Error(png.name + ' ' + JSON.stringify(pngSize(png.bytes)));
        if (!pdf.bytes.subarray(0, 8).toString('latin1').startsWith('%PDF-1.')) throw new Error(pdf.name);
      });
      const layoutSelect = `${PANEL} select[aria-label="Flow diagram layout"]`;
      const languageSelect = `${PANEL} select[aria-label="Flow diagram language"]`;
      await check('en manuscript: the Word file is kept next to its figure', async () => {
        await nav(page, 'analysis');
        await page.evaluate(() => document.querySelector('[data-an-view="rfManuscriptPanel"]').click());
        await page.waitForSelector(PANEL, { state: 'visible', timeout: 20000 });
        await page.selectOption(layoutSelect, 'extended');
        await page.selectOption(languageSelect, 'zh-CN');
        await clickPanel(page, 'Markdown preview');
        const svg = await waitFor(page, MANUSCRIPT_FIGURE(1040), 'the extended Chinese figure in the manuscript preview', { timeout: 60000 });
        if (FILES) fs.writeFileSync(path.join(FILES, 'en-ui-manuscript-extended-zh.svg'), svg);
        const waiting = page.waitForEvent('download', { timeout: 60000 });
        await clickPanel(page, 'Generate and download');
        const file = await waiting;
        const target = path.join(FILES, 'en-ui-manuscript-extended-zh.docx');
        await file.saveAs(target);
        if (!file.suggestedFilename().endsWith('-manuscript.docx')) throw new Error(file.suggestedFilename());
        const media = [...zipEntries(fs.readFileSync(target))].filter(([name]) => name.startsWith('word/media/'));
        const figures = media.filter(([, bytes]) => bytes.subarray(0, 8).toString('latin1') === PNG_SIGNATURE)
          .map(([name, bytes]) => ({ name, ...pngSize(bytes) }));
        const figure = figures.find(item => item.width === 1560 && item.height > 1100);
        if (!figure) throw new Error(JSON.stringify(figures));
        fs.writeFileSync(path.join(FILES, 'en-ui-manuscript-extended-zh.figure.png'), media.find(([name]) => name === figure.name)[1]);
      });
    }
    await check(`${language} desk: no script error on the way`, async () => {
      if (page.scriptErrors.length) throw new Error(JSON.stringify(page.scriptErrors));
      /* Nothing may stay open behind the test: not the large figure, and not the
         prompt about unsaved changes (it has its own known start-up race). */
      const stray = await page.evaluate(() => !!document.querySelector('dialog.wf-dirty-dialog[open], dialog.rf-prisma-figure-dialog[open]'));
      if (stray) throw new Error('a dialog stayed open');
    });
    await page.context().close();
  }

  /* ---------- phone width ---------- */
  {
    const page = await openWorkspace(browser, token, 'zh-CN', PHONE);
    await check('zh-CN phone: the options, the preview and the large figure fit the screen', async () => {
      await toPrisma(page, sought.taskId);
      await loadCounts(page);
      await page.selectOption(LAYOUT, 'extended');
      await previewIs(page, { width: 1040, meta: { layout: 'extended' } });
      const fits = await page.evaluate(() => {
        const preview = document.querySelector('.rf-prisma-figure-open').getBoundingClientRect();
        const boxes = [...document.querySelectorAll('.rf-prisma-figure-options select')].map(select => select.getBoundingClientRect());
        return { overflow: document.documentElement.scrollWidth - window.innerWidth,
          inside: preview.left >= 0 && preview.right <= window.innerWidth && boxes.every(box => box.left >= 0 && box.right <= window.innerWidth) };
      });
      if (fits.overflow > 1 || !fits.inside) throw new Error(JSON.stringify(fits));
      await page.evaluate(() => document.querySelector('.rf-prisma-figure-open').scrollIntoView({ block: 'center' }));
      await shot(page, 'zh-CN-phone-extended-small');
      const large = await openLarge(page);
      if (!(large.inside && large.overflow <= 1)) throw new Error(JSON.stringify(large));
      await shot(page, 'zh-CN-phone-extended-large');
    });
    await page.context().close();
  }

  await browser.close();
  console.log(JSON.stringify({ checks, errors: failures.length, failures: failures.map(item => item.name) }));
  process.exit(failures.length ? 1 : 0);
})().catch(error => {
  console.error('FAILED', (error && error.stack) || error);
  process.exit(2);
});
