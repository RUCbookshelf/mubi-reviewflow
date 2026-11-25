const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

test('transfer previews show search coverage, omitted monitoring and missing backup', async () => {
  const buttons = new Map();
  const copies = [];
  const element = (tag = 'div', attrs = {}) => ({tag, ...attrs, files: tag === 'input' && attrs.type === 'file' ? [{}] : [],
    append() {}, prepend() {}, before() {}, replaceChildren() {}, addEventListener() {}, remove() {}, click() {}});
  const document = {head: element(), body: element(), querySelector: () => element(),
    getElementById: () => element(), addEventListener() {}};
  const ui = {active: true, busy: false, actions: element(), content: element(), status: element(),
    setBusy(value) { this.busy = value; }};
  const dialog = {
    text(tag, key) { copies.push(key); return element(tag); },
    literal(tag) { return element(tag); },
    button(key, callback) { const node = element('button'); buttons.set(key, callback); return node; },
    context: () => 'current', open: () => ui
  };
  const preflight = {features: ['search_state'], search_backup: 'missing', source_task: {screeners: []},
    members: [], fulltexts: {}, total_bytes: 0, package_sha256: 'abc'};
  const scope = {window: {RFTaskDialog: dialog}, document, el: element,
    S: {task: {task_id: 'synthetic', name: 'Synthetic'}, user: {}, page: 'home'},
    AUTH_TOKEN: 'test', WorkflowControls: {guard: async () => true},
    RFLang: {get: () => 'en'}, T: key => key, api: async () => preflight,
    FormData: class { append() {} }, Intl, URL, setTimeout, console};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../../custom_frontend/task_transfer.js'), 'utf8'), scope);
  await buttons.get('taskPackage.package.entry')();
  for (const key of ['taskPackage.package.searchIncluded', 'taskPackage.package.portability', 'taskPackage.package.backupMissing']) {
    assert.ok(copies.includes(key), `export preview omitted ${key}`);
  }
  copies.length = 0;
  await buttons.get('taskPackage.import.entry')();
  await buttons.get('taskPackage.import.preview')();
  for (const key of ['taskPackage.package.searchIncluded', 'taskPackage.package.portability', 'taskPackage.package.backupMissing']) {
    assert.ok(copies.includes(key), `import preview omitted ${key}`);
  }
  copies.length = 0;
  preflight.features = [];
  preflight.search_backup = 'not_required';
  await buttons.get('taskPackage.import.preview')();
  assert.ok(copies.includes('taskPackage.package.searchMissing'));
  assert.ok(!copies.includes('taskPackage.package.searchIncluded'));
});

test('all search package notices exist in ten locales', () => {
  let entries;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../../custom_frontend/batch6_locale.js'), 'utf8'),
    {RFLang: {register(value) { entries = value; }}});
  for (const key of ['searchIncluded', 'searchMissing', 'portability', 'backupMissing']) {
    const row = entries.find(item => item.aliases.includes('taskPackage.package.' + key));
    assert.ok(row && row.length === 10 && row.every(value => typeof value === 'string' && value.length > 0), key);
  }
});
