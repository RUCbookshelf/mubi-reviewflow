/* Approved import/export layouts reuse the existing controls and request hooks. */
(function(){'use strict';
 // MM11-11：本模块的猴补丁依赖 index.html 内联脚本先定义 renderImportReport（内联块在外链之前）。
 // 守卫置于模块入口（先于任何 DOM 访问），加载顺序若被重排则给出可定位报错而非裸 ReferenceError。
 if(typeof renderImportReport!=='function')throw new Error('import_export_workspace.js requires renderImportReport from the index.html inline script: keep the inline script before this file.');
 const UI=window.ImportExportWorkspace={},q=s=>document.querySelector(s);
 /* 布尔属性在进 el() 之前先归一成 true/null：el() 会把任何非空值设成
    属性，false 必须换成 null 才能跳过；不靠事后 node[name]= 纠正。 */
 const n=(tag,key,attrs={})=>{const fixed={...attrs};for(const name of ['hidden','disabled','checked'])if(name in fixed)fixed[name]=fixed[name]?true:null;const node=el(tag,{...fixed,...(key==null?{}:{text:T(key),'data-io-text':key})});return node;};
 const literal=(tag,value,attrs={})=>el(tag,{...attrs,text:String(value??''),translate:'no'});
 const paths={info:'M12 11v6M12 7h.01M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0',file:'M14 3H5v18h14V8zM14 3v5h5M8 12h8M8 16h6',download:'M12 3v12m-4-4 4 4 4-4M5 17v4h14v-4',chevron:'m9 5 7 7-7 7',upload:'M12 16V3m-4 4 4-4 4 4M4 14v7h16v-7',undo:'M9 4 4 9l5 5M4 9h9a7 7 0 0 1 0 14',check:'m5 12 4 4L19 6',shield:'m12 3 8 3v6c0 5-8 9-8 9s-8-4-8-9V6zM8 12l3 3 5-6',loader:'M20 12a8 8 0 1 1-8-8'};
 UI.icon=name=>{const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');svg.setAttribute('viewBox','0 0 24 24');svg.setAttribute('aria-hidden','true');const path=document.createElementNS(svg.namespaceURI,'path');path.setAttribute('d',paths[name]||paths.file);svg.append(path);return svg;};
 UI.node=n;UI.literal=literal;
 UI.button=(key,fn,cls='soft')=>n('button',key,{type:'button',class:cls,onclick:()=>Promise.resolve().then(fn).catch(error=>WorkflowControls.error(error))});
 UI.details=(key,...children)=>{const d=n('details'),s=n('summary');s.append(n('span',key),UI.icon('chevron'));d.append(s,...children);return d;};
 UI.tabs=(host,entries,onchange,{indicator=false,label='Import review'}={})=>{
  const nav=n('nav',null,{class:indicator?'tabs':'page-tabs',role:'tablist','aria-label':T(label)}),bar=indicator?n('span',null,{class:'indicator'}):null;
  let current=entries[0][0],frame=0;
  const buttons=entries.map(([key,text])=>{const b=n('button',text,{type:'button',role:'tab',id:'io-tab-'+host.id+'-'+key,'aria-selected':String(key===current),tabindex:key===current?'0':'-1'});b.dataset.ioTab=key;b.onclick=()=>select(key);nav.append(b);return b;});
  function measure(animate){if(!bar)return;cancelAnimationFrame(frame);const tab=buttons.find(b=>b.dataset.ioTab===current);if(!tab?.isConnected||!tab.getClientRects().length)return;const target=tab.offsetLeft,width=tab.offsetWidth;if(!animate||matchMedia('(prefers-reduced-motion:reduce)').matches){bar.style.left=target+'px';bar.style.width=width+'px';return;}const left=parseFloat(bar.style.left)||0,right=left+(parseFloat(bar.style.width)||width),start=performance.now(),forward=target>=left,ease=t=>1-Math.pow(1-Math.max(0,Math.min(1,t)),3);function step(now){if(!tab.isConnected)return;const t=now-start;let l=left+(target-left)*ease((t-(forward?100:0))/360),r=right+(target+width-right)*ease((t-(forward?0:100))/360);const bump=Math.sin(Math.PI*Math.min(1,Math.max(0,(t-330)/130)))*2;if(forward)r+=bump;else l-=bump;bar.style.left=l+'px';bar.style.width=Math.max(2,r-l)+'px';if(t<460)frame=requestAnimationFrame(step);else{bar.style.left=target+'px';bar.style.width=width+'px';}}frame=requestAnimationFrame(step);}
  function select(key,focus=false){current=key;buttons.forEach(b=>{const active=b.dataset.ioTab===key;b.setAttribute('aria-selected',String(active));b.tabIndex=active?0:-1;if(active&&focus)b.focus({preventScroll:true});});onchange(key,nav);measure(true);}
  nav.onkeydown=e=>{const i=entries.findIndex(v=>v[0]===current);let next;if(e.key==='ArrowRight')next=(i+1)%entries.length;if(e.key==='ArrowLeft')next=(i+entries.length-1)%entries.length;if(e.key==='Home')next=0;if(e.key==='End')next=entries.length-1;if(next!=null){e.preventDefault();select(entries[next][0],true);}};
  if(bar)nav.append(bar);host.append(nav);new ResizeObserver(()=>measure(false)).observe(nav);UI.tabRefresh.push(()=>measure(false));return {nav,select,current:()=>current};
 };UI.tabRefresh=[];
 function context(host,variant='context'){const box=n('div',null,{class:variant});for(const key of ['Current task','Record owner']){const row=n('div',null,{class:'context-row'});row.append(n('span',key),literal('b','—',{'data-io-context':key}));box.append(row);}box.append(n('div','Saved records only',{class:'context-note'}));host.append(box);return box;}
 function updateContext(){for(const file of document.querySelectorAll('[data-io-filename]'))file.textContent=file.dataset.ioFilename.replace('USER',S.user?.username||'USER');for(const item of document.querySelectorAll('[data-io-context]'))item.textContent=item.dataset.ioContext==='Current task'?(S.task?.name||T('请先选择任务')):(S.screener||S.user?.username||'—');}
 const importPage=q('[data-p="import"]'),exportPage=q('[data-p="export"]');
 // Move originals, never clone a control that has a save/download handler.
 const upload=q('#dropZone').parentElement,report=q('#reportBody').closest('.card'),history=q('.import-history');
 const header=n('div',null,{class:'rf-import-head'});
 const taskInfo=n('details',null,{id:'rf-import-task-info',name:'rf-import-panels'});
 const infoSummary=n('summary');
 infoSummary.append(UI.icon('info'),n('span','任务信息'));
 const infoBody=n('div',null,{class:'rf-import-info-body'});
 context(infoBody,'context-bar');
 const mode=n('div',null,{class:'mode',id:'io-import-mode',hidden:true});
 const modeLabel=n('span',null,{class:'rf-import-mode-label',hidden:true});
 infoBody.append(mode,n('p','Import files, review uncertain items, then activate ready records.'));
 taskInfo.append(infoSummary,infoBody);
 const input=q('#importFile'),files=q('#fileList'),zone=q('#dropZone');zone.querySelector('.big').replaceChildren(UI.icon('upload'));
 /* r10-U2（批准单 §二 F61）：单文件上限 100MB——与 custom_backend/security.py
    的 MAX_UPLOAD_BYTES 同值。此前只由后端在全量上传完成后 413，用户白等
    上传时间；这里入队即按 file.size 预检，超限项标红并禁用上传按钮。
    前端预检只是体验层，后端上限校验原样保留（不删不改）。 */
 const IMPORT_MAX_BYTES=100*1024*1024;
 const oversize=file=>Number(file?.size||0)>IMPORT_MAX_BYTES;
 /* 导出给 index.html 的 realImport 二次守卫（:22 处曾提前引用，命中 TDZ
    使整个模块加载即抛 ReferenceError——这里定义后再挂到 UI 命名空间）。 */
 UI.maxUploadBytes=IMPORT_MAX_BYTES;UI.oversize=oversize;
 const prompt=q('#dzInner');UI.resetPrompt=()=>prompt.replaceChildren(n('h3','Drop RIS or Zotero CSV files here'),n('p','Use original filenames as imported sources.'),n('span','Select files',{class:'soft'}),n('span','One file can be up to 100 MB.',{class:'hint'}));UI.resetPrompt();
 zone.after(files);upload.className='upload-box';upload.id='io-upload';
 const hold=n('input',null,{type:'checkbox'}),holdLabel=n('label',null,{class:'correction-stage-toggle',hidden:true});
 holdLabel.append(hold,n('span','import_correction.stage_replacement'));
 const submit=n('div',null,{class:'upload-submit'}),start=UI.button('Parse files and import',()=>startImport(),'primary');start.id='ioImportStart';start.disabled=true;submit.append(n('p','Selected files are not imported until you confirm.'),holdLabel,start);upload.append(submit);
 let replacementCheck=0;
 async function updateReplacementOption(){
  const check=++replacementCheck;holdLabel.hidden=true;hold.checked=false;
  if(!S.task||S.page!=='import')return;
  try{
   const result=await api(taskApi()+'/review-corrections/capabilities');
   if(check===replacementCheck)holdLabel.hidden=!(result.actions?.preview_replace&&result.actions?.commit&&result.context_version);
  }catch(_){/* Older servers do not expose the replacement workflow. */}
 }
 const info=n('aside',null,{class:'info-box'});info.append(n('h3','Before importing'),n('p','Use original filenames as imported sources.'),n('p','Additional imports remain staged after research has been saved. Existing screening work stays available.'));
 const uploadLayout=n('div',null,{class:'upload-layout'});info.append(UI.details('Initial and additional imports',n('p','Initial imports follow the existing duplicate review process.'),n('p','Additional imports remain staged after research has been saved. Existing screening work stays available.')));uploadLayout.append(upload,info);
 report.className='batch-report';report.id='io-report';report.firstElementChild.remove();report.prepend(n('div','导入报告',{class:'section-heading'}));
 const metrics=n('div',null,{class:'report-metrics'});for(const key of ['Parsed records','Existing matches / source links','Activated new articles']){const m=n('div',null,{class:'metric'});m.append(literal('b','—',{'data-io-metric':key}),n('span',key));metrics.append(m);}q('#repHint').after(metrics);
 const reportTable=q('#reportBody').closest('table'),tableWrap=n('div',null,{class:'table-wrap'});tableWrap.append(reportTable);report.append(UI.details('Complete import counts',tableWrap));
 const perFile=q('#batchFilesWrap'),originalFileContent=[...perFile.children];perFile.replaceChildren(UI.details('Per-file parsing and sources',...originalFileContent.slice(1)));
 const attention=n('div',null,{class:'attention'}),attentionCopy=n('div'),reviewLink=UI.button('Continue import review',()=>UI.showImport('review'),'primary');attentionCopy.append(n('b','Next: review uncertain items'),n('p','Unresolved candidates and information differences stay staged.'));attention.append(attentionCopy,reviewLink);report.append(attention);
 const actions=n('div',null,{class:'report-actions'});const screenLink=q('#goScreenBtn');screenLink.classList.add('screen-link');actions.append(q('#titleDupExport'),UI.button('Export provenance CSV',()=>window.WorkflowImports?.exportCurrent()),screenLink);report.append(actions);
 const reportPanel=n('section',null,{id:'io-import-report',role:'tabpanel'});reportPanel.append(uploadLayout,report);
 const reviewPanel=n('section',null,{id:'io-import-review',role:'tabpanel',hidden:true});const historyPanel=n('section',null,{id:'io-import-history',role:'tabpanel',hidden:true});if(history)historyPanel.append(history);
 const guide=q('#rfImportGuide');
 const readOnly=n('div','The task owner imports, reviews and activates records. Team members can view reports and history.',{class:'read-only',hidden:true,id:'io-import-read-only'});
 importPage.replaceChildren(header,readOnly);
 UI.importPolicy=result=>{
  const allowed=result?.can_manage;
  if(typeof allowed==='boolean'){
   readOnly.hidden=allowed;
   start.disabled=!allowed||!queued.length||!!window.RFLibraryCompaction?.importHeld?.();
  }
  if(result?.protected!=null){
   mode.hidden=modeLabel.hidden=false;
   mode.dataset.ioText=result.protected?'Additional import · Research records exist':'Initial import · No research records yet';
   modeLabel.dataset.ioText=result.protected?'追加导入':'初始导入';
   mode.textContent=T(mode.dataset.ioText);
   modeLabel.textContent=T(modeLabel.dataset.ioText);
  }
 };
 const importTabs=UI.tabs(header,[['report','Import and report'],['review','Import review'],['history','导入历史']],key=>{if(key==='review')queueMicrotask(()=>window.WorkflowImports?.listIfEmpty());for(const [name,panel] of [['report',reportPanel],['review',reviewPanel],['history',historyPanel]]){panel.hidden=name!==key;panel.setAttribute('aria-labelledby','io-import-tab-'+name);}},{label:'导入文献'});importTabs.nav.id='io-import-tabs';
 // IDs use a stable owner before tab creation; assign associations explicitly.
 importTabs.nav.querySelectorAll('[role=tab]').forEach((b,i)=>{b.id='io-import-tab-'+['report','review','history'][i];b.setAttribute('aria-controls',[reportPanel,reviewPanel,historyPanel][i].id);[reportPanel,reviewPanel,historyPanel][i].setAttribute('aria-labelledby',b.id);});
 importPage.append(reportPanel,reviewPanel,historyPanel);const status=n('div',null,{class:'foot-status'});status.append(n('span','Existing screening and coding are retained; review actions appear in Trace.'),UI.button('View Trace status',()=>go('trace')));importPage.append(status);
 header.append(modeLabel,taskInfo);
 if(guide)header.append(guide);
 // Use native disclosures so Enter and Space work without changing the tab list's keyboard navigation.
 document.addEventListener('click',event=>{
  const open=header.querySelector('details[open]');
  if(open&&(!open.contains(event.target)||event.target.closest('#rfImportGuide li button')))open.open=false;
 },true);
 header.addEventListener('keydown',event=>{
  const open=header.querySelector('details[open]');
  if(event.key==='Escape'&&open){
   event.stopPropagation();
   open.open=false;
   open.querySelector('summary').focus();
  }
 });
 document.addEventListener('reviewflow:task-context-changed',()=>{taskInfo.open=false;});
 UI.showImport=key=>importTabs.select(key);UI.reviewHost=reviewPanel;const reviewTab=importTabs.nav.querySelector('[data-io-tab=review]');reviewTab.removeAttribute('data-io-text');reviewTab.replaceChildren(n('span','Import review'));const reviewCount=literal('span','0',{class:'count',hidden:true});reviewTab.append(reviewCount);UI.reviewCount=count=>{reviewCount.textContent=String(count);reviewCount.hidden=!count;};
 let queued=[];UI.queue=incoming=>{const existing=new Set(queued.map(f=>JSON.stringify([f.name,f.size,f.lastModified])));for(const f of incoming){const key=JSON.stringify([f.name,f.size,f.lastModified]);if(!existing.has(key)){queued.push(f);existing.add(key);}}renderQueue();};UI.clearQueue=()=>{queued=[];hold.checked=false;renderQueue();};
 /* 一次导入开始后，这一批文件记成「已经在送」：它还在做的时候，用户又选了别的文件、再点一次导入，
    只送新选的——不把上一次的文件跟着再发一遍（重发的文件会被去重扣下、不丢数据，但第二次的导入
    报告就成了两次合在一起的数）。这一次请求没成（被拒、取消、换了任务）就把记号拿掉，这些文件还能再点。 */
 const inFlight=new Set();
 function startImport(){const files=queued.filter(file=>!inFlight.has(file));if(!files.length)return;for(const file of files)inFlight.add(file);return realImport(files,{holdForReplacement:!holdLabel.hidden&&hold.checked}).finally(()=>{for(const file of files)inFlight.delete(file);});}
 function renderQueue(){files.replaceChildren();files.style.display=queued.length?'':'none';let blocked=false;for(const file of queued){const over=oversize(file);blocked=blocked||over;const row=n('div',null,{class:'selected-file'+(over?' over':''),'data-oversize':String(over)}),remove=UI.button('Remove',()=>{queued=queued.filter(f=>f!==file);renderQueue();});remove.setAttribute('aria-label',T('Remove')+' '+file.name);row.append(UI.icon('file'),literal('span',file.name,{class:'name'}),literal('small',over?T('Over the 100 MB single-file limit'):fmtSize(file.size)),remove);if(over){row.style.outline='1px solid var(--danger,#ac573e)';row.append(n('small','Files above 100 MB cannot be uploaded.',{class:'hint'}));}files.append(row);}start.disabled=blocked||!queued.length||WorkflowControls.settings()?.can_manage===false||!!window.RFLibraryCompaction?.importHeld?.();start.title=blocked?T('Remove files above 100 MB to continue.'):'';}
 /* 导入被任务库整理挡住时按钮先等整理做完（library_compaction.js）；放行和再画一次都走这里。 */
 UI.refreshQueue=renderQueue;
 // MM11-11：下方猴补丁依赖模块入口处的 renderImportReport 守卫（见文件首行区）。
 const oldReport=renderImportReport;renderImportReport=function(data){oldReport(data);UI.report=data;UI.importPolicy(data);const reportHeading=report.querySelector('.section-heading');reportHeading.replaceChildren(n('span','导入报告'));if(data.created_at){const date=new Date(data.created_at);if(!Number.isNaN(date.getTime()))reportHeading.append(literal('small',date.toLocaleString(RFLang.get(),{dateStyle:'medium',timeStyle:'short'})));}const values=[data.input_rows??data.total_parsed??data.n_parsed,data.existing_source_links??data.existing??data.n_existing,data.activated_new_total??data.activated_new??data.new??data.n_new];metrics.querySelectorAll('b').forEach((b,i)=>b.textContent=values[i]??'—');attention.hidden=!(data.pending_records||data.metadata_review_count||data.pending_candidate_groups||data.title_review_pending);};
 // Approved export cards retain all seven existing export controls.
 const entries=[
 ['dlDecisions','screen','Title-and-abstract screening results','CSV','Saved screening decisions, exclusion reasons and imported source filenames.','Export initial-screening results (CSV)','Use for checking records, exchanging results or adjudication.','stage1-USER.csv',['zotero_key','title','decision','exclusion_reason','notes','tags','screened_at','DOI','Journal','Author(s)','Imported source file(s)'],'Only saved decisions are exported; this is not a list of every imported record.'],
 ['dlDecisions2','screen','Full-text screening results','CSV','Saved full-text decisions and exclusion reasons.','Export full-text screening results (CSV)','Initial and full-text screening are exported separately.','stage2-USER.csv',['zotero_key','title','decision','exclusion_reason','notes','tags','screened_at','DOI','Journal','Author(s)','Imported source file(s)'],'Missing bibliographic values remain blank; multiple source filenames are separated by semicolons.'],
 ['dlRis','screen','Articles included in initial screening','RIS','Articles explicitly marked Include in title-and-abstract screening.','Export initial-screening included articles (RIS)','Not Sure Now articles are not included in this RIS file.','included.ris',['Standard RIS records'],'Import into Zotero or another reference manager. This export keeps the existing Include-only rule.'],
 ['dlRis2','screen','Articles included in full-text screening','RIS','Articles explicitly marked Include in full-text screening.','Export full-text included articles (RIS)','Organize articles that passed full-text screening.','included2.ris',['Standard RIS records'],'Bibliographic records only; coding data and PDF files are not bundled.'],
 ['dlMatrix','code','Coding data matrix','CSV','One article per row, one coding dimension per column.','Export coding data (CSV)','Organize and analyze saved coding values.','coding_matrix.csv',['zotero_key','title','Coding dimensions'],'Empty values stay blank. Coding notes and evidence images are not bundled into dimension values.'],
 ['dlScheme','code','Coding scheme','JSON','Back up or reuse coding dimensions and their configuration.','Export coding scheme (JSON)','Coding schemes and recorded coding values are separate files.','coding_scheme.json',['Coding dimensions','Dimension settings'],'Exports the existing coding scheme structure.'],
 ['dlHighlights','notes','Full-text highlights and notes','Markdown','Readable document of saved full-text quotations and their notes.','Export highlight notes (Markdown)','Organized by article, page and highlight.','highlights.md',['Title','Identifier','Page','Color label','Highlighted quotation','Attached note'],'Saved full-text highlights only; coding-dimension notes and evidence are separate.']
 ];
 const originals=new Map(entries.map(x=>[x[0],q('#'+x[0])]));exportPage.replaceChildren();const exportHeading=n('div',null,{class:'heading'}),title=n('div');title.append(n('div','RESEARCH OUTPUTS',{class:'eyebrow'}),n('h2','Export screening and coding results'),n('p','Choose a file to save the current task’s recorded research.'));exportHeading.append(title);exportPage.append(exportHeading);context(exportPage);
 const panel=n('section',null,{id:'io-export-panel',role:'tabpanel',tabindex:'0'}),cards=n('div',null,{class:'cards'});panel.append(n('div','Select a results table or included-article list by stage',{class:'panel-heading'}),cards);
 const exportTabs=UI.tabs(exportPage,[['screen','Screening results'],['code','Coding data'],['notes','Full-text highlight notes']],key=>{cards.querySelectorAll('[data-export-group]').forEach(c=>c.hidden=c.dataset.exportGroup!==key);panel.setAttribute('aria-labelledby','io-export-tab-'+key);panel.firstElementChild.dataset.ioText=key==='screen'?'Select a results table or included-article list by stage':key==='code'?'Save coding values and the coding scheme separately':'Save full-text annotations as a readable document';panel.firstElementChild.textContent=T(panel.firstElementChild.dataset.ioText);},{indicator:true,label:'Export categories'});exportTabs.nav.querySelectorAll('[role=tab]').forEach(b=>{b.id='io-export-tab-'+b.dataset.ioTab;b.setAttribute('aria-controls',panel.id);});panel.setAttribute('aria-labelledby','io-export-tab-screen');
 for(const [id,group,title,format,copy,action,note,file,fields,detail] of entries){const card=n('article',null,{class:'card','data-export-group':group,hidden:group!=='screen'}),head=n('div',null,{class:'card-head'}),tile=n('div',null,{class:'tile'}),text=n('div',null,{class:'card-copy'});tile.append(UI.icon('file'));text.append(n('div',title,{class:'card-title'}),n('p',copy));head.append(tile,text,literal('span',format,{class:'format'}));const controls=n('div',null,{class:'card-actions'}),wrap=n('div',null,{class:'action-wrap'}),button=originals.get(id),feedback=n('span',null,{class:'feedback',role:'status','aria-live':'polite',id:id+'Feedback'});button.className='primary export-button';button.dataset.ioAction=action;button.replaceChildren(UI.icon('download'),n('span',action));wrap.append(button,feedback);controls.append(n('p',note),wrap);const body=n('div',null,{class:'detail-body'}),filename=literal('div',file,{class:'file-name','data-io-filename':file}),chips=n('div',null,{class:'fields'});fields.forEach(f=>chips.append(['Coding dimensions','Dimension settings','Standard RIS records','Title','Identifier','Page','Color label','Highlighted quotation','Attached note'].includes(f)?n('span',f,{class:'field'}):literal('span',f,{class:'field'})));body.append(filename,chips,n('p',detail));card.append(head,controls,UI.details('View exported fields and file information',body));cards.append(card);}
 const aside=n('aside',null,{class:'aside'});aside.append(n('h2','Choose the right file'));for(const [title,copy] of [['CSV · Check and analyze','Screening decisions, exclusion reasons or coding values for Excel and R.'],['RIS · Manage references','Import included bibliographic records into Zotero or another reference manager.'],['JSON · Reuse a coding scheme','Coding schemes and recorded coding values are separate files.'],['Markdown · Read notes','Read full-text quotations and notes by article and page.']]){const tip=n('div',null,{class:'tip'});tip.append(n('b',title),n('p',copy));aside.append(tip);}const layout=n('div',null,{class:'layout'});layout.append(panel,aside);exportPage.append(layout);const foot=n('div',null,{class:'footnote'});foot.append(UI.icon('shield'),n('span','Exporting does not change saved decisions, coding or task status. Team permissions still apply.'));exportPage.append(foot);
 UI.exportFeedback=(button,state,error)=>{if(!button?.dataset.ioAction)return;if(state==='idle'){button.replaceChildren(UI.icon('download'),n('span',button.dataset.ioAction));return;}button.replaceChildren(UI.icon(state==='busy'?'loader':state==='done'?'check':'download'),n('span',state==='busy'?'Generating file…':button.dataset.ioAction));button.querySelector('svg').classList.toggle('spin',state==='busy');const feedback=q('#'+button.id+'Feedback');feedback.textContent=state==='busy'?T('Generating file…'):state==='done'?T('Download started. Your browser controls the save location.'):error?T('Export failed. Retry after checking your connection.'):'';};
 let version='';function footer(){const f=q('.footer');if(f){f.setAttribute('translate','no');f.textContent='© 木笔ReviewFlow | '+T('版本 {0}',version||'—');}}
 api('/api/runtime').then(result=>{version=result.version||'';footer();}).catch(()=>footer());
 document.addEventListener('reviewflow:language-changed',()=>{document.querySelectorAll('.rf-import-page [data-io-text],.rf-export-page [data-io-text]').forEach(e=>e.textContent=T(e.dataset.ioText));footer();UI.tabRefresh.forEach(fn=>fn());});
 document.addEventListener('reviewflow:workspace-changed',()=>{updateContext();UI.tabRefresh.forEach(fn=>fn());updateReplacementOption();});document.addEventListener('reviewflow:task-context-changed',()=>{updateContext();UI.clearQueue();UI.resetPrompt();importTabs.select('report');updateReplacementOption();});updateContext();updateReplacementOption();footer();
})();
