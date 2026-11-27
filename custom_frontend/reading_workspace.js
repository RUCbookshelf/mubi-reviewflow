/* A view of the existing screening queues. Selection only opens a report. */
(() => {
  'use strict';
  const wide = matchMedia('(min-width: 1000px)');
  const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
  const pageSize = 60;
  const statusLabel = {
    all: 'reading.all', pending: 'reading.pending', skip: 'reading.skipped',
    include: '纳入', exclude: '排除', completed: '已完成'
  };
  const views = new Map();
  const viewSettings = new Map();
  const notePrefix = 'rf.personal-reading-note.v1:';
  const button = (className, action) => el('button', {type:'button',class:className,onclick:action});
  const currentKey = view => view.active?.zotero_key;
  const titleOf = article => article.title || article.zotero_key;

  function viewKey(stage) {
    return S.user?.user_id && S.task?.task_id ? 'rf.reading-view.v1:' +
      JSON.stringify([S.user.user_id,S.task.task_id,S.screener,stage,WorkflowControls.selectedSource(stage)]) : '';
  }

  function savedView(key) {
    if (!key) return {};
    if (viewSettings.has(key)) return viewSettings.get(key);
    let settings = {};
    try {
      const parsed=JSON.parse(localStorage.getItem(key));
      if (parsed && typeof parsed==='object' && !Array.isArray(parsed)) settings=parsed;
    } catch (_) {}
    viewSettings.set(key,settings);
    return settings;
  }

  function saveView(view, updates) {
    if (!view.scope) return;
    view.preferences = {...view.preferences,...updates};
    viewSettings.set(view.scope,view.preferences);
    try { localStorage.setItem(view.scope,JSON.stringify(view.preferences)); } catch (_) {}
  }

  const dockKey = () => wide.matches ? 'desktopOpen' : 'narrowOpen';
  const preferredDock = view => typeof view.preferences?.[dockKey()]==='boolean'
    ? view.preferences[dockKey()] : wide.matches;

  function icon(pathData) {
    const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
    svg.setAttribute('viewBox','0 0 24 24');
    svg.setAttribute('aria-hidden','true');
    const path=document.createElementNS(svg.namespaceURI,'path');
    path.setAttribute('d',pathData);
    svg.append(path);
    return svg;
  }

  function noteKey(view) {
    const account = S.user, task = S.task?.task_id, article = currentKey(view);
    return account?.user_id && task && article
      ? notePrefix + JSON.stringify([account.user_id, account.username, task, article]) : '';
  }

  function readNote(key) {
    return localStorage.getItem(key) ?? '';
  }

  const noteTitle = el('h2', {id:'rf-personal-note-title'});
  const noteArticle = el('p', {class:'rf-note-article', 'data-rf-verbatim':''});
  const noteHint = el('p', {class:'hint', id:'rf-personal-note-hint'});
  const noteField = el('textarea', {class:'ta', rows:8, maxlength:12000, 'aria-describedby':'rf-personal-note-hint'});
  const noteStatus = el('p', {class:'hint rf-note-status', role:'alert', hidden:''});
  const noteCancel = button('btn b-out', () => noteDialog.close());
  const noteSave = el('button', {type:'submit',class:'btn b-inc'});
  const noteForm = el('form', {}, noteTitle, noteArticle, noteHint, noteField, noteStatus,
    el('div', {class:'rf-note-actions'}, noteCancel, noteSave));
  const noteDialog = el('dialog', {class:'rf-personal-note-dialog', 'aria-labelledby':'rf-personal-note-title'},noteForm);
  document.body.append(noteDialog);

  let noteEdit = null;
  function showNoteStatus(key) {
    noteStatus.textContent = T(key);
    noteStatus.hidden = false;
  }
  function updateNotes(view) {
    const key = noteKey(view);
    let hasNote = false;
    if (key) {
      try { hasNote = !!readNote(key); } catch (_) { /* The editor reports storage errors on open. */ }
    }
    view.note.hidden = !key;
    const label=T(hasNote?'reading.note_saved':'reading.note');
    view.note.title=label;
    view.note.setAttribute('aria-label',label);
    view.note.classList.toggle('has-note',hasNote);
    view.noteLabel.textContent=T('reading.note');
  }
  function openNote(view, opener = view.note) {
    if (S.page !== view.stage || noteDialog.open) return;
    const key = noteKey(view);
    if (!key) return;
    noteStatus.hidden = true;
    noteSave.disabled = false;
    noteField.readOnly = false;
    noteTitle.textContent = T('reading.note');
    noteField.setAttribute('aria-label', noteTitle.textContent);
    noteArticle.textContent = titleOf(view.active);
    noteHint.textContent = T('reading.note_local');
    noteCancel.textContent = T('取消');
    noteSave.textContent = T('保存');
    let saved = '';
    try { saved = readNote(key); }
    catch (_) {
      noteSave.disabled = noteField.readOnly = true;
      showNoteStatus('reading.note_unavailable');
    }
    noteEdit = {view, key, saved, opener};
    noteField.value = saved;
    noteDialog.showModal();
    noteField.focus();
  }
  function saveNote() {
    if (!noteEdit || noteKey(noteEdit.view) !== noteEdit.key || S.page !== noteEdit.view.stage) return false;
    try {
      const {key, saved} = noteEdit;
      const value = noteField.value.trim();
      const latest = readNote(key);
      if (latest !== saved && value !== latest) {
        showNoteStatus('reading.note_conflict');
        return false;
      }
      if (value) localStorage.setItem(key, value);
      else localStorage.removeItem(key);
    } catch (_) {
      showNoteStatus('reading.note_unavailable');
      return false;
    }
    const {view} = noteEdit;
    noteDialog.close();
    updateNotes(view);
    return true;
  }
  noteForm.addEventListener('submit', event => {
    event.preventDefault();
    if (!noteSave.disabled) saveNote();
  });
  noteDialog.addEventListener('close', () => {
    const opener = noteEdit?.opener;
    noteField.value = '';
    noteEdit = null;
    if (opener && !opener.hidden) opener.focus({preventScroll:true});
  });
  window.WorkflowControls?.registerDraft('personal-reading-note', {
    dirty: () => noteDialog.open && !!noteEdit && noteField.value !== noteEdit.saved,
    save: saveNote,
    discard: () => noteDialog.close()
  });

  function itemStatus(article, decision, skipped) {
    if (decision === 'include' || decision === 'exclude') return decision;
    if (article.completed || decision) return 'completed';
    return skipped?.has(article.zotero_key) ? 'skip' : 'pending';
  }

  function drawList(view, followSelection = false) {
    const counts = {all:0, pending:0, skip:0, include:0, exclude:0};
    let matches = [];
    let start = 0;
    const term = view.search.value.trim().toLocaleLowerCase();
    const active = currentKey(view);
    let activeIndex = -1;
    const remote = wantsQuery(view);
    const result = remote && !view.queryError ? view.result : null;
    if (result) {
      counts.all = result.total_scope;
      for (const {value,count} of result.facets.status?.values || []) {
        if (value === 'skipped') counts.skip = count;
        else if (value in counts && value !== 'all') counts[value] = count;
      }
      matches = result.items.map(article => ({article:{...article,zotero_key:article.key},
        state:itemStatus({...article,zotero_key:article.key}, article.status.find(s=>s==='include'||s==='exclude'),
          article.status.includes('skipped') ? new Set([article.key]) : null)}));
      start = result.offset;
      activeIndex = matches.findIndex(row => row.article.zotero_key === active);
    }
    for (const row of remote ? [] : view.rows) {
      const {article, state} = row;
      if (!view.conditions.matches(row, term)) continue;
      counts.all++;
      if (state !== 'completed') counts[state]++;
      if (state === 'skip') counts.pending++;
      if (!RFReadingFilters.statusMatches(view.filter.value, state)) continue;
      if (article.zotero_key === active) activeIndex = matches.length;
      matches.push(row);
    }
    for (const option of view.filter.options) {
      option.textContent = T(statusLabel[option.value]) + (!remote || result ? ' · ' + counts[option.value] : '');
    }
    const total = result?.total_scope ?? view.rows.length;
    const matched = result?.total_matched ?? matches.length;
    const source = WorkflowControls.selectedSource(view.stage)
      ? document.getElementById('wf-' + view.stage + '-source')?.selectedOptions[0]?.textContent : '';
    view.conditions.summarize(matched,total,view.ready,view.search,view.filter,statusLabel,source,
      remote && !result ? (view.queryError ? 'workspace.query_failed' : '正在载入文献队列…') : null);
    view.retry.hidden = !view.queryError || !remote || !view.open;
    if (!view.open) return;
    const pages = Math.max(1, Math.ceil(matched / pageSize));
    if (remote) view.page = Math.floor(start / pageSize);
    else {
      if (followSelection && activeIndex >= 0) view.page = Math.floor(activeIndex / pageSize);
      view.page = Math.min(view.page, pages - 1);
      start = view.page * pageSize;
      matches = matches.slice(start, start + pageSize);
    }
    const rows = matches.map(({article, state}) => {
      const key = article.zotero_key;
      const item = button('rf-reading-record', async () => {
        if (view.selecting) return;
        view.selecting = true;
        try {
          const opened = key === currentKey(view) || await openReadingArticle(view.stage, key);
          if (!opened) {
            view.notice.textContent = T('workspace.report_unavailable');
            return;
          }
          if (!wide.matches) {
            setOpen(view, false);
            view.toggle.focus({preventScroll:true});
          } else if (opened) {
            view.list.querySelector('[aria-current="true"]')?.focus({preventScroll:true});
          }
        } catch (error) { WorkflowControls.error(error); }
        finally { view.selecting = false; }
      });
      item.dataset.status = state;
      if (key === active) item.setAttribute('aria-current', 'true');
      item.append(el('span',{class:'rf-reading-record-title',text:titleOf(article),'data-rf-verbatim':''}));
      const meta = [article.year,T(statusLabel[state]),
        article.writable === false ? T('workspace.read_only') : ''].filter(Boolean).join(' · ');
      item.append(el('small',{class:'rf-reading-record-meta',text:meta}));
      return el('li', {}, item);
    });
    view.list.replaceChildren(...rows);
    view.empty.hidden = !!rows.length || view.retry.hidden === false;
    view.empty.textContent = T(view.ready && (!remote || result) ? '无匹配记录' : '正在载入文献队列…');
    view.pager.hidden = pages <= 1;
    view.pageText.textContent = (view.page + 1) + ' / ' + pages;
    view.prev.disabled = remote ? !result?.previous_cursor : view.page <= 0;
    view.next.disabled = remote ? !result?.next_cursor : view.page >= pages - 1;
    if (result?.anchor_state === 'filtered_out') view.notice.textContent = T('workspace.report_filtered');
    if (result?.anchor_state === 'absent') view.notice.textContent = T('workspace.report_unavailable');
    if (followSelection && activeIndex >= 0) {
      const current = view.list.querySelector('[aria-current="true"]');
      if (current) {
        const row = current.getBoundingClientRect(), list = view.list.getBoundingClientRect();
        if (row.bottom > list.bottom) view.list.scrollTop += row.bottom - list.bottom;
        if (row.top < list.top) view.list.scrollTop += row.top - list.top;
      }
    } else if (followSelection || view.resetScroll) {
      view.list.scrollTop = 0;
    }
    view.resetScroll = false;
  }

  function wantsQuery(view) {
    return !!(view.conditions.isOpen() || view.conditions.active() || view.search.value.trim() || view.filter.value !== 'all');
  }

  async function queryList(view, {cursor, anchor, facetOnly = false} = {}) {
    if (!view.ready || S.page !== view.stage || !wantsQuery(view)) return;
    const scope = view.scope, ticket = ++view.queryTicket;
    const current = () => ticket === view.queryTicket && scope === viewKey(view.stage) && S.page === view.stage;
    const body = {...view.conditions.query(view.search.value,view.filter.value),page_size:pageSize,
      source_id:WorkflowControls.selectedSource(view.stage) || null,
      order:view.stage === 'screen' && WorkflowControls.order() === 'random' ? 'random' : 'import'};
    if (view.stage === 'screen' && S.al.mode === 'ai') {
      body.ranked_keys = view.rows.slice(0,20000).map(row=>row.article.zotero_key);
    }
    if (cursor) body.cursor = cursor;
    if (!cursor && anchor) body.anchor_key = anchor;
    view.queryError = null;
    if (!facetOnly) {
      view.result = null;
      view.notice.textContent = '';
      drawList(view);
    }
    try {
      const path = taskApi() + '/work-queue/' + view.stage + '/filter';
      let result;
      try { result = await apiRequest(path,{method:'POST',body}); }
      catch (error) {
        if (error.code !== 'screening.cursor_expired' || !cursor || !current()) throw error;
        delete body.cursor;
        result = await apiRequest(path,{method:'POST',body});
        if (current()) view.notice.textContent = T('workspace.results_updated');
      }
      if (!current() || !wantsQuery(view)) return;
      view.conditions.setFacets(result.facets);
      if (!facetOnly || !view.result) view.result = result;
    } catch (error) {
      if (!current()) return;
      view.queryError = error;
    }
    if (current()) drawList(view,!!anchor);
  }

  function refreshList(view, {delay = 0, follow = true} = {}) {
    clearTimeout(view.queryTimer);
    view.queryTicket++;
    view.queryError = null;
    view.result = null;
    view.notice.textContent = '';
    drawList(view,follow);
    if (view.ready && S.page === view.stage && wantsQuery(view)) {
      view.queryTimer = setTimeout(() => queryList(view,{anchor:currentKey(view)}),delay);
    }
  }

  function labelToggle(view) {
    view.toggleLabel.textContent = T('reading.list');
    const label = T(view.open ? 'reading.hide_list' : 'reading.show_list');
    view.toggle.setAttribute('aria-label', label);
    view.toggle.title = label;
  }

  function setOpen(view, open, animate = false) {
    if (view.open === open && (animate || !view.motion)) return;
    view.open = open;
    view.toggle.setAttribute('aria-expanded', String(open));
    labelToggle(view);
    if (!open && view.panel.contains(document.activeElement)) view.toggle.focus({preventScroll:true});
    view.panel.inert = !open;
    if (open) {
      view.dock.hidden = false;
      drawList(view, true);
    }
    const settle = () => {
      view.dock.hidden = !view.open;
      view.motion?.forEach(animation => animation.cancel());
      view.motion = null;
      view.panel.style.removeProperty('inline-size');
      view.panel.style.removeProperty('block-size');
      view.dock.classList.remove('is-moving');
    };
    if (!animate || reducedMotion.matches || typeof view.panel.animate !== 'function') {
      settle();
      return;
    }
    if (view.motion) {
      view.motion.forEach(animation => animation.reverse());
      return;
    }
    const panel = view.panel.getBoundingClientRect();
    if (!panel.width || !panel.height) { settle(); return; }
    const glyph = view.toggle.querySelector('svg');
    const target = glyph.getBoundingClientRect();
    const dockStyle = getComputedStyle(view.dock);
    const dx = target.left + 1 - panel.left;
    const dy = target.top + 1 - panel.top;
    const timing = {duration:380, easing:'ease-in-out', fill:'both', direction:open ? 'normal' : 'reverse'};
    const axis = wide.matches ? 'marginInlineEnd' : 'marginBlockEnd';
    const size = wide.matches ? panel.width : panel.height;
    view.panel.style.inlineSize = panel.width + 'px';
    view.panel.style.blockSize = panel.height + 'px';
    view.dock.classList.add('is-moving');
    const slide = view.dock.animate([{flexBasis:'0px',[axis]:'0px'}, {flexBasis:size+'px',[axis]:dockStyle[axis]}], timing);
    const travel = view.panel.animate([
      {transform:`translate(${dx}px, ${dy}px) scale(${14 / panel.width}, ${14 / panel.height})`,opacity:.67},
      {offset:.48,transform:`translate(${dx * .45 - 10}px, ${dy * .42 + 10}px) rotate(-7deg) scale(.53)`,opacity:.96},
      {transform:'none',opacity:1}
    ], timing);
    const spin = glyph.animate([{transform:'rotate(-360deg)'},{transform:'rotate(0deg)'}], timing);
    view.motion = [slide,travel,spin];
    travel.onfinish = settle;
  }

  function relabel(view) {
    labelToggle(view);
    view.panelTitle.textContent=T('reading.list');
    view.panel.setAttribute('aria-label',view.panelTitle.textContent);
    view.search.placeholder = T('reading.search');
    view.search.setAttribute('aria-label',view.search.placeholder);
    view.filter.setAttribute('aria-label',T('reading.status'));
    view.prev.textContent = T('上一页');
    view.next.textContent = T('下一页');
    view.retry.textContent = T('workspace.retry_query');
    updateNotes(view);
    view.conditions.relabel();
    drawList(view);
  }

  function mount(stage, toggleId) {
    const page = document.querySelector('section[data-p="' + stage + '"]');
    const workspace = page.querySelector('.rf-reading-workspace');
    const view = {stage, page:0, ready:false, rows:[], queryTicket:0, toggle:$('#'+toggleId)};
    const reset = (delay=0) => {
      view.page = 0; view.resetScroll = true;
      refreshList(view,{delay,follow:false});
      saveView(view,{search:view.search.value,status:view.filter.value,conditions:view.conditions.selection()});
    };
    view.search = el('input', {type:'search',class:'input',maxlength:240});
    view.search.addEventListener('input', () => reset(250));
    view.filter = el('select', {class:'input'},
      ...['all','pending','skip','include','exclude'].map(value => el('option',{value})));
    view.filter.addEventListener('change', () => reset());
    view.list = el('ol', {class:'rf-reading-records'});
    view.empty = el('p', {class:'rf-reading-empty',role:'status'});
    view.pageText = el('span', {role:'status'});
    view.notice = el('p',{class:'rf-reading-feedback',role:'status'});
    view.retry = button('btn b-out sm rf-reading-retry', () => refreshList(view));
    const stepPage = async (n) => {
      if (wantsQuery(view)) {
        const cursor = n > 0 ? view.result?.next_cursor : view.result?.previous_cursor;
        if (cursor) await queryList(view,{cursor});
        (view.list.querySelector('button') || view.filter).focus({preventScroll:true});
        return;
      }
      view.page += n;
      view.resetScroll = true;
      drawList(view);
      (n > 0 ? view.next : view.prev).blur();
      (view.list.querySelector('button')||view.filter).focus({preventScroll:true});
    };
    view.prev = button('btn b-out sm', () => stepPage(-1));
    view.next = button('btn b-out sm', () => stepPage(1));
    view.pager = el('div', {class:'rf-reading-pager'}, view.prev, view.pageText, view.next);
    view.panelTitle=el('strong',{class:'rf-reading-panel-title'});
    view.toggleLabel=el('span',{class:'rf-reading-toggle-label'});
    view.toggle.append(icon('M3 5h18v14H3zM9 5v14'),view.toggleLabel);
    const panelBody=el('div',{class:'rf-reading-list-body'},
      el('div',{class:'rf-reading-filters'},view.search,view.filter),view.notice,view.retry,view.empty,view.list,view.pager);
    view.panel=el('aside',{id:'rf-reading-list-'+stage,class:'rf-reading-list'},
      el('header',{class:'rf-reading-panel-head'},view.panelTitle),panelBody);
    view.dock=el('div',{class:'rf-reading-dock'},view.panel);
    workspace.prepend(view.dock);
    view.toggle.setAttribute('aria-controls',view.panel.id);
    view.toggle.hidden=false;
    view.toggle.addEventListener('click',()=>{
      setOpen(view,!view.open,true);
      saveView(view,{[dockKey()]:view.open});
    });
    view.conditions=RFReadingFilters.mount({stage, workspace, change:()=>reset(), glyph:icon('M3 4h18l-7 8v6l-4 2v-8z'),
      reveal:()=>setOpen(view,true), opened:()=>refreshList(view), searchFacet:()=>queryList(view,{facetOnly:true})});
    view.note=button('btn b-out sm rf-note-trigger',()=>openNote(view));
    view.noteLabel=el('span',{class:'rf-note-label'});
    view.note.append(icon('M5 3h11l3 3v15H5zM16 3v4h3M8 11h8m-8 4h5'),view.noteLabel);
    if (stage==='fulltext') page.querySelector('.ft-decide>.row').append(view.note);
    views.set(stage, view);
    relabel(view);
    setOpen(view, wide.matches);
  }

  function sync(stage) {
    const view = views.get(stage);
    if (!view) return;
    const screen = stage === 'screen', taskId = S.task?.task_id;
    const scope = viewKey(stage);
    const oldKey = currentKey(view);
    const scopeChanged = view.scope !== scope;
    if (scopeChanged) {
      view.scope = scope;
      view.preferences = savedView(scope);
      view.page = 0;
      view.filter.value = Object.hasOwn(statusLabel,view.preferences.status) && view.preferences.status!=='completed'
        ? view.preferences.status : 'all';
      view.search.value = typeof view.preferences.search==='string' ? view.preferences.search.slice(0,240) : '';
    }
    const wasReady = view.ready;
    view.ready = !!taskId && (screen ? S.screenLoadedTask : S.fulltextLoadedTask) === taskId;
    const queue = view.ready ? (screen ? S.articles : S.ftQueue) : [];
    view.active = queue[screen ? S.scrIdx : S.ftIdx];
    const skipped = screen ? S.screenSkippedKeys : S.ftSkippedKeys;
    view.rows = queue.map(article => ({
      article,
      ...RFReadingFilters.metadata(article),
      state: itemStatus(article, screen ? S.decisions[article.zotero_key]?.decision : S.ftDec[article.zotero_key], skipped)
    }));
    if (scopeChanged) view.conditions.setRows([],scope,view.preferences?.conditions);
    if (scopeChanged) setOpen(view,preferredDock(view));
    if (S.page===stage && currentKey(view) && currentKey(view)!==view.preferences?.key) {
      saveView(view,{key:currentKey(view)});
    }
    if (noteDialog.open && noteEdit?.view === view && noteEdit.key !== noteKey(view)) noteDialog.close();
    updateNotes(view);
    const signature = JSON.stringify([screen ? S.al.mode : '', WorkflowControls.order(),
      view.rows.map(({article,state})=>[article.zotero_key,state,article.completed])]);
    const changed = scopeChanged || wasReady !== view.ready || view.queueSignature !== signature;
    view.queueSignature = signature;
    if (changed) refreshList(view);
    else drawList(view,oldKey!==currentKey(view));
  }

  mount('screen','screenQueueToggle');
  mount('fulltext','ftQueueToggle');
  window.RFReadingWorkspace={sync,
    lastPosition(stage){const key=savedView(viewKey(stage)).key;return typeof key==='string'?key:null;},
    searchFor(stage, term) {
      const view = views.get(stage);
      if (!view?.ready || stage !== S.page) return false;
      view.search.value = term;
      setOpen(view, true);
      view.search.dispatchEvent(new Event('input'));
      view.search.focus();
      return true;
    },
    openNote(stage,opener){const view=views.get(stage);if(view)openNote(view,opener);},
    mountScreenNote(row){if(row)row.append(views.get('screen').note);}
  };
  wide.addEventListener('change', () => { for (const view of views.values()) setOpen(view, preferredDock(view)); });
  reducedMotion.addEventListener('change', () => { for (const view of views.values()) setOpen(view, view.open); });
  document.addEventListener('reviewflow:language-changed', () => { for (const view of views.values()) relabel(view); });
  document.addEventListener('reviewflow:task-context-changed', () => { for (const view of views.values()) sync(view.stage); });
  document.addEventListener('reviewflow:workspace-changed', () => {
    const view = views.get(S.page);
    if (view) refreshList(view);
  });
  for (const event of ['reviewflow:workflow-changed','reviewflow:correction-committed','reviewflow:import-completed']) {
    document.addEventListener(event, () => {
      const view = views.get(S.page);
      if (view) refreshList(view,{delay:80});
    });
  }
  addEventListener('storage', event => {
    for (const view of views.values()) if (event.key === null || event.key === noteKey(view)) updateNotes(view);
  });
})();
