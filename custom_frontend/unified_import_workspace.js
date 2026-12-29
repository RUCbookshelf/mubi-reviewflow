/* One stable import-review reader, using the existing transactional endpoints. */
(function(){'use strict';
 const W=WorkflowControls,U=ImportExportWorkspace,M=ImportReviewModel,I=window.WorkflowImports={};
 const AI=window.ImportReviewAI;
 const n=U.node,l=U.literal,b=U.button,icon=U.icon,host=n('section',null,{id:'wf-import-review'});U.reviewHost.append(host);
 let active=null,batch=null,records=[],groups=[],legacy=[],legacyUndo=false,tab='duplicate',selected=null,page=0,listPage=0,ticket=0,context='',busy=false,assigning=false,dirty=false,lastView=null,errorMessage='',followUp='',saveNote='';
 /* r10-U2（F34）：撤销窗口是否已被本次启用关闭——只在「本会话真的启用过」
    之后为真，用来区分「本来就没有可撤销操作」与「启用把窗口关掉了」。 */
 let undoClosedByActivation=false;
 /* The newest task-level review step exists but no longer meets the undo
    precondition (its records changed afterwards); kept apart from "nothing
    to undo" so the toolbar can name the reason. */
 let legacyUndoBlocked=false;
 let indicatorFrame=0,indicatorObserver=null;
 /* r14：列表视图缓存——每次 I.list 成功取回的批次数组与分页信息。语言切换时
    列表必须用**已有数据**重渲染（批次统计行的单位词是渲染时译好再拼进 T()
    参数的，不重渲染就会「句子变了、records/groups 还是旧语言」）；缓存也让
    切换语言不多发一次 /import-batches 请求。 */
 let listBatches=null,listTotal=0,listHasNext=false,listView=false;
 let batchOptions=[];const reports=new Map(),keepers=new Map(),fieldEdits=new Map(),labels={duplicate:'Duplicate checks',identity:'import.identity.pending',metadata:'Information differences',ready:'Ready to add to task',completed:'已完成',later:'Review later'};
 /* r10-U2（批准单 §五 F46 ＋ 导入12项 #2）：动作名统一为一套动词＋名词——
   「加入任务 / Add to task」。此前同一动作在四个 locale 文件里以
   Activate reviewed records / Activate resolved records（reviewed↔resolved
   漂移）与「启用已核验记录 / 启用已解决记录 / 激活已解决记录」三套混用；
   F46 的硬要求（同一 zh 键只留一条注册、英文名词唯一）由 locale 文件同步满足，
   这里只负责把调用点统一到唯一键。同键也用于 write() 的激活识别与
   data-import-activation 标记。 */
 const ADD_TO_TASK='Add to task';
 /* r10-U2（F32）：页签计数单位常显（触屏看不到 tooltip）。单位随分类真实计量
   单位给出——记录类「条记录」、候选组类「组」。计数为 0 时不再显示「≥ 0」
   （加载相位未知前缀只对非零计数有意义）。 */
 const tabUnit={duplicate:'groups',identity:'groups',metadata:'records',ready:'records',completed:'records',later:'groups'};
 const TAB_UNIT_TEXT={records:'records',groups:'groups'};
 let deferredCache=null,renderSignature='',noticeSignature='';
 const queueCache=new Map(),compactViewport=matchMedia('(max-width:760px)');
 function deferred(){if(deferredCache)return deferredCache;try{return deferredCache=new Set(JSON.parse(localStorage.getItem('rf_import_deferred:'+W.scope()+':'+active)||'[]'));}catch(_){return deferredCache=new Set();}}
 function defer(id,on){const ids=deferred();on?ids.add(id):ids.delete(id);try{localStorage.setItem('rf_import_deferred:'+W.scope()+':'+active,JSON.stringify([...ids]));}catch(_){}}
 const id=item=>(item.legacy?'legacy:':item.members?'candidate:':'record:')+(item.review_id||item.record_id);
 /* 高4（r4 修正）：已完成徽标按条目实际状态计算。真实成员形状（实测自后端
    /import-batches/{id}/candidates 与 /title-duplicate-reviews，见
    test_ux_frontend_review_fixes.py 真实 API fixture）：
    - 候选组成员 {ref_type:'active',article:…} / {ref_type:'record',record:{state:…}}；
    - legacy 组成员只有 zotero_key/title/authors/… 等 RIS 字段，没有 ref_type/record——
      legacy 标题重复核验作用于已入库文献（is_duplicate_of），不存在“待启用”环节，
      已决 legacy 组如实标「已核验」，不得虚构“待启用”（上轮用自造
      ref_type:'active' 形状断言 legacy 徽标为“已启用”即失真形状败因）。
    已决候选组成员全 active →「已启用」；仍含暂存成员 →「已核验待启用」；
    空成员数组无从证明已启用，保守标「已核验待启用」（[].every 恒真）。
    普通记录进入 completed 分类即 state==='active' →「已启用」。
    队列项与阅读卡使用同一函数，两处徽标语义一致。 */
 function completionBadge(item){if(item.legacy)return '已核验';return item.members?(item.members.length>0&&item.members.every(m=>m.ref_type==='active'||m.record?.state==='active')?'已启用':'已核验待启用'):'已启用';}
 function title(item){return (item.article||item.members?.[0]?.article||item.members?.[0]?.record?.article||item.members?.[0]||item.original||{}).title||item.normalized_title||item.incoming_key||T('Untitled record');}
 function category(item){
   if(item.members){
     if(['duplicate','not_duplicate'].includes(item.status))return 'completed';
     if(item.status==='undecided'||deferred().has(id(item)))return 'later';
     return item.kind==='identity_conflict'?'identity':'duplicate';
   }
   const reason=M.reason(item);
   return reason==='completed'?'completed':deferred().has(id(item))?'later':reason==='metadata'?'metadata':reason==='ready'?'ready':'later';
 }
 function pendingIdentityCount(batchInfo){
   const count=batchInfo?.awaiting_identity_review_count??batchInfo?.identity_summary?.awaiting_identity_review_count;
   return Number.isInteger(count)&&count>0?count:0;
 }
 const identityFields={item_type:'Record type',journal:'import.identity.publication',year:'Year',doi:'DOI',title:'Title',authors:'Authors'};
 const recordTypes={JOUR:'import.identity.journal_article',THES:'import.identity.thesis',RPRT:'import.identity.report'};
 function importRecordType(value){
   const type=String(value);
   const key=recordTypes[type.trim().toUpperCase()];
   return key?T(key):type;
 }
 function identityConflictFields(value){
   if(typeof value==='string'){
     try{value=JSON.parse(value);}catch(_){return [];}
   }
   if(!Array.isArray(value))return [];
   return [...new Set(value.filter(field=>Object.hasOwn(identityFields,field)).map(field=>T(identityFields[field])))];
 }
 /* 高4（r4 修正，计数一致性核心）：列表呈现必须保证三口径一致——
   ①“待启用”页签计数 ②启用按钮计数「启用已核验记录 (N)」 ③实际可启用记录
   （后端 /activate 启用全部 attention_reason==='ready' 的暂存记录，与
   review_counts.ready 同源）——且每条可启用记录在列表可见。
   规则：已决候选组（duplicate/not_duplicate）仅当成员全部 active 时才以
   “组”形态进入已完成栏（徽标「已启用」，成员记录经 grouped 集合去双显）；
   仍含暂存成员的已决组不再以组形态呈现——它的成员记录正是待启用记录
   （实测：identity_conflict 组裁决 not_duplicate 后成员记录
   attention_reason='ready'、review_counts.ready=1），保留在 records 流里按
   真实 reason 落入“待启用/信息差异/稍后处理”页签，可见、可数、可启用。
   上轮（r3）把这类组整体塞进已完成栏并把成员从 records 剔除，导致
   页签 0 ≠ 按钮 1 ≠ 实际可启用 1、待启用记录不可见——本轮回归修复点。 */
 /** 批次范围列表：legacy 组不再并入五个分类页签（导入12项 #6-A）。
   任务级 title-duplicate_reviews 组由 legacySection() 单独分区呈现，
   页签计数因此只反映本批次范围（「批次页只呈现批次范围」）。 */
 function items(){const decidedActive=g=>['duplicate','not_duplicate'].includes(g.status)&&(g.members||[]).length>0&&g.members.every(m=>m.ref_type==='active'||m.record?.state==='active'),visibleGroups=groups.filter(g=>!['duplicate','not_duplicate'].includes(g.status)||decidedActive(g)),grouped=new Set(visibleGroups.filter(g=>['duplicate','not_duplicate'].includes(g.status)).flatMap(g=>g.members.filter(m=>m.ref_type==='record').map(m=>m.ref_id)));return [...visibleGroups,...records.filter(r=>M.reason(r)!=='duplicate'&&!grouped.has(r.record_id))];}
 /* 高4（r4）：“待启用”计数单一来源：优先后端 review_counts.ready（与
   /activate 实际启用集合同源，渐进加载期间也准确），否则以本地已加载记录
   推导。页签徽标与启用按钮共用本函数，两处数字恒等；用户“稍后处理”的
   记录仍计入（启用会一并启用它），该记录在“稍后处理”页签可见，不隐形。 */
 function readyCount(){return Number(batch?.review_counts?.ready??records.filter(r=>M.reason(r)==='ready').length);}
 function compactBatch(item){/* 高4（F05 批次同名不可区分）：下拉标签纳入文件名，
   同秒导入的两个批次靠文件名区分；文件名缺失时退回导入时间。
   r10-U2（F05 后半）：再拼「N 条记录」与导入时间——选项文本由此同时
   区分同名批次与同文件重复导入的不同批次（原实现只拼文件数，两个
   同源文件批次文本完全相同）。记录数取批次摘要 raw_source_records，
   退回 input_rows（逐行成员数），都缺失才退回文件数。 */
  const list=item.files||item.source_files||[],files=list.map(f=>f.filename||f.name).filter(Boolean),fileCount=list.length,records=Number(item.raw_source_records??item.input_rows),date=new Date(item.created_at);
  return [files.join(' · ')||T('Imported records'),Number.isFinite(records)&&records>0?T('{0} records',records):T('{0} files',fileCount),Number.isNaN(date.getTime())?'':(typeof formatTaskDate==='function'?formatTaskDate(item.created_at,true):date.toLocaleString(RFLang.get(),{dateStyle:'short',timeStyle:'short'}))].filter(Boolean).join(' · ');}
 /* r10-U2（F05 后半）：核验落库回调后批次下拉里的摘要数字必须同步——
   否则同一批次的选项仍显示保存前的计数，与页签/按钮不一致。
   以服务端确认的 batch 覆盖列表中的同键条目（不认识键时补入）。 */
 function syncBatchOption(){if(!batch)return;const key=batch.batch_id||batch.id;if(!key)return;const index=batchOptions.findIndex(option=>(option.batch_id||option.id)===key);if(index>=0)batchOptions[index]={...batchOptions[index],...batch};else batchOptions.push({...batch});}
 /* r10-U2（F05）：启用按钮/页签/确认弹窗共用 readyCount()，保存回调用服务端
   权威 review_counts 覆盖，故禁用态随之立即重算——不依赖切换批次往返。 */
 /* r10-U2（批准单 §二 F30 缓解半步）：'稍后处理' 一栏混三种来源。只加两个
   高混淆徽标（批准单明确：主动暂缓不加标识）：
   ①依赖阻塞（attention_reason dependency/waiting）→「需先处理关联批次」；
     条目自带 related_batch_id 时阅读卡已有「打开关联导入」按钮。
   ②仅浏览器本地暂存的元数据暂缓（localStorage）→「仅保存在本浏览器」。
   候选组的 undecided 是服务端状态（不是本地暂存），不标记。 */
 function scopeBadge(item){if(item.legacy||item.members)return '';const reason=M.reason(item);if(reason==='dependency'||reason==='waiting')return 'Needs a linked batch first';if(item.metadata&&deferred().has(id(item)))return 'Saved only in this browser';return '';}
 /* r10-U2（导入12项 #10-A）：'稍后处理' 栏内分组。三种来源里两种需要用户
    采取不同动作——「我暂缓的」可以直接处理，「等待关联记录」必须先处理关联
    批次。分组只改展示顺序与分组头，不动 items()/category()/分页与选择集
    （页内稳定重排：同组内保持原顺序）。跨设备一致性属数据模型级（#10-B），
    本期不做；信息差异暂缓仍只在 localStorage，分组头如实标「仅本浏览器」。 */
 function laterGroup(item){const reason=M.reason(item);return reason==='dependency'||reason==='waiting'?'blocked':'mine';}
 const LATER_GROUP_LABEL={mine:'Deferred by me',blocked:'Waiting for a linked record'};
 function laterOrdered(pageItems){const order={mine:0,blocked:1};return pageItems.map((item,index)=>({item,index})).sort((a,b)=>order[laterGroup(a.item)]-order[laterGroup(b.item)]||a.index-b.index).map(entry=>entry.item);}
 const taskDuplicateTab='taskDuplicate';
 let showDecidedDuplicates=false;
 const isDecidedDuplicate=group=>['duplicate','not_duplicate'].includes(group.status);
 function taskDuplicateFilter(){
   const filter=n('select',null,{'aria-label':T('Task-level duplicate checks (outside this batch)'),class:'task-duplicate-filter'});
   for(const [value,label] of [['pending','待核验'],['decided','已核验']]){
     const count=legacy.filter(group=>isDecidedDuplicate(group)===(value==='decided')).length;
     filter.append(l('option',T(label)+' · '+count,{value}));
   }
   filter.value=showDecidedDuplicates?'decided':'pending';
   filter.disabled=busy;
   filter.onchange=()=>{showDecidedDuplicates=filter.value==='decided';page=0;selected=null;dirty=false;render();host.querySelector('.task-duplicate-filter')?.focus();};
   return filter;
 }
 /* r10-U2（批准单 §二 F36）：保存就近反馈。顶部 12px 状态行不是唯一信号——
   成功后在工具条/操作区旁浮出「已保存 ✓」约 1.5s；连续保存只保留一条
   （重置计时器，不堆叠抖动）。顶部状态行文案保持原样（既有测试钉 'Saved'）。 */
 let flashTimer=0,lastFlashText='';
 function flashSaved(text){const anchor=host.querySelector('.main-panel>.card .card-actions')||host.querySelector('.compact-tools');if(!anchor)return;let chip=anchor.querySelector('.save-flash');if(!chip){chip=n('span',null,{class:'save-flash',role:'status','aria-live':'polite',style:'font-size:.72rem;color:var(--primary);margin-left:8px'});anchor.append(chip);}chip.textContent=text;chip.dataset.state='on';clearTimeout(flashTimer);flashTimer=setTimeout(()=>{chip.dataset.state='off';chip.textContent='';},1500);}
 function batchLabel(item){const files=(item.files||item.source_files||[]).map(f=>f.filename||f.name).filter(Boolean),date=new Date(item.created_at);return [files.join(' · ')||T('Imported records'),Number.isNaN(date.getTime())?'':(typeof formatTaskDate==='function'?formatTaskDate(date,true):date.toLocaleString(RFLang.get(),{dateStyle:'medium',timeStyle:'short'}))].filter(Boolean).join(' — ');}
 function view(){return {tab,selected,page,vx:host.closest('.view')?.scrollLeft||0,vy:host.closest('.view')?.scrollTop||0,x:window.scrollX,y:window.scrollY,body:host.querySelector('.card-body')?.scrollTop||0,qx:host.querySelector('.queue')?.scrollLeft||0,qy:host.querySelector('.queue')?.scrollTop||0};}
 function position(v,body=false){if(!v)return;const expected=ticket;requestAnimationFrame(()=>{if(expected!==ticket||!host.isConnected)return;window.scrollTo(v.x,v.y);const outer=host.closest('.view');if(outer){outer.scrollLeft=v.vx;outer.scrollTop=v.vy;}const q=host.querySelector('.queue');if(q){q.scrollLeft=v.qx;q.scrollTop=v.qy;}if(body&&host.querySelector('.card-body'))host.querySelector('.card-body').scrollTop=v.body;});}
 /* review67 M-13：批量核验只在本批次的候选组中读取服务端资格字段。 */
 function batchGroups(){return groups.filter(group=>!group.legacy);}
 function write(label,fn,blocked=false){const button=b(label,fn);button.dataset.importMutation='true';button.dataset.importBlocked=String(blocked);if(label===ADD_TO_TASK)button.dataset.importActivation='true';button.disabled=blocked||busy||!batch?.can_manage;return button;}
 I.remember=report=>{if(report?.batch_id)reports.set(report.batch_id,report);};I.active=()=>!!active;
 I.assign=async files=>{if(assigning)return null;assigning=true;const scope=W.scope();try{await W.refresh('import',false);if(scope!==W.scope())throw Error(T('The task changed. Reload the queue.'));if(!W.settings()?.can_manage)throw Error(T('Only the task owner can import sources.'));return files.map(()=>'auto');}finally{assigning=false;}};
 I.exportCurrent=()=>active?download(taskApi()+'/import-batches/'+encodeURIComponent(active)+'/export','import-'+active+'.csv'):toast(T('Select an import batch first.'),'warn');
 I.received=async report=>{
   I.remember(report);
   if(report.batch_id){
     tab=pendingIdentityCount(report)?'identity':'duplicate';
     selected=null;
     page=0;
     await I.open(report.batch_id,false,tab);
   }
   await I.notice();
 };
 I.notice=async()=>{if(!S.task)return;const scope=W.scope(),result=await api(taskApi()+'/import-history?limit=1&offset=0');if(scope!==W.scope())return;const count=Number(result.pending_import_records||0);U.reviewCount?.(count);const notice=document.getElementById('wf-pending-imports'),signature=JSON.stringify([scope,count,RFLang.get()]);if(notice&&noticeSignature!==signature){noticeSignature=signature;notice.hidden=!count;if(count)notice.replaceChildren(n('b','Imports awaiting review and activation'),n('p','Existing saved work remains available while additional records are staged.'),l('p',count),b('Open import review',async()=>{if(await go('import'))I.list();}));}return result;};
 I.listIfEmpty=()=>{if(!host.children.length&&!host.hasAttribute('aria-busy'))I.list(false);};
 I.focusPending=async category=>{
   const matches={identity:item=>pendingIdentityCount(item)>0,
     metadata:item=>item.metadata_review_count>0,ready:item=>item.pending_records>0}[category];
   if(!matches)return I.list();
   U.showImport('review');
   const scope=W.scope(), request=++ticket;
   const current=()=>request===ticket&&scope===W.scope()&&S.page==='import';
   for(let offset=0;;){
     const result=await api(taskApi()+'/import-batches?limit=20&offset='+offset);
     if(!current())return;
     const found=(result.batches||[]).find(matches);
     if(found){
       const id=found.batch_id||found.id;
       if(active===id){tab=category;selected=null;page=0;}
       return I.open(id,false,category);
     }
     if(result.next_offset==null||result.next_offset<=offset)return I.list();
     offset=result.next_offset;
   }
 };
  /* r14（批次列表语言切换）：列表渲染单独成函数，数据来自 I.list 缓存的
    listBatches/listTotal/listHasNext——语言切换时直接重渲染，不再请求。 */
 function renderList(){host.replaceChildren(n('h3','Your imports'),n('p','Open a batch to review incoming records. Existing saved work stays available.'));for(const item of listBatches){const card=n('article',null,{class:'history-batch'}),counts=n('p');/* r10-U2（导入12项 #7-A）：批次卡片五个数字单位不同（前四项是记录，末项是候选【组】）——每项都带单位，用户不再把组数与记录数相加。r13（批次统计显示回归）：数字必须以**原始值**进 T()——index.html 的 RFLang.t 对每个 {n} 参数做 String()，此前传 U.literal 的 <span> 元素，五个数全显示成 "[object HTMLSpanElement]"（十语言同坏；2.1.3 传纯数字），单位仍随数字显示，故参数为「数字+已译单位」字符串。 */counts.textContent=T('Source records: {0} · Activated: {1} · Staged: {2} · Metadata proposals: {3} · Pending candidates: {4}',String(item.raw_source_records||0)+' '+T('records'),String(item.active_records||0)+' '+T('records'),String(item.pending_records||0)+' '+T('records'),String(item.metadata_review_count||0)+' '+T('records'),String(item.pending_candidate_groups||0)+' '+T('groups'));card.append(l('h3',batchLabel(item)),counts);
   const identities=pendingIdentityCount(item);
   if(identities)card.append(l('p',T('import.identity.count',identities),{class:'hint'}));
   const resume=b('Review / resume',()=>I.open(item.batch_id||item.id,false,identities?'identity':'duplicate'));
   card.append(resume);
   card.addEventListener('click',event=>{
     if(event.target.closest('button,input,select,textarea,a,summary')||window.getSelection()?.toString())return;
     resume.click();
   });
   host.append(card);}if(!listBatches.length)host.append(n('p','Import a RIS file to begin.'),b('Duplicate checks',()=>I.open(null)));if(listTotal>20){const prev=b('Previous page',()=>{listPage=Math.max(0,listPage-1);I.list();}),next=b('Next page',()=>{listPage++;I.list();});prev.disabled=!listPage;next.disabled=!listHasNext;host.append(prev,next);}}
 I.list=async(show=true)=>{if(show)U.showImport('review');if(!S.task){host.replaceChildren(n('p','请先选择任务'));return;}active=null;listView=true;const t=++ticket,scope=W.scope();host.setAttribute('aria-busy','true');try{const result=await api(taskApi()+'/import-batches?limit=20&offset='+listPage*20);if(t!==ticket||scope!==W.scope())return;batchOptions=result.batches||[];U.importPolicy(result);listBatches=batchOptions;listTotal=Number(result.total||0);listHasNext=result.next_offset!=null;renderList();}catch(error){/* review67 L-35：只有当前请求可更新列表失败状态。 */
    if(t===ticket&&scope===W.scope()){
      listBatches=null;
      host.replaceChildren(n('p',W.errorText(error)),b('Retry / refresh',I.list));
    }
  }finally{if(t===ticket)host.removeAttribute('aria-busy');}};
 let loader=null,loadState=null,overlays=ImportReviewUpdates.create(),savedBatch=null,savedLegacyUndo=null,reviewVersion=0,refreshing=false;
 /* L-02（r7-lunafix，r8 复审返修）：启用（activate）的独立激活代次——不再
    ++ticket 烧毁加载器读代次。每次启用开始时 activationEpoch++ 并置
    activationInFlight；加载器在 I.open 创建时捕获当时代次：只有**激活前
    创建**的加载器在激活进行中被暂停（防旧读覆盖启用后状态，与 2.1.3
    「启用使旧读失效」同义），**激活期间新建**的加载器（Refresh/切批次等
    不受 busy 渲染约束的入口）照常运行——r7 首版的全局暂停曾把它们一并
    压住，激活失败后停在缓存 complete（假完成/静默少数据）。失败路径在
    activate 的 finally 对当前 loader 无条件恢复续拉（已加载页保留）。 */
 let activationEpoch=0,activationInFlight=false;
 function loadingStatus(){return ImportReviewLoading.status(loadState,()=>loader?.resume());}
 I.open=async(batchId,preserve=false,initialTab='duplicate')=>{listView=false;const old=preserve?view():null,cached=preserve?{records,groups,legacy,batch,legacyUndo}:null,priority={records:records.findIndex(r=>id(r)===selected),candidates:groups.findIndex(r=>id(r)===selected),groups:legacy.findIndex(r=>id(r)===selected)};if(active!==batchId){tab=initialTab;selected=null;page=0;dirty=false;mergeFeedback=null;errorMessage='';}active=batchId;overlays=ImportReviewUpdates.create();savedBatch=null;savedLegacyUndo=null;reviewVersion=W.version()||0;if(!preserve)U.showImport('review');const t=++ticket,scope=W.scope(),epoch=activationEpoch,valid=()=>t===ticket&&scope===W.scope()&&active===batchId&&(!activationInFlight||epoch===activationEpoch);/* 高5（F31 重开批次/30 秒轮询重放加载动画）：preserve 重开且缓存可用时，
   起始状态按缓存记为 complete 而非 initial——屏上数据继续可用，后台加载静默
   合并；首轮 notify 的 initial/background 也被压住（见 loader 回调），只有
   failed/complete 才改变可见状态，30 秒轮询（refresh 仅在 complete 态触发）
   不再重现“Loading the first records”转圈与骨架屏。空缓存（records/groups/
   legacy 全为 0，例如首轮加载中点了刷新）不算可用缓存，保持 initial——
   否则会显示 complete 0/0 与“此分类暂无记录”（评审修正）。 */const cachedCount=cached?cached.records.length+cached.groups.length+cached.legacy.length:0;const cachedUsable=cached&&cachedCount>0;loadState=cachedUsable?{phase:'complete',loaded:cachedCount,total:cachedCount}:{phase:'initial',loaded:0,total:null};host.setAttribute('aria-busy','true');if(!preserve)host.replaceChildren(loadingStatus(),ImportReviewLoading.skeleton());
  const base=batchId?taskApi()+'/import-batches/'+encodeURIComponent(batchId):null,specs=[...(batchId?[{path:base+'?view=all',key:'records',priority:preserve?Math.max(0,priority.records):0},{path:base+'/candidates?view=all',key:'candidates',priority:preserve?Math.max(0,priority.candidates):0}]:[]),{path:taskApi()+'/title-duplicate-reviews'+scrQ()+(scrQ()?'&':'?')+'view=all',key:'groups',priority:preserve?Math.max(0,priority.groups):0}];let first=true,reported=false;
  loader=ImportReviewLoading.create(specs,valid,state=>{if(!valid())return;/* 高5（F31）：缓存确有数据时压住 initial/background 的可见状态切换
   （静默合并），failed 与 complete 照常透传；空缓存不压（见 cachedUsable）。 */loadState=cachedUsable&&['initial','background'].includes(state.phase)?loadState:state;const source=state.feeds.find(f=>f.key==='records'),candidates=state.feeds.find(f=>f.key==='candidates'),prior=state.feeds.find(f=>f.key==='groups');records=overlays.merge('records',source?.result?source.all:(cached?.records||[]));groups=overlays.merge('candidates',candidates?.result?candidates.all:(cached?.groups||[]));legacy=overlays.merge('legacy',prior?.result?prior.all.map(g=>({...g,legacy:true})):(cached?.legacy||[]));legacyUndo=prior?.result?!!prior.result.undo_available:(savedLegacyUndo??!!cached?.legacyUndo);batch=source?.result||cached?.batch||{can_manage:!batchId&&!!W.settings()?.can_manage,review_counts:{},undo:{available:false}};if(state.phase==='failed'){loadState={...state,loaded:records.length+groups.length+legacy.length,total:state.total??(cached?cached.records.length+cached.groups.length+cached.legacy.length:null)};}if(savedBatch)batch={...batch,...savedBatch};reviewVersion=Math.max(reviewVersion,Number(batch.policy_version)||0);W.acceptImportVersion(reviewVersion,scope);U.importPolicy(batch);legacyUndo=legacyUndo&&batch.legacy_undo_allowed!==false;
   if(!reported&&source?.result){reported=true;const original=reports.get(batchId)||{},report={...original,...batch,source_files:batch.files,files:original.files};I.remember(report);renderImportReport(report);}
   if(busy){host.querySelector('.load-state')?.replaceWith(loadingStatus());return;}const location=first?old:view(),focused=document.activeElement;if(host.querySelector('dialog[open]')){host.querySelector('.load-state')?.replaceWith(loadingStatus());}else{render(!first||preserve);position(location,true);}if(!first){const focusTarget=focused?.isConnected?focused:focused?.id?document.getElementById(focused.id):null;if(focusTarget&&focusTarget!==document.body)focusTarget.focus({preventScroll:true});}host.removeAttribute('aria-busy');first=false;
  });const current=loader;
   if(batchId&&window.ImportReviewAI)void window.ImportReviewAI.load().then(changed=>{if(changed&&valid()&&batch&&!busy&&!host.hasAttribute('aria-busy')&&!host.querySelector('dialog[open]'))redraw();});
   await current.initial();if(valid()&&loadState.phase!=='failed')void current.resume();
 };
 function render(retainReader=false){deferredCache=null;const {policy_version,records:batchRecords,next_offset,view_total,...batchDisplay}=batch||{};const signature=JSON.stringify([W.scope(),active,tab,showDecidedDuplicates,selected,page,busy,records,batchGroups(),legacy,legacyUndo,batchDisplay,loadState?.phase,loadState?.loaded,loadState?.total,errorMessage,saveNote,mergeFeedback,RFLang.get(),compactViewport.matches,[...deferred()]]);if(retainReader&&renderSignature===signature&&host.querySelector('.review-space'))return;renderSignature=signature;const groups=batchGroups();const held=retainReader?{key:selected,tab,card:host.querySelector('.main-panel>.card')}:null;const oldBar=host.querySelector('.indicator'),previous=oldBar?{left:parseFloat(oldBar.style.left)||0,width:parseFloat(oldBar.style.width)||0}:null;cancelAnimationFrame(indicatorFrame);indicatorObserver?.disconnect();const all=items(),counts=Object.fromEntries(Object.keys(labels).map(k=>[k,all.filter(item=>category(item)===k).length]));/* 高4（r4）：“待启用”页签计数改用与启用按钮同源的 readyCount()——后端 review_counts.ready 与 /activate 实际启用集合同源，两处数字恒等（上轮页签按 items() 计数漏掉已决未启用组的成员记录，出现页签 0 ≠ 按钮 1）。 */counts.ready=readyCount();const taskDuplicates=tab===taskDuplicateTab;counts[taskDuplicateTab]=legacy.filter(group=>!isDecidedDuplicate(group)).length;let visible=taskDuplicates?legacy.filter(group=>isDecidedDuplicate(group)===showDecidedDuplicates):all.filter(item=>category(item)===tab);/* r10-U2（导入12项 #10-A）：'稍后处理' 栏整表按「我暂缓的 → 等待关联记录」分组排序（跨页一致），页签计数、分页、上下条切换都读同一顺序；其它页签不动。 */if(tab==='later')visible=laterOrdered(visible);if(retainReader&&selected){const index=visible.findIndex(item=>id(item)===selected);if(index>=0)page=Math.floor(index/20);}page=Math.min(page,Math.max(0,Math.ceil(visible.length/20)-1));if(!visible.some(item=>id(item)===selected))selected=visible[page*20]?id(visible[page*20]):null;
  const selector=n('div',null,{class:'compact-header'}),select=n('select',null,{id:'wf-import-batch-select'});selector.append(n('label','Batch',{for:select.id}),select);const options=[...batchOptions];if(active&&!options.some(v=>(v.batch_id||v.id)===active))options.unshift(batch);for(const option of options){const key=option.batch_id||option.id;if(key)select.append(l('option',compactBatch(option),{value:key}));}select.value=active||'';select.disabled=!active||busy;select.onchange=()=>I.open(select.value);select.title=select.selectedOptions?.[0]?.textContent||'';
  const total=groups.length+legacy.length+records.filter(r=>r.metadata).length,done=groups.filter(g=>['duplicate','not_duplicate'].includes(g.status)).length+legacy.filter(g=>['duplicate','not_duplicate'].includes(g.status)).length+records.filter(r=>r.metadata&&r.metadata.action&&r.metadata.action!=='pending').length;
  const meta=n('div',null,{class:'compact-files'}),progress=n('div',null,{class:'compact-progress'});
  const needs=Number(batch?.review_counts?.needs_review??records.filter(r=>['duplicate','metadata','dependency','waiting'].includes(M.reason(r))).length);
  const pendingTaskGroups=legacy.filter(group=>!isDecidedDuplicate(group)).length;
  const pendingText=RFLang.get()==='en'?T('Needs your review')+' '+needs+' '+T('items'):T('{0} 项待处理',needs);
  progress.append(l('b',pendingText));
  // needs_review counts source records. A duplicate group contributes only one review decision.
  if(total)progress.append(l('span',T('Reviewed: {0} of {1}',done,total),{class:'rf-review-decision-count'}));
  /* Task-level groups live outside the open batch, so they are neither part
     of needs_review nor shared with it: same count and unit as their tab. */
  if(pendingTaskGroups)progress.append(l('span',T('Task-level duplicate checks (outside this batch)')+' '+T('{0} 组',pendingTaskGroups)));
  progress.title=T('Needs your review: {0}. Reviewed: {1} of {2}.',needs,done,total)+(pendingTaskGroups?' '+T('Task-level duplicate checks (outside this batch)')+': '+pendingTaskGroups+'.':'');
  meta.append(progress);
  if(loadState)meta.append(loadingStatus());
  selector.append(meta);
  const sources=n('details',null,{class:'sources-detail'}),sourceHead=n('summary');sourceHead.append(l('span',T('Source files')+' · '+(batch.files||[]).length),icon('chevron'));const sourceList=n('div');for(const file of batch.files||[])sourceList.append(l('span',file.filename||file.name,{class:'file'}));sources.append(sourceHead,sourceList);meta.append(sources);const explain=b('Help',helpDialog);explain.prepend(icon('info'));meta.append(explain);
  const toolbar=n('div',null,{class:'compact-tools'}),undo=write('Undo last review',I.undo,!(batch.undo?.available||legacyUndo));undo.classList.add('undo');undo.prepend(icon('undo'));undo.title=navigator.platform.includes('Mac')?'⌘ Z':'Ctrl Z';const bulk=write('Confirm eligible duplicates',()=>bulkDialog('candidate'),!groups.some(group=>group.bulk_eligible===true)),keep=write('Keep existing information in bulk',()=>bulkDialog('metadata'),!records.some(r=>r.metadata&&r.metadata.action==null));toolbar.append(bulk,keep,undo);
  host.replaceChildren(selector,toolbar,n('p',null,{class:'status-message',role:'status','aria-live':'polite'}));host.querySelector('.status-message').textContent=errorMessage;
   renderMergeFeedback(mergeFeedback);
   if(active&&AI)AI.toolbar({
     host,batchId:active,batchName:batchLabel(batch),visible:visible.slice(page*20,page*20+20),candidates:groups,
     batchItems:all.filter(item=>!item.legacy&&(item.members
       ?item.kind!=='identity_conflict'&&['pending','undecided'].includes(item.status)
       :M.reason(item)==='metadata'&&item.metadata&&item.metadata.action==null)),
     readyForReview:loadState?.phase==='complete',
     canStartBatchReview:()=>!dirty&&!busy&&loadState?.phase==='complete',
     openReviewItem(item){
       const old=view();tab=category(item);selected=id(item);
       const matching=items().filter(row=>category(row)===tab);
       const ordered=tab==='later'?laterOrdered(matching):matching;
       page=Math.max(0,Math.floor(ordered.findIndex(row=>id(row)===selected)/20));
       render();position(old);
       host.querySelector('.queue-item[aria-current="true"]')?.focus({preventScroll:true});
     },
     canManage:batch.can_manage,undoAvailable:batch.undo?.available,
     currentKeeper:defaultKeeper, /* review67 L-34：AI 建议与人工复核共用保留者默认值。 */
     busy,redraw,refresh:()=>I.open(active,true)
   });/* #12：撤销窗口说明单独成行（顶部 .status-message 的既有文案 'Saved' 保持逐字不变）。 */if(errorMessage===T('Saved')&&saveNote){const note=n('p',null,{class:'save-undo-note',role:'status','aria-live':'polite',style:'font-size:.72rem;color:var(--muted);margin:0 0 4px'});note.textContent=saveNote;host.append(note);}

  const tabs=n('div',null,{class:'tabs-wrap'}),nav=n('nav',null,{class:'tabs',role:'tablist','aria-label':T('Import review')}),indicator=n('span',null,{class:'indicator'});tabs.append(nav);
  const visibleTabs=Object.keys(labels).filter(key=>key!=='identity'||counts.identity>0||tab==='identity');
  if(legacy.length||taskDuplicates)visibleTabs.push(taskDuplicateTab);
  nav.style.setProperty('--review-tab-count',visibleTabs.length);
  for(const key of visibleTabs){const label=key===taskDuplicateTab?'Task-level duplicate checks (outside this batch)':labels[key];const button=b(label,()=>{const old=view();tab=key;page=0;selected=null;dirty=false;render();position(old);},'tab');button.disabled=busy;button.setAttribute('role','tab');button.id='wf-review-tab-'+key;button.setAttribute('aria-selected',String(key===tab));button.tabIndex=key===tab?0:-1;button.setAttribute('aria-controls','wf-import-attention');/* r10-U2（F32）：计数常显单位小字（触屏读不到 title/aria）；「≥」只在
   加载未完成且计数非零时出现——空分类不再显示「≥ 0」。 */{const count=Number(counts[key])||0,unknown=loadState?.phase!=='complete'&&count>0;button.append(l('span',(unknown?'≥ ':'')+count,{class:'count'}),n('span',TAB_UNIT_TEXT[tabUnit[key]||'groups'],{class:'count-unit'}));}nav.append(button);}nav.append(indicator);host.append(tabs);nav.onkeydown=e=>{if(busy)return;const keys=visibleTabs,index=keys.indexOf(tab);let next;if(e.key==='ArrowRight')next=(index+1)%keys.length;if(e.key==='ArrowLeft')next=(index+keys.length-1)%keys.length;if(e.key==='Home')next=0;if(e.key==='End')next=keys.length-1;if(next!=null){e.preventDefault();tab=keys[next];page=0;selected=null;render();document.getElementById('wf-review-tab-'+tab)?.focus({preventScroll:true});}};function moveBar(animate){cancelAnimationFrame(indicatorFrame);const chosen=nav.querySelector('[aria-selected=true]');if(!chosen?.isConnected||!chosen.getClientRects().length)return;const x=chosen.offsetLeft,w=chosen.offsetWidth;if(!animate||!previous||matchMedia('(prefers-reduced-motion:reduce)').matches){indicator.style.left=x+'px';indicator.style.width=w+'px';return;}const start=performance.now(),left=previous.left,right=left+previous.width,forward=x>=left,ease=t=>1-Math.pow(1-Math.max(0,Math.min(1,t)),3);function step(now){if(!chosen.isConnected)return;const t=now-start;let a=left+(x-left)*ease((t-(forward?100:0))/360),z=right+(x+w-right)*ease((t-(forward?0:100))/360);const bump=Math.sin(Math.PI*Math.min(1,Math.max(0,(t-330)/130)))*2;forward?z+=bump:a-=bump;indicator.style.left=a+'px';indicator.style.width=Math.max(2,z-a)+'px';if(t<460)indicatorFrame=requestAnimationFrame(step);else{indicator.style.left=x+'px';indicator.style.width=w+'px';}}indicatorFrame=requestAnimationFrame(step);}indicatorFrame=requestAnimationFrame(()=>moveBar(true));let firstResize=true;indicatorObserver=new ResizeObserver(()=>{if(firstResize){firstResize=false;return;}moveBar(false);});indicatorObserver.observe(nav);
  const space=n('div',null,{class:'review-space',id:'wf-import-attention',role:'tabpanel','aria-labelledby':'wf-review-tab-'+tab}),side=n('aside',null,{class:'queue-side'}),label=n('div',null,{class:'queue-label'}),queue=n('div',null,{class:'queue'});label.append(n('span',taskDuplicates?(showDecidedDuplicates?'已核验':'待核验'):labels[tab]),l('span',visible.length));side.append(label,queue);if(taskDuplicates){space.setAttribute('data-legacy-scope','true');host.append(taskDuplicateFilter());}{/* r10-U2（导入12项 #10-A）：'稍后处理' 栏按「我暂缓的 / 等待关联记录」分组，
   组头常显并给出该组该做什么；其它页签保持单一队列。 */let seenGroup='';for(const item of visible.slice(page*20,page*20+20)){if(tab==='later'){const group=laterGroup(item);if(group!==seenGroup){seenGroup=group;const head=n('div',null,{class:'queue-group-label','data-later-group':group,style:'display:flex;justify-content:space-between;gap:6px;margin:2px 0 0;padding:4px 2px;font-size:11px;font-weight:600;color:var(--muted);border-top:1px solid var(--border)'}),count=visible.filter(entry=>laterGroup(entry)===group).length;head.append(n('span',LATER_GROUP_LABEL[group]),l('span',count));queue.append(head);}}const key=id(item),aiBadge=AI?.badge(active,item),rowSignature=JSON.stringify([item,tab,busy,RFLang.get(),category(item),scopeBadge(item),aiBadge?.outerHTML]),cached=queueCache.get(key);if(cached?.signature===rowSignature){cached.button.classList.toggle('active',key===selected);cached.button.setAttribute('aria-current',String(key===selected));queue.append(cached.button);continue;}const button=b('',()=>{const old=view();selected=key;dirty=false;render();position(old);},'queue-item'+(key===selected?' active':''));queueCache.set(key,{signature:rowSignature,button});button.disabled=busy;button.id='wf-queue-'+encodeURIComponent(key);button.setAttribute('aria-current',String(key===selected));/* 高4（评审修正）：队列项同款状态徽标（仅已完成分类），与阅读卡同一 completionBadge，语义一致。 */if(category(item)==='completed'){const state=completionBadge(item);button.append(n('span',state,{class:'badge'+(state==='已核验待启用'?' amber':'')}));}/* r10-U2（F30）：稍后处理栏的两个来源徽标（依赖阻塞/仅本浏览器）。 */{const scope=scopeBadge(item);if(scope)button.append(n('span',scope,{class:'badge amber'}));}button.append(l('span',title(item),{class:'qtitle'}));if(aiBadge)button.append(aiBadge);queue.append(button);}}if(visible.length>20){const prev=b('Previous page',()=>{page--;selected=null;render();}),next=b('Next page',()=>{page++;selected=null;render();});prev.disabled=page===0;next.disabled=(page+1)*20>=visible.length;side.append(prev,next);}const main=n('div',null,{class:'main-panel'}),item=visible.find(item=>id(item)===selected);main.append(item?(held?.key===selected&&held.tab===tab&&held.card?.dataset.reviewFingerprint===JSON.stringify(item)?held.card:reader(item)):empty());const mobileNav=n('div',null,{class:'record-nav'}),pick=n('select',null,{'aria-label':T('Choose a review record')});for(const [index,r] of (compactViewport.matches?visible:[]).entries())pick.append(l('option',(index+1)+'/'+visible.length+' · '+title(r),{value:id(r)}));pick.value=selected||'';pick.disabled=busy||!visible.length;pick.onchange=()=>{const old=view();selected=pick.value;dirty=false;render();position(old);};const at=visible.findIndex(r=>id(r)===selected),step=delta=>{const old=view();selected=id(visible[at+delta]);dirty=false;render();position(old);},prev=b('',()=>step(-1)),next=b('',()=>step(1));prev.append(icon('chevron'));prev.classList.add('previous');prev.setAttribute('aria-label',T('Previous record'));next.append(icon('chevron'));next.setAttribute('aria-label',T('Next record'));prev.disabled=busy||at<=0;next.disabled=busy||at<0||at>=visible.length-1;mobileNav.append(prev,pick,next);space.append(side,mobileNav,main);host.append(space);/* r10-U2（F34）：撤销按钮禁用时按原因给 title——启用后核验窗口关闭
   （本地记录的启用事实或服务端已无可用撤销）/ 本次尚无保存 / 无管理权；
   可撤销时退回原快捷键提示。 */{const undoReason=!batch.can_manage?'Only the task owner can undo import review':!(batch.undo?.available||legacyUndo)?(legacyUndoBlocked?'Records in your last review changed afterwards, so that step can no longer be undone.':undoClosedByActivation?'Adding records to the task closed the undo window; earlier reviews can no longer be undone':'Nothing to undo yet'):'Undo ends when you add records to the task, save another review, or someone else changes the data.';undo.title=T((navigator.platform.includes('Mac')?'⌘ Z':'Ctrl Z')+' · ')+T(undoReason);}if(held?.card===main.firstElementChild){for(const button of main.querySelectorAll('[data-import-mutation]'))button.disabled=busy||!batch.can_manage||(button.dataset.importActivation?!ImportReviewUpdates.canActivate(batch,busy):button.dataset.importBlocked==='true');for(const radio of main.querySelectorAll('input[type=radio][data-import-blocked],input[type=checkbox][data-import-field],select[data-import-field],textarea[data-import-field]'))radio.disabled=busy||!batch.can_manage||radio.dataset.importBlocked==='true';}const bar=n('div',null,{class:'footer-bar',id:'wf-import-activation'}),help=n('div');/* r10-U2（导入12项 #2 文案级）：把抽象动作名讲清——「加入任务/补充来源」而
   不是「启用（过滤）」；副标题明确它不作出纳入决定、不改变筛选结果。 */
 help.append(n('b','Add reviewed records to the task'),n('p','Adds resolved records or source links. This is not an inclusion decision; unresolved candidates and information differences stay staged.'));const activate=write(ADD_TO_TASK,confirmActivation,!active||!ImportReviewUpdates.canActivate(batch,busy));activate.classList.add('primary');activate.append(l('span',' ('+readyCount()+')'));bar.append(help,activate);host.append(bar);const controls=n('div',null,{class:'report-actions'});controls.append(b('All batches',I.list),b('Export provenance CSV',I.exportCurrent),b('Refresh',()=>I.open(active,true)));host.append(controls);const shown=new Set(visible.slice(page*20,page*20+20).map(id));for(const key of queueCache.keys())if(!shown.has(key))queueCache.delete(key);for(const control of controls.querySelectorAll('button'))control.disabled=busy;if(!batch.can_manage)host.querySelector('.status-message').textContent=T('The task owner reviews metadata and activates records.');
   if(batch.hold_for_replacement)help.replaceChildren(n('p','import_correction.held_for_replacement'));
  }
 function empty() {
   const card=n('div',null,{class:'card empty'});
   if(loadState?.phase==='failed'){
     // The adjacent status preserves the actual error and the retry action.
     card.append(icon('shield'),n('h3','Loading interrupted'));
   }else if(loadState && loadState.phase!=='complete'){
     const title=n('h3','More records are loading');
     globalThis.RFWait?.(title);
     card.append(title,n('p','Review loaded records in another category or wait for more records.'));
   }else{
     card.append(icon('check'),n('h3','No records in this category'),n('p','Choose another category or import batch.'));
   }
   return card;
 }
 function reader(item){const card=n('article',null,{class:'card','data-review-fingerprint':JSON.stringify(item)}),head=n('header',null,{class:'card-head'}),kicker=n('div',null,{class:'card-kicker'});/* r10-U2（导入12项 #6-A）：任务级 legacy 组已移出批次页签，阅读卡 kicker 如实
   标「任务级重复核验（不属于本批次）」而不再借用当前页签名。 */kicker.append(item.legacy?n('span','Task-level duplicate checks (outside this batch)',{class:'badge'}):n('span',labels[tab],{class:'badge'+(tab==='metadata'?' amber':'')}));
/* r10-U2（#6-A）：任务级组已不在分类页签里，阅读卡自身必须给出待核验/已核验状态
   （原先靠 tab==='completed' 分支加徽标，legacy 进不了该分支）。 */
if(item.legacy){const decided=['duplicate','not_duplicate'].includes(item.status);kicker.append(n('span',decided?'已核验':'待核验',{class:'badge'+(decided?'':' amber')}));}/* 高4（F29 已完成栏两种状态无区分）：已完成分类混合“已启用记录”与
   “已核验待启用候选”，按条目实际状态加徽标区分，避免反复再启用或漏启用。 */if(tab==='completed'){const state=completionBadge(item);kicker.append(n('span',state,{class:'badge'+(state==='已核验待启用'?' amber':'')}));}/* r10-U2（导入12项 #1-A）：已完成栏混合三类终态——记录已加入任务 /
   组结论已存且全组已激活 / 任务级遗留核验。kicker 加流向徽章讲清，
   已决但未启用的组去向另在保存后提示（见 toast）。 */{const flow=item.legacy?'Task-level, outside this batch':!item.members&&M.reason(item)==='completed'?'Added to the task':item.members&&item.members.length>0&&item.members.every(m=>m.ref_type==='active'||m.record?.state==='active')?'Group decided; all records added to the task':'';if(flow)kicker.append(n('span',flow,{class:'badge hint-flow'}));}kicker.append(l('small',item.filename||T(item.legacy?'Task duplicate checks':'Source record'),{class:'hint'}));const heading=item.kind==='identity_conflict'?'import.identity.question':'Are these records the same article?';
head.append(kicker,item.members?n('h3',heading):l('h3',title(item)));kicker.querySelector('.hint')?.remove();const body=n('div',null,{class:'card-body'}),actions=n('div',null,{class:'card-actions'}),help=n('div',null,{class:'result-help'});card.append(head,body,actions,help);item.members?candidateReader(item,body,actions,help):recordReader(item,body,actions,help);return card;}
 function recordCard(member,choice,showTitle=true,identity=false){const article=member.article||member.record?.article||member.record?.original||member,card=n('div',null,{class:'record'});if(member.ref_type==='active'||member.imported_in_batch===0)card.append(n('span','Current bibliographic information',{class:'badge'}));if(choice)card.append(choice);if(showTitle)card.append(l('h3',article.title||member.ref_id||'—'));let raw=article.raw||{};if(article.raw_json){try{raw=JSON.parse(article.raw_json);}catch(_){}}const dl=n('dl');for(const [field,key] of [['authors','Authors'],['year','Year'],['journal',identity?'import.identity.publication':'Journal'],['doi','DOI']])dl.append(n('dt',key),l('dd',article[field]||'—'));dl.append(n('dt','Source file'),l('dd',member.record?.filename||member.source_file||raw.source_file||'—'));if(article.item_type)dl.prepend(n('dt','Record type'),l('dd',importRecordType(article.item_type)));
   card.append(dl,U.details('View original source record',l('pre',JSON.stringify(member.record?.original||raw||member,null,2))));return card;}
 function redraw(){const old=view();render();position(old,true);}
 const memberId=member=>member.ref_id||member.zotero_key;
 const reviewKey=item=>W.scope()+':'+active+':'+id(item);
 const suggestedId=item=>item.suggested_keeper?.keeper_key||item.suggested_keeper?.keeper_record_id;
 /* review67 L-34：只采用仍可选的人工选择或已保存值。 */
 function rememberedKeeper(item,allowed){
   return [keepers.get(reviewKey(item)),item.keeper_key,item.keeper_record_id]
     .find(keeper=>keeper&&allowed.some(member=>memberId(member)===keeper));
 }
 function selectableKeepers(item){
   const members=item.members||[];
   const active=members.filter(member=>member.ref_type==='active');
   return !item.legacy&&active.length?active:members;
 }
 function defaultKeeper(item,allowed=selectableKeepers(item)){
   const suggested=suggestedId(item);
   return rememberedKeeper(item,allowed)||
     (allowed.some(member=>memberId(member)===suggested)?suggested:memberId(allowed[0]||{}));
 }
 const memberTitle=member=>member?.article?.title||member?.record?.article?.title||member?.title||member?.ref_id||'—';
 /* A translated sentence with parameters (the node helpers only take a key). */
 function text(key,...args){const node=n('span',key);node.textContent=T(key,...args);return node;}
 /* Decided task-level groups carry their outcome per member. A partial merge
    stores the retained record on each merged member only, so the group-level
    keeper_key cannot tell which records were merged into which. Same roles as
    the CSV export: keeper, merged, standalone (finished review) or unreviewed. */
 function memberOutcomes(item){
   const members=item.members||[],keepers=new Map();
   for(const member of members)if(member.review_keeper)keepers.set(memberId(member),member.review_keeper);
   if(item.status==='duplicate'&&item.keeper_key)for(const member of members)if(memberId(member)!==item.keeper_key)keepers.set(memberId(member),item.keeper_key);
   const retained=new Set(keepers.values()),decided=['duplicate','not_duplicate'].includes(item.status);
   return new Map(members.map(member=>{const key=memberId(member),target=keepers.get(key)||'';return [key,target&&target!==key?{role:'merged',into:target}:retained.has(key)?{role:'keeper'}:{role:decided?'standalone':'unreviewed'}];}));
 }
 function memberOutcome(outcome,item){
   const box=n('p',null,{class:'member-outcome'});
   if(!outcome||outcome.role==='unreviewed')return box;
   const label=n('span',null,{class:'badge'});
   if(outcome.role==='merged')label.textContent=T('Merged into record #{0}',item.members.findIndex(member=>memberId(member)===outcome.into)+1);
   else label.textContent=T(outcome.role==='keeper'?'Retained record':'Kept separately');
   box.append(label);
   return box;
 }
 /* What the viewer can already read for these records through their own
    screening and coding endpoints. The merge confirmation names the saved work
    that stays on each record; when the reads fail it keeps the general note. */
 async function savedWorkFor(members){
   const results=await Promise.allSettled([api(taskApi()+'/decisions'+scrQ()),...members.map(member=>api(taskApi()+'/coding/values/'+encodeURIComponent(memberId(member))+scrQ()))]);
   if(results.some(result=>result.status!=='fulfilled'))return null;
   const decisions=results[0].value?.decisions,coding=results.slice(1).map(result=>result.value?.values);
   if(!Array.isArray(decisions)||coding.some(values=>!values||typeof values!=='object'))return null;
   return members.map((member,index)=>({member,saved:decisions.some(row=>row.zotero_key===memberId(member))||Object.keys(coding[index]).length>0}));
 }
 const keeperFields=member=>member?.ref_type==='active'?{keeper_key:member.ref_id}:{keeper_record_id:member.ref_id};
 function keeperCaption(item,keeper){
   const member=item.members.find(row=>memberId(row)===keeper);
   const details=[member?.record?.filename,member?.record?.row_locator||member?.record?.row_index].filter(Boolean);
   return [memberTitle(member),...details].join(' · ');
 }
 function keeperReasons(item){
   const reasons=item.suggested_keeper?.reasons||[];
   return reasons.map(reason=>T('import.merge.reason.'+reason)).join(' · ');
 }
 function bulkReason(item){
   return item.bulk_eligible===false&&item.bulk_ineligible_reason
     ?T('import.merge.ineligible.'+item.bulk_ineligible_reason):'';
 }
 function selectedDuplicateReader(item,body,actions,help){
   const key=reviewKey(item),members=item.members;
   const selection=fieldEdits.get(key)||{selected:new Set(),keeper:''};
   const compare=n('div',null,{class:'compare'});
   const caption=member=>{
     const article=member.article||member.record?.article||member.record?.original||member;
     return ['#'+(members.indexOf(member)+1),article.authors,article.year,article.doi,article.title]
       .filter(Boolean).join(' · ');
   };
   const label=n('label','Primary record to keep after merging',{class:'identity-basis'});
   const keeper=n('select',null,{'data-import-field':''});
   label.append(keeper);
   const merge=write('Merge selected duplicates',()=>{
     const chosen=members.filter(member=>selection.selected.has(memberId(member)));
     const dialog=n('dialog',null,{'aria-label':T('Merge selected duplicates')});
     const list=n('ul'),items=new Map();
     for(const member of chosen){
       const row=l('li',caption(member)+(memberId(member)===selection.keeper?' · '+T('Retained record'):''));
       items.set(memberId(member),row);list.append(row);
     }
     /* A task-level merge links records; it does not move saved decisions,
        coding values or notes to the retained record. Say so before the user
        commits, and name the records of this selection that hold such work. */
     const note=n('p','Merging links the selected records to the retained record. Saved screening decisions, coding values and notes are not moved: they stay on the record they were saved for, and merged records leave the screening and coding queues. To see that work again, undo this merge or reopen the review.');
     const saveNoteForRow=row=>{const item=items.get(memberId(row.member));if(!item||!row.saved)return;const note=n('div','Saved screening decisions, coding values or notes on record #{0} stay on that record.');note.textContent=T('Saved screening decisions, coding values or notes on record #{0} stay on that record.',members.indexOf(row.member)+1);item.append(note);};
     const submit=b('Merge selected duplicates',()=>{
       dialog.close();dialog.remove();
       mutate(item,{status:'merge_selected',keeper:selection.keeper,member_keys:[...selection.selected]});
     });
     const cancel=b('Cancel',()=>dialog.close());
     dialog.addEventListener('close',()=>dialog.remove(),{once:true});
     dialog.append(n('h3','Merge selected duplicates'),list,note,submit,cancel);
     host.append(dialog);dialog.showModal();cancel.focus();
     void savedWorkFor(chosen).then(rows=>{if(!dialog.isConnected||!rows)return;rows.forEach(saveNoteForRow);}).catch(()=>{});
   },true);
   /* The two primary actions explain themselves in the card, not only on
      hover: the text is visible, referenced by aria-describedby and mirrored
      in title. The explanations follow the real enabling conditions. */
   const mergeHelp=n('p',null,{id:'wf-dup-merge-help'}),keepHelp=n('p',null,{id:'wf-dup-keep-help'});
   keepHelp.textContent=T('Keeps every record separate and finishes this review. Available without selecting any record.');
   merge.setAttribute('aria-describedby',mergeHelp.id);
   function update(){
     keeper.replaceChildren(n('option','import.review.select_keeper',{value:''}));
     for(const member of members.filter(member=>selection.selected.has(memberId(member)))){
       const value=memberId(member);
       keeper.append(l('option',caption(member),{value}));
     }
     if(!selection.selected.has(selection.keeper))selection.keeper='';
     keeper.value=selection.keeper;
     label.hidden=selection.selected.size<2;
     keeper.disabled=busy||!batch.can_manage||selection.selected.size<2;
     keeper.dataset.importBlocked=String(selection.selected.size<2);
     merge.dataset.importBlocked=String(!selection.keeper||selection.selected.size<2);
     merge.disabled=busy||!batch.can_manage||merge.dataset.importBlocked==='true';
     merge.title=mergeHelp.textContent=selection.selected.size<2
       ?T(selection.selected.size?'Select one more record, then choose the record to retain.':'Select at least two records to merge them into one retained record.')
       :T(selection.keeper?'Merges the selected records into the retained record. Saved screening decisions, coding values and notes stay on the record they were saved for.':'Choose the primary record to keep after merging.');
   }
   keeper.onchange=()=>{selection.keeper=keeper.value;fieldEdits.set(key,selection);dirty=true;update();};
   for(const member of members){
     const value=memberId(member);
     const control=n('label');
     if(member.review_keeper){
       control.append(n('span',member.review_keeper===value?'Retained record':'Duplicate confirmed'));
     }else{
       const checkbox=n('input',null,{type:'checkbox','data-import-field':''});
       checkbox.checked=selection.selected.has(value);
       checkbox.disabled=busy||!batch.can_manage;
       checkbox.onchange=()=>{
         if(checkbox.checked)selection.selected.add(value);else selection.selected.delete(value);
         fieldEdits.set(key,selection);dirty=true;update();
       };
       control.append(checkbox,l('span','#'+(members.indexOf(member)+1)+' · '+T('Select for duplicate merge')));
     }
     compare.append(recordCard(member,control));
   }
   body.append(n('p','Select only the records for the same publication',{class:'hint'}),compare,label);
   const keepAll=write(members.some(member=>member.review_keeper)?'Finish review and keep remaining records':'Not duplicates — keep all',()=>mutate(item,{status:'not_duplicate'}));
   keepAll.title=keepHelp.textContent;keepAll.setAttribute('aria-describedby',keepHelp.id);
   actions.append(merge,keepAll);
   help.hidden=false;help.append(mergeHelp,keepHelp);
   update();
 }
 function candidateReader(item,body,actions,help){
   const compare=n('div',null,{class:'compare'}),members=item.members||[];
   const activeMembers=members.filter(member=>member.ref_type==='active'),key=reviewKey(item);
   const final=['duplicate','not_duplicate'].includes(item.status);
   const identity=item.kind==='identity_conflict';
   if(item.legacy&&!final&&(members.length>2||members.some(member=>member.review_keeper))){
     selectedDuplicateReader(item,body,actions,help);return;
   }
   const basis=()=>fieldEdits.get(key)?.basis?.trim()||undefined;
   if(identity&&!final){
     body.append(n('p','import.identity.explanation',{class:'hint'}));
     const fields=identityConflictFields(item.conflict_fields);
     if(fields.length)body.append(l('p',T('import.identity.conflict_fields',fields.join(' · ')),{class:'hint'}));
   }
   /* review67 L-34：已裁决记录只显示已保存结果。 */
   let keeper=final?(item.keeper_key||item.keeper_record_id):defaultKeeper(item);
   if(!members.some(member=>memberId(member)===keeper))keeper=undefined;
   const reason=keeperReasons(item),ineligible=bulkReason(item);
   const suggestion=identity?null:AI?.suggestion(active,item);
   const hint=n('p',null,{class:'hint'});
   const updateHint=()=>{hint.textContent=keeper&&keeper===suggestedId(item)&&reason
     ?T('import.review.keeper_reason',{keeper:keeperCaption(item,keeper),reasons:reason}):'';hint.hidden=!hint.textContent;};
   if(suggestion)body.append(AI.summary(suggestion));
   if(!final){updateHint();body.append(hint);if(ineligible&&!identity)body.append(l('p',ineligible,{class:'hint'}));}
   const conflictTools=n('div');
   function renderConflict(){
     const member=members.find(row=>memberId(row)===keeper);
     conflictTools.replaceChildren();
     if(!identity&&!item.legacy&&!final&&member&&batch.can_manage&&activeMembers.length<2){
       const controls=AI?.conflict({batchId:active,item,keeper:keeperFields(member),busy,redraw,
         refresh:()=>I.open(active,true),apply:payload=>mutate(item,{status:'duplicate',keeper,...payload})});
       if(controls)conflictTools.append(controls);
     }
   }
   const outcomes=item.legacy&&final?memberOutcomes(item):null;
   for(const member of members){
     const value=memberId(member);
     if(outcomes){compare.append(recordCard(member,memberOutcome(outcomes.get(value),item),true,identity));continue;}
     const choice=n('label'),radio=n('input',null,{type:'radio',name:'keeper-'+item.review_id,value});
     radio.checked=keeper===value;
     radio.dataset.importBlocked=String(final||(!item.legacy&&activeMembers.length>0&&member.ref_type!=='active'));
     radio.disabled=busy||!batch.can_manage||radio.dataset.importBlocked==='true';
     radio.onchange=()=>{keepers.set(key,value);keeper=value;dirty=true;updateHint();renderConflict();};
     choice.append(radio,n('span',identity?'import.identity.keeper':'Retain this record'));
     compare.append(recordCard(member,choice,true,identity));
   }
   body.append(compare,conflictTools);
   renderConflict();
   if(!final){
     if(identity){
       const label=n('label','import.identity.basis',{class:'identity-basis'});
       const input=n('textarea',null,{rows:2,maxlength:2000,'data-import-field':''});
       input.value=fieldEdits.get(key)?.basis||'';
       input.disabled=busy||!batch.can_manage;
       input.oninput=()=>{fieldEdits.set(key,{basis:input.value});dirty=true;};
       label.append(input);
       body.append(label);
     }
     const confirm=write(identity?'import.identity.same':'Confirm duplicate and retain selected',
       ()=>mutate(item,identity?{status:'duplicate',keeper,basis:basis()}:{status:'duplicate',keeper}),
       !keeper||activeMembers.length>1||(identity&&members.length<2));
     const different=write(identity?'import.identity.separate':'Not duplicates — keep all',
       ()=>mutate(item,identity?{status:'not_duplicate',basis:basis()}:{status:'not_duplicate'}));
     // Recommendations belong in the explanation, never in a preferred decision style.
     const later=write('Review later',()=>mutate(item,{status:'undecided'}));
     later.classList.add('later');
     actions.append(confirm,different,later);
     help.hidden=activeMembers.length<=1;
     if(activeMembers.length>1)help.textContent=T('Multiple active records cannot be merged here. Their saved work remains available.');
   }else{
     const result=identity
       ? (item.status==='duplicate'?'import.identity.same_saved':'import.identity.separate_saved')
       : (item.status==='duplicate'?'Duplicate confirmed':'Not duplicates');
     body.append(n('p',item.legacy&&members.some(member=>member.review_keeper)?'Selected duplicate merges saved':result));
     if(outcomes){const merged=[...outcomes.values()].filter(outcome=>outcome.role==='merged').length;if(merged)body.append(text('{0} records merged into retained records',merged));}
     if(item.legacy)actions.append(write('Reopen duplicate review',()=>{
       if(window.confirm(T('Reopen this review and restore records merged by it?')))mutate(item,{status:'reopen'});
     }));
     help.hidden=true;
   }
 }
 function metadataTable(metadata,picks,suggestion){
   const table=n('table',null,{class:'wf-metadata-table'}),thead=n('thead'),head=n('tr'),tbody=n('tbody');
   const labels=['Field','Existing bibliographic information','Incoming bibliographic information'];
   if(picks)labels.push('import.review.field_picks.apply');
   for(const key of labels)head.append(n('th',key,{scope:'col'}));
   thead.append(head);
   for(const field of M.comparison(metadata)){
     const row=n('tr',null,{'data-changed':String(field.changed)});
     const highlight=suggestion?.degraded?null:suggestion?.field_picks?.[field.key];
     const left=l('td',field.before||'—',{'data-label':T(labels[1])});
     const right=l('td',field.incoming||'—',{'data-label':T(labels[2])});
     if(highlight==='left'||highlight==='right'){
       (highlight==='left'?left:right).classList.add('rf-import-ai-pick');
       (highlight==='left'?left:right).append(n('small','import.review.ai.suggested',{class:'badge'}));
     }
     row.append(n('th',field.label,{scope:'row'}),left,right);
     if(picks){
       const cell=n('td',null,{'data-label':T(labels[3])});
       if(field.changed){
         const select=n('select',null,{'aria-label':T(field.label)});
         select.append(n('option','import.review.field_picks.keep',{value:'keep'}),n('option','import.review.field_picks.incoming',{value:'incoming'}));
         select.value=picks[field.key]||'keep';
         select.disabled=busy||!batch.can_manage||!!metadata.stale;
         select.dataset.importField='true';
         select.dataset.importBlocked=String(!!metadata.stale);
         select.onchange=()=>{picks[field.key]=select.value;dirty=true;};
         cell.append(select);
       }
       row.append(cell);
     }
     tbody.append(row);
   }
   table.append(thead,tbody);
   const tools=n('div',null,{class:'diff-tools'}),label=n('label'),only=n('input',null,{type:'checkbox'});
   label.append(only,n('span','Only changed fields'));
   only.checked=true;
   only.onchange=()=>[...tbody.children].forEach(row=>row.hidden=only.checked&&row.dataset.changed!=='true');
   only.onchange();
   tools.append(label);
   const wrap=n('div',null,{class:'table-wrap'}),root=n('div');
   wrap.append(table);root.append(tools,wrap);
   return root;
 }
 function recordReader(item,body,actions,help){
   const metadata=item.metadata,pending=metadata&&(metadata.action==null||metadata.action==='pending');
   const key=reviewKey(item),picks=pending?(fieldEdits.get(key)||Object.create(null)):null;
   if(picks)fieldEdits.set(key,picks);
   const suggestion=AI?.suggestion(active,item);
   if(suggestion)body.append(AI.summary(suggestion));
   if(metadata)body.append(metadataTable(metadata,picks,suggestion),U.details('View original source record',l('pre',JSON.stringify(item.original,null,2))));
   else body.append(recordCard({article:item.article||item.original,record:item},null,false));
   if(pending){
     actions.append(write('Keep existing metadata',()=>mutate(item,{action:'keep_existing'})),
       write('Accept incoming metadata',()=>mutate(item,{action:'accept_incoming'}),!!metadata.stale),
       write('import.review.field_picks.apply',()=>mutate(item,{action:'field_picks',picks:{...picks}}),!!metadata.stale),
       write('Review later',()=>{const old=view();defer(id(item),true);selected=null;render();position(old);}));
     actions.lastElementChild.classList.add('later');
     const acceptButton=actions.children[1];if(acceptButton)acceptButton.title=T('Accepts immediately: the library record is updated now, before adding to the task. You can undo before adding to the task.');
     help.textContent=T(metadata.stale?'Existing information changed since this proposal. Keep the current information; accepting this older proposal is unavailable.':'Accepting incoming information updates the library record immediately, before adding to the task; it replaces the fields shown above. Undo is available until records are added to the task.');
   }else if(tab==='later'){
     actions.append(b('Review now',()=>{const old=view();defer(id(item),false);tab=M.reason(item)==='metadata'?'metadata':M.reason(item)==='ready'?'ready':'later';selected=id(item);render();position(old);}));
     if(item.related_batch_id)actions.append(b('Open linked import',()=>I.open(item.related_batch_id)));
     help.textContent=T('A linked record must be added to the task or reviewed first. Existing articles remain available.');
   }else{if(tab==='ready')actions.append(write(ADD_TO_TASK,confirmActivation,!ImportReviewUpdates.canActivate(batch,busy)));help.hidden=true;}
 }
 function helpDialog(){const dialog=n('dialog',null,{'aria-label':T('Import review')}),close=b('Close',()=>{dialog.close();dialog.remove();});dialog.append(n('h2','Import review'),n('p','Compare duplicates and choose which record to retain. For information differences, keep existing information or use incoming information.'),n('p','Reviewed records still need to be added to the task. Unresolved records stay staged.'),close);host.append(dialog);dialog.addEventListener('cancel',()=>dialog.remove());dialog.showModal();close.focus();}
 function applyResult(result,scope){const delta=result.review_updates;if(delta){overlays.apply(delta);records=overlays.merge('records',records);groups=overlays.merge('candidates',groups);legacy=overlays.merge('legacy',legacy);}savedBatch={...result};delete savedBatch.review_updates;if(result.undo?.available)undoClosedByActivation=false;/* 评审修正（渐进加载快照回退）：保存后的计数以
   result.review_updates.review_counts 为权威——后端在同一写事务内经
   review_projection 重算（custom_backend/import_review_actions.py:69），
   decide/metadata/bulk/undo 的 mutate 响应都携带
   （custom_backend/review_imports_api.py:481-486）。权威计数写进 savedBatch
   持久化：loader 后续 notify 以首屏快照 source.result 重建 batch 再叠加
   savedBatch（见 I.open 回调），保存前快照里的旧 review_counts 不再把
   ready 回退（否则页签/按钮/实际可启用三者再度不一致）。
   readyCount()（页签徽标/启用按钮/确认弹窗三处共用）读到的即该权威值；
   无 review_updates 的响应（如 activate，随后由 I.open 重取批次详情）
   退回本地已加载记录推导（F05 核验完按钮仍 (0) 禁用的原始修复语义）。 */const authoritativeCounts=delta&&delta.review_counts;if(authoritativeCounts)savedBatch={...savedBatch,review_counts:authoritativeCounts};batch={...batch,...savedBatch};if(!authoritativeCounts)batch={...batch,review_counts:{...(batch.review_counts||{}),ready:records.filter(r=>M.reason(r)==='ready').length}};if(result.policy_version){reviewVersion=result.policy_version;W.acceptImportVersion(result.policy_version,scope);}legacyUndo=legacyUndo&&batch.legacy_undo_allowed!==false;syncBatchOption();U.importPolicy(batch);}
 function auxiliary(){document.dispatchEvent(new CustomEvent('reviewflow:import-completed'));void Promise.allSettled([Promise.resolve().then(()=>refreshProgress()),Promise.resolve().then(()=>I.notice())]);}
 let mergeFeedback=null;
 function renderMergeFeedback(result){
   if(!result)return;
   const fill=result.merge_fill,collisions=fill?.doi_collision||result.doi_collision||[];
   if(!fill&&!collisions.length)return;
   const box=n('section',null,{class:'rf-import-merge-feedback',role:'status'});
   box.append(n('strong','import.merge.fill_summary.title'));
   if(fill?.articles)box.append(l('p',T('import.merge.fill_summary.filled',{n:fill.articles})));
   for(const [field,count] of Object.entries(fill?.fields||{})){
     box.append(l('p',T('import.merge.fill_summary.field',{field:fieldLabel(field),n:count})));
   }
   if(collisions.length)box.append(n('p','import.merge.fill_summary.doi_collision'));
   for(const warning of collisions){
     const key=warning.reason==='journal_pattern'?'journal_pattern':'occupied';
     box.append(l('p',T('import.merge.doi_collision.'+key,warning)));
   }
   if(fill?.skipped?.length)box.append(n('p','import.merge.fill_summary.skipped'));
   for(const warning of fill?.skipped||[]){
     if(warning.reason==='changed_by_other')box.append(l('p',T('import.merge.skipped.changed_by_other',{field:fieldLabel(warning.field)})));
   }
   host.querySelector('.status-message')?.after(box);
 }
 function fieldLabel(field){
   return T(M.comparison({}).find(row=>row.key===field)?.label||'Field');
 }
 async function saveRequest(path,body,after){
   if(busy)return;
   const old=view(),scope=W.scope(),batchId=active;
   lastView=old;errorMessage=T('Saving…');saveNote='';mergeFeedback=null;busy=true;
   let saved=false;
   render(true);position(old,true);host.setAttribute('aria-busy','true');
   try{
     const result=await api(path,{method:'POST',body});
     if(scope!==W.scope()||batchId!==active)return;
     if(result.review_updates)applyResult(result,scope);
     if(result.metadata_noop){errorMessage=T('import.review.metadata_noop');return;}
     after?.(result);
     dirty=false;saved=true;errorMessage=T('Saved');
     saveNote=(followUp?T(followUp)+' ':'')+T('You can undo this until records are added to the task.');
     followUp='';mergeFeedback=result;auxiliary();
   }catch(error){
     if(scope===W.scope()&&batchId===active){
       if(error.status===409&&path.endsWith('/undo')){
         batch.undo={available:false};savedBatch={...savedBatch,undo:batch.undo};
       }
       errorMessage=W.errorText(error);
       if(error.messageKey==='import_merge.bulk_ineligible'&&error.params?.reason){
         errorMessage+=' '+T('import.merge.ineligible.'+error.params.reason);
       }
       W.error(error);
     }
   }finally{
     busy=false;
     if(scope===W.scope()&&batchId===active){
       host.removeAttribute('aria-busy');render(true);position(old,old.selected===selected);
       if(saved&&old.tab===taskDuplicateTab&&old.selected!==selected){
         requestAnimationFrame(()=>{
           if(scope!==W.scope()||batchId!==active||tab!==taskDuplicateTab)return;
           const queue=host.querySelector('.queue');
           const current=queue?.querySelector('[aria-current=true]');
           if(current)queue.scrollTop=current.offsetTop-queue.offsetTop;
           const heading=host.querySelector('.main-panel h3');
           if(heading){heading.tabIndex=-1;heading.focus({preventScroll:true});}
         });
       }
       if(saved)flashSaved(T('Saved ✓'));
     }
   }
 }
 async function mutate(item,payload){
   let path,body;
   if(item.legacy){
     path=taskApi()+'/title-duplicate-reviews/'+encodeURIComponent(item.review_id)+scrQ();
     body={decision:payload.status,keeper_key:payload.keeper||'',member_keys:payload.member_keys};
   }else{
     path=taskApi()+'/import-batches/'+encodeURIComponent(active)+(item.members?'/candidates/'+encodeURIComponent(item.review_id):'/metadata/'+encodeURIComponent(item.record_id));
     body={...payload,expected_policy_version:W.version()};
     if(payload.keeper){
       const member=item.members.find(row=>row.ref_id===payload.keeper);
       if(!member)return;
       Object.assign(body,keeperFields(member));delete body.keeper;
     }
   }
   await saveRequest(path,body,result=>{
     fieldEdits.delete(reviewKey(item));
     defer(id(item),payload.status==='undecided');
     if(item.kind==='identity_conflict'&&payload.status==='duplicate'){
       followUp='import.identity.merge_next';
     }else if(!item.legacy&&item.members&&['duplicate','not_duplicate'].includes(payload.status)&&item.members.some(m=>m.ref_type!=='active'&&m.record?.state!=='active')){
       followUp='The group decision is saved; its staged member records moved to Ready to add to task.';
     }
     if(item.legacy){
       const status={merge_selected:'undecided',reopen:'pending'}[payload.status]||payload.status;
       const members=item.members.map(member=>{
         if(payload.status==='reopen'){
           const {review_keeper,...rest}=member;return rest;
         }
         return payload.member_keys?.includes(memberId(member))?{...member,review_keeper:payload.keeper}:member;
       });
       const row={...item,members,status,keeper_key:status==='duplicate'?payload.keeper:null};
       if(payload.status==='reopen'){
         showDecidedDuplicates=false;
         const pending=legacy.filter(group=>group===item||!isDecidedDuplicate(group));
         page=Math.floor(Math.max(0,pending.indexOf(item))/20);
       }
       const index=legacy.indexOf(item);
       overlays.apply({legacy:[row]});legacy=overlays.merge('legacy',legacy);
       if(tab===taskDuplicateTab&&!showDecidedDuplicates&&isDecidedDuplicate(row)){
         const remaining=legacy.filter(group=>!isDecidedDuplicate(group));
         const next=legacy.slice(index+1).find(group=>!isDecidedDuplicate(group))||remaining[0];
         selected=next?id(next):null;
         page=next?Math.floor(remaining.indexOf(next)/20):0;
       }
       legacyUndo=result.undo_available===true;savedLegacyUndo=legacyUndo;if(legacyUndo)legacyUndoBlocked=false;if(batch)batch.undo={available:false};
       void refreshReport();
     }
   });
 }
 /* The report of the open batch is rendered when the batch is opened. A
    task-level review changes its screening total without reopening it, so the
    summary is read again; a response for another task, screener or batch is
    ignored, and a failed read leaves the last report with a retry. */
 function refreshReport(){
   const scope=W.scope(),batchId=active;
   if(!batchId)return Promise.resolve();
   return api(taskApi()+'/import-batches/'+encodeURIComponent(batchId)+'?view=all').then(summary=>{
     if(scope!==W.scope()||batchId!==active)return;
     const original=reports.get(batchId)||{},report={...original,...summary,source_files:summary.files,files:original.files};
     I.remember(report);renderImportReport(report);
   }).catch(()=>{
     if(scope!==W.scope()||batchId!==active)return;
     const hint=document.getElementById('repHint');
     if(hint)hint.replaceChildren(n('span','The import report was not refreshed.'),b('Retry / refresh',()=>refreshReport()));
   });
 }
 function bulkDialog(kind){
   const candidates=kind==='candidate';
   /* review67 M-13：与工具条使用同一批次候选范围和服务端资格字段。 */
   const groups=batchGroups();
   const pool=candidates?groups.filter(group=>group.bulk_eligible===true):records.filter(row=>row.metadata&&row.metadata.action==null);
   const chosen=pool.slice(0,100);
   if(!chosen.length||busy||!batch.can_manage)return;
   const scope=W.scope(),batchId=active,policyVersion=W.version(),truncated=pool.length>chosen.length;
   const dialog=n('dialog',null,{'aria-label':T('Confirm bulk review')});
   const heading=candidates?'Confirm eligible duplicates':'Keep existing information in bulk';
   const list=n('div',null,{class:'bulk-list'}),selections=new Map();
   for(const item of chosen){
     const row=n('p');
     row.append(l('b',title(item)));
     if(candidates){
      const allowed=selectableKeepers(item);
       const label=n('label','Retain selected record'),select=n('select',null,{'aria-label':T('Retain selected record')});
       select.append(n('option','import.review.select_keeper',{value:''}));
       for(const member of allowed)select.append(l('option',keeperCaption(item,memberId(member)),{value:memberId(member)}));
        /* review67 L-34：人工选择及已保存值优先，仍可改选。 */
       const keeper=rememberedKeeper(item,allowed);
       if(keeper)select.value=keeper;
       else select.value=suggestedId(item)||'';
       if(!select.value&&allowed.length)select.value=memberId(allowed[0]);
       label.append(select);
       const reason=l('small',keeperReasons(item));
       const updateReason=()=>{reason.hidden=!reason.textContent||select.value!==suggestedId(item);};
       updateReason();
       select.onchange=()=>{updateReason();updateConfirm();};
       selections.set(item.review_id,{select,allowed});
       row.append(label,reason);
     }
     list.append(row);
   }
   const close=()=>{dialog.close();dialog.remove();};
   const cancel=b('Cancel',close);
   const confirm=b(heading,async()=>{
     if(scope!==W.scope()||batchId!==active)return close();
     const actions=[];
     for(const item of chosen){
       if(!candidates){actions.push({kind,id:item.record_id});continue;}
       const {select,allowed}=selections.get(item.review_id);
       const member=allowed.find(row=>memberId(row)===select.value);
       if(!member)return;
       actions.push({kind,id:item.review_id,...keeperFields(member)});
     }
     close();
     await saveRequest(taskApi()+'/import-batches/'+encodeURIComponent(batchId)+'/bulk-review',{expected_policy_version:policyVersion,actions});
   },'primary');
   const updateConfirm=()=>{confirm.disabled=[...selections.values()].some(({select})=>!select.value);};
   updateConfirm();
   /* review67 L-33：说明后端批量资格与本次操作的范围。 */
   dialog.append(n('h2',heading),n('p',candidates?
     'Only loaded candidates marked eligible by the server are included. All records must share a publication DOI, or their title, first author’s surname and year must match and any publication DOIs must agree. Identity conflicts are excluded. Generic or short titles are excluded when matching by title, author and year.':
     'For the loaded records shown below, keep the existing bibliographic information.'),
     l('p',T(truncated?'{0} of {1} items; this bulk action covers the first 100.':'{0} review items',...(truncated?[chosen.length,pool.length]:[chosen.length]))),list);
   if(candidates){
     const skipped=groups.filter(item=>!['duplicate','not_duplicate'].includes(item.status)&&bulkReason(item));
     if(skipped.length){
       const reasons=n('ul');
       for(const item of skipped.slice(0,100))reasons.append(l('li',title(item)+' · '+bulkReason(item)));
       dialog.append(U.details('import.review.bulk_ineligible',reasons));
     }
   }
   dialog.append(n('p','This bulk submission can be undone as one step before adding to the task.'),n('p','Reviewed records still need to be added to the task. Unresolved records stay staged.'),cancel,confirm);
   host.append(dialog);dialog.addEventListener('close',()=>dialog.remove(),{once:true});dialog.showModal();cancel.focus();
 }
 function confirmActivation(){if(!ImportReviewUpdates.canActivate(batch,busy))return;const count=readyCount();if(!count||!batch.can_manage)return;const dialog=n('dialog',null,{'aria-labelledby':'wf-activate-title'});dialog.append(n('h2','Add reviewed records to the task',{id:'wf-activate-title'}),l('p',T('This will add {0} reviewed record(s) to the task.',count)),n('p','Adding records enables resolved records or source links. This is not an inclusion decision; unresolved records stay staged, and repeating it does not add duplicate work.'),n('p','Adding to the task ends the undo window for these import-review actions.',{class:'warning'}));const buttons=n('div',null,{class:'buttons'}),cancel=b('Cancel',()=>{dialog.close();dialog.remove();}),confirm=b('Add reviewed records to the task',async()=>{confirm.disabled=true;try{await activate();dialog.close();dialog.remove();}catch(error){confirm.disabled=false;throw error;}},'primary');buttons.append(cancel,confirm);dialog.append(buttons);host.append(dialog);dialog.addEventListener('cancel',()=>dialog.remove());dialog.showModal();cancel.focus();}
 async function activate(){const scope=W.scope(),batchId=active,old=view();if(busy)return;busy=true;activationEpoch++;activationInFlight=true;/* L-02：启用不再 ++ticket（烧毁加载器读代次→启用失败后后台分页永久停滞，
    复现：out/external_reviews/gpt_luna_findings_verification.md L-02 节）；改用
    独立激活代次只暂停**启用前**创建的加载器（valid() 见 I.open——启用期间
    新开的批次/刷新加载器不受影响，r7 首版全局暂停曾使其假完成），失败时
    恢复续拉。 */let failed=false;try{await api(taskApi()+'/import-batches/'+encodeURIComponent(batchId)+'/activate',{method:'POST',body:{expected_policy_version:W.version()}});if(scope!==W.scope()||batchId!==active)return;lastView=null;await W.refresh('import',false);if(scope!==W.scope()||batchId!==active)return;activationInFlight=false;undoClosedByActivation=true;await I.open(batchId,true);errorMessage=T('Records were added to the task. The review undo window for earlier actions is now closed.');document.dispatchEvent(new CustomEvent('reviewflow:import-completed'));await refreshProgress();await I.notice();}catch(error){failed=true;throw error;}finally{busy=false;activationInFlight=false;/* L-02：激活失败不丢加载器——无条件恢复**当前** loader（保留已加载页与
       视图状态，从缺口续拉到 complete；不依赖 batchId===active/loadState.phase
       ——激活期间可能已有新的 I.open（Refresh/切批次），恢复的必须是当前
       loader，且 resume() 自带 valid() 守卫，无效即空转）。 */if(failed&&loader)void loader.resume();if(scope===W.scope()&&batchId===active){render();position(old);}}}
 I.undo=async()=>{if(busy||!batch?.can_manage)return;const useNew=batch.undo?.available,old=lastView||view();if(useNew){await saveRequest(taskApi()+'/import-batches/'+encodeURIComponent(active)+'/undo',{expected_policy_version:W.version()},()=>{tab=old.tab;selected=old.selected;page=old.page;defer(old.selected,false);});position(old,true);}else{const scope=W.scope(),batchId=active;busy=true;try{await api(taskApi()+'/title-duplicate-undo'+scrQ(),{method:'POST'});if(scope!==W.scope()||batchId!==active)return;tab=old.tab;selected=old.selected;page=old.page;defer(old.selected,false);legacyUndoBlocked=false;await I.open(active,true);auxiliary();}catch(error){if(scope!==W.scope()||batchId!==active)return;/* The server refused the undo (409): the saved step no longer meets its precondition. Drop it and read the eligibility again instead of offering the same failing step. */if(error.status===409){savedLegacyUndo=false;legacyUndo=false;legacyUndoBlocked=true;errorMessage=W.errorText(error);await I.open(active,true);}W.error(error);}finally{busy=false;if(scope===W.scope()&&batchId===active){render();position(old,true);/* The batch was reopened while this undo was busy, so the loader skipped its
       own rendering; clear its busy mark with the final render. */host.removeAttribute('aria-busy');}}}};
 /* Undo eligibility is read again whenever the import page is shown again:
    work saved on another page (a screening decision on a merged-group record)
    can invalidate the newest task-level step. */
 I.undoEligibility=async()=>{const scope=W.scope(),batchId=active;try{const result=await api(taskApi()+'/title-duplicate-reviews'+scrQ()+(scrQ()?'&':'?')+'limit=1&offset=0');if(scope!==W.scope()||batchId!==active||busy||!host.querySelector('.review-space')||host.querySelector('dialog[open]'))return;const available=result.undo_available===true;/* The status line names the reason too: the tooltip of a disabled button is out of reach for touch and keyboard. */if(savedLegacyUndo&&!available){if(!legacyUndoBlocked)errorMessage=T('Records in your last review changed afterwards, so that step can no longer be undone.');legacyUndoBlocked=true;}legacyUndo=available;savedLegacyUndo=available;render(true);}catch(_){/* the last read eligibility stays */}};
 /* The import busy overlay keeps role=dialog and aria-modal=true in the DOM
    while hidden, so a modal blocks the shortcut only when it is open or laid
    out; keyboard handling follows the visible workspace, not the markup. */
 function modalOpen(){return [...document.querySelectorAll('dialog[open],[role=dialog][aria-modal=true]')].some(node=>node.open===true||(!node.hidden&&node.getClientRects().length>0));}
 document.addEventListener('keydown',e=>{if(S.page!=='import'||U.reviewHost.hidden||busy||window.RFModalActive?.()||modalOpen()||!(batch?.undo?.available||legacyUndo)||!batch?.can_manage||e.repeat||e.isComposing||e.altKey||e.shiftKey||e.key.toLowerCase()!=='z'||!(e.ctrlKey||e.metaKey)||e.target.closest('input,textarea,select,[contenteditable]'))return;e.preventDefault();I.undo().catch(W.error);});
 document.addEventListener('reviewflow:workspace-changed',e=>{if(e.detail==='import'){if(!host.children.length)I.list(false).catch(W.error);else if(batch&&!listView)void I.undoEligibility();}if(e.detail==='home')I.notice().catch(W.error);});
 function refresh(eventVersion){if(eventVersion&&!ImportReviewUpdates.needsReload(reviewVersion,eventVersion))return;if(refreshing||busy||S.page!=='import'||!active||(loadState&&loadState.phase!=='complete'))return;if(dirty){const message=host.querySelector('.status-message');if(message)message.textContent=T('Import data changed. Refresh when ready; your selection is retained.');return;}const scope=W.scope(),batchId=active;refreshing=true;Promise.resolve(W.refresh('import',false)).then(()=>{if(scope===W.scope()&&batchId===active&&!busy&&ImportReviewUpdates.needsReload(reviewVersion,W.version()))return I.open(active,true);}).catch(W.error).finally(()=>refreshing=false);}
 document.addEventListener('reviewflow:workflow-changed',e=>{if(String(e.detail?.task_id)===String(S.task?.task_id)&&String(e.detail?.reason||'').startsWith('import-'))refresh(e.detail?.version);});
 document.addEventListener('reviewflow:correction-committed',event=>{
  if(!S.task||!event.detail?.invalidate?.includes('imports'))return;
  I.notice().catch(W.error);
  if(S.page!=='import')return;
  if(active)refresh();
  else if(listView)I.list(false);
 });
 document.addEventListener('reviewflow:language-changed',()=>{/* r14：列表视图（active===null；batch 可能是上一次打开的残留对象）用缓存数据重渲染——统计行单位词是渲染期翻译的，不重渲染就会「句子变了、records/groups 仍是旧语言」。详情视图沿用整页重渲染。 */if(listView){/* review67 L-35：列表请求失败时保留当前错误视图。 */if(listBatches){const old=view();renderList();position(old);}return;}if(batch){const old=view();render();position(old,true);}});
 document.addEventListener('reviewflow:task-context-changed',()=>{if(context===W.scope())return;context=W.scope();ticket++;deferredCache=null;renderSignature='';noticeSignature='';queueCache.clear();active=null;listView=false;listBatches=null;listTotal=0;listHasNext=false;batch=null;records=[];groups=[];legacy=[];legacyUndo=false;legacyUndoBlocked=false;undoClosedByActivation=false;loader=null;loadState=null;overlays=ImportReviewUpdates.create();savedBatch=null;savedLegacyUndo=null;reviewVersion=0,refreshing=false;batchOptions=[];reports.clear();keepers.clear();fieldEdits.clear();mergeFeedback=null;AI?.reset();page=0;listPage=0;dirty=false;lastView=null;host.replaceChildren();host.removeAttribute('aria-busy');if(S.task){I.notice().catch(W.error);if(S.page==='import')I.list(false).catch(W.error);}});
 compactViewport.addEventListener('change',()=>{if(batch&&!listView){const old=view();render(true);position(old,true);}});
 window.addEventListener('storage',event=>{if(event.key==='rf_import_deferred:'+W.scope()+':'+active){deferredCache=null;if(batch&&!listView)render(true);}});
 setInterval(()=>{if(!document.hidden)refresh();},30000);
})();
