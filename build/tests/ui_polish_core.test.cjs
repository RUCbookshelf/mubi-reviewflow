'use strict';
require('./report_related_focus.test.cjs');
require('./mobile_related_entry.test.cjs');
require('./fulltext_render_lifecycle.test.cjs');
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const repo = process.env.RF_CORE_REPO || path.join(__dirname,'../..');
const html = fs.readFileSync(path.join(repo,'custom_frontend/index.html'),'utf8');
const between = (start,end,from=0) => { const at=html.indexOf(start,from); assert.ok(at>=0,start);const to=html.indexOf(end,at);assert.ok(to>at,end);return html.slice(at,to); };

test('owner role is rendered from the saved assignment when the screening roster omits it', async () => {
  const panel = {dataset:{}, querySelector:() => null};
  const rows = [];
  const list = {set textContent(_) { rows.length = 0; }, append:row => rows.push(row)};
  const data = {owner_user_id:7, can_manage:true, members:[{user_id:7,username:'owner'}],
    grants:[], active_screeners_status:'not_applicable'};
  let role = 'coder';
  const context = {window:{}, runtimeMode:'server', S:{task:{task_id:'task'}}, teamVersion:0, teamMutationTaskId:null,
    document:{documentElement:{lang:'zh-CN'}}, taskApi:() => '/api/tasks/task',
    $:selector => ({'#teamPanel':panel,'#teamList':list}[selector] || {replaceChildren(){}, append(){}}),
    api:async route => route.endsWith('/team-progress') ? data : {roles:[{user_id:7,role}]},
    renderTeamRepair:() => {}, renderSettledRule:() => {}, refreshArbitrationReadiness:()=>{},
    teamMemberRow:(_taskId, member) => member.roles[0]};
  vm.runInNewContext(between('async function refreshTeam()', 'async function removeTeamMember'),context);
  await context.refreshTeam();
  assert.deepEqual(rows,['coder']);
  role = 'reconciler';
  await context.refreshTeam();
  assert.deepEqual(rows,['reconciler']);
});

test('role change updates the visible member only after the server confirms the saved role', async () => {
  let resolveSave;
  const result = new Promise(resolve => { resolveSave = resolve; });
  const replacements = [];
  const teamEvents = [];
  const member = {user_id:7,username:'owner',roles:['coder']};
  const actions = {isConnected:true,parentElement:{replaceWith:row => replacements.push(row)}};
  const context = {S:{task:{task_id:'task'},user:{user_id:7}}, teamMutationTaskId:null, T:value => value,
    $:() => ({dataset:{}}), api:() => result, mutateTeamMember:(_taskId, action) => action(),
    document:{dispatchEvent:event=>teamEvents.push(event.type)},CustomEvent:class {constructor(type){this.type=type;}},
    teamMemberRow:(_taskId, updated) => updated.roles[0]};
  vm.runInNewContext(between('async function changeTeamMemberRole(', 'async function setMemberScreening('),context);
  const change = context.changeTeamMemberRole('task',member,'reconciler',actions,[],true);
  assert.deepEqual(replacements,[]);
  resolveSave({role:{user_id:7,business_role:'reconciler'}});
  await change;
  assert.deepEqual(teamEvents,['reviewflow:team-role-changed']);
  assert.deepEqual(replacements,['reconciler']);
});

test('screen and fulltext numeric shortcuts cannot submit beneath a native or app modal',()=>{
  const code=between('/* ---------- 全局键盘快捷键','/* ---------- 登录');
  let handler,native=false,modal=false;const writes=[];
  const context={window:{RFModalActive:()=>modal,addEventListener(){}},document:{addEventListener(name,fn){if(name==='keydown')handler=fn;},querySelector:()=>native?{}:null},S:{page:'screen'},$ :()=>({style:{}}),screenDecide:value=>writes.push(['screen',value]),fullDecide:value=>writes.push(['fulltext',value]),skipFormalScreening:stage=>writes.push([stage,'skip'])};
  vm.runInNewContext(code,context);
  for(const page of ['screen','fulltext']) for(const [key,action] of [['1','include'],['2','skip'],['3','exclude']]) {
    context.S.page=page;const event={key,code:`Digit${key}`,target:{tagName:'BODY'},preventDefault(){}};
    modal=true;native=false;handler(event);
    modal=false;native=true;handler(event);
    assert.deepEqual(writes,[]);
    native=false;handler(event);
    assert.deepEqual(writes.splice(0),[[page,action]]);
  }
});

function confirmHarness() {
  const dialogs=[]; let focus;
  class Element {
    constructor(tag,attrs={},...children){this.tag=tag;Object.assign(this,attrs);this.children=children;this.events={};this.isConnected=true;this.classList={add(){}};}
    append(...children){this.children.push(...children)} prepend(...children){this.children.unshift(...children)}
    addEventListener(name,fn){this.events[name]=fn} showModal(){this.open=true} close(){this.open=false}
    remove(){this.isConnected=false} focus(){focus=this} select(){}
    querySelectorAll(){return this.children.flatMap(child=>child.tag==='div'?child.children:child.tag==='input'?[child]:[])}
    contains(node){return this.querySelectorAll().includes(node)}
  }
  const opener=new Element('button');focus=opener;
  const document={get activeElement(){return focus},body:{append:dialog=>dialogs.push(dialog)}};
  const context={document,HTMLElement:Element,el:(...args)=>new Element(...args),T:value=>value,rfWarningIcon:()=>new Element('svg'),RF_CONFIRM_FOCUSABLE:'button,input'};
  vm.runInNewContext(between('function RFConfirm(options)','window.RFConfirm = RFConfirm;'),context);
  return {context,dialogs,opener,getFocus:()=>focus};
}

test('input confirmation submits Enter only from the input; Cancel Enter retains cancel semantics and focus',async()=>{
  const x=confirmHarness();let pending=x.context.RFConfirm({input:true,value:'  new task  ',danger:false});
  let dialog=x.dialogs.at(-1),input=dialog.children.find(child=>child.tag==='input'),prevented=false;
  dialog.events.keydown({target:input,key:'Enter',preventDefault(){prevented=true}});
  assert.equal(await pending,'new task');assert.equal(prevented,true);assert.equal(x.getFocus(),x.opener);assert.equal(dialog.isConnected,false);
  pending=x.context.RFConfirm({input:true,value:'must not submit',danger:false});dialog=x.dialogs.at(-1);
  const cancel=dialog.children.at(-1).children[0];cancel.focus();prevented=false;
  dialog.events.keydown({target:cancel,key:'Enter',preventDefault(){prevented=true}});
  assert.equal(prevented,false,'native Enter must reach the cancel button click');assert.equal(dialog.open,true);
  cancel.onclick();assert.equal(await pending,false);assert.equal(x.getFocus(),x.opener);
});

function animationHarness({stale=false,fail=false,refreshFails=false}={}) {
  const classes=new Set(['out']),calls={advance:0,error:0,render:0,progress:0},order=[],timers=[];let clock=1700000000000;
  const card={classList:{remove:value=>classes.delete(value)}};
  const context={screenAnimationVersion:7,animation:7,screenSaving:{},ticket:1,screenRequestVersion:stale?2:1,taskId:'task',screener:'A',focusId:null,job:null,
    S:{task:{task_id:'task'},screener:'A',al:{mode:'ai'},page:'screen'},window:{RFModalActive:()=>false},
    Date:{now:()=>clock},
    WorkflowControls:{renderAllowed:()=>true,error:()=>calls.error++,updateProgress:stage=>{calls.progress++;order.push(stage);return refreshFails?Promise.reject(Error('refresh failed')):Promise.resolve();}},
    advanceALQueue:async()=>{calls.advance++;order.push('advance');if(fail)throw Error('synthetic');},renderScreen:()=>{calls.render++;order.push('render');},nextUndecided:()=>1,
    d:{progress:{total:1,screened:1,include:1}},T:value=>value,document:{getElementById:()=>null},$ :selector=>selector==='#scrCard'?card:{style:{}},
    setTimeout:(fn,milliseconds)=>timers.push({fn,milliseconds})};
  vm.createContext(context);
  vm.runInContext(between('function clearScreenAnimation()', 'function workspacePositionKey'),context);
  vm.runInContext(between('const queueRefreshHeld', 'async function screenDecide('),context);
  const arm=()=>{
    // The change to the next card is one routine for both ways of saving: a decision whose save is
    // answered first (the reader is told the progress with the answer), and one that is switched to
    // first and saved in the background (no answer yet, the queue is refreshed only if the save holds).
    const at=html.indexOf('const animation = ++screenAnimationVersion;',html.indexOf('function screenGoNext('));
    assert.ok(at>=0,'the card change after a saved decision');
    context.job={ticket:1,taskId:'task',screener:'A',focusId:null,progress:()=>context.d.progress,savedOk:true,advanced:false};
    vm.runInContext(between('setTimeout(async () => {','}, 220);',at)+'}, 220);',context);
  };
  arm();
  // The card animation asks for 220 ms and a catch-up refresh for 30000: each is run by its delay.
  const take=milliseconds=>{const at=timers.findIndex(timer=>timer.milliseconds===milliseconds);return timers.splice(at,1)[0].fn();};
  return {context,calls,classes,order,run:()=>take(220),catchUp:()=>take(30000),again:arm,later:milliseconds=>{clock+=milliseconds;},
    waiting:()=>timers.filter(timer=>timer.milliseconds===30000).length};
}

test('screen animation removes out on stale scope or failed advancement',async()=>{
  for(const options of [{stale:true},{fail:true}]){
    const x=animationHarness(options);await x.run();assert.equal(x.classes.has('out'),false);assert.equal(x.calls.error,options.fail?1:0);
    assert.equal(x.calls.render,options.fail?1:0,'failed advancement must rebuild disabled controls or expose the render retry state');
    // The decision was saved: the queue is refreshed afterwards, unless the reader has left this screen.
    assert.equal(x.calls.progress,options.stale?0:1);
  }
});

test('after a save the queue is refreshed once the next card is there, not before',async()=>{
  const x=animationHarness();await x.run();
  assert.deepEqual(x.order,['advance','screen']);
  assert.equal(x.calls.error,0);assert.equal(x.classes.has('out'),false);
});

test('a queue refresh that failed is not repeated by the next saves for half a minute',async()=>{
  // Every saved decision asked for the queue once; when the queue keeps failing that is one
  // failed request and one notice per record.
  const x=animationHarness({refreshFails:true});
  await x.run();assert.equal(x.calls.progress,1);assert.equal(x.calls.error,1);
  x.again();await x.run();assert.equal(x.calls.progress,1,'not again within thirty seconds');
  x.again();x.later(29999);await x.run();assert.equal(x.calls.progress,1,'still not one moment before thirty seconds');
  x.again();x.later(1);await x.run();assert.equal(x.calls.progress,2);assert.equal(x.calls.error,2);
});

test('when the half minute is over the queue is refreshed once more without another save',async()=>{
  // One failed refresh must not leave the "Scope: x / y complete" line on old numbers.
  const x=animationHarness({refreshFails:true});
  await x.run();assert.equal(x.calls.progress,1);assert.equal(x.waiting(),1,'one catch-up is set for when the half minute is over');
  x.later(30000);await x.catchUp();assert.equal(x.calls.progress,2,'the line catches up by itself');
  assert.equal(x.calls.error,1,'a catch-up that fails too does not pop another notice');
  assert.equal(x.waiting(),0,'and does not keep retrying');
});

test('a failed refresh holds back only the task, screener and stage it happened in',async()=>{
  const changes=[x=>{x.context.taskId='other';x.context.S.task.task_id='other';},x=>{x.context.screener='B';x.context.S.screener='B';}];
  for(const change of changes){
    const x=animationHarness({refreshFails:true});
    await x.run();assert.equal(x.calls.progress,1);
    change(x);x.again();await x.run();assert.equal(x.calls.progress,2,'another task or screener is not held back');
  }
});

test('the catch-up does nothing once the reader has left that task, screener or stage',async()=>{
  const leaves=[x=>{x.context.S.task.task_id='other';},x=>{x.context.S.screener='B';},x=>{x.context.S.page='fulltext';}];
  for(const leave of leaves){
    const x=animationHarness({refreshFails:true});
    await x.run();assert.equal(x.calls.progress,1);assert.equal(x.waiting(),1);
    leave(x);x.later(30000);await x.catchUp();assert.equal(x.calls.progress,1,'no request for a page the reader is no longer on');
  }
});

test('clearing a screen animation invalidates the old callback and cannot clear a newer animation',async()=>{
  const x=animationHarness();x.context.clearScreenAnimation();assert.equal(x.classes.has('out'),false);assert.equal(x.context.screenSaving,null);
  x.classes.add('out');await x.run();assert.equal(x.calls.advance,0);assert.equal(x.classes.has('out'),true);
  assert.equal(x.calls.progress,1,'the decision was saved: its queue refresh is not dropped with the animation');
});

test('after a full-text save the next document is shown first, then the save, then the queue is refreshed; a failed step still saves and refreshes',async()=>{
  for(const failing of [false,true]){
    const order=[],controls={canSave:()=>true,error:error=>order.push('error:'+error.message),markDecisionClean(){},activeItem:()=>({}),updateProgress:stage=>{order.push('refresh:'+stage);return Promise.resolve();}};
    const context={S:{task:{task_id:'task'},taskVersion:1,screener:'A',fulltextLoadedTask:'task',ftQueue:[{zotero_key:'A',title:'Study A'},{zotero_key:'B',title:'Study B'}],ftIdx:0,ftDec:{},ftDecisionRows:{},ftUndoSaved:null},
      window:{WorkspaceUndo:{beginSave(){},endSave(){},isBusy:()=>false,sync(){},refresh(){}},WorkflowControls:controls,addEventListener(){}},
      WorkflowControls:controls,document:{addEventListener(){}},
      taskApi:()=>'/task',scrQ:()=>'',api:async()=>{order.push('save');return {progress:{total:2,screened:1}};},
      renderFtDoc:()=>{order.push('document');if(failing)throw Error('synthetic');},openFtPdf:()=>{order.push('pdf');},fulltextCaption:()=> 'caption',
      T:value=>value,toast:()=>{},DEC_KEY:{include:'inc'},$:()=>({style:{}})};
    context.curFt=()=>context.S.ftQueue[context.S.ftIdx];
    vm.createContext(context);
    vm.runInContext(between('/* 「暂时跳过」回话之后就地改页面','/* 保存后刷新队列'),context);
    vm.runInContext('saveInBackground = true',context);   // the server's switch is on: the page reads it when it enters the app
    vm.runInContext(between('const queueRefreshHeld', 'async function screenDecide('),context);
    vm.runInContext(between('async function fullDecide(', "\n\$('#ftReason').addEventListener"),context);
    await context.fullDecide('include');
    // The next document is asked for before the save is even sent; the queue is refreshed once the save is answered.
    assert.deepEqual(order.slice(0,3),failing?['document','error:synthetic','save']:['document','pdf','save'],order);
    await context.window.RFSaveQueue.idle();
    assert.deepEqual(order,failing?['document','error:synthetic','save','refresh:fulltext']:['document','pdf','save','refresh:fulltext'],order);
    assert.equal(context.S.ftIdx,1,'the next document of the queue is selected');
    assert.equal(await context.window.RFSaveQueue.pending(),false,'nothing is left to save');
  }
});

test('a full-text queue refresh that failed is not repeated by the next saves for half a minute',async()=>{
  let clock=1700000000000;const order=[],later=[];
  const controls={canSave:()=>true,error:error=>order.push('error:'+error.message),markDecisionClean(){},activeItem:()=>({}),updateProgress:stage=>{order.push('refresh:'+stage);return Promise.reject(Error('refresh failed'));}};
  const context={S:{task:{task_id:'task'},taskVersion:1,screener:'A',fulltextLoadedTask:'task',page:'fulltext',ftQueue:[{zotero_key:'A',title:'Study A'},{zotero_key:'B',title:'Study B'},{zotero_key:'C',title:'Study C'}],ftIdx:0,ftDec:{},ftDecisionRows:{},ftUndoSaved:null},
    window:{WorkspaceUndo:{beginSave(){},endSave(){},isBusy:()=>false,sync(){},refresh(){}},WorkflowControls:controls,addEventListener(){}},
    WorkflowControls:controls,document:{addEventListener(){}},
    taskApi:()=>'/task',scrQ:()=>'',api:async()=>{order.push('save');return {progress:{total:3,screened:1}};},
    renderFtDoc:()=>{order.push('document');},openFtPdf:()=>{order.push('pdf');},fulltextCaption:()=> 'caption',
    T:value=>value,toast:()=>{},DEC_KEY:{include:'inc'},$:()=>({style:{}}),Date:{now:()=>clock},setTimeout:fn=>later.push(fn),clearTimeout(){}};
  context.curFt=()=>context.S.ftQueue[context.S.ftIdx];
  vm.createContext(context);
    vm.runInContext(between('/* 「暂时跳过」回话之后就地改页面','/* 保存后刷新队列'),context);
    vm.runInContext('saveInBackground = true',context);   // the server's switch is on: the page reads it when it enters the app
    vm.runInContext(between('const queueRefreshHeld', 'async function screenDecide('),context);
    vm.runInContext(between('async function fullDecide(', "\n\$('#ftReason').addEventListener"),context);
    await context.fullDecide('include');
    await context.window.RFSaveQueue.idle();
    assert.deepEqual(order.slice(-2),['refresh:fulltext','error:refresh failed']);
  assert.equal(later.length,1,'one catch-up is set for when the half minute is over');
  order.length=0;
  await context.fullDecide('include');
  await context.window.RFSaveQueue.idle();
  assert.deepEqual(order,['document','pdf','save'],'not again within thirty seconds');
  order.length=0;clock+=29999;
  await context.fullDecide('include');
  await context.window.RFSaveQueue.idle();
  assert.deepEqual(order,['document','save'],'still not one moment before thirty seconds');
  order.length=0;clock+=1;
  await context.fullDecide('include');
  await context.window.RFSaveQueue.idle();
  // Clicked right after the one before: that is a run, and the read behind the scope line waits for the pause.
  assert.deepEqual(order,['document','save']);
  clock+=2300;later.pop()();await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(order,['document','save','refresh:fulltext','error:refresh failed']);   // the last document: no next one to open
});

test('workspace positions isolate account, task, screener, source, order and coding context',()=>{
  let source='personal',order='import',coding='personal';
  const view={scrollTop:120},abstract={scrollTop:35};
  const context={workspacePositions:new Map(),S:{user:{username:'user'},task:{task_id:'task'},screener:'A',page:'screen',articles:[{zotero_key:'paper'}],scrIdx:0},
    window:{WorkflowControls:{selectedSource:()=>source,order:()=>order},WorkflowEvidence:{context:()=>coding}},document:{activeElement:null,getElementById:()=>null},$ :selector=>selector==='.view'?view:abstract};
  vm.createContext(context);vm.runInContext(between('function workspacePositionKey(', 'async function go('),context);
  const original=context.workspacePositionKey();context.rememberWorkspacePosition();view.scrollTop=0;abstract.scrollTop=0;context.restoreWorkspacePosition('screen');assert.equal(view.scrollTop,120);assert.equal(abstract.scrollTop,35);
  source='canonical';assert.notEqual(context.workspacePositionKey(),original);view.scrollTop=9;context.restoreWorkspacePosition('screen');assert.equal(view.scrollTop,9);
  source='personal';order='ai';assert.notEqual(context.workspacePositionKey(),original);order='import';context.S.screener='B';assert.notEqual(context.workspacePositionKey(),original);
  context.S.screener='A';context.S.task.task_id='other';assert.notEqual(context.workspacePositionKey(),original);context.S.task.task_id='task';context.S.user.username='other';assert.notEqual(context.workspacePositionKey(),original);
  const personal=context.workspacePositionKey('bench');coding='coding_submission_evidence';assert.notEqual(context.workspacePositionKey('bench'),personal);
});

test('toast container remains transparent to pointers while actionable toast contents receive clicks',()=>{
  assert.match(html,/#toasts\{[^}]*pointer-events:none/);
  assert.match(html,/\.toast\{[^}]*pointer-events:auto/);
});

test('fulltext and coding loaders use the target source memory, then prefer live position only within the same source',async()=>{
  for(const kind of ['fulltext','bench']) {
    const queue=[{zotero_key:'first'},{zotero_key:'old-source-current'},{zotero_key:'target-source-memory'}];
    const S={task:{task_id:'task'},taskVersion:1,screener:'A',ftQueue:[queue[1]],ftIdx:0,fulltextLoadedTask:'task',fulltextPositionScope:'old-source',cbQueue:[queue[1]],cbIdx:0,codingPositionScope:'old-source'};
    const control={renderAllowed:()=>true,queue:async()=>({queue})},evidence={queue:async()=>({queue}),context:()=> 'personal'};
    const context={S,window:{WorkflowControls:control},WorkflowControls:control,WorkflowEvidence:evidence,fulltextLoadVersion:0,benchLoadVersion:0,benchRenderVersion:0,
      workspacePositionKey:()=> 'target-source',workspacePositions:new Map([['target-source',{key:'target-source-memory'}]]),$ :()=>({style:{},append(){},replaceChildren(){}}),
      api:async()=>({decisions:[]}),taskApi:()=>'/api/tasks/task',scrQ:()=>'',refreshProgress:async()=>{},renderFtDoc:async()=>{},openFtPdf:async()=>{},loadDims:async()=>{},renderBench:async()=>{},applyCodingProgress(){},toast(){},T:value=>value};
    vm.createContext(context);
    context.curFt=()=>S.ftQueue[S.ftIdx];
    context.ftRenderVersion=0;
    context.setPdfPane=(_node,state,message)=>{if(state==='queue-error')assert.fail(message);};
    const source=kind==='fulltext'?between('async function loadFulltext(', '\nS.ftDec = {};'):between('async function loadBench()', 'let benchRenderVersion =');
    vm.runInContext(source,context);
    const load=kind==='fulltext'?context.loadFulltext:context.loadBench;
    const index=kind==='fulltext'?'ftIdx':'cbIdx';
    await load();assert.equal(S[index],2,kind+' must not restore the previous source current item');
    S[index]=0;await load();assert.equal(S[index],0,kind+' keeps latest position during a same-source reload');
  }
});

test('recovery commands quote the entered username as a literal on every desktop platform',()=>{
  const nodes=Object.fromEntries(['authResetUser','authResetSteps','authResetCommand','authResetCopy','authResetCopyStatus'].map(id=>['#'+id,{value:"synthetic'$(echo inert)"}]));
  const context={$:id=>nodes[id],navigator:{userAgentData:{platform:'Windows'}},T:value=>value};
  vm.createContext(context);vm.runInContext(between('function updateResetCommand()',"$('#authResetUser').addEventListener"),context);
  context.updateResetCommand();assert.ok(nodes['#authResetCommand'].textContent.endsWith("'synthetic''$(echo inert)'"));
  for(const platform of ['Linux','macOS']){context.navigator.userAgentData.platform=platform;context.updateResetCommand();assert.ok(nodes['#authResetCommand'].textContent.endsWith("'synthetic'\"'\"'$(echo inert)'"));}
  nodes['#authResetUser'].value='';context.updateResetCommand();assert.equal(nodes['#authResetCommand'].textContent,'');assert.equal(nodes['#authResetCopy'].disabled,true);
});

test('remembered-session loading preserves the submit label element needed by logout and reset mode',async()=>{
  const start=html.lastIndexOf('AUTH_TOKEN = restoreToken();');
  const branch=between('if (AUTH_TOKEN) {','/* r8 W5',start);
  for(const fail of [false,true]){
    let labelAttached=true;
    const label={textContent:'登录'},form={setAttribute(){},removeAttribute(){}},error={textContent:''};
    const button={};Object.defineProperty(button,'textContent',{get:()=>label.textContent,set:value=>{labelAttached=false;label.textContent=value;}});
    const nodes={'#authForm':form,'#authSubmit':button,'#submitText':label,'#authErr':error};
    const context={AUTH_TOKEN:'synthetic-token',T:value=>value,$:selector=>selector==='#submitText'&&!labelAttached?null:nodes[selector],clearAuthMessage:()=>error.textContent='',enterApp:async()=>{if(fail)throw {status:401};}};
    vm.createContext(context);await vm.runInContext('(async()=>{'+branch+'})()',context);
    assert.equal(labelAttached,true,'setting button.textContent destroys the nested submit label and icon');
    assert.equal(label.textContent,'登录');assert.equal(form.inert,false);
  }
});

test('remember-me explanation shares the credentials fieldset and is visible only in login mode',()=>{
  const credentials=between('<fieldset class="auth-fields" id="authCredentials"','</fieldset>');
  assert.ok(credentials.includes('id="authRememberNote"'),'the login explanation must not live in the hidden reset fieldset');
  const nodes=new Map();
  const context={T:value=>value,runtimeMode:'desktop',authMode:'login',clearAuthMessage(){},updateResetCommand(){},setPasswordVisibility(){},
    $:selector=>{if(!nodes.has(selector))nodes.set(selector,{dataset:{},value:'',type:'password'});return nodes.get(selector);}};
  vm.createContext(context);vm.runInContext(between('function setAuthMode(', 'function updateResetCommand()'),context);
  for(const mode of ['login','reset','register','login']){
    context.setAuthMode(mode);
    const visible=!nodes.get('#authRememberNote').hidden&&!nodes.get('#authCredentials').hidden;
    assert.equal(visible,mode==='login',mode+' must show only its own explanation');
  }
});
