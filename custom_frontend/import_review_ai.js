/* Suggestions and key settings for the import review workspace. */
const RFImportAIConfidence = (() => {
  const HIGH_CONFIDENCE = 0.9;
  function confidenceGrade(row) {
    if (row?.degraded) return 'gray';
    if (row?.verdict === 'unsure') return 'amber';
    if (row?.verdict !== 'same' || typeof row.confidence !== 'number') return null;
    if (row.confidence >= HIGH_CONFIDENCE) return 'green';
    return row.confidence >= 0.6 ? 'amber' : null;
  }
  function* bulkChunks(actions) {
    for (let offset = 0; offset < actions.length; offset += 100) {
      yield actions.slice(offset, offset + 100);
    }
  }
  function reviewIdentity(ref) {
    return JSON.stringify([ref.batch_id,ref.kind,ref.item_id]);
  }

  function providerFailure(row) {
    return row?.warnings?.some(key=>['provider_error','provider_unavailable','provider_response_not_json'].includes(key));
  }

  // Keep the server's limit per request. Each item may itself make a paid model call.
  async function runBatches(refs,{size,valid,send,receive}) {
    const width=Math.max(1,Math.min(20,Math.floor(size)||1));
    for(let start=0;start<refs.length;start+=width){
      if(!valid())return 'stopped';
      const items=refs.slice(start,start+width);
      const result=await send(items);
      if(!valid())return 'stopped';
      const rows=result?.suggestions;
      if(result?.read_only!==true||!Array.isArray(rows)||rows.length!==items.length||
         rows.some((row,i)=>!row||reviewIdentity(row)!==reviewIdentity(items[i])))return 'invalid';
      receive(rows);
      if(rows.some(providerFailure))return 'provider';
    }
    return 'complete';
  }

  function reviewGroups(entries) {
    const groups={manual:[],duplicate:[],fill:[],keep:[]},seen=new Set(),overlap=new Set();
    for(const {row} of entries){
      for(const ref of row?.batch_review?.touches||[]){
        if(seen.has(ref))overlap.add(ref);
        seen.add(ref);
      }
    }
    for(const entry of entries){
      const {ref,row}=entry,plan=row?.batch_review,action=plan?.action;
      const duplicate=plan?.operation==='duplicate';
      const safe=plan?.eligible===true&&confidenceGrade(row)==='green'&&row.confidence<=1&&
        !row.warnings?.length&&reviewIdentity(row)===reviewIdentity(ref)&&
        (duplicate||plan.operation==='fill'||plan.operation==='keep')&&
        ref.kind===(duplicate?'duplicate_group':'metadata_diff')&&
        action?.kind===(duplicate?'candidate':'metadata')&&action.id===ref.item_id&&
        Number.isInteger(row.audit_id)&&action.ai_suggestion_id===String(row.audit_id)&&
        /^[0-9a-f]{64}$/.test(action.ai_preview_digest)&&
        Array.isArray(plan.touches)&&plan.touches.length>0&&!plan.touches.some(key=>overlap.has(key));
      groups[safe?plan.operation:'manual'].push(entry);
    }
    return groups;
  }
  return {confidenceGrade,bulkChunks,runBatches,reviewGroups,providerFailure};
})();
if (typeof module === 'object' && module.exports) module.exports = RFImportAIConfidence;
(function () {
  'use strict';
  if (typeof window === 'undefined') return;
  const {confidenceGrade,bulkChunks,runBatches,reviewGroups,providerFailure}=RFImportAIConfidence;
  const U=ImportExportWorkspace,W=WorkflowControls,n=U.node,l=U.literal,b=U.button;
  const apiPath=()=>taskApi()+'/import-review/ai-assist';
  const ui='import.review.ai.',lang='import_ai_assist.',merge='import_merge.conflict.';
  const fieldLabels={title:'Title',authors:'Authors',year:'Year',journal:'Journal',doi:'DOI',abstract:'Abstract',item_type:'Record type',url:'URL'};
  const warningKeys={
    low_confidence:'low_confidence',confidence_missing:'confidence_missing',invalid_verdict:'invalid_verdict',
    provider_response_not_json:'parse_failed',provider_error:'provider_error',provider_unavailable:'provider_unavailable',
    field_pick_dropped:'field_picks_ignored',field_picks_invalid:'field_picks_ignored',field_picks_incomplete:'field_picks_incomplete',
    decision_response_invalid:'decision_response_invalid',decision_kind_not_supported:'decision_kind_not_supported'
  };
  const crossCheckWarnings={
    cross_check_unavailable:'第二个 AI 来源不可用。',
    cross_check_second_failed:'第二个 AI 来源调用失败。',
    cross_check_disagree:'两个 AI 来源的判定不一致。',
    cross_check_weak:'请核对依据后逐条处理。'
  };
  const verdicts=new Set(['same','different','unsure']);
  let settings=null,settingsError=null,loading=null,epoch=0,submitting=false,counts=null,authDenied=false;
  const suggestions=new Map(),audits=new Map(),selected=new Map(),conflicts=new Map();
  const requestedKeepers=new WeakMap(),appliedByBatch=new Map(),selectedTitles=new Map(),keyDrafts=new Map();
  let activeRequest=null,scorecardCache=null;
  const detailState=new Map();
  const scopeKey=()=>W.scope()+':'+epoch;
  const identity=item=>JSON.stringify([item.batch_id,item.kind,item.item_id]);
  const available=()=>settings?.enabled===true&&settings.has_key===true;
  const maxItems=()=>Math.min(20,Number(settings?.max_items)||20);
  const message=error=>W.errorText(error);
  const fieldLabel=field=>T(fieldLabels[field]||'Field');

  function reference(batchId,item,pendingOnly=false){
    if(!batchId||item.legacy||item.kind==='identity_conflict')return null;
    if(item.members&&(!pendingOnly||['pending','undecided'].includes(item.status))){
      return {batch_id:batchId,kind:'duplicate_group',item_id:item.review_id};
    }
    if(item.metadata&&(!pendingOnly||item.metadata.action==null||item.metadata.action==='pending')){
      return {batch_id:batchId,kind:'metadata_diff',item_id:item.record_id};
    }
    return null;
  }

  async function load(){
    const scope=scopeKey();
    if(loading?.scope===scope)return loading.promise;
    const request={scope,promise:null};
    request.promise=(async()=>{
      const before=JSON.stringify([settings,settingsError]);
      try{
        const result=await api(apiPath()+'/settings');
        if(scope!==scopeKey())return false;
        settings=result;settingsError=null;authDenied=false;
      }catch(error){
        if(scope!==scopeKey())return false;
        settings=null;
        authDenied=error.status===403&&!error.messageKey;
        settingsError=message(error);
        if(authDenied&&S.page==='import'&&typeof go==='function'){
          toast(settingsError,'warn');
          void go('home',{guarded:true});
          if(typeof loadTasks==='function')void loadTasks().catch(W.error);
        }
      }finally{if(loading===request)loading=null;}
      return before!==JSON.stringify([settings,settingsError]);
    })();
    loading=request;
    return request.promise;
  }

  function disclosure(conflict=false,batch=false){
    const keys=settings?.sent_fields||[];
    const fields=keys.filter(key=>Object.hasOwn(fieldLabels,key)).map(fieldLabel).join(' · ');
    return [
      T(lang+'disclosure.title'),
      T(lang+'disclosure.sent_fields',{fields}),
      T(lang+'disclosure.never_sent'),
      batch?T('点击生成或继续后，系统按批次发送所选项目。'):T(lang+'disclosure.explicit_trigger'),
      ...(batch?[T('重试可能增加费用。取消后，已发送的请求仍可能计费。')]:[]),
      ...(batch&&settings?.key_source==='env'?[]:[T(lang+'disclosure.'+(settings?.key_source==='shared'?'byok_shared':'byok_personal'))]),
      T(lang+'disclosure.low_confidence'),
      T(lang+'disclosure.audit'),
      batch?T('勾选同类项并确认后才会保存。疑点需逐条处理。'):T(lang+'disclosure.confirm_required'),
      ...(conflict?[T(ui+'conflict_disclosure')]:[])
    ];
  }

  function dialog(host,title){
    const panel=n('dialog',null,{class:'rf-import-ai-dialog','aria-label':T(title)});
    const dismiss=b('Close',()=>panel.close());
    const content=n('div'),status=n('p',null,{role:'status',class:'hint'}),actions=n('div',null,{class:'buttons'});
    const header=n('header'),body=n('div',null,{class:'rf-import-ai-dialog-body'});
    header.append(n('h2',title),dismiss);
    body.append(content,status);
    panel.append(header,body,actions);
    let pending=false;
    panel.addEventListener('cancel',event=>{if(pending)event.preventDefault();});
    panel.addEventListener('close',()=>panel.remove(),{once:true});
    host.append(panel);
    panel.showModal();
    dismiss.focus();
    return {panel,content,status,actions,lock(value){pending=value;dismiss.disabled=value;},close(){panel.close();}};
  }

  function showDisclosure(parent,conflict=false,batch=false){
    const list=n('ul',null,{class:'rf-import-ai-disclosure'});
    for(const line of disclosure(conflict,batch))list.append(l('li',line));
    parent.append(list);
  }

  function settingsDialog(host,redraw){
    const view=dialog(host,ui+'settings'),scope=scopeKey();
    let snapshot=settings;
    const enable=!snapshot.enabled;
    if(enable)showDisclosure(view.content);
    const change=b(ui+(enable?'enable':'disable'),async()=>{
      if(scope!==scopeKey())return;
      change.disabled=true;view.lock(true);
      try{
        const result=await api(apiPath()+'/settings',{method:'PUT',body:{expected_version:snapshot.version,enabled:enable}});
        if(scope!==scopeKey())return;
        settings=result;settingsError=null;
        view.close();redraw();
      }catch(error){
        if(scope!==scopeKey())return;
        view.status.textContent=message(error);
        if(error.messageKey===lang+'settings_version_conflict'||error.messageKey===lang+'settings_owner_only'){
          await load();
          view.panel.addEventListener('close',redraw,{once:true});
          if(error.messageKey===lang+'settings_version_conflict'&&settings?.can_manage){
            snapshot=settings;
            if(settings.enabled===enable){view.close();redraw();return;}
            change.textContent=T('已刷新设置，重试更改');
            change.disabled=false;
          }
          return;
        }
        change.disabled=false;
      }finally{view.lock(false);}
    },'primary');
    view.actions.append(change);
  }

  function selectionDialog(host,batchId,items,all,redraw,refresh,currentKeeper,candidates){
    const refs=items.map(item=>[item,reference(batchId,item,true)]).filter(([,ref])=>ref);
    const allItems=candidates.map(item=>[item,reference(batchId,item,true)]).filter(([,ref])=>ref);
    for(const [item,ref] of allItems)selectedTitles.set(identity(ref),item.members?.[0]?.article?.title||item.members?.[0]?.record?.article?.title||item.article?.title||item.original?.title||T('Untitled record'));
    const known=refs.map(([,ref])=>ref);
    if(all)for(const ref of known)selected.set(identity(ref),ref);
    const view=dialog(host,ui+'entry');
    showDisclosure(view.content);
    const list=n('div',null,{class:'rf-import-ai-selection'}),outside=n('div',null,{class:'rf-import-ai-outside'});
    view.content.append(n('p','请选择本页项目。其他页面已选的项目列于下方。'));
    const clear=b('清空本批次选择',()=>{for(const [key,ref] of selected)if(ref.batch_id===batchId)selected.delete(key);for(const input of list.querySelectorAll('input'))input.checked=false;update();});
    const indicator=n('p',null,{role:'status'});
    for(const [item,ref] of refs){
      const key=identity(ref),checkbox=n('input',null,{type:'checkbox',checked:selected.has(key)});
      const label=n('label');
      checkbox.onchange=()=>{
        if(checkbox.checked)selected.set(key,ref);else selected.delete(key);
        update();
      };
      label.append(checkbox,l('span',item.members?.[0]?.article?.title||item.members?.[0]?.record?.article?.title||item.article?.title||item.original?.title||T('Untitled record')));
      list.append(label);
    }
    const crossCheck=n('input',null,{type:'checkbox','aria-describedby':'rf-import-cross-check-help'});
    const crossLabel=n('label');
    crossLabel.append(crossCheck,n('span','双源交叉验证'));
    view.content.append(indicator,clear,list,outside,crossLabel,n('p','个人与任务共享的通用模型 API Key 须来自不同厂商。两项判定一致时提高置信度，不一致时标记为不确定。',{
      class:'hint',id:'rf-import-cross-check-help'
    }));
    view.content.append(n('p','仅适用于重复组。个人与任务共享的通用模型 API Key 须来自不同厂商。系统无法预先核验第二个 AI 来源的状态。该来源不可用时，仅返回主要来源的结果。',{class:'hint'}),b(ui+'keys',()=>{view.close();keyDialog(host,redraw);}));
    const selectedRefs=()=>[...selected.values()].filter(ref=>ref.batch_id===batchId);
    const generate=b(ui+'generate',async()=>{
      const refs=selectedRefs();
      if(refs.length===0||refs.length>maxItems())return;
      const keepers=new Map();
      for(const [item,ref] of allItems){
        if(ref.kind==='duplicate_group')keepers.set(identity(ref),currentKeeper(item));
      }
      await request(view,generate,refs,result=>{
        for(const ref of refs)selected.delete(identity(ref));
        const originals=new Map(allItems.map(([item,ref])=>[identity(ref),item]));
        for(const row of result.suggestions||[]){
          requestedKeepers.set(row,keepers.get(identity(row)));
          if(row.batch_review)rememberReview(originals.get(identity(row)),row);
        }
        counts={batchId,values:result.counts};
      },redraw,refresh,!crossCheck.disabled&&crossCheck.checked);
      if(view.panel.open)crossCheck.disabled=!selectedRefs().some(ref=>ref.kind==='duplicate_group');
    },'primary');
    generate.title=disclosure().join('\n');
    view.actions.append(generate);
    function update(){
      const size=selectedRefs().length;
      crossCheck.disabled=!selectedRefs().some(ref=>ref.kind==='duplicate_group');
      indicator.textContent=T(ui+'selected',{n:size,max:maxItems()});
      const current=new Set(known.map(identity)),hidden=selectedRefs().filter(ref=>!current.has(identity(ref)));
      outside.replaceChildren();
      if(hidden.length){
        outside.append(l('h3',T('其他页面已选：{0} 项',hidden.length)));
        for(const ref of hidden){const label=n('label'),check=n('input',null,{type:'checkbox',checked:true});check.onchange=()=>{selected.delete(identity(ref));update();};label.append(check,l('span',selectedTitles.get(identity(ref))||String(ref.item_id)));outside.append(label);}
      }
      clear.disabled=!size;
      view.status.textContent=size>maxItems()?T(lang+'too_many_items',{max_items:maxItems()}):'';
      generate.disabled=!size||size>maxItems()||submitting;
    }
    update();
  }

  async function request(view,generate,items,apply,redraw,refresh,crossCheck=false){
    if(submitting||!available())return;
    const scope=scopeKey(),controller=new AbortController(),started=Date.now();
    activeRequest=controller;submitting=true;generate.disabled=true;
    const inputs=[...view.panel.querySelectorAll('input,select')],disabled=inputs.map(input=>input.disabled);
    for(const input of inputs)input.disabled=true;
    const cancel=b('取消等待',()=>{controller.abort();view.close();});
    const cancelOnClose=()=>controller.abort();
    view.panel.addEventListener('close',cancelOnClose,{once:true});
    view.actions.append(cancel);
    const progress=()=>{view.status.textContent=T('正在请求 {0} 项 AI 建议 · 已等待 {1} 秒',items.length,Math.floor((Date.now()-started)/1000));};
    const notice=n('p','可取消等待；已发送的请求仍可能在服务端完成并记入审计。',{class:'hint'});
    view.content.append(notice);progress();
    const timer=setInterval(progress,1000);
    try{
      const result=await api(apiPath(),{method:'POST',signal:controller.signal,body:{items,cross_check:crossCheck}});
      if(scope!==scopeKey()||controller.signal.aborted||!view.panel.open)return;
      for(const row of result.suggestions||[]){
        if(row.audit_id!=null)audits.set(row.audit_id,row);
        if(row.kind!=='merge_conflict')suggestions.set(identity(row),row);
      }
      apply(result);view.close();
    }catch(error){
      if(scope!==scopeKey()||controller.signal.aborted||!view.panel.open)return;
      const key=error.messageKey;
      view.status.textContent=message(error);
      if([lang+'disabled',lang+'key_missing','coding.collaboration_owner_unset',lang+'owner_required'].includes(key)||(error.status===403&&!key)){
        await load();view.panel.addEventListener('close',redraw,{once:true});
      }else if([lang+'item_not_found',lang+'item_unavailable'].includes(key)){
        for(const item of items)selected.delete(identity(item));
        view.actions.append(b('Refresh',()=>{view.close();refresh();}));
      }else if(key===lang+'too_many_items'){
        for(const item of items.slice(maxItems()))selected.delete(identity(item));
        view.panel.addEventListener('close',redraw,{once:true});
      }
    }finally{
      clearInterval(timer);cancel.remove();notice.remove();view.panel.removeEventListener('close',cancelOnClose);
      if(activeRequest===controller)activeRequest=null;
      if(scope===scopeKey()){
        submitting=false;generate.disabled=!available();
        inputs.forEach((input,index)=>{input.disabled=disabled[index];});
        if(!view.panel.open)redraw();
      }
    }
  }

  function rowSuggestion(batchId,item){
    const ref=reference(batchId,item);
    const row=ref?suggestions.get(identity(ref)):null;
    return row&&snapshots.has(row)&&snapshots.get(row)!==batchSnapshot(item)?null:row;
  }

  function badge(batchId,item){
    const ref=reference(batchId,item);
    const row=rowSuggestion(batchId,item)||[...conflicts.values()].find(entry=>
      ref?.kind==='duplicate_group'&&entry.row.batch_id===batchId&&entry.row.item_id===ref.item_id&&
      entry.fingerprint===JSON.stringify(item.members))?.row;
    if(!row)return null;
    if(row.batch_review&&!row.batch_review.eligible&&confidenceGrade(row)==='green'){
      return l('span',T('逐条核验'),{class:'badge rf-import-ai-badge amber'});
    }
    const grade=confidenceGrade(row)||(row.verdict==='different'?'neutral':'amber');
    const label={green:'高置信（≥0.90）',amber:'待复核（置信度 ≥0.60 且 <0.90，或判定为不确定）',gray:'已降级'}[grade];
    const text=[verdicts.has(row.verdict)?T(lang+'verdict.'+row.verdict):T('待复核'),typeof row.confidence==='number'?row.confidence.toFixed(2):'',grade==='green'?T('高置信（≥0.90）'):grade==='amber'?T('待复核'):grade==='gray'?T('已降级'):''].filter(Boolean).join(' · ');
    return l('span',text,{class:'badge rf-import-ai-badge '+grade,title:label?T(label):text});
  }

  function summary(row,link=true){
    const section=n('section',null,{class:'rf-import-ai-suggestion'});
    if(verdicts.has(row.verdict))section.append(n('strong',lang+'verdict.'+row.verdict));
    if(typeof row.confidence==='number')section.append(l('span',T(lang+'confidence',{value:row.confidence.toFixed(2)})));
    if(row.rationale_zh)section.append(l('p',row.rationale_zh,{class:'rf-import-ai-rationale'}));
    const warnings=new Set((row.warnings||[]).map(token=>Object.hasOwn(crossCheckWarnings,token)?crossCheckWarnings[token]:
      lang+'degraded.'+(Object.hasOwn(warningKeys,token)?warningKeys[token]:'generic')));
    for(const warning of warnings)section.append(n('p',warning,{class:'hint'}));
    if(link&&row.audit_id!=null)section.append(b(ui+'audit',()=>openAudit(section.closest('#wf-import-review'),row.audit_id)));
    return section;
  }

  function openAudit(host,id){
    if(!host)return;
    const scope=scopeKey(),view=dialog(host,ui+'audit');
    view.status.textContent=T('Loading…');
    api(apiPath()+'/audit/'+encodeURIComponent(id)).then(audit=>{
      if(scope!==scopeKey()||!view.panel.open)return;
      view.status.textContent='';
      view.content.append(l('p',[audit.model,audit.prompt_version].filter(Boolean).join(' · ')),summary(audit,false));
      if(audit.fields?.length){
        const headings=[merge+'column.field',merge+'source.rule',merge+'source.ai',ui+'audit_human'];
        const {wrap,body}=makeTable(headings);
        for(const field of audit.fields){
          const row=n('tr');
          const final=field.human_final===null||field.undone?T(ui+'audit_pending'):(field.human_final_value??'—');
          row.append(l('th',fieldLabel(field.field),{scope:'row'}),
            l('td',pickLabel(field,field.rule_pick)),l('td',pickLabel(field,field.ai_pick)),l('td',final));
          body.append(row);
        }
        view.content.append(wrap);
      }
      view.actions.append(b(ui+'audit_export',()=>{
        const url=URL.createObjectURL(new Blob([JSON.stringify(audit,null,2)],{type:'application/json'}));
        const link=n('a',null,{href:url,download:'import-ai-audit-'+audit.audit_id+'.json'});
        link.click();
        setTimeout(()=>URL.revokeObjectURL(url),1000);
      }));
    }).catch(error=>{
      if(scope===scopeKey()&&view.panel.open)view.status.textContent=message(error);
    });
  }

  function makeTable(headings){
    const wrap=n('div',null,{class:'table-wrap rf-import-ai-table'}),table=n('table'),head=n('thead'),header=n('tr'),body=n('tbody');
    for(const heading of headings)header.append(n('th',heading,{scope:'col'}));
    head.append(header);table.append(head,body);wrap.append(table);
    return {wrap,body};
  }

  function pickLabel(field,pick){
    return pick==='left'?(field.left||'—'):pick==='right'?(field.right||'—'):'—';
  }

  function conflictKey(ref,keeper){
    return JSON.stringify([identity(ref),keeper?.keeper_key||null,keeper?.keeper_record_id||null]);
  }

  function conflict({batchId,item,keeper,busy,redraw,refresh,apply}){
    if(!available()||!item.members.some(member=>member.ref_type==='record'&&member.ref_id!==keeper.keeper_record_id))return null;
    const ref={batch_id:batchId,kind:'merge_conflict',item_id:item.review_id,...keeper};
    const key=conflictKey(ref,keeper),fingerprint=JSON.stringify(item.members);
    const previous=conflicts.get(key);
    const result=previous?.fingerprint===fingerprint?previous:null;
    const box=n('section',null,{class:'rf-import-ai-conflict'});
    const generate=b(ui+'conflicts',()=>{
      const view=dialog(box.closest('#wf-import-review'),ui+'conflicts');
      showDisclosure(view.content,true);
      const submit=b(ui+'generate',()=>request(view,submit,[ref],response=>{
        const row=response.suggestions?.find(entry=>conflictKey(entry,entry.keeper)===key);
        if(row)conflicts.set(key,{row,picks:Object.create(null),fingerprint});
      },redraw,refresh),'primary');
      submit.title=disclosure(true).join('\n');
      view.actions.append(submit);
    });
    generate.title=disclosure(true).join('\n');
    generate.disabled=busy||submitting;
    box.append(generate);
    if(!result)return box;
    const {row,picks}=result;
    box.append(n('h4',merge+'title'),summary(row));
    if(!row.fields?.length){box.append(n('p',ui+'no_conflicts'));return box;}
    const headings=['field','keeper','merged','prefill','source','rationale','editable'].map(name=>merge+'column.'+name);
    const {wrap,body}=makeTable(headings);
    for(const field of row.fields){
      const tr=n('tr'),name=fieldLabel(field.field);
      const candidates=field.candidates?.length?field.candidates:field.right_record_id?[{record_id:field.right_record_id,value:field.right}]:[];
      const merged=n('td');
      for(const candidate of candidates){
        const source=item.members.find(member=>member.ref_id===candidate.record_id);
        const title=source?.record?.article?.title||source?.article?.title||candidate.record_id;
        merged.append(l('p',title+' · '+(candidate.value||'—')));
      }
      const rationale=n('td');
      const reason=field.rationale_key?T(field.rationale_key):'';
      rationale.append(l('p',reason&&reason!==field.rationale_key?reason:field.rationale));
      if(['url','item_type'].includes(field.field))rationale.append(n('small',merge+'not_sent',{class:'badge'}));
      const select=n('select',null,{'aria-label':name});
      select.append(n('option',merge+'column.keeper',{value:'keeper'}));
      for(const candidate of candidates)select.append(l('option',candidate.value||'—',{value:candidate.record_id}));
      select.value=picks[field.field]||(!row.degraded&&field.prefill==='right'?field.right_record_id:'keeper');
      if(!select.value)select.value='keeper';
      select.disabled=busy;
      select.onchange=()=>{picks[field.field]=select.value;};
      const choice=n('td');choice.append(select);
      tr.append(l('th',name,{scope:'row'}),l('td',field.left||'—'),merged,
        field.fallback==='default'?n('td',merge+'fallback_default'):l('td',pickLabel(field,field.prefill)),
        field.source==='rule'||field.source==='ai'?n('td',merge+'source.'+field.source):l('td','—'),rationale,choice);
      body.append(tr);
    }
    box.append(wrap,n('p',merge+'confirm_hint',{class:'hint'}));
    const confirm=b(row.degraded?'Confirm duplicate and retain selected':merge+'apply_all',()=>{
      const changes=Object.create(null);
      for(const field of row.fields){
        if(Object.hasOwn(picks,field.field))changes[field.field]=picks[field.field];
        else if(!row.degraded&&field.prefill){
          changes[field.field]=field.prefill==='left'?'keeper':field.right_record_id;
        }
      }
      return apply({conflict_picks:changes,ai_suggestion_id:String(row.audit_id)});
    },row.degraded?'soft':'primary');
    confirm.disabled=busy;
    box.append(confirm);
    return box;
  }

  function keyDialog(host,redraw){
    const view=dialog(host,ui+'keys'),scope=scopeKey(),keys=window.RFAIProviders;
    const personal='/api/ai/key',shared=taskApi()+'/ai-suggest/shared-key';
    const owner=settings?.can_manage===true,forms=new Map();
    let changed=false;
    const draftId=(endpoint,kind)=>scope+':'+endpoint+':'+kind;
    function captureDrafts(){
      for(const [id,form] of forms)keyDrafts.set(id,{values:form.inputs.map(input=>input.type==='checkbox'?input.checked:input.value),wizards:keys.snapshotWizards?.(form.section)});
    }
    view.panel.addEventListener('close',()=>{
      if(scope!==scopeKey())return;
      captureDrafts();if(changed)redraw();
    },{once:true});
    view.status.textContent=T('Loading…');
    void renderForms().then(()=>{if(scope===scopeKey()&&view.panel.open)view.status.textContent='';});

    async function renderForms(){
      const [personalMeta,sharedMeta]=await Promise.allSettled([api(personal),owner?api(shared):Promise.resolve(null)]);
      if(scope!==scopeKey()||!view.panel.open)return;
      forms.clear();view.content.replaceChildren();
      renderSection(personal,personalMeta,false);
      if(owner)renderSection(shared,sharedMeta,true);
    }
    function renderSection(endpoint,result,isShared){
      view.content.append(n('h3',isShared?'任务共享 API Key（全员可用）':'个人 API Key（全局）'));
      if(result.status==='rejected'){view.content.append(l('p',message(result.reason)));return;}
      const aggregate=isShared&&!result.value?.llm&&!result.value?.decision;
      if(aggregate)view.content.append(n('p','暂时无法获取共享 API Key 的详细状态，无法显示各项配置的服务商、模型和用量。',{class:'hint'}));
      for(const kind of ['llm','decision'])view.content.append(keyForm(endpoint,keys.slot(result.value,kind),isShared,kind,aggregate));
    }
    function keyForm(endpoint,meta,isShared,kind,aggregate){
      const id=draftId(endpoint,kind),section=n('section',null,{class:'rf-import-key-form'});
      section.append(n('h4',kind==='llm'?'通用模型 API Key':'决策模型 API Key'));
      if(!aggregate)section.append(n('p',ui+(meta?.configured?'key_present':'key_absent')));
      keys.appendMeta(section,meta);
      const actions=n('div',null,{class:'buttons'}),status=n('p',null,{role:'status',class:'hint'});
      const addTest=()=>actions.append(keys.testButton({endpoint,kind,status}));
      if(meta?.source==='env'){addTest();section.append(actions,status);return section;}
      const provider=n('input',null,{class:'input',maxlength:'50',translate:'no'});
      const secret=n('input',null,{class:'input',type:'password',autocomplete:'new-password',minlength:'8',maxlength:'4096',translate:'no'});
      const url=n('input',null,{class:'input',maxlength:'500',translate:'no'}),model=n('input',null,{class:'input',maxlength:'100',translate:'no'}),verify=n('input',null,{type:'checkbox'});
      provider.value=meta?.provider||'';url.value=meta?.base_url||'';model.value=meta?.model||'';
      const wizard=keys.mount({kind,provider,baseUrl:url,model,format:meta?.format,draftName:id});
      const inputs=[provider,secret,url,model,verify];
      const add=(label,input)=>{input.setAttribute('aria-label',T(label));const control=n('label');control.append(n('span',label),input);section.append(control);};
      section.append(wizard.element);
      if(kind==='decision')section.append(n('p','决策模型 API Key 仅用于在导入复核时判断题录是否指向同一文献。AI 抽取建议和合并字段建议使用通用模型 API Key。',{class:'hint'}));
      add('自定义服务商 ID',provider);add('API Key（仅保存在数据目录）',secret);add('API 接口地址',url);add('模型 ID',model);add('保存前验证连通性',verify);
      const draft=keyDrafts.get(id);
      if(draft){inputs.forEach((input,index)=>{if(input.type==='checkbox')input.checked=!!draft.values[index];else input.value=draft.values[index]??'';});keys.restoreWizards?.(section,draft.wizards);}
      forms.set(id,{section,inputs,status});
      actions.append(b(isShared?'保存共享 API Key':'保存 API Key',()=>{
        if(!provider.value.trim()||!secret.value.trim()){status.textContent=T('服务商与 API Key 不能为空。');return;}
        return execute(id,async()=>{
          await api(endpoint,{method:'PUT',body:{provider:provider.value.trim(),key:secret.value,base_url:url.value.trim()||null,model:model.value.trim()||null,kind,format:wizard.getFormat(),verify:verify.checked}});
          await keysChanged(id);return T('已保存，可测试连接。');
        });
      },'primary'));
      if(meta?.configured||aggregate)addTest();
      if(meta?.configured||aggregate)actions.append(b(aggregate?'清除此槽配置':isShared?'删除共享 API Key':'删除 API Key',async()=>{
        const accepted=await RFConfirm({title:T('删除 API Key'),message:T(aggregate?'暂时无法获取共享 API Key 的详细状态。是否清除当前配置？其他配置不受影响。':isShared?'确认删除任务共享 API Key？':'确认删除个人 API Key？'),danger:true});
        if(!accepted||scope!==scopeKey()||!view.panel.open)return;
        return execute(id,async()=>{await api(endpoint+'?kind='+kind,{method:'DELETE'});await keysChanged(id);return T(aggregate?'清除请求已完成。':'已删除。');});
      }));
      section.append(actions,status);return section;
    }
    async function execute(id,action){
      if(scope!==scopeKey()||view.panel.getAttribute('aria-busy')==='true')return;
      captureDrafts();
      const controls=[...view.content.querySelectorAll('button,input,select')],disabled=controls.map(control=>control.disabled);
      view.panel.setAttribute('aria-busy','true');view.lock(true);
      for(const control of controls)control.disabled=true;
      forms.get(id).status.textContent=T('Saving…');
      try{const result=await action();if(scope===scopeKey()&&view.panel.open&&forms.has(id))forms.get(id).status.textContent=result;}
      catch(error){if(scope===scopeKey()&&view.panel.open&&forms.has(id))forms.get(id).status.textContent=message(error);}
      finally{view.panel.removeAttribute('aria-busy');view.lock(false);controls.forEach((control,index)=>{control.disabled=disabled[index];});}
    }
    async function keysChanged(id){
      if(scope!==scopeKey())return;
      changed=true;keyDrafts.delete(id);
      await Promise.all([load(),renderForms()]);
      if(scope===scopeKey())document.dispatchEvent(new Event('reviewflow:ai-keys-changed'));
    }
  }
  function reportDialog(host,batchId,batchName){
    const view=dialog(host,'导出 AI 使用报告'),scope=scopeKey();
    view.content.append(n('p','仅导出当前导入批次的 AI 使用记录。'),l('p',batchName||batchId));
    for(const format of ['csv','json']){
      view.actions.append(b(format.toUpperCase(),async()=>{
        view.lock(true);
        const buttons=[...view.actions.querySelectorAll('button')];
        for(const button of buttons)button.disabled=true;
        try{
          const params=new URLSearchParams({format,batch_id:batchId});
          const blob=await api(apiPath()+'/audit/export?'+params,{blob:true});
          if(scope!==scopeKey()||!view.panel.open)return;
          const url=URL.createObjectURL(blob);
          n('a',null,{href:url,download:'import-ai-usage.'+format}).click();
          setTimeout(()=>URL.revokeObjectURL(url),1000);
          view.close();
        }catch(error){
          if(scope===scopeKey())view.status.textContent=message(error);
        }finally{
          view.lock(false);
          for(const button of buttons)button.disabled=false;
        }
      }));
    }
  }

  function scorecard(){
    const box=n('details',null,{class:'rf-plain-disclosure rf-import-ai-scorecard'});
    const body=n('div',null,{class:'rf-ai-metrics',role:'status'});
    const scope=scopeKey();
    box.append(n('summary','AI-人工一致率'),n('p','统计范围：当前任务的已判定样本。',{class:'hint'}),body);
    box.open=detailState.get('scorecard')===true;
    box.addEventListener('toggle',async()=>{
      if(!box.isConnected)return;
      detailState.set('scorecard',box.open);
      if(!box.open)return;
      body.textContent=T('Loading…');
      try{
        const version=W.version();
        const data=scorecardCache?.scope===scope&&scorecardCache.version===version?scorecardCache.data:await api(apiPath()+'/scorecard');
        if(scope===scopeKey())scorecardCache={scope,version,data};
        if(scope!==scopeKey()||!box.isConnected||!box.open)return;
        const byKind=data.by_kind||{};
        const percent=new Intl.NumberFormat(document.documentElement.lang||'en',{maximumFractionDigits:1});
        const rows=[
          ['AI-人工一致率',data.agreement_rate,data.total_compared],
          ['重复组',byKind.duplicate_group?.agreement_rate,byKind.duplicate_group?.total_compared],
          ['元数据差异',byKind.metadata_diff?.agreement_rate,byKind.metadata_diff?.total_compared],
          ['合并冲突字段',byKind.merge_conflict?.field_agreement_rate,byKind.merge_conflict?.fields_compared]
        ];
        if(rows.every(([,rate])=>rate==null)){
          body.textContent=T('暂无已判定样本');
          return;
        }
        body.replaceChildren(...rows.map(([title,rate,count])=>{
          const metric=n('div');
          metric.append(n('span',title),l('strong',rate==null?T('暂无已判定样本'):
            T('{0}% · {1} 个样本',percent.format(rate*100),count)));
          return metric;
        }));
      }catch(error){
        if(scope===scopeKey()&&box.isConnected)body.textContent=message(error);
      }
    });
    return box;
  }

  const memberKeeper=member=>member.ref_type==='active'?{keeper_key:member.ref_id}:{keeper_record_id:member.ref_id};
  const keeperId=keeper=>keeper?.keeper_key||keeper?.keeper_record_id;
  const batchPath=batchId=>taskApi()+'/import-batches/'+encodeURIComponent(batchId);

  function bulkCandidates(batchId,items){
    const rows=[];
    for(const item of items){
      if(item.bulk_eligible!==true||reference(batchId,item,true)?.kind!=='duplicate_group')continue;
      const suggestion=rowSuggestion(batchId,item);
      const duplicate=confidenceGrade(suggestion)==='green'&&suggestion.audit_id!=null?suggestion:null;
      if(duplicate)rows.push({item,duplicate});
    }
    return rows;
  }

  function bulkPreview(host,batchId,rows,refresh,currentKeeper){
    const scope=scopeKey(),path=batchPath(batchId),view=dialog(host,'Confirm bulk review');
    let policyVersion=W.version(),applied=0,steps=0,failed=false;
    const list=n('div',null,{class:'bulk-list'}),entries=[];
    view.content.append(n('p','import.review.bulk_authority'),n('p','仅批量应用高置信的重复判定；合并字段建议请在阅读卡逐条确认。'),n('p','每次最多提交 100 项。分批提交时，仅可撤销最后一批成功提交的项目。',{class:'hint'}),list);
    const submit=b('Confirm bulk review',async()=>{
      if(scope!==scopeKey()||failed)return;
      const chosen=entries.filter(entry=>entry.check.checked&&!entry.done);
      if(!chosen.length||chosen.some(entry=>!entry.action))return;
      view.lock(true);submit.disabled=true;
      const controls=[...view.content.querySelectorAll('input,select')];
      for(const control of controls)control.disabled=true;
      view.status.textContent=T('已完成 {0}/{1} 项 · 分块 {2}/{3}',0,chosen.length,0,Math.ceil(chosen.length/100));
      try{
        let completed=0;
        for(const chunk of bulkChunks(chosen)){
          view.status.textContent=T('已完成 {0}/{1} 项 · 正在提交分块 {2}/{3}',completed,chosen.length,Math.floor(completed/100)+1,Math.ceil(chosen.length/100));
          const result=await api(path+'/bulk-review',{method:'POST',body:{
            expected_policy_version:policyVersion,actions:chunk.map(entry=>entry.action)
          }});
          if(scope!==scopeKey())return;
          policyVersion=result.policy_version;
          W.acceptImportVersion(policyVersion,W.scope());
          applied+=chunk.length;steps++;completed+=chunk.length;
          view.status.textContent=T('已完成 {0}/{1} 项 · 分块 {2}/{3}',completed,chosen.length,Math.ceil(completed/100),Math.ceil(chosen.length/100));
          appliedByBatch.set(batchId,{applied,steps,policyVersion});
          for(const entry of chunk){entry.done=true;entry.check.checked=false;}
        }
        view.close();
      }catch(error){
        if(scope!==scopeKey())return;
        const detail=error.messageKey==='import_merge.bulk_ineligible'&&error.params?.reason?
          ' '+T('importMerge.ineligible.'+error.params.reason):'';
        failed=error.status===409;
        view.status.textContent=[message(error)+detail,
          applied?T('部分操作已完成：已应用 {0} 条。',applied):'',
          failed?T('请刷新批次后重新预览。'):''].filter(Boolean).join(' ');
      }finally{
        view.lock(false);
        for(const entry of entries){
          entry.check.disabled=entry.select.disabled=entry.done;
        }
        updateSubmit();
      }
    },'primary');
    function updateSubmit(){
      const chosen=entries.filter(entry=>entry.check.checked&&!entry.done);
      submit.disabled=failed||!chosen.length||chosen.some(entry=>!entry.action);
    }
    for(const {item,duplicate} of rows){
      const active=item.members.filter(member=>member.ref_type==='active');
      const members=active.length?active:item.members;
      const title=member=>member?.article?.title||member?.record?.article?.title||member?.ref_id||T('Untitled record');
      const row=n('div'),check=n('input',null,{type:'checkbox',checked:true});
      const label=n('label');label.append(check,l('strong',title(item.members[0])));
      const select=n('select',null,{'aria-label':T('Retain selected record')});
      for(const member of members){const article=member.article||member.record?.article||{};select.append(l('option',[title(member),article.year,article.doi,'#'+String(member.ref_id).slice(-8)].filter(Boolean).join(' · '),{value:member.ref_id}));}
      const defaultId=requestedKeepers.get(duplicate)??currentKeeper(item);
      if(members.some(member=>member.ref_id===defaultId))select.value=defaultId;
      const choice=n('label');choice.append(n('span','Retain selected record'),select);
      const details=n('div'),entry={check,select,done:false,action:null};
      function update(){
        const member=members.find(candidate=>candidate.ref_id===select.value);
        const suggestion=duplicate;
        details.replaceChildren();
        entry.action=member&&suggestion?{
          kind:'candidate',id:item.review_id,...memberKeeper(member),ai_suggestion_id:String(suggestion.audit_id)
        }:null;
        if(suggestion)details.append(l('p',T(lang+'verdict.'+suggestion.verdict)+' · '+suggestion.confidence.toFixed(2)));
        updateSubmit();
      }
      check.onchange=updateSubmit;select.onchange=update;
      entries.push(entry);update();
      row.append(label,choice,details);list.append(row);
    }
    view.actions.append(submit);
    view.panel.addEventListener('close',()=>{if(scope===scopeKey()&&(applied||failed))void refresh();},{once:true});
  }

  let batchSwitch=false;
  const snapshots=new WeakMap();
  const batchLabels={
    manual:'逐条核验',duplicate:'确认重复',fill:'仅补空白字段',keep:'保留现有值'
  };
  function reviewSource(item){
    if(item.members)return item.members.map(member=>member.article||member.record?.article||{});
    return [item.metadata?.current||item.metadata?.before||{},item.metadata?.incoming||{}];
  }
  function batchSnapshot(item){
    return JSON.stringify([settings?.version,settings?.batch_profile,settings?.model,settings?.key_source,
      item.members?.map(m=>[m.ref_type,m.ref_id]),item.metadata?.canonical_key,
      reviewSource(item).map(article=>Object.keys(fieldLabels).map(key=>article[key]))]);
  }
  function rememberReview(item,row){
    if(item&&row.batch_review)snapshots.set(row,batchSnapshot(item));
    if(row.audit_id!=null)audits.set(row.audit_id,row);
    suggestions.set(identity(row),row);
  }
  function batchRows(batchId,items){
    const entries=[],added=new Set();
    for(const item of items){
      const ref=reference(batchId,item,true);
      if(!ref||!ref.item_id||added.has(identity(ref)))continue;
      added.add(identity(ref));
      const cached=suggestions.get(identity(ref));
      const row=cached&&snapshots.get(cached)===batchSnapshot(item)?cached:null;
      entries.push({ref,item,row});
    }
    return entries;
  }
  function batchDetails({item,row}){
    const plan=row.batch_review;
    const sources=plan?.sources||reviewSource(item).map(article=>({article}));
    const details=n('details',null,{class:'rf-batch-evidence'});
    details.append(n('summary','核对原始题录'));
    const grid=n('div',null,{class:'rf-batch-sources'});
    const keys=Object.keys(fieldLabels).filter(key=>sources.some(s=>s.article[key]));
    const different=new Set(keys.filter(key=>new Set(sources.map(s=>String(s.article[key]??''))).size>1));
    keys.sort((a,b)=>Number(different.has(b))-Number(different.has(a)));
    for(const [index,source] of sources.entries()){
      const name=item.members?T('题录 {0}',index+1):T(index?'导入的题录':'库中题录');
      const block=n('div');
      block.append(l('strong',source.retain?name+' · '+T('保留此条'):name));
      for(const key of keys){
        const line=n('p',null,{class:different.has(key)?'rf-batch-diff':''});
        line.append(l('strong',fieldLabel(key)+' '),l('span',String(source.article[key]??'')||'—',{dir:'auto'}));
        block.append(line);
      }
      grid.append(block);
    }
    details.append(grid);
    return details;
  }

  function cachedDecisionRows(batchId,items){
    const cached=batchRows(batchId,items).filter(entry=>entry.row);
    return reviewGroups(cached).duplicate;
  }

  function reviewDialog({host,batchId,items,canManage,redraw,refresh,openReviewItem,cachedOnly=false}){
    const scope=scopeKey(),path=batchPath(batchId),version=W.version();
    const profile=settings.batch_profile;
    const view=dialog(host,'AI 批量核验');
    view.panel.setAttribute('data-ai-batch','true');
    const entries=cachedOnly?cachedDecisionRows(batchId,items):batchRows(batchId,items);
    if(!entries.length){view.close();return;}
    const valid=()=>scope===scopeKey()&&view.panel.open&&view.panel.isConnected!==false&&S.page==='import';
    const intro=n('div',null,{class:'rf-batch-intro'}),results=n('div',null,{class:'rf-batch-results'});
    const privacy=n('details'),progress=l('p','',{role:'status'}),filter=n('div',null,{class:'rf-batch-tools'});
    const sourceKeys=new Map(),checks=new Set();
    let group=null,offset=0,busy=false,failed=false,leaving=false,controller=null;
    const step=(label,action,name,style)=>{
      const button=b(label,action,style);
      button.setAttribute('data-ai-step',name);
      return button;
    };
    privacy.append(n('summary','将发送哪些信息？'));
    showDisclosure(privacy,false,true);
    for(const [kind,key] of [['duplicate_group','重复组'],['metadata_diff','题录差异']]){
      const total=entries.filter(entry=>entry.ref.kind===kind).length;
      if(!total)continue;
      const box=n('input',null,{type:'checkbox',checked:true});
      const label=n('label');
      label.append(box,l('span',T(key)+' · '+total));filter.append(label);
      sourceKeys.set(kind,box);
      box.onchange=()=>{group=null;offset=0;checks.clear();updatePreview();};
    }
    intro.append(l('strong',settings.model||''));
    if(!cachedOnly)intro.append(filter,progress,privacy);
    view.content.append(intro,results);
    const chosen=()=>entries.filter(entry=>sourceKeys.get(entry.ref.kind)?.checked);
    const pending=()=>cachedOnly?[]:chosen().filter(entry=>!entry.row||providerFailure(entry.row));
    const closeAndRefresh=()=>{leaving=true;view.close();void refresh();};
    const retry=step('Refresh',closeAndRefresh,'refresh');
    const generate=step('生成核验建议',async()=>{
      if(busy||failed||submitting||!valid()||!available())return;
      const todo=pending();
      if(!todo.length)return;
      const index=new Map(todo.map(entry=>[identity(entry.ref),entry]));
      const request=new AbortController();
      controller=activeRequest=request;
      busy=submitting=true;group=null;offset=0;checks.clear();
      view.status.textContent='';
      updatePreview();
      const stillHere=()=>valid()&&!request.signal.aborted;
      try{
        const state=await runBatches(todo.map(entry=>entry.ref),{
          size:Math.min(5,maxItems()),valid:stillHere,
          send:items=>api(apiPath(),{method:'POST',signal:request.signal,body:{items,cross_check:false,batch_profile:profile}}),
          receive:rows=>{
            for(const row of rows){
              const entry=index.get(identity(row));
              entry.row=row;rememberReview(entry.item,row);
              selected.delete(identity(row));
            }
            updatePreview();
          }
        });
        if(!stillHere())return;
        if(state==='invalid')failed=true;
        view.status.textContent=state==='provider'?T('服务异常，已暂停。继续时只发送失败和未完成的项目。'):
          failed?T('请刷新批次后重新预览。'):'';
      }catch(error){
        if(!stillHere())return;
        failed=[400,403,404,409,422].includes(error.status);
        view.status.textContent=message(error)+' '+T(failed?'请刷新批次后重新预览。':
          '服务异常，已暂停。继续时只发送失败和未完成的项目。');
      }finally{
        if(activeRequest===request)activeRequest=null;
        if(controller===request)controller=null;
        if(scope===scopeKey()){
          busy=submitting=false;
          if(valid())updatePreview();else if(!leaving&&S.page==='import'&&host.isConnected!==false)redraw();
        }
      }
    },'generate','primary');
    const stop=step('取消等待',()=>{
      controller?.abort();
      view.status.textContent=T('可取消等待；已发送的请求仍可能在服务端完成并记入审计。');
    },'stop');
    const apply=step('Confirm bulk review',async()=>{
      if(!valid()||busy||failed||submitting||!canManage||group==='manual'||!checks.size||checks.size>100)return;
      const safe=reviewGroups(chosen().filter(entry=>entry.row))[group]||[];
      const targets=safe.filter(entry=>checks.has(entry));
      if(targets.length!==checks.size)return;
      busy=submitting=true;view.lock(true);apply.disabled=true;
      view.status.textContent=T('Saving…');
      updatePreview();
      try{
        const result=await api(path+'/bulk-review',{method:'POST',body:{
          expected_policy_version:version,actions:targets.map(entry=>entry.row.batch_review.action)
        }});
        if(scope!==scopeKey())return;
        W.acceptImportVersion(result.policy_version,W.scope());
        appliedByBatch.set(batchId,{applied:targets.length,steps:1,policyVersion:result.policy_version});
        for(const entry of targets)suggestions.delete(identity(entry.ref));
        checks.clear();
        closeAndRefresh();
      }catch(error){
        if(!valid())return;
        failed=true;checks.clear();
        for(const entry of targets)suggestions.delete(identity(entry.ref));
        view.status.textContent=message(error)+' '+T('请刷新批次后重新预览。');
      }finally{
        if(scope===scopeKey()){
          busy=submitting=false;view.lock(false);
          if(valid())updatePreview();
        }
      }
    },'apply','primary');
    function updateSubmit(){
      apply.disabled=busy||failed||!checks.size||checks.size>100;
      apply.textContent=T('确认所选 {0} 项',checks.size);
    }
    function reviewCards(list,rows,pageBox){
      const page=rows.slice(offset,offset+20);
      const syncPageBox=()=>{
        if(!pageBox)return;
        const count=page.filter(item=>checks.has(item)).length;
        pageBox.checked=count===page.length;
        pageBox.indeterminate=count>0&&count<page.length;
      };
      syncPageBox();
      for(const entry of page){
        const {row,ref,item}=entry,plan=row.batch_review;
        const card=n('section',null,{class:'rf-batch-card'});
        const head=n('div',null,{class:'rf-batch-head'});
        const title=reviewSource(item).find(a=>a.title)?.title||T('Untitled record');
        const label=l('strong',title,{dir:'auto'});
        if(group!=='manual'&&canManage){
          const box=n('input',null,{type:'checkbox',checked:checks.has(entry),'data-ai-id':ref.item_id});
          const select=n('label');
          box.disabled=busy||failed;
          box.onchange=()=>{
            if(box.checked&&checks.size>=100){box.checked=false;view.status.textContent=T('一次最多确认 100 项。');return;}
            if(box.checked)checks.add(entry);else checks.delete(entry);
            syncPageBox();updateSubmit();
          };
          select.append(box,label);head.append(select);
        }else head.append(label);
        const open=b('逐条核验',()=>{
          if(busy||!valid())return;
          leaving=true;view.close();openReviewItem(item);
        });
        open.setAttribute('data-ai-open',ref.item_id);
        open.disabled=busy||failed;head.append(open);
        card.append(head);
        if(group==='manual'){
          const caution=plan?.reason==='conflict'?'题录有冲突，需逐条核验。':
            plan?.eligible?'与其他建议涉及同一条记录，需逐条核验。':'请核对依据后逐条处理。';
          card.append(n('p',caution,{class:'rf-batch-caution'}));
        }else{
          const keeper=plan.sources?.findIndex(source=>source.retain);
          if(group==='duplicate'&&keeper>=0)card.append(l('p',T('保留第 {0} 条，其余标为重复。',keeper+1)));
          for(const [key,value] of Object.entries(plan.fills||{})){
            card.append(l('p',fieldLabel(key)+'  — → '+String(value),{class:'rf-batch-fill',dir:'auto'}));
          }
        }
        card.append(summary(row,false),batchDetails(entry));
        list.append(card);
      }
    }
    function updatePreview(){
      const pool=chosen(),remaining=pending().length;
      for(const box of sourceKeys.values())box.disabled=busy||failed;
      progress.textContent=T('已核验 {0}/{1} 项，预计还需 {2} 次模型调用。',pool.length-remaining,pool.length,remaining);
      results.replaceChildren();
      view.actions.replaceChildren();
      if(failed)view.actions.append(retry);
      else if(controller){
        view.actions.append(stop);
        results.append(n('p','可取消等待；已发送的请求仍可能在服务端完成并记入审计。',{class:'hint'}));
        return;
      }else if(remaining){
        generate.disabled=busy;
        generate.textContent=T(pool.some(entry=>entry.row)?'继续核验剩余项目':'生成核验建议');
        view.actions.append(generate);
      }
      const groups=reviewGroups(pool.filter(entry=>entry.row));
      const keys=Object.keys(groups).filter(key=>groups[key].length);
      if(!keys.length)return;
      if(!keys.includes(group)){group=keys[0];offset=0;}
      const tabs=n('div',null,{class:'rf-batch-tools'});
      for(const key of keys){
        const button=b(batchLabels[key],()=>{
          if(group===key)return;
          group=key;offset=0;checks.clear();updatePreview();
        });
        button.textContent=T(batchLabels[key])+' · '+groups[key].length;
        button.setAttribute('aria-pressed',String(key===group));button.setAttribute('data-ai-group',key);
        button.disabled=busy||failed;tabs.append(button);
      }
      results.append(tabs);
      const rows=groups[group],list=n('div',null,{class:'rf-batch-list'});
      let pageBox;
      if(group!=='manual'&&canManage){
        const select=n('input',null,{type:'checkbox'});
        pageBox=select;
        const label=n('label');
        select.disabled=busy||failed;
        select.onchange=()=>{
          const page=rows.slice(offset,offset+20);
          if(select.checked&&new Set([...checks,...page]).size>100){
            select.checked=false;select.indeterminate=page.some(entry=>checks.has(entry));
            view.status.textContent=T('一次最多确认 100 项。');return;
          }
          for(const entry of page){if(select.checked)checks.add(entry);else checks.delete(entry);}
          updatePreview();
        };
        label.append(select,n('span','勾选本页同类项'));
        results.append(label,n('p','每次最多提交 100 项。分批提交时，仅可撤销最后一批成功提交的项目。',{class:'hint'}));
        updateSubmit();view.actions.append(apply);
      }
      reviewCards(list,rows,pageBox);results.append(list);
      if(rows.length>20){
        const nav=n('div',null,{class:'rf-batch-tools'});
        const prev=b('Previous page',()=>{offset-=20;updatePreview();});
        const next=b('Next page',()=>{offset+=20;updatePreview();});
        prev.disabled=busy||failed||!offset;next.disabled=busy||failed||offset+20>=rows.length;
        nav.append(prev,l('span',(offset+1)+'–'+Math.min(rows.length,offset+20)+' / '+rows.length),next);
        results.append(nav);
      }
    }
    view.panel.addEventListener('close',()=>{
      controller?.abort();
      if(!leaving&&!controller&&scope===scopeKey())redraw();
    },{once:true});
    updatePreview();
  }

  function toolbar({host,batchId,visible,busy,redraw,refresh,candidates=visible,canManage=false,undoAvailable=false,batchName='',
    batchItems=[],readyForReview=false,canStartBatchReview=()=>true,openReviewItem,
    currentKeeper=item=>keeperId(item.suggested_keeper)}){
    if(authDenied){
      if(!host.querySelector('.rf-import-ai-denied')){
        const fallback=n('div',null,{class:'rf-import-ai-denied'});
        fallback.append(l('p',settingsError),b('All batches',()=>WorkflowImports.list()));
        host.append(fallback);
      }
      return;
    }
    const tools=n('div',null,{class:'rf-import-ai-toolbar'});
    if(settingsError)host.append(l('p',settingsError,{role:'status',class:'status-message'}));
    const panel=n('div',null,{id:'rf-import-ai-tools',class:'rf-import-ai-panel',role:'group','aria-label':T('AI 工具')});
    const toggle=b('AI 工具',()=>setOpen(panel.hidden),'soft rf-ai-tools-toggle');
    toggle.setAttribute('aria-controls','rf-import-ai-tools');
    const setOpen=open=>{
      panel.hidden=!open;
      toggle.setAttribute('aria-expanded',String(open));
      detailState.set('tools:'+batchId,open);
    };
    setOpen(detailState.get('tools:'+batchId)===true);
    panel.addEventListener('keydown',event=>{
      if(event.key==='Escape'){
        event.stopPropagation();
        setOpen(false);
        toggle.focus();
      }
    });
    if(settings?.can_manage)panel.append(b(ui+'settings',()=>settingsDialog(host,redraw)));
    if(settings)panel.append(b(ui+'keys',()=>keyDialog(host,redraw)));
    const hasPending=visible.some(item=>reference(batchId,item,true));
    if(batchSwitch&&settings?.batch_review&&settings.batch_profile&&settings.key_kind==='llm'&&available()&&batchItems.length){
      const start=b('AI 批量核验',()=>{
        if(!canStartBatchReview()){toast(T('请先保存当前修改。'),'warn');return;}
        reviewDialog({host,batchId,items:batchItems,canManage,redraw,refresh,openReviewItem});
      },'primary');
      start.setAttribute('data-ai-step','start');
      start.disabled=busy||submitting||!readyForReview;
      start.title=T(readyForReview?'跨页核验本批次的重复组和题录差异。':'正在加载，请稍候。');
      tools.append(start);
    }
    if(available()&&hasPending){
      const choose=b('选择本页项目生成 AI 建议',()=>selectionDialog(host,batchId,visible,false,redraw,refresh,currentKeeper,settings.batch_review?batchItems:candidates));
      const page=b('为本页全部项目生成 AI 建议',()=>selectionDialog(host,batchId,visible,true,redraw,refresh,currentKeeper,settings.batch_review?batchItems:candidates));
      choose.title=page.title=disclosure().join('\n');
      choose.disabled=page.disabled=busy||submitting;
      panel.append(choose,page);
    }
    if(settings&&!available()){
      const notice=settings.enabled?'尚未配置可用的 API Key。':'AI 建议未开启。';
      if(batchSwitch&&settings.batch_review&&batchItems.length&&settings.key_kind!=='decision'){
        const next=settings.enabled?ui+'keys':settings.can_manage?ui+'settings':null;
        const title=[T('AI 批量核验'),next&&T(next)].filter(Boolean).join(' · ');
        const setup=b('AI 批量核验',()=>{
          if(settings.enabled)keyDialog(host,redraw);
          else if(settings.can_manage)settingsDialog(host,redraw);
          else setOpen(true);
        });
        setup.title=title+' — '+T(notice);
        setup.disabled=busy||submitting;
        tools.append(setup);
        panel.append(l('p',setup.title,{class:'hint',role:'status','data-ai-step':'setup'}));
      }else panel.append(n('p',notice,{class:'hint',role:'status'}));
    }
    else if(settings&&!hasPending&&!batchItems.length)panel.append(n('p','本页没有可生成 AI 建议的待核验项目。',{class:'hint',role:'status'}));
    if(settings)panel.append(b('导出 AI 使用报告',()=>reportDialog(host,batchId,batchName)),scorecard());
    if(batchSwitch&&canManage&&settings?.batch_review&&settings.key_kind==='decision'&&available()){
      // Preserve the existing confirmation for previously requested duplicate decisions.
      const count=cachedDecisionRows(batchId,batchItems).length;
      if(count){
        const button=b('应用 {0} 条高置信建议',()=>{
          if(!canStartBatchReview()){toast(T('请先保存当前修改。'),'warn');return;}
          reviewDialog({host,batchId,items:batchItems,canManage,redraw,refresh,openReviewItem,cachedOnly:true});
        });
        button.textContent=T('应用 {0} 条高置信建议',count);
        button.setAttribute('data-ai-step','cached');
        button.disabled=busy||submitting||!readyForReview;
        tools.append(button);
      }
    }
    const eligible=canManage&&!settings?.batch_review?bulkCandidates(batchId,candidates):[];
    if(eligible.length){
      const apply=b('应用 {0} 条高置信建议',()=>bulkPreview(host,batchId,eligible,refresh,currentKeeper));
      apply.textContent=T('应用 {0} 条高置信建议',eligible.length);
      apply.disabled=busy||submitting;
      tools.append(apply);
    }
    const latest=appliedByBatch.get(batchId);
    if(latest&&undoAvailable&&latest.policyVersion===W.version()){
      const banner=n('div',null,{role:'status',class:'status-message'});
      banner.append(l('p',T('已应用 {0} 条。可在上方使用“撤销上一步”。',latest.applied)));
      if(latest.steps>1)banner.append(n('p','每次只能撤销最近一步；更早的步骤无法通过此操作撤销。',{class:'hint'}));
      host.append(banner);
    }
    if(counts?.batchId===batchId&&counts.values)host.append(l('p',T(ui+'counts',counts.values),{class:'status-message',role:'status'}));
    const recent=[...audits.values()].filter(row=>row.batch_id===batchId).slice(-20).reverse();
    if(recent.length){
      const links=n('div',null,{class:'buttons'});
      for(const row of recent){
        const link=b(ui+'audit',()=>openAudit(host,row.audit_id));
        link.append(l('span',' · #'+row.audit_id));
        links.append(link);
      }
      const history=el('details',{class:'rf-plain-disclosure rf-import-ai-audit'},n('summary',ui+'audit'),links);
      history.open=detailState.get('audit:'+batchId)===true;
      history.addEventListener('toggle',()=>{if(history.isConnected)detailState.set('audit:'+batchId,history.open);});
      panel.append(history);
    }
    if(panel.childNodes.length)tools.append(toggle);
    if(tools.childNodes.length){
      const undo=host.querySelector?.('.compact-tools .undo');
      if(undo)undo.before(tools);
      else host.append(tools);
    }
    if(panel.childNodes.length)host.append(panel);
  }

  window.ImportReviewAI={
    load,toolbar,badge,suggestion:rowSuggestion,summary,conflict,
    setBatchSwitch(value){batchSwitch=value===true;},
    reset(){activeRequest?.abort();activeRequest=null;scorecardCache=null;keyDrafts.clear();detailState.clear();selectedTitles.clear();epoch++;settings=null;settingsError=null;loading=null;submitting=false;counts=null;authDenied=false;suggestions.clear();audits.clear();selected.clear();conflicts.clear();appliedByBatch.clear();}
  };
})();
