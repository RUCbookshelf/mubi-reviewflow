'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const html=fs.readFileSync('custom_frontend/index.html','utf8');
const code=html.slice(html.indexOf('async function refreshALRank()'),html.indexOf('async function applyAIOrder('));
function fixture(){
 const c={S:{task:{task_id:'T'},screener:'A',decisions:{},al:{mode:'ai',available:true,minLabeled:5,reorderInterval:20,pendingKeys:new Set(),rankedDecisions:new Map(),rankRetryAfter:0}},alRankVersion:0,screenRequestVersion:1,WorkflowControls:{renderAllowed:()=>true},window:{WorkflowControls:true},taskApi:()=>'/task',scrQ:()=>'?screener=A',T:s=>s,toast:()=>{},renderALChrome:()=>{},applies:0,ranks:0,keepCurrent:[],Date,Map,Set};
 c.applyAIOrder=async options=>{c.applies++;c.keepCurrent.push(!!(options&&options.keepCurrent));};c.api=async()=>{c.ranks++;return {available:true,n_labeled:20,min_labeled:5,reorder_interval:20,order:[]};};vm.createContext(c);vm.runInContext(code,c);return c;
}
test('20 distinct changed decisions cause one ranking; each intermediate step keeps queue usable',async()=>{const c=fixture();for(let i=0;i<19;i++){c.S.decisions['K'+i]={decision:'include'};c.recordALDecision('K'+i,'include');await c.advanceALQueue();}assert.equal(c.ranks,0);assert.equal(c.applies,19);c.S.decisions.K19={decision:'exclude'};c.recordALDecision('K19','exclude');await c.advanceALQueue();assert.equal(c.ranks,1);assert.equal(c.S.al.pendingKeys.size,0);});
test('unchanged decisions and reverting to last ranked decision do not increase count',()=>{const c=fixture();c.S.al.rankedDecisions.set('K','include');c.recordALDecision('K','include');assert.equal(c.S.al.pendingKeys.size,0);c.recordALDecision('K','maybe');c.recordALDecision('K','maybe');assert.equal(c.S.al.pendingKeys.size,1);c.recordALDecision('K','include');assert.equal(c.S.al.pendingKeys.size,0);});
test('custom interval and initial training threshold are independent',async()=>{const c=fixture();c.S.al.reorderInterval=2;for(const k of ['A','B']){c.S.decisions[k]={decision:'include'};c.recordALDecision(k,'include');await c.advanceALQueue();}assert.equal(c.ranks,1);const b=fixture();b.S.al.available=false;for(let i=0;i<5;i++){b.S.decisions['K'+i]={decision:'include'};b.recordALDecision('K'+i,'include');await b.advanceALQueue();}assert.equal(b.ranks,1);});
test('failed rank retains saved decisions and pending count, with retry delay',async()=>{const c=fixture();c.S.al.reorderInterval=1;c.S.decisions.K={decision:'include'};c.recordALDecision('K','include');c.api=async()=>{c.ranks++;throw Error('offline');};await c.advanceALQueue();assert.equal(c.S.decisions.K.decision,'include');assert.equal(c.S.al.pendingKeys.size,1);assert.ok(c.S.al.rankRetryAfter>Date.now());await c.advanceALQueue();assert.equal(c.ranks,1);assert.equal(c.applies,2);});
/* The order is counted in the background (2.1.8): the answer that says "still counting" comes
   at once and carries the previous order; one request then waits for the new order. */
const stillCounting={available:true,pending:true,n_labeled:20,min_labeled:5,reorder_interval:20,order:[{zotero_key:'old',score:0.4}]};
const counted={available:true,n_labeled:21,min_labeled:5,reorder_interval:20,order:[{zotero_key:'new',score:0.9}]};
test('while the new order is being counted the page keeps the previous order and takes the new one when it comes',async()=>{
 const c=fixture();Object.assign(c,{AbortController:class{constructor(){this.signal={};}abort(){}},$:()=>({classList:{contains:()=>false}})});const asked=[];
 c.api=async(url,options)=>{c.ranks++;asked.push([url.split('?')[1],!!options?.signal]);return url.endsWith('wait=0')?stillCounting:counted;};
 await c.refreshALRank();
 assert.deepEqual(asked.map(([query,waiting])=>[query,waiting].join()),['screener=A&wait=0,false','screener=A&wait=1,true']);
 assert.deepEqual([c.S.al.pending,c.S.al.available,c.S.al.orderKeys.join()].join(),'true,true,old');
 await new Promise(resolve=>setTimeout(resolve,0));
 assert.deepEqual([c.S.al.pending,c.S.al.available,c.S.al.orderKeys.join()].join(),'false,true,new');
 assert.equal(c.keepCurrent.join(),'false,true');
});
test('a superseded wait is cancelled so one request waits at a time, and giving up cancels the one still out',async()=>{
 const c=fixture();const signals=[];
 Object.assign(c,{AbortController:class{constructor(){this.signal={aborted:false};}abort(){this.signal.aborted=true;}},$:()=>({classList:{contains:()=>false}})});
 c.api=(url,options)=>{c.ranks++;if(url.endsWith('wait=0'))return Promise.resolve(stillCounting);signals.push(options.signal);return new Promise(()=>{});};
 await c.refreshALRank();assert.equal(signals.length,1);
 await c.refreshALRank();assert.deepEqual(signals.map(signal=>signal.aborted),[true,false]);
 c.stopALRankWait();assert.deepEqual(signals.map(signal=>signal.aborted),[true,true]);
});
test('while the page keeps waiting for the new order the "updating the ranking" line is not taken down and put up again',async()=>{
 const c=fixture();let up=0,down=0;c.window.RFScreenReason={ranking:on=>{if(!on)return null;up++;return()=>{down++;};}};c.setTimeout=setTimeout;
 Object.assign(c,{AbortController:class{constructor(){this.signal={};}abort(){}},$:()=>({classList:{contains:()=>false}})});
 c.api=async url=>{c.ranks++;return c.ranks<3?stillCounting:counted;};    // 两回回答还在算，第三回算好了
 await c.refreshALRank();
 for(let round=0;round<40&&c.S.al.pending;round++)await new Promise(resolve=>setTimeout(resolve,100));
 assert.deepEqual([c.S.al.pending,c.S.al.orderKeys.join(),c.ranks].join(),'false,new,3');
 /* 挂过两次：请求发出前那一次（回答到了就撤）和开始等的那一次；接着等不再撤了重挂（重挂是三次）。 */
 assert.deepEqual([up,down].join(),'2,2');
});
test('the page tells the server which answer it has when it waits again, and stops once the newest order has arrived',async()=>{
 const c=fixture();const asked=[];let answers=0;
 Object.assign(c,{AbortController:class{constructor(){this.signal={};}abort(){}},$:()=>({classList:{contains:()=>false}})});
 c.api=async url=>{c.ranks++;asked.push(url.split('?')[1]);answers++;return answers===1?{...stillCounting,sequence:3}:answers===2?{...stillCounting,sequence:4}:counted;};c.setTimeout=setTimeout;
 await c.refreshALRank();
 for(let round=0;round<40&&c.S.al.pending;round++)await new Promise(resolve=>setTimeout(resolve,100));
 assert.deepEqual(asked,['screener=A&wait=0','screener=A&wait=1&seen=3','screener=A&wait=1&seen=4']);
 assert.deepEqual([c.S.al.pending,c.S.al.sequence,c.S.al.orderKeys.join()],[false,null,'new']);
});
test('evidence labels cover the existing ten languages',()=>{const rows=[],c={window:{},RFLang:{register:r=>rows.push(...r)}};vm.runInNewContext(fs.readFileSync('custom_frontend/report_evidence_locale.js','utf8'),c);assert.ok(rows.length>70);for(const row of rows){assert.equal(row.length,10);for(const text of row)assert.ok(text.trim());}});
