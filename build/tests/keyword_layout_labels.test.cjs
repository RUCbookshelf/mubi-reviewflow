'use strict';
/* The compact keyword set editor shows every text in the language of the
 * interface. Its script (custom_frontend/keyword-layout.js) may only contain
 * Chinese string literals that are handed to its translate helper t(), that
 * sit in one of the text tables the helper reads at run time, or that are
 * default terms offered to every set (data the user edits, not interface
 * text). Each of those texts needs a ten-language row with the same
 * placeholders in every slot and an Arabic entry, and the row is registered
 * by its key only: nothing else shows these translations, and global slots
 * would take over any other screen that shows the same text.
 * Read-only: no browser, no network, nothing outside the repository. */
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const { test } = require('node:test');

delete process.env.NODE_TEST_CONTEXT;   // the shared model loader must not register its own tests here
const { loadModel, makeSource } = require('./frontend_literal_lookups.test.cjs');

const FRONTEND = path.join(__dirname, '../../custom_frontend');
const EDITOR = 'custom_frontend/keyword-layout.js';
const CODE = 0;                                           // mask value of plain code in makeSource()
const CJK = /[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]/;
const HELPER = 't';                                       // the translate helper of the editor
const TEXT_TABLES = ['SET_STATUS', 'LIST_ITEM_LABEL'];    // shown through the helper
const TERM_LISTS = ['commonTerms'];                       // default terms: data, not interface text
const SLOTS = 10;

function lineOf(source, offset) {
  let low = 0, high = source.lineStarts.length - 1;
  while (low < high) {
    const mid = (low + high + 1) >> 1;
    if (source.lineStarts[mid] <= offset) low = mid; else high = mid - 1;
  }
  return low + source.lineBase;
}

/* Start offset of the literal every position belongs to, so a backward walk
 * never reads a bracket that sits inside a string. */
function literalStarts(source) {
  const owner = new Int32Array(source.text.length).fill(-1);
  for (const [start, literal] of source.strings) for (let i = start; i < literal.end; i += 1) owner[i] = start;
  return owner;
}

/* Offset of the bracket that closes the one at openPos, or -1 (code only). */
function closingBracket(source, openPos) {
  const want = { '[': ']', '{': '}', '(': ')' }[source.text[openPos]];
  let depth = 0;
  for (let i = openPos; i < source.text.length; i += 1) {
    if (source.mask[i] !== CODE) continue;
    const char = source.text[i];
    if (char === '[' || char === '{' || char === '(') depth += 1;
    else if (char === ']' || char === '}' || char === ')') {
      depth -= 1;
      if (depth === 0 && char === want) return i;
    }
  }
  return -1;
}

/* The declaration `const NAME = <bracket>…` as a span of offsets, or null. */
function declarationSpan(source, name) {
  const match = new RegExp('\\bconst\\s+' + name + '\\s*=\\s*').exec(source.text);
  if (!match || source.mask[match.index] !== CODE) return null;
  const open = match.index + match[0].length;
  const close = closingBracket(source, open);
  return close < 0 ? null : { open, close };
}

/* Name of the function whose call encloses an offset, or ''. */
function enclosingCall(source, owner, offset) {
  let depth = 0;
  for (let i = offset - 1; i >= 0; ) {
    if (owner[i] >= 0) { i = owner[i] - 1; continue; }   // skip a whole literal
    if (source.mask[i] !== CODE) { i -= 1; continue; }    // comment or regular expression
    const char = source.text[i];
    if (char === ')') depth += 1;
    else if (char === '(') {
      if (depth === 0) return (/[A-Za-z_$][\w$]*$/.exec(source.text.slice(0, i)) || [''])[0];
      depth -= 1;
    }
    i -= 1;
  }
  return '';
}

/* Where a Chinese literal of the editor belongs: the helper, a table, a term list, or nothing. */
function placeOf(literal) {
  if (enclosingCall(source, owner, literal.start) === HELPER) return 'translate';
  for (const name of [...TEXT_TABLES, ...TERM_LISTS]) {
    const span = spans.get(name);
    if (span && literal.start > span.open && literal.start < span.close) return name;
  }
  return '';
}

const placeholders = value => (String(value).match(/\{\d+\}/g) || []).sort().join(',');
const shown = literal => !TERM_LISTS.includes(placeOf(literal));

const source = makeSource(EDITOR, 'file', fs.readFileSync(path.join(FRONTEND, path.basename(EDITOR)), 'utf8'), 1);
const owner = literalStarts(source);
const spans = new Map([...TEXT_TABLES, ...TERM_LISTS].map(name => [name, declarationSpan(source, name)]));
const literals = [...source.strings]
  .filter(([, literal]) => CJK.test(literal.value))
  .map(([start, literal]) => ({ ...literal, start, line: lineOf(source, start) }));
const model = loadModel(FRONTEND);
const scope = { window: { RFLang: { register() {}, get: () => 'ar', set() {} } } };
scope.RFLang = scope.window.RFLang;
vm.runInNewContext(fs.readFileSync(path.join(FRONTEND, 'arabic_locale.js'), 'utf8'), scope, { filename: 'arabic_locale.js' });
const arabic = scope.window.RFArabic;

test('the keyword editor hands every Chinese literal to its translate helper, a text table or the default terms', () => {
  for (const name of [...TEXT_TABLES, ...TERM_LISTS]) assert.ok(spans.get(name), `${name} is no longer declared in ${EDITOR}; update this suite`);
  const stray = literals.filter(literal => !placeOf(literal));
  assert.deepEqual(stray.map(literal => `${EDITOR}:${literal.line}: ${literal.value}`), [],
    'Chinese literals that never reach a translate call');
  const translated = literals.filter(literal => placeOf(literal) === 'translate');
  assert.ok(translated.length >= 20, `only ${translated.length} literals reach ${HELPER}(); the editor lost its translate calls`);
  for (const name of TEXT_TABLES) assert.ok(literals.some(literal => placeOf(literal) === name), `${name} holds no text any more`);
});

test('every text of the keyword editor has a ten-language row with matching placeholders and an Arabic entry', () => {
  const problems = [];
  for (const literal of literals.filter(shown)) {
    const where = `${EDITOR}:${literal.line} ${literal.value}`;
    const row = model.dict.get(literal.value);
    if (!Array.isArray(row) || row[0] !== literal.value) { problems.push(`${where}: no ten-language row keyed by this text`); continue; }
    const slots = row.slice(0, SLOTS);
    if (slots.length < SLOTS || slots.some(slot => typeof slot !== 'string' || !slot.trim())) problems.push(`${where}: fewer than ${SLOTS} filled slots`);
    const wanted = placeholders(literal.value);
    slots.forEach((slot, index) => { if (placeholders(slot) !== wanted) problems.push(`${where}: slot ${index} has placeholders {${placeholders(slot)}} instead of {${wanted}}`); });
    const entry = arabic.get(literal.value);
    if (typeof entry !== 'string' || !entry.trim()) problems.push(`${where}: no Arabic entry`);
    else if (placeholders(entry) !== wanted) problems.push(`${where}: the Arabic entry has placeholders {${placeholders(entry)}} instead of {${wanted}}`);
  }
  assert.deepEqual(problems, []);
});

test('the rows added for the keyword editor are registered by key only', () => {
  // Three texts belong to rows that other screens registered long ago; only
  // the rows that came with the editor are held to the key-only rule.
  const sharedRows = ['已激活', '删除', '关键词'];
  const globalRows = [];
  for (const literal of literals.filter(shown)) {
    const { value } = literal;
    if (sharedRows.includes(value)) continue;
    const row = model.dict.get(value);
    if (!Array.isArray(row) || row[0] !== value) continue;   // reported by the test above
    const global = row.slice(1).some(slot => typeof slot === 'string' && slot && slot !== value && model.dict.get(slot) === row);
    if (global) globalRows.push(value);
  }
  assert.deepEqual(globalRows, [], 'translations of these rows became global keys; register them with aliasOnly');
});

test('the English texts of the keyword editor render without Chinese', () => {
  const left = [];
  for (const literal of literals.filter(shown)) {
    const english = String(model.dict.get(literal.value)?.[1] ?? '').replace(/\{(\d+)\}/g, (_, index) => ['3', '12'][Number(index)] ?? '9');
    if (!english || CJK.test(english)) left.push(`${EDITOR}:${literal.line} ${literal.value} -> ${english}`);
  }
  assert.deepEqual(left, []);
});
