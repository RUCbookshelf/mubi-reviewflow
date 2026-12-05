'use strict';
/* Arabic interface coverage for the screening controls, import-review tabs,
 * mobile chrome labels, decision receipts, and the preset/free-text reason
 * split in the saved-decision toast. Data-only dictionary entries are pinned
 * against the actual dropdown option union parsed from index.html. */
const { readFileSync } = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const { test } = require('node:test');
const { runInNewContext } = require('node:vm');

const frontend = path.join(__dirname, '../../custom_frontend');
const CJK = /[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]/;
const LATIN = /[A-Za-z]/;

function loadArabicDictionary() {
  const entries = {};
  const window = { RFLang: { register: () => {}, get: () => 'zh-CN', set: () => {} } };
  runInNewContext(readFileSync(path.join(frontend, 'arabic_locale.js'), 'utf8'), { window, RFLang: window.RFLang }, { filename: 'arabic_locale.js' });
  for (const [key, value] of window.RFArabic.entries()) entries[key] = value;
  return entries;
}

function presetReasonValues(html) {
  const values = new Set();
  // #ftReason is static markup; #excReason is built in script from a literal array.
  const ft = html.match(/id="ftReason"[\s\S]*?<\/select>/);
  assert.ok(ft, 'missing static select #ftReason');
  for (const match of ft[0].matchAll(/<option value="([^"]*)"/g)) {
    const value = match[1];
    if (value && value !== '__custom__' && value !== '__save_reason__') values.add(value);
  }
  const scr = html.match(/id: 'excReason'[\s\S]*?\]\)\)/);
  assert.ok(scr, 'missing scripted select #excReason');
  const list = scr[0].match(/\['人群不符'[\s\S]*?\]/);
  assert.ok(list, 'missing the preset reason array of #excReason');
  for (const match of list[0].matchAll(/'([^']+)'/g)) values.add(match[1]);
  return [...values];
}

test('arabic dictionary covers the located screening, receipt and trace keys', () => {
  const entries = loadArabicDictionary();
  const keys = [
    // decision receipts (template rows shared by the screening toast)
    '✓ 已纳入《{0}》', '✗ 已排除《{0}》 · 理由：{1}', '— 排除理由（必选）—',
    // reason picker
    '搜索排除理由', '请输入自定义排除理由',
    // reading list actions
    '批量筛选判定', '保存离线阅读包', '删除离线阅读包', '离线阅读包', 'Search title, author or year',
    // trace status chip
    '轨迹', '查看轨迹', '记录中', '已暂停', '部分记录未就绪', '未启用',
    // screening tips
    '可以切换为机器学习排序：按模型预测的纳入概率排列待筛文献', '试试机器学习排序', 'highlight.title',
    // import review tabs, queue label and count units
    'Duplicate checks', 'import.identity.pending', 'Information differences', 'Ready to add to task',
    '已完成', 'Review later', 'Task-level duplicate checks (outside this batch)', 'Review queue',
    'records', 'groups',
  ];
  for (const key of keys) {
    const value = entries[key];
    assert.ok(typeof value === 'string' && value.trim(), 'missing arabic entry: ' + key);
    assert.doesNotMatch(value, CJK, 'arabic value contains CJK: ' + key);
  }
  for (const key of ['轨迹', '记录中', '保存离线阅读包', '批量筛选判定', '已完成'])
    assert.doesNotMatch(entries[key], LATIN, 'untranslated source leaked into arabic value: ' + key);
});

test('every preset exclusion reason in both dropdowns has an arabic entry', () => {
  const html = readFileSync(path.join(frontend, 'index.html'), 'utf8');
  const entries = loadArabicDictionary();
  const presets = presetReasonValues(html);
  assert.ok(presets.length >= 10, 'expected the full preset reason union, got ' + presets.length);
  for (const value of presets) {
    assert.ok(CJK.test(value), 'preset reasons are stored as Chinese source strings: ' + value);
    const rendered = entries[value];
    assert.ok(typeof rendered === 'string' && rendered.trim() && !CJK.test(rendered),
      'preset reason without arabic display entry: ' + value);
  }
});

test('workspace tip and design-detection labels keep an arabic branch out of the zh clamp', () => {
  for (const [file, table, sample] of [
    ['workspace-presentation.js', 'arabicCopy', 'hint:'],
    ['workflow-layout.js', 'arabicWords', "label:'التعرّف على تصميم الدراسة'"],
  ]) {
    const source = readFileSync(path.join(frontend, file), 'utf8');
    assert.ok(source.includes(`=== 'ar'`), file + ' lost its arabic branch');
    const at = source.indexOf(`const ${table}`);
    assert.ok(at > 0, file + ' lost the ' + table + ' table');
    const end = source.indexOf('};', at);
    const segment = source.slice(at, end);
    assert.ok(segment.includes(sample), file + ' lost arabic strings');
    assert.doesNotMatch(segment, CJK, file + ' arabic strings contain CJK');
  }
  // The positional tables themselves must stay 10-slot (ar is served separately).
  const presentation = readFileSync(path.join(frontend, 'workspace-presentation.js'), 'utf8');
  assert.match(presentation, /const languages = \['zh-CN','en','fr','ru','es','ja','pt','de','sr','ko'\];/);
});

test('mobile bottom-nav label table has a twelve-slot arabic row', () => {
  const source = readFileSync(path.join(frontend, 'mobile-app-layout.js'), 'utf8');
  const match = source.match(/ar:\[([^\]]+)\]/);
  assert.ok(match, 'mobile-app-layout labels lost the arabic row');
  const items = match[1].split(',').map(item => item.trim().replace(/^'|'$/g, ''));
  assert.equal(items.length, 12, 'arabic mobile labels must cover all 12 slots');
  for (const item of items) {
    assert.ok(item.trim(), 'empty arabic mobile label');
    assert.doesNotMatch(item, CJK, 'arabic mobile label contains CJK: ' + item);
  }
});

test('the saved-decision toast splits preset reasons from free text', () => {
  const html = readFileSync(path.join(frontend, 'index.html'), 'utf8');
  const toastLine = html.match(/include: T\('✓ 已纳入《\{0\}》', name\), exclude: T\('✗ 已排除《\{0\}》 · 理由：\{1\}', name, (\w+)\)/);
  assert.ok(toastLine, 'decision toast no longer renders the reason through the display split');
  assert.equal(toastLine[1], 'reasonText', 'the toast must use the split display value, not the raw reason');
  const splitAt = html.indexOf('const reasonPreset');
  assert.ok(splitAt > 0, 'preset detection is missing from the decision save path');
  const splitBlock = html.slice(splitAt, splitAt + 400);
  assert.ok(splitBlock.includes("option.value === reason && !option.hasAttribute('data-library')"),
    'preset detection must exclude reusable-library options (user text stays verbatim)');
});
