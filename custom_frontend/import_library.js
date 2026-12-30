/* Imported source navigation, backed by the existing paged import records. */
(() => {
  'use strict';
  const panel = document.getElementById('io-import-report');
  if (!panel) return;
  const workspace = ImportExportWorkspace;
  const t = (key, ...args) => T('import.library.' + key, ...args);
  const enc = encodeURIComponent;
  const button = (text, fn, className = 'btn b-out sm') => el('button',
    {type:'button',class:className,text,onclick:fn});

  const uploads = el('div', {class:'rf-import-upload'}, ...panel.childNodes);
  const scopeTitle = el('h3', {});
  const sources = el('ul', {class:'rf-import-source-list'});
  const status = el('p', {class:'hint rf-import-library-status',role:'status',hidden:''});
  const add = button('', () => showUpload(true));
  const moreSources = button('', () => loadSources(true));
  const retry = button('', () => loadSources(), 'btn b-out sm rf-import-retry');
  const duplicateTitle = el('h3', {});
  const duplicates = el('dl', {class:'rf-import-duplicate-counts'});
  const duplicate = button('', () => openReview(false));
  const batchReview = button('', () => openReview(true));
  const viewTitle = el('h3', {id:'rf-import-selected-source'});
  const sourceStats = el('p', {class:'hint'});
  const manage = button('', event => {
    if (!chosen || !sameContext()) return;
    if (chosen.file.file_id) window.RFImportCorrections?.openFile(chosen.batchId,chosen.file.file_id,event.currentTarget);
    else window.WorkflowImports?.open(chosen.batchId);
  });
  const header = el('header', {class:'rf-import-record-heading'},
    el('div', {}, viewTitle, sourceStats),manage);
  const records = el('ol', {class:'rf-import-record-list'});
  const moreRecords = button('', () => loadRecords(true));
  const recordStatus = el('p', {class:'hint rf-import-library-status',role:'status',hidden:''});
  const retryRecords = button('', () => loadRecords(false));
  const reader = el('section', {class:'rf-import-records','aria-labelledby':viewTitle.id},
    header,recordStatus,retryRecords,records,moreRecords);
  const library = el('aside', {class:'rf-import-library'},
    el('div', {class:'rf-import-source-heading'},scopeTitle,add),status,retry,sources,moreSources,
    el('section', {class:'rf-import-duplicate-section'},duplicateTitle,duplicates,duplicate,batchReview));
  panel.append(el('div', {class:'rf-import-library-layout'},library,
    el('div',{class:'rf-import-library-main'},uploads,reader)));

  let scope = '', files = [], chosen = null, progress = null, summary = null, canManage = false;
  let sourceOffset = null, recordCursor = null, recordVersion, sourceRequest = 0, recordRequest = 0;
  let uploading = true, preferredKey = null, loaded = false;
  const context = () => S.user && S.task ? WorkflowControls.scope() : '';
  const sameContext = () => !!scope && context() === scope;
  const keyOf = entry => JSON.stringify([entry.batchId,entry.file.file_id ?? entry.file.file_index]);

  function message(node,text) {
    node.textContent = text;
    node.hidden = !text;
  }
  function openReview(batchView) {
    if (!sameContext()) return;
    if (batchView) window.WorkflowImports?.list();
    else window.WorkflowImports?.open(null);
  }
  function trash() {
    const svg = document.createElementNS('http://www.w3.org/2000/svg','svg');
    svg.setAttribute('viewBox','0 0 24 24');
    svg.setAttribute('aria-hidden','true');
    const path = document.createElementNS(svg.namespaceURI,'path');
    path.setAttribute('d','M4 7h16M9 7V4h6v3M7 7l1 13h8l1-13M10 10v6m4-6v6');
    svg.append(path);
    return svg;
  }
  function drawSources() {
    sources.replaceChildren(...files.map(entry => {
      const {file,date} = entry;
      const name = file.filename || T('Source not recorded');
      const row = el('li',{class:'rf-import-source-row'});
      const open = button('', () => openFile(entry),'rf-import-source-button');
      const number = Number.isInteger(file.identified_occurrences) ? file.identified_occurrences :
        Number.isInteger(file.parsed_rows) ? file.parsed_rows : '—';
      const time = date ? new Date(date) : null;
      const stamp = time && !Number.isNaN(time.valueOf())
        ? (typeof formatTaskDate==='function'?formatTaskDate(date):time.toLocaleString(RFLang.get(),{dateStyle:'short',timeStyle:'short'})) : '';
      const caption = el('span',{class:'rf-import-source-name',title:name,text:name,translate:'no'});
      if (stamp) caption.append(el('small',{text:stamp,title:String(date)}));
      open.append(caption,el('span',{class:'rf-import-source-count',text:number,
        title:t('row_count',number)}));
      open.dataset.sourceKey=keyOf(entry);
      row.append(open);
      if (canManage && file.file_id && number!==0) {
        const remove = button('', event => {
          if (sameContext()) window.RFImportCorrections?.openFile(entry.batchId,file.file_id,event.currentTarget,true);
        },'btn b-out sm rf-import-withdraw');
        remove.title=t('withdraw',name);
        remove.setAttribute('aria-label',remove.title);
        remove.append(trash());
        row.append(remove);
      }
      return row;
    }));
    markSelectedSource();
  }
  function markSelectedSource(){
    for(const entry of sources.querySelectorAll('.rf-import-source-button')){
      entry.setAttribute('aria-pressed',String(!uploading&&entry.dataset.sourceKey===preferredKey));
    }
  }
  function updateDuplicates() {
    const counts = [
      ['pending',progress?.pending_groups],['confirmed',progress?.confirmed_duplicate_groups],
      ['distinct',progress?.not_duplicate_groups]
    ];
    duplicates.replaceChildren(...counts.flatMap(([label,value])=>[
      el('dt',{text:t(label)}),el('dd',{text:Number.isInteger(value)?value:'—'})
    ]));
    const reviewCount=summary?.pending_candidate_groups;
    batchReview.textContent=Number.isInteger(reviewCount)?t('batch_count',reviewCount):t('batch');
  }
  function drawReaderHeader() {
    if (!chosen) return;
    viewTitle.textContent=chosen.file.filename||T('Source not recorded');
    const count=chosen.file.identified_occurrences;
    sourceStats.textContent=Number.isInteger(count)?t('row_count',count):'';
    manage.textContent=chosen.file.file_id?t('manage'):T('Review / resume');
  }
  function showUpload(focus=false) {
    uploading=true;
    uploads.hidden=false;
    reader.hidden=true;
    markSelectedSource();
    if(focus){
      const drop=document.getElementById('dropZone');
      if(drop){
        if(!drop.hasAttribute('tabindex'))drop.tabIndex=-1;
        drop.scrollIntoView({block:'nearest'});
        drop.focus({preventScroll:true});
      }
    }
  }
  workspace.showSourceUpload=showUpload;

  function openFile(entry) {
    if (!sameContext()) return;
    chosen=entry;
    preferredKey=keyOf(entry);
    uploading=false;
    reader.hidden=false;
    uploads.hidden=true;
    markSelectedSource();
    drawReaderHeader();
    loadRecords(false);
  }
  function appendRecords(items) {
    for (const entry of items) {
      const title = entry.title || T('Untitled record');
      const meta = [T('import_correction.row',entry.row_index),entry.doi].filter(Boolean).join(' · ');
      records.append(el('li',{},el('strong',{text:title,translate:'no'}),
        el('small',{text:meta}),el('span',{class:'rf-import-record-status',
          text:T('import_correction.' + entry.disposition)})));
    }
  }
  async function loadRecords(append=false) {
    const entry=chosen;
    if (!entry || !sameContext()) return;
    const ticket=++recordRequest;
    const valid=()=>sameContext() && ticket===recordRequest && !uploading && chosen===entry;
    if (!append) {
      recordCursor=null;
      records.replaceChildren();
    }
    moreRecords.hidden=true;
    retryRecords.hidden=true;
    if (!entry.file.file_id) {
      message(recordStatus,t('legacy'));
      return;
    }
    message(recordStatus,T('正在加载…'));
    globalThis.RFWait?.(recordStatus, recordStatus.textContent, append);
    const params=new URLSearchParams({file_id:entry.file.file_id,limit:'50',current_only:'true'});
    if (append && recordCursor) params.set('cursor',recordCursor);
    try {
      const result=await api(taskApi()+'/import-batches/'+enc(entry.batchId)+'/occurrences?'+params);
      if (!valid()) return;
      if (append && recordVersion!==result.context_version) return loadRecords(false);
      recordVersion=result.context_version;
      recordCursor=result.next_cursor;
      appendRecords(result.items||[]);
      message(recordStatus,records.children.length?'':t('empty_file'));
      moreRecords.hidden=!recordCursor;
    } catch (error) {
      if (!valid()) return;
      if (append && (error.code||error.errorCode)==='stale_cursor') return loadRecords(false);
      message(recordStatus,WorkflowControls.errorText(error));
      retryRecords.hidden=false;
    }
  }
  async function loadSources(append=false) {
    if (S.page!=='import' || !S.task || !S.user) return;
    const current=context();
    if (current!==scope) {
      scope=current;
      preferredKey=null; chosen=null; files=[]; progress=null; summary=null; sourceOffset=null;
      canManage=false; loaded=false;
      showUpload(); updateDuplicates();
    }
    const ticket=++sourceRequest;
    const valid=()=>sameContext() && ticket===sourceRequest;
    const base=taskApi(), query=scrQ();
    let offset=append?sourceOffset:0;
    if (offset==null) return;
    add.hidden=!canManage;
    retry.hidden=true;
    moreSources.hidden=true;
    message(status,T('正在加载…'));
    globalThis.RFWait?.(status, status.textContent, true);
    try {
      let response,incoming;
      do {
        response=await api(base+'/import-batches?limit=15&offset='+offset);
        if (!valid()) return;
        incoming=(response.batches||[]).flatMap(batch=>(batch.files||[])
          .filter(file=>file.identified_occurrences!==0)
          .map(file=>({file,batchId:batch.batch_id||batch.id,date:batch.created_at})));
        offset=response.next_offset;
      } while (!incoming.length && offset!=null);
      files=append?[...files,...incoming]:incoming;
      sourceOffset=response.next_offset;
      canManage=response.can_manage===true;
      add.hidden=!canManage;
      moreSources.hidden=sourceOffset==null;
      message(status,files.length?'':t('empty'));
      const selection=files.find(file=>keyOf(file)===preferredKey);
      if (!loaded && files.length) openFile(files[0]);
      else if (!uploading && !append && files.length) openFile(selection||files[0]);
      else if (!files.length) {
        chosen=null;
        preferredKey=null;
        records.replaceChildren();
        showUpload();
      }
      loaded=true;
      drawSources();
    } catch (error) {
      if (!valid()) return;
      message(status,WorkflowControls.errorText(error));
      retry.hidden=false;
    }
    if (append || !valid()) return;
    const results=await Promise.allSettled([
      api(base+'/title-duplicate-reviews'+query+(query?'&':'?')+'limit=1&offset=0'),
      api(base+'/import-review-summary')
    ]);
    if (!valid()) return;
    progress=results[0].status==='fulfilled'?results[0].value.progress:null;
    summary=results[1].status==='fulfilled'?results[1].value:null;
    updateDuplicates();
  }
  function relabel() {
    scopeTitle.textContent=t('sources');
    duplicateTitle.textContent=t('duplicates');
    add.textContent=t('add');
    retry.textContent=retryRecords.textContent=T('Retry / refresh');
    moreSources.textContent=t('more_sources');
    moreRecords.textContent=t('more_rows');
    duplicate.textContent=t('review');
    updateDuplicates();
    drawSources();
    drawReaderHeader();
  }
  for (const event of ['reviewflow:task-context-changed','reviewflow:import-completed']) {
    document.addEventListener(event,()=>loadSources());
  }
  document.addEventListener('reviewflow:workspace-changed',event=>{
    if (event.detail==='import') loadSources();
  });
  document.addEventListener('reviewflow:language-changed',()=>{
    relabel();
    if (!uploading) loadRecords(false);
  });
  showUpload();
  relabel();
  loadSources();
})();
