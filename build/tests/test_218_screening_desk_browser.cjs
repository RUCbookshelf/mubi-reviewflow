'use strict';
const assert = require('node:assert/strict');
const {chromium} = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');
const {register, inviteCoders, businessRole, importReferences, articleKeys, decideAll, must, http, nav, openAs, pickTask, shot, pageErrors} =
  require('./test_218_arbitration_workspace_browser.cjs');

async function checkReaderThemes(page,stage) {
  const mismatches = await page.evaluate(async stage => {
    const root = document.documentElement;
    const original = [root.dataset.theme,RFThemeSuites.selected];
    const corner = document.querySelector('#'+stage+'ConditionsToggle');
    const submit = document.querySelector('.rf-tags-new-group button[type=submit]');
    const errors = [];
    for (const {id} of RFThemeSuites.themes) for (const mode of ['light','dark']) {
      RFThemeSuites.select(id,false);
      setTheme(mode);
      const palette = getComputedStyle(id==='default' ? corner : root);
      const swatch = document.createElement('span').style;
      const expect = (node,property,name) => {
        swatch.color = palette.getPropertyValue(name);
        const value = getComputedStyle(node)[property];
        if (value !== swatch.color) errors.push({id,mode,property,name,value,expected:swatch.color});
      };
      // A suite change can replace an in-flight color transition on the next frame.
      await new Promise(requestAnimationFrame);
      for (const node of [corner,submit,submit.closest('dialog')]) {
        for (const animation of node.getAnimations()) if (animation instanceof CSSTransition) animation.finish();
      }
      expect(corner,'backgroundColor','--primary-light');
      expect(corner,'color','--primary-dark');
      expect(submit,'backgroundColor','--primary');
      expect(submit,'color','--on-primary');
      expect(submit.closest('dialog'),'backgroundColor','--surface');
    }
    RFThemeSuites.select(original[1],false);
    setTheme(original[0]);
    return errors;
  },stage);
  assert.deepEqual(mismatches,[]);
}

async function checkCompletedCard(browser,token) {
  const {task_id:id} = await must('/api/tasks',{method:'POST',token,body:{name:'Last paper'}});
  await importReferences(token,id,'TY  - JOUR\nTI  - Last paper\nPY  - 2025\nER  -\n','last.ris');
  const page = await openAs(browser,token,{viewport:{width:1530,height:989}});
  try {
    await pickTask(page,id);
    await nav(page,'screen');
    const list = page.locator('#rf-reading-list-screen');
    const funnel = page.locator('#screenConditionsToggle');
    const checkCorner = async selector => {
      // The toolbar can wrap between two browser calls during a resize.
      // Compare the two visible rectangles in the same layout frame.
      const [card,button] = await page.evaluate(selector =>
        [selector,'#screenConditionsToggle'].map(key => {
          const node = document.querySelector(key);
          if (!node || getComputedStyle(node).visibility !== 'visible') return null;
          const {x,y,width,height} = node.getBoundingClientRect();
          return width && height ? {x,y,width,height} : null;
        }), selector);
      assert.ok(card && button, selector+' and its funnel must both be visible');
      assert.ok(Math.abs(card.y-button.y)<2 && Math.abs(card.x+card.width-button.x-button.width)<2,
        selector+' funnel should meet the top right corner: '+JSON.stringify({card,button}));
    };
    await page.locator('#btnInc:enabled').waitFor();
    if (!await list.isVisible()) await page.locator('#screenQueueToggle').click();
    await list.waitFor();
    await checkCorner('#scrBody .sd-paper');
    await page.locator('#btnInc').click();
    await page.locator('#scrBody > h3').waitFor();
    await page.locator('.wf-confetti').waitFor({state:'attached'});
    assert.equal(await page.locator('#toasts .toast.t-inc').count(), 0);
    await shot(page,'screen-complete');
    await checkCorner('#scrBody');
    const checkCompletionTheme = async expanded => {
      await page.waitForFunction(()=>Array.from(document.querySelectorAll('#scrCard .rf-corner'))
        .every(node=>!node.getAnimations().length));
      const colors = await funnel.evaluate((button,open)=>{
        const root = getComputedStyle(document.documentElement);
        const swatch = document.createElement('span').style;
        const rgb = name => { swatch.color = root.getPropertyValue(name); return swatch.color; };
        const style = getComputedStyle(button);
        return {
          actual:[getComputedStyle(document.querySelector('#scrBody')).backgroundColor,style.backgroundColor,style.color],
          expected:[rgb('--surface'),rgb(open?'--primary':'--primary-light'),rgb(open?'--on-primary':'--primary-dark')]
        };
      },expanded);
      assert.deepEqual(colors.actual,colors.expected);
    };
    await page.evaluate(()=>RFThemeSuites.select('minimal',false));
    await checkCompletionTheme(false);
    await shot(page,'screen-complete-minimal');
    await funnel.click();
    await page.locator('#rf-reading-conditions-screen').waitFor();
    await checkCorner('#scrBody');
    await page.evaluate(()=>setTheme('dark'));
    await checkCompletionTheme(true);
    await shot(page,'screen-complete-dark-filters');
    await page.locator('#rf-reading-conditions-screen .arb-back').click();
    await list.locator('.sd-close-list').click();
    await list.waitFor({state:'hidden'});
    await checkCorner('#scrBody');
    await page.setViewportSize({width:1024,height:720});
    await checkCorner('#scrBody');
    await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))));
    await checkCorner('#scrBody');
    await page.locator('#screenQueueToggle').click();
    await list.locator('.rf-reading-record').first().click();
    await page.locator('#scrBody .sd-inspector').waitFor();
    await checkCorner('#scrBody .sd-paper');
  } finally { await page.context().close(); }
}

async function checkAbstractTools(page) {
  const prose = page.locator('#scrBody .absbox > [translate=no]').last();
  const popup = page.locator('.rf-abstract-popup');
  for (const [type,name] of [['underline','下划线'],['highlight','高亮']]) {
    if (type==='highlight') await page.evaluate(()=>{RFThemeSuites.select('nord',false); setTheme('dark');});
    const anchor = await prose.evaluate(node=>{
      const text = document.createTreeWalker(node,NodeFilter.SHOW_TEXT).nextNode();
      const range = document.createRange();
      range.setStart(text,0);
      range.setEnd(text,Math.min(17,text.length));
      getSelection().removeAllRanges();
      getSelection().addRange(range);
      node.dispatchEvent(new MouseEvent('mouseup',{bubbles:true}));
      return range.getBoundingClientRect().toJSON();
    });
    await popup.waitFor();
    const bar = await popup.boundingBox();
    assert.ok(bar.y+bar.height <= anchor.top || bar.y >= anchor.bottom,'the selection stays visible');
    assert.ok(bar.height <= 48 && bar.x >= 7 && bar.x+bar.width <= page.viewportSize().width-7,
      'compact desktop toolbar within the viewport: '+JSON.stringify(bar));
    const card = await page.locator('#scrBody .sd-paper').boundingBox();
    assert.ok(bar.x>=card.x && bar.x+bar.width<=card.x+card.width,'toolbar stays inside the reading column');
    assert.equal(await popup.locator('small').innerText(),'仅保存在此浏览器');
    assert.equal(await popup.locator('button svg[aria-hidden=true]').count(),2);
    await shot(page,'abstract-tools-'+type);
    await popup.getByRole('button',{name,exact:true}).click();
    const mark = prose.locator('.rf-abstract-'+type).first();
    await mark.click();
    await popup.waitFor();
    if (type==='highlight') await shot(page,'abstract-tools-remove');
    await popup.getByRole('button',{name:'移除此标记',exact:true}).click();
    await mark.waitFor({state:'detached'});
    await popup.waitFor({state:'detached'});
  }
  await page.evaluate(()=>{RFThemeSuites.select('default',false); setTheme('light');});
}

// RTL still uses the top-left drawer. Its hit target and translated reason
// picker have to fit their visible controls, not just exist in the DOM.
async function checkRtlControls(page) {
  await nav(page,'fulltext');
  const sheet = page.locator('#rfNavigationSheet');
  const toggle = sheet.locator('#rfSidebarToggle');
  const reason = page.locator('section[data-p=fulltext] .rfl-reason-find');
  const input = reason.locator('.scr-reason-filter');
  await input.waitFor({state:'visible'});
  await page.waitForFunction(() => document.documentElement.dir === 'rtl' &&
    document.querySelector('#rfNavigationSheet')?.offsetWidth === 44);
  await page.evaluate(() => document.fonts.ready.then(() => true));
  const drawerReady = () => sheet.evaluate(root => {
    const box = root.getBoundingClientRect();
    const button = root.querySelector('#rfSidebarToggle');
    const icon = button.querySelector('svg').getBoundingClientRect();
    const hit = document.elementFromPoint(box.x + box.width/2, box.y + box.height/2);
    return icon.width > 0 && icon.left >= box.left && icon.right <= box.right &&
      icon.top >= box.top && icon.bottom <= box.bottom && button.contains(hit);
  });
  const fits = await input.evaluate(el => {
    const box = el.getBoundingClientRect(), style = getComputedStyle(el);
    const icon = el.parentElement.querySelector('svg').getBoundingClientRect();
    return !!el.placeholder && icon.right <= box.right && icon.left >= box.right - parseFloat(style.paddingRight);
  });
  await shot(page,'rtl-controls');
  assert.deepEqual({navigation:await drawerReady(), reason:fits},
    {navigation:true,reason:true}, 'RTL navigation icon must be clickable and reason search icon must clear its text');
  await toggle.click();
  await page.waitForFunction(() => !document.querySelector('#rfSheetContent').inert);
  assert.equal(await toggle.getAttribute('aria-expanded'),'true');
  await page.keyboard.press('Escape');
  await page.waitForFunction(() => document.querySelector('#rfNavigationSheet').offsetWidth === 44);
  assert.ok(await drawerReady());
  await input.click();
  assert.ok(await input.evaluate(el => document.activeElement === el));
}

async function screeningDesk() {
  const {token,user_id:ownerId} = await register('screenreader');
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
  await importReferences(token,team.task_id,records.map(title=>'TY  - JOUR\nTI  - '+title+'\nER  -\n').join('\n'),'team.ris');
  const teamKeys = await articleKeys(token,team.task_id,4);
  const [teamKey] = teamKeys;
  const personalPath = '/api/tasks/'+team.task_id+'/reading-personal/screen?zotero_key='+encodeURIComponent(teamKey);
  assert.equal((await put(personalPath,'note','owner only',0)).status,200);
  assert.equal((await put(personalPath,'evidence','owner quote',0)).status,200);
  const colleague = await register('colleague');
  await businessRole(token,team.task_id,ownerId,'reconciler');
  await inviteCoders(token,team.task_id,[other,colleague]);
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
    await checkCompletedCard(browser,token);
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
    const quoteFrom = async (stage,node,end=null) => {
      await page.evaluate(()=>document.activeElement.blur());
      await node.evaluate((element,last)=>{
        const range = document.createRange();
        range.selectNodeContents(element);
        if (last) range.setEndAfter(last);
        const selection = getSelection();
        selection.removeAllRanges();
        selection.addRange(range);
      },end);
      const field = at('#rf-'+stage+'-evidence');
      assert.match(await field.getAttribute('placeholder'),/^• .+\n• .+Q/);
      await savedText(stage,'evidence',()=>page.keyboard.press('q'));
    };
    const checkHeader = async stage => {
      // Exercise the native number editor with its stepper, without creating thousands of records.
      const clipped = await at('#sd-jump-'+stage).evaluate(input => {
        const before = [input.max,input.value];
        try {
          return ['9999','10011','888888'].filter(value => {
            input.max = input.value = value;
            return !input.clientWidth || input.scrollWidth > input.clientWidth;
          });
        } finally {
          [input.max,input.value] = before;
        }
      });
      assert.deepEqual(clipped,[],stage+' must show the full record number after leaving the jump field');
      const list = '#rf-reading-list-'+stage;
      assert.equal(await page.locator('#rf-personal-catalog').count(),0);
      const section = '[data-p="'+stage+'"] .rf-tags';
      const manage = at(section+' .rf-tags-head .rf-tags-manage');
      await manage.waitFor({state:'visible'});
      assert.equal(await manage.innerText(),'管理标签组');
      const label = await box(section+' .rf-tags-head strong');
      const control = await manage.boundingBox();
      assert.ok(Math.abs(label.y+label.height/2-control.y-control.height/2)<2);
      await manage.click();
      const manager = at('dialog.rf-tags-dialog');
      await manager.waitFor({state:'visible'});
      assert.equal(await manager.locator('.rf-tags-new-group select').count(),0);
      const dismiss = manager.locator('.rf-tags-manage-close');
      assert.equal(await dismiss.innerText(),'×');
      assert.equal(await dismiss.getAttribute('aria-label'),'关闭');
      assert.equal(await dismiss.getAttribute('title'),'关闭');
      assert.ok((await dismiss.boundingBox()).width >= 32);
      const create = manager.getByRole('button',{name:'新建标签组',exact:true});
      const fieldBox = await manager.locator('.rf-tags-new-group input').first().boundingBox();
      const createBox = await create.boundingBox();
      assert.ok(createBox.height >= 36 && Math.abs(fieldBox.height-createBox.height) < 1);
      assert.ok(Math.abs(fieldBox.y-createBox.y) < 1);
      assert.notEqual(await create.evaluate(el => getComputedStyle(el).backgroundColor),
        await manager.evaluate(el => getComputedStyle(el).backgroundColor));
      await checkReaderThemes(page,stage);
      await shot(page,stage+'-tag-manager');
      await dismiss.click();
      const tags = at(section+' .rf-tags-group').nth(1).locator('input');
      const saveMark = async (index,checked) => {
        const sent = page.waitForResponse(r=>r.url().includes('/article-tags/marks/') && r.request().method()==='PUT');
        await tags.nth(index).setChecked(checked);
        assert.ok((await sent).ok());
        await at(section+'[aria-busy=false]').waitFor();
      };
      await saveMark(0,true);
      await saveMark(1,true);
      assert.ok(await tags.nth(0).isChecked() && await tags.nth(1).isChecked());
      await shot(page,stage+'-two-tags');
      await saveMark(1,false);
      assert.ok(await tags.nth(0).isChecked());
      await saveMark(0,false);
      assert.equal(await at(section+' .rf-tags-option input:checked').count(),0);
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
    await checkAbstractTools(page);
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
    const checkPanelAlignment = async (selector, expected = null, pageName = 'screen') => {
      const panel = await box(selector);
      const left = await box('#rf-reading-list-'+pageName);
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
    await visible('#btnInc:enabled');
    assert.equal(await at(screen+'.sd-saved').count(),0);
    for (const name of ['order','history','reading']) {
      const menu = at(screen+'.rfl-'+name);
      await menu.locator(':scope > summary').click();
      const content = menu.locator(':scope > .rfl-group-body');
      await content.waitFor({state:'visible'});
      await click('.sd-paper .scr-title-text');
      await content.waitFor({state:'hidden'});
    }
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
    assert.equal(await at(screen+'.sd-summary progress:visible').count(),1);
    assert.equal(await at(screen+'.arb-stats strong.sd-own').innerText(),'已筛选 2 / 4');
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
    const sound = at('.top .wf-queue-refresh + #rfDecisionSound');
    const level = at('#rfSoundLevel');
    await sound.click();
    assert.equal(await level.inputValue(),'100');
    const waves = async () => (await sound.locator('path').getAttribute('d')).match(/M/g).length - 1;
    assert.equal(await waves(),3);
    await level.fill('50');
    assert.equal(await waves(),2);
    await level.fill('1');
    assert.equal(await waves(),1);
    await level.press('Home');
    assert.equal(await level.inputValue(),'0');
    assert.match(await sound.locator('path').getAttribute('d'),/l18 18/);
    await level.press('Escape');
    assert.equal(await sound.getAttribute('aria-expanded'),'false');
    await checked('/work-queue/screen/skip',()=>page.keyboard.press('2'));
    await visible('.rf-action-pulse[data-action=skip]');
    await page.waitForFunction(first => document.querySelector('#scrBody .scr-title-text')?.textContent !== first &&
      !!document.querySelector('#btnSkip:not(:disabled)'), current);
    assert.equal(await at(screen+'.arb-stats strong.sd-own').innerText(),'已筛选 2 / 4');
    assert.match(await at(screen+'.arb-stats').innerText(),/其中跳过 1/);
    await checked('/work-queue/screen/skip',()=>click('#btnSkip'));
    await page.waitForFunction(() => S.screenSkippedKeys.size === 2 && !document.querySelector('#scrBody[aria-busy=true]'));
    assert.equal(await at(screen+'.arb-stats strong.sd-own').innerText(),'已筛选 2 / 4');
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
    const compact = at(screen+'.sd-compact-progress > summary');
    await compact.press('Enter');
    await visible('#sd-jump-screen');
    assert.equal(await at('#sd-jump-screen').count(),1);
    await page.keyboard.press('Escape');
    await at('#sd-jump-screen').waitFor({state:'hidden'});
    await visible('#btnInc');
    await at('#excReason').selectOption('__custom__');
    await at('#excCustomReason').fill('Synthetic reason');
    await click('#screenConditionsToggle');
    await click('#rf-reading-conditions-screen .arb-back');
    assert.equal(await at('#excCustomReason').inputValue(),'Synthetic reason');
    await shot(page,'reason');
    await checked('/decisions',()=>click('#btnExc'));
    await visible('.rf-action-pulse[data-action=exclude]');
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
    const finder = at('.ft-decide .rfl-reason-find');
    const filter = finder.locator('input[type=search]');
    for (const width of [1175,1542]) {
      await page.setViewportSize({width,height:989});
      await filter.waitFor({state:'visible'});
      const search = await filter.boundingBox();
      const select = await box('#ftReason');
      assert.ok(search.y >= select.y+select.height && Math.abs(search.x-select.x)<1);
      assert.ok(Math.abs(search.width-select.width)<1);
      assert.ok(await at('.ft-decide').evaluate(e=>e.scrollWidth<=e.clientWidth+1));
      const before = await at('#ftReason').inputValue();
      await filter.fill('样本');
      assert.equal(await at('#ftReason').inputValue(),before);
      await filter.fill('');
    }
    await page.setViewportSize({width:1285,height:989});
    await click(full+'.rf-preview-evidence-more > summary');
    await visible(full+'.rf-preview-evidence-menu #ftMatchPdfs');
    await page.keyboard.press('Escape');
    await at('#ftMatchPdfs').waitFor({state:'hidden'});
    const pdf = await browser.newPage();
    await pdf.setContent('<h1>Language learning and recall</h1><p>Synthetic full text for review.</p><p style="break-before:page">Outcomes</p>');
    const data = await pdf.pdf({format:'A4',margin:{left:'30px',top:'30px'}});
    await pdf.close();
    const [picker] = await Promise.all([page.waitForEvent('filechooser'),click('#pdfUploadBtn')]);
    assert.equal(await picker.element().getAttribute('id'),'pdfFile');
    await checked('/upload',()=>picker.setFiles({name:'practice.pdf',mimeType:'application/pdf',buffer:data}));
    await visible('#pdfViewerEl .page[data-page-number="1"] canvas');
    const stage = await box('#pdfStage');
    assert.ok(stage.height>350,'the PDF has room to read');
    await at('#toasts .toast').first().waitFor({state:'hidden'});
    await visible('#rf-fulltext-note:enabled');
    await shot(page,'fulltext');
    assert.equal(await page.locator('.wf-scope-progress:visible').count(),0);
    await checkHeader('fulltext');
    assert.equal(await at(full+'.sd-saved').count(),0);
    const normalTitle = await box(full+'.sd-reference');
    const fullInspector = await checkPanelAlignment(full+'.ft-decide',null,'fulltext');
    assert.ok(Math.abs(normalTitle.y-fullInspector.y)<1,'no space is reserved for a hidden notice');
    await page.evaluate(()=>{ S.screeningEnabled = false; syncScreeningNotices(); });
    const fullNotice = await box('#ftScreeningNotice');
    const fullTitle = await box(full+'.sd-reference');
    assert.ok(Math.abs(fullNotice.x-fullTitle.x)<1 && Math.abs(fullNotice.width-fullTitle.width)<1,
      'the full-text notice belongs above the title only: '+JSON.stringify({fullNotice,fullTitle}));
    assert.ok(Math.abs(fullNotice.y-fullInspector.y)<1);
    assert.ok(Math.abs((fullTitle.y-fullNotice.y)-(corner.y-notice.y))<1,'both stages keep the same notice spacing');
    await checkPanelAlignment(full+'.ft-decide',fullInspector,'fulltext');
    await shot(page,'fulltext-notice');
    await click('#pdfNext');
    await page.waitForFunction(()=>document.querySelector('#pdfPageNum').textContent.trim() === '2 / 2');
    const zoom = await at('#pdfZoomLevel').innerText();
    await shot(page,'pdf');
    await click('#ftSideToggle');
    await visible('#ftSide');
    await checkPanelAlignment('#ftSide',fullInspector,'fulltext');
    await sameWidth('#pdfStage',stage.width);
    assert.ok(await at('#ftSkip').isHidden());
    await at('#toasts .toast').first().waitFor({state:'hidden'});
    await shot(page,'annotations');
    await click('#fulltextConditionsToggle');
    await visible('#rf-reading-conditions-fulltext');
    await checkPanelAlignment('#rf-reading-conditions-fulltext',fullInspector,'fulltext');
    assert.ok(Math.abs((await box('#ftScreeningNotice')).x-fullNotice.x)<1);
    await shot(page,'fulltext-notice-filters');
    await at('#ftSide').waitFor({state:'hidden'});
    await sameWidth('#pdfStage',stage.width);
    await click('#rf-reading-conditions-fulltext .arb-back');
    await visible('#ftSkip');
    await sameWidth('#pdfStage',stage.width);
    assert.equal((await at('#pdfPageNum').innerText()).trim(),'2 / 2');
    assert.equal(await at('#pdfZoomLevel').innerText(),zoom);
    await page.evaluate(enabled=>{ S.screeningEnabled = enabled; syncScreeningNotices(); },restoreAccess);
    assert.ok(Math.abs((await box(full+'.sd-reference')).y-normalTitle.y)<1);
    await click('#pdfPrev');
    await page.waitForFunction(()=>document.querySelector('#pdfPageNum').textContent.trim() === '1 / 2');
    await shot(page,'pdf-return');
    const firstFull = await at('#ftDocTitle').innerText();
    // PDF.js may use a single run for the title, PdfCraft a run per word.
    const titleRuns = at('#pdfViewerEl .page[data-page-number="1"] .textLayer span[role="presentation"]');
    const firstRun = titleRuns.filter({hasText:'Language'}).first();
    const lastRun = titleRuns.filter({hasText:'recall'}).first();
    await firstRun.waitFor();
    await lastRun.waitFor();
    await quoteFrom('fulltext',firstRun,await lastRun.elementHandle());
    assert.equal(await at('#rf-fulltext-evidence').inputValue(),'Language learning and recall');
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
    assert.equal(await at(full+'.arb-stats strong.sd-own').innerText(),'已筛选 0 / 2');
    await visible('#rf-fulltext-note:enabled');
    assert.equal(await at('#rf-fulltext-note').inputValue(),sharedNote);
    assert.equal(await at('#rf-fulltext-evidence').inputValue(),'Language learning and recall');
    await sound.click();
    assert.equal(await level.inputValue(),'0','opening the slider never toggles mute');
    await level.press('End');
    assert.equal(await level.inputValue(),'100');
    await sound.click();
    assert.equal(await sound.getAttribute('aria-expanded'),'false');
    await checked('/work-queue/fulltext/skip',()=>click('#ftSkip'));
    await visible('.rf-action-pulse[data-action=skip]');
    await page.waitForFunction(()=>S.ftSkippedKeys.size === 1);
    assert.equal(await at(full+'.arb-stats strong.sd-own').innerText(),'已筛选 0 / 2');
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
      assert.equal(await at('#scrBody .rf-tags-group .arb-caption small').count(),0);
      assert.ok(!/[\u4e00-\u9fff]/.test(await at('#scrBody .rf-tags-head .rf-tags-manage').innerText()));
      assert.equal(await at('#rf-screen-note').inputValue(),sharedNote);
      const search = at(screen+'.scr-reason-filter');
      assert.ok(!/[\u4e00-\u9fff]/.test(await search.getAttribute('placeholder')));
      if (lang === 'en') assert.equal(await at('#btnInc').getAttribute('aria-label'),'1 Include');
      await shot(page,'screen-'+lang);
    }
    await checkRtlControls(page);
    // Two readers agree on two papers, while only one has read the third.
    await decideAll(other.token,team.task_id,teamKeys.slice(0,3),'/decisions','include');
    await decideAll(colleague.token,team.task_id,teamKeys.slice(0,2),'/decisions','include');
    const teamPage = await openAs(browser,other.token,{viewport:{width:1285,height:989}});
    teamPage.setDefaultTimeout(6000);
    await pickTask(teamPage,team.task_id);
    const checkTeamProgress = async (stage,own,total) => {
      const root = teamPage.locator('section[data-p="'+stage+'"] .sd-summary');
      const queue = await must('/api/tasks/'+team.task_id+'/work-queue/'+stage+'?view=counts',member);
      const settled = queue.scope_progress;
      assert.equal(settled.total,total);
      await root.locator('strong.sd-team').filter({hasText:'全队 '+settled.completed+' / '+total}).waitFor({state:'visible'});
      assert.equal(await root.locator('strong.sd-own').innerText(),'个人 '+own+' / '+total);
      assert.equal(await root.locator('strong.sd-team').innerText(),'全队 '+settled.completed+' / '+total);
      const bands = await root.locator('progress:visible').evaluateAll(nodes=>nodes.map(node=>{
        const {x,y,width,height} = node.getBoundingClientRect();
        return {x,y,width,height,value:node.value,max:node.max,color:getComputedStyle(node).getPropertyValue('--sd-fill')};
      }));
      assert.equal(bands.length,2);
      const [mine,all] = bands;
      assert.deepEqual([mine.value,mine.max,all.value,all.max],[own,total,settled.completed,total]);
      assert.equal(mine.x,all.x);
      assert.equal(mine.width,all.width);
      assert.ok(all.y>=mine.y+mine.height && all.y-mine.y-mine.height<=1);
      assert.notEqual(mine.color,all.color);
      assert.equal(await teamPage.locator('.wf-scope-progress:visible').count(),0);
      const inList = await root.evaluate(node => !!node.closest('.rf-reading-list'));
      assert.ok(inList,'both stages dock the live progress in the list');
      assert.ok(await root.locator('.sd-locate').isVisible());
      assert.equal(await teamPage.locator('section[data-p="'+stage+'"] .sd-command .rf-reader-pagination button:visible').count(),3);
      return settled.completed;
    };
    await nav(teamPage,'screen');
    assert.equal(await checkTeamProgress('screen',3,4),2);
    await shot(teamPage,'team-screen');
    await teamPage.setViewportSize({width:1024,height:720});
    await teamPage.locator('section[data-p=screen] .wf-screen-scope').waitFor({state:'visible'});
    assert.equal(await checkTeamProgress('screen',3,4),2);
    await shot(teamPage,'team-screen-1024');
    await teamPage.setViewportSize({width:1285,height:989});
    await teamPage.locator('.top .wf-screen-scope').waitFor({state:'visible'});
    await decideAll(colleague.token,team.task_id,[teamKeys[2]],'/decisions','include');
    await teamPage.evaluate(()=>WorkflowControls.updateProgress('screen'));
    assert.equal(await checkTeamProgress('screen',3,4),3);
    await decideAll(other.token,team.task_id,[teamKeys[0]],'/stage2/decisions','include');
    await nav(teamPage,'fulltext');
    assert.equal(await checkTeamProgress('fulltext',1,3),0);
    await shot(teamPage,'team-fulltext');
    await teamPage.setViewportSize({width:1024,height:720});
    await teamPage.locator('section[data-p=fulltext] .wf-screen-scope').waitFor({state:'visible'});
    assert.equal(await checkTeamProgress('fulltext',1,3),0);
    await shot(teamPage,'team-fulltext-1024');
    await teamPage.setViewportSize({width:1285,height:989});
    for (const key of teamKeys.slice(1,3)) {
      await teamPage.evaluate(key=>openReadingArticle('fulltext',key),key);
      const saved = teamPage.waitForResponse(response=>response.request().method()==='POST' &&
        response.url().includes('/stage2/decisions') && response.ok());
      await teamPage.locator('#ftInc').click();
      await saved;
    }
    const finished = teamPage.locator('#pdfEmpty[data-state=complete]');
    await finished.waitFor({state:'visible'});
    assert.match(await finished.innerText(),/当前范围复筛已完成/);
    assert.equal(await checkTeamProgress('fulltext',3,3),0);
    assert.equal(await teamPage.locator('#ftInc').isVisible(),false);
    await finished.getByText('回看文献').click();
    await teamPage.locator('#ftInc').waitFor({state:'visible'});
    await teamPage.close();
    assert.deepEqual(pageErrors,[]);
    console.log(JSON.stringify({checks:1,failed:0}));
  } finally { await browser.close(); }
}
screeningDesk().catch(error=>{ console.error(error); process.exitCode=1; });
