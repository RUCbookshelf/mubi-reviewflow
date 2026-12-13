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

/* Chinese source strings (first slot) of a key + ten translations dictionary. */
function sourceStrings(file) {
  const strings = new Set();
  const RFLang = {
    register(entries) {
      for (const entry of entries) if (Array.isArray(entry) && typeof entry[0] === 'string') strings.add(entry[0]);
    },
  };
  runInNewContext(readFileSync(path.join(frontend, file), 'utf8'), { window: { RFLang }, RFLang }, { filename: file });
  return [...strings];
}

function corpusIncludes(text) {
  for (const file of ['import_review_refined_locale.js', 'workflow_locale.js', 'import_export_help_locale.js', 'review_corrections_locale.js']) {
    if (readFileSync(path.join(frontend, file), 'utf8').includes('"' + text + '"')) return true;
  }
  return false;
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

test('every source string of the corrections and report-split dictionaries has an arabic entry', () => {
  // The arabic lookup falls back to English when neither the alias nor the Chinese source
  // string of a row is in the table, so the dialog has to be covered row by row.
  const entries = loadArabicDictionary();
  const brand = /\b(?:DOI|PRISMA|PDF)\b/g;
  for (const [file, minimum] of [['review_corrections_locale.js', 185], ['report_split_locale.js', 35]]) {
    const strings = sourceStrings(file);
    assert.ok(strings.length >= minimum, file + ' shrank to ' + strings.length + ' source strings; re-pin this test');
    for (const zh of strings) {
      const value = entries[zh];
      assert.ok(typeof value === 'string' && value.trim(), file + ': missing arabic entry for: ' + zh);
      assert.doesNotMatch(value, CJK, file + ': arabic value contains CJK: ' + zh);
      assert.doesNotMatch(value.replace(brand, ''), LATIN, file + ': arabic value contains latin text: ' + zh);
    }
  }
});

test('arabic dictionary covers the import-corrections and report-split label keys', () => {
  const entries = loadArabicDictionary();
  const aliasKeys = [
    'shared_original_kept', 'shared_original', 'payloads_removed', 'payloads_kept',
    'attachments_removed', 'restore_unavailable_superseded', 'restore_unavailable_restored',
    'restore_unavailable_purged', 'restore_unavailable_not_withdrawn', 'studies_affected',
    'reports_affected', 'links_updated', 'decisions_affected', 'attachments_affected',
    'annotations_affected', 'coding_values_affected', 'set_report_source', 'set_source',
    'source_unrecorded', 'source_unrecorded_help', 'source_not_correctable',
    'source_record_conflict', 'unknown_source', 'source_choose',
    'source', 'keep_source_unrecorded', 'inherited_source',
  ];
  for (const key of aliasKeys) {
    const value = entries[key];
    assert.ok(typeof value === 'string' && value.trim(), 'missing arabic entry: ' + key);
    assert.doesNotMatch(value, CJK, 'arabic value contains CJK: ' + key);
  }
});

test('arabic dictionary covers the merge-flow and import-report strings', () => {
  const refined = readFileSync(path.join(frontend, 'import_review_refined_locale.js'), 'utf8');
  const entries = loadArabicDictionary();
  const zhKeys = ['已并入记录 #{0}', '独立保留', '已并入 {0} 条记录', '至少勾选两条记录，才能把它们合并到一条保留记录。',
    '再勾选一条记录，然后选择要保留的记录。', '请选择合并后要保留的主记录。',
    '每条记录都分别保留并完成本次核验；无需勾选记录即可使用。',
    '记录 #{0} 上已保存的筛选决定、编码值或笔记留在该记录上。',
    '上次核验涉及的记录之后已有变更，该步骤已无法撤销。', '导入报告未能刷新。'];
  for (const key of zhKeys) {
    assert.ok(refined.includes(key), 'source string left the locale file, re-pin this test: ' + key);
    const value = entries[key];
    assert.ok(typeof value === 'string' && value.trim() && !CJK.test(value), 'missing arabic entry: ' + key);
  }
  // English-keyed merge strings resolve through the row chain (row[1] -> row[0]).
  const chain = [['保留记录', 'Retained record'], ['已确认重复', 'Duplicate confirmed'], ['不是重复', 'Not duplicates']];
  for (const [zh, en] of chain) {
    assert.ok(refined.includes('"' + en + '"') || corpusIncludes(en), 'english key must exist in a locale row: ' + en);
    const value = entries[zh];
    assert.ok(typeof value === 'string' && value.trim() && !CJK.test(value), 'missing arabic entry for chain key: ' + zh);
  }
  const storageKeys = ['迁移将在下次启动时执行。可点击「重启软件」，或退出应用后重新打开。', '重启应用后生效'];
  for (const key of storageKeys) {
    const value = entries[key];
    assert.ok(typeof value === 'string' && value.trim() && !CJK.test(value), 'missing arabic entry: ' + key);
  }
});

test('arabic dictionary covers the screening reading-tools and completion leftovers', () => {
  const entries = loadArabicDictionary();
  const keys = ['阅读帮助', '批量获取', 'reading.note', 'reading.note_saved', '查找选项', '专注阅读',
    '退出专注', '按 Esc 退出专注阅读', '当前范围初筛已完成。', '前往导出 →', '纳入 {0}', '排除 {0}',
    '核验疑似重复', '重新打乱剩余记录',
    '✓ 复筛纳入《{0}》', '✗ 复筛排除《{0}》 · 理由：{1}', '🎉 复筛队列全部完成'];
  for (const key of keys) {
    const value = entries[key];
    assert.ok(typeof value === 'string' && value.trim(), 'missing arabic entry: ' + key);
    assert.doesNotMatch(value, CJK, 'arabic value contains CJK: ' + key);
  }
});

test('arabic dictionary covers identity-group buttons and split-report labels', () => {
  const entries = loadArabicDictionary();
  const keys = ['import.identity.same', 'import.identity.separate', 'import.identity.same_saved',
    'import.identity.separate_saved', 'report_split.no_selection', 'import_correction.reason',
    '计数待确认', '会议论文', '期刊论文', '图书', '图书章节', '学位论文', '报告', '其他',
    'Merge selected duplicates', 'Retained record', 'Select for duplicate merge',
    'Not duplicates — keep all', 'Finish review and keep remaining records',
    'Primary record to keep after merging', 'Select only the records for the same publication',
    'View original source record'];
  for (const key of keys) {
    const value = entries[key];
    assert.ok(typeof value === 'string' && value.trim(), 'missing arabic entry: ' + key);
    assert.doesNotMatch(value, CJK, 'arabic value contains CJK: ' + key);
  }
});

test('the full-text saved-decision toast splits preset reasons from free text', () => {
  const html = readFileSync(path.join(frontend, 'index.html'), 'utf8');
  const toastLine = html.match(/include: T\('✓ 复筛纳入《\{0\}》', name\), exclude: T\('✗ 复筛排除《\{0\}》 · 理由：\{1\}', name, (\w+)\)/);
  assert.ok(toastLine, 'full-text decision toast no longer renders the reason through the display split');
  assert.equal(toastLine[1], 'reasonText', 'the full-text toast must use the split display value, not the raw reason');
  const ftAt = html.indexOf('const reasonPresetFt');
  assert.ok(ftAt > 0, 'full-text preset detection is missing from the decision save path');
  const ftBlock = html.slice(ftAt, ftAt + 400);
  assert.ok(ftBlock.includes("option.value === reason && !option.hasAttribute('data-library')"),
    'full-text preset detection must exclude reusable-library options');
});

test('arabic dictionary covers the line of an ended task library tidying on the import page', () => {
  const entries = loadArabicDictionary();
  const rows = readFileSync(path.join(frontend, 'interface_locale.js'), 'utf8');
  const script = readFileSync(path.join(frontend, 'library_compaction.js'), 'utf8');
  /* What the line under the refusal of an import says once the pass that held it is over. */
  const keys = ['任务库整理完了，可以重新导入了。', '整理停下了，任务库和整理前一样，可以重新导入了。',
    '整理中途停下了，下次打开任务时会重新检查；现在可以重新导入了。'];
  for (const key of keys) {
    assert.ok(script.includes(key), 'the line left the page script, re-pin this test: ' + key);
    assert.ok(rows.includes(key), 'the line is not in the interface dictionary: ' + key);
    const value = entries[key];
    assert.ok(typeof value === 'string' && value.trim(), 'missing arabic entry: ' + key);
    assert.doesNotMatch(value, CJK, 'arabic value contains CJK: ' + key);
  }
});
