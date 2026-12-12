const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const root = path.resolve(__dirname, '../..');
const html = fs.readFileSync(path.join(root, 'custom_frontend/index.html'), 'utf8');
const refresh = html.slice(html.indexOf('async function refreshTeam() {'), html.indexOf('\nasync function removeTeamMember', html.indexOf('async function refreshTeam() {')));
const roleScript = fs.readFileSync(path.join(root, 'custom_frontend/team_roles.js'), 'utf8');

function element(tag, attrs = {}, ...children) {
  return {tag, attrs, children, append(...items) { this.children.push(...items); },
    prepend(item) { this.children.unshift(item); }, setAttribute(k, v) { this.attrs[k] = v; }};
}

test('team roster shows selection needed for conflicting and stale roles', async () => {
  const list = element('list');
  const panel = {dataset: {}, querySelector: () => null};
  /* The team refresh draws the row of the settled rule with a function of its own, which this
     fixture leaves out; in the failure path it clears the row before it clears the list. */
  const nodes = {'#teamPanel': panel, '#teamList': list, '#teamInvite': {}, '#teamMessage': {}, '#teamRepair': {},
    '#teamSettledRule': {replaceChildren() {}, append() {}, hidden: false}};
  const members = [2, 3, 4].map(user_id => ({user_id, username: `member${user_id}`}));
  const data = {owner_user_id: 1, can_manage: false, members,
    active_screeners: [{user_id: 2, role: null, config: 'conflict'},
      {user_id: 3, role: null, config: 'unconfigured', source: 'stale_choice'},
      {user_id: 4, role: 'coder', config: 'ok'}]};
  /* The team refresh also asks for the arbitration readiness of its own line, which this
     fixture leaves out; in the failure path it hides that line before it clears the list. */
  const context = {window: {}, document: {documentElement: {lang: 'en'},
    createElementNS: (ns, tag) => ({...element(tag), namespaceURI: ns})},
    el: element, T: key => key, $: selector => nodes[selector],
    runtimeMode: 'server', S: {task: {task_id: 't'}}, teamMutationTaskId: null,
    teamVersion: 0, renderTeamRepair:()=>{}, renderSettledRule:()=>{}, refreshArbitrationReadiness:()=>{},
    taskApi: () => '/api/tasks/t', api: async () => data};
  vm.createContext(context);
  vm.runInContext(roleScript, context);
  context.teamMemberRow = (task, member, owner) => context.window.teamMemberIdentity(member, owner);
  vm.runInContext(refresh, context);
  await context.refreshTeam();
  assert.equal(list.children.length, 3);
  const labels = node => node.children.filter(child => child.attrs?.class === 'team-role-badge role-unset').map(child => child.attrs.text);
  assert.deepEqual(labels(list.children[0]), ['reading.role_required']);
  assert.deepEqual(labels(list.children[1]), ['reading.role_required']);
  assert.deepEqual(labels(list.children[2]), []);
});
