(() => {
  'use strict';
  const label = (key,...args) => T('workspace.' + key,...args);
  const text = (tag,key,attrs = {}) => el(tag,{...attrs,text:label(key)});
  const button = (key,action,attrs = {}) => text('button',key,{type:'button',class:'btn b-out sm',onclick:action,...attrs});
  const reportText = (tag,value) => el(tag,{text:value,'data-rf-verbatim':''});
  const scope = () => S.user && S.task ? WorkflowControls.scope() : '';
  const actions = {
    metadata_review:'metadata', identity_review:'identity', activation:'ready'
  };
  const overview = el('section',{id:'rf-workspace-progress',class:'card rf-workspace-progress',hidden:''});
  const host = el('div',{});
  const heading = text('h3','agenda');
  const refresh = button('refresh',()=>loadOverview());
  overview.append(el('header',{},heading,refresh),host);
  $('#wf-current-task').after(overview);
  let overviewTicket = 0, overviewResult = null, overviewError = false;

  async function follow(item, trigger) {
    const expected = scope();
    const page = item.action?.page;
    if (!item.access || item.action?.scope !== 'task' || !expected) return;
    if (page === 'task_members') {
      if (!await go('home') || scope() !== expected) return;
      WorkflowControls.homeTab?.('tasks');
      $('#teamList')?.scrollIntoView({block:'nearest'});
      $('#teamList button')?.focus({preventScroll:true});
    } else if (page === 'import_review' && Object.hasOwn(actions,item.id)) {
      if (await go('import') && scope() === expected) await WorkflowImports.focusPending(actions[item.id]);
    } else if (page === 'fulltext_worklist') {
      if (await WorkflowControls.guard() && scope() === expected) openWorklist(trigger,'all');
    } else if (page === 'arbitration') {
      await go('arbitration');
    } else if (['screen','fulltext','coding'].includes(page)) {
      await go(page === 'coding' ? 'bench' : page);
    }
  }

  const knownReasons = new Set(['team_role_unconfigured','team_role_conflict','team_role_denied',
    'screening_not_enabled','stage_paused','source_scope_empty','task_read_only']);
  const priority = ['owner_role','identity_review','metadata_review','activation','personal_screen',
    'fulltext_retrieval','personal_fulltext','adjudication','coding_continue'];
  const actionLabels = {owner_role:'set_role',identity_review:'review',metadata_review:'review',
    activation:'review',fulltext_retrieval:'open_worklist'};
  function agendaRow(item) {
    const count = item.count_state === 'known' ? label(item.count_unit,item.count) : label('unknown_count');
    const role = item.stage === 'management' || item.stage === 'import' ? 'owner_responsibility' :
      item.stage === 'adjudication' ? 'adjudicator_responsibility':'personal_responsibility';
    const details = [count,label(role)];
    if (knownReasons.has(item.reason_code)) details.push(label(item.reason_code));
    const row = el('li',{},el('div',{},text('strong',item.id),el('small',{class:'hint',text:details.join(' · ')})));
    if (item.access && item.action && (item.count_state !== 'known' || item.count > 0)) {
      row.append(button(actionLabels[item.id] || 'continue',async event => {
        const trigger = event.currentTarget;
        trigger.disabled = true;
        try { await follow(item,trigger); }
        catch (error) { WorkflowControls.error(error); }
        finally { trigger.disabled = false; }
      },{'aria-label':label(actionLabels[item.id] || 'continue') + ' · ' + label(item.id)}));
    }
    return row;
  }

  function teamProgress(team) {
    const memberRows = team.members?.map(member=>{
      const values = [['screen','stage1'],['fulltext','stage2'],['coding','coding']]
        .map(([name,field])=>member[field] && label('team_' + name,member[field].completed,member[field].total))
        .filter(Boolean);
      return el('li',{},reportText('strong',member.username),el('small',{class:'hint',text:values.join(' · ')}));
    });
    if (!memberRows?.length) return null;
    const details = el('details',{class:'rf-overview-team'},text('summary','team_progress'),el('ul',{},...memberRows));
    details.open = host.querySelector('.rf-overview-team')?.open || false;
    return details;
  }

  function drawOverview() {
    heading.textContent = label('agenda');
    refresh.textContent = label('refresh');
    if (overviewError || !overviewResult) {
      const status = text('p',overviewError?'overview_failed':'loading',{class:'hint',role:'status'});
      if (!overviewError) globalThis.RFWait?.(status, status.textContent, true);
      host.replaceChildren(status);
      return;
    }
    const items = priority.map(id=>overviewResult.items.find(item=>item.id===id))
      .filter(item=>item && item.count_state !== 'not_applicable');
    const next = items.filter(item=>item.access && (item.count > 0 || item.count_state !== 'known'));
    const rest = items.filter(item=>!next.includes(item) &&
      (item.access || knownReasons.has(item.reason_code)));
    const detail = el('details',{},text('summary','all_stages'),el('ul',{},...rest.map(agendaRow)));
    detail.className = 'rf-overview-stages';
    detail.open = host.querySelector('.rf-overview-stages')?.open || false;
    host.replaceChildren(next.length?el('ul',{},...next.map(agendaRow)):text('p','no_actions',{class:'hint'}));
    if (rest.length) host.append(detail);
    const team = overviewResult.team_progress;
    const progress = team?.count_state === 'known' ? teamProgress(team) : null;
    if (progress) host.append(progress);
  }

  async function loadOverview(reset = false) {
    const expected = scope(), ticket = ++overviewTicket;
    if (reset) overviewResult = null;
    const current = () => ticket === overviewTicket && scope() === expected && S.page === 'home';
    overview.hidden = !expected;
    if (!expected || S.page !== 'home') return;
    overviewError = false;
    overview.setAttribute('aria-busy','true');
    refresh.disabled = true;
    if (!overviewResult) drawOverview();
    try {
      const result = await api(taskApi() + '/workspace-overview');
      if (!current() || result.task.task_id !== S.task.task_id) return;
      overviewResult = result;
    } catch (error) {
      if (!current()) return;
      overviewError = true;
    } finally {
      if (current()) {
        refresh.disabled = false;
        overview.removeAttribute('aria-busy');
        drawOverview();
      }
    }
  }

  const modes = {
    all:{}, unconfirmed:{retrieval_state:['','sought','awaiting_classification']},
    missing:{attachment_state:['missing']}, not_retrieved:{retrieval_state:['not_retrieved']},
    retrieved_missing:{retrieval_state:['retrieved'],attachment_state:['missing']},
    readable:{attachment_state:['available']}, attachment_unavailable:{attachment_state:['unavailable']}
  };
  const dialog = el('dialog',{id:'rf-fulltext-worklist',class:'rf-fulltext-worklist','aria-labelledby':'rf-fulltext-worklist-title'});
  const title = text('h2','fulltext_retrieval',{id:'rf-fulltext-worklist-title'});
  const close = button('close',()=>dialog.close());
  const workStatus = el('p',{class:'hint',role:'status'});
  const workResults = el('ul',{class:'rf-fulltext-worklist-results'});
  const mode = el('select',{class:'input'},...Object.keys(modes).map(value=>el('option',{value})));
  const source = el('select',{class:'input'});
  const search = el('input',{class:'input',type:'search',maxlength:240});
  const workRefresh = button('refresh',()=>loadWorklist());
  const prev = button('previous',()=>loadWorklist(workResult?.previous_cursor));
  const next = button('next',()=>loadWorklist(workResult?.next_cursor));
  const pager = el('div',{class:'rf-worklist-pager',hidden:''},prev,next);
  dialog.append(el('header',{},title,close),el('div',{class:'rf-worklist-controls'},mode,source,search,workRefresh),
    workStatus,workResults,pager);
  document.body.append(dialog);
  const trigger = button('fulltext_retrieval',event=>openWorklist(event.currentTarget,'source'),{
    id:'ftWorklistToggle',class:'btn sm rf-fulltext-worklist-toggle','aria-haspopup':'dialog',
    'aria-controls':dialog.id,'aria-expanded':'false'});
  $('#fulltextConditionsToggle').after(trigger);

  let workTicket = 0, searchTimer, workResult, workScope, opener;
  function relabelWorklist() {
    title.textContent = trigger.title = label('fulltext_retrieval');
    trigger.textContent = document.documentElement.lang.startsWith('zh') ? '全文待办' : trigger.title;
    close.textContent = label('close');
    workRefresh.textContent = label('refresh');
    prev.textContent = label('previous');
    next.textContent = label('next');
    mode.setAttribute('aria-label',label('view'));
    source.setAttribute('aria-label',label('source'));
    search.placeholder = label('search');
    search.setAttribute('aria-label',search.placeholder);
    for (const option of mode.options) option.textContent = label('view_' + option.value);
    if (source.options[0]) source.options[0].textContent = label('all_sources');
  }

  function openWorklist(button, initialSource) {
    if (!scope() || !['fulltext','home'].includes(S.page) || dialog.open) return;
    workScope = scope();
    opener = button;
    mode.value = 'all';
    search.value = '';
    source.replaceChildren(el('option',{value:''}));
    const queueSource = $('#wf-fulltext-source');
    for (const option of queueSource?.options || []) {
      if (option.value && !option.disabled) {
        const copy = reportText('option',option.textContent);
        copy.value = option.value;
        source.append(copy);
      }
    }
    source.value = initialSource === 'source' ? WorkflowControls.selectedSource('fulltext') || '' : '';
    if (source.selectedIndex < 0) source.selectedIndex = 0;
    relabelWorklist();
    opener?.setAttribute('aria-expanded','true');
    dialog.showModal();
    mode.focus();
    void loadWorklist();
  }

  function reportRow(item) {
    const title = reportText('strong',item.title || item.key);
    const meta = [item.year,item.journal,...(item.source || [])].filter(Boolean).join(' · ');
    const axes = el('div',{class:'rf-worklist-axes'},text('small',item.retrieval_state || 'unrecorded'),
      text('small','attachment_' + item.attachment_state));
    const controls = el('div',{class:'rf-worklist-actions'});
    const row = el('li',{},title,reportText('small',meta),axes,controls);
    if (item.can_edit_retrieval) controls.append(button('edit_retrieval',event=>{
      if (workScope === scope()) RFImportCorrections.openReport(item.key,event.currentTarget);
    }));
    if (item.can_open_pdf) controls.append(button('open_pdf',async()=>{
      const expected = workScope;
      try { await RFPdfFetch.openPdf(item.key,()=>dialog.open && scope()===expected && expected===workScope); }
      catch (error) { WorkflowControls.error(error); }
    }));
    if (item.can_screen || item.reason === 'stage_completed_read_only') {
      controls.append(button('open_review',async()=>{
        if (!dialog.open || scope() !== workScope) return;
        const expected = workScope;
        dialog.close();
        if (S.page !== 'fulltext' && !await go('fulltext')) return;
        if (scope() !== expected) return;
        if (!await openReadingArticle('fulltext',item.key)) toast(label('report_unavailable'),'warn');
      }));
    }
    if (item.can_screen) {
      if (item.attachment_state === 'missing') {
        const file = el('input',{type:'file',accept:'.pdf,application/pdf',hidden:''});
        const upload = button('upload_pdf',()=>file.click());
        file.addEventListener('change',async()=>{
          const selected = file.files[0];
          file.value = '';
          if (!selected || !dialog.open || scope() !== workScope) return;
          const expected = workScope;
          upload.disabled = true;
          try { await uploadFulltextFile(item.key,selected); }
          catch (error) { if (scope() === expected) WorkflowControls.error(error); }
          finally { upload.disabled = false; }
        });
        controls.append(upload,file);
      }
      if (item.doi && window.RFPdfFetch?.enabled()) controls.append(RFPdfFetch.createAction(item.key));
    }
    return row;
  }

  async function loadWorklist(cursor) {
    if (!dialog.open || scope() !== workScope) return;
    const ticket = ++workTicket;
    const current = () => dialog.open && scope() === workScope && ticket === workTicket;
    const body = {source_id:source.value || null,filters:modes[mode.value],query:{text:search.value.trim()},page_size:60};
    if (cursor) body.cursor = cursor;
    workStatus.textContent = label('loading');
    globalThis.RFWait?.(workStatus, workStatus.textContent, true);
    workResults.setAttribute('aria-busy','true');
    prev.disabled = next.disabled = true;
    try {
      const path = taskApi() + '/fulltext-worklist/query';
      let result, reset = false;
      try { result = await apiRequest(path,{method:'POST',body}); }
      catch(error) {
        /* 游标签过期的回答把代码放在 errorCode 里；只有旧的回答才把它放在 code 里。 */
        if (!cursor || (error.errorCode || error.code) !== 'screening.cursor_expired' || !current()) throw error;
        delete body.cursor;
        result = await apiRequest(path,{method:'POST',body});
        reset = true;
      }
      if (!current()) return;
      workResult = result;
      const focused = workResults.contains(document.activeElement) || pager.contains(document.activeElement);
      workResults.replaceChildren(...result.items.map(reportRow));
      if (focused) (workResults.querySelector('button') || mode).focus({preventScroll:true});
      workResults.scrollTop = 0;
      workStatus.textContent = T('reading.filter_results',result.total_matched,result.total_scope) +
        ' · ' + label('attention',result.fulltext_summary.needs_attention) +
        (reset?' · '+label('results_updated'):'');
      pager.hidden = !(result.previous_cursor || result.next_cursor);
      prev.disabled = !result.previous_cursor;
      next.disabled = !result.next_cursor;
    } catch(error) {
      if (!current()) return;
      workResult = null;
      workResults.replaceChildren();
      pager.hidden = true;
      workStatus.textContent = label('query_failed');
    } finally {
      if (current()) workResults.removeAttribute('aria-busy');
    }
  }

  function invalidateWorklist() {
    workTicket++;
    clearTimeout(searchTimer);
    workResult = null;
    workResults.replaceChildren();
    pager.hidden = true;
  }
  dialog.addEventListener('close',()=>{
    invalidateWorklist();
    opener?.setAttribute('aria-expanded','false');
    if (opener?.isConnected && opener.getClientRects().length) opener.focus({preventScroll:true});
    else if (S.page==='home' && scope()===workScope) refresh.focus({preventScroll:true});
    opener = null;
  });
  for (const control of [mode,source]) control.addEventListener('change',()=>{invalidateWorklist();void loadWorklist();});
  search.addEventListener('input',()=>{
    invalidateWorklist();
    workStatus.textContent = label('loading');
    globalThis.RFWait?.(workStatus, workStatus.textContent, true);
    searchTimer = setTimeout(loadWorklist,250);
  });
  document.addEventListener('reviewflow:workspace-changed',()=>{
    if (dialog.open) dialog.close();
    void loadOverview(true);
  });
  document.addEventListener('reviewflow:task-context-changed',()=>{
    if (dialog.open && scope() !== workScope) dialog.close();
    trigger.hidden = !scope();
    void loadOverview(true);
  });
  document.addEventListener('reviewflow:language-changed',()=>{
    drawOverview();
    relabelWorklist();
    if (dialog.open) void loadWorklist();
  });
  let refreshTimer;
  for (const name of ['reviewflow:import-completed','reviewflow:workflow-changed','reviewflow:correction-committed',
    'reviewflow:fulltext-attachment-changed','reviewflow:team-role-changed']) {
    document.addEventListener(name,()=>{
      clearTimeout(refreshTimer);
      refreshTimer = setTimeout(()=>{
        void loadOverview();
        if (dialog.open) void loadWorklist();
      },80);
    });
  }
  relabelWorklist();
  void loadOverview();
})();
