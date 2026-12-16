'use strict';
/* Two dictionary rows whose Chinese and English slots both differ must never
 * share one Serbian sentence: register() turns every slot string into a
 * dictionary key, so the later row would hand the first row's Serbian text to
 * a different concept. Pinned for Serbian only; equal-translation collisions
 * in the other languages are pre-existing and reported, not pinned. The values
 * are the collisions that already existed when this pin landed (shared section
 * labels and deliberate aliases); everything else must stay unique. */
const { readFileSync, readdirSync } = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const { test } = require('node:test');
const { runInNewContext } = require('node:vm');

const frontend = path.join(__dirname, '../../custom_frontend');
const CJK = /[\u3400-\u9fff]/;
const SR_INDEX_FROM_ZH = 8;
/* Grandfathered at the baseline of the Cyrillic conversion; see the report of
 * that change for the row pairs behind each value. */
const EXEMPT = new Set([
  'Почетна и подешавања',
  'Скрининг',
  'Потребна провера',
  'Логит скала',
  'Није наведено',
  'Врста',
  'За проверу',
  'Потврђени дупликати',
  'Изаберите метод интервала',
  'SD контролне групе',
  'Страница, табела или слика извора',
  'Поређење',
  'Врста прегледа',
  'Модел',
  'Врста рада',
  /* Both are button words: interface 停用 (Deactivate) and the mobile label
   * 停止 (Stop) have shared Заустави since before the Cyrillic conversion;
   * picking a distinct word for one of them needs a translation decision. */
  'Заустави',
]);
/* Values the team review shares with a row of another dictionary on purpose: it names the
 * judgements as the public dictionary does, and its head for the agreement of the assessors
 * reads as the label that says "agree". Both of its rows are registered under their key only. */
const EXEMPT_OF_THE_TEAM_REVIEW = new Set([
  'Извесне забринутости',
  'Слагање',
]);

function collect(file, rows) {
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
  for (const entry of collected) rows.push({ file, slots: entry });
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

function allRows() {
  const rows = [];
  for (const file of readdirSync(frontend).sort()) {
    if (!file.endsWith('_locale.js')) continue;
    collect(file, rows);
  }
  const html = readFileSync(path.join(frontend, 'index.html'), 'utf8');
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
  rows.push(...mobileRows());
  return rows;
}

/* Returns one line per colliding row pair: same Serbian slot value while the
 * Chinese and the English slots both differ. */
function collidingPairs(rows) {
  const byValue = new Map();
  for (const row of rows) {
    const slots = row.slots;
    const keys = Object.keys(slots).map(Number).filter(Number.isFinite).sort((a, b) => a - b);
    const zhIndex = keys.find(k => typeof slots[k] === 'string' && CJK.test(slots[k]));
    if (zhIndex === undefined) continue;
    const srIndex = zhIndex + SR_INDEX_FROM_ZH;
    const sr = slots[srIndex];
    const en = slots[zhIndex + 1];
    if (typeof sr !== 'string' || typeof en !== 'string') continue;
    const list = byValue.get(sr) || [];
    list.push({ file: row.file, zh: slots[zhIndex], en });
    byValue.set(sr, list);
  }
  const out = [];
  for (const [value, list] of byValue) {
    for (let i = 0; i < list.length; i += 1) {
      for (let j = i + 1; j < list.length; j += 1) {
        const a = list[i];
        const b = list[j];
        if (a.zh !== b.zh && a.en !== b.en) {
          out.push({ value, a, b });
        }
      }
    }
  }
  return out;
}

const SYNTHETIC = [
  { file: 'canary', slots: ['甲', 'one', '', '', '', '', '', '', 'Вредност', ''] },
  { file: 'canary', slots: ['乙', 'two', '', '', '', '', '', '', 'Вредност', ''] },
  { file: 'canary', slots: ['丙', 'three', '', '', '', '', '', '', 'Друго', ''] },
];

test('the collision detector itself still fires (canary)', () => {
  const found = collidingPairs(SYNTHETIC);
  assert.equal(found.length, 1, `the canary collision was not detected: ${found.length}`);
  assert.equal(found[0].value, 'Вредност');
});

test('serbian sentences are not shared by rows with different Chinese and English', () => {
  const rows = allRows();
  assert.ok(rows.length > 5000, `parsed only ${rows.length} dictionary rows`);
  const unexcused = collidingPairs(rows).filter(pair => !EXEMPT.has(pair.value) && !EXEMPT_OF_THE_TEAM_REVIEW.has(pair.value));
  const lines = unexcused.map(p =>
    `${p.value} :: ${p.a.file} zh=${p.a.zh.slice(0, 30)} en=${p.a.en.slice(0, 30)} vs ` +
    `${p.b.file} zh=${p.b.zh.slice(0, 30)} en=${p.b.en.slice(0, 30)}`);
  assert.deepEqual(lines, [], `\n${lines.join('\n')}`);
});
