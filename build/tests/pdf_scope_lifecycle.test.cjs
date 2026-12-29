'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const root=process.env.RF_CORE_REPO||path.join(__dirname,'../..');
const html=fs.readFileSync(path.join(root,'custom_frontend/index.html'),'utf8');
const source=html.slice(html.indexOf('function createPdfStage(opt)'),html.indexOf('/* ---- 两个阅读器实例'));
const deferred=()=>{let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return{promise,resolve,reject};};
const settle=async()=>{for(let i=0;i<12;i++)await Promise.resolve();};
function scene(){
  const pages=[],tasks=[],saved=[],notices=[];let manager,callbacks,saveFlight=null;
  class EventBus{constructor(){this.events={};}on(name,fn){this.events[name]=fn;}off(name){delete this.events[name];}}
  class PDFViewer{constructor({eventBus}){this.eventBus=eventBus;}setDocument(doc){if(doc){manager={updateParams(){},addToAnnotationStorage(){}};this.eventBus.events.annotationeditoruimanager({uiManager:manager});}}update(){}}
  const context={S:{task:{task_id:'A'},taskVersion:1,screener:'alice',article:{zotero_key:'SHARED'}},AUTH_TOKEN:'token-A',FT_HL_PALETTE:'',FT_HL_COLORS:{},HL_LABEL:{jade:'jade'},Uint8Array,Promise,requestAnimationFrame:fn=>fn(),toast:(...args)=>notices.push(args),T:(text,...args)=>text.replace(/\{(\d+)\}/g,(_,n)=>args[n])};
  context.taskApi=()=>'/api/tasks/'+context.S.task.task_id;context.scrQ=()=>'?screener='+context.S.screener;
  context.pdfLibs={pdfjs:{AnnotationEditorType:{NONE:0},AnnotationEditorParamsType:{},getDocument(){const doc={numPages:1,destroy(){},getPage(){const d=deferred();pages.push(d);return d.promise;}};const task={promise:Promise.resolve(doc),destroyed:false,destroy(){this.destroyed=true;}};tasks.push(task);return task;}},pdfjsViewer:{EventBus,PDFViewer,PDFLinkService:class{setViewer(){}}}};
  vm.runInNewContext(source+'\nthis.factory=createPdfStage;',context);
  const stage=context.factory({getArticle:()=>context.S.article,saveRow:async(article,row,scope)=>{saved.push({article,row,scope});if(saveFlight)await saveFlight.promise;},onSaved:()=>{callbacks=(callbacks||0)+1;}});
  const editor={id:'E',editorType:'highlight',serialize:()=>({pageIndex:0,rect:[0,0,20,20]}),div:{getAttribute:()=> 'Original private text'}};
  return{context,stage,pages,tasks,saved,notices,open:()=>stage.showDocument({arrayBuffer:async()=>new ArrayBuffer(1)}),capture(){manager.addToAnnotationStorage(editor);},resolvePage(index=0,tag='old'){pages[index].resolve({getViewport:()=>({tag,convertToViewportPoint:(x,y)=>[x,y]})});},pendingSave(){saveFlight=deferred();return saveFlight;},get callbackCount(){return callbacks||0;}};
}
test('native PDF highlights stop after task, screener, token or document invalidation',async()=>{
  for(const invalidate of [s=>{s.context.S.task={task_id:'B'};s.context.S.taskVersion++;s.stage.close();},s=>{s.context.S.screener='bob';},s=>{s.context.AUTH_TOKEN='token-B';},s=>s.stage.close()]){
    const s=scene();await s.open();s.capture();await settle();invalidate(s);s.resolvePage();await settle();assert.equal(s.saved.length,0);assert.deepEqual(s.notices,[]);assert.equal(s.callbackCount,0);
  }
});
test('live PDF highlight saves once with immutable task and screener endpoint context',async()=>{
  const s=scene();await s.open();s.capture();await settle();s.resolvePage();await settle();
  assert.equal(s.saved.length,1);assert.equal(s.saved[0].scope.base,'/api/tasks/A');assert.equal(s.saved[0].scope.query,'?screener=alice');assert.equal(s.saved[0].row.text,'Original private text');assert.equal(s.callbackCount,1);
});
test('a saved old-document request cannot announce success or refresh the new document',async()=>{
  const s=scene();await s.open();const flight=s.pendingSave();s.capture();await settle();s.resolvePage();await settle();assert.equal(s.saved.length,1);s.stage.close();flight.resolve();await settle();assert.deepEqual(s.notices,[]);assert.equal(s.callbackCount,0);
});
test('late viewport results are returned only to their caller and never cache into a new PDF',async()=>{
  const s=scene();await s.open();const old=s.stage.viewport1(1);s.stage.close();await s.open();s.resolvePage(0,'old');await old;const latest=s.stage.viewport1(1);await settle();assert.equal(s.pages.length,2);s.resolvePage(1,'new');assert.equal((await latest).tag,'new');
});
test('closing during blob decoding prevents stale PDF work from starting',async()=>{
  const s=scene(),blob=deferred();const flight=s.stage.showDocument({arrayBuffer:()=>blob.promise});s.stage.close();blob.resolve(new ArrayBuffer(1));await flight;assert.equal(s.tasks.length,0);
});
test('replacing a PDF cancels the previous loading task',async()=>{
  const s=scene();await s.open();assert.equal(s.tasks[0].destroyed,false);await s.open();assert.equal(s.tasks[0].destroyed,true);assert.equal(s.tasks[1].destroyed,false);
});

test('saved PDF overlays provide one full-text button per highlight and retain focus on repaint', () => {
  const document = { activeElement: null };
  const layer = {
    children: [],
    set textContent(value) { this.children = []; document.activeElement = null; },
    contains(element) { return this.children.includes(element); },
    append(element) { this.children.push(element); },
    querySelector(selector) {
      return this.children.find(element => selector === `button[data-highlight-id="${element.dataset.highlightId}"]`);
    },
  };
  document.createElement = tag => ({
    tag, style: {}, dataset: {}, attributes: {},
    setAttribute(name, value) { this.attributes[name] = value; },
    focus() { document.activeElement = this; },
  });
  const page = { querySelector: () => layer };
  const rows = [
    { id: 7, page: 1, text: 'Two lines', rects: [[2, 3, 8, 5], [2, 5, 12, 7]] },
    { id: 8, page: 1, text: 'No rectangle', rects: [] },
  ];
  const context = {
    document, CSS: { escape: String }, T: value => value, FT_HL_HEX: {},
    st: { viewer: { getPageView: () => ({ div: page }) }, vp1: { 1: { width: 100, height: 100 } } },
    opt: { getRows: () => rows, keyboardHighlights: false },
  };
  vm.runInNewContext(source.slice(source.indexOf('  function paintOverlays'), source.indexOf('  function paintAll')), context);
  context.paintOverlays(1);
  assert.deepEqual(layer.children.map(element => element.tag), ['div', 'div']);

  context.opt.keyboardHighlights = true;
  context.paintOverlays(1);
  assert.deepEqual(layer.children.map(element => element.tag), ['button', 'div']);
  const firstButton = layer.children[0];
  assert.equal(firstButton.dataset.highlightId, '7');
  assert.match(firstButton.attributes['aria-label'], /Two lines/);
  firstButton.focus();
  context.paintOverlays(1);
  assert.notEqual(layer.children[0], firstButton);
  assert.equal(document.activeElement, layer.children[0]);
});

function readerScene(name) {
  const article = { zotero_key: 'K1' };
  const elements = new Map();
  const responses = [];
  const rendered = [];
  const refreshes = [];
  const stage = { close() {}, showDocument: async blob => rendered.push(blob) };
  const refresh = async () => refreshes.push('highlights');
  const context = {
    S: { taskVersion: 1, task: { task_id: 'A' }, screener: 'alice', cbQueue: [article], cbIdx: 0 },
    AUTH_TOKEN: 'token-A', ftPdfOpenVersion: 0, benchPdfOpenVersion: 0,
    curFt: () => article, taskApi: () => '/api/tasks/A', scrQ: () => '', T: value => value,
    $: id => {
      if (!elements.has(id)) elements.set(id, {
        hidden:false,id:id.slice(1),style:{},textContent:'',dataset:{},append(node){this.action=node;},
        removeAttribute(name){if(name==='data-error')delete this.dataset.error;},
        parentElement:{dataset:{},style:{}}
      });
      return elements.get(id);
    },
    api: () => {
      const response = deferred();
      responses.push(response);
      return response.promise;
    },
    el: (tag,attrs) => attrs, runtimeMode:'server', loadPdfLibs: async () => ({}), FtPdf: stage, CbPdf: stage,
    loadHighlights: refresh, loadBenchHighlights: refresh,
  };
  vm.runInNewContext(html.slice(html.indexOf('function setPdfPane('),html.indexOf('async function openFtPdf(')),context);
  const start = html.indexOf(`async function ${name}(`);
  const end = html.indexOf('\n}', start) + 2;
  vm.runInNewContext(`${html.slice(start, end)}\nthis.openReader = ${name};`, context);
  return { open: context.openReader, responses, rendered, refreshes, elements };
}

for (const [reader, status] of [['openFtPdf', '#pdfEmptyText'], ['openBenchPdf', '#cbPdfEmptyText']]) {
  test(reader + ' distinguishes empty, unavailable, forbidden and retry states', async () => {
    for (const [statusCode,code,expected] of [[404,'fulltext_not_uploaded','missing'],[404,null,'error'],[403,null,'denied'],[500,null,'error']]) {
      const scene=readerScene(reader), opened=scene.open(), label=scene.elements.get(status);
      assert.equal(label.parentElement.dataset.state,'loading');
      scene.responses[0].reject(Object.assign(Error('Read failed'),{status:statusCode,code}));
      await opened;
      assert.equal(label.parentElement.dataset.state,expected);
      assert.equal(Boolean(label.action),expected!=='denied');
      if (expected!=='denied') {
        const retried=label.action.onclick();
        assert.equal(label.parentElement.dataset.state,'loading');
        scene.responses[1].resolve('replacement'); await retried;
        assert.equal(label.parentElement.dataset.state,'ready');
        assert.deepEqual(scene.rendered,['replacement']);
      }
    }
  });
  test(`${reader} ignores late successes and failures for the current key`, async () => {
    for (const rejects of [false, true]) {
      const scene = readerScene(reader);
      const older = scene.open();
      const newer = scene.open();
      scene.responses[1].resolve('new PDF');
      await newer;
      const currentMessage = scene.elements.get(status).textContent;
      if (rejects) scene.responses[0].reject(Error('old failure'));
      else scene.responses[0].resolve('old PDF');
      await older;
      assert.deepEqual(scene.rendered, ['new PDF']);
      assert.deepEqual(scene.refreshes, ['highlights']);
      assert.equal(scene.elements.get(status).textContent, currentMessage);
    }
  });
}

test('full-text annotations load when the selected paper has no PDF', async () => {
  const scene = readerScene('openFtPdf');
  const opened = scene.open();
  scene.responses[0].reject(Object.assign(Error('PDF does not exist'), { status: 404 }));
  await opened;
  assert.deepEqual(scene.rendered, []);
  assert.deepEqual(scene.refreshes, ['highlights']);
  assert.equal(scene.elements.get('#pdfEmptyText').textContent, 'taskPackage.fulltext.recovery');
});

for (const [loader, rowsKey, pdfVersion] of [
  ['loadHighlights', 'ftHl', 'ftPdfOpenVersion'],
  ['loadBenchHighlights', 'cbHl', 'benchPdfOpenVersion'],
]) {
  test(`${loader} ignores older successes and failures for the same article`, async () => {
    for (const rejects of [false, true]) {
      const scene = highlightScene(loader, rowsKey);
      const firstRead = scene.load();
      const secondRead = scene.load();
      scene.responses[1].resolve({ highlights: scene.latest });
      await secondRead;
      if (rejects) scene.responses[0].reject(Error('old read failed'));
      else scene.responses[0].resolve({ highlights: [] });
      await firstRead;
      assert.equal(scene.context.S[rowsKey], scene.latest);
      assert.deepEqual(scene.painted, [scene.latest]);
      assert.equal(scene.list.length, loader === 'loadHighlights' ? 1 : 0);
    }
  });

  test(`${loader} keeps the latest failure state when an earlier read succeeds`, async () => {
    const scene = highlightScene(loader, rowsKey);
    const firstRead = scene.load();
    const secondRead = scene.load();
    scene.responses[1].reject(Error('latest read failed'));
    await secondRead;
    scene.responses[0].resolve({ highlights: scene.latest });
    await firstRead;
    if (loader === 'loadHighlights') {
      assert.match(scene.list[0].text, /latest read failed/);
      assert.equal(scene.list.length, 1);
      assert.deepEqual(scene.painted, []);
    } else {
      assert.equal(scene.painted.length, 1);
      assert.equal(scene.painted[0].length, 0);
    }
  });

  test(`${loader} drops a response after its reader scope changes`, async () => {
    for (const invalidate of [
      c => c[pdfVersion]++,
      c => c.S.taskVersion++,
      c => { c.S.screener = 'bob'; },
      c => { c.AUTH_TOKEN = 'token-B'; },
      c => { c.S.cbQueue[0] = { zotero_key: 'K2' }; },
    ]) {
      const scene = highlightScene(loader, rowsKey);
      const started = scene.load();
      invalidate(scene.context);
      scene.responses[0].resolve({ highlights: scene.latest });
      await started;
      assert.deepEqual(scene.painted, []);
      assert.deepEqual(scene.list, []);
    }
  });
}

function highlightScene(loader, rowsKey) {
  const responses = [], painted = [], list = [];
  const latest = [{ id: 1, page: 1, color: 'jade', text: 'Saved highlight' }];
  const context = {
    S: { taskVersion: 1, screener: 'alice', cbQueue: [{ zotero_key: 'K1' }], cbIdx: 0 },
    AUTH_TOKEN: 'token-A', ftPdfOpenVersion: 0, benchPdfOpenVersion: 0,
    ftHighlightLoadVersion: 0, benchHighlightLoadVersion: 0,
    taskApi: () => '/api/tasks/A', scrQ: () => '', HL_LABEL: { jade: 'jade' },
    T: text => text,
    $: () => ({ set textContent(_) { list.length = 0; }, append: node => list.push(node) }),
    el: (_tag, attributes) => attributes,
    api: () => {
      const response = deferred();
      responses.push(response);
      return response.promise;
    },
  };
  context.curFt = () => context.S.cbQueue[context.S.cbIdx];
  const stage = { paintAll: () => painted.push(context.S[rowsKey]) };
  context.FtPdf = context.CbPdf = stage;
  const start = html.indexOf(`async function ${loader}(`);
  const end = html.indexOf('\n}', start) + 2;
  vm.runInNewContext(`${html.slice(start, end)}\nthis.load = ${loader};`, context);
  return { context, load: context.load, responses, painted, list, latest };
}
