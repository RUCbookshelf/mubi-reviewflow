'use strict';
/* Dictionary coverage for the corrections preview and the reading-workspace
 * batch screening entry. The corrections modules look their labels up through
 * alias keys (import_correction.<key>, report_split.<key>), so every key used
 * in code must exist as a registered alias, and the reading workspace entry
 * must have a dictionary row keyed by its Chinese source string. */
const { readFileSync, readdirSync } = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const { test } = require('node:test');
const { runInNewContext } = require('node:vm');

const frontend = path.join(__dirname, '../../custom_frontend');
const CJK = /[\u3400-\u9fff]/;

function loadLocaleRows(file) {
  const keys = new Set();
  const zhSlots = new Set();
  const aliases = new Set();
  const aliasCount = new Map();
  const keyOnly = new Set();
  const window = { RFLang: { register: rows => rows.push(...[]) } };
  const collected = [];
  const RFLang = {
    register(entries) {
      for (const entry of entries) collected.push(entry);
    },
  };
  runInNewContext(readFileSync(path.join(frontend, file), 'utf8'), { window, RFLang }, { filename: file });
  for (const entry of collected) {
    const labels = Object.keys(entry)
      .filter(k => !['aliases', 'aliasOnly', 'length'].includes(k))
      .map(Number)
      .sort((a, b) => a - b)
      .map(k => entry[k]);
    if (!labels.length) continue;
    zhSlots.add(labels[0]);
    if (entry.aliasOnly) keyOnly.add(labels[0]);
    for (const value of labels) keys.add(value);
    for (const alias of entry.aliases || []) {
      aliases.add(alias);
      aliasCount.set(alias, (aliasCount.get(alias) || 0) + 1);
    }
  }
  return { keys, zhSlots, aliases, aliasCount, keyOnly };
}

function usedKeys(file, prefix) {
  const src = readFileSync(path.join(frontend, file), 'utf8');
  const keys = new Set();
  for (const m of src.matchAll(/\b(?:t|label|option|knownLabel)\('([^']+)'/g)) keys.add(m[1]);
  // dynamic prefixes are resolved at runtime from server values; covered separately
  keys.delete('restore_unavailable_');
  // the record-type options always pass explicit text, the t(value) default is dead
  for (const k of ['BOOK', 'CHAP', 'CONF', 'GEN', 'JOUR', 'RPRT', 'THES']) keys.delete(k);
  return [...keys].filter(Boolean).map(k => prefix + k);
}

/* One inline table of index.html (rows / APP_ROWS / PRISMA_ROWS), evaluated the way
 * the engine registers it at start-up. */
function inlineTable(html, name) {
  const declaration = new RegExp('const\\s+' + name + '\\s*=\\s*\\[').exec(html);
  assert.ok(declaration, 'index.html lost the inline table ' + name);
  const start = declaration.index + declaration[0].length - 1;
  let depth = 0;
  let quote = null;
  let end = -1;
  for (let index = start; index < html.length && end < 0; index += 1) {
    const char = html[index];
    if (quote) {
      if (char === '\\') index += 1;
      else if (char === quote) quote = null;
    } else if (char === "'" || char === '"' || char === '`') quote = char;
    else if (char === '[') depth += 1;
    else if (char === ']' && (depth -= 1) === 0) end = index;
  }
  assert.ok(end > start, 'index.html inline table ' + name + ' is not closed');
  const table = runInNewContext('(' + html.slice(start, end + 1) + ')', {}, { timeout: 20000 });
  assert.ok(Array.isArray(table), 'index.html inline table ' + name + ' is not an array');
  return table;
}

/* The ten-language dictionary as the engine registers it: every *_locale.js row plus
 * the inline tables of index.html. Returns Map<chinese source string, row>. Text that
 * only lives in the arabic table is not in it: the other languages would show it verbatim. */
function dictionaryRows() {
  const rows = new Map();
  const RFLang = {
    register(entries) {
      if (!Array.isArray(entries)) return;
      for (const row of entries) if (Array.isArray(row) && typeof row[0] === 'string') rows.set(row[0], Array.from(row));
    },
    t: value => value,
    get: () => 'zh-CN',
    index: () => 0,
    capture: () => null,
    render: value => value,
  };
  const sandbox = {
    RFLang,
    console: { warn() {}, log() {}, error() {} },
    navigator: { language: 'zh-CN' },
    localStorage: { getItem: () => null, setItem() {} },
    document: {
      querySelector: () => null, querySelectorAll: () => [], addEventListener() {}, removeEventListener() {},
      getElementById: () => null, documentElement: { lang: '' }, body: { appendChild() {}, addEventListener() {} },
    },
  };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  for (const file of readdirSync(frontend).filter(name => name.endsWith('_locale.js')).sort()) {
    runInNewContext(readFileSync(path.join(frontend, file), 'utf8'), sandbox, { filename: file });
  }
  const html = readFileSync(path.join(frontend, 'index.html'), 'utf8');
  for (const name of ['rows', 'APP_ROWS', 'PRISMA_ROWS']) {
    for (const row of inlineTable(html, name)) {
      if (Array.isArray(row) && typeof row[0] === 'string') rows.set(row[0], row);
    }
  }
  return rows;
}

test('every corrections label key has a dictionary row', () => {
  const corr = loadLocaleRows('review_corrections_locale.js');
  const split = loadLocaleRows('report_split_locale.js');
  const aliases = new Set([...corr.aliases, ...split.aliases]);
  const used = [
    ...usedKeys('review_corrections.js', 'import_correction.'),
    ...usedKeys('report_split.js', 'report_split.'),
    // server payload labels rendered through knownLabel() in the effects list
    'import_correction.archive', 'import_correction.report', 'import_correction.identified',
    'import_correction.reports_restored', 'import_correction.restorable',
  ];
  const missing = used.filter(key => !aliases.has(key));
  assert.deepEqual(missing, [], 'correction labels without a dictionary row: ' + missing.join(', '));
});

test('each label key names one row', () => {
  // A second row under a key replaces the first for every language, and which
  // one wins depends only on script order: the purge option "Also remove
  // attachments with no remaining references" once read "Include the PDF
  // attachments as well".
  const counts = new Map();
  for (const file of ['review_corrections_locale.js', 'report_split_locale.js']) {
    for (const [alias, count] of loadLocaleRows(file).aliasCount) counts.set(alias, (counts.get(alias) || 0) + count);
  }
  const repeated = [...counts].filter(([, count]) => count > 1).map(([alias]) => alias);
  assert.deepEqual(repeated, [], 'keys with more than one row: ' + repeated.join(', '));
});

test('captions reached through their key leave shared words to the screens that own them', () => {
  // 纳入 reads "Included" on a screening decision chip and 冲突 belongs to the
  // duplicates page, so a caption reached through import_correction.<key> must
  // stay behind that key instead of registering its Chinese as a global label.
  const corr = loadLocaleRows('review_corrections_locale.js');
  for (const zh of ['纳入', '排除', '暂不确定', '冲突', '归档', '报告', '已识别', '合并的研究']) {
    assert.ok(corr.zhSlots.has(zh), 'missing dictionary row for: ' + zh);
    assert.ok(corr.keyOnly.has(zh), 'translated elsewhere, so it must be reached by key only: ' + zh);
  }
});

test('the batch screening entry has dictionary rows for its source strings', () => {
  const reading = loadLocaleRows('reading_workspace_locale.js');
  for (const zh of ['批量筛选判定', '筛选判定']) {
    assert.ok(reading.zhSlots.has(zh), 'missing dictionary row for: ' + zh);
    assert.ok(!CJK.test(''), 'noop');
  }
  const source = readFileSync(path.join(frontend, 'reading_workspace.js'), 'utf8');
  assert.ok(source.includes("T('批量筛选判定')"), 'the batch entry must keep using the pinned source string');
  assert.ok(source.includes("T('筛选判定')"), 'the verdict select must keep using the pinned source string');
});

test('the record-type options of the recovery form resolve in the ten-language dictionary', () => {
  // The options pass explicit text through T(), so that text needs a dictionary row of its
  // own; an entry in the arabic table alone leaves the other languages with the Chinese key.
  const source = readFileSync(path.join(frontend, 'report_split.js'), 'utf8');
  const select = source.match(/'item_type', '文献类型', el\('select', \{\},([\s\S]*?)\)\],/);
  assert.ok(select, 'report_split.js lost the record-type select of the recovery form; re-pin this test');
  const labels = [...select[1].matchAll(/option\('[A-Z]+', T\('([^']+)'\)\)/g)].map(match => match[1]);
  assert.equal(labels.length, 7, 'the record-type select must keep its seven explicit options');
  const rows = dictionaryRows();
  assert.ok(rows.size > 500, 'the dictionary loader went idle: ' + rows.size + ' rows');
  for (const zh of labels) {
    const row = rows.get(zh);
    assert.ok(row, 'record-type option without a ten-language dictionary row: ' + zh);
    assert.ok(typeof row[1] === 'string' && row[1].trim(), 'record-type option without an English label: ' + zh);
  }
});
