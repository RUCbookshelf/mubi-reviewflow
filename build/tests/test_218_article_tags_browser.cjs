'use strict';
/*
 * Real-browser gate of the article tags on the pages over real endpoints:
 *  - the tag block sits under the abstract and above the decision row of the title/abstract card,
 *    with the groups and boxes of the task (independent checkboxes for all groups, a tag out of use
 *    without a box);
 *  - a tick is saved at once and shows on the row of the list and under the title, without
 *    reloading the page; a legacy group keeps independent marks; "undo the last change" takes it back;
 *  - a tick the server refuses (its tag was put out of use meanwhile) goes back and the block says why;
 *  - the stage is paused while the card is open (done through the API, as an owner would in another
 *    window): the server refuses the tick with its code alone, and the block says the sentence of the
 *    page for that reason, in Chinese, English and Arabic;
 *  - Tab reaches the boxes, Space ticks, and 1 on a box still decides;
 *  - the filter panel has a section per tag group with counts and "no tag"; narrowing by a tag sends
 *    the condition and narrows the list; clearing returns everything;
 *  - under a tag filter a report whose tag is taken off leaves the list (and comes back on undo);
 *  - many groups keep the block short: it scrolls inside and the decision row stays in the viewport;
 *  - 800 and 390 pixels wide: nothing overflows and a row keeps its tags on one line;
 *  - the full-text page has the same block above its decision row and saves with its own stage;
 *  - the Arabic interface shows the block from right to left without overflowing;
 *  - a server that does not report the switch (or an older one): nothing of the tags is in the page;
 *  - leaving the page and coming back throws nothing;
 *  - a tag out of use that the report carries is a grey ticked box that can only be unticked;
 *  - a remembered tag condition whose tag was stopped leaves before the first request;
 *  - the page that manages the groups: a new group, a tag added, renamed, stopped and enabled
 *    again, a group renamed and moved, what the server refuses, a team task (a member gets none
 *    of it, the owner does), 800 and 390 pixels wide;
 *  - the export page has the option "export the tags", off every time; the trace page lists the
 *    tag records;
 *  - switching to a task without tag groups and back;
 *  - while the answer about the tags of the rows is on its way, the page is not "saving": a report of the
 *    list can be opened and the leave guard lets it pass.
 *
 * With REVIEWFLOW_TAGS_OFF=1 in the environment the instance was started with the switch off
 * (REVIEWFLOW_ARTICLE_TAGS=off): only the two checks of that case run.
 *
 * The account, the task, the reports and the tag groups are prepared through the API; everything
 * under test goes through the page. How high the abstract box is with and without the block is
 * written out as notes for the report (the .py keeps them with the screenshots).
 *
 * Run (build/tests/test_218_article_tags_browser.py starts and stops an isolated server-mode
 * instance and skips honestly when Playwright is not configured):
 *   REVIEWFLOW_TAGS_URL=http://127.0.0.1:<port> REVIEWFLOW_TAGS_DATA=<scratch data folder> \
 *   node build/tests/test_218_article_tags_browser.cjs
 */
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const SERVER = (process.env.REVIEWFLOW_TAGS_URL || '').replace(/\/$/, '');
const DATA = process.env.REVIEWFLOW_TAGS_DATA || '';
const ARTIFACTS = process.env.REVIEWFLOW_TAGS_ARTIFACTS
  || path.join(process.env.RF_R9_TMP_ROOT || os.tmpdir(), 'article-tags', 'artifacts');
const KEEP = process.env.REVIEWFLOW_TAGS_SHOTS || '';
const PASSWORD = crypto.randomBytes(18).toString('base64url');

if (!SERVER || !DATA) {
  console.error('REVIEWFLOW_TAGS_URL and REVIEWFLOW_TAGS_DATA (isolated server-mode instance) are missing');
  process.exit(2);
}
fs.mkdirSync(ARTIFACTS, { recursive: true });

const ABSTRACT = 'Background: short sleeps and changing diets are often discussed together, yet the '
  + 'evidence linking them comes from studies with very different designs. ' + 'Methods: we describe how '
  + 'reports on sleep and diet were collected, how the study designs were told apart and what each kind '
  + 'of report can and cannot say about the link between what people eat and how long they sleep. '
  + 'Results: the reports agree that the two are related in everyday life, disagree about the size of '
  + 'the link and rarely follow people for long. ' + 'Conclusions: readers should look at the design of '
  + 'a report before they weigh its claim about sleep and diet, and should expect to find more questions '
  + 'than answers in the reports that are available at the moment for this small worked example.';
const TITLES = Array.from({ length: 24 }, (_, index) => `Tags report ${String(index + 1).padStart(2, '0')} about sleep and diet`);
const RIS = TITLES.map((title, index) => [
  'TY  - JOUR', `ID  - TAGS${index + 1}`, `TI  - ${title}`, 'AU  - Open, Author',
  `DO  - 10.9999/article-tags.${index + 1}`, 'PY  - 2024', `AB  - ${ABSTRACT} ${index + 1}`, 'ER  - ', ''].join('\n')).join('\n');
const SCREEN = 'section[data-p="screen"]';
const FULLTEXT = 'section[data-p="fulltext"]';
const LIST = '#rf-reading-list-screen';
const PANEL = '#rf-reading-conditions-screen';
const BLOCK = '#scrBody .rf-tags';
const MARKS = '/article-tags/marks/';

const results = [];

let page_ = null;
async function check(name, fn) {
  try {
    await fn();
    results.push({ name, ok: true });
    console.log('PASS', name);
  } catch (error) {
    results.push({ name, ok: false, message: String((error && error.stack) || error) });
    console.log('FAIL', name);
    console.log(String((error && error.stack) || error).split('\n').slice(0, 14).join('\n'));
    /* What the page looked like when it failed, and what it said. */
    const page = page_;
    if (page && !page.isClosed()) {
      try {
        await shot(page, 'FAIL-' + String(results.length).padStart(2, '0'));
        console.log('DIAG errors', JSON.stringify(page.pageErrors), 'console', JSON.stringify((page.consoleErrors || []).slice(-4)),
          'filter failures', JSON.stringify((page.filterFailures || []).slice(-3)), 'tag requests',
          JSON.stringify((page.tagRequests || []).slice(-6)));
      } catch (_) { /* the page went away: nothing to add */ }
    }
  }
}
function note(name, value) {
  results.push({ name, ok: null, value });
  console.log('NOTE', name, JSON.stringify(value));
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
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

/* A screening task with the reports; its source is active, so the reports wait in the queue. */
async function newScreeningTask(token) {
  const task = await must('/api/tasks', { method: 'POST', token, body: { name: 'article-tags-' + hex(3) } });
  const base = `/api/tasks/${task.task_id}`;
  const form = new FormData();
  form.append('file', new Blob([RIS], { type: 'text/plain' }), 'tags.ris');
  await must(base + '/import', { method: 'POST', token, body: form });
  const deadline = Date.now() + 20000;
  let keys = [];
  while (Date.now() < deadline) {
    const listing = await must(base + '/articles', { token });
    keys = (listing.articles || []).map(item => item.zotero_key).sort();
    if (keys.length >= TITLES.length) break;
    await sleep(200);
  }
  assert.equal(keys.length, TITLES.length, 'the task must hold the synthetic reports');
  const settings = await must(base + '/workflow-settings', { token });
  const source = settings.sources.find(item => item.name === 'tags.ris');
  await must(base + `/sources/${source.id}`, { method: 'PUT', token, body: {
    name: source.name, active: true, source_type: 'database', expected_version: settings.version } });
  return { taskId: task.task_id, base };
}
async function newGroup(token, base, body) {
  return (await must(base + '/article-tags/groups', { method: 'POST', token, body })).group;
}
/* The screening stage of the task paused, or going on again: what the owner does in another window
   while a reader has the card open. */
async function pauseScreening(token, base, paused) {
  const settings = await must(base + '/workflow-settings', { token });
  await must(base + '/workflow-settings', { method: 'PUT', token, body: {
    expected_version: settings.version,
    stages: { ...settings.stages, screen: { ...settings.stages.screen, mode: paused ? 'paused' : 'all' } } } });
}

/* ---------- browser helpers ---------- */
async function waitFor(page, predicate, label, { timeout = 25000, interval = 120, arg } = {}) {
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
  const file = path.join(ARTIFACTS, name + '.png');
  await page.screenshot({ path: file });
  if (KEEP) {
    fs.mkdirSync(KEEP, { recursive: true });
    fs.copyFileSync(file, path.join(KEEP, name + '.png'));
  }
  console.log('shot', name);
}
/* Where the parts of the title/abstract card are and how wide the page is (runs in the page). */
function measure() {
  const box = selector => {
    const node = document.querySelector(selector);
    if (!node) return null;
    const rect = node.getBoundingClientRect();
    return { top: Math.round(rect.top), bottom: Math.round(rect.bottom), left: Math.round(rect.left),
      right: Math.round(rect.right), height: Math.round(rect.height) };
  };
  const groups = document.querySelector('#scrBody .rf-tags-groups');
  return { abstract: box('#scrBody .absbox'), tags: box('#scrBody .rf-tags'), decisions: box('#scrBody .scr-decisions'),
    card: box('#scrCard'), groups: groups ? { client: groups.clientHeight, scroll: groups.scrollHeight } : null,
    viewport: innerHeight, width: innerWidth, scrollWidth: document.documentElement.scrollWidth };
}
/* How high the abstract box is with the block left out (for the report): the block is hidden for
   one measurement and shown again at once. */
const abstractWithout = page => page.evaluate(() => {
  const block = document.querySelector('#scrBody .rf-tags');
  block.hidden = true;
  const height = Math.round(document.querySelector('#scrBody .absbox').getBoundingClientRect().height);
  block.hidden = false;
  return height;
});
async function open(browser, token, { language = null, width = 1280, height = 900 } = {}) {
  const context = await browser.newContext({ viewport: { width, height } });
  const page = await context.newPage();
  page.pageErrors = [];
  page.on('pageerror', error => page.pageErrors.push(error.message));
  page.consoleErrors = [];
  page.on('console', message => { if (message.type() === 'error') page.consoleErrors.push(message.text().slice(0, 300)); });
  page.tagRequests = [];
  page.filterFailures = [];
  page.on('request', request => {
    if (request.url().includes('/article-tags/')) page.tagRequests.push(request.method() + ' ' + new URL(request.url()).pathname);
  });
  page.on('response', async response => {
    if (response.url().includes('/work-queue/') && response.status() >= 400) {
      page.filterFailures.push({ status: response.status(), sent: response.request().postData(), said: (await response.text()).slice(0, 300) });
    }
  });
  if (language) await page.addInitScript(code => localStorage.setItem('rf_lang', code), language);
  await page.addInitScript(value => sessionStorage.setItem('rf_token', value), token);
  return page;
}
/* The page is (back) in the app: pick the task and go to one of its pages. */
async function openStage(page, task, stage = 'screen') {
  await page.waitForFunction(() => typeof S !== 'undefined' && typeof loadTasks === 'function', null, { timeout: 25000 });
  await waitFor(page, () => !!S.user && Array.isArray(S.tasks), 'the session is loaded');
  await page.evaluate(async id => {
    for (let attempt = 0; attempt < 3 && !(S.tasks || []).some(item => item.task_id === id); attempt += 1) await loadTasks();
    await pickTask(id, { silent: true });
  }, task.taskId);
  await page.waitForFunction(id => typeof S !== 'undefined' && !!S.task && S.task.task_id === id, task.taskId, { timeout: 25000 });
  await page.waitForTimeout(600);
  await page.evaluate(where => go(where), stage);
  await waitFor(page, where => {
    const node = document.querySelector('#appMain section.page[data-p="' + where + '"]');
    return !!(node && node.classList.contains('on'));
  }, 'the page is shown', { arg: stage });
  if (stage === 'screen') {
    /* The list keeps the narrowing it remembered: it need not show every report. */
    await waitFor(page, () => document.querySelectorAll('#rf-reading-list-screen .rf-reading-record').length > 0,
      'the list shows reports');
  }
  await page.waitForTimeout(500);
}
/* On a narrow screen the list is a panel of its own that starts closed. */
async function showList(page) {
  const toggle = page.locator('#screenQueueToggle');
  if ((await toggle.getAttribute('aria-expanded')) !== 'true') await toggle.click();
  await waitFor(page, () => document.querySelectorAll('#rf-reading-list-screen .rf-reading-record').length > 0, 'the list panel is open');
  /* The panel keeps moving for a moment after its rows are there (longer on a busy machine), and a
     height measured meanwhile comes out a few pixels off: wait until two readings in a row agree. */
  await waitFor(page, () => {
    const shape = [...document.querySelectorAll('#rf-reading-list-screen .rf-reading-record, #rf-reading-list-screen .rf-reading-record-tags')]
      .map(node => Math.round(node.getBoundingClientRect().top) + ':' + Math.round(node.getBoundingClientRect().height * 100)).join('|');
    const settled = shape === window.__tagsListShape;
    window.__tagsListShape = shape;
    return settled;
  }, 'the list panel has stopped moving', { interval: 250 });
}
async function enter(page, task, stage = 'screen') {
  await page.goto(SERVER + '/#workspace/home');
  await openStage(page, task, stage);
}
const blockShown = (page, block = BLOCK) => waitFor(page, selector => {
  const node = document.querySelector(selector);
  return !!node && !node.hidden && node.querySelectorAll('input').length > 0 && node.getBoundingClientRect().height > 60;
}, 'the tag block is shown', { arg: block });
const currentTitle = page => page.locator('#scrBody .scr-title-text').first().textContent();
/* What the page sent and got when a tick was saved: ``action`` ticks (or unticks) a box. */
async function savedAfter(page, action) {
  const waiting = page.waitForResponse(response => response.request().method() === 'PUT'
    && response.url().includes(MARKS), { timeout: 15000 });
  /* Asked together: when the action fails, the wait must not be left to fail on its own later. */
  const [response] = await Promise.all([waiting, Promise.resolve().then(action)]);
  return { status: response.status(), body: await response.json(), sent: response.request().postDataJSON() };
}
const boxOf = (page, name, block = BLOCK) => page.locator(block + ' .rf-tags-option', { hasText: name }).locator('input').first();
/* A plain click on a box (for a tick that goes back: ``check`` would tick it again and again). */
const clickBox = (page, name, block = BLOCK) => boxOf(page, name, block).click();
/* What the page shows about the current card and its row (runs in the page). */
function shown() {
  const options = [...document.querySelectorAll('#scrBody .rf-tags-option')].map(node => ({
    name: node.querySelector('span').textContent, on: node.querySelector('input').checked }));
  const row = document.querySelector('#rf-reading-list-screen .rf-reading-record[aria-current="true"]');
  return {
    title: (document.querySelector('#scrBody .scr-title-text') || {}).textContent || '',
    options,
    picked: [...document.querySelectorAll('#scrBody .rf-tags-picked .chip')].map(node => node.textContent),
    rowTags: row ? [...row.querySelectorAll('.rf-tag')].map(node => node.textContent) : null,
    status: (document.querySelector('#scrBody .rf-tags-status') || {}).textContent || '',
  };
}
async function openRow(page, title) {
  await page.locator(LIST + ' .rf-reading-record', { hasText: title }).first().click();
  await waitFor(page, text => (document.querySelector('#scrBody .scr-title-text')?.textContent || '') === text,
    'the report is on show', { arg: title });
  await blockShown(page);
}
const rowCount = page => page.locator(LIST + ' .rf-reading-record').count();
async function waitRows(page, count, label) {
  await waitFor(page, n => document.querySelectorAll('#rf-reading-list-screen .rf-reading-record').length === n, label, { arg: count });
}
/* The section of the filter panel that counts the tags of one group, lying open. */
async function useSection(page) {
  const panel = page.locator(PANEL);
  if (!(await panel.isVisible())) await page.locator('#screenConditionsToggle').click();
  await panel.waitFor({ state: 'visible', timeout: 8000 });
  const section = panel.locator('details', { has: page.locator('summary', { hasText: '用途' }) }).first();
  if (!(await section.evaluate(node => node.open))) await section.locator('summary').click();
  await waitFor(page, () => [...document.querySelectorAll('#rf-reading-conditions-screen .rf-reading-values label')]
    .some(node => node.textContent.startsWith('重点')), 'the counts of the group are shown');
  return section;
}

async function finish(browser) {
  await browser.close();
  const failed = results.filter(result => result.ok === false);
  console.log(JSON.stringify({ checks: results.filter(result => result.ok !== null).length, failed: failed.length }));
  if (failed.length) process.exit(1);
}

/* The instance was started with the switch off (REVIEWFLOW_ARTICLE_TAGS=off): the page shows
   nothing of the tags, asks nothing of them, and decides as before. */
async function switchOff(browser, token) {
  const task = await newScreeningTask(token);
  const refused = await http(`${task.base}/article-tags/groups`, { method: 'POST', token, body: { name: '建不了的' } });
  const runtime = await must('/api/runtime', { token });
  note('the server with the switch off', { runtime: runtime.article_tags, groupsAnswer: refused.status,
    said: (refused.data?.detail || {}).error_code });
  const off = await open(browser, token);
  page_ = off;

  await check('the switch is off on the server: the page shows nothing of the tags and asks nothing', async () => {
    assert.equal(runtime.article_tags, false, 'the runtime says so');
    assert.equal(refused.status, 404, 'the server answers the tag routes with "not there"');
    await enter(off, task);
    await off.waitForTimeout(1500);
    const found = await off.evaluate(async () => {
      window.RFArticleTagsManage.open();
      await new Promise(resolve => setTimeout(resolve, 300));
      return { isOn: window.RFArticleTags.isOn(),
        /* Nodes of the tags in the document, hidden or not, the option of the export page included. */
        tags: document.querySelectorAll('.rf-tags, .rf-tags-picked, .rf-reading-record-tags, .rf-tags-export, .rf-reading-tag-manage')
          .length - document.querySelectorAll('dialog.rf-tags-dialog').length,
        shown: [...document.querySelectorAll('.rf-tags, .rf-tags-picked, .rf-reading-record-tags, .rf-tags-export, .rf-reading-tag-manage, .rf-tags-manage')]
          .filter(node => node.getClientRects().length > 0).length,
        ways: [...document.querySelectorAll('.rf-tags-manage')].filter(node => node.getClientRects().length).length,
        page: !!document.querySelector('dialog.rf-tags-dialog'),
        card: [...document.querySelectorAll('#scrBody > *')].map(node => node.className.split(' ')[0]) };
    });
    note('with the switch off on the server', found);
    assert.equal(found.isOn, false);
    assert.equal(found.shown, 0, 'not a node of the tags is on show');
    assert.equal(found.ways, 0, 'no way to the page that manages the groups');
    assert.equal(found.page, false, 'and a call from elsewhere opens nothing');
    assert.deepEqual(found.card.filter(name => name.startsWith('rf-tags')), []);
    assert.deepEqual(off.tagRequests, [], 'not one tag request');
    await off.locator('#screenConditionsToggle').click();
    await off.waitForTimeout(1200);
    assert.equal(await off.locator(PANEL + ' summary', { hasText: '标签' }).count(), 0, 'no tag group in the filter panel');
    await shot(off, 'tags-server-off-1280');
    assert.deepEqual(off.pageErrors, [], 'no script error');
  });

  await check('with the switch off on the server a decision is saved as before', async () => {
    await off.locator('#screenQueueToggle').isVisible() && (await off.locator('#screenQueueToggle').click());
    await off.locator('#scrBody .absbox').click({ position: { x: 12, y: 8 } });
    const waiting = off.waitForResponse(response => response.request().method() === 'POST'
      && response.url().includes('/decisions') && !response.url().includes('/batch'), { timeout: 15000 });
    await off.keyboard.press('1');
    const answer = await waiting;
    assert.ok(answer.status() >= 200 && answer.status() < 300, 'the decision was saved: ' + answer.status());
    assert.equal((await must(`${task.base}/decisions`, { token })).decisions.length, 1, 'and is on the server');
    assert.deepEqual(off.pageErrors, []);
  });
  await finish(browser);
}

/* ---------- the checks ---------- */
async function main() {
  const browser = await chromium.launch();
  const account = await must('/api/auth/register', { method: 'POST', body: {
    username: 'tags-owner-' + hex(3), password: PASSWORD } });
  const token = account.token;
  if (process.env.REVIEWFLOW_TAGS_OFF === '1') return switchOff(browser, token);
  const task = await newScreeningTask(token);
  const design = await newGroup(token, task.base, { name: '研究设计', selection: 'single',
    export_name: 'design', tags: ['随机对照', '队列', '综述'] });
  const use = await newGroup(token, task.base, { name: '用途', selection: 'multiple',
    export_name: 'use', tags: ['重点', '背景', '方法参考'] });
  const [rct, cohort] = design.tags.map(tag => tag.tag_id);
  const [key, background, method] = use.tags.map(tag => tag.tag_id);
  const language = await newGroup(token, task.base, { name: '语言', tags: ['英语', '汉语'] });
  await must(`${task.base}/article-tags/tags/${language.tags[1].tag_id}`, { method: 'PATCH', token, body: { active: false } });
  note('runtime reports the switch', (await must('/api/runtime', { token })).article_tags);

  const [first, second, third, , fifth] = TITLES;
  let firstKey = '';

  const page = await open(browser, token);
  page_ = page;
  await enter(page, task);
  await blockShown(page);
  firstKey = await page.evaluate(() => S.articles[S.scrIdx].zotero_key);
  assert.equal(await currentTitle(page), first, 'the first report is on show');
  /* The abstract box without the block: the same page with the block left out, for the report. */
  const withoutBlock = await abstractWithout(page);
  const loaded = page.loads;

  await check('the tag groups and decisions share the inspector beside the abstract',
    async () => {
      const geometry = await page.evaluate(measure);
      assert.ok(geometry.tags.left >= geometry.abstract.right && geometry.tags.top >= geometry.decisions.bottom,
        'the groups follow the decision controls on the right of the paper');
      const groups = await page.evaluate(() => [...document.querySelectorAll('#scrBody .rf-tags-group')].map(group => [
        group.querySelector('.rf-tags-group-name').textContent,
        [...group.querySelectorAll('.rf-tags-option')].map(option => option.querySelector('input').type + ':' + option.querySelector('span').textContent)]));
      assert.deepEqual(groups, [['研究设计', ['checkbox:随机对照', 'checkbox:队列', 'checkbox:综述']],
        ['用途', ['checkbox:重点', 'checkbox:背景', 'checkbox:方法参考']], ['语言', ['checkbox:英语']]],
        'a legacy group is drawn with checkboxes; a tag out of use has no box');
      const sizes = await page.evaluate(measure);
      note('three groups at 1280x900', { ...sizes, abstractWithoutBlock: withoutBlock });
      assert.equal(await page.locator('#scrBody .rf-tags-picked').isVisible(), false, 'nothing picked: no line under the title');
      await shot(page, 'tags-1280');
    });

  await check('a tick is saved at once and shows on the row and under the title, without reloading the page',
    async () => {
      const answer = await savedAfter(page, () => boxOf(page, '重点').check());
      assert.equal(answer.status, 200);
      assert.deepEqual(answer.sent, { stage: 'screen', add: [key], remove: [] });
      await waitFor(page, () => document.querySelector('#rf-reading-list-screen .rf-reading-record[aria-current="true"] .rf-tag')?.textContent === '重点',
        'the row of the list shows the tag');
      const view = await page.evaluate(shown);
      assert.deepEqual(view.picked, ['重点']);
      assert.deepEqual(view.rowTags, ['重点']);
      assert.equal(view.options.find(option => option.name === '重点').on, true);
      assert.equal(page.loads, loaded, 'the page must not be reloaded');
      await shot(page, 'tags-1280-ticked');
    });

  await check('a legacy group keeps both choices until explicitly cleared', async () => {
    await savedAfter(page, () => boxOf(page, '队列').check());
    const answer = await savedAfter(page, () => boxOf(page, '随机对照').check());
    assert.deepEqual(answer.sent, { stage: 'screen', add: [rct], remove: [] });
    await waitFor(page, () => {
      const inputs = [...document.querySelectorAll('#scrBody .rf-tags-group')][0].querySelectorAll('input');
      return inputs[0].checked && inputs[1].checked && !inputs[2].checked;
    }, 'both marks remain selected');
    assert.deepEqual((await page.evaluate(shown)).picked, ['随机对照', '队列', '重点']);
    const marks = await must(`${task.base}/article-tags/marks/${firstKey}`, { token });
    assert.deepEqual(marks.tags.map(tag => tag.name).sort(), ['重点', '随机对照', '队列'].sort());
    await savedAfter(page, () => boxOf(page, '队列').uncheck());
    assert.deepEqual((await page.evaluate(shown)).picked, ['随机对照', '重点']);
  });

  await check('a tick the server refuses goes back and the block says why', async () => {
    const spare = await newGroup(token, task.base, { name: '备选', tags: ['暂定'] });
    await page.reload();
    await openStage(page, task);
    await openRow(page, first);
    await must(`${task.base}/article-tags/tags/${spare.tags[0].tag_id}`, { method: 'PATCH', token, body: { active: false } });
    // The definitions refresh can remove the retired option before the next browser poll.
    // Keep the actual input to check its rollback even after it leaves the document.
    const option = boxOf(page, '暂定');
    const original = await option.elementHandle();
    const answer = await savedAfter(page, () => clickBox(page, '暂定'));
    assert.equal(answer.status, 400);
    assert.deepEqual(answer.sent, { stage: 'screen', add: [spare.tags[0].tag_id], remove: [] });
    const message = page.locator('#scrBody .rf-tags-status');
    await message.waitFor({ state: 'visible', timeout: 10000 });
    await option.waitFor({ state: 'detached', timeout: 10000 });
    assert.equal(await original.evaluate(input => input.checked), false, 'the refused tick was rolled back');
    await original.dispose();
    assert.deepEqual((await page.evaluate(shown)).picked, ['随机对照', '重点']);
    const marks = await must(task.base + '/article-tags/marks/' + firstKey, { token });
    assert.deepEqual(marks.tags.map(tag => tag.name).sort(), ['随机对照', '重点'].sort());
    assert.equal(await message.isVisible(), true, 'refresh preserves the reason for the refusal');
    const status = await message.textContent();
    assert.ok(status.startsWith('标签未保存，已恢复至修改前的状态。'), status);
    note('refusal said', status);
    await shot(page, 'tags-1280-refused');
  });

  await check('undo the last change takes it back', async () => {
    await savedAfter(page, () => boxOf(page, '背景').check());
    await waitFor(page, () => [...document.querySelectorAll('#scrBody .rf-tags-picked .chip')].some(node => node.textContent === '背景'),
      'the picked line shows the new tag');
    assert.equal(await page.locator('#scrBody .rf-tags-undo').isVisible(), true);
    const answer = await savedAfter(page, () => page.locator('#scrBody .rf-tags-undo').click());
    assert.deepEqual(answer.sent, { stage: 'screen', add: [], remove: [background] });
    await waitFor(page, () => ![...document.querySelectorAll('#scrBody .rf-tags-picked .chip')].some(node => node.textContent === '背景'),
      'the picked line lost the tag');
    assert.equal(await page.locator('#scrBody .rf-tags-undo').isHidden(), true, 'nothing left to undo');
    assert.ok(!((await page.evaluate(shown)).rowTags || []).includes('背景'), 'the row lost the tag too');
  });

  await check('Tab reaches the boxes, Space ticks, and 1 on a box still decides', async () => {
    /* A click on the abstract sets where Tab starts: the next stop is what comes after the abstract. */
    await page.locator('#scrBody .absbox').click({ position: { x: 12, y: 8 } });
    assert.equal(await page.evaluate(() => document.activeElement?.closest('#scrBody .rf-tags') || null), null);
    /* Every tag is an independent keyboard stop. */
    const expected = await page.evaluate(() => {
      const stops = [];
      const manage = document.querySelector('#scrBody .rf-tags-head .rf-tags-manage');
      if (manage && !manage.hidden) stops.push(manage.className);
      for (const group of document.querySelectorAll('#scrBody .rf-tags-group')) {
        const definitions = group.querySelector('.arb-caption button');
        if (definitions?.textContent !== '查看定义') throw new Error('Missing tag definition button');
        stops.push(definitions.className);
        const inputs = [...group.querySelectorAll('input')];
        if (!inputs.length) continue;
        stops.push(...inputs.map(input => input.dataset.tagId));
      }
      return stops;
    });
    const seen = [];
    for (let step = 0; step < 120; step += 1) {
      await page.keyboard.press('Tab');
      const at = await page.evaluate(() => ({ id: document.activeElement?.id || '',
        tag: document.activeElement?.closest('#scrBody .rf-tags') ? document.activeElement.dataset.tagId || document.activeElement.className : '' }));
      if (at.id === 'btnInc') break;
      if (at.tag) seen.push(at.tag);
    }
    assert.deepEqual(seen, expected, 'Tab walks every box of the block and then reaches the decision buttons');
    /* Space on a ticked box takes the tick off. */
    await page.locator(`#scrBody .rf-tags-option input[data-tag-id="${key}"]`).focus();
    const space = await savedAfter(page, () => page.keyboard.press('Space'));
    assert.deepEqual(space.sent, { stage: 'screen', add: [], remove: [key] });
    assert.equal((await page.evaluate(shown)).options.find(option => option.name === '重点').on, false, 'Space takes the tick off');
    await savedAfter(page, () => boxOf(page, '重点').check());
    await page.locator(`#scrBody .rf-tags-option input[data-tag-id="${key}"]`).focus();
    await page.keyboard.press('1');
    await waitFor(page, title => (document.querySelector('#scrBody .scr-title-text')?.textContent || '') === title,
      'the next report is on show', { arg: second });
    assert.equal((await must(`${task.base}/decisions`, { token })).decisions.length, 1, 'the report was included');
    await blockShown(page);
    assert.deepEqual((await page.evaluate(shown)).options.filter(option => option.on), [], 'the next report starts with nothing ticked');
  });

  await check('the filter panel has a section per tag group with counts and "no tag"; a tag narrows the list; clearing returns all',
    async () => {
      await openRow(page, second);
      await savedAfter(page, () => boxOf(page, '重点').check());
      await openRow(page, third);
      await savedAfter(page, () => boxOf(page, '重点').check());
      const section = await useSection(page);
      /* The groups the panel had before the tags are still there. */
      const summaries = await page.locator(PANEL + ' summary').allTextContents();
      for (const name of ['发表年份', '刊名 / 出版物', '作者', '文献类型', 'DOI']) {
        assert.ok(summaries.includes(name), 'the panel lost a group of before: ' + name + ' in ' + summaries.join(' | '));
      }
      assert.deepEqual(await section.locator('.rf-reading-values label').allTextContents(),
        ['重点3', '背景0', '方法参考0', '未添加标签21'], 'every tag is a value with its count, then "no tag"');
      assert.ok((await page.locator(PANEL + ' summary').allTextContents()).includes('标签 · 研究设计'), 'each tag group has a section');
      const answered = () => page.waitForResponse(response => response.url().includes('/work-queue/screen/filter')
        && response.request().method() === 'POST' && response.status() === 200, { timeout: 15000 });
      const keyBox = section.locator('.rf-reading-values label', { hasText: '重点' }).locator('input');
      const noTagBox = section.locator('.rf-reading-values label', { hasText: '未添加标签' }).locator('input');
      let waiting = answered();
      await keyBox.check();
      assert.deepEqual((await waiting).request().postDataJSON().tags,
        { groups: [{ group_id: use.group_id, tag_ids: [key], untagged: false }] });
      await waitRows(page, 3, 'the list narrowed to the three with the tag');
      assert.ok((await page.locator(LIST + ' .rf-reading-record').allTextContents()).every(text => text.includes('重点')));
      assert.ok((await page.locator(PANEL).textContent()).includes('用途'), 'the bar names the condition');
      await shot(page, 'tags-filter-1280');
      /* With the reports that carry none of the tags of the group: everyone again; the ticks stay
         after the server answered with the counts. */
      waiting = answered();
      await noTagBox.check();
      await waiting;
      await waitRows(page, TITLES.length, 'with or without a tag of the group: everyone');
      assert.deepEqual([await keyBox.isChecked(), await noTagBox.isChecked()], [true, true], 'both picks stay');
      assert.equal(await page.locator(PANEL + ' .rf-reading-values input[type="checkbox"]:checked').count(), 2,
        'the counts that came back did not take a tick away');
      await page.locator('.rf-reading-clear-filters:visible').first().click();
      await waitRows(page, TITLES.length, 'clearing returns every report');
      assert.equal(await page.locator(PANEL + ' .rf-reading-values input[type="checkbox"]:checked').count(), 0, 'clearing takes every tick');
    });

  await check('under a tag filter a report whose tag is taken off leaves the list, and comes back on undo',
    async () => {
      const section = await useSection(page);
      const none = section.locator('.rf-reading-values label', { hasText: '未添加标签' }).locator('input');
      if (await none.isChecked()) await none.uncheck();
      const picked = section.locator('.rf-reading-values label', { hasText: '重点' }).locator('input');
      if (!(await picked.isChecked())) await picked.check();
      await waitRows(page, 3, 'the list narrowed to the three');
      await page.locator(PANEL + ' .arb-back').click();
      const waiting = page.waitForResponse(response => response.url().includes('/work-queue/screen/filter')
        && response.request().method() === 'POST', { timeout: 15000 });
      await savedAfter(page, () => boxOf(page, '重点').uncheck());
      const answer = await waiting;
      assert.ok(JSON.stringify(answer.request().postDataJSON().tags).includes(key), 'the list is asked again with the tag condition');
      assert.equal((await answer.json()).anchor_state, 'filtered_out');
      await waitFor(page, () => document.querySelectorAll('#rf-reading-list-screen .rf-reading-record').length === 2
        && !document.querySelector('#rf-reading-list-screen .rf-reading-record[aria-current="true"]'),
        'the report left the list and is still on show');
      assert.equal(await currentTitle(page), third);
      assert.ok((await page.locator(LIST + ' .rf-reading-feedback').textContent()).length > 0, 'the list says so');
      await shot(page, 'tags-rule7-1280');
      await savedAfter(page, () => page.locator('#scrBody .rf-tags-undo').click());
      await waitFor(page, () => document.querySelectorAll('#rf-reading-list-screen .rf-reading-record').length === 3
        && !!document.querySelector('#rf-reading-list-screen .rf-reading-record[aria-current="true"]'),
        'the report is back in the list');
    });

  await check('many groups scroll inside the inspector and the decision row stays in the viewport',
    async () => {
      for (let index = 1; index <= 9; index += 1) await newGroup(token, task.base, { name: '分组' + index, tags: ['甲', '乙', '丙', '丁'] });
      await page.reload();
      await openStage(page, task);
      /* Every report in the list again, for the picture. */
      await page.locator('#screenConditionsToggle').click();
      const clear = page.locator(PANEL + ' .rf-reading-clear-filters');
      if (await clear.isVisible()) await clear.click();
      await page.locator(PANEL + ' .arb-back').click();
      await waitRows(page, TITLES.length, 'the list shows every report');
      /* The card on show after the reload (the first report was included and left the queue). */
      await waitFor(page, () => typeof S !== 'undefined' && S.articles?.length > 0 && !!S.articles[S.scrIdx],
        'a report is on show');
      await blockShown(page);
      const sizes = await page.evaluate(measure);
      const without = await abstractWithout(page);
      /* Twelve on the card: the task has thirteen, but the spare group of the refused tick has no tag in use. */
      note('twelve groups on the card at 1280x900', { ...sizes, abstractWithoutBlock: without });
      assert.equal(await page.locator('#scrBody .rf-tags-group').count(), 12);
      const rail = await page.locator('#scrBody .sd-inspector').evaluate(node =>
        ({scroll:node.scrollHeight, height:node.clientHeight}));
      assert.ok(rail.scroll > rail.height, 'all groups are reachable by scrolling the inspector');
      assert.ok(sizes.abstract.right <= sizes.tags.left, 'a long group list does not cover the abstract');
      assert.ok(sizes.decisions.bottom <= sizes.viewport, 'the decision row is in the viewport');
      assert.ok(sizes.scrollWidth <= sizes.width, 'the page does not scroll sideways');
      await shot(page, 'tags-many-1280');
    });

  await check('a tag out of use that the report carries is a grey ticked box that can only be unticked', async () => {
    page_ = page;
    await openRow(page, first);
    await savedAfter(page, () => boxOf(page, '背景').check());
    /* The tag is stopped while the report still carries it; a reload reads the groups again. */
    await must(`${task.base}/article-tags/tags/${background}`, { method: 'PATCH', token, body: { active: false } });
    await page.reload();
    await openStage(page, task);
    await openRow(page, first);
    const box = page.locator(`#scrBody .rf-tags input[data-tag-id="${background}"]`);
    await waitFor(page, id => !!document.querySelector(`#scrBody .rf-tags-option.is-locked input[data-tag-id="${id}"]`),
      'the tag out of use is the grey box', { arg: background });
    assert.equal(await box.count(), 1, 'one box for the tag: the grey one');
    assert.equal(await box.getAttribute('type'), 'checkbox');
    assert.equal(await box.isChecked(), true);
    assert.equal(await box.isDisabled(), false);
    assert.equal(await box.getAttribute('aria-label'), '背景（已停用）');
    assert.equal(await page.locator('#scrBody .rf-tags-picked .chip.is-off', { hasText: '背景' }).count(), 1,
      'the tag is grey under the title too');
    await shot(page, 'tags-locked-1280');
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(900);
    await page.locator(BLOCK).scrollIntoViewIfNeeded();
    await shot(page, 'tags-locked-390');
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'the page does not scroll sideways');
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.waitForTimeout(600);
    const answer = await savedAfter(page, () => box.click());
    assert.deepEqual(answer.sent, { stage: 'screen', add: [], remove: [background] });
    assert.equal(answer.status, 200);
    await waitFor(page, id => !document.querySelector(`#scrBody .rf-tags input[data-tag-id="${id}"]`),
      'the box left with the mark', { arg: background });
    assert.equal(await page.locator('#scrBody .rf-tags-picked .chip', { hasText: '背景' }).count(), 0, 'the tag left the line under the title');
    /* The tag is in use again, and the page knows it. */
    await must(`${task.base}/article-tags/tags/${background}`, { method: 'PATCH', token, body: { active: true } });
    await page.reload();
    await openStage(page, task);
    await openRow(page, first);
    assert.equal(await page.locator(`#scrBody .rf-tags input[data-tag-id="${background}"]`).getAttribute('type'), 'checkbox', 'back in use: a box of its own');
    assert.equal(await page.locator(`#scrBody .rf-tags input[data-tag-id="${background}"]`).isChecked(), false);
    assert.deepEqual(page.pageErrors, []);
  });

  await check('a remembered tag condition whose tag was stopped leaves before the first request: the list is not refused',
    async () => {
      page_ = page;
      /* Narrow the list by a tag; the page remembers the narrowing. */
      const section = await useSection(page);
      const tagBox = section.locator('.rf-reading-values label', { hasText: '重点' }).locator('input');
      if (!(await tagBox.isChecked())) await tagBox.check();
      await waitRows(page, 3, 'the list narrowed to the three with the tag');
      await page.waitForTimeout(1500);
      await must(`${task.base}/article-tags/tags/${key}`, { method: 'PATCH', token, body: { active: false } });
      page.filterFailures = [];
      const asked = [];
      const listener = request => {
        if (request.url().includes('/work-queue/screen/filter') && request.method() === 'POST') asked.push(request.postData() || '');
      };
      page.on('request', listener);
      await page.reload();
      await openStage(page, task);
      await page.waitForTimeout(1500);
      page.off('request', listener);
      assert.deepEqual(page.filterFailures, [], 'no request of the list was refused');
      assert.ok(asked.length > 0, 'the list was asked');
      assert.ok(asked.every(body => !/"tags"\s*:/.test(body)), 'no request names a tag: ' + asked.join(' | ').slice(0, 300));
      await waitRows(page, TITLES.length, 'every report is back: the condition out of use is gone');
      if (!(await page.locator(PANEL).isVisible())) await page.locator('#screenConditionsToggle').click();
      await page.waitForTimeout(500);
      assert.equal(await page.locator(PANEL + ' .rf-reading-values input[type="checkbox"]:checked').count(), 0, 'nothing is ticked in the panel');
      assert.equal(await page.locator('.rf-reading-condition-chip:visible').count(), 0, 'the bar names no condition');
      await shot(page, 'tags-remembered-pruned-1280');
      await must(`${task.base}/article-tags/tags/${key}`, { method: 'PATCH', token, body: { active: true } });
      await page.reload();
      await openStage(page, task);
      assert.deepEqual(page.pageErrors, []);
    });

  /* ---------- the page that manages the groups ---------- */
  const DIALOG = 'dialog.rf-tags-dialog';
  /* The group made on this page, by the id the server gave it (its name changes in these checks). */
  let madeGroup = '';
  const madeOnPage = () => page.locator(`${DIALOG} .rf-tags-manage-group[data-group="${madeGroup}"]`);
  const lineNamed = (group, name) => group.locator('.rf-tags-manage-tag').filter({ hasText: name });
  /* The next change of the groups the server answers: ``where`` is a pattern for the path. */
  const change = (page, where, method) => page.waitForResponse(response => response.url().includes('/article-tags/')
    && response.request().method() === method && where.test(new URL(response.url()).pathname), { timeout: 15000 });
  const namesOnCard = () => page.evaluate(() => [...document.querySelectorAll('#scrBody .rf-tags-group-name')].map(node => node.textContent));
  const cardHasTag = name => waitFor(page, word => [...document.querySelectorAll('#scrBody .rf-tags-option > span')]
    .some(node => node.textContent === word), 'the tag is on the card', { arg: name });
  const cardLacksTag = name => waitFor(page, word => ![...document.querySelectorAll('#scrBody .rf-tags-option > span')]
    .some(node => node.textContent === word), 'the tag is not on the card', { arg: name });
  /* The page closed, whatever a check before left open. */
  const shut = async target => {
    if (!(await target.locator(DIALOG).count())) return;
    await target.evaluate(() => document.querySelector('dialog.rf-tags-dialog').close());
    await target.locator(DIALOG).waitFor({ state: 'detached', timeout: 5000 });
  };

  await check('the page that manages the groups: a new group is made on it, with its choice and its export name', async () => {
    page_ = page;
    /* Every group of the task has a line, also one that has no tag in use and so is not on the card. */
    const before = (await must(`${task.base}/article-tags/definitions`, { token })).groups.length;
    await page.locator('#scrBody .rf-tags-manage').click();
    await page.locator(DIALOG).waitFor({ state: 'visible', timeout: 8000 });
    assert.equal(await page.locator(DIALOG + ' > header h2').textContent(), '管理标签组');
    assert.equal(await page.locator(DIALOG + ' .rf-tags-manage-group').count(), before, 'a line per group of the task');
    await shot(page, 'tags-manage-1280');
    const form = page.locator(DIALOG + ' .rf-tags-new-group');
    await form.locator('input').nth(0).fill('全文获取');
    assert.equal(await form.locator('select').count(),0);
    await form.locator('input').nth(1).fill('fulltext');
    const waiting = change(page, /\/article-tags\/groups$/, 'POST');
    await form.locator('button[type="submit"]').click();
    const answer = await waiting;
    assert.equal(answer.status(), 201);
    madeGroup = (await answer.json()).group.group_id;
    const made = (await must(`${task.base}/article-tags/definitions`, { token })).groups.find(group => group.name === '全文获取');
    assert.deepEqual([made.selection, made.export_name, made.active], ['multiple', 'fulltext', true], 'what the server kept');
    /* The page lists it at once (no reload), and can be used again. */
    await madeOnPage().waitFor({ timeout: 8000 });
    assert.equal(await form.locator('input').nth(0).isEditable(), true, 'the form for a new group works again');
    assert.equal(await form.locator('input').nth(0).inputValue(), '', 'and is empty');
    /* A group without a tag has nothing to tick: it is not on the card before its first tag. */
    assert.ok(!(await namesOnCard()).includes('全文获取'));
    await shot(page, 'tags-manage-new-group-1280');
  });

  await check('a tag is added to its group on the page, renamed, stopped and enabled again; the card follows', async () => {
    page_ = page;
    const group = madeOnPage;
    for (const name of ['未获取', '已索取']) {
      await group().locator('.rf-tags-add-tag input').first().fill(name);
      const waiting = change(page, /\/groups\/[^/]+\/tags$/, 'POST');
      await group().locator('.rf-tags-add-tag button[type="submit"]').click();
      assert.equal((await waiting).status(), 201);
    }
    await waitFor(page, () => [...document.querySelectorAll('#scrBody .rf-tags-group')].some(row =>
      row.querySelector('.rf-tags-group-name').textContent === '全文获取' && row.querySelectorAll('input[type="checkbox"]').length === 2),
    'with its tags the group is on the card, with independent checkboxes');
    /* Renamed in place: Enter in the field saves it. */
    await lineNamed(group(), '已索取').getByRole('button', { name: '改名', exact: true }).click();
    await group().locator('.rf-tags-rename input').fill('已收到');
    let waiting = change(page, /\/article-tags\/tags\/[^/]+$/, 'PATCH');
    await group().locator('.rf-tags-rename input').press('Enter');
    assert.equal((await waiting).status(), 200);
    await lineNamed(group(), '已收到').waitFor({ timeout: 8000 });
    assert.equal(await lineNamed(group(), '已索取').count(), 0, 'the page says the new name');
    await cardHasTag('已收到');
    /* Stopped: the line says so, the same place offers to enable it again, the card has no box for it. */
    const lineStopped = () => lineNamed(group(), '未获取').filter({ hasText: '已停用' });
    waiting = change(page, /\/article-tags\/tags\/[^/]+$/, 'PATCH');
    await lineNamed(group(), '未获取').getByRole('button', { name: '停用', exact: true }).click();
    assert.equal((await waiting).status(), 200);
    await lineStopped().waitFor({ timeout: 8000 });
    assert.equal(await lineStopped().getByRole('button', { name: '重新启用', exact: true }).count(), 1, 'the same place offers to enable it again');
    await waitFor(page, () => ![...document.querySelectorAll('#scrBody .rf-tags-option > span')].some(node => node.textContent === '未获取'),
      'the tag out of use has no box on the card');
    await shot(page, 'tags-manage-stopped-1280');
    waiting = change(page, /\/article-tags\/tags\/[^/]+$/, 'PATCH');
    await lineStopped().getByRole('button', { name: '重新启用', exact: true }).click();
    assert.equal((await waiting).status(), 200);
    await waitFor(page, () => [...document.querySelectorAll('dialog.rf-tags-dialog .rf-tags-manage-tag')]
      .some(node => node.textContent.includes('未获取') && !node.textContent.includes('已停用')), 'the page says it is in use again');
    await waitFor(page, () => [...document.querySelectorAll('#scrBody .rf-tags-option > span')].some(node => node.textContent === '未获取'),
      'enabled again: the box is back on the card');
  });

  await check('a group is renamed in place and moved; the card follows the new name and the new order', async () => {
    page_ = page;
    const group = madeOnPage;
    const row = () => group().locator('.rf-tags-manage-row');
    const before = await namesOnCard();
    await row().getByRole('button', { name: '改名', exact: true }).click();
    await group().locator('.rf-tags-rename input').fill('全文状态');
    let waiting = change(page, /\/article-tags\/groups\/[^/]+$/, 'PATCH');
    await group().locator('.rf-tags-rename input').press('Enter');
    assert.equal((await waiting).status(), 200);
    await row().locator('.rf-tags-manage-name', { hasText: '全文状态' }).waitFor({ timeout: 8000 });
    await waitFor(page, () => [...document.querySelectorAll('#scrBody .rf-tags-group-name')].some(node => node.textContent === '全文状态'),
      'so does the card');
    /* Escape puts a name back and keeps the page open. */
    await row().getByRole('button', { name: '改名', exact: true }).click();
    await page.keyboard.press('Escape');
    assert.equal(await page.locator(DIALOG).evaluate(node => node.open), true, 'the page stays open');
    assert.equal(await page.locator(DIALOG + ' .rf-tags-rename').count(), 0, 'the name is as it was');
    /* Up once: in front of the group that was before it, on the page and on the card. */
    waiting = change(page, /\/groups\/reorder$/, 'POST');
    await row().getByRole('button', { name: '上移' }).click();
    assert.equal((await waiting).status(), 200);
    await waitFor(page, () => document.querySelector('dialog.rf-tags-dialog')?.getAttribute('aria-busy') === null, 'the page can be used again');
    const after = await namesOnCard();
    const order = (await must(`${task.base}/article-tags/definitions`, { token })).groups.map(group => group.name);
    assert.deepEqual(await page.evaluate(() => [...document.querySelectorAll('dialog.rf-tags-dialog .rf-tags-manage-row .rf-tags-manage-name')]
      .map(node => node.textContent)), order, 'the page lists the groups in the order of the task');
  });

  await check('the localized server refusal is visible and the typed name stays', async () => {
    page_ = page;
    const form = page.locator(DIALOG + ' .rf-tags-new-group');
    const status = page.locator(DIALOG + ' .rf-tags-dialog-status');
    await form.locator('input').nth(0).fill('用途');
    let waiting = change(page, /\/article-tags\/groups$/, 'POST');
    await form.locator('button[type="submit"]').click();
    assert.equal((await waiting).status(), 409);
    await status.waitFor({ state: 'visible', timeout: 5000 });
    assert.equal(await status.textContent(), '已存在同名标签组。');
    assert.equal(await status.getAttribute('role'), 'alert');
    assert.equal(await form.locator('input').nth(0).inputValue(), '用途', 'what was typed stays');
    await shot(page, 'tags-manage-refused-1280');
    const group = () => madeOnPage();
    await group().locator('.rf-tags-add-tag input').first().fill('已收到');
    waiting = change(page, /\/groups\/[^/]+\/tags$/, 'POST');
    await group().locator('.rf-tags-add-tag button[type="submit"]').click();
    assert.equal((await waiting).status(), 409);
    /* The line was on show with the sentence before: wait for the sentence of this refusal. */
    await page.locator(DIALOG + ' .rf-tags-dialog-status', { hasText: '该组中已存在同名标签。' }).waitFor({ timeout: 5000 });
    assert.equal(await page.locator(DIALOG).evaluate(node => node.getAttribute('aria-busy')), null, 'the page can be used again');
    await form.locator('input').nth(0).fill('');
    await page.locator(DIALOG + ' .rf-tags-manage-close').click();
    await page.locator(DIALOG).waitFor({ state: 'detached', timeout: 5000 });
    assert.deepEqual(page.pageErrors, []);
  });

  await check('a team task: a member does not get the page that manages the groups, the owner does', async () => {
    page_ = page;
    const memberName = 'tags-member-' + hex(3);
    const member = await must('/api/auth/register', { method: 'POST', body: { username: memberName, password: PASSWORD } });
    const team = await newScreeningTask(token);
    const me = await must('/api/auth/me', { token });
    const them = await must('/api/auth/me', { token: member.token });
    const role = (who, business) => must(`${team.base}/collaboration/business-role/${who}`, { method: 'PUT', token, body: { business_role: business } });
    await must(team.base + '/team-progress', { token });
    await must(`${team.base}/collaboration/invite`, { method: 'POST', token, body: { username: memberName, role: 'coder' } });
    await role(me.user_id, 'coder');
    await role(them.user_id, 'coder');
    await must('/api/tasks?include_archived=true', { token: member.token });
    await must(team.base + '/team-progress', { token: member.token });
    await newGroup(token, team.base, { name: '团队组', tags: ['甲', '乙'] });
    /* The member tags like the owner; the way to the page is not on show, and a call from elsewhere opens nothing. */
    const guest = await open(browser, member.token);
    page_ = guest;
    await enter(guest, team);
    await blockShown(guest);
    const seen = await guest.evaluate(async () => {
      const places = [...document.querySelectorAll('.rf-tags-manage')];
      window.RFArticleTagsManage.open();
      await new Promise(resolve => setTimeout(resolve, 400));
      return { canManage: window.RFArticleTags.canManage(),
        places: places.map(node => ({ inBlock: !!node.closest('.rf-tags'), shown: node.getClientRects().length > 0 })),
        page: !!document.querySelector('dialog.rf-tags-dialog') };
    });
    note('a member of the team task', seen);
    assert.equal(seen.canManage, false);
    assert.equal(seen.page, false, 'a call from elsewhere opens nothing');
    /* In the block and at the end of the filter panel of each reading page that is in the document. */
    assert.ok(seen.places.length >= 2, 'the places of the way in are in the page: ' + seen.places.length);
    assert.ok(seen.places.some(place => place.inBlock) && seen.places.some(place => !place.inBlock));
    assert.ok(seen.places.every(place => !place.shown), 'and none of them is on show');
    const refused = await http(`${team.base}/article-tags/groups`, { method: 'POST', token: member.token, body: { name: '成员建的' } });
    assert.equal(refused.status, 403, 'the server refuses the member all the same');
    await shot(guest, 'tags-member-1280');
    await guest.context().close();
    /* The owner of the team task: the way in is on show in both places, and the page opens. */
    const owner = await open(browser, token);
    page_ = owner;
    await enter(owner, team);
    await blockShown(owner);
    assert.equal(await owner.locator('#scrBody .rf-tags-manage').isVisible(), true, 'in the block');
    await owner.locator('#screenConditionsToggle').click();
    assert.equal(await owner.locator('#rf-reading-conditions-screen .rf-reading-tag-manage').isVisible(), true, 'at the end of the filter panel');
    await owner.locator(PANEL + ' .arb-back').click();
    await owner.locator('#scrBody .rf-tags-manage').click();
    await owner.locator(DIALOG).waitFor({ state: 'visible', timeout: 8000 });
    assert.equal(await owner.locator(DIALOG + ' .rf-tags-manage-group').count(), 1);
    assert.deepEqual(owner.pageErrors, []);
    await owner.context().close();
  });

  await check('800 and 390 pixels wide: the page that manages the groups fits and nothing runs out of it', async () => {
    page_ = page;
    await shut(page);
    await page.locator('#scrBody .rf-tags-manage').click();
    await page.locator(DIALOG).waitFor({ state: 'visible', timeout: 8000 });
    for (const [width, height, name] of [[800, 900, 'tags-manage-800'], [390, 844, 'tags-manage-390']]) {
      await page.setViewportSize({ width, height });
      await page.waitForTimeout(700);
      const box = await page.evaluate(() => {
        const node = document.querySelector('dialog.rf-tags-dialog'), rect = node.getBoundingClientRect();
        return { left: Math.round(rect.left), right: Math.round(rect.right), top: Math.round(rect.top), bottom: Math.round(rect.bottom),
          scroll: node.scrollWidth, client: node.clientWidth, width: innerWidth, height: innerHeight, page: document.documentElement.scrollWidth };
      });
      note('the page that manages the groups at ' + width, box);
      assert.ok(box.left >= 0 && box.right <= box.width, 'inside the viewport sideways');
      assert.ok(box.top >= 0 && box.bottom <= box.height, 'inside the viewport from top to bottom');
      assert.ok(box.scroll <= box.client, 'nothing runs out of it sideways');
      assert.ok(box.page <= box.width, 'the page does not scroll sideways');
      await shot(page, name);
    }
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.waitForTimeout(400);
    await page.locator(DIALOG + ' .rf-tags-manage-close').click();
    await page.locator(DIALOG).waitFor({ state: 'detached', timeout: 5000 });
  });

  await check('the export page has the option "export the tags", off every time the page is opened; ticked, the decisions export asks for the tags',
    async () => {
      page_ = page;
      await page.evaluate(() => go('export'));
      const option = page.locator('#rf-tags-export');
      await option.waitFor({ state: 'visible', timeout: 8000 });
      assert.equal(await option.locator('input').isChecked(), false, 'off when the page is opened');
      /* Asked for and clicked together, so that a click that fails leaves no waiting promise behind. */
      const exported = () => Promise.all([page.waitForRequest(request => request.url().includes('/export/decisions'), { timeout: 15000 }),
        page.locator('#dlDecisions').click()]).then(([request]) => request.url());
      assert.ok(!(await exported()).includes('with_tags'), 'unticked: the export is asked for as before');
      await option.locator('input').check();
      assert.ok((await exported()).includes('with_tags=true'), 'ticked: the tags are asked for');
      const second = page.locator('#rf-tags-export-fulltext input');
      const exportFulltext = () => Promise.all([
        page.waitForRequest(request => request.url().includes('/export/stage2'), {timeout:15000}),
        page.locator('#dlDecisions2').click()
      ]).then(([request]) => request.url());
      assert.equal(await second.isChecked(), false);
      assert.ok(!(await exportFulltext()).includes('with_tags'), 'stage one did not opt in stage two');
      await second.check();
      assert.ok((await exportFulltext()).includes('with_tags=true'));
      await second.uncheck();
      await option.scrollIntoViewIfNeeded();
      await shot(page, 'tags-export-1280');
      /* Off again after the page was opened anew. */
      await page.reload();
      await openStage(page, task);
      await page.evaluate(() => go('export'));
      await option.waitFor({ state: 'visible', timeout: 8000 });
      assert.equal(await option.locator('input').isChecked(), false, 'not remembered');
      await page.evaluate(() => go('screen'));
      await blockShown(page);
      assert.deepEqual(page.pageErrors, []);
    });

  await check('the trace page lists a tag put on a record and one taken off: when, which record, which tag', async () => {
    page_ = page;
    await openRow(page, first);
    const box = page.locator(`#scrBody .rf-tags input[data-tag-id="${background}"]`);
    await savedAfter(page, () => box.check());
    await savedAfter(page, () => box.uncheck());
    const listed = await must(`${task.base}/trace/events?limit=50`, { token });
    const mine = (listed.events || []).filter(event => String(event.action).startsWith('article_tag_'));
    note('tag events on the server', mine.map(event => [event.action, event.subject_id, event.after || event.before]));
    assert.ok(mine.some(event => event.action === 'article_tag_added' && (event.after || {}).name === '背景'), 'the server kept the putting on');
    await page.evaluate(() => go('trace'));
    /* The records are on the second tab of the trace page. */
    await page.locator('#researchTracePage [role="tab"]', { hasText: '记录明细' }).click();
    await page.locator('#researchTracePage .trace-table').first().waitFor({ state: 'visible', timeout: 15000 });
    const words = await page.locator('#researchTracePage .trace-table').first().innerText();
    assert.ok(words.includes('已添加标签') && words.includes('用途: 背景'), 'the putting on is a row with the tag as the reading card names it');
    assert.ok(words.includes('已移除标签'), 'the taking off is a row too');
    const filters = await page.locator('#researchTracePage select').last().locator('option').allTextContents();
    assert.ok(filters.includes('已添加标签') && filters.includes('已移除标签'), 'both can be picked as the kind of record');
    /* Only the taking off, for the picture. */
    await page.locator('#researchTracePage select').last().selectOption('article_tag_removed');
    await page.locator('#researchTracePage').getByRole('button', { name: '查询', exact: true }).click();
    await waitFor(page, () => {
      const rows = [...document.querySelectorAll('#researchTracePage .trace-table tbody tr')];
      return rows.length > 0 && rows.every(row => row.textContent.includes('已移除标签'));
    }, 'only the taking off is listed');
    await shot(page, 'tags-trace-1280');
    await page.evaluate(() => go('screen'));
    await blockShown(page);
    assert.deepEqual(page.pageErrors, []);
  });

  await check('800 pixels wide: nothing overflows and a tick still saves', async () => {
    /* On the screening page again, whatever the check before left on show. */
    await page.evaluate(() => go('screen'));
    await blockShown(page);
    await page.setViewportSize({ width: 800, height: 900 });
    await page.waitForTimeout(800);
    const sizes = await page.evaluate(measure);
    note('800 wide', { ...sizes, abstractWithoutBlock: await abstractWithout(page) });
    assert.ok(sizes.scrollWidth <= sizes.width, 'the page does not scroll sideways: ' + sizes.scrollWidth);
    assert.ok(sizes.tags && sizes.tags.left >= 0 && sizes.tags.right <= sizes.width, 'the block is inside the page');
    assert.equal(await page.locator(BLOCK).isVisible(), true);
    await shot(page, 'tags-800');
    const answer = await savedAfter(page, () => boxOf(page, '方法参考').check());
    assert.equal(answer.status, 200);
    assert.equal(await page.locator('#scrBody .rf-tags-status').isHidden(), true);
    await shot(page, 'tags-800-ticked');
  });

  await check('390 pixels wide: nothing overflows and the rows keep their tags on one line', async () => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(1000);
    const sizes = await page.evaluate(measure);
    note('390 wide', { ...sizes, abstractWithoutBlock: await abstractWithout(page) });
    assert.ok(sizes.scrollWidth <= sizes.width, 'the page does not scroll sideways: ' + sizes.scrollWidth);
    await shot(page, 'tags-390');
    await showList(page);
    const rows = await page.evaluate(() => [...document.querySelectorAll('#rf-reading-list-screen .rf-reading-record-tags')]
      .map(node => ({ height: Math.round(node.getBoundingClientRect().height), scroll: node.scrollWidth, client: node.clientWidth })));
    note('390 wide row tag lines', rows);
    assert.ok(rows.length > 0 && rows.every(row => row.height <= 22), 'a row tag line does not wrap');
    await shot(page, 'tags-390-list');
    await page.locator('#screenQueueToggle').click();
    await page.waitForTimeout(500);
    await page.locator(BLOCK).scrollIntoViewIfNeeded();
    await page.waitForTimeout(300);
    await shot(page, 'tags-390-card');
    const answer = await savedAfter(page, () => boxOf(page, '方法参考').uncheck());
    assert.equal(answer.status, 200);
  });

  await check('the full-text page has the same block below its decision row and saves with its own stage', async () => {
    await page.setViewportSize({ width: 1280, height: 900 });
    await openStage(page, task, 'fulltext');
    await waitFor(page, () => S.ftQueue.length === 1, 'the report included on the screening page waits in the full-text queue');
    const block = FULLTEXT + ' .ft-decide .rf-tags';
    await blockShown(page, block);
    const tagBox = await page.locator(block).boundingBox();
    const voteBox = await page.locator(FULLTEXT + ' .ft-decide .rf-screening-decisions').boundingBox();
    assert.ok(tagBox.y >= voteBox.y + voteBox.height - 1, 'the groups follow the full-text decision controls');
    const answer = await savedAfter(page, () => boxOf(page, '综述', block).check());
    assert.equal(answer.sent.stage, 'fulltext');
    assert.equal(answer.status, 200);
    note('full text at 1280', await page.evaluate(() => {
      const rect = selector => { const node = document.querySelector(selector); if (!node) return null;
        const r = node.getBoundingClientRect(); return { top: Math.round(r.top), bottom: Math.round(r.bottom), height: Math.round(r.height) }; };
      return { tags: rect('section[data-p="fulltext"] .ft-decide .rf-tags'), bar: rect('.ft-decide'),
        decisions: rect('.ft-decide .rf-screening-decisions'), viewport: innerHeight,
        scrollWidth: document.documentElement.scrollWidth, width: innerWidth };
    }));
    await shot(page, 'tags-fulltext-1280');
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(900);
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'the page does not scroll sideways');
    await shot(page, 'tags-fulltext-390');
  });

  await check('the Arabic interface shows the block from right to left without overflowing', async () => {
    const arabic = await open(browser, token, { language: 'ar' });
    page_ = arabic;
    await enter(arabic, task);
    await blockShown(arabic);
    await savedAfter(arabic, () => boxOf(arabic, '方法参考').check());
    const sizes = await arabic.evaluate(measure);
    note('Arabic at 1280', sizes);
    assert.ok(sizes.scrollWidth <= sizes.width, 'the page does not scroll sideways');
    assert.equal(await arabic.locator('#scrBody .rf-tags-head > strong').textContent(), 'الوسوم');
    assert.equal(await arabic.locator('#scrBody .rf-tags-undo').textContent(), 'تراجع عن آخر تغيير');
    /* The page that manages the groups, from right to left. */
    await arabic.locator('#scrBody .rf-tags-manage').click();
    await arabic.locator(DIALOG).waitFor({ state: 'visible', timeout: 8000 });
    assert.equal(await arabic.locator(DIALOG + ' > header h2').textContent(), 'إدارة مجموعات الوسوم');
    assert.ok(await arabic.evaluate(() => document.querySelector('dialog.rf-tags-dialog').scrollWidth
      <= document.querySelector('dialog.rf-tags-dialog').clientWidth), 'nothing runs out of the page sideways');
    await shot(arabic, 'tags-manage-1280-ar');
    await arabic.keyboard.press('Escape');
    await arabic.locator(DIALOG).waitFor({ state: 'detached', timeout: 5000 });
    await shot(arabic, 'tags-1280-ar');
    await arabic.locator('#screenConditionsToggle').click();
    await arabic.locator(PANEL).waitFor({ state: 'visible', timeout: 8000 });
    await arabic.waitForTimeout(600);
    await shot(arabic, 'tags-filter-1280-ar');
    await arabic.setViewportSize({ width: 390, height: 844 });
    await arabic.waitForTimeout(1000);
    assert.ok(await arabic.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'the page does not scroll sideways');
    await shot(arabic, 'tags-390-ar');
    assert.deepEqual(arabic.pageErrors, [], 'no script error on the Arabic interface');
    await arabic.context().close();
  });

  await check('the stage is paused while the card is open: the tick goes back and the block says the sentence of the page for that reason, in Chinese, English and Arabic', async () => {
    /* What the server answers for a tick on a paused stage was read on a real server: 409 with
       {"code": "stage_paused", "version", "workflow_settings"} and no sentence, so the request helper of the
       page can only say "request failed (409)". The block says what the page has for that code instead
       (workflow_controls.js, as under the read-only form of the coding page). The three refusals of the
       same kind (a report not eligible for its stage, outside the sources of the stage, without its full
       text) are the business of test_218_article_tags_page.test.cjs. */
    const expected = [['zh', '标签未保存，已恢复至修改前的状态。 当前阶段已暂停。'],
      ['en', 'The tags were not saved and were changed back. This stage is paused.'],
      ['ar', 'لم تُحفظ الوسوم وأُعيدت إلى ما كانت عليه. هذه المرحلة متوقفة مؤقتًا.']];
    for (const [name, sentence] of expected) {
      const page = await open(browser, token, { language: name === 'zh' ? null : name });
      page_ = page;
      try {
        await enter(page, task);
        await blockShown(page);
        await openRow(page, fifth);
        let box = '';
        for (const candidate of ['重点', '背景', '方法参考']) {
          if (!(await boxOf(page, candidate).isChecked())) { box = candidate; break; }
        }
        assert.ok(box, 'a box that is not ticked');
        await pauseScreening(token, task.base, true);
        const answer = await savedAfter(page, () => clickBox(page, box));
        assert.equal(answer.status, 409, 'the server refuses the tick');
        assert.equal(answer.body.detail?.code, 'stage_paused', 'with its code alone: ' + JSON.stringify(answer.body).slice(0, 200));
        await waitFor(page, () => document.querySelector('#scrBody .rf-tags-status').textContent.length > 0, 'the block says why');
        const status = await page.locator('#scrBody .rf-tags-status').textContent();
        note('the stage paused, ' + name, { said: status, code: answer.body.detail?.code });
        assert.equal(status, sentence);
        assert.equal(await boxOf(page, box).isChecked(), false, 'the box is back');
        assert.deepEqual(page.pageErrors, [], 'no script error');
        await shot(page, 'tags-1280-stage-paused-' + name);
      } finally {
        await pauseScreening(token, task.base, false);
        await page.context().close();
      }
    }
  });

  await check('a server that does not report the switch: nothing of the tags is in the page and nothing is asked',
    async () => {
      const plain = await open(browser, token);
      page_ = plain;
      await plain.route('**/api/runtime', async route => {
        const response = await route.fetch();
        const body = await response.json();
        delete body.article_tags;
        await route.fulfill({ response, json: body });
      });
      await enter(plain, task);
      await plain.waitForTimeout(1500);
      const found = await plain.evaluate(() => ({
        tags: document.querySelectorAll('.rf-tags, .rf-tags-picked, .rf-reading-record-tags').length,
        card: [...document.querySelectorAll('#scrBody > *')].map(node => node.className.split(' ')[0]),
        abstract: Math.round(document.querySelector('#scrBody .absbox').getBoundingClientRect().height),
      }));
      note('without the switch', found);
      assert.equal(found.tags, 0);
      assert.deepEqual(found.card.filter(name => name.startsWith('rf-tags')), []);
      const managed = await plain.evaluate(async () => {
        window.RFArticleTagsManage.open();
        await new Promise(resolve => setTimeout(resolve, 300));
        return { page: !!document.querySelector('dialog.rf-tags-dialog'),
          ways: [...document.querySelectorAll('.rf-tags-manage')].filter(node => node.getClientRects().length).length };
      });
      assert.deepEqual(managed, { page: false, ways: 0 }, 'nothing of the page that manages the groups either');
      assert.equal(await plain.locator('#rf-tags-export').isVisible().catch(() => false), false, 'and no option to export the tags');
      assert.deepEqual(plain.tagRequests, [], 'no tag request at all');
      await plain.locator('#screenConditionsToggle').click();
      await plain.waitForTimeout(1500);
      assert.equal(await plain.locator(PANEL + ' summary', { hasText: '标签' }).count(), 0, 'no tag section in the filter panel');
      await shot(plain, 'tags-off-1280');
      await plain.context().close();
    });

  await check('leaving the page and coming back throws nothing', async () => {
    page_ = page;
    await page.setViewportSize({ width: 1280, height: 900 });
    const went = [];
    for (const where of ['home', 'screen', 'export', 'fulltext', 'screen']) {
      went.push([where, await page.evaluate(place => go(place), where)]);
      await page.waitForTimeout(1200);
      if (where === 'screen') await blockShown(page);
      if (where === 'fulltext') await blockShown(page, FULLTEXT + ' .ft-decide .rf-tags');
    }
    note('going to a page', went);
    assert.deepEqual(page.pageErrors, [], 'no script error');
  });

  /* What is on show of the tags in the whole page, shown or only left in the document (runs in the page). */
  const onShow = () => {
    const shown = selector => [...document.querySelectorAll(selector)].filter(node => node.getClientRects().length).length;
    return { task: S.task?.task_id, blocks: document.querySelectorAll('.rf-tags').length, blocksShown: shown('.rf-tags'),
      pickedShown: shown('#scrBody .rf-tags-picked'), pickedChips: document.querySelectorAll('#scrBody .rf-tags-picked .chip').length,
      rowTags: document.querySelectorAll('#rf-reading-list-screen .rf-reading-record-tags').length };
  };

  await check('switching to a task without tag groups and back: the block follows the task', async () => {
    page_ = page;
    const groupsBefore = await page.locator('#scrBody .rf-tags-group').count();
    assert.ok(groupsBefore >= 3, 'the first task has its groups');
    const other = await newScreeningTask(token);
    /* The page lets its reader change tasks once what it was still saving or refreshing is done
       (the pages it just left); so ask until it did. */
    let picked = null, attempts = 0;
    const refused = [];
    for (let attempt = 0; attempt < 15; attempt += 1) {
      attempts = attempt + 1;
      picked = await page.evaluate(async id => {
        await loadTasks();
        const done = await pickTask(id, { silent: true });
        return { done, task: S.task?.task_id || null, found: (S.tasks || []).some(item => item.task_id === id),
          said: [...document.querySelectorAll('[role="status"], [role="alert"]')].map(node => node.textContent.trim())
            .filter(Boolean).slice(-3) };
      }, other.taskId);
      if (picked.task === other.taskId) break;
      refused.push(picked.said);
      await page.waitForTimeout(1000);
    }
    note('picking the task without tag groups', { attempts, refused, picked });
    assert.equal(picked.task, other.taskId, 'the other task is picked');
    assert.equal(picked.found, true);
    await openStage(page, other, 'screen');
    await page.waitForTimeout(1200);
    const without = await page.evaluate(onShow);
    note('a task without tag groups', without);
    assert.equal(without.task, other.taskId, 'the other task is open');
    assert.equal(without.blocksShown, 1, 'the owner can create the first group');
    assert.equal(await page.locator('#scrBody .rf-tags-group').count(),0);
    assert.ok(await page.locator('#scrBody .rf-tags-head .rf-tags-manage').isVisible());
    assert.equal(without.pickedShown, 0, 'no picked tags under the title');
    assert.equal(without.pickedChips, 0, 'no chip of the report of the other task is left under the title');
    assert.equal(without.rowTags, 0, 'no tags on the rows');
    await shot(page, 'tags-other-task-1280');
    await page.evaluate(() => go('fulltext'));
    await page.waitForTimeout(1200);
    const fullText = await page.evaluate(onShow);
    note('a task without tag groups, full-text page', fullText);
    assert.equal(await page.locator(FULLTEXT+' .rf-tags-group:visible').count(),0,'no groups of the previous task');
    assert.equal(fullText.pickedShown,0);
    await openStage(page, task, 'screen');
    await blockShown(page);
    assert.equal(await page.locator('#scrBody .rf-tags-group').count(), groupsBefore, 'the block is the one of the first task again');
    assert.deepEqual(page.pageErrors, [], 'no script error');
  });

  /* The moment the page opens, the list asks for the tags of its rows; that read goes as a POST (its keys do not
     fit in the address). While its answer is on its way nothing is being saved: a click on a report of the list
     opens it and the leave guard lets it pass. (Before: the read counted as a save on its way, the click did
     nothing and the page said "Wait for the current save or upload to finish.") */
  await check('while the answer about the tags of the rows is on its way, a report can be opened and the guard lets it pass', async () => {
    const slow = await open(browser, token);
    page_ = slow;
    let release = () => {};
    const held = new Promise(resolve => { release = resolve; });
    let asked = 0;
    /* The answer about the tags of the rows is held back for as long as this check lasts. */
    await slow.route('**/article-tags/marks/keyed', async route => {
      asked += 1;
      await held;
      await route.continue().catch(() => {});
    });
    try {
      await enter(slow, task);
      for (let attempt = 0; attempt < 100 && asked < 1; attempt += 1) await slow.waitForTimeout(100);
      assert.ok(asked >= 1, 'the list asked for the tags of its rows');
      const found = await slow.evaluate(async () => {
        const other = S.articles.find(article => article.zotero_key !== S.articles[S.scrIdx]?.zotero_key);
        const guard = await WorkflowControls.guard();
        const opened = other ? await openReadingArticle('screen', other.zotero_key) : null;
        return { savesOnTheirWay: apiPendingWrites, guard, opened, asked: other ? other.zotero_key : null,
          shown: S.articles[S.scrIdx]?.zotero_key,
          said: [...document.querySelectorAll('#toasts .toast')].map(node => node.textContent).slice(-3) };
      });
      note('while the answer about the tags of the rows is held back', found);
      assert.equal(found.savesOnTheirWay, 0, 'the read of the tags is not a save on its way');
      assert.equal(found.guard, true, 'the leave guard lets it pass');
      assert.equal(found.opened, true, 'the report of the list is opened');
      assert.equal(found.shown, found.asked, 'and it is the one on show');
      assert.deepEqual(found.said.filter(text => text.includes('请等待当前保存或上传完成')), [], 'nothing asks to wait for a save');
      assert.deepEqual(slow.pageErrors, [], 'no script error');
      await release();
      await waitFor(slow, () => (document.querySelectorAll('#rf-reading-list-screen .rf-reading-record-tags').length > 0),
        'the rows show their tags once the answer came');
    } finally {
      release();
      await slow.context().close();
    }
  });

  await finish(browser);
}

main().catch(error => {
  console.error((error && error.stack) || error);
  console.log(JSON.stringify({ checks: results.filter(result => result.ok !== null).length,
    failed: results.filter(result => result.ok === false).length + 1 }));
  process.exit(1);
});
