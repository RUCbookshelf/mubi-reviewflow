'use strict';
/*
 * Real-browser gate of the team consensus review of risk of bias (the shell of its page):
 *  - a task that is not a team task: the analysis page does not list the review and does not count
 *    it, the address of the review leads to the personal tool (the address in the window follows),
 *    the personal tool has no notice, the step of the home page opens the personal tool;
 *  - a team task: the review is listed right after the personal tool; the coder sees the banner of a
 *    coder and one tab; the adjudicator sees the banner of an adjudicator and six tabs; the owner
 *    without a role sees the banner of the owner and six tabs, and the banner of the adjudicator
 *    once the owner takes that role; a member with no role is told so and has no tab;
 *  - the personal tool of a team task says on top that its records are personal, its sensitivity
 *    analysis says whose judgements it uses, and its button opens the review;
 *  - the appraisal workspace offers the button of the review in a team task and not in another task;
 *  - no script error; the same on an English interface; the name of the review in Arabic;
 *  - the card of the adjudicator and of the coder in French, Russian, Spanish, Japanese,
 *    Portuguese, German, Serbian, Korean and Arabic: the words of the dictionary, no English
 *    sentence of the review, no key of the review, no Chinese, the Arabic page from right to left
 *    (one check for a language, after the chart, before the whole way of three people);
 *  - an older server whose /api/runtime has no item for the switch shows the review;
 *  - the coder's assessments: the list of the coder's own, the form of a new assessment (what is
 *    left empty is marked red, nothing is sent), saving (revision 1), revising from the list
 *    (revision 2, which the adjudicator's account is answered), one assessment per result scope and
 *    tool, the mark of an older version of the result and the update to the current one, the draft
 *    put back after a reload, the same on an English interface.
 *  - the blind review: the first coder records an assessment whose rationale holds a word of its
 *    own; on the page of a second coder neither that word nor that record is to be found (not in
 *    what the card shows, not in what the fields hold, not in what the browser storage keeps, not
 *    in the answers the review routes gave the page), the second coder has no tab of the
 *    adjudicator, and in the second coder's own session every route of the adjudicator answers 403
 *    while the routes of the personal tool answer nothing of the team's records; while the page of
 *    the second coder is open the first coder writes again and the server pushes a change of the
 *    team to that page, and when the page comes back to the review and asks everything again,
 *    neither word is in anything the server answered that page nor in anything it pushed to it;
 *    the adjudicator's session is answered the first coder's assessment with the word.
 *  - the progress and the comparison: the adjudicator, entering the card afresh in the adjudicator's
 *    own session, sees the summary line, a row per study, a column per assessor and the state of
 *    each row; once the second coder revises one judgement, the adjudicator (leaving the card and
 *    coming back) compares the two assessments side by side, the one line that differs marked, and
 *    only that line on request; the owner who is an assessor as well sees the owner's own
 *    assessments only until the owner asks for everyone's (the server's answer to the owner holds
 *    every assessment already; the page shows none of the others until then); the same on an
 *    English interface; the page of a coder keeps its one tab and asks the catalog and the list
 *    only; asked again while on screen, what the progress and the comparison show stays and the
 *    focus comes back to its control (the focus is read from the browser: the small page of the
 *    page-script tests has none). The search for a word (wordOnPage) looks in the markup, in what
 *    the fields hold, in what the select controls show as chosen, in the storage of the tab and in
 *    the local storage of the origin.
 *
 * With REVIEWFLOW_TEAM_ROB_OFF=1 (the instance was started with the switch off): nothing of the
 * review is offered on a team task and the address leads to the personal tool.
 *
 * The accounts and the tasks are prepared through the API; everything under test goes through the
 * page. Run (build/tests/test_218_team_rob_browser.py starts and stops an isolated server-mode
 * instance and skips honestly when Playwright is not configured):
 *   REVIEWFLOW_TEAM_ROB_URL=http://127.0.0.1:<port> REVIEWFLOW_TEAM_ROB_DATA=<scratch data folder> \
 *   node build/tests/test_218_team_rob_browser.cjs
 */
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const { isDeepStrictEqual } = require('node:util');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const SERVER = (process.env.REVIEWFLOW_TEAM_ROB_URL || '').replace(/\/$/, '');
const DATA = process.env.REVIEWFLOW_TEAM_ROB_DATA || '';
const ARTIFACTS = process.env.REVIEWFLOW_TEAM_ROB_ARTIFACTS
  || path.join(process.env.RF_R9_TMP_ROOT || os.tmpdir(), 'team-rob', 'artifacts');
/* A folder to copy the screenshots to, so that they outlive the run. */
const KEEP = process.env.REVIEWFLOW_TEAM_ROB_KEEP || '';
/* The instance was started with the switch off. */
const OFF = process.env.REVIEWFLOW_TEAM_ROB_OFF === '1';
const PASSWORD = crypto.randomBytes(18).toString('base64url');

if (!SERVER || !DATA) {
  console.error('REVIEWFLOW_TEAM_ROB_URL and REVIEWFLOW_TEAM_ROB_DATA (isolated server-mode instance) are missing');
  process.exit(2);
}
fs.mkdirSync(ARTIFACTS, { recursive: true });

const TITLES = ['Team review report on rivers', 'Team review report on mountains', 'Team review report on deserts'];
const CARD = '#anJumpTeamRob';
const PERSONAL = '#anJumpRob';
const ITEM = '#anMethodCatalog [data-catalog-tool="team-rob"]';
const BANNER = '#anTeamRobBanner';
const TABS = '#anTeamRobTabs [role="tab"]';
const SENTENCES = {
  zh: {
    coder: '您是编码者，请独立完成评估。编码者之间无法互相查看评估，核对员汇总后方可对照。',
    adjudicator: '您是核对员，可查看所有人的评估，对照后记录共识。',
    owner: '您是任务负责人，可查看全部进展、生成图表、开展敏感性分析和导出结果。如需记录共识或填写评估，请先在成员管理中为自己设置相应角色。',
    noRole: '您尚未分配团队角色。请联系任务负责人，在成员管理中为您设置「编码者」或「核对员」角色。',
    mine: '我的评估',
    view: ['进展总览', '并排核对', '共识记录', '图表', '敏感性分析', '导出'],
    name: '团队共评',
    personal: '偏倚风险评价',
    notice: '个人记录仅保存在本人的工作库中，其他团队成员不可见，也不用于团队分析。',
    go: '前往团队共评',
    legacy: '打开分析页偏倚风险摘要',
    sensitivity: '当前使用个人旧版判断。如需依据团队共识排除研究，请使用「团队共评」中的敏感性分析。',
  },
  en: {
    adjudicator: 'You are the adjudicator: you can see everyone\'s assessments, compare them side by side and record a consensus.',
    view: ['Progress', 'Compare side by side', 'Consensus records', 'Charts', 'Sensitivity analysis', 'Export'],
    name: 'Team consensus review',
    personal: 'Risk of bias assessment',
    notice: 'Personal records: they live only in your own workspace, other members cannot see them, and team analyses do not use them.',
    go: 'Open team consensus review',
  },
  ar: {name: 'مراجعة التوافق في الفريق'},
};
/* The translations of the review as its dictionary and the Arabic table hold them: the card of a
 * language is compared with what the dictionary says for that language. */
const OTHER_LANGUAGES = ['fr', 'ru', 'es', 'ja', 'pt', 'de', 'sr', 'ko', 'ar'];
const LANGUAGE_NAMES = {fr: 'French', ru: 'Russian', es: 'Spanish', ja: 'Japanese', pt: 'Portuguese', de: 'German',
  sr: 'Serbian', ko: 'Korean', ar: 'Arabic'};
const WORDS = Object.fromEntries(['en', ...OTHER_LANGUAGES].map(language => [language, {}]));
{
  const dictionary = fs.readFileSync(path.join(__dirname, '..', '..', 'custom_frontend', 'analysis_rob_shared_locale.js'), 'utf8');
  const body = dictionary.slice(dictionary.indexOf('const rows=`') + 'const rows=`'.length, dictionary.indexOf('`.split('));
  const slots = ['zh', 'en', 'fr', 'ru', 'es', 'ja', 'pt', 'de', 'sr', 'ko'];
  for (const line of body.split(/\r?\n/).filter(line => line.trim())) {
    const cells = line.split('|');
    /* cells[0] is the key; the languages follow in the order of the dictionary. */
    slots.forEach((language, at) => { if (WORDS[language]) WORDS[language][cells[0]] = cells[at + 1]; });
  }
  const arabic = fs.readFileSync(path.join(__dirname, '..', '..', 'custom_frontend', 'arabic_locale.js'), 'utf8');
  for (const match of arabic.matchAll(/^    'robTeam\.([a-z_]+)': '([^'\n]+)',?$/gm)) WORDS.ar[match[1]] = match[2];
}
/* A sentence of the dictionary in a language, its placeholders filled. */
const said = (language, key, ...numbers) => WORDS[language][key].replace(/\{(\d+)\}/g, (_, at) => numbers[+at]);
const JUDGEMENTS = language => ['low', 'some_concerns', 'high', 'moderate', 'serious', 'critical', 'no_information', 'unclear']
  .map(name => said(language, 'judgement_' + name));
/* Everything the card says and names: the text of every node (hidden ones too), the attributes the
 * page translates, the options of the selects, what a field holds. */
const cardSpeech = page => page.evaluate(selector => {
  const root = document.querySelector(selector), out = [];
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if (node.nodeType === 3) { if (node.nodeValue.trim()) out.push(node.nodeValue.trim()); continue; }
    for (const name of ['title', 'aria-label', 'placeholder', 'alt', 'label']) {
      const value = node.getAttribute(name);
      if (value && value.trim()) out.push(value.trim());
    }
    if (node.tagName === 'OPTION' && node.textContent.trim()) out.push(node.textContent.trim());
    if ((node.tagName === 'INPUT' || node.tagName === 'TEXTAREA') && String(node.value || '').trim()) out.push(node.value.trim());
  }
  return out;
}, CARD);
/* What the card says in a language that it should not: a key of the review, a sentence of the
 * English dictionary (a short one as a whole, a long one anywhere) where the language has a
 * translation of its own, or Chinese (Japanese writes its characters). */
function untranslated(language, speech) {
  const found = [];
  const own = Object.keys(WORDS.en);
  for (const piece of speech) {
    if (piece.includes('robTeam.')) found.push('a key: ' + piece);
    if (language !== 'ja' && /[\u4E00-\u9FFF]/.test(piece)) found.push('Chinese: ' + piece);
    for (const key of own) {
      const english = WORDS.en[key];
      if (WORDS[language][key] === english) continue;
      if (english.length >= 12 ? piece.includes(english) : piece === english) found.push(english + ' [' + key + ']');
    }
  }
  return [...new Set(found)];
}

const results = [];
/* Every page the gate opened, in order. A check that went red reads the scene of each, and a confirm
   dialog left open by the check before is closed before the next one begins. */
const openedPages = [];

/* The scene of a page when a check went red. It tells apart the ways of "the save was clicked and
   the form did not close": the click never reached the button (no write, no status, the focus
   elsewhere), the request is on its way (a write with no answer yet, the button disabled), the
   server refused (the status line, the answer's status), a field was read as empty (the marks), and
   the test reading too early (everything as it should be, only later). */
async function sceneOf(page, writesSince, errorsSince) {
  /* Times are counted from when the page was opened. */
  const born = page.born || Date.now();
  const said = entry => [entry.at - born, entry.method, entry.path, entry.state, entry.status ?? null, entry.failure || ''];
  const net = (page.net || []).map(said);
  const scene = {
    writes: (page.writes || []).slice(writesSince).map(said),
    /* Still on their way when the check went red, then the last ones that ended. */
    pending: net.filter(entry => entry[3] === 'pending'),
    last: net.filter(entry => entry[3] !== 'pending').slice(-8),
    errors: (page.pageErrors || []).slice(errorsSince).map(text => text.split('\n').slice(0, 2).join(' | ')).slice(-4),
  };
  try {
    Object.assign(scene, await page.evaluate(() => {
      const text = id => (document.getElementById(id)?.textContent || '').trim();
      const active = document.activeElement;
      const form = document.getElementById('anTeamRobForm');
      const save = document.getElementById('anTeamRobSave');
      const dialog = document.querySelector('#rf-confirm-dialog[open]');
      return {
        form: !form ? 'none' : form.hidden ? 'closed' : 'open',
        formStatus: text('anTeamRobFormStatus'), cardStatus: text('anTeamRobStatus'), consensusStatus: text('anTeamRobConsensusStatus'),
        save: !save ? 'none' : save.disabled ? 'disabled' : 'enabled',
        focus: { id: active?.id || '', field: active?.getAttribute?.('data-an-team-field') || '', tag: active?.tagName || '' },
        invalid: [...document.querySelectorAll('#anTeamRobForm [aria-invalid="true"], #anTeamRobConsensus [aria-invalid="true"]')]
          .map(node => node.getAttribute('data-an-team-field')).filter(Boolean),
        tab: document.querySelector('#anTeamRobTabs [aria-selected="true"]')?.dataset.anTeamTab || '',
        dialog: dialog ? { title: dialog.querySelector('#rf-confirm-title')?.textContent || '', message: dialog.querySelector('#rf-confirm-message')?.textContent || '' } : null,
        /* Every other dialog that is open (the one that asks what to do with unsaved changes is not
           the confirm dialog: it is the one that blocked every click on a page that had just been
           opened), and what the page says is unsaved on it. */
        openDialogs: [...document.querySelectorAll('dialog[open]')].filter(node => node !== dialog)
          .map(node => ({ class: node.className || '', label: node.getAttribute('aria-label') || '', said: (node.textContent || '').replace(/\s+/g, ' ').slice(0, 160) })),
        unsaved: (() => {
          try {
            return { ...window.readTeamReviewDrafts?.(), any: !!window.WorkflowControls?.anyDirty?.(), settings: !!window.WorkflowControls?.settingsDirty?.(), decisions: !!window.WorkflowControls?.decisionDirty?.(),
              evidence: !!window.WorkflowEvidence?.dirty?.(), extraction: !!window.WorkflowExtraction?.dirty?.() };
          } catch (error) { return { unreadable: String(error.message || error).slice(0, 80) }; }
        })(),
      };
    }));
  } catch (error) { scene.unreachable = String(error.message || error).split('\n')[0]; }
  return scene;
}
/* A confirm dialog a red check left open is said and closed with its cancel (the answer that
   gives nothing up), so that it blocks no click of the next check. The dialog that asks what to do
   with unsaved changes of the task's workflow is not that one, and left open it blocks every click
   on its page the same way: it is said and closed the way Escape closes it (stay here). */
async function closeLeftoverDialogs() {
  for (const [at, page] of openedPages.entries()) {
    if (page.isClosed()) continue;
    const dialog = page.locator('#rf-confirm-dialog[open]');
    if (await dialog.count().catch(() => 0)) {
      const said = await dialog.evaluate(node => ({ title: node.querySelector('#rf-confirm-title')?.textContent || '',
        message: node.querySelector('#rf-confirm-message')?.textContent || '' })).catch(error => ({ unreadable: String(error.message || error).split('\n')[0] }));
      note('a confirm dialog was left open by the check before (page ' + at + '); it is closed with its cancel', said);
      await dialog.locator('.rf-confirm-actions .btn').first().click({ timeout: 5000 })
        .catch(error => note('the dialog left open could not be closed', String(error.message || error).split('\n')[0]));
    }
    const other = page.locator('dialog[open]:not(#rf-confirm-dialog)');
    if (await other.count().catch(() => 0)) {
      const said = await other.first().evaluate(node => ({ class: node.className || '', label: node.getAttribute('aria-label') || '',
        said: (node.textContent || '').replace(/\s+/g, ' ').slice(0, 160) })).catch(error => ({ unreadable: String(error.message || error).split('\n')[0] }));
      note('another dialog was left open by the check before (page ' + at + '); it is closed the way Escape closes it', said);
      await page.keyboard.press('Escape').catch(() => {});
      await other.first().waitFor({ state: 'hidden', timeout: 5000 })
        .catch(error => note('the dialog left open could not be closed', String(error.message || error).split('\n')[0]));
    }
  }
}

async function check(name, fn) {
  /* Only recover after a failure already recorded. A surprise dialog on the
     successful path must be visible to the next interaction. */
  if (results.findLast(item => item.ok !== null)?.ok === false) await closeLeftoverDialogs();
  const before = openedPages.map(page => (page.writes || []).length), errorsBefore = openedPages.map(page => (page.pageErrors || []).length);
  try {
    console.log('START', name);
    await fn();
    results.push({ name, ok: true });
    console.log('PASS', name);
  } catch (error) {
    /* The scene of every page first, then the stack: the scene is what cannot be found again later. */
    const scenes = [];
    for (const [at, page] of openedPages.entries()) {
      if (page.isClosed()) continue;
      scenes.push([at, await sceneOf(page, before[at], errorsBefore[at])]);
    }
    const scene = scenes.map(([at, value]) => 'SCENE page ' + at + ' ' + JSON.stringify(value)).join('\n');
    results.push({ name, ok: false, scene: scenes, message: scene + '\n' + String((error && error.stack) || error) });
    if (KEEP) {
      fs.mkdirSync(KEEP, { recursive: true });
      fs.appendFileSync(path.join(KEEP, 'scenes.log'), 'FAIL ' + name + '\n' + scene + '\n' + String(error.stack || error) + '\n');
    }
    console.log('FAIL', name);
    console.log(scene);
    console.log(String((error && error.stack) || error).split('\n').slice(0, 14).join('\n'));
  }
}
function note(name, value) {
  results.push({ name, ok: null, value });
  console.log('NOTE', name, JSON.stringify(value));
}

/* ---------- HTTP ---------- */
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

async function account(username) {
  /* Five registrations a minute are allowed for one address: the limit is waited out. */
  let made = { status: 0 };
  for (let attempt = 0; attempt < 4 && !(made.status >= 200 && made.status < 300); attempt += 1) {
    if (attempt) await sleep(62000);
    made = await http('/api/auth/register', { method: 'POST', body: { username, password: PASSWORD } });
  }
  assert.ok(made.status >= 200 && made.status < 300, `registering ${username}: ${made.status} ${made.text.slice(0, 200)}`);
  const me = await must('/api/auth/me', { token: made.data.token });
  return { username, token: made.data.token, userId: me.user_id };
}

/* A task with three reports whose source is active. */
async function newTask(token, label) {
  const ris = TITLES.map((title, index) => [
    'TY  - JOUR', `ID  - TEAM${index + 1}`, `TI  - ${title}`, 'AU  - Open, Author',
    `DO  - 10.9999/team-review.${index + 1}`, 'PY  - 2024', 'ER  - ', ''].join('\n')).join('\n');
  const task = await must('/api/tasks', { method: 'POST', token, body: { name: 'team-review-' + label + '-' + hex(3) } });
  const base = `/api/tasks/${task.task_id}`;
  const form = new FormData();
  form.append('file', new Blob([ris], { type: 'text/plain' }), 'team-review.ris');
  await must(base + '/import', { method: 'POST', token, body: form });
  const deadline = Date.now() + 30000;
  let articles = [];
  while (Date.now() < deadline) {
    articles = (await must(base + '/articles', { token })).articles || [];
    if (articles.length >= TITLES.length) break;
    await sleep(200);
  }
  assert.equal(articles.length, TITLES.length, 'the task must hold the synthetic reports');
  const settings = await must(base + '/workflow-settings', { token });
  const source = settings.sources.find(item => item.name === 'team-review.ris');
  await must(base + `/sources/${source.id}`, { method: 'PUT', token, body: {
    name: source.name, active: true, source_type: 'database', expected_version: settings.version } });
  return { taskId: task.task_id, base };
}

/* A team task through the product's own interfaces: the owner takes no role, ``coder`` and
 * ``adjudicator`` are invited and given their role. ``norole`` holds both grants (coder and
 * adjudicator) and no choice between them: the server derives no role from that, the team panel
 * asks the owner to choose one, and the catalog of the review refuses the account. */
async function teamTask(owner, members) {
  const task = await newTask(owner.token, 'team');
  await must(task.base + '/team-progress', { token: owner.token });
  for (const member of [members.coder, members.adjudicator, members.norole]) {
    await must(task.base + '/collaboration/invite', { method: 'POST', token: owner.token, body: { username: member.username, role: 'coder' } });
    if (member.business) {
      await must(task.base + '/collaboration/business-role/' + member.userId, { method: 'PUT', token: owner.token, body: { business_role: member.business } });
    } else {
      await must(task.base + '/collaboration/invite', { method: 'POST', token: owner.token, body: { username: member.username, role: 'reconciler' } });
    }
    await must('/api/tasks?include_archived=true', { token: member.token });
    await must(task.base + '/team-progress', { token: member.token });
  }
  return task;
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
async function shot(page, name, { whole = false } = {}) {
  const file = path.join(ARTIFACTS, name + '.png');
  await page.screenshot({ path: file, fullPage: whole });
  if (KEEP) {
    fs.mkdirSync(KEEP, { recursive: true });
    fs.copyFileSync(file, path.join(KEEP, name + '.png'));
  }
  console.log('shot', name);
}
/* Observe each registered editor from the start, including the instant the guard
 * opens. A later server response may have made an editor clean by the time a
 * failed click is reported. Do not read field contents or answer the dialog. */
function recordDraftState() {
  const drafts = new Map();
  const states = () => Object.fromEntries([...drafts].map(([name, handlers]) => {
    try { return [name, !!handlers.dirty?.()]; } catch (_) { return [name, 'unavailable']; }
  }));
  let lastGuard = null;
  window.readTeamReviewDrafts = () => ({registered: states(), lastGuard});
  Object.defineProperty(window, 'WorkflowControls', { configurable: true, set(controls) {
    Object.defineProperty(window, 'WorkflowControls', {configurable: true, enumerable: true, writable: true, value: controls});
    Object.defineProperty(controls, 'registerDraft', {configurable: true, set(register) {
      Object.defineProperty(controls, 'registerDraft', {configurable: true, enumerable: true, writable: true,
        value(name, handlers) {
          const remove = register.call(this, name, handlers);
          drafts.set(name, handlers);
          return () => {
            if (drafts.get(name) === handlers) drafts.delete(name);
            return remove();
          };
        }});
    }});
  }});
  const show = HTMLDialogElement.prototype.showModal;
  HTMLDialogElement.prototype.showModal = function (...args) {
    const result = show.apply(this, args);
    if (this.classList.contains('wf-dirty-dialog')) {
      lastGuard = {registered: states(), stack: new Error().stack?.split('\n').slice(1, 10)};
    }
    return result;
  };
}

/* ``beforeGoto`` gets the context before the page is opened: the test can change what a route
 * answers on the way. */
async function open(browser, token, { language = null, width = 1440, height = 1000, beforeGoto = null } = {}) {
  const context = await browser.newContext({ viewport: { width, height } });
  const page = await context.newPage();
  page.pageErrors = [];
  page.requests = [];
  /* The place of a script error is kept with its message: an error that comes once in a few runs
   * cannot be found again from its message alone. */
  page.on('pageerror', error => page.pageErrors.push(String(error.stack || error.message).trim()));
  page.on('request', request => page.requests.push(new URL(request.url()).pathname));
  /* Every write the page sends (anything but a GET) with what came back: the scene of a red check
     tells a request still on its way (status null) from one the server refused (its status). */
  page.writes = [];
  /* Every request to the API with when it went and how it ended: the scene of a red check lists the
     ones still on their way (a save that was asked for and never answered) after the last ones that
     ended. The stream of the events pushed by the server is on its way for as long as the page lives. */
  page.net = [];
  page.netOf = new Map();
  page.born = Date.now();
  const netOf = request => {
    let entry = page.netOf.get(request);
    if (!entry) {
      const url = new URL(request.url());
      entry = { at: Date.now(), method: request.method(), path: url.pathname.replace(/^.*\/api\//, '/api/'), state: 'pending' };
      page.net.push(entry);
      page.netOf.set(request, entry);
    }
    return entry;
  };
  page.on('request', request => {
    const url = new URL(request.url());
    if (!url.pathname.includes('/api/') || request.resourceType() === 'eventsource') return;
    const entry = netOf(request);
    if (request.method() !== 'GET') page.writes.push(entry);
  });
  page.on('requestfinished', request => { const entry = page.netOf.get(request); if (entry) entry.state = 'finished'; });
  page.on('requestfailed', request => {
    const entry = page.netOf.get(request);
    if (entry) { entry.state = 'failed'; entry.failure = String(request.failure()?.errorText || '').slice(0, 80); }
  });
  page.on('response', response => { const entry = page.netOf.get(response.request()); if (entry) entry.status = response.status(); });
  openedPages.push(page);
  await page.addInitScript(recordDraftState);
  if (language) await page.addInitScript(code => localStorage.setItem('rf_lang', code), language);
  await page.addInitScript(value => sessionStorage.setItem('rf_token', value), token);
  if (beforeGoto) await beforeGoto(context);
  await page.goto(SERVER + '/#workspace/home');
  await page.waitForFunction(() => typeof S !== 'undefined' && typeof loadTasks === 'function', null, { timeout: 25000 });
  await waitFor(page, () => !!S.user && Array.isArray(S.tasks), 'the session is loaded');
  return page;
}
async function pickTheTask(page, task) {
  /* After a reload of the page the session may not be in yet (the page's own pick reads the account). */
  await waitFor(page, () => typeof S !== 'undefined' && !!S.user, 'the session is loaded');
  await page.evaluate(async id => {
    for (let attempt = 0; attempt < 3 && !(S.tasks || []).some(item => item.task_id === id); attempt += 1) await loadTasks();
    await pickTask(id, { silent: true });
  }, task.taskId);
  await page.waitForFunction(id => typeof S !== 'undefined' && !!S.task && S.task.task_id === id, task.taskId, { timeout: 25000 });
  await page.waitForTimeout(600);
}
/* What the page learned about the task on screen; waits for the server's word. */
async function learned(page) {
  await waitFor(page, () => !!window.AnalysisRobShared && window.AnalysisRobShared.teamTask() != null,
    'the page knows whether this is a team task');
  return page.evaluate(() => ({ team: window.AnalysisRobShared.teamTask(), on: window.AnalysisRobShared.isOn(),
    entry: window.AnalysisRobShared.teamEntry() }));
}
/* The coding page with the appraisal workspace open on the first report of the task (the way the
 * page opens it from the coding queue). Returns the keys of the reports. */
async function appraisalWorkspace(page, task, token) {
  const keys = (await must(task.base + '/articles', { token })).articles;
  await page.evaluate(key => go('bench'), keys[0].zotero_key);
  await waitFor(page, () => S.page === 'bench' && !document.getElementById('cbForms').hidden, 'the coding page is shown');
  await page.evaluate(article => {
    window.AppraisalWorkspace.setArticle(article, 'personal');
    return window.AppraisalWorkspace.open();
  }, keys[0]);
  await waitFor(page, () => !!document.querySelector('#rfAppraisal [data-appraisal-focus="tool"]'), 'the appraisal workspace is drawn');
}
/* Opens a route of the analysis page the way the menus do, and waits for the page. */
async function go(page, route, { address = null } = {}) {
  if (address) await page.goto(SERVER + '/' + address);
  else {
    /* A guard can block navigation for an answer forever. Time out here so
       check() can record the dialog before the outer process limit. */
    let timer;
    try {
      await Promise.race([
        page.evaluate(where => window.RFWorkspaceShell.navigate(where), route),
        new Promise((_, reject) => { timer = setTimeout(() => reject(new Error('Waiting for the workspace to open')), 25000); })
      ]);
    } finally { clearTimeout(timer); }
  }
  await waitFor(page, () => {
    const node = document.querySelector('#appMain section.page[data-p="analysis"]');
    return !!(node && node.classList.contains('on')) && S.page === 'analysis';
  }, 'the analysis page is shown');
  await page.waitForTimeout(400);
}
const shown = (page, selector) => page.locator(selector).isVisible();
const hashIs = (page, tool) => page.evaluate(() => location.hash).then(hash => hash === '#workspace/analysis/data/' + tool);
/* Opens the review and waits for its card; returns what it shows. */
async function review(page) {
  await go(page, { page: 'analysis', group: 'data', tool: 'team-rob' });
  await waitFor(page, selector => {
    const node = document.querySelector(selector);
    return !!(node && !node.classList.contains('an-view-hidden'));
  }, 'the card of the review is shown', { arg: CARD });
  await waitFor(page, selector => {
    const banner = document.querySelector(selector);
    return !!(banner && !banner.hidden && banner.textContent);
  }, 'the card says who the one who asks is', { arg: BANNER });
  return page.evaluate(([banner, tabs]) => ({
    banner: document.querySelector(banner).textContent,
    tabs: [...document.querySelectorAll(tabs)].map(tab => tab.textContent),
    role: window.AnalysisRobShared.role(),
    status: document.getElementById('anTeamRobStatus').textContent,
    panelHidden: document.getElementById('anTeamRobPanel').hidden,
    hash: location.hash,
  }), [BANNER, TABS]);
}
async function catalog(page) {
  await go(page, { page: 'analysis' });
  await page.locator('#anMethodCatalog').waitFor({ state: 'visible', timeout: 8000 });
  await page.waitForTimeout(300);
  return page.evaluate(() => ({
    count: document.getElementById('anCatalogCount').textContent,
    offered: window.RFNavigation.offered(window.RFNavigation.tools).length,
    tools: window.RFNavigation.tools.length,
  }));
}
/* Waits until the card is settled: it says the role the server gave to the one who asks (words in
 * the banner are not enough: the card is drawn again once its own role is known, and in between the
 * banner is empty for a moment), and the analysis page finished loading its core data (when they
 * arrive the card is drawn once more, so what was read before may be on its way out). */
/* Waits until the card says the role the server gave to the one who asks. */
const roleIs = (page, role) => waitFor(page, role => window.AnalysisRobShared.role() === role, 'the role the server gave', { arg: role });
/* Waits until no request of the card is on its way and none went out in the last 300 ms: the answer
 * of a request on its way draws the card again, and what a click aims at just then is replaced under
 * it (the first action on a card that was just opened met that once). It waits as long as it is told
 * to and returns without a word if the requests keep coming: a card that does not settle is caught
 * by the check that follows, with its scene. */
async function quiet(page, limit = 15000) {
  const routes = /\/(risk-of-bias\/v2\/shared|team-progress|collaboration\/business-role)/;
  const deadline = Date.now() + limit;
  while (Date.now() < deadline) {
    const mine = (page.net || []).filter(item => routes.test(item.path));
    const pending = mine.some(item => item.state === 'pending');
    const last = mine.reduce((at, item) => Math.max(at, item.at), 0);
    if (!pending && Date.now() - last >= 300) return;
    await page.waitForTimeout(100);
  }
}
async function settled(page, role) {
  await roleIs(page, role);
  await waitFor(page, () => document.getElementById('anLoadStatus')?.hidden === true
    && document.querySelector('.page[data-p="analysis"]')?.getAttribute('aria-busy') !== 'true',
    'the analysis page finished loading its core data');
  await roleIs(page, role);
  await quiet(page);
}
async function closePages(pages) {
  for (const opened of pages) await opened.context().close().catch(() => {});
}
/* What the page was answered, as the network panel of the browser shows it: method, route, status
 * and the text of the answer. By default the routes of the review only; with every: true every
 * route under /api/ except the stream of events (a stream has no end to read up to; what it
 * pushes is caught by the page itself, see recordPushes). settle() waits until every answer sent
 * was read. */
function watchAnswers(page, { every = false } = {}) {
  const answers = [], pending = new Set();
  page.on('response', response => {
    const route = new URL(response.url()).pathname;
    if (every) {
      if (!route.includes('/api/') || String(response.headers()['content-type'] || '').includes('text/event-stream')) return;
    } else if (!route.includes('/risk-of-bias/v2/shared')) return;
    const job = (async () => {
      let text;
      try { text = await response.text(); } catch (error) { text = 'not read: ' + error.message; }
      answers.push({ method: response.request().method(), route, status: response.status(), text });
    })();
    pending.add(job);
    job.finally(() => pending.delete(job));
  });
  /* Waits until every answer sent was read, but no longer than ten seconds: an answer that never
   * ends must not hold the gate until it counts as hung. */
  return { answers, settle: async () => {
    const deadline = Date.now() + 10000;
    while (pending.size && Date.now() < deadline) await Promise.race([Promise.all([...pending]), sleep(500)]);
  } };
}
/* Before the page is opened: every event the server pushes to it is kept as it arrives. The page
 * listens for its events by their type, so every type it listens for is listened for here too. */
function recordPushes(context) {
  return context.addInitScript(() => {
    const Source = window.EventSource;
    window.__pushes = [];
    window.EventSource = class extends Source {
      addEventListener(type, ...rest) {
        super.addEventListener(type, event => { window.__pushes.push({ type, data: String(event.data ?? '') }); });
        return super.addEventListener(type, ...rest);
      }
    };
  });
}
/* Is a word anywhere on the page: in its markup, in what its fields hold, in what its select
 * controls show as chosen, in what the browser storage of this tab keeps and in what this origin
 * keeps in its local storage. */
const wordOnPage = (page, word) => page.evaluate(word => ({
  markup: document.documentElement.innerHTML.includes(word),
  fields: [...document.querySelectorAll('input, textarea')].some(node => String(node.value || '').includes(word)),
  picks: [...document.querySelectorAll('select')].some(node => [node.value, node.options[node.selectedIndex]?.text || ''].some(text => String(text).includes(word))),
  storage: Object.keys(sessionStorage).some(key => String(sessionStorage.getItem(key) || '').includes(word)),
  local: Object.keys(localStorage).some(key => String(localStorage.getItem(key) || '').includes(word)),
}), word);
/* A word that is nowhere on a page, as wordOnPage tells it. */
const NOWHERE = { markup: false, fields: false, picks: false, storage: false, local: false };

/* ---------- the checks ---------- */
async function main() {
  const browser = await chromium.launch();
  const run = '-' + hex(3);
  const owner = await account('team-owner' + run);
  const coder = Object.assign(await account('team-coder' + run), { business: 'coder' });
  const adjudicator = Object.assign(await account('team-adjudicator' + run), { business: 'reconciler' });
  const norole = await account('team-norole' + run);
  const team = await teamTask(owner, { coder, adjudicator, norole });
  const solo = await newTask(owner.token, 'solo');
  const pages = [];

  try {
    if (OFF) {
      let page;
      await check('with the switch off nothing of the review is offered on a team task, and its address leads to the personal tool', async () => {
        const runtime = await must('/api/runtime', { token: coder.token });
        assert.equal(runtime.team_rob_page, false);
        page = await open(browser, coder.token);
        pages.push(page);
        await pickTheTask(page, team);
        const word = await learned(page);
        note('what the page knows with the switch off', word);
        assert.equal(word.on, false);
        assert.equal(word.entry, false);
        const list = await catalog(page);
        assert.equal(await shown(page, ITEM), false, 'the review is not listed');
        assert.equal(list.count, `共 ${list.tools - 1} 个方法入口`);
        assert.equal(await page.locator('.an-jump [data-an-tool="team-rob"]').first().isVisible(), false, 'not in the list on the side');
        await go(page, { page: 'analysis', group: 'data', tool: 'team-rob' });
        assert.equal(await shown(page, PERSONAL), true, 'the personal tool is shown');
        assert.equal(await shown(page, CARD), false, 'the review is not shown');
        assert.equal(await hashIs(page, 'risk-of-bias'), true, 'the address in the window leads to the personal tool');
        assert.equal(await shown(page, '#anRobTeamNotice'), false, 'no notice on the personal tool');
        assert.equal(page.requests.filter(url => url.includes('/risk-of-bias/v2/shared/')).length, 0, 'nothing is asked of the review');
        await shot(page, 'team-rob-switch-off-personal-tool');
      });
      await check('no script error on the way', async () => {
        assert.deepEqual(page.pageErrors, [], page.pageErrors.join('\n'));
      });
    } else {

    let page;
    await check('a task that is not a team task does not list the review, does not count it, and the address of the review leads to the personal tool', async () => {
      const runtime = await must('/api/runtime', { token: owner.token });
      assert.equal(runtime.team_rob_page, true, 'the server reports the switch');
      page = await open(browser, owner.token);
      pages.push(page);
      await pickTheTask(page, solo);
      const word = await learned(page);
      note('what the page knows about the task that is not a team task', word);
      assert.deepEqual(word, { team: false, on: true, entry: false });
      const list = await catalog(page);
      assert.equal(list.offered, list.tools - 1, 'the review is not among the tools offered');
      assert.equal(list.count, `共 ${list.tools - 1} 个方法入口`);
      assert.equal(await shown(page, ITEM), false, 'the review is not listed');
      assert.equal(await page.locator('.an-jump [data-an-tool="team-rob"]').first().isVisible(), false, 'not in the list on the side');
      await shot(page, 'team-rob-1-solo-catalog');
      await go(page, { page: 'analysis', group: 'data', tool: 'team-rob' });
      assert.equal(await shown(page, PERSONAL), true, 'the personal tool is shown');
      assert.equal(await shown(page, CARD), false, 'the review is not shown');
      assert.equal(await hashIs(page, 'risk-of-bias'), true, 'the address in the window leads to the personal tool');
      assert.equal(await shown(page, '#anRobTeamNotice'), false, 'no notice on the personal tool');
      /* The sensitivity analysis of the personal tool is a tool of its own in the analysis page. */
      await go(page, { page: 'analysis', group: 'sensitivity', tool: 'risk-exclusion' });
      assert.equal(await shown(page, '#anRobSensitivityPanel'), true, 'the sensitivity analysis is shown');
      assert.equal(await shown(page, '#anRobTeamSensitivityNote'), false, 'no sentence in the sensitivity analysis');
      assert.equal(await shown(page, '#anRobTeamNotice'), false, 'no notice above it either');
      assert.equal(page.requests.filter(url => url.includes('/risk-of-bias/v2/shared/')).length, 0, 'nothing is asked of the review');
      await shot(page, 'team-rob-2-solo-address-leads-to-personal');
    });
    await check('a link to the review typed into the window of a task that is not a team task lands on the personal tool', async () => {
      await go(page, null, { address: '#workspace/analysis/data/team-rob' });
      await waitFor(page, selector => !document.querySelector(selector).classList.contains('an-view-hidden'),
        'the personal tool is shown', { arg: PERSONAL });
      assert.equal(await hashIs(page, 'risk-of-bias'), true, 'the address in the window follows');
      assert.equal(await shown(page, CARD), false);
    });
    await check('the step of the home page opens the personal tool on a task that is not a team task', async () => {
      await page.evaluate(() => go('home'));
      await page.locator('.page[data-p="home"] .steps .step').nth(8).click();
      await waitFor(page, selector => !document.querySelector(selector).classList.contains('an-view-hidden'),
        'the personal tool is shown', { arg: PERSONAL });
      assert.equal(await shown(page, CARD), false);
    });
    await check('the appraisal workspace of a task that is not a team task has no button of the review', async () => {
      await appraisalWorkspace(page, solo, owner.token);
      assert.equal(await page.locator('#rfAppraisal button', { hasText: SENTENCES.zh.go }).count(), 0);
      await shot(page, 'team-rob-2b-solo-appraisal-workspace');
      await page.evaluate(() => go('analysis'));
    });

    let coderPage;
    await check('the coder of a team task: the review is listed right after the personal tool, the banner of a coder, one tab', async () => {
      coderPage = await open(browser, coder.token);
      pages.push(coderPage);
      await pickTheTask(coderPage, team);
      const word = await learned(coderPage);
      note('what the page knows about the team task', word);
      assert.deepEqual(word, { team: true, on: true, entry: true });
      const list = await catalog(coderPage);
      assert.equal(list.offered, list.tools);
      assert.equal(list.count, `共 ${list.tools} 个方法入口`);
      assert.equal(await shown(coderPage, ITEM), true, 'the review is listed');
      const order = await coderPage.evaluate(() => [...document.querySelectorAll('#anMethodCatalog [data-catalog-tool]')]
        .filter(item => !item.hidden).map(item => item.textContent.trim()));
      assert.deepEqual(order.slice(0, 4), ['研究与报告', '研究特征', '偏倚风险评价', SENTENCES.zh.name], 'right after the personal tool');
      await shot(coderPage, 'team-rob-3-team-catalog');
      await coderPage.locator(ITEM + ' a').click();
      const seen = await review(coderPage);
      note('the coder sees', seen);
      assert.equal(seen.banner, SENTENCES.zh.coder);
      assert.deepEqual(seen.tabs, [SENTENCES.zh.mine]);
      assert.equal(seen.role, 'coder');
      assert.equal(seen.hash, '#workspace/analysis/data/team-rob');
      await shot(coderPage, 'team-rob-4-coder-wide');
      await coderPage.setViewportSize({ width: 700, height: 900 });
      await coderPage.waitForTimeout(400);
      assert.equal(await shown(coderPage, BANNER), true);
      await shot(coderPage, 'team-rob-5-coder-narrow');
      await coderPage.setViewportSize({ width: 1440, height: 1000 });
    });
    await check('the personal tool of a team task says on top that its records are personal, and its button opens the review', async () => {
      await go(coderPage, { page: 'analysis', group: 'data', tool: 'risk-of-bias' });
      assert.equal(await shown(coderPage, PERSONAL), true);
      const notice = coderPage.locator('#anRobTeamNotice');
      assert.equal(await notice.isVisible(), true, 'the notice is on the personal tool');
      assert.equal(await notice.locator('span').textContent(), SENTENCES.zh.notice);
      const first = await coderPage.evaluate(() => {
        const card = document.getElementById('anJumpRob');
        return [...card.children].indexOf(document.getElementById('anRobTeamNotice'));
      });
      assert.equal(first, 1, 'right after the heading of the card');
      await shot(coderPage, 'team-rob-6-personal-tool-notice');
      /* The sensitivity analysis of the personal tool is a tool of its own in the analysis page. */
      await go(coderPage, { page: 'analysis', group: 'sensitivity', tool: 'risk-exclusion' });
      assert.equal(await shown(coderPage, '#anRobSensitivityPanel'), true, 'the sensitivity analysis is shown');
      assert.equal(await shown(coderPage, '#anRobTeamSensitivityNote'), true, 'the sentence of the sensitivity analysis');
      assert.equal(await coderPage.locator('#anRobTeamSensitivityNote').textContent(), SENTENCES.zh.sensitivity);
      await shot(coderPage, 'team-rob-6b-sensitivity-sentence');
      await go(coderPage, { page: 'analysis', group: 'data', tool: 'risk-of-bias' });
      assert.equal(await shown(coderPage, PERSONAL), true);
      await coderPage.locator('#anRobTeamOpen').click();
      await waitFor(coderPage, selector => !document.querySelector(selector).classList.contains('an-view-hidden'),
        'the review is shown', { arg: CARD });
      assert.equal(await hashIs(coderPage, 'team-rob'), true);
    });
    await check('the coder sees no tab of the adjudicator and the page asks the catalog of the review once it is on screen', async () => {
      const again = await review(coderPage);
      assert.deepEqual(again.tabs, [SENTENCES.zh.mine], 'one tab, the coder\'s own');
      const asked = coderPage.requests.filter(url => url.endsWith('/analysis/risk-of-bias/v2/shared/catalog')).length;
      assert.ok(asked >= 1, 'the catalog of the review was asked');
      assert.equal(await coderPage.locator(TABS).count(), 1);
    });

    let adjudicatorPage;
    await check('the adjudicator of the team sees the banner of an adjudicator and six tabs', async () => {
      adjudicatorPage = await open(browser, adjudicator.token);
      pages.push(adjudicatorPage);
      await pickTheTask(adjudicatorPage, team);
      await learned(adjudicatorPage);
      const seen = await review(adjudicatorPage);
      note('the adjudicator sees', seen);
      assert.equal(seen.banner, SENTENCES.zh.adjudicator);
      assert.deepEqual(seen.tabs, SENTENCES.zh.view);
      assert.equal(seen.role, 'reconciler');
      assert.equal(await shown(adjudicatorPage, '#anTeamRobOwnerHint'), false);
      await shot(adjudicatorPage, 'team-rob-7-adjudicator-wide');
    });

    let ownerPage;
    await check('the owner without a role sees the banner of the owner and six tabs, and the banner of the adjudicator once the owner takes that role', async () => {
      ownerPage = await open(browser, owner.token);
      pages.push(ownerPage);
      await pickTheTask(ownerPage, team);
      await learned(ownerPage);
      const seen = await review(ownerPage);
      note('the owner without a role sees', seen);
      assert.equal(seen.banner, SENTENCES.zh.owner);
      assert.deepEqual(seen.tabs, SENTENCES.zh.view, 'no tab of the owner\'s own assessments without the role');
      assert.equal(seen.role, 'owner');
      await shot(ownerPage, 'team-rob-8-owner-wide');
      await must(team.base + '/collaboration/business-role/' + owner.userId, { method: 'PUT', token: owner.token, body: { business_role: 'reconciler' } });
      /* The page is opened again, as the owner would after changing the role in another window. */
      await ownerPage.context().close();
      ownerPage = await open(browser, owner.token);
      pages.push(ownerPage);
      await pickTheTask(ownerPage, team);
      await learned(ownerPage);
      const after = await review(ownerPage);
      note('the owner with the role of the adjudicator sees', after);
      assert.equal(after.banner, SENTENCES.zh.adjudicator);
      assert.equal(after.role, 'reconciler');
    });

    let norolePage;
    await check('a member with no role is told so and has no tab', async () => {
      norolePage = await open(browser, norole.token);
      pages.push(norolePage);
      await pickTheTask(norolePage, team);
      await learned(norolePage);
      const seen = await review(norolePage);
      note('the member with no role sees', seen);
      assert.equal(seen.banner, SENTENCES.zh.noRole);
      assert.deepEqual(seen.tabs, []);
      assert.equal(seen.role, 'none');
      assert.equal(seen.panelHidden, true);
      await shot(norolePage, 'team-rob-9-no-role');
    });

    await check('the appraisal workspace of a team task has the button of the review, next to the way to the personal tool', async () => {
      await appraisalWorkspace(coderPage, team, coder.token);
      const button = coderPage.locator('#rfAppraisal button', { hasText: SENTENCES.zh.go });
      assert.equal(await button.count(), 1, 'one button of the review');
      assert.equal(await button.isVisible(), true);
      const order = await coderPage.evaluate(([text, legacyText]) => {
        const buttons = [...document.querySelectorAll('#rfAppraisal button')];
        const legacy = buttons.findIndex(node => node.textContent.trim() === legacyText);
        const teamButton = buttons.findIndex(node => node.textContent.trim() === text);
        return { legacy, teamButton };
      }, [SENTENCES.zh.go, SENTENCES.zh.legacy]);
      note('where the button sits', order);
      assert.ok(order.legacy >= 0 && order.teamButton === order.legacy + 1, 'right after the way to the personal tool');
      await button.click();
      await waitFor(coderPage, selector => !document.querySelector(selector).classList.contains('an-view-hidden'),
        'the review is shown', { arg: CARD });
      assert.equal(await hashIs(coderPage, 'team-rob'), true);
    });

    // Release finished browser contexts between scenarios. Keep page objects for the final error check.
    await closePages(pages.filter(p => !p.isClosed() && p !== adjudicatorPage));

    /* ---- the coder writes assessments (the list of the coder's own, the form, the draft, the mark
     * of an older version of the result, one assessment per result scope and tool) ---- */
    const RECORDS = '/analysis/risk-of-bias/v2/shared';
    const field = name => `[data-an-team-field="${name}"]`;
    const listRows = page => page.evaluate(() => [...document.querySelectorAll('#anTeamRobMine tbody tr')]
      .map(row => [...row.querySelectorAll('td')].slice(0, 3).map(cell => cell.textContent.trim())));
    /* The saves the page sends to the records of the review, in order. */
    const sentWrites = page => {
      const sent = [];
      page.on('request', request => {
        if (request.method() !== 'GET' && new URL(request.url()).pathname.includes(RECORDS)) sent.push(request.method());
      });
      return sent;
    };
    async function confirmDialog(page) {
      await page.locator('#rf-confirm-dialog .b-exc').waitFor({ state: 'visible', timeout: 8000 });
      await page.locator('#rf-confirm-dialog .b-exc').click();
    }
    const DOMAINS = ['randomization process', 'deviations from intended interventions', 'missing outcome data', 'measurement of outcome', 'selection of reported result'];
    async function fillJudgements(page) {
      for (const key of DOMAINS) {
        await page.locator(field('domain:' + key)).selectOption('low');
        await page.locator(field('rationale:' + key)).fill('Allocation was concealed and matched between the arms.');
      }
      await page.locator(field('overall')).selectOption('low');
      await page.locator(field('overall_rationale')).fill('No domain raises a concern.');
    }
    const openFormOfRow = async (page, action) => {
      await page.locator('#anTeamRobAct-0-' + action).click();
      await waitFor(page, () => !document.getElementById('anTeamRobForm').hidden, 'the form of the assessment');
    };
    /* A real attempt to leave, with the user's answer. The guard controls navigation.
       A clean form must not put up this dialog at other steps of the gate. */
    const checkLeaveGuard = async (page, name, shotName, discard = false) => {
      const input = page.locator(field(name));
      const text = await input.inputValue();
      const dialog = page.locator('dialog.wf-dirty-dialog[open]');
      assert.equal(await dialog.count(), 0, 'there was no dialog before the navigation');
      const leaving = page.evaluate(() => window.RFWorkspaceShell.navigate({ page: 'home' }));
      await dialog.waitFor({ state: 'visible', timeout: 8000 });
      await shot(page, shotName);
      await dialog.locator('button').nth(discard ? 1 : 2).click();
      await leaving;
      assert.equal(await dialog.count(), 0);
      if (discard) {
        assert.equal(await page.evaluate(() => S.page), 'home');
        assert.equal(await page.evaluate(() => Object.keys(sessionStorage).some(key => key.startsWith('rf_team_rob_draft:'))), false);
      } else {
        assert.equal(await hashIs(page, 'team-rob'), true);
        assert.equal(await input.inputValue(), text, 'staying gives up nothing');
      }
    };
    /* The page is reloaded and the review opened again, as the coder would after a while. */
    const openAgain = async (page, task) => {
      await page.reload();
      await page.waitForFunction(() => typeof S !== 'undefined' && typeof loadTasks === 'function', null, { timeout: 25000 });
      await waitFor(page, () => !!S.user && Array.isArray(S.tasks), 'the session is loaded');
      await pickTheTask(page, task);
      await learned(page);
      /* A reload can restore the deep link and the draft itself. Do not ask to leave it
         for the very same tool. If the page did not restore the route, open it once. */
      if (!await page.evaluate(() => S.page === 'analysis' && window.RFAnalysisWorkspace?.currentRoute()?.tool === 'team-rob')) await review(page);
    };
    /* Two studies with one result each in one result scope, made through the API as the owner: the
     * catalog of the review reads the owner's library, so these are what a coder may assess. */
    async function reviewResults(task, token) {
      const keys = (await must(task.base + '/articles', { token })).articles.map(article => article.zotero_key);
      const studies = (await must(task.base + '/analysis/studies', { token })).studies;
      for (const [id, label, at] of [['TR-S1', 'River study', 0], ['TR-S2', 'Mountain study', 1]]) {
        if (!studies.some(study => study.id === id)) {
          await must(task.base + '/analysis/studies', { method: 'POST', token, body: { id, label, reports: [keys[at]] } });
        }
      }
      const effect = (study, at, estimate) => ({ study_id: study, comparison: 'Treatment vs control', outcome: 'Mortality', timepoint: '12 months',
        measure: 'MD', estimate, se: 0.2, source_key: keys[at], effect_direction: 'first_vs_second' });
      for (const [study, at, estimate] of [['TR-S1', 0, 1.0], ['TR-S2', 1, 1.5]]) await must(task.base + '/analysis/effects', { method: 'POST', token, body: effect(study, at, estimate) });
      return { keys, effect };
    }

    let mine, seeded;
    await check('the coder sees the list of the coder\'s own assessments: the result scope, every study of it, and the form of a new assessment', async () => {
      seeded = await reviewResults(team, owner.token);
      mine = await open(browser, coder.token);
      pages.push(mine);
      await pickTheTask(mine, team);
      await learned(mine);
      await review(mine);
      await waitFor(mine, () => document.querySelectorAll('#anTeamRobMine tbody tr').length >= 2, 'the list of the coder\'s own assessments');
      assert.deepEqual(await mine.evaluate(() => [...document.querySelectorAll('#anTeamRobMine th')].map(cell => cell.textContent)), ['研究', '评价工具', '状态', '操作']);
      assert.deepEqual(await listRows(mine), [['River study', '—', '未评'], ['Mountain study', '—', '未评']]);
      assert.equal(await mine.locator('#anTeamRobScope option:checked').textContent(), 'Treatment vs control · Mortality · 12 months');
      await shot(mine, 'team-rob-13-mine-list');
      await openFormOfRow(mine, 'start');
      assert.equal(await mine.locator(field('study')).inputValue(), 'TR-S1', 'the study of the row is chosen');
      assert.equal(await mine.evaluate(() => document.activeElement === document.querySelector('[data-an-team-field="study"]')), true, 'the focus falls on the first field');
      assert.equal(await mine.locator(field('source')).inputValue(), seeded.keys[0], 'the one report of the study is cited');
      assert.equal(await mine.locator('#anTeamRobForm input[type="checkbox"]').first().isChecked(), true, 'the result is linked at its current version');
      assert.match(await mine.locator(field('links')).textContent(), /结果 \d+（当前版本：第 1 版） · MD · River study/);
      await shot(mine, 'team-rob-14-mine-form-new');
    });

    await check('what is left empty is marked red and nothing is sent; filled in, the assessment is saved and listed as revision 1', async () => {
      const sent = sentWrites(mine);
      await mine.locator('#anTeamRobSave').click();
      await waitFor(mine, () => document.querySelector('[data-an-team-field="tool"]').getAttribute('aria-invalid') === 'true', 'the tool is marked');
      assert.equal(await mine.locator('#anTeamRobFormStatus').textContent(), '请填写：评估工具和版本');
      assert.equal(await mine.evaluate(() => document.activeElement === document.querySelector('[data-an-team-field="tool"]')), true, 'the focus is on the field that is wrong');
      await mine.locator(field('tool')).selectOption({ label: 'RoB 2 · 2019-08-22 · 分配效应' });
      await mine.locator('#anTeamRobSave').click();
      await waitFor(mine, () => document.querySelectorAll('#anTeamRobForm [aria-invalid="true"]').length >= 12, 'every empty judgement is marked');
      assert.equal(await mine.locator('#anTeamRobForm [aria-invalid="true"]').count(), 12, 'five domains, five rationales, the overall judgement and its basis');
      assert.equal(await mine.evaluate(() => document.activeElement === document.querySelector('[data-an-team-field="domain:randomization process"]')), true,
        'the focus jumps to the first field that is wrong');
      const said = await mine.locator('#anTeamRobFormStatus').textContent();
      note('what is said about the first empty field', said);
      assert.match(said, /^请选择「.+」的判定。$/);
      await shot(mine, 'team-rob-15-mine-form-red');
      await fillJudgements(mine);
      await mine.locator(field('locator')).fill('Table 2, page 5');
      await mine.locator('#anTeamRobSave').click();
      await waitFor(mine, () => document.getElementById('anTeamRobForm').hidden && document.querySelector('#anTeamRobMine tbody tr .an-team-rob-state').textContent === '第 1 版', 'the assessment is saved and listed');
      assert.deepEqual(sent, ['POST'], 'one request, and none while a field was empty');
      assert.deepEqual(await listRows(mine), [['River study', 'RoB 2 · 2019-08-22 · 分配效应', '第 1 版'], ['Mountain study', '—', '未评']]);
      assert.equal(await mine.locator('#anTeamRobMineStatus').textContent(), '评估已保存；可在下方核对已存内容。');
      const own = await must(team.base + RECORDS, { token: coder.token });
      note('what the list of the records answers the coder', own.records.map(row => [row.revision, row.reviewer_id, row.framework, row.result_links.length]));
      assert.equal(own.records.length, 1);
      assert.equal(own.records[0].revision, 1);
      assert.equal(own.records[0].reviewer_id, coder.username);
      assert.equal(typeof own.records[0].result_links[0].effect_version_id, 'string', 'the version of a link is text, as the contract asks');
      assert.equal(own.records[0].source.locator, 'Table 2, page 5');
      await shot(mine, 'team-rob-16-mine-list-saved');
    });

    await check('the coder revises it from the list: the form comes filled, the change is saved as revision 2, and the adjudicator\'s account is answered revision 2', async () => {
      const sent = sentWrites(mine);
      await openFormOfRow(mine, 'edit');
      assert.equal(await mine.locator(field('study')).count(), 0, 'the study is no field of a revision');
      assert.match(await mine.locator('#anTeamRobForm').textContent(), /研究: River study/);
      assert.equal(await mine.locator(field('rationale:randomization process')).inputValue(), 'Allocation was concealed and matched between the arms.');
      await mine.locator(field('rationale:deviations from intended interventions')).fill('Revised after a second look at the protocol.');
      await mine.locator('#anTeamRobSave').click();
      await waitFor(mine, () => document.getElementById('anTeamRobForm').hidden && document.querySelector('#anTeamRobMine tbody tr .an-team-rob-state').textContent === '第 2 版', 'the revision is listed');
      assert.deepEqual(sent, ['PATCH'], 'a revision, not another assessment');
      await shot(mine, 'team-rob-17-mine-list-revised');
      const seen = await must(team.base + RECORDS, { token: adjudicator.token });
      note('what the list of the records answers the adjudicator', seen.records.map(row => [row.revision, row.reviewer_id, row.domains['deviations from intended interventions'].rationale]));
      assert.equal(seen.records.length, 1);
      assert.equal(seen.records[0].revision, 2);
      assert.equal(seen.records[0].reviewer_id, coder.username);
      assert.equal(seen.records[0].domains['deviations from intended interventions'].rationale, 'Revised after a second look at the protocol.');
    });

    await check('one assessment per person per result scope and tool: the form says so and sends nothing', async () => {
      const sent = sentWrites(mine);
      await mine.locator('#anTeamRobNew').click();
      await waitFor(mine, () => !document.getElementById('anTeamRobForm').hidden, 'the form of a new assessment');
      await mine.locator(field('study')).selectOption({ label: 'River study' });
      await mine.locator(field('tool')).selectOption({ label: 'RoB 2 · 2019-08-22 · 分配效应' });
      await mine.locator('#anTeamRobAct-0-clash').waitFor({ state: 'visible', timeout: 8000 });
      assert.match(await mine.locator('#anTeamRobAct-0-clash').evaluate(button => button.parentElement.textContent), /^您已在此范围内使用该工具完成过一份评估。如需更改，请点击「修改」。/);
      await fillJudgements(mine);
      await mine.locator('#anTeamRobSave').click();
      await waitFor(mine, () => document.getElementById('anTeamRobFormStatus').textContent.includes('完成过一份评估'), 'the form says the assessment is there');
      assert.deepEqual(sent, [], 'no second assessment is sent');
      assert.equal(await mine.locator(field('tool')).getAttribute('aria-invalid'), 'true');
      await shot(mine, 'team-rob-18-mine-one-per-scope');
      /* Cancel: what was typed is given up only on the owner's word. */
      await mine.locator('#anTeamRobCancel').click();
      await confirmDialog(mine);
      await waitFor(mine, () => document.getElementById('anTeamRobForm').hidden, 'the form folds');
      assert.equal((await must(team.base + RECORDS, { token: coder.token })).records.length, 1);
    });

    await check('an assessment linked to an older version of its result says so, and is updated to the current version as its next revision', async () => {
      /* The owner saves the same result again: a second, current version of it (the catalog numbers
       * versions across every result, so the current one is read from the catalog). */
      await must(team.base + '/analysis/effects', { method: 'POST', token: owner.token, body: seeded.effect('TR-S1', 0, 1.1) });
      const catalog = await must(team.base + '/analysis/risk-of-bias/v2/shared/catalog', { token: coder.token });
      const current = catalog.strata.flatMap(stratum => stratum.results).find(item => item.study_id === 'TR-S1' && item.is_current);
      assert.ok(current, 'the catalog knows the current version of the result');
      const now = String(current.effect_version_id);
      assert.notEqual(now, '1', 'the result has a newer version than the assessment links');
      await go(mine, { page: 'analysis', group: 'data', tool: 'risk-of-bias' });
      await go(mine, { page: 'analysis', group: 'data', tool: 'team-rob' });
      await waitFor(mine, () => document.querySelector('#anTeamRobMine tbody tr .an-team-rob-state').textContent.includes('已关联旧版本'), 'the list says the assessment is behind');
      assert.equal(await mine.locator('#anTeamRobMine tbody tr:first-child .an-team-rob-state').textContent(), `第 2 版 已关联旧版本（第 1 版，当前为第 ${now} 版）`);
      await shot(mine, 'team-rob-19-mine-stale');
      const sent = sentWrites(mine);
      await mine.locator('#anTeamRobAct-0-relink').click();
      await waitFor(mine, () => document.querySelector('#anTeamRobMine tbody tr .an-team-rob-state').textContent === '第 3 版', 'updated, and listed as its next revision');
      assert.deepEqual(sent, ['PATCH']);
      const own = await must(team.base + RECORDS, { token: coder.token });
      assert.equal(own.records[0].revision, 3);
      assert.equal(String(own.records[0].result_links[0].effect_version_id), now, 'linked to the current version');
    });

    await check('a form that was not saved is put back on screen after the page is reloaded, and can be given up', async () => {
      await openFormOfRow(mine, 'edit');
      await mine.locator(field('rationale:missing outcome data')).fill('Typed, then the page was reloaded.');
      await openAgain(mine, team);
      await waitFor(mine, () => !document.getElementById('anTeamRobForm').hidden, 'the form is back');
      assert.equal(await mine.locator(field('rationale:missing outcome data')).inputValue(), 'Typed, then the page was reloaded.');
      assert.equal(await mine.locator('#anTeamRobMineStatus').textContent(), '已恢复当前任务和账号的未保存评估。');
      assert.equal(await mine.locator('#anTeamRobDiscard').isVisible(), true);
      await shot(mine, 'team-rob-20-mine-draft-restored');
      await checkLeaveGuard(mine, 'rationale:missing outcome data', 'team-rob-assessment-stay');
      await mine.locator('#anTeamRobDiscard').click();
      await confirmDialog(mine);
      await waitFor(mine, () => document.querySelector('[data-an-team-field="rationale:missing outcome data"]').value === 'Allocation was concealed and matched between the arms.',
        'the draft is given up and the form is what was saved');
      assert.equal(await mine.locator('#anTeamRobDiscard').isVisible(), false);
      assert.equal(await mine.evaluate(() => Object.keys(sessionStorage).filter(key => key.startsWith('rf_team_rob_draft:')).length), 0, 'no draft is left');
      await mine.locator('#anTeamRobCancel').click();
      await waitFor(mine, () => document.getElementById('anTeamRobForm').hidden, 'the form folds without a question');
      await openFormOfRow(mine, 'edit');
      assert.equal(await mine.evaluate(() => WorkflowControls.anyDirty()), false, 'a clean form can be left');
      await mine.locator(field('rationale:missing outcome data')).fill('Given up when leaving the review.');
      await checkLeaveGuard(mine, 'rationale:missing outcome data', 'team-rob-assessment-discard', true);
    });

    await check('the same on an English interface: the list and the form of a revision speak English', async () => {
      const englishMine = await open(browser, coder.token, { language: 'en' });
      pages.push(englishMine);
      await pickTheTask(englishMine, team);
      await learned(englishMine);
      await review(englishMine);
      await waitFor(englishMine, () => document.querySelectorAll('#anTeamRobMine tbody tr').length >= 2, 'the list of the coder\'s own assessments');
      assert.deepEqual(await englishMine.evaluate(() => [...document.querySelectorAll('#anTeamRobMine th')].map(cell => cell.textContent)), ['Study', 'Appraisal tool', 'Status', 'Actions']);
      assert.deepEqual(await listRows(englishMine), [['River study', 'RoB 2 · 2019-08-22 · Assignment effect', 'Revision 3'], ['Mountain study', '—', 'Not assessed']]);
      await openFormOfRow(englishMine, 'edit');
      assert.equal(await englishMine.locator('#anTeamRobSave').textContent(), 'Save');
      assert.equal(await englishMine.locator('#anTeamRobCancel').textContent(), 'Cancel');
      await shot(englishMine, 'team-rob-21-english-mine-form');
    });

    await check('no script error on the way', async () => {
      for (const opened of pages) assert.deepEqual(opened.pageErrors, [], opened.pageErrors.join('\n'));
    });

    let english;
    await check('the same on an English interface', async () => {
      english = await open(browser, adjudicator.token, { language: 'en' });
      pages.push(english);
      await pickTheTask(english, team);
      await learned(english);
      const seen = await review(english);
      note('the adjudicator sees in English', seen);
      assert.equal(seen.banner, SENTENCES.en.adjudicator);
      assert.deepEqual(seen.tabs, SENTENCES.en.view);
      await shot(english, 'team-rob-10-english-adjudicator');
      await go(english, { page: 'analysis', group: 'data', tool: 'risk-of-bias' });
      assert.equal(await english.locator('#anRobTeamNotice span').textContent(), SENTENCES.en.notice);
      assert.equal(await english.locator('#anRobTeamOpen').textContent(), SENTENCES.en.go);
      await shot(english, 'team-rob-11-english-personal-tool');
    });

    let arabic;
    await check('the name of the review is in Arabic on an Arabic interface', async () => {
      arabic = await open(browser, coder.token, { language: 'ar' });
      pages.push(arabic);
      await pickTheTask(arabic, team);
      await learned(arabic);
      await catalog(arabic);
      assert.equal((await arabic.locator(ITEM).textContent()).trim(), SENTENCES.ar.name);
      await shot(arabic, 'team-rob-12-arabic-catalog');
    });

    let older;
    await check('an older server whose answer has no item for the switch shows the review', async () => {
      older = await open(browser, coder.token, { beforeGoto: async context => {
        await context.route('**/api/runtime', async route => {
          const response = await route.fetch();
          const json = await response.json();
          delete json.team_rob_page;
          await route.fulfill({ response, json });
        });
      } });
      pages.push(older);
      await pickTheTask(older, team);
      const word = await learned(older);
      assert.equal(word.on, true, 'not told otherwise: the review is shown');
      const list = await catalog(older);
      assert.equal(await shown(older, ITEM), true);
      assert.equal(list.count, `共 ${list.tools} 个方法入口`);
      const seen = await review(older);
      assert.equal(seen.banner, SENTENCES.zh.coder);
    });

    await closePages(pages.filter(p => !p.isClosed() && ![mine, english, adjudicatorPage].includes(p)));

    /* ---- the blind review: what one coder wrote is nowhere for another coder ----
     * A second coder is invited to the team. The first coder (``coder``) records an assessment whose
     * rationale holds a word of its own; the second coder records one of the second coder's own with
     * another word. Then: on the second coder's page neither the first coder's word nor the first
     * coder's record is to be found, the answers the review routes gave that page hold the second
     * coder's own assessment and nothing of anyone else's, and there is no tab of the adjudicator;
     * while that page is open the first coder writes again and the page is told of a change in the
     * team, and nothing of the new word reaches it either; in the second coder's own session (the
     * token of that page) every route of the adjudicator refuses the coder and the routes of the
     * personal tool answer nothing of the team; the adjudicator's session is answered the first
     * coder's assessment with the word. */
    const other = Object.assign(await account('team-coder2' + run), { business: 'coder' });
    const wordOf = name => name + '-' + hex(6);
    const wordA = wordOf('Aurora'), wordB = wordOf('Borealis');
    await must(team.base + '/collaboration/invite', { method: 'POST', token: owner.token, body: { username: other.username, role: 'coder' } });
    await must(team.base + '/collaboration/business-role/' + other.userId, { method: 'PUT', token: owner.token, body: { business_role: 'coder' } });
    await must('/api/tasks?include_archived=true', { token: other.token });
    await must(team.base + '/team-progress', { token: other.token });
    /* The word of a run is put in the rationale of one domain and in the basis of the overall judgement. */
    async function fillWithWord(page, word) {
      await page.locator(field('tool')).selectOption({ label: 'RoB 2 · 2019-08-22 · 分配效应' });
      for (const key of DOMAINS) {
        await page.locator(field('domain:' + key)).selectOption('low');
        await page.locator(field('rationale:' + key)).fill('Judged on the coder\'s own reading of the report.');
      }
      await page.locator(field('rationale:missing outcome data')).fill('Outcome data were complete in both arms; see ' + word + '.');
      await page.locator(field('overall')).selectOption('low');
      await page.locator(field('overall_rationale')).fill('No domain raises a concern (' + word + ').');
    }
    const startSecondStudy = async page => {
      await settled(page, 'coder');
      await page.locator('#anTeamRobAct-1-start').click();
      await waitFor(page, () => !document.getElementById('anTeamRobForm').hidden, 'the form of the assessment');
      assert.equal(await page.locator(field('study')).inputValue(), 'TR-S2', 'the form is for the study of the second row');
    };
    const secondSaved = page => waitFor(page, () => document.getElementById('anTeamRobForm').hidden
      && document.querySelector('#anTeamRobMine tbody tr:nth-child(2) .an-team-rob-state').textContent === '第 1 版',
      'the assessment of the Mountain study is saved and listed as revision 1');

    let recordA;
    /* What the list of the records answers an account (the API, not the page): the assessment of
     * one study by one coder, or null. */
    const listedTo = async (token, study, whose) => (await must(team.base + RECORDS, { token })).records
      .find(row => row.study_id === study && row.reviewer_id === whose) || null;
    await check('the first coder records an assessment whose rationale holds a word of its own', async () => {
      await review(mine);
      await settled(mine, 'coder');
      await waitFor(mine, () => document.querySelectorAll('#anTeamRobMine tbody tr').length >= 2, 'the list of the coder\'s own assessments');
      await startSecondStudy(mine);
      await fillWithWord(mine, wordA);
      const sent = sentWrites(mine);
      await mine.locator('#anTeamRobSave').click();
      await secondSaved(mine);
      assert.deepEqual(sent, ['POST'], 'one request records it');
      recordA = await listedTo(coder.token, 'TR-S2', coder.username);
      assert.ok(recordA, 'the assessment is in the list its own coder is answered');
      assert.ok(JSON.stringify(recordA).includes(wordA), 'with the word');
      await shot(mine, 'team-rob-22-blind-first-coder-word');
    });

    let pageB, recordB, everything;
    await check('the second coder\'s page holds nothing of the first coder\'s assessment: not the word, not the record in the answers of the review the page got (every answer is looked at in the check after this one), and no tab of the adjudicator', async () => {
      /* The owner keeps a legacy personal record of the same result scope: the adjudicator's answer
       * has it, so a coder's empty list of legacy records is a real answer and not an empty task. */
      const legacy = await must(team.base + '/analysis/risk-of-bias', { method: 'PUT', token: owner.token, body: {
        study_id: 'TR-S2', comparison: 'Treatment vs control', outcome: 'Mortality', timepoint: '12 months', framework: 'RoB 2',
        domains: Object.fromEntries(DOMAINS.map(key => [key, {judgement: 'low', rationale: 'The owner\'s legacy personal record.'}])),
        overall: 'low', overall_rationale: 'The owner\'s legacy personal record.', source_key: seeded.keys[1] } });
      assert.equal(legacy.assessments.length, 1, 'the owner\'s legacy record is kept');
      pageB = await open(browser, other.token, { beforeGoto: recordPushes });
      pages.push(pageB);
      const network = watchAnswers(pageB);
      /* From here on everything the server answers this page is kept as well. */
      everything = watchAnswers(pageB, { every: true });
      await pickTheTask(pageB, team);
      await learned(pageB);
      const seen = await review(pageB);
      await settled(pageB, 'coder');
      note('the second coder sees', seen);
      assert.equal(seen.banner, SENTENCES.zh.coder);
      assert.deepEqual(seen.tabs, [SENTENCES.zh.mine],
        'no tab of the adjudicator: no progress, comparison, consensus, chart, sensitivity analysis or export');
      await waitFor(pageB, () => document.querySelectorAll('#anTeamRobMine tbody tr').length >= 2, 'the list of the second coder\'s own assessments');
      assert.deepEqual(await listRows(pageB), [['River study', '—', '未评'], ['Mountain study', '—', '未评']],
        'the first coder\'s assessment of the Mountain study is not a row of the second coder\'s list');
      await shot(pageB, 'team-rob-23-blind-second-coder-list');
      /* The second coder records an assessment of the same study, with a word of the second coder's own,
       * and the page is opened again as after a while. */
      await startSecondStudy(pageB);
      await fillWithWord(pageB, wordB);
      await pageB.locator('#anTeamRobSave').click();
      await secondSaved(pageB);
      await openAgain(pageB, team);
      await settled(pageB, 'coder');
      await waitFor(pageB, () => document.querySelector('#anTeamRobMine tbody tr:nth-child(2) .an-team-rob-state')?.textContent === '第 1 版', 'the list of the second coder after the reload');
      await pageB.locator('#anTeamRobAct-1-edit').click();
      await waitFor(pageB, () => !document.getElementById('anTeamRobForm').hidden, 'the form of the second coder\'s own assessment');
      await network.settle();
      /* The word of the first coder is nowhere; the second coder's own word is where it belongs (in the
       * form of the second coder's own assessment), so the search is a real one. */
      const nowhere = await wordOnPage(pageB, wordA), ownWord = await wordOnPage(pageB, wordB);
      note('the words on the page of the second coder', {firstCodersWord: nowhere, secondCodersWord: ownWord});
      assert.deepEqual(nowhere, NOWHERE, 'the word of the first coder is nowhere on the page');
      assert.deepEqual(ownWord, { ...NOWHERE, fields: true }, 'the second coder\'s own word is in the second coder\'s own form');
      /* What the review routes answered this page. */
      const routes = [...new Set(network.answers.map(answer => answer.route.slice(answer.route.indexOf('/risk-of-bias/v2/shared') + '/risk-of-bias/v2/shared'.length)))].sort();
      note('the routes of the review the second coder\'s page was answered by', routes);
      assert.deepEqual(routes, ['', '/catalog'], 'the page of a coder asks the catalog and the list of the records, and no other route of the review');
      const listed = network.answers.filter(answer => answer.method === 'GET' && answer.route.endsWith(RECORDS));
      assert.ok(listed.length >= 2, 'the list was asked for before the assessment and again after the reload');
      const last = JSON.parse(listed.at(-1).text);
      note('what the list of the records answered the second coder', last.records.map(row => [row.reviewer_id, row.study_id, row.revision]));
      assert.deepEqual(last.records.map(row => [row.reviewer_id, row.study_id, row.revision]), [[other.username, 'TR-S2', 1]],
        'the second coder\'s own assessment, and nobody else\'s');
      recordB = last.records[0];
      assert.ok(last.records[0].domains['missing outcome data'].rationale.includes(wordB), 'with the second coder\'s own word');
      assert.deepEqual(last.legacy_pending, [], 'no legacy record is given to a coder');
      for (const answer of network.answers) {
        assert.equal(answer.text.includes(wordA), false, `the answer of ${answer.method} ${answer.route.slice(-24)} holds the word of the first coder`);
        assert.equal(answer.text.includes(recordA.record_id), false, `the answer of ${answer.method} ${answer.route.slice(-24)} holds the first coder\'s record`);
      }
      const catalogAnswer = JSON.parse(network.answers.filter(answer => answer.route.endsWith('/catalog')).at(-1).text);
      assert.equal(catalogAnswer.me.can_submit, true);
      assert.equal(catalogAnswer.me.can_reconcile, false, 'the catalog tells the coder the coder may not read everything');
      assert.deepEqual(catalogAnswer.assessors, [], 'a coder is not told who the assessors are');
      assert.equal(catalogAnswer.assessor_count, 2, 'only how many there are');
      await shot(pageB, 'team-rob-24-blind-second-coder-own-form');
    });

    await check('while the page of the second coder is open, the first coder writes again: nothing of it reaches that page, neither through the answers nor through what the server pushes', async () => {
      const later = wordOf('Aurora');
      /* The first coder revises the assessment: another word goes in. */
      await review(mine);
      await settled(mine, 'coder');
      await mine.locator('#anTeamRobAct-1-edit').click();
      await waitFor(mine, () => !document.getElementById('anTeamRobForm').hidden, 'the form of the first coder\'s assessment');
      await mine.locator(field('rationale:selection of reported result')).fill('The report followed its plan; see ' + later + '.');
      const sent = sentWrites(mine);
      await mine.locator('#anTeamRobSave').click();
      await waitFor(mine, () => document.getElementById('anTeamRobForm').hidden
        && document.querySelector('#anTeamRobMine tbody tr:nth-child(2) .an-team-rob-state').textContent === '第 2 版', 'the revision is saved and listed');
      assert.deepEqual(sent, ['PATCH']);
      recordA = await listedTo(coder.token, 'TR-S2', coder.username);
      assert.ok(JSON.stringify(recordA).includes(later), 'the second word is in the revision');
      /* Something the server does push to the team: a role is given to the member who had none. The
       * page of the second coder is told of it, and the card asks the team and the review again by
       * itself (nobody leaves the card and comes back to it): the list of the records is answered
       * once more, and what is looked at below is read once that was answered. */
      const lists = () => everything.answers.filter(answer => answer.method === 'GET' && answer.route.endsWith(RECORDS)).length;
      const listsBefore = lists(), answeredBefore = everything.answers.length;
      await must(team.base + '/collaboration/business-role/' + norole.userId, { method: 'PUT', token: owner.token, body: { business_role: 'coder' } });
      await waitFor(pageB, () => (window.__pushes || []).some(push => push.data.includes('team-role-changed')),
        'the page of the second coder is told of the team', { timeout: 15000 });
      let again = { lists: lists() };
      for (let attempt = 0; attempt < 100 && again.lists <= listsBefore; attempt++) { await sleep(150); again.lists = lists(); }
      assert.ok(again.lists > listsBefore, `the card asked the list of the records again by itself (${JSON.stringify(again)})`);
      await everything.settle();
      await waitFor(pageB, () => window.AnalysisRobShared.role() === 'coder'
        && document.querySelectorAll('#anTeamRobMine tbody tr').length >= 2, 'the card of the second coder is back with its list');
      await settled(pageB, 'coder');
      /* A moment of quiet, then what was answered in it is read to the end. */
      await pageB.waitForTimeout(800);
      await everything.settle();
      const pushed = await pageB.evaluate(() => window.__pushes);
      const answered = everything.answers.slice(answeredBefore);
      note('what the server answered and pushed to the page of the second coder meanwhile',
        { pushed: pushed.map(push => push.type + ' ' + push.data), answered: [...new Set(answered.map(answer => answer.route.replace(/^.*\/api\//, '/api/')))].sort() });
      assert.ok(pushed.length >= 1, 'events do reach this page: the search of what was pushed is a real one');
      assert.ok(answered.length >= 2, 'the page asked again: the search of what was answered is a real one');
      /* Everything the server ever answered this page since it was opened, and everything it pushed. */
      const words = [wordA, later], ids = [recordA.record_id];
      for (const text of [...pushed.map(push => push.data), ...everything.answers.map(answer => answer.text)]) {
        for (const word of words) assert.equal(text.includes(word), false, 'neither word of the first coder is pushed or answered to the second coder');
        for (const id of ids) assert.equal(text.includes(id), false, 'the record of the first coder is neither');
      }
      assert.deepEqual(await listRows(pageB), [['River study', '—', '未评'], ['Mountain study', 'RoB 2 · 2019-08-22 · 分配效应', '第 1 版']],
        'the list of the second coder is what it was');
      assert.deepEqual(await wordOnPage(pageB, wordA), NOWHERE);
      await shot(pageB, 'team-rob-25-blind-second-coder-after-push');
    });

    await check('the second coder, in the coder\'s own session, is refused by every route of the adjudicator: 403 on the first coder\'s record, the chart, the consensus, the sensitivity analysis and the saved analyses', async () => {
      /* Each check stands on its own: when an earlier one stopped early, its records are read here. */
      recordA = recordA || await listedTo(coder.token, 'TR-S2', coder.username);
      recordB = recordB || await listedTo(other.token, 'TR-S2', other.username);
      const tried = await pageB.evaluate(async ({ taskId, record, own, word }) => {
        const call = async (route, options = {}) => {
          const response = await fetch('/api/tasks/' + taskId + '/analysis/risk-of-bias/v2/shared' + route, { ...options,
            headers: { Authorization: 'Bearer ' + sessionStorage.getItem('rf_token'), 'Content-Type': 'application/json' } });
          let body = null;
          try { body = await response.json(); } catch (_) {}
          /* A refusal carries its code under "detail", as the host wraps every HTTPException. */
          return { status: response.status, code: body?.error_code || body?.detail?.error_code || null, body };
        };
        const copy = value => JSON.parse(JSON.stringify(value));
        const post = body => ({ method: 'POST', body: JSON.stringify(body) });
        const ref = { result_id: own.result_links[0].result_id, effect_version_id: Number(own.result_links[0].effect_version_id) };
        const scope = { study_id: own.study_id, comparison: own.comparison, outcome: own.outcome, timepoint: own.timepoint,
          framework: own.framework, tool_version: own.tool_version, variant: own.variant };
        const domains = copy(record.domains);
        domains['missing outcome data'].rationale = 'Rewritten by another coder (' + word + ').';
        const assessment = { record_kind: 'consensus', consensus_set_id: 'tried-by-a-coder', consensus_rationale: 'tried by a coder',
          ...scope, result_links: copy(own.result_links), domains: copy(own.domains), overall: copy(own.overall) };
        /* The routes of the personal tool (no "shared" in their address) read the library of the one
         * who asks; in a team task that is not the owner's library the team's records live in. */
        const personal = async route => {
          const response = await fetch('/api/tasks/' + taskId + route,
            { headers: { Authorization: 'Bearer ' + sessionStorage.getItem('rf_token') } });
          let body = null;
          try { body = await response.json(); } catch (_) {}
          return { status: response.status, body };
        };
        return {
          list: await call(''),
          firstCodersRecord: await call('/' + encodeURIComponent(record.record_id) + '?expected_revision=' + record.revision,
            { method: 'PATCH', body: JSON.stringify({ domains }) }),
          chart: await call('/chart', post({ ...scope, result_refs: [ref], selector: { kind: 'consensus', consensus_set_id: 'none' }, statistical_unit: 'study' })),
          consensus: await call('/consensus', post({ source_record_ids: [record.record_id, own.record_id], assessment })),
          consensusRevision: await call('/consensus/none?expected_revision=1', { method: 'PATCH',
            body: JSON.stringify({ source_record_ids: [record.record_id, own.record_id], assessment }) }),
          sensitivity: await call('/sensitivity', post({ ...scope, result_refs: [ref], selector: { kind: 'consensus', consensus_set_id: 'none' },
            judgement_target: 'overall', exclude_judgements: ['high'], model: 'random', ci_method: 'normal' })),
          savedAnalyses: await call('/runs'),
          savedAnalysis: await call('/runs/none'),
          export: await call('/runs/none/export?format=csv'),
          personalLegacy: await personal('/analysis/risk-of-bias'),
          personalRecords: await personal('/analysis/risk-of-bias/v2'),
        };
      }, { taskId: team.taskId, record: recordA, own: recordB, word: wordB });
      note('what the routes answer the second coder', Object.fromEntries(Object.entries(tried)
        .map(([name, answer]) => [name, answer.status + ' ' + (answer.code ?? '')])));
      assert.equal(tried.list.status, 200, 'the list is answered to a coder');
      assert.deepEqual(tried.list.body.records.map(row => row.reviewer_id), [other.username], 'with the coder\'s own assessments only: the read of everyone\'s records is filtered, not refused');
      assert.equal(JSON.stringify(tried.list.body).includes(wordA), false);
      assert.equal(tried.firstCodersRecord.status, 403, 'another coder\'s record cannot be revised');
      assert.equal(tried.firstCodersRecord.code, 'reviewer_forbidden');
      for (const name of ['chart', 'consensus', 'consensusRevision', 'sensitivity', 'savedAnalyses', 'savedAnalysis', 'export']) {
        assert.equal(tried[name].status, 403, name + ' is refused to a coder');
        assert.equal(tried[name].code, 'rob_access_denied', name + ' is refused before anything is read');
      }
      for (const name of ['personalLegacy', 'personalRecords']) {
        assert.equal(tried[name].status, 200, name + ' is answered');
        assert.equal(JSON.stringify(tried[name].body).includes(wordA), false, name + ' holds nothing of the first coder\'s assessment');
        assert.equal(JSON.stringify(tried[name].body).includes(recordA.record_id), false, name + ' holds nothing of the first coder\'s record');
      }
      assert.deepEqual(tried.personalRecords.body.records, [], 'the personal records of the second coder hold nothing of the team');
      assert.deepEqual(tried.personalRecords.body.legacy_pending, []);
      assert.equal(tried.personalLegacy.body.assessments.length, 0, 'and the owner\'s legacy record is not there either');
    });

    await check('the adjudicator\'s session is answered the first coder\'s assessment with its word, the second coder\'s, and the legacy record of the owner', async () => {
      recordA = recordA || await listedTo(coder.token, 'TR-S2', coder.username);
      recordB = recordB || await listedTo(other.token, 'TR-S2', other.username);
      const answered = await adjudicatorPage.evaluate(async taskId => {
        const response = await fetch('/api/tasks/' + taskId + '/analysis/risk-of-bias/v2/shared',
          { headers: { Authorization: 'Bearer ' + sessionStorage.getItem('rf_token') } });
        return { status: response.status, body: await response.json() };
      }, team.taskId);
      assert.equal(answered.status, 200);
      const by = name => answered.body.records.filter(row => row.reviewer_id === name);
      note('what the list of the records answers the adjudicator', answered.body.records.map(row => [row.reviewer_id, row.study_id, row.revision]));
      assert.ok(by(coder.username).some(row => row.record_id === recordA.record_id && JSON.stringify(row).includes(wordA)),
        'the first coder\'s assessment, with the word');
      assert.ok(by(other.username).some(row => row.record_id === recordB.record_id && JSON.stringify(row).includes(wordB)),
        'the second coder\'s assessment, with its word');
      assert.equal(answered.body.legacy_pending.length, 1, 'and the legacy record of the owner');
      await review(adjudicatorPage);
      await settled(adjudicatorPage, 'reconciler');
      await shot(adjudicatorPage, 'team-rob-26-blind-adjudicator');
    });

    /* ---- the progress of the review and the comparison side by side (the fourth segment of the
     * page). The adjudicator enters the card afresh in the adjudicator's own session (the card does
     * not ask the review again when the server pushes a change of a role: a known matter, left as it
     * is here) and sees the progress: the summary line, a row per study, a column per assessor and
     * the state of each row. The second coder revises one judgement; the adjudicator leaves the card
     * and comes back to it and compares the row: the two assessments side by side, the judgement in
     * the words of the review with the reason under it, the one line that differs marked, and only
     * that line on request. The owner takes the role of an assessor, records an assessment, and is
     * shown the owner's own only in the progress and the comparison until the owner asks for
     * everyone's. The same on an English interface. The page of a coder keeps the one tab and asks
     * nothing of the progress and the comparison. Five checks. ---- */
    const OVERVIEW = '#anTeamRobOverview', COMPARE = '#anTeamRobCompare';
    const sharedRoute = route => route.slice(route.indexOf('/risk-of-bias/v2/shared') + '/risk-of-bias/v2/shared'.length);
    /* What the progress shows. */
    const progressShown = page => page.evaluate(selector => {
      const table = document.querySelector(selector)?.querySelector('table');
      return { summary: document.getElementById('anTeamRobSummary')?.textContent || '',
        head: table ? [...table.querySelectorAll('thead th')].map(cell => cell.textContent.trim()) : [],
        rows: table ? [...table.querySelectorAll('tbody tr')].map(row => ({ state: row.getAttribute('data-an-team-state'),
          cells: [...row.querySelectorAll('td')].map(cell => cell.textContent.trim()) })) : [] };
    }, OVERVIEW);
    /* What the comparison shows; shade: the background the browser gives the first cell of a line. */
    const comparisonShown = page => page.evaluate(selector => {
      const box = document.querySelector(selector), table = box?.querySelector('table');
      const pick = document.getElementById('anTeamRobComparePick');
      return { picked: pick ? [...pick.querySelectorAll('option')].filter(option => option.selected).map(option => option.textContent)[0] || '' : '',
        head: table ? [...table.querySelectorAll('thead th')].map(cell => cell.textContent.trim()) : [],
        lines: table ? [...table.querySelectorAll('tbody tr')].map(row => ({ differs: row.classList.contains('an-team-rob-diff'),
          cells: [...row.querySelectorAll('th, td')].map(cell => cell.textContent.trim()),
          chips: [...row.querySelectorAll('.an-team-rob-judgement')].map(node => node.textContent.trim()),
          shade: getComputedStyle(row.querySelector('th')).backgroundColor })) : [],
        onlyDiff: document.getElementById('anTeamRobOnlyDiff')?.checked ?? null,
        status: document.getElementById('anTeamRobCompareStatus')?.textContent || '',
        notes: [...(box?.querySelectorAll('.an-team-rob-explain') || [])].map(node => node.textContent.trim()),
        text: box?.textContent || '' };
    }, COMPARE);
    const comparisonDrawn = page => waitFor(page, selector => !!document.querySelector(selector)?.querySelector('table'), 'the comparison is drawn', { arg: COMPARE });
    const progressDrawn = page => waitFor(page, selector => {
      const table = document.querySelector(selector)?.querySelector('table');
      return !!(table && table.querySelectorAll('tbody tr').length >= 2 && document.getElementById('anTeamRobSummary').textContent);
    }, 'the progress is drawn', { arg: OVERVIEW });
    /* The card drawn whole: the banner said and the six tabs there (while the review is asked again
       the banner and the tabs stay, and what the panel shows stays). */
    const cardWhole = page => waitFor(page, () => !document.getElementById('anTeamRobBanner').hidden
      && document.getElementById('anTeamRobBanner').textContent && document.querySelectorAll('#anTeamRobTabs [role="tab"]').length === 6,
    'the card is drawn whole', { timeout: 15000 });
    /* Leaves the review and comes back to it, as the one who asks would after a while: the review
       is asked again from the start. */
    const comeBack = async (page, role) => {
      await go(page, { page: 'analysis', group: 'data', tool: 'risk-of-bias' });
      await review(page);
      await settled(page, role);
    };
    /* The core data of the analysis page arrive while the card is on screen: the review is asked
       again, the answer of the catalog held for a moment (so that what is on screen meanwhile can
       be read). answeredAgain waits for that answer itself and then lets the route go: the banner
       and the tabs are no longer gone while the review is asked again, so they say nothing of it. */
    const CATALOG_ROUTE = '**/analysis/risk-of-bias/v2/shared/catalog';
    const catalogAnswered = new Map();
    const askAgain = async page => {
      catalogAnswered.set(page, page.waitForResponse(response => response.url().includes('/analysis/risk-of-bias/v2/shared/catalog')));
      await page.route(CATALOG_ROUTE, async route => { await new Promise(resolve => setTimeout(resolve, 1500)); await route.continue(); });
      await page.evaluate(() => document.dispatchEvent(new CustomEvent('reviewflow:analysis-core-loaded')));
    };
    const answeredAgain = async page => {
      await catalogAnswered.get(page);
      await page.unroute(CATALOG_ROUTE);
    };

    let progressPage, progressNetwork;
    await check('the adjudicator, entering the card afresh in the adjudicator\'s own session, sees the progress: the summary line, a row per study, a column per assessor and the state of each row', async () => {
      progressPage = await open(browser, adjudicator.token);
      pages.push(progressPage);
      progressNetwork = watchAnswers(progressPage);
      await pickTheTask(progressPage, team);
      await learned(progressPage);
      const seen = await review(progressPage);
      assert.equal(seen.role, 'reconciler');
      await settled(progressPage, 'reconciler');
      await progressDrawn(progressPage);
      await cardWhole(progressPage);
      const progress = await progressShown(progressPage);
      note('the progress the adjudicator sees', progress);
      assert.equal(progress.summary, '共 2 个研究范围，已达成共识 0 个，可核对 1 个，评估未完成 1 个。');
      assert.deepEqual(progress.head.slice(0, 3), ['研究', '结果范围（比较 × 结局 × 时间点）', '评估工具和版本']);
      assert.deepEqual(progress.head.slice(-3), ['共识', '状态', '操作']);
      const names = progress.head.slice(3, -3);
      assert.ok(names.includes(coder.username) && names.includes(other.username), 'a column per assessor: ' + names.join(', '));
      assert.deepEqual(progress.rows.map(row => row.state), ['waiting', 'ready'], 'the state of each row, on the row itself');
      const tool = ['RoB 2 · 2019-08-22 · 分配效应'], scope = ['Treatment vs control · Mortality · 12 months'];
      assert.deepEqual(progress.rows.map(row => [row.cells[0], row.cells[1], row.cells[2], row.cells.at(-2)]),
        [['River study', ...scope, ...tool, '待完成评估（1/2）'], ['Mountain study', ...scope, ...tool, '可核对']]);
      const cellOf = (row, name) => row.cells[3 + names.indexOf(name)];
      assert.deepEqual([cellOf(progress.rows[0], coder.username), cellOf(progress.rows[0], other.username)], ['已评', '未评'],
        'the first coder assessed the River study, the second did not');
      assert.deepEqual([cellOf(progress.rows[1], coder.username), cellOf(progress.rows[1], other.username)], ['已评', '已评'],
        'both assessed the Mountain study');
      assert.deepEqual(progress.rows.map(row => row.cells.at(-3)), ['—', '—'], 'no consensus recorded');
      assert.equal(await progressPage.locator(OVERVIEW + ' button').count(), 4, 'the way to the comparison and the way to a consensus are on every row');
      assert.equal(await progressPage.locator('#anTeamRobOwnerHint, #anTeamRobShowAll').evaluateAll(nodes => nodes.filter(node => !node.hidden).length), 0,
        'nothing of the owner who is an assessor is said to the adjudicator');
      await shot(progressPage, 'team-rob-30-progress-adjudicator');
    });

    await check('the adjudicator compares the Mountain study: the two coders side by side, the judgement in the words of the review with the reason under it, the one line that differs marked, and only that line on request', async () => {
      /* The second coder revises one judgement of the Mountain study, in the coder's own session. */
      await review(pageB);
      await settled(pageB, 'coder');
      await waitFor(pageB, () => document.querySelectorAll('#anTeamRobMine tbody tr').length >= 2, 'the list of the second coder');
      await pageB.locator('#anTeamRobAct-1-edit').click();
      await waitFor(pageB, () => !document.getElementById('anTeamRobForm').hidden, 'the form of the second coder\'s assessment');
      await pageB.locator(field('domain:measurement of outcome')).selectOption('high');
      await pageB.locator(field('rationale:measurement of outcome')).fill('The clinicians reported the outcome themselves; see ' + wordB + '.');
      await pageB.locator('#anTeamRobSave').click();
      await waitFor(pageB, () => document.getElementById('anTeamRobForm').hidden
        && document.querySelector('#anTeamRobMine tbody tr:nth-child(2) .an-team-rob-state').textContent === '第 2 版',
        'the revision of the second coder is saved and listed');
      recordB = await listedTo(other.token, 'TR-S2', other.username);
      assert.equal(recordB.domains['measurement of outcome'].judgement, 'high');
      /* The adjudicator leaves the card and comes back to it: everything is asked again. */
      await comeBack(progressPage, 'reconciler');
      await progressDrawn(progressPage);
      await progressPage.locator('#anTeamRobCompare-1').click();
      await waitFor(progressPage, () => document.querySelector('#anTeamRobTabs [aria-selected="true"]')?.textContent.trim() === '并排核对', 'the tab of the comparison is chosen');
      await comparisonDrawn(progressPage);
      const whole = await comparisonShown(progressPage);
      note('the comparison the adjudicator sees', { ...whole, text: undefined });
      assert.match(whole.picked, /^Mountain study · Treatment vs control · Mortality · 12 months · RoB 2 · 2019-08-22 · 分配效应$/);
      assert.equal(whole.head[0], '评估域');
      const columns = whole.head.slice(1, -1);
      assert.deepEqual([...columns].sort(), [coder.username, other.username].sort(), 'the two coders side by side');
      assert.equal(whole.head.at(-1), '是否一致');
      assert.equal(whole.lines.length, 6, 'five domains and the overall judgement');
      const differing = whole.lines.filter(line => line.differs);
      assert.equal(differing.length, 1, 'one line differs');
      assert.equal(differing[0].cells.at(-1), '不一致');
      assert.deepEqual([...differing[0].chips].sort(), ['低', '高'], 'the judgements in the words of the review');
      const words = whole.lines.flatMap(line => line.chips);
      assert.ok(words.length === 12 && words.every(word => ['低', '有一些问题', '高'].includes(word)),
        'no English of the personal tool on a Chinese page: ' + words.join(','));
      assert.ok(whole.lines.filter(line => !line.differs).every(line => line.cells.at(-1) === '一致' && new Set(line.chips).size === 1),
        'the lines whose judgements are the same do not differ');
      /* Both assessments are there with their reasons: each coder's word is in that coder's column and in no other. */
      const first = columns.indexOf(coder.username) + 1, second = columns.indexOf(other.username) + 1;
      assert.ok(whole.lines.some(line => line.cells[first].includes(wordA)) && whole.lines.every(line => !line.cells[second].includes(wordA)));
      assert.ok(whole.lines.some(line => line.cells[second].includes(wordB)) && whole.lines.every(line => !line.cells[first].includes(wordB)));
      /* The line that differs is shaded apart from the others. */
      assert.notEqual(differing[0].shade, whole.lines.find(line => !line.differs).shade, 'the line that differs is marked');
      assert.equal(whole.onlyDiff, false);
      assert.equal(whole.status, '');
      await shot(progressPage, 'team-rob-31-compare-side-by-side');
      /* Only the line that differs. */
      await progressPage.locator('#anTeamRobOnlyDiff').check();
      await waitFor(progressPage, selector => document.querySelectorAll(selector + ' tbody tr').length === 1, 'only the line that differs is shown', { arg: COMPARE });
      const only = await comparisonShown(progressPage);
      assert.deepEqual(only.lines.map(line => [line.differs, line.cells.at(-1)]), [[true, '不一致']]);
      assert.equal(only.onlyDiff, true);
      assert.equal(await progressPage.evaluate(() => document.activeElement?.id), 'anTeamRobOnlyDiff',
        'the focus stays on the box: only the part below it is drawn again');
      await shot(progressPage, 'team-rob-32-compare-only-differing');
      await progressPage.locator('#anTeamRobOnlyDiff').uncheck();
      await waitFor(progressPage, selector => document.querySelectorAll(selector + ' tbody tr').length === 6, 'the whole comparison again', { arg: COMPARE });
      /* The River study: one assessment, one column, and what is needed said under the table. The
         picker is focused as the one who chooses would have it, then another row is chosen. */
      await progressPage.locator('#anTeamRobComparePick').focus();
      await progressPage.locator('#anTeamRobComparePick').selectOption({ index: 0 });
      await waitFor(progressPage, selector => document.querySelectorAll(selector + ' thead th').length === 2
        && document.querySelectorAll(selector + ' tbody tr').length === 6, 'the comparison of the River study with one assessor', { arg: COMPARE });
      const alone = await comparisonShown(progressPage);
      assert.match(alone.picked, /^River study/);
      assert.equal(await progressPage.evaluate(() => document.activeElement?.id), 'anTeamRobComparePick', 'the focus stays on the picker');
      /* The core data of the analysis page arrive while the comparison is on screen: the review is
         asked again (the answer of the catalog held for a moment). What the comparison shows stays
         while the answer is on its way, and once it came the tab is drawn again with the focus back
         on the picker (a new node, found by its id). */
      await askAgain(progressPage);
      const during = await comparisonShown(progressPage);
      assert.equal(during.lines.length, 6, 'the comparison stays on screen while the review is asked again');
      assert.equal(during.picked, alone.picked);
      assert.equal(await progressPage.evaluate(() => document.activeElement?.id), 'anTeamRobComparePick', 'and the focus with it');
      await answeredAgain(progressPage);
      await comparisonDrawn(progressPage);
      const after = await comparisonShown(progressPage);
      assert.equal(after.lines.length, 6);
      assert.equal(after.picked, alone.picked, 'the row picked before is the row on screen after');
      assert.equal(await progressPage.evaluate(() => document.activeElement?.id), 'anTeamRobComparePick', 'the focus is back on the picker');
      /* The same on the progress, with the focus on the way to the comparison of a row. */
      await progressPage.locator('#anTeamRobTab-overview').click();
      await progressDrawn(progressPage);
      const summaryBefore = (await progressShown(progressPage)).summary;
      await progressPage.locator('#anTeamRobCompare-1').focus();
      await askAgain(progressPage);
      const where = () => progressPage.evaluate(() => ({ tag: document.activeElement?.tagName, id: document.activeElement?.id || '', cls: document.activeElement?.className || '' }));
      const focusDuring = await where();
      assert.equal((await progressShown(progressPage)).summary, summaryBefore, 'the progress stays on screen while the review is asked again');
      await answeredAgain(progressPage);
      await progressDrawn(progressPage);
      assert.equal((await progressShown(progressPage)).summary, summaryBefore);
      const focusAfter = await where();
      note('the focus on the progress, during the re-ask and after it', { during: focusDuring, after: focusAfter });
      assert.deepEqual(focusDuring, { tag: 'BUTTON', id: 'anTeamRobCompare-1', cls: 'btn b-out sm' },
        'the focus stays where it was while the answer is on its way: ' + JSON.stringify(focusDuring));
      assert.equal(focusAfter.id, 'anTeamRobCompare-1',
        'the focus is back on the way to the comparison of the same row: ' + JSON.stringify({ during: focusDuring, after: focusAfter }));
      assert.deepEqual(alone.notes, ['记录共识至少需要两位不同评估者的评估，当前有 1 份。']);
      assert.match(alone.text, /Allocation was concealed/, 'the first coder\'s assessment of this study, with its reason');
      assert.equal(alone.text.includes(wordB), false, 'and nothing of the second coder\'s: that coder did not assess this study');
      /* The adjudicator's page asked the catalog and the list of the records and nothing else of the review. */
      await progressNetwork.settle();
      const routes = [...new Set(progressNetwork.answers.map(answer => sharedRoute(answer.route)))].sort();
      note('the routes of the review the adjudicator\'s page was answered by', routes);
      assert.deepEqual(routes, ['', '/catalog']);
    });

    /* ---- the consensus records and the form that records or revises one (the fifth segment of the
     * page). The way to a consensus is grey, with the reason said, while a row has too few
     * assessments. The adjudicator records a consensus of the Mountain study from the row of the
     * progress: a source serves as the draft, one source fills one domain, what is left empty is
     * marked red and nothing is sent, and what is sent is the contract's. The owner who is not an
     * adjudicator sees the consensus but cannot record or revise one (the way is grey and says why,
     * and the server refuses the owner's own request). Once a source assessment changed, the
     * progress and the list say the consensus is out of date, and the revision is saved as the next
     * revision of the same consensus. The same on an English interface. A revision that met a
     * consensus changed in another window: said, what was typed stays, and is given up for the
     * record as it is now only on the owner's word. After all of it the page of
     * a coder asked nothing of the consensus. Seven checks. ---- */
    const CONSENSUS = '#anTeamRobConsensus';
    const tabChosen = (page, name) => waitFor(page, name => document.querySelector('#anTeamRobTabs [aria-selected="true"]')?.textContent.trim() === name,
      'the tab ' + name + ' is chosen', { arg: name });
    const focusOn = page => page.evaluate(() => ({ id: document.activeElement?.id || '', field: document.activeElement?.getAttribute('data-an-team-field') || '' }));
    const formOnScreen = page => waitFor(page, () => !!document.querySelector('#anTeamRobConsensus [data-an-team-field="consensus_rationale"]'), 'the form of a consensus is on screen');
    const listOnScreen = page => waitFor(page, () => !!document.querySelector('#anTeamRobConsensus table') && !document.querySelector('#anTeamRobConsensus [data-an-team-field]'),
      'the list of the consensus records is on screen');
    const drawn = page => waitFor(page, () => !!document.querySelector('#anTeamRobConsensus [data-an-team-field="consensus_rationale"], #anTeamRobConsensus table, #anTeamRobConsensusNothing'),
      'the consensus tab is drawn');
    /* What the list of the consensus records shows. notes: the lines under the state of a row. */
    const consensusShown = page => page.evaluate(selector => {
      const table = document.querySelector(selector)?.querySelector('table');
      return { nothing: document.getElementById('anTeamRobConsensusNothing')?.textContent || '',
        why: [...document.querySelectorAll('#anTeamRobRecordWhy')].filter(node => !node.hidden).map(node => node.textContent)[0] || '',
        status: document.getElementById('anTeamRobConsensusStatus')?.textContent || '',
        head: table ? [...table.querySelectorAll('thead th')].map(cell => cell.textContent.trim()) : [],
        rows: table ? [...table.querySelectorAll('tbody tr')].map(row => ({ state: row.getAttribute('data-an-team-state'),
          notes: [...row.querySelectorAll('.an-team-rob-state .an-team-rob-reason')].map(node => node.textContent.trim()),
          cells: [...row.querySelectorAll('td')].map(cell => cell.textContent.trim()),
          buttons: [...row.querySelectorAll('button')].map(button => ({ id: button.id, text: button.textContent.trim(), disabled: button.disabled, title: button.title })) })) : [] };
    }, CONSENSUS);
    /* What the form that records or revises a consensus shows. */
    const formShown = page => page.evaluate(() => {
      const box = document.getElementById('anTeamRobConsensus');
      return { heading: box.children[0].textContent,
        sources: [...box.querySelectorAll('[data-an-team-field="csources"] label')].map(node => ({ text: node.textContent.trim(), checked: node.querySelector('input')?.checked ?? null, stale: !!node.querySelector('.an-team-rob-stale') })),
        drafts: [...box.querySelectorAll('[id^="anTeamRobBase-"]')].map(node => node.textContent),
        head: [...box.querySelectorAll('thead th')].map(cell => cell.textContent.trim()),
        status: document.getElementById('anTeamRobConsensusStatus').textContent,
        invalid: [...box.querySelectorAll('[aria-invalid]')].map(node => node.getAttribute('data-an-team-field')),
        values: Object.fromEntries([...box.querySelectorAll('[data-an-team-field]')].filter(node => node.tagName !== 'DIV')
          .map(node => [node.getAttribute('data-an-team-field'), node.value])) };
    });
    /* Every request of the page to the routes of the consensus: method, route (with its query) and
     * the body sent. */
    function watchConsensus(page) {
      const sent = [];
      page.on('request', request => {
        const url = new URL(request.url());
        if (!url.pathname.includes(RECORDS + '/consensus')) return;
        sent.push({ method: request.method(), route: url.pathname.slice(url.pathname.indexOf('/shared') + '/shared'.length) + url.search,
          body: request.postData() ? JSON.parse(request.postData()) : null });
      });
      return sent;
    }
    /* The record of a kind in the list the API answers an account. */
    const consensusTo = async (token, kind) => (await must(team.base + RECORDS, { token })).records.find(row => row.record_kind === kind) || null;
    const wayShown = locator => locator.evaluate(node => [node.textContent.trim(), node.disabled, node.title]);

    await check('with too few assessments the way to a consensus is grey on the row of the progress and on the comparison, and says how many there are; nothing opens', async () => {
      /* The River study has one assessment so far (the owner assesses it later). */
      const ways = await progressPage.locator(OVERVIEW + ' [id^="anTeamRobRecord-"]').evaluateAll(nodes => nodes.map(node => ({ id: node.id, text: node.textContent.trim(), disabled: node.disabled, title: node.title })));
      note('the ways to a consensus on the progress while the River study has one assessment', ways);
      assert.deepEqual(ways, [
        { id: 'anTeamRobRecord-0', text: '记录共识', disabled: true, title: '记录共识至少需要两位不同评估者的评估，当前有 1 份。' },
        { id: 'anTeamRobRecord-1', text: '记录共识', disabled: false, title: '' }]);
      /* Even a click that reaches the button opens nothing. */
      await progressPage.locator('#anTeamRobRecord-0').dispatchEvent('click');
      await progressPage.waitForTimeout(400);
      assert.equal(await progressPage.locator(CONSENSUS).count(), 0, 'no form opened');
      assert.equal(await (await progressPage.locator('#anTeamRobTabs [aria-selected="true"]').textContent()).trim(), '进展总览', 'the tab is not changed');
      /* The same from the comparison of that row. */
      await progressPage.locator('#anTeamRobCompare-0').click();
      await comparisonDrawn(progressPage);
      assert.deepEqual(await wayShown(progressPage.locator('#anTeamRobRecord')), ['记录共识', true, '记录共识至少需要两位不同评估者的评估，当前有 1 份。']);
      await progressPage.locator('#anTeamRobRecord').dispatchEvent('click');
      await progressPage.waitForTimeout(400);
      assert.equal(await progressPage.locator(CONSENSUS).count(), 0, 'no form opened from the comparison either');
      await shot(progressPage, 'team-rob-37-too-few-assessments');
      await progressPage.locator('#anTeamRobTab-overview').click();
      await progressDrawn(progressPage);
    });

    await check('the owner who is an assessor as well is shown the owner\'s own assessments in the progress and the comparison until the owner asks for everyone\'s', async () => {
      await must(team.base + '/collaboration/business-role/' + owner.userId, { method: 'PUT', token: owner.token, body: { business_role: 'coder' } });
      /* The page is opened afresh in the owner's own session. */
      const assessor = await open(browser, owner.token);
      pages.push(assessor);
      const network = watchAnswers(assessor);
      await pickTheTask(assessor, team);
      await learned(assessor);
      const seen = await review(assessor);
      note('the owner who is an assessor sees', seen);
      assert.equal(seen.role, 'owner');
      assert.deepEqual(seen.tabs.map(text => text.trim()), [SENTENCES.zh.mine, ...SENTENCES.zh.view], 'the owner\'s own assessments come first');
      await settled(assessor, 'owner');
      /* The owner records an assessment of the River study, with a word of the owner's own. */
      const wordC = wordOf('Capri');
      await waitFor(assessor, () => document.querySelectorAll('#anTeamRobMine tbody tr').length >= 2, 'the list of the owner\'s own assessments');
      await assessor.locator('#anTeamRobAct-0-start').click();
      await waitFor(assessor, () => !document.getElementById('anTeamRobForm').hidden, 'the form of the owner\'s assessment');
      await fillWithWord(assessor, wordC);
      await assessor.locator('#anTeamRobSave').click();
      await waitFor(assessor, () => document.getElementById('anTeamRobForm').hidden
        && document.querySelector('#anTeamRobMine tbody tr:nth-child(1) .an-team-rob-state')?.textContent === '第 1 版',
        'the owner\'s assessment is saved and listed as revision 1');
      /* The progress shows the owner's own column only, and says why. */
      await assessor.locator('#anTeamRobTab-overview').click();
      await progressDrawn(assessor);
      const folded = await progressShown(assessor);
      note('the progress as the owner who is an assessor sees it at first', folded);
      assert.deepEqual(folded.head, ['研究', '结果范围（比较 × 结局 × 时间点）', '评估工具和版本', owner.username, '共识', '状态', '操作'],
        'the owner\'s own column only');
      assert.equal(folded.summary, '共 2 个研究范围，已达成共识 0 个，可核对 0 个，评估未完成 2 个。', 'the others\' assessments are not counted');
      assert.deepEqual(folded.rows.map(row => [row.cells[0], row.cells[3], row.cells.at(-2)]),
        [['River study', '已评', '待完成评估（1/2）'], ['Mountain study', '未评', '待完成评估（0/2）']]);
      assert.equal(await shown(assessor, '#anTeamRobOwnerHint'), true, 'the reason is said');
      assert.equal((await assessor.locator('#anTeamRobOwnerHint').textContent()).trim(),
        '任务负责人可查看所有人的评估。下方默认仅显示本人的评估。');
      assert.equal(await shown(assessor, '#anTeamRobShowAll'), true, 'and the way to ask for everyone\'s assessments');
      assert.equal((await assessor.locator('#anTeamRobShowAll').textContent()).trim(), '查看所有人的评估');
      /* Nothing of the two coders' assessments on the owner's page. */
      for (const word of [wordA, wordB]) assert.deepEqual(await wordOnPage(assessor, word), NOWHERE, word);
      /* The server answers the owner every assessment: the words of the two coders are in that
         answer, in the browser already. The page shows none of them until the owner asks. */
      await network.settle();
      const answered = network.answers.filter(answer => answer.method === 'GET' && answer.route.endsWith(RECORDS)).map(answer => answer.text).join('\n');
      note('the answers of the list of the records to the owner hold the words of the two coders',
        { firstCodersWord: answered.includes(wordA), secondCodersWord: answered.includes(wordB) });
      assert.equal(answered.includes(wordA) && answered.includes(wordB), true,
        'the others\' assessments are in the browser already; the page keeps them folded until the owner asks');
      await assessor.locator('#anTeamRobCompare-0').click();
      await comparisonDrawn(assessor);
      const own = await comparisonShown(assessor);
      assert.deepEqual(own.head, ['评估域', owner.username], 'the comparison shows the owner\'s own assessment only');
      assert.equal(own.text.includes(wordC), true, 'the owner\'s own assessment with its word');
      for (const word of [wordA, wordB]) assert.equal(own.text.includes(word), false);
      await shot(assessor, 'team-rob-33-owner-assessor-folded');
      /* Everyone's, once the owner asks. */
      await assessor.locator('#anTeamRobTab-overview').click();
      await progressDrawn(assessor);
      await assessor.locator('#anTeamRobShowAll').click();
      await waitFor(assessor, name => [...document.querySelectorAll('#anTeamRobOverview thead th')].some(th => th.textContent.trim() === name),
        'the column of the first coder', { arg: coder.username });
      const everyone = await progressShown(assessor);
      note('the progress once the owner asked for everyone\'s', everyone);
      const names = everyone.head.slice(3, -3);
      assert.ok([coder.username, other.username, owner.username].every(name => names.includes(name)),
        'a column per assessor now (the catalog names every coder of the team, assessed or not): ' + names.join(', '));
      assert.equal(everyone.summary, '共 2 个研究范围，已达成共识 0 个，可核对 2 个，评估未完成 0 个。');
      const cellOf = (row, name) => row.cells[3 + names.indexOf(name)];
      assert.deepEqual([cellOf(everyone.rows[0], coder.username), cellOf(everyone.rows[0], other.username), cellOf(everyone.rows[0], owner.username)],
        ['已评', '未评', '已评'], 'the River study: the first coder and the owner');
      assert.deepEqual(everyone.rows.map(row => row.cells.at(-2)), ['可核对', '可核对']);
      assert.equal(await shown(assessor, '#anTeamRobShowAll'), false, 'asked once is enough while the card is on screen');
      assert.equal(await shown(assessor, '#anTeamRobOwnerHint'), true, 'the reason stays said');
      await shot(assessor, 'team-rob-34-owner-assessor-everyone');
      await assessor.locator('#anTeamRobCompare-1').click();
      await waitFor(assessor, selector => document.querySelectorAll(selector + ' thead th').length === 4, 'the comparison of the Mountain study with both coders', { arg: COMPARE });
      const side = await comparisonShown(assessor);
      assert.equal(side.text.includes(wordA) && side.text.includes(wordB), true, 'now the two coders\' assessments, words and all');
      await network.settle();
      const routes = [...new Set(network.answers.map(answer => sharedRoute(answer.route)))].sort();
      note('the routes of the review the owner\'s page was answered by', routes);
      assert.deepEqual(routes, ['', '/catalog'], 'the catalog, the list of the records and the owner\'s own save, and nothing else of the review');
    });

    await check('on an English interface the adjudicator sees the progress and the comparison in English', async () => {
      const english = await open(browser, adjudicator.token, { language: 'en' });
      pages.push(english);
      await pickTheTask(english, team);
      await learned(english);
      await review(english);
      await settled(english, 'reconciler');
      await progressDrawn(english);
      await cardWhole(english);
      const progress = await progressShown(english);
      note('the progress on an English interface', progress);
      assert.equal(progress.summary, '2 study scopes; 0 with a consensus; 2 ready to compare; 0 still being assessed.');
      assert.deepEqual(progress.head, ['Study', 'Result scope (comparison × outcome × time point)', 'Assessment tool and version',
        ...progress.head.slice(3, -3), 'Consensus', 'Status', 'Actions']);
      assert.deepEqual(progress.rows.map(row => row.cells.at(-2)), ['Ready to compare', 'Ready to compare']);
      await shot(english, 'team-rob-35-progress-english');
      await english.locator('#anTeamRobCompare-1').click();
      await waitFor(english, selector => document.querySelectorAll(selector + ' tbody tr').length === 6, 'the comparison is drawn', { arg: COMPARE });
      const side = await comparisonShown(english);
      assert.equal(side.head[0], 'Assessment domain');
      assert.equal(side.head.at(-1), 'Agreement');
      const differing = side.lines.filter(line => line.differs);
      assert.deepEqual(differing.map(line => line.cells.at(-1)), ['Differs']);
      assert.deepEqual([...differing[0].chips].sort(), ['High', 'Low']);
      assert.equal((await english.locator('label.an-team-rob-check').textContent()).trim(), 'Show only differing domains');
      await shot(english, 'team-rob-36-compare-english');
      /* The chart: in English too the button that asks is on the row of the four controls (sized by
         the widest option of each, they pushed the button to a second row at 1440 pixels wide). */
      await english.locator('#anTeamRobTab-chart').click();
      await waitFor(english, () => !!document.getElementById('anTeamRobChartGo'), 'the controls of the chart');
      const controls = await english.evaluate(() => {
        const box = document.querySelector('#anTeamRobChart .an-team-rob-controls');
        const rect = node => { const at = node.getBoundingClientRect(); return [Math.round(at.left), Math.round(at.top), Math.round(at.right), Math.round(at.bottom)]; };
        return { box: rect(box), picks: [...box.querySelectorAll('select')].map(rect), go: rect(document.getElementById('anTeamRobChartGo')) };
      });
      note('the controls of the chart on an English interface at 1440 pixels', controls);
      assert.equal(controls.picks.length, 4, 'four controls');
      assert.ok(controls.picks.every(at => Math.abs(at[1] - controls.picks[0][1]) <= 1), 'the four controls are on one row: ' + JSON.stringify(controls));
      assert.ok(controls.go[1] >= controls.picks[0][1] - 1 && controls.go[1] <= controls.picks[0][1] + 12 && controls.go[3] <= controls.box[2] + 1,
        'the button that asks is on the row of the controls, inside the card: ' + JSON.stringify(controls));
      /* The result scope and the tool are named at length: two shares of the width each, one for each of the others. */
      const widths = controls.picks.map(at => at[2] - at[0]);
      note('the width of the four controls of the chart on an English interface at 1440 pixels', widths);
      assert.ok(widths[0] > widths[2] + 30 && widths[1] > widths[3] + 30 && widths[0] >= widths[2] && widths[1] >= widths[3],
        'the result scope and the tool are wider than the two others by a share: ' + JSON.stringify(widths));
      await shot(english, 'team-rob-84-chart-controls-english', { whole: true });
    });

    let consensusPage, noteWord;
    await check('the adjudicator records a consensus of the Mountain study: the form opens from the row of the progress, a source serves as the draft, one source fills one domain, what is left empty is marked red and nothing is sent, and what is sent is the contract\'s', async () => {
      consensusPage = await open(browser, adjudicator.token);
      pages.push(consensusPage);
      const sent = watchConsensus(consensusPage);
      await pickTheTask(consensusPage, team);
      await learned(consensusPage);
      await review(consensusPage);
      await settled(consensusPage, 'reconciler');
      await progressDrawn(consensusPage);
      assert.deepEqual(await wayShown(consensusPage.locator('#anTeamRobRecord-1')), ['记录共识', false, ''], 'the way to a consensus on the row that can be recorded');
      await consensusPage.locator('#anTeamRobRecord-1').click();
      await tabChosen(consensusPage, '共识记录');
      await formOnScreen(consensusPage);
      let form = await formShown(consensusPage);
      note('the form that records a consensus, as it opens', form);
      assert.equal(form.heading, '记录共识');
      assert.deepEqual(form.sources, [{ text: coder.username + ' · 第 2 版', checked: true, stale: false }, { text: other.username + ' · 第 2 版', checked: true, stale: false }],
        'the two sources, kept at first');
      assert.deepEqual(form.drafts, ['以「' + coder.username + '」的评估为底稿', '以「' + other.username + '」的评估为底稿']);
      const order = [coder.username, other.username].sort((a, b) => a.localeCompare(b));
      assert.deepEqual(form.head, ['评估域', ...order, '共识 *']);
      const at = name => form.head.indexOf(name) - 1;
      assert.deepEqual(await focusOn(consensusPage), { id: 'anTeamRobTab-consensus', field: '' }, 'the focus is on the tab chosen');
      assert.deepEqual(sent, []);
      await shot(consensusPage, 'team-rob-38-record-consensus-form', {whole: true});
      /* A source not kept: its column goes from the head and from every line, and the way to start from
         it is not offered, while the controls of the consensus stay the nodes they are and the focus
         stays on the box; kept again, the column is back. */
      const control = consensusPage.locator('#anTeamRobConsensus [data-an-team-field="cdomain:randomization process"]');
      await control.evaluate(node => { node.setAttribute('data-probe-kept', 'yes'); });
      const boxOf = consensusPage.locator('[data-an-team-field="csources"] input').nth(at(other.username));
      await boxOf.uncheck();
      form = await formShown(consensusPage);
      assert.deepEqual(form.head, ['评估域', coder.username, '共识 *'], 'the column of the source not kept is gone from the head');
      assert.deepEqual(form.sources.map(source => source.checked), [true, false]);
      assert.equal(await consensusPage.locator('#anTeamRobConsensus tbody tr').first().locator('td.an-team-rob-given').count(), 1, 'and from every line: the cell of the source kept only');
      assert.deepEqual(await consensusPage.locator('[id^="anTeamRobBase-"]').evaluateAll(nodes => nodes.map(node => node.disabled)), [false, true],
        'the way to start from the source not kept is not offered; the other is');
      assert.equal(await control.getAttribute('data-probe-kept'), 'yes', 'the control of the consensus is the node it was');
      assert.equal(await boxOf.evaluate(node => document.activeElement === node), true, 'the focus is on the box');
      await shot(consensusPage, 'team-rob-38b-record-consensus-source-not-kept', {whole: true});
      await boxOf.check();
      form = await formShown(consensusPage);
      assert.deepEqual(form.head, ['评估域', ...order, '共识 *'], 'kept again: the column is back');
      assert.equal(await consensusPage.locator('#anTeamRobConsensus tbody tr').first().locator('td.an-team-rob-given').count(), 2);
      assert.deepEqual(await consensusPage.locator('[id^="anTeamRobBase-"]').evaluateAll(nodes => nodes.map(node => node.disabled)), [false, false]);
      assert.equal(await control.getAttribute('data-probe-kept'), 'yes', 'and the control of the consensus is still the node it was');
      await control.evaluate(node => { node.removeAttribute('data-probe-kept'); });
      /* Save with everything left empty: every empty control is marked red, the first is said and
         has the focus, and nothing is sent. */
      await consensusPage.locator('#anTeamRobConsensusSave').click();
      await waitFor(consensusPage, () => document.getElementById('anTeamRobConsensusStatus').textContent !== '', 'the form says what is empty');
      form = await formShown(consensusPage);
      assert.deepEqual(form.invalid, [...DOMAINS.flatMap(key => ['cdomain:' + key, 'crationale:' + key]), 'coverall', 'coverall_rationale', 'csource', 'consensus_rationale']);
      assert.equal(form.status, '请选择「随机化过程」的判定。', 'the first empty control of the form, as it is laid out, is said');
      assert.deepEqual(await focusOn(consensusPage), { id: '', field: 'cdomain:randomization process' }, 'the focus is on the first empty control');
      assert.deepEqual(sent, [], 'nothing is sent while something is empty');
      /* A source as the draft: everything is filled where it is and the focus stays on the button. */
      const mine = await listedTo(coder.token, 'TR-S2', coder.username), theirs = await listedTo(other.token, 'TR-S2', other.username);
      await consensusPage.locator('#anTeamRobBase-' + at(other.username)).click();
      form = await formShown(consensusPage);
      assert.deepEqual(DOMAINS.map(key => form.values['cdomain:' + key]), DOMAINS.map(key => theirs.domains[key].judgement), 'the judgements of the source');
      assert.deepEqual(DOMAINS.map(key => form.values['crationale:' + key]), DOMAINS.map(key => theirs.domains[key].rationale), 'and its reasons');
      assert.deepEqual([form.values.coverall, form.values.coverall_rationale, form.values.csource], [theirs.overall.judgement, theirs.overall.rationale, theirs.source.report_id],
        'the overall judgement and the report of the source');
      assert.deepEqual(form.invalid, ['consensus_rationale'], 'the marks go with what was filled; the note is still to be written');
      assert.deepEqual(await focusOn(consensusPage), { id: 'anTeamRobBase-' + at(other.username), field: '' }, 'the focus stays on the button of the draft');
      /* One source for one domain: the judgement and the reason of the first coder for the outcome
         domain; the focus stays on "use this one". */
      const use = consensusPage.locator('#anTeamRobUse-' + DOMAINS.indexOf('measurement of outcome') + '-' + at(coder.username));
      await use.click();
      form = await formShown(consensusPage);
      assert.deepEqual([form.values['cdomain:measurement of outcome'], form.values['crationale:measurement of outcome']],
        [mine.domains['measurement of outcome'].judgement, mine.domains['measurement of outcome'].rationale]);
      assert.equal(form.values['cdomain:missing outcome data'], theirs.domains['missing outcome data'].judgement, 'the other domains keep the draft');
      assert.deepEqual(await focusOn(consensusPage), { id: await use.getAttribute('id'), field: '' }, 'the focus stays on the button');
      /* The note must be written: asked for, marked, and still nothing sent. */
      await consensusPage.locator('#anTeamRobConsensusSave').click();
      await waitFor(consensusPage, () => document.getElementById('anTeamRobConsensusStatus').textContent === '请填写共识说明。', 'the note is asked for');
      assert.deepEqual((await formShown(consensusPage)).invalid, ['consensus_rationale']);
      assert.deepEqual(await focusOn(consensusPage), { id: '', field: 'consensus_rationale' }, 'the focus is on the note');
      assert.deepEqual(sent, []);
      await shot(consensusPage, 'team-rob-39-record-consensus-filled', {whole: true});
      /* The note written: one request, whose body is exactly an assessment and the ids of its sources. */
      noteWord = wordOf('Consensus');
      const written = 'Agreed on a call: the outcome was measured the same way in both arms. ' + noteWord;
      await consensusPage.locator(field('consensus_rationale')).fill(written);
      await consensusPage.locator('#anTeamRobConsensusSave').click();
      await listOnScreen(consensusPage);
      assert.equal(sent.length, 1, 'one request');
      assert.deepEqual([sent[0].method, sent[0].route], ['POST', '/consensus']);
      const body = sent[0].body;
      note('the body that records the consensus', { keys: Object.keys(body), sources: body.source_record_ids, assessment: { ...body.assessment, domains: Object.keys(body.assessment.domains) } });
      assert.deepEqual(Object.keys(body), ['assessment', 'source_record_ids']);
      for (const name of ['record_id', 'revision', 'reviewer_id', 'created_by', 'updated_by', 'reconciled_by', 'source_record_ids', 'source_assessments']) {
        assert.equal(name in body.assessment, false, 'the storage assigns ' + name);
      }
      assert.equal(body.assessment.record_kind, 'consensus');
      assert.ok(body.assessment.consensus_set_id, 'the set is named');
      assert.deepEqual([...body.source_record_ids].sort(), [mine.record_id, theirs.record_id].sort(), 'the two sources of the row');
      assert.deepEqual(Object.keys(body.assessment.domains), DOMAINS, 'every assessment domain is given');
      for (const key of DOMAINS) {
        const source = key === 'measurement of outcome' ? mine : theirs;
        assert.deepEqual(body.assessment.domains[key], { status: 'recorded', judgement: source.domains[key].judgement, rationale: source.domains[key].rationale }, key);
      }
      assert.deepEqual(body.assessment.overall, { judgement: theirs.overall.judgement, rationale: theirs.overall.rationale });
      assert.deepEqual(body.assessment.source, { report_id: theirs.source.report_id, locator: theirs.source.locator });
      assert.deepEqual(body.assessment.result_links.map(link => [link.result_id, String(link.effect_version_id)]),
        theirs.result_links.map(link => [link.result_id, String(link.effect_version_id)]), 'the exact result versions of its sources');
      assert.equal(body.assessment.consensus_rationale, written);
      /* The list: the consensus as the server kept it, the focus on its row. The list sits in the
         card's own scroll container, which can be focused and is named (the analysis page's script
         gives these only to the tables it wraps itself). */
      assert.deepEqual(await consensusPage.locator('#anTeamRobConsensus .rf-table-scroll').evaluate(node => [node.tabIndex, node.getAttribute('aria-label')]),
        [0, '表格可横向滚动'], 'the scroll container of the list can be focused and is named');
      const first = await consensusTo(adjudicator.token, 'consensus');
      assert.equal(first.revision, 1);
      assert.equal(first.reconciled_by, adjudicator.username);
      assert.deepEqual(first.source_record_ids, body.source_record_ids);
      const list = await consensusShown(consensusPage);
      note('the list of the consensus records after the first save', list);
      assert.equal(list.status, '共识已保存（第 1 版）。');
      assert.deepEqual(list.head, ['研究', '结果范围（比较 × 结局 × 时间点）', '评估工具和版本', '来源评估', '共识', '状态', '操作']);
      assert.equal(list.rows.length, 1);
      const [row] = list.rows;
      assert.equal(row.state, 'done');
      assert.match(row.cells[0], /^Mountain study/);
      /* When: the server's time (UTC with its offset) in the machine's own time zone. */
      const ofMountain = (await must(team.base + RECORDS, { token: adjudicator.token })).records.find(item => item.record_kind === 'consensus' && item.study_id === 'TR-S2');
      const local = new Date(new Date(ofMountain.updated_at).getTime() - new Date(ofMountain.updated_at).getTimezoneOffset() * 60000), two = value => String(value).padStart(2, '0');
      assert.equal(row.cells[0], 'Mountain study' + adjudicator.username + ' · ' + [local.getUTCFullYear(), two(local.getUTCMonth() + 1), two(local.getUTCDate())].join('-') + ' ' + two(local.getUTCHours()) + ':' + two(local.getUTCMinutes()),
        'who recorded it and when, in the machine\'s own time zone (the server wrote ' + ofMountain.updated_at + ')');
      assert.deepEqual(row.cells.slice(1, 3), ['Treatment vs control · Mortality · 12 months', 'RoB 2 · 2019-08-22 · 分配效应']);
      const named = record => record.source_assessments.map(item => item.reviewer_id + '（第 ' + item.revision + ' 版）').join('、');
      assert.equal(row.cells[3], named(first), 'the sources as the server kept them');
      assert.equal(row.cells[4], '第 1 版' + written);
      assert.equal(row.cells[5], '已达成共识');
      assert.deepEqual(row.buttons.map(button => [button.id, button.text, button.disabled]), [['anTeamRobConsensus-0-revise', '修改共识', false], ['anTeamRobConsensus-0-compare', '并排核对', false]]);
      assert.deepEqual(await focusOn(consensusPage), { id: 'anTeamRobConsensus-0-revise', field: '' }, 'the focus is on the row of the consensus in the list');
      await shot(consensusPage, 'team-rob-40-consensus-recorded');
      /* The progress says so. */
      await consensusPage.locator('#anTeamRobTab-overview').click();
      await progressDrawn(consensusPage);
      const progress = await progressShown(consensusPage);
      assert.deepEqual(progress.rows.map(row => [row.cells[0], row.cells.at(-3), row.cells.at(-2)]), [['River study', '—', '可核对'], ['Mountain study', '第 1 版', '已达成共识']]);
      assert.equal(progress.summary, '共 2 个研究范围，已达成共识 1 个，可核对 1 个，评估未完成 0 个。');
      assert.deepEqual(await wayShown(consensusPage.locator('#anTeamRobRecord-1')), ['修改共识', false, ''], 'the way on the row is now the way to revise it');
    });

    await check('the owner who is not an adjudicator sees the consensus in the progress and in the list, but every way to record or revise one is grey and says why, in the words of the banner; the server refuses the owner\'s own request', async () => {
      const why = '如需记录或修改共识，请先在成员管理中为自己设置「核对员」角色。';
      /* The page is opened afresh in the owner's own session (the owner took the role of an assessor
         earlier and holds no role of an adjudicator). */
      const page = await open(browser, owner.token);
      pages.push(page);
      await pickTheTask(page, team);
      await learned(page);
      await review(page);
      await settled(page, 'owner');
      await page.locator('#anTeamRobTab-overview').click();
      await progressDrawn(page);
      const banner = (await page.locator(BANNER).textContent()).trim();
      assert.equal(banner, '您是任务负责人兼评估者，可填写个人评估。如需记录或修改共识，请先在成员管理中为自己设置「核对员」角色。');
      for (const sentence of [banner, why]) assert.ok(sentence.includes('成员管理') && sentence.includes('记录或修改共识'), 'both say where the role is chosen and what it is for: ' + sentence);
      const ways = await page.locator(OVERVIEW + ' [id^="anTeamRobRecord-"]').evaluateAll(nodes => nodes.map(node => [node.disabled, node.title]));
      note('the ways to a consensus on the progress of the owner who is not an adjudicator', ways);
      assert.deepEqual(ways, [[true, why], [true, why]]);
      assert.equal((await page.locator('#anTeamRobRecordWhy').textContent()).trim(), why, 'the reason is said under the table');
      await page.locator('#anTeamRobRecord-1').dispatchEvent('click');
      await page.waitForTimeout(400);
      assert.equal(await page.locator(CONSENSUS).count(), 0, 'no form opened');
      await shot(page, 'team-rob-41-owner-cannot-record-progress');
      /* The list of the consensus records: the consensus is there, the way to revise it is grey. */
      await page.locator('#anTeamRobTab-consensus').click();
      await listOnScreen(page);
      const list = await consensusShown(page);
      note('the list of the consensus records as the owner who is not an adjudicator sees it', list);
      assert.equal(list.rows.length, 1);
      assert.ok(list.rows[0].cells[0].startsWith('Mountain study' + adjudicator.username), 'the study, and who recorded it: ' + list.rows[0].cells[0]);
      assert.deepEqual(list.rows.map(row => [row.state, row.cells[5]]), [['done', '已达成共识']]);
      assert.deepEqual(list.rows[0].buttons[0], { id: 'anTeamRobConsensus-0-revise', text: '修改共识', disabled: true, title: why });
      assert.equal(list.why, why, 'the reason is said under the list too');
      await page.locator('#anTeamRobConsensus-0-revise').dispatchEvent('click');
      await page.waitForTimeout(400);
      assert.equal(await page.locator('#anTeamRobConsensus [data-an-team-field="consensus_rationale"]').count(), 0, 'no form opened');
      await shot(page, 'team-rob-42-owner-cannot-record-list');
      /* The server itself: the owner's session is refused before anything is read. */
      const first = await consensusTo(adjudicator.token, 'consensus');
      const call = async (route, method, body) => {
        const answer = await http(team.base + RECORDS + route, { method, token: owner.token, body });
        return { status: answer.status, code: answer.data?.error_code || answer.data?.detail?.error_code || null };
      };
      /* Even a body that would be valid: the owner's session is refused before anything is read. */
      const { record_id, revision, reconciled_by, created_by, updated_by, source_record_ids, source_assessments, ...assessment } = first;
      const tried = { record: await call('/consensus', 'POST', { source_record_ids: first.source_record_ids, assessment }),
        revise: await call('/consensus/' + encodeURIComponent(first.record_id) + '?expected_revision=' + first.revision, 'PATCH', { source_record_ids: first.source_record_ids, assessment }) };
      note('what the routes of the consensus answer the owner', tried);
      assert.deepEqual(tried, { record: { status: 403, code: 'rob_access_denied' }, revise: { status: 403, code: 'rob_access_denied' } },
        'recording or revising a consensus is refused to the owner');
    });

    await check('a source assessment changed after the consensus was recorded: the progress and the list say the consensus is out of date, with the revisions; the adjudicator revises it and it is saved as the next revision of the same consensus', async () => {
      /* The second coder revises the Mountain study once more, in the coder's own session. */
      await review(pageB);
      await settled(pageB, 'coder');
      await waitFor(pageB, () => document.querySelectorAll('#anTeamRobMine tbody tr').length >= 2, 'the list of the second coder');
      await pageB.locator('#anTeamRobAct-1-edit').click();
      await waitFor(pageB, () => !document.getElementById('anTeamRobForm').hidden, 'the form of the second coder\'s assessment');
      await pageB.locator(field('domain:measurement of outcome')).selectOption('low');
      await pageB.locator(field('rationale:measurement of outcome')).fill('Read again with the second author; the outcome was blinded (' + wordB + ').');
      await pageB.locator('#anTeamRobSave').click();
      await waitFor(pageB, () => document.getElementById('anTeamRobForm').hidden
        && document.querySelector('#anTeamRobMine tbody tr:nth-child(2) .an-team-rob-state').textContent === '第 3 版',
        'the third revision of the second coder is saved and listed');
      const third = await listedTo(other.token, 'TR-S2', other.username);
      assert.equal(third.revision, 3);
      /* The adjudicator leaves the card and comes back to it: the progress says the consensus is
         behind its assessments. */
      const sent = watchConsensus(consensusPage);
      await comeBack(consensusPage, 'reconciler');
      await consensusPage.locator('#anTeamRobTab-overview').click();
      await progressDrawn(consensusPage);
      const progress = await progressShown(consensusPage);
      note('the progress with a consensus behind its assessments', progress);
      const stored = (await must(team.base + RECORDS, { token: adjudicator.token })).records.map(row => [row.record_kind, row.study_id, row.revision, row.reviewer_id || row.consensus_set_id]);
      note('the records the server answers the adjudicator with a consensus behind its assessments', stored);
      assert.deepEqual(progress.rows.map(row => [row.cells[0], row.cells.at(-3), row.cells.at(-2)]), [['River study', '—', '可核对'], ['Mountain study', '第 1 版', '评估已变更，需更新共识']],
        'the records the server answers: ' + JSON.stringify(stored));
      assert.equal(progress.summary, '共 2 个研究范围，已达成共识 0 个，可核对 1 个，评估未完成 0 个。', 'a consensus behind its assessments is none of the three');
      assert.deepEqual(await wayShown(consensusPage.locator('#anTeamRobRecord-1')), ['修改共识', false, '']);
      await shot(consensusPage, 'team-rob-43-consensus-out-of-date');
      /* The list says it with the revisions. */
      await consensusPage.locator('#anTeamRobTab-consensus').click();
      await listOnScreen(consensusPage);
      const stale = await consensusShown(consensusPage);
      note('the list with a consensus behind its assessments', stale);
      assert.deepEqual(stale.rows.map(row => [row.state, row.cells[5], row.notes]),
        [['stale', '评估已变更，需更新共识' + '记录共识后，该评估已更新。当前为第 3 版，共识引用的是第 2 版。请重新核对并修改共识。',
          ['记录共识后，该评估已更新。当前为第 3 版，共识引用的是第 2 版。请重新核对并修改共识。']]]);
      const first = await consensusTo(adjudicator.token, 'consensus');
      assert.equal(first.revision, 1);
      const named = record => record.source_assessments.map(item => item.reviewer_id + '（第 ' + item.revision + ' 版）').join('、');
      assert.equal(stale.rows[0].cells[3], named(first), 'the sources as the consensus used them');
      await shot(consensusPage, 'team-rob-44-consensus-out-of-date-list');
      /* Revise: the form comes with the consensus as it is and its own sources as they are now, in
         their order; the one that changed is said. */
      await consensusPage.locator('#anTeamRobConsensus-0-revise').click();
      await formOnScreen(consensusPage);
      let form = await formShown(consensusPage);
      note('the form that revises a consensus', form);
      assert.equal(form.heading, '修改共识 · 第 1 版');
      const said = '记录共识后，该评估已更新。当前为第 3 版，共识引用的是第 2 版。请重新核对并修改共识。';
      const asNow = first.source_record_ids.map(id => {
        const was = first.source_assessments.find(item => item.record_id === id), changed = was.reviewer_id === third.reviewer_id;
        return { text: was.reviewer_id + ' · 第 ' + (changed ? third.revision : was.revision) + ' 版' + (changed ? ' · ' + said : ''), checked: null, stale: changed };
      });
      assert.deepEqual(form.sources, asNow, 'the sources of the consensus cannot be chosen; the one that changed is said');
      assert.equal(form.sources.filter(source => source.stale).length, 1);
      assert.deepEqual([...form.head].sort(), ['评估域', coder.username, other.username, '共识 *'].sort());
      assert.deepEqual(form.invalid, []);
      assert.equal(form.values.consensus_rationale, first.consensus_rationale, 'the note as it was saved');
      assert.deepEqual(DOMAINS.map(key => form.values['cdomain:' + key]), DOMAINS.map(key => first.domains[key].judgement), 'the judgements as they were saved');
      assert.deepEqual(await focusOn(consensusPage), { id: 'anTeamRobTab-consensus', field: '' }, 'the focus is on the tab chosen');
      await shot(consensusPage, 'team-rob-45-revise-consensus-form', {whole: true});
      /* The source that changed shows its new judgement and its new reason. */
      await consensusPage.locator(field('crationale:measurement of outcome')).fill('Agreed after the second coder read the report again (' + wordB + ').');
      const again = 'Revised after the third revision of the second coder\'s assessment.';
      await consensusPage.locator(field('consensus_rationale')).fill(again);
      await checkLeaveGuard(consensusPage, 'consensus_rationale', 'team-rob-consensus-stay');
      await consensusPage.locator('#anTeamRobConsensusSave').click();
      await waitFor(consensusPage, () => document.getElementById('anTeamRobConsensusStatus').textContent === '共识已保存（第 2 版）。', 'the revision is saved');
      await listOnScreen(consensusPage);
      assert.equal(sent.length, 1, 'one request');
      assert.deepEqual([sent[0].method, sent[0].route], ['PATCH', '/consensus/' + encodeURIComponent(first.record_id) + '?expected_revision=1']);
      assert.deepEqual(Object.keys(sent[0].body), ['assessment', 'source_record_ids']);
      assert.equal(sent[0].body.assessment.consensus_set_id, first.consensus_set_id, 'the same consensus');
      assert.deepEqual(sent[0].body.source_record_ids, first.source_record_ids, 'the sources of the consensus, in their order');
      const second = await consensusTo(adjudicator.token, 'consensus');
      assert.deepEqual([second.record_id, second.revision, second.consensus_rationale, second.consensus_set_id], [first.record_id, 2, again, first.consensus_set_id]);
      assert.deepEqual(second.source_assessments.map(row => row.record_id), first.source_record_ids, 'the sources of the consensus, in their order');
      assert.deepEqual(Object.fromEntries(second.source_assessments.map(row => [row.reviewer_id, row.revision])), {[coder.username]: 2, [other.username]: 3}, 'as they are now');
      const list = await consensusShown(consensusPage);
      assert.equal(list.status, '共识已保存（第 2 版）。');
      assert.deepEqual(list.rows.map(row => [row.state, row.cells[4], row.cells[5], row.notes]), [['done', '第 2 版' + again, '已达成共识', []]]);
      assert.equal(list.rows[0].cells[3], named(second), 'the sources as they are now');
      assert.deepEqual(await focusOn(consensusPage), { id: 'anTeamRobConsensus-0-revise', field: '' }, 'the focus is on the row of the consensus in the list');
      await shot(consensusPage, 'team-rob-46-consensus-revised');
      await consensusPage.locator('#anTeamRobTab-overview').click();
      await progressDrawn(consensusPage);
      const after = await progressShown(consensusPage);
      assert.deepEqual(after.rows.map(row => [row.cells[0], row.cells.at(-3), row.cells.at(-2)]), [['River study', '—', '可核对'], ['Mountain study', '第 2 版', '已达成共识']]);
      assert.equal(after.summary, '共 2 个研究范围，已达成共识 1 个，可核对 1 个，评估未完成 0 个。');
    });

    await check('on an English interface the list of the consensus records and the form that revises one speak English', async () => {
      await comeBack(english, 'reconciler');
      await progressDrawn(english);
      assert.deepEqual((await progressShown(english)).rows.map(row => row.cells.at(-2)), ['Ready to compare', 'Consensus recorded']);
      assert.deepEqual(await wayShown(english.locator('#anTeamRobRecord-1')), ['Revise consensus', false, '']);
      await english.locator('#anTeamRobTab-consensus').click();
      await listOnScreen(english);
      const list = await consensusShown(english);
      note('the list of the consensus records on an English interface', list);
      assert.deepEqual(list.head, ['Study', 'Result scope (comparison × outcome × time point)', 'Assessment tool and version', 'Source assessments', 'Consensus', 'Status', 'Actions']);
      assert.deepEqual(list.rows.map(row => [row.state, row.cells[5]]), [['done', 'Consensus recorded']]);
      assert.deepEqual(list.rows[0].buttons.map(button => [button.text, button.disabled]), [['Revise consensus', false], ['Compare side by side', false]]);
      await shot(english, 'team-rob-47-consensus-list-english');
      await english.locator('#anTeamRobConsensus-0-revise').click();
      await formOnScreen(english);
      const form = await formShown(english);
      assert.equal(form.heading, 'Revise consensus · Revision 2');
      assert.deepEqual(await english.locator('#anTeamRobConsensus .rf-table-scroll').evaluate(node => [node.tabIndex, node.getAttribute('aria-label')]),
        [0, 'Scrollable table'], 'the scroll container of the form can be focused and is named in English');
      assert.deepEqual(form.drafts, ['Start from the assessment by ' + coder.username, 'Start from the assessment by ' + other.username]);
      assert.equal(form.head.at(-1), 'Consensus *');
      assert.equal(form.head[0], 'Assessment domain');
      assert.equal((await english.locator(CONSENSUS + ' .an-team-rob-label').textContent()).trim(), 'Source assessments');
      await shot(english, 'team-rob-48-revise-consensus-form-english', {whole: true});
      /* Cancel with nothing typed: the list is back without a word. */
      await english.locator('#anTeamRobConsensusCancel').click();
      await listOnScreen(english);
      assert.equal(await english.locator('#rf-confirm-dialog:visible').count(), 0, 'no question was asked');
    });

    await check('a revision that met a consensus changed in another window is said with the way to read again; what was typed stays, and is given up for the consensus as it is now only on the owner\'s word', async () => {
      /* The same adjudicator in a second window revises the consensus once more. */
      const elsewhere = 'Revised in another window (' + wordOf('Elsewhere') + ').';
      const secondWindow = await open(browser, adjudicator.token);
      pages.push(secondWindow);
      await pickTheTask(secondWindow, team);
      await learned(secondWindow);
      await review(secondWindow);
      await settled(secondWindow, 'reconciler');
      await secondWindow.locator('#anTeamRobTab-consensus').click();
      await listOnScreen(secondWindow);
      await secondWindow.locator('#anTeamRobConsensus-0-revise').click();
      await formOnScreen(secondWindow);
      await secondWindow.locator(field('consensus_rationale')).fill(elsewhere);
      await secondWindow.locator('#anTeamRobConsensusSave').click();
      await waitFor(secondWindow, () => document.getElementById('anTeamRobConsensusStatus').textContent === '共识已保存（第 3 版）。', 'the consensus is revised in the second window');
      /* The first window still holds revision 2: its revision meets the change. */
      const sent = watchConsensus(consensusPage);
      const second = await consensusTo(adjudicator.token, 'consensus');
      await consensusPage.locator('#anTeamRobTab-consensus').click();
      await listOnScreen(consensusPage);
      await consensusPage.locator('#anTeamRobConsensus-0-revise').click();
      await formOnScreen(consensusPage);
      assert.equal((await formShown(consensusPage)).heading, '修改共识 · 第 2 版', 'the first window knows revision 2 only');
      await consensusPage.locator(field('consensus_rationale')).fill('Typed in the first window.');
      await consensusPage.locator('#anTeamRobConsensusSave').click();
      await waitFor(consensusPage, () => document.getElementById('anTeamRobConsensusStatus').textContent.startsWith('该评估已在其他位置修改，请重新载入。'), 'the conflict is said');
      assert.equal(sent.length, 1);
      assert.deepEqual([sent[0].method, sent[0].route], ['PATCH', '/consensus/' + encodeURIComponent(second.record_id) + '?expected_revision=2']);
      assert.equal(await consensusPage.locator('#anTeamRobConsensusReload').count(), 1, 'the way to read the records again is offered');
      assert.equal(await consensusPage.locator(field('consensus_rationale')).inputValue(), 'Typed in the first window.', 'what was typed stays');
      await shot(consensusPage, 'team-rob-49-revision-conflict');
      /* Reading again gives up what was typed: only on the owner's word. */
      await consensusPage.locator('#anTeamRobConsensusReload').click();
      await confirmDialog(consensusPage);
      await waitFor(consensusPage, () => document.querySelector('#anTeamRobConsensus')?.children[0].textContent === '修改共识 · 第 3 版', 'the form shows the consensus as it is now');
      assert.equal(await consensusPage.locator(field('consensus_rationale')).inputValue(), elsewhere);
      assert.deepEqual((await formShown(consensusPage)).invalid, []);
      await consensusPage.locator('#anTeamRobConsensusCancel').click();
      await listOnScreen(consensusPage);
    });

    await closePages(pages.filter(p => !p.isClosed() && ![mine, pageB, english].includes(p)));

    /* ---- The chart. The adjudicator draws the chart of the consensus: one request with the exact
     * current results of the result scope, a traffic-light table with a colour and a word in every
     * cell, the bars, what could not be charted with why, and as many rows as the progress counts as
     * agreed. The chart of one coder, the focus kept on the control that changed, and the two
     * downloads as files. The owner who is not an adjudicator draws the chart too. The same on an
     * English interface, and on a narrow screen and in forced colours the words stay. Two consensus
     * records of one study: one row per study is refused, said with the study, and one row per
     * assessment is offered and drawn. The page of a coder asks nothing of the chart (the check
     * after). Five checks. ---- */
    const CHART_BOX = '#anTeamRobChart';
    const chartShown = page => page.evaluate(selector => {
      const box = document.querySelector(selector), table = box?.querySelector('table');
      const text = id => document.getElementById(id)?.textContent || '';
      const pick = id => { const node = document.getElementById(id); return node ? { value: node.value, options: [...node.querySelectorAll('option')].map(option => [option.value, option.textContent.trim()]) } : null; };
      return { caption: text('anTeamRobChartCaption'), status: text('anTeamRobChartStatus'),
        hint: [...(box?.querySelectorAll('#anTeamRobChartBody > p') || [])].map(node => node.textContent.trim()).find(value => /^请选择结果范围|^Choose the result scope/.test(value)) || '',
        head: table ? [...table.querySelectorAll('thead th')].map(cell => cell.textContent.trim()) : [],
        rows: table ? [...table.querySelectorAll('tbody tr')].map(row => ({ study: row.querySelector('th').textContent.trim(),
          cells: [...row.querySelectorAll('td')].map(cell => ({ tone: [...cell.classList].find(name => name.startsWith('t-')), word: cell.querySelector('.an-team-rob-word').textContent.trim() })) })) : [],
        scroll: table ? [table.parentElement.tabIndex, table.parentElement.getAttribute('aria-label')] : null,
        bars: [...(box?.querySelectorAll('#anTeamRobChartBars .an-team-rob-bar') || [])].map(bar => ({ label: bar.children[0].textContent.trim(), words: bar.children[2].textContent.trim(),
          segments: [...bar.querySelectorAll('[data-an-team-count]')].map(node => [node.getAttribute('data-an-team-judgement'), Number(node.getAttribute('data-an-team-count'))]) })),
        left: text('anTeamRobChartLeft'), pendingTitle: text('anTeamRobChartPendingTitle'),
        pending: [...(box?.querySelectorAll('#anTeamRobChartPending li') || [])].map(item => [...item.children].map(node => node.textContent.trim()).join(' · ')),
        limit: text('anTeamRobRobvisLimit'), ambiguous: text('anTeamRobChartAmbiguous'),
        buttons: [...(box?.querySelectorAll('button') || [])].map(button => [button.id, button.textContent.trim(), button.disabled]),
        picks: Object.fromEntries(['anTeamRobChartScope', 'anTeamRobChartTool', 'anTeamRobChartWhose', 'anTeamRobChartUnit'].map(id => [id, pick(id)])) };
    }, CHART_BOX);
    /* Every request of the page to the chart route: method and body. */
    function watchChart(page) {
      const sent = [];
      page.on('request', request => {
        if (!new URL(request.url()).pathname.endsWith(RECORDS + '/chart')) return;
        sent.push({ method: request.method(), body: request.postData() ? JSON.parse(request.postData()) : null });
      });
      return sent;
    }
    const chartDrawn = (page, rows) => waitFor(page, count => document.querySelectorAll('#anTeamRobChart tbody tr').length === count, 'the traffic-light table with ' + rows + ' row(s)', { arg: rows });
    /* Chooses a tab: on the strip where the strip is shown; where it is not (narrower than 720
       pixels) from the select that stands in for it and says the same. */
    const chooseTab = async (page, key) => {
      /* The tab is waited for: a page just opened may not have drawn the tabs yet. */
      await waitFor(page, key => [...document.querySelectorAll('#anTeamRobTabs [data-an-team-tab], #anTeamRobTabPick option')].some(node => (node.dataset.anTeamTab || node.value) === key), 'the tab is offered', { arg: key });
      if (await page.locator('#anTeamRobTabPick').isVisible()) await page.locator('#anTeamRobTabPick').selectOption(key);
      else await page.locator('#anTeamRobTab-' + key).click();
    };
    const toChart = async page => { await chooseTab(page, 'chart'); await waitFor(page, () => !!document.getElementById('anTeamRobChartGo'), 'the controls of the chart'); };
    /* The part of a file name a label gives: what the page is expected to make of the scope and the tool. */
    const fileNamePart = text => String(text).replace(/[^A-Za-z0-9._-]+/g, '-').replace(/^-+|-+$/g, '');
    const HINT_ZH = '请选择结果范围、评估工具和评估来源，然后点击「生成图表」。', HINT_EN = 'Choose the result scope, the tool and whose judgements, then draw the chart.';
    const ROBVIS_WORDS = /^(Low|Some concerns|High|Moderate|Serious|Critical|No information|Unclear)$/;

    let chartPage, chartRefs, chartTool, chartStem, chartScope;
    await check('the adjudicator draws the chart of the consensus: one request with the exact current results of the result scope, a traffic-light table with a colour and a word in every cell, the bars, and what could not be charted with why; the table has as many rows as the progress counts as agreed', async () => {
      const asked = watchChart(chartPage = await open(browser, adjudicator.token));
      pages.push(chartPage);
      await pickTheTask(chartPage, team);
      await learned(chartPage);
      await review(chartPage);
      await settled(chartPage, 'reconciler');
      await progressDrawn(chartPage);
      const summary = (await progressShown(chartPage)).summary;
      const agreed = Number((summary.match(/已达成共识 (\d+) 个/) || [])[1]);
      note('the summary of the progress when the chart is first drawn', summary);
      const catalog = await must(team.base + RECORDS + '/catalog', { token: adjudicator.token });
      const stratum = catalog.strata.find(item => [item.comparison, item.outcome, item.timepoint].join(' · ') === 'Treatment vs control · Mortality · 12 months');
      const current = stratum.results.filter(item => item.is_current);
      chartRefs = current.map(item => ({ result_id: item.result_id, effect_version_id: item.effect_version_id })).sort((a, b) => a.result_id - b.result_id);
      const consensus = await consensusTo(adjudicator.token, 'consensus');
      assert.ok(consensus, 'a consensus of the Mountain study was recorded by the check before');
      await toChart(chartPage);
      let shown = await chartShown(chartPage);
      const reviewers = [coder.username, other.username, owner.username].sort((a, b) => a.localeCompare(b));
      chartScope = shown.picks.anTeamRobChartScope.options[0][1];
      chartTool = shown.picks.anTeamRobChartTool.options[0][1];
      chartStem = fileNamePart(chartScope) + '-' + fileNamePart(chartTool);
      assert.deepEqual([chartScope, shown.picks.anTeamRobChartScope.options.length, shown.picks.anTeamRobChartTool.options.length], ['Treatment vs control · Mortality · 12 months', 1, 1], 'the one result scope of the review, and one tool');
      assert.match(chartTool, /^RoB 2 · 2019-08-22/);
      assert.deepEqual(shown.picks.anTeamRobChartWhose.options.map(option => option[1]), ['共识', ...reviewers], 'the consensus, then everyone who assessed with the tool');
      assert.deepEqual([shown.picks.anTeamRobChartUnit.value, shown.picks.anTeamRobChartUnit.options.map(option => option[1]), shown.picks.anTeamRobChartWhose.value],
        ['study', ['每项研究一行', '每份评估一行'], 'consensus:' + consensus.consensus_set_id], 'one row per study and the consensus are chosen; the set is named as its records name it');
      assert.deepEqual([shown.hint, shown.status, shown.rows, asked.length, shown.buttons], [HINT_ZH, '', [], 0, [['anTeamRobChartGo', '生成图表', false]]], 'a hint alone, and nothing asked');
      await shot(chartPage, 'team-rob-50-chart-before-drawing', { whole: true });
      await chartPage.locator('#anTeamRobChartGo').click();
      await chartDrawn(chartPage, 1);
      assert.equal(asked.length, 1, 'one request');
      const body = asked[0].body;
      assert.deepEqual([asked[0].method, Object.keys(body).sort()], ['POST', ['framework', 'result_refs', 'selector', 'statistical_unit', 'tool_version', 'variant']]);
      assert.deepEqual(body.result_refs, chartRefs, 'every current result of the scope, at its current version');
      for (const ref of body.result_refs) assert.ok(Number.isInteger(ref.result_id) && Number.isInteger(ref.effect_version_id), 'integers, as the server asks');
      assert.deepEqual([body.framework, body.tool_version, body.variant, body.selector, body.statistical_unit],
        [consensus.framework, consensus.tool_version, consensus.variant, { kind: 'consensus', consensus_set_id: consensus.consensus_set_id }, 'study']);
      shown = await chartShown(chartPage);
      assert.deepEqual([shown.caption, shown.status, shown.hint], [chartScope + ' · ' + chartTool + ' · 共识', '', '']);
      /* The table: the study with a consensus is one row; a column per domain, the overall judgement last; a colour and a word in every cell. */
      assert.deepEqual([shown.head.length, shown.head[0], shown.head.at(-1), shown.rows.map(row => row.study), shown.rows[0].cells.length], [7, '研究', '总体判定', ['Mountain study'], 6]);
      for (const cell of shown.rows[0].cells) {
        assert.match(cell.tone, /^t-(low|mid|high|mute)$/, 'a colour');
        assert.ok(cell.word, 'and a word');
      }
      assert.deepEqual(shown.scroll, [0, '表格可横向滚动'], 'in the card\'s own scroll container, which can be focused and is named');
      /* The bars: a line per domain and the overall judgement; what was not judged has its count. */
      assert.equal(shown.bars.length, 6);
      for (const bar of shown.bars) assert.equal(bar.segments.reduce((sum, segment) => sum + segment[1], 0), 2, bar.label);
      assert.deepEqual([shown.bars.at(-1).label, shown.bars[0].words.includes('未评 1')], ['总体判定', true], 'the study without a consensus counts as not judged');
      /* What could not be charted, and why: the study without a consensus. As many rows as the progress counts as agreed. */
      assert.deepEqual([shown.left, shown.pendingTitle, shown.pending, shown.limit], ['有 1 项研究尚未达成共识，记录共识后方可纳入图表。', '有 1 条记录无法纳入图表', ['River study · 暂无共识'], '']);
      assert.deepEqual([agreed, shown.rows.length], [1, 1], 'the table has as many rows as the progress counts as agreed');
      assert.deepEqual(shown.buttons, [['anTeamRobChartGo', '生成图表', false], ['anTeamRobRobvisCsv', '下载 robvis 导入表（CSV）', false], ['anTeamRobChartJson', '下载图表数据（JSON）', false]]);
      assert.deepEqual(await focusOn(chartPage), { id: 'anTeamRobChartGo', field: '' }, 'the focus is back on the button that asked');
      await shot(chartPage, 'team-rob-51-chart-consensus', { whole: true });
    });

    await check('the chart of one coder has a row per study the coder assessed; a changed choice gives the chart up and keeps the focus on the control, and nothing is asked until the chart is asked for again; the two downloads are files of their own, with the columns robvis takes', async () => {
      const asked = watchChart(chartPage);
      await chartPage.locator('#anTeamRobChartWhose').focus();
      await chartPage.locator('#anTeamRobChartWhose').selectOption({ label: coder.username });
      await waitFor(chartPage, () => document.querySelectorAll('#anTeamRobChart tbody tr').length === 0, 'the chart gives way to the hint');
      let shown = await chartShown(chartPage);
      assert.deepEqual([shown.hint, shown.caption, asked.length, shown.buttons], [HINT_ZH, '', 0, [['anTeamRobChartGo', '生成图表', false]]]);
      assert.deepEqual(await focusOn(chartPage), { id: 'anTeamRobChartWhose', field: '' }, 'the focus stays on the control that changed');
      await chartPage.locator('#anTeamRobChartGo').click();
      await chartDrawn(chartPage, 2);
      shown = await chartShown(chartPage);
      assert.deepEqual([asked.length, asked[0].body.selector, asked[0].body.statistical_unit, asked[0].body.result_refs], [1, { kind: 'reviewer', reviewer_id: coder.username }, 'study', chartRefs]);
      assert.deepEqual([shown.caption, shown.rows.map(row => row.study), shown.left, shown.pendingTitle, shown.limit, shown.pending],
        [chartScope + ' · ' + chartTool + ' · ' + coder.username, ['River study', 'Mountain study'], '', '', '', []], 'every study the coder assessed is a row, and nothing is left out');
      assert.deepEqual(await focusOn(chartPage), { id: 'anTeamRobChartGo', field: '' }, 'the focus is back on the button that asked');
      await shot(chartPage, 'team-rob-52-chart-one-coder', { whole: true });
      /* The two downloads: names of their own, a table with the columns robvis takes and robvis' words, and the answer of the server as it came. */
      const [csv] = await Promise.all([chartPage.waitForEvent('download'), chartPage.locator('#anTeamRobRobvisCsv').click()]);
      const table = fs.readFileSync(await csv.path(), 'utf8');
      note('the robvis import table as it came', table);
      assert.equal(csv.suggestedFilename(), 'robvis-' + chartStem + '.csv');
      assert.ok(table.startsWith('\ufeffStudy,D1,D2,D3,D4,D5,Overall\r\n'), 'the columns of robvis, after the mark of UTF-8');
      const lines = table.slice(1).split('\r\n');
      assert.deepEqual([lines[0], lines.at(-1)], ['Study,D1,D2,D3,D4,D5,Overall', '']);
      assert.deepEqual(lines.slice(1, -1).map(line => line.split(',')[0]), ['TR-S1', 'TR-S2'], 'a row per study assessed, by its id, as robvis takes it');
      for (const line of lines.slice(1, -1)) assert.deepEqual(line.split(',').slice(1).length, 6, 'a word per domain and the overall judgement');
      for (const line of lines.slice(1, -1)) for (const word of line.split(',').slice(1)) assert.match(word, ROBVIS_WORDS);
      const [json] = await Promise.all([chartPage.waitForEvent('download'), chartPage.locator('#anTeamRobChartJson').click()]);
      const answer = JSON.parse(fs.readFileSync(await json.path(), 'utf8'));
      assert.equal(json.suggestedFilename(), 'chart-' + chartStem + '.json');
      assert.deepEqual([answer.schema_version, answer.selection.selector.reviewer_id, answer.selection.statistical_unit, answer.rows.length, answer.rows.every(row => row.assessment_status === 'recorded')],
        ['reviewflow.rob-chart/1', coder.username, 'study', 2, true], 'the answer of the chart route, whole');
    });

    await check('the owner who is not an adjudicator draws the chart too: the tab is there with the whole table, and nothing on the tab says the owner cannot', async () => {
      const page = await open(browser, owner.token);
      pages.push(page);
      const asked = watchChart(page);
      await pickTheTask(page, team);
      await learned(page);
      await review(page);
      await settled(page, 'owner');
      const banner = await page.locator('#anTeamRobBanner').textContent;
      await toChart(page);
      assert.deepEqual(await page.locator(CHART_BOX + ' #anTeamRobRecordWhy, ' + CHART_BOX + ' .an-team-rob-error').count(), 0, 'nothing on the tab says the owner cannot do what the tab is for');
      await page.locator('#anTeamRobChartGo').click();
      await chartDrawn(page, 1);
      const shown = await chartShown(page);
      assert.deepEqual([asked.length, shown.rows.map(row => row.study), shown.pending], [1, ['Mountain study'], ['River study · 暂无共识']]);
      note('the banner of the owner on the tab of the chart', banner);
      assert.deepEqual(await focusOn(page), { id: 'anTeamRobChartGo', field: '' }, 'the focus is back on the button that asked; active: ' + JSON.stringify(await page.evaluate(() => [document.activeElement?.tagName, document.activeElement?.id])));
      await shot(page, 'team-rob-53-chart-owner', { whole: true });
    });

    await check('on an English interface the chart tab speaks English; on a narrow screen and in forced colours the words of the cells stay', async () => {
      await comeBack(english, 'reconciler');
      await toChart(english);
      let shown = await chartShown(english);
      assert.deepEqual([shown.hint, shown.buttons, shown.picks.anTeamRobChartUnit.options.map(option => option[1])], [HINT_EN, [['anTeamRobChartGo', 'Draw the chart', false]], ['One row per study', 'One row per assessment']]);
      await english.locator('#anTeamRobChartGo').click();
      await chartDrawn(english, 1);
      shown = await chartShown(english);
      assert.deepEqual([shown.caption, shown.head[0], shown.head.at(-1), shown.scroll, shown.bars.at(-1).label],
        [chartScope + ' · RoB 2 · 2019-08-22 · Assignment effect · Consensus', 'Study', 'Overall judgment', [0, 'Scrollable table'], 'Overall judgment']);
      assert.deepEqual([shown.left, shown.pendingTitle, shown.pending, shown.limit],
        ['1 studies have no consensus yet; record one before they can be charted.', '1 records cannot be charted', ['River study · No consensus yet'], '']);
      assert.deepEqual(shown.buttons.slice(1), [['anTeamRobRobvisCsv', 'Download robvis import table (CSV)', false], ['anTeamRobChartJson', 'Download chart data (JSON)', false]]);
      for (const cell of shown.rows[0].cells) assert.match(cell.word, ROBVIS_WORDS);
      assert.deepEqual([shown.bars[0].words.includes('Not assessed 1'), shown.picks.anTeamRobChartUnit.options.map(option => option[1])], [true, ['One row per study', 'One row per assessment']]);
      await shot(english, 'team-rob-54-chart-english', { whole: true });
      /* A narrow screen: the controls stack, the bars one per line, and nothing runs out of the card sideways. */
      const narrow = await open(browser, adjudicator.token, { width: 600, height: 900 });
      pages.push(narrow);
      await pickTheTask(narrow, team);
      await learned(narrow);
      await review(narrow);
      await settled(narrow, 'reconciler');
      await toChart(narrow);
      await narrow.locator('#anTeamRobChartGo').click();
      await chartDrawn(narrow, 1);
      const layout = await narrow.evaluate(selector => {
        const box = document.querySelector(selector);
        const bars = box.querySelector('#anTeamRobChartBars');
        return { width: window.innerWidth, page: document.documentElement.scrollWidth, box: box.getBoundingClientRect().width,
          barsTop: [...bars.children].map(bar => Math.round(bar.getBoundingClientRect().top)),
          headHeight: Math.round(box.querySelector('tbody th').getBoundingClientRect().height),
          words: [...box.querySelectorAll('.an-team-rob-word')].map(node => node.getBoundingClientRect().width) };
      }, CHART_BOX);
      note('the chart on a narrow screen', { ...layout, words: layout.words.length });
      assert.deepEqual([layout.width, layout.page <= layout.width, new Set(layout.barsTop).size, layout.words.every(width => width > 0), layout.headHeight <= 40],
        [600, true, 6, true, true], 'one bar per line, every word on screen, the name of a study on one line, nothing wider than the screen');
      await shot(narrow, 'team-rob-55-chart-narrow', { whole: true });
      /* Forced colours: the colour of a cell is taken away, its word and its square stay. */
      await narrow.emulateMedia({ forcedColors: 'active' });
      await narrow.waitForTimeout(300);
      const forced = await narrow.evaluate(selector => [...document.querySelectorAll(selector + ' .an-team-rob-light')].map(cell => ({
        word: cell.querySelector('.an-team-rob-word').getBoundingClientRect().width > 0,
        border: getComputedStyle(cell.querySelector('.an-team-rob-square')).borderTopStyle })), CHART_BOX);
      assert.equal(forced.length, 6);
      assert.deepEqual([forced.every(cell => cell.word), new Set(forced.map(cell => cell.border))], [true, new Set(['solid'])], 'in forced colours every cell keeps its word and a square with a border');
      await shot(narrow, 'team-rob-56-chart-forced-colours', { whole: true });
    });

    /* ---- The sensitivity analysis, the saved analyses and the export. River gets a consensus of
     * its own (recorded from the progress as the adjudicator would), so that both studies have one;
     * the adjudicator runs the analysis (what cannot run is said; one request with the exact body;
     * the two lines as the server pooled them; the run saved and listed; the focus back on the
     * button); after the page is reloaded the run is still listed; a saved one is viewed; the four
     * formats and the records are downloaded as files; the owner who is not an adjudicator runs and
     * exports too; the same on an English interface, on a narrow screen and in forced colours. Four
     * checks; the refusal with the studies concerned is in the check of the two consensus records
     * after. ---- */
    const SEN_BOX = '#anTeamRobSensitivity';
    const sensitivityShown = page => page.evaluate(selector => {
      const box = document.querySelector(selector), table = box?.querySelector('table');
      const text = id => document.getElementById(id)?.textContent || '';
      const run = document.getElementById('anTeamRobSenRun');
      const shown = id => { const node = document.getElementById(id); return node ? [node.value, [...node.querySelectorAll('option')].map(option => option.textContent.trim())] : null; };
      return { status: text('anTeamRobSensitivityStatus'), studies: text('anTeamRobSensitivityStudies'), caption: text('anTeamRobSensitivityCaption'), viewing: text('anTeamRobSensitivityViewing'),
        head: table ? [...table.querySelectorAll('thead th')].map(cell => cell.textContent.trim()) : [],
        rows: table ? [...table.querySelectorAll('tbody tr')].map(row => [...row.children].map(cell => cell.textContent.trim())) : [],
        scroll: table ? [table.parentElement.tabIndex, table.parentElement.getAttribute('aria-label')] : null,
        limit: text('anTeamRobSensitivityLimit'),
        runs: [...(box?.querySelectorAll('#anTeamRobRuns li') || [])].map(item => [item.getAttribute('data-an-team-run'), item.querySelector('.an-team-rob-run-when').textContent.trim(), item.querySelector('.an-team-rob-run-title').textContent.trim()]),
        runButtons: [...(box?.querySelectorAll('#anTeamRobRuns button') || [])].map(button => [button.id, button.textContent.trim()]),
        noRuns: text('anTeamRobNoRuns'), why: text('anTeamRobSenWhy'),
        run: run ? [run.textContent.trim(), run.disabled, run.title.trim()] : null,
        target: shown('anTeamRobSenTarget'), model: shown('anTeamRobSenModel'), interval: shown('anTeamRobSenInterval'), whose: shown('anTeamRobSenWhose'),
        boxes: [...(box?.querySelectorAll('[data-an-team-exclude]') || [])].map(input => [input.getAttribute('data-an-team-exclude'), input.checked, input.parentElement.textContent.trim()]) };
    }, SEN_BOX);
    const exportShown = page => page.evaluate(() => {
      const box = document.getElementById('anTeamRobExport'), pick = document.getElementById('anTeamRobExportRun');
      return { note: document.getElementById('anTeamRobSofNote')?.textContent || '', status: document.getElementById('anTeamRobExportStatus')?.textContent || '',
        run: pick ? [pick.value, [...pick.querySelectorAll('option')].map(option => option.textContent.trim())] : null,
        buttons: [...(box?.querySelectorAll('button') || [])].map(button => [button.id, button.textContent.trim()]), noRuns: document.getElementById('anTeamRobNoRuns')?.textContent || '' };
    });
    /* Every request of the page to the routes of the analysis and of the saved analyses. */
    function watchSensitivity(page) {
      const sent = [];
      page.on('request', request => {
        const url = new URL(request.url());
        if (!url.pathname.includes(RECORDS + '/sensitivity') && !url.pathname.includes(RECORDS + '/runs')) return;
        sent.push({ method: request.method(), route: url.pathname.slice(url.pathname.indexOf('/shared') + '/shared'.length) + url.search,
          body: request.postData() ? JSON.parse(request.postData()) : null });
      });
      return sent;
    }
    const sensitivityDrawn = page => waitFor(page, selector => !!document.querySelector(selector)?.querySelector('#anTeamRobSenRun'), 'the controls of the sensitivity analysis', { arg: SEN_BOX });
    /* The saved analyses are read after the tab is drawn: wait for the list to have the expected number of lines (or to say there is none). */
    const runsListed = (page, count) => waitFor(page, count => document.querySelectorAll('#anTeamRobRuns li').length === count, 'the saved analyses are listed', { arg: count });
    const resultDrawn = (page, lines) => waitFor(page, count => document.querySelectorAll('#anTeamRobSensitivity tbody tr').length === count, 'the result of the analysis with ' + lines + ' line(s)', { arg: lines });
    const toSensitivity = async page => { await chooseTab(page, 'sensitivity'); await sensitivityDrawn(page); };
    const toExport = async page => { await chooseTab(page, 'export'); await waitFor(page, () => !!document.getElementById('anTeamRobExportBody'), 'the export tab is drawn'); };
    const three = value => Number.isFinite(value) ? String(Number(value.toFixed(3))) : '—';
    /* A file the page downloads: its name, its size, its first bytes (a Word or PowerPoint file is a zip and starts with PK), its text when it has one. When a place for the shots is given, the file itself is kept beside them (under downloads/), to be opened by hand. */
    const downloaded = async (page, click, text) => {
      const [file] = await Promise.all([page.waitForEvent('download'), click()]);
      const from = await file.path();
      const name = file.suggestedFilename();
      if (KEEP) {
        const kept = path.join(process.env.REVIEWFLOW_TEAM_ROB_KEEP, 'downloads');
        fs.mkdirSync(kept, { recursive: true });
        fs.copyFileSync(from, path.join(kept, name));
      }
      return { name, bytes: fs.statSync(from).size, head: fs.readFileSync(from).subarray(0, 4).toString('latin1'), text: text ? fs.readFileSync(from, 'utf8') : '' };
    };
    /* The time of a saved analysis as the page shows it: in the machine's own time zone (the server writes UTC). */
    const WHEN = createdAt => { const local = new Date(new Date(createdAt).getTime() - new Date(createdAt).getTimezoneOffset() * 60000); const two = value => String(value).padStart(2, '0');
      return two(local.getUTCMonth() + 1) + '-' + two(local.getUTCDate()) + ' ' + two(local.getUTCHours()) + ':' + two(local.getUTCMinutes()); };
    const NO_HKSJ = '固定效应模型不支持改进的 HKSJ 区间。请选择「正态 95%」或改用随机效应模型。';
    const LIMIT = '敏感性分析仅适用于包含效应量的结果。对于诊断准确性数据（2×2 表），当前版本仅支持团队评估和图表功能。';
    let RUN_LINE = '';

    let senPage, riverConsensus, senRun, savedRun, free, riverWord;
    /* The judgement words as the review says them in the two languages. */
    const WORD = { low: ['低', 'Low'], 'some concerns': ['有一些问题', 'Some concerns'], high: ['高', 'High'] };
    await check('the adjudicator runs a sensitivity analysis: with nothing to exclude and with the pair the server refuses the button cannot run and says why; then one request with the exact body, the two lines as the server pooled them, the run saved and listed, the focus back on the button, and a refusal said in the server\'s words', async () => {
      /* River gets a consensus of its own, with an overall judgement the Mountain study's consensus
       * does not carry: recorded from the progress as the adjudicator would. With two studies every
       * exclusion a study carries leaves one, so the run that works excludes the judgement neither
       * carries (free), and the one refused excludes a judgement a study carries. */
      senPage = chartPage;
      const mountain = await consensusTo(adjudicator.token, 'consensus');
      riverWord = mountain.overall.judgement === 'high' ? 'some concerns' : 'high';
      free = ['low', 'some concerns'].find(word => word !== mountain.overall.judgement && word !== riverWord);
      /* The page comes back on the tab it left (the chart): the way to a consensus is on the progress. */
      await comeBack(senPage, 'reconciler');
      await senPage.locator('#anTeamRobTab-overview').click();
      await progressDrawn(senPage);
      assert.deepEqual(await wayShown(senPage.locator('#anTeamRobRecord-0')), ['记录共识', false, ''], 'the River study can be given a consensus: two people assessed it');
      await senPage.locator('#anTeamRobRecord-0').click();
      await formOnScreen(senPage);
      await senPage.locator('#anTeamRobBase-0').click();
      await senPage.locator(field('coverall')).selectOption(riverWord);
      await senPage.locator(field('consensus_rationale')).fill('The randomisation could not be checked, so the whole study is judged ' + riverWord + '.');
      await senPage.locator('#anTeamRobConsensusSave').click();
      await listOnScreen(senPage);
      riverConsensus = (await must(team.base + RECORDS, { token: adjudicator.token })).records.find(row => row.record_kind === 'consensus' && row.study_id === 'TR-S1');
      assert.equal(riverConsensus.overall.judgement, riverWord);
      RUN_LINE = '排除「' + WORD[free][0] + '」· 2 项研究 · 总体 · 固定效应（逆方差） · 正态 95%';
      /* The analysis. */
      const asked = watchSensitivity(senPage);
      await toSensitivity(senPage);
      await waitFor(senPage, () => !!document.getElementById('anTeamRobNoRuns'), 'no analysis saved yet');
      let shown = await sensitivityShown(senPage);
      const consensus = await consensusTo(adjudicator.token, 'consensus');
      assert.deepEqual([shown.whose[0], shown.target[0], shown.target[1].length, shown.model[0], shown.interval[0], shown.run, shown.why, shown.limit, shown.boxes.map(box => box.slice(0, 2))],
        ['consensus:' + consensus.consensus_set_id, 'overall', 1 + DOMAINS.length, 'random', 'normal', ['运行', true, '请至少选择一种需排除的判定类别。'], '请至少选择一种需排除的判定类别。', LIMIT,
          [['low', false], ['some concerns', false], ['high', false]]], 'the consensus, the overall judgement, a random effects model with a normal interval; nothing to exclude: said');
      assert.deepEqual([shown.target[1][0], shown.model[1], shown.interval[1]], ['总体', ['固定效应（逆方差）', '随机效应（DerSimonian–Laird）', '随机效应（Paule–Mandel）', '随机效应（REML）'], ['正态 95%', '改进的 HKSJ 95%']]);
      /* The pair the server refuses: the fixed effect model with the modified HKSJ interval. */
      await senPage.locator('[data-an-team-exclude="' + free + '"]').check();
      shown = await sensitivityShown(senPage);
      assert.deepEqual([shown.run[1], shown.why, shown.boxes.map(box => box[1])], [false, '', ['low', 'some concerns', 'high'].map(word => word === free)]);
      await senPage.locator('#anTeamRobSenModel').selectOption('fixed');
      await senPage.locator('#anTeamRobSenInterval').selectOption('hksj');
      shown = await sensitivityShown(senPage);
      assert.deepEqual([shown.run, shown.why, asked.filter(item => item.method === 'POST').length], [['运行', true, NO_HKSJ], NO_HKSJ, 0], 'the pair cannot run: the button is disabled and the reason is written; nothing was asked');
      await shot(senPage, 'team-rob-59-sensitivity-cannot-run', { whole: true });
      await senPage.locator('#anTeamRobSenInterval').selectOption('normal');
      await senPage.locator('#anTeamRobSenRun').click();
      await resultDrawn(senPage, 2);
      /* The watcher holds the reads of the saved list too: what was asked of the analysis route is the POSTs. */
      const posts = () => asked.filter(item => item.method === 'POST');
      assert.equal(posts().length, 1, 'one request');
      const body = posts()[0].body;
      assert.deepEqual([posts()[0].method, posts()[0].route, Object.keys(body).sort()], ['POST', '/sensitivity',
        ['ci_method', 'exclude_judgements', 'framework', 'judgement_target', 'model', 'result_refs', 'selector', 'tool_version', 'variant']]);
      assert.deepEqual([body.result_refs, body.selector, body.judgement_target, body.exclude_judgements, body.model, body.ci_method],
        [chartRefs, { kind: 'consensus', consensus_set_id: consensus.consensus_set_id }, 'overall', [free], 'fixed', 'normal'],
        'the exact references of the scope, the set of the consensus, the overall judgement, the judgements excluded, the model and the interval');
      const listed = (await must(team.base + RECORDS + '/runs?limit=20', { token: adjudicator.token })).runs;
      assert.deepEqual([listed.length, listed[0].n_studies, listed[0].model], [1, 2, 'fixed'], 'the run is saved by the server');
      senRun = listed[0];
      savedRun = await must(team.base + RECORDS + '/runs/' + senRun.run_id, { token: adjudicator.token });
      const catalogNow = await must(team.base + RECORDS + '/catalog', { token: adjudicator.token });
      const label = id => (catalogNow.studies.find(study => study.study_id === id) || {}).label || id;
      const line = result => [String(result.n_studies), three(result.pooled), '[' + three(result.ci_low) + ', ' + three(result.ci_high) + ']', (result.excluded_study_ids || []).map(label).join(' · ') || '—'];
      shown = await sensitivityShown(senPage);
      assert.deepEqual([shown.status, shown.caption, shown.viewing, shown.head], ['分析已保存（编号 ' + senRun.run_id + '）。', chartScope + ' · ' + chartTool + ' · 共识', '查看：' + RUN_LINE,
        ['分析', '研究数', '合并值', '95% 区间', '被排除的研究']]);
      assert.deepEqual(shown.rows, [['全部研究', ...line(savedRun.result.all_studies)], ['排除后', ...line(savedRun.result.exclusion_sensitivity)]], 'the two lines as the server pooled them');
      assert.deepEqual([shown.scroll, shown.runs, shown.runButtons.map(button => button[1]), shown.noRuns],
        [[0, '表格可横向滚动'], [[String(senRun.run_id), WHEN(senRun.created_at), RUN_LINE]], ['查看', 'Word', 'PowerPoint', 'CSV', 'LaTeX'], ''],
        'the run is listed with the way to view it and the four formats');
      assert.deepEqual(await focusOn(senPage), { id: 'anTeamRobSenRun', field: '' }, 'the focus is back on the button that asked');
      await shot(senPage, 'team-rob-60-sensitivity-run', { whole: true });
      /* An exclusion a study carries would leave one study: the server refuses, and the page says it in the server's words; nothing more is saved. */
      await senPage.locator('[data-an-team-exclude="' + free + '"]').uncheck();
      await senPage.locator('[data-an-team-exclude="' + riverWord + '"]').check();
      await senPage.locator('#anTeamRobSenRun').click();
      await waitFor(senPage, before => { const said = document.getElementById('anTeamRobSensitivityStatus')?.textContent || ''; return said && said !== '正在计算…' && said !== before; }, 'the server\'s refusal is said', { timeout: 15000, arg: '分析已保存（编号 ' + senRun.run_id + '）。' });
      shown = await sensitivityShown(senPage);
      note('what the adjudicator is told when one study would remain', shown.status);
      assert.deepEqual([posts().length, posts()[1].body.exclude_judgements, posts()[1].body.model, shown.status.length > 4, shown.runs.length, shown.rows.length],
        [2, [riverWord], 'fixed', true, 1, 0], 'a second request, refused; the page says why in the server\'s words; the list is as it was and the result on screen went with the new run');
      assert.deepEqual(await focusOn(senPage), { id: 'anTeamRobSenRun', field: '' }, 'the focus is back on the button that asked');
      await shot(senPage, 'team-rob-68-sensitivity-one-study-refused', { whole: true });
    });

    await check('after the page is reloaded the saved analysis is still listed; a saved one is viewed with its result; the four formats and the records of the review are downloaded as files of their own', async () => {
      await senPage.reload();
      await pickTheTask(senPage, team);
      await learned(senPage);
      await review(senPage);
      await settled(senPage, 'reconciler');
      const asked = watchSensitivity(senPage);
      await toSensitivity(senPage);
      await waitFor(senPage, id => !!document.querySelector('#anTeamRobRuns [data-an-team-run="' + id + '"]'), 'the saved analysis is listed after the reload', { arg: String(senRun.run_id) });
      let shown = await sensitivityShown(senPage);
      assert.deepEqual([shown.rows, shown.runs, shown.status], [[], [[String(senRun.run_id), WHEN(senRun.created_at), RUN_LINE]], ''], 'the result on screen went with the page; the list did not');
      await senPage.locator('#anTeamRobRun-0-view').click();
      await resultDrawn(senPage, 2);
      shown = await sensitivityShown(senPage);
      const label = id => id === 'TR-S1' ? 'River study' : id === 'TR-S2' ? 'Mountain study' : id;
      const all = savedRun.result.all_studies;
      assert.deepEqual([asked.map(item => item.method + ' ' + item.route), shown.viewing, shown.caption, shown.rows[0]],
        [['GET /runs?limit=20', 'GET /runs/' + senRun.run_id], '查看：' + RUN_LINE, '',
          ['全部研究', String(all.n_studies), three(all.pooled), '[' + three(all.ci_low) + ', ' + three(all.ci_high) + ']', (all.excluded_study_ids || []).map(label).join(' · ') || '—']],
        'the saved one read by its number and drawn where a run is');
      assert.deepEqual(await focusOn(senPage), { id: 'anTeamRobRun-0-view', field: '' }, 'the focus is back on the button that viewed it');
      await shot(senPage, 'team-rob-61-sensitivity-saved-after-reload', { whole: true });
      /* The export tab: the sentence of what the consensus is not written into, the saved one to choose, four formats as files, the records as JSON. */
      await toExport(senPage);
      const exported = await exportShown(senPage);
      assert.deepEqual([exported.note, exported.run, exported.buttons.map(button => button[1])],
        ['共识不会自动写入 GRADE 评估和 SoF 表的「研究局限性」列。该列使用文献评价记录。', [String(senRun.run_id), [WHEN(senRun.created_at) + ' · ' + RUN_LINE]],
          ['Word', 'PowerPoint', 'CSV', 'LaTeX', '下载共评记录（JSON）']]);
      const files = {};
      for (const format of ['docx', 'pptx', 'csv', 'tex']) {
        files[format] = await downloaded(senPage, () => senPage.locator('#anTeamRobExport-' + format).click(), ['csv', 'tex'].includes(format));
        note('the ' + format + ' file of the saved analysis', { name: files[format].name, bytes: files[format].bytes, head: files[format].head, text: files[format].text.slice(0, 300) });
      }
      assert.deepEqual(Object.keys(files).map(format => files[format].name), ['docx', 'pptx', 'csv', 'tex'].map(format => 'reviewflow_run_' + senRun.run_id + '.' + format), 'named after the run');
      assert.deepEqual([files.docx.head, files.pptx.head, files.docx.bytes > 1000, files.pptx.bytes > 1000], ['PK\u0003\u0004', 'PK\u0003\u0004', true, true], 'Word and PowerPoint files are zip archives with something in them');
      for (const format of ['csv', 'tex']) assert.ok(files[format].bytes > 100 && files[format].text.trim().length > 50, 'the ' + format + ' file has content: ' + files[format].text.slice(0, 120));
      assert.deepEqual(await focusOn(senPage), { id: 'anTeamRobExport-tex', field: '' }, 'the focus stays on the last button of the formats');
      await shot(senPage, 'team-rob-62-export-tab', { whole: true });
      const records = await downloaded(senPage, () => senPage.locator('#anTeamRobExportRecords').click(), true);
      const kept = JSON.parse(records.text);
      assert.deepEqual([records.name, kept.records.filter(row => row.record_kind === 'consensus').length, kept.records.some(row => row.record_id === riverConsensus.record_id)],
        ['team-rob-records-' + team.taskId + '.json', 2, true], 'the records of the review, as the list route answers them');
      assert.equal(exported.status, '', 'nothing to complain about');
    });

    await check('the owner who is not an adjudicator runs the analysis and exports too; when one study would remain the server refuses and the page says it', async () => {
      const page = await open(browser, owner.token);
      pages.push(page);
      const asked = watchSensitivity(page);
      await pickTheTask(page, team);
      await learned(page);
      await review(page);
      await settled(page, 'owner');
      await toSensitivity(page);
      await page.locator('#anTeamRobSenModel').selectOption('fixed');
      /* Excluding the judgement River carries would leave one study: the server refuses, and the page says it in the server's words. */
      await page.locator('[data-an-team-exclude="' + riverWord + '"]').check();
      await page.locator('#anTeamRobSenRun').click();
      await waitFor(page, () => { const said = document.getElementById('anTeamRobSensitivityStatus')?.textContent || ''; return said && said !== '正在计算…'; }, 'the server\'s refusal is said', { timeout: 15000 });
      const refused = await sensitivityShown(page);
      note('what the owner is told when one study would remain', refused.status);
      assert.deepEqual([refused.rows, asked.filter(item => item.method === 'POST').length, asked.find(item => item.method === 'POST').body.exclude_judgements, refused.status.length > 4], [[], 1, [riverWord], true]);
      /* Two studies remain when no study carries the judgement excluded: a run. */
      await page.locator('[data-an-team-exclude="' + free + '"]').check();
      await page.locator('[data-an-team-exclude="' + riverWord + '"]').uncheck();
      await page.locator('#anTeamRobSenRun').click();
      await resultDrawn(page, 2);
      const shown = await sensitivityShown(page);
      const newest = (await must(team.base + RECORDS + '/runs?limit=20', { token: owner.token })).runs[0];
      const saved = await must(team.base + RECORDS + '/runs/' + newest.run_id, { token: owner.token });
      const line = result => [String(result.n_studies), three(result.pooled), '[' + three(result.ci_low) + ', ' + three(result.ci_high) + ']'];
      assert.deepEqual([shown.rows.map(row => [row[0], ...row.slice(1, 4)]), shown.runs.length, asked.filter(item => item.method === 'POST').length, shown.status],
        [[['全部研究', ...line(saved.result.all_studies)], ['排除后', ...line(saved.result.exclusion_sensitivity)]], 2, 2, '分析已保存（编号 ' + newest.run_id + '）。'], 'a second saved analysis, listed with the first');
      await toExport(page);
      const file = await downloaded(page, () => page.locator('#anTeamRobExport-docx').click(), false);
      assert.deepEqual([file.name, file.head], ['reviewflow_run_' + newest.run_id + '.docx', 'PK\u0003\u0004'], 'the owner downloads the Word file of the newest analysis');
      await shot(page, 'team-rob-66-sensitivity-owner', { whole: true });
    });

    await check('on an English interface the analysis and the export speak English; on a narrow screen and in forced colours the words stay', async () => {
      await comeBack(english, 'reconciler');
      await toSensitivity(english);
      await runsListed(english, 2);
      let shown = await sensitivityShown(english);
      assert.deepEqual([shown.run, shown.why, shown.target[1][0], shown.model[1], shown.interval[1], shown.limit, shown.runs.length],
        [['Run', true, 'Tick at least one judgement to exclude.'], 'Tick at least one judgement to exclude.', 'Overall',
          ['Fixed effect (inverse variance)', 'Random effects (DerSimonian–Laird)', 'Random effects (Paule–Mandel)', 'Random effects (REML)'], ['Normal 95%', 'Modified HKSJ 95%'],
          'Sensitivity analysis applies to results with effect sizes only. Teams with diagnostic accuracy data (2×2 tables) can use only the assessments and the chart in this version.', 2]);
      await english.locator('[data-an-team-exclude="' + free + '"]').check();
      await english.locator('#anTeamRobSenModel').selectOption('fixed');
      await english.locator('#anTeamRobSenInterval').selectOption('hksj');
      assert.equal((await sensitivityShown(english)).why, 'The fixed effect model has no modified HKSJ interval: choose the normal 95% interval, or a random effects model.');
      await english.locator('#anTeamRobSenInterval').selectOption('normal');
      await english.locator('#anTeamRobSenRun').click();
      await resultDrawn(english, 2);
      shown = await sensitivityShown(english);
      const LINE_EN = 'Excluding ' + WORD[free][1] + ' · 2 studies · Overall · Fixed effect (inverse variance) · Normal 95%';
      assert.deepEqual([shown.status, shown.caption, shown.viewing, shown.head, shown.rows.map(row => row[0]), shown.scroll[1], shown.runButtons.slice(0, 5).map(button => button[1])],
        ['Saved as run ' + shown.runs[0][0] + '.', 'Treatment vs control · Mortality · 12 months · RoB 2 · 2019-08-22 · Assignment effect · Consensus',
          'Viewing: ' + LINE_EN,
          ['Analysis', 'Studies', 'Pooled estimate', '95% interval', 'Excluded studies'], ['All studies', 'After exclusion'], 'Scrollable table', ['View', 'Word', 'PowerPoint', 'CSV', 'LaTeX']]);
      assert.deepEqual([shown.runs[0][0], shown.runs[0][2]], [shown.runs[0][0], LINE_EN], 'the newest saved analysis is listed first with its line');
      assert.match(shown.runs[0][1], /^\d{2}-\d{2} \d{2}:\d{2}$/);
      await shot(english, 'team-rob-63-sensitivity-english', { whole: true });
      await toExport(english);
      assert.deepEqual((await exportShown(english)).buttons.map(button => button[1]), ['Word', 'PowerPoint', 'CSV', 'LaTeX', 'Download consensus records (JSON)']);
      assert.match((await exportShown(english)).note, /^The consensus is not written into the Risk of bias column/);
      /* A narrow screen: the controls each take the width, nothing runs out of the card sideways, the words of the boxes are on screen. */
      const narrow = await open(browser, adjudicator.token, { width: 600, height: 900 });
      pages.push(narrow);
      await pickTheTask(narrow, team);
      await learned(narrow);
      await review(narrow);
      await settled(narrow, 'reconciler');
      await toSensitivity(narrow);
      await narrow.locator('[data-an-team-exclude="' + free + '"]').check();
      await narrow.locator('#anTeamRobSenModel').selectOption('fixed');
      await narrow.locator('#anTeamRobSenRun').click();
      await resultDrawn(narrow, 2);
      const layout = await narrow.evaluate(selector => {
        const box = document.querySelector(selector);
        return { width: window.innerWidth, page: document.documentElement.scrollWidth,
          tops: [...box.querySelectorAll('.an-team-rob-controls .an-team-rob-field')].map(node => Math.round(node.getBoundingClientRect().top)),
          words: [...box.querySelectorAll('.an-team-rob-check span')].map(node => node.getBoundingClientRect().width) };
      }, SEN_BOX);
      note('the analysis on a narrow screen', { ...layout, tops: layout.tops.length, words: layout.words.length });
      assert.deepEqual([layout.width, layout.page <= layout.width, layout.tops.length, layout.words.every(width => width > 0)], [600, true, 7, true], 'the seven controls are there, every word on screen, nothing wider than the screen');
      assert.ok(new Set(layout.tops).size >= 4, 'the controls wrap onto several lines on a narrow screen: ' + layout.tops.join(','));
      await shot(narrow, 'team-rob-64-sensitivity-narrow', { whole: true });
      /* Forced colours: the colour of a judgement is taken away, its word stays. */
      await narrow.emulateMedia({ forcedColors: 'active' });
      await narrow.waitForTimeout(300);
      const forced = await narrow.evaluate(selector => [...document.querySelectorAll(selector + ' .an-team-rob-check')].map(label => label.querySelector('span').getBoundingClientRect().width > 0), SEN_BOX);
      assert.deepEqual([forced.length, forced.every(Boolean)], [3, true]);
      await shot(narrow, 'team-rob-65-sensitivity-forced-colours', { whole: true });
    });

    /* ---- The other languages. In French, Russian, Spanish, Japanese, Portuguese, German, Serbian
     * (Cyrillic), Korean and Arabic the card of the adjudicator (the progress, the comparison, the
     * list of the consensus records, the chart of one coder) and the card of the coder (the list and
     * the form of an assessment) say what the dictionary says for that language: the banner, the
     * tabs, the summary line with its numbers, the heads of the tables, the buttons, the options;
     * nothing on either card is an English sentence of the review, a key of the review or Chinese
     * (Japanese writes the characters it shares with Chinese); the Arabic page is laid out from
     * right to left. One check for a language; the pages of a language are closed with its check.
     * It comes before the whole way of three people: the chart of the first coder is read with the
     * two studies it has assessed until then. ---- */
    /* Reads what a part of the card shows until it is what the dictionary says (the card is drawn
     * again when its data is asked afresh, and for a moment it shows less); red, with what the card
     * shows, when it never is. */
    const shows = async (read, expected, label) => {
      const deadline = Date.now() + 15000;
      let actual;
      while (Date.now() < deadline) {
        actual = await read();
        if (isDeepStrictEqual(actual, expected)) return actual;
        await new Promise(resolve => setTimeout(resolve, 150));
      }
      assert.deepEqual(actual, expected, label);
      return actual;
    };
    /* Opens the card of the review as the role asked and waits until its banner, its tabs and its
     * first line are the words of the dictionary for the language. */
    const translatedCard = async (page, language, role, prefix) => {
      await pickTheTask(page, team);
      await learned(page);
      await review(page);
      await settled(page, role);
      assert.deepEqual([await page.evaluate(() => window.AnalysisRobShared.role()), await hashIs(page, 'team-rob')], [role, true], 'the card of the review is on screen');
      const tabs = role === 'reconciler' ? ['tab_overview', 'tab_compare', 'tab_consensus', 'tab_chart', 'tab_sensitivity', 'tab_export'] : ['tab_mine'];
      const read = () => page.evaluate(([banner, tabs, lede]) => ({
        banner: document.querySelector(banner).textContent.trim(),
        tabs: [...document.querySelectorAll(tabs)].map(tab => tab.textContent.trim()),
        lede: document.querySelector(lede).textContent.trim(),
      }), [BANNER, TABS, '#anTeamRobLede']);
      await shows(read, {banner: said(language, role === 'reconciler' ? 'reconciler_banner' : 'coder_banner'), lede: said(language, 'lede'),
        tabs: tabs.map(key => said(language, key))}, prefix + ': the banner, the tabs and the first line in the words of the dictionary');
      assert.deepEqual(untranslated(language, await cardSpeech(page)), [], prefix + ': nothing of the card is an English sentence, a key or Chinese');
    };
    /* What the progress shows: the summary line, the heads, and every row with its state and its cells. */
    const progressRead = page => page.evaluate(selector => {
      const table = document.querySelector(selector)?.querySelector('table');
      return { summary: document.getElementById('anTeamRobSummary')?.textContent.trim() || '',
        head: table ? [...table.querySelectorAll('thead th')].map(cell => cell.textContent.trim()) : [],
        rows: table ? [...table.querySelectorAll('tbody tr')].map(row => ({state: row.getAttribute('data-an-team-state'),
          cells: [...row.querySelectorAll('td')].map(cell => cell.textContent.trim())})) : [] };
    }, OVERVIEW);
    /* What the form of an assessment shows: its two buttons, the names of its fields, the options of its selects. */
    const formRead = page => page.evaluate(() => ({
      buttons: ['anTeamRobSave', 'anTeamRobCancel'].map(id => document.getElementById(id).textContent.trim()),
      labels: [...document.querySelectorAll('#anTeamRobForm [data-an-team-field]')]
        .flatMap(node => [node.getAttribute('aria-label'), node.labels?.[0]?.textContent].filter(Boolean).map(text => text.trim())),
      picks: [...document.querySelectorAll('#anTeamRobForm select')].flatMap(node => [...node.querySelectorAll('option')].map(option => option.textContent.trim())) }));
    await closePages(pages.filter(p => !p.isClosed() && ![mine, pageB, chartPage].includes(p)));

    for (const language of OTHER_LANGUAGES) await check(`the card of the adjudicator and the card of the coder speak ${LANGUAGE_NAMES[language]}: what the dictionary says, and no English sentence, no key and no Chinese on either`, async () => {
      const prefix = LANGUAGE_NAMES[language];
      const opened = [];
      try {
        const page = await open(browser, adjudicator.token, {language});
        opened.push(page);
        await translatedCard(page, language, 'reconciler', prefix);
        assert.equal(await page.evaluate(() => document.documentElement.dir), language === 'ar' ? 'rtl' : 'ltr', 'the page is laid out in the direction of the language');
        assert.equal(await page.locator(CARD).evaluate(node => getComputedStyle(node).direction), language === 'ar' ? 'rtl' : 'ltr', 'and the card with it');
        await progressDrawn(page);
        let progress = await progressRead(page);
        const count = state => progress.rows.filter(row => row.state === state).length;
        /* The summary line says its numbers, counted from the rows, in the words of the dictionary; the
         * heads say the result scope and the tool after the study, and the consensus, the state and
         * the actions at the end (the other heads are the names of the assessors). */
        progress = await shows(() => progressRead(page), {...progress,
          summary: said(language, 'summary', progress.rows.length, count('done'), count('ready'), count('waiting')),
          head: [progress.head[0], said(language, 'result_scope'), said(language, 'tool_version'), ...progress.head.slice(3, -3),
            said(language, 'view_consensus'), said(language, 'status_col'), said(language, 'actions_col')]},
        prefix + ': the summary line with its numbers counted from the rows, and the heads of the progress');
        /* The state of a row in the words of the dictionary: the four fixed states, or the one that waits with its two numbers. */
        const escape = text => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
        const waiting = new RegExp('^' + said(language, 'st_waiting', '(\\d+)', '(\\d+)').split('(\\d+)').map(escape).join('(\\d+)') + '$');
        const states = [said(language, 'st_ready'), said(language, 'st_done'), said(language, 'st_blocked'), said(language, 'st_stale')];
        for (const row of progress.rows) assert.ok(row.cells.some(cell => states.includes(cell) || waiting.test(cell)),
          prefix + ': the state of a row in the words of the dictionary: ' + row.cells.join(' | '));
        await shot(page, 'team-rob-70-' + language + '-adjudicator-progress', {whole: true});
        await page.locator('#anTeamRobCompare-1').click();
        await waitFor(page, selector => document.querySelectorAll(selector + ' tbody tr').length === 6, 'the comparison is drawn', {arg: COMPARE});
        const sideRead = async () => {
          const side = await comparisonShown(page);
          return {head: [side.head[0], side.head.at(-1)], label: (await page.locator('label.an-team-rob-check').textContent()).trim(),
            chips: side.lines.flatMap(line => line.chips).filter(Boolean)};
        };
        const side = await shows(sideRead, {...(await sideRead()), head: [said(language, 'domain_col'), said(language, 'agreement_col')], label: said(language, 'only_diff')},
          prefix + ': the heads of the comparison and the box that asks for the differing domains only');
        const words = [...JUDGEMENTS(language), said(language, 'not_assessed'), said(language, 'agree'), said(language, 'disagree')];
        for (const chip of side.chips) assert.ok(words.includes(chip), prefix + ': a judgement in the words of the dictionary: ' + chip);
        await shot(page, 'team-rob-71-' + language + '-adjudicator-comparison', {whole: true});
        await page.locator('#anTeamRobTab-consensus').click();
        await waitFor(page, () => !!document.querySelector('#anTeamRobConsensus table') && !document.querySelector('#anTeamRobConsensus [data-an-team-field]'), 'the list of the consensus records');
        await waitFor(page, ([selector, word]) => [...document.querySelectorAll(selector + ' button')].some(button => button.textContent.trim() === word),
          'the way to revise a consensus in the words of the dictionary', {arg: ['#anTeamRobConsensus', said(language, 'revise_consensus')]});
        await shot(page, 'team-rob-72-' + language + '-adjudicator-consensus-list', {whole: true});
        await toChart(page);
        await waitFor(page, ([id, words]) => {
          const node = document.getElementById(id);
          return !!node && JSON.stringify([...node.querySelectorAll('option')].map(option => option.textContent.trim())) === JSON.stringify(words);
        }, 'the options of the unit of a row in the words of the dictionary', {arg: ['anTeamRobChartUnit', [said(language, 'unit_study'), said(language, 'unit_record')]]});
        await page.locator('#anTeamRobChartWhose').selectOption({label: coder.username});
        await page.locator('#anTeamRobChartGo').click();
        await chartDrawn(page, 2);
        await shows(() => chartShown(page).then(chart => ({studies: chart.rows.map(row => row.study).sort(), buttons: chart.buttons.map(button => button[1])})),
          {studies: ['Mountain study', 'River study'], buttons: [said(language, 'chart_go'), said(language, 'robvis_csv'), said(language, 'chart_json')]},
          prefix + ': the chart of the coder with its buttons in the words of the dictionary');
        assert.deepEqual(untranslated(language, await cardSpeech(page)), [], prefix + ': nothing on the chart is an English sentence, a key or Chinese');
        await shot(page, 'team-rob-73-' + language + '-adjudicator-chart', {whole: true});
        const mine = await open(browser, coder.token, {language});
        opened.push(mine);
        await translatedCard(mine, language, 'coder', prefix);
        await waitFor(mine, () => document.querySelectorAll('#anTeamRobMine tbody tr').length >= 2, 'the list of the coder\'s own assessments');
        const headsRead = () => mine.locator('#anTeamRobMine th').evaluateAll(nodes => nodes.map(node => node.textContent.trim()));
        const heads = await headsRead();
        await shows(headsRead, [heads[0], heads[1], said(language, 'status_col'), said(language, 'actions_col')], prefix + ': the heads of the list');
        await shot(mine, 'team-rob-74-' + language + '-coder-list', {whole: true});
        await mine.locator('#anTeamRobAct-1-edit').click();
        await waitFor(mine, () => !document.getElementById('anTeamRobForm').hidden, 'the form of the coder\'s assessment');
        const form = await shows(() => formRead(mine), {...(await formRead(mine)), buttons: [said(language, 'save'), said(language, 'cancel')]},
          prefix + ': the buttons of the form in the words of the dictionary');
        for (const key of ['rationale', 'source_report', 'locator']) assert.ok(form.labels.some(text => text.includes(said(language, key))), prefix + ': the form names the field ' + key + ': ' + form.labels.join(' | '));
        for (const name of ['low', 'some_concerns', 'high']) assert.ok(form.picks.includes(said(language, 'judgement_' + name)), prefix + ': a judgement of RoB 2 among the options of the form: ' + said(language, 'judgement_' + name));
        assert.ok(form.picks.includes(said(language, 'choose')), prefix + ': the empty choice of a select in the words of the dictionary');
        assert.deepEqual(untranslated(language, await cardSpeech(mine)), [], prefix + ': nothing on the form is an English sentence, a key or Chinese');
        await shot(mine, 'team-rob-75-' + language + '-coder-form', {whole: true});
        for (const page of opened) assert.deepEqual(page.pageErrors, [], prefix + ': no script error: ' + page.pageErrors.join('\n'));
      } finally {
        /* The pages of a language are closed with its check: the next language does not need them,
         * and the browser need not hold them. */
        for (const page of opened) await page.context().close().catch(() => {});
      }
    });

    /* ---- The whole way of three people in one sitting (the brief's item 11): a third study gets a
     * result; the two coders assess it each on their own; the adjudicator compares them side by side,
     * records a consensus and revises it, charts, runs a sensitivity analysis that really leaves one
     * study out, and exports; the owner (an assessor, not an adjudicator) sees the same in both views.
     * Where it stops is kept and said at the very end, where the log keeps it. ---- */
    const theFlow = async () => {
      /* A third study of the result scope, with a result of its own (as the owner would enter it). */
      const keys = (await must(team.base + '/articles', { token: owner.token })).articles.map(article => article.zotero_key);
      await must(team.base + '/analysis/studies', { method: 'POST', token: owner.token, body: { id: 'TR-S3', label: 'Forest study', reports: [keys[0]] } });
      await must(team.base + '/analysis/effects', { method: 'POST', token: owner.token, body: { study_id: 'TR-S3', comparison: 'Treatment vs control', outcome: 'Mortality', timepoint: '12 months',
        measure: 'MD', estimate: 2.0, se: 0.2, source_key: keys[0], effect_direction: 'first_vs_second' } });
      /* Each coder assesses it on the coder's own page: the form opens from the row of the study. */
      const assess = async (page, role) => {
        await comeBack(page, role);
        await waitFor(page, () => document.querySelectorAll('#anTeamRobMine tbody tr').length >= 3, 'the new study is in the list of ' + role);
        await page.locator('#anTeamRobAct-2-start').click();
        await waitFor(page, () => !document.getElementById('anTeamRobForm').hidden, 'the form of a new assessment');
        assert.equal(await page.locator(field('study')).inputValue(), 'TR-S3', 'the study of the row is chosen');
        await page.locator(field('tool')).selectOption({ label: 'RoB 2 · 2019-08-22 · 分配效应' });
        await fillJudgements(page);
        await page.locator(field('locator')).fill('Table 3, page 7');
        await page.locator('#anTeamRobSave').click();
        await waitFor(page, () => document.getElementById('anTeamRobForm').hidden, 'the assessment is saved', { timeout: 15000 });
      };
      await assess(mine, 'coder');
      await assess(pageB, 'coder');
      const recordsNow = async () => (await must(team.base + RECORDS, { token: adjudicator.token })).records;
      const assessed = (await recordsNow()).filter(row => row.study_id === 'TR-S3' && row.record_kind !== 'consensus');
      assert.deepEqual(assessed.map(row => row.reviewer_id).sort(), [coder.username, other.username].sort(), 'two independent assessments of the new study');
      note('the flow: the two assessments of the new study', assessed.map(row => [row.reviewer_id, row.framework]));
      /* The adjudicator: the progress counts it ready to compare; the comparison shows the two side by side; a consensus is recorded from there. Its overall judgement is the one of the three the other two studies do not carry, so that the analysis below leaves exactly this study out. */
      const carried = (await recordsNow()).filter(row => row.record_kind === 'consensus').map(row => row.overall.judgement);
      const word = ['low', 'some concerns', 'high'].find(judgement => !carried.includes(judgement));
      await comeBack(chartPage, 'reconciler');
      /* The card opens on the tab it left: the progress is chosen. */
      await chooseTab(chartPage, 'overview');
      await progressDrawn(chartPage);
      await waitFor(chartPage, () => document.querySelectorAll('#anTeamRobOverview .an-team-rob-progress tbody tr').length === 3, 'the new study is a row of the progress');
      assert.deepEqual(await wayShown(chartPage.locator('#anTeamRobRecord-2')), ['记录共识', false, ''], 'two people assessed it: a consensus can be recorded');
      await chartPage.locator('#anTeamRobCompare-2').click();
      await comparisonDrawn(chartPage);
      assert.deepEqual(await chartPage.locator('#anTeamRobCompare tbody tr').first().locator('.an-team-rob-judgement').allTextContents(), ['低', '低'], 'the two coders side by side on the first domain');
      await chartPage.locator('#anTeamRobRecord').click();
      await formOnScreen(chartPage);
      await chartPage.locator('#anTeamRobBase-0').click();
      await chartPage.locator(field('coverall')).selectOption(word);
      await chartPage.locator(field('consensus_rationale')).fill('Agreed after a call about the new study.');
      await chartPage.locator('#anTeamRobConsensusSave').click();
      await listOnScreen(chartPage);
      const first = (await recordsNow()).find(row => row.record_kind === 'consensus' && row.study_id === 'TR-S3');
      assert.deepEqual([first.revision, first.overall.judgement], [1, word], 'the consensus is recorded');
      /* Revised: the way to it is on the row of the list; the change is the next revision. */
      await chartPage.locator('#anTeamRobConsensus-2-revise').click();
      await formOnScreen(chartPage);
      await chartPage.locator(field('consensus_rationale')).fill('Revised the next day: the report of the new study was checked with the authors.');
      await chartPage.locator('#anTeamRobConsensusSave').click();
      await listOnScreen(chartPage);
      const second = (await recordsNow()).find(row => row.record_kind === 'consensus' && row.study_id === 'TR-S3');
      assert.deepEqual([second.record_id === first.record_id, second.revision], [true, 2], 'the same consensus, one revision further');
      note('the flow: the consensus of the new study', [word, first.revision, second.revision]);
      /* The chart of the consensus: three rows now. */
      await toChart(chartPage);
      await chartPage.locator('#anTeamRobChartWhose').selectOption({ label: '共识' });
      const drawn = watchChart(chartPage);
      await chartPage.locator('#anTeamRobChartGo').click();
      await chartDrawn(chartPage, 3);
      assert.deepEqual([(await chartShown(chartPage)).rows.map(row => row.study).sort(), drawn.length], [['River study', 'Mountain study', 'Forest study'].sort(), 1]);
      /* From here the result scope holds three results: what the later checks hold as its references is read from this request. */
      chartRefs = drawn[0].body.result_refs;
      note('the flow: the chart of the three studies', { rows: (await chartShown(chartPage)).rows.map(row => row.study), references: chartRefs.length });
      /* The analysis excludes the judgement only the new study carries: one study is left out, and the second line says so. */
      await toSensitivity(chartPage);
      await chartPage.locator('#anTeamRobSenModel').selectOption('fixed');
      await chartPage.locator('[data-an-team-exclude="' + word + '"]').check();
      const asked = watchSensitivity(chartPage);
      await chartPage.locator('#anTeamRobSenRun').click();
      await resultDrawn(chartPage, 2);
      const shown = await sensitivityShown(chartPage);
      const newest = (await must(team.base + RECORDS + '/runs?limit=20', { token: adjudicator.token })).runs[0];
      assert.deepEqual([asked.filter(item => item.method === 'POST').length, shown.rows[0].slice(0, 2), shown.rows[1].slice(0, 2), shown.rows[1][4], newest.n_studies],
        [1, ['全部研究', '3'], ['排除后', '2'], 'Forest study', 3], 'all three studies, then two after the exclusion, the one left out named');
      await shot(chartPage, 'team-rob-78-flow-analysis-leaves-one-out', { whole: true });
      /* The export of that analysis, in a file. */
      await toExport(chartPage);
      /* The tab of the export keeps the analysis picked before: the one just made is chosen. */
      await waitFor(chartPage, () => !!document.getElementById('anTeamRobExportRun'), 'the pick of the saved analyses');
      await chartPage.locator('#anTeamRobExportRun').selectOption(newest.run_id);
      const file = await downloaded(chartPage, () => chartPage.locator('#anTeamRobExport-csv').click(), true);
      assert.deepEqual([file.name, file.bytes > 100, /Forest|TR-S3/.test(file.text)], ['reviewflow_run_' + newest.run_id + '.csv', true, true], 'the CSV of the analysis speaks of the study left out');
      /* The owner, an assessor and not an adjudicator: the new study in the progress in both views (the owner's own only, then everyone's), and the chart. */
      const own = await open(browser, owner.token);
      pages.push(own);
      await pickTheTask(own, team);
      await learned(own);
      await review(own);
      await settled(own, 'owner');
      /* The owner is an assessor: the review opens on the tab of the owner's own assessments; the progress is chosen. */
      await chooseTab(own, 'overview');
      await waitFor(own, () => document.querySelectorAll('#anTeamRobOverview .an-team-rob-progress tbody tr').length === 3, 'the new study is a row of the progress for the owner');
      const rowOf = async page => page.locator('#anTeamRobOverview .an-team-rob-progress tbody tr').nth(2).evaluate(row => [row.children[0].textContent.trim(), [...row.children].at(-3).textContent.trim(), row.querySelectorAll('.an-team-rob-assessed').length]);
      const folded = await rowOf(own);
      await own.locator('#anTeamRobShowAll').waitFor({ state: 'visible', timeout: 15000 });
      await own.locator('#anTeamRobShowAll').click();
      await waitFor(own, () => document.querySelectorAll('#anTeamRobOverview .an-team-rob-progress tbody tr')[2].querySelectorAll('.an-team-rob-assessed').length === 2, 'everyone\'s assessments are shown');
      const everyoneShown = await rowOf(own);
      note('the new study in the two views of the owner', { folded, everyoneShown });
      assert.deepEqual([folded[0], folded[2], everyoneShown[0], everyoneShown[2], everyoneShown[1] !== '—'], ['Forest study', 0, 'Forest study', 2, true],
        'the owner did not assess it: nothing in the owner\'s own view, both coders in the view of everyone, the consensus counted');
      await toChart(own);
      /* The tool of the three consensus records: RoB 2, though the first tool offered may be another one. */
      const rob2 = await own.locator('#anTeamRobChartTool option').evaluateAll(nodes => nodes.map(node => node.value).find(value => value.includes('RoB 2')));
      if (rob2) await own.locator('#anTeamRobChartTool').selectOption(rob2);
      await own.locator('#anTeamRobChartWhose').selectOption({ label: '共识' });
      await own.locator('#anTeamRobChartGo').click();
      await chartDrawn(own, 3);
      assert.deepEqual((await chartShown(own)).rows.length, 3, 'the owner draws the chart of the three');
    };
    let flowStopped = null;
    await check('three people in one sitting: the two coders assess a new study each on their own, the adjudicator compares, records and revises a consensus, charts, runs an analysis that leaves one study out and exports it; the owner sees the same', async () => {
      try { await theFlow(); } catch (error) { flowStopped = [String(error.message || error).split('\n')[0].slice(0, 300), String(error.stack || '').split('\n').slice(1, 3).join(' ').slice(0, 300)]; throw error; }
    });

    /* ---- A run of the analysis, then a control changed: the result gives way. ---- */
    await check('after a run of the analysis a control changed gives the result up: the table, the caption and the status line go, and the focus stays on the control', async () => {
      const page = await open(browser, adjudicator.token);
      pages.push(page);
      await pickTheTask(page, team);
      await learned(page);
      await review(page);
      await settled(page, 'reconciler');
      await toSensitivity(page);
      /* RoB 2 read by the consensus, on its overall judgement: the boxes of what to exclude on are the three judgements then (QUADAS-2 records no overall judgement). */
      await page.locator('#anTeamRobSenTool').selectOption({ label: 'RoB 2 · 2019-08-22 · 分配效应' });
      const consensusLabel = (await page.locator('#anTeamRobSenWhose option').evaluateAll(nodes => nodes.map(node => node.textContent))).find(text => text.startsWith('共识'));
      await page.locator('#anTeamRobSenWhose').selectOption({ label: consensusLabel });
      await page.locator('#anTeamRobSenTarget').selectOption('overall');
      /* The judgement only the study of the flow carries: excluding it leaves two studies. */
      const carried = (await must(team.base + RECORDS, { token: adjudicator.token })).records
        .filter(row => row.record_kind === 'consensus' && ['TR-S1', 'TR-S2'].includes(row.study_id) && row.framework === 'RoB 2').map(row => row.overall?.judgement);
      const word = ['low', 'some concerns', 'high'].find(judgement => !carried.includes(judgement));
      await page.locator('#anTeamRobSenModel').selectOption('fixed');
      await page.locator('[data-an-team-exclude="' + word + '"]').check();
      const runOnce = async () => {
        await page.locator('#anTeamRobSenRun').click();
        try { await resultDrawn(page, 2); }
        catch (error) {
          /* What the page says instead of the result: the refusal of the server, or a control that is not what it was meant to be. */
          const seen = await sensitivityShown(page);
          note('the analysis did not draw two lines', { status: seen.status, studies: seen.studies, why: seen.why, run: seen.run,
            whose: seen.whose && seen.whose[0], target: seen.target && seen.target[0], model: seen.model && seen.model[0], interval: seen.interval && seen.interval[0],
            boxes: seen.boxes.map(box => box.slice(0, 2)), rows: seen.rows });
          await shot(page, 'team-rob-83-run-not-drawn');
          throw error;
        }
      };
      const given = async id => {
        assert.equal(await page.locator('#anTeamRobSensitivityBody table').count(), 0, id + ': the table of the result is gone');
        assert.equal(await page.locator('#anTeamRobSensitivityCaption, #anTeamRobSensitivityViewing').count(), 0, id + ': the caption is gone');
        assert.equal((await page.locator('#anTeamRobSensitivityStatus').textContent()).trim(), '', id + ': the status line is empty');
        assert.deepEqual(await focusOn(page), { id, field: '' }, id + ': the focus stays on the control');
      };
      /* This task has one result scope only: the scope is not among the controls changed here (the
         page-script test changes all six); the model and the interval are. */
      await runOnce();
      await page.locator('#anTeamRobSenModel').focus();
      await page.locator('#anTeamRobSenModel').selectOption('random');
      await given('anTeamRobSenModel');
      await runOnce();
      await page.locator('#anTeamRobSenInterval').focus();
      await page.locator('#anTeamRobSenInterval').selectOption('hksj');
      await given('anTeamRobSenInterval');
      await shot(page, 'team-rob-83-result-gave-way');
      await closePages([page]);
    });


    await check('two consensus records of one study in one set: the server refuses one row per study, the page says why and names the study, and offers one row per assessment, which is drawn with the revision of each record; robvis would not take it', async () => {
      /* A second consensus of the Mountain study, made through the API as the adjudicator, in the set of the first. (The River study has a consensus of its own by now, in the same set: it is one more row where the chart goes one row per record.) */
      const first = (await must(team.base + RECORDS, { token: adjudicator.token })).records.find(row => row.record_kind === 'consensus' && row.study_id === 'TR-S2');
      const kept = ['record_id', 'revision', 'reviewer_id', 'created_by', 'updated_by', 'reconciled_by', 'source_record_ids', 'source_assessments', 'created_at', 'updated_at'];
      const assessment = Object.fromEntries(Object.entries(first).filter(([key]) => !kept.includes(key)));
      assessment.consensus_rationale = 'A second consensus of the same study, made to see the chart refuse one row per study.';
      await must(team.base + RECORDS + '/consensus', { method: 'POST', token: adjudicator.token, body: { assessment, source_record_ids: first.source_record_ids } });
      const ofStudy = (await must(team.base + RECORDS, { token: adjudicator.token })).records.filter(row => row.record_kind === 'consensus' && row.study_id === first.study_id);
      assert.deepEqual(ofStudy.map(row => row.revision).sort((a, b) => a - b), [1, 3], 'two consensus records of the study in one set');
      await comeBack(chartPage, 'reconciler');
      await toChart(chartPage);
      await chartPage.locator('#anTeamRobChartWhose').selectOption({ label: '共识' });
      const asked = watchChart(chartPage);
      await chartPage.locator('#anTeamRobChartGo').click();
      await waitFor(chartPage, () => (document.getElementById('anTeamRobChartAmbiguous')?.textContent || '').includes('Mountain study'), 'the page says the study cannot be charted one row per study');
      let shown = await chartShown(chartPage);
      assert.deepEqual([asked.length, asked[0].body.statistical_unit, asked[0].body.selector.kind, asked[0].body.result_refs], [1, 'study', 'consensus', chartRefs]);
      assert.deepEqual([shown.status, shown.ambiguous, shown.rows, shown.buttons],
        ['按当前选择，同一项研究有多份评估，无法按「每项研究一行」生成图表。可改选「每份评估一行」。', '涉及的研究：Mountain study', [],
          [['anTeamRobChartGo', '生成图表', false], ['anTeamRobChartByRecord', '按评估记录生成图表', false]]]);
      await shot(chartPage, 'team-rob-57-chart-one-row-per-study-refused', { whole: true });
      await chartPage.locator('#anTeamRobChartByRecord').click();
      await chartDrawn(chartPage, 4);
      shown = await chartShown(chartPage);
      assert.deepEqual([asked.length, asked[1].body.statistical_unit, asked[1].body.result_refs, asked[1].body.selector], [2, 'assessment_record', chartRefs, asked[0].body.selector],
        'asked again with the same references, one row per assessment');
      assert.deepEqual([shown.rows.map(row => row.study).sort(), shown.status, shown.ambiguous, shown.limit, shown.picks.anTeamRobChartUnit.value, shown.caption],
        [['Mountain study · 第 1 版', 'Mountain study · 第 3 版', 'River study · 第 1 版', 'Forest study · 第 2 版'].sort(), '', '', '当前数据无法直接导入 robvis（robvis 要求每项研究仅占一行，当前有研究对应多行）。', 'assessment_record', chartScope + ' · ' + chartTool + ' · 共识'],
        'a row per record with its revision (the River study and the Forest study have one each), and why robvis would not take it');
      for (const row of shown.rows) for (const cell of row.cells) assert.match(cell.tone, /^t-(low|mid|high|mute)$/);
      assert.deepEqual(await focusOn(chartPage), { id: 'anTeamRobChartGo', field: '' }, 'the button that offered one row per assessment is gone with the body: the button of the chart has the focus');
      await shot(chartPage, 'team-rob-58-chart-one-row-per-assessment', { whole: true });
      /* The analysis of the consensus now meets two assessments for one study: refused, and the page says which study. */
      await toSensitivity(chartPage);
      await chartPage.locator('[data-an-team-exclude="some concerns"]').check();
      const askedAgain = watchSensitivity(chartPage);
      await chartPage.locator('#anTeamRobSenRun').click();
      await waitFor(chartPage, () => (document.getElementById('anTeamRobSensitivityStudies')?.textContent || '').includes('Mountain study'), 'the page says which study has more than one assessment', { timeout: 15000 });
      const refused = await sensitivityShown(chartPage);
      /* What the server says of the same body: the studies it names are the studies the page names. */
      const serverSaid = await http(team.base + RECORDS + '/sensitivity', { method: 'POST', token: adjudicator.token, body: askedAgain.find(item => item.method === 'POST').body });
      const params = serverSaid.data?.params || serverSaid.data?.detail?.params || serverSaid.data?.details?.params || {};
      const catalogNow = await must(team.base + RECORDS + '/catalog', { token: adjudicator.token });
      const studyOfRef = ref => (catalogNow.strata || []).flatMap(stratum => stratum.results || []).find(item => item.result_id === ref?.result_id)?.study_id;
      const label = id => (catalogNow.studies.find(study => study.study_id === id) || {}).label || id;
      const named = [...new Set([...(params.pending || []).map(item => item.study_id), ...(params.missing_result_refs || []).map(studyOfRef), ...(params.ambiguous || []).map(item => studyOfRef(item.result_ref))].map(label))];
      note('what the page says of the analysis of two assessments for one study', { status: refused.status, studies: refused.studies, server: serverSaid.data });
      assert.deepEqual([askedAgain.filter(item => item.method === 'POST').length, askedAgain.find(item => item.method === 'POST').body.selector.kind, refused.rows, serverSaid.status, (params.ambiguous || []).length > 0],
        [1, 'consensus', [], 400, true], 'one request, refused by the server because a study has two assessments');
      assert.equal(refused.studies, '涉及的研究：' + named.join(' · '), 'the page names the studies the server named');
      assert.ok(refused.status.length > 4, 'the reason is said');
      await shot(chartPage, 'team-rob-67-sensitivity-refused', { whole: true });
    });

    await check('after all of this the page of a coder asked nothing of the consensus and has no way to it; the note of the consensus is nowhere on it', async () => {
      const network = watchAnswers(pageB);
      const sent = watchConsensus(pageB);
      await comeBack(pageB, 'coder');
      await waitFor(pageB, () => document.querySelectorAll('#anTeamRobMine tbody tr').length >= 2, 'the list of the second coder');
      /* The coder walks everything the coder's page has: a form opened, changed and given up. */
      await pageB.locator('#anTeamRobAct-1-edit').click();
      await waitFor(pageB, () => !document.getElementById('anTeamRobForm').hidden, 'the form of the second coder\'s assessment');
      await pageB.locator(field('rationale:missing outcome data')).fill('Changed and given up (' + wordB + ').');
      await pageB.locator('#anTeamRobCancel').click();
      await confirmDialog(pageB);
      await waitFor(pageB, () => document.getElementById('anTeamRobForm').hidden, 'the form is given up');
      if (await pageB.locator('#anTeamRobTab-mine').count()) await pageB.locator('#anTeamRobTab-mine').click();
      await pageB.waitForTimeout(600);
      await network.settle();
      const routes = [...new Set(network.answers.map(answer => answer.method + ' ' + sharedRoute(answer.route)))].sort();
      note('the routes of the review the second coder\'s page was answered by after the consensus was recorded and revised', routes);
      assert.deepEqual(routes, ['GET ', 'GET /catalog'], 'the catalog and the list only');
      assert.deepEqual(sent, [], 'no request to the routes of the consensus');
      assert.equal(await pageB.locator('#anTeamRobTab-consensus, #anTeamRobTab-overview, #anTeamRobTab-compare, #anTeamRobRecord, #anTeamRobConsensus').count(), 0, 'no tab and no way to a consensus');
      assert.ok(noteWord, 'the consensus was recorded by the check before, with a word of its own in its note');
      for (const answer of network.answers) {
        assert.equal(answer.text.includes(noteWord), false, 'the note of the consensus is in no answer');
        assert.equal(answer.text.includes('Revised after the third revision'), false, 'nor the note of the revision');
      }
      assert.deepEqual(await wordOnPage(pageB, noteWord), NOWHERE, 'the note of the consensus is nowhere on the page');
    });

    await check('the page of a coder keeps the one tab of the coder\'s own assessments and asks the catalog and the list and no other route of the review', async () => {
      recordA = recordA || await listedTo(coder.token, 'TR-S2', coder.username);
      const network = watchAnswers(pageB);
      const asked = watchChart(pageB);
      const analysisAsked = watchSensitivity(pageB);
      await comeBack(pageB, 'coder');
      await waitFor(pageB, () => document.querySelectorAll('#anTeamRobMine tbody tr').length >= 2, 'the list of the second coder');
      assert.deepEqual((await pageB.locator(TABS).allTextContents()).map(text => text.trim()), [SENTENCES.zh.mine],
        'no tab of the progress or of the comparison');
      assert.equal(await pageB.locator(OVERVIEW + ', ' + COMPARE + ', #anTeamRobTab-overview, #anTeamRobTab-compare, #anTeamRobTab-sensitivity, #anTeamRobTab-export').count(), 0);
      /* The chart, the analysis and the export: no tab and nothing of them on the page, and while the page was asked again not one request to their routes. */
      assert.deepEqual([await pageB.locator('#anTeamRobTab-chart, #anTeamRobChart, #anTeamRobSensitivity, #anTeamRobExport').count(), asked, analysisAsked], [0, [], []], 'no chart, no analysis, no export, and nothing asked of them');
      await network.settle();
      const routes = [...new Set(network.answers.map(answer => answer.method + ' ' + sharedRoute(answer.route)))].sort();
      note('the routes of the review the second coder\'s page was answered by', routes);
      assert.deepEqual(routes, ['GET ', 'GET /catalog'], 'the catalog and the list of the records: the progress and the comparison are made of these two');
      const last = JSON.parse(network.answers.filter(answer => answer.route.endsWith(RECORDS)).at(-1).text);
      assert.deepEqual([last.records.length, last.records.every(row => row.reviewer_id === other.username)], [2, true], 'the coder\'s own assessments only, though others assessed too');
      for (const answer of network.answers) {
        assert.equal(answer.text.includes(wordA), false, 'the word of the first coder is in no answer');
        assert.equal(answer.text.includes(recordA.record_id), false, 'nor the first coder\'s record');
      }
    });

    /* ---- QUADAS-2 against the template of robvis: said by the one who checked robvis. The template
     * takes Study, D1-D4 and Overall; the table this page writes for QUADAS-2 has A1-A3 and no
     * Overall (the tool records no overall judgement), and Unclear is turned blank on import. ---- */
    await check('QUADAS-2 does not fit the template of robvis: under the chart of the first coder the page says all of it, and the downloads stay', async () => {
      /* The first coder assesses the Mountain study once more, with QUADAS-2: every domain judged, the reference standard Unclear. */
      const QUADAS = ['patient selection', 'index test', 'reference standard', 'flow and timing',
        'applicability: patient selection', 'applicability: index test', 'applicability: reference standard'];
      await comeBack(mine, 'coder');
      await waitFor(mine, () => document.querySelectorAll('#anTeamRobMine tbody tr').length >= 2, 'the list of the first coder');
      await mine.locator('#anTeamRobNew').click();
      await waitFor(mine, () => !document.getElementById('anTeamRobForm').hidden, 'the form of a new assessment');
      await mine.locator(field('study')).selectOption({ label: 'Mountain study' });
      await mine.locator(field('tool')).selectOption({ label: 'QUADAS-2 · 2011' });
      for (const key of QUADAS) {
        await mine.locator(field('domain:' + key)).selectOption(key === 'reference standard' ? 'unclear' : 'low');
        await mine.locator(field('rationale:' + key)).fill('Judged on the coder\'s own reading of the report.');
      }
      await mine.locator(field('locator')).fill('Table 2, page 5');
      await mine.locator('#anTeamRobSave').click();
      await waitFor(mine, () => document.getElementById('anTeamRobForm').hidden, 'the QUADAS-2 assessment is saved', { timeout: 15000 });
      assert.ok((await listRows(mine)).some(row => row[1] === 'QUADAS-2 · 2011'), 'listed with its tool');
      /* The focus is on the row of the assessment just saved, and stays there: the list sits in the
         scroll container of the card's own, so the analysis page's script does not move it (a moved
         table gives the focus up to the body). Read after the page had time to react to the change. */
      await mine.evaluate(() => new Promise(resolve => setTimeout(resolve, 500)));
      const savedRow = (await listRows(mine)).findIndex(row => row[1] === 'QUADAS-2 · 2011');
      assert.ok(savedRow >= 0, 'the row of the assessment saved is in the list');
      assert.deepEqual(await focusOn(mine), { id: 'anTeamRobAct-' + savedRow + '-edit', field: '' }, 'after a save the focus is on the row of the assessment saved');
      /* The adjudicator charts the first coder with QUADAS-2: one row, and under it all of what robvis would not take. */
      await comeBack(chartPage, 'reconciler');
      await toChart(chartPage);
      await chartPage.locator('#anTeamRobChartTool').selectOption({ label: 'QUADAS-2 · 2011' });
      await chartPage.locator('#anTeamRobChartWhose').selectOption({ label: coder.username });
      const asked = watchChart(chartPage);
      await chartPage.locator('#anTeamRobChartGo').click();
      await chartDrawn(chartPage, 1);
      const shown = await chartShown(chartPage);
      const LIMIT_QUADAS = '当前数据无法直接导入 robvis（robvis 模板要求包含「总体」列，该评估工具不记录总体判定 / robvis 模板不包含适用性列，无法导入这些列 / robvis 无法识别「不确定」，导入后相应单元格将为空）。';
      note('what the chart of QUADAS-2 says of robvis', { limit: shown.limit, rows: shown.rows.map(row => row.study), pending: shown.pending, caption: shown.caption });
      assert.deepEqual([asked.length, asked[0].body.selector.kind, asked[0].body.framework, shown.rows.map(row => row.study), shown.limit],
        [1, 'reviewer', 'QUADAS-2', ['Mountain study'], LIMIT_QUADAS], 'the three reasons, in one sentence');
      assert.deepEqual(shown.buttons.slice(1).map(button => button[1]), ['下载 robvis 导入表（CSV）', '下载图表数据（JSON）'], 'the downloads stay');
      await shot(chartPage, 'team-rob-69-chart-quadas-robvis-limit', { whole: true });
      /* What the analysis may exclude on, with this tool: the four risk-of-bias domains only (the
         server refuses the applicability domains). The tool chosen for the chart is the analysis's. */
      await toSensitivity(chartPage);
      const targets = await chartPage.locator('#anTeamRobSenTarget option').evaluateAll(nodes => nodes.map(node => [node.value, node.textContent]));
      note('what the QUADAS-2 analysis may exclude on', targets);
      assert.deepEqual(targets.map(item => item[0]), ['patient selection', 'index test', 'reference standard', 'flow and timing'], 'no applicability domain among what to exclude on');
    });
    await closePages(pages.filter(p => !p.isClosed() && ![chartPage].includes(p)));

    /* ---- Narrower than 720 pixels, the keyboard, and a language written from right to left. ---- */
    const OPEN_TABS = ['overview', 'compare', 'consensus', 'chart', 'sensitivity', 'export'];
    const layoutOf = page => page.evaluate(() => {
      const pick = document.getElementById('anTeamRobTabPick'), strip = document.getElementById('anTeamRobTabs');
      const wrap = document.querySelector('#anTeamRobPanel .an-team-rob-scroll');
      return { width: window.innerWidth, page: document.documentElement.scrollWidth, pick: pick && getComputedStyle(pick).display, strip: strip && getComputedStyle(strip).display,
        same: pick?.selectedOptions?.[0]?.textContent.trim() === document.querySelector('#anTeamRobTabs [aria-selected="true"]')?.textContent.trim(),
        wrap: wrap ? [wrap.tabIndex, wrap.getAttribute('aria-label'), wrap.scrollWidth > wrap.clientWidth] : null,
        heads: [...document.querySelectorAll('#anTeamRobPanel .an-team-rob-progress thead th')].map(th => [Math.round(th.getBoundingClientRect().width), Math.round(th.getBoundingClientRect().height)]) };
    });
    /* The comparison as cards: the head of the table is gone, a line is a block, the first cell says whose it is and the last what it is. */
    const cardsOf = page => page.evaluate(() => {
      const table = document.querySelector('#anTeamRobCompare table');
      const first = table.querySelector('tbody tr'), cell = first.querySelector('td.an-team-rob-given'), last = first.lastElementChild;
      return { head: getComputedStyle(table.tHead).display, row: getComputedStyle(first).display, rows: table.tBodies[0].rows.length,
        who: getComputedStyle(cell, '::before').content, what: getComputedStyle(last, '::before').content, text: last.textContent.trim() };
    });
    const openNarrow = async (options, role) => {
      const page = await open(browser, adjudicator.token, options);
      pages.push(page);
      await pickTheTask(page, team);
      await learned(page);
      await review(page);
      await settled(page, role);
      return page;
    };
    await check('at 390 pixels wide the tabs are one select and every tab fits the window; the tables scroll sideways in a wrapper that can be focused; the first column of the progress stays put and no head of the table shrinks to a strip; the comparison is one card per domain', async () => {
      const narrow = await openNarrow({ width: 390, height: 844 }, 'reconciler');
      const seen = [];
      /* The tab chosen stays on screen while the review is asked again, and what it shows is drawn once the answer is in (a reload may be on its way when the tab is chosen): the table of the progress and of the comparison is waited for before it is read. */
      const tables = { overview: 'anTeamRobOverview', compare: 'anTeamRobCompare' };
      for (const key of OPEN_TABS) {
        await narrow.locator('#anTeamRobTabPick').selectOption(key);
        await waitFor(narrow, key => document.getElementById('anTeamRobTabPick').value === key && document.querySelector('#anTeamRobTabs [aria-selected="true"]')?.dataset.anTeamTab === key, 'the tab chosen from the select', { arg: key });
        if (tables[key]) await waitFor(narrow, id => !!document.getElementById(id)?.querySelector('table'), 'the table of the tab on screen', { arg: tables[key] });
        await narrow.waitForTimeout(150);
        seen.push([key, await layoutOf(narrow)]);
      }
      note('the team review at 390 pixels wide, tab by tab', seen.map(([key, layout]) => [key, layout.page, layout.strip, layout.pick, layout.wrap, layout.heads]));
      for (const [key, layout] of seen) {
        assert.deepEqual([layout.page <= layout.width, layout.strip, layout.pick, layout.same], [true, 'none', 'block', true], key + ': nothing wider than the window, the strip gone, the select there and saying the tab on screen');
      }
      assert.deepEqual(seen[0][1].wrap, [0, '表格可横向滚动', true], 'the progress scrolls sideways in a wrapper that can be focused and is named');
      assert.ok(seen[0][1].heads.every(([width, height]) => width >= 24 && height <= 60), 'no head of the progress shrinks to a strip: ' + JSON.stringify(seen[0][1].heads));
      assert.equal(seen[1][1].wrap?.[0], 0, 'the comparison sits in one too');
      await narrow.locator('#anTeamRobTabPick').selectOption('compare');
      await comparisonDrawn(narrow);
      const cards = await cardsOf(narrow);
      assert.deepEqual([cards.head, cards.row, cards.rows > 0, cards.who.startsWith('"team-coder-'), cards.what, ['一致', '不一致'].includes(cards.text)],
        ['none', 'block', true, true, '"是否一致"', true], 'one card per domain, each cell captioned by its assessor and the last by what it is');
      await shot(narrow, 'team-rob-70-narrow-390-compare-cards', { whole: true });
      await narrow.locator('#anTeamRobTabPick').selectOption('overview');
      await progressDrawn(narrow);
      const stuck = await narrow.evaluate(() => { const th = document.querySelector('#anTeamRobOverview table thead th'); const style = getComputedStyle(th); return [style.position, style.whiteSpace, th.getBoundingClientRect().width]; });
      assert.deepEqual(stuck.slice(0, 2), ['sticky', 'nowrap'], 'the first column of the progress stays put while the table scrolls');
      await shot(narrow, 'team-rob-71-narrow-390-overview', { whole: true });
      /* The form of a consensus on a narrow screen: one field a line. */
      await narrow.locator('#anTeamRobRecord-0').click();
      await formOnScreen(narrow);
      const form = await narrow.evaluate(() => {
        const table = document.querySelector('#anTeamRobConsensus table');
        const widths = [...document.querySelectorAll('#anTeamRobConsensus select[data-an-team-field], #anTeamRobConsensus textarea[data-an-team-field]')].map(node => node.getBoundingClientRect().width);
        const first = table.tBodies[0].rows[0];
        return { head: getComputedStyle(table.tHead).display, row: getComputedStyle(first).display,
          captions: [...first.cells].slice(1).map(cell => cell.getAttribute('data-an-team-who') || cell.getAttribute('data-an-team-label')), widest: Math.max(...widths), narrowest: Math.min(...widths), page: document.documentElement.scrollWidth };
      });
      note('the form of a consensus at 390 pixels wide', form);
      assert.deepEqual([form.head, form.row, form.captions.length, form.captions.every(Boolean), form.page <= 390, form.narrowest >= 250],
        ['none', 'block', 3, true, true, true], 'one card per domain, every cell captioned, the controls take the width, nothing wider than the window');
      await shot(narrow, 'team-rob-72-narrow-390-consensus-form', { whole: true });
      /* English at 390: the long caption of a column stays a line, not thirty. */
      const english390 = await openNarrow({ language: 'en', width: 390, height: 844 }, 'reconciler');
      const wide = await layoutOf(english390);
      note('the team review in English at 390 pixels wide', { page: wide.page, heads: wide.heads });
      assert.deepEqual([wide.page <= 390, wide.heads.every(([width, height]) => height <= 60)], [true, true], 'the heads of the progress are lines, not strips');
      await shot(english390, 'team-rob-73-narrow-390-english-overview', { whole: true });
    });

    await check('at 600 pixels wide and in forced colours the comparison is cards too, the caption of every cell is still said, and a line that differs keeps its outline', async () => {
      const narrow = await openNarrow({ width: 600, height: 900 }, 'reconciler');
      await narrow.locator('#anTeamRobCompare-1').click();
      await comparisonDrawn(narrow);
      let cards = await cardsOf(narrow);
      assert.deepEqual([cards.head, cards.row, cards.who.startsWith('"team-coder-'), cards.what], ['none', 'block', true, '"是否一致"']);
      assert.equal((await layoutOf(narrow)).page <= 600, true, 'nothing wider than the window');
      await narrow.emulateMedia({ forcedColors: 'active' });
      await narrow.waitForTimeout(300);
      cards = await cardsOf(narrow);
      const lines = await narrow.evaluate(() => {
        const differing = document.querySelectorAll('#anTeamRobCompare tr.an-team-rob-diff');
        return { count: differing.length, outline: differing.length ? getComputedStyle(differing[0]).outlineStyle : 'no line differs' };
      });
      assert.deepEqual([cards.who.startsWith('"team-coder-'), cards.what, lines.outline === 'solid' || (lines.count === 0 && lines.outline === 'no line differs')],
        [true, '"是否一致"', true], 'in forced colours the captions stay, and a line that differs (when there is one) has its outline: ' + JSON.stringify(lines));
      await shot(narrow, 'team-rob-74-narrow-600-forced-colours', { whole: true });
    });

    /* The focus reaches a control by the Tab key alone, from wherever it is; a form is filled the
     * same way: Tab to the next control, and for each what it asks. */
    const tabUntil = async (page, wanted, limit = 500) => {
      for (let step = 0; step < limit; step++) {
        const here = await page.evaluate(() => { const node = document.activeElement; return node ? (node.id || node.getAttribute('data-an-team-field') || (node.textContent || '').trim().slice(0, 40)) : ''; });
        if (here === wanted) return step;
        await page.keyboard.press('Tab');
      }
      return -1;
    };
    const byKeyboard = async (page, save, act) => {
      for (let step = 0; step < 90; step++) {
        const name = await page.evaluate(() => { const node = document.activeElement; return node ? (node.id || node.getAttribute('data-an-team-field') || node.tagName) : ''; });
        if (name === save) return name;
        await act(name);
        await page.keyboard.press('Tab');
      }
      throw new Error('the save button was never reached by the Tab key');
    };
    await check('with the keyboard alone: the review is entered, an assessment is filled and saved, and a consensus is revised; the focus falls on the first field of a form that opens and comes back to the button that opened it', async () => {
      /* Type ahead on native selects: macOS uses ArrowDown to open the
         picker rather than choosing an option. English gives each target
         (Forest, QUADAS-2, Low) a distinct printable initial. */
      const mine = await open(browser, coder.token, { language: 'en' });
      pages.push(mine);
      await pickTheTask(mine, team);
      await learned(mine);
      await go(mine, { page: 'analysis', group: 'data', tool: 'risk-of-bias' });
      assert.ok(await tabUntil(mine, SENTENCES.en.name) >= 0, 'the entry of the review is on the way of the Tab key');
      await mine.keyboard.press('Enter');
      await settled(mine, 'coder');
      await waitFor(mine, () => document.querySelectorAll('#anTeamRobMine tbody tr').length >= 2, 'the list of the first coder');
      assert.ok(await tabUntil(mine, 'anTeamRobNew') >= 0, 'the way to a new assessment is reached');
      await mine.keyboard.press('Enter');
      await waitFor(mine, () => !document.getElementById('anTeamRobForm').hidden, 'the form opens from the keyboard');
      const first = await mine.evaluate(() => { const node = document.activeElement; return node?.getAttribute('data-an-team-field') || node?.id; });
      assert.equal(first, 'study', 'the focus falls on the first field');
      const before = (await must(team.base + RECORDS, { token: coder.token })).records.map(row => row.record_id);
      /* Choose the study, tool and judgements by their first letters, then type the reasons. */
      const reached = await byKeyboard(mine, 'anTeamRobSave', async name => {
        if (name === 'study') await mine.keyboard.press('F');
        else if (name === 'tool') await mine.keyboard.press('Q');
        else if (name.startsWith('domain:')) await mine.keyboard.press('L');
        else if (name.startsWith('rationale:') || name === 'locator') await mine.keyboard.type('Judged on the keyboard alone.');
      });
      await mine.keyboard.press('Enter');
      await waitFor(mine, () => document.getElementById('anTeamRobForm').hidden, 'the assessment is saved from the keyboard', { timeout: 15000 });
      const added = (await must(team.base + RECORDS, { token: coder.token })).records.find(row => !before.includes(row.record_id));
      note('the assessment saved from the keyboard', added && { framework: added.framework, study: added.study_id, judgements: Object.values(added.domains || {}).map(cell => cell.judgement) });
      assert.deepEqual([reached, !!added, added?.framework, added?.study_id, Object.values(added?.domains || {}).length, Object.values(added?.domains || {}).every(cell => cell.judgement === 'low')],
        ['anTeamRobSave', true, 'QUADAS-2', 'TR-S3', 7, true], 'one more assessment, QUADAS-2 on the Forest study, every one of its seven domains low');
      /* The focus is on the row of the assessment just saved, on its way to edit it (the list sits in
         the scroll container of the card's own, so the analysis page's script does not move it). */
      await mine.evaluate(() => new Promise(resolve => setTimeout(resolve, 500)));
      const savedAt = (await listRows(mine)).findIndex(row => row[0] === 'Forest study');
      assert.ok(savedAt >= 0, 'the assessment saved is in the list');
      const landedMine = await focusOn(mine);
      note('where the focus is after the assessment was saved from the keyboard', landedMine);
      assert.deepEqual(landedMine, { id: 'anTeamRobAct-' + savedAt + '-edit', field: '' }, 'after the save from the keyboard the focus is on the row of the assessment saved');
      /* The form opened again from the keyboard and given up without a change: the focus comes back to the button that opened it. */
      assert.ok(await tabUntil(mine, 'anTeamRobNew') >= 0, 'the way to a new assessment is reached again');
      await mine.keyboard.press('Enter');
      await waitFor(mine, () => !document.getElementById('anTeamRobForm').hidden, 'the form opens again');
      assert.ok(await tabUntil(mine, 'anTeamRobCancel') >= 0, 'the way to give the form up is reached');
      await mine.keyboard.press('Enter');
      await waitFor(mine, () => document.getElementById('anTeamRobForm').hidden, 'the form folds');
      assert.deepEqual(await focusOn(mine), { id: 'anTeamRobNew', field: '' }, 'the focus came back to the button that opened the form');
      /* The adjudicator: the way to revise the consensus of the Mountain study is reached by Tab and opened by Enter; the note is added to; saved by Enter. */
      await go(chartPage, { page: 'analysis', group: 'data', tool: 'risk-of-bias' });
      assert.ok(await tabUntil(chartPage, '团队共评') >= 0, 'the entry of the review is on the way of the Tab key');
      await chartPage.keyboard.press('Enter');
      await settled(chartPage, 'reconciler');
      /* The card opens on the tab it left. In the strip only the tab on screen is a stop of the Tab key;
         the Home key chooses the first tab, the progress. */
      let stops = 0;
      for (; stops < 400; stops++) { if (await chartPage.evaluate(() => !!document.activeElement?.closest?.('#anTeamRobTabs'))) break; await chartPage.keyboard.press('Tab'); }
      assert.ok(stops < 400, 'the tab on screen is a stop of the Tab key');
      await chartPage.keyboard.press('Home');
      await waitFor(chartPage, () => document.getElementById('anTeamRobTab-overview')?.getAttribute('aria-selected') === 'true', 'the tab of the progress is chosen from the keyboard');
      await progressDrawn(chartPage);
      assert.ok(await tabUntil(chartPage, 'anTeamRobRecord-0') >= 0, 'the way to revise the consensus of the River study is reached');
      await chartPage.keyboard.press('Enter');
      await formOnScreen(chartPage);
      const ofRiver = async () => (await must(team.base + RECORDS, { token: adjudicator.token })).records.filter(row => row.record_kind === 'consensus' && row.study_id === 'TR-S1').map(row => row.revision).sort((a, b) => a - b);
      const revisions = await ofRiver();
      await byKeyboard(chartPage, 'anTeamRobConsensusSave', async name => {
        if (name === 'consensus_rationale') await chartPage.keyboard.type(' Agreed on the keyboard alone.');
      });
      await chartPage.keyboard.press('Enter');
      await listOnScreen(chartPage);
      const after = await ofRiver();
      assert.deepEqual([after.length, after.at(-1)], [revisions.length, revisions.at(-1) + 1], 'the next revision of the same consensus');
      /* The focus is on the row of the consensus just saved, on its way to revise it: the row of the River study in the list. */
      const reviseOfRiver = await chartPage.evaluate(() => [...document.querySelectorAll('#anTeamRobConsensus tbody tr')]
        .map(tr => ({ study: tr.cells[0]?.textContent || '', id: tr.querySelector('[id$="-revise"]')?.id || '' })).find(row => row.study.includes('River study'))?.id || '');
      assert.ok(reviseOfRiver, 'the way to revise the consensus of the River study is in the list');
      const landed = await focusOn(chartPage);
      note('where the focus is after the consensus was saved from the keyboard', landed);
      assert.deepEqual(landed, { id: reviseOfRiver, field: '' }, 'after the save from the keyboard the focus is on the row of the consensus saved');
    });

    await check('in Arabic, written from right to left, the progress, the comparison and the form follow the direction', async () => {
      const rtl = await openNarrow({ language: 'ar', width: 390, height: 844 }, 'reconciler');
      const direction = selector => rtl.evaluate(name => { const node = document.querySelector(name); return node ? getComputedStyle(node).direction : null; }, selector);
      assert.deepEqual([await direction('#anTeamRobOverview table'), await direction('#anTeamRobTabPick'), await direction('#anTeamRobRecord-0'), (await layoutOf(rtl)).page <= 390],
        ['rtl', 'rtl', 'rtl', true], 'the table, the select and the button of the progress are written from the right');
      await shot(rtl, 'team-rob-75-arabic-390-overview', { whole: true });
      await rtl.locator('#anTeamRobCompare-1').click();
      await comparisonDrawn(rtl);
      assert.deepEqual([(await cardsOf(rtl)).row, await direction('#anTeamRobCompare table')], ['block', 'rtl']);
      await shot(rtl, 'team-rob-76-arabic-390-compare', { whole: true });
      await rtl.locator('#anTeamRobTabPick').selectOption('overview');
      await progressDrawn(rtl);
      await rtl.locator('#anTeamRobRecord-0').click();
      await formOnScreen(rtl);
      assert.equal(await direction('#anTeamRobConsensus'), 'rtl', 'the form too');
      await shot(rtl, 'team-rob-77-arabic-390-consensus-form', { whole: true });
    });

    /* ---- The records asked for again while a consensus is being saved: the list is read before the
     * save lands and comes back after it (the way "the consensus vanished" happened). ---- */
    await closePages(pages.filter(p => !p.isClosed()));

    await check('a list of the records read before a consensus was saved, coming back after the save: the saved revision stays in the list, no script error, and the focus is on its row', async () => {
      const page = await open(browser, adjudicator.token);
      pages.push(page);
      await pickTheTask(page, team);
      await learned(page);
      await review(page);
      await settled(page, 'reconciler');
      await chooseTab(page, 'consensus');
      await listOnScreen(page);
      const ofRiver = async () => (await must(team.base + RECORDS, { token: adjudicator.token })).records.filter(row => row.record_kind === 'consensus' && row.study_id === 'TR-S1')[0];
      const before = await ofRiver();
      assert.ok(before, 'the River study has a consensus to revise');
      await page.locator('#anTeamRobConsensus-0-revise').click();
      await formOnScreen(page);
      await page.locator(field('consensus_rationale')).fill('Revised while the analysis page asked for the records again.');
      /* The save is held before it reaches the server. The list asked for meanwhile is read by the
         server at once, before the save lands, and held on its way back to the page. */
      const deferred = () => { let release; const promise = new Promise(resolve => { release = resolve; }); return { promise, release: () => release() }; };
      const saveGate = deferred(), listBack = deferred(), saveArrived = deferred(), listArrived = deferred();
      const saveRoute = /\/analysis\/risk-of-bias\/v2\/shared\/consensus\//, listRoute = /\/analysis\/risk-of-bias\/v2\/shared(\?.*)?$/;
      await page.route(saveRoute, async route => { saveArrived.release(); await saveGate.promise; await route.continue(); });
      await page.route(listRoute, async route => {
        if (route.request().method() !== 'GET') { await route.continue(); return; }
        const response = await route.fetch();
        listArrived.release();
        await listBack.promise;
        await route.fulfill({ response });
      });
      const waitForRoute = async (gate, name) => {
        let timer;
        try {
          await Promise.race([gate.promise, new Promise((_, reject) => {
            timer = setTimeout(() => reject(new Error('Waiting for ' + name)), 30000);
          })]);
        } finally {
          clearTimeout(timer);
        }
      };
      try {
        await page.locator('#anTeamRobConsensusSave').click();
        await waitForRoute(saveArrived, 'consensus save');
        /* The core data of the analysis page arrive meanwhile: the review is asked again. */
        await page.evaluate(() => document.dispatchEvent(new CustomEvent('reviewflow:analysis-core-loaded')));
        await waitForRoute(listArrived, 'shared records response');
        /* The save lands first; then the list read before it comes back. */
        saveGate.release();
        for (let tries = 0; tries < 40 && (await ofRiver()).revision !== before.revision + 1; tries++) await page.waitForTimeout(250);
        assert.equal((await ofRiver()).revision, before.revision + 1, 'the save landed on the server');
        /* A moment for the page to take the answer in before the list comes back. */
        await page.waitForTimeout(400);
      } finally {
        saveGate.release();
        listBack.release();
      }
      await listOnScreen(page);
      await waitFor(page, () => (document.getElementById('anTeamRobConsensusStatus')?.textContent || '').startsWith('共识已保存'), 'the page says the consensus was saved');
      await waitFor(page, revision => (document.querySelector('#anTeamRobConsensus tbody tr')?.textContent || '').includes('第 ' + revision + ' 版'), 'the list shows the saved revision', { arg: before.revision + 1 });
      assert.equal((await ofRiver()).revision, before.revision + 1, 'one revision further on the server');
      assert.deepEqual(await focusOn(page), { id: 'anTeamRobConsensus-0-revise', field: '' }, 'the focus is on the row of the consensus');
      assert.deepEqual(page.pageErrors, [], page.pageErrors.join('\n'));
      await shot(page, 'team-rob-82-saved-while-asked-again');
      await page.unroute(saveRoute);
      await page.unroute(listRoute);
      await closePages([page]);
    });


    /* ---- The old personal records of the owner: a folded read-only box under the progress, and the
     * sentence on the chart of the owner personally. And the three ways: the appraisal workspace, the
     * review, the complete appraisal of the source report of an assessment, and back. ---- */
    await check('the legacy personal records of the owner are a folded read-only box under the progress of the review: opened, the sentence that says what they are sits above the five read-only values and an action to start a separate assessment; on the chart of the owner personally a sentence says why rows are left out', async () => {
      const page = await open(browser, owner.token, { language: 'zh' });
      pages.push(page);
      await pickTheTask(page, team);
      await learned(page);
      await review(page);
      /* The owner is an assessor at this point of the gate: the review opens on the tab of the owner's own
         assessments; the progress is chosen. */
      await settled(page, 'owner');
      await chooseTab(page, 'overview');
      const listed = await must(team.base + RECORDS, { token: owner.token });
      /* The box comes with the list of the records: waited for, not counted too early. */
      if (listed.legacy_pending.length) await page.locator('#anTeamRobLegacy').waitFor({ state: 'attached', timeout: 15000 });
      const box = page.locator('#anTeamRobLegacy');
      assert.equal(await box.count(), listed.legacy_pending.length ? 1 : 0, 'the box is there when the list has old records, and only then');
      assert.ok(listed.legacy_pending.length > 0, 'the owner\'s legacy record is still there');
      assert.equal(await box.evaluate(node => node.open), false, 'folded');
      assert.equal(await page.locator('#anTeamRobLegacy > summary').textContent(), '旧版个人记录（只读，' + listed.legacy_pending.length + ' 条）');
      await page.locator('#anTeamRobLegacy > summary').click();
      assert.equal(await page.locator('#anTeamRobLegacyNote').isVisible(), true);
      assert.equal(await page.locator('#anTeamRobLegacyNote').textContent(),
        '旧版个人记录来自「偏倚风险评价」工具，仅供查看，无法在团队共评中修改，也不会自动转为团队评估。如需纳入共识，请评估者在团队共评中重新评估。');
      assert.deepEqual((await page.locator('#anTeamRobLegacy th').allTextContents()).map(text => text.trim()), ['研究', '结果范围（比较 × 结局 × 时间点）', '评估工具和版本', '总体判定', '记录人', '操作']);
      assert.equal(await page.locator('#anTeamRobLegacy a, #anTeamRobLegacy input, #anTeamRobLegacy select').count(), 0, 'no way to edit the original');
      assert.deepEqual(await page.locator('#anTeamRobLegacy button').allTextContents(), listed.legacy_pending.map(() => '基于此记录新建个人评估'));
      const rows = await page.locator('#anTeamRobLegacy tbody tr').evaluateAll(lines => lines.map(line => [...line.children].map(cell => cell.textContent.trim())));
      note('the legacy rows', rows);
      assert.deepEqual(rows.map(row => [row.length, row[4]]), listed.legacy_pending.map(() => [6, owner.username]), 'the recorder still precedes the action');
      assert.ok(rows.every(row => row.every(cell => cell !== '')), 'every column says something');
      assert.deepEqual(await page.locator('#anTeamRobLegacy .an-team-rob-scroll').evaluate(node => [node.getAttribute('tabindex'), node.getAttribute('aria-label')]), ['0', '表格可横向滚动']);
      await shot(page, 'team-rob-79-legacy-box');
      /* The chart of the owner personally: the sentence says why. It is looked for where the owner is among
         whose judgements can be charted and the result scope is the one of the old record. */
      await chooseTab(page, 'chart');
      assert.equal(await page.locator('#anTeamRobLegacyView').count(), 0, 'nothing of the kind before a chart of the owner personally is asked for');
      const tools = await page.locator('#anTeamRobChartTool option').evaluateAll(nodes => nodes.map(node => node.value));
      const scopes = await page.locator('#anTeamRobChartScope option').evaluateAll(nodes => nodes.map(node => node.value));
      let said = null;
      for (const tool of tools) {
        await page.locator('#anTeamRobChartTool').selectOption(tool);
        const whos = await page.locator('#anTeamRobChartWhose option').evaluateAll(nodes => nodes.map(node => node.value));
        if (!whos.includes('reviewer:' + owner.username)) continue;
        for (const scope of scopes) {
          await page.locator('#anTeamRobChartScope').selectOption(scope);
          await page.locator('#anTeamRobChartWhose').selectOption('reviewer:' + owner.username);
          await page.locator('#anTeamRobChartGo').click();
          await page.locator('#anTeamRobChartCaption').waitFor({ state: 'visible', timeout: 10000 });
          if (await page.locator('#anTeamRobLegacyView').count()) { said = [tool, scope]; break; }
        }
        if (said) break;
      }
      note('the chart of the owner personally that says why', said);
      assert.ok(said, 'the owner is among whose judgements can be charted and the old record covers a result scope');
      assert.equal(await page.locator('#anTeamRobLegacyView').textContent(), '任务负责人已在个人工具中评估过这一范围。该记录会影响基于负责人个人评估的图表和敏感性分析，基于共识的结果不受影响。');
      await shot(page, 'team-rob-80-legacy-view-said');
      await closePages([page]);
    });

    await check('three ways round: from the appraisal workspace to the review, from the comparison of the review to the complete appraisal of the source report of an assessment, and back to the review', async () => {
      /* The owner is an assessor at this point of the gate: the appraisal workspace opens, and the comparison shows everyone's once asked. */
      const page = await open(browser, owner.token);
      pages.push(page);
      await pickTheTask(page, team);
      await learned(page);
      await appraisalWorkspace(page, team, owner.token);
      /* The appraisal workspace → the review. */
      await page.locator('#rfAppraisal button', { hasText: SENTENCES.zh.go }).first().waitFor({ state: 'visible', timeout: 15000 });
      await page.locator('#rfAppraisal button', { hasText: SENTENCES.zh.go }).first().click();
      await waitFor(page, selector => !document.querySelector(selector).classList.contains('an-view-hidden'), 'the review is shown', { arg: CARD });
      /* Everyone's assessments: the owner is an assessor, so the comparison is folded until asked. */
      await page.locator('#anTeamRobShowAll').waitFor({ state: 'visible', timeout: 15000 });
      await page.locator('#anTeamRobShowAll').click();
      await chooseTab(page, 'compare');
      /* The tab of the comparison has its own pick of the study: the first one. */
      await waitFor(page, () => (document.getElementById('anTeamRobComparePick')?.options.length || 0) >= 1, 'studies to compare are offered');
      await page.locator('#anTeamRobComparePick').selectOption({ index: 0 });
      await comparisonDrawn(page);
      const comparisonKey = await page.locator('#anTeamRobComparePick').inputValue();
      const ways = page.locator('#anTeamRobCompareAppraise button');
      const shown = await ways.evaluateAll(nodes => nodes.map(node => ({ record: node.getAttribute('data-an-team-appraise'), who: node.children[0].textContent,
        said: node.children[1].textContent, label: node.getAttribute('aria-label') })));
      note('the ways under the comparison', shown);
      assert.ok(shown.length >= 2, 'one way per assessor');
      assert.deepEqual(shown.map(item => [item.said, item.label]), shown.map(item => ['打开来源报告的完整评价', item.who + ': 打开来源报告的完整评价']));
      /* The first assessor's way: the page hands the source report of that assessment to the old editor,
         which goes to the coding page and looks the report up in the coding queue. The task of this gate
         has no article in its coding queue (its reports are named TEAM1 and the like), so what is seen
         here is the old editor's own word for a report that is not in the queue; the appraisal opening
         itself is seen only where the queue holds the report. */
      const records = await must(team.base + RECORDS, { token: owner.token });
      const record = records.records.find(item => item.record_id === shown[0].record);
      assert.equal(record.reviewer_id, shown[0].who, 'the way is of the assessment of that assessor');
      await page.evaluate(() => {
        window.__handed = [];
        const real = window.AnalysisRobEditor.openCompleteAppraisal;
        window.AnalysisRobEditor.openCompleteAppraisal = key => { window.__handed.push(key); return real(key); };
      });
      await ways.first().click();
      const reached = await waitFor(page, key => S.page === 'bench' && window.__handed.length === 1
        && (S.cbQueue?.[S.cbIdx]?.zotero_key === key || (document.getElementById('cbStatus')?.textContent || '').includes('编码队列')),
        'the old editor went to the coding page for that report', { timeout: 20000, arg: record.source.report_id }).catch(() => false);
      const state = await page.evaluate(() => ({ page: S.page, handed: window.__handed.slice(), at: S.cbIdx, queue: (S.cbQueue || []).length,
        said: (document.getElementById('cbStatus')?.textContent || '').slice(0, 60) }));
      note('the way to the complete appraisal', state);
      assert.ok(reached && state.handed[0] === record.source.report_id, 'the page hands the source report of that assessment to the old editor, which goes to the coding page: ' + JSON.stringify(state));
      await shot(page, 'team-rob-81-complete-appraisal-of-the-source');
      /* And back to the review: from the appraisal workspace when it is on screen (the report was in
         the queue and opened); else the way the menus go. The comparison is there again either way. */
      const wayBack = await page.locator('#rfAppraisal button', { hasText: SENTENCES.zh.go }).first().waitFor({ state: 'visible', timeout: 5000 }).then(() => true).catch(() => false);
      if (wayBack) await page.locator('#rfAppraisal button', { hasText: SENTENCES.zh.go }).first().click(); else await review(page);
      note('the way back to the review', wayBack ? 'the button of the appraisal workspace' : 'the address of the review, as the menus go: the workspace is not on screen after the old editor said the report is not in the queue');
      await waitFor(page, selector => !document.querySelector(selector).classList.contains('an-view-hidden'), 'the review is shown again', { arg: CARD });
      // The route may be visible before the server confirms the owner's role. Wait for the
      // comparison, then reveal the other assessors if re-entry folded them again.
      await page.locator('#anTeamRobOwnerHint').waitFor({ state: 'visible', timeout: 15000 });
      await chooseTab(page, 'compare');
      const picker = page.locator('#anTeamRobComparePick');
      await picker.waitFor({ state: 'visible', timeout: 15000 });
      const reveal = page.locator('#anTeamRobShowAll');
      if (await reveal.isVisible()) await reveal.click();
      await reveal.waitFor({ state: 'hidden' });
      await picker.selectOption({ value: comparisonKey });
      await comparisonDrawn(page);
      await ways.first().waitFor({ state: 'visible', timeout: 10000 });
      assert.equal(await ways.count(), shown.length, 'the same ways again');
      assert.deepEqual(await ways.evaluateAll(nodes => nodes.map(node => node.dataset.anTeamAppraise)),
        shown.map(item => item.record), 'each assessor links to the same source assessment after returning');
      await closePages([page]);
    });

    /* ---- Every language on screen: what still shows an English sentence, a Chinese sentence or a
     * key. The sentences of the analysis, of the export and the robvis notes were translated in this
     * segment: none of them may be left in the other eight languages and in Arabic. The rest (the
     * sentences of the earlier segments) is listed for the translation batch. ---- */
    const TRANSLATED = ['robvis_no_overall', 'robvis_no_applicability', 'robvis_wording', 'tab_pick', 'run', 'target', 'target_overall', 'exclude', 'no_exclusion', 'model',
      'model_fixed', 'model_random', 'model_random_pm', 'model_random_reml', 'interval', 'ci_normal', 'ci_hksj', 'no_hksj_fixed', 'running', 'run_saved', 'col_analysis',
      'col_studies', 'col_pooled', 'col_ci', 'col_excluded', 'all_studies', 'after_exclusion', 'viewing_run', 'sensitivity_limit', 'audit_report', 'fmt_docx', 'fmt_pptx',
      'fmt_csv', 'fmt_tex', 'pick_run', 'source_changed', 'state_unavailable', 'recorder_col', 'copy_legacy',
      'owner_assessor_banner', 'owner_assessor_hint'];
    await check('in every language the sentences of the analysis and of the export are translated; whatever still shows English, Chinese or a key is listed for the translation batch', async () => {
      /* The rows of the dictionary, read as the page reads them: the text between the two backticks. */
      const source = fs.readFileSync(path.join(__dirname, '..', '..', 'custom_frontend', 'analysis_rob_shared_locale.js'), 'utf8');
      const rows = source.slice(source.indexOf('`') + 1, source.lastIndexOf('`')).split('\n')
        .map(line => line.split('|')).filter(cells => cells.length === 11);
      /* The names of the formats, and a word that is the same in Portuguese and in English, are not an
         English sentence left behind. */
      const SAME = ['fmt_docx', 'fmt_pptx', 'fmt_csv', 'fmt_tex', 'ci_normal'];
      const english = new Set(rows.filter(cells => !/^fmt_/.test(cells[0])).map(cells => cells[2])), chinese = new Set(rows.map(cells => cells[1]));
      const ofMine = (text, at) => rows.some(cells => cells[at] === text && TRANSLATED.includes(cells[0]) && !SAME.includes(cells[0]));
      /* In the dictionary itself: none of these sentences says what the English says in the other eight
         languages, every one has as many placeholders as the Chinese, and a line of its own in Arabic. */
      const arabic = fs.readFileSync(path.join(__dirname, '..', '..', 'custom_frontend', 'arabic_locale.js'), 'utf8');
      const LANGUAGES = ['fr', 'ru', 'es', 'ja', 'pt', 'de', 'sr', 'ko'];
      assert.equal(rows.length, 160, 'every row of the dictionary is read');
      for (const key of TRANSLATED) {
        const row = rows.find(cells => cells[0] === key);
        assert.ok(row, key + ' is in the dictionary');
        const places = (row[1].match(/\{\d+\}/g) || []).length;
        assert.equal((row[2].match(/\{\d+\}/g) || []).length, places, key + ': the English has as many placeholders as the Chinese');
        assert.deepEqual(LANGUAGES.flatMap((name, at) => {
          const cell = row[at + 3], faults = [];
          if (!SAME.includes(key) && cell === row[2]) faults.push(name + ': English');
          if ((cell.match(/\{\d+\}/g) || []).length !== places) faults.push(name + ': placeholders');
          return faults;
        }), [], key);
        assert.ok(arabic.includes("'robTeam." + key + "':"), key + ': no line in the Arabic table');
      }
      const left = [];
      for (const language of ['fr', 'ru', 'es', 'ja', 'pt', 'de', 'sr', 'ko', 'ar']) {
        const page = await open(browser, adjudicator.token, { language });
        pages.push(page);
        await pickTheTask(page, team);
        await learned(page);
        await review(page);
        await settled(page, 'reconciler');
        const seen = [];
        for (const key of OPEN_TABS) {
          await chooseTab(page, key);
          await page.waitForTimeout(120);
          const texts = await page.evaluate(() => {
            const out = [];
            for (const id of ['anTeamRobBanner', 'anTeamRobTabs', 'anTeamRobPanel']) {
              const root = document.getElementById(id);
              if (!root) continue;
              const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
              for (let node = walker.nextNode(); node; node = walker.nextNode()) { const text = node.textContent.trim(); if (text) out.push(text); }
            }
            for (const option of document.getElementById('anTeamRobTabPick')?.options || []) out.push(option.textContent.trim());
            return out;
          });
          for (const text of texts) if (/^rob(Team|Editor)\./.test(text) || english.has(text) || chinese.has(text)) seen.push(text);
        }
        const unique = [...new Set(seen)];
        left.push([language, unique.length, unique.filter(text => ofMine(text, 2) || ofMine(text, 1)).length, unique.slice(0, 14)]);
        await closePages([page]);
      }
      note('what still shows English, Chinese or a key, by language', left);
      for (const [language, , mineLeft] of left) assert.equal(mineLeft, 0, language + ': a sentence of the analysis or of the export is not translated');
    });


    if (flowStopped) note('the flow stopped at', flowStopped);
    await check('a reload of the review that lands while the mouse is pressed on the save of a form: the save is made all the same, for the controls of the form are not replaced under the mouse', async () => {
      const page = await open(browser, coder.token);
      pages.push(page);
      await pickTheTask(page, team);
      await learned(page);
      await review(page);
      await settled(page, 'coder');
      await waitFor(page, () => document.querySelectorAll('#anTeamRobMine tbody tr').length >= 2, 'the list of the coder');
      const revision = async () => (await must(team.base + RECORDS, { token: coder.token })).records
        .filter(row => row.study_id === 'TR-S1' && row.framework === 'RoB 2').map(row => row.revision).sort((a, b) => a - b).at(-1);
      const before = await revision();
      assert.ok(before, 'the coder has an assessment of the River study with RoB 2');
      await openFormOfRow(page, 'edit');
      await page.locator(field('rationale:randomization process')).fill('Pressed while the review was asked again.');
      const sent = sentWrites(page);
      /* The review is asked again with its answer held; the mouse goes down on the save; the answers
         come in (the tab is drawn again); the mouse goes up. A browser gives the click to the node the
         press and the release both ended on, and to nothing when they ended on two nodes: when the
         whole block was built again, the save was asked for by nobody. */
      const answered = Promise.all([
        page.waitForResponse(response => response.url().includes('/analysis/risk-of-bias/v2/shared/catalog')),
        page.waitForResponse(response => new URL(response.url()).pathname.endsWith('/analysis/risk-of-bias/v2/shared'))]);
      await page.route(CATALOG_ROUTE, async route => { await new Promise(resolve => setTimeout(resolve, 1200)); await route.continue(); });
      await page.evaluate(() => document.dispatchEvent(new CustomEvent('reviewflow:analysis-core-loaded')));
      await page.locator('#anTeamRobSave').scrollIntoViewIfNeeded();
      const box = await page.locator('#anTeamRobSave').boundingBox();
      await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
      await page.mouse.down();
      await answered;
      await page.waitForTimeout(400);
      await page.mouse.up();
      await page.unroute(CATALOG_ROUTE);
      await waitFor(page, () => document.getElementById('anTeamRobForm').hidden, 'the form closes after the release', { timeout: 8000 });
      note('the press, the redraw and the release', { sent, revision: [before, await revision()] });
      assert.deepEqual(sent, ['PATCH'], 'the save was asked for by the click that began before the redraw');
      assert.equal(await revision(), before + 1, 'and the revision is on the server');
    });
    await check('only the assessing owner can use the read-only legacy row to create a separate first revision', async () => {
      const before = await must(team.base + RECORDS, { token: owner.token });
      const old = before.legacy_pending[0];
      assert.equal(old.study_id, 'TR-S2');
      const page = await open(browser, owner.token);
      pages.push(page);
      await pickTheTask(page, team);
      await learned(page);
      await review(page);
      await settled(page, 'owner');
      await chooseTab(page, 'overview');
      await page.locator('#anTeamRobLegacy > summary').click();
      const writes = sentWrites(page);
      await page.locator('#anTeamRobAct-0-copy').click();
      await page.locator('#anTeamRobForm').waitFor({ state: 'visible' });
      assert.equal(await page.locator('#anTeamRobForm > b').first().textContent(), '新建评估');
      assert.equal(await page.locator(field('study')).inputValue(), old.study_id);
      assert.equal(await page.locator(field('scope')).inputValue(), JSON.stringify([old.comparison, old.outcome, old.timepoint]));
      assert.equal(await page.locator(field('tool')).inputValue(), '', 'the variant of the personal record is unknown');
      await page.locator(field('tool')).selectOption({ label: 'RoB 2 · 2019-08-22 · 分配效应' });
      for (const key of DOMAINS) {
        assert.equal(await page.locator(field('domain:' + key)).inputValue(), old.domains[key].judgement);
        assert.equal(await page.locator(field('rationale:' + key)).inputValue(), old.domains[key].rationale);
      }
      assert.equal(await page.locator(field('overall')).inputValue(), old.overall.judgement);
      assert.equal(await page.locator(field('overall_rationale')).inputValue(), old.overall.rationale);
      assert.deepEqual(writes, [], 'nothing sent until save');
      await shot(page, 'team-rob-85-legacy-new');
      await page.locator('#anTeamRobSave').click();
      await page.locator('#anTeamRobForm').waitFor({ state: 'hidden' });
      assert.ok((await listRows(page)).some(([study, , state]) => study === 'Mountain study' && state === '第 1 版'));
      assert.deepEqual(writes, ['POST']);
      const after = await must(team.base + RECORDS, { token: owner.token });
      assert.deepEqual(after.legacy_pending, before.legacy_pending);
      assert.equal(after.records.length, before.records.length + 1);
      const saved = after.records.find(row => !before.records.some(item => row.record_id === item.record_id));
      assert.deepEqual([saved.record_kind, saved.reviewer_id, saved.study_id, saved.revision], ['independent', owner.username, old.study_id, 1]);
      assert.notEqual(saved.record_id, old.record_id);
      const catalog = await must(team.base + RECORDS + '/catalog', { token: owner.token });
      const scope = catalog.strata.find(item => item.comparison === old.comparison && item.outcome === old.outcome && item.timepoint === old.timepoint);
      const current = scope.results.filter(item => item.study_id === old.study_id && item.is_current);
      assert.ok(current.length);
      assert.deepEqual(saved.result_links.map(link => [link.result_id, link.effect_version_id]).sort(),
        current.map(item => [item.result_id, String(item.effect_version_id)]).sort());
      await shot(page, 'team-rob-86-legacy-saved');
      await page.evaluate(() => window.RFWorkspaceShell.navigate({ page: 'home' }));
      await waitFor(page, () => S.page === 'home', 'left the review after saving');
      await closePages([page]);

      const otherPage = await open(browser, coder.token);
      pages.push(otherPage);
      await pickTheTask(otherPage, team);
      await learned(otherPage);
      await review(otherPage);
      await settled(otherPage, 'coder');
      await otherPage.locator('#anTeamRobMine tbody tr').first().waitFor({ state: 'visible' });
      assert.equal(await otherPage.locator('#anTeamRobLegacy, [id$="-copy"][id^="anTeamRobAct-"]').count(), 0);
      assert.equal(await otherPage.getByText('基于此记录新建个人评估', { exact: true }).count(), 0);
      await shot(otherPage, 'team-rob-87-coder-no-legacy');
      await closePages([otherPage]);
    });

    await check('a single press through a refresh creates and revises a consensus without losing the note selection', async () => {
      const task = await teamTask(owner, { coder, adjudicator, norole: other });
      await reviewResults(task, owner.token);
      const enter = async member => {
        const page = await open(browser, member.token);
        pages.push(page);
        await pickTheTask(page, task);
        await learned(page);
        await review(page);
        await settled(page, member.business);
        return page;
      };
      for (const member of [coder, other]) {
        const page = await enter(member);
        await openFormOfRow(page, 'start');
        await page.locator(field('tool')).selectOption({ label: 'RoB 2 · 2019-08-22 · 分配效应' });
        await fillJudgements(page);
        await page.locator(field('locator')).fill('Table 1');
        await page.locator('#anTeamRobSave').click();
        await page.locator('#anTeamRobForm').waitFor({ state: 'hidden' });
        await closePages([page]);
      }
      const page = await enter(adjudicator);
      const writes = sentWrites(page);
      const refresh = async () => {
        const list = page.waitForResponse(r => new URL(r.url()).pathname === task.base + RECORDS);
        await page.evaluate(() => document.dispatchEvent(new CustomEvent('reviewflow:analysis-core-loaded')));
        const response = await list;
        assert.equal(response.status(), 200);
        await response.finished();
        await quiet(page);
      };
      await page.locator('#anTeamRobRecord-0').click();
      await page.locator('#anTeamRobBase-0').click();
      for (const revision of [1, 2]) {
        if (revision === 2) await page.locator('#anTeamRobConsensus-0-revise').click();
        const reason = page.locator(field('consensus_rationale'));
        const text = 'Agreed after reading the report, revision ' + revision;
        await reason.fill(text);
        await reason.evaluate(node => {
          node.scrollIntoView({ block: 'center', behavior: 'instant' });
          node.setSelectionRange(3, 8);
        });
        await refresh();
        const selection = await reason.evaluate(node => [node.value, document.activeElement === node, node.selectionStart, node.selectionEnd]);
        await shot(page, 'team-rob-consensus-selection-' + revision);
        const save = page.locator('#anTeamRobConsensusSave');
        await save.scrollIntoViewIfNeeded();
        const box = await save.boundingBox();
        await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
        let release;
        const held = new Promise(resolve => { release = resolve; });
        await page.route(CATALOG_ROUTE, async route => { await held; await route.continue(); }, { times: 1 });
        const asked = page.waitForRequest(CATALOG_ROUTE);
        const refreshed = refresh();
        try {
          await asked;
          await page.mouse.down();
        } finally {
          release();
        }
        try {
          await refreshed;
        } finally {
          await page.mouse.up();
        }
        // The browser can deliver the request event after mouse.up() returns.
        await listOnScreen(page);
        await quiet(page);
        note('consensus after one release', { revision, selection, writes: [...writes] });
        assert.deepEqual(writes, revision === 1 ? ['POST'] : ['POST', 'PATCH']);
        assert.deepEqual(selection, [text, true, 3, 8]);
        const saved = (await must(task.base + RECORDS, { token: adjudicator.token })).records.filter(r => r.record_kind === 'consensus');
        assert.deepEqual(saved.map(row => [row.revision, row.consensus_rationale]), [[revision, text]]);
        await shot(page, 'team-rob-consensus-release-' + revision);
      }
      await page.locator('#anTeamRobConsensus-0-revise').click();
      await page.locator(field('consensus_rationale')).fill('Leave without saving this edit');
      await refresh();
      await checkLeaveGuard(page, 'consensus_rationale', 'team-rob-consensus-discard', true);
      assert.deepEqual(writes, ['POST', 'PATCH'], 'discarding the last edit sends no write');
      await closePages([page]);
    });

    await check('no script error on the way either', async () => {
      for (const opened of pages) assert.deepEqual(opened.pageErrors, [], opened.pageErrors.join('\n'));
    });
    }
  } finally {
    await closePages(pages);
    await browser.close();
  }
  console.log(JSON.stringify({ checks: results.filter(result => result.ok !== null).length, results }));
  if (results.some(result => result.ok === false)) process.exit(1);
}

main().catch(error => {
  console.error(String((error && error.stack) || error));
  const failed = results.filter(result => result.ok === false).length;
  console.log(JSON.stringify({ checks: results.filter(result => result.ok !== null).length, failed,
    results: [...results, { name: 'the run itself', ok: false, message: String(error) }] }));
  process.exit(1);
});
