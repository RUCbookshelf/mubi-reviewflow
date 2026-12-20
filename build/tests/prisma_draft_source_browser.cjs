'use strict';
/* The manual PRISMA draft says which task its numbers come from, in a real
   browser against a real isolated instance (desktop mode, synthetic tasks):
   - a draft made from the metrics of task A and opened in task B is announced
     as A's draft, on the page and in every downloaded file;
   - the reconciliation block names the open task;
   - applying no metric leaves the form and its source as they were;
   - importing the metrics of B makes the draft B's; back in A the draft can
     still be edited and generated;
   - Chinese, English and Arabic, at desk and phone widths.
   build/tests/test_prisma_draft_source_browser.py starts the instance and runs
   this file; on its own:
     REVIEWFLOW_DRAFT_URL=http://127.0.0.1:19442 \
     REVIEWFLOW_DRAFT_FILES=<dir for the downloads and screenshots> \
     node build/tests/prisma_draft_source_browser.cjs                */
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const BASE = (process.env.REVIEWFLOW_DRAFT_URL || '').replace(/\/$/, '');
const FILES = process.env.REVIEWFLOW_DRAFT_FILES || '';
/* A fresh password for every run; no usable credential is written down. */
const PASSWORD = crypto.randomBytes(18).toString('base64url');
/* Task names must be unique for an account, so each run adds its own mark. */
const RUN = crypto.randomBytes(3).toString('hex');
const NAME_A = 'Draft source: large task ' + RUN;
const NAME_B = 'Draft source: small task ' + RUN;
const DESK = { width: 1280, height: 800 };
const PHONE = { width: 390, height: 844 };
const BUTTONS = [['prDotDl', '.dot'], ['prJsonDl', '.json'], ['prSvgDl', '.svg'], ['prPngDl', '.png'], ['prPdfDl', '.pdf']];
const TEXT = {
  'zh-CN': {
    own: name => `草稿来源：任务《${name}》的指标。`,
    other: (from, open) => `显示的是任务《${from}》的草稿，不是当前任务《${open}》的数字；下载的文件同样属于任务《${from}》。`,
    importButton: '导入任务指标', apply: '应用选中指标', none: '没有选择要应用的指标；表单保持原样。',
    applied: '已应用选中指标；生成前请核对未决数量。', owner: name => `对账对象：当前任务《${name}》。`,
    review: '查看当前对账', toast: name => `（任务《${name}》的草稿）`,
  },
  en: {
    own: name => `Draft source: metrics of task “${name}”.`,
    other: (from, open) => `This is the draft of task “${from}”, not the numbers of the open task “${open}”; the downloaded files belong to task “${from}” as well.`,
    importButton: 'Import task metrics', apply: 'Apply selected metrics',
    none: 'No metric was selected; the form keeps its current values.',
    applied: 'Selected task metrics applied. Review unresolved counts before generating.',
    owner: name => `Reconciliation of the open task “${name}”.`,
    review: 'Review current counts', toast: name => `(draft of task “${name}”)`,
  },
  ar: {
    own: name => `مصدر المسودة: مؤشرات المهمة «${name}».`,
    other: (from, open) => `هذه مسودة المهمة «${from}»، وليست أرقام المهمة الحالية «${open}»؛ الملفات التي تُنزَّل تنتمي أيضًا إلى المهمة «${from}».`,
    importButton: 'استيراد مؤشرات المهمة', apply: 'تطبيق المؤشّرات المحدّدة',
    none: 'لم يُختر أي مؤشر؛ يبقى النموذج كما هو.',
    applied: 'طُبّقت المؤشّرات المحدّدة. راجع الأعداد المعلّقة قبل إنشاء المخطّط.',
    owner: name => `موضوع المطابقة: المهمة الحالية «${name}».`,
    review: 'Review current counts', toast: name => `(مسودة المهمة «${name}»)`,
  },
};
if (!BASE) {
  console.error('REVIEWFLOW_DRAFT_URL is missing (the address of the isolated instance)');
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
    ['TY  - JOUR', `ID  - draftsrc-${position}`, `TI  - ${title}`, 'AU  - Synthetic, Author',
     'PY  - 2024', `DO  - 10.9999/draftsrc.${position + 1}`, 'ER  - ', ''].join('\n')).join('\n');
}

/* A task whose title stage passes ``count`` reports; ``assessed`` of them get a
   full-text decision, the first half included. */
async function seedTask(token, name, prefix, count, assessed) {
  const titles = Array.from({ length: count }, (_, index) => `${prefix} report ${String(index + 1).padStart(2, '0')}`);
  const task = await ok('/api/tasks', { method: 'POST', token, body: { name } });
  const taskId = task.task_id;
  const form = new FormData();
  form.append('file', new Blob([ris(titles)], { type: 'text/plain' }), 'draft-source.ris');
  await ok(`/api/tasks/${taskId}/import`, { method: 'POST', token, body: form });
  let keyOf = new Map();
  const deadline = Date.now() + 20000;
  while (Date.now() < deadline) {
    const articles = (await ok(`/api/tasks/${taskId}/articles`, { token })).articles || [];
    keyOf = new Map(articles.map(article => [article.title, article.zotero_key]));
    if (keyOf.size >= count) break;
    await new Promise(resolve => setTimeout(resolve, 200));
  }
  if (keyOf.size < count) throw new Error(`only ${keyOf.size} of ${count} reports were imported`);
  const settings = await ok(`/api/tasks/${taskId}/workflow-settings`, { token });
  for (const title of titles) {
    await ok(`/api/tasks/${taskId}/decisions`, { method: 'POST', token, body: {
      zotero_key: keyOf.get(title), decision: 'include', reason: '', notes: '', tags: null,
      expected_policy_version: settings.version } });
  }
  for (const [index, title] of titles.slice(0, assessed).entries()) {
    await ok(`/api/tasks/${taskId}/stage2/decisions`, { method: 'POST', token, body: {
      zotero_key: keyOf.get(title), decision: index < assessed / 2 ? 'include' : 'exclude',
      reason: index < assessed / 2 ? '' : 'wrong population', notes: '', tags: null,
      expected_policy_version: settings.version } });
  }
  return { taskId, name, titles, key: title => keyOf.get(title) };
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
  return page;
}

/* Changing the task in place, as a user does; the page is not reloaded, so the
   manual draft stays in memory. */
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

/* The sentence of the source note, without the text of the button it may hold. */
const NOTE_SENTENCE = `[...document.querySelectorAll('.pr-draft-source')].map(note => [...note.childNodes]
  .filter(node => node.nodeType === 3).map(node => node.textContent).join('').trim()).join('')`;
const noteSays = expected => `(${NOTE_SENTENCE}) === ${JSON.stringify(expected)}`;

const readPrisma = page => page.evaluate(() => {
  const text = selector => (document.querySelector(selector)?.textContent || '').replace(/\s+/g, ' ').trim();
  let numbers = null, provenance = null;
  try {
    const parsed = JSON.parse(S.prLast.json);
    numbers = { sought: parsed.reports_sought_db, assessed: parsed.reports_assessed_db };
    provenance = parsed._provenance || null;
  } catch (error) { /* no result yet */ }
  return {
    task: S.task ? { id: S.task.task_id, name: S.task.name } : null,
    source: [...document.querySelectorAll('.pr-draft-source')].map(note => [...note.childNodes]
      .filter(node => node.nodeType === 3).map(node => node.textContent).join('').trim()).join(''),
    warning: !!document.querySelector('.pr-draft-source.is-other-task'),
    sourceButton: document.querySelector('.pr-draft-source button')?.textContent.trim() || '',
    figure: !!document.querySelector('#prView svg'),
    numbers, provenance,
    downloads: ['prDotDl', 'prJsonDl', 'prSvgDl', 'prPngDl', 'prPdfDl']
      .every(id => document.getElementById(id).style.display !== 'none'),
    notice: text('#prMetricNotice'), sought: document.getElementById('prSought')?.value,
    owner: text('.rf-prisma-owner'), toasts: text('#toasts'),
  };
});

async function importMetrics(page, text, tickAll) {
  await page.evaluate(() => document.getElementById('prImport').click());
  await page.waitForSelector('dialog.wf-source-dialog[open]', { timeout: 30000 });
  const counts = await waitFor(page, tick => {
    const dialog = document.querySelector('dialog.wf-source-dialog[open]');
    const boxes = [...(dialog?.querySelectorAll('.wf-field-option input[type="checkbox"]') || [])];
    if (!boxes.length) return null;
    const enabled = boxes.filter(box => !box.disabled).length;
    if (tick) for (const box of boxes) if (!box.disabled) box.checked = true;
    return { total: boxes.length, enabled };
  }, 'the metric choices', { arg: tickAll });
  const applied = await page.evaluate(label => {
    const button = [...document.querySelectorAll('dialog.wf-source-dialog[open] button')]
      .find(node => node.textContent.trim() === label);
    if (!button) return false;
    button.click();
    return true;
  }, text.apply);
  if (!applied) throw new Error('the import dialog has no button reading "' + text.apply + '"');
  await waitFor(page, () => !document.querySelector('dialog.wf-source-dialog[open]'), 'the closed import dialog');
  if (tickAll && counts.enabled) {
    await waitFor(page, label => document.getElementById('prMetricNotice')?.textContent.trim() === label,
      'the applied notice', { arg: text.applied });
  }
  return counts;
}

/* The task metrics fill the screening and full-text counts. Where the reports
   were identified and how many studies they belong to are not task metrics,
   so a user completes those two by hand after every import. */
async function completeForm(page, identified, studies) {
  await page.evaluate(({identified, studies}) => {
    for (const panel of document.querySelectorAll('details.rf-prisma-section')) panel.open = true;
    if (!document.querySelector('#prRowsDb .row')) document.getElementById('prAddDb').click();
    const row = document.querySelector('#prRowsDb .row');
    const name = row.querySelector('input:not(.prn)');
    const count = row.querySelector('input.prn');
    name.value = 'Synthetic database';
    name.dispatchEvent(new Event('input', { bubbles: true }));
    count.value = String(identified);
    count.dispatchEvent(new Event('input', { bubbles: true }));
    const included = document.getElementById('prIncluded');
    included.value = String(studies);
    included.dispatchEvent(new Event('input', { bubbles: true }));
  }, { identified, studies });
}

/* The result area is rebuilt for every run; what is still marked as old has
   not been replaced yet. */
async function generate(page) {
  await page.evaluate(() => {
    for (const node of document.querySelectorAll('#prIssues > *')) node.setAttribute('data-stale', '1');
    document.getElementById('prGenerate').click();
  });
  return waitFor(page, () => {
    const missing = document.getElementById('prMissing');
    if (missing && !missing.hidden) return { blocked: missing.textContent.replace(/\s+/g, ' ').trim().slice(0, 300) };
    const fresh = [...document.querySelectorAll('#prIssues > *')];
    if (!fresh.length || fresh.some(node => node.hasAttribute('data-stale'))) return null;
    const failing = fresh.filter(node => node.matches('li.c-exc')).map(node => node.textContent.trim());
    if (failing.length) return { failing, toasts: (document.getElementById('toasts')?.textContent || '').trim() };
    return document.querySelector('#prView svg') && document.querySelector('.pr-draft-source') ? { figure: true } : null;
  }, 'the generated figure');
}

async function downloadFive(page, tag) {
  const saved = {};
  for (const [id, extension] of BUTTONS) {
    const waiting = page.waitForEvent('download', { timeout: 30000 });
    await page.evaluate(selector => document.getElementById(selector).click(), id);
    const file = await waiting;
    const target = path.join(FILES, tag + extension);
    await file.saveAs(target);
    saved[extension] = fs.readFileSync(target);
  }
  return saved;
}

async function checkDiagramBounds(page, svg, rtl) {
  const result = await page.evaluate(async ({ svg, rtl }) => {
    await document.fonts.ready;
    const host = document.createElement('div');
    host.dir = 'ltr';
    host.style.cssText = 'position:fixed;left:-10000px;top:0';
    if (svg) {
      const doc = new DOMParser().parseFromString(svg, 'image/svg+xml');
      host.append(document.importNode(doc.documentElement, true));
      document.body.append(host);
    }
    try {
      const root = svg ? host.firstElementChild : document.querySelector('#prView svg');
      const title = root.getAttribute('aria-label') || '';
      if (!title.includes('PRISMA 2020') || (rtl && !/[\u0621-\u064a]/.test(title)))
        throw new Error('Untranslated PRISMA label: ' + title);
      let count = 0;
      const failures = [];
      for (const text of root.querySelectorAll('rect[rx] + text')) {
        const box = text.previousElementSibling.getBBox();
        for (const line of text.querySelectorAll('tspan')) {
          if (!line.textContent.trim()) continue;
          count++;
          const b = line.getBBox();
          if (b.width <= 0 || b.x < box.x - 1 || b.x + b.width > box.x + box.width + 1 ||
              b.y < box.y - 1 || b.y + b.height > box.y + box.height + 1 ||
              getComputedStyle(line).direction !== (rtl ? 'rtl' : 'ltr')) {
            failures.push([line.textContent, b.x, b.width, box.x, box.width]);
          }
        }
      }
      return { count, failures, original: root.textContent.includes('Synthetic database') };
    } finally { host.remove(); }
  }, { svg, rtl });
  if (!result.original || !result.count || result.failures.length)
    throw new Error((svg ? 'SVG download' : 'preview') + ' text bounds: ' + JSON.stringify(result));
}

/* ---------- what the downloaded files say about themselves ---------- */

function crc32(bytes) {
  let crc = 0xFFFFFFFF;
  for (const byte of bytes) {
    crc ^= byte;
    for (let bit = 0; bit < 8; bit += 1) crc = (crc & 1) ? ((crc >>> 1) ^ 0xEDB88320) : (crc >>> 1);
  }
  return (crc ^ 0xFFFFFFFF) >>> 0;
}

function pngChunks(bytes) {
  const chunks = [];
  for (let at = 8; at + 12 <= bytes.length;) {
    const length = bytes.readUInt32BE(at);
    const type = bytes.subarray(at + 4, at + 8).toString('latin1');
    const data = bytes.subarray(at + 8, at + 8 + length);
    const crc = bytes.readUInt32BE(at + 8 + length);
    chunks.push({ type, data, crc, valid: crc === crc32(bytes.subarray(at + 4, at + 8 + length)) });
    at += 12 + length;
  }
  return chunks;
}

function pdfTitle(bytes) {
  const text = bytes.toString('latin1');
  const match = /\/Title <([0-9A-Fa-f]+)>/.exec(text);
  if (!match) return null;
  let title = '';
  for (let at = 4; at + 4 <= match[1].length; at += 4) title += String.fromCharCode(parseInt(match[1].slice(at, at + 4), 16));
  return { title, info: /\/Info 6 0 R/.test(text), producer: /\/Producer \(ReviewFlow\)/.test(text) };
}

function assertFilesSay(files, task) {
  const json = JSON.parse(files['.json'].toString('utf8'));
  if (json._provenance?.task_id !== task.taskId || json._provenance?.task_name !== task.name) {
    throw new Error('json provenance: ' + JSON.stringify(json._provenance).slice(0, 200));
  }
  const svg = files['.svg'].toString('utf8');
  if (!svg.includes('<metadata') || !svg.includes(task.taskId) || !svg.includes('"_provenance"')) throw new Error('svg metadata lacks the task');
  const dot = files['.dot'].toString('utf8');
  if (!dot.startsWith('// ReviewFlow PRISMA 2020 flow figure; source: task "' + task.name + '" (' + task.taskId)) {
    throw new Error('dot first line: ' + dot.split('\n')[0]);
  }
  const chunks = pngChunks(files['.png']);
  const text = chunks.find(chunk => chunk.type === 'iTXt');
  if (!chunks.every(chunk => chunk.valid)) throw new Error('a PNG chunk lost its checksum');
  if (!text) throw new Error('the PNG has no text chunk');
  const keyword = text.data.subarray(0, text.data.indexOf(0)).toString('utf8');
  const value = text.data.subarray(text.data.indexOf(0) + 5).toString('utf8');
  if (keyword !== 'Source' || !value.includes(task.name) || !value.includes(task.taskId)) throw new Error('png text: ' + value);
  const physical = chunks.filter(chunk => chunk.type === 'pHYs');
  if (physical.length !== 1) throw new Error('the PNG must keep its physical resolution');
  const pdf = pdfTitle(files['.pdf']);
  if (!pdf || !pdf.info || !pdf.producer || !pdf.title.includes(task.name) || !pdf.title.includes(task.taskId)) {
    throw new Error('pdf information: ' + JSON.stringify(pdf));
  }
  if (!files['.pdf'].subarray(0, 8).toString('latin1').startsWith('%PDF-1.4')) throw new Error('not a PDF');
}

async function shot(page, name, { wait = true } = {}) {
  if (!FILES) return;
  if (wait) await page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 12000 }).catch(() => {});
  await page.screenshot({ path: path.join(FILES, name + '.png'), fullPage: false });
}

(async () => {
  if (FILES) fs.mkdirSync(FILES, { recursive: true });
  const account = await ok('/api/auth/register', { method: 'POST', body: {
    username: 'draftsrc' + crypto.randomBytes(4).toString('hex'), password: PASSWORD } });
  const token = account.token;
  /* Thirteen reports pass the title stage and are assessed in the large task, three in the small one. */
  const large = await seedTask(token, NAME_A, 'Large', 13, 13);
  const small = await seedTask(token, NAME_B, 'Small', 3, 3);
  const browser = await chromium.launch();

  /* ---------- Chinese, desk width: the whole round trip ---------- */
  {
    const page = await openWorkspace(browser, token, 'zh-CN', DESK);
    const text = TEXT['zh-CN'];
    await check('zh desk: a draft from the metrics of a task names that task', async () => {
      await switchTask(page, large.taskId);
      await nav(page, 'prisma');
      await importMetrics(page, text, true);
      await completeForm(page, 13, 7);
      const applied = await waitFor(page, label => document.getElementById('prMetricNotice')?.textContent.trim() === label,
        'the applied notice', { arg: text.applied });
      const generated = await generate(page);
      if (!generated.figure) throw new Error(JSON.stringify(generated));
      const state = await readPrisma(page);
      if (state.warning || state.source !== text.own(large.name) || state.sourceButton) throw new Error(JSON.stringify(state.source));
      if (state.numbers.sought !== 13 || state.provenance.task_id !== large.taskId) throw new Error(JSON.stringify(state.numbers));
      await shot(page, 'zh-desk-own');
    });
    await check('zh desk: opened in another task, the draft is announced as the first task\'s', async () => {
      await switchTask(page, small.taskId);
      await waitFor(page, noteSays(text.other(large.name, small.name)), 'the source note of another task');
      const page_ = await readPrisma(page);
      if (!page_.figure || page_.numbers.sought !== 13 || !page_.downloads) throw new Error(JSON.stringify(page_.numbers));
      if (page_.sourceButton !== text.importButton) throw new Error(JSON.stringify(page_.sourceButton));
      await shot(page, 'zh-desk-other-task');
    });
    await check('zh desk: the reconciliation names the open task and shows its numbers', async () => {
      await page.evaluate(label => {
        [...document.querySelectorAll('.rf-prisma-reconciliation .rf-prisma-actions button')]
          .find(node => node.textContent.trim() === label).click();
      }, text.review);
      const owner = await waitFor(page, expected => document.querySelector('.rf-prisma-owner')?.textContent.trim() === expected,
        'the owner line of the reconciliation', { arg: text.owner(small.name) });
      const sought = await waitFor(page, () => {
        const cell = [...document.querySelectorAll('.rf-prisma-reconciliation dt')]
          .find(node => node.textContent.includes('拟获取全文'));
        return cell ? cell.nextElementSibling.textContent.trim() : null;
      }, 'the sought cell of the small task');
      if (sought !== '3') throw new Error('sought shown as ' + sought);
    });
    await check('zh desk: the five downloads of the other task say which task they come from', async () => {
      const files = await downloadFive(page, 'zh-in-small-task');
      assertFilesSay(files, large);
      const toast = await waitFor(page, () => {
        const hit = (document.getElementById('toasts')?.textContent || '').includes('（任务《');
        return hit ? document.getElementById('toasts').textContent.replace(/\s+/g, ' ').trim() : null;
      }, 'the download notice with the source', { timeout: 8000 }).catch(() => null);
      if (!toast || !toast.includes(text.toast(large.name))) throw new Error('toasts: ' + toast);
    });
    await check('zh desk: applying no metric changes neither the form nor its source', async () => {
      await page.evaluate(() => document.querySelector('.pr-draft-source button').click());
      await page.waitForSelector('dialog.wf-source-dialog[open]', { timeout: 30000 });
      await page.evaluate(() => {
        for (const box of document.querySelectorAll('dialog.wf-source-dialog[open] .wf-field-option input[type="checkbox"]')) box.checked = false;
      });
      await page.evaluate(label => [...document.querySelectorAll('dialog.wf-source-dialog[open] button')]
        .find(node => node.textContent.trim() === label).click(), text.apply);
      await waitFor(page, () => !document.querySelector('dialog.wf-source-dialog[open]'), 'the closed import dialog');
      const state = await readPrisma(page);
      if (state.notice !== text.none) throw new Error('notice: ' + state.notice);
      if (state.sought !== '13' || !state.warning || state.source !== text.other(large.name, small.name)) throw new Error(JSON.stringify(state));
    });
    await check('zh desk: importing the metrics of the open task makes the draft its own', async () => {
      const counts = await importMetrics(page, text, true);
      if (!counts.enabled) throw new Error('no metric could be ticked');
      await completeForm(page, 3, 2);
      await waitFor(page, label => document.getElementById('prMetricNotice')?.textContent.trim() === label, 'the applied notice', { arg: text.applied });
      const generated = await generate(page);
      if (!generated.figure) throw new Error(JSON.stringify(generated));
      const state = await readPrisma(page);
      if (state.warning || state.source !== text.own(small.name) || state.numbers.sought !== 3 ||
        state.provenance.task_id !== small.taskId) throw new Error(JSON.stringify(state));
    });
    await check('zh desk: back in the first task the draft can still be edited and generated', async () => {
      await switchTask(page, large.taskId);
      await waitFor(page, noteSays(text.other(small.name, large.name)), 'the source note back in the first task');
      await page.evaluate(() => {
        const name = document.querySelector('#prRowsDb .row input:not(.prn)');
        name.value = 'Synthetic database, edited';
        name.dispatchEvent(new Event('input', { bubbles: true }));
      });
      const generated = await generate(page);
      if (!generated.figure) throw new Error(JSON.stringify(generated));
      const state = await readPrisma(page);
      if (!state.warning || !state.source.startsWith(text.other(small.name, large.name))) throw new Error(state.source);
      const edited = await page.evaluate(() => JSON.parse(S.prLast.json).identified_rows_db);
      if (edited[0].name !== 'Synthetic database, edited') throw new Error(JSON.stringify(edited));
      await shot(page, 'zh-desk-back-in-first-task');
    });
    await check('zh desk: no script error on the way', async () => {
      if (page.scriptErrors.length) throw new Error(JSON.stringify(page.scriptErrors));
    });
    await page.context().close();
  }

  // A reason can equal a preset or a different node's generated heading.
  {
    const page = await openWorkspace(browser, token, 'zh-CN', DESK);
    await check('typed exclusions survive language changes in the preview and standalone SVG', async () => {
      await switchTask(page, large.taskId);
      await nav(page, 'prisma');
      await importMetrics(page, TEXT['zh-CN'], true);
      await completeForm(page, 13, 7);
      const names = ['研究设计不符', '进入筛选的记录', '删除', 'Not in scope'];
      for (const [i, value] of names.entries()) {
        if (i) await page.locator('#prAddReasonFull').evaluate(button => button.click());
        const row = page.locator('#prReasonsFull .row').nth(i);
        await row.locator('input:not(.prn)').fill(value);
        await row.locator('input.prn').fill(i ? '1' : '3');
      }
      const result = await generate(page);
      if (!result.figure) throw new Error(JSON.stringify(result));
      // Subsequent form edits must not change the source of the last generated diagram.
      await page.locator('#prReasonsFull input:not(.prn)').first().fill('Edited after generation');
      for (const lang of ['ar', 'en']) {
        await page.locator('#rf-app-language-menu [data-language="' + lang + '"]').evaluate(b => b.click());
        await page.waitForFunction(l => RFLang.get() === l && document.querySelector('#prView svg')?.getAttribute('direction') === (l === 'ar' ? 'rtl' : 'ltr'), lang);
        const pending = page.waitForEvent('download', { timeout: 30000 });
        await page.locator('#prSvgDl').evaluate(b => b.click());
        const file = path.join(FILES, 'manual-reasons-' + lang + '.svg');
        await (await pending).saveAs(file);
        const xml = fs.readFileSync(file, 'utf8');
        const lines = await page.evaluate(source => {
          const labels = node => [...node.querySelectorAll('tspan')].map(t => t.textContent);
          return [labels(document.querySelector('#prView svg')), labels(new DOMParser().parseFromString(source, 'image/svg+xml'))];
        }, xml);
        for (const labels of lines) {
          const lost = names.filter(value => !labels.some(line => line.startsWith(value)));
          if (lost.length) throw new Error(lang + ' lost manual reasons: ' + lost.join(', '));
          if (!labels.some(line => line.includes('13') && (lang === 'ar' ? line.includes('السجلات التي خضعت للفرز') : line.includes('Records screened'))))
            throw new Error(lang + ' generated screening label missing');
        }
        await checkDiagramBounds(page, xml, lang === 'ar');
      }
    });
    await page.context().close();
  }

  /* ---------- English and Arabic, desk width ---------- */
  for (const language of ['en', 'ar']) {
    const page = await openWorkspace(browser, token, language, DESK);
    const text = TEXT[language];
    await check(`${language} desk: the source note follows the switch of task in the interface language`, async () => {
      await switchTask(page, large.taskId);
      await nav(page, 'prisma');
      await importMetrics(page, text, true);
      await completeForm(page, 13, 7);
      const generated = await generate(page);
      if (!generated.figure) throw new Error(JSON.stringify(generated));
      let state = await readPrisma(page);
      if (state.warning || state.source !== text.own(large.name)) throw new Error(JSON.stringify(state.source));
      if (language === 'ar' && (await page.evaluate(() => document.documentElement.dir)) !== 'rtl') throw new Error('the Arabic page must be right to left');
      await switchTask(page, small.taskId);
      await waitFor(page, noteSays(text.other(large.name, small.name)), 'the translated note of another task');
      state = await readPrisma(page);
      if (state.sourceButton !== text.importButton) throw new Error(JSON.stringify(state.sourceButton));
      await shot(page, `${language}-desk-other-task`);
      await checkDiagramBounds(page, '', language === 'ar');
      if (language === 'ar') {
        const files = await downloadFive(page, 'ar-in-small-task');
        assertFilesSay(files, large);
        await checkDiagramBounds(page, files['.svg'].toString('utf8'), true);
        await page.setViewportSize(PHONE);
        await checkDiagramBounds(page, '', true);
        await shot(page, 'ar-phone-other-task');
      }
    });
    await check(`${language} desk: no script error on the way`, async () => {
      if (page.scriptErrors.length) throw new Error(JSON.stringify(page.scriptErrors));
    });
    await page.context().close();
  }

  /* ---------- phone width ---------- */
  {
    const page = await openWorkspace(browser, token, 'zh-CN', PHONE);
    const text = TEXT['zh-CN'];
    await check('zh-CN phone: the source note and its button fit the screen', async () => {
      await switchTask(page, large.taskId);
      await nav(page, 'prisma');
      await importMetrics(page, text, true);
      await completeForm(page, 13, 7);
      const generated = await generate(page);
      if (!generated.figure) throw new Error(JSON.stringify(generated));
      await switchTask(page, small.taskId);
      await waitFor(page, noteSays(text.other(large.name, small.name)), 'the note of another task');
      const fits = await page.evaluate(() => {
        const note = document.querySelector('.pr-draft-source');
        const button = note.querySelector('button');
        button.scrollIntoView({ block: 'center' });
        const noteBox = note.getBoundingClientRect();
        const box = button.getBoundingClientRect();
        return { overflow: document.documentElement.scrollWidth - window.innerWidth,
          inside: box.left >= 0 && box.right <= window.innerWidth && box.width > 0 && box.height > 0 &&
            box.top >= 0 && box.bottom <= window.innerHeight,
          noteInside: noteBox.left >= 0 && noteBox.right <= window.innerWidth, noteWidth: Math.round(noteBox.width) };
      });
      if (fits.overflow > 1 || !fits.inside || !fits.noteInside) throw new Error(JSON.stringify(fits));
      await shot(page, 'zh-CN-phone-other-task');
      /* The button reaches the import dialog of the open task. */
      await page.evaluate(() => document.querySelector('.pr-draft-source button').click());
      await page.waitForSelector('dialog.wf-source-dialog[open]', { timeout: 30000 });
      await page.evaluate(() => document.querySelector('dialog.wf-source-dialog[open]').close());
      await waitFor(page, () => !document.querySelector('dialog.wf-source-dialog[open]'), 'the closed import dialog');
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
