/* Personal labels: a separate, collapsed tool within the existing list. */
(() => {
  'use strict';
  const host=document.querySelector('#rf-reading-list-screen .rf-reading-list-body');
  if (!host) return;
  const tr=(zh,en)=>{
    const locale=window.RFLang;
    if (!locale || locale.get()==='zh-CN') return zh;
    return locale.has(zh)?locale.t(zh):locale.t(en);
  };
  const node=(tag,props={})=>Object.assign(document.createElement(tag),props);
  const details=node('details',{id:'rf-personal-catalog'});
  details.style.cssText='padding:8px;min-width:0;max-height:min(28dvh,240px);overflow:auto;flex:0 1 auto;overscroll-behavior:contain;overflow-wrap:anywhere;border-top:1px solid var(--border);';
  const summary=node('summary'), hint=node('p'), kind=node('select',{className:'input'}), action=node('select',{className:'input'}),
    label=node('input',{className:'input',maxLength:80}), choices=node('div'),
    preview=node('button',{type:'button',className:'btn b-out sm'}),
    commit=node('button',{type:'button',className:'btn b-inc sm',disabled:true}),
    existing=node('button',{type:'button',className:'btn b-out sm'}),
    report=node('div'), status=node('p');
  status.setAttribute('role','status');
  for (const value of ['page','all','selected']) kind.add(new Option('',value));
  for (const value of ['add','remove']) action.add(new Option('',value));
  choices.style.cssText='max-height:180px;overflow:auto;';
  report.style.cssText='max-height:160px;overflow:auto;white-space:pre-wrap;';
  details.append(summary,hint,kind,action,label,choices,preview,commit,existing,status,report);
  host.append(details);
  let context=null, checked=new Set(), pending=null, sequence=0;
  function words() {
    summary.textContent=tr('个人标签批量整理','Personal labels');
    hint.textContent=tr('仅整理自己的文献标签，不改变筛选决定。','Organize your own report labels. Screening decisions do not change.');
    const labels=[['当前页','Current page'],['全部匹配','All matches'],['本页逐条选择','Select on this page']];
    [...kind.options].forEach((option,i)=>option.textContent=tr(...labels[i]));
    kind.setAttribute('aria-label',tr('操作范围','Scope'));
    action.options[0].textContent=tr('添加标签','Add label');action.options[1].textContent=tr('移除标签','Remove label');
    action.setAttribute('aria-label',tr('标签操作','Label action'));
    label.placeholder=tr('输入个人标签','Personal label');label.setAttribute('aria-label',label.placeholder);
    preview.textContent=tr('预览','Preview'); commit.textContent=action.value==='add'?tr('确认添加','Add labels'):tr('确认移除','Remove labels');
    existing.textContent=tr('查看本页标签','View page labels');
  }
  function invalidate(){sequence++;pending=null;commit.disabled=true;report.textContent='';}
  function snapshot(){return window.RFReadingWorkspace?.catalogSnapshot() || null;}
  function signature(s){return s?JSON.stringify([s.task,s.filter,s.visible]):'';}
  function draw() {
    const s=snapshot(), next=signature(s);
    if(next!==context){context=next;checked.clear();invalidate();}
    choices.replaceChildren();
    choices.hidden=kind.value!=='selected';
    for(const row of s?.visible || []){
      const item=node('label');item.style.cssText='display:flex;gap:6px;align-items:flex-start;margin:4px 0;';
      const box=node('input',{type:'checkbox',checked:checked.has(row.key)});
      box.addEventListener('change',()=>{box.checked?checked.add(row.key):checked.delete(row.key);invalidate();});
      const title=node('span',{textContent:row.title});item.append(box,title);choices.append(item);
    }
    return s;
  }
  function selection(s, scope=kind.value) {
    const filter=structuredClone(s.filter);
    if(scope==='page') filter.anchor_key=s.visible[0]?.key;
    return {kind:scope,filter,report_ids:scope==='selected'?[...checked]:[]};
  }
  async function request(path,body){return api(taskApi()+'/personal-catalog/'+path,{method:'POST',body});}
  details.addEventListener('toggle',()=>{if(details.open){words();draw();}});
  kind.addEventListener('change',()=>{invalidate();draw();});
  action.addEventListener('change',()=>{invalidate();words();});
  label.addEventListener('input',invalidate);
  document.addEventListener('reviewflow:task-context-changed',()=>{context=null;checked.clear();invalidate();});
  document.addEventListener('reviewflow:workspace-changed',()=>{if(details.open)draw();});
  document.addEventListener('reviewflow:language-changed',words);
  preview.addEventListener('click',async()=>{
    const s=draw(); if(!s || !s.visible.length){status.textContent=tr('请先打开已加载的筛选列表。','Open the loaded screening list first.');return;}
    const start=signature(s), ticket=++sequence, selected=selection(s);
    commit.disabled=true;status.textContent=tr('正在预览…','Preparing preview…');
    try{
      const result=await request('preview',{selection:selected,label:label.value,action:action.value});
      if(ticket!==sequence || signature(snapshot())!==start)return;
      if(selected.kind==='page' && JSON.stringify(result.report_ids)!==JSON.stringify(s.visible.map(row=>row.key))) {
        status.textContent=tr('列表已变化，请刷新后重新预览。','The list changed. Refresh it and preview again.');return;
      }
      if(!crypto.randomUUID){status.textContent=tr('当前浏览器无法安全提交。','This browser cannot submit safely.');return;}
      pending={selection:selected,preview_id:result.preview_id,request_id:crypto.randomUUID(),signature:start};
      report.textContent=result.report_ids.join('\n');
      status.textContent=tr('预览条目数：','Reports in preview: ')+result.total;
      commit.disabled=false;
    }catch(error){if(ticket===sequence)status.textContent=error.message;}
  });
  commit.addEventListener('click',async()=>{
    if(!pending || signature(snapshot())!==pending.signature){invalidate();status.textContent=tr('范围已变化，请重新预览。','The scope changed. Preview again.');return;}
    const current=pending;commit.disabled=true;status.textContent=tr('正在保存…','Saving…');
    function showReceipt(result){
      if(pending!==current)return;
      report.textContent=result.results.map(row=>row.report_id+' · '+row.status).join('\n');
      status.textContent=tr('已处理条目：','Reports processed: ')+result.total;
      pending=null;
    }
    try{
      const result=await request('commit',{selection:current.selection,preview_id:current.preview_id,request_id:current.request_id});
      showReceipt(result);
    }catch(error){
      if(pending!==current || signature(snapshot())!==current.signature)return;
      try {showReceipt(await api(taskApi()+'/personal-catalog/receipts/'+encodeURIComponent(current.request_id)));}
      catch (_) {if(pending===current){status.textContent=error.message;commit.disabled=false;}}
    }
  });
  existing.addEventListener('click',async()=>{
    const s=draw();if(!s || !s.visible.length)return;
    const start=signature(s);
    try{
      const result=await request('list',selection(s,'page'));
      if(signature(snapshot())!==start)return;
      report.textContent=Object.entries(result.labels).map(([key,values])=>key+' · '+values.join(', ')).join('\n');
      status.textContent=tr('本页个人标签','Personal labels on this page');
    }catch(error){status.textContent=error.message;}
  });
  words();
})();
