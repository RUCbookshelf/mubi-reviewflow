'use strict';
/* Every dictionary slot must keep placeholders the page can interpolate: the
 * name inside {...} may only use ASCII letters, digits and underscores, and
 * the set of non-numeric placeholder names must match the Chinese slot of the
 * row. This guards the Serbian Cyrillic conversion, which once rewrote {id}
 * into Cyrillic so the page printed the raw placeholder instead of the value. */
const { readFileSync, readdirSync } = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const { test } = require('node:test');
const { runInNewContext } = require('node:vm');

const frontend = path.join(__dirname, '../../custom_frontend');
const CJK = /[\u3400-\u9fff]/;
const PLACEHOLDER = /\{[^{}]*\}/g;
const NAME_OK = /^\d+$|^[A-Za-z_][A-Za-z0-9_]*$/;

function entriesOf(file) {
  const collected = [];
  const RFLang = {
    register(arg) {
      for (const entry of Array.isArray(arg) ? arg : [arg]) collected.push(entry);
    },
  };
  /* Seven dictionaries register through window.RFLang, so the sandbox needs the
   * same handle on window as the page has. */
  const window = { RFLang };
  const document = { addEventListener() {}, getElementById() { return null; },
    querySelector() { return null; } };
  runInNewContext(readFileSync(path.join(frontend, file), 'utf8'), { window, RFLang, document },
    { filename: file });
  return collected;
}

/* mobile_concept_locale.js never registers: it hangs a plain label table off
 * window.RFMobileLabels. Turn it into rows so it is checked like the rest. */
const LANG_BY_CODE = { 'zh-CN': 0, en: 1, fr: 2, ru: 3, es: 4, ja: 5, pt: 6, de: 7, sr: 8, ko: 9 };
function mobileRows() {
  const window = {};
  runInNewContext(readFileSync(path.join(frontend, 'mobile_concept_locale.js'), 'utf8'),
    { window }, { filename: 'mobile_concept_locale.js' });
  const labels = window.RFMobileLabels || {};
  assert.ok(Object.keys(labels).length > 20, 'window.RFMobileLabels went missing');
  return Object.entries(labels).map(([en, langs]) => {
    const slots = [];
    for (const [code, index] of Object.entries(LANG_BY_CODE)) slots[index] = langs[code];
    if (!slots[1]) slots[1] = en;
    return { file: 'mobile_concept_locale.js', slots };
  });
}

function slotsOf(entry) {
  const keys = Object.keys(entry).map(Number).filter(Number.isFinite).sort((a, b) => a - b);
  return keys.map(k => entry[k]);
}

function inlineTables() {
  const html = readFileSync(path.join(frontend, 'index.html'), 'utf8');
  const rows = [];
  for (const name of ['rows', 'APP_ROWS', 'PRISMA_ROWS']) {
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
    for (const row of table) rows.push({ file: 'index.html ' + name, slots: row });
  }
  return rows;
}

function allRows() {
  const rows = [];
  for (const file of readdirSync(frontend).sort()) {
    if (!file.endsWith('_locale.js')) continue;
    for (const entry of entriesOf(file)) {
      rows.push({ file, slots: slotsOf(entry) });
    }
  }
  rows.push(...inlineTables());
  rows.push(...mobileRows());
  return rows;
}

function placeholdersOf(text) {
  return String(text).match(PLACEHOLDER) || [];
}

/* The Cyrillic conversion once rewrote English cells, brand names and one
 * endpoint URL as well; these cells must stay exactly as restored. */
test('english cells, brand names and the endpoint url stay latin in the serbian slot', () => {
  const rows = allRows();
  function serbianOf(zhText, prefix) {
    const found = [];
    for (const row of rows) {
      const keys = Object.keys(row.slots).map(Number).filter(Number.isFinite).sort((a, b) => a - b);
      const zhIndex = keys.find(k => typeof row.slots[k] === 'string' && CJK.test(row.slots[k]));
      if (zhIndex === undefined) continue;
      const zh = String(row.slots[zhIndex]);
      if (prefix ? zh.startsWith(zhText) : zh === zhText) found.push(row.slots[zhIndex + 8]);
    }
    return found;
  }
  assert.deepEqual(serbianOf('响应接口'), ['Responses API']);
  assert.deepEqual(serbianOf('参考标准'), ['Reference standard', 'Reference standard']);
  assert.deepEqual(serbianOf('结局测量'), ['measurement of outcome', 'measurement of outcome']);
  assert.deepEqual(serbianOf('失效安全数 N={0}。'), ['Fail-safe N={0}.']);
  assert.deepEqual(serbianOf('© 2026 木笔 ReviewFlow'), ['© 2026 Mubi ReviewFlow']);
  const hints = serbianOf('仅用于判断重复记录和处理合并时的字段冲突', true);
  assert.equal(hints.length, 1);
  assert.ok(hints[0].includes('https://api.typesafe.ai'), `url transliterated: ${hints[0]}`);
  assert.ok(hints[0].includes('Jev'), `brand transliterated: ${hints[0]}`);
  assert.equal(serbianOf('解压复算包后，在该目录中运行 Rscript run_analysis.R。').filter(
    sr => sr.includes('Rscript run_analysis.R')).length, 1);
});

test('placeholder names stay interpolatable and match the Chinese slot in every language', {timeout: 5000}, () => {
  const problems = [];
  let checked = 0;
  for (const row of allRows()) {
    const slots = row.slots.filter(v => typeof v === 'string');
    if (!slots.length) continue;
    checked += 1;
    const zhIndex = row.slots.findIndex(v => typeof v === 'string' && CJK.test(v));
    const zh = zhIndex >= 0 ? row.slots[zhIndex] : null;
    const zhNames = new Set(zh === null ? []
      : placeholdersOf(zh).map(p => p.slice(1, -1)).filter(n => !/^\d+$/.test(n)));
    for (const value of slots) {
      for (const token of placeholdersOf(value)) {
        const name = token.slice(1, -1);
        if (!NAME_OK.test(name)) {
          problems.push(`${row.file} zh="${String(zh).slice(0, 40)}" slot="${value.slice(0, 60)}" ` +
            `placeholder {${name}} is not interpolatable`);
          continue;
        }
        if (zh !== null && !/^\d+$/.test(name) && !zhNames.has(name)) {
          problems.push(`${row.file} zh="${String(zh).slice(0, 40)}" slot="${value.slice(0, 60)}" ` +
            `placeholder {${name}} is missing from the Chinese slot`);
        }
      }
    }
    if (zh !== null) {
      for (const name of zhNames) {
        for (const value of slots) {
          const names = placeholdersOf(value).map(p => p.slice(1, -1))
            .filter(n => !/^\d+$/.test(n));
          if (!names.includes(name)) {
            problems.push(`${row.file} zh="${String(zh).slice(0, 40)}" has placeholder {${name}} ` +
            `that a slot "${value.slice(0, 60)}" lacks`);
            break;
          }
        }
      }
    }
  }
  assert.ok(checked > 6000, `parsed only ${checked} dictionary rows`);
  assert.deepEqual(problems, [], `\n${problems.join('\n')}`);
});

const LANGUAGES = ['zh', 'en', 'fr', 'ru', 'es', 'ja', 'pt', 'de', 'sr', 'ko'];
/* A translation may order the placeholders by its own word order; every row
 * whose order differs from the Chinese slot must be listed here with the
 * exact expected sequence and the reason, so copying the names position by
 * position from the Chinese slot cannot come back. */
const ORDER_EXCEPTIONS = [
  { file: 'search_strategy_locale.js', lang: 'en', zh: '{database} 的定稿 #{strategy_id} 缺少命中数。',
    seq: ['strategy_id', 'database'], reason: 'the sentence names the strategy number before its database' },
  { file: 'search_strategy_locale.js', lang: 'fr', zh: '{database} 的定稿 #{strategy_id} 缺少命中数。',
    seq: ['strategy_id', 'database'], reason: 'as in English' },
  { file: 'search_strategy_locale.js', lang: 'ru', zh: '{database} 的定稿 #{strategy_id} 缺少命中数。',
    seq: ['strategy_id', 'database'], reason: 'as in English' },
  { file: 'search_strategy_locale.js', lang: 'es', zh: '{database} 的定稿 #{strategy_id} 缺少命中数。',
    seq: ['strategy_id', 'database'], reason: 'as in English' },
  { file: 'search_strategy_locale.js', lang: 'pt', zh: '{database} 的定稿 #{strategy_id} 缺少命中数。',
    seq: ['strategy_id', 'database'], reason: 'as in English' },
  { file: 'search_strategy_locale.js', lang: 'de', zh: '{database} 的定稿 #{strategy_id} 缺少命中数。',
    seq: ['strategy_id', 'database'], reason: 'as in English' },
  { file: 'search_strategy_locale.js', lang: 'sr', zh: '{database} 的定稿 #{strategy_id} 缺少命中数。',
    seq: ['strategy_id', 'database'], reason: 'the Serbian sentence follows the English word order' },
  { file: 'search_strategy_locale.js', lang: 'en', zh: '本次从第 {start} 条起比对 {scanned} 条（共 {total} 条）。剩余 {remaining} 条将在下次从断点继续。',
    seq: ['scanned', 'total', 'start', 'remaining'], reason: 'the compared counts come before the starting hit' },
  { file: 'search_strategy_locale.js', lang: 'fr', zh: '本次从第 {start} 条起比对 {scanned} 条（共 {total} 条）。剩余 {remaining} 条将在下次从断点继续。',
    seq: ['scanned', 'total', 'start', 'remaining'], reason: 'as in English' },
  { file: 'search_strategy_locale.js', lang: 'ru', zh: '本次从第 {start} 条起比对 {scanned} 条（共 {total} 条）。剩余 {remaining} 条将在下次从断点继续。',
    seq: ['scanned', 'total', 'start', 'remaining'], reason: 'as in English' },
  { file: 'search_strategy_locale.js', lang: 'es', zh: '本次从第 {start} 条起比对 {scanned} 条（共 {total} 条）。剩余 {remaining} 条将在下次从断点继续。',
    seq: ['scanned', 'total', 'start', 'remaining'], reason: 'as in English' },
  { file: 'search_strategy_locale.js', lang: 'pt', zh: '本次从第 {start} 条起比对 {scanned} 条（共 {total} 条）。剩余 {remaining} 条将在下次从断点继续。',
    seq: ['scanned', 'total', 'start', 'remaining'], reason: 'as in English' },
  { file: 'search_strategy_locale.js', lang: 'de', zh: '本次从第 {start} 条起比对 {scanned} 条（共 {total} 条）。剩余 {remaining} 条将在下次从断点继续。',
    seq: ['scanned', 'total', 'start', 'remaining'], reason: 'as in English' },
  { file: 'search_strategy_locale.js', lang: 'sr', zh: '本次从第 {start} 条起比对 {scanned} 条（共 {total} 条）。剩余 {remaining} 条将在下次从断点继续。',
    seq: ['scanned', 'total', 'start', 'remaining'], reason: 'the Serbian sentence follows the English word order' },
  { file: 'search_strategy_locale.js', lang: 'ko', zh: '本次从第 {start} 条起比对 {scanned} 条（共 {total} 条）。剩余 {remaining} 条将在下次从断点继续。',
    seq: ['start', 'total', 'scanned', 'remaining'], reason: 'Korean names the total before the compared count' },
  { file: 'search_strategy_locale.js', lang: 'fr', zh: 'ERIC 首次比对正在建立基线：本次比对 {scanned} 条（共 {total_hits} 条），增量 {increment} 条。',
    seq: ['total_hits', 'scanned', 'increment'], reason: 'the total comes before the compared count' },
  { file: 'search_strategy_locale.js', lang: 'ja', zh: 'ERIC 首次比对正在建立基线：本次比对 {scanned} 条（共 {total_hits} 条），增量 {increment} 条。',
    seq: ['total_hits', 'scanned', 'increment'], reason: 'the total comes before the compared count' },
  { file: 'search_strategy_locale.js', lang: 'ko', zh: 'ERIC 首次比对正在建立基线：本次比对 {scanned} 条（共 {total_hits} 条），增量 {increment} 条。',
    seq: ['total_hits', 'scanned', 'increment'], reason: 'the total comes before the compared count' },
  { file: 'batch6_locale.js', lang: 'en', zh: '任务已从列表移除。暂存条目 {staging} 中仍有 {remaining} 项需由管理员清理。',
    seq: ['remaining', 'staging'], reason: 'the sentence says how many items to clean up before where they wait' },
  { file: 'batch6_locale.js', lang: 'fr', zh: '任务已从列表移除。暂存条目 {staging} 中仍有 {remaining} 项需由管理员清理。',
    seq: ['remaining', 'staging'], reason: 'as in English' },
  { file: 'batch6_locale.js', lang: 'ru', zh: '任务已从列表移除。暂存条目 {staging} 中仍有 {remaining} 项需由管理员清理。',
    seq: ['remaining', 'staging'], reason: 'as in English' },
  { file: 'batch6_locale.js', lang: 'es', zh: '任务已从列表移除。暂存条目 {staging} 中仍有 {remaining} 项需由管理员清理。',
    seq: ['remaining', 'staging'], reason: 'as in English' },
  { file: 'batch6_locale.js', lang: 'pt', zh: '任务已从列表移除。暂存条目 {staging} 中仍有 {remaining} 项需由管理员清理。',
    seq: ['remaining', 'staging'], reason: 'as in English' },
  { file: 'batch6_locale.js', lang: 'de', zh: '任务已从列表移除。暂存条目 {staging} 中仍有 {remaining} 项需由管理员清理。',
    seq: ['remaining', 'staging'], reason: 'as in English' },
  { file: 'batch6_locale.js', lang: 'sr', zh: '任务已从列表移除。暂存条目 {staging} 中仍有 {remaining} 项需由管理员清理。',
    seq: ['remaining', 'staging'], reason: 'the Serbian sentence follows the English word order' },
  { file: 'pilot_review_locale.js', lang: 'ja', zh: '查看 {count} 条{direction}',
    seq: ['direction', 'count'], reason: 'Japanese puts the direction before the count' },
  { file: 'pilot_review_locale.js', lang: 'ko', zh: '查看 {count} 条{direction}',
    seq: ['direction', 'count'], reason: 'Korean puts the direction before the count' },
  { file: 'pilot_review_locale.js', lang: 'ja', zh: '已读 {seen} / {total} 条',
    seq: ['total', 'seen'], reason: 'Japanese names the total first' },
  { file: 'pilot_review_locale.js', lang: 'ko', zh: '已读 {seen} / {total} 条',
    seq: ['total', 'seen'], reason: 'Korean names the total first' },
  { file: 'pilot_review_locale.js', lang: 'ja', zh: '第 {current} / {total} 条',
    seq: ['total', 'current'], reason: 'Japanese names the total first' },
  { file: 'pilot_review_locale.js', lang: 'ko', zh: '第 {current} / {total} 条',
    seq: ['total', 'current'], reason: 'Korean names the total first' },
  { file: 'pilot_screening_locale.js', lang: 'ko', zh: '已手选 {curated} 条，设定的样本量为 {size}。请核对两者。',
    seq: ['size', 'curated'], reason: 'Korean names the sample size first' },
  { file: 'assessment_tables_locale.js', lang: 'ja', zh: '已答 {n} / 共 {total} 个评价条目',
    seq: ['total', 'n'], reason: 'Japanese names the answered total before the item count' },
  { file: 'assessment_tables_locale.js', lang: 'ko', zh: '已答 {n} / 共 {total} 个评价条目',
    seq: ['total', 'n'], reason: 'Korean names the answered total before the item count' },
];

test('placeholder order follows each language word order and every divergence is listed', () => {
  const problems = [];
  for (const row of allRows()) {
    const keys = Object.keys(row.slots).map(Number).filter(Number.isFinite).sort((a, b) => a - b);
    const zhIndex = keys.find(k => typeof row.slots[k] === 'string' && CJK.test(row.slots[k]));
    if (zhIndex === undefined) continue;
    const zhSeq = placeholdersOf(row.slots[zhIndex]).map(p => p.slice(1, -1))
      .filter(n => !/^\d+$/.test(n));
    if (!zhSeq.length) continue;
    for (const k of keys) {
      const value = row.slots[k];
      if (k === zhIndex || typeof value !== 'string') continue;
      const lang = LANGUAGES[k - zhIndex] || `slot${k}`;
      const seq = placeholdersOf(value).map(p => p.slice(1, -1)).filter(n => !/^\d+$/.test(n));
      const sameOrder = seq.length === zhSeq.length && seq.every((n, i) => n === zhSeq[i]);
      if (sameOrder) continue;
      const hit = ORDER_EXCEPTIONS.find(e => e.file === row.file && e.lang === lang &&
        String(row.slots[zhIndex]).startsWith(e.zh) && e.seq.length === seq.length &&
        e.seq.every((n, i) => n === seq[i]));
      if (!hit) {
        problems.push(`${row.file} ${lang} "${value.slice(0, 50)}" orders ${JSON.stringify(seq)} ` +
          `while zh orders ${JSON.stringify(zhSeq)}; list this row in ORDER_EXCEPTIONS or fix the names`);
      }
    }
  }
  assert.ok(ORDER_EXCEPTIONS.length >= 30, 'the order exception list lost entries');
  assert.deepEqual(problems, [], `\n${problems.join('\n')}`);
});

test('The long Serbian sign-in copyright uses the localized brand and keeps the author credit', {timeout: 5000}, () => {
  const matches = inlineTables().map(row => row.slots)
    .filter(row => row[0]?.startsWith?.('© 2026 木笔 ReviewFlow · '));
  assert.equal(matches.length, 1);
  const [row] = matches;
  const credit = row[0].split('developed by ')[1];
  assert.ok(credit);
  assert.equal(row[8], '© 2026 Mubi ReviewFlow · Платформа за заједнички одабир литературе. Аутор: ' + credit);
});
