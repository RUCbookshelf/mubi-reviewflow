'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../../custom_frontend/import_review_ai.js'),'utf8');
class Element extends EventTarget{
  get childNodes(){return this.children;}
  constructor(tag,text,attrs={}){super();this.tag=tag;this.textContent=text||'';this.attrs=attrs;this.children=[];this.disabled=!!attrs.disabled;this.open=false;this.value=attrs.value||'';this.checked=!!attrs.checked;}
  append(...nodes){this.children.push(...nodes);for(const node of nodes)node.parent=this;if(this.tag==='select'&&!this.value)this.value=this.children[0]?.value||'';}
  replaceChildren(...nodes){this.children=[];this.append(...nodes);}
  remove(){if(this.parent)this.parent.children=this.parent.children.filter(node=>node!==this);}
  close(){this.open=false;this.dispatchEvent(new Event('close'));}
  showModal(){this.open=true;}
  focus(){}
  querySelectorAll(){return this.controls||[];}
  setAttribute(key,value){this.attrs[key]=value;}
  removeAttribute(key){delete this.attrs[key];}
}
function scene(api){
  const node=(tag,text,attrs)=>new Element(tag,text,attrs);
  const context={window:{},AbortController,Event,Map,WeakMap,Set,Date,setInterval,clearInterval,
    el(tag,attrs,...children){const obj=node(tag,null,attrs);obj.append(...children);return obj;},
    ImportExportWorkspace:{node,literal:node,button:(text,click)=>Object.assign(node('button',text),{click})},
    WorkflowControls:{scope:()=> 'one-user-one-task',version:()=>4,acceptImportVersion(){},errorText:error=>error.messageKey||error.message},
    taskApi:()=>'/api/tasks/fixture',api,T:(key,...args)=>key.replace(/\{(\d+)\}/g,(_,i)=>args[i]),
    S:{page:'import'},document:{},console};
  const expose=`window.qa={toolbar,setBatchSwitch:window.ImportReviewAI.setBatchSwitch,rememberReview:typeof rememberReview==='function'?rememberReview:undefined,reviewDialog:typeof reviewDialog==='function'?reviewDialog:undefined,reset:window.ImportReviewAI.reset,request,badge,bulkCandidates,bulkPreview,settingsDialog,identity,selected,suggestions,conflicts,setSettings(value){settings=value;}};`;
  vm.runInNewContext(source.replace(/\}\)\(\);\s*$/,expose+'})();'),context);
  context.window.qa.setSettings({enabled:true,has_key:true,can_manage:true,version:1,sent_fields:[]});
  return context.window.qa;
}
test('cancel waiting aborts request, retains selection, and restores original disabled state',async()=>{
  let signal,applied=false,redraws=0;
  const qa=scene((url,options)=>new Promise((resolve,reject)=>{signal=options.signal;signal.addEventListener('abort',()=>reject(new DOMException('Aborted','AbortError')));}));
  const panel=new Element('dialog');panel.open=true;panel.controls=[new Element('input'),new Element('select','',{disabled:true})];
  const view={panel,content:new Element('div'),status:new Element('p'),actions:new Element('div'),close:()=>panel.close()};
  const generate=new Element('button'),item={batch_id:'batch',kind:'duplicate_group',item_id:'row'};qa.selected.set(qa.identity(item),item);
  const pending=qa.request(view,generate,[item],()=>applied=true,()=>redraws++,()=>{});
  assert.equal(panel.open,true);assert.equal(panel.controls[0].disabled,true);
  assert.match(view.status.textContent,/1/);assert.equal(view.actions.children[0].textContent,'取消等待');
  view.actions.children[0].click();await pending;
  assert.equal(signal.aborted,true);assert.equal(applied,false);assert.equal(qa.selected.size,1);
  assert.equal(panel.controls[0].disabled,false);assert.equal(panel.controls[1].disabled,true);assert.equal(redraws,1);
});
test('different suggestions remain visible without becoming bulk duplicate candidates',()=>{
  const qa=scene(async()=>({}));
  const item={review_id:'row',status:'pending',members:[{ref_id:'one'}],bulk_eligible:true};
  const ref={batch_id:'batch',kind:'duplicate_group',item_id:'row'};
  qa.suggestions.set(qa.identity(ref),{...ref,verdict:'different',confidence:.97,audit_id:1});
  const badge=qa.badge('batch',item);
  assert.ok(badge);assert.match(badge.textContent,/verdict.different/);assert.match(badge.textContent,/0.97/);
  assert.match(badge.attrs.class,/neutral/);assert.equal(qa.bulkCandidates('batch',[item]).length,0);
});
test('field-only suggestions cannot enter duplicate-only bulk actions',()=>{
  const qa=scene(async()=>({}));
  const item={review_id:'row',status:'pending',members:[{ref_id:'one'}],bulk_eligible:true};
  qa.conflicts.set('field',{fingerprint:JSON.stringify(item.members),row:{batch_id:'batch',item_id:'row',verdict:'same',confidence:.97,audit_id:1}});
  assert.equal(qa.bulkCandidates('batch',[item]).length,0);
  const ref={batch_id:'batch',kind:'duplicate_group',item_id:'row'};
  qa.suggestions.set(qa.identity(ref),{...ref,verdict:'same',confidence:.97,audit_id:2});
  const rows=qa.bulkCandidates('batch',[item]);assert.equal(rows.length,1);assert.equal(rows[0].duplicate.audit_id,2);
  assert.equal(Object.hasOwn(rows[0],'currentConflicts'),false);
});
test('settings version conflict refreshes and allows a retry with the new version',async()=>{
  const versions=[];let attempts=0,redraws=0;
  const qa=scene(async(url,opts)=>{
    if(!opts)return {enabled:true,has_key:true,can_manage:true,version:2,sent_fields:[]};
    versions.push(opts.body.expected_version);
    if(++attempts===1)throw Object.assign(new Error('Conflict'),{status:409,messageKey:'import_ai_assist.settings_version_conflict'});
    return {enabled:false,has_key:true,can_manage:true,version:3};
  });
  const host=new Element('div');qa.settingsDialog(host,()=>redraws++);
  const panel=host.children[0],button=panel.children[2].children[0];
  await button.click();assert.equal(button.disabled,false);assert.equal(button.textContent,'已刷新设置，重试更改');
  await button.click();assert.deepEqual(versions,[1,2]);assert.equal(panel.open,false);assert.ok(redraws>0);
});
test('bulk submission reports first 100 successes while second chunk is pending and preserves them on failure',async()=>{
  const requests=[];let failSecond;
  const qa=scene(async(url,options)=>{
    requests.push(options.body);
    if(requests.length===1)return {policy_version:5};
    return new Promise((resolve,reject)=>{failSecond=reject;});
  });
  const rows=Array.from({length:102},(_,index)=>({item:{review_id:String(index),members:[{ref_id:'r'+index,ref_type:'record',article:{title:'Same title',doi:'10.999/test'}}]},duplicate:{audit_id:index+1,verdict:'same',confidence:.97}}));
  const host=new Element('div');qa.bulkPreview(host,'batch',rows,()=>{},item=>item.members[0].ref_id);
  const panel=host.children[0],status=panel.children[1].children[1],submit=panel.children[2].children[0];
  const pending=submit.click();await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(requests.map(request=>request.actions.length),[100,2]);
  assert.deepEqual(requests.map(request=>request.expected_policy_version),[4,5]);
  assert.match(status.textContent,/100\/102/);assert.match(status.textContent,/2\/2/);
  assert.ok(requests.every(request=>request.actions.every(action=>!Object.hasOwn(action,'conflict_picks'))));
  failSecond(Object.assign(new Error('Ineligible'),{status:409,messageKey:'import_merge.bulk_ineligible',params:{reason:'doi_conflict'}}));await pending;
  assert.match(status.textContent,/importMerge\.ineligible\.doi_conflict/);assert.match(status.textContent,/100/);
  assert.equal(submit.disabled,true);assert.equal(panel.open,true);
});

function batchScene({count=3,canManage=true,fail=false,intercept}={}){
  const host=new Element('div'),requests=[],writes=[],opened=[];
  let refreshes=0;
  const items=Array.from({length:count},(_,i)=>({record_id:String(i),metadata:{
    before:{title:'Trial '+i,journal:''},incoming:{title:'Trial '+i,journal:'Journal '+i}
  }}));
  const qa=scene(async(url,options)=>{
    if(url.endsWith('/bulk-review')){
      writes.push(options.body);
      if(fail)throw Object.assign(new Error('Changed'),{status:409});
      return {policy_version:5};
    }
    requests.push(options.body.items);
    if(intercept)await intercept(options);
    return {read_only:true,suggestions:options.body.items.map(ref=>({
      ...ref,confidence:ref.item_id==='0'?.5:.95,verdict:'same',audit_id:1+Number(ref.item_id),warnings:[],
      batch_review:{eligible:true,operation:'fill',touches:['record:'+ref.item_id],fills:{journal:'Journal '+ref.item_id},
        action:{kind:'metadata',id:ref.item_id,ai_suggestion_id:String(1+Number(ref.item_id)),ai_preview_digest:'a'.repeat(64)}}
    }))};
  });
  qa.setSettings({enabled:true,has_key:true,batch_review:true,batch_profile:'c'.repeat(64),key_kind:'llm',model:'sample',max_items:2,sent_fields:['title','journal']});
  const open=()=>qa.reviewDialog({host,batchId:'batch',items,canManage,redraw(){},refresh(){refreshes++;},
    openReviewItem:item=>opened.push(item.record_id)});
  const all=node=>[node,...node.children.flatMap(all)];
  const find=(value,attribute='data-ai-step')=>all(host).find(item=>item.attrs[attribute]===value);
  open();
  return {host,items,requests,writes,opened,find,open,refreshes:()=>refreshes,reset:qa.reset};
}

test('each automatic request retains the profile the user saw, including after an interruption',async()=>{
  const sent=[];
  const ui=batchScene({count:5,intercept:async({body})=>{
    sent.push(body.batch_profile);
    if(sent.length===2)throw Object.assign(new Error('Profile changed'),{status:409});
  }});
  await ui.find('generate').click();
  assert.deepEqual(sent,['c'.repeat(64),'c'.repeat(64)]);
  assert.ok(ui.find('refresh'));
  assert.equal(ui.find('generate'),undefined);
  assert.equal(ui.writes.length,0);
});

test('the batch preview explains sending, billing and confirmation before the first request',()=>{
  const ui=batchScene();
  const lines=node=>[node.textContent,...node.children.flatMap(lines)];
  const copy=lines(ui.host).join('\n');
  assert.match(copy,/点击生成或继续后，系统按批次发送所选项目。/);
  assert.match(copy,/重试可能增加费用。取消后，已发送的请求仍可能计费。/);
  assert.match(copy,/勾选同类项并确认后才会保存。疑点需逐条处理。/);
  assert.doesNotMatch(copy,/disclosure\.(explicit_trigger|confirm_required)/);
  assert.match(copy,/disclosure\.never_sent/);
  assert.equal(ui.requests.length,0);
  assert.equal(ui.writes.length,0);
});

test('preview has no network effect until requested and never checks or applies a result by default',async()=>{
  const ui=batchScene();
  assert.equal(ui.requests.length,0);
  await ui.find('generate').click();
  assert.deepEqual(ui.requests.map(batch=>batch.length),[2,1]);
  assert.equal(ui.writes.length,0);
  assert.equal(ui.find('0','data-ai-id'),undefined);
  assert.ok(ui.find('0','data-ai-open'));
  ui.find('fill','data-ai-group').click();
  const one=ui.find('1','data-ai-id'),two=ui.find('2','data-ai-id');
  assert.equal(one.checked,false);assert.equal(two.checked,false);
  assert.equal(ui.find('apply').disabled,true);
  two.checked=true;two.onchange();
  const apply=ui.find('apply');
  assert.equal(apply.disabled,false);
  await Promise.all([apply.click(),apply.click()]);
  assert.equal(ui.writes.length,1);
  assert.deepEqual(Array.from(ui.writes[0].actions,a=>a.id),['2']);
  assert.equal(ui.writes[0].expected_policy_version,4);
  assert.equal(ui.refreshes(),1);
});

test('manual items open in their reading card and participants cannot apply batch changes',async()=>{
  const ui=batchScene({canManage:false});
  await ui.find('generate').click();
  assert.equal(ui.find('apply'),undefined);
  ui.find('0','data-ai-open').click();
  assert.deepEqual(ui.opened,['0']);
  assert.equal(ui.writes.length,0);
});

test('on a stale write only a refresh is allowed, never an implicit retry',async()=>{
  const ui=batchScene({fail:true});
  await ui.find('generate').click();
  ui.find('fill','data-ai-group').click();
  const one=ui.find('1','data-ai-id');
  one.checked=true;one.onchange();
  const apply=ui.find('apply');
  await apply.click();await apply.click();
  assert.equal(ui.writes.length,1);
  assert.equal(apply.disabled,true);
  ui.find('refresh').click();
  assert.equal(ui.refreshes(),1);
});

test('a task change aborts the outstanding batch and ignores a late success',async()=>{
  let resume,signal;
  const ui=batchScene({count:7,intercept:options=>new Promise(resolve=>{signal=options.signal;resume=resolve;})});
  const work=ui.find('generate').click();
  ui.reset();
  assert.equal(signal.aborted,true);
  resume();await work;
  assert.equal(ui.requests.length,1);
  assert.equal(ui.find('apply'),undefined);
  assert.equal(ui.writes.length,0);
});

test('reopen after a change and request only the row whose original evidence differs',async()=>{
  const ui=batchScene();
  await ui.find('generate').click();
  ui.host.children[0].close();
  ui.items[2].metadata.incoming.journal='Edited';
  ui.open();
  assert.equal(ui.requests.length,2);
  await ui.find('generate').click();
  assert.equal(ui.requests.length,3);
  assert.deepEqual(Array.from(ui.requests[2],row=>row.item_id),['2']);
  assert.equal(ui.writes.length,0);
});

test('a partial selection is visible on the page checkbox even after paging and clearing',async()=>{
  const ui=batchScene({count:25});
  const all=node=>[node,...node.children.flatMap(all)];
  const get=text=>all(ui.host).find(node=>node.textContent===text);
  const choose=(box,value)=>{box.checked=value;box.onchange();};
  const pageBox=()=>get('勾选本页同类项').parent.children[0];
  await ui.find('generate').click();
  ui.find('fill','data-ai-group').click();
  choose(ui.find('1','data-ai-id'),true);
  assert.equal(pageBox().indeterminate,true);
  assert.equal(pageBox().checked,false);
  get('Next page').click();
  assert.equal(pageBox().indeterminate,false);
  get('Previous page').click();
  assert.equal(pageBox().indeterminate,true);
  choose(pageBox(),true);
  assert.equal(pageBox().checked,true);
  choose(ui.find('1','data-ai-id'),false);
  assert.equal(pageBox().checked,false);
  assert.equal(pageBox().indeterminate,true);
  choose(pageBox(),false);
  assert.equal(pageBox().indeterminate,false);
  assert.equal(ui.find('apply').disabled,true);
  assert.equal(ui.writes.length,0);
});

test('existing decision suggestions can be checked without sending another request',async()=>{
  const host=new Element('div'),writes=[];
  const qa=scene(async(url,opts)=>{assert.ok(url.endsWith('/bulk-review'));writes.push(opts.body);return {policy_version:5};});
  qa.setSettings({enabled:true,has_key:true,batch_review:true,key_kind:'decision',model:'local-stub',version:2});
  qa.setBatchSwitch(true);
  const items=['one','two','three'].map(key=>({review_id:key,bulk_eligible:true,status:'pending',
    members:['a','b'].map(id=>({ref_id:key+id,ref_type:'record',record:{article:{title:'Title '+key}}}))}));
  const all=node=>[node,...node.children.flatMap(all)];
  const get=(key,attr='data-ai-step')=>all(host).find(n=>n.attrs[attr]===key);
  const show=()=>qa.toolbar({host,batchId:'b',visible:items,candidates:items,batchItems:items,canManage:true,
    readyForReview:true,redraw(){},refresh(){},openReviewItem(){}});
  show();
  assert.equal(get('start'),undefined);
  assert.equal(get('cached'),undefined);
  for(const [i,item] of items.slice(0,2).entries()){
    const ref=item.review_id;
    qa.rememberReview(item,{batch_id:'b',kind:'duplicate_group',item_id:ref,audit_id:i+1,
      verdict:'same',confidence:i===0?.96:.65,warnings:[],batch_review:{eligible:true,operation:'duplicate',
        touches:['record:'+ref+'a','record:'+ref+'b'],action:{kind:'candidate',id:ref,keeper_record_id:ref+'a',
        ai_suggestion_id:String(i+1),ai_preview_digest:'d'.repeat(64)}}});
  }
  host.replaceChildren();show();
  assert.ok(get('cached'));
  get('cached').click();
  assert.equal(get('generate'),undefined);
  assert.equal(get('two','data-ai-id'),undefined);
  assert.equal(get('three','data-ai-id'),undefined);
  const box=get('one','data-ai-id');
  assert.equal(box.checked,false);
  assert.equal(get('apply').disabled,true);
  box.checked=true;box.onchange();
  await get('apply').click();
  assert.equal(writes.length,1);
  assert.deepEqual(Array.from(writes[0].actions,a=>[a.id,a.ai_preview_digest]),[['one','d'.repeat(64)]]);
});

test('checking a page never selects unseen rows and a confirmation stops at 100 checked items',async()=>{
  const ui=batchScene({count:122});
  const all=node=>[node,...node.children.flatMap(all)];
  const get=text=>all(ui.host).find(node=>node.textContent===text);
  const toggle=box=>{box.checked=true;box.onchange();};
  await ui.find('generate').click();
  ui.find('fill','data-ai-group').click();
  for(let page=0;page<5;page++){
    const select=get('勾选本页同类项').parent.children[0];
    assert.equal(select.checked,false);
    assert.equal(all(ui.host).filter(n=>n.attrs['data-ai-id']&&n.checked).length,0);
    toggle(select);
    assert.equal(all(ui.host).filter(n=>n.attrs['data-ai-id']&&n.checked).length,20);
    assert.ok(ui.find('apply').textContent.includes(String((page+1)*20)));
    get('Next page').click();
  }
  const pageSix=get('勾选本页同类项').parent.children[0];
  toggle(pageSix);assert.equal(pageSix.checked,false);
  const extra=ui.find('101','data-ai-id');
  toggle(extra);assert.equal(extra.checked,false);
  assert.equal(ui.writes.length,0);
  await ui.find('apply').click();
  assert.equal(ui.writes.length,1);
  assert.deepEqual(Array.from(ui.writes[0].actions,a=>a.id),Array.from({length:100},(_,i)=>String(i+1)));
});

test('moving from checked rows to doubts and back requires a fresh choice',async()=>{
  const ui=batchScene();
  await ui.find('generate').click();
  ui.find('fill','data-ai-group').click();
  const first=ui.find('1','data-ai-id');
  first.checked=true;first.onchange();
  assert.equal(ui.find('apply').disabled,false);
  ui.find('manual','data-ai-group').click();
  assert.equal(ui.find('apply'),undefined);
  ui.find('fill','data-ai-group').click();
  assert.equal(ui.find('1','data-ai-id').checked,false);
  assert.equal(ui.find('apply').disabled,true);
  await ui.find('apply').click();
  assert.equal(ui.writes.length,0);
});

test('a failed request stops the queue and an explicit retry leaves completed rows alone',async()=>{
  let n=0;
  const ui=batchScene({count:5,intercept:async()=>{if(++n===2)throw Object.assign(new Error('Unavailable'),{status:503});}});
  await ui.find('generate').click();
  assert.equal(ui.requests.length,2);
  await ui.find('generate').click();
  assert.deepEqual(ui.requests.map(items=>Array.from(items,r=>r.item_id)),[['0','1'],['2','3'],['2','3'],['4']]);
  assert.equal(ui.writes.length,0);
});

test('pending imports keep a setup shortcut without triggering generation and group secondary tools',()=>{
  const qa=scene(()=>assert.fail('rendering setup must not make a request'));
  const pending=[{review_id:'pending',status:'pending',members:[{}]}];
  for(const [on,capable,enabled,hasKey,owner,hasItems,next] of [
    [true,true,false,false,true,true,'import.review.ai.settings'],
    [true,true,false,true,true,true,'import.review.ai.settings'],
    [true,true,true,false,true,true,'import.review.ai.keys'],
    [true,true,false,false,false,true,''],
    [true,true,true,false,false,true,'import.review.ai.keys'],
    [false,true,false,false,true,true,null],
    [true,false,false,false,true,true,null],
    [true,true,false,false,true,false,null]
  ]){
    const host=new Element('main');
    qa.setBatchSwitch(on);
    qa.setSettings({enabled,has_key:hasKey,can_manage:owner,batch_review:capable});
    qa.toolbar({host,batchId:'batch',visible:[],batchItems:hasItems?pending:[],canManage:owner});
    const quick=host.children[0].children;
    const toggle=quick.find(n=>n.textContent==='AI 工具');
    const panel=host.children.find(n=>n.attrs.id===toggle.attrs['aria-controls']);
    assert.equal(panel.hidden,true);
    assert.equal(toggle.attrs['aria-expanded'],'false');
    assert.equal(quick.some(n=>n.attrs['data-ai-step']==='start'),false);
    assert.equal(quick.some(n=>n.textContent==='AI 批量核验'),next!==null);
    toggle.click();
    assert.equal(panel.hidden,false);
    assert.equal(toggle.attrs['aria-expanded'],'true');
    const tools=panel.children;
    assert.equal(tools.some(n=>n.textContent==='导出 AI 使用报告'),true);
    assert.equal(tools.some(n=>n.tag==='details'&&n.children[0].textContent==='AI-人工一致率'),true);
    const hint=tools.find(n=>n.attrs['data-ai-step']==='setup');
    assert.equal(!!hint,next!==null);
    assert.equal(tools.some(n=>n.attrs['data-ai-step']==='start'),false);
    panel.dispatchEvent(Object.assign(new Event('keydown'),{key:'Escape'}));
    assert.equal(panel.hidden,true);
    if(hint){
      assert.equal(hint.tag,'p');
      assert.ok(hint.textContent.includes('AI 批量核验'));
      assert.ok(hint.textContent.includes(enabled?'尚未配置可用的 API Key。':'AI 建议未开启。'));
      if(next)assert.ok(hint.textContent.includes(next));
      else assert.ok(!hint.textContent.includes('import.review.ai.settings'));
    }
    for(const name of ['import.review.ai.keys','import.review.ai.settings']){
      assert.equal(tools.filter(n=>n.tag==='button'&&n.textContent===name).length,name.endsWith('settings')&&!owner?0:1);
    }
  }
});

test('entry reads the import batch switch once and resets it on older servers or a failed read',async()=>{
  const html=fs.readFileSync(path.join(__dirname,'../../custom_frontend/index.html'),'utf8');
  const start=html.indexOf('  clearAuthMessage();',html.indexOf('async function enterApp() {'));
  const end=html.indexOf("  $('#rf-restart-button').hidden",start);
  assert.ok(start>0&&end>start);
  const seen=[],calls=[];
  const context=vm.createContext({
    clearAuthMessage(){},ImportReviewAI:{setBatchSwitch:value=>seen.push(value)},
    runtimeMode:'server',restartSupported:true,saveInBackground:true,decisionBatchSubmit:true
  });
  const enter=vm.runInContext('(async()=>{'+html.slice(start,end)+'})',context);
  for(const value of [true,false,'true',undefined,true,null]){
    context.api=async url=>{
      calls.push(url);
      if(value===null)throw new Error('offline');
      return value===undefined?{}:{import_ai_batch_review:value};
    };
    await enter();
  }
  assert.deepEqual(calls,Array(6).fill('/api/runtime'));
  assert.deepEqual(seen,[true,false,false,false,true,false]);
  assert.equal(context.decisionBatchSubmit,false);
});
