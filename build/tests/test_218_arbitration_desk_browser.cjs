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
  for (const text of ['Population','Design']) {
    await must(task + '/reason-library?stage=screen',{method:'POST',token,body:{stage:'screen',text}});
  }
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
    if (await page.evaluate(()=>window.RFArbitrationHub?.enabled()))
      await page.locator('[data-hub-tab=reader]:enabled').click();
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
    assert.equal(await at('.arb-judge h3').first().innerText(),'裁决意见');
    assert.equal((await at('.arb-paper .arb-disclosure').innerText()).trim(),'裁决提交前，其他用户行为与笔记暂不可见。');
    const undo = '.arb-judge .rf-tags-undo';
    assert.equal(await at(undo).isDisabled(),true);
    assert.equal(await at('#rf-arbitration-save-status').innerText(),'尚未选择裁决意见');
    await shot(page,'desktop');
    await click('#rf-arbitration-manage');
    const manager = at('dialog.arb-tag-manager');
    await manager.locator('[data-focus="new:name"]').fill('研究设计');
    assert.equal(await manager.locator('select').count(),0);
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
    await page.setViewportSize({width:1247,height:730});
    const scrollCheck = await page.evaluate(() => {
      const read = sel => document.querySelector(sel).getBoundingClientRect().y;
      const box = document.querySelector('.arb-sections');
      const positions = () => [read('#rf-arbitration-include'),read('#rf-arbitration-confirm')];
      const before = positions();
      box.scrollTop = box.scrollHeight;
      const after = positions(), moved = box.scrollTop;
      box.scrollTop = 0;
      return {before,after,moved};
    });
    assert.deepEqual(scrollCheck.before,scrollCheck.after);
    assert.ok(scrollCheck.moved>0 && scrollCheck.after[1]<690);
    await page.setViewportSize({width:1247,height:989});
    const tags = '.arb-judge .rf-tags-option input';
    const synced = () => at('.arb-judge .rf-tags[aria-busy=false]').waitFor();
    for (const index of [0,1,2]) {
      await at(tags).nth(index).check();
      await synced();
    }
    for (const count of [2,1]) {
      await click(undo);
      await synced();
      assert.equal(await at(tags+':checked').count(),count);
      assert.equal(await at(tags).first().isChecked(),true);
    }
    await click('.arb-judge .rf-tags-head .arb-fold');
    assert.equal(await at(tags).first().isVisible(),false);
    await click('.arb-judge .rf-tags-head .arb-fold');
    await click('.arb-fold[aria-controls=rf-arbitration-evidence]');
    assert.equal(await at(evidence).isVisible(),false);
    await at('.top #rfDecisionSound').waitFor();
    const observeDecisions = () => page.evaluate(() => {
      window.observedDecisions = [];
      new MutationObserver(records => {
        for (const record of records) for (const node of record.addedNodes) {
          if (node.matches?.('.rf-action-pulse')) window.observedDecisions.push(node.dataset.action);
        }
      }).observe(document.body, {childList:true});
    });
    await observeDecisions();
    const selectedIcon = () => at('.rf-arbitration-decisions [aria-pressed=true]').evaluate(
      button => getComputedStyle(button, '::before').maskImage);
    await click('#rf-arbitration-exclude');
    assert.equal(await selectedIcon(), 'none');
    const reasonPicker = at('#rf-arbitration-reason');
    await reasonPicker.press('Shift+ArrowDown');
    const firstReason = await reasonPicker.inputValue();
    assert.ok(firstReason && firstReason !== '__save_reason__');
    await reasonPicker.press('Shift+ArrowDown');
    assert.notEqual(await reasonPicker.inputValue(),firstReason);
    await reasonPicker.press('Shift+ArrowUp');
    assert.equal(await reasonPicker.inputValue(),firstReason);
    await at('#rf-arbitration-save-status[data-state=saved]').waitFor();
    const draft = await read();
    assert.equal(draft.summary.decided,0);
    assert.equal(draft.personal[key].reason,firstReason);
    await reasonPicker.selectOption('__custom__');
    await at('#rf-arbitration-custom').fill('private draft');
    await at(note).fill('private note');
    await page.evaluate(()=>document.activeElement.blur());
    await at('#rf-arbitration-abstract').evaluate(node => {
      const range = document.createRange();
      range.selectNodeContents(node);
      getSelection().removeAllRanges();
      getSelection().addRange(range);
    });
    await page.keyboard.press('q');
    assert.equal(await at(evidence).isVisible(),true);
    assert.equal(await at(evidence).inputValue(), abstract);
    await at('#rf-arbitration-save-status[data-state=saved]').waitFor();
    await shot(page,'selected');
    const paper = at('.arb-paper');
    const width = (await paper.boundingBox()).width;
    await click(funnel);
    await at('#rf-reading-conditions-arbitration').waitFor();
    assert.equal(await at('.arb-judge').isVisible(),false);
    assert.equal((await paper.boundingBox()).width,width);
    const phrase = '#arbitration-filter-contains';
    const matches = () => at('#rf-reading-conditions-arbitration .rf-reading-result').innerText();
    await at(phrase).fill('104 learners');
    assert.match(await matches(),/4 \/ 4/);
    await at(phrase).fill('no such text');
    assert.match(await matches(),/0 \/ 4/);
    await at(phrase).fill('');
    await at('.arb-years').selectOption({label:'2023'});
    assert.match(await matches(),/1 \/ 4/);
    await at('#rf-reading-conditions-arbitration .rf-reading-clear-filters').click();
    await at('.arb-tag-filter').selectOption({label:'延时回忆'});
    assert.match(await matches(),/1 \/ 4/);
    await at('#rf-reading-conditions-arbitration .rf-reading-clear-filters').click();
    assert.match(await matches(),/4 \/ 4/);
    await shot(page,'filters');
    await click('#rf-reading-conditions-arbitration .arb-back');
    await click(funnel);
    await click('.arb-show-list');
    assert.equal(await at('.arb-judge').isVisible(),true);
    assert.equal(await at(list).getAttribute('aria-expanded'),'true');
    await click(list);
    assert.equal(await at(note).inputValue(),'private note');
    assert.equal(await at('#rf-arbitration-custom').inputValue(),'private draft');
    assert.deepEqual(await page.evaluate(() => window.observedDecisions), [], 'draft edits are silent');
    await click('#rf-arbitration-skip');
    await page.waitForFunction(() => window.observedDecisions.includes('skip'));
    await page.waitForFunction(() => document.querySelector('#rf-arbitration-jump')?.value === '2');
    assert.equal(await at(note).inputValue(),'');
    await at(tags).first().waitFor();
    assert.equal(await at(undo).isDisabled(),true);
    await page.route('**/screening-arbitrations/session/personal',route=>route.abort(),{times:1});
    await at(note).fill('retry note');
    await at('#rf-arbitration-save-status [role=alert]').waitFor();
    await click('#rf-arbitration-save-status button');
    await at('#rf-arbitration-save-status[data-state=saved]').waitFor();
    assert.ok(Object.values((await read()).personal).some(entry=>entry.note==='retry note'));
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
    await observeDecisions();
    const restored=at('#rf-arbitration-prev:visible, [data-hub-tab=reader]:enabled');
    // A full reload restores the session and task before mounting the reader.
    await restored.first().waitFor({timeout:25000});
    if(!await at('#rf-arbitration-prev').isVisible())await click('[data-hub-tab=reader]');
    await at('#rf-arbitration-prev').waitFor();
    await click('#rf-arbitration-prev');
    await at('#rf-arbitration-custom').waitFor();
    assert.equal(await at(note).inputValue(),'private note');
    assert.equal(await at('#rf-arbitration-custom').inputValue(),'private draft');
    await at('.arb-judge .rf-tags-option input:checked').waitFor();
    await click(list);
    const currentRow = at('#rf-arbitration-reader .rf-reading-record[aria-current="true"]');
    assert.equal(await currentRow.evaluate(el => getComputedStyle(el).boxShadow),'none');
    assert.equal(await selectedIcon(), 'none');
    await shot(page,'list');
    await click(list);
    await click(chosen);
    assert.match(await selectedIcon(), /m4 12\.5 5 5L20 6\.5/);
    assert.equal((await read()).summary.decided,0);
    await page.keyboard.press('Control+Enter');
    await page.waitForFunction(() => document.querySelector('#rf-arbitration-jump')?.value === '2');
    assert.deepEqual(await page.evaluate(() => window.observedDecisions), ['include']);
    const after = await read();
    assert.equal(after.summary.decided,1);
    assert.equal(after.personal[key].choice,'');
    assert.equal(after.personal[key].note,'private note');
    assert.ok(!(await http(url+'?stage=stage1',{token})).text.includes('private note'));
    await click('#rf-arbitration-prev');
    await at('#rf-arbitration-reveal').waitFor();
    assert.match(await selectedIcon(), /m4 12\.5 5 5L20 6\.5/);
    await shot(page,'reveal');
    assert.equal(await at('.arb-commit #rf-arbitration-revise').innerText(),'修改裁决');
    await click('#rf-arbitration-revise');
    await at(chosen).waitFor();
    assert.deepEqual(pageErrors,[]);
    console.log(JSON.stringify({checks:1,failed:0}));
  } catch (error) {
    if (page) await shot(page,'failure');
    console.error(pageErrors);
    throw error;
  } finally { await browser.close(); }
}
desk().catch(error=>{ console.error(error); process.exitCode=1; });
