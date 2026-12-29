'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const repo=process.env.RF_CORE_REPO||path.join(__dirname,'../..');
const html=fs.readFileSync(path.join(repo,'custom_frontend/index.html'),'utf8');
const schemePath=path.join(repo,'custom_frontend/coding_scheme_workspace.js');
const source=fs.existsSync(schemePath)?fs.readFileSync(schemePath,'utf8'):html.slice(html.indexOf('/* ---------- 编码方案（真实 CRUD） ---------- */'),html.indexOf('/* ---------- 文献编码工作台（真实保存） ---------- */'));
const deferred=()=>{let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return{promise,resolve,reject};};
const settle=async()=>{for(let i=0;i<8;i++)await Promise.resolve();};
test('screening completion counts only decisions in the selected queue',async()=>{
  const source=html.slice(html.indexOf('function renderScreenHist()'),html.indexOf('let screenRequestVersion = 0;'));
  class Element {
    constructor(tag,attrs={},...children){this.tag=tag;this.children=[];Object.assign(this,attrs);this.append(...children);this.classList={remove(){}};}
    append(...children){this.children.push(...children.flat().filter(Boolean));}
    replaceChildren(...children){this.children=[];this.append(...children);}
  }
  const nodes=Object.fromEntries(['#scrPos','#scrBody','#scrCard','#scrHist','#scrHistCounts'].map(id=>[id,new Element('div')]));
  const S={scrIdx:0,articles:[],decisions:{A:{decision:'include'},B:{decision:'exclude'}},screenEditingKey:null};
  const context={S,window:{},WorkflowControls:{markDecisionClean(){}},screenRenderVersion:0,
    $:id=>nodes[id] ?? (nodes[id]=new Element('div')),el:(...args)=>new Element(...args),T:(s,...args)=>s.replace(/\{(\d+)\}/g,(_,i)=>args[i]),
    DEC_KEY:{include:'inc',exclude:'exc'},DEC_LABEL:{include:'纳入',exclude:'排除'},
    nextUndecided:()=>-1,refreshProgress(){},go(){}};
  vm.runInNewContext(source,context);
  await context.renderScreen();
  assert.equal(nodes['#scrBody'].children[0].text,'当前范围没有可初筛的文献。');
  for(const [keys,expected] of [[['A'],['纳入 1','排除 0']],[['B'],['纳入 0','排除 1']],[['A','B'],['纳入 1','排除 1']]]){
    S.articles=keys.map(zotero_key=>({zotero_key,completed:true}));
    await context.renderScreen();
    assert.deepEqual(nodes['#scrBody'].children[1].children.map(node=>node.text),expected);
  }
});
function scene(){
  class Element {
    constructor(tag,attrs={},...children){this.tag=tag;this.children=[];this.events={};this.value='';this.files=[];Object.assign(this,attrs);this.append(...children);}
    append(...children){this.children.push(...children.flat().filter(Boolean));}replaceChildren(...children){this.children=[];this.append(...children);}
    set textContent(value){this.children=[];this.text=value;}get textContent(){return[this.text||'',...this.children.map(child=>child.textContent||'')].join(' ');}
    addEventListener(name,fn){this.events[name]=fn;}click(){return(this.onclick||this.events.click)?.({target:this});}
  }
  const elements=Object.fromEntries(['dimBody','dimName','dimOpts','dimType','addDimBtn','schemeExport2','schemeImportBtn','schemeFile'].map(id=>['#'+id,new Element('div')]));
  elements['#dimType'].value='text';
  const calls=[],notices=[],downloads=[],confirms=[];
  const context={S:{task:{task_id:'A'},taskVersion:1,screener:'owner'},AUTH_TOKEN:'token',T:(text,...args)=>text.replace(/\{(\d+)\}/g,(_,n)=>args[n]),$ :id=>elements[id],el:(...args)=>new Element(...args),toast:(...args)=>notices.push(args),saveJson:(...args)=>downloads.push(args),RFConfirm:()=>{const d=deferred();confirms.push(d);return d.promise;},api:(url,options={})=>{const d=deferred();calls.push({url,options,...d});return d.promise;}};
  context.window=context;context.taskApi=()=>'/api/tasks/'+context.S.task.task_id;context.scrQ=()=>'?screener='+context.S.screener;
  vm.runInNewContext(source,context);
  return{context,elements,calls,notices,downloads,confirms,change(id='B'){context.S.task={task_id:id};context.S.taskVersion++;},load:context.loadDims,file(file){elements['#schemeFile'].files=[file];return elements['#schemeFile'].events.change({target:elements['#schemeFile']});}};
}
test('coding scheme file reads cannot write after task, screener or token changes',async()=>{
  for(const change of [s=>s.change(),s=>{s.context.S.screener='other';},s=>{s.context.AUTH_TOKEN='new-token';},s=>{s.change('B');s.change('A');}]){
    const s=scene(),read=deferred(),flight=s.file({text:()=>read.promise});change(s);read.resolve('{"dimensions":[]}');await flight;assert.equal(s.calls.length,0);assert.deepEqual(s.notices,[]);
  }
});
test('dimension deletion cancels after its task changes while confirmation is open',async()=>{
  const s=scene(),load=s.load();s.calls[0].resolve({dimensions:[{id:1,name:'A dimension',dtype:'text'}]});await load;
  const remove=s.elements['#dimBody'].children[0].children[3].children.find(node=>node.text==='删除');const flight=remove.click();s.change();s.confirms[0].resolve(true);await flight;
  assert.equal(s.calls.length,1);assert.deepEqual(s.notices,[]);
});
test('a dimension can be renamed in place; an unchanged or empty name sends nothing',async()=>{
  const s=scene(),load=s.load();s.calls[0].resolve({dimensions:[{id:9,name:'old',dtype:'text'}]});await load;
  const rename=s.elements['#dimBody'].children[0].children[3].children.find(node=>node.text==='改名');
  const flight=rename.click();assert.equal(s.confirms.length,1);s.confirms[0].resolve('new name');await settle();
  assert.equal(s.calls[1].options.method,'PUT');assert.equal(s.calls[1].options.body.name,'new name');assert.match(s.calls[1].url,/tasks\/A\/coding\/dimensions\/9/);
  s.calls[1].resolve({});await settle();s.calls[2].resolve({dimensions:[]});await flight;
  assert.deepEqual(s.notices,[['已将维度「old」改名为「new name」','inc']]);
  for(const answer of ['', 'old']){
    const t=scene(),l=t.load();t.calls[0].resolve({dimensions:[{id:9,name:'old',dtype:'text'}]});await l;
    const r=t.elements['#dimBody'].children[0].children[3].children.find(node=>node.text==='改名');const f=r.click();t.confirms[0].resolve(answer);await settle();
    for(const call of t.calls.slice(1))call.resolve({dimensions:[]});await f;
    assert.ok(t.calls.slice(1).every(call=>call.options.method!=='PUT'),answer);assert.deepEqual(t.notices,[]);
  }
});
test('old add success and error preserve the new task draft and feedback',async()=>{
  for(const fail of [false,true]){
    const s=scene();s.elements['#dimName'].value='A dimension';const flight=s.elements['#addDimBtn'].click();s.change();s.elements['#dimName'].value='B draft';
    fail?s.calls[0].reject(new Error('A error')):s.calls[0].resolve({});await flight;assert.equal(s.elements['#dimName'].value,'B draft');assert.equal(s.calls.length,1);assert.deepEqual(s.notices,[]);
  }
});
test('out-of-order dimension loads render only the latest snapshot',async()=>{
  const s=scene(),old=s.load(),latest=s.load();s.calls[1].resolve({dimensions:[{id:2,name:'new',dtype:'text'}]});await latest;s.calls[0].resolve({dimensions:[{id:1,name:'old',dtype:'text'}]});await old;
  assert.equal(s.elements['#dimBody'].children.length,1);assert.match(s.elements['#dimBody'].textContent,/new/);assert.doesNotMatch(s.elements['#dimBody'].textContent,/old/);
});
test('duplicate add and competing scheme writes produce one mutation',async()=>{
  const s=scene();s.elements['#dimName'].value='one';const flight=s.elements['#addDimBtn'].click();await s.elements['#addDimBtn'].click();await s.file({text:async()=>'{"dimensions":[]}'});
  assert.equal(s.calls.length,1);s.calls[0].resolve({});await settle();s.calls[1].resolve({dimensions:[]});await flight;
  assert.equal(s.elements['#dimName'].value,'');assert.equal(s.calls[0].options.body.name,'one');
});
test('new task can submit while old task mutation is pending; old completion cannot unlock it',async()=>{
  const s=scene();s.elements['#dimName'].value='A';const a=s.elements['#addDimBtn'].click();s.change();s.elements['#dimName'].value='B';const b=s.elements['#addDimBtn'].click();s.calls[0].resolve({});await a;await s.elements['#addDimBtn'].click();assert.equal(s.calls.length,2);
  s.calls[1].resolve({});await settle();s.calls[2].resolve({dimensions:[]});await b;assert.match(s.calls[1].url,/tasks\/B\//);
});
test('a completed write releases the mutation lock while its display refresh is pending',async()=>{
  const s=scene();s.elements['#dimName'].value='first';const first=s.elements['#addDimBtn'].click();s.calls[0].resolve({});await settle();
  s.elements['#dimName'].value='second';const second=s.elements['#addDimBtn'].click();assert.equal(s.calls[2].options.body.name,'second');
  s.calls[1].resolve({dimensions:[]});await first;s.calls[2].resolve({});await settle();s.calls[3].resolve({dimensions:[]});await second;
});
test('normal scheme import, export and delete retain original endpoints and behavior',async()=>{
  const s=scene(),file=s.file({text:async()=>'{"dimensions":[]}'});await settle();assert.equal(s.calls[0].options.body.replace,true);s.calls[0].resolve({imported:0});await settle();s.calls[1].resolve({dimensions:[]});await file;
  const output=s.elements['#schemeExport2'].click();s.calls[2].resolve({dimensions:[]});await output;assert.equal(s.downloads.length,1);
  const load=s.load();s.calls[3].resolve({dimensions:[{id:9,name:'normal',dtype:'text'}]});await load;const remove=s.elements['#dimBody'].children[0].children[3].children.find(node=>node.text==='删除').click();s.confirms[0].resolve(true);await settle();assert.equal(s.calls[4].options.method,'DELETE');assert.match(s.calls[4].url,/tasks\/A\/coding\/dimensions\/9/);s.calls[4].resolve({});await settle();s.calls[5].resolve({dimensions:[]});await remove;
});
test('stale exports do not download after switching accounts',async()=>{
  const s=scene(),flight=s.elements['#schemeExport2'].click();s.context.AUTH_TOKEN='another';s.calls[0].resolve({dimensions:[]});await flight;assert.deepEqual(s.downloads,[]);assert.deepEqual(s.notices,[]);
});
test('a cleared analysis run cannot stop the next run progress timer',async()=>{
  const timers=new Map(),pending=[];let timerId=0,ticks=0;
  const context={window:{},performance:{now:()=>0},setInterval:fn=>{const id=++timerId;timers.set(id,fn);return id;},clearInterval:id=>timers.delete(id)};
  vm.runInNewContext(fs.readFileSync(path.join(repo,'custom_frontend/analysis_runner.js'),'utf8'),context);
  const run={},host={},task=context.window.RFAnalysisTask.create({host,run,reset(){},progress(){ticks++;return String(ticks);},execute(){const d=deferred();pending.push(d);return d.promise;}});
  const old=task.submit();task.clear();const latest=task.submit();pending[0].resolve();await old;
  assert.equal(timers.size,1);assert.equal(run.disabled,true);for(const fn of timers.values())fn();assert.equal(ticks,3);pending[1].resolve();await latest;assert.equal(timers.size,0);assert.equal(run.disabled,false);
});
test('coding scheme module is loaded once before analysis workspace consumers',()=>{
  assert.equal((html.match(/data-rf-app src="\.\/coding_scheme_workspace\.js/g)||[]).length,1);
  assert.ok(html.indexOf('src="./coding_scheme_workspace.js')<html.indexOf('src="./workflow_evidence.js'));
  assert.equal((html.match(/async function loadDims\(/g)||[]).length,0);
});
test('keyword highlighting keeps missing-abstract feedback translatable and research prose verbatim',()=>{
  const code=fs.readFileSync(path.join(repo,'custom_frontend/keyword_highlight.js'),'utf8');
  const restore=code.slice(code.indexOf('  function restore(surface)'),code.indexOf('  async function compute(surface)'));
  const show=code.slice(code.indexOf('  function show(article, nodes)'),code.indexOf('  function editor(data)'));
  const makeNode=(attrs={})=>({attrs,children:[],textContent:attrs.text||'',parentElement:{querySelector:()=>null},replaceChildren(){this.children=[];},append(child){this.children.push(child);},after(){}});
  let language='en';const context={T:key=>language+':'+key,current:null,el:(tag,attrs)=>makeNode(attrs),compute:surface=>context.restore(surface)};
  vm.runInNewContext(restore+'\n'+show,context);
  for(const abstract of ['', 'A researcher wrote “include” in the original abstract.']){
    const nodes={title:makeNode({text:'Original study title'}),abstract:makeNode({text:'old language placeholder'})};
    context.show({title:'Original study title',abstract},nodes);
    assert.equal(nodes.title.children[0].attrs.translate,'no');
    if(abstract){assert.equal(nodes.abstract.children[1].attrs.text,abstract);assert.equal(nodes.abstract.children[1].attrs.translate,'no');}
    else {assert.equal(nodes.abstract.children[0].attrs.text,'en:（无摘要）');assert.equal(nodes.abstract.children[0].attrs.translate,undefined);language='ko';context.restore(context.current);assert.equal(nodes.abstract.children[0].attrs.text,'ko:（无摘要）');}
  }
});

function typographyScene() {
  const loads = [], choices = new Map(), styles = new Map();
  const root = {
    dataset: {},
    removeAttribute: () => { delete root.dataset.rfFont; },
    style: { setProperty: styles.set.bind(styles), removeProperty: styles.delete.bind(styles) },
  };
  const context = {
    document: { documentElement: root, getElementById: () => null, addEventListener() {},
      dispatchEvent() {}, fonts: { add() {} } },
    localStorage: { getItem: choices.get.bind(choices), setItem: choices.set.bind(choices),
      removeItem: choices.delete.bind(choices) },
    MutationObserver: class { observe() {} },
    CustomEvent: class {},
    FontFace: class {
      constructor(family) { this.family = family; }
      load() {
        const completion = deferred();
        loads.push({ family: this.family, ...completion });
        return completion.promise;
      }
    },
  };
  context.window = context;
  vm.runInNewContext(fs.readFileSync(path.join(repo, 'custom_frontend/typography-settings.js'), 'utf8'), context);
  return { typography: context.RFTypography, loads, choices, styles, root };
}

test('bundled typeface and fallback load together and commit together', async () => {
  const s = typographyScene();
  const selected = s.typography.select('inter');
  assert.deepEqual(s.loads.map(load => load.family), ['RF Inter', 'RF Noto Sans SC']);
  s.loads[0].resolve();
  await settle();
  assert.equal(s.typography.selected, 'default');
  assert.equal(s.choices.size, 0);
  s.loads[1].resolve();
  await selected;
  assert.equal(s.root.dataset.rfFont, 'inter');
  assert.equal(s.choices.get('rf_typography_choice_v1'), 'inter');
  assert.equal(s.styles.get('--rff-selected-family'), '"RF Inter", "RF Noto Sans SC", sans-serif');
});

test('failed or superseded fallback loading leaves the current choice intact', async () => {
  for (const fails of [true, false]) {
    const s = typographyScene();
    const loading = s.typography.select('source-serif');
    assert.equal(s.loads.length, 2);
    if (fails) s.loads[1].reject(Error('missing fallback'));
    else {
      await s.typography.select('default');
      s.loads[1].resolve();
    }
    s.loads[0].resolve();
    await loading;
    assert.equal(s.typography.selected, 'default');
    assert.equal(s.root.dataset.rfFont, undefined);
    assert.equal(s.choices.size, 0);
  }
});

test('bundled font choices resolve to the files recorded in the font manifest', () => {
  const { createHash } = require('node:crypto');
  const assets = path.join(repo, 'custom_frontend/font-assets');
  const manifest = JSON.parse(fs.readFileSync(path.join(assets, 'manifest.json'), 'utf8'));
  const { typography } = typographyScene();
  assert.equal(typography.fonts.length, manifest.length);
  for (const font of typography.fonts) {
    const entry = manifest.find(entry => entry.id === font.id);
    assert.ok(entry, font.id);
    assert.equal(font.file, entry.file, font.id);
    assert.equal(font.fallback ?? null, entry.fallbackId, font.id);
    const contents = fs.readFileSync(path.join(assets, entry.file));
    assert.equal(contents.byteLength, entry.bytes, font.id);
    assert.equal(createHash('sha256').update(contents).digest('hex'), entry.sha256, font.id);
  }
});


test('entering a task navigates before its progress request finishes', async () => {
  const progress = deferred();
  const task = {task_id:'target', name:'Target task'};
  const cards = [];
  const pages = [];
  const selections = [];
  let progressRequests = 0;
  const context = {
    S:{tasks:[task], task:{task_id:'previous'}},
    $: selector => selector === '#hubGrid' ? {append:card => cards.push(card)} : {checked:false},
    el: (tag, attrs, ...children) => ({
      tag, attrs, children, dataset:{},
      addEventListener(name,action) { this[name+'Handler']=action; },
      querySelector(selector) {
        assert.equal(selector,'.row > button');
        return this.children.find(n=>n?.attrs?.class==='row').children[0];
      }
    }),
    window:{getSelection:()=>({isCollapsed:true})},
    T: text => text,
    formatTaskDate: () => '',
    pickTask: async (id, options) => {
      selections.push({id, silent:options?.silent});
      context.S.task = task;
      return true;
    },
    go: async page => {
      pages.push(page);
      if (page === 'screen') await progress.promise;
    },
    refreshProgress: () => {
      progressRequests++;
      return progress.promise;
    },
  };
  const start = html.indexOf('function renderHub()');
  const end = html.indexOf('function taskPath', start);
  vm.runInNewContext(html.slice(start, end), context);
  context.renderHub();
  const enter = cards[0].children.at(-1).children[0];
  let opens=0;
  enter.click=()=>{opens++;};
  const rowClick=insideButton=>cards[0].clickHandler({target:{closest:()=>insideButton}});
  rowClick(true);
  assert.equal(opens,0,'secondary controls keep their own actions');
  context.window.getSelection=()=>({isCollapsed:false});
  rowClick(false);
  assert.equal(opens,0,'selecting text leaves the task alone');
  context.window.getSelection=()=>({isCollapsed:true});
  rowClick(false);
  assert.equal(opens,1,'the rest of the card forwards to the real entry button');
  const clicked = enter.attrs.onclick();
  try {
    await settle();
    assert.deepEqual(pages.slice(), ['screen'], 'progress may finish after the destination opens');
    assert.deepEqual(selections, [{id:'target', silent:true}], 'task selection skips its duplicate request');
    assert.equal(progressRequests, 0, 'the screening loader owns the progress request');
    await context.go('import');
  } finally {
    progress.resolve();
    await clicked;
  }
  assert.deepEqual(pages, ['screen', 'import']);
});


function progressScene() {
  const ids = ['barScreen', 'barFull', 'barCode', 'capScreen', 'capFull', 'capCode',
    'cbSaveProg', 'scrScreeningNotice', 'ftScreeningNotice'];
  const nodes = Object.fromEntries(ids.map(id => [id, {style:{}, hidden:true, textContent:''}]));
  const calls = [];
  const ctx = {
    S:{task:{task_id:'A'}, screener:'reviewer', screeningEnabled:true},
    AUTH_TOKEN:'first',
    $: selector => nodes[selector.slice(1)],
    taskApi: () => '/api/tasks/' + ctx.S.task.task_id,
    scrQ: () => '?screener=' + ctx.S.screener,
    T: (text, ...args) => text.replace(/\{(\d+)\}/g, (_, i) => args[i]),
    api: path => {
      const call = {path, ...deferred()};
      calls.push(call);
      return call.promise;
    },
  };
  ctx.window = ctx;
  const progressStart = html.indexOf('let progressVersion = 0;');
  const progressEnd = html.indexOf("$('#densitySel').addEventListener", progressStart);
  const oldNoticeStart = html.indexOf('function screeningParticipationNotice()');
  const noticeStart = oldNoticeStart >= 0 ? oldNoticeStart : html.indexOf('function syncScreeningNotices()');
  const noticeEnd = html.indexOf('let screenRenderVersion', noticeStart);
  assert.ok(progressStart >= 0 && progressEnd > progressStart && noticeStart >= 0 && noticeEnd > noticeStart);
  vm.runInNewContext(html.slice(progressStart, progressEnd) + html.slice(noticeStart, noticeEnd), ctx);
  return {
    ctx, nodes, calls,
    enter: () => ctx.refreshScreeningState?.() ?? ctx.refreshProgress({resetIndicators:false}),
  };
}

function progressData(enabled, screened = 3) {
  return {
    screening_enabled:enabled,
    stage1:{total:4, screened, include:screened},
    stage2:{total:0, screened:0, include:0},
    coding:{total:0, coded:0},
  };
}

test('screening progress from another task cannot repaint the current task', async () => {
  const {ctx, nodes, calls, enter} = progressScene();
  const previous = enter();
  ctx.S.task = {task_id:'B'};
  const current = ctx.refreshProgress();
  assert.match(calls[1].path, /tasks\/B\/progress/);
  calls[1].resolve(progressData(true));
  await current;
  calls[0].resolve(progressData(false, 1));
  await previous;
  assert.equal(ctx.S.screeningEnabled, true);
  assert.equal(nodes.ftScreeningNotice.hidden, true);
  assert.equal(nodes.barScreen.style.width, '75.0%');
});

test('screening entry and summary share the response order and both prompts', async () => {
  const {ctx, nodes, calls, enter} = progressScene();
  nodes.barScreen.style.width = '25.0%';
  const older = enter();
  assert.equal(nodes.barScreen.style.width, '25.0%');
  const newer = ctx.refreshProgress();
  calls[1].resolve(progressData(false));
  await newer;
  calls[0].resolve(progressData(true, 1));
  await older;
  assert.equal(ctx.S.screeningEnabled, false);
  assert.equal(nodes.scrScreeningNotice.hidden, false);
  assert.equal(nodes.ftScreeningNotice.hidden, false);
  assert.equal(nodes.barScreen.style.width, '75.0%');
});

test('a previous login cannot repaint a screening prompt in the same task', async () => {
  const {ctx, nodes, calls, enter} = progressScene();
  const previous = enter();
  ctx.AUTH_TOKEN = 'second';
  calls[0].resolve(progressData(false));
  await previous;
  assert.equal(ctx.S.screeningEnabled, true);
  assert.equal(nodes.ftScreeningNotice.hidden, true);
});
