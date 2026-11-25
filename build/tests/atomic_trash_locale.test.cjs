const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

test('trash errors are available in every supported language', () => {
  const root = path.resolve(__dirname, '../..');
  const source = fs.readFileSync(path.join(root, 'custom_frontend/batch6_locale.js'), 'utf8');
  let rows;
  vm.runInNewContext(source, {RFLang: {register(value) { rows = value; }}});
  for (const key of ['tasks.trash_move_failed', 'tasks.trash_cross_volume']) {
    const row = rows.find(entry => entry.aliases.includes(key));
    assert.ok(row, key);
    assert.equal(row.length, 10);
    assert.ok(row.every(value => typeof value === 'string' && value.trim()));
  }
  const html = fs.readFileSync(path.join(root, 'custom_frontend/index.html'), 'utf8');
  assert.match(html, /batch6_locale\.js\?v=20261121-r8-rebind-20261125-trash/);
});
