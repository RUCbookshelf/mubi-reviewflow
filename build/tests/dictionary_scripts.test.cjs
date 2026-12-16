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
  zh: ['hanzi', 'kana'],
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
/* A row of a pipe table names its ten languages, so it has at least ten fields; a
 * sentence of one cell may hold a bar as well and is not a row by itself. */
const isPipeRow = item => typeof item === 'string' && item.split('|').length >= 10;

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
  for (const entry of collected) {
    /* A pipe table registers either every row as one string or all its rows as
     * one array: a row's cells are its fields. A dictionary that registers one
     * plain array of strings per row needs no splitting. */
    if (Array.isArray(entry) && entry.length && entry.every(isPipeRow)) {
      for (const row of entry) rows.push({ file, slots: row.split('|') });
    } else if (Array.isArray(entry)) rows.push({ file, slots: entry });
    else if (isPipeRow(entry)) rows.push({ file, slots: entry.split('|') });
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

/* Twelve page scripts register sentences of their own instead of living in a
 * *_locale.js file (one is even named -locale.js with a hyphen). The suite
 * scans every other page script for RFLang.register callers and pins this
 * list: a script that starts registering without being listed here, or one
 * listed here that stopped, is a failure. The row floor per script keeps the
 * static reader below from quietly returning nothing. */
const REGISTERING_PAGE_SCRIPTS = new Map([
  ['ai_suggest.js', 120],
  ['connection_repair.js', 13],
  ['eric_search.js', 20],
  ['living_review.js', 13],
  ['local_storage.js', 45],
  ['offline_banner.js', 4],
  ['offline_reading.js', 15],
  ['pdf_fetch.js', 56],
  ['protocol_designer.js', 9],
  ['study_design_badge.js', 9],
  ['workflow-progress-locale.js', 14],
  ['zotero_import.js', 27],
]);

/* Index of the matching closer, skipping over string literals. */
function balanced(source, start, open, close) {
  let depth = 0;
  for (let index = start; index < source.length; index += 1) {
    const char = source[index];
    if (char === '\'' || char === '"' || char === '`') {
      for (index += 1; index < source.length; index += 1) {
        if (source[index] === '\\') index += 1;
        else if (source[index] === char) break;
      }
      continue;
    }
    if (char === open) depth += 1;
    else if (char === close) {
      depth -= 1;
      if (!depth) return index + 1;
    }
  }
  return -1;
}

/* Statically read the rows a page script registers: take the balanced argument
 * of every RFLang.register( call - an array literal is evaluated as is, a name
 * is resolved to its const/let/var array in the same file. The scripts guard
 * themselves with page checks, so they must not be executed here. */
function staticRows(file, source) {
  const rows = [];
  const call = /\bRFLang\.register\s*\(/g;
  let match;
  while ((match = call.exec(source))) {
    const open = match.index + match[0].length - 1;
    const end = balanced(source, open, '(', ')');
    assert.ok(end > open, `${file}: RFLang.register( is not balanced`);
    let argument = source.slice(open + 1, end - 1).trim();
    if (!argument.startsWith('[')) {
      const definition = new RegExp('\\b(?:const|let|var)\\s+' +
        argument.replace(/[$]/g, '\\$') + '\\s*=\\s*\\[').exec(source);
      assert.ok(definition, `${file}: register argument ${argument} has no array definition`);
      let bracket = source.indexOf('[', definition.index);
      let bracketEnd = balanced(source, bracket, '[', ']');
      /* the registered value may be that array mapped through a member chain */
      let tail = bracketEnd;
      while (source[tail] === '.') {
        const name = /\w+/.exec(source.slice(tail + 1));
        let cursor = tail + 1 + name[0].length;
        while (source[cursor] === ' ') cursor += 1;
        if (source[cursor] === '(') cursor = balanced(source, cursor, '(', ')');
        tail = cursor;
      }
      argument = source.slice(bracket, tail);
    }
    const value = runInNewContext('(' + argument + ')', {}, { timeout: 20000, filename: file });
    for (const entry of Array.isArray(value) ? value : [value]) {
      if (isPipeRow(entry)) rows.push(entry.split('|'));
      else if (Array.isArray(entry)) rows.push(entry);
    }
  }
  return rows;
}

function pageScriptRows(counts) {
  const rows = [];
  for (const [file, floor] of REGISTERING_PAGE_SCRIPTS) {
    const source = readFileSync(path.join(frontend, file), 'utf8');
    const own = staticRows(file, source);
    counts.set(file, own.length);
    assert.ok(own.length > 0 && own.length >= floor,
      `${file}: read ${own.length} rows, the pinned floor is ${floor}`);
    for (const slots of own) rows.push({ file, slots });
  }
  return rows;
}

/* The cells of a row written in the script of another language, under one
 * placement of the Chinese cell. */
function wrongCells(slots, zhIndex) {
  const wrong = [];
  const zhCell = slots[zhIndex];
  if (typeof zhCell === 'string' && zhCell.trim()) {
    /* The Chinese cell may quote Japanese kana or Latin names, but Cyrillic or
     * Hangul in it is always a slip of the keyboard. */
    let zhShown = zhCell;
    for (const brand of BRANDS) zhShown = zhShown.replace(brand, '');
    zhShown = zhShown.replace(NOT_PROSE, '');
    const zhBad = Object.keys(SCRIPTS).filter(name => SCRIPTS[name].test(zhShown))
      .filter(name => !ALLOWED.zh.includes(name));
    if (zhBad.length) wrong.push({ language: 'zh', bad: zhBad, cell: zhCell });
  }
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
  const counts = new Map();
  const rows = [...allRows(), ...pageScriptRows(counts)];
  let checked = 0;
  for (const row of rows) {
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
  assert.ok(checked > 7900, `parsed only ${checked} dictionary rows`);
  assert.deepEqual(problems, [], `\n${problems.join('\n')}`);
});

test('the page scripts that register sentences are exactly the pinned twelve', () => {
  const callers = readdirSync(frontend)
    .filter(file => file.endsWith('.js') && !file.endsWith('_locale.js'))
    .filter(file => /\bRFLang\.register\b/.test(readFileSync(path.join(frontend, file), 'utf8')))
    .sort();
  const extra = callers.filter(file => !REGISTERING_PAGE_SCRIPTS.has(file));
  const missing = [...REGISTERING_PAGE_SCRIPTS.keys()].filter(file => !callers.includes(file));
  assert.deepEqual(extra, [], 'these page scripts now register sentences too; ' +
    `list them in REGISTERING_PAGE_SCRIPTS with a row floor: ${extra}`);
  assert.deepEqual(missing, [], `these listed page scripts no longer register: ${missing}`);
});
