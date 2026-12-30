'use strict';
/*
 * Real-browser gate of the conflict adjudication page wearing the reading
 * workspace (the harness build/tests/test_218_arbitration_workspace_browser.py
 * starts and stops the isolated server-mode instance and skips honestly when
 * Playwright is not configured). Everything is prepared over the product's
 * own HTTP API: an arbiter owns a team task with two screener members; both
 * screen every reference of the first stage with opposite verdicts (two dozen
 * conflicts) and both screen the second stage, which keeps two conflicts;
 * then every screening stage is paused and the arbitrator opens the page:
 *  - the list opens on a desktop, one row per conflict, titled with its
 *    year and the arbitrator's own four status words;
 *  - before the arbitrator decides, no screener name appears on the page;
 *  - clicking a row jumps (the card follows) and the highlight moves;
 *  - the top row shows the position (item i of N) and, after a decision, the
 *    remaining count and the decided row follow;
 *  - the stage switch turns to the full-text adjudication stage (its two
 *    conflicts);
 *  - the status narrowing holds the own four views, each with its count, and
 *    moving it moves the list; a DOI search finds its one reference in the
 *    page's memory;
 *  - the condition groups: any value within a group is enough (OR), every
 *    named group must match (AND), each value is counted, and clearing brings
 *    the whole session back; the full-text stage gains the availability group;
 *  - saving one reference with a typed reason updates its row in place (the
 *    save asks for only this one and no whole session is fetched again), and
 *    the own reason shows up in the reasons group and filters to its row;
 *  - leaving the page with a loaded session and coming back raises nothing;
 *  - the reading card reads like the screening card: the authors row, the
 *    retraction slot and the study-design badge with its classification;
 *  - the personal note is kept per identity: it comes back for the one who
 *    wrote it and stays away from a second adjudicator;
 *  - on a narrow window the list starts collapsed and opens from the toggle
 *    (screenshots of both widths are kept);
 *  - the count of archived adjudications that have not taken effect yet opens
 *    into a panel of the references grouped by reason, each group saying what
 *    to do: on a task where a third screener never voted (the server's own
 *    reason), on a task whose roster keeps one screener (the workflow is not
 *    ready), and — with the answers the server gives for changed screening
 *    votes and for a failed sealing replayed over the real answer, since no
 *    gate can wait for those moments — every reason at once and the way back
 *    to the reference whose votes changed; the panel speaks English and
 *    Arabic from right to left on a wide, a medium and a narrow window, and
 *    nothing in it runs past an edge (screenshots are kept);
 *  - another arbitrator makes references take effect while the page is open
 *    (a third screener has not voted on the reference the arbitrator is
 *    typing a reason for, so that one cannot be sealed yet): the page asks
 *    again on its own, the typed reason stays in its input with the focus,
 *    the row of the reference that took effect says whose doing it was, the
 *    counts follow, and the save afterwards goes through with the whole
 *    reason (screenshots in Chinese and in English);
 *  - the reference being typed on is the one the other arbitrator made
 *    effective: the save is refused, the page reloads and the typed reason
 *    is shown on the page instead of being dropped (screenshot);
 *  - the study-design badge of the screening page on the adjudication card:
 *    nothing while its local switch is off (and nothing asked), the badge in
 *    the authors row with the words and the hover text of the screening page
 *    once the switch is turned on in another window, gone again when it is
 *    turned off (screenshots);
 *  - a page that believes it is in the background asks no team-progress for a
 *    full asking interval and asks again at once when it believes it is back.
 *    How the page is put "in the background": headless Chromium cannot be
 *    talked out of focus (a second page in front and the CDP focus emulation
 *    both leave document.hasFocus() true and visibilityState "visible" — the
 *    independent review measured 2 asks in 16.5 s that way), so the check
 *    replaces exactly what the page itself reads — document.visibilityState,
 *    document.hidden and document.hasFocus() — with the background answers and
 *    dispatches visibilitychange and blur. What this proves: the page's own
 *    background guards (the ones a real browser runs this code against) hold
 *    the asks back, and the way-back path asks on its own. What it does not
 *    prove: the browser's own throttling of a real background tab is not
 *    measured (headless timers keep running); an operating-system-level
 *    background tab could behave differently in ways this setup cannot see;
 *  - the team appraisal card of the appraisal workspace, drawn for the owner,
 *    says by itself that the task moved on under it when the server reports
 *    another member's write, in Chinese and in English, and runs past no edge
 *    (the version move itself is made in the page, the way the page scripts
 *    make it: the live page only moves the version when it switches tasks,
 *    and that switch clears the workspace before any card is compared);
 *  - no uncaught page error.
 */
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const SERVER = (process.env.REVIEWFLOW_ARBWS_URL || '').replace(/\/$/, '');
const ARTIFACTS = process.env.REVIEWFLOW_ARBWS_ARTIFACTS
  || path.join(process.env.RF_R9_TMP_ROOT || os.tmpdir(), 'arbws', 'artifacts');
/* A fresh random password per run; no usable credential is ever written down. */
const PASSWORD = crypto.randomBytes(18).toString('base64url');

if (!SERVER) {
  console.error('REVIEWFLOW_ARBWS_URL (isolated server-mode instance) is missing');
  process.exit(2);
}
fs.mkdirSync(ARTIFACTS, { recursive: true });

const CONFLICT_COUNT = 24;
const STAGE2_CONFLICTS = 2;
const EXCLUDE_REASON = '研究设计与综述问题不符';
const ARBITER_EXCLUDE_REASON = '两篇研究设计都不符合综述的纳入标准';

const ris = [];
for (let i = 1; i <= CONFLICT_COUNT; i += 1) {
  const author = i % 2 === 0 ? 'Screener One' : 'Screener Two';
  /* One reference reads like a randomized trial, so the study-design badge has
     real data to show; the others keep their shape for the earlier checks. */
  const abstract = i === 24 ? 'A randomized controlled trial of reference management in systematic reviews.' : '';
  ris.push(`TY  - JOUR\nTI  - Workspace Study ${i}\nAU  - ${author}\n${abstract ? `AB  - ${abstract}\n` : ''}DO  - 10.9999/arbws.${i}\nPY  - ${2015 + (i % 10)}\nER  -\n`);
}
const RIS = ris.join('\n');

/* A second task for the count of what has not taken effect yet: six references
   with titles of very different lengths (one long English one, one Chinese). */
const PENDING_COUNT = 6;
const PENDING_TITLES = [
  'Short title one',
  'Workspace pending two',
  '一项用中文写题名的合成文献，用来看行在窄屏上怎么折行，题名再长一些，长到一行放不下',
  'A deliberately long title of a synthetic reference used to check that a row of the not-yet-in-effect panel wraps on a narrow screen instead of running past the edge of the page, with enough words to take several lines at the width of a telephone',
  'Workspace pending five',
  'Workspace pending six'];
const PENDING_RIS = PENDING_TITLES.map((title, index) =>
  `TY  - JOUR\nTI  - ${title}\nAU  - Pending Author ${index + 1}\nDO  - 10.9999/arbws.p${index + 1}\nPY  - ${2016 + (index % 4)}\nER  -\n`).join('\n');

const results = [];
const openContexts = new Set();
async function check(name, fn) {
  try {
    await fn();
    results.push({ name, ok: true });
    console.log('PASS', name);
  } catch (error) {
    results.push({ name, ok: false, message: String((error && error.stack) || error) });
    console.log('FAIL', name);
    console.log(String((error && error.stack) || error).split('\n').slice(0, 12).join('\n'));
  } finally {
    for (const context of openContexts) await context.close();
    openContexts.clear();
  }
}

async function http(route, { method = 'GET', token, body } = {}) {
  const headers = {};
  if (token) headers.Authorization = 'Bearer ' + token;
  let payload;
  if (body instanceof FormData) payload = body;
  else if (body !== undefined) { headers['Content-Type'] = 'application/json'; payload = JSON.stringify(body); }
  const response = await fetch(SERVER + route, { method, headers, body: payload });
  const text = await response.text();
  let data;
  try { data = JSON.parse(text); } catch { data = text; }
  return { status: response.status, data, text };
}
async function must(route, options) {
  const result = await http(route, options);
  if (result.status < 200 || result.status >= 300) {
    throw new Error(`${options?.method || 'GET'} ${route} -> ${result.status}: ${result.text.slice(0, 400)}`);
  }
  return result.data;
}
const hex = size => crypto.randomBytes(size).toString('hex');
async function register(prefix) {
  const username = prefix + hex(4);
  /* One address may register five accounts a minute, and the gate makes its accounts in
     small bursts: when the server refuses one as too frequent, the remainder of that
     minute is waited out before the same registration is tried again — the account is
     still required, never skipped. */
  let made = { status: 0 };
  for (let attempt = 0; attempt < 4 && !(made.status >= 200 && made.status < 300); attempt += 1) {
    if (attempt) await new Promise(resolve => setTimeout(resolve, 62000));
    made = await http('/api/auth/register', { method: 'POST', body: { username, password: PASSWORD } });
  }
  assert.ok(made.status >= 200 && made.status < 300, `registering ${username}: ${made.status} ${made.text.slice(0, 200)}`);
  return { username, token: made.data.token, user_id: (made.data.user || {}).id ?? made.data.user_id };
}
async function businessRole(token, taskId, userId, role) {
  await must(`/api/tasks/${taskId}/collaboration/business-role/${userId}`, {
    method: 'PUT', token, body: { business_role: role },
  });
}
async function decideAll(token, taskId, keys, route, decision, reason) {
  for (const key of keys) {
    await must(`/api/tasks/${taskId}${route}`, {
      method: 'POST', token, body: { zotero_key: key, decision, reason: reason || '', notes: '' },
    });
  }
}
/* Waits until the imported references are all listed, and gives their keys in order. */
async function articleKeys(token, taskId, count) {
  let keys = [];
  const deadline = Date.now() + 40000;
  while (Date.now() < deadline) {
    const listing = await must(`/api/tasks/${taskId}/articles`, { token });
    keys = (listing.articles || []).map(item => item.zotero_key).sort();
    if (keys.length >= count) break;
    await new Promise(resolve => setTimeout(resolve, 250));
  }
  assert.equal(keys.length, count, 'the task must hold the synthetic references');
  return keys;
}
async function importReferences(token, taskId, content, name) {
  const form = new FormData();
  form.append('file', new Blob([content], { type: 'text/plain' }), name);
  await must(`/api/tasks/${taskId}/import`, { method: 'POST', token, body: form });
}
async function stageModes(token, taskId, mode) {
  const settings = await must(`/api/tasks/${taskId}/workflow-settings`, { token });
  for (const stage of Object.keys(settings.stages)) settings.stages[stage].mode = mode;
  await must(`/api/tasks/${taskId}/workflow-settings`, { method: 'PUT', token,
    body: { expected_version: settings.version, stages: settings.stages, evidence_required_field_ids: [] } });
}
async function inviteCoders(token, taskId, accounts) {
  for (const account of accounts) {
    await must(`/api/tasks/${taskId}/collaboration/invite`, {
      method: 'POST', token, body: { username: account.username, role: 'coder' },
    });
    await businessRole(token, taskId, account.user_id, 'coder');
  }
}
/* The arbitrator decides every reference of the first stage one way and archives. */
async function adjudicateAll(token, taskId, keys, decision) {
  await must(`/api/tasks/${taskId}/screening-arbitrations/session?stage=stage1`, { token });
  for (const key of keys) {
    await must(`/api/tasks/${taskId}/screening-arbitrations/session/item`, {
      method: 'POST', token, body: { stage: 'stage1', zotero_key: key, decision },
    });
  }
  return must(`/api/tasks/${taskId}/screening-arbitrations/session/finish`, {
    method: 'POST', token, body: { stage: 'stage1' },
  });
}
const titlesAndYears = items => Object.fromEntries(items.map(item => [item.zotero_key, item.title]));
const yearsOf = items => Object.fromEntries(items.map(item => [item.zotero_key, item.year]));

/* ---------- seed of the second task: every reference waits for a screener ----------
   The three screening members are accounts the first task already made (the
   server lets one address register five accounts a minute); their business
   roles are set per task. */
async function seedPending(arbiter, {first, second, third}) {
  const task = await must('/api/tasks', { method: 'POST', token: arbiter.token, body: { name: 'arbws-pending-gate' } });
  const taskId = task.task_id;
  await importReferences(arbiter.token, taskId, PENDING_RIS, 'arbws-pending.ris');
  const keys = await articleKeys(arbiter.token, taskId, PENDING_COUNT);
  await businessRole(arbiter.token, taskId, arbiter.user_id, 'reconciler');
  await inviteCoders(arbiter.token, taskId, [first, second, third]);
  /* First includes everything, second excludes everything: every reference is a
     conflict. The third is on the roster and never screens, so every archived
     adjudication waits for them. */
  await decideAll(first.token, taskId, keys, '/decisions', 'include');
  await decideAll(second.token, taskId, keys, '/decisions', 'exclude', EXCLUDE_REASON);
  await stageModes(arbiter.token, taskId, 'paused');
  const archived = await adjudicateAll(arbiter.token, taskId, keys, 'include');
  assert.equal(archived.status, 'completed', 'the archive is not blocked');
  assert.deepEqual(archived.workflow.sealed, [], 'nothing took effect');
  assert.deepEqual(archived.workflow.pending, Object.fromEntries(keys.map(key => [key, 'pending_screening'])),
    'every reference waits for the third screener');
  const waiting = archived.items.map(item => item.zotero_key);
  return { taskId, keys, waiting, titles: titlesAndYears(archived.items), years: yearsOf(archived.items) };
}

/* ---------- seed of the third task: the roster keeps one screener ---------- */
async function seedNotReady(arbiter, {first, second}) {
  const content = ['Roster reference one', 'Roster reference two'].map((title, index) =>
    `TY  - JOUR\nTI  - ${title}\nAU  - Roster Author\nDO  - 10.9999/arbws.r${index + 1}\nPY  - 2019\nER  -\n`).join('\n');
  const task = await must('/api/tasks', { method: 'POST', token: arbiter.token, body: { name: 'arbws-not-ready-gate' } });
  const taskId = task.task_id;
  await importReferences(arbiter.token, taskId, content, 'arbws-not-ready.ris');
  const keys = await articleKeys(arbiter.token, taskId, 2);
  await businessRole(arbiter.token, taskId, arbiter.user_id, 'reconciler');
  await inviteCoders(arbiter.token, taskId, [first, second]);
  await decideAll(first.token, taskId, keys, '/decisions', 'include');
  await decideAll(second.token, taskId, keys, '/decisions', 'exclude', EXCLUDE_REASON);
  /* The second screener becomes an adjudicator: one screening member is left on
     the roster, so nothing of this stage can take effect. */
  await businessRole(arbiter.token, taskId, second.user_id, 'reconciler');
  await stageModes(arbiter.token, taskId, 'paused');
  const archived = await adjudicateAll(arbiter.token, taskId, keys, 'include');
  assert.equal(archived.status, 'completed', 'the archive is not blocked');
  assert.equal(archived.workflow.unavailable, 'team_arbitration_roster_unavailable',
    'the reason is the roster: ' + JSON.stringify(archived.workflow));
  assert.deepEqual(Object.keys(archived.workflow.pending).sort(), keys, 'every archived reference waits');
  return { taskId, keys, waiting: archived.items.map(item => item.zotero_key),
    titles: titlesAndYears(archived.items), years: yearsOf(archived.items) };
}

/* ---------- seed of the peer tasks: what another arbitrator makes take effect ----------
   Three references and three screeners: the first includes everything, the
   second excludes everything (every reference is a conflict), the third votes
   on every reference except the ones named in skipped, which cannot be sealed
   until they vote. The first adjudicator decided the first reference and did
   not archive; the second adjudicator of the task is the other identity. */
const PEER_TITLES = ['Peer reference one', 'Peer reference two', 'Peer reference three'];
const PEER_RIS = PEER_TITLES.map((title, index) =>
  `TY  - JOUR\nTI  - ${title}\nAU  - Peer Author\nDO  - 10.9999/arbws.q${index + 1}\nPY  - 2021\nER  -\n`).join('\n');
const PEER_TYPED = '样本太小，而且结局不是事先登记的那一个';
const PEER_MORE = '，所以不纳入';
async function seedPeer(arbiter, {first, second, third, other}, skipped = [], name = 'arbws-peer-gate') {
  const task = await must('/api/tasks', { method: 'POST', token: arbiter.token, body: { name } });
  const taskId = task.task_id;
  await importReferences(arbiter.token, taskId, PEER_RIS, 'arbws-peer.ris');
  await articleKeys(arbiter.token, taskId, PEER_TITLES.length);
  const listing = await must(`/api/tasks/${taskId}/articles`, { token: arbiter.token });
  const byTitle = Object.fromEntries((listing.articles || []).map(item => [item.title, item.zotero_key]));
  const keys = PEER_TITLES.map(title => byTitle[title]);
  assert.ok(keys.every(Boolean), 'every reference is listed under its title');
  await businessRole(arbiter.token, taskId, arbiter.user_id, 'reconciler');
  await inviteCoders(arbiter.token, taskId, [first, second, third]);
  await must(`/api/tasks/${taskId}/collaboration/invite`, {
    method: 'POST', token: arbiter.token, body: { username: other.username, role: 'coder' },
  });
  await businessRole(arbiter.token, taskId, other.user_id, 'reconciler');
  await decideAll(first.token, taskId, keys, '/decisions', 'include');
  await decideAll(second.token, taskId, keys, '/decisions', 'exclude', EXCLUDE_REASON);
  // Make the third ballot distinct even when every vote lands in the
  // same second. The first two screeners still disagree on every record.
  for (const [index, key] of keys.entries()) {
    if (skipped.includes(index)) continue;
    const exclude = index === 1;
    await decideAll(third.token, taskId, [key], '/decisions', exclude ? 'exclude' : 'include',
      exclude ? EXCLUDE_REASON : '');
  }
  await stageModes(arbiter.token, taskId, 'paused');
  await must(`/api/tasks/${taskId}/screening-arbitrations/session?stage=stage1`, { token: arbiter.token });
  await must(`/api/tasks/${taskId}/screening-arbitrations/session/item`, {
    method: 'POST', token: arbiter.token, body: { stage: 'stage1', zotero_key: keys[0], decision: 'include' },
  });
  const session = await must(`/api/tasks/${taskId}/screening-arbitrations/session?stage=stage1`, { token: arbiter.token });
  assert.equal(session.status, 'open', 'the first adjudicator did not archive');
  assert.equal(session.items.length, PEER_TITLES.length, 'every reference is a conflict for the first adjudicator');
  return { taskId, keys };
}

/* ---------- seed: team task, two screeners, dozens of conflicts, all paused ---------- */
async function seed() {
  const arbiter = await register('arbwsarb');
  const screenerA = await register('arbwssca');
  const screenerB = await register('arbwsscb');
  const task = await must('/api/tasks', { method: 'POST', token: arbiter.token, body: { name: 'arbws-workspace-gate' } });
  const taskId = task.task_id;
  const form = new FormData();
  form.append('file', new Blob([RIS], { type: 'text/plain' }), 'arbws-workspace.ris');
  await must(`/api/tasks/${taskId}/import`, { method: 'POST', token: arbiter.token, body: form });
  let keys = [];
  const deadline = Date.now() + 40000;
  while (Date.now() < deadline) {
    const listing = await must(`/api/tasks/${taskId}/articles`, { token: arbiter.token });
    keys = (listing.articles || []).map(item => item.zotero_key).sort();
    if (keys.length >= CONFLICT_COUNT) break;
    await new Promise(resolve => setTimeout(resolve, 250));
  }
  assert.equal(keys.length, CONFLICT_COUNT, 'the task must hold the synthetic references');
  await businessRole(arbiter.token, taskId, arbiter.user_id, 'reconciler');
  for (const screener of [screenerA, screenerB]) {
    await must(`/api/tasks/${taskId}/collaboration/invite`, {
      method: 'POST', token: arbiter.token, body: { username: screener.username, role: 'coder' },
    });
    await businessRole(arbiter.token, taskId, screener.user_id, 'coder');
  }
  /* First stage: screener A includes everything, screener B excludes everything:
     every reference becomes a conflict for the arbitrator. */
  await decideAll(screenerA.token, taskId, keys, '/decisions', 'include');
  await decideAll(screenerB.token, taskId, keys, '/decisions', 'exclude', EXCLUDE_REASON);
  const setStages = async mode => {
    const settings = await must(`/api/tasks/${taskId}/workflow-settings`, { token: arbiter.token });
    for (const stage of Object.keys(settings.stages)) settings.stages[stage].mode = mode;
    await must(`/api/tasks/${taskId}/workflow-settings`, { method: 'PUT', token: arbiter.token,
      body: { expected_version: settings.version, stages: settings.stages, evidence_required_field_ids: [] } });
  };
  /* While first-stage conflicts await arbitration the team blocks second-stage
     writes; the arbitration session itself only opens while every screening
     stage is paused. So: pause, settle and archive the first stage, reopen the
     second stage for the two screeners, pause again. The arbitrator excludes
     two references in the middle — a reference they excluded is closed for the
     second stage, so the two second-stage conflicts stay on included ones. */
  await setStages('paused');
  await must(`/api/tasks/${taskId}/screening-arbitrations/session?stage=stage1`, { token: arbiter.token });
  for (const [index, key] of keys.entries()) {
    const decision = index === 10 || index === 11 ? 'exclude' : 'include';
    const body = { stage: 'stage1', zotero_key: key, decision };
    if (decision === 'exclude') body.reason = ARBITER_EXCLUDE_REASON;
    await must(`/api/tasks/${taskId}/screening-arbitrations/session/item`, {
      method: 'POST', token: arbiter.token, body,
    });
  }
  await must(`/api/tasks/${taskId}/screening-arbitrations/session/finish`, {
    method: 'POST', token: arbiter.token, body: { stage: 'stage1' },
  });
  const settings = await must(`/api/tasks/${taskId}/workflow-settings`, { token: arbiter.token });
  settings.stages.fulltext.mode = 'all';
  await must(`/api/tasks/${taskId}/workflow-settings`, { method: 'PUT', token: arbiter.token,
    body: { expected_version: settings.version, stages: settings.stages, evidence_required_field_ids: [] } });
  /* Second stage now runs over the references the arbitrator left open; the
     first two keep disagreeing (A includes, B excludes with a reason). */
  const stage2Keys = keys.filter((_, index) => index !== 10 && index !== 11);
  await decideAll(screenerA.token, taskId, stage2Keys, '/stage2/decisions', 'include');
  await decideAll(screenerB.token, taskId, stage2Keys.slice(0, STAGE2_CONFLICTS), '/stage2/decisions', 'exclude', EXCLUDE_REASON);
  await decideAll(screenerB.token, taskId, stage2Keys.slice(STAGE2_CONFLICTS), '/stage2/decisions', 'include');
  await setStages('paused');
  const session = await must(`/api/tasks/${taskId}/screening-arbitrations/session?stage=stage2`, { token: arbiter.token });
  assert.equal(session.items.length, STAGE2_CONFLICTS, 'the second stage keeps its two conflicts');
  /* A second adjudicator identity: the personal note must stay away from it. */
  const second = await register('arbwsarb2');
  await must(`/api/tasks/${taskId}/collaboration/invite`, {
    method: 'POST', token: arbiter.token, body: { username: second.username, role: 'coder' },
  });
  await businessRole(arbiter.token, taskId, second.user_id, 'reconciler');
  return { arbiter, screenerA, screenerB, second, taskId, keys };
}

/* A small team task whose coder can save one screening vote while the card is
   on screen: the screening vote is a real member write that the server tells
   the whole team about (the task-workflow-changed event). */
async function seedVoteTask(arbiter, screener, label) {
  const task = await must('/api/tasks', { method: 'POST', token: arbiter.token, body: { name: label } });
  const taskId = task.task_id;
  const ris = ['Vote reference one', 'Vote reference two'].map((title, index) =>
    `TY  - JOUR\nTI  - ${title}\nAU  - Vote Author\nDO  - 10.9999/arbws.w${index + 1}\nPY  - 2022\nER  -\n`).join('\n');
  await importReferences(arbiter.token, taskId, ris, 'arbws-vote.ris');
  const keys = await articleKeys(arbiter.token, taskId, 2);
  await businessRole(arbiter.token, taskId, arbiter.user_id, 'reconciler');
  await inviteCoders(arbiter.token, taskId, [screener]);
  return { taskId, keys };
}

/* ---------- browser helpers ---------- */
async function waitFor(page, predicate, label, { timeout = 25000, interval = 150, arg } = {}) {
  const deadline = Date.now() + timeout;
  let last;
  while (Date.now() < deadline) {
    try {
      last = await page.evaluate(predicate, arg);
      if (last) return last;
    } catch (error) { last = 'evaluate: ' + error.message; }
    await page.waitForTimeout(interval);
  }
  throw new Error(`timed out (${label}): ${JSON.stringify(last)}`);
}
async function shot(page, name) {
  await page.screenshot({ path: path.join(ARTIFACTS, name + '.png') });
  console.log('shot', name);
}
const pageErrors = [];
async function openAs(browser, token, { viewport = { width: 1440, height: 1000 } } = {}) {
  const context = await browser.newContext({ viewport });
  openContexts.add(context);
  const page = await context.newPage();
  page.pageErrors = pageErrors;
  page.on('pageerror', error => pageErrors.push(error.message));
  await page.addInitScript(value => sessionStorage.setItem('rf_token', value), token);
  /* Record every request the page makes, so a scenario can assert what went out. */
  await page.addInitScript(() => {
    window.__rfRequests = [];
    const send = window.fetch;
    window.fetch = function (input, init) {
      try {
        const url = typeof input === 'string' ? input : (input && input.url) || '';
        window.__rfRequests.push({url: String(url), method: (init && init.method) || 'GET',
          body: init && typeof init.body === 'string' ? init.body : null});
      } catch (_) { /* recording must never break the page */ }
      return send.apply(this, arguments);
    };
  });
  /* Three browser gates share this machine tonight: give the first navigation
     room to finish its load event under that load; everything after it waits
     on the page's own state anyway. */
  await page.goto(SERVER + '/#workspace/home', { timeout: 90000 });
  await page.waitForFunction(() => typeof S !== 'undefined' && typeof loadTasks === 'function', null, { timeout: 25000 });
  await waitFor(page, () => !!S.user && Array.isArray(S.tasks) && S.tasks.length > 0,
    'the session and the task list are loaded');
  await page.waitForTimeout(800);
  return page;
}
async function pickTask(page, taskId) {
  await page.evaluate(async id => {
    for (let attempt = 0; attempt < 3 && !(S.tasks || []).some(task => task.task_id === id); attempt += 1) await loadTasks();
    await pickTask(id, { silent: true });
  }, taskId);
  await page.waitForFunction(id => typeof S !== 'undefined' && !!S.task && S.task.task_id === id, taskId, { timeout: 25000 });
  await page.waitForTimeout(600);
}
async function nav(page, destination) {
  const deadline = Date.now() + 20000;
  while (Date.now() < deadline) {
    const ok = await page.evaluate(target => go(target), destination);
    if (ok === true) {
      const shown = await waitFor(page, section => {
        const node = document.querySelector(`#appMain section.page[data-p="${section}"]`);
        return !!(node && node.classList.contains('on'));
      }, `target page visible (${destination})`, { timeout: 5000, arg: destination }).catch(() => false);
      if (shown) {
        if (destination === 'arbitration' && await page.evaluate(() => window.RFArbitrationHub?.enabled())) {
          await page.locator('#rf-arbitration-stage:enabled').waitFor({timeout:30000});
          const tab = page.locator('[data-hub-tab=reader]:enabled');
          if (await tab.count() && await tab.getAttribute('aria-current') !== 'page') await tab.click();
        }
        return;
      }
    }
    await page.waitForTimeout(200);
  }
  throw new Error(`navigation failed: ${destination}`);
}
const cardTitle = page => page.evaluate(() =>
  document.querySelector('#rf-arbitration-card .scr-title')?.textContent || '');
const badge = page => page.evaluate(() => ({
  text: document.getElementById('rf-arbitration-position')?.textContent || '',
  hidden: !!document.getElementById('rf-arbitration-position')?.hidden,
}));
const progressText = page => page.evaluate(() =>
  document.querySelector('#rf-arbitration-reader .sd-track progress')?.getAttribute('aria-label') || '');
const listRows = page => page.evaluate(() =>
  Array.from(document.querySelectorAll('.rf-reading-records .rf-reading-record')).map(row => ({
    title: row.querySelector('.rf-reading-record-title')?.textContent || '',
    meta: row.querySelector('.rf-reading-record-meta')?.textContent || '',
    current: row.getAttribute('aria-current') === 'true',
  })));
const dockVisible = page => page.evaluate(() => {
  const dock = document.querySelector('#rf-arbitration-reader .rf-reading-dock');
  return !!dock && !dock.hidden && dock.getBoundingClientRect().width > 50;
});
/* The page's own list (the screening pages keep their own, out of sight). */
const statusOptions = page => page.evaluate(() =>
  Array.from(document.querySelectorAll('#rf-reading-list-arbitration .rf-reading-filters select option'))
    .map(option => option.textContent));
const selectStatus = page => page.locator('#rf-reading-list-arbitration .rf-reading-filters select');
const searchField = page => page.locator('#rf-reading-list-arbitration input[type="search"]');
const facetSection = (page, name) =>
  page.locator('#rf-reading-conditions-arbitration details').filter({hasText: name});
const rowCount = page => page.evaluate(() =>
  document.querySelectorAll('.rf-reading-records .rf-reading-record').length);
const rowTitles = page => page.evaluate(() =>
  Array.from(document.querySelectorAll('.rf-reading-records .rf-reading-record-title'))
    .map(node => node.textContent));

/* ---------- the panel of what has not taken effect yet ---------- */
const pendingControl = page => page.locator('#rf-arbitration-pending-toggle');
const pendingPanel = page => page.locator('#rf-arbitration-pending');
const panelGroups = page => page.evaluate(() =>
  Array.from(document.querySelectorAll('#rf-arbitration-pending [data-reason]')).map(section => ({
    reason: section.getAttribute('data-reason'),
    heading: section.querySelector('h3 span')?.textContent || '',
    count: section.querySelector('h3 .chip')?.textContent || '',
    advice: section.querySelector('.rf-arbitration-pending-advice')?.textContent || '',
    rows: Array.from(section.querySelectorAll('.rf-arbitration-pending-row')).map(row => ({
      title: row.querySelector('.rf-arbitration-pending-title')?.textContent || '',
      meta: row.querySelector('.rf-arbitration-pending-meta')?.textContent || '',
      button: row.querySelector('button')?.textContent || null,
    })),
  })));
const focusedId = page => page.evaluate(() =>
  (document.activeElement && (document.activeElement.id || document.activeElement.className)) || '');
/* Nothing of the control and the panel runs past the edge of the window or of
   its own box sideways, no text in it is cut off (the panel itself scrolls),
   and the footer stays inside the page above the bottom navigation. */
const panelFits = page => page.evaluate(() => {
  const names = ['#rf-arbitration-pending-toggle', '#rf-arbitration-pending',
    '#rf-arbitration-pending .rf-arbitration-pending-reason',
    '#rf-arbitration-pending .rf-arbitration-pending-advice',
    '#rf-arbitration-pending .rf-arbitration-pending-row',
    '#rf-arbitration-pending .rf-arbitration-pending-title',
    '#rf-arbitration-pending .rf-arbitration-pending-row .btn'];
  const problems = [];
  for (const name of names) {
    for (const node of document.querySelectorAll(name)) {
      const box = node.getBoundingClientRect();
      if (box.width === 0) continue;
      if (box.right > window.innerWidth + 0.5 || box.left < -0.5) problems.push(`${name} runs past the window`);
      if (node.scrollWidth > node.clientWidth + 1)
        problems.push(`${name} overflows sideways (${node.scrollWidth} > ${node.clientWidth})`);
      if (name !== '#rf-arbitration-pending' && node.scrollHeight > node.clientHeight + 1)
        problems.push(`${name} is cut off (${node.scrollHeight} > ${node.clientHeight})`);
    }
  }
  const section = document.getElementById('rf-arbitration-reader').getBoundingClientRect();
  const footer = document.getElementById('rf-arbitration-footer').getBoundingClientRect();
  if (footer.bottom > section.bottom + 0.5) problems.push(`the footer runs past the page (${footer.bottom} > ${section.bottom})`);
  const control = document.getElementById('rf-arbitration-pending-toggle').getBoundingClientRect();
  if (control.height < 32) problems.push(`the control is too small to touch on (${control.height})`);
  const navigation = document.querySelector('.rfma-bottom-nav');
  if (navigation && control.bottom > navigation.getBoundingClientRect().top + 0.5)
    problems.push('the control sits under the bottom navigation');
  return problems;
});
const cardTitleText = page => page.evaluate(() =>
  document.querySelector('#rf-arbitration-card .scr-title-text')?.textContent || '');

module.exports = {register, inviteCoders, businessRole, importReferences, articleKeys, decideAll,
  stageModes, http, must, nav, openAs, pickTask, shot, pageErrors};

if (require.main === module) (async () => {
  const { arbiter, screenerA, screenerB, second, taskId, keys } = await seed();
  /* Two more tasks of the same arbitrator for the not-yet-in-effect panel: one
     where a third screener never voted, one whose roster keeps one screener. */
  const pending = await seedPending(arbiter, { first: screenerA, second: screenerB, third: second });
  let notReady = null;
  let notReadyError = '';
  try { notReady = await seedNotReady(arbiter, { first: screenerA, second: screenerB }); }
  catch (error) { notReadyError = String(error.message || error); }
  const browser = await chromium.launch();
  /* The arbitrator has already settled and archived the first stage (22
     includes, 2 excludes of their own), so the desktop list shows decided
     rows; the undecided conflicts to decide live in the second stage. */
  const expandQueue = async page => {
    const toggle = page.locator('#arbitrationQueueToggle');
    await toggle.waitFor({state:'visible'});
    if (await toggle.getAttribute('aria-expanded') === 'false') await toggle.click();
  };
  const openArbitration = async (browser, options) => {
    const page = await openAs(browser, arbiter.token, options);
    await pickTask(page, taskId);
    await nav(page, 'arbitration');
    await waitFor(page, () => !!document.querySelector('#rf-arbitration-card'),
      'the reader card is shown', { timeout: 30000 });
    if (!options?.viewport || options.viewport.width >= 1000) await expandQueue(page);
    return page;
  };
  try {
    await check('the list opens on a desktop: one row per reference, the own status words only', async () => {
      const page = await openArbitration(browser);
      assert.equal(await dockVisible(page), true, 'the list is open after a click');
      const rows = await listRows(page);
      assert.equal(rows.length, CONFLICT_COUNT, 'one row per reference of the session');
      assert.ok(rows.every(row => /· (待裁决|已裁决·纳入|已裁决·排除|已生效)$/.test(row.meta)),
        'every row speaks one of the four own status words: ' + JSON.stringify(rows.slice(0, 3)));
      assert.equal(rows.filter(row => row.meta.includes('待裁决')).length, 0,
        'the archived stage has nothing left to decide');
      assert.ok(rows.every(row => /已生效$/.test(row.meta) || /已裁决·(纳入|排除)$/.test(row.meta)),
        'the decided rows read as decided or as taken into effect');
      const pos = await badge(page);
      assert.equal(pos.text, `1 / ${CONFLICT_COUNT}`, 'the badge names the position in the session');
      await shot(page, 'arbws-desktop');
    });

    await check('the stage switch turns to the full-text adjudication stage, where the pending conflicts wait in silence', async () => {
      const page = await openArbitration(browser);
      const labels = await page.evaluate(() =>
        Array.from(document.querySelectorAll('#rf-arbitration-stage option')).map(option => option.textContent));
      assert.deepEqual(labels, ['初筛裁决', '复筛裁决']);
      await page.locator('#rf-arbitration-stage').selectOption('stage2');
      await waitFor(page, n => document.querySelectorAll('.rf-reading-records .rf-reading-record').length === n,
        'the second stage lists its two conflicts', { arg: STAGE2_CONFLICTS });
      const rows = await listRows(page);
      assert.ok(rows.every(row => row.meta.includes('待裁决')), 'the pending conflicts read as such: ' + JSON.stringify(rows));
      assert.equal((await badge(page)).text, `1 / ${STAGE2_CONFLICTS}`, 'the badge restarts with the stage');
      assert.ok((await progressText(page)).includes(`剩余 ${STAGE2_CONFLICTS}`), await progressText(page));
      /* Judge first, show later: the two conflicts are undecided, so nothing of
         the two screeners may be anywhere on the page. */
      const pageText = await page.evaluate(() =>
        document.querySelector('#rf-arbitration-reader').textContent);
      assert.ok(!pageText.includes('arbwssca'), 'the first screener is not on the page');
      assert.ok(!pageText.includes('arbwsscb'), 'the second screener is not on the page');
      assert.ok(!pageText.includes(EXCLUDE_REASON), 'the screener reason is not on the page');
      await shot(page, 'arbws-stage2');
    });

    await check('clicking a row jumps: the card, the highlight and the badge follow', async () => {
      const page = await openArbitration(browser);
      await page.locator('#rf-arbitration-stage').selectOption('stage2');
      await waitFor(page, n => document.querySelectorAll('.rf-reading-records .rf-reading-record').length === n,
        'the second stage lists its two conflicts', { arg: STAGE2_CONFLICTS });
      const target = await page.evaluate(() =>
        document.querySelectorAll('.rf-reading-records .rf-reading-record-title')[1]?.textContent || '');
      assert.ok(target, 'the second row carries a title');
      await page.locator('.rf-reading-records .rf-reading-record').nth(1).click();
      await waitFor(page, title => document.querySelector('#rf-arbitration-card .scr-title')?.textContent === title,
        'the card shows the clicked conflict', { arg: target });
      const rows = await listRows(page);
      assert.equal(rows.filter(row => row.current).length, 1, 'exactly one row is marked');
      assert.equal(rows[1].current, true, 'the clicked row is the marked one');
      assert.equal((await badge(page)).text, `2 / ${STAGE2_CONFLICTS}`, 'the badge follows');
    });

    await check('after the arbitrator decides, the row, the remaining count and the summary follow', async () => {
      const page = await openArbitration(browser);
      await page.locator('#rf-arbitration-stage').selectOption('stage2');
      await waitFor(page, n => document.querySelectorAll('.rf-reading-records .rf-reading-record').length === n,
        'the second stage lists its two conflicts', { arg: STAGE2_CONFLICTS });
      assert.ok((await progressText(page)).includes(`剩余 ${STAGE2_CONFLICTS}`), await progressText(page));
      await page.locator('#rf-arbitration-include').click();
      await page.locator('#rf-arbitration-confirm').click();
      await waitFor(page, left => (document.querySelector('#rf-arbitration-reader .sd-track progress')?.getAttribute('aria-label') || '').includes(`剩余 ${left}`),
        'the remaining count drops', { arg: STAGE2_CONFLICTS - 1 });
      const rows = await listRows(page);
      assert.ok(rows[0].meta.includes('已裁决·纳入'), 'the decided row speaks its new word: ' + rows[0].meta);
      assert.equal((await badge(page)).text, `2 / ${STAGE2_CONFLICTS}`, 'the badge advances to the other pending item');
    });

    await check('the status narrowing holds the own four views with their counts and moves the list', async () => {
      const page = await openArbitration(browser);
      const options = await statusOptions(page);
      assert.equal(options.length, 4, 'the conflict page offers its own four views: ' + JSON.stringify(options));
      assert.match(options[0], new RegExp(`^全部文献 · ${CONFLICT_COUNT}$`), options[0]);
      assert.match(options[1], /^待裁决 · 0$/, 'the archived stage has nothing left to adjudicate: ' + options[1]);
      assert.equal(options[2], '草稿 · 0');
      assert.match(options[3], new RegExp(`^已裁决 · ${CONFLICT_COUNT}$`), options[3]);
      await selectStatus(page).selectOption('pending');
      await waitFor(page, n => document.querySelectorAll('.rf-reading-records .rf-reading-record').length === n,
        'narrowing to the waiting ones empties the settled stage', { arg: 0 });
      await selectStatus(page).selectOption('decided');
      await waitFor(page, n => document.querySelectorAll('.rf-reading-records .rf-reading-record').length === n,
        'narrowing to the decided ones keeps them all', { arg: CONFLICT_COUNT });
      await shot(page, 'arbws-status-decided');
      /* The same words in English: the narrowing, its counts and the page's own
         condition groups all speak the interface language. */
      await page.evaluate(() => RFLang.set('en'));
      await waitFor(page, n =>
        (document.querySelector('#rf-reading-list-arbitration .rf-reading-filters select option')
          || {textContent: ''}).textContent === 'All articles · ' + n,
        'the English words arrive on the status options', { arg: CONFLICT_COUNT });
      assert.deepEqual(await statusOptions(page),
        [`All articles · ${CONFLICT_COUNT}`, 'To adjudicate · 0', 'Draft · 0', `Adjudicated · ${CONFLICT_COUNT}`],
        'the four views speak English with their counts');
      const groupNames = await page.evaluate(() =>
        Array.from(document.querySelectorAll('#rf-reading-conditions-arbitration details > summary'))
          .map(node => node.textContent));
      assert.ok(groupNames.includes('Publication year') && groupNames.includes('Abstract') &&
        groupNames.includes('Full-text availability') && groupNames.includes('My arbitration reasons'),
        'the own condition groups speak English: ' + JSON.stringify(groupNames));
      await shot(page, 'arbws-english');
    });

    await check('a DOI search finds its one reference, narrowed in the page memory', async () => {
      const page = await openArbitration(browser);
      await searchField(page).fill('10.9999/arbws.7');
      await waitFor(page, n => document.querySelectorAll('.rf-reading-records .rf-reading-record').length === n,
        'the searched DOI keeps its one reference', { arg: 1 });
      assert.deepEqual(await rowTitles(page), ['Workspace Study 7']);
      await searchField(page).fill('10.9999/no-such-doi');
      await waitFor(page, n => document.querySelectorAll('.rf-reading-records .rf-reading-record').length === n,
        'a DOI that matches nothing empties the list', { arg: 0 });
    });

    await check('the condition groups: any value within a group, all groups together, every value counted', async () => {
      const page = await openArbitration(browser);
      await page.locator('#arbitrationConditionsToggle').click();
      await waitFor(page, () => !!document.querySelector('#rf-reading-conditions-arbitration:not([hidden])'),
        'the conditions panel opens');
      const years = facetSection(page, '发表年份');
      await years.locator('summary').click();
      const counts = await years.locator('label small').allTextContents();
      assert.ok(counts.includes('3') && counts.filter(count => count === '3').length >= 4,
        'every year value is counted on the rows: ' + JSON.stringify(counts));
      await years.locator('label').filter({hasText: '2016'}).click();
      await waitFor(page, n => document.querySelectorAll('.rf-reading-records .rf-reading-record').length === n,
        'the first year keeps its three references', { arg: 3 });
      await years.locator('label').filter({hasText: '2017'}).click();
      await waitFor(page, n => document.querySelectorAll('.rf-reading-records .rf-reading-record').length === n,
        'within the group either value is enough', { arg: 6 });
      const authors = facetSection(page, '作者');
      await authors.locator('summary').click();
      const screenerOne = await authors.locator('label').filter({hasText: 'Screener One'})
        .locator('small').textContent();
      assert.equal(screenerOne, '12', 'the author value carries its count');
      await authors.locator('label').filter({hasText: 'Screener One'}).click();
      await waitFor(page, n => document.querySelectorAll('.rf-reading-records .rf-reading-record').length === n,
        'across groups every named group must match', { arg: 3 });
      const titles = await rowTitles(page);
      assert.deepEqual(titles.sort(), ['Workspace Study 12', 'Workspace Study 2', 'Workspace Study 22'],
        'the survivors meet both groups: ' + JSON.stringify(titles));
      const resultLine = await page.evaluate(() =>
        document.querySelector('section[data-p="arbitration"] .rf-reading-result')?.textContent || '');
      assert.match(resultLine, /3 \/ 24/, 'the result line counts the narrowed scope');
      await shot(page, 'arbws-combined-groups');
      await page.locator('section[data-p="arbitration"] button.rf-reading-clear-filters').click();
      await waitFor(page, n => document.querySelectorAll('.rf-reading-records .rf-reading-record').length === n,
        'clearing brings the whole session back', { arg: CONFLICT_COUNT });
      assert.equal(await selectStatus(page).inputValue(), 'all', 'the status returns to all');
      assert.equal(await searchField(page).inputValue(), '', 'the quick search is emptied too');
      assert.equal(await facetSection(page, '发表年份').locator('input:checked').count(), 0,
        'no value stays picked');
    });

    await check('the full-text stage gains the availability group the first stage does not need', async () => {
      const page = await openArbitration(browser);
      await page.locator('#arbitrationConditionsToggle').click();
      await waitFor(page, () => !!document.querySelector('#rf-reading-conditions-arbitration:not([hidden])'),
        'the conditions panel opens');
      assert.equal(await facetSection(page, '全文是否可用').isVisible(), false,
        'the first stage carries no availability, so the group stays out of sight');
      await page.locator('#rf-arbitration-stage').selectOption('stage2');
      await waitFor(page, n => document.querySelectorAll('.rf-reading-records .rf-reading-record').length === n,
        'the second stage lists its two conflicts', { arg: STAGE2_CONFLICTS });
      await page.locator('#arbitrationConditionsToggle').click();
      await waitFor(page, () => {
        const group = Array.from(document.querySelectorAll('#rf-reading-conditions-arbitration details'))
          .find(node => (node.querySelector('summary')?.textContent || '') === '全文是否可用');
        return !!group && !group.hidden;
      }, 'the availability group shows on the full-text stage');
      const availability = facetSection(page, '全文是否可用');
      await availability.locator('summary').click();
      const unavailable = availability.locator('label').filter({hasText: '全文不可用'});
      assert.equal(await unavailable.locator('small').textContent(), '2',
        'both conflicts wait without an uploaded full text');
      await unavailable.click();
      /* Neither conflict has an uploaded full text, so the picked value keeps both. */
      await waitFor(page, n => document.querySelectorAll('.rf-reading-records .rf-reading-record').length === n,
        'the picked value keeps the rows that match it', { arg: STAGE2_CONFLICTS });
      assert.equal(await facetSection(page, '全文是否可用').locator('label').count(), 1,
        'the group offers only the value its rows carry');
      await shot(page, 'arbws-stage2-facets');
    });

    await check('saving one reference updates its row in place, its own reason and all, without a refetch', async () => {
      const page = await openArbitration(browser);
      await page.locator('#rf-arbitration-stage').selectOption('stage2');
      await waitFor(page, n => document.querySelectorAll('.rf-reading-records .rf-reading-record').length === n,
        'the second stage lists its two conflicts', { arg: STAGE2_CONFLICTS });
      const saveReason = '研究设计与本综述的入选标准不符';
      /* Earlier checks may have settled the first conflict; the one on the card
         is whatever still waits, and that is the row this save must move. */
      const savedTitle = await cardTitle(page);
      const remainingBefore = Number((((await progressText(page)) || '').match(/剩余 (\d+)/) || [])[1]);
      const badgeBefore = (await badge(page)).text;
      /* The user excludes the conflict on show, typing a custom reason. */
      await page.locator('#rf-arbitration-exclude').click();
      await page.locator('#rf-arbitration-reason').waitFor({state: 'visible'});
      await page.locator('#rf-arbitration-reason').selectOption('__custom__');
      await page.locator('#rf-arbitration-custom').fill(saveReason);
      await page.locator('#rf-arbitration-confirm').click();
      await waitFor(page, left => (document.querySelector('#rf-arbitration-reader .sd-track progress')?.getAttribute('aria-label') || '')
        .includes(`剩余 ${left}`), 'the remaining count drops', { arg: remainingBefore - 1 });
      const rows = await listRows(page);
      const savedRow = rows.find(row => row.title === savedTitle);
      assert.ok(savedRow, 'the saved row is still listed');
      assert.ok(savedRow.meta.includes('已裁决·排除'), 'the saved row speaks its new word: ' + savedRow.meta);
      assert.equal((await badge(page)).text, badgeBefore, 'the badge stays with the saved item');
      /* The save asked for only this one, and no whole session was fetched again. */
      const requests = await page.evaluate(() => window.__rfRequests);
      const postIndex = requests.findIndex(request =>
        request.method === 'POST' && request.url.includes('/screening-arbitrations/session/item'));
      assert.ok(postIndex >= 0, 'the save went out');
      const body = JSON.parse(requests[postIndex].body || '{}');
      assert.equal(body.item_only, true, 'the save says it wants only this one');
      assert.equal(body.reason, saveReason, 'the typed reason travels with the save');
      const refetch = requests.slice(postIndex + 1).find(request =>
        request.method === 'GET' && request.url.includes('/screening-arbitrations/session?'));
      assert.ok(!refetch, 'no whole session was fetched again after the save');
      // After the last decision the hub shows the overview for the archive check.
      if (await page.locator('[data-hub-tab=overview][aria-current=page]').isVisible()) {
        assert.equal(await page.locator('.ah-entry .ah-exclude').innerText(), '排除');
        await page.locator('[data-hub-tab=reader]').click();
      }
      /* The own reason shows up in the reasons group and filters to its row. */
      await page.locator('#arbitrationConditionsToggle').click();
      await waitFor(page, () => !!document.querySelector('#rf-reading-conditions-arbitration:not([hidden])'),
        'the conditions panel opens');
      const reasons = facetSection(page, '仲裁理由');
      await reasons.locator('summary').click();
      const fresh = reasons.locator('label').filter({hasText: saveReason});
      assert.equal(await fresh.locator('small').textContent(), '1',
        'the fresh reason is in the group with its count');
      await fresh.click();
      await waitFor(page, n => document.querySelectorAll('.rf-reading-records .rf-reading-record').length === n,
        'the fresh reason filters to its own row', { arg: 1 });
      assert.equal((await rowTitles(page))[0], savedTitle, 'the kept row is the excluded one');
      await shot(page, 'arbws-save-reason');
    });

    await check('leaving the page with a loaded session and coming back raises nothing and the list is fine', async () => {
      const page = await openArbitration(browser);
      await waitFor(page, () => document.querySelectorAll('.rf-reading-records .rf-reading-record').length > 0,
        'the first stage list is drawn');
      await nav(page, 'home');
      await nav(page, 'arbitration');
      await waitFor(page, () => !!document.querySelector('#rf-arbitration-card'),
        'the reader card is shown again', { timeout: 30000 });
      await waitFor(page, n => document.querySelectorAll('.rf-reading-records .rf-reading-record').length === n,
        'the list is drawn again', { arg: CONFLICT_COUNT });
      const errorsBefore = pageErrors.length;
      await nav(page, 'home');
      await nav(page, 'arbitration');
      await waitFor(page, n => document.querySelectorAll('.rf-reading-records .rf-reading-record').length === n,
        'the list is drawn again after the second round trip', { arg: CONFLICT_COUNT });
      assert.equal(pageErrors.length, errorsBefore, 'no uncaught page error on leaving or coming back');
      await shot(page, 'arbws-leave-page');
    });

    await check('the reading card reads like the screening card: authors, warning slot, design badge', async () => {
      const page = await openArbitration(browser);
      /* The authors row names the verbatim authors of the article on show. */
      await waitFor(page, () => (document.querySelector('#rf-arbitration-card .scr-authors') || {textContent: ''})
        .textContent.length > 0, 'the authors row is on the card');
      const authors = await page.evaluate(() =>
        document.querySelector('#rf-arbitration-card .scr-authors')?.textContent || '');
      assert.ok(authors.length > 0, 'the authors row carries the authors');
      /* The retraction slot is on the card and stays out of sight without a
         recorded finding (findings come from a retraction run). The judgment
         is Playwright's own visibility (the layout engine, the same judgment
         the rest of this file makes), not the hidden flag. */
      const slot = page.locator('#rf-arbitration-card .rf-retraction-slot');
      assert.equal(await slot.count(), 1, 'the retraction slot is on the card');
      assert.ok(await slot.isHidden(), 'no warning badge without a recorded finding');
      /* The design badge renders only while a classification exists for the
         key. Every conflict here was already screened, so the classifier has
         nothing for them and the badge stays away (no placeholder) - the
         data-bearing look is covered by the page script suite's seam stub. */
      await page.evaluate(title => {
        for (const row of document.querySelectorAll('.rf-reading-records .rf-reading-record-title')) {
          if (row.textContent === title) row.closest('.rf-reading-record').click();
        }
      }, 'Workspace Study 24');
      await waitFor(page, title => document.querySelector('#rf-arbitration-card .scr-title-text')?.textContent === title,
        'the card shows the randomized trial', { arg: 'Workspace Study 24' });
      await waitFor(page, () => document.querySelector('#rf-arbitration-card .rf-retraction-slot') !== null,
        'the card is fully drawn for the randomized trial');
      await waitFor(page, () => document.querySelector('#rf-arbitration-card [data-rf-sd-badge]') === null,
        'no design badge without a classification for the key');
      await shot(page, 'arbws-card-pieces');
    });

    await check('the private note stays on the server and away from another identity', async () => {
      const page = await openArbitration(browser);
      const noteText = 'This trial fits the review question; keep for the full text pass.';
      const saved = page.waitForResponse(r => r.url().endsWith('/session/personal') && r.ok());
      await page.locator('#rf-arbitration-personal-note').fill(noteText);
      await saved;
      /* Re-entering the page, the note comes back on the same article. */
      await nav(page, 'home');
      await nav(page, 'arbitration');
      await waitFor(page, () => !!document.querySelector('#rf-arbitration-card'),
        'the reader card is shown again', { timeout: 30000 });
      assert.equal(await page.locator('#rf-arbitration-personal-note').inputValue(), noteText,
        'the note comes back after re-entering the page');
      /* A second adjudicator identity reads no note of the first one. */
      const other = await openAs(browser, second.token);
      await pickTask(other, taskId);
      await nav(other, 'arbitration');
      /* The first stage is fully resolved for the team; the second identity's
         own pending conflicts live in the second stage. */
      await other.locator('#rf-arbitration-stage').selectOption('stage2');
      await expandQueue(other);
      await waitFor(other, n => document.querySelectorAll('.rf-reading-records .rf-reading-record').length === n,
        'the second identity sees the second stage conflicts', { arg: STAGE2_CONFLICTS });
      await waitFor(other, () => !!document.querySelector('#rf-arbitration-card'),
        'the second identity sees the reader card', { timeout: 30000 });
      await other.evaluate(title => {
        for (const row of document.querySelectorAll('.rf-reading-records .rf-reading-record-title')) {
          if (row.textContent === title) row.closest('.rf-reading-record').click();
        }
      }, 'Workspace Study 1');
      await waitFor(other, title => document.querySelector('#rf-arbitration-card .scr-title-text')?.textContent === title,
        'the second identity opens the same article', { arg: 'Workspace Study 1' });
      assert.equal(await other.locator('#rf-arbitration-personal-note').inputValue(), '',
        'the second identity reads an empty note');
      await shot(page, 'arbws-note-own');
    });

    await check('on a narrow window the list starts collapsed and opens from the toggle', async () => {
      const page = await openArbitration(browser, { viewport: { width: 390, height: 844 } });
      assert.equal(await dockVisible(page), false, 'the list starts collapsed on a narrow window');
      assert.equal(await page.locator('#arbitrationQueueToggle').isVisible(), true, 'the toggle is there');
      await shot(page, 'arbws-narrow-closed');
      await page.locator('#arbitrationQueueToggle').click();
      await waitFor(page, () => {
        const dock = document.querySelector('#rf-arbitration-reader .rf-reading-dock');
        return !!dock && !dock.hidden && dock.getBoundingClientRect().width > 50;
      }, 'the toggle opens the list');
      await waitFor(page, n => document.querySelectorAll('.rf-reading-records .rf-reading-record').length === n,
        'the narrow list carries every reference', { arg: CONFLICT_COUNT });
      await shot(page, 'arbws-narrow-open');
    });

    await check('the list and the conditions trigger are on the card', async () => {
      const page = await openArbitration(browser);
      assert.equal(await page.locator('#arbitrationQueueToggle').isVisible(), true);
      assert.equal(await page.locator('#arbitrationConditionsToggle').isVisible(), true);
      assert.equal(await page.locator('#rf-arbitration-position').isVisible(), true);
    });

    /* ----- the count of what has not taken effect yet opens into a panel ----- */
    const openPending = async (options, taskId = pending.taskId) => {
      const page = await openAs(browser, arbiter.token, options);
      await pickTask(page, taskId);
      await nav(page, 'arbitration');
      await pendingControl(page).waitFor({ state: 'visible', timeout: 30000 });
      return page;
    };

    await check('references a screener has not voted on yet: the footer count opens into a panel grouped by reason', async () => {
      const page = await openPending();
      const control = pendingControl(page);
      assert.equal(await control.getAttribute('aria-expanded'), 'false', 'the panel starts closed');
      assert.equal(await pendingPanel(page).count(), 0, 'nothing of a panel is on the page');
      const label = await control.innerText();
      assert.ok(label.includes(`有 ${PENDING_COUNT} 条已归档的仲裁尚未在团队流程中生效。`),
        'the control keeps the sentence of the count: ' + label);
      await control.click();
      await pendingPanel(page).waitFor({ state: 'visible' });
      assert.equal(await control.getAttribute('aria-expanded'), 'true');
      assert.equal(await control.getAttribute('aria-controls'), 'rf-arbitration-pending');
      const groups = await panelGroups(page);
      assert.deepEqual(groups.map(group => [group.reason, group.heading, group.count, group.advice]), [
        ['pending_screening', '部分筛选员尚未提交意见', String(PENDING_COUNT), '所有筛选员提交该文献的筛选意见后，重新打开本页，裁决将自动生效。']],
        'the reason is named by the page and says what to do');
      assert.deepEqual(groups[0].rows, pending.waiting.map(key => ({
        title: pending.titles[key], meta: `${pending.years[key]} · 已裁决·纳入`, button: null })),
        'every waiting reference is one row: its title, its year and the arbitrator own conclusion');
      const panelText = await pendingPanel(page).innerText();
      for (const secret of [screenerA.username, screenerB.username, second.username, EXCLUDE_REASON]) {
        assert.equal(panelText.includes(secret), false, `nothing of the screeners is in the panel: ${secret}`);
      }
      assert.equal(panelText.includes('pending_screening'), false, 'the reason code is never shown');
      assert.deepEqual(await panelFits(page), [], 'nothing runs past an edge');
      assert.equal(await focusedId(page), 'rf-arbitration-pending', 'the focus moved into the panel');
      await shot(page, 'arbws-pending-zh-desktop');
      /* Escape closes the panel and the focus comes back to the control. */
      await page.keyboard.press('Escape');
      await waitFor(page, () => !document.querySelector('#rf-arbitration-pending'), 'the panel closed');
      assert.equal(await control.getAttribute('aria-expanded'), 'false');
      assert.equal(await focusedId(page), 'rf-arbitration-pending-toggle', 'the focus came back to the control');
      /* The control opens it again; from the control, Enter closes it and the
         focus stays on the control. */
      await control.click();
      await pendingPanel(page).waitFor({ state: 'visible' });
      await control.focus();
      await page.keyboard.press('Enter');
      await waitFor(page, () => !document.querySelector('#rf-arbitration-pending'), 'the panel closed again');
      assert.equal(await focusedId(page), 'rf-arbitration-pending-toggle');
      await page.context().close();
    });

    await check('a roster without two screeners: the panel names the workflow as not ready and says who acts', async () => {
      assert.ok(notReady, 'the task of one screening member could not be built: ' + notReadyError);
      const page = await openPending(undefined, notReady.taskId);
      await pendingControl(page).click();
      await pendingPanel(page).waitFor({ state: 'visible' });
      const groups = await panelGroups(page);
      assert.deepEqual(groups.map(group => [group.reason, group.heading, group.count, group.advice]), [
        ['unavailable', '工作流程尚未就绪', '2', '请联系任务负责人检查团队设置。重新打开本页后，系统将自动重试。']]);
      assert.deepEqual(groups[0].rows.map(row => row.title), notReady.waiting.map(key => notReady.titles[key]));
      assert.deepEqual(await panelFits(page), []);
      await page.context().close();
    });

    await check('every reason at once, and the reference whose screening votes changed goes back to the queue from the panel', async () => {
      const page = await openAs(browser, arbiter.token);
      /* The server reports changed screening votes only when they change while
         the session is being sealed — a moment no gate can wait for — and a
         sealing failure needs a failing store. Their answers, the ones the
         server tests pin, are replayed here over the real answer of this task;
         two references keep the real reason. The page itself runs unchanged. */
      /* …replayed… The reference whose votes changed is the fourth of the
         list, so that "landing on it" cannot be confused with "landing on the
         first one waiting" (the first of the list is back in the queue too). */
      const [first, , chinese, changed, fifth, sixth] = pending.waiting;
      const four = { [changed]: 'votes_changed', [first]: 'pending_screening', [fifth]: 'pending_screening',
        [chinese]: 'unavailable', [sixth]: 'not_sealed' };
      const groupsOf = pendingMap => Object.entries(pendingMap)
        .map(([zotero_key, reason]) => ({ reason, code: null, keys: [zotero_key] }));
      let reopened = false;
      await page.route(/\/screening-arbitrations\/session\?/, async route => {
        const response = await route.fetch();
        const data = await response.json();
        if (Array.isArray(data.items) && data.workflow) {
          if (!reopened) {
            data.workflow = { sealed: [], pending: four, error: null, unavailable: 'task_not_registered',
              pending_groups: groupsOf(four) };
          } else {
            /* The server puts the reference whose votes changed back into the
               queue; the first of the list waits there as well. */
            const { [changed]: _back, [first]: _new, ...stillWaiting } = four;
            data.status = 'open';
            data.snapshot_id = null;
            data.items = data.items.map(item => [changed, first].includes(item.zotero_key)
              ? { ...item, status: 'pending' } : item);
            data.workflow = { sealed: [], pending: stillWaiting, error: null,
              unavailable: 'task_not_registered', pending_groups: groupsOf(stillWaiting) };
          }
        }
        await route.fulfill({ response, body: JSON.stringify(data) });
      });
      await pickTask(page, pending.taskId);
      await nav(page, 'arbitration');
      await pendingControl(page).waitFor({ state: 'visible', timeout: 30000 });
      assert.ok((await pendingControl(page).innerText()).includes('有 5 条'), 'the count is the five waiting references');
      await pendingControl(page).click();
      await pendingPanel(page).waitFor({ state: 'visible' });
      const groups = await panelGroups(page);
      assert.deepEqual(groups.map(group => [group.reason, group.heading, group.count]), [
        ['votes_changed', '筛选意见已变更，请重新裁决', '1'],
        ['pending_screening', '部分筛选员尚未提交意见', '2'],
        ['unavailable', '工作流程尚未就绪', '1'],
        ['not_sealed', '本次裁决未能确认生效', '1']], 'four groups in the order of who acts: the arbitrator first');
      assert.deepEqual(groups[0].rows, [{ title: pending.titles[changed], button: '重新裁决', meta: `${pending.years[changed]} · 已裁决·纳入` }],
        'the reference whose votes changed carries the way back to it');
      assert.equal(await pendingPanel(page).locator('button').count(), 1, 'no other group holds a button');
      assert.deepEqual(groups.slice(1).map(group => group.advice), [
        '所有筛选员提交该文献的筛选意见后，重新打开本页，裁决将自动生效。', '请联系任务负责人检查团队设置。重新打开本页后，系统将自动重试。',
        '重新打开本页后，系统将自动重试。如问题仍未解决，请联系任务负责人检查团队设置。'], 'every other group says who does what');
      await shot(page, 'arbws-pending-four-reasons');
      /* The keyboard reaches the way back from the panel, and Escape still closes it. */
      assert.equal(await focusedId(page), 'rf-arbitration-pending');
      await page.keyboard.press('Tab');
      await waitFor(page, () => document.activeElement?.textContent === '重新裁决', 'Tab reaches the way back');
      await page.keyboard.press('Escape');
      await waitFor(page, () => !document.querySelector('#rf-arbitration-pending'), 'the panel closed from its row');
      assert.equal(await focusedId(page), 'rf-arbitration-pending-toggle');
      /* The way back: the session is opened again from the server and the page
         lands on that reference, which waits again. */
      const before = (await page.evaluate(() => window.__rfRequests)).length;
      await pendingControl(page).click();
      await pendingPanel(page).waitFor({ state: 'visible' });
      reopened = true;
      await pendingPanel(page).locator('button').click();
      await waitFor(page, title => document.querySelector('#rf-arbitration-card .scr-title-text')?.textContent === title
        && !!document.querySelector('#rf-arbitration-include'), 'the page lands on the reference, waiting again',
        { arg: pending.titles[changed] });
      assert.equal(await pendingPanel(page).count(), 0, 'the panel closed');
      assert.ok((await pendingControl(page).innerText()).includes('有 3 条'), 'the count follows the reopened session');
      assert.equal((await badge(page)).text, '4 / 6', 'the page landed on that reference, not on the first one waiting');
      const sent = (await page.evaluate(() => window.__rfRequests)).slice(before);
      assert.ok(sent.some(request => request.method === 'GET' && /session\?stage=stage1/.test(request.url)),
        'the session was opened again from the server');
      assert.equal(await focusedId(page), 'rf-arbitration-title', 'the focus is not lost after the jump');
      await page.context().close();
    });

    await check('the panel speaks English and Arabic from right to left, on a wide, a medium and a narrow window', async () => {
      const long = PENDING_TITLES[3];
      const chinese = PENDING_TITLES[2];
      const looks = [
        { name: 'en', language: 'en', viewport: { width: 1440, height: 1000 }, direction: 'ltr',
          heading: 'A screener has not voted yet',
          advice: 'Once every screener has voted on this reference, it takes effect automatically when this page is reopened.' },
        { name: 'ar', language: 'ar', viewport: { width: 1440, height: 1000 }, direction: 'rtl',
          heading: 'لم يصوّت أحد أعضاء الفرز بعد' },
        { name: 'medium', language: 'en', viewport: { width: 800, height: 900 }, direction: 'ltr',
          heading: 'A screener has not voted yet' },
        { name: 'narrow', language: 'en', viewport: { width: 390, height: 844 }, direction: 'ltr',
          heading: 'A screener has not voted yet' }];
      for (const look of looks) {
        const page = await openPending({ viewport: look.viewport });
        await page.evaluate(language => RFLang.set(language), look.language);
        await pendingControl(page).click();
        await waitFor(page, heading =>
          (document.querySelector('#rf-arbitration-pending [data-reason] h3 span')?.textContent || '') === heading,
          `the panel speaks ${look.name}`, { arg: look.heading });
        assert.equal(await page.evaluate(() => document.documentElement.dir), look.direction, look.name);
        const rows = (await panelGroups(page))[0].rows.map(row => row.title);
        assert.ok(rows.includes(long) && rows.includes(chinese), 'the long and the Chinese titles are whole in the panel: ' + look.name);
        assert.deepEqual(await panelFits(page), [], `nothing runs past an edge (${look.name})`);
        await shot(page, `arbws-pending-${look.name}`);
        await page.context().close();
      }
    });

    /* ---------- another arbitrator makes references take effect ---------- */
    /* A third screener of their own (the second identity is the other arbitrator
       here); the tasks are made now, long after the accounts of the first task,
       so the registration limit of a minute is not in the way. */
    const thirdScreener = await register('arbwsst3');
    const team = { first: screenerA, second: screenerB, third: thirdScreener, other: second };
    const typing = await seedPeer(arbiter, team, [2], 'arbws-peer-typing-gate');
    const own = await seedPeer(arbiter, team, [], 'arbws-peer-own-gate');
    const openPeer = async which => {
      const page = await openAs(browser, arbiter.token);
      await pickTask(page, which.taskId);
      await nav(page, 'arbitration');
      await expandQueue(page);
      await waitFor(page, () => document.querySelectorAll('.rf-reading-records .rf-reading-record').length === 3,
        'the three conflicts are listed', { timeout: 30000 });
      await page.bringToFront();
      return page;
    };
    const openReasonFor = async (page, title) => {
      await page.locator('.rf-reading-records .rf-reading-record', { hasText: title }).click();
      await waitFor(page, wanted => (document.querySelector('#rf-arbitration-card .scr-title')?.textContent || '') === wanted,
        'the card shows the reference', { arg: title });
      await page.locator('#rf-arbitration-exclude').click();
      const reason = page.locator('#rf-arbitration-reason');
      /* With the reason library the reason is chosen from a list and the typed one
       * goes into a field of its own; without it (not loaded, or unavailable) the
       * page falls back to one text field. */
      const custom = (await reason.evaluate(node => node.tagName)) === 'SELECT'
        ? (await reason.selectOption('__custom__'), page.locator('#rf-arbitration-custom'))
        : reason;
      await custom.type(PEER_TYPED, { delay: 12 });
      return custom;
    };
    const rowMeta = (page, title) => page.evaluate(wanted => {
      const row = Array.from(document.querySelectorAll('.rf-reading-records .rf-reading-record'))
        .find(entry => entry.querySelector('.rf-reading-record-title')?.textContent === wanted);
      return row ? { meta: row.querySelector('.rf-reading-record-meta')?.textContent || '', state: row.dataset.status } : null;
    }, title);

    await check('another arbitrator makes references take effect while the page is open: the typed reason stays, the row says whose doing it was, the counts follow', async () => {
      const page = await openPeer(typing);
      const waiting = PEER_TITLES[2], decided = PEER_TITLES[0], leaving = PEER_TITLES[1];
      assert.deepEqual((await listRows(page)).map(row => [row.title, row.meta]), [
        [decided, '2021 · 已裁决·纳入'], [leaving, '2021 · 待裁决'], [waiting, '2021 · 待裁决']]);
      assert.deepEqual(await statusOptions(page), ['全部文献 · 3', '待裁决 · 2', '草稿 · 0', '已裁决 · 1']);
      assert.equal(await progressText(page), '裁决进度 1 / 3 · 剩余 2');
      const custom = await openReasonFor(page, waiting);
      assert.equal(await custom.inputValue(), PEER_TYPED);
      const inputId = await custom.evaluate(node => node.id);
      assert.equal(await page.evaluate(() => document.activeElement?.id), inputId,
        'the arbitrator is typing in the reason');
      const before = (await page.evaluate(() => window.__rfRequests)).length;
      /* The other arbitrator decides everything their way and archives: the two
       * references every screener voted on take effect, the one still waiting
       * for the third screener does not. */
      const archived = await adjudicateAll(second.token, typing.taskId, typing.keys, 'include');
      assert.deepEqual([...archived.workflow.sealed].sort(), [...typing.keys.slice(0, 2)].sort(),
        'the two references every screener voted on took effect: ' + JSON.stringify(archived.workflow));
      assert.deepEqual(archived.workflow.pending, {[typing.keys[2]]: 'pending_screening'},
        'the reference the third screener has not voted on waits');
      /* Nobody touches the page: it asks again on its own and the row changes. */
      await waitFor(page, wanted => {
        const row = Array.from(document.querySelectorAll('.rf-reading-records .rf-reading-record'))
          .find(entry => entry.querySelector('.rf-reading-record-title')?.textContent === wanted);
        return (row?.querySelector('.rf-reading-record-meta')?.textContent || '').includes('其他裁决员已确认生效');
      }, 'the row of the reference the other arbitrator made effective is marked', { timeout: 45000, arg: decided });
      const sent = (await page.evaluate(() => window.__rfRequests)).slice(before);
      assert.ok(sent.some(request => request.method === 'GET' && /session\?stage=stage1/.test(request.url)),
        'the page asked for the session again by itself');
      assert.equal(sent.filter(request => request.method === 'POST' && /screening-arbitrations\/session\/(item|finish)/.test(request.url)).length, 0,
        'and wrote no decision');
      assert.equal(await custom.inputValue(), PEER_TYPED, 'the typed reason is still in its input');
      assert.equal(await custom.evaluate(node => node === document.activeElement), true,
        'the focus never left the input');
      assert.equal(await custom.evaluate(node => !node.disabled), true, 'the input stays usable');
      assert.equal(await cardTitle(page), waiting, 'the arbitrator stays on the reference they were typing for');
      assert.deepEqual(await rowMeta(page, decided), { meta: '2021 · 其他裁决员已确认生效', state: 'peer' });
      assert.deepEqual((await listRows(page)).map(row => row.title), [decided, waiting],
        'the reference the other arbitrator decided differently left the list');
      assert.deepEqual(await statusOptions(page), ['全部文献 · 2', '待裁决 · 1', '草稿 · 1', '已裁决 · 1'], 'the counts follow');
      assert.equal(await progressText(page), '裁决进度 1 / 2 · 剩余 1');
      assert.equal((await badge(page)).text, '2 / 2');
      assert.ok((await page.evaluate(() => document.getElementById('toasts')?.textContent || ''))
        .includes('其他裁决员已确认 1 条裁决生效，列表已更新。'), 'one line says what happened');
      await custom.type(PEER_MORE, { delay: 12 });
      assert.equal(await custom.inputValue(), PEER_TYPED + PEER_MORE, 'typing goes on where it was');
      await shot(page, 'arbws-peer-typing');
      /* The save goes through with the whole reason. */
      const savedFrom = (await page.evaluate(() => window.__rfRequests)).length;
      await page.locator('#rf-arbitration-confirm').click();
      await waitFor(page, wanted => {
        const row = Array.from(document.querySelectorAll('.rf-reading-records .rf-reading-record'))
          .find(entry => entry.querySelector('.rf-reading-record-title')?.textContent === wanted);
        return (row?.querySelector('.rf-reading-record-meta')?.textContent || '').includes('已裁决·排除');
      }, 'the reference is excluded', { arg: waiting });
      const saves = (await page.evaluate(() => window.__rfRequests)).slice(savedFrom)
        .filter(request => request.method === 'POST' && /session\/item/.test(request.url));
      assert.equal(saves.length, 1, 'one save');
      assert.equal(JSON.parse(saves[0].body).reason, PEER_TYPED + PEER_MORE, 'with the whole typed reason');
      /* The same moment in English. */
      await page.evaluate(() => RFLang.set('en'));
      await waitFor(page, wanted => {
        const row = Array.from(document.querySelectorAll('.rf-reading-records .rf-reading-record'))
          .find(entry => entry.querySelector('.rf-reading-record-title')?.textContent === wanted);
        return (row?.querySelector('.rf-reading-record-meta')?.textContent || '').endsWith('In effect by someone else');
      }, 'the row speaks English', { arg: decided });
      await shot(page, 'arbws-peer-en');
      await page.context().close();
    });

    await check('the reference being typed on is the one the other arbitrator made effective: the save is refused and the typed reason stays on the page', async () => {
      const page = await openPeer(own);
      const typed = PEER_TITLES[2], kept = PEER_TITLES[0];
      const custom = await openReasonFor(page, typed);
      assert.equal(await custom.inputValue(), PEER_TYPED);
      const archived = await adjudicateAll(second.token, own.taskId, own.keys, 'include');
      assert.deepEqual([...archived.workflow.sealed].sort(), [...own.keys].sort(), 'every reference took effect');
      await page.locator('#rf-arbitration-confirm').click();
      await waitFor(page, () => (document.querySelector('#rf-arbitration-reader .mp-error')?.textContent || '')
        .includes('该条目的仲裁已生效，不能改判。'), 'the refusal is shown');
      const note = page.locator('#rf-arbitration-kept');
      await waitFor(page, () => !!document.querySelector('#rf-arbitration-kept .rf-arbitration-kept-draft'),
        'the typed reason is held on the page');
      assert.equal(await note.getAttribute('data-rf-key'), own.keys[2], 'named after the reference it was typed for');
      assert.equal(await page.locator('#rf-arbitration-kept .rf-arbitration-kept-draft').textContent(), PEER_TYPED,
        'word for word');
      assert.equal(await page.locator('#rf-arbitration-kept p').first().textContent(), '已保留正在编辑的理由，可复制以下内容。');
      assert.equal(await page.locator('#rf-arbitration-custom:visible').count(), 0, 'it is not put into another reference');
      assert.deepEqual(await rowMeta(page, kept), { meta: '2021 · 其他裁决员已确认生效', state: 'peer'},
        'the reference decided the same way stayed and is marked');
      assert.deepEqual((await listRows(page)).map(row => row.title), [kept]);
      await shot(page, 'arbws-peer-refused');
      await page.getByRole('button', { name: '知道了', exact: true }).click();
      await waitFor(page, () => !document.querySelector('#rf-arbitration-kept'), 'the note goes away');
      await page.context().close();
    });

    /* ---------- the study-design badge of the screening page on the adjudication card ---------- */
    await check('the study-design badge of the screening page shows on the adjudication card only while its switch is on', async () => {
      const designAsks = async page => (await page.evaluate(() => window.__rfRequests))
        .filter(request => request.url.includes('/study-designs')).length;
      const turnSwitch = async (page, on) => {
        /* The switch is a local preference: another window of the same browser turns it. */
        const other = await page.context().newPage();
        await other.goto(SERVER + '/reader_page.css');
        await other.evaluate(value => localStorage.setItem('rf_screen_design_detection', value), String(on));
        await other.close();
      };
      /* Off, which is the default: nothing on the card, and the page does not ask. */
      const page = await openArbitration(browser);
      await page.locator('.rf-reading-records .rf-reading-record').filter({ hasText: 'Workspace Study 24' }).first().click();
      await waitFor(page, () => (document.querySelector('#rf-arbitration-card .scr-title-text')?.textContent || '') === 'Workspace Study 24',
        'the reference whose abstract reads like a randomized trial is on show');
      assert.equal(await page.locator('#rf-arbitration-card .rfl-design-badge').count(), 0, 'no badge while the switch is off');
      assert.equal(await designAsks(page), 0, 'nothing is asked about study designs while the switch is off');
      await shot(page, 'arbws-design-off');
      await turnSwitch(page, true);
      await waitFor(page, () => !!document.querySelector('#rf-arbitration-card .rfl-design-badge'),
        'the badge joins the card once the switch is on', { timeout: 20000 });
      const design = await page.evaluate(() => {
        const node = document.querySelector('#rf-arbitration-card .rfl-design-badge');
        const year = node.closest('.rf-reader-meta').querySelector('.scr-year');
        return { text: node.textContent, design: node.getAttribute('data-design'), title: node.title,
          aria: node.getAttribute('aria-label'),
          besideYear: !!year && year.parentElement === node.parentElement };
      });
      assert.equal(design.text, '综 (Review)', 'the badge says what the screening page says for a systematic review');
      assert.equal(design.design, 'review', 'the badge names the family of the design the server gave');
      assert.equal(design.title, '本地关键词规则判定为「系统综述」（命中：systematic review）。仅供参考，请人工核对。',
        'the hover text is the sentence of the screening page');
      assert.equal(design.aria, '研究设计（本地规则）: 系统综述', 'the badge is named for assistive technology');
      assert.equal(design.besideYear, true, 'the badge stands in the authors row beside the year');
      assert.equal(await designAsks(page), 1, 'the designs were asked for once');
      assert.equal(await cardTitleText(page), 'Workspace Study 24', 'the card on show stayed the card on show');
      await shot(page, 'arbws-design-on');
      await turnSwitch(page, false);
      await waitFor(page, () => !document.querySelector('#rf-arbitration-card .rfl-design-badge'), 'the badge leaves once the switch is off');
      assert.equal(await cardTitleText(page), 'Workspace Study 24', 'the card on show stayed the card on show');
      await page.context().close();
    });

    await check('no uncaught page error', async () => {
      assert.deepEqual(pageErrors, []);
    });

    await check('the page reopens at the reference last looked at, and the keyboard decides and pages', async () => {
      const page = await openArbitration(browser);
      await page.locator('#rf-arbitration-stage').selectOption('stage2');
      await waitFor(page, n => document.querySelectorAll('.rf-reading-records .rf-reading-record').length === n,
        'the second stage lists its conflicts', { arg: STAGE2_CONFLICTS });
      /* Walk to the second conflict, leave, come back: the page lands there. */
      const secondTitle = await page.evaluate(() =>
        document.querySelectorAll('.rf-reading-records .rf-reading-record-title')[1]?.textContent || '');
      await page.locator('.rf-reading-records .rf-reading-record').nth(1).click();
      await waitFor(page, title => document.querySelector('#rf-arbitration-card .scr-title-text')?.textContent === title,
        'the card shows the second conflict', { arg: secondTitle });
      await nav(page, 'home');
      await nav(page, 'arbitration');
      await waitFor(page, () => !!document.querySelector('#rf-arbitration-card'),
        'the reader card is shown again', { timeout: 30000 });
      assert.equal(await cardTitle(page), secondTitle, 'the page reopens at the remembered reference');
      /* The keyboard on a pending reference: the second adjudicator's own
         second-stage session has both conflicts waiting for them. */
      const other = await openAs(browser, second.token);
      await pickTask(other, taskId);
      await nav(other, 'arbitration');
      /* The team's first stage is fully settled and reads back read-only, so
         the second identity works in their own second-stage session. The stage
         select is disabled while a session request is in flight, so wait for
         it to come back before switching. */
      await other.waitForFunction(
        () => { const node = document.querySelector('#rf-arbitration-stage'); return !!node && !node.disabled; },
        null, { timeout: 60000 });
      await other.locator('#rf-arbitration-stage').selectOption('stage2');
      await expandQueue(other);
      await waitFor(other, n => document.querySelectorAll('.rf-reading-records .rf-reading-record').length === n,
        'the second identity sees both conflicts waiting', { arg: STAGE2_CONFLICTS });
      await waitFor(other, () => !!document.querySelector('#rf-arbitration-card'),
        'the second identity sees the reader card', { timeout: 30000 });
      const otherTitles = () => other.evaluate(() =>
        Array.from(document.querySelectorAll('.rf-reading-records .rf-reading-record-title'))
          .map(node => node.textContent));
      const otherMetas = () => other.evaluate(() =>
        Array.from(document.querySelectorAll('.rf-reading-records .rf-reading-record-meta'))
          .map(node => node.textContent));
      const keyboardReason = 'Outcomes not usable for this review.';
      const posts = () => other.evaluate(() =>
        window.__rfRequests.filter(request => request.method === 'POST' && request.url.includes('/screening-arbitrations/session/item')).length);
      const postsBefore = await posts();
      /* The stage select keeps the focus after selectOption; the keyboard works
         on the page itself, so hand the focus back to the body first. */
      await other.evaluate(() => document.body.focus());
      /* A single key press can land in a transient overlay or in the page's
         busy guard, so each key presses until its effect shows. Paging is
         idempotent at the ends of the queue, and the save keys are swallowed
         while busy or once decided, so a retry never double-acts. */
      const pressUntil = async (page, key, probe, arg, label) => {
        const deadline = Date.now() + 20000;
        let last;
        while (Date.now() < deadline) {
          await page.keyboard.press(key);
          try {
            last = await page.evaluate(probe, arg);
            if (last === true) return;
          } catch (_) { last = 'evaluate failed'; }
          await page.waitForTimeout(400);
        }
        throw new Error('timed out (' + label + '): ' + JSON.stringify(last));
      };
      /* Right pages forward; 1 includes the reference on the card. */
      const titles = await otherTitles();
      await pressUntil(other, 'ArrowRight',
        seen => document.querySelector('#rf-arbitration-card .scr-title-text')?.textContent === seen,
        titles[1], 'the right arrow pages forward');
      /* The keyboard decides only a pending reference: fail here, with the row
         words in the message, if the conflicts do not wait for this identity. */
      assert.ok(((await otherMetas())[1] || '').includes('待裁决'),
        'the paged-to reference waits for this identity: ' + JSON.stringify(await otherMetas()));
      await other.keyboard.press('1');
      assert.equal(await posts(), postsBefore, 'selection does not conclude a reference');
      await other.keyboard.press('Control+Enter');
      await waitFor(other, () => {
        const metas = Array.from(document.querySelectorAll('.rf-reading-records .rf-reading-record-meta'))
          .map(node => node.textContent);
        return (metas[1] || '').includes('已裁决·纳入');
      }, 'the included row reads decided');
      /* Left pages back; 3 opens the reason UI; a typed reason and Ctrl + Enter save
         the exclusion. */
      await pressUntil(other, 'ArrowLeft',
        seen => document.querySelector('#rf-arbitration-card .scr-title-text')?.textContent === seen,
        titles[0], 'the left arrow pages back');
      const reasonDeadline = Date.now() + 20000;
      while (!(await other.locator('#rf-arbitration-reason').isVisible().catch(() => false))) {
        if (Date.now() > reasonDeadline) throw new Error('timed out (the 3 key opens the reason UI)');
        await other.keyboard.press('3');
        await other.waitForTimeout(400);
      }
      await other.locator('#rf-arbitration-reason').selectOption('__custom__');
      await other.locator('#rf-arbitration-custom').fill(keyboardReason);
      await other.locator('#rf-arbitration-custom').press('Control+Enter');
      await waitFor(other, () => {
        const metas = Array.from(document.querySelectorAll('.rf-reading-records .rf-reading-record-meta'))
          .map(node => node.textContent);
        return (metas[0] || '').includes('已裁决·排除');
      }, 'the excluded row reads decided');
      assert.equal(await posts(), postsBefore + 2, 'the keyboard saved include and exclude');
      const lastBody = JSON.parse(await other.evaluate(() =>
        window.__rfRequests.filter(request => request.url.includes('/screening-arbitrations/session/item'))
          .slice(-1)[0]?.body || '{}'));
      assert.equal(lastBody.decision, 'exclude', 'the keyboard saved the exclusion');
      assert.equal(lastBody.reason, keyboardReason, 'the typed reason travels with the keyboard save');
      /* 2 does nothing: no save, and no skip anywhere. */
      await other.keyboard.press('2');
      await other.waitForTimeout(400);
      assert.equal(await posts(), postsBefore + 2, 'the 2 key sends nothing');
      for (const label of await other.evaluate(() =>
        Array.from(document.querySelectorAll('#rf-arbitration-card button')).map(node => node.textContent))) {
        assert.ok(!/跳过/.test(label), 'no skip button exists');
      }
      await shot(other, 'arbws-place-keyboard');
    });

    /* A headless page cannot be talked out of focus: bringToFront on a second
       page and the CDP focus emulation both leave document.hasFocus() true and
       visibilityState "visible", so the unfocused page cannot be observed that
       way (the independent review measured 2 asks in 16.5 s while "unfocused").
       This check does the next truest thing and says so: it makes the page
       itself believe it is in the background by replacing exactly the three
       things the page's own guards read — document.visibilityState,
       document.hidden and document.hasFocus() — with the background answers,
       then dispatching visibilitychange and blur. Proven: the page's own
       guards, running as real browser code on a real page, hold the asks of
       the team progress back for a full asking interval, and the way-back path
       (visibilitychange/focus) asks again on its own. Not proven: the
       browser's own throttling of a really backgrounded tab (headless timers
       keep running) and anything an operating system does to a hidden window. */
    await check('a page that believes it is in the background asks no team-progress and asks again at once when it is back', async () => {
      const page = await openArbitration(browser);
      await waitFor(page, () => document.querySelectorAll('.rf-reading-records .rf-reading-record').length > 0,
        'the first stage list is drawn');
      /* Count every ask of the team progress from here on (the reader's own
         asking and the shell's team poll both go through fetch). */
      await page.evaluate(() => {
        window.__teamProgressAt = [];
        const send = window.fetch;
        window.fetch = function (input, init) {
          try {
            const url = typeof input === 'string' ? input : (input && input.url) || '';
            if (String(url).includes('/team-progress')) window.__teamProgressAt.push(Date.now());
          } catch (_) { /* recording must never break the page */ }
          return send.apply(this, arguments);
        };
      });
      /* Into the background, in the same page turn as the counter went up, so
         no ask can slip in between the two steps. */
      await page.evaluate(() => {
        Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
        Object.defineProperty(document, 'hidden', { configurable: true, get: () => true });
        document.hasFocus = () => false;
        document.dispatchEvent(new Event('visibilitychange'));
        window.dispatchEvent(new Event('blur'));
      });
      const state = await page.evaluate(() => ({
        believes: document.visibilityState === 'hidden' && document.hidden === true && !document.hasFocus(),
        asks: window.__teamProgressAt.length,
      }));
      assert.equal(state.believes, true, 'the page itself now reports the background');
      await page.waitForTimeout(16500);          // one full asking interval (15 s) plus margin
      const during = await page.evaluate(() => ({
        asks: window.__teamProgressAt.length,
        held: document.visibilityState === 'hidden' && !document.hasFocus(),
      }));
      assert.equal(during.held, true, 'the page stayed in the background the whole time');
      assert.equal(during.asks, state.asks,
        `no team-progress went out while the page believed itself unfocused (was ${state.asks}, now ${during.asks})`);
      /* Back to the foreground: put the real answers back (the replacements
         are own properties shadowing the prototypes) and tell the page. */
      const asksBefore = await page.evaluate(() => {
        delete document.visibilityState;
        delete document.hidden;
        delete document.hasFocus;
        document.dispatchEvent(new Event('visibilitychange'));
        window.dispatchEvent(new Event('focus'));
        return window.__teamProgressAt.length;
      });
      await waitFor(page, from => window.__teamProgressAt.length > from,
        'the page asks about the team progress again on its own', { arg: asksBefore, timeout: 12000 });
      const resume = await page.evaluate(from => ({
        asked: window.__teamProgressAt.length > from,
        visible: document.visibilityState === 'visible',
      }), asksBefore);
      assert.equal(resume.visible, true, 'the page reports the foreground again');
    });

    /* ----- the reasons of the two screeners in the panel of the original decisions ----- */
    /* A fourth task of the same arbitrator: four conflicts. The first screener includes, with
       a reason on the first two, without one on the third, and with a sentence the dictionary
       of the page knows on the fourth; the second excludes every one with a reason. */
    const REASON_TITLES = [1, 2, 3, 4].map(index => `Workspace reason ${index}`);
    const INCLUDE_REASON = '随机对照试验，和研究问题一致，样本量也够';
    const DICTIONARY_REASON = '关闭';
    const reasonsTask = await must('/api/tasks', { method: 'POST', token: arbiter.token, body: { name: 'arbws-reasons-gate' } });
    await importReferences(arbiter.token, reasonsTask.task_id, REASON_TITLES.map((title, index) =>
      `TY  - JOUR\nTI  - ${title}\nAU  - Author ${index}\nDO  - 10.9999/arbws.r${index + 1}\nPY  - 2021\nER  -\n`).join('\n'),
      'arbws-reasons.ris');
    const reasonKeys = await articleKeys(arbiter.token, reasonsTask.task_id, REASON_TITLES.length);
    await businessRole(arbiter.token, reasonsTask.task_id, arbiter.user_id, 'reconciler');
    await inviteCoders(arbiter.token, reasonsTask.task_id, [screenerA, screenerB]);
    /* The reason of the first screener goes with the title of the reference, not with the place
       of its key in the list. */
    const listedReasons = await must(`/api/tasks/${reasonsTask.task_id}/articles`, { token: arbiter.token });
    const keyOfReasonTitle = Object.fromEntries((listedReasons.articles || [])
      .filter(item => REASON_TITLES.includes(item.title)).map(item => [item.title, item.zotero_key]));
    assert.deepEqual(Object.keys(keyOfReasonTitle).sort(), [...REASON_TITLES].sort(), 'every reference is found by its title');
    const reasonOfFirst = title => title === REASON_TITLES[2] ? '' : title === REASON_TITLES[3] ? DICTIONARY_REASON : INCLUDE_REASON;
    for (const title of REASON_TITLES) {
      await must(`/api/tasks/${reasonsTask.task_id}/decisions`, { method: 'POST', token: screenerA.token,
        body: { zotero_key: keyOfReasonTitle[title], decision: 'include', notes: '', reason: reasonOfFirst(title) } });
    }
    await decideAll(screenerB.token, reasonsTask.task_id, reasonKeys, '/decisions', 'exclude', EXCLUDE_REASON);
    await stageModes(arbiter.token, reasonsTask.task_id, 'paused');
    const reasonsSession = await must(`/api/tasks/${reasonsTask.task_id}/screening-arbitrations/session?stage=stage1`,
      { token: arbiter.token });
    assert.equal((reasonsSession.items || []).length, REASON_TITLES.length, 'every reference is a conflict');
    const reasonLines = page => page.evaluate(() => ({
      panel: !!document.getElementById('rf-arbitration-reveal'),
      heading: document.querySelector('#rf-arbitration-reveal h3')?.textContent || '',
      lines: Array.from(document.querySelectorAll('#rf-arbitration-reveal > ul > li')).map(line => ({
        head: line.querySelector('.rf-arbitration-screener > span')?.textContent || '',
        reasons: Array.from(line.querySelectorAll('.rf-arbitration-screener-reason')).map(node =>
          ({ text: node.textContent, own: node.hasAttribute('data-rf-verbatim') })),
        children: Array.from(line.children).map(child => child.className) })) }));
    /* Nothing of the panel runs past an edge of the window or overflows sideways. */
    const reasonsFit = page => page.evaluate(() => {
      const problems = [];
      for (const node of document.querySelectorAll('#rf-arbitration-reveal, #rf-arbitration-reveal .rf-arbitration-screener-reason')) {
        const box = node.getBoundingClientRect();
        if (box.width === 0) continue;
        if (box.right > window.innerWidth + 0.5 || box.left < -0.5) problems.push(`${node.className || node.id} runs past the window`);
        if (node.scrollWidth > node.clientWidth + 1) problems.push(`${node.className || node.id} overflows sideways`);
      }
      return problems;
    });
    const openReasonsPage = async (options, language) => {
      /* On a busy machine the first load of the page may run out of time: one more try. */
      const attempt = () => openAs(browser, arbiter.token, options);
      const page = await attempt().catch(error => {
        if (!/Timeout 30000ms exceeded/.test(String(error && error.message))) throw error;
        return attempt();
      });
      if (language) await page.evaluate(value => RFLang.set(value), language);
      await pickTask(page, reasonsTask.task_id);
      await nav(page, 'arbitration');
      await waitFor(page, () => !!document.querySelector('#rf-arbitration-card'), 'the reader card is shown', { timeout: 30000 });
      return page;
    };
    const openReasonRow = async (page, title) => {
      /* On a narrow window the list starts collapsed. */
      if (!(await page.locator('.rf-reading-records .rf-reading-record').first().isVisible().catch(() => false))) {
        await page.locator('#arbitrationQueueToggle').click();
        await waitFor(page, count => document.querySelectorAll('.rf-reading-records .rf-reading-record').length === count,
          'the narrow list carries every conflict', { arg: REASON_TITLES.length });
      }
      await page.locator('.rf-reading-records .rf-reading-record', { hasText: title }).click();
      await waitFor(page, wanted => (document.querySelector('#rf-arbitration-card .scr-title')?.textContent || '') === wanted,
        'the card shows the reference', { arg: title });
    };
    const reasonTexts = seen => seen.lines.map(line => line.reasons.map(reason => reason.text));
    /* A reference the arbitrator has not concluded yet in this run is concluded from the card; one
       concluded before gets its panel with the answer of the reveal, which takes a moment. */
    const includeAndReturn = async page => {
      const title = await cardTitleText(page);
      await page.locator('#rf-arbitration-include').click();
      const saved = page.waitForResponse(response => response.url().endsWith('/session/item') && response.ok());
      await page.locator('#rf-arbitration-confirm').click();
      await saved;
      await page.locator('#rf-arbitration-body[aria-busy=false]').waitFor();
      if (await cardTitleText(page) !== title) await openReasonRow(page,title);
    };
    const concludeIfWaiting = async page => {
      if (!(await page.locator('#rf-arbitration-include').isVisible().catch(() => false))) {
        await waitFor(page, () => !!document.getElementById('rf-arbitration-reveal'), 'the panel of a reference concluded before', { timeout: 20000 });
        return false;
      }
      await includeAndReturn(page);
      await waitFor(page, () => !!document.getElementById('rf-arbitration-reveal'), 'the panel of the original decisions', { timeout: 20000 });
      return true;
    };

    await check('before the conclusion there is no panel; after it each screener stands with the reason they wrote, and none when they gave none', async () => {
      const page = await openReasonsPage();
      await openReasonRow(page, REASON_TITLES[0]);
      assert.equal((await reasonLines(page)).panel, false, 'no panel before the conclusion');
      const waiting = await page.evaluate(() => document.querySelector('#rf-arbitration-reader').textContent);
      for (const secret of [screenerA.username, screenerB.username, INCLUDE_REASON, EXCLUDE_REASON]) {
        assert.equal(waiting.includes(secret), false, `nothing of the screeners is on the page before the conclusion: ${secret}`);
      }
      await includeAndReturn(page);
      await waitFor(page, () => !!document.getElementById('rf-arbitration-reveal'), 'the panel of the original decisions', { timeout: 20000 });
      const decided = await reasonLines(page);
      assert.equal(decided.heading, '原筛选决定', 'the panel is the one of the original decisions');
      assert.deepEqual(decided.lines.map(line => line.head), [screenerA.username + ' · 纳入', screenerB.username + ' · 排除'],
        'each screener with their decision, the first one first');
      assert.deepEqual(reasonTexts(decided), [[INCLUDE_REASON], [EXCLUDE_REASON]],
        'under each screener the reason they wrote');
      assert.ok(decided.lines.every(line => line.reasons.every(reason => reason.own)),
        'the reasons are marked as the words of their writers');
      assert.deepEqual(decided.lines.map(line => line.children),
        [['rf-arbitration-screener', 'rf-arbitration-screener-reason'], ['rf-arbitration-screener', 'rf-arbitration-screener-reason']],
        'each line holds the line of the name and then the line of the reason');
      assert.deepEqual(await reasonsFit(page), [], 'nothing runs past an edge');
      await shot(page, 'arbws-reasons-zh-desktop');
      /* The third conflict: the first screener included without a reason, so their line has none. */
      await openReasonRow(page, REASON_TITLES[2]);
      assert.equal((await reasonLines(page)).panel, false, 'no panel before the conclusion of the third conflict');
      await includeAndReturn(page);
      await waitFor(page, () => !!document.getElementById('rf-arbitration-reveal'), 'the panel of the third conflict', { timeout: 20000 });
      const oneReason = await reasonLines(page);
      assert.deepEqual(reasonTexts(oneReason), [[], [EXCLUDE_REASON]], 'no reason line for the screener who gave none');
      assert.deepEqual(oneReason.lines.map(line => line.children), [['rf-arbitration-screener'], ['rf-arbitration-screener', 'rf-arbitration-screener-reason']]);
      await shot(page, 'arbws-reasons-one-zh-desktop');
      await page.context().close();
    });

    await check('the reasons of the screeners stay as they wrote them in English and in Arabic from right to left, on a wide and a narrow window', async () => {
      const looks = [
        { name: 'en', language: 'en', viewport: { width: 1440, height: 1000 }, direction: 'ltr' },
        { name: 'ar', language: 'ar', viewport: { width: 1440, height: 1000 }, direction: 'rtl' },
        { name: 'en-narrow', language: 'en', viewport: { width: 390, height: 844 }, direction: 'ltr' },
        { name: 'ar-narrow', language: 'ar', viewport: { width: 390, height: 844 }, direction: 'rtl' }];
      for (const look of looks) {
        const page = await openReasonsPage({ viewport: look.viewport }, look.language);
        await openReasonRow(page, REASON_TITLES[0]);
        await concludeIfWaiting(page);
        const seen = await reasonLines(page);
        assert.ok(seen.panel, `${look.name}: the panel of the concluded reference is on show`);
        assert.equal(await page.evaluate(() => document.documentElement.dir), look.direction, look.name);
        assert.deepEqual(reasonTexts(seen), [[INCLUDE_REASON], [EXCLUDE_REASON]], `${look.name}: the reasons stay as written`);
        assert.deepEqual(seen.lines.map(line => line.head), [screenerA.username + ' · ' + (look.language === 'en' ? 'Included' : 'مدرج'),
          screenerB.username + ' · ' + (look.language === 'en' ? 'Excluded' : 'مستبعد')], `${look.name}: the page itself speaks its language`);
        assert.deepEqual(await reasonsFit(page), [], `${look.name}: nothing runs past an edge`);
        await shot(page, `arbws-reasons-${look.name}`);
        if (look.name === 'en') {
          /* The fourth conflict: the first screener wrote a sentence the dictionary knows. In
             English the page would say "Close" for it anywhere else; here it stays as written. */
          await openReasonRow(page, REASON_TITLES[3]);
          await concludeIfWaiting(page);
          await waitFor(page, () => !!document.getElementById('rf-arbitration-reveal'), 'the panel of the fourth conflict', { timeout: 20000 });
          const dictionary = await reasonLines(page);
          assert.deepEqual(reasonTexts(dictionary), [[DICTIONARY_REASON], [EXCLUDE_REASON]],
            'a reason that is a sentence of the dictionary is not translated with the interface');
        }
        await page.context().close();
      }
    });

    /* The team appraisal card of the appraisal workspace answers for the task
       version it was drawn under. The page scripts pin the sentence
       (frontend_page_hints.test.cjs); here it is driven in a real browser on
       the real data chain: a team task, the card drawn for the owner in the
       appraisal workspace, and the page told by the server's
       task-workflow-changed event of a real write of a member (a screener
       saves a screening vote over the API, the write the server broadcasts to
       the team), in Chinese and in English, and nothing runs past an edge.
       The live page moves its task version only when it switches tasks, and
       that same switch clears the workspace before any card is compared - so,
       exactly like the page scripts, the version is moved in the page itself. */
    await check('the team appraisal card the task moved on under says so by itself when the server reports a write, in Chinese and in English, and runs past no edge', async () => {
      const zhVote = await seedVoteTask(arbiter, screenerA, 'arbws-appraisal-zh-gate');
      const enVote = await seedVoteTask(arbiter, screenerA, 'arbws-appraisal-en-gate');
      const zh = '任务已更新，请刷新';
      const en = 'The task was updated. Refresh the page.';
      const errorsBefore = pageErrors.length;
      const article = (await must(`/api/tasks/${taskId}/articles`, { token: arbiter.token })).articles[0];
      const looks = [
        { name: 'Chinese', language: null, heading: '团队评价结果', sentence: zh, vote: zhVote },
        { name: 'English', language: 'en', heading: 'Team appraisal results', sentence: en, vote: enVote },
      ];
      for (const look of looks) {
        /* One page per language: each page holds its own task version, so the
           two passes stay independent of each other. */
        const page = await openAs(browser, arbiter.token);
        if (look.language) await page.evaluate(code => RFLang.set(code), look.language);
        await pickTask(page, taskId);
        await page.evaluate(() => go('bench'));
        await waitFor(page, () => S.page === 'bench' && !document.getElementById('cbForms').hidden,
          'the coding page is shown');
        await page.evaluate(item => {
          window.AppraisalWorkspace.setArticle(item, 'personal');
          window.AppraisalWorkspace.open();
          window.__appraisalCardStatus = wanted => {
            const card = Array.from(document.querySelectorAll('#rfAppraisal section.card'))
              .find(node => node.querySelector('h3')?.textContent === wanted);
            return card ? (card.querySelector('[role="status"]')?.textContent || '') : null;
          };
          return true;
        }, article);
        await waitFor(page, () => !!document.querySelector('#rfAppraisal [data-appraisal-focus="tool"]'),
          'the appraisal workspace is drawn');
        await page.locator('#rfAppraisal [data-appraisal-focus="tool"]').selectOption('rob2');
        await waitFor(page, wanted => window.__appraisalCardStatus(wanted) !== null,
          'the team appraisal card is drawn', { arg: look.heading });
        assert.equal(await page.evaluate(wanted => window.__appraisalCardStatus(wanted), look.heading), '',
          'the fresh card says nothing yet');
        await page.evaluate(() => { S.taskVersion += 1; });
        /* The write whose event the server sends the team: the screener saves
           one screening vote on the little task (a member_vote commit, which
           is broadcast to every participant as task-workflow-changed). */
        await decideAll(screenerA.token, look.vote.taskId, [look.vote.keys[0]], '/decisions', 'include');
        await waitFor(page, ([wanted, sentence]) => window.__appraisalCardStatus(wanted) === sentence,
          `the card says the task moved on (${look.name})`, { arg: [look.heading, look.sentence], timeout: 30000 });
        assert.ok(await page.evaluate(() =>
          document.documentElement.scrollWidth <= document.documentElement.clientWidth + 0.5),
          `no horizontal scrolling (${look.name})`);
        await shot(page, `arbws-appraisal-card-${look.name.toLowerCase()}`);
        await page.context().close();
      }
      assert.equal(pageErrors.length, errorsBefore,
        'no script error on the way: ' + pageErrors.slice(errorsBefore).join('\n'));
    });
  } finally {
    await browser.close();
  }

  const failed = results.filter(result => !result.ok);
  /* The harness reads the compact line; the detailed one is for people. */
  console.log(JSON.stringify({ checks: results.length, failed: failed.length }));
  console.log(JSON.stringify({ checks: results.length, failed: failed.length, results }, null, 1));
  process.exit(failed.length ? 1 : 0);
})().catch(error => {
  console.error('FATAL', error);
  process.exit(2);
});
