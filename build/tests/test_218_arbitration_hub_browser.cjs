'use strict';
const assert = require('node:assert/strict');
const {chromium} = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');
const {register, inviteCoders, businessRole, importReferences, articleKeys, decideAll,
  stageModes, http, must, nav, openAs, pickTask, shot, pageErrors} =
  require('./test_218_arbitration_workspace_browser.cjs');

async function hub() {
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
    page = await openAs(browser,token,{viewport:{width:1228,height:895}});
    page.setDefaultTimeout(6000);
    await pickTask(page,id);
    await page.evaluate(()=>go('merge'));
    await page.waitForFunction(()=>location.hash.endsWith('/arbitration'));
    const at = s => page.locator(s);
    const click = s => at(s).click();
    await at('#rf-hub-begin').waitFor();
    await shot(page,'overview');
    assert.equal(await at('button.ah-entry').count(),4);
    assert.equal(await at('.ah-privacy').innerText(),'裁决提交前，其他用户行为与笔记暂不可见。');
    assert.ok(!(await at('#rf-arbitration-hub').innerText()).includes('hidden vote'));
    const summary=await must(task+'/screening-arbitrations/hub/summary?stage=stage1',{token});
    assert.equal(summary.n_conflict,4);
    assert.equal(summary.merged,undefined);
    const root=task+'/screening-arbitrations/hub/';
    assert.equal((await http(root+'archives?stage=stage1',{token:a.token})).status,403);
    assert.equal((await http(root+'summary?stage=stage1',{token:a.token})).status,403);
    const themes=await page.evaluate(()=>RFThemeSuites.themes.map(t=>t.id));
    for(const theme of themes){
      await page.evaluate(theme=>RFThemeSuites.select(theme),theme);
      await page.waitForFunction(t=>(document.documentElement.dataset.rfTheme||'default')===t,theme);
      assert.ok(await at('.ah-grid').evaluate(e=>e.scrollWidth<=e.clientWidth+1),theme);
      await page.evaluate(()=>document.fonts.ready);
      await page.waitForTimeout(250); // Capture the settled palette, including global header transitions.
      await shot(page,'overview-'+theme);
      await click('#themeBtn');
      await page.waitForFunction(()=>document.documentElement.dataset.theme==='dark');
      await page.waitForTimeout(250);
      assert.ok(await at('.ah-grid').evaluate(e=>e.scrollWidth<=e.clientWidth+1),theme);
      await shot(page,'dark-'+theme);
      await click('#themeBtn');
    }
    await page.evaluate(()=>RFThemeSuites.select('nord'));
    for(const lang of ['en','fr','ru','es','ja','pt','de','sr','ko','ar','zh-CN']){
      await page.evaluate(lang=>RFLang.set(lang),lang);
      await page.waitForFunction(lang=>lang==='zh-CN'
        ?document.querySelector('[data-hub-tab=overview]')?.textContent==='裁决概览'
        :document.documentElement.lang.startsWith(lang),lang);
      await at('#rf-hub-begin').waitFor();
      const words=await at('#rf-arbitration-tabs, #rf-arbitration-hub').allInnerTexts();
      assert.doesNotMatch(words.join(' '),/hub\.|desk\.|\{\d\}/);
      if(!['zh-CN','ja'].includes(lang))assert.doesNotMatch(words.join(' '),/[\u4e00-\u9fff]/);
      assert.equal(await at('.ah-surface').evaluate(e=>e.scrollWidth<=e.clientWidth+1),true,lang);
      await shot(page,'words-'+lang);
    }
    await at('#rf-hub-import').click();
    const files=['include','exclude'].map((d,i)=>({name:'review'+i+'.csv',mimeType:'text/csv',
      buffer:Buffer.from('zotero_key,decision,exclusion_reason\n'+keys.map(k=>k+','+d+',reason').join('\n')+'\n')}));
    await at('.ah-dialog input[type=file]').setInputFiles(files);
    await at('.ah-dialog input[type=checkbox]').check();
    const preview=page.waitForResponse(r=>r.url().includes('/hub/preview'));
    await click('.ah-dialog .ah-primary');
    const reply=await preview;
    assert.equal(reply.status(),200,await reply.text());
    assert.doesNotMatch(await reply.text(),/decision_review|hidden vote|reason_review/);
    await shot(page,'csv-preview');
    await click('.ah-dialog .ah-primary');
    await at('.ah-notice').waitFor();
    await click('#rf-hub-begin');
    await click('#rf-arbitration-include');
    await click('#rf-arbitration-confirm');
    await click('[data-hub-tab=overview]');
    assert.match(await at('.ah-ratio').innerText(),/1 \/ 4/);
    assert.equal((await read()).summary.decided,0);
    await at('button.ah-entry .ah-pending').first().click();
    await click('#rf-arbitration-exclude');
    await at('#rf-arbitration-reason').selectOption('__custom__');
    await at('#rf-arbitration-custom').fill('Wrong design');
    await click('#rf-arbitration-confirm');
    await at('#rf-arbitration-personal-note').fill('Demo note');
    await click('[data-hub-tab=overview]');
    const shapes=new Set();
    for(const state of ['include','exclude','draft','pending']){
      const field=at('.ah-entry .ah-'+state).first();
      await field.waitFor();
      const glyph=await field.evaluate(e=>getComputedStyle(e,'::before').maskImage);
      assert.ok(glyph.includes('svg'));
      shapes.add(glyph);
    }
    assert.equal(shapes.size,4);
    await page.waitForTimeout(3200); // Wait for the previous confirmation toast to clear.
    await shot(page,'states');
    await click('#themeBtn');
    await page.waitForTimeout(250);
    await shot(page,'states-dark');
    await click('#themeBtn');
    await click('[data-hub-tab=history]');
    await at('button.ah-entry .ah-exclude').waitFor();
    assert.equal(await at('.ah-records button.ah-entry').count(),2);
    await shot(page,'in-progress');
    await click('[data-hub-tab=overview]');
    await click('.ah-source');
    await click('.ah-dialog .ah-btn:first-child');
    await at('#rf-hub-begin:enabled').waitFor();
    assert.match(await at('.ah-ratio').innerText(),/0 \/ 4/);
    await click('.ah-totals button');
    await at('dialog .ah-team').waitFor();
    await page.keyboard.press('Escape');
    await at('.ah-search input').fill('online tutorials');
    assert.equal(await at('button.ah-entry').count(),1);
    await click('button.ah-entry');
    await at('#rf-arbitration-include').waitFor();
    await shot(page,'reader');
    await click('#rf-arbitration-include');
    await click('#rf-arbitration-skip');
    await page.waitForFunction(() => document.querySelector('#rf-arbitration-jump')?.value === '2');
    await click('[data-hub-tab=overview]');
    assert.match(await at('.ah-ratio').innerText(),/草稿 1/);
    await click('[data-hub-tab=history]');
    await at('.ah-records .ah-empty').waitFor();
    await click('[data-hub-tab=overview]');
    await click('#rf-hub-begin');
    await at('#rf-arbitration-include').waitFor();
    for(let i=0;i<4;i++){
      const include=at('#rf-arbitration-include');
      await include.waitFor();
      if(!await at('#rf-arbitration-confirm').isEnabled())await include.click();
      const saved=page.waitForResponse(r=>r.url().endsWith('/session/item'));
      await click('#rf-arbitration-confirm');
      const update=await saved;
      assert.equal(update.status(),200,await update.text());
      await at('[data-hub-tab=overview]:enabled').waitFor();
    }
    await at('#rf-hub-begin:enabled').waitFor();
    await click('#rf-hub-begin');
    await shot(page,'archive');
    await click('.ah-dialog .ah-primary');
    await at('.ah-records button.ah-entry').first().waitFor();
    await shot(page,'records');
    assert.equal(await at('.ah-records button.ah-entry').count(),4);
    const archived=(await must(root+'archives?stage=stage1',{token})).batches;
    assert.equal(archived.length,1);
    const archivedURL=root+'archives?stage=stage1&record_id='+archived[0].id;
    assert.equal((await http(archivedURL,{token:other.token})).status,404);
    assert.doesNotMatch((await http(archivedURL,{token})).text,/hidden vote|personal|screeners|reviewer/);
    await at('.ah-records button.ah-entry').first().click();
    await at('.ah-inventory .ah-line').first().waitFor();
    await shot(page,'detail');
    await click('.ah-inventory .ah-btn');
    await at('.ah-dialog select').selectOption('exclude');
    await at('.ah-dialog textarea').fill('Corrected on review');
    const corrected=page.waitForResponse(r=>r.url().endsWith('/team-arbitration/correction'));
    await click('.ah-dialog .ah-primary');
    const change=await corrected;
    assert.ok(change.ok(),await change.text());
    await at('.ah-inventory .ah-line').first().waitFor();
    assert.match(await at('.ah-inventory').innerText(),/Corrected on review/);
    assert.ok((await must(archivedURL,{token})).items.every(item=>item.decision==='include'));
    await shot(page,'corrected');
    await page.keyboard.press('Escape');
    await at('.ah-stage').selectOption('stage2');
    await at('[data-hub-tab=overview][aria-current=page]').waitFor();
    await shot(page,'stage2');
    const offline=(await must('/api/tasks',{method:'POST',token,body:{name:'CSV session'}})).task_id;
    await importReferences(token,offline,records.map((title,i)=>
      'TY  - JOUR\nTI  - '+title+'\nAU  - Costa, Niko\nPY  - '+(2023+i)+'\nER  -\n').join('\n'),'csv.ris');
    await businessRole(token,offline,owner.user_id,'reconciler');
    await stageModes(token,offline,'paused');
    const csvKeys=await articleKeys(token,offline,4);
    await nav(page,'home');
    await pickTask(page,offline);
    await page.evaluate(()=>go('arbitration'));
    await at('#rf-hub-import:enabled').waitFor();
    if(await at('#rf-arbitration-stage').inputValue()!=='stage1')await at('#rf-arbitration-stage').selectOption('stage1');
    await click('#rf-hub-import');
    await at('dialog input[type=file]').setInputFiles(['include','exclude','exclude'].map((d,i)=>({
      name:'participant'+i+'.csv',mimeType:'text/csv',
      buffer:Buffer.from('zotero_key,decision,exclusion_reason\n'+csvKeys.map((k,j)=>
        k+','+(i===2&&j===1?'exclude':j?'include':d)+',reason').join('\n')+'\n')})));
    await at('dialog input[type=checkbox]').check();
    await click('.ah-dialog .ah-primary');
    await at('.ah-dialog').filter({hasText:'4 / 4'}).waitFor();
    await click('.ah-dialog .ah-primary');
    await at('.ah-notice').waitFor();
    assert.equal(await at('.ah-pairs .ah-line').count(),4);
    await shot(page,'csv-three');
    assert.equal(await at('.ah-entry .ah-pending').count(),2);
    await click('#rf-hub-begin');
    for(let i=0;i<2;i++){
      await click('#rf-arbitration-include');
      await click('#rf-arbitration-confirm');
    }
    await click('#rf-hub-begin');
    const save=page.waitForResponse(r=>r.url().endsWith('/screening-arbitrations'));
    await click('.ah-dialog .ah-primary');
    const csvSaved=await save;
    assert.ok(csvSaved.ok(),await csvSaved.text());
    const csvHistory=await must('/api/tasks/'+offline+'/screening-arbitrations/hub/archives?stage=stage1',{token});
    assert.equal(csvHistory.batches.length,1);
    // An owner without adjudication rights gets anonymous totals, never the paper list.
    await nav(page,'home');
    await businessRole(token,id,owner.user_id,'coder');
    const rights=await must(root+'access',{token});
    assert.equal(rights.owner,true);
    assert.equal(rights.judge,false);
    assert.equal((await http(root+'archives?stage=stage1',{token})).status,403);
    await pickTask(page,id);
    await page.evaluate(()=>go('arbitration'));
    await at('#rf-arbitration-stage:enabled').waitFor();
    if(await at('#rf-arbitration-stage').inputValue()!=='stage1')await at('#rf-arbitration-stage').selectOption('stage1');
    await at('.ah-team .ah-line').first().waitFor();
    assert.equal(await at('[data-hub-tab=history], [data-hub-tab=reader], #rf-hub-import, .ah-entry, #rf-arbitration-card').count(),0);
    await shot(page,'owner-summary');
    assert.deepEqual(pageErrors,[]);
    console.log(JSON.stringify({checks:1,failed:0}));
  } catch (error) {
    if (page) await shot(page,'failure');
    console.error(pageErrors);
    throw error;
  } finally { await browser.close(); }
}
hub().catch(error=>{ console.error(error); process.exitCode=1; });
