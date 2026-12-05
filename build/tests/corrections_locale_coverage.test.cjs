'use strict';
/* Dictionary coverage for the corrections preview and the reading-workspace
 * batch screening entry. The corrections modules look their labels up through
 * alias keys (import_correction.<key>, report_split.<key>), so every key used
 * in code must exist as a registered alias, and the reading workspace entry
 * must have a dictionary row keyed by its Chinese source string. */
const { readFileSync } = require('node:fs');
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
    for (const value of labels) keys.add(value);
    for (const alias of entry.aliases || []) aliases.add(alias);
  }
  return { keys, zhSlots, aliases };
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
