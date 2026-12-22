'use strict';
const assert = require('node:assert/strict');
const {chromium} = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');
const {register, inviteCoders, importReferences, articleKeys, decideAll, must, http, nav, openAs, pickTask, shot, pageErrors} =
  require('./test_218_arbitration_workspace_browser.cjs');

async function screeningDesk() {
  const {token} = await register('screenreader');
  const {task_id:id} = await must('/api/tasks', {method:'POST',token,body:{name:'Reading practice'}});
  const task = '/api/tasks/' + id;
  const records = ['Spaced retrieval and delayed word recall in online tutorials',
    'Comparing methods of practice in adult language learners', 'A different experimental protocol for memory tests',
    'Learning vocabulary after a semester abroad'];
  const abstract = 'This study examined whether spacing retrieval practice across online tutorials improves delayed recall of newly learned words. A total of 104 learners of English completed a three-week program in two groups. Both groups studied the same 48 unfamiliar words and spent the same amount of time on practice. One group retrieved each word across several tutorials, while the comparison group completed all retrieval trials within a single session.';
  await importReferences(token,id,records.map((title,i) =>
    'TY  - JOUR\nTI  - ' + title + '\nAU  - Costa, Niko\nAB  - ' + abstract + '\nJO  - ReviewFlow Synthetic Language Studies\nPY  - ' + (2023+i) + '\nER  -\n').join('\n'), 'desk.ris');
  const keys = await articleKeys(token,id,4);
  await decideAll(token,id,keys.slice(-2),'/decisions','include');
  const personal = (stage,key) => task+'/reading-personal/'+stage+'?zotero_key='+encodeURIComponent(key);
  const probe = personal('screen',keys[2]);
  const other = await register('otherreader');
  const put = (path,field,text,version) => http(path,{method:'PUT',token,body:{field,text,version}});
  assert.equal((await must(probe,{token})).note,'');
  assert.equal((await put(probe,'note','Private note',0)).status,200);
  assert.equal((await put(probe,'evidence','Abstract evidence',0)).status,200);
  assert.equal((await put(probe,'note','Stale value',0)).status,409);
  const inFull = await must(personal('fulltext',keys[2]),{token});
  assert.equal(inFull.note,'Private note');
  assert.equal(inFull.evidence,'');
  assert.ok([403,404].includes((await http(probe,{token:other.token})).status));
  assert.ok([403,404].includes((await http(probe,{method:'PUT',token:other.token,body:{field:'note',text:'other',version:1}})).status));
  assert.equal((await put(personal('screen','NO-SUCH-ARTICLE'),'note','invalid',0)).status,404);
  assert.equal((await put(probe,'note','',1)).status,200);
  assert.equal((await put(probe,'evidence','',1)).status,200);
  assert.equal((await put(probe,'note','Old browser data',0)).status,409);
  const team = await must('/api/tasks',{method:'POST',token,body:{name:'Private annotations'}});
  await importReferences(token,team.task_id,'TY  - JOUR\nTI  - Individual readings\nER  -\n','team.ris');
  const [teamKey] = await articleKeys(token,team.task_id,1);
  const personalPath = '/api/tasks/'+team.task_id+'/reading-personal/screen?zotero_key='+encodeURIComponent(teamKey);
  assert.equal((await put(personalPath,'note','owner only',0)).status,200);
  assert.equal((await put(personalPath,'evidence','owner quote',0)).status,200);
  await inviteCoders(token,team.task_id,[other]);
  const member = {token:other.token};
  assert.deepEqual(await must(personalPath,member),{note:'',evidence:'',note_version:0,evidence_version:0});
  await must(personalPath,{...member,method:'PUT',body:{field:'note',text:'reader only',version:0}});
  assert.equal((await must(personalPath,member)).note,'reader only');
  assert.equal((await must(personalPath,{token})).note,'owner only');
  for (const group of [
    {name:'测量指标',selection:'multiple',tags:['延时回忆','即时回忆','再认','学习体验'],definitions:['一周后测量','','','']},
    {name:'研究设计',selection:'single',tags:['随机对照','非随机对照','单组研究','其他','未说明']}])
    await must(task+'/article-tags/groups',{method:'POST',token,body:group});
  const browser = await chromium.launch();
  try {
    const page = await openAs(browser,token,{viewport:{width:1285,height:989}});
    page.setDefaultTimeout(6000);
    await pickTask(page,id);
    const at = s => page.locator(s);
    const click = s => at(s).click();
    await nav(page,'screen');
    await at('#btnInc').waitFor();
    await at('#scrBody .rf-tags-option').first().waitFor();
    const visible = sel => at(sel).waitFor({state:'visible'});
    const box = async sel => {
      const rect = await at(sel).boundingBox();
      assert.ok(rect && rect.height > 0 && rect.width > 0, sel+' has a visible area');
      return rect;
    };
    const checked = async (name,action) => {
      const response = page.waitForResponse(r=>r.url().includes(name) && r.request().method()==='POST');
      await action();
      assert.equal((await response).ok(),true,name);
    };
    const sameWidth = async (sel,width) => assert.ok(Math.abs((await box(sel)).width-width)<2,
      sel+' keeps its width');
    const screen = 'section[data-p="screen"] ', full = 'section[data-p="fulltext"] ';
    const title = () => at('#scrBody .scr-title-text').innerText();
    await visible(screen+'.sd-inspector');
    for (const sel of ['#btnInc','#btnSkip','#btnExc']) assert.ok((await box(sel)).x > (await box('.sd-paper')).x);
    const savedText = async (stage,field,action) => {
      const sent = page.waitForResponse(r=>r.url().includes('/reading-personal/'+stage+'?') &&
        r.request().method()==='PUT' && r.request().postDataJSON().field===field,{timeout:8000});
      await action();
      assert.equal((await sent).status(),200);
    };
    const quoteFrom = async (stage,node) => {
      await node.evaluate(element=>{
        const range = document.createRange();
        range.selectNodeContents(element);
        const selection = getSelection();
        selection.removeAllRanges();
        selection.addRange(range);
      });
      await savedText(stage,'evidence',()=>click('[data-p="'+stage+'"] .sd-personal .arb-quote'));
    };
    const checkHeader = async stage => {
      const list = '#rf-reading-list-'+stage;
      if (!await at(list).isVisible()) await click(stage==='screen' ? '#screenQueueToggle' : '#ftQueueToggle');
      const toggle = at(list+' .sd-list-toggle');
      const items = at(list+' .sd-list-items');
      assert.ok(await items.isHidden());
      assert.equal(await toggle.evaluate(node=>getComputedStyle(node,'::after').display),'none');
      await toggle.press('Enter');
      await items.waitFor({state:'visible'});
      assert.deepEqual(await items.locator('button').allInnerTexts(),['批量筛选判定','保存离线阅读包']);
      await shot(page,stage+'-list-menu');
      await page.keyboard.press('Escape');
      await items.waitFor({state:'hidden'});
      assert.ok(await at(list).isVisible());
      await toggle.click();
      await items.locator('button').filter({hasText:'保存离线阅读包'}).click();
      await items.waitFor({state:'hidden'});
      await page.waitForFunction(name=>JSON.parse(sessionStorage.getItem('rf.offline-reading-package.v1'))?.stage === name,stage);
      assert.equal(await at('[data-p="'+stage+'"] .sd-heading h3').innerText(),'操作面板');
    };
    await visible('#rf-screen-note:enabled');
    await shot(page,'screen');
    await checkHeader('screen');
    await quoteFrom('screen',at('.sd-paper .absbox'));
    const excerpt = await at('#rf-screen-evidence').inputValue();
    assert.ok(excerpt.includes('This study examined whether spacing'));
    const start = await title();
    await savedText('screen','note',async ()=>{
      await at('#rf-screen-note').fill('First reader note');
      await page.keyboard.press('ArrowLeft');
    });
    assert.equal(await title(),start);
    assert.equal(await at('#rf-screen-note').evaluate(node=>node.selectionStart),'First reader note'.length-1);
    await click('#scrBody .arb-note .arb-fold');
    assert.ok(await at('#rf-screen-note').isHidden());
    await click('#scrBody .arb-note .arb-fold');
    assert.equal(await at('#rf-screen-note').inputValue(),'First reader note');
    const checkPanelAlignment = async (selector, expected = null) => {
      const panel = await box(selector);
      const left = await box('#rf-reading-list-screen');
      assert.ok(Math.abs(left.y-panel.y)<1 && Math.abs(left.height-panel.height)<1,
        selector+' must match the list: '+JSON.stringify({left,panel}));
      if (expected) for (const key of ['x','y','width','height'])
        assert.ok(Math.abs(expected[key]-panel[key])<1, selector+' must keep '+key+' when switching panels');
      return panel;
    };
    await checkPanelAlignment('#scrBody .sd-inspector');
    // A non-screening arbitrator sees a permission notice above the card.
    const restoreAccess = await page.evaluate(() => {
      const enabled = S.screeningEnabled;
      S.screeningEnabled = false;
      syncScreeningNotices();
      return enabled;
    });
    const notice = await box('#scrScreeningNotice');
    const corner = await box('#screenQueueToggle');
    assert.ok(corner.y >= notice.y+notice.height-1, 'the list toggle must not cover the permission notice');
    assert.ok(Math.abs(corner.y-(await box('.sd-paper')).y)<2);
    assert.ok(await at(screen+'.sd-saved').isHidden());
    await shot(page,'screen-notice');
    const inspector = await checkPanelAlignment('#scrBody .sd-inspector');
    assert.ok(notice.x+notice.width<=inspector.x,'the notice only takes space above the paper');
    await click('#screenConditionsToggle');
    await visible('#rf-reading-conditions-screen');
    await checkPanelAlignment('#rf-reading-conditions-screen',inspector);
    await shot(page,'screen-notice-filters');
    await click('#rf-reading-conditions-screen .arb-back');
    await checkPanelAlignment('#scrBody .sd-inspector',inspector);
    await page.evaluate(enabled => { S.screeningEnabled = enabled; syncScreeningNotices(); },restoreAccess);
    await visible(screen+'.sd-saved');
    const more = screen+'.sd-more';
    await click(more+' > summary');
    await at(more+' .rfl-group-body button:visible').first().waitFor();
    await shot(page,'screen-more');
    await page.keyboard.press('Escape');
    await at(more+' .sd-more-body').waitFor({state:'hidden'});
    await click('#themeBtn');
    await shot(page,'screen-dark');
    await click('#themeBtn');
    const current = await title();
    await at('#sd-jump-screen').focus();
    await page.keyboard.press('ArrowRight');
    assert.equal(await title(),current,'arrows in the position field stay in the field');
    await click('.sd-paper .scr-title-text');
    await page.keyboard.press('ArrowLeft');
    assert.equal(await title(),current,'the first record does not wrap');
    await page.keyboard.press('ArrowRight');
    await page.waitForFunction(t=>document.querySelector('.sd-paper .scr-title-text')?.textContent !== t &&
      document.querySelector('[data-p="screen"] .sd-command .rf-reader-pagination span')?.textContent === '2 / 4', current);
    const second = await title();
    await visible('#rf-screen-note:enabled');
    assert.equal(await at('#rf-screen-note').inputValue(),'');
    assert.equal(await at('#rf-screen-evidence').inputValue(),'');
    await page.keyboard.press('ArrowLeft');
    await page.waitForFunction(t=>document.querySelector('.sd-paper .scr-title-text')?.textContent === t, current);
    await click(screen+'.sd-next');
    await page.waitForFunction(t => document.querySelector('#scrBody .scr-title-text')?.textContent !== t, current);
    assert.equal(await title(),second,'the keyboard and the toolbar follow the same queue');
    await click(screen+'.sd-prev');
    await page.waitForFunction(t => document.querySelector('#scrBody .scr-title-text')?.textContent === t, current);
    assert.equal(await at(screen+'.arb-stats strong').innerText(),'已筛选 2 / 4');
    await visible('#rf-screen-note:enabled');
    assert.equal(await at('#rf-screen-note').inputValue(),'First reader note');
    assert.equal(await at('#rf-screen-evidence').inputValue(),excerpt);
    assert.ok(await at('#scrBody .arb-evidence .arb-fold').isEnabled(),'a reused section can be folded after navigating back');
    await at('#scrBody .rf-tags-group .arb-caption button').first().waitFor();
    assert.ok(await at('#scrBody .rf-tags-group .arb-caption button').first().isEnabled());
    const paper = await box('.sd-paper');
    await click('#screenConditionsToggle');
    await visible('#rf-reading-conditions-screen');
    await sameWidth('.sd-paper',paper.width);
    assert.ok(await at('#btnInc').isHidden());
    await checkPanelAlignment('#rf-reading-conditions-screen');
    await shot(page,'filters');
    await page.keyboard.press('Escape');
    await visible('#btnSkip');
    await checked('/work-queue/screen/skip',()=>page.keyboard.press('2'));
    await page.waitForFunction(first => document.querySelector('#scrBody .scr-title-text')?.textContent !== first &&
      !!document.querySelector('#btnSkip:not(:disabled)'), current);
    assert.equal(await at(screen+'.arb-stats strong').innerText(),'已筛选 2 / 4');
    assert.match(await at(screen+'.arb-stats').innerText(),/其中跳过 1/);
    await checked('/work-queue/screen/skip',()=>click('#btnSkip'));
    await page.waitForFunction(() => S.screenSkippedKeys.size === 2 && !document.querySelector('#scrBody[aria-busy=true]'));
    assert.equal(await at(screen+'.arb-stats strong').innerText(),'已筛选 2 / 4');
    const list = '#rf-reading-list-screen';
    if (!(await at(list).isVisible())) await click('#screenQueueToggle');
    await at(list+' select').first().selectOption('skip');
    await page.waitForFunction(()=>document.querySelectorAll('#rf-reading-list-screen .rf-reading-record').length===2);
    await at(list+' .rf-reading-record').filter({hasText:current}).click();
    await page.waitForFunction(t=>document.querySelector('#scrBody .scr-title-text')?.textContent === t,current);
    await shot(page,'skipped');
    await click('#screenConditionsToggle');
    await visible('#rf-reading-conditions-screen .rf-reading-clear-filters');
    // Clear and dismiss in the same event loop turn, before the facet reply.
    await page.evaluate(() => {
      const panel = document.querySelector('#rf-reading-conditions-screen');
      panel.querySelector('.rf-reading-clear-filters').click();
      panel.querySelector('.arb-back').click();
    });
    await page.waitForFunction(()=>document.querySelectorAll('#rf-reading-list-screen .rf-reading-record').length===4);
    await click(list+' .sd-close-list');
    await visible('#btnInc');
    await at('#excReason').selectOption('__custom__');
    await at('#excCustomReason').fill('Synthetic reason');
    await click('#screenConditionsToggle');
    await click('#rf-reading-conditions-screen .arb-back');
    assert.equal(await at('#excCustomReason').inputValue(),'Synthetic reason');
    await shot(page,'reason');
    await checked('/decisions',()=>click('#btnExc'));
    await page.waitForFunction(()=>!!document.querySelector('#btnInc:not(:disabled)') &&
      Object.keys(S.decisions).length === 3 && !document.querySelector('#scrBody[aria-busy=true]'));
    await visible(screen+'.sd-prev');
    await page.setViewportSize({width:1024,height:720});
    await at('#scrBody[aria-busy=true]').waitFor({state:'detached'});
    await at('#toasts .toast').first().waitFor({state:'hidden'});
    await shot(page,'screen-1024');
    await page.setViewportSize({width:1285,height:989});
    await nav(page,'fulltext');
    await visible('#ftSkip');
    await visible('#pdfUploadBtn');
    await click(full+'.rf-preview-evidence-more > summary');
    await visible(full+'.rf-preview-evidence-menu #ftMatchPdfs');
    await page.keyboard.press('Escape');
    await at('#ftMatchPdfs').waitFor({state:'hidden'});
    const pdf = await browser.newPage();
    await pdf.setContent('<h1>Language learning and recall</h1><p>Synthetic full text for review.</p><p style="break-before:page">Outcomes</p>');
    const data = await pdf.pdf({format:'A4',margin:{left:'30px',top:'30px'}});
    await pdf.close();
    await checked('/upload',()=>at('#pdfFile').setInputFiles({name:'practice.pdf',mimeType:'application/pdf',buffer:data}));
    await visible('#pdfViewerEl .page[data-page-number="1"] canvas');
    const stage = await box('#pdfStage');
    assert.ok(stage.height>350,'the PDF has room to read');
    await at('#toasts .toast').first().waitFor({state:'hidden'});
    await visible('#rf-fulltext-note:enabled');
    await shot(page,'fulltext');
    await checkHeader('fulltext');
    await click('#pdfNext');
    await page.waitForFunction(()=>document.querySelector('#pdfPageNum').textContent.trim() === '2 / 2');
    const zoom = await at('#pdfZoomLevel').innerText();
    await shot(page,'pdf');
    await click('#ftSideToggle');
    await visible('#ftSide');
    await sameWidth('#pdfStage',stage.width);
    assert.ok(await at('#ftSkip').isHidden());
    await at('#toasts .toast').first().waitFor({state:'hidden'});
    await shot(page,'annotations');
    await click('#fulltextConditionsToggle');
    await visible('#rf-reading-conditions-fulltext');
    await at('#ftSide').waitFor({state:'hidden'});
    await sameWidth('#pdfStage',stage.width);
    await click('#rf-reading-conditions-fulltext .arb-back');
    await visible('#ftSkip');
    await sameWidth('#pdfStage',stage.width);
    assert.equal((await at('#pdfPageNum').innerText()).trim(),'2 / 2');
    assert.equal(await at('#pdfZoomLevel').innerText(),zoom);
    await click('#pdfPrev');
    await page.waitForFunction(()=>document.querySelector('#pdfPageNum').textContent.trim() === '1 / 2');
    await shot(page,'pdf-return');
    const firstFull = await at('#ftDocTitle').innerText();
    const pdfText = at('#pdfViewerEl .textLayer span').filter({hasText:'Language learning'}).first();
    await pdfText.waitFor();
    await quoteFrom('fulltext',pdfText);
    assert.match(await at('#rf-fulltext-evidence').inputValue(),/Language learning/);
    const sharedNote = 'Shared across both screening stages';
    await savedText('fulltext','note',()=>at('#rf-fulltext-note').fill(sharedNote));
    await shot(page,'pdf-quoted');
    await click('#ftDocTitle');
    await page.keyboard.press('ArrowRight');
    await page.waitForFunction(t=>document.querySelector('#ftDocTitle').innerText !== t &&
      document.querySelector('[data-p="fulltext"] .sd-command .rf-reader-pagination span')?.textContent === '2 / 2',firstFull);
    await visible('#pdfUploadBtn');
    // The empty PDF placeholder is also visible mid-load. Wait for the
    // second article's annotation request to finish before navigating back.
    await page.waitForFunction(()=>document.querySelector('#annList')?.textContent.includes('暂无高亮'));
    const lastFull = await at('#ftDocTitle').innerText();
    await visible('#rf-fulltext-note:enabled');
    assert.equal(await at('#rf-fulltext-note').inputValue(),'');
    assert.equal(await at('#rf-fulltext-evidence').inputValue(),'');
    await at('#ftReason').focus();
    await page.keyboard.press('ArrowLeft');
    assert.equal(await at('#ftDocTitle').innerText(),lastFull,'the reason picker keeps its arrow keys');
    await click('#ftDocTitle');
    await page.keyboard.press('ArrowRight');
    assert.equal(await at('#ftDocTitle').innerText(),lastFull,'the last record does not wrap');
    await page.keyboard.press('ArrowLeft');
    await page.waitForFunction(t=>document.querySelector('#ftDocTitle').innerText === t,firstFull);
    await visible('#pdfViewerEl .page[data-page-number="1"] canvas');
    assert.equal(await at(full+'.arb-stats strong').innerText(),'已筛选 0 / 2');
    await visible('#rf-fulltext-note:enabled');
    assert.equal(await at('#rf-fulltext-note').inputValue(),sharedNote);
    assert.match(await at('#rf-fulltext-evidence').inputValue(),/Language learning/);
    await checked('/work-queue/fulltext/skip',()=>click('#ftSkip'));
    await page.waitForFunction(()=>S.ftSkippedKeys.size === 1);
    assert.equal(await at(full+'.arb-stats strong').innerText(),'已筛选 0 / 2');
    await page.setViewportSize({width:800,height:900});
    await at(full+'.sd-command').waitFor({state:'detached'});
    await visible('#ftInc');
    await page.evaluate(()=>RFReadingWorkspace.openNote('fulltext'));
    const narrow = at('dialog.rf-personal-note-dialog[open]');
    await narrow.locator('textarea:not([readonly])').waitFor();
    await narrow.locator('textarea').fill('Narrow reader note');
    await savedText('fulltext','note',()=>narrow.locator('button[type="submit"]').click());
    await narrow.waitFor({state:'hidden'});
    await page.setViewportSize({width:1440,height:900});
    await visible(full+'.sd-command');
    await visible('#rf-fulltext-note:enabled');
    assert.equal(await at('#rf-fulltext-note').inputValue(),'Narrow reader note');
    await nav(page,'screen');
    await visible('.sd-paper');
    await visible('#screenQueueToggle');
    await visible('#btnSkip');
    await at('#toasts .toast').first().waitFor({state:'hidden'});
    if (!await at(list).isVisible()) await click('#screenQueueToggle');
    await at(list+' .rf-reading-record').filter({hasText:firstFull.trim()}).click();
    await page.waitForFunction(t=>document.querySelector('.sd-paper .scr-title-text')?.textContent === t,firstFull.trim());
    await visible('#rf-screen-note:enabled');
    assert.equal(await at('#rf-screen-note').inputValue(),sharedNote);
    assert.equal(await at('#rf-screen-evidence').inputValue(),'');
    await shot(page,'screen-return');
    for (const lang of ['en','ar']) {
      const oldDecision = await at('#btnSkip').elementHandle();
      await page.evaluate(code=>RFLang.set(code),lang);
      await page.waitForFunction(button=>!button.isConnected,oldDecision);
      await oldDecision.dispose();
      await page.waitForFunction(code=>{
        const skip = document.querySelector('#scrBody .sd-inspector #btnSkip');
        return document.documentElement.lang.startsWith(code) && skip?.dataset.sdWord &&
          skip.dataset.sdWord !== '暂时跳过' && skip.getBoundingClientRect().width > 60 &&
          document.querySelector('#scrBody .rf-tags-option')?.getBoundingClientRect().height > 0;
      },lang);
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth),true);
      assert.ok(!/[\u4e00-\u9fff]/.test(await at(screen+'.arb-stats').innerText()));
      assert.equal(await at('#scrBody .rf-tags-group-name').first().innerText(),'测量指标');
      const defs = at('#scrBody .rf-tags-group .arb-caption button').first();
      assert.ok(await defs.isEnabled(),'definitions are still available on the next card');
      assert.equal(await defs.innerText(),lang==='en' ? 'Definitions' : 'التعريفات');
      assert.ok(!/[\u4e00-\u9fff]/.test(await at('#scrBody .rf-tags-group .arb-caption small').first().innerText()));
      assert.equal(await at('#rf-screen-note').inputValue(),sharedNote);
      const search = at(screen+'.scr-reason-filter');
      assert.ok(!/[\u4e00-\u9fff]/.test(await search.getAttribute('placeholder')));
      if (lang === 'en') assert.equal(await at('#btnInc').getAttribute('aria-label'),'1 Include');
      await shot(page,'screen-'+lang);
    }
    assert.deepEqual(pageErrors,[]);
    console.log(JSON.stringify({checks:1,failed:0}));
  } finally { await browser.close(); }
}
screeningDesk().catch(error=>{ console.error(error); process.exitCode=1; });
