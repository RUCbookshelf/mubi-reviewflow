/* Explicit, tab-bound, read-only snapshot of the currently loaded screening queue. */
(() => {
  'use strict';
  const KEY = 'rf.offline-reading-package.v1';
  const MAX_AGE = 24 * 60 * 60 * 1000;
  const rows = [
    ['保存离线阅读包','Save offline reading package'],
    ['当前阶段尚未加载，无法保存离线阅读包。','The current stage is not loaded; the offline reading package cannot be saved.'],
    ['已保存 {0} 条题录和摘要，仅在此标签页保留 24 小时，退出登录时清除。','Saved {0} records and abstracts in this tab for 24 hours; signing out clears them.'],
    ['无法获取完整阅读包或保存到浏览器，请检查连接、任务权限和存储空间。','Could not retrieve or save the complete reading package. Check the connection, task access, and browser storage.'],
    ['离线阅读包','Offline reading package'],
    ['这是保存时的题录和摘要，可能已过期；不含全文。判定草稿保存在本机，联网后需在原工作区手动同步。','These records and abstracts may be stale; full text is not included. Decision drafts stay on this device until manually synced from the original workspace.'],
    ['无摘要','No abstract'], ['删除离线阅读包','Delete offline reading package'],
    ['保存判定草稿','Save decision draft'],
    ['草稿已保存在本机，尚未同步。','Draft saved locally; it has not been synced.'],
    ['无法保存草稿；请先处理其他工作区的待同步判定，或检查浏览器存储。','Could not save the draft. Resolve another workspace’s pending decisions or check browser storage.'],
    ['此文献已有待同步判定，请联网后在原工作区处理。','A pending decision already exists for this record. Resolve it in the original workspace when online.'],
    ['请选择判定。','Choose a decision.'], ['排除时请填写理由。','Enter a reason for exclusion.'],
    ['此浏览器不支持安全的多标签页草稿保存。','This browser cannot safely save drafts across tabs.']
  ].map(row => [row[0],row[1],row[1],row[1],row[1],row[1],row[1],row[1],row[1],row[1]]);
  if (typeof RFLang !== 'undefined' && RFLang?.register) RFLang.register(rows);
  const tr = (s,...args) => typeof T === 'function' ? T(s,...args) : s.replace('{0}',args[0] ?? '');
  const hash = async token => Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(token))), x=>x.toString(16).padStart(2,'0')).join('');
  let generation = 0;
  function clear() {
    generation++;
    try { sessionStorage.removeItem(KEY); } catch (_) {}
    document.getElementById('rfOfflineReadingPackage')?.remove();
  }
  async function save(stage) {
    const token = AUTH_TOKEN, user = S.user?.user_id, task = S.task?.task_id;
    const ready = stage === 'screen' ? S.screenLoadedTask : S.fulltextLoadedTask;
    const queue = stage === 'screen' ? S.articles : S.ftQueue;
    if (!token || !user || !task || ready !== task || S.page !== stage || !Array.isArray(queue) || !crypto?.subtle || window.opener) {
      toast(tr('当前阶段尚未加载，无法保存离线阅读包。'),'warn'); return false;
    }
    const seq = ++generation, source = WorkflowControls.selectedSource(stage);
    const keys = queue.map(a=>String(a.zotero_key || '')).filter(Boolean);
    try {
      const [tokenHash, policy] = await Promise.all([hash(token),api(taskApi()+'/workflow-settings')]);
      if (policy?.version == null) throw new Error('Missing policy version');
      const current = () => seq === generation && token === AUTH_TOKEN && user === S.user?.user_id &&
        task === S.task?.task_id && stage === S.page && source === WorkflowControls.selectedSource(stage);
      const items = new Array(keys.length);
      let next = 0;
      async function collect() {
        while (next < keys.length) {
          if (!current()) throw new Error('scope changed');
          const index = next++, key = keys[index];
          const detail = await api(taskApi()+'/work-items/'+stage+'/'+encodeURIComponent(key));
          if (!current() || detail?.policy_version !== policy.version || detail?.article?.zotero_key !== key) throw new Error('scope or policy changed');
          const a=detail.article;
          items[index] = {key,title:String(a.title || ''),authors:String(a.authors || ''),
            year:String(a.year || ''),journal:String(a.journal || ''),abstract:String(a.abstract || '')};
        }
      }
      await Promise.all(Array.from({length:Math.min(4,keys.length)},collect));
      if (!current()) return false;
      const saved = {version:1, tokenHash, user, task, stage, source, policyVersion:policy.version, time:Date.now(), items};
      sessionStorage.setItem(KEY,JSON.stringify(saved));
      toast(tr('已保存 {0} 条题录和摘要，仅在此标签页保留 24 小时，退出登录时清除。',items.length),'ok');
      return true;
    } catch (_) { toast(tr('无法获取完整阅读包或保存到浏览器，请检查连接、任务权限和存储空间。'),'warn'); return false; }
  }
  async function mount(host) {
    try {
      if (window.opener || !crypto?.subtle) return;
      const seq = generation, token = restoreToken();
      const saved = JSON.parse(sessionStorage.getItem(KEY) || 'null');
      if (!token || saved?.version !== 1 || !Array.isArray(saved.items)) return;
      if (Date.now() - saved.time > MAX_AGE || saved.time > Date.now()) { clear(); return; }
      if (await hash(token) !== saved.tokenHash || seq !== generation || token !== restoreToken() || !host.isConnected) return;
      document.getElementById('rfOfflineReadingPackage')?.remove();
      const panel = document.createElement('details'); panel.id = 'rfOfflineReadingPackage';
      panel.style.cssText = 'position:fixed;z-index:2147483001;inset:auto 12px 12px;max-height:60vh;overflow:auto;max-width:700px;margin:auto;padding:14px;box-sizing:border-box;background:var(--surface,#fff);color:var(--ink,#222);border:1px solid var(--border,#777);border-radius:8px;overflow-wrap:anywhere';
      const summary=document.createElement('summary'); summary.textContent=tr('离线阅读包') + ' (' + saved.items.length + ')'; panel.append(summary);
      const line=(tag,value)=>{const e=document.createElement(tag);e.textContent=value;panel.append(e);};
      line('p',tr('这是保存时的题录和摘要，可能已过期；不含全文。判定草稿保存在本机，联网后需在原工作区手动同步。'));
      line('p',`${saved.task} · ${saved.stage} · ${tr('保存时间')}: ${new Date(saved.time).toLocaleString()}`);
      for (const item of saved.items) {
        const record=document.createElement('details');
        const title=document.createElement('summary'); title.textContent=item.title || item.key; record.append(title);
        const meta=document.createElement('p');meta.textContent=[item.authors,item.year,item.journal].filter(Boolean).join(' · ');record.append(meta);
        const abstract=document.createElement('p');abstract.style.whiteSpace='pre-wrap';abstract.textContent=tr('摘要') + ': ' + (item.abstract || tr('无摘要'));record.append(abstract);
        const decision=document.createElement('select'); decision.setAttribute('aria-label',tr('保存判定草稿'));
        const prompt=document.createElement('option');prompt.value='';prompt.textContent=tr('请选择判定。');decision.append(prompt);
        for (const value of ['include','exclude']) {const option=document.createElement('option');option.value=value;option.textContent=tr(value==='include'?'纳入':'排除');decision.append(option);}
        const reason=document.createElement('input');reason.placeholder=tr('排除理由');reason.setAttribute('aria-label',tr('排除理由'));reason.maxLength=2000;
        const submit=document.createElement('button');submit.type='button';submit.textContent=tr('保存判定草稿');
        const status=document.createElement('p');status.setAttribute('role','status');
        submit.addEventListener('click',async()=>{
          if (!decision.value) {status.textContent=tr('请选择判定。');return;}
          if (decision.value==='exclude' && !reason.value.trim()) {status.textContent=tr('排除时请填写理由。');return;}
          if (!window.RFPendingScreening || !crypto.randomUUID) {status.textContent=tr('此浏览器不支持安全的多标签页草稿保存。');return;}
          submit.disabled=true;
          try {
            if (seq !== generation || token !== restoreToken() || Date.now()-saved.time>MAX_AGE) throw new Error('session changed or package expired');
            const scope=[saved.user,saved.task,saved.stage];
            const result=await window.RFPendingScreening.enqueue(scope,{requestId:crypto.randomUUID(),body:{zotero_key:item.key,decision:decision.value,reason:decision.value==='exclude'?reason.value.trim():'',require_unreviewed:true,expected_policy_version:saved.policyVersion}});
            if (result==='duplicate') status.textContent=tr('此文献已有待同步判定，请联网后在原工作区处理。');
            else if (result==='scope') throw new Error('scope');
            else status.textContent=tr('草稿已保存在本机，尚未同步。');
          } catch (_) {status.textContent=tr('无法保存草稿；请先处理其他工作区的待同步判定，或检查浏览器存储。');}
          finally {submit.disabled=false;}
        });
        record.append(decision,reason,submit,status);panel.append(record);
      }
      const del=document.createElement('button'); del.type='button';del.textContent=tr('删除离线阅读包');del.addEventListener('click',()=>{clear();});panel.append(del);
      host.append(panel);
    } catch (_) { /* No valid package means no offline reading entry. */ }
  }
  window.addEventListener('offline',()=>{ if (document.body) mount(document.body); });
  window.addEventListener('online',()=>{ document.getElementById('rfOfflineReadingPackage')?.remove(); });
  window.RFOfflineReading = {save,clear,mount};
})();
