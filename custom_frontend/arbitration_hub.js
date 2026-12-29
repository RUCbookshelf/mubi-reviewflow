/* The shared reader owns all online writes. The hub owns page navigation and CSV previews. */
(function () {
  'use strict';
  const paths = {
  "overview": "M3 3h7v10H3zM14 3h7v6h-7zM14 13h7v8h-7zM3 17h7v4H3z",
  "book": "M12 6Q8 2 2 5v14q6-3 10 1 4-4 10-1V5q-6-3-10 1v14",
  "history": "M3 5v6h6M3 11a9 9 0 1 1 2 7M12 7v5l3 2",
  "search": "M17 10.5a6.5 6.5 0 1 1-13 0 6.5 6.5 0 0 1 13 0ZM16 16l5 5",
  "users": "M15 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM3 21v-2a5 5 0 0 1 5-5h6a5 5 0 0 1 5 5v2M18 4a4 4 0 0 1 0 8m2 3a5 5 0 0 1 2 4v2",
  "upload": "M4 14v6h16v-6M12 16V3m-5 5 5-5 5 5",
  "download": "M4 16v5h16v-5M12 16V3m-5 8 5 5 5-5",
  "arrow": "m9 5 7 7-7 7",
  "next": "M4 12h16m-7-7 7 7-7 7",
  "cross": "m6 6 12 12M18 6 6 18",
  "lock": "M6 10h12a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2Zm1 0V8a5 5 0 0 1 10 0v2m-5 5v2",
  "info": "M22 12a10 10 0 1 0-20 0 10 10 0 1 0 20 0ZM12 11v5m0-9v.6",
  "file": "M5 3h9l5 5v13H5ZM14 3v6h5M9 13h6m-6 4h4",
  "caret": "m5 9 7 7 7-7"
};
  const icon = name => {
    const ns = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(ns,'svg'), path = document.createElementNS(ns,'path');
    svg.setAttribute('viewBox','0 0 24 24');
    svg.setAttribute('aria-hidden','true');
    svg.setAttribute('class','ah-icon ah-'+name);
    path.setAttribute('d',paths[name]);
    svg.append(path);
    return svg;
  };
  const tx = (key,...args) => T('hub.'+key,...args);
  const block = (cls,...children) => el('div',{class:'ah-'+cls},...children);
  const line = (...children) => block('line', ...children);
  const span = (text,cls='') => el('span',{class:cls,text});
  const raw = (value,tag='span') => el(tag,{text:String(value??''),dir:'auto','data-rf-verbatim':''});
  const head = text => el('h3',{text});
  const btn = (label,onclick,symbol,cls='plain',after=false) =>
    el('button',{class:'ah-'+cls,type:'button',onclick},symbol&&!after ? icon(symbol):null,
      label ? span(label):null, symbol&&after ? icon(symbol):null);
  function iconButton(label,symbol,fn){
    const b=btn('',fn,symbol,'icon-btn');
    b.title=label;b.setAttribute('aria-label',label);
    return b;
  }
  function select(title,options,value,change){
    const input=el('select',{'aria-label':title},options.map(([value,text])=>el('option',{value,text})));
    input.value=value;
    input.onchange=()=>change(input.value);
    return input;
  }
  const report=err=>RFServerMessage(err.messageKey,err.params)||err.message;
  const outcome=key=>T(key==='include'?'纳入':key==='exclude'?'排除':'待裁决');
  function date(value){
    if(!value)return '—';
    const d=new Date(value);
    return Number.isFinite(d.getTime())?d.toLocaleString(document.documentElement.lang||undefined,
      {year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}):value;
  }
  const number=n=>n==null||!Number.isFinite(+n)?'—':Number(n).toFixed(3);
  const who=i=>String.fromCharCode(65+i);
  const progress=(n,total,title)=>el('progress',{value:n,max:Math.max(1,total),'aria-label':title});
  const endpoint='/screening-arbitrations/hub/';
  let enabled=false, access=null, scope='', pulse='', current=null;
  const uploads=new Map();
  const context=()=>JSON.stringify([S.user?.user_id,S.task?.task_id]);
  function reset(){
    access=null;uploads.clear();scope=context();pulse='';
  }
  function visible(){
    return context()!==scope||!access||access.judge||access.owner;
  }
  function refreshEntries(){
    for(const e of document.querySelectorAll('[data-nav="merge"]:not([data-hub-link]),[data-rfma-route="merge"]'))e.hidden=enabled;
    if(enabled)for(const e of document.querySelectorAll('[data-nav="arbitration"],[data-rfma-route="arbitration"],[data-hub-link]'))
      e.hidden=!visible()||!S.task;
    window.RFWorkspaceShell?.refresh();
  }
  function team(id,data){
    if(!enabled||!S.user||S.task?.task_id!==id)return;
    if(scope!==context())reset();
    const me=data.members?.find(m=>m.user_id===S.user.user_id);
    const next=JSON.stringify([data.can_manage,me?.roles,me?.business_role,me?.business_role_config]);
    if(next===pulse)return;
    pulse=next;
    const at=scope;
    api(taskApi()+endpoint+'access').then(result=>{
      if(!enabled||scope!==at||context()!==at||pulse!==next)return;
      const changed=access&&(access.judge!==result.judge||access.owner!==result.owner);
      access=result;
      if(changed){
        uploads.clear();
        current?.invalidate();
        window.RFArbitrationReader?.sync();
      }
      refreshEntries();
    }).catch(()=>{if(scope===at&&pulse===next)pulse='';});
  }
  function open(session,reader){
    if(scope!==context())reset();
    const {page,toolbar,isCurrent,flushPersonal,render}=reader;
    const tabs=block('tabs'),tools=block('tools'),rail=block('bar',tabs,tools),surface=block('surface');
    rail.id='rf-arbitration-tabs';surface.id='rf-arbitration-hub';
    toolbar.before(rail);
    toolbar.after(surface);
    const base=session.taskPath+endpoint;
    let mode='overview',role=null,generation=0,summary=null,started=false;
    let dialog=null,query='',filter='',pending=false;
    let batches=[],archiveData=null,historyError='',fetching=false;
    const active=()=>isCurrent(session)&&context()===scope&&current===controller;
    const guarded=(suffix,opts={})=>api(base+suffix,{signal:session.controller.signal,...opts});
    const currentStage=()=>'?stage='+session.stage;
    const data=()=>session.data;
    const items=()=>data()?.items||[];
    const counts=()=>data()?.summary||summary||{};
    const done=r=>r.status==='decided'||r.finalized;
    const state=r=>done(r)?'done':reader.hasDraft(session.personal.get(r.zotero_key))?'draft':'pending';
    const stateText=s=>s==='done'?T('已裁决'):s==='draft'?T('desk.draft'):T('待裁决');
    const reading=()=>mode==='reader'&&!!role?.judge;
    const title=r=>r.title||r.zotero_key;
    const stageLabel=()=>T(session.stage==='stage1'?'初筛裁决':'复筛裁决');
    const local=()=>session.external;
    const source=()=>local()?tx('external',local().files.length):role?.online?tx('online'):'CSV';
    function close(){dialog?.close();dialog?.remove();dialog=null;}
    function modal(name,children,actions=[]){
      close();
      const d=dialog=el('dialog',{class:'ah-dialog','aria-label':name},
        line(head(name),iconButton(T('关闭'),'cross',close)),block('contents',children),block('commands',actions));
      d.addEventListener('close',()=>{if(dialog===d)dialog=null;d.remove();});
      document.body.append(d);d.showModal();
      return d;
    }
    async function before(){
      if(!active()||pending||session.busy||!await flushPersonal(session)||!active())return false;
      window.RFReadingWorkspace?.closeFilters?.('arbitration');
      return true;
    }
    async function switchView(tab,key){
      if(!await before())return;
      if(tab==='history'){history();return;}
      mode=tab;
      if(tab==='reader'){
        if(!items().length){mode='overview';return;}
        started=true;
        if(key&&session.key!==key){await reader.selectItem(session,key);return;}
      }
      if(reading()&&reader.criteria)toolbar.querySelector('.arb-tools')?.append(reader.criteria);
      paint();
    }
    async function online(){
      const ticket=++generation;
      const rights=await guarded('access');
      if(!active()||ticket!==generation)return false;
      access=role=rights;
      refreshEntries();
      if(!rights.owner&&!rights.judge){session.error={status:403};return false;}
      if(!rights.online){
        if(uploads.has(session.stage))await activate(uploads.get(session.stage));
        return false;
      }
      if(!rights.judge){
        summary=await guarded('summary'+currentStage());
        if(active()&&ticket===generation)mode='overview';
        return false;
      }
      if(!rights.owner&&!started){mode='reader';started=true;}
      return true;
    }
    function changeStage(){
      generation++;close();reader.clearPdf(session);
      if(mode!=='reader')mode='overview';
      started=false;
      session.external=null;session.reveal=null;
      session.editing=session.excluding=false;session.reason='';
      summary=null;query='';filter='';
      batches=[];archiveData=null;historyError='';fetching=false;
    }
    function bar(stage){
      rail.hidden=!!role&&!role.owner&&!role.judge;
      if(stage)stage.className='ah-stage';
      else stage=tools.querySelector('select');
      const count=counts().remaining;
      tabs.replaceChildren();
      for(const [id,symbol] of [['overview','overview'],['reader','book'],['history','history']]){
        if(id!=='overview'&&!role?.judge)continue;
        const b=btn(tx(id),()=>switchView(id),symbol,'tab');
        b.dataset.hubTab=id;
        if(mode===id)b.setAttribute('aria-current','page');
        if(id==='reader'&&count)b.append(span(count,'ah-count'));
        b.disabled=session.busy||pending||(id==='reader'&&!items().length);
        tabs.append(b);
      }
      const sourceButton=btn(source(),chooseSource,local()||!role?.online?'file':'users','source');
      sourceButton.append(icon('caret'));
      sourceButton.disabled=session.busy||pending;
      const csv=btn(tx('import'),importDialog,'upload','btn');
      csv.id='rf-hub-import';csv.disabled=session.busy||pending;
      if(stage)stage.disabled=session.busy||pending;
      tools.replaceChildren(stage);
      if(role?.online||uploads.has(session.stage))tools.append(span('','ah-divider'),sourceButton);
      if(role?.judge)tools.append(csv);
    }
    function paint(stage){
      if(!active()||(!stage&&!tools.querySelector('select')))return;
      if(!role?.judge&&mode!=='overview')mode='overview';
      if(mode==='reader'&&!items().length&&!session.busy)mode='overview';
      bar(stage);
      const fallback=mode!=='history'&&!data()&&!summary&&(session.busy||session.error);
      const view=fallback?'message':mode;
      if(view==='reader'&&reader.criteria)toolbar.querySelector('.arb-tools')?.append(reader.criteria);
      page.dataset.hubView=view;
      surface.hidden=view==='reader'||view==='message';
      if(surface.hidden)surface.replaceChildren();
      else{
        if(mode==='history')renderHistory();
        else overview();
      }
    }
    function overview(){
      const s=counts(),rs=items(),n=s.n_total??s.n_articles??0;
      const agree=s.n_agree||0,disputed=s.n_conflict||0,waiting=Math.max(0,n-agree-disputed);
      const total=s.total??disputed,decided=s.decided||0,remaining=total-decided;
      const pair=s.pairwise_kappa||[],participants=s.participation?.length||
        (pair.length?Math.round((1+Math.sqrt(1+8*pair.length))/2):0);
      const people=btn(tx('people',participants),teamInfo,'arrow','plain',true);
      people.prepend(icon('users'));
      const dist=block('dist'),legend=block('legend');
      for(const [k,num] of [['agree',agree],['conflict',disputed],['waiting',waiting]]){
        if(num){const bar=span('','ah-'+k);bar.style.flexGrow=num;dist.append(bar);}
        legend.append(line(span('','ah-dot ah-'+k),span(tx(k)),el('strong',{text:num})));
      }
      const heading=tx(session.stage==='stage1'?'initial':'full');
      const stats=block('panel ah-totals',line(line(head(heading),span(tx('total',n),'ah-dim')),people),dist,legend);
      const ratio=block('panel ah-ratio',line(head(tx('progress')),reader.criteria),
        line(line(raw(decided+' / '+total,'strong'),span(T('已裁决'),'ah-dim')),span((total?Math.round(100*decided/total):0)+'%','ah-dim')),
        progress(decided,total,tx('progress')),line(span(T('待裁决')+' '+tx('articles',remaining)),
          span(role?.judge?tx('drafts',rs.filter(r=>state(r)==='draft').length):tx('aggregate'))));
      if(role?.judge){
        const archived=data()?.status==='completed';
        const start=btn(archived?tx('viewArchive'):!remaining&&data()?tx('archive'):
          started||decided||rs.some(r=>state(r)==='draft')?tx('resume'):tx('start'),()=>{
          if(archived)return history(data().snapshot_id);
          if(!remaining)return confirmArchive();
          const first=rs.find(r=>r.zotero_key===session.key&&!done(r))||rs.find(r=>!done(r));
          if(first)switchView('reader',first.zotero_key);
        },'next','primary',true);
        start.id='rf-hub-begin';
        start.disabled=session.busy||pending||!data()||(!total&&!local())||
          (!remaining&&!archived&&rs.length>0&&rs.every(r=>r.finalized));
        ratio.append(start);
      }
      const info=iconButton(tx('consistency'),'info',()=>modal(tx('consistency'),
        [el('p',{text:tx('formula',agree,agree+disputed)}),el('p',{text:tx('kappa')})]));
      const k=participants===2?pair[0]?.kappa:s.light_kappa;
      const metrics=block('panel ah-metrics',line(head(tx('consistency')),info),
        block('figures',block('metric',span(tx('rate')),raw(agree+disputed?(100*agree/(agree+disputed)).toFixed(1)+'%':'—','strong')),
          block('metric',raw(participants===2?'Cohen’s κ':'Light’s κ'),raw(number(k),'strong'))),
        block('pairs',line(span(tx('pair')),raw('Cohen’s κ')),pair.map((p,i)=>{
          let a=0,index=i;
          while(index>=participants-a-1&&a<participants-1){index-=participants-a-1;a++;}
          return line(span(tx('and',who(p.a??a),who(p.b??(a+1+index)))),raw(number(p.kappa)));
        })));
      const left=block('stack',stats,role?.judge?conflicts(rs):teamTable(s));
      const note=local()&&data()?.status!=='completed'?block('notice',icon('info'),span(tx('temporary'))):null;
      if(!n&&!role?.online&&!local()){
        // In an empty offline stage the file picker is the only way to begin.
        const pick=tools.querySelector('#rf-hub-import');
        if(pick){
          pick.className='ah-primary';
          pick.querySelector('span').textContent=tx('selectFiles');
        }
        surface.replaceChildren(block('panel ah-empty',head(tx('import')),span(tx('uploadHint')),pick));
        return;
      }
      surface.replaceChildren(...(session.error?[block('notice',span(report(session.error)))]:[]),...(note?[note]:[]),block('grid',left,block('stack',ratio,metrics)));
    }
    function conflicts(rows){
      const search=el('input',{placeholder:tx('search'),'aria-label':tx('search'),type:'search',value:query});
      const status=select(tx('status'),[['',tx('all')],...['pending','draft','done'].map(k=>[k,stateText(k)])],
        filter,value=>{filter=value;refresh();});
      const hits=span('','ah-dim'),table=block('list');
      const refresh=()=>{
        table.replaceChildren();
        const found=rows.map((r,i)=>({r,i})).filter(({r})=>(!filter||state(r)===filter)
          &&[title(r),r.authors,r.year,r.zotero_key].join(' ').toLowerCase().includes(query.toLowerCase().trim()));
        hits.textContent=tx('articles',found.length);
        if(!found.length)table.append(block('empty',span(rows.length?tx('none'):T('当前阶段没有待裁决的分歧。'))));
        let cursor=0;
        function more(){
          for(const {r,i} of found.slice(cursor,cursor+60)){
            const status=state(r);
            const result=status==='done'&&['include','exclude'].includes(r.decision)?r.decision:null;
            table.append(el('button',{type:'button',class:'ah-entry',disabled:session.busy?'':null,
              onclick:()=>switchView('reader',r.zotero_key)},raw(String(i+1).padStart(2,'0')),
              block('metadata',raw(title(r),'b'),raw(r.authors||'','small')),raw(r.year||'—'),
              span(result?outcome(result):stateText(status),'ah-status ah-'+(result||status)),icon('arrow')));
          }
          cursor+=60;
          if(cursor<found.length)table.append(btn(T('下一页'),e=>{e.currentTarget.remove();more();},'next','btn'));
        }
        more();
      };
      search.oninput=()=>{query=search.value;refresh();};
      refresh();
      return block('panel ah-conflicts',
        block('tablebar',line(head(tx('articlesTitle')),hits),line(block('search',icon('search'),search),status)),
        block('entry ah-head',span(tx('index')),span(tx('title')),span(tx('year')),span(tx('status'))),table,
        block('privacy',icon('lock'),span(T('desk.blind'))));
    }
    function teamTable(s){
      return block('panel ah-team',head(tx('teamProgress')),(s.participation||[]).map((v,i)=>
        line(span(tx('screener',who(i))),progress(v,s.n_total,tx('screener',who(i))),raw(v+' / '+s.n_total))));
    }
    async function teamInfo(){
      const waiting=span(T('正在载入当前保存的工作…'));
      globalThis.RFWait?.(waiting);
      const d=modal(tx('teamProgress'),[waiting]);
      const root=d.querySelector('.ah-contents');
      try{
        const result=counts().participation?counts():await guarded('summary'+currentStage());
        if(active()&&dialog===d)root.replaceChildren(teamTable(result));
      }catch(err){if(dialog===d)root.textContent=report(err);}
    }
    function chooseSource(){
      const external=uploads.get(session.stage);
      const choices=[];
      if(role?.online)choices.push(btn(tx('online'),async()=>{
        if(!await before())return;
        close();changeStage();session.data=null;session.key=null;session.personal=new Map();
        session.finalized=null;session.byPeer=null;mode='overview';
        await reader.run(session,()=>reader.load(session));
      },'users','btn'));
      if(role?.judge)choices.push(btn(external?tx('external',external.files.length):tx('import'),
        async()=>{if(!external)return importDialog();if(await before()){close();await activate(external);render(session);}},'file','btn'));
      modal(tx('source'),choices);
    }
    function importDialog(){
      if(!role?.judge)return;
      const input=el('input',{type:'file',multiple:'',accept:'.csv,text/csv','aria-label':tx('selectFiles')});
      const consent=el('input',{type:'checkbox'}),error=el('p',{role:'alert'});
      const ready=btn(tx('match'),async()=>{
        if(!await before()||dialog!==d)return;
        const files=Array.from(input.files);
        if(files.length<2||files.length>9||!consent.checked){error.textContent=tx('uploadHint');return;}
        const form=new FormData();
        for(const file of files)form.append('files',file,file.name);
        ready.disabled=true;
        try{
          const preview=await guarded('preview'+currentStage(),{method:'POST',form,readOnly:true});
          if(!active()||dialog!==d)return;
          const {matched,summary:s}=preview;
          const replace=uploads.get(session.stage)?.data.status==='open';
          const proceed=btn(replace?tx('replace'):tx('create'),async()=>{
            if(!await before()||dialog!==check)return;
            close();const ext={files,data:preview,personal:new Map()};
            uploads.set(session.stage,ext);await activate(ext);render(session);
          },'next','primary',true);
          const check=modal(tx('match'),[
            line(span(stageLabel()),span(tx('external',files.length))),
            line(span(tx('matched')),raw(matched+' / '+s.n_total)),line(span(tx('conflict')),raw(s.n_conflict)),
            line(span(tx('waiting')),raw(s.n_incomplete)),span(tx('temporary')),
            replace?el('p',{role:'alert',text:tx('discard')}):null
          ],[btn(T('取消'),close,null,'btn'),proceed]);
        }catch(err){if(dialog===d)error.textContent=report(err);}
        finally{ready.disabled=false;}
      },'next','primary',true);
      const d=modal(tx('import'),[span(stageLabel()),span(tx('uploadHint')),input,
        el('label',{class:'ah-consent'},consent,span(tx('permission'))),error],
        [btn(T('取消'),close,null,'btn'),ready]);
    }
    async function activate(ext){
      changeStage();session.external=ext;
      mode='overview';session.error=null;session.finalized=null;session.byPeer=null;
      session.personal=ext.personal;session.key=null;
      reader.place(session,ext.data,null);
      reader.restoreChoice(session);
      if(session.key)await reader.readReveal(session);
    }
    function record(item,body){
      const changed={...item,decision:body.decision,reason:body.reason||'',status:'decided',decided_at:new Date().toISOString()};
      const n=items().filter(done).length+(done(item)?0:1);
      return {item:changed,reveal:{...changed,screeners:[]},
        summary:{...counts(),decided:n,remaining:items().length-n}};
    }
    function confirmArchive(){
      if(!active()||session.busy||!data()||counts().remaining||data().status==='completed')return;
      const rows=items();
      modal(tx('archive'),[line(span(stageLabel()),span(source())),
        line(span(tx('articlesTitle')),span(tx('articles',rows.length))),
        ...['include','exclude'].map(key=>line(span(outcome(key)),raw(rows.filter(r=>r.decision===key).length))),
        span(tx('immutable'))],
        [btn(T('取消'),close,null,'btn'),btn(tx('confirmArchive'),()=>{close();reader.finish(session);},'next','primary',true)]);
    }
    async function archive(){
      const form=new FormData();
      for(const file of local().files)form.append('files',file,file.name);
      form.append('stage',session.stage);
      form.append('resolutions',JSON.stringify(items().filter(r=>!r.finalized&&r.decision).map(r=>({
        zotero_key:r.zotero_key,decision:r.decision,rationale:r.reason||''
      }))));
      const result=await api(session.taskPath+'/screening-arbitrations',{method:'POST',form,signal:session.controller.signal});
      return {...data(),status:'completed',workflow:result.workflow,snapshot_id:result.id};
    }
    async function history(id){
      if(!role?.judge||!active())return;
      mode='history';fetching=true;historyError='';archiveData=null;paint();
      const ticket=++generation;
      try{
        const list=await guarded('archives'+currentStage());
        if(ticket!==generation||!active())return;
        batches=list.batches;
        const live=liveRecord();
        const target=id??(live?'live':batches[0]?.id);
        if(target==='live')archiveData=live;
        else if(target){
          const record=await guarded('archives'+currentStage()+'&record_id='+encodeURIComponent(target));
          if(ticket===generation&&active())archiveData=record;
        }
      }catch(err){if(ticket===generation)historyError=report(err);}
      finally{if(active()&&ticket===generation){fetching=false;paint();}}
    }
    function download(){
      const file=new Blob([JSON.stringify(archiveData,null,2)],{type:'application/json'});
      const href=URL.createObjectURL(file);
      const a=el('a',{href,download:'reviewflow-arbitration-'+session.stage+'-'+archiveData.id+'.json'});
      a.click();setTimeout(()=>URL.revokeObjectURL(href),10000);
    }
    function liveRecord(){
      if(data()?.status!=='open')return null;
      const rows=items().filter(r=>done(r)&&r.decision&&!r.finalized);
      return rows.length?{id:'live',items:rows}:null;
    }
    function renderHistory(){
      const live=liveRecord();
      const list=block('panel ah-batches',head(tx('batches')));
      for(const b of live?[live,...batches]:batches){
        const choice=btn(b.id==='live'?source():tx('batch',b.id),()=>history(b.id),null,'batch');
        choice.append(raw(b.id==='live'?tx('active')+' · '+tx('articles',b.items.length):date(b.created_at),'small'));
        choice.setAttribute('aria-current',String(b.id===archiveData?.id));
        list.append(choice);
      }
      const details=block('panel ah-records');
      if(fetching||historyError||!archiveData){
        const state=span(historyError||(fetching?T('正在载入当前保存的工作…'):tx('noRecords')));
        if(fetching&&!historyError)globalThis.RFWait?.(state);
        details.append(block('empty',state,
          historyError?btn(T('重试'),()=>history(),null,'btn'):null));
      }else{
        const currentBatch=archiveData.id==='live';
        const rows=archiveData.items;
        const total=rows.filter(r=>r.decision==='include').length;
        details.append(block('tablebar',block('metadata',head(stageLabel()+' · '+
          (currentBatch?source():tx('batch',archiveData.id))),
          span(T('已裁决')+' '+rows.length+'　'+T('纳入')+' '+total+'　'+T('排除')+' '+(rows.length-total),'ah-dim')),
          currentBatch?btn(tx('reader'),()=>switchView('reader'),'book','btn'):
            btn(tx('download'),download,'download','btn')),
          block('entry ah-head',span(tx('index')),span(tx('title')),span(tx('result')),
            span(currentBatch?tx('submitted'):tx('archiveTime')),span(tx('details'))));
        rows.forEach((r,i)=>details.append(el('button',{class:'ah-entry',type:'button',
          onclick:()=>currentBatch?switchView('reader',r.zotero_key):detail(r)},
          raw(String(i+1).padStart(2,'0')),block('metadata',raw(title(r),'b'),
            raw([r.authors,r.year].filter(Boolean).join(' · '),'small')),
          span(outcome(r.decision),'ah-outcome ah-'+r.decision),raw(date(currentBatch?r.decided_at:archiveData.created_at)),
          line(span(tx('details')),icon('arrow')))));
        if(!currentBatch)details.append(block('privacy',icon('lock'),span(tx('snapshot'))));
      }
      surface.replaceChildren(block('history',list,details));
    }
    async function detail(r){
      const pane=block('inventory');
      const d=modal(tx('details'),[raw(title(r),'strong'),line(span(tx('result')),span(outcome(r.decision))),
        r.reason?raw(r.reason):null,line(span(tx('archiveTime')),raw(date(archiveData.created_at))),pane]);
      if(!role.online)return;
      const url=session.taskPath+'/team-arbitration/correction';
      try{
        pane.textContent=T('正在载入当前保存的工作…');
        globalThis.RFWait?.(pane);
        const inv=await api(url+'-inventory?'+new URLSearchParams({stage:session.stage,zotero_key:r.zotero_key}),
          {signal:session.controller.signal});
        if(dialog!==d||!active())return;
        pane.replaceChildren(line(head(tx('effective')),span(outcome(inv.adjudication.decision))));
        if(inv.adjudication.reason)pane.append(raw(inv.adjudication.reason));
        for(const change of inv.corrections||[]){
          pane.append(line(raw(date(change.corrected_at)),span(outcome(change.from_decision)+' → '+outcome(change.decision))),
            raw(change.reason));
        }
        if(!inv.can_correct.allowed){pane.append(span(tx('readOnly'),'ah-dim'));return;}
        const change=btn(tx('correct'),()=>{
          const reason=el('textarea',{maxlength:4000,required:'','aria-label':tx('reason')});
          const choice=select(tx('result'),['include','exclude'].map(v=>[v,outcome(v)]),inv.adjudication.decision,()=>{});
          const error=el('p',{role:'alert'});
          const submit=btn(tx('submitCorrection'),async()=>{
            if(!reason.value.trim()){reason.focus();reason.reportValidity();return;}
            if(!active()||dialog!==editor||pending)return;
            submit.disabled=pending=true;
            try{
              await api(url,{method:'POST',body:{stage:session.stage,zotero_key:r.zotero_key,decision:choice.value,
                reason:reason.value.trim(),version:inv.version}});
              if(active()&&dialog===editor){close();toast(tx('corrected'),'inc');await detail(r);}
            }catch(err){if(dialog===editor)error.textContent=report(err);}
            finally{pending=false;if(active())paint();}
          },null,'primary');
          const editor=modal(tx('correct'),[raw(title(r),'strong'),line(span(tx('effective')),span(outcome(inv.adjudication.decision))),
            span(tx('impact',inv.downstream.reduce((n,x)=>n+x.total,0))),line(span(tx('result')),choice),
            span(tx('reason')),reason,error],[btn(T('返回'),()=>detail(r),null,'btn'),submit]);
        },'history','btn');
        pane.append(change);
      }catch(err){if(dialog===d)pane.textContent=err.status===409?tx('readOnly'):report(err);}
    }
    const controller={
      paint,online,reading,changeStage,record,archive,history,confirmArchive,
      get inactive(){return !role?.online||!role?.judge;},
      get summaryOnly(){return role?.owner&&!role.judge;},
      completed(){mode='overview';filter='';query='';},
      archived(result){
        if(local())local().data=result;
        if(!Object.keys(result.workflow?.pending||{}).length)void history(result.snapshot_id);
        else mode='reader';
      },
      invalidate(){reader.dispose();},
      dispose(){
        generation++;close();rail.remove();surface.remove();delete page.dataset.hubView;
        if(current===controller)current=null;
      }
    };
    current=controller;
    return controller;
  }
  function updateHelp(){
    const action=document.querySelector('.help-actions [data-nav="merge"],.help-actions [data-hub-link]');
    if(action){
      action.setAttribute('data-hub-link','');
      // This help link still uses the compatible route. Only the sidebar is a page entry.
      action.textContent=T(enabled?'冲突裁决':'打开合并仲裁');
      action.hidden=enabled&&(!visible()||!S.task);
    }
    for(const row of document.querySelectorAll('[data-hub-help]')){
      row.textContent=enabled?tx(row.dataset.hubHelp):T(row.dataset.hubHelp==='offlineHelp'?
        '在合并仲裁页上传 2–9 份同阶段文件。':'联网团队模式下，合并仲裁页可直接从服务器加载全部筛选员决策；也可继续上传 2–9 份决策 CSV。');
    }
  }
  document.addEventListener('reviewflow:language-changed',()=>{if(enabled)updateHelp();});
  window.RFArbitrationHub={
    enabled:()=>enabled,visible,team,open,
    setSwitch(on){
      if(enabled===on)return;
      enabled=on;
      reset();current?.invalidate();
      document.documentElement.classList.toggle('rf-has-hub',enabled);
      updateHelp();
      refreshEntries();
    }
  };
  document.addEventListener('reviewflow:task-context-changed',()=>{
    if(scope!==context())reset();
  });
})();
