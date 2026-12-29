/* Original uploads belong to the authenticated task/screener on the server. */
(function(){'use strict';
 const page=document.querySelector('section[data-p="import"]');if(!page)return;
 const panel=el('section',{class:'card import-history'}),head=el('div',{class:'row'}),title=el('h3',{text:T('导入历史')}),refresh=el('button',{type:'button',class:'btn b-out',text:T('刷新历史')}),body=el('div',{'aria-live':'polite'});
 const originals=el('div',{},
   el('p',{class:'hint',text:T('查看每次上传的原文件与导入结果。')}),
   el('p',{class:'hint',text:T('原文件已保存，可下载核对；仅包含启用此功能后的导入。')}));
 const scopeControls=el('div',{class:'row',hidden:true,role:'group','aria-label':T('导入历史')});
 const teamTab=el('button',{type:'button',class:'btn b-out sm',text:T('Team import history')});
 const personalTab=el('button',{type:'button',class:'btn b-out sm',text:T('Personal original files')});
 scopeControls.append(teamTab,personalTab);
 head.append(title,refresh);panel.append(head,scopeControls,originals,body);page.append(panel);
 const corrections=window.RFImportCorrections;
 const correctionHistory=el('button',{type:'button',class:'btn b-out correction-history-button',text:T('import_correction.history'),onclick:event=>corrections.open(null,event.currentTarget)});
 if(corrections)head.append(correctionHistory);
 let version=0,offset=0,historyScope='team',sharedView=false;
 const text=(tag,value)=>{const n=document.createElement(tag);n.textContent=String(value??'');return n;};
 const dateLabel=value=>{if(value==null||value==='')return '—';const date=new Date(value);return Number.isNaN(date.getTime())?value:(typeof formatTaskDate==='function'?formatTaskDate(value,true):date.toLocaleString(RFLang.get()));};
 function selectScope(value){
  if(historyScope===value)return;
  historyScope=value;offset=0;load();
 }
 teamTab.addEventListener('click',()=>selectScope('team'));
 personalTab.addEventListener('click',()=>selectScope('personal'));

 function renderPagination(nextOffset){
  const footer=el('div',{class:'row'}),first=el('button',{type:'button',class:'btn b-out',text:T('返回首批')}),next=el('button',{type:'button',class:'btn b-out',text:T('下一批')});
  first.disabled=offset===0;next.disabled=nextOffset==null;
  first.addEventListener('click',()=>{offset=0;load();});
  next.addEventListener('click',()=>{offset=nextOffset;load();});
  footer.append(first,next);
  body.append(footer);
 }

 function renderShared(result){
  for(const batch of result.batches){
   const section=el('article',{class:'import-history-batch'});
   section.append(text('h4',dateLabel(batch.created_at)));
   const files=(batch.files||[]).map(file=>file.filename).filter(Boolean);
   if(files.length)section.append(el('p',{text:files.join(' · '),translate:'no'}));
   section.append(text('p',[
     T('来源记录：')+(batch.input_rows??batch.raw_source_records??'—'),
     T('Activated source records')+': '+(batch.activated_source_records_total??batch.active_records??'—'),
   ].join(' · ')));
   const actions=el('div',{class:'row'});
   actions.append(el('button',{type:'button',class:'btn b-out sm',text:T('View'),onclick:()=>window.WorkflowImports?.open(batch.id)}));
   if(corrections)actions.append(el('button',{type:'button',class:'btn b-out sm',text:T('import_correction.open'),onclick:event=>corrections.open(batch.id,event.currentTarget)}));
   section.append(actions);body.append(section);
  }
  if(!result.batches.length)body.textContent=T('尚无导入历史');
  if(result.batches.length||offset)renderPagination(result.next_offset);
 }

 /* keepReport：这次只读列表，不动报告区。一次导入刚做完时页面已经按这次导入的结果把报告画好了
    （index.html 的 importFinished），报告以它为准；别的时候（刷新、翻页、更正之后）列表的第一行就是
    最新的导入，读列表时照旧把报告区换成它。 */
 async function load({keepReport=false}={}){
  const ticket=++version;
  body.textContent=T('正在加载…');
  globalThis.RFWait?.(body);
  if(!S.task){body.replaceChildren();scopeControls.hidden=true;$('#repHint').textContent=T('请先选择任务');return;}
  const taskId=S.task.task_id,screener=S.screener,userId=S.user?.user_id;
  const current=()=>ticket===version&&S.task?.task_id===taskId&&S.screener===screener&&S.user?.user_id===userId;
  const base=taskApi(),url=base+'/import-history',query=scrQ();
  let updateReport=false;
  try{
   const policy=window.WorkflowControls?.settings()??await api(base+'/workflow-settings');
   if(!current())return;
   const teamMember=policy?.task_kind==='team'&&policy.can_manage===false;
   const shared=teamMember&&historyScope==='team';
   if(shared!==sharedView)offset=0;
   sharedView=shared;
   if(!teamMember)scopeControls.hidden=true;
   originals.hidden=shared;
   teamTab.setAttribute('aria-pressed',String(shared));
   personalTab.setAttribute('aria-pressed',String(!shared));
   teamTab.className='btn sm '+(shared?'b-inc':'b-out');
   personalTab.className='btn sm '+(shared?'b-out':'b-inc');
   updateReport=!keepReport&&offset===0&&!window.WorkflowImports?.active()&&(!teamMember||shared);
   if(updateReport){
    $('#reportBody').replaceChildren();$('#batchFilesBody').replaceChildren();$('#crossDupBody').replaceChildren();
    $('#batchFilesWrap').style.display='none';$('#crossDupWrap').style.display='none';$('#goScreenBtn').style.display='none';
    $('#repHint').textContent=T('正在加载…');
    globalThis.RFWait?.($('#repHint'),$('#repHint').textContent,true);
   }
   const pagination='limit=20&offset='+offset;
   if(shared){
    const result=await api(base+'/import-batches?'+pagination);
    if(!current())return;
    window.ImportExportWorkspace?.importPolicy?.(result);
    body.replaceChildren();
    renderShared(result);
    scopeControls.hidden=false;
    if(updateReport){
     const latest=result.batches[0];
     if(latest){
      renderImportReport({...latest,batch_id:latest.id,files:undefined});
      $('#goScreenBtn').style.display='';
     }else $('#repHint').textContent=T('尚无导入历史');
    }
    return;
   }
   const result=await api(url+query+(query?'&':'?')+pagination);
   if(!current())return;
   body.replaceChildren();
   for(const batch of result.imports||[])window.WorkflowImports?.remember(batch.result);
   if(updateReport&&result.imports?.length){const latest=result.imports[0].result||{};renderImportReport(latest);$('#goScreenBtn').style.display='';}
   if(!result.imports?.length){body.textContent=T('尚无导入历史');
    if(updateReport){const progress=await api(base+'/progress'+query);if(!current())return;
     if(progress.stage1?.total>0){$('#reportBody').replaceChildren(el('tr',{},el('td',{text:T('进入筛选（非重复总数）')}),el('td',{},el('b',{text:String(progress.stage1.total)}))));$('#repHint').textContent=T('当前任务')+' · '+T('尚无导入历史');$('#goScreenBtn').style.display='';}else $('#repHint').textContent=T('尚未导入 —— 选择当前任务与筛选员后，点击上方上传区开始。');}
    return;}

   for(const batch of result.imports){const section=document.createElement('section');section.className='import-history-batch';section.append(text('h4',dateLabel(batch.created_at)));
    const r=batch.result||{},parsed=r.total_parsed??r.n_parsed,imported=r.batch_id?r.activated_new_total:(r.imported??r.n_imported),duplicates=r.n_duplicates??((r.exact_duplicates||0)+(r.fuzzy_duplicates||0));
    section.append(text('p',[parsed==null?null:T('解析')+': '+parsed,imported==null?null:T(r.batch_id?'Activated new articles':'已导入')+': '+imported,r.batch_id?T('Activated source records')+': '+(r.activated_source_records_total??r.active_records??'—'):T('重复')+': '+duplicates].filter(Boolean).join(' · ')));
    if(r.batch_id){
     const actions=el('div',{class:'row'},el('button',{type:'button',class:'btn b-out sm',text:T('Review / resume'),onclick:()=>window.WorkflowImports?.open(r.batch_id)}));
     if(corrections)actions.append(el('button',{type:'button',class:'btn b-out sm',text:T('import_correction.open'),onclick:event=>corrections.open(r.batch_id,event.currentTarget)}));
     section.append(actions);
    }
    if(r.hold_for_replacement)section.append(text('p',T('import_correction.held_for_replacement')));
    else if(r.staged)section.append(text('p',T('导入已暂存，等待核验与激活。')+' '+String(r.pending_records??0)));
    if(r.rechecked)section.append(text('p',T('导入期间文献目录已更新，系统已按最新目录重新计算。')));
    /* 被标成「已中断」的那一行（服务器重启，导入没做完）：原因就是服务器写进这一行的那句话，
       照「导入失败：」那条路显示、过词典，不在页面里另拼一句。 */
    if(r.interrupted&&r.error)section.append(text('p',T('导入失败：')+T(String(r.error))));
    const list=document.createElement('ul');for(const file of batch.files||[]){
     const archive=r.source_files?.find(source=>source.file_index===file.id)?.archive_state;
     const available=file.size!=null&&(!archive||archive==='available');
     const label=available?new Intl.NumberFormat(RFLang.get(),{maximumFractionDigits:1}).format(file.size/1024)+' KB':T('import_correction.original_unavailable');
     const line=document.createElement('li'),name=text('span',file.name+' · '+label),download=el('button',{type:'button',class:'btn b-out',text:T('下载原文件')});download.setAttribute('aria-label',T('下载原文件')+' '+file.name);
     download.addEventListener('click',async()=>{download.disabled=true;try{const blob=await api(url+'/'+encodeURIComponent(batch.id)+'/files/'+encodeURIComponent(file.id)+query,{blob:true});const object=URL.createObjectURL(blob),a=document.createElement('a');a.href=object;a.download=file.name;a.click();setTimeout(()=>URL.revokeObjectURL(object),1000);}catch(e){toast(T('导入失败：')+e.message,'warn');}finally{download.disabled=false;}});
     line.append(name);if(available)line.append(download);
     const integrity=document.createElement('details');
     integrity.className='rf-source-hash';
     const digest=text('code',file.sha256 || '—');
     digest.dir='ltr';digest.setAttribute('translate','no');
     integrity.append(text('summary',T('文件校验值')+' (SHA-256)'),digest);
     line.append(integrity);list.append(line);}
    section.append(list);body.append(section);
   }
   renderPagination(result.next_offset);
  }catch(e){
   if(!current())return;
   body.textContent=T('历史加载失败，请重试。');
   if(sharedView)scopeControls.hidden=false;
   if(updateReport)$('#repHint').textContent=T('历史加载失败，请重试。');
  }
 }
 refresh.addEventListener('click',load);
 /* 一次导入刚做完（importFinished 发的，带着 report: 'drawn'）：报告已经画好，只重读列表。
    别处发的同一件事（更正命令、批次核验里激活之后）不带这个记号：照旧读列表、报告区换成最新的一次。 */
 document.addEventListener('reviewflow:import-completed',event=>{offset=0;load({keepReport:event.detail?.report==='drawn'});});
 document.addEventListener('reviewflow:workspace-changed',e=>{if(e.detail==='import')load();});
 document.addEventListener('reviewflow:task-context-changed',()=>{version++;offset=0;historyScope='team';sharedView=false;scopeControls.hidden=true;body.replaceChildren();if(S.page==='import')load();});
 document.addEventListener('reviewflow:language-changed',()=>{title.textContent=T('导入历史');refresh.textContent=T('刷新历史');scopeControls.setAttribute('aria-label',T('导入历史'));teamTab.textContent=T('Team import history');personalTab.textContent=T('Personal original files');correctionHistory.textContent=T('import_correction.history');if(S.page==='import')load();});
 if(S.page==='import')load();
})();
