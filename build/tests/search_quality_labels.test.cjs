'use strict';
/* The search-quality dictionaries register their rows under alias keys
 * (search_quality.<key>) and the modules look their labels up by that alias
 * alone. Two dictionaries once shared one key for two different buttons, so
 * the one loaded last silently relabelled the control of the other. Every
 * alias is registered by one row only, and every key a module passes to t()
 * is registered. */
const { readFileSync, readdirSync } = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const { test } = require('node:test');
const { runInNewContext } = require('node:vm');

const frontend = path.join(__dirname, '../../custom_frontend');
const modules = readdirSync(frontend).filter(name => /^search_quality.*\.js$/.test(name)).sort();
const dictionaries = modules.filter(name => name.endsWith('_locale.js'));

function registeredRows() {
  const rows = [];
  for (const name of dictionaries) {
    const collected = [];
    const RFLang = { register: entries => collected.push(...entries) };
    runInNewContext(readFileSync(path.join(frontend, name), 'utf8'),
      { RFLang, window: { RFLang } }, { filename: name });
    assert.ok(collected.length, name + ' registered nothing');
    for (const row of collected) {
      const labels = Object.keys(row).filter(key => /^\d+$/.test(key))
        .sort((a, b) => a - b).map(key => row[key]);
      for (const alias of row.aliases || []) {
        rows.push({ file: name, alias, zh: labels[0], en: labels[1] });
      }
    }
  }
  return rows;
}

test('a search-quality alias is registered by one row only', () => {
  const byAlias = new Map();
  for (const row of registeredRows()) {
    const first = byAlias.get(row.alias);
    assert.ok(!first, `${row.alias} is registered twice: "${first && first.zh}" / "${first && first.en}" in ${first && first.file}`
      + ` and "${row.zh}" / "${row.en}" in ${row.file}`);
    byAlias.set(row.alias, row);
  }
  assert.ok(byAlias.size > 100, 'the dictionaries were not loaded');
});

test('every key the search-quality modules pass to t() is registered', () => {
  const aliases = new Set(registeredRows().map(row => row.alias));
  const missing = [];
  for (const name of modules.filter(name => !dictionaries.includes(name))) {
    const source = readFileSync(path.join(frontend, name), 'utf8');
    for (const match of source.matchAll(/\bt\('([a-z0-9_.]+)'\s*[,)]/g)) {
      if (!aliases.has('search_quality.' + match[1])) missing.push(`${name}: ${match[1]}`);
    }
  }
  assert.deepEqual(missing, []);
});
