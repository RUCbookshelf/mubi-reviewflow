'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const html = fs.readFileSync(path.resolve(__dirname, '../../custom_frontend/index.html'), 'utf8');
const start = html.indexOf('let fulltextLoadVersion = 0;');
const end = html.indexOf('\nS.ftDec = {};', start);
assert.ok(start >= 0 && end > start);
function deferred() {
  let resolve;
  const promise = new Promise(r => { resolve = r; });
  return {promise, resolve};
}
function fixture(queue = [{zotero_key:'A'}, {zotero_key:'B'}]) {
  const rendering = deferred(), entered = deferred(), nodes = new Map(), opens = [];
  const S = {task:{task_id:'T1'}, taskVersion:1, screener:'alice', ftQueue:[], ftIdx:0};
  const W = {renderAllowed:()=>true, queue:async()=>({queue})};
  const c = {S, WorkflowControls:W, window:{WorkflowControls:W}, workspacePositions:new Map(),
    workspacePositionKey:()=>'', taskApi:()=>'/task/'+S.task.task_id, scrQ:()=>'',
    api:async()=>({decisions:[]}), refreshProgress:async()=>{}, T:x=>x, toast:e=>{throw Error(e);},
    el:()=>({}), go:()=>{}, opens, rendering, entered,
    $:id=>{if(!nodes.has(id)) nodes.set(id,{textContent:'', replaceChildren(){this.replaced=true;}});return nodes.get(id);},
    curFt:()=>S.ftQueue[S.ftIdx]||null,
    openFtPdf:async()=>{opens.push({task:S.task.task_id,key:S.ftQueue[S.ftIdx]?.zotero_key});}};
  vm.createContext(c);
  vm.runInContext('let ftRenderVersion=0; function renderFtDoc(){ftRenderVersion++; entered.resolve(); return rendering.promise;} function navigate(){ftRenderVersion++;}\n'+html.slice(start,end)+'\nthis.loadFulltext=loadFulltext; this.navigate=navigate;',c);
  return {c, S, opens, rendering, entered, nodes};
}
test('late render after task switch does not open the new task PDF', async()=>{
  const f=fixture(), load=f.c.loadFulltext(); await f.entered.promise;
  f.S.task={task_id:'T2'}; f.S.taskVersion++; f.S.ftQueue=[{zotero_key:'C'}]; f.S.ftIdx=0;
  f.rendering.resolve(); await load;
  assert.deepEqual(f.opens,[]);
});
test('late render after A to B to A navigation does not reopen the PDF', async()=>{
  const f=fixture(), load=f.c.loadFulltext(); await f.entered.promise;
  f.S.ftIdx=1; f.c.navigate(); f.S.ftIdx=0; f.c.navigate();
  f.rendering.resolve(); await load;
  assert.deepEqual(f.opens,[]);
});
test('current load opens its PDF once', async()=>{
  const f=fixture(), load=f.c.loadFulltext(); await f.entered.promise;
  f.rendering.resolve(); await load;
  assert.deepEqual(f.opens,[{task:'T1',key:'A'}]);
});
test('late empty queue does not replace the new task annotation list', async()=>{
  const f=fixture([]), load=f.c.loadFulltext(); await f.entered.promise;
  f.S.task={task_id:'T2'}; f.S.taskVersion++; f.S.ftQueue=[{zotero_key:'C'}];
  f.rendering.resolve(); await load;
  assert.deepEqual(f.opens,[]);
  assert.notEqual(f.nodes.get('#annList')?.replaced,true);
});
