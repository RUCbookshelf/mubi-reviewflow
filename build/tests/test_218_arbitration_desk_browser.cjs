'use strict';
const assert = require('node:assert/strict');
const {chromium} = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');
const {register, inviteCoders, businessRole, importReferences, articleKeys, decideAll,
  stageModes, http, must, nav, openAs, pickTask, shot, pageErrors} =
  require('./test_218_arbitration_workspace_browser.cjs');

async function desk() {
  const owner = await register('deskowner'), a = await register('deska');
  const b = await register('deskb'), other = await register('deskpeer');
  const token = owner.token;
  const {task_id:id} = await must('/api/tasks', {method:'POST',token,body:{name:'Desktop arbitration'}});
  const task = '/api/tasks/' + id, url = task + '/screening-arbitrations/session';
  const records = ['Spaced retrieval and delayed word recall in online tutorials',
    'Comparing methods of practice in adult language learners', 'A different experimental protocol for memory tests',
    'Learning vocabulary after a semester abroad'];
  const abstract = 'This study examined whether spacing retrieval practice across online tutorials improves delayed recall of newly learned words. A total of 104 learners of English completed a three-week program in two groups. Both groups studied the same 48 unfamiliar words and spent the same amount of time on practice. One group retrieved each word across several tutorials, while the comparison group completed all retrieval trials within a single session.';
  await importReferences(token,id,records.map((title,i) =>
    'TY  - JOUR\nTI  - ' + title + '\nAU  - Costa, Niko\nAB  - ' + abstract + '\nJO  - ReviewFlow Synthetic Language Studies\nPY  - ' + (2023+i) + '\nER  -\n').join('\n'), 'desk.ris');
  const keys = await articleKeys(token,id,4);
  await businessRole(token,id,owner.user_id,'reconciler');
  await inviteCoders(token,id,[a,b,other]);
  await businessRole(token,id,other.user_id,'reconciler');
  await decideAll(a.token,id,keys,'/decisions','include');
  await decideAll(b.token,id,keys,'/decisions','exclude','hidden vote');
  await stageModes(token,id,'paused');
  const groups = task + '/article-tags/groups';
  const group = {name:'测量指标',selection:'multiple',tags:['延时回忆','即时回忆','再认','学习体验'],
    definitions:['一周后测量','','','']};
  await must(groups,{method:'POST',token,body:group});
  const read = (who=token,stage='stage1') => must(url+'?include_personal=true&stage='+stage,{token:who});
  const initial = await read(), key = initial.items[0].zotero_key;
  const browser = await chromium.launch();
  let page;
  try {
    page = await openAs(browser,token,{viewport:{width:1247,height:989}});
    page.setDefaultTimeout(6000);
    await pickTask(page,id);
    await nav(page,'arbitration');
    const at = s => page.locator(s);
    const click = s => at(s).click();
    const chosen = '#rf-arbitration-include';
    const note = '#rf-arbitration-personal-note', evidence = '#rf-arbitration-evidence';
    const funnel = '#arbitrationConditionsToggle', list = '#arbitrationQueueToggle';
    await at(chosen).waitFor();
    assert.equal(await at(list).getAttribute('aria-expanded'),'false');
    assert.equal(await at('#rf-arbitration-position').count(),1);
    assert.equal(await at('.rf-reader-pagination #rf-arbitration-position').innerText(),'1 / 4');
    assert.equal(await at('#rf-arbitration-reveal').count(),0);
    await at('.arb-judge .rf-tags-option').first().waitFor();
    await shot(page,'desktop');
    await click('#rf-arbitration-manage');
    const manager = at('dialog.arb-tag-manager');
    await manager.locator('[data-focus="new:name"]').fill('研究设计');
    await manager.locator('select').selectOption('single');
    const fields = manager.locator('.arb-tag-entry input');
    for (const [i,value] of ['随机对照','随机分组','非随机对照','非随机分配'].entries()) await fields.nth(i).fill(value);
    await shot(page,'manager');
    await manager.locator('[data-focus="new:submit"]').click();
    await manager.locator('.rf-tags-manage-group').nth(1).waitFor();
    await manager.locator('.rf-tags-manage-close').click();
    await at('.arb-judge .rf-tags-group').nth(1).waitFor();
    await at('.arb-judge .rf-tags-group .arb-caption button').last().click();
    assert.match(await at('.arb-definitions').innerText(),/随机分组/);
    await click('.arb-definitions button');
    await shot(page,'groups');
    await at('.arb-judge .rf-tags-option input').first().check();
    await at('.arb-judge .rf-tags[aria-busy=false]').waitFor();
    await click('#rf-arbitration-exclude');
    await at('#rf-arbitration-reason').selectOption('__custom__');
    await at('#rf-arbitration-custom').fill('private draft');
    await at(note).fill('private note');
    await at('#rf-arbitration-abstract').evaluate(node => {
      const range = document.createRange();
      range.selectNodeContents(node);
      getSelection().removeAllRanges();
      getSelection().addRange(range);
    });
    await click('.rf-arbitration-card-actions .arb-caption button');
    assert.equal(await at(evidence).inputValue(), abstract);
    const paper = at('.arb-paper');
    const width = (await paper.boundingBox()).width;
    await click(funnel);
    await at('#rf-reading-conditions-arbitration').waitFor();
    assert.equal(await at('.arb-judge').isVisible(),false);
    assert.equal((await paper.boundingBox()).width,width);
    await shot(page,'filters');
    await click('#rf-reading-conditions-arbitration .rf-reading-conditions-close');
    assert.equal(await at(note).inputValue(),'private note');
    assert.equal(await at('#rf-arbitration-custom').inputValue(),'private draft');
    await click('#rf-arbitration-skip');
    await page.waitForFunction(() => document.querySelector('#rf-arbitration-jump')?.value === '2');
    assert.equal(await at(note).inputValue(),'');
    const saved = await read();
    assert.equal(saved.summary.decided,0);
    assert.equal(saved.personal[key].note,'private note');
    assert.equal(saved.personal[key].reason,'private draft');
    assert.deepEqual((await read(other.token)).personal,{});
    const wrongStage = await http(url+'/personal',{method:'POST',token,body:{
      ...saved.personal[key],version:0,stage:'stage2',zotero_key:key}});
    assert.equal(wrongStage.data.detail.error_code,'arbitration_session_item_not_found');
    assert.equal((await http(url+'/personal',{method:'POST',token,body:{
      ...saved.personal[key],version:0,stage:'stage1',zotero_key:key}})).status,409);
    assert.equal((await http(url+'/item',{method:'POST',token,body:{
      personal_version:0,stage:'stage1',zotero_key:key,decision:'include'}})).status,409);
    await page.reload();
    await at('#rf-arbitration-prev').waitFor();
    await click('#rf-arbitration-prev');
    await at('#rf-arbitration-custom').waitFor();
    assert.equal(await at(note).inputValue(),'private note');
    assert.equal(await at('#rf-arbitration-custom').inputValue(),'private draft');
    await at('.arb-judge .rf-tags-option input:checked').waitFor();
    await click(list);
    await shot(page,'list');
    await click(list);
    await click(chosen);
    assert.equal((await read()).summary.decided,0);
    await page.keyboard.press('Control+Enter');
    await page.waitForFunction(() => document.querySelector('#rf-arbitration-jump')?.value === '2');
    const after = await read();
    assert.equal(after.summary.decided,1);
    assert.equal(after.personal[key].choice,'');
    assert.equal(after.personal[key].note,'private note');
    assert.ok(!(await http(url+'?stage=stage1',{token})).text.includes('private note'));
    await click('#rf-arbitration-prev');
    await at('#rf-arbitration-reveal').waitFor();
    await shot(page,'reveal');
    assert.deepEqual(pageErrors,[]);
    console.log(JSON.stringify({checks:1,failed:0}));
  } catch (error) {
    if (page) await shot(page,'failure');
    console.error(pageErrors);
    throw error;
  } finally { await browser.close(); }
}
desk().catch(error=>{ console.error(error); process.exitCode=1; });
