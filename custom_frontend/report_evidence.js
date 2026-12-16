/* Optional evidence tools in the approved existing page layouts. */
(function(){
 'use strict';
 const $=s=>document.querySelector(s), byId=id=>document.getElementById(id);
 const n=(tag,text,attrs={})=>{const e=document.createElement(tag);if(text!=null){e.textContent=window.ReportEvidenceLocale?.keys.has(text)?T(text):text;if(window.ReportEvidenceLocale?.keys.has(text))e.dataset.mpText=text;else e.setAttribute('translate','no');}for(const[k,v]of Object.entries(attrs))k==='class'?e.className=v:e.setAttribute(k,k==='aria-label'&&window.ReportEvidenceLocale?.keys.has(v)?T(v):v);return e;};
 const literal=(tag,text,attrs={})=>{const e=n(tag,null,{translate:'no',...attrs});e.textContent=text??'';return e;};
 function noteData(text){return literal('p',text,{class:'mp-note'});}
 function dataButton(text,fn){const b=btn('',fn);b.textContent=text;b.setAttribute('translate','no');return b;}
 const icons={link:'<path d="m10 14 4-4m-6 6-1 1a4 4 0 0 1-6-6l4-4a4 4 0 0 1 6 0m2 0a4 4 0 0 1 6 0l4 4a4 4 0 0 1-6 6l-1-1"/>',close:'<path d="m6 6 12 12M6 18 18 6"/>',chevron:'<path d="m9 5 7 7-7 7"/>',info:'<circle cx="12" cy="12" r="9"/><path d="M12 11v6m0-10h.01"/>'};
 const svg=type=>'<svg viewBox="0 0 24 24" aria-hidden="true">'+icons[type]+'</svg>';
 const labels={study:'同一研究的报告',sample:'相同样本',partial:'样本部分重叠',uncertain:'暂不确定',independent:'不同研究，样本不重叠'};
 let fixtures=[], task='', last=null, active='', model=null, server=null, saving=false, loadTicket=0,catalogueDirty=false;
 const empty=()=>({links:[],drafts:[],method:'jbi',review:'quant',interpretations:{},confidence:{},duplicatePairs:{},trace:[]});
 function context(){return typeof S!=='undefined'?S:null;}
 function msg(t){if(typeof toast==='function')toast(T(t));}
 // 写操作按钮按中文源键标记 data-mp-mutation（与界面语言无关）；lockState 汇总「旧任务冻结/在途/打开时无权限」三种禁用来源。
 // mpLock 由 draw() 在撤销栈耗尽等状态性禁用时设置：finally/syncStaleDialogs 的统一恢复不得覆盖该禁用（F06）。
 const lockState=b=>{const dlg=b.closest('dialog');return b.dataset.mpLock==='1'||b.dataset.mpConflict==='1'||dlg?.mpDraftScope!==undefined&&dlg.mpDraftScope!==task||b.dataset.mpBusy==='1'||b.dataset.mpNoWrite==='1';};
 function btn(text,fn,kind='b-out'){const b=n('button',text,{type:'button',class:'btn '+kind+' sm'});const mutation=/^(保存|解除|确认关系|撤销)/.test(text);if(mutation)b.dataset.mpMutation='1';if(/^(保存|解除)/.test(text)&&server&&!server.can_write){b.dataset.mpNoWrite='1';b.disabled=true;}b.onclick=async()=>{if(mutation){b.dataset.mpBusy='1';b.disabled=true;}try{await fn();}catch(e){const d=b.closest('dialog'),existing=d?.querySelector('.mp-error');if(d){const p=existing||n('p',null,{class:'mp-error',role:'alert'});p.textContent=window.WorkflowControls?.errorText(e)||e.message;if(!existing)d.querySelector('.mp-dialog-body')?.prepend(p);}else msg(window.WorkflowControls?.errorText(e)||e.message);}finally{if(mutation){delete b.dataset.mpBusy;if(b.isConnected)b.disabled=lockState(b);}}};return b;}
 function actions(...buttons){const a=n('div',null,{class:'mp-actions'});a.append(...buttons);return a;}
 function note(text){return n('p',text,{class:'mp-note'});}
 // 未保存草稿的本地暂存（sessionStorage，会话级）：键含任务/成员范围与对话框，输入即存（改回初始值即清除）；
 // 保存成功或确认放弃时清除；切任务时先弹确认（风格对齐 WorkflowControls.guard），确认后才关闭。
 // scope 变化后旧任务对话框冻结（仅查看/复制），change() 另以打开时的 scope 令牌兜底，禁止跨任务保存。
 const DRAFT_PREFIX='rf_mp_evidence_draft:',tracked=new Set();let discardPrompt=null;
 function stashSlot(scope,key){return DRAFT_PREFIX+scope+'::'+key;}
 function readStash(key){try{const raw=sessionStorage.getItem(stashSlot(task,key));const value=raw?JSON.parse(raw):null;return value&&typeof value==='object'?value:null;}catch(e){return null;}}
 function trackDraft(m,key,dirty,data){const scope=task,slot=stashSlot(scope,key),el=m.d;const reg={dirty,write:()=>{try{sessionStorage.setItem(slot,JSON.stringify(data()));}catch(e){}},drop:()=>{try{sessionStorage.removeItem(slot);}catch(e){}}};tracked.add(reg);el.mpDraftScope=scope;el.mpDraftSlot=slot;el.mpDraftDirty=()=>dirty();el.addEventListener('close',()=>{tracked.delete(reg);if(el.mpDraftDrop||!dirty())reg.drop();else reg.write();});}
 function restoreNote(m){m.body.append(note('已恢复本浏览器暂存的未保存草稿。'));}
 function savedClose(m){m.d.mpDraftDrop=true;try{sessionStorage.removeItem(m.d.mpDraftSlot);}catch(e){}m.d.close();}
 function persist(){for(const reg of tracked)reg.dirty()?reg.write():reg.drop();}
 // scope 变化后旧任务对话框动态冻结/解冻：按 data-mp-mutation 标记与 mpDraftScope 令牌判断（与界面语言无关），
 // 切回原任务自动解冻；提示条随之增删。change() 另以打开时的 scope 令牌兜底，禁止跨任务保存。
 function syncStaleDialogs(){for(const d of document.querySelectorAll('.mp-dialog')){if(d.mpDraftScope===undefined)continue;const stale=d.mpDraftScope!==task;for(const b of d.querySelectorAll('[data-mp-mutation]'))b.disabled=lockState(b);const tag=d.querySelector('.mp-stale-note');if(stale&&!tag){const p=note('任务已变化；此对话框仅供查看或复制内容，不能保存到其他任务。');p.classList.add('mp-stale-note');d.querySelector('.mp-dialog-body')?.append(p);}else if(!stale&&tag)tag.remove();}}
 function confirmDiscard(list){const m=dialog('未保存的草稿');discardPrompt=m;m.body.append(note('任务或登录状态已变化。未保存的输入已在本浏览器暂存，重新打开同一任务的对应对话框时会自动恢复。'));m.foot.append(btn('留在当前对话框',()=>{m.d.close();}),btn('关闭并保留暂存草稿',()=>{m.d.close();for(const d of list)if(d.isConnected)d.close();},'b-inc'),btn('关闭并放弃草稿',()=>{m.d.close();for(const d of list)if(d.isConnected){d.mpDraftDrop=true;d.close();}}));m.d.addEventListener('close',()=>{if(discardPrompt===m)discardPrompt=null;});m.show();}
 // 评价草稿的未保存判定与增量保存共用的「有条目内容」判定：剔除/忽略无判断、依据或说明的空条目。
 const draftFilled=d=>!!(String(d?.summary||'').trim()||Object.values(d?.items||{}).some(i=>i&&(i.judgment||String(i.reason||'').trim()||String(i.locator||'').trim())));
 const pruneDrafts=v=>Object.fromEntries(Object.entries(v||{}).filter(([,d])=>draftFilled(d)));
 function log(){}
 function base(){return taskApi()+'/report-evidence';}
 function absorb(result){server=result;model={...empty(),...result.state,links:[...result.state.links,...result.confirmed]};last=result.undo_available?true:null;syncSummaries();}
 async function load(force=false){if(saving&&!force)return;const scope=[context()?.task?.task_id,context()?.user?.user_id].join('|'),ticket=++loadTicket;if(!context()?.task)return;try{const result=await api(base()+'?catalogue=true');if(ticket!==loadTicket||scope!==[context()?.task?.task_id,context()?.user?.user_id].join('|'))return;task=scope;fixtures=result.reports;catalogueDirty=false;absorb(result);mount();addMethodEntries();syncStaleDialogs();}catch(e){if(ticket===loadTicket)msg(window.WorkflowControls?.errorText(e)||e.message);}}
 // 后端版本冲突的 409 详情特征（revision/shared_revision 过期）；其余 409（无可撤销、报告失效）不自动刷新。
 const STALE=/Evidence changed|Confirmed relationships changed/;
 const CONFLICT='报告关联与证据已被其他成员或窗口更新，已自动刷新为最新内容；请基于最新内容重新确认。';
 function conflictError(){return Error(T(CONFLICT));}
 async function change(text,fn,m=null){if(m&&m.d.mpDraftScope!==undefined&&m.d.mpDraftScope!==task)throw Error('任务已变化，请重新载入。');if(!scopeInit())throw Error('任务已变化，请重新载入。');if(saving)throw Error('正在保存，请稍候。');if(!server?.can_write)throw Error('当前成员无权保存报告关联与证据。');const scope=task,before=structuredClone(model);saving=true;++loadTicket;try{fn();const state=structuredClone(model);state.links=state.links.filter(l=>l.status==='mine').map(l=>{delete l.actor_id;return l;});delete state.trace;const result=await api(base(),{method:'PUT',body:{expected_revision:m?.expectedRevision??server.revision,operation_id:crypto.randomUUID(),state,label:text,stage:['screen','fulltext'].includes(context()?.page)?context().page:'coding'}});if(scope!==task)return;absorb(result);}catch(e){if(scope===task)model=before;if(scope===task&&e?.status===409&&STALE.test(e.message||'')){const previous=server;await load(true);if(scope===task&&scopeInit())m?.onConflict?.(server!==previous);if(server===previous)throw Error(T('暂时无法取得最新内容；请重试读取，当前输入已保留。'));throw conflictError();}throw e;}finally{saving=false;}}
 // undo/adjudicate 与 change() 同级的在途守卫：saving 互斥、递增 loadTicket 使旧载入响应失效（F07），
 // 期间触发的普通 load() 被 saving 挡下，避免旧快照覆盖撤销/裁决后的状态。
 async function undo(shared=false){if(!scopeInit())throw Error('任务已变化，请重新载入。');if(saving)throw Error('正在保存，请稍候。');const scope=task;saving=true;++loadTicket;try{const result=await api(base()+(shared?'/relations/undo':'/undo'),{method:'POST',body:{expected_revision:shared?server.shared_revision:server.revision}});if(scope===task)absorb(result);}catch(e){if(scope===task&&e?.status===409&&STALE.test(e.message||'')){await load(true);msg(CONFLICT);return;}throw e;}finally{saving=false;}}
 // 携带 a/b：同成员同 id 重复已确认关系时按关系对唯一定位（后端歧义 409 契约）；stage 随页面阶段记录共享裁决轨迹（F20）。
 // review67 F1：按后端 Python 字符序排列报告键，避免 JS 默认 UTF-16 顺序误排补充平面字符。
 async function proposalPairDigest(a,b){
   const [first,second]=[a,b].sort((left,right)=>{
     const x=[...left],y=[...right];
     for(let i=0;i<Math.min(x.length,y.length);i++){
       const order=x[i].codePointAt(0)-y[i].codePointAt(0);
       if(order)return order;
     }
     return x.length-y.length;
   });
   const hash=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(first+'\x1f'+second));
   return Array.from(new Uint8Array(hash),byte=>byte.toString(16).padStart(2,'0')).join('');
 }
 const PAIR_CHANGED='提案已更新，列表已自动刷新；请核对最新内容后重新确认。';
 const PAIR_CHANGED_DETAIL='Proposal changed since you viewed it. Reload and re-confirm.';
 async function adjudicate(link,action){
   if(!scopeInit())throw Error('任务已变化，请重新载入。');
   if(saving)throw Error('正在保存，请稍候。');
   const scope=task,endpoint=base()+'/relations';
   const body={
     expected_revision:server.shared_revision,actor_id:link.actor_id||String(context().user.user_id),
     link_id:link.id,action,a:link.a,b:link.b,stage:['screen','fulltext'].includes(context()?.page)?context().page:'coding'
   };
   saving=true;
   ++loadTicket;
   try{
     const digest=action==='confirm'?await proposalPairDigest(body.a,body.b):null;
     if(scope!==task||!scopeInit())return;
     let result;
     try{
       result=await api(endpoint,{method:'POST',body:digest?{...body,expected_pair_digest:digest}:body});
     }catch(e){
       // review67 F1：旧后端严格拒绝新增字段。仅在该字段未获支持时复核当前提案，再按旧契约提交一次。
       const issues=e?.validationIssues,issue=issues?.[0];
       if(!digest||e.status!==422||issues?.length!==1||issue?.type!=='extra_forbidden'||
         issue.loc?.length!==2||issue.loc[0]!=='body'||issue.loc[1]!=='expected_pair_digest')throw e;
       const previous=server;
       await load(true);
       if(scope!==task||!scopeInit()||server===previous||!server.can_adjudicate)return;
       if(server.shared_revision!==body.expected_revision){msg(CONFLICT);return;}
       const proposal=(server.proposals||[]).find(p=>p.id===body.link_id&&String(p.actor_id)===body.actor_id);
       const samePair=proposal&&((proposal.a===body.a&&proposal.b===body.b)||(proposal.a===body.b&&proposal.b===body.a));
       if(!samePair)return PAIR_CHANGED;
       result=await api(endpoint,{method:'POST',body});
     }
     if(scope===task)absorb(result);
   }catch(e){
     if(scope===task&&e?.status===409){
       const changedPair=e.message===PAIR_CHANGED_DETAIL;
       if(changedPair||STALE.test(e.message||'')){
         const previous=server;await load(true);
         if(scope!==task)return;
         if(server===previous)return '暂时无法取得最新内容；请重试读取，当前输入已保留。';
         if(changedPair)return PAIR_CHANGED;
         msg(CONFLICT);
         return;
       }
     }
     throw e;
   }finally{saving=false;}
 }
 function currentKey(page){const s=context();if(!s)return active||fixtures[0]?.key;const entry=page==='fulltext'?s.ftQueue?.[s.ftIdx]:page==='bench'?s.cbQueue?.[s.cbIdx]:s.articles?.[s.scrIdx];return entry?.zotero_key||'';}
 const getReport=key=>fixtures.find(r=>r.key===key);
 function reportBox(key){const r=getReport(key),p=n('div',null,{class:'mp-pair'});p.append(literal('strong',r?.title||key),literal('small',(r?.author||'')+' · '+(r?.source||T('来源待核对'))));return p;}
 function dialog(title){const d=n('dialog',null,{class:'mp-dialog','aria-label':title}),h=n('header'),body=n('div',null,{class:'mp-dialog-body'}),foot=n('footer'),close=btn('',()=>d.close());close.innerHTML=svg('close');/* review67 L-21 */close.setAttribute('aria-label',T('关闭'));close.dataset.mpClose='1';h.append(n('h2',title),close);d.append(h,body,foot);d.addEventListener('close',()=>d.remove());document.body.append(d);return {d,body,foot,show:()=>d.showModal()};}
 function field(label,input){const l=n('label',null,{class:'mp-field'});l.append(n('span',label),input);return l;}
 function input(value,fn,textarea=false){const i=n(textarea?'textarea':'input');if(!textarea)i.type='text';i.value=value||'';i.oninput=()=>{fn(i.value);persist();};return i;}
 function select(options,value,fn,label,dataOptions=false){const s=n('select',null,{'aria-label':label});for(const[v,t]of options)s.append((dataOptions?literal:n)('option',t,{value:v}));s.value=value;s.onchange=()=>{fn(s.value);persist();};return s;}
 function check(text,value,fn){const l=n('label',null,{class:'mp-check'}),i=n('input',null,{type:'checkbox'});i.checked=!!value;i.onchange=()=>{fn(i.checked);persist();};l.append(i,n('span',text));return l;}
 function fold(title){const d=n('details',null,{class:'mp-section'}),s=n('summary');s.append(n('span',title));s.insertAdjacentHTML('beforeend',svg('chevron'));d.append(s);return d;}
 // E-DYN-31：编辑器绑定打开时的修订；409 后只刷新比较数据，显式确认差异前禁止再次写入。
 function openRelated(key,existing=null){
   if(!getReport(key))return msg('请先载入文献。');
   if(fixtures.length<2)return msg('至少需要两篇文献才能建立报告关系。');
   active=key;
   const m=dialog('关联报告');
   const opener=document.activeElement;
   const menu=opener?.id==='mp-full-link'?opener.closest('details.rf-preview-evidence-more'):null;
   const summary=menu?.querySelector(':scope > summary');
   const focusTask=context()?.task?.task_id, focusVersion=context()?.taskVersion, focusScreener=context()?.screener;
   if(summary) m.d.addEventListener('close',()=>{
     if(context()?.task?.task_id!==focusTask||context()?.taskVersion!==focusVersion||
        context()?.screener!==focusScreener||context()?.page!=='fulltext'||menu.open||
        !opener.isConnected||opener.getClientRects().length||!summary.isConnected||
        !summary.getClientRects().length||getComputedStyle(summary).visibility!=='visible'||
        summary.closest('[inert],[hidden]')||document.activeElement!==document.body||
        window.RFModalActive?.())return;
     summary.focus({preventScroll:true});
   },{once:true});
   m.expectedRevision=server.revision;
   m.body.append(reportBox(key),note('关联不会复制筛选决定或删除报告。独立工作阶段先保存为个人线索。'));
   let other=existing?(existing.a===key?existing.b:existing.a):fixtures.find(f=>f.key!==key).key,
     type=existing?.type||'study',same=existing?.same||false,evidence=existing?.evidence||'',locator=existing?.locator||'';
   const originalId=existing?.status==='mine'?existing.id:null;
   const draftKey=originalId?'related|id:'+originalId:'related|'+key+'|'+(existing?[existing.a,existing.b].sort().join('|'):'new'),
     initial=[other,type,same,evidence,locator],stashed=readStash(draftKey);
   let conflictPending=false,comparison=null;
   if(stashed&&stashed.type in labels&&fixtures.some(f=>f.key===stashed.other&&f.key!==key)){
     other=stashed.other;type=stashed.type;same=!!stashed.same;evidence=String(stashed.evidence??'');locator=String(stashed.locator??'');
     restoreNote(m);
   }
   const current=()=>({a:key,b:other,type,same:type==='study'&&same,evidence,locator});
   trackDraft(m,draftKey,()=>conflictPending||[other,type,same,evidence,locator].some((v,i)=>v!==initial[i]),
     ()=>({other,type,same,evidence,locator,conflict:conflictPending,revision:m.expectedRevision}));
   const pick=select(fixtures.filter(f=>f.key!==key).map(f=>[f.key,f.title]),other,v=>other=v,'选择相关报告',true);
   m.body.append(field('选择相关报告',pick));
   const fset=n('fieldset',null,{class:'mp-types'}),radios=[];
   fset.append(n('legend','关系类型'));
   const sample=check('已单独核对：两篇报告使用相同样本',same,v=>same=v);
   sample.hidden=type!=='study';
   for(const[v,t]of Object.entries(labels)){
     const l=n('label',null,{class:'mp-radio'}),i=n('input',null,{type:'radio',name:'mp-relationship',value:v});
     i.checked=type===v;radios.push([v,i]);
     i.onchange=()=>{type=v;sample.hidden=type!=='study';persist();};l.append(i,n('span',t));fset.append(l);
   }
   const evidenceInput=input(evidence,v=>evidence=v,true),locatorInput=input(locator,v=>locator=v);
   m.body.append(fset,sample,field('依据／原文片段（可稍后补充）',evidenceInput),field('页码／位置',locatorInput),note('作者或样本量相同只提供线索。同一研究不自动等于同一样本。'));
   const save=btn('保存我的线索',async()=>{
     // 除 disabled 外再校验状态，阻止脚本点击及过期事件触发写入。
     if(conflictPending)throw Error(T('请先核对并确认差异，再保存当前输入。'));
     await change('保存个人关联线索',()=>{
       const pair=[key,other].sort().join('|');
       model.links=model.links.filter(l=>!(l.status==='mine'&&(l.id===originalId||[l.a,l.b].sort().join('|')===pair)));
       model.links.push({id:originalId||crypto.randomUUID(),...current(),status:'mine'});
     },m);
     savedClose(m);msg('个人线索已保存；团队确认前不作为共享关系。');
   },'b-inc');
   const setConflict=on=>{conflictPending=on;if(on)save.dataset.mpConflict='1';else delete save.dataset.mpConflict;save.disabled=lockState(save);persist();};
   const pairOf=l=>[l.a,l.b].sort().join('|');
   m.onConflict=refreshed=>{
     setConflict(true);
     comparison?.remove();
     comparison=n('section',null,{class:'mp-conflict',role:'alert'});
     comparison.append(n('h3','其他窗口已更新这条线索'),note('当前输入尚未保存。请并列核对最新内容，确认差异后再保存。'));
     if(!refreshed){
       comparison.append(note('暂时无法取得最新内容；请重试读取，当前输入已保留。'),btn('重新读取最新内容',async()=>{
         const previous=server;await load(true);if(m.d.mpDraftScope===task)m.onConflict(server!==previous);
       }));
     }else{
       m.expectedRevision=server.revision;
       const local=current(),latest=model.links.find(l=>l.status==='mine'&&(originalId?l.id===originalId:pairOf(l)===pairOf(local))),
         columns=n('div',null,{class:'mp-conflict-columns'});
       const column=(title,value)=>{
         const box=n('section');box.append(n('h4',title));
         if(!value){box.append(note('最新版本已移除这条线索；保存当前输入会重新建立它。'));return box;}
         const fields=[['选择相关报告',value.a+' ↔ '+value.b],['关系类型',T(labels[value.type])],
           ['相同样本',T(value.same?'相同样本已单独核对':'样本关系尚未单独确认')],['依据／原文片段（可稍后补充）',value.evidence||'—'],['页码／位置',value.locator||'—']];
         for(const[label,value]of fields)box.append(n('strong',label),literal('p',value));return box;
       };
       columns.append(column('冲突时的当前输入',local),column('服务器最新内容',latest));comparison.append(columns);
       const acknowledged=check('我已核对差异，确认以表单中的当前输入保存',false,checked=>setConflict(!checked));
       comparison.append(acknowledged);
       // 被替换的报告对可能不再含原锚点，此时只能明确确认恢复原报告对，不能伪装已载入最新值。
       if(latest&&(latest.a===key||latest.b===key))comparison.append(btn('将最新内容载入表单',()=>{
         other=latest.a===key?latest.b:latest.a;type=latest.type;same=!!latest.same;evidence=latest.evidence||'';locator=latest.locator||'';
         pick.value=other;for(const[value,radio]of radios)radio.checked=value===type;
         sample.querySelector('input').checked=same;sample.hidden=type!=='study';evidenceInput.value=evidence;locatorInput.value=locator;
         // 载入最新值仍不替用户确认；须读完差异后主动勾选。
         setConflict(true);acknowledged.querySelector('input').checked=false;persist();
       }));
     }
     m.body.prepend(comparison);persist();
   };
   m.foot.append(btn('查看已有关系',()=>{m.d.close();manage(false);}),btn('取消',()=>m.d.close()),save);
   // 恢复草稿也要检查它依据的修订，避免关闭后重新打开绕过 409 确认。
   if(stashed&&(stashed.conflict||stashed.revision!==undefined&&stashed.revision!==server.revision))m.onConflict(true);
   m.show();
 }

 function manage(adjudicateView=false){const m=dialog(adjudicateView?'报告关系裁决':'研究与样本关系');m.body.append(note(adjudicateView?'团队裁决需要所有者／仲裁者权限，并暂停独立筛选与编码。':'我的线索与已确认关系分开显示；其他成员的个人线索在独立阶段不可见。'));const host=n('div');let personalUndo,sharedUndo;
 // 撤销可用性属状态性禁用：置 disabled 时同步标记 mpLock，防止点击收尾逻辑把按钮重新启用（F06）。
 function setUndoLock(b,disable){b.disabled=disable;if(disable)b.dataset.mpLock='1';else delete b.dataset.mpLock;}
 m.body.append(host);function draw(){if(personalUndo)setUndoLock(personalUndo,!server.undo_available);if(sharedUndo)setUndoLock(sharedUndo,!server.shared_undo_available);host.replaceChildren();const acknowledged=l=>server.confirmed.some(c=>(!l.actor_id||l.actor_id===c.actor_id)&&['id','a','b','type','same','evidence','locator'].every(k=>c[k]===l[k]));const links=adjudicateView&&server.can_adjudicate?[...(server.proposals||[]).filter(l=>!acknowledged(l)),...server.confirmed]:model.links.filter(l=>l.status==='agreed'||!acknowledged(l));if(!links.length)host.append(note('没有关联；普通文献可照常筛选和编码。'));for(const l of links){const p=n('article',null,{class:'mp-pair'});p.append(n('strong',T(labels[l.type])+' · '+T(l.status==='mine'?'个人线索，待裁决':'已确认')),reportBox(l.a),reportBox(l.b),l.evidence?noteData(l.evidence):note('依据待补充'),noteData(l.locator||''));if(l.type==='study')p.append(note(l.same?'相同样本已单独核对':'样本关系尚未单独确认'));const mine=!l.actor_id||String(l.actor_id)===String(context().user.user_id),tools=actions();if(mine)tools.append(btn(l.status==='agreed'?'提议修改':'修改',()=>{m.d.close();openRelated(l.a,l);}));if(l.status==='mine'&&mine)tools.append(btn('解除',async()=>{try{await change('解除个人关联线索',()=>model.links=model.links.filter(x=>x.id!==l.id||x.status!=='mine'));}finally{draw();}}));if(server.can_adjudicate&&adjudicateView)tools.append(btn(l.status==='agreed'?'解除已确认关系':'确认关系',async()=>{/* review67 F1 */const notice=await adjudicate(l,l.status==='agreed'?'unlink':'confirm');if(m.d.open&&scopeInit()){draw();if(notice)host.prepend(n('p',notice,{class:'mp-note',role:'alert'}));}},l.status==='agreed'?'b-out':'b-inc'));p.append(tools);host.append(p);}}draw();const u=btn('撤销最近变更',async()=>{await undo(false);draw();});personalUndo=u;setUndoLock(u,!server.undo_available); m.foot.append(u,btn('查看研究归组',()=>{m.d.close();go('analysis').then(()=>{location.hash='#workspace/analysis/data/studies';});}));if(adjudicateView&&server.can_adjudicate){const u=btn('撤销最近裁决',async()=>{await undo(true);draw();});sharedUndo=u;setUndoLock(u,!server.shared_undo_available);m.foot.append(u);}m.foot.append(btn('查看轨迹',()=>{m.d.close();trace();}),btn('关闭',()=>m.d.close()));m.show();}
 function trace(){go('trace');}
 function extract(key,existingId=undefined){const r=getReport(key);if(!r)return;const m=dialog('定性证据草稿');const old=existingId===null?null:model.drafts.find(f=>existingId?f.id===existingId:f.key===key),draft=old?structuredClone(old):{id:crypto.randomUUID(),key,finding:'',quote:'',locator:'',context:'',theme:'',interpretation:'',credibility:''};const draftKey='extract|'+key+'|'+(old?old.id:'new'),base=structuredClone(draft);
 // G10：仅「新增发现」按钮（extract(key,null) → old===null）不复用上一条「new」暂存——其 id 可能已随保存落库，
 // 恢复旧内容/旧 id 会与既有草稿混淆；直接清空该槽位后从空白开始。工作菜单入口（existingId===undefined，
 // 无已存草稿时 old===undefined）不清空该槽，仍走恢复路径，保住 F08 的「重新打开同一对话框恢复未保存草稿」。
 let stashed=null;
 if(old===null){try{sessionStorage.removeItem(stashSlot(task,draftKey));}catch(e){}}else stashed=readStash(draftKey);
 if(stashed){for(const k of ['finding','quote','locator','context','theme','interpretation','credibility'])if(typeof stashed[k]==='string')draft[k]=stashed[k];if(typeof stashed.id==='string'&&stashed.id)draft.id=stashed.id;restoreNote(m);}trackDraft(m,draftKey,()=>JSON.stringify(draft)!==JSON.stringify(base),()=>draft);m.body.append(reportBox(key),note('保留作者研究发现、支持引文和综述者解释；研究归组可稍后完成。'));for(const[k,t]of [['finding','作者研究发现'],['quote','支持引文／观察材料'],['locator','页码／位置'],['context','参与者与情境'],['theme',model.method==='ethno'?'原研究概念':'主题／类别'],['interpretation',model.method==='ethno'?'概念转译／反例备忘':'综述者解释（可选）']])m.body.append(field(t,input(draft[k],v=>draft[k]=v,['finding','quote','context','interpretation'].includes(k))));if(model.method==='jbi')m.body.append(field('JBI 发现可信度',select([['','待评估'],['unequivocal','明确支持'],['credible','可信'],['unsupported','缺乏支持']],draft.credibility,v=>draft.credibility=v,'JBI 发现可信度')));m.body.append(note('证据按当前成员保存，保留原有编码维度；支持后续修改、撤销和导出。'));m.foot.append(btn('新增发现',()=>{m.d.close();extract(key,null);}),btn('关联报告',()=>{m.d.close();openRelated(key);}),btn('取消',()=>m.d.close()),btn('保存证据草稿',async()=>{if(!draft.finding.trim())return msg('请填写作者研究发现。');await change('保存个人定性证据草稿',()=>{model.drafts=model.drafts.filter(f=>f.id!==draft.id);model.drafts.push(draft);},m);savedClose(m);msg('证据草稿已保存；原有编码保持保留。');},'b-inc'));m.show();}
 function workMenu(){const key=currentKey('bench');if(!getReport(key))return msg('请先载入文献。');const m=dialog('报告关联与证据');m.body.append(reportBox(key),actions(btn('关联报告',()=>{m.d.close();openRelated(key);}),btn('定性证据草稿',()=>{m.d.close();extract(key);}),btn('查看已有关系',()=>{m.d.close();manage(false);})),note('按需使用；没有发现关联的文献可以直接完成原有编码。'));m.foot.append(btn('关闭',()=>m.d.close()));m.show();}
 function reviewSettings(){const m=dialog('综述路径与综合方法');let type=model.review,method=model.method;const base=[type,method],stashed=readStash('review-settings');if(stashed&&['quant','qual','mixed'].includes(stashed.type)&&['jbi','thematic','framework','ethno'].includes(stashed.method)){type=stashed.type;method=stashed.method;restoreNote(m);}trackDraft(m,'review-settings',()=>type!==base[0]||method!==base[1],()=>({type,method}));const methods=select([['jbi','JBI 汇聚式综合'],['thematic','主题综合'],['framework','框架综合'],['ethno','元民族志']],method,v=>method=v,'定性综合方法');const methodField=field('定性综合方法',methods);methodField.hidden=type==='quant';m.body.append(field('综述路径',select([['quant','定量综述／元分析'],['qual','定性证据综合'],['mixed','混合方法综述']],type,v=>{type=v;methodField.hidden=v==='quant';},'综述路径')),methodField,note('选择路径不会改动既有研究、筛选、编码或分析结果。现有定量分析入口继续保留。'),note('定量研究的叙述性综合不等于定性研究的证据综合。方法应与问题、数据及协议相符。'));m.foot.append(btn('取消',()=>m.d.close()),btn('保存设置',async()=>{await change('保存综述路径',()=>{model.review=type;model.method=method;},m);savedClose(m);msg('已保存个人综述路径与综合方法。');},'b-inc'));m.show();}
 function audit(){const mode=location.hash.includes('/qualitative')?'qual':model.review,m=dialog(mode==='quant'?'分析前研究与样本核对':'综合前研究与证据核对');m.body.append(note('只检查已记录关系；无提示不代表样本独立。原始报告和已有结果不会被删除。'));const links=model.links.filter(l=>l.status==='agreed');if(!links.length)m.body.append(note('尚无可用的已确认关系；个人线索可在关系管理中核对。'));for(const l of links){const p=n('section',null,{class:'mp-issue'});p.append(n('h4',labels[l.type]),reportBox(l.a),reportBox(l.b),noteData(l.evidence));if(l.type==='study'&&l.same||l.type==='sample')p.append(note(mode==='quant'?'同一样本不等于重复结果。核对结局、比较及时间点；通过现有结果选择或依赖性分析处理。':'同一数据集的互补发现可保留。相同引文需核对共同出处，不按相同主题自动删除。'));if(l.type==='partial')p.append(note('保留随访时间和情境；不自动合并样本，也不重复累加参与者人数。'));m.body.append(p);}if(mode!=='quant'){const quotes=new Map();for(const f of model.drafts){const q=f.quote?.trim();if(!q)continue;const prior=quotes.get(q);if(prior&&prior.key!==f.key){const p=n('section',null,{class:'mp-issue'});p.append(n('h4','相同引文，需核对出处'),noteData(q),btn('对照证据',()=>compareFragments(prior,f)));m.body.append(p);}else if(!prior)quotes.set(q,f);}}m.foot.append(btn('查看关系',()=>{m.d.close();manage(false);}),btn('关闭',()=>m.d.close()));m.show();}
 function compareFragments(a,b){const m=dialog('核对共同出处'),pair=[a.id,b.id].sort().join('|');for(const f of [a,b])m.body.append(reportBox(f.key),literal('blockquote',f.quote),noteData(f.locator));m.body.append(note('相同文字只提供线索；请核对原始资料与研究说明。'));for(const [value,text]of [['uncertain','暂不确定'],['different','不同证据，保留两条'],['same','同一证据，保留共同出处']])m.foot.append(btn(text,async()=>{await change('核对证据共同出处',()=>model.duplicatePairs[pair]=value);savedClose(m);msg('核对结论已保存。');}));m.show();}
 function matrix(){const m=dialog('主题—证据矩阵'),wrap=n('div',null,{class:'mp-source-table'}),table=n('table'),head=n('thead'),th=n('tr');for(const t of ['主题／概念','作者研究发现','报告与页码','情境／反例'])th.append(n('th',t));head.append(th);table.append(head);const body=n('tbody'),parent=new Map(model.drafts.map(f=>[f.id,f.id])),find=id=>{while(parent.get(id)!==id)id=parent.get(id);return id;};for(const [pair,v]of Object.entries(model.duplicatePairs||{})){const [a,b]=pair.split('|');if(v==='same'&&parent.has(a)&&parent.has(b))parent.set(find(b),find(a));}const groups=new Map();for(const f of model.drafts){const id=find(f.id);if(!groups.has(id))groups.set(id,[]);groups.get(id).push(f);}for(const list of groups.values()){const f=list[0],tr=n('tr');tr.append(literal('td',[...new Set(list.map(x=>x.theme||T('未归类')))].join('；')),literal('td',[...new Set(list.map(x=>x.finding))].join('；')),literal('td',list.map(x=>(getReport(x.key)?.title||x.key)+' · '+(x.locator||T('位置待补充'))).join('；')),literal('td',[...new Set(list.map(x=>x.context||''))].join('；')));tr.lastElementChild.append(btn('编辑证据',()=>{m.d.close();extract(f.key,f.id);}));body.append(tr);}table.append(body);wrap.append(table);m.body.append(wrap,note('人工确认的共同证据合并展示，全部报告、原始草稿及互补发现继续保留。'));m.foot.append(btn('下载证据表（CSV）',exportDrafts),btn('下载工作资料（JSON）',()=>download(base()+'/export?format=json','report-evidence.json')),btn('关闭',()=>m.d.close()));m.show();}
 function exportDrafts(){return download(base()+'/export','report-evidence.csv');}
 function confidence(assessmentId=undefined,newForMethod=null){const method=newForMethod||(assessmentId?assessmentId.split('|')[0]:model.method);const m=dialog(method==='jbi'?'综合发现的 ConQual 评估':'综合发现的 CERQual 评估'),existingKey=newForMethod?null:(assessmentId||Object.keys(model.confidence).find(k=>k.startsWith(method+'|'))||null),
 // F20（终局修复轮）：新建评估按方法固定分槽 confidence|<method>|new（保留 G20 固定槽语义——槽名不含一次性 uuid）。
 // 旧实现所有方法共用 confidence|new：切方法后其他方法的对话框在同一槽上 write/drop，会把原方法的
 // 新建草稿覆盖/清除，切回后无法恢复（终局评审 18777 实测）。分槽后互不触碰，切回原方法重开即恢复；
 // 编辑既有评估仍用 confidence|<id> 槽（id 自带方法前缀，天然按方法隔离）。
 slot='confidence|'+(existingKey||method+'|new'),stashed=readStash(slot),
 match=!!stashed&&(stashed.key===existingKey||existingKey===null&&typeof stashed.key==='string'&&stashed.key.startsWith(method+'|')),
 key=match?stashed.key:existingKey||method+'|'+crypto.randomUUID(),
 d=structuredClone(Object.hasOwn(model.confidence,key)?model.confidence[key]:{finding:'',reason:'',overall:''}),
 base=structuredClone(d);if(match){for(const k of ['finding','reason','overall','dependability','credibility','limitations','coherence','adequacy','relevance'])if(typeof stashed[k]==='string')d[k]=stashed[k];restoreNote(m);}trackDraft(m,slot,()=>JSON.stringify(d)!==JSON.stringify(base),()=>({key,...d}));m.body.append(note('评估针对一条综合发现，保留判断依据；不按文章数量或主题频率自动打分。'),field('综合发现',input(d.finding,v=>d.finding=v,true)));const grid=n('div',null,{class:'mp-confidence-grid'}),domains=method==='jbi'?[['dependability','可靠性（Dependability）'],['credibility','可信度（Credibility）']]:[['limitations','方法学局限'],['coherence','一致性'],['adequacy','资料充分性'],['relevance','相关性']];for(const[id,title]of domains)grid.append(field(title,input(d[id],v=>d[id]=v,true)));m.body.append(grid,field('整体置信度',select([['','待评估'],['high','高'],['moderate','中'],['low','低'],['verylow','很低']],d.overall,v=>d.overall=v,'整体置信度')),field('判断依据',input(d.reason,v=>d.reason=v,true)),note('逐项记录人工判断及依据；不自动评分或降级。请结合原始方法指南完成评估。'));m.foot.append(btn('新增评估',()=>{m.d.close();confidence(undefined,method);}),btn('查看已保存评估',()=>{m.d.close();confidenceList();}),btn('取消',()=>m.d.close()),btn('保存评估草稿',async()=>{await change('保存定性综合置信度草稿',()=>model.confidence[key]={...d},m);savedClose(m);msg('评估草稿已保存。');},'b-inc'));m.show();}
 function confidenceList(){const m=dialog('已保存的置信度评估');for(const [id,d]of Object.entries(model.confidence))m.body.append(actions(dataButton(d.finding||T('未命名综合发现'),()=>{m.d.close();confidence(id);})));if(!Object.keys(model.confidence).length)m.body.append(note('暂无评估。'));m.foot.append(btn('关闭',()=>m.d.close()));m.show();}
 function methodWorkspace(){const m=dialog('定性综合工作区'),method=model.method;const info={jbi:'沿用当前产品的发现→类别→综合发现流程，核对可信度及共同出处。',thematic:'保留原文编码、描述性主题与分析性主题之间的联系，由综述者形成解释。',framework:'记录所用框架和依据，保留框架外的新发现，避免强行归入既定框架。',ethno:'记录原研究概念、概念转译、互惠与反驳关系，以及论证链。'};m.body.append(n('p',info[method],{class:'mp-method-hint'}));const d=structuredClone(model.interpretations[method]??{}),base=structuredClone(d),stashed=readStash('method-workspace|'+method);if(stashed){for(const[k,v]of Object.entries(stashed))if(typeof v==='string')d[k]=v;restoreNote(m);}trackDraft(m,'method-workspace|'+method,()=>JSON.stringify(d)!==JSON.stringify(base),()=>d);const fields=method==='thematic'?[['coding','原文编码与依据'],['descriptive','描述性主题'],['analytic','分析性主题与推理']]:method==='framework'?[['framework','框架及选择依据'],['mapping','证据与框架映射'],['outside','框架外发现']]:method==='ethno'?[['concepts','原研究概念与出处'],['translation','互惠／反驳转译'],['argument','论证链与反思']]:[['categories','类别形成依据'],['finding','综合发现'],['unsupported','缺乏支持的发现如何单独呈现']];for(const[id,t]of fields)m.body.append(field(t,input(d[id],v=>d[id]=v,true)));if(model.review==='mixed')m.body.append(field('定量与定性证据的整合备忘',input(d.integration,v=>d.integration=v,true)),note('两条证据路径分别综合后，再按协议记录如何整合；不把定性资料换算为效应量。'));m.foot.append(btn('证据矩阵',matrix),btn('保存工作草稿',async()=>{await change('保存方法工作草稿',()=>{model.interpretations={...(model.interpretations||{})};model.interpretations[method]={...(model.interpretations[method]||{})};for(const[k,v]of Object.entries(d))if(v!==base[k])model.interpretations[method][k]=v;},m);savedClose(m);msg('方法工作草稿已保存。');},'b-inc'));m.show();}
 function syncSummaries(){if(!model)return;for(const b of document.querySelectorAll('[data-mp-summary]')){const key=currentKey(b.dataset.mpSummary),list=model.links.filter(l=>l.a===key||l.b===key),text=T('{0}项关联',new Set(list.map(l=>[l.a,l.b].sort().join('|'))).size);b.hidden=!list.length;if(b.textContent!==text)b.textContent=text;}}
 function mountReportStatus(){
  const host=$('.page[data-p="fulltext"] .rf-document-toolbar');
  if(!host||!window.RFImportCorrections)return;
  let control=byId('mp-report-status');
  if(!control){
   control=el('button',{id:'mp-report-status',type:'button',class:'btn b-out sm',onclick:event=>{
    const key=currentKey('fulltext');if(!key)return;
    const sheet=event.currentTarget.closest('dialog.rf-mobile-sheet');
    sheet?.close();
    window.RFImportCorrections.openReport(key,sheet?byId('rfmaAppTools'):event.currentTarget);
   }});
   host.append(control);
  }
  const key=currentKey('fulltext');
  control.hidden=!context()?.task||!key;
  const label=T('import_correction.report_status');
  if(control.textContent!==label)control.textContent=label;
 }
 function entry(host,id,text,fn,summaryPage){if(!host||byId(id))return;const b=btn(text,fn);b.id=id;b.classList.add('mp-entry');b.insertAdjacentHTML('afterbegin',svg('link'));host.append(b);if(summaryPage){const s=n('button','',{type:'button',class:'mp-link-summary','data-mp-summary':summaryPage});s.onclick=()=>manage(false);host.append(s);} }
 function scopeInit(){return !!context()?.task&&task===[context().task.task_id,context().user?.user_id].join('|')&&!!model;}
 function mount(){mountReportStatus();const valid=scopeInit();for(const control of document.querySelectorAll('.mp-entry,.mp-link-summary,#mp-qual-tools,#mp-study-check,#mp-method-settings'))control.hidden=!valid;if(!valid)return;entry($('.page[data-p="screen"] .rf-screen-tools'),'mp-screen-link','关联报告',()=>openRelated(currentKey('screen')),'screen');entry($('.page[data-p="fulltext"] .rf-document-toolbar'),'mp-full-link','关联报告',()=>openRelated(currentKey('fulltext')),'fulltext');entry($('.page[data-p="bench"] .rf-coding-header'),'mp-coding-entry','报告关联与证据',workMenu,'bench');entry(byId('anJumpStudies')?.querySelector('.row'),'mp-study-link','选择报告关联',()=>openRelated(active||fixtures[0]?.key));entry(byId('anJumpStudies'),'mp-study-manage','样本关系',()=>manage(false));entry($('.page[data-p="merge"]'),'mp-arbitration-link','报告关系裁决',()=>manage(true));const qual=byId('anJumpQual');if(qual&&!byId('mp-qual-tools')){const trigger=btn('综合工具',qualMenu);trigger.id='mp-qual-tools';qual.querySelector(':scope>b').after(trigger);}const grade=byId('rfGradePanel');entry(grade,'mp-grade-qual','定性综合置信度',confidence);const prep=byId('anJumpStudies');if(prep&&!byId('mp-study-check')){const d=fold('研究与样本核对（可选）');d.id='mp-study-check';d.append(note('复用已确认关系；不必逐篇确认所有普通文献。'),actions(btn('检查已记录关系',audit),btn('管理关系',()=>manage(false))));prep.append(d);}const codingHome=byId('wf-panel-coding');if(codingHome&&!byId('mp-method-settings')){const d=fold('综述路径与综合方法（可选）');d.id='mp-method-settings';d.append(note('在当前方案设置中按需选择定量、定性或混合路径。'),btn('设置综述路径',reviewSettings));codingHome.append(d);}for(const [id,p]of [['mp-screen-link','screen'],['mp-full-link','fulltext'],['mp-coding-entry','bench']]){const b=byId(id);if(b)b.disabled=!getReport(currentKey(p));}syncSummaries();}
 function qualitativeQuestion(){const m=dialog('定性研究问题与情境'),d=structuredClone(model.question||{}),base=structuredClone(d),stashed=readStash('qual-question');if(stashed){for(const[k,v]of Object.entries(stashed))if(typeof v==='string')d[k]=v;restoreNote(m);}trackDraft(m,'qual-question',()=>JSON.stringify(d)!==JSON.stringify(base),()=>d);for(const[id,t]of [['participants','研究对象／视角'],['phenomenon','关注的现象或经历'],['context','情境'],['question','研究问题'],['criteria','纳入条件与资料范围']])m.body.append(field(t,input(d[id],v=>d[id]=v,true)));m.body.append(note('问题框架按协议选择；现有 PICO 检索设计器保持保留。这里不会生成或执行新的检索。'));m.foot.append(btn('保存问题草稿',async()=>{await change('保存定性问题草稿',()=>{model.question={...(model.question||{})};for(const[k,v]of Object.entries(d))if(v!==base[k])model.question[k]=v;},m);savedClose(m);msg('定性问题草稿已保存。');},'b-inc'));m.show();}
 async function quantChoices(){/* review67 L-22 */const scope=task,data=await api(taskApi()+'/analysis/effects');if(scope!==task||!scopeInit())return;const m=dialog('样本与结果选择');m.body.append(note('以下使用当前成员已有结果。样本关系不自动改变结果选择；核对结局、比较和时间点后，使用现有分析模块选择结果。'));const rows=data.effects||[],wrap=n('div',null,{class:'mp-source-table'}),table=n('table');for(const row of rows){const tr=n('tr');for(const value of [row.study_id,row.source_key,row.comparison,row.outcome,row.timepoint,row.estimate])tr.append(literal('td',String(value??'')));table.append(tr);}if(!rows.length)m.body.append(note('尚无效应量结果；先在现有分析模块提取结果。'));else{wrap.append(table);m.body.append(wrap);}m.foot.append(btn('核对研究关系',()=>{m.d.close();audit();}),btn('关闭',()=>m.d.close()));m.show();}
 function addMethodEntries(){if(!scopeInit())return;entry(byId('anJumpRob'),'mp-qual-appraisal','定性研究评价',appraise);entry(byId('anScope'),'mp-analysis-check','研究与样本核对',audit);entry(byId('anDependentPanel'),'mp-dependent-choice','查看样本与结果选择',quantChoices);const question=byId('rfProtocolQuestion');entry(question?.parentElement,'mp-qual-question','定性问题与情境',qualitativeQuestion);}
 function qualMenu(){const m=dialog('定性综合工具');m.body.append(note('按需打开；原有发现、类别和综合发现表单保持保留。'));for(const[t,fn]of [['综合方法设置',reviewSettings],['方法工作区',methodWorkspace],['主题—证据矩阵',matrix],['综合前核对',audit],['证据置信度',confidence]])m.body.append(actions(btn(t,()=>{m.d.close();fn();})));m.foot.append(btn('关闭',()=>m.d.close()));m.show();}
 function appraise(){
  const questions={
   jbi:['哲学立场与研究方法论是否相符？','方法论是否适合研究问题或目标？','资料收集方法是否与方法论一致？','资料呈现与分析是否与方法论一致？','结果解释是否符合所用方法论？','是否说明研究者的文化或理论位置？','是否讨论研究者与研究之间的相互影响？','是否充分呈现参与者及其声音？','是否说明伦理做法及适用的伦理批准？','结论是否能由资料分析或解释支持？'],
   casp:['研究目的是否清楚？','定性方法是否适合研究目标？','研究设计能否回答研究问题？','参与者招募是否适合研究目的？','收集的资料是否能回应研究问题？','是否充分考虑研究者与参与者的关系？','是否考虑伦理问题？','资料分析是否足够严谨？','是否清楚呈现研究发现？','研究的价值和适用性如何？']
  };
  const urls={jbi:'https://jbi.global/critical-appraisal-tools',casp:'https://casp-uk.net/casp-checklists/CASP-checklist-qualitative-2024.pdf'};
  if(!fixtures.length)return msg('请先导入文献。');const m=dialog('定性研究的方法学评价');let tool=model.appraisalTool||'jbi',source=byId('anRobSource')?.value||active||fixtures[0].key;
  if(!getReport(source))source=fixtures[0].key;
  const drafts=structuredClone(model.appraisals||{}),host=n('div'),progress=note('');
 const baseTool=tool;draft();const baseDrafts=structuredClone(drafts),stashed=readStash('appraise');
 // G2：暂存/恢复只作用于当前 tool|source 条目。整张映射的旧暂存会把其他报告的
 // 已保存评价当作本次修改回写/删除（另一窗口的保存会被本地旧暂存覆盖）；
 // 旧格式（stashed.drafts 全量）一律不恢复，改由关闭/输入时的 drop/write 自然淘汰。
 if(stashed&&stashed.entry&&typeof stashed.entry==='object'){
   if(['jbi','casp'].includes(stashed.tool))tool=stashed.tool;
   if(typeof stashed.source==='string'&&getReport(stashed.source))source=stashed.source;
   drafts[tool+'|'+source]={items:stashed.entry.items&&typeof stashed.entry.items==='object'?stashed.entry.items:{},summary:String(stashed.entry.summary??'')};
   restoreNote(m);}
 // 保存基线同样只比较当前条目（空条目与缺失等价，避免自动创建的空槽被判为差异）。
 const entryDiff=k=>JSON.stringify(pruneDrafts({x:drafts[k]}))!==JSON.stringify(pruneDrafts({x:baseDrafts[k]}));
 // G2 残余收窄：暂存只入栈当前 tool|source 条目。不再按差异键列表回退挑选首键——那会把
 // 非当前条目（可能是本对话框早前切走的报告）当作当前草稿暂存，与单条恢复/保存口径不一致；
 // 切到未修改条目后关闭即视为无草稿（该槽位 drop），当前条目有差异才写入。
 trackDraft(m,'appraise',()=>tool!==baseTool||entryDiff(tool+'|'+source),()=>({tool,source,entry:structuredClone(drafts[tool+'|'+source]??{items:{},summary:''})}));
  m.body.append(field('参考报告',select(fixtures.map(r=>[r.key,r.title]),source,v=>{source=v;draw();},'定性评价的参考报告',true)),field('评价工具',select([['jbi','JBI 定性研究评价'],['casp','CASP 定性研究评价']],tool,v=>{tool=v;draw();},'定性评价工具')),note('评价针对研究的方法学；可结合关联报告，逐项记录依据。中文问题为释义，可打开原始清单核对。'),progress,host);
  function draft(){const k=tool+'|'+source;return drafts[k]??(drafts[k]={items:{},summary:''});}
  function update(){progress.textContent=T('已填写 {0} / 10 项 · 可保存未完成草稿',Object.values(draft().items).filter(i=>i.judgment).length);}
  // E-12：按问题序号延续展开位置，切换报告或工具后仍可对照同一问题。
  let expandedQuestions=null;
  function draw(){if(host.children.length)expandedQuestions=new Set([...host.querySelectorAll('details')].map((section,index)=>section.open?index:-1));host.replaceChildren();const d=draft();questions[tool].forEach((q,index)=>{const i=d.items[index]??(d.items[index]={judgment:'',reason:'',locator:''}),section=fold((index+1)+'. '+T(q));section.open=expandedQuestions?expandedQuestions.has(index):index===0;const options=[['','未评估'],['yes','是'],['no','否'],['unclear',tool==='casp'?'无法判断':'不明确']];if(tool==='jbi')options.push(['na','不适用']);section.append(field('判断',select(options,i.judgment,v=>{i.judgment=v;update();},T('判断')+' '+(index+1))),field('判断依据',input(i.reason,v=>i.reason=v,true)),field('报告／页码／位置',input(i.locator,v=>i.locator=v)));host.append(section);});host.append(field('综合说明与未解决问题',input(d.summary,v=>d.summary=v,true)));const reference=n('p',null,{class:'mp-note'});reference.append(n('a',tool==='jbi'?'查看 JBI 原始清单':'查看 CASP 2024 原始清单',{href:urls[tool],target:'_blank',rel:'noopener noreferrer'}));host.append(reference,note('不生成质量总分，不自动排除研究，也不把评价转换为效应量权重。'));update();}
  draw();m.foot.append(btn('取消',()=>m.d.close()),btn('保存评价草稿',async()=>{await change('保存定性方法学评价草稿',()=>{model.appraisalTool=tool;const k=tool+'|'+source;if(entryDiff(k)){model.appraisals={...(model.appraisals||{})};if(draftFilled(drafts[k]))model.appraisals[k]=structuredClone(drafts[k]);else delete model.appraisals[k];}},m);savedClose(m);msg('评价草稿已保存。');},'b-inc'));m.show();
 }
 function start(){document.addEventListener('reviewflow:language-changed',()=>{for(const e of document.querySelectorAll('[data-mp-text]')){const node=[...e.childNodes].find(x=>x.nodeType===Node.TEXT_NODE);if(node)node.textContent=T(e.dataset.mpText);}/* review67 L-21 */for(const close of document.querySelectorAll('.mp-dialog[open] [data-mp-close]'))close.setAttribute('aria-label',T('关闭'));});let pending=false;new MutationObserver(()=>{if(pending)return;pending=true;requestAnimationFrame(()=>{pending=false;mount();addMethodEntries();});}).observe($('#appMain'),{childList:true,subtree:true});function update(){const scope=[context()?.task?.task_id,context()?.user?.user_id].join('|');if(scope!==task){persist();if(!discardPrompt){const dialogs=[...document.querySelectorAll('.mp-dialog')],dirtyList=dialogs.filter(d=>d.mpDraftDirty?.());let prompt=false;for(const d of dialogs){if(d.mpDraftDirty?.()){if(!d.dataset.mpDraftPrompt){d.dataset.mpDraftPrompt='1';prompt=true;}}else d.close();}if(prompt)confirmDiscard(dirtyList);}task='';model=null;server=null;fixtures=[];active='';last=null;mount();void load();}else{mount();addMethodEntries();if(catalogueDirty&&context().page!=='import'&&!saving)void load();}syncStaleDialogs();}document.addEventListener('reviewflow:workspace-changed',update);document.addEventListener('reviewflow:task-context-changed',update);document.addEventListener('reviewflow:import-completed',()=>{catalogueDirty=true;if(context()?.page!=='import'&&!saving)void load();});document.addEventListener('reviewflow:workflow-changed',()=>{if(!saving)void load();});if(context()?.task)void load();}
 /* Logout is final. Stop the context change and the later close event from
    storing the previous account's edits again. A task switch still keeps them. */
 document.addEventListener('reviewflow:task-context-changed', () => {
   if (context()?.user) return;
   tracked.clear();
   discardPrompt = null;
   for (const editor of document.querySelectorAll('.mp-dialog')) {
     editor.mpDraftDrop = true;
     editor.close();
     editor.remove();
   }
 });
 start();
})();
