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
/* The initial fetch and the following long poll each hold a ticket. The reader
   keeps the same status element until the last ticket has been released. */
function trackRankingRow(c){
 const row={up:0,down:0,visibility:[],said:[]};
 let tickets=0;
 c.window.RFScreenReason={
  ranking(on){
   if(!on){
    if(tickets)row.visibility.push('hide');
    tickets=0;
    return null;
   }
   if(!tickets)row.visibility.push('show');
   tickets++;
   row.up++;
   return ()=>{
    row.down++;
    if(--tickets===0)row.visibility.push('hide');
   };
  },
  rankingText(text){if(tickets)row.said.push(text);}
 };
 return row;
}
test('while the page keeps waiting for the new order the "updating the ranking" line is not taken down and put up again',async()=>{
 const c=fixture(),row=trackRankingRow(c);c.setTimeout=setTimeout;
 Object.assign(c,{AbortController:class{constructor(){this.signal={};}abort(){}},$:()=>({classList:{contains:()=>false}})});
 c.api=async url=>{c.ranks++;return c.ranks<3?stillCounting:counted;};    // 两回回答还在算，第三回算好了
 await c.refreshALRank();
 for(let round=0;round<40&&c.S.al.pending;round++)await new Promise(resolve=>setTimeout(resolve,100));
 assert.deepEqual([c.S.al.pending,c.S.al.orderKeys.join(),c.ranks].join(),'false,new,3');
 /* 首次请求和后台等待各拿一张票，接力时提示条始终在原位。 */
 assert.deepEqual([row.up,row.down].join(),'2,2');
 assert.deepEqual(row.visibility,['show','hide']);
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
/* A cluster order of many records comes in parts. While only the front is there the line above
   the card says that the rest still follows the import order; it says "updating" again when a
   newer order starts being counted, and its words change without the line being put up again. */
test('while only the front of a cluster order is there the line above the card says so',async()=>{
 const c=fixture(),row=trackRankingRow(c),said=row.said;c.setTimeout=setTimeout;

 Object.assign(c,{AbortController:class{constructor(){this.signal={};}abort(){}},$:()=>({classList:{contains:()=>false}})});
 const front={available:true,pending:true,complete:false,sequence:1,n_labeled:20,min_labeled:5,reorder_interval:20,order:[{zotero_key:'front',score:null}]};
 const whole={available:true,complete:true,n_labeled:20,min_labeled:5,reorder_interval:20,order:[{zotero_key:'whole',score:null}]};
 let answers=0;c.api=async url=>{c.ranks++;if(url.endsWith('wait=0'))return stillCounting;answers++;return answers<3?front:answers===3?{...stillCounting,sequence:2}:whole;};
 await c.refreshALRank();
 for(let round=0;round<40&&c.S.al.pending;round++)await new Promise(resolve=>setTimeout(resolve,100));
 assert.deepEqual([c.S.al.pending,c.S.al.orderComplete,c.S.al.orderKeys.join(),c.ranks].join(),'false,true,whole,5');
 const clusterLine='列表前部的文献已按主题排序，其余文献暂按导入顺序排列。';
 /* 挂上那回说「排序更新中…」；开始等的时候手上还是上一份（完整的）回答，再说一遍；前段到了、
    接着等的每回都说那句话；又要了新的一版（第三回等的回答是完整的上一份）说回「排序更新中…」，
    接着等的时候再说一遍；整份到了不改话（那条行接着就撤了）。 */
 assert.deepEqual(said,['排序更新中…','排序更新中…',clusterLine,clusterLine,clusterLine,clusterLine,'排序更新中…','排序更新中…']);
 assert.deepEqual([row.up,row.down].join(),'2,2');
 assert.deepEqual(row.visibility,['show','hide']);
 assert.equal(c.S.al.orderComplete,true);
});
test('evidence labels cover the existing ten languages',()=>{const rows=[],c={window:{},RFLang:{register:r=>rows.push(...r)}};vm.runInNewContext(fs.readFileSync('custom_frontend/report_evidence_locale.js','utf8'),c);assert.ok(rows.length>70);for(const row of rows){assert.equal(row.length,10);for(const text of row)assert.ok(text.trim());}});
