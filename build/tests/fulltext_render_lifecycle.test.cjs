'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const frontend = path.resolve(__dirname, '../../custom_frontend');
const html = fs.readFileSync(path.join(frontend, 'index.html'), 'utf8');
const controls = fs.readFileSync(path.join(frontend, 'workflow_controls.js'), 'utf8');
function between(source, start, end) {
  const from = source.indexOf(start), to = source.indexOf(end, from);
  assert.ok(from >= 0 && to > from, 'production function was found');
  return source.slice(from, to);
}
const renderSource = between(html, 'async function renderFtDoc() {', '\n/* ---------- pdf.js');
const itemSource = between(controls, '  W.item=async(stage,key)=>{', '  W.updateProgress=async stage=>{');
function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return {promise, resolve, reject};
}
function fixture() {
  const nodes = new Map(), calls = [], errors = [];
  function $(id) {
    if (id === '#ftLoadError') return errors.at(-1) || null;
    if (!nodes.has(id)) nodes.set(id, {textContent:'', className:'', disabled:false,
      after(node) { errors.push(node); }, append() {}});
    return nodes.get(id);
  }
  function el(tag, attrs, ...children) {
    return {tag, attrs, children, remove() { const i=errors.indexOf(this); if(i>=0) errors.splice(i,1); }};
  }
  const a = {zotero_key:'A', title:'Article A'}, b = {zotero_key:'B', title:'Article B'};
  const W = {renderAllowed:()=>true, decorateStage:()=>{ $('#ftInc').disabled=false; }, markDecisionClean(){}};
  const c = {W, WorkflowControls:W, window:{WorkflowControls:W, WorkspaceUndo:{restoreReason(){}}, RFRetraction:{mountBadge(){}}},
    S:{task:{task_id:'T'},taskVersion:1,screener:'alice',ftQueue:[a,b],ftIdx:0,ftDec:{}},
    scope:()=>c.S.task.task_id+'|'+c.S.screener, tickets:{fulltext:0}, items:{}, readOnlyKeys:{},
    api:url=>{const d=deferred(); calls.push({url,...d}); return d.promise;}, taskApi:()=>'/api/tasks/'+c.S.task.task_id,
    $, el, T:x=>x, reasonSlideStart:new WeakMap(), syncScreeningNoticeElement(){}, DEC_LABEL:{}, DEC_KEY:{}, ftRenderVersion:0,
    curFt(){return c.S.ftQueue[c.S.ftIdx]||null;}};
  vm.createContext(c); vm.runInContext(itemSource+'\n'+renderSource,c);
  return {c, calls, errors, $, a, b};
}
test('late failure after A to B to A does not display an error on the successful current load', async()=>{
  const f=fixture(), old=f.c.renderFtDoc();
  f.c.S.ftIdx=1; const middle=f.c.renderFtDoc();
  f.c.S.ftIdx=0; const latest=f.c.renderFtDoc();
  f.calls[2].resolve({article:{title:'Current A'}}); await latest;
  f.calls[0].reject(new Error('old request failed')); await old;
  f.calls[1].resolve({article:{title:'Old B'}}); await middle;
  assert.equal(f.$('#ftDocTitle').textContent,'Current A');
  assert.equal(f.$('#ftInc').disabled,false);
  assert.equal(f.errors.length,0);
});
test('same article refresh suppresses the old error and old success', async()=>{
  for (const fail of [true,false]) {
    const f=fixture(), old=f.c.renderFtDoc(), latest=f.c.renderFtDoc();
    f.calls[1].resolve({article:{title:'Newest A'}}); await latest;
    if(fail) f.calls[0].reject(new Error('old failure')); else f.calls[0].resolve({article:{title:'Old A'}});
    await old;
    assert.equal(f.$('#ftDocTitle').textContent,'Newest A'); assert.equal(f.a.title,'Newest A');
    assert.equal(f.errors.length,0); assert.equal(f.$('#ftInc').disabled,false);
  }
});
test('current failure offers retry and the retry can load the article', async()=>{
  const f=fixture(), load=f.c.renderFtDoc();
  f.calls[0].reject(new Error('current failure')); await load;
  assert.equal(f.errors.length,1); assert.match(f.errors[0].children[0].attrs.text,/current failure/);
  assert.equal(f.$('#ftInc').disabled,true);
  const retry=f.errors[0].children[1].attrs.onclick();
  f.calls[1].resolve({article:{title:'Retried A'}}); await retry;
  assert.equal(f.errors.length,0); assert.equal(f.$('#ftDocTitle').textContent,'Retried A');
  assert.equal(f.$('#ftInc').disabled,false);
});
test('task and screener changes suppress prior errors', async()=>{
  for(const change of [s=>{s.task={task_id:'U'};s.taskVersion++;},s=>{s.screener='bob';}]) {
    const f=fixture(), old=f.c.renderFtDoc(); change(f.c.S);
    f.calls[0].reject(new Error('old scope')); await old;
    assert.equal(f.errors.length,0);
  }
});
test('a vetoed render does not cancel the valid in-flight render', async()=>{
  const f=fixture(), inFlight=f.c.renderFtDoc();
  f.c.W.renderAllowed=()=>false;
  await f.c.renderFtDoc();
  assert.equal(f.calls.length,1);
  f.c.W.renderAllowed=()=>true;
  f.calls[0].resolve({article:{title:'Valid A'}}); await inFlight;
  assert.equal(f.$('#ftDocTitle').textContent,'Valid A');
  assert.equal(f.$('#ftInc').disabled,false);
});
