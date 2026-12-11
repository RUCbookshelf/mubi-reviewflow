'use strict';
const test=require('node:test'), assert=require('node:assert/strict'), fs=require('node:fs'), vm=require('node:vm'), path=require('node:path');
const source=fs.readFileSync(path.resolve(__dirname,'../../custom_frontend/workflow_controls.js'),'utf8');
function between(a,b){const start=source.indexOf(a),end=source.indexOf(b,start);assert.ok(start>=0&&end>start);return source.slice(start,end);}
const queueSource=between('  W.queue=async(stage,','  W.item=async(stage,key)=>{');
const updateSource=between('  W.updateProgress=async stage=>{','  W.decorateStage=stage=>{');
function deferred(){let resolve,reject;const promise=new Promise((r,j)=>{resolve=r;reject=j;});return {promise,resolve,reject};}
function fixture(){
  const calls=[], skips=[], hosts={};
  function tools(stage){return hosts[stage]||(hosts[stage]={progress:{textContent:''},readonly:{textContent:''},select:{options:[],replaceChildren(x){this.options=[x];},append(x){this.options.push(x);}},querySelector(s){return s==='select'?this.select:s==='.wf-scope-progress'?this.progress:this.readonly;}});}
  const W={renderAllowed:()=>true,clearRecovery(){},errorText:e=>e.message},S={task:{task_id:'A'}};
  const c={W,S,scope:()=>S.task.task_id+'|user',selected:{screen:'',fulltext:'',coding:''},order:'import',tickets:{screen:0,fulltext:0,coding:0},progressTickets:{screen:0,fulltext:0,coding:0},progressApplied:{screen:0,fulltext:0,coding:0},mode:'personal',
    settings:{version:1,sources:[]},autoReload:true,pendingStages:new Set(),pendingPolicyRefresh:false,queues:{},items:{},readOnlyKeys:{},URLSearchParams,
    tools,queueIndicator:(host,selector)=>host.querySelector(selector),queueSelect:(stage,host)=>host.select,taskApi:()=>'/task/'+S.task.task_id,T:(s,a,b)=>a===undefined?s:`${s.startsWith('Evidence')?'Evidence ':'Scope '}${a}/${b}`,
    n:(tag,text,attrs)=>({value:attrs?.value||''}),el:()=>({}),showSkipPending:(stage,host,result)=>skips.push([stage,result.pending]),
    api:()=>{const d=deferred();calls.push(d);return d.promise;}};
  c.progressModeCurrent=(stage,evidenceOnly)=>stage!=='coding'||(c.mode==='evidence')===evidenceOnly;
  vm.createContext(c);vm.runInContext(queueSource+updateSource,c);
  return {c,W,S,calls,skips,hosts};
}
const result=(completed,pending=0)=>({policy_version:1,allowed_sources:[],scope_progress:{completed,total:3},pending});
test('out-of-order progress responses preserve the newest count and skip hint for each stage',async()=>{
  for(const stage of ['screen','fulltext','coding']){
    const f=fixture(),old=f.W.updateProgress(stage),fresh=f.W.updateProgress(stage);
    f.calls[1].resolve(result(2,1));await fresh;f.calls[0].resolve(result(1,2));await old;
    assert.equal(f.hosts[stage].progress.textContent,'Scope 2/3');assert.deepEqual(f.skips,[[stage,1]]);
  }
});
test('newer queue load prevents a prior progress update from overwriting its count',async()=>{
  const f=fixture(),old=f.W.updateProgress('screen'),fresh=f.W.queue('screen');
  f.calls[1].resolve(result(2,1));await fresh;f.calls[0].resolve(result(1,2));await old;
  assert.equal(f.hosts.screen.progress.textContent,'Scope 2/3');assert.deepEqual(f.skips,[['screen',1]]);
});
test('newer progress update is not overwritten by a prior queue response',async()=>{
  const f=fixture(),old=f.W.queue('screen'),fresh=f.W.updateProgress('screen');
  f.calls[1].resolve(result(2,1));await fresh;f.calls[0].resolve(result(1,2));await old;
  assert.equal(f.hosts.screen.progress.textContent,'Scope 2/3');assert.deepEqual(f.skips,[['screen',1]]);
});
test('different stages do not invalidate each other',async()=>{
  const f=fixture(),a=f.W.updateProgress('screen'),b=f.W.updateProgress('fulltext');
  f.calls[1].resolve(result(2));await b;f.calls[0].resolve(result(1));await a;
  assert.equal(f.hosts.screen.progress.textContent,'Scope 1/3');assert.equal(f.hosts.fulltext.progress.textContent,'Scope 2/3');
});
test('failed newer refresh allows the successful queue response to finish loading',async()=>{
  const f=fixture(),queue=f.W.queue('screen'),newer=f.W.updateProgress('screen');
  f.calls[1].reject(Error('offline'));await assert.rejects(newer,/offline/);
  f.calls[0].resolve(result(1,2));await queue;
  assert.equal(f.hosts.screen.progress.textContent,'Scope 1/3');assert.deepEqual(f.skips,[['screen',2]]);
});
test('queue resuming after policy refresh does not replace a newer success with Loading',async()=>{
  const f=fixture(),refresh=deferred();f.c.autoReload=false;f.W.refresh=()=>refresh.promise;
  const queue=f.W.queue('screen'),newer=f.W.updateProgress('screen');
  f.calls[0].resolve(result(2,1));await newer;assert.equal(f.hosts.screen.progress.textContent,'Scope 2/3');
  refresh.resolve();await Promise.resolve();await Promise.resolve();
  assert.equal(f.hosts.screen.progress.textContent,'Scope 2/3');
  f.calls[1].resolve(result(1,2));await queue;assert.equal(f.hosts.screen.progress.textContent,'Scope 2/3');
});
test('source change prevents an old source response from updating progress',async()=>{
  const f=fixture(),old=f.W.updateProgress('screen');f.c.selected.screen='other';
  f.calls[0].resolve(result(1));await old;
  assert.equal(f.hosts.screen,undefined);
});
test('source change while queue waits for settings does not issue an obsolete queue',async()=>{
  const f=fixture(),refresh=deferred();f.c.autoReload=false;f.W.refresh=()=>refresh.promise;
  const queue=f.W.queue('screen');f.c.selected.screen='other';refresh.resolve();
  await assert.rejects(queue,/task changed/);assert.equal(f.calls.length,0);
});
test('evidence queue retains its label when personal progress returns late',async()=>{
  const f=fixture(),old=f.W.updateProgress('coding');f.c.mode='evidence';
  const queue=f.W.queue('coding',{evidenceOnly:true,url:'/evidence'});
  f.calls[1].resolve(result(2));await queue;f.calls[0].resolve(result(1));await old;
  assert.equal(f.hosts.coding.progress.textContent,'Evidence 2/3');
});
test('the progress refresh asks for the counts of the queue only and shows them without the queue',async()=>{
  const f=fixture(),urls=[];f.c.api=url=>{urls.push(url);return Promise.resolve({scope_progress:{completed:2,total:3},pending:0,skipped_pending:0});};
  await f.W.updateProgress('screen');f.c.selected.fulltext='src';await f.W.updateProgress('fulltext');
  const asked=urls.map(url=>Object.fromEntries(new URL(url,'http://localhost').searchParams));
  assert.deepEqual(asked,[{order:'import',view:'counts'},{source_id:'src',order:'import',view:'counts'}]);
  assert.equal(f.hosts.screen.progress.textContent,'Scope 2/3');assert.equal(f.hosts.fulltext.progress.textContent,'Scope 2/3');
});
