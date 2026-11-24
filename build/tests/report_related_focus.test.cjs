'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const source=fs.readFileSync(path.resolve(__dirname,'../../custom_frontend/report_evidence.js'),'utf8');
const start=source.indexOf('   const opener=document.activeElement;'),end=source.indexOf('   m.expectedRevision=server.revision;',start);
assert.ok(start>=0&&end>start,'focus handling inside openRelated is present');
const guard=source.slice(start,end);
function fixture(){
 const body={},state={task:{task_id:'A'},taskVersion:1,screener:'a',page:'fulltext'},summary={isConnected:true,visible:true,inert:false,focused:false,
   getClientRects(){return this.visible?[{}]:[]},closest(){return this.inert?{}:null},focus(){this.focused=true}};
 const menu={open:true,querySelector:()=>summary},opener={id:'mp-full-link',isConnected:true,visible:false,closest:()=>menu,getClientRects(){return this.visible?[{}]:[]}};
 let onClose=null,modal=false;const document={activeElement:opener,body};
 const c={document,context:()=>state,m:{d:{addEventListener:(type,fn)=>{assert.equal(type,'close');onClose=fn}}},window:{RFModalActive:()=>modal},getComputedStyle:()=>({visibility:'visible'})};
 vm.runInNewContext(guard,c);menu.open=false;document.activeElement=body;
 return {state,summary,menu,opener,document,close:()=>onClose?.(),setModal:v=>{modal=v},c};
}
test('closed desktop full-text menu restores focus to its visible summary',()=>{
 const f=fixture();f.close();assert.equal(f.summary.focused,true);assert.equal(f.menu.open,false);
});
test('focus is not stolen after a context, visibility or modal change',()=>{
 for(const change of [
  f=>f.state.task.task_id='B',f=>f.state.taskVersion++,f=>f.state.screener='b',f=>f.state.page='screen',
  f=>f.menu.open=true,f=>f.opener.isConnected=false,f=>f.opener.visible=true,f=>f.summary.isConnected=false,
  f=>f.summary.visible=false,f=>f.summary.inert=true,f=>f.document.activeElement={},f=>f.setModal(true),
  f=>f.c.getComputedStyle=()=>({visibility:'hidden'})
 ]){const f=fixture();change(f);f.close();assert.equal(f.summary.focused,false);}
});
test('other openers and the mobile report button do not install the fallback',()=>{
 for(const type of ['other','mobile']){
  const body={},opener={id:type==='other'?'other':'mp-full-link',closest:()=>null};let handlers=0;
  vm.runInNewContext(guard,{document:{activeElement:opener,body},context:()=>({task:{task_id:'A'},taskVersion:1,screener:'a'}),m:{d:{addEventListener(){handlers++}}}});
  assert.equal(handlers,0);
 }
});
