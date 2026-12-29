'use strict';
// All setup goes through the same local API as the other real-browser gates.
// Only the fallback context blocks a local resource.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const {chromium} = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');
const origin = process.env.REVIEWFLOW_ARBWS_URL;
assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/);
const artifacts = process.env.REVIEWFLOW_ARBWS_ARTIFACTS;
const {importReferences, articleKeys, decideAll, must, pickTask, nav, shot} =
  require('./test_218_arbitration_workspace_browser.cjs');

const full = '#pdfViewerEl';
const coding = '#cbPdfViewerEl';
const first = '80 participants enrolled';
const second = '73 participants completed followup';
const prior = 'Existing coding note';
const comment = 'Enrollment before followup';
const sha256 = bytes => crypto.createHash('sha256').update(bytes).digest('hex');
const result = {checks:0, runs:[]};

async function prepare() {
  const credentials = {username:'reader'+crypto.randomBytes(4).toString('hex'),
    password:crypto.randomBytes(18).toString('base64url')};
  const {token} = await must('/api/auth/register',{method:'POST',body:credentials});
  const {task_id:id} = await must('/api/tasks', {method:'POST', token, body:{name:'Reader practice'}});
  const base = '/api/tasks/' + id;
  const ris = ['Amber','Indigo'].map((name,i) => [
    'TY  - JOUR', 'TI  - ' + name, 'AU  - Synthetic, Author', 'PY  - 2025',
    'DO  - 10.9999/reader.' + (i+1), 'ER  - ', '',
  ].join('\n')).join('\n');
  await importReferences(token,id,ris,'reports.ris');
  const keys = await articleKeys(token,id,2);
  await decideAll(token,id,keys,'/decisions','include');
  const reports = (await must(base + '/articles',{token})).articles;
  for (const report of reports) {
    assert.ok(['Amber','Indigo'].includes(report.title));
    const bytes = fs.readFileSync(path.join(process.env.REVIEWFLOW_PDFCRAFT_FIXTURES,report.title+'.pdf'));
    const body = new FormData();
    body.append('file',new Blob([bytes],{type:'application/pdf'}),'report.pdf');
    report.url = base + '/fulltext/' + encodeURIComponent(report.zotero_key);
    const info = await must(report.url + '/upload',{method:'POST',token,body});
    assert.equal(info.n_pages,10);
    report.sha256 = sha256(bytes);
    assert.equal(info.sha256,report.sha256);
  }
  const fields = [];
  for (const name of ['Enrolled','Completed']) {
    const dim = await must(base + '/coding/dimensions',{method:'POST',token,
      body:{name,dtype:'numeric',unit:'people'}});
    fields.push(String(dim.id));
  }
  return {token,id,base,reports,fields,credentials};
}

async function run(browser, task, name, action) {
  const fault = ['bad-type','stale-module','old-worker','worker-exit'].includes(name);
  const fallback = name === 'fallback';
  const log = {name,network:[],errors:[],console:[],blocked:[],external:0};
  result.runs.push(log);
  const compact = name === 'compact' || name === 'touch';
  const context = await browser.newContext({viewport:compact?{width:390,height:920}:{width:1440,height:1000},
    serviceWorkers:'block',hasTouch:compact,isMobile:compact});
  if (compact) await context.addInitScript(()=>localStorage.setItem('rf_lang','ar'));
  context.setDefaultTimeout(15000);
  const page = await context.newPage();
  const isModule = route => route === '/vendor/pdfcraft/reader_bg.wasm';
  const requests = new Map();
  context.on('request', request => {
    const url = new URL(request.url());
    if (url.origin !== origin) return;
    const entry = {path:url.pathname,method:request.method(),type:request.resourceType()};
    log.network.push(entry);
    requests.set(request,entry);
  });
  context.on('response', response => {
    const record = requests.get(response.request());
    if (!record) return;
    record.status = response.status();
    const headers = response.headers();
    if (isModule(record.path) || record.path.endsWith('.mjs')) record.mime = headers['content-type'];
    if (record.path === '/' || record.path === '/pdfcraft_worker.js' || record.path === '/api/runtime') {
      record.csp = headers['content-security-policy'];
      record.frame = headers['x-frame-options'];
    }
  });
  context.on('requestfailed', request => {
    const record = requests.get(request);
    if (record && isModule(record.path)) record.failed = true;
  });
  page.on('pageerror', error => log.errors.push(error.name));
  page.on('console', message => {
    if (['warning','error'].includes(message.type())) {
      const source = message.location().url;
      log.console.push({level:message.type(),source:source?.startsWith(origin+'/') ? new URL(source).pathname : ''});
    }
  });
  try {
    const session = await must('/api/auth/login',{method:'POST',body:task.credentials});
    assert.ok(session.token && session.token !== task.token,'each context uses a fresh login');
    task.token = session.token;
    log.freshLogin = true;
    await context.route('**/*', async route => {
      const url = new URL(route.request().url());
      if (url.origin !== origin) { log.external++; return route.abort('blockedbyclient'); }
      if (fallback && isModule(url.pathname)) {
        log.blocked.push(url.pathname);
        return route.abort('failed');
      }
      if (fault && isModule(url.pathname) && ['bad-type','stale-module'].includes(name)) {
        log.blocked.push(url.pathname);
        const response = await route.fetch();
        return route.fulfill(name==='bad-type' ? {response,contentType:'text/plain'} :
          {response,body:Buffer.from([0,97,115,109,1,0,0,0])});
      }
      if (fault && url.pathname==='/pdfcraft_worker.js' && ['worker-exit','old-worker'].includes(name)) {
        log.blocked.push(url.pathname);
        const response = await route.fetch();
        const body = name==='worker-exit' ? 'self.close();' :
          'onmessage=e=>postMessage({protocol:1,id:e.data.id,ok:true})';
        return route.fulfill({response,body});
      }
      const hold = task.pendingItem;
      if (hold && route.request().method()==='GET' && hold.matches(url)) {
        // Keep one owner for each intercepted request. The test waits for
        // every continuation before moving on, including on assertion failure.
        const resumed = hold.pending.then(()=>route.continue());
        hold.requests.push(resumed);
        return resumed;
      }
      return route.continue();
    });
    await page.addInitScript(({url,token}) => {
      if (location.origin === url && window === window.top) sessionStorage.setItem('rf_token',token);
    },{url:origin,token:task.token});
    await page.goto(origin + '/#workspace/home',{timeout:60000});
    await page.waitForFunction(id => typeof S !== 'undefined' && S.user &&
      S.tasks?.some(task => task.task_id === id),task.id);
    await pickTask(page,task.id);
    assert.ok(!log.network.some(r => isModule(r.path)), 'no reader engine on the home page');
    await action(page,log);
    await nav(page,'home');
    await page.locator('#appMain section.page[data-p="home"].on').waitFor();
    assert.equal(await page.locator('.pdfViewer canvas:visible').count(),0);
    assert.equal(context.pages().length,1);
    for (const pathname of ['/','/api/runtime','/pdfcraft_worker.js']) {
      const response = log.network.find(r => r.path === pathname && r.status === 200);
      assert.ok(response, 'missing ' + pathname);
      assert.equal(response.frame,'DENY');
      assert.doesNotMatch(response.csp, /'unsafe-eval'/);
      assert.equal(response.csp.includes("'wasm-unsafe-eval'"),pathname === '/pdfcraft_worker.js');
    }
    if (fallback) {
      assert.ok(log.blocked.length > 0, 'the worker must actually encounter a missing module');
      const modules = log.network.filter(r => isModule(r.path));
      assert.equal(modules.length,log.blocked.length);
      assert.ok(modules.every(r => r.failed && !r.status), 'no cached or successful module response');
      assert.equal(log.network.filter(r => r.path === task.selected.url && r.method === 'GET').length,1,
        'falling back must reuse the authorized document bytes');
    } else if (!fault) {
      assert.ok(log.network.some(r => isModule(r.path) && r.status === 200 && r.mime === 'application/wasm'));
    }
    assert.deepEqual(log.errors,[]);
    assert.equal(log.external,0);
    result.checks++;
    console.log('PASS', name);
  } catch (error) {
    const assets = log.network.filter(r=>r.path.startsWith('/pdfjs/') ||
      r.path.startsWith('/vendor/pdfcraft/') || r.path==='/pdfcraft_worker.js');
    console.error('Reader resources', JSON.stringify({assets:assets.slice(-16),errors:log.errors}));
    await shot(page,name+'-failure').catch(()=>{});
    throw error;
  } finally {
    await context.close();
    fs.writeFileSync(path.join(artifacts,'reader.json'),JSON.stringify(result,null,2));
  }
}

async function rendered(page,viewer,n,text,renderer='pdfcraft') {
  const root = viewer+' .page[data-page-number="'+n+'"][data-rf-renderer="'+renderer+'"]';
  await page.locator(root+' canvas').first().waitFor();
  await page.locator(root+' .textLayer span').first().waitFor();
  const read = await page.locator(root).evaluate(node => {
    const canvas = node.querySelector('canvas');
    const ctx = canvas.getContext('2d');
    const pixels = ctx.getImageData(0,0,canvas.width,canvas.height).data;
    let ink = 0;
    for (let i=0; i<pixels.length; i+=4) {
      if (pixels[i+3] && pixels[i]<160 && pixels[i+1]<160 && pixels[i+2]<160) ink++;
    }
    return {text:node.querySelector('.textLayer').textContent.trim(),ink};
  });
  assert.equal(read.text,text, 'selectable source on page '+n);
  assert.ok(read.ink > 50, 'the PDF canvas must contain ink on page '+n);
  return page.locator(root);
}

async function advance(page,viewer,from,to) {
  const prefix = viewer === full ? '#pdf' : '#cp';
  for (let i=from+1; i<=to; i++) {
    await page.locator(prefix+'Next').click();
    await page.waitForFunction(({selector,n}) =>
      document.querySelector(selector).textContent.trim() === n+' / 10',{selector:prefix+'PageNum',n:i});
  }
}

// Drag from inside the first glyph to inside the last. No scripted selection,
// clipboard, static screen coordinates or application-side selection helper.
async function dragLine(page,root) {
  const spans = root.locator('.textLayer span:not(.markedContent)');
  await spans.first().scrollIntoViewIfNeeded();
  const left = await spans.first().boundingBox();
  const right = await spans.last().boundingBox();
  assert.ok(left?.width && right?.width);
  await page.mouse.move(left.x+1,left.y+left.height/2);
  await page.mouse.down();
  await page.mouse.move(right.x+right.width-1,right.y+right.height/2,{steps:12});
  await page.mouse.up();
}

async function selectLine(page,root,text) {
  await dragLine(page,root);
  assert.equal(await page.evaluate(()=>window.getSelection().toString().trim()),text);
}

async function clickAndSave(page,selector,method,suffix) {
  const [response] = await Promise.all([
    page.waitForResponse(r => r.request().method() === method && new URL(r.url()).pathname.endsWith(suffix)),
    page.locator(selector).click(),
  ]);
  assert.equal(response.status(),200,suffix);
}

async function switchWithPendingItem(page,task,other,passage) {
  const key = other.zotero_key;
  const itemPath = task.base+'/work-items/fulltext/'+encodeURIComponent(key);
  const personalPath = task.base+'/reading-personal/fulltext';
  const item = url => url.origin===origin && url.pathname===itemPath;
  const personal = request => {
    const url = new URL(request.url());
    return url.origin===origin && url.pathname===personalPath && url.searchParams.get('zotero_key')===key;
  };
  let release, writes = 0;
  const pending = new Promise(resolve=>{ release=resolve; });
  const hold = {matches:item,pending,requests:[]};
  const count = request => { if (personal(request) && request.method()==='PUT') writes++; };
  const evidence = page.locator('#rf-fulltext-evidence');
  const quote = page.locator('section[data-p="fulltext"] .sd-personal .arb-quote');
  // Keep a real selection in the outgoing document. Ordinary queue navigation
  // awaits the item before opening its PDF, unlike saving an inclusion decision.
  await page.locator('#ftDocTitle').click();
  await selectLine(page,passage,first);
  task.pendingItem = hold;
  page.on('request',count);
  try {
    try {
      const [,loaded] = await Promise.all([
        page.waitForRequest(r=>item(new URL(r.url()))),
        page.waitForResponse(r=>r.request().method()==='GET' && personal(r.request())),
        page.keyboard.press('ArrowRight'),
      ]);
      assert.equal(loaded.status(),200);
      await page.waitForFunction(key=>curFt()?.zotero_key===key &&
        document.querySelector('#rf-fulltext-evidence:enabled')?.value==='',key);
      assert.ok(hold.requests.length>0,'the second article is waiting for its item response');
      const stale = await page.locator('#pdfViewerEl canvas:visible, #pdfViewerEl .textLayer:visible, #pdfFrame:visible').count();
      const title = page.locator('#ftDocTitle');
      const oldTitle = await title.isVisible() && (await title.innerText()).includes(task.selected.title);
      const selection = await page.evaluate(()=>getSelection().toString().trim());
      await shot(page,'fulltext-pending-item');
      if (await quote.isVisible() && await quote.isEnabled()) {
        await quote.click();
        await evidence.blur();
      }
      assert.equal(await evidence.inputValue(),'','no outgoing text is quoted in the next article');
      assert.equal(stale,0,'no outgoing PDF while the new article owns the notes');
      assert.equal(oldTitle,false,'the outgoing title cannot be quoted under the next article');
      assert.equal(selection,'','no selection survives the ownership change');
    } finally {
      delete task.pendingItem;
      release();
      await Promise.all(hold.requests);
    }
    await rendered(page,full,1,other.title+' page 1');
    await page.waitForFunction(title=>document.querySelector('#ftDocTitle').innerText.trim()===title,other.title);
    assert.equal(await evidence.inputValue(),'');
    await shot(page,'fulltext-released-item');
    await page.locator('section[data-p="fulltext"] .sd-command .sd-prev').click();
    await rendered(page,full,1,task.selected.title+' page 1');
    await page.waitForFunction(text=>document.querySelector('#rf-fulltext-evidence:enabled')?.value===text,first);
    const stored = await must(personalPath+'?zotero_key='+encodeURIComponent(key),{token:task.token});
    assert.equal(stored.evidence,'');
    assert.equal(stored.evidence_version,0);
    assert.equal(writes,0,'the second article had no personal write, even transiently');
  } finally {
    page.off('request',count);
  }
}

async function verifyNavigation(page, viewer, returnPage) {
  const prefix = viewer === full ? '#pdf' : '#cp';
  for (const action of ['HiMode', 'Fullscreen']) {
    // These controls also need to work on a clean desktop without symbol or emoji fonts.
    const button = page.locator(prefix + action);
    const label = await button.getAttribute('title');
    assert.ok(label?.trim(), prefix + action + ' must retain a translated title');
    assert.equal(await button.and(page.getByRole('button', {name:label, exact:true})).count(), 1);
    const drawn = await button.evaluate(el => {
      const svg = el.querySelector('svg[aria-hidden="true"]');
      if (!svg || el.textContent.trim()) return false;
      const {width, height} = svg.getBoundingClientRect();
      const path = svg.querySelector('path');
      return width >= 14 && height >= 14 && path?.getTotalLength() > 0 &&
        getComputedStyle(path).stroke !== 'none' && !svg.hasAttribute('tabindex');
    });
    assert.ok(drawn, prefix + action + ' needs a visible, font-independent icon');
  }
  const pageLabel = page.locator(prefix+'PageNum');
  const find = page.locator(prefix+'Find');
  const query = page.locator(prefix+'FindText');
  const jump = page.locator(prefix+'PageInput');
  const at = n => page.waitForFunction(({id,n}) =>
    document.querySelector(id).textContent.trim() === n+' / 10',{id:prefix+'PageNum',n});
  await find.click({timeout:4000});
  await query.fill(first);
  await at(3);
  await page.waitForFunction(id => document.querySelector(id).textContent === '1 / 2',prefix+'Matches');
  await page.locator(viewer+' .page[data-page-number="3"] .highlight.selected').first().waitFor();
  await page.locator(prefix+'FindNext').click();
  await at(9);
  await page.locator(viewer+' .page[data-page-number="9"] .highlight.selected').first().waitFor();
  await page.locator(prefix+'FindPrev').click();
  await at(3);
  await query.press('Escape');
  assert.equal(await find.getAttribute('aria-expanded'),'false');
  assert.equal(await query.inputValue(),'');
  assert.ok(await find.evaluate(node=>document.activeElement===node));
  await pageLabel.click();
  await jump.fill('11');
  await jump.press('Enter');
  assert.equal(await jump.getAttribute('aria-invalid'),'true');
  await at(3);
  await jump.fill('4');
  await jump.press('Enter');
  await at(4);
  await rendered(page,viewer,4,'y = a + b');
  const fit = page.locator(prefix+'ZoomLevel');
  const initial = await fit.innerText();
  await page.locator(prefix+'Next').click();
  await at(5);
  const horizontal=await rendered(page,viewer,5,
    (await page.locator(viewer+' .page[data-page-number="1"] .textLayer').textContent()).replace('page 1','page 5'),'pdfjs');
  // The rotated page can already be pre-rendered before the viewer's
  // pagechanging animation frame recalculates its width.
  await page.waitForFunction(viewer=>{
    const paper=document.querySelector(viewer+' .page[data-page-number="5"]');
    return paper && paper.clientWidth>0 && paper.clientWidth<=paper.closest('.pdf-container').clientWidth+2;
  },viewer);
  assert.ok(await horizontal.evaluate(node=>node.clientWidth<=node.closest('.pdf-container').clientWidth+2),
    'fit width follows the rotation of this page');
  await pageLabel.click();
  await jump.fill(String(returnPage));
  await jump.press('Enter');
  await at(returnPage);
  assert.equal(await jump.isVisible(),false);
  // The page counter updates immediately, but the width follows on the
  // next animation frame when returning from a rotated sheet.
  await page.waitForFunction(({viewer,returnPage,id,initial})=>{
    const paper=document.querySelector(viewer+' .page[data-page-number="'+returnPage+'"]');
    return paper && Math.abs(paper.getBoundingClientRect().width-paper.closest('.pdf-container').clientWidth)<=2 &&
      document.querySelector(id).innerText===initial;
  },{viewer,returnPage,id:prefix+'ZoomLevel',initial}).catch(async error=>{
    const dim = await page.locator(viewer+' .page[data-page-number="'+returnPage+'"]').evaluate(paper=>({
      page:paper.getBoundingClientRect().width,inner:paper.clientWidth,
      container:paper.closest('.pdf-container').clientWidth
    }));
    throw new Error('Portrait page did not fit: '+JSON.stringify({initial,actual:await fit.innerText(),...dim}),{cause:error});
  });
  await page.locator(prefix+'ZoomIn').click();
  assert.notEqual(await fit.innerText(),initial);
  await fit.focus();
  await fit.press('Enter');
  await page.waitForFunction(({id,initial})=>document.querySelector(id).innerText===initial,
    {id:prefix+'ZoomLevel',initial});
  await shot(page,viewer===full?'fulltext-navigate':'coding-navigate');
}

async function screenAndCode(page,task) {
  await nav(page,'fulltext');
  await page.locator('#ftInc:enabled').waitFor();
  const title = (await page.locator('#ftDocTitle').innerText()).trim();
  task.selected = task.reports.find(r => r.title === title);
  assert.ok(task.selected, 'a synthetic paper is selected');
  const other = task.reports.find(r => r !== task.selected);
  await rendered(page,full,1,title+' page 1');
  await verifyNavigation(page,full,1);
  await advance(page,full,1,3);
  const passage = await rendered(page,full,3,first);
  await page.locator('#rf-fulltext-evidence:enabled').waitFor({state:'attached'});
  await selectLine(page,passage,first);
  await clickAndSave(page,'section[data-p="fulltext"] .sd-personal .arb-quote','PUT','/reading-personal/fulltext');
  assert.equal(await page.locator('#rf-fulltext-evidence').inputValue(),first);
  await shot(page,'fulltext-quote');
  await switchWithPendingItem(page,task,other,passage);
  // Both viewers listen to document selection events. Do not let a hidden
  // screening viewer handle a subsequent drag in the coding viewer.
  await page.locator('#pdfHiMode').click();
  await page.waitForFunction(()=>FtPdf.viewer().annotationEditorMode === pdfLibs.pdfjs.AnnotationEditorType.HIGHLIGHT);
  await clickAndSave(page,'#ftInc','POST','/stage2/decisions');
  await page.waitForFunction(title => document.querySelector('#ftDocTitle').innerText.trim()===title,other.title);
  await page.locator('#rf-fulltext-evidence:enabled').waitFor({state:'attached'});
  await rendered(page,full,1,other.title+' page 1');
  assert.equal(await page.locator('#rf-fulltext-evidence').inputValue(),'');
  assert.equal(await page.evaluate(()=>getSelection().toString().trim()),'');
  assert.equal(await page.locator('#pdfHiMode.toggled').count(),0);
  assert.ok(await page.evaluate(()=>FtPdf.viewer().annotationEditorMode===pdfLibs.pdfjs.AnnotationEditorType.NONE),
    'the next report must start outside highlight mode in the underlying viewer too');
  await shot(page,'fulltext-switched');
  await nav(page,'bench');
  await rendered(page,coding,1,title+' page 1');
  await verifyNavigation(page,coding,1);
  const [a,b] = task.fields.map(dim => page.locator('#wf-field-'+dim));
  await a.locator('.cb-v').fill('80');
  if (!await a.locator('.wf-note').isVisible()) await a.locator('details.wf-evidence summary').click();
  await a.locator('.wf-note').fill(prior);
  await advance(page,coding,1,3);
  await selectLine(page,await rendered(page,coding,3,first),first);
  await a.locator('.wf-pdf-cite').click();
  await a.locator('.wf-pdf-locate[data-page="3"]').waitFor();
  assert.equal(await a.locator('.cb-v').inputValue(),'80');
  assert.equal(await b.locator('.wf-note').inputValue(),'');
  await advance(page,coding,3,7);
  await selectLine(page,await rendered(page,coding,7,second),second);
  await b.locator('.wf-pdf-cite').click();
  await b.locator('.wf-pdf-locate[data-page="7"]').waitFor();
  assert.equal(await b.locator('.cb-v').inputValue(),'','a quote must not set a coding value');
  await b.locator('.cb-v').fill('73');
  await clickAndSave(page,'#cbSave','POST','/coding/values-batch');
  await page.locator('#cbSave:enabled').waitFor();
  await shot(page,'coding-saved');
  await verifySaved(task);
}

async function verifySaved(task) {
  const {zotero_key:key,sha256:hash} = task.selected;
  const saved = await must(task.base+'/coding/values/'+encodeURIComponent(key),{token:task.token});
  const [a,b] = task.fields;
  assert.equal(saved.values[a],'80');
  assert.equal(saved.values[b],'73');
  assert.ok(saved.evidence[a].text.startsWith(prior));
  const quotes = [];
  for (const [dim,n,text] of [[a,3,first],[b,7,second]]) {
    const field = saved.evidence[dim];
    assert.ok(field.text.includes(text));
    assert.equal(field.pdf_quotes.length,1);
    const [quote] = field.pdf_quotes;
    assert.equal(quote.text,text);
    assert.equal(quote.key,key);
    assert.equal(quote.sha256,hash);
    assert.deepEqual(quote.pages.map(p=>p.page),[n]);
    const [{rects}] = quote.pages;
    assert.ok(rects.length > 0);
    for (const [x,y,x2,y2] of rects) {
      assert.ok(x>=0 && x2>x && x2<=612 && y>=0 && y2>y && y2<=792);
      assert.ok(y<147 && y2>125, 'rectangle overlaps the known baseline of the passage');
    }
    // PDF standard Helvetica widths at 18 pt, measured independently of the
    // browser's substitution font. The PDF origin is the bottom left.
    const expected=[72,792-650-18*.8,72+(n===3 ? 186.084 : 276.12),792-650+18*.2];
    assert.equal(rects.length,1);
    assert.ok(expected.every((edge,i)=>Math.abs(rects[0][i]-edge)<=2),
      'quote rectangle must match the original line '+JSON.stringify({expected,rects}));
    quotes.push({dim,quote});
  }
  if (result.quotes) assert.deepEqual(quotes,result.quotes);
  else result.quotes = quotes;
}

async function reopen(page,task,fallback) {
  const renderer = fallback ? 'pdfjs' : 'pdfcraft';
  await nav(page,'bench');
  await rendered(page,coding,1,task.selected.title+' page 1',renderer);
  const [a,b] = task.fields;
  for (const [dim,n,text] of [[b,7,second],[a,3,first]]) {
    const field = page.locator('#wf-field-'+dim);
    await field.locator('.wf-pdf-locate[data-page="'+n+'"]').click();
    const root = await rendered(page,coding,n,text,renderer);
    const mark = root.locator('.rf-citation-position').first();
    await mark.waitFor();
    assert.equal(await page.locator(coding+' .page[data-page-number="9"] .rf-citation-position').count(),0,
      'the later occurrence of the same sentence is not the cited passage');
    const line = await root.locator('.textLayer span').first().boundingBox();
    const box = await mark.boundingBox();
    const clip = await page.locator('#cbPdfContainer').boundingBox();
    assert.ok(box.y+box.height>clip.y && box.y<clip.y+clip.height,'jump target is in view');
    assert.ok(box.x<line.x+line.width && box.x+box.width>line.x &&
              box.y<line.y+line.height && box.y+box.height>line.y,'jump overlaps the selected text');
    assert.ok((await field.locator('.wf-note').inputValue()).includes(text));
    await shot(page,renderer+'-reopened-'+n);
  }
  if (fallback) {
    const note = page.locator('#wf-field-'+a+' .wf-note');
    await note.fill(await note.inputValue()+'\nStill editable');
    await clickAndSave(page,'#cbSave','POST','/coding/values-batch');
    await page.locator('#cbSave:enabled').waitFor();
    const saved = await must(task.base+'/coding/values/'+encodeURIComponent(task.selected.zotero_key),{token:task.token});
    assert.ok(saved.evidence[a].text.endsWith('Still editable'));
  }
  await verifySaved(task);
}

async function checkStoredHighlight(task,note) {
  const key = task.selected.zotero_key;
  const saved = await must(task.base+'/highlights/'+encodeURIComponent(key),{token:task.token});
  assert.equal(saved.highlights.length,1,'one highlight for one selection');
  const [row] = saved.highlights;
  assert.equal(row.zotero_key,key);
  assert.equal(row.page,3);
  assert.equal(row.text,first);
  assert.equal(row.note || '',note);
  assert.ok(row.rects.length && Math.abs(row.rects[0][0]-72)<2);
  for (const [x,y,x2,y2] of row.rects) {
    assert.ok(x>=0 && x<x2 && x2<=612 && y>=0 && y<y2 && y2<=792 && y<147 && y2>125);
  }
  return row;
}

async function highlightAndComment(page,task) {
  await nav(page,'fulltext');
  await page.locator('#ftInc:enabled').waitFor();
  const title = (await page.locator('#ftDocTitle').innerText()).trim();
  task.selected = task.reports.find(r => r.title === title);
  assert.ok(task.selected);
  await rendered(page,full,1,title+' page 1');
  await advance(page,full,1,3);
  const passage = await rendered(page,full,3,first);
  await page.locator('#pdfHiMode').click();
  await page.locator('#pdfHiMode.toggled').waitFor();
  // In highlight mode the native editor consumes the selection on mouseup.
  // Assert its persisted text and geometry instead of a now-collapsed range.
  const [created] = await Promise.all([
    page.waitForResponse(r => r.request().method()==='POST' && new URL(r.url()).pathname===task.base+'/highlights'),
    dragLine(page,passage),
  ]);
  assert.equal(created.status(),200);
  assert.equal(created.request().postDataJSON().source_sha256,task.selected.sha256);
  assert.equal((await created.json()).saved,1);
  const row = await checkStoredHighlight(task,'');
  await passage.locator('button.hrect[data-highlight-id="'+row.id+'"]').waitFor();
  await page.locator('#ftSideToggle').click();
  const item = page.locator('#annList .ann-item').filter({hasText:first});
  await item.locator('.rfa-item-actions button').first().click();
  assert.equal(await page.locator('.rfa-comment-quote').innerText(),first);
  await page.locator('#rfa-comment-note:enabled').waitFor();
  const actions = await page.evaluate(async ()=>{
    const original = [RFThemeSuites.selected,document.documentElement.dataset.theme];
    const buttons = [document.querySelector('[data-p=fulltext] .sd-next'),
      ...document.querySelectorAll('.rfa-comment-dialog[open] button:not([hidden])')];
    const results = [];
    try {
      for (const {id} of RFThemeSuites.themes) for (const mode of ['light','dark']) {
        RFThemeSuites.select(id,false);
        setTheme(mode);
        await new Promise(requestAnimationFrame);
        const styles = buttons.map(button=>{
          for (const a of button.getAnimations()) if (a instanceof CSSTransition) a.finish();
          const s = getComputedStyle(button);
          return [button.offsetHeight,s.fontSize,s.fontWeight,s.padding,s.border,s.borderRadius,s.color,s.backgroundColor];
        });
        results.push({id,mode,styles});
      }
    } finally {
      RFThemeSuites.select(original[0],false);
      setTheme(original[1]);
    }
    return results;
  });
  for (const {id,mode,styles} of actions) {
    assert.equal(styles.length,4,'reference, close, keep draft and save');
    for (const style of styles.slice(1)) assert.deepEqual(style,styles[0],id+' '+mode);
  }
  await page.locator('#rfa-comment-note').fill(comment);
  await clickAndSave(page,'.rfa-comment-dialog footer .b-inc','PATCH','/highlights/'+row.id);
  await page.locator('#rfa-comment-note:enabled').waitFor();
  await shot(page,'highlight-comment');
  await page.locator('.rfa-comment-dialog header button').click();
  await item.locator('.nt').filter({hasText:comment}).waitFor();
  result.highlight = await checkStoredHighlight(task,comment);
  assert.equal(result.highlight.id,row.id);
  assert.deepEqual(result.highlight.rects,row.rects);
  await shot(page,'highlight-saved');
}

async function verifyComment(page,task) {
  await nav(page,'fulltext');
  await page.locator('#ftInc:enabled').waitFor();
  await rendered(page,full,1,task.selected.title+' page 1');
  assert.deepEqual(await checkStoredHighlight(task,comment),result.highlight);
  await page.locator('#ftSideToggle').click();
  const item = page.locator('#annList .ann-item').filter({hasText:first});
  await item.locator('.nt').filter({hasText:comment}).waitFor();
  await item.locator('.rfa-item-actions button').last().click();
  const passage = await rendered(page,full,3,first);
  await passage.locator('button.hrect[data-highlight-id="'+result.highlight.id+'"]').waitFor();
  await item.locator('.rfa-item-actions button').first().click();
  await page.locator('#rfa-comment-note:enabled').waitFor();
  assert.equal(await page.locator('#rfa-comment-note').inputValue(),comment);
  await shot(page,'highlight-reopened');
  await page.locator('.rfa-comment-dialog header button').click();
  await page.locator('#ftSideToggle').click();
  await clickAndSave(page,'#ftInc','POST','/stage2/decisions');
  await page.waitForFunction(title=>document.querySelector('#ftDocTitle').innerText.trim()!==title,task.selected.title);
  await nav(page,'bench');
  await rendered(page,coding,1,task.selected.title+' page 1');
  await advance(page,coding,1,3);
  const coded = await rendered(page,coding,3,first);
  const mark = coded.locator('.our-hl-layer .hrect').first();
  await mark.waitFor();
  assert.ok((await mark.getAttribute('title')).includes(comment));
  const line = await coded.locator('.textLayer span').first().boundingBox();
  const rect = await mark.boundingBox();
  assert.ok(rect.x < line.x+line.width && rect.x+rect.width > line.x &&
            rect.y < line.y+line.height && rect.y+rect.height > line.y,'coding highlight covers its source');
  await shot(page,'highlight-coding');
  await citeFromHighlight(page,task,mark);
}

async function citeFromHighlight(page,task,mark) {
  const [dim,other] = task.fields;
  const field = page.locator('#wf-field-'+dim);
  const cite = field.locator('.wf-pdf-cite');
  const note = field.locator('.wf-note');
  const collapsed = () => page.evaluate(()=>window.getSelection().isCollapsed);
  assert.ok(await collapsed(),'the new login has no text selection');
  await cite.click();
  assert.equal(await note.inputValue(),'','opening a report does not select its saved highlight');
  assert.equal(await page.locator('#cbForms .wf-pdf-quote').count(),0);

  // Keyboard selection is independent of the mouse's last position and does
  // not insert anything until an explicit destination is activated.
  assert.equal(await mark.evaluate(el=>el.tagName),'BUTTON');
  assert.equal(await mark.getAttribute('aria-haspopup'),null);
  await mark.focus();
  await page.keyboard.press('Enter');
  assert.equal(await mark.getAttribute('aria-pressed'),'true');
  assert.equal(await page.locator('#cbForms .wf-pdf-quote').count(),0);
  const alternate = page.locator('#wf-field-'+other);
  await alternate.locator('.wf-pdf-cite').focus();
  await page.keyboard.press('Enter');
  assert.equal(await alternate.locator('.wf-note').inputValue(),'[PDF 3] '+first);
  assert.equal(await note.inputValue(),'');
  await alternate.locator('.wf-pdf-remove').click();
  assert.equal(await alternate.locator('.wf-note').inputValue(),'');
  await shot(page,'highlight-keyboard');

  // Text lies over the painted highlight. Click through the normal hit test
  // at its current position, without dragging or constructing a text range.
  await mark.scrollIntoViewIfNeeded();
  const rect = await mark.boundingBox();
  assert.ok(rect?.width && rect?.height);
  await page.mouse.click(rect.x+rect.width/2,rect.y+rect.height/2);
  const close = page.locator('.rfa-comment-dialog[open] header button');
  if (await close.isVisible()) await close.click();
  assert.ok(await collapsed(),'clicking a highlight does not require selecting the text again');
  await cite.click();
  assert.equal(await note.inputValue(),'[PDF 3] '+first);
  assert.equal(await field.locator('.wf-pdf-locate[data-page="3"]').count(),1);
  assert.equal(await page.locator('#cbForms .wf-pdf-quote').count(),1);
  assert.equal(await page.locator('#wf-field-'+other+' .wf-note').inputValue(),'');
  assert.equal(await field.locator('.cb-v').inputValue(),'');
  await clickAndSave(page,'#cbSave','POST','/coding/values-batch');
  await page.locator('#cbSave:enabled').waitFor();
  const key = task.selected.zotero_key;
  const saved = await must(task.base+'/coding/values/'+encodeURIComponent(key),{token:task.token});
  const quotes = saved.evidence[dim].pdf_quotes;
  assert.equal(quotes.length,1);
  const [quote] = quotes;
  assert.equal(quote.key,key);
  assert.equal(quote.sha256,task.selected.sha256);
  assert.equal(quote.text,first);
  assert.deepEqual(quote.pages.map(p=>p.page),[3]);
  // This fixture has one line. The two readers may split that line into
  // different numbers of rectangles, so compare its outer edges at scale 1.
  const bounds = rects => [0,1,2,3].map(i=>
    (i<2 ? Math.min : Math.max)(...rects.map(r=>r[i])));
  const expected = bounds(result.highlight.rects);
  const actual = bounds(quote.pages[0].rects);
  assert.ok(actual.every((edge,i)=>Math.abs(edge-expected[i])<=2),
    'cited line is within two viewport units of the clicked highlight');
  assert.ok(actual[0]<expected[2] && actual[2]>expected[0] &&
            actual[1]<expected[3] && actual[3]>expected[1],'cited text overlaps the highlight');
  assert.deepEqual(await checkStoredHighlight(task,comment),result.highlight);
  result.highlightCitation = {dim,quote};
  await shot(page,'highlight-cited');
}

async function recoverDocuments(page,task,log) {
  let count=0, failed=true;
  const damaged={contentType:'application/pdf',body:'%PDF-1.6\nbroken\n%%EOF'};
  const locked={contentType:'application/pdf',body:fs.readFileSync(
    path.join(process.env.REVIEWFLOW_PDFCRAFT_FIXTURES,'protected.pdf'))};
  const mismatch={status:409,json:{detail:{code:'fulltext_source_mismatch'}}};
  const faults=[damaged,locked,mismatch,{status:503,body:'Unavailable'}];
  await page.route(url=>task.reports.some(r=>r.url===url.pathname), route=>{
    if (route.request().method()!=='GET') return route.fallback();
    count++;
    if (failed) return route.fulfill(faults.shift());
    return route.fallback();
  });
  for (const [stage,prefix,viewer] of [['fulltext','#pdf',full],['bench','#cbPdf',coding]]) {
    await nav(page,stage);
    const retry=page.locator(prefix+'Retry');
    const field=stage==='fulltext' ? page.locator('#rf-fulltext-evidence') :
      page.locator('#wf-field-'+task.fields[0]+' .cb-v');
    const value=stage==='fulltext' ? 'Page 3' : '80';
    const reasons=stage==='fulltext' ? ['invalid','protected','mismatch','unavailable'] : ['invalid','mismatch'];
    if (stage==='fulltext') {
      await page.locator('#ftInc:enabled').waitFor();
      const title=(await page.locator('#ftDocTitle').innerText()).trim();
      task.selected=task.reports.find(r=>r.title===title);
    }
    let previous='';
    for (const reason of reasons) {
      await page.locator(prefix+'EmptyText[data-error="'+reason+'"]').waitFor({timeout:6000});
      await retry.waitFor();
      const message=await page.locator(prefix+'EmptyText').innerText();
      assert.ok(message && !message.includes('desk.') && message!==previous);
      previous=message;
      assert.equal(await page.locator(prefix+'Wrap').isVisible(),false);
      assert.equal(await page.locator(prefix+'Frame').isVisible(),false);
      if (reason==='invalid') await field.fill(value);
      assert.equal(await field.inputValue(),value);
      await shot(page,stage+'-'+reason);
      failed=faults.length>0;
      await retry.click();
    }
    await rendered(page,viewer,1,task.selected.title+' page 1');
    assert.equal(await field.inputValue(),value);
    assert.equal(await retry.isVisible(),false);
    assert.equal(await page.locator(prefix+'EmptyText').getAttribute('data-error'),null);
    if (stage==='fulltext') {
      assert.equal(count,5);
      await clickAndSave(page,'#ftInc','POST','/stage2/decisions');
      await page.waitForFunction(t=>document.querySelector('#ftDocTitle').innerText.trim()!==t,task.selected.title);
      await rendered(page,full,1,task.reports.find(r=>r!==task.selected).title+' page 1');
      failed=true;
      faults.push(damaged,mismatch);
    } else {
      assert.equal(count,9);
      await clickAndSave(page,'#cbSave','POST','/coding/values-batch');
    }
  }
  assert.equal(faults.length,0);
  log.documentRequests=count;
}

async function recoverWorker(page,task,log) {
  await nav(page,'bench');
  const field=page.locator('#wf-field-'+task.fields[0]+' .cb-v');
  const next=String(71+['bad-type','stale-module','old-worker','worker-exit'].indexOf(log.name));
  await field.fill(next);
  await rendered(page,coding,1,task.selected.title+' page 1','pdfjs');
  assert.equal(await field.inputValue(),next);
  assert.equal(log.network.filter(r=>r.path===task.selected.url && r.method==='GET').length,1);
  assert.equal(log.blocked.length,1);
  await shot(page,log.name);
  await clickAndSave(page,'#cbSave','POST','/coding/values-batch');
}

async function touchEvidence(page,task) {
  await nav(page,'bench');
  const tabs=page.locator('.rfma-coding-switch button');
  await tabs.first().waitFor();
  const [a,b]=task.fields;
  for (const [dim,n,text] of [[b,7,second],[a,3,first]]) {
    assert.equal(await tabs.first().getAttribute('aria-pressed'),'true');
    const field=page.locator('#wf-field-'+dim);
    const note=field.locator('.wf-note');
    if (!await note.isVisible()) await field.locator('details.wf-evidence summary').tap();
    const target=field.locator('.wf-pdf-locate[data-page="'+n+'"]');
    await target.waitFor();
    const before=await note.inputValue();
    assert.ok(before.includes(text));
    await target.tap();
    await page.locator('.rfma-coding-switch button:last-child[aria-pressed=true]').waitFor({timeout:4000});
    const mark=page.locator(coding+' .page[data-page-number="'+n+'"] .rf-citation-position').first();
    await mark.waitFor({timeout:4000});
    const box=await mark.boundingBox(), view=await page.locator('#cbPdfContainer').boundingBox();
    assert.ok(box.width>0 && box.height>0 && box.x<view.x+view.width && box.x+box.width>view.x &&
      box.y<view.y+view.height && box.y+box.height>view.y,'the cited text must be visible after a tap');
    await rendered(page,coding,n,text);
    await shot(page,'touch-evidence-'+n);
    await tabs.first().tap();
    assert.equal(await note.inputValue(),before);
  }
}

async function compactTools(page,task) {
  await nav(page,'fulltext');
  await page.locator('#ftInc:enabled').waitFor();
  const title=(await page.locator('#ftDocTitle').innerText()).trim();
  for (const [viewer,prefix] of [[full,'#pdf'],[coding,'#cp']]) {
    if (viewer===coding) {
      await nav(page,'bench');
      await page.locator('.rfma-coding-switch button').last().tap();
    }
    await rendered(page,viewer,1,title+' page 1');
    const toolbar=page.locator(viewer===full?'#pdfToolbar':'#cbPdfToolbar');
    const info=await toolbar.evaluate(node=>{
      const rect=node.getBoundingClientRect();
      const buttons=[...node.querySelectorAll('button,[role=button]')].filter(b=>b.offsetWidth);
      return {dir:document.documentElement.dir,commands:buttons.map(b=>{
        const r=b.getBoundingClientRect();
        return {id:b.id,y:r.top,inside:r.left>=rect.left-1&&r.right<=rect.right+1&&r.top>=rect.top-1&&
          r.bottom<=rect.bottom+1&&r.height>=43,name:b.getAttribute('aria-label'),flip:getComputedStyle(b).transform};
      })};
    });
    assert.equal(info.dir,'rtl');
    assert.equal(info.commands.length,12);
    assert.ok(info.commands.every(b=>b.inside),'all tools are visible without sideways scrolling');
    assert.ok(info.commands.every(b=>b.name&&/\p{Script=Arabic}/u.test(b.name)),'Arabic names for all tools');
    for(const dir of ['Prev','Next']){
      const button=info.commands.find(b=>b.id===prefix.slice(1)+dir);
      assert.match(button.flip,/^matrix\(-1,/,'horizontal arrows mirror in an RTL interface');
    }
    await shot(page,viewer===full?'compact-fulltext':'compact-coding');
    await page.locator(prefix+'Find').tap();
    const query=page.locator(prefix+'FindText');
    await query.fill(first);
    await page.locator(viewer+' [data-page-number="3"] .highlight.selected').first().waitFor();
    await page.locator(prefix+'FindClose').tap();
    await page.locator(prefix+'PageNum').tap();
    const input=page.locator(prefix+'PageInput');
    await input.fill('٧');
    await input.press('Enter');
    await rendered(page,viewer,7,second);
    if(viewer===full)await clickAndSave(page,'#ftInc','POST','/stage2/decisions');
  }
}

async function main() {
  const task = await prepare();
  const browser = await chromium.launch({args:['--disable-background-networking','--no-proxy-server']});
  result.browser = browser.version();
  try {
    if (process.argv[2] === 'compact') {
      await run(browser,task,'compact',page=>compactTools(page,task));
    } else if (process.argv[2] === 'faults') {
      await run(browser,task,'documents',(page,log)=>recoverDocuments(page,task,log));
      for (const name of ['bad-type','stale-module','old-worker','worker-exit']) {
        await run(browser,task,name,(page,log)=>recoverWorker(page,task,log));
      }
    } else if (process.argv[2] === 'highlights') {
      await run(browser,task,'highlight-and-comment',page=>highlightAndComment(page,task));
      await run(browser,task,'read-comment',page=>verifyComment(page,task));
    } else {
      await run(browser,task,'screen-and-code',page=>screenAndCode(page,task));
      await run(browser,task,'reopen',page=>reopen(page,task,false));
      await run(browser,task,'touch',page=>touchEvidence(page,task));
      await run(browser,task,'fallback',page=>reopen(page,task,true));
    }
    for (const report of task.reports) {
      const response = await fetch(origin+report.url,{headers:{Authorization:'Bearer '+task.token},redirect:'error'});
      assert.equal(response.status,200);
      assert.equal(sha256(Buffer.from(await response.arrayBuffer())),report.sha256,'original PDF unchanged');
    }
    console.log(JSON.stringify({checks:result.checks}));
  } finally {
    await browser.close();
  }
}

main().catch(error=>{
  console.error(error.stack || String(error));
  process.exitCode = 1;
});
