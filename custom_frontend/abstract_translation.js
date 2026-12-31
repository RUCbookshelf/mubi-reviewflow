/* Translation is a separate reading surface. It never enters the article, highlight or evidence source. */
(() => {
  'use strict';
  const languages = {zh:'简体中文', en:'English', fr:'Français', ru:'Русский', es:'Español', ja:'日本語',
    pt:'Português', de:'Deutsch', sr:'Српски', ko:'한국어', ar:'العربية'};
  const names = {argos:'Argos Translate', azure:'Microsoft Azure', baidu:'Baidu', google:'Google', llm:'LLM'};
  const lang = () => (window.RFLang?.get() || 'zh').split('-')[0];
  const t = (zh,en) => {
    const label = window.RFLang?.t?.(zh);
    return lang() === 'zh' ? zh : (label && label !== zh ? label : en);
  };
  const heading = () => ['原文翻译','Translation','Traduction','Перевод','Traducción','翻訳','Tradução','Übersetzung','Превод','번역','الترجمة'][Object.keys(languages).indexOf(lang())] || 'Translation';
  const settings = () => t('摘要翻译设置','Abstract translation settings');
  const button = (text,onclick,cls='btn b-out sm') => el('button',{type:'button',class:cls,text,onclick});
  const hint = text => el('p',{class:'hint',text});
  const option = (value,text) => el('option',{value,text});
  const select = (choices,value) => {
    const node = el('select',{class:'input'},Object.entries(choices).map(([v,k])=>option(v,k)));
    node.value=value;
    return node;
  };
  const label = (name,field) => el('label',{class:'mt-field'},el('span',{text:name}),field);
  const toggle = (name,checked) => {
    const input=el('input',{type:'checkbox'});
    input.checked=!!checked;
    return [el('label',{class:'mt-check'},input,el('span',{text:name})),input];
  };
  const base = () => taskApi()+'/abstract-translations';
  const messages = () => ({
    disabled:t('当前任务尚未启用摘要翻译。','Translation is off for this task.'),
    empty:t('这条文献没有摘要。','This record has no abstract.'),
    pending:t('摘要已排队，翻译完成后将在此显示。','Queued. The translation will appear here when ready.'),
    offline:t('缺少适用的离线语言包，或离线引擎暂不可用。','No matching offline language pack or engine is available.'),
    quota:t('可用额度已用完，翻译已暂停。','Translation paused. No quota remains.'),
    credentials:t('等待任务负责人配置翻译服务。','Waiting for the task owner to set up translation.'),
    length:t('摘要超出当前服务的长度限制。','Abstract exceeds the service limit.'),
    provider:t('翻译服务暂时不可用，将自动重试。','Service unavailable. Retry scheduled.'),
    error:t('无法读取译文，请稍后重试。','Unable to load the translation. Please retry.'),
    done:t('翻译完成','Complete'),running:t('正在翻译','Translating')
  });
  const icon = () => {
    const ns='http://www.w3.org/2000/svg', svg=document.createElementNS(ns,'svg'), path=document.createElementNS(ns,'path');
    for(const [k,v] of Object.entries({viewBox:'0 0 24 24',width:17,height:17,fill:'none',stroke:'currentColor','stroke-width':1.8,'stroke-linecap':'round','stroke-linejoin':'round','aria-hidden':'true'}))svg.setAttribute(k,v);
    path.setAttribute('d','M2 5h13M8 2v3m4 0C11 11 7 15 3 17m2-9 6 6m1 7 5-12 5 12m-8-4h6');
    svg.append(path);return svg;
  };
  let expanded=false, scope='', activeReader, refresh, detach;
  function unmount(reader) {
    if(!reader || reader===activeReader) detach?.();
  }
  function mount(paper,side,corners,arbitration) {
    if(S.page!==(arbitration?'arbitration':'screen')) return;
    unmount();
    const panelId=arbitration?'mt-arbitration-reading':'mt-reading';
    paper.querySelector(':scope > #'+panelId)?.remove();
    corners.querySelector('.mt-trigger')?.remove();
    const article=arbitration ? arbitration.item : S.articles[S.scrIdx];
    const key=article?.zotero_key;
    if(!key || !S.task || !article.abstract?.trim()) return;
    const url=base(), stamp=S.page+'|'+url+'|'+S.user?.user_id;
    if(stamp!==scope) expanded=false;
    scope=stamp;
    activeReader=S.page;
    const trigger=button('',()=>change(!expanded),'mt-trigger');
    trigger.title=heading();
    trigger.setAttribute('aria-label',heading());
    trigger.prepend(icon());
    trigger.setAttribute('aria-controls',panelId);
    if(arbitration) paper.prepend(trigger);
    else if(corners===paper) paper.querySelector('.absbox')?.before(trigger);
    else corners.append(trigger);
    const close=button('×',()=>{change(false);trigger.focus();},'mt-close');
    close.setAttribute('aria-label',T('关闭'));
    const meta=el('small'), content=el('div',{class:'mt-content',dir:'auto','data-rf-verbatim':'',tabindex:0});
    const config=button(settings(),openSettings,'mt-link');
    const panel=el('aside',{id:panelId,'aria-label':heading(),hidden:''},
      el('header',{},el('strong',{text:heading()}),meta,close),content,config);
    if(!arbitration && corners===paper) paper.querySelector('.absbox')?.after(panel);
    else side.before(panel);
    let timer, pending;
    const live=()=>panel.isConnected && !panel.hidden && S.task && base()===url &&
      (arbitration ? arbitration.active() : S.page==='screen' && S.articles[S.scrIdx]?.zotero_key===key);
    function cancel(){
      clearTimeout(timer);
      pending?.abort();
      pending=null;
    }
    detach=()=>{cancel();refresh=detach=null;};
    async function read(){
      clearTimeout(timer);
      if(!live())return;
      cancel();
      const call=pending=new AbortController();
      let result;
      try{result=await api(url+'/item?key='+encodeURIComponent(key),{signal:call.signal});}
      catch{result={state:'error'};}
      if(!live()||pending!==call)return;
      const {state,channel,target}=result;
      const source=channel==='original'?t('与原文同语种','Same language'):names[channel?.replace('_paid','')];
      meta.textContent=[languages[target],source].filter(Boolean).join(' · ');
      content.classList.toggle('mt-empty',state!=='ready');
      if(state==='ready'){
        content.lang=target;
        content.textContent=result.translated_abstract;
      }else{
        content.replaceChildren(hint(messages()[state]||messages().error));
        if(state==='error')content.append(button(T('重试'),read));
        if(!['empty','disabled','error'].includes(state))timer=setTimeout(read,7000);
      }
    }
    function change(on){
      expanded=on;
      panel.hidden=!on;
      trigger.setAttribute('aria-expanded',String(on));
      if(on)read();else cancel();
    }
    refresh=read;
    change(expanded);
  }

  function openSettings(){
    if(!S.task||document.querySelector('#mt-settings'))return;
    const url=base(), version=S.taskVersion;
    const dialog=el('dialog',{id:'mt-settings','aria-labelledby':'mt-heading'});
    const close=button(T('关闭'),()=>dialog.close());
    const main=el('div',{class:'mt-main'},hint(t('正在读取设置…','Loading settings…')));
    const title=el('h2',{id:'mt-heading',text:settings()});
    dialog.append(el('header',{},title,close),main);
    document.body.append(dialog);
    const valid=()=>dialog.open && S.task && S.taskVersion===version && url===base();
    let timeout;
    dialog.addEventListener('close',()=>{clearTimeout(timeout);dialog.remove();});
    dialog.showModal();
    const load=async()=>{
      try{
        const data=await api(url+'/settings');
        if(valid())form(data);
      }catch(e){
        main.replaceChildren(hint(e.status===403?t('只有任务负责人可以修改翻译设置。','Only the task owner can manage translation.'):messages().error));
        if(e.status!==403)main.append(button(T('重试'),load));
      }
    };
    function form(data){
      const cfg=data.settings, installation=data.installation;
      const target=select(languages,cfg.target||lang());
      const [enableRow,enabled]=toggle(t('自动翻译摘要','Translate abstracts automatically'),cfg.enabled);
      const [offlineRow,offline]=toggle(t('优先离线翻译','Prefer offline translation'),cfg.offline??!!installation.installed.length);
      const [onlineRow,online]=toggle(t('允许联网翻译','Allow online translation'),cfg.online);
      const [llmRow,llm]=toggle(t('最后使用通用模型（可能收费）','Use the general model last (may incur charges)'),cfg.llm);
      const [paidRow,paid]=toggle(t('额度用完后允许付费翻译','Allow paid translation after quota runs out'),!!cfg.paid);
      const provider=select({azure:names.azure,baidu:names.baidu,google:names.google},cfg.paid||'azure');
      const pack=button(t('管理语言包','Language packs'),()=>install());
      const local=hint('');
      const notice=hint('');
      notice.setAttribute('role','status');
      const progress=hint('');
      function showProgress(p){
        progress.textContent=p?[messages()[p.state],Number.isInteger(p.total)?p.done+' / '+p.total:''].filter(Boolean).join(' · '):'';
      }
      showProgress(data.progress);
      const channels=el('div',{class:'mt-services'});
      const credentials={};
      for(const name of ['azure','baidu','google']){
        const saved=cfg[name]||{};
        const key=el('input',{type:'password',autocomplete:'new-password',class:'input',placeholder:saved.configured?t('已保存，留空保留','Saved. Leave blank to keep'):t('未配置','Not configured')});
        const extra=el('input',{class:'input',value:saved.region||saved.appid||'',autocomplete:'off'});
        const cap=el('input',{class:'input',type:'number',min:0,max:({azure:2000000,baidu:1000000,google:500000})[name],value:saved.cap??0});
        const [clearRow,clear]=toggle(t('移除密钥','Remove key'),false);
        const line=el('div',{class:'mt-provider'},el('strong',{text:names[name]}),label(name==='baidu'?t('密钥','Secret'):'API Key',key),
          name==='google'?null:label(name==='azure'?t('区域（可选）','Region (optional)'):'APP ID',extra),
          label(t('每月免费字符上限','Free characters per month'),cap),saved.configured?clearRow:null);
        if(saved.configured)line.append(hint(t('本月已预留字符 ','Reserved this month ')+saved.used));
        credentials[name]=()=>({key:key.value.trim(),clear:clear.checked,cap:cap.valueAsNumber,
          region:name==='azure'?extra.value.trim():'',appid:name==='baidu'?extra.value.trim():''});
        channels.append(line);
      }
      const cloud=el('section',{},hint(t('按微软、百度、谷歌的顺序使用免费额度。仅发送摘要。请使用专用密钥，在服务商处设置限额；其他应用用量无法同步。上限为 0 时跳过该免费渠道。','Free quota follows Azure, Baidu, then Google. Only abstracts are sent. Set a provider-side limit on a dedicated key. External usage is unknown. Zero skips a free tier.')),
        channels,hint(t('密钥保存在本机或服务器的数据目录，未加密，不随任务导出。','Keys are stored unencrypted in the local or server data directory and excluded from task exports.')),
        el('div',{class:'mt-row'},paidRow,provider),llmRow,
        hint(data.model?t('使用负责人已保存的通用模型密钥，仅读取摘要。','Uses the owner’s saved general model for abstracts only.'):t('如需使用 LLM，请先在「外部模型设置」保存通用模型密钥。','Save a general model key in External model settings first.')));
      const save=button(t('保存设置','Save settings'),async()=>{
        if(!valid())return;
        if(enabled.checked&&!offline.checked&&!online.checked){notice.textContent=t('请选择离线翻译或允许联网翻译。','Select an available channel.');return;}
        const body={target:target.value,enabled:enabled.checked,offline:offline.checked,online:online.checked,paid:paid.checked?provider.value:'',llm:llm.checked};
        for(const name in credentials)body[name]=credentials[name]();
        save.disabled=true;
        try{
          await api(url+'/settings',{method:'PUT',body});
          if(valid()){dialog.close();refresh?.();}
        }catch{notice.textContent=t('未能保存，请检查密钥、字符上限和服务配置。','Check the key, character limit and service settings.');}
        finally{save.disabled=false;}
      },'btn b-inc sm');
      const fields=el('div',{class:'mt-form'},
        el('div',{class:'mt-row'},enableRow,label(t('目标语言','Target language'),target)),
        hint(t('适用于当前任务中已有和新加入的摘要。团队共享译文，原始题录与机器学习输入保持不变。','Includes existing and new abstracts. The team shares translations. Source records and machine learning inputs stay unchanged.')),
        progress,el('section',{},el('div',{class:'mt-row'},offlineRow,pack),local),
        el('section',{},onlineRow,cloud),el('footer',{},notice,save));
      main.replaceChildren(fields);
      function sync(){
        cloud.hidden=!online.checked;
        llm.disabled=!data.model;
        provider.hidden=!paid.checked;
        pack.disabled=!offline.checked;
        local.hidden=!offline.checked;
        const installed=installation.installed.map(code=>code.split('_').map(l=>languages[l]).join(' → ')).join(', ');
        local.textContent='Argos Translate · '+(installed||t('尚未安装语言包','No language packs installed'));
      }
      function install(){
        fields.hidden=true;
        title.textContent=t('安装 Argos Translate','Install Argos Translate');
        const pairName=k=>k.split('_').map(l=>languages[l]).join(' → ');
        const choices=Object.fromEntries(installation.available.map(k=>[k,pairName(k)]));
        const selected=target.value==='en'?'zh_en':'en_'+target.value;
        if(!choices[selected])choices[selected]=pairName(selected)+t('（暂无）',' (unavailable)');
        const pair=select(choices,selected);
        const bar=el('progress'), state=hint('');
        state.setAttribute('role','status');
        const start=button(t('开始安装','Start installation'),async()=>{
          start.disabled=true;
          try{
            const result=await api(url+'/install?pair='+encodeURIComponent(pair.value),{method:'POST'});
            if(valid())paint(result);
          }catch(e){state.textContent=e.status===403?t('服务器管理员尚未允许安装离线组件。','Server administrator approval is required.'):t('无法开始安装。请重试。','Unable to start installation. Please retry.');start.disabled=false;}
        },'btn b-inc sm');
        const back=button(t('返回设置','Back'),()=>{clearTimeout(timeout);page.remove();fields.hidden=false;title.textContent=settings();sync();});
        const page=el('div',{class:'mt-install'},
          hint(installation.server?t('安装到当前服务器，所有任务均可使用。','Install on this server for all tasks.'):t('安装到本机，所有任务均可使用。','Install on this computer for all tasks.')),
          label(t('语言方向','Language pair'),pair),
          hint(t('首次安装将下载独立的 Python 翻译环境和语言包，需要 Python 3.12。安装期间不发送摘要。其他语种可通过英文中转。','The first installation downloads an isolated translation engine and model. Python 3.12 is recommended. No abstracts are sent. Other language pairs can use English as a bridge.')),
          bar,state,el('footer',{},back,start));
        main.append(page);
        async function poll(){
          if(!valid()||!page.isConnected)return;
          try{const d=await api(url+'/settings');if(page.isConnected)paint(d.installation);}
          catch{state.textContent=messages().error;timeout=setTimeout(poll,4000);}
        }
        function paint(status){
          Object.assign(installation,status);
          const {step,installed,received,total}=status;
          const busy=['python','engine','download','verify'].includes(step);
          const exists=installed.includes(pair.value);
          const available=status.available.includes(pair.value);
          start.disabled=busy||exists||!available;
          pair.disabled=busy;
          bar.hidden=!busy;
          if(step==='download'&&total){bar.max=total;bar.value=received||0;}else bar.removeAttribute('value');
          const phases={python:t('正在准备 Python 环境','Preparing Python'),engine:t('正在安装翻译引擎','Installing engine'),
            download:t('正在下载语言包','Downloading model'),verify:t('正在校验文件','Verifying files')};
          state.textContent=busy?pairName(status.pair)+' · '+phases[step]+(total?' '+Math.floor(100*received/total)+'%':''):
            exists?t('已安装，可离线使用。','Installed and ready.'):!available?t('该语言方向暂无离线包。','This offline model is unavailable.'):
            step==='failed'&&status.pair===pair.value?phases[status.failed_at]+' · '+t('安装失败，请检查 Python 环境和网络后重试。','Failed. Check Python and network access.'):'';
          if(busy)timeout=setTimeout(poll,1500);
        }
        pair.onchange=()=>paint(installation);
        paint(installation);
      }
      for(const node of [paid,online,target])node.onchange=sync;
      offline.onchange=()=>{sync();if(offline.checked)install();};
      sync();
    }
    load();
  }
  function settingsEntry(panel){
    if(panel.querySelector('.mt-settings-entry'))return;
    const entry=button(settings(),openSettings,'btn b-out mt-settings-entry');
    entry.prepend(icon());
    panel.querySelector('header')?.append(entry);
  }
  function compact(body){
    if(body?.querySelector(':scope > .absbox') && !matchMedia('(min-width:1000px)').matches) mount(body,null,body);
  }
  window.RFTranslation={mount,unmount,settingsEntry,compact};
})();
