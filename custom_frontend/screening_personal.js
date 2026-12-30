/* Screening notes belong to the reader and article. Quotations additionally
   belong to a stage. Never use a decision, a PDF annotation or an arbitration
   draft as storage for either field. */
(() => {
  'use strict';
  const pending = new Map();
  // A pending edit can outlive the visible card, including during an error.
  window.addEventListener('beforeunload',event=>{
    if (![...pending.values()].some(item=>item.ctx.token === AUTH_TOKEN)) return;
    event.preventDefault();
    event.returnValue = '';
  });

  function identity(view) {
    const {source,stage} = view;
    if (!source.showing() || !source.ready() || !['screen','fulltext'].includes(stage)) return null;
    const {userId,username,taskId} = source.owner(), key = source.current()?.zotero_key;
    if (!userId || !taskId || !key) return null;
    const article = JSON.stringify([userId,username,taskId,key]);
    return {article,stage,token:source.token(),userId,taskId,
      path:'/api/tasks/'+encodeURIComponent(taskId)+'/reading-personal/'+stage+'?zotero_key='+encodeURIComponent(key)};
  }
  const matches = (a,b) => !!a && !!b && a.article === b.article && a.stage === b.stage && a.token === b.token;

  async function read(ctx) {
    // A stage switch can happen while a note is being saved by the other panel.
    for (const other of pending.values()) {
      if (other.ctx.article === ctx.article && other.ctx.token === ctx.token && other.saving)
        await other.saving;
    }
    if (AUTH_TOKEN !== ctx.token) throw new Error('Reading context changed');
    const data = await apiRequest(ctx.path);
    // A cleared server note has a non-zero version and must stay empty.
    if (!data.note_version) {
      try { data.note = localStorage.getItem('rf.personal-reading-note.v1:'+ctx.article) || ''; }
      catch (_) { /* The server remains usable without browser storage. */ }
    }
    return data;
  }

  async function write(ctx, field, text, version) {
    if (AUTH_TOKEN !== ctx.token || S.user?.user_id !== ctx.userId || S.task?.task_id !== ctx.taskId)
      throw new Error('Reading context changed');
    return apiRequest(ctx.path,{method:'PUT',keepalive:true,body:{field,text,version}});
  }

  function makeFields(view,footer) {
    const {stage} = view;
    const root = el('div',{class:'sd-personal'});
    const status = el('span',{role:'status'});
    const retry = el('button',{type:'button',class:'btn b-out sm'});
    const line = el('div',{class:'sd-personal-status'},status,retry);
    const controls = {};
    let entry = null;

    function buildField(name, title, placeholder) {
      const id = 'rf-'+stage+'-'+name;
      const area = el('textarea',{id,class:'input',rows:3,maxlength:20000,dir:'auto','data-rf-verbatim':''});
      const strong = el('strong'), optional = el('small');
      const fold = el('button',{class:'btn arb-fold',type:'button','aria-controls':id,'aria-expanded':'true'},strong,optional);
      const caption = el('div',{class:'arb-caption'},fold);
      root.append(el('section',{class:'arb-section arb-'+name},caption,area));
      fold.addEventListener('click',()=>{
        area.hidden = !area.hidden;
        fold.setAttribute('aria-expanded',String(!area.hidden));
      });
      area.addEventListener('input',()=>{
        if (!entry?.data) return;
        entry.values[name] = area.value;
        entry.saved = false;
        pending.set(entry.id,entry);
        clearTimeout(entry.timer);
        if (!entry.error) entry.timer = setTimeout(flush,280,entry);
        updateStatus();
      });
      area.addEventListener('blur',()=>{ if (entry && !entry.error) void flush(entry); });
      return controls[name] = {area,caption,fold,strong,optional,title,placeholder};
    }
    const evidence = buildField('evidence','desk.evidence','desk.excerpt');
    const quote = el('button',{type:'button',class:'btn arb-quote','aria-keyshortcuts':'Q'});
    quote.addEventListener('pointerdown',event=>event.preventDefault());
    quote.addEventListener('click',()=>{
      if (!matches(entry?.ctx,identity(view)) || !entry?.data) return;
      const selection = window.getSelection();
      const range = selection?.rangeCount && selection.getRangeAt(0);
      const text = selection?.toString().trim();
      const sources = stage === 'screen' ? '.sd-paper .scr-title-text,.sd-paper .absbox'
        : '#ftDocTitle,#pdfWrap:not([hidden]) #pdfViewerEl';
      if (!text || !range || ![...document.querySelectorAll(sources)].some(node=>node.contains(range.commonAncestorContainer))) {
        toast(T(stage === 'screen' ? 'desk.quoteHelp' : 'desk.pdfQuoteHelp'),'info');
        return;
      }
      const value = [evidence.area.value,text].filter(Boolean).join('\n');
      if (value.length > evidence.area.maxLength) { toast(T('desk.tooLong'),'warn'); return; }
      if (evidence.area.hidden) evidence.fold.click();
      evidence.area.value = value;
      evidence.area.dispatchEvent(new Event('input',{bubbles:true}));
      selection.removeAllRanges();
      evidence.area.focus();
      evidence.area.scrollTop = evidence.area.scrollHeight;
    });
    evidence.caption.append(quote);
    buildField('note','reading.note','desk.noteHelp');
    root.append(line);

    function updateStatus() {
      const conflict = entry?.error?.status === 409;
      line.hidden = !entry || (!entry.error && !entry.saving && !entry.saved);
      status.textContent = entry?.error ? T(conflict ? 'desk.changed' : 'desk.personalError')
        : entry?.saving ? T('desk.saving') : entry?.saved ? T('desk.saved') : '';
      line.classList.toggle('is-error',!!entry?.error);
      retry.hidden = !entry?.error || conflict;
      retry.textContent = T('重试');
    }

    function paint() {
      for (const [name,c] of Object.entries(controls)) {
        c.area.value = entry?.values?.[name] || '';
        c.area.disabled = !entry?.data;
      }
      quote.disabled = !entry?.data;
      updateStatus();
    }

    async function load(item) {
      item.error = null;
      paint();
      try {
        const data = await read(item.ctx);
        if (entry !== item || !matches(item.ctx,identity(view))) return;
        item.data = data;
        item.values = {note:data.note,evidence:data.evidence};
      } catch (error) { item.error = error; }
      if (entry === item) paint();
    }

    function flush(item) {
      if (!item?.data || !pending.has(item.id)) return Promise.resolve(true);
      clearTimeout(item.timer);
      if (item.saving) return item.saving;
      if (item.error?.status === 409) return Promise.resolve(false);
      item.error = null;
      const save = async () => {
        // Serialize writes per record, including edits made during a request.
        for (;;) {
          const field = ['note','evidence'].find(k=>item.values[k] !== item.data[k]);
          if (!field) break;
          const text = item.values[field], version = field+'_version';
          const result = await write(item.ctx,field,text,item.data[version]);
          item.data[field] = text;
          item.data[version] = result.version;
        }
        pending.delete(item.id);
        item.saved = true;
        return true;
      };
      item.saving = save().catch(error=>{
        item.error = error;
        if (entry !== item && item.ctx.token === AUTH_TOKEN) toast(T('desk.personalError'),'warn');
        return false;
      }).finally(()=>{
        item.saving = null;
        if (entry === item) updateStatus();
      });
      if (entry === item) updateStatus();
      return item.saving;
    }
    retry.addEventListener('click',()=>{
      if (!entry) return;
      if (entry.data) void flush(entry); else void load(entry);
    });

    function sync(enabled = true) {
      const ctx = enabled && identity(view);
      if (!ctx) root.remove();
      else if (footer.parentNode && root.parentNode !== footer.parentNode) footer.before(root);
      // The screening card disables its buttons while a new record loads.
      // These controls are reused when the card is rebuilt.
      quote.disabled = !entry?.data;
      retry.disabled = false;
      for (const c of Object.values(controls)) {
        c.fold.disabled = false;
        c.strong.textContent = T(c.title);
        c.optional.textContent = T('desk.optional');
        c.area.placeholder = T(c.placeholder);
        c.area.setAttribute('aria-label',T(c.title));
      }
      quote.textContent = T('desk.quote');
      if (matches(ctx,entry?.ctx)) { updateStatus(); return; }
      if (entry) void flush(entry);
      entry = null;
      if (!ctx) { paint(); return; }
      const id = stage+':'+ctx.article;
      const draft = pending.get(id);
      if (matches(ctx,draft?.ctx)) { entry = draft; paint(); return; }
      entry = {ctx,id};
      void load(entry);
    }
    window.addEventListener('pagehide',()=>void flush(entry));
    document.addEventListener('visibilitychange',()=>{
      if (document.visibilityState === 'hidden') void flush(entry);
    });
    window.WorkflowControls?.registerDraft('reading-personal-'+stage,{
      dirty:()=>!!entry?.error && !!entry.data && pending.has(entry.id),
      save:()=>flush(entry),
      discard:()=>{
        if (!entry || entry.saving) return;
        clearTimeout(entry.timer);
        pending.delete(entry.id);
        entry = null;
        sync();
      }
    });
    return {sync,refresh(){if (entry) void flush(entry); entry=null;sync();}};
  }
  window.RFScreeningPersonal = {identity,read,write,makeFields};
})();
