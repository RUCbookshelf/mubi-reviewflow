'use strict';
/*
 * Real-browser gate of the small conflict-adjudication page work (the harness
 * build/tests/test_218_arbitration_page_browser.py starts and stops the isolated
 * server-mode instance and seeds the team task; it skips honestly when Playwright
 * is not configured):
 *  - the owner sees the sidebar entry and the page named conflict adjudication,
 *    with the disclosure line under the heading;
 *  - while screening is not paused the page guides instead of alerting: the open
 *    stage is named in words, the owner-only sentence and the owner's own next
 *    step are there, and the check-again button;
 *  - after the owner pauses the stage through the settings, check again enters
 *    the reader and the guidance is gone;
 *  - in English and in Arabic the entry, the heading and the guidance speak those
 *    languages (screenshots kept);
 *  - a member who is not an arbitrator opens the page from the entry and reads
 *    one sentence plus a back button that returns home, not an error;
 *  - no uncaught page error.
 */
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const SERVER = (process.env.REVIEWFLOW_ARBPAGE_URL || '').replace(/\/$/, '');
const TASK = process.env.REVIEWFLOW_ARBPAGE_TASK || '';
const OWNER = process.env.REVIEWFLOW_ARBPAGE_OWNER || '';
const MEMBER = process.env.REVIEWFLOW_ARBPAGE_MEMBER || '';
const PASSWORD = process.env.REVIEWFLOW_ARBPAGE_PASSWORD || '';
const ARTIFACTS = process.env.REVIEWFLOW_ARBPAGE_ARTIFACTS
  || path.join(process.env.RF_R9_TMP_ROOT || os.tmpdir(), 'arb-page', 'artifacts');

if (!SERVER || !TASK || !OWNER || !MEMBER || !PASSWORD) {
  console.error('REVIEWFLOW_ARBPAGE_URL/TASK/OWNER/MEMBER/PASSWORD (isolated server-mode instance) are missing');
  process.exit(2);
}
fs.mkdirSync(ARTIFACTS, { recursive: true });

const results = [];
/* Requests the server refused for who the caller is, and what the page looked like when a step
   failed: a step that fails before it reaches the arbitration page says nothing about the page. */
const rejected = [];
const stateOf = async page => {
  try {
    return await page.evaluate(() => ({
      signedIn: !!S.user, user: S.user ? S.user.username : null, token: !!AUTH_TOKEN,
      tasks: (S.tasks || []).length, task: S.task ? S.task.task_id : null, page: S.page,
      hash: location.hash, onLoginPage: !document.querySelector('#appMain') || getComputedStyle(document.querySelector('#appMain')).display === 'none',
      toasts: Array.from(document.querySelectorAll('#toasts > *')).map(node => node.textContent).filter(Boolean),
    }));
  } catch (error) { return { error: String(error && error.message || error) }; }
};
async function check(name, fn) {
  try {
    await fn();
    results.push({ name, ok: true });
    console.log('PASS', name);
  } catch (error) {
    results.push({ name, ok: false, message: String((error && error.stack) || error) });
    console.log('FAIL', name);
  }
}
const shot = (page, name) => page.screenshot({ path: path.join(ARTIFACTS, name + '.png') })
  .then(() => console.log('shot', name));

async function http(route, { method = 'GET', token, body } = {}) {
  const headers = { 'Content-Type': 'application/json' };
  if (token) headers.Authorization = 'Bearer ' + token;
  const response = await fetch(SERVER + route, { method, headers, body: body ? JSON.stringify(body) : undefined });
  const text = await response.text();
  let payload = null;
  try { payload = text ? JSON.parse(text) : null; } catch { payload = text; }
  if (!response.ok) throw new Error(`${method} ${route} -> ${response.status}: ${text.slice(0, 300)}`);
  return payload;
}

const waitFor = (page, label, fn, options = {}) => new Promise((resolve, reject) => {
  const deadline = Date.now() + (options.timeout || 15000);
  let lastProblem = null;
  const step = async () => {
    let last = null;
    // A step that cannot be read yet is "not there yet", not an answer.
    try { last = await fn(); } catch (error) { last = null; lastProblem = 'evaluate: ' + error.message; }
    if (last) return resolve(last);
    if (Date.now() > deadline) return reject(new Error(`timed out (${label})${lastProblem ? '; last problem: ' + lastProblem : ''}`));
    setTimeout(step, 250);
  };
  step();
});

async function signIn(browser, username) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  const page = await context.newPage();
  page.pageErrors = [];
  page.on('pageerror', error => page.pageErrors.push(error.message));
  page.on('response', async response => {
    if (![401, 403].includes(response.status())) return;
    const body = await response.text().catch(() => '');
    rejected.push(`${username}: ${response.request().method()} ${response.url()} -> ${response.status()} ${body.slice(0, 200)}`);
  });
  const token = (await http('/api/auth/login', { method: 'POST', body: { username, password: PASSWORD } })).token;
  await page.addInitScript(value => sessionStorage.setItem('rf_token', value), token);
  await page.goto(SERVER + '/#workspace/home');
  await page.waitForFunction(() => typeof S !== 'undefined' && typeof loadTasks === 'function', null, { timeout: 25000 });
  /* The question is asked inside the page: a function read in the script's own world never
     sees the page's state, and a wait that cannot be read is a wait that never ends. */
  await waitFor(page, 'the task list is loaded',
    () => page.evaluate(() => Array.isArray(S.tasks) && S.tasks.length > 0));
  await page.waitForTimeout(500);
  return { context, page, token };
}

async function openTask(page, where) {
  try {
    await page.evaluate(async id => {
      for (let attempt = 0; attempt < 3 && !(S.tasks || []).some(task => task.task_id === id); attempt += 1) await loadTasks();
      await pickTask(id, { silent: true });
    }, TASK);
    await page.waitForFunction(id => typeof S !== 'undefined' && !!S.task && S.task.task_id === id, TASK, { timeout: 25000 });
    await page.evaluate(place => go(place), where);
    await page.waitForTimeout(600);
  } catch (error) {
    error.message += `\npage when opening the task failed: ${JSON.stringify(await stateOf(page))}`;
    throw error;
  }
}

async function chooseLanguage(page, code) {
  await page.locator('#rf-app-language-button').click();
  await page.locator(`#rf-app-language-menu [data-language="${code}"]`).click();
  await page.waitForTimeout(900);
}

(async () => {
  const browser = await chromium.launch();
  try {
    const owner = await signIn(browser, OWNER);
    let paused = false;

    await check('the entry and the page speak the new name, with the disclosure line under the heading', async () => {
      await openTask(owner.page, 'arbitration');
      const entry = owner.page.locator('[data-nav="arbitration"]');
      await waitFor(owner.page, 'the entry is visible', () => entry.isVisible().catch(() => false));
      assert.match(await entry.textContent(), /冲突裁决/);
      assert.equal(await owner.page.locator('#rf-arbitration-title').textContent(), '冲突裁决');
      assert.equal(await owner.page.locator('#rf-arbitration-note').textContent(), '裁决前不显示两位筛选员的选择和理由。');
    });

    await check('while screening is not paused the page guides instead of alerting', async () => {
      const guide = owner.page.locator('#rf-arbitration-guide');
      await waitFor(owner.page, 'the guidance page is shown', () => guide.isVisible().catch(() => false));
      const text = await guide.textContent();
      assert.ok(text.includes('以下筛选阶段尚未暂停：'), text);
      assert.ok(text.includes('文献初筛'), 'the open stage is named in words');
      assert.ok(!text.includes('文献复筛'), 'the paused stage is not named');
      assert.ok(text.includes('只有任务负责人能暂停筛选阶段。'), text);
      assert.ok(text.includes('您是任务负责人，请在任务流程设置中暂停上述阶段。'), text);
      assert.equal(await guide.locator('button').textContent(), '重新检查');
      assert.equal(await owner.page.locator('#rf-arbitration-body [role="alert"]').count(), 0,
        'the guidance is not an error card');
      assert.equal(await owner.page.locator('#rf-arbitration-card').count(), 0,
        'the guidance page carries no reference cards');
    });

    await check('the same guidance speaks English and Arabic (screenshots kept)', async () => {
      await chooseLanguage(owner.page, 'en');
      assert.equal(await owner.page.locator('#rf-arbitration-title').textContent(), 'Conflict adjudication');
      assert.match(await owner.page.locator('[data-nav="arbitration"]').textContent(), /Conflict adjudication/);
      assert.equal(await owner.page.locator('#rf-arbitration-note').textContent(),
        'Before adjudication, the two screeners’ choices and reasons are not shown.');
      assert.ok((await owner.page.locator('#rf-arbitration-guide').textContent()).includes('These screening stages are not paused yet:'));
      await shot(owner.page, 'arbitration-guide-en');
      await chooseLanguage(owner.page, 'ar');
      assert.equal(await owner.page.locator('#rf-arbitration-title').textContent(), 'تسوية التعارضات');
      assert.ok((await owner.page.locator('#rf-arbitration-note').textContent()).includes('قبل التسوية'));
      assert.ok((await owner.page.locator('#rf-arbitration-guide').textContent()).includes('لم تُوقف هذه المراحل'));
      await shot(owner.page, 'arbitration-guide-ar');
      await chooseLanguage(owner.page, 'zh-CN');
      await shot(owner.page, 'arbitration-guide-zh');
    });

    await check('after the owner pauses the stage, check again enters the reader', async () => {
      const settings = await http(`/api/tasks/${TASK}/workflow-settings`, { token: owner.token });
      for (const stage of Object.keys(settings.stages)) settings.stages[stage].mode = 'paused';
      await http(`/api/tasks/${TASK}/workflow-settings`, { method: 'PUT', token: owner.token,
        body: { expected_version: settings.version, stages: settings.stages, evidence_required_field_ids: [] } });
      paused = true;
      await owner.page.locator('#rf-arbitration-guide button', { hasText: '重新检查' }).click();
      await waitFor(owner.page, 'the guidance page is gone', async () =>
        !(await owner.page.locator('#rf-arbitration-guide').isVisible().catch(() => false)));
      assert.equal(await owner.page.locator('#rf-arbitration-title').textContent(), '冲突裁决');
      assert.equal(await owner.page.locator('#rf-arbitration-body [role="alert"]').count(), 0,
        'entering after pausing is not an error');
      await shot(owner.page, 'arbitration-reader-zh');
    });

    const member = await signIn(browser, MEMBER);
    await check('a member who is not an arbitrator reads one sentence and a back button instead of an error', async () => {
      await openTask(member.page, 'arbitration');
      const note = member.page.locator('#rf-arbitration-not-arbiter');
      await waitFor(member.page, 'the note is shown', () => note.isVisible().catch(() => false));
      assert.equal(await note.locator('p').first().textContent(), '您在此任务中没有裁决员权限。');
      assert.equal(await member.page.locator('#rf-arbitration-body [role="alert"]').count(), 0,
        'not shown as an error');
      await member.page.locator('#rf-arbitration-not-arbiter button', { hasText: '返回' }).click();
      await waitFor(member.page, 'back on the home page', () =>
        member.page.evaluate(() => S.page === 'home'));
    });

    for (const [who, page] of [['owner', owner.page], ['member', member.page]]) {
      await check(`no uncaught page error (${who})`, async () => {
        assert.deepEqual(page.pageErrors, []);
      });
    }

    if (!paused) throw new Error('the pause step never ran');
  } finally {
    await browser.close();
  }

  const failed = results.filter(result => !result.ok);
  console.log(JSON.stringify({ checks: results.length, failed: failed.length, results, rejected }, null, 1));
  process.exit(failed.length ? 1 : 0);
})().catch(error => {
  console.error('FATAL', error);
  process.exit(2);
});
