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
/* One server-message row spells its placeholder "{library_id, revision}" and
 * the page shows that text verbatim in every language; the comma is content. */
const NAMES_ALLOWED = new Set(['library_id, revision']);

function entriesOf(file) {
  const collected = [];
  const RFLang = {
    register(arg) {
      for (const entry of Array.isArray(arg) ? arg : [arg]) collected.push(entry);
    },
  };
  const window = {};
  const document = { addEventListener() {}, getElementById() { return null; },
    querySelector() { return null; } };
  runInNewContext(readFileSync(path.join(frontend, file), 'utf8'), { window, RFLang, document },
    { filename: file });
  return collected;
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
  const hints = serbianOf('只用于重复判断与合并字段冲突', true);
  assert.equal(hints.length, 1);
  assert.ok(hints[0].includes('https://api.typesafe.ai'), `url transliterated: ${hints[0]}`);
  assert.ok(hints[0].includes('Jev'), `brand transliterated: ${hints[0]}`);
  assert.equal(serbianOf('解压复算包后，在该目录中运行 Rscript run_analysis.R。').filter(
    sr => sr.includes('Rscript run_analysis.R')).length, 1);
});

test('placeholder names stay interpolatable and match the Chinese slot in every language', () => {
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
        if (!NAME_OK.test(name) && !NAMES_ALLOWED.has(name)) {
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
  assert.ok(checked > 5000, `parsed only ${checked} dictionary rows`);
  assert.deepEqual(problems, [], `\n${problems.join('\n')}`);
});
