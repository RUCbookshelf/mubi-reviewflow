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
  const preflight = {package_type:'handoff', full_backup_allowed:false, schema:'reviewflow.task-package/3', features: ['search_state', 'coding_images'],
    search_backup: 'missing', source_task: {screeners: []}, coding_images: {count:2, skipped:1},
    members_over_limit: true, member_limit: 20_000, over_limit: true,
    members: [], fulltexts: {}, total_bytes: 0, package_sha256: 'abc'};
  const scope = {window: {RFTaskDialog: dialog}, document, el: element,
    S: {task: {task_id: 'synthetic', name: 'Synthetic'}, user: {}, page: 'home'},
    AUTH_TOKEN: 'test', WorkflowControls: {guard: async () => true},
    RFLang: {get: () => 'en'}, T: key => key, api: async () => preflight,
    FormData: class { append() {} }, Intl, URL, setTimeout, console};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../../custom_frontend/task_transfer.js'), 'utf8'), scope);
  await buttons.get('taskPackage.package.entry')();
  assert.ok(!copies.includes('taskPackage.import.workspaceUndo'));
  for (const key of ['taskPackage.package.searchIncluded', 'taskPackage.package.portability',
    'taskPackage.package.backupMissing', 'taskPackage.package.codingImages', 'taskPackage.package.memberLimit']) {
    assert.ok(copies.includes(key), `export preview omitted ${key}`);
  }
  copies.length = 0;
  await buttons.get('taskPackage.import.entry')();
  await buttons.get('taskPackage.import.preview')();
  assert.ok(copies.includes('taskPackage.import.workspaceUndo'));
  const notices = () => copies.filter(key => /\.(?:handoffNotice|backupNotice|legacyPrivacy)$/.test(key));
  assert.deepEqual(notices(), ['taskPackage.package.handoffNotice']);
  for (const key of ['taskPackage.package.searchIncluded', 'taskPackage.package.portability',
    'taskPackage.package.backupMissing', 'taskPackage.package.codingImages']) {
    assert.ok(copies.includes(key), `import preview omitted ${key}`);
  }
  copies.length = 0;
  preflight.package_type = 'backup';
  await buttons.get('taskPackage.import.preview')();
  assert.deepEqual(notices(), ['taskPackage.package.backupNotice']);
  copies.length = 0;
  preflight.features = [];
  preflight.schema = 'reviewflow.task-package/1';
  delete preflight.coding_images;
  delete preflight.package_type;
  preflight.search_backup = 'not_required';
  await buttons.get('taskPackage.import.preview')();
  assert.ok(copies.includes('taskPackage.package.searchMissing'));
  assert.ok(copies.includes('taskPackage.import.legacyCodingImages'));
  assert.ok(copies.includes('taskPackage.import.legacyPrivacy'));
  assert.deepEqual(notices(), ['taskPackage.import.legacyPrivacy']);
  assert.ok(!copies.includes('taskPackage.package.codingImages'));
  assert.ok(!copies.includes('taskPackage.package.searchIncluded'));
});

test('all search package notices exist in ten locales', () => {
  let entries;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../../custom_frontend/batch6_locale.js'), 'utf8'),
    {RFLang: {register(value) { entries = value; }}});
  for (const key of ['package.includeSearch', 'package.searchOmitted', 'package.searchIncluded',
    'package.searchMissing', 'package.portability', 'package.backupMissing', 'package.codingImages',
    'package.memberLimit', 'import.legacyCodingImages', 'package.type', 'package.handoff',
    'package.backup', 'package.handoffNotice', 'package.backupNotice', 'package.confirmPrivate',
    'package.unsupported', 'import.legacyPrivacy']) {
    const row = entries.find(item => item.aliases.includes('taskPackage.' + key));
    assert.ok(row && row.length === 10 && row.every(value => typeof value === 'string' && value.length > 0), key);
  }
});

test('search option refreshes preflight and controls the exported package', async () => {
  const buttons = new Map();
  const copies = [];
  const checkboxes = [];
  const fields = new Map();
  let allowBackup = true;
  let oldServer = false;
  let downloads = 0;
  const requests = [];
  const element = (tag = 'div', attrs = {}) => {
    const node = {tag, ...attrs, handlers: {}, append() {}, prepend() {}, before() {}, replaceChildren() {},
      addEventListener(name, handler) { this.handlers[name] = handler; }, remove() {}, click() {}};
    if (attrs.id) fields.set(attrs.id, node);
    if (tag === 'a') node.click = () => { downloads += 1; };
    if (tag === 'input' && attrs.type === 'checkbox') checkboxes.push(node);
    return node;
  };
  const document = {head: element(), body: element(), querySelector: () => element(),
    getElementById: () => element(), addEventListener() {}};
  const ui = {active: true, busy: false, actions: element(), content: element(), status: element(),
    setBusy(value) { this.busy = value; }};
  const dialog = {text(tag, key) { copies.push(key); return element(tag); },
    literal: tag => element(tag), button(key, callback) { const node = element('button'); buttons.set(key, callback); return node; },
    context: () => 'current', open: () => ui};
  const scope = {window: {RFTaskDialog: dialog}, document, el: element,
    S: {task: {task_id: 'synthetic', name: 'Synthetic'}, user: {}, page: 'home'},
    AUTH_TOKEN: 'test', WorkflowControls: {guard: async () => true}, RFLang: {get: () => 'en'}, T: key => key,
    api: async (path, options) => {
      requests.push({path, options});
      if (path.endsWith('/package/export')) return {blob: async () => ({}),
        headers: new Map([['x-package-type', options.body.package_type]])};
      const kind = new URL(path, 'http://localhost').searchParams.get('package_type');
      return {package_type:oldServer ? undefined : kind, full_backup_allowed:allowBackup,
        features: path.includes('include_search=false') ? [] : ['search_state'], search_backup: 'not_required',
        source_task: {screeners: []}, members: [], fulltexts: {}, total_bytes: 0};
    },
    URL: {createObjectURL: () => 'blob:test', revokeObjectURL() {}}, Intl, setTimeout: () => 0, console};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../../custom_frontend/task_transfer.js'), 'utf8'), scope);
  await buttons.get('taskPackage.package.entry')();
  assert.equal(checkboxes[1].checked, true);
  assert.match(requests.at(-1).path, /include_search=true/);
  checkboxes[1].checked = false;
  await checkboxes[1].handlers.change();
  assert.match(requests.at(-1).path, /include_search=false/);
  assert.ok(copies.includes('taskPackage.package.searchOmitted'));
  await buttons.get('导出')();
  assert.equal(requests.at(-1).options.body.include_search, false);
  assert.equal(requests.at(-1).options.body.package_type, 'handoff');
  assert.equal(requests.at(-1).options.body.confirm_private_data, false);
  assert.equal(downloads, 1);
  const kind = fields.get('rf-package-type');
  const consent = fields.get('rf-confirm-backup');
  assert.equal(kind.value, 'handoff');
  kind.value = 'backup';
  await kind.handlers.change();
  assert.match(requests.at(-1).path, /package_type=backup/);
  await buttons.get('导出')();
  assert.equal(downloads, 1, 'no backup until the user acknowledges the private content');
  consent.checked = true;
  await consent.handlers.change();
  await buttons.get('导出')();
  assert.equal(requests.at(-1).options.body.package_type, 'backup');
  assert.equal(requests.at(-1).options.body.confirm_private_data, true);
  assert.equal(downloads, 2);
  assert.equal(consent.checked, false);
  consent.checked = true;
  await consent.handlers.change();
  checkboxes[1].checked = true;
  await checkboxes[1].handlers.change();
  assert.match(requests.at(-1).path, /include_search=true/);
  assert.equal(consent.checked, false, 'options changed, consent must be renewed');
  allowBackup = false;
  await buttons.get('taskPackage.package.entry')();
  assert.equal(fields.get('rf-package-type').value, 'handoff');
  assert.equal(fields.get('rf-package-type').disabled, true);
  oldServer = true;
  await buttons.get('taskPackage.package.entry')();
  await buttons.get('导出')();
  assert.equal(downloads, 2, 'do not label a legacy package as sanitized');
  await buttons.get('taskPackage.archive.entry')();
  assert.match(requests.at(-1).path, /include_search=false/);
  assert.match(requests.at(-1).path, /archive_only=true/);
});
