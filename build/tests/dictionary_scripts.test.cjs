'use strict';
/* Every dictionary cell must be written in the scripts of its own language.
 * Latin letters are welcome everywhere, but the Serbian column once leaked
 * Cyrillic into the Korean cells, and one Hangul glyph sat in for a hanzi
 * character inside a Japanese sentence; this suite keeps that class of typo
 * out. Rows are read the way the page registers them: the locale files, the
 * three inline tables of index.html and the mobile label table. */
const { readFileSync, readdirSync } = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const { test } = require('node:test');
const { runInNewContext } = require('node:vm');

const frontend = path.join(__dirname, '../../custom_frontend');
const CJK = /[\u3400-\u9fff]/;
const SCRIPTS = {
  hangul: /[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]/,
  kana: /[\u3040-\u30ff]/,
  hanzi: /[\u4e00-\u9fff]/,
  cyrillic: /[\u0400-\u04ff]/,
};
const OFFSET = { en: 1, fr: 2, ru: 3, es: 4, ja: 5, pt: 6, de: 7, sr: 8, ko: 9 };
/* The scripts a cell of a language may carry; Latin letters pass everywhere. */
const ALLOWED = {
  en: [], fr: [], es: [], pt: [], de: [],
  ru: ['cyrillic'], sr: ['cyrillic'],
  ja: ['hanzi', 'kana'], ko: ['hangul'],
};
/* Product names stay in hanzi in every language - they are the brand of the
 * app (the copyright line, the title row, the icon alt text), not Chinese
 * prose. */
const BRANDS = [/木笔 ?ReviewFlow/g, /木笔WriteLab/g];
/* URLs, backtick commands and {placeholders} are not prose. */
const NOT_PROSE = /https?:\/\/\S+|`[^`]*`|\{[a-z0-9_.]+\}/gi;

function collect(file, rows) {
  const collected = [];
  const RFLang = {
    register(arg) {
      for (const entry of Array.isArray(arg) ? arg : [arg]) collected.push(entry);
    },
  };
  const window = { RFLang };
  const document = { addEventListener() {}, getElementById() { return null; },
    querySelector() { return null; } };
  runInNewContext(readFileSync(path.join(frontend, file), 'utf8'),
    { window, RFLang, document }, { filename: file });
  const isRow = item => typeof item === 'string' && item.includes('|');
  for (const entry of collected) {
    /* A pipe table registers either every row as one string or all its rows as
     * one array: a row's cells are its fields. A dictionary that registers one
     * plain array of strings per row needs no splitting. */
    if (Array.isArray(entry) && entry.length && entry.every(isRow)) {
      for (const row of entry) rows.push({ file, slots: row.split('|') });
    } else if (Array.isArray(entry)) rows.push({ file, slots: entry });
    else if (isRow(entry)) rows.push({ file, slots: entry.split('|') });
  }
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
    for (const row of table) rows.push({ file: `index.html ${name}`, slots: row });
  }
  return rows;
}

function mobileRows() {
  const window = {};
  runInNewContext(readFileSync(path.join(frontend, 'mobile_concept_locale.js'), 'utf8'),
    { window }, { filename: 'mobile_concept_locale.js' });
  const labels = window.RFMobileLabels || {};
  const langByCode = { 'zh-CN': 0, en: 1, fr: 2, ru: 3, es: 4, ja: 5, pt: 6, de: 7, sr: 8, ko: 9 };
  return Object.entries(labels).map(([en, langs]) => {
    const slots = [];
    for (const [code, index] of Object.entries(langByCode)) slots[index] = langs[code];
    if (!slots[1]) slots[1] = en;
    return { file: 'mobile_concept_locale.js', slots };
  });
}

function allRows() {
  const rows = [];
  for (const file of readdirSync(frontend).sort()) {
    if (!file.endsWith('_locale.js')) continue;
    collect(file, rows);
  }
  rows.push(...inlineTables());
  rows.push(...mobileRows());
  return rows;
}

/* The cells of a row written in the script of another language, under one
 * placement of the Chinese cell. */
function wrongCells(slots, zhIndex) {
  const wrong = [];
  for (const [language, offset] of Object.entries(OFFSET)) {
    const cell = slots[zhIndex + offset];
    if (typeof cell !== 'string' || !cell.trim()) continue;
    let shown = cell;
    for (const brand of BRANDS) shown = shown.replace(brand, '');
    shown = shown.replace(NOT_PROSE, '');
    const bad = Object.keys(SCRIPTS).filter(name => SCRIPTS[name].test(shown))
      .filter(name => !ALLOWED[language].includes(name));
    if (bad.length) wrong.push({ language, bad, cell });
  }
  return wrong;
}

test('every dictionary cell stays in the script of its own language', () => {
  const problems = [];
  let checked = 0;
  for (const row of allRows()) {
    const slots = row.slots;
    /* The Chinese cell sits at the start of a row, after a key, or after a key
     * and an empty cell: take the placement under which the fewest cells look
     * wrong, preferring the placement that really holds Chinese. */
    const places = [0, 1, 2].filter(index => slots.length >= index + 10 &&
      typeof slots[index] === 'string');
    const best = places.map(index => ({ index, wrong: wrongCells(slots, index) }))
      .sort((a, b) => a.wrong.length - b.wrong.length ||
        (CJK.test(String(slots[b.index])) ? 1 : 0) - (CJK.test(String(slots[a.index])) ? 1 : 0) ||
        a.index - b.index)[0];
    if (!best) continue;
    checked += 1;
    for (const item of best.wrong) {
      problems.push(`${row.file} ${item.language} cell carries ${item.bad.join('+')} :: ` +
        `zh="${String(slots[best.index]).slice(0, 20)}" cell="${item.cell.slice(0, 70)}"`);
    }
  }
  assert.ok(checked > 7500, `parsed only ${checked} dictionary rows`);
  assert.deepEqual(problems, [], `\n${problems.join('\n')}`);
});
