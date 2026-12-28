'use strict';
/* A full-text report recorded as not retrieved leaves the decidable queue and
 * stays in the list of all reports with its own status. These tests pin the
 * dictionary rows and the places of the page script that carry that behaviour;
 * the real clicks are covered by fulltext_not_retrieved_browser.cjs. */
const { readFileSync, readdirSync } = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const { test } = require('node:test');
const { runInNewContext } = require('node:vm');

const frontend = path.join(__dirname, '../../custom_frontend');
const read = name => readFileSync(path.join(frontend, name), 'utf8');
const LANGUAGE_COUNT = 10;
const placeholders = text => (String(text).match(/\{(\d+)\}/g) || []).sort().join(',');

function arabicRows() {
  const sandbox = { console: { warn() {}, log() {}, error() {} } };
  sandbox.window = sandbox;
  runInNewContext(read('arabic_locale.js'), sandbox, { filename: 'arabic_locale.js' });
  return sandbox.RFArabic;
}

function dictionaryRows() {
  // The ten-language dictionary as the engine registers it: every *_locale.js row
  // plus the inline tables of index.html, keyed by the Chinese source string.
  const rows = new Map();
  const RFLang = {
    register(entries) {
      if (!Array.isArray(entries)) return;
      for (const row of entries) if (Array.isArray(row) && typeof row[0] === 'string') rows.set(row[0], Array.from(row));
    },
    t: value => value, get: () => 'zh-CN', index: () => 0, capture: () => null, render: value => value,
  };
  const sandbox = {
    RFLang, console: { warn() {}, log() {}, error() {} }, navigator: { language: 'zh-CN' },
    localStorage: { getItem: () => null, setItem() {} },
    document: {
      querySelector: () => null, querySelectorAll: () => [], addEventListener() {}, removeEventListener() {},
      getElementById: () => null, documentElement: { lang: '' }, body: { appendChild() {}, addEventListener() {} },
    },
  };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  for (const file of readdirSync(frontend).filter(name => name.endsWith('_locale.js')).sort()) {
    runInNewContext(read(file), sandbox, { filename: file });
  }
  const html = read('index.html');
  for (const name of ['rows', 'APP_ROWS', 'PRISMA_ROWS']) {
    const declaration = new RegExp('const\\s+' + name + '\\s*=\\s*\\[').exec(html);
    assert.ok(declaration, 'index.html lost the inline table ' + name);
    const start = declaration.index + declaration[0].length - 1;
    let depth = 0, quote = null, end = -1;
    for (let index = start; index < html.length && end < 0; index += 1) {
      const char = html[index];
      if (quote) {
        if (char === '\\') index += 1;
        else if (char === quote) quote = null;
      } else if (char === "'" || char === '"' || char === '`') quote = char;
      else if (char === '[') depth += 1;
      else if (char === ']' && (depth -= 1) === 0) end = index;
    }
    for (const row of runInNewContext('(' + html.slice(start, end + 1) + ')', {}, { timeout: 20000 })) {
      if (Array.isArray(row) && typeof row[0] === 'string') rows.set(row[0], row);
    }
  }
  return rows;
}

function readingRows() {
  const collected = [];
  runInNewContext(read('reading_workspace_locale.js'), {
    RFLang: { register: entries => collected.push(...entries) },
  }, { filename: 'reading_workspace_locale.js' });
  const byAlias = new Map();
  for (const row of collected) for (const alias of row.aliases || []) byAlias.set(alias, row);
  return byAlias;
}

test('the status, the note and the editor button of the list have ten-language rows', () => {
  const rows = readingRows();
  for (const key of ['reading.not_retrieved', 'reading.not_counted', 'reading.edit_retrieval']) {
    const row = rows.get(key);
    assert.ok(row, 'missing dictionary row for ' + key);
    const labels = Array.from(row).slice(0, LANGUAGE_COUNT);
    assert.equal(labels.filter(label => typeof label === 'string' && label.trim()).length, LANGUAGE_COUNT,
      key + ' needs a label in every language: ' + JSON.stringify(labels));
  }
  // The repository already names the status "未取得全文"; the list must not invent another name.
  assert.equal(rows.get('reading.not_retrieved')[0], '未取得全文');
  assert.equal(rows.get('reading.not_retrieved')[1], 'Full text not retrieved');
});

test('the progress caption and the empty-queue sentence exist in every language', () => {
  const rows = dictionaryRows();
  const caption = rows.get('已评估 {0} / {1}，未取得全文 {2}，待筛 {3}');
  assert.ok(caption, 'the progress caption has no inline dictionary row');
  const empty = rows.get('当前范围没有待筛的全文报告；{0} 篇未取得全文，见“全部文献”。');
  assert.ok(empty, 'the empty-queue sentence has no inline dictionary row');
  for (const [row, expected] of [[caption, '{0},{1},{2},{3}'], [empty, '{0}']]) {
    assert.equal(row.length, LANGUAGE_COUNT, 'the inline row must hold ten languages');
    for (const label of row) {
      assert.ok(typeof label === 'string' && label.trim(), 'empty language slot in ' + JSON.stringify(row));
      assert.equal(placeholders(label), expected, 'placeholder mismatch: ' + label);
    }
  }
});

test('the refusal reason is named by the workflow controls and translated in every language', () => {
  const controls = read('workflow_controls.js');
  const reason = /fulltext_not_retrieved:'([^']+)'/.exec(controls);
  assert.ok(reason, 'workflow_controls.js lost the fulltext_not_retrieved reason label');
  const locale = read('workflow_locale.js');
  const row = locale.split('\n').find(line => line.includes('"' + reason[1] + '"'));
  assert.ok(row, 'the reason sentence has no row in workflow_locale.js: ' + reason[1]);
  const labels = Array.from(runInNewContext('(' + row.trim().replace(/,$/, '') + ')', {}, { timeout: 20000 }));
  assert.equal(labels.length, LANGUAGE_COUNT, 'the reason row must hold ten languages');
  for (const label of labels) assert.ok(label.trim(), 'empty language slot in the reason row');
  const dictionary = dictionaryRows();
  assert.ok(dictionary.has(labels[0]), 'the reason row must be keyed by its Chinese sentence');
});

test('the arabic table covers the new sentences and the name of the list filter', () => {
  const arabic = arabicRows();
  for (const source of [
    '已评估 {0} / {1}，未取得全文 {2}，待筛 {3}',
    '当前范围没有待筛的全文报告；{0} 篇未取得全文，见“全部文献”。',
    '有早先的判定，不计入统计',
    '该报告尚未取得全文，无法记录复筛决定。请先将全文获取状态改为「已取得」。',
    '未取得全文', '编辑取得状态', '全部文献',
  ]) {
    assert.ok(typeof arabic.get(source) === 'string' && arabic.get(source).trim(),
      'no arabic text for: ' + source);
  }
  assert.equal(placeholders(arabic.get('已评估 {0} / {1}，未取得全文 {2}，待筛 {3}')), '{0},{1},{2},{3}');
});

test('the list keeps not-retrieved reports as rows that only open the retrieval editor', () => {
  const source = read('reading_workspace.js');
  const staticRow = source.slice(source.indexOf('function notRetrievedRecord('), source.indexOf('function drawList('));
  assert.ok(staticRow.length > 0, 'reading_workspace.js lost the row for not-retrieved reports');
  assert.ok(staticRow.includes("'rf-reading-record rf-reading-record-static'"), 'the row must not be a button');
  assert.ok(!staticRow.includes('button(\'rf-reading-record\''), 'the row must not open the report');
  assert.ok(staticRow.includes('RFImportCorrections.openReport('), 'the row must reuse the retrieval editor');
  assert.ok(staticRow.includes("T('reading.not_counted')"), 'a decision left on the report must be noted');
  assert.ok(source.includes("if (article.retrieval_state === 'not_retrieved') return 'not_retrieved';"),
    'the list must give the report its own status');
  assert.ok(source.includes("state !== 'not_retrieved'"), 'batch screening must not collect the report');
  assert.ok(source.includes("if (row.retrieval_state !== 'not_retrieved') gathered.set("),
    'the batch preview of all matches must skip the report');
  assert.ok(source.includes("queue.concat(S.ftNotRetrieved)"), 'the list must append the reports of the queue payload');
  // Only the full-text list offers the status as a filter (a page whose states
  // mean something else names its own values ahead of these two).
  const options = /stage==='fulltext' \? \[([^\]]+)\]\s*:\s*\[([^\]]+)\]\)\)\.map/.exec(source);
  assert.ok(options, 'the status filters of the two lists must stay built in one place');
  assert.ok(options[1].includes("'not_retrieved'"), 'the full-text list must offer the status');
  assert.ok(!options[2].includes("'not_retrieved'"), 'the title list must not offer the status');
});

test('the page script shows the split progress and clears the list with the queue', () => {
  const html = read('index.html');
  assert.ok(html.includes("fulltextCaption(s2)") &&
    (html.match(/fulltextCaption\(s2\)/g) || []).length >= 3,
    'both progress renderings must use the shared caption');
  assert.ok(html.includes("T('已评估 {0} / {1}，未取得全文 {2}，待筛 {3}'"), 'the caption must use the dictionary template');
  assert.ok(html.includes('S.ftNotRetrieved = d.not_retrieved || null;'), 'the queue load must keep the list payload');
  assert.equal((html.match(/S\.ftNotRetrieved = null; S\.ftCanEditRetrieval = false;/g) || []).length, 2,
    'signing out and starting a new task must both clear the list payload');
  assert.ok(html.includes("T('当前范围没有待筛的全文报告；{0} 篇未取得全文，见“全部文献”。', S.ftNotRetrieved.length)"),
    'an empty queue with not-retrieved reports must point to the list');
  assert.ok(html.includes("(event.detail?.invalidate || []).includes('full_text_queue')") &&
    html.includes('void loadFulltext();'),
    'a committed retrieval change must reload the full-text queue');
});
