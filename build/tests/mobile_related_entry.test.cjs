'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.resolve(__dirname,'../../custom_frontend/mobile-app-layout.js'),'utf8');
function section(start,end){const a=source.indexOf(start),b=source.indexOf(end,a);assert.ok(a>=0&&b>a);return source.slice(a,b);}
class Node {
  constructor(name){this.name=name;this.children=[];this.parentNode=null;this.isConnected=true;this.hidden=false;this.disabled=false;}
  insertBefore(node,before){if(node.parentNode){const i=node.parentNode.children.indexOf(node);if(i>=0)node.parentNode.children.splice(i,1);}const i=before?this.children.indexOf(before):-1;this.children.splice(i<0?this.children.length:i,0,node);node.parentNode=this;}
  append(node){this.insertBefore(node,null);}
  before(node){this.parentNode.insertBefore(node,this);}
  replaceWith(node){this.parentNode.insertBefore(node,this);this.remove();}
  remove(){if(this.parentNode){const i=this.parentNode.children.indexOf(this);if(i>=0)this.parentNode.children.splice(i,1);}this.parentNode=null;this.isConnected=false;}
}
function fixture(stage) {
  const original=new Node('original'),sheet=new Node('sheet'),button=new Node('report'),contextHost=new Node('page');
  original.append(button);const dummy={disabled:false};const id=stage==='screen'?'#mp-screen-link':'#mp-full-link';let available=true;
  const q=(selector,host)=>selector===':scope>dialog.rf-mobile-sheet'?sheet:selector===id?(available?button:null):
    ['.rfma-source-entry','.rfma-undo-entry','.rfma-comments-entry','.rfma-training-entry','.rfma-note-entry'].includes(selector)?dummy:null;
  const context={page:()=>contextHost,q,qa:()=>[],moves:new Map(),attrs:new Map(),added:new Set(),
    document:Object.assign(new EventTarget(),{createComment:()=>new Node('anchor'),body:{classList:{remove(){}}}}),
    dismissSource(){},more:null,active:true,
    text:()=>'',tr:s=>s,attr(){},node(){throw Error('unexpected node')},button(){throw Error('unexpected button')},syncCoding(){}};
  vm.createContext(context);
  const move=section('  function move(', '  function icon(');
  const configure=section('  function configureReader(', '  function syncCoding(');
  const restore=section('  function restore()', '  function compose()');
  vm.runInContext(move+'\n'+configure+'\n'+restore,context);
  return {context,original,sheet,button,setAvailable(value){available=value;}};
}
for (const stage of ['screen','fulltext']) {
  test(`${stage} keeps its original report button in the sheet and restores it`,()=>{
    const {context,original,sheet,button}=fixture(stage);
    button.disabled=true;button.hidden=true;const handler=()=>42;button.onclick=handler;
    context.configureReader(stage);context.configureReader(stage);
    assert.equal(button.parentNode,sheet);assert.equal(sheet.children.filter(n=>n===button).length,1);
    assert.equal(button.disabled,true);assert.equal(button.hidden,true);assert.equal(button.onclick,handler);
    context.restore();
    assert.equal(button.parentNode,original);assert.equal(original.children.filter(n=>n===button).length,1);
    assert.equal(button.disabled,true);assert.equal(button.hidden,true);assert.equal(button.onclick(),42);
  });
  test(`${stage} can adopt a report button added after the first compose`,()=>{
    const f=fixture(stage);f.setAvailable(false);f.context.configureReader(stage);
    assert.equal(f.button.parentNode,f.original);
    f.setAvailable(true);f.context.configureReader(stage);
    assert.equal(f.button.parentNode,f.sheet);
    f.context.restore();assert.equal(f.button.parentNode,f.original);
  });
}
