/* Arabic coverage of the preview-owned positional tables.
   The four preview modules keep positional copy tables whose language list has
   no Arabic slot; without a per-module Arabic table a lookup would fall through
   to the product registry and render Chinese. This pin loads each table and
   asserts every key resolves to an Arabic string free of CJK characters. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const root = path.resolve(__dirname, '../..');
const read = file => fs.readFileSync(path.join(root, 'custom_frontend', file), 'utf8');
const CJK = /[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]/;

function evalSlice(source, fromMarker, toMarker, exportExpr) {
  const start = source.indexOf(fromMarker);
  const end = source.indexOf(toMarker, start);
  assert.ok(start >= 0 && end > start, fromMarker);
  const script = source.slice(start, end) + `\nglobalThis.__X__ = ${exportExpr};`;
  const context = vm.createContext({globalThis: {}});
  context.globalThis = context.globalThis;
  vm.runInContext(script, context);
  return context.globalThis.__X__ || context.__X__;
}

test('home-layout: every preview label has an Arabic string without CJK', () => {
  const source = read('home-layout.js');
  const {arabic, translations, languages} = evalSlice(source,
    'const languages', '\n  const tr =', '{arabic, translations, languages}');
  for (const key of Object.keys(translations)) {
    assert.ok(arabic[key], `阿语缺串：${key.slice(0, 24)}`);
    assert.doesNotMatch(arabic[key], CJK, `阿语串含中日韩字符：${key.slice(0, 24)}`);
  }
  assert.equal(languages.length, 9);
  for (const row of Object.values(translations)) assert.equal(row.length, 9);
});

test('Arabic font names distinguish serif families and use an Arabic reading sample', () => {
  const source = read('typography-settings.js');
  const {arabic} = evalSlice(source,
    'const languages = [', 'let block, select', '{arabic}');
  assert.match(arabic.sans, /Noto Sans SC.*[\u0621-\u064a]/);
  assert.match(arabic.serif, /Noto Serif SC.*[\u0621-\u064a]/);
  assert.match(arabic.preview, /[\u0621-\u064a].*0123456789/);
});

test('typography-settings: every dictionary key has an Arabic string without CJK', () => {
  const source = read('typography-settings.js');
  const {arabic, dictionary} = evalSlice(source,
    'const languages = [', 'let block, select', '{arabic, dictionary}');
  for (const key of Object.keys(dictionary)) {
    assert.ok(arabic[key], `阿语缺串：${key}`);
    assert.doesNotMatch(arabic[key], CJK, `阿语串含中日韩字符：${key}`);
    assert.equal(dictionary[key].length, 10);
  }
});

test('workflow-layout: Arabic toggle words cover the positional word table', () => {
  const source = read('workflow-layout.js');
  const {arabicWords, words} = evalSlice(source,
    'const words = {', '\n  const text =', '{arabicWords, words}');
  for (const key of Object.keys(words)) {
    assert.ok(arabicWords[key], `阿语缺串：${key}`);
    assert.doesNotMatch(arabicWords[key], CJK, `阿语串含中日韩字符：${key}`);
  }
});

test('workspace-presentation keeps an Arabic branch for its copy table', () => {
  const source = read('workspace-presentation.js');
  assert.match(source, /=== 'ar'/);
  assert.match(source, /arabicCopy/);
});

test('study-design names and badge templates have Arabic in the registry', () => {
  const arabicLocale = read('arabic_locale.js');
  for (const zh of ['随机对照试验', '队列研究', '病例对照', '横断面研究', '诊断准确性',
    'Meta 分析', '系统综述', '质性研究', '混合方法', '调查研究', '话语/语料分析', '未识别',
    '本地关键词规则判定为「{0}」（命中：{1}）。仅供参考，请人工核对。', '研究设计（本地规则）']) {
    assert.ok(arabicLocale.includes(`'${zh}':`), `阿语缺条目：${zh}`);
  }
});
