/* A view of the existing screening queues. Selection only opens a report.
   Everything the workspace knows about a page it asks a source for: see "What a page gives the workspace". */
(() => {
  'use strict';
  const wide = matchMedia('(min-width: 1000px)');
  const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
  const pageSize = 60;
  const statusLabel = {
    all: 'reading.all', pending: 'reading.pending', skip: 'reading.skipped',
    include: '纳入', exclude: '排除', completed: '已完成', not_retrieved: 'reading.not_retrieved'
  };
  const views = new Map();
  const viewSettings = new Map();
  const notePrefix = 'rf.personal-reading-note.v1:';
  const button = (className, action) => el('button', {type:'button',class:className,onclick:action});
  const currentKey = view => view.active?.zotero_key;
  const titleOf = article => article.title || article.zotero_key;
  let offlineSnapshotGeneration = 0;
  async function rememberOfflineContext(view) {
    const {source} = view, owner = source.owner();
    if (!view.ready || !source.showing() || !view.active || !owner.userId || !owner.taskId || !source.token() || !crypto?.subtle) return;
    const generation = ++offlineSnapshotGeneration, token = source.token(), scope = view.scope;
    const snapshot = {taskId:owner.taskId, stage:view.stage,
      source:source.sourceId(), key:currentKey(view),
      status:view.filter.value, time:Date.now()};
    try {
      const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(token));
      if (generation !== offlineSnapshotGeneration || source.token() !== token || view.scope !== scope || !source.showing()) return;
      snapshot.tokenHash = Array.from(new Uint8Array(digest), x => x.toString(16).padStart(2,'0')).join('');
      sessionStorage.setItem('rf.offline-reading-context.v1',JSON.stringify(snapshot));
    } catch (_) { /* Storage or secure-context support unavailable: no offline context. */ }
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
    ? view.preferences[dockKey()] : wide.matches && view.stage !== 'arbitration';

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
    const owner = view.source.owner(), article = currentKey(view);
    return owner.userId && owner.taskId && article
      ? notePrefix + JSON.stringify([owner.userId, owner.username, owner.taskId, article]) : '';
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
  async function openNote(view, opener = view.note) {
    if (!view.source.showing() || noteDialog.open) return;
    const key = noteKey(view);
    if (!key) return;
    noteStatus.hidden = true;
    noteSave.disabled = false;
    noteField.readOnly = false;
    noteTitle.textContent = T('reading.note');
    noteField.setAttribute('aria-label', noteTitle.textContent);
    noteArticle.textContent = titleOf(view.active);
    const personal = window.RFScreeningPersonal;
    const ctx = personal?.identity(view);
    noteHint.textContent = T(ctx ? 'desk.privateNote' : 'reading.note_local');
    noteCancel.textContent = T('取消');
    noteSave.textContent = T('保存');
    noteField.maxLength = ctx ? 20000 : 12000;
    noteField.value = '';
    noteField.readOnly = noteSave.disabled = true;
    const edit = noteEdit = {view, key, saved:'', opener, ctx};
    noteDialog.showModal();
    try {
      const data = ctx ? await personal.read(ctx) : {note:readNote(key)};
      if (noteEdit !== edit || !noteDialog.open) return;
      edit.version = data.note_version;
      noteField.value = edit.saved = data.note;
      noteField.readOnly = noteSave.disabled = false;
      noteField.focus();
    } catch (_) {
      if (noteEdit === edit) showNoteStatus(ctx ? 'desk.personalError' : 'reading.note_unavailable');
    }
  }
  async function saveNote() {
    if (!noteEdit || noteSave.disabled || noteKey(noteEdit.view) !== noteEdit.key || !noteEdit.view.source.showing()) return false;
    const edit = noteEdit;
    const {view,key,saved,ctx} = edit;
    try {
      if (ctx) {
        noteField.readOnly = noteSave.disabled = true;
        await RFScreeningPersonal.write(ctx,'note',noteField.value,edit.version);
        if (noteEdit !== edit) return false;
        view.desk?.refreshNote();
      } else {
        const value = noteField.value.trim();
        const latest = readNote(key);
        if (latest !== saved && value !== latest) {
          showNoteStatus('reading.note_conflict');
          return false;
        }
        if (value) localStorage.setItem(key, value);
        else localStorage.removeItem(key);
      }
    } catch (error) {
      if (noteEdit === edit) {
        noteField.readOnly = noteSave.disabled = false;
        showNoteStatus(!ctx ? 'reading.note_unavailable' : error.status === 409 ? 'reading.note_conflict' : 'desk.personalError');
      }
      return false;
    }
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
    if (article.retrieval_state === 'not_retrieved') return 'not_retrieved';
    if (decision === 'include' || decision === 'exclude') return decision;
    if (article.completed || decision) return 'completed';
    return skipped?.has(article.zotero_key) ? 'skip' : 'pending';
  }

  /* A report whose full text was not retrieved has nothing to decide, so its row
     only opens the existing retrieval-status editor. The row stays in the list of
     all reports; a decision left on it earlier is shown but not counted. */
  function notRetrievedRecord(view, article, state) {
    const meta = [article.year,T(statusLabel[state]),
      article.decision ? T('reading.not_counted') : ''].filter(Boolean).join(' · ');
    const record = el('div',{class:'rf-reading-record rf-reading-record-static','data-status':state});
    record.append(el('span',{class:'rf-reading-record-title',text:titleOf(article),'data-rf-verbatim':''}),
      el('small',{class:'rf-reading-record-meta',text:meta}));
    const editable = typeof article.can_edit_retrieval === 'boolean'
      ? article.can_edit_retrieval : view.source.canEditRetrieval();
    if (editable) {
      const edit = button('btn b-out sm', event => {
        if (view.source.showing() && view.ready) RFImportCorrections.openReport(article.zotero_key,event.currentTarget);
      });
      edit.textContent = T('reading.edit_retrieval');
      record.append(edit);
    }
    return record;
  }

  function decisionMark(state, text) {
    if (!['pending','include','exclude'].includes(state)) return document.createTextNode(text);
    return el('span',{class:'rf-decision-mark','data-result':state,title:text},
      el('span',{class:'rf-decision-name',text}));
  }

  function drawList(view, followSelection = false) {
    /* A page whose states mean something else names them (the conflict page's
       own four words); every other page keeps the shared screening words. */
    const labels = view.source.statusLabels
      ? Object.assign({}, statusLabel, view.source.statusLabels) : statusLabel;
    const counts = {all:0, pending:0, skip:0, draft:0, include:0, exclude:0, not_retrieved:0, decided:0};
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
      counts[state] = (counts[state] || 0) + 1;
      if (state === 'skip' || state === 'draft') counts.pending++;
      if (!RFReadingFilters.statusMatches(view.filter.value, state)) continue;
      if (article.zotero_key === active) activeIndex = matches.length;
      matches.push(row);
    }
    /* A list the page keeps in memory: the report on show no longer meets the tag conditions (its
       tag was taken off on the card). The list says so, as the server says it of a filtered list;
       the card stays where it is. */
    if (!remote && (view.stage === 'arbitration' || view.conditions.tagsActive?.())) {
      const filtered = T('workspace.report_filtered');
      if (active && !matches.some(row => row.article.zotero_key === active)) view.notice.textContent = filtered;
      else if (view.notice.textContent === filtered) view.notice.textContent = '';
    }
    /* A page whose states can also mean "settled" (the conflict page) counts one
       option for everything of the current scope that is no longer waiting. */
    if ('decided' in counts) counts.decided = counts.all - counts.pending;
    for (const option of view.filter.options) {
      option.textContent = T(labels[option.value] ?? option.value) + (view.ready && (!remote || result) ? ' · ' + counts[option.value] : '');
    }
    const total = result?.total_scope ?? view.rows.length;
    const matched = result?.total_matched ?? matches.length;
    view.conditions.summarize(matched,total,view.ready,view.search,view.filter,labels,view.source.sourceName(),
      view.queueFailed ? 'workspace.query_failed' :
        remote && !result ? (view.queryError ? 'workspace.query_failed' : '正在载入文献队列…') : null);
    view.retry.hidden = !view.queryError || !remote || !view.open;
    if (view.clearList) view.clearList.hidden = !view.ready ||
      !(view.conditions.active() || term || view.filter.value !== 'all');
    if (!view.open) return;
    const pages = Math.max(1, Math.ceil(matched / pageSize));
    if (remote) view.page = Math.floor(start / pageSize);
    else {
      if (followSelection && activeIndex >= 0) view.page = Math.floor(activeIndex / pageSize);
      view.page = Math.min(view.page, pages - 1);
      start = view.page * pageSize;
      matches = matches.slice(start, start + pageSize);
    }
    view.catalogVisible = remote && !result ? [] : matches.filter(({state}) => state !== 'not_retrieved')
      .map(({article}) => ({key:article.zotero_key,title:titleOf(article)}));
    const rows = matches.map(({article, state}) => {
      const key = article.zotero_key;
      if (state === 'not_retrieved') return el('li', {}, notRetrievedRecord(view, article, state));
      const item = button('rf-reading-record', async () => {
        if (view.selecting) return;
        view.selecting = true;
        try {
          const opened = key === currentKey(view) || await view.source.open(key);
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
      const meta = el('small',{class:'rf-reading-record-meta'});
      if (article.year) meta.append(article.year + ' · ');
      meta.append(decisionMark(state,T(labels[state] ?? state)));
      if (article.writable === false) meta.append(' · ' + T('workspace.read_only'));
      item.append(meta);
      window.RFArticleTags?.rowTags(item,article,view.stage);
      return el('li', {}, item);
    });
    view.list.replaceChildren(...rows);
    view.empty.hidden = !!rows.length || view.retry.hidden === false;
    view.empty.textContent = T(view.queueFailed ? 'workspace.query_failed' :
      view.ready && (!remote || result) ? '无匹配记录' : '正在载入文献队列…');
    if (!view.empty.hidden && !view.queueFailed && (!view.ready || (remote && !result))) {
      globalThis.RFWait?.(view.empty, view.empty.textContent, true);
    }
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

  /* Only a page whose lists the server filters goes to the server with a search or a filter; a page
     without it keeps filtering the rows its source gave. */
  function wantsQuery(view) {
    return !!view.source.features.serverList &&
      !!(view.conditions.isOpen() || view.conditions.active() || view.search.value.trim() || view.filter.value !== 'all');
  }

  function readingListFilter(view) {
    const {source} = view;
    const body = {...view.conditions.query(view.search.value,view.filter.value),page_size:pageSize,
      source_id:source.sourceId() || null,
      order:source.shuffled() ? 'random' : 'import'};
    if (source.ranked()) {
      body.ranked_keys = view.rows.slice(0,20000).map(row=>row.article.zotero_key);
    }
    return body;
  }

  async function queryList(view, {cursor, anchor, facetOnly = false} = {}) {
    if (!view.ready || !view.source.showing() || !wantsQuery(view)) return;
    const scope = view.scope, ticket = ++view.queryTicket;
    const current = () => ticket === view.queryTicket && scope === view.source.scope() && view.source.showing();
    /* The tag conditions are checked against the task's tag groups first (a tag that is out of use
       leaves them), so the groups are read before the body is put together. */
    const pending = window.RFArticleTags?.definitionsPending?.();
    if (pending) {
      await pending;
      if (ticket !== view.queryTicket || !view.ready || !view.source.showing()) return;
    }
    const body = readingListFilter(view);
    if (cursor) body.cursor = cursor;
    if (!cursor && anchor) body.anchor_key = anchor;
    view.queryError = null;
    if (!facetOnly) {
      view.result = null;
      view.notice.textContent = '';
      drawList(view);
    }
    try {
      let result;
      try { result = await view.source.query(body); }
      catch (error) {
        /* 游标签过期的回答把代码放在 errorCode 里；只有旧的回答才把它放在 code 里。 */
        if ((error.errorCode || error.code) !== 'screening.cursor_expired' || !cursor || !current()) throw error;
        delete body.cursor;
        result = await view.source.query(body);
        if (current()) view.notice.textContent = T('workspace.results_updated');
      }
      if (!current() || !wantsQuery(view)) return;
      view.conditions.setFacets(result.facets);
      view.conditions.setTagFacets?.(window.RFArticleTags?.isOn?.() ? result.tag_facets : null);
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
    if (view.ready && view.source.showing() && wantsQuery(view)) {
      view.queryTimer = setTimeout(() => queryList(view,{anchor:currentKey(view)}),delay);
    }
  }

  /* A list the page keeps in memory works out what the server counts for a list it filters: the
     tag groups of the panel, each tag with the rows of this list that carry it. Nothing is asked. */
  function countTags(view) {
    if (view.source.features.serverList || !view.conditions.setTagFacets) return;
    const counted = window.RFArticleTags?.counted?.(view.rows.map(({article}) => article));
    if (counted) view.conditions.setTagFacets(counted);
  }

  function labelToggle(view) {
    view.toggleLabel.textContent = T('reading.list');
    const label = T(view.open ? 'reading.hide_list' : 'reading.show_list');
    view.toggle.setAttribute('aria-label', label);
    view.toggle.title = view.stage === 'arbitration' || view.desk?.active ? T('reading.list') : label;
    if (view.stage === 'arbitration' && view.toggle.nextElementSibling?.classList.contains('rf-corner-label'))
      view.toggle.nextElementSibling.textContent = view.toggle.title;
  }

  function setOpen(view, open, animate = false) {
    if (view.open === open && (animate || !view.motion)) return;
    view.open = open;
    view.toggle.setAttribute('aria-expanded', String(open));
    labelToggle(view);
    if (!open && view.panel.contains(document.activeElement)) view.toggle.focus({preventScroll:true});
    view.panel.inert = !open;
    view.progressDock?.sync();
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
    view.search.placeholder = T(view.stage === 'arbitration' ? 'desk.search' : 'reading.search');
    if (view.clearList) view.clearList.textContent = T('reading.filter_clear');
    view.search.setAttribute('aria-label',view.search.placeholder);
    view.filter.setAttribute('aria-label',T('reading.status'));
    view.prev.textContent = T('上一页');
    view.next.textContent = T('下一页');
    view.retry.textContent = T('workspace.retry_query');
    updateNotes(view);
    view.conditions.relabel();
    drawList(view);
    view.desk?.update();
  }

  async function openBatchScreening(view, allMatches = false) {
    const source = view.source;
    const base = taskApi();
    const position = workspacePositionKey(view.stage);
    const account = source.token();
    const current = () => source.showing() && source.token() === account &&
      workspacePositionKey(view.stage) === position;
    const route = base + (view.stage === 'screen' ? '/decisions' : '/stage2/decisions');
    const storageKey = 'rf.pending-screening.v1';
    const owner = source.owner();
    const scope = [owner.userId, owner.taskId, view.stage];
    const queue = window.RFPendingScreening;
    const pending = await queue.read();
    if (!current()) return;
    if (pending && JSON.stringify(scope) !== JSON.stringify(pending.scope)) {
      toast(T('请回到原工作区处理待同步判定。'),'warn');
      return;
    }
    let reports = (view.catalogVisible || []).slice();
    if (!pending && allMatches) {
      const criteria = readingListFilter(view);
      const matchPath = base + '/work-queue/' + view.stage + '/filter';
      const gathered = new Map();
      let cursor;
      do {
        const result = await api(matchPath,{method:'POST',body:{...criteria,cursor}});
        if (!current()) return;
        for (const row of result.items) {
          if (row.retrieval_state !== 'not_retrieved') gathered.set(row.key,{key:row.key,title:row.title});
        }
        cursor = result.next_cursor || undefined;
      } while (cursor);
      reports = [...gathered.values()];
    }
    const [policy, personal] = pending ? [{}, {decisions:[]}] :
      await Promise.all([api(base + '/workflow-settings'), api(route)]);
    if (!current()) return;
    const reviewed = new Map(personal.decisions.map(row => [row.zotero_key,row]));
    const title = el('h3', {id:'batchScreeningTitle',text:T('批量筛选判定')});
    const dialog = el('dialog', {class:'wf-source-dialog','aria-labelledby':title.id}, title);
    const decision = el('select', {class:'input','aria-label':T('筛选判定')},
      el('option',{value:'include',text:T('纳入')}),
      el('option',{value:'exclude',text:T('排除')}));
    const reason = el('input',{class:'input',maxlength:2000,placeholder:T('排除理由'),
      'aria-label':T('排除理由'),hidden:true});
    decision.addEventListener('change',()=>{reason.hidden = decision.value !== 'exclude';});
    const visible = pending ? pending.items.map(item=>({key:item.body.zotero_key})) : reports;
    const rows = visible.map(report => {
      const input = el('input',{type:'checkbox'});
      const receipt = el('span',{class:'hint'});
      const label = el('label',{},input,document.createTextNode(report.title || report.key));
      label.style.overflowWrap = 'anywhere';
      const previous = reviewed.get(report.key);
      const line = el('div',{},label,receipt);
      if (previous) {
        line.hidden = true;
        input.disabled = true;
        const prior = [T('已有判定'),T({include:'纳入',exclude:'排除',maybe:'待定'}[previous.decision] ||
          previous.decision),previous.exclusion_reason].filter(Boolean).join(' · ');
        receipt.textContent = prior;
      }
      receipt.setAttribute('data-rf-verbatim','');
      dialog.append(line);
      return {report,input,receipt,previous,line};
    });
    const unreviewed = rows.filter(row=>!row.previous);
    if (allMatches && unreviewed.length) {
      const checkAll = el('input',{type:'checkbox'});
      const label = el('label',{},checkAll,document.createTextNode(T('选择全部 {0} 条未判定文献',unreviewed.length)));
      checkAll.addEventListener('change',()=>{unreviewed.forEach(row=>{row.input.checked = checkAll.checked;});});
      unreviewed.forEach(row=>row.input.addEventListener('change',()=>{
        const count = unreviewed.filter(item=>item.input.checked).length;
        checkAll.checked = count === unreviewed.length;
        checkAll.indeterminate = count > 0 && count < unreviewed.length;
      }));
      title.after(label);
    }
    if (rows.some(row=>row.previous)) {
      const showReviewed = el('input',{type:'checkbox'});
      title.after(el('label',{},showReviewed,document.createTextNode(T('显示已有判定，可逐条选择覆盖'))));
      showReviewed.addEventListener('change',()=>{
        for (const row of rows.filter(item=>item.previous)) {
          row.line.hidden = row.input.disabled = !showReviewed.checked;
          if (row.input.disabled) row.input.checked = false;
        }
      });
    }
    const status = el('p',{role:'status'});
    const close = el('button',{type:'button',class:'btn b-out',text:T('关闭')});
    const save = el('button',{type:'button',class:'btn b-out',text:T('预览待提交判定')});
    const undo = el('button',{type:'button',class:'btn b-out',text:T('撤销本批已保存判定'),hidden:true});
    const undoEntries = [];
    /* 这一次对话框里存上了的判定：关对话框时就地记到页面上（batchDecisionApply），不再整页重载。 */
    const staged = [];
    undo.addEventListener('click',async()=>{
      undo.disabled = close.disabled = true;
      let count = 0;
      try {
        while (undoEntries.length && current()) {
          const entry = undoEntries.at(-1);
          await api(base + '/undo/' + view.stage,{method:'POST',requestId:entry.requestId,
            body:{entry_id:entry.id,expected_policy_version:entry.version}});
          entry.receipt.textContent = T('已撤销');
          undoEntries.pop();
          const at = staged.findIndex(one=>one.key === entry.key);
          if (at >= 0) staged.splice(at,1);
          count++;
        }
        status.textContent = T('已撤销 {0} 条判定。',count);
      } catch (error) {
        status.textContent = T('已撤销 {0} 条判定。',count) + ' ' + error.message;
      } finally {
        undo.hidden = !undoEntries.length;
        undo.disabled = close.disabled = false;
      }
    });
    save.disabled = !rows.length;
    if (!rows.length) status.textContent = T('当前列表没有可批量判定的文献。');
    dialog.append(decision,reason,status,save,undo,close);
    if (!pending && !allMatches) {
      const previewAll = el('button',{type:'button',class:'btn b-out',text:T('预览全部匹配文献')});
      previewAll.addEventListener('click',async()=>{
        dialog.close();
        try { await openBatchScreening(view,true); }
        catch (error) { if (current()) toast(error.message,'warn'); }
      });
      close.before(previewAll);
      dialog.addEventListener('screening-preview-ready',()=>{previewAll.disabled = true;});
    }
    if (pending) {
      decision.hidden = true;
      save.textContent = T('重试待同步判定');
      rows.forEach(row=>{row.input.checked = row.input.disabled = true;});
      const discard = el('button',{type:'button',class:'btn b-out',text:T('丢弃待同步判定')});
      discard.addEventListener('click',async()=>{
        try {
          if (await queue.compareAndSwap(pending,null)) dialog.close();
          else status.textContent = T('待同步判定已变化，请关闭后重新打开。');
        } catch (error) { status.textContent = error.message; }
      });
      close.before(discard);
      save.addEventListener('click',()=>{discard.disabled = true;});
    }
    dialog.addEventListener('close',()=>dialog.remove(),{once:true});
    dialog.addEventListener('cancel',event=>{if(close.disabled) event.preventDefault();});
    close.addEventListener('click',()=>dialog.close());
    let prepared = null;
    /* 最后一个回话里的进度：关对话框时进度条照它更新。 */
    let progress = null;
    dialog.addEventListener('close',()=>{
      if (staged.length && current()) batchDecisionApply(view.stage,staged,progress);
    });
    const submit = async () => {
      if (!current()) return;
      const selected = prepared?.selected || rows.filter(row=>row.input.checked);
      if (!selected.length || (decision.value === 'exclude' && !reason.value.trim())) {
        status.textContent = T('请选择文献，排除时填写理由。');
        return;
      }
      if (!pending && !prepared) {
        const nextDecision = decision.value;
        const explanation = nextDecision === 'exclude' ? reason.value.trim() : '';
        const sourceId = view.source.sourceId() || null;
        const items = [];
        const oldStates = [];
        save.disabled = true;
        try {
          for (let start = 0; start < selected.length; start += 50) {
            const group = selected.slice(start,start + 50);
            const preview = await api(base + '/batch-decision-preview',{method:'POST',
              body:{stage:view.stage,source_id:sourceId,keys:group.map(row=>row.report.key)}});
            if (!current() || !dialog.open) return;
            const byKey = new Map(preview.items.map(item=>[item.zotero_key,item]));
            for (const row of group) {
              const item = byKey.get(row.report.key);
              if (!item?.preview_token || preview.policy_version !== policy.version ||
                  Boolean(row.previous) !== Boolean(item.decision)) {
                throw new Error(T('判定或筛选策略已变化，请刷新后重新预览。'));
              }
              oldStates.push(item);
              items.push({requestId:crypto.randomUUID(),body:{
                zotero_key:row.report.key,decision:nextDecision,reason:explanation,notes:item.notes || '',
                preview_token:item.preview_token,expected_policy_version:preview.policy_version
              }});
            }
          }
          for (const [index,row] of selected.entries()) {
            const old = oldStates[index];
            const label = value => T({include:'纳入',exclude:'排除',maybe:'待定'}[value] || '未判定');
            row.receipt.textContent = [label(old.decision),old.reason,'→',label(nextDecision),explanation]
              .filter(Boolean).join(' ');
          }
          prepared = {selected,items};
          rows.filter(row=>!row.input.checked).forEach(row=>{row.line.hidden = true;});
          dialog.querySelectorAll('input,select').forEach(input=>{input.disabled = true;});
          dialog.dispatchEvent(new Event('screening-preview-ready'));
          save.textContent = T('确认提交判定');
          status.textContent = T('请核对这 {0} 条判定变更后确认。',items.length);
        } catch (error) { status.textContent = error.message; }
        finally { save.disabled = false; }
        return;
      }
      const items = pending?.items || prepared.items;
      const remaining = [...items];
      let stored = pending;
      const remember = async () => {
        const next = remaining.length ? {scope,items:[...remaining]} : null;
        if (!current() || !await queue.compareAndSwap(stored,next)) return false;
        stored = next;
        return true;
      };
      try {
        if (!await remember()) {
          status.textContent = T('待同步判定已变化，请关闭后重新打开。');
          return;
        }
      }
      catch (_) {
        status.textContent = T('无法在此浏览器保存待同步判定。');
        return;
      }
      save.disabled = close.disabled = reason.disabled = decision.disabled = true;
      dialog.querySelectorAll('input[type="checkbox"]').forEach(input=>{input.disabled = true;});
      let saved = 0;
      const rowOf = item => selected[items.indexOf(item)];
      /* 被拒的那一条：服务器把单条接口被拒时的状态码和回答原样带回来了。交给 apiRequest 按单条接口
         被拒时同一个办法变成提示，这一行显示的就是逐条发时那句话。 */
      const refusal = async result => {
        try { await apiRequest(route,{method:'POST',answered:{status:result.status,body:result.error}}); }
        catch (error) { return error.message; }
        return '';
      };
      if (decisionBatchSubmit) {
        /* 服务器说可以一次提交：50 条一组，一组一个请求。一组没发成（断网，或者整个请求被拒）：组里
           每一行的说法和逐条发时一样，都留在本机等同步；发成了：逐条照回答更新这一行、撤销和待同步清单。 */
        for (let start = 0; start < items.length; start += 50) {
          const group = items.slice(start,start + 50);
          if (!current()) {
            group.forEach(item=>{rowOf(item).receipt.textContent = T('任务已切换，未提交。');});
            continue;
          }
          let answer;
          try {
            answer = await api(route + '/batch',{method:'POST',
              body:{items:group.map(item=>({request_id:item.requestId,body:item.body}))}});
          } catch (error) {
            group.forEach(item=>{
              rowOf(item).receipt.textContent = error.status === 0 ? T('结果未知，判定仍在本机等待同步。') : error.message;
            });
            continue;
          }
          const answered = new Map(answer.results.map(result=>[result.request_id,result]));
          for (const item of group) {
            const result = answered.get(item.requestId);
            if (result?.saved) {
              const row = rowOf(item);
              if (result.undo_entry_id != null) undoEntries.push({id:result.undo_entry_id,
                version:item.body.expected_policy_version,requestId:crypto.randomUUID(),receipt:row.receipt,key:item.body.zotero_key});
              row.receipt.textContent = T('已保存');
              staged.push({key:item.body.zotero_key,body:item.body});
              saved++;
              remaining.splice(remaining.indexOf(item),1);
            } else {
              rowOf(item).receipt.textContent = result ? await refusal(result) : T('结果未知，判定仍在本机等待同步。');
            }
          }
          progress = answer.progress;
          try { if (!await remember()) break; }
          catch (error) { rowOf(group.at(-1)).receipt.textContent = error.message; break; }
        }
      } else {
        /* 服务器不支持，或者开关关着：照原来逐条发。 */
        for (const [index, row] of selected.entries()) {
          if (!current()) {
            row.receipt.textContent = T('任务已切换，未提交。');
            continue;
          }
          try {
            const item = items[index];
            const result = await api(route,{method:'POST',...item});
            if (result.undo_entry_id != null) undoEntries.push({id:result.undo_entry_id,
              version:item.body.expected_policy_version,requestId:crypto.randomUUID(),receipt:row.receipt,key:item.body.zotero_key});
            row.receipt.textContent = T('已保存');
            staged.push({key:item.body.zotero_key,body:item.body});
            progress = result.progress;
            saved++;
            remaining.splice(remaining.indexOf(item),1);
            if (!await remember()) break;
          } catch (error) {
            row.receipt.textContent = error.status === 0 ? T('结果未知，判定仍在本机等待同步。') : error.message;
          }
        }
      }
      close.disabled = false;
      undo.hidden = !undoEntries.length;
      status.textContent = T('已保存 {0} / {1} 条判定。',saved,selected.length);
    };
    save.addEventListener('click',async()=>{
      if (navigator.locks) {
        await navigator.locks.request(storageKey,{ifAvailable:true},async lock=>{
          if (lock) await submit();
          else status.textContent = T('另一个标签页正在同步判定。');
        });
      } else await submit();
    });
    document.body.append(dialog);
    dialog.showModal();
  }

  // One live position field per queue. The compact disclosure only mirrors its counts.
  function makeProgressDock(view) {
    const count = el('span');
    const mine = el('span',{class:'sd-mini-track','aria-hidden':'true'});
    const team = el('span',{class:'sd-mini-team','aria-hidden':'true',hidden:''});
    const trigger = el('summary',{},count,mine,team);
    const compact = el('details',{class:'sd-compact-progress'},trigger);
    let panel, jump, fallback;
    function close() {
      if (!compact.open) return;
      compact.open = false;
      trigger.focus({preventScroll:true});
    }
    compact.addEventListener('toggle', () => {
      if (compact.open && jump && !jump.disabled) {
        jump.focus({preventScroll:true});
        jump.select();
      }
    });
    compact.addEventListener('keydown', event => {
      if (event.key === 'Escape' && compact.open) {
        event.preventDefault();
        event.stopPropagation();
        close();
      }
    });
    document.addEventListener('pointerdown',event=>{
      if (compact.open && !compact.contains(event.target)) compact.open = false;
    });
    compact.addEventListener('focusout',event=>{
      if (event.relatedTarget && !compact.contains(event.relatedTarget)) compact.open = false;
    });
    function sync() {
      if (!panel) return;
      compact.hidden = !wide.matches || view.open;
      if (!compact.hidden) {
        if (panel.parentNode !== compact) compact.append(panel);
        return;
      }
      compact.open = false;
      if (!wide.matches && fallback) fallback.prepend(panel);
      else if (panel.parentNode !== view.panel) view.panel.querySelector('header').after(panel);
    }
    function detach() {
      compact.open = false;
      compact.remove();
      panel?.remove();
      panel = jump = fallback = null;
    }
    function attach(root, nav, mobile) {
      panel = root;
      jump = root.querySelector('input');
      fallback = mobile;
      nav.append(compact);
      sync();
    }
    function update(done,total,deferred,group) {
      if (!panel) return;
      const stats = panel.querySelector('.arb-stats');
      const label = stats.querySelector('strong').textContent;
      if (count.textContent !== label) count.textContent = label;
      const hint = [...stats.children,panel.querySelector('.arb-jump button')]
        .filter(n=>n && !n.hidden && n.textContent).map(n=>n.textContent).join(' · ');
      trigger.title = hint;
      trigger.setAttribute('aria-label',hint);
      team.hidden = !group;
      if (group) compact.style.setProperty('--sd-team-done',100 * group.completed / (group.total || 1) + '%');
      compact.classList.toggle('has-queue',total > 0);
      for (const bar of [panel,compact]) {
        bar.style.setProperty('--sd-done',100 * done / (total || 1) + '%');
        bar.style.setProperty('--sd-skip',100 * deferred / (total || 1) + '%');
      }
    }
    return {attach,detach,update,sync,close};
  }

  function mount(source, toggleId) {
    const {stage} = source;
    const page = document.querySelector('section[data-p="' + stage + '"]');
    const workspace = page.querySelector('.rf-reading-workspace');
    const view = {stage, source, page:0, ready:false, rows:[], queryTicket:0, toggle:$('#'+toggleId)};
    const reset = (delay=0) => {
      view.page = 0; view.resetScroll = true;
      refreshList(view,{delay,follow:false});
      saveView(view,{search:view.search.value,status:view.filter.value,conditions:view.conditions.selection()});
      rememberOfflineContext(view);
    };
    view.search = el('input', {type:'search',class:'input',maxlength:240});
    view.search.addEventListener('input', () => reset(250));
    const searchField = stage==='screen'
      ? el('label',{class:'rf-reading-search-field'},view.search,icon('M15.5 15.5 21 21M17 10.5a6.5 6.5 0 1 1-13 0 6.5 6.5 0 0 1 13 0z'))
      : view.search;
    /* The states the list can be narrowed to are the page's own when it names
       them (the conflict page narrows to all / to adjudicate / decided). */
    view.filter = el('select', {class:'input'},
      ...(source.statusOptions || (stage==='fulltext' ? ['all','pending','skip','include','exclude','not_retrieved']
        : ['all','pending','skip','include','exclude'])).map(value => el('option',{value})));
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
    /* The tools of the list are the ones this page has; a page without one gets no button for it. */
    const batch = source.features.batch ? button('btn b-out sm', async () => {
      batch.disabled = true;
      try { await openBatchScreening(view); }
      catch (error) { toast(error.message,'warn'); }
      finally { batch.disabled = false; }
    }) : null;
    if (batch) batch.textContent = T('批量筛选判定');
    const offline = source.features.offlinePack ? button('btn b-out sm',async()=>{
      offline.disabled = true;
      try { await window.RFOfflineReading.save(view.stage); }
      catch (error) { toast(error.message,'warn'); }
      finally { offline.disabled = false; }
    }) : null;
    if (offline) offline.textContent = T('保存离线阅读包');
    view.toggleLabel=el('span',{class:'rf-reading-toggle-label'});
    view.toggle.append(icon(stage === 'arbitration' ? 'M3 5h1M3 12h1M3 19h1M9 5h12M9 12h12M9 19h12'
      : 'M3 5h18v14H3zM9 5v14'), view.toggleLabel);
    const panelBody=el('div',{class:'rf-reading-list-body'},
      el('div',{class:'rf-reading-filters'},searchField,view.filter),view.notice,view.retry,view.empty,view.list,view.pager);
    view.panel=el('aside',{id:'rf-reading-list-'+stage,class:'rf-reading-list'},
      el('header',{class:'rf-reading-panel-head rf-reading-panel-actions'},view.panelTitle,batch,offline),panelBody);
    if (stage === 'arbitration') {
      const close = button('btn b-out sm', () => view.toggle.click());
      close.textContent = '×';
      close.setAttribute('aria-label', T('关闭'));
      view.panel.querySelector('header').append(close);
      view.clearList = button('btn b-out sm arb-clear-list', () => {
        document.getElementById('rf-reading-conditions-arbitration')?.querySelector('.rf-reading-clear-filters')?.click();
        view.search.focus({preventScroll:true});
      });
      panelBody.append(view.clearList);
    }
    view.dock=el('div',{class:'rf-reading-dock'},view.panel);
    workspace.prepend(view.dock);
    view.toggle.setAttribute('aria-controls',view.panel.id);
    view.toggle.hidden=false;
    view.toggle.addEventListener('click',()=>{
      if (stage === 'arbitration' && !wide.matches && !view.open) view.conditions.close();
      setOpen(view,!view.open,stage !== 'arbitration' && !view.desk?.active);
      saveView(view,{[dockKey()]:view.open});
    });
    view.conditions=RFReadingFilters.mount({stage, workspace, change:()=>reset(),
      facetFields:source.facetFields, glyph:icon('M3 4h18l-7 8v6l-4 2v-8z'),
      reveal:()=>{if (stage !== 'arbitration' || wide.matches) setOpen(view,true);},
      showList:()=>{
        setOpen(view,true);
        view.search.focus({preventScroll:true});
      },
      // Closing with no active filters switches back to the local queue.
      // A pending facet request will be ignored and cannot repaint this list.
      closed:()=>{
        if (view.desk?.active && !wantsQuery(view)) drawList(view,true);
      },
      opened:()=>{
        if (stage === 'arbitration' && !wide.matches) setOpen(view,false);
        refreshList(view);
      }, searchFacet:()=>queryList(view,{facetOnly:true})});
    view.note=button('btn b-out sm rf-note-trigger',()=>openNote(view));
    view.noteLabel=el('span',{class:'rf-note-label'});
    view.note.append(icon('M5 3h11l3 3v15H5zM16 3v4h3M8 11h8m-8 4h5'),view.noteLabel);
    if (stage==='fulltext') page.querySelector('.ft-decide>.row').append(view.note);
    views.set(stage, view);
    view.progressDock = makeProgressDock(view);
    relabel(view);
    setOpen(view, wide.matches && stage !== 'arbitration');
  }

  function sync(stage, queuePhase) {
    const view = views.get(stage);
    if (!view) return;
    const {source} = view;
    const scope = source.scope();
    const oldKey = currentKey(view);
    const scopeChanged = view.scope !== scope;
    if (scopeChanged) {
      view.scope = scope;
      view.preferences = savedView(scope);
      view.page = 0;
      view.filter.value = (source.statusOptions?.includes(view.preferences.status) ??
        Object.hasOwn(statusLabel,view.preferences.status)) && view.preferences.status!=='completed'
        ? view.preferences.status : 'all';
      view.search.value = typeof view.preferences.search==='string' ? view.preferences.search.slice(0,240) : '';
    }
    const wasReady = view.ready;
    view.ready = source.ready();
    if (view.ready || scopeChanged || queuePhase) view.queueFailed = !view.ready && queuePhase === 'failed';
    view.active = source.current();
    view.rows = source.items().map(({article,state}) => ({article, ...RFReadingFilters.metadata(article), state}));
    /* A page whose lists the server filters gets its facet values from the
       server; a page that keeps its rows in memory hands them over here so the
       panel can count its groups from what the source gave. */
    if (scopeChanged || !source.features.serverList)
      view.conditions.setRows(source.features.serverList ? [] : view.rows, scope, view.preferences?.conditions);
    /* A list the page keeps in memory reads the tags of all its rows at once (the reader's own):
       the rows show them, and the tag groups of the panel count them. */
    if (!source.features.serverList) window.RFArticleTags?.listTags?.(view.stage, view.rows.map(({article}) => article));
    if (scopeChanged) {
      const switchingStage = view.stage === 'arbitration' && wasReady && source.showing();
      const keepList = switchingStage && view.open && view.preferences?.[dockKey()] == null;
      setOpen(view, keepList || preferredDock(view));
    }
    if (source.showing() && currentKey(view) && currentKey(view)!==view.preferences?.key) {
      saveView(view,{key:currentKey(view)});
    }
    rememberOfflineContext(view);
    if (noteDialog.open && noteEdit?.view === view && noteEdit.key !== noteKey(view)) noteDialog.close();
    updateNotes(view);
    const signature = JSON.stringify([source.ranked() ? 'ai' : '', source.order(),
      view.rows.map(({article,state})=>[article.zotero_key,state,article.completed])]);
    const changed = scopeChanged || wasReady !== view.ready || view.queueSignature !== signature;
    view.queueSignature = signature;
    if (changed) refreshList(view);
    else drawList(view,oldKey!==currentKey(view));
    view.desk?.update();
  }

  /* ---- What a page gives the workspace: a source ----
     The workspace asks one object per page and reads nothing else of the page. What it asks:
       stage         the name of the page; it also names its section (section[data-p]) and its filter controls
       showing()     is this the page on screen
       ready()       has the page loaded the reports of the open task
       items()       [{article, state}] every row of the list, in order; empty until ready. "article" carries
                     zotero_key, title, year, authors, journal, doi and item_type (what the search and the
                     filters read), and on the screening pages completed, writable, decision, retrieval_state
                     and can_edit_retrieval. "state" is pending, skip, include, exclude, completed or not_retrieved
       current()     the report on show (undefined when there is none); its row is the one marked as current
       owner()       {userId, username, taskId}: the account that is signed in and the open task. The personal
                     note, the remembered position and decisions waiting for a sync belong to them
       token()       the sign-in token; the offline context belongs to it
       scope()       a key for the remembered settings of the list and for the last position; '' remembers nothing
       sourceId()    the id of the source (library) whose reports the page shows, '' for all of them
       sourceName()  its name as the page shows it, '' for all of them
       order()       'import', 'ai' or 'random': the order the queue controls of the page hold
       ranked()      the list is in the order of the ranking model right now
       shuffled()    the list is in a shuffled order
       open(key)     what clicking a row does; resolves to whether the report was opened
       query(body)   the server's answer to a filtered list (the body is the list filter); asked for only when
                     features.serverList
       canEditRetrieval()  may the reader change whether the full text of a report was retrieved
       statusLabels  optional: the words the rows and the status options show for the states
                     (pending, include, exclude, completed, ...), for a page whose states
                     mean something else; a page without it gets the shared screening words
       statusOptions optional: the values the status narrowing holds (a page whose states
                     mean something else offers its own three); a page without it keeps
                     the shared screening states
       facetFields   optional: the extra condition groups the page works out from its own
                     rows (a page without a server list); the groups stay out of sight
                     while no row carries a value for them
       features      {batch, offlinePack, serverList}: what the page has: batch decisions, offline reading
                     packs, lists filtered by the server. A page without one gets no button for it
     The source of the screening pages is at the end of this file. */

  /* The views on screen: those whose page is showing. */
  const shownViews = () => [...views.values()].filter(view => view.source.showing());
  // Reuse the active reader's quote action, including its scope and length checks.
  document.addEventListener('keydown', event => {
    if (event.key?.toLowerCase() !== 'q' || event.defaultPrevented || event.repeat ||
        event.ctrlKey || event.metaKey || event.altKey || event.shiftKey || event.isComposing ||
        event.keyCode === 229 || event.target.isContentEditable ||
        event.target.closest?.('input,textarea,select,[role="textbox"],dialog') ||
        window.RFModalActive?.() || document.querySelector('dialog[open]')) return;
    const selection = window.getSelection();
    if (!selection?.rangeCount || selection.isCollapsed || !selection.toString().trim()) return;
    const range = selection.getRangeAt(0);
    const start = range.startContainer;
    const source = (start.nodeType === 1 ? start : start.parentElement)?.closest(
      '.sd-paper .absbox,#pdfWrap:not([hidden]) #pdfViewerEl,#rf-arbitration-abstract,.rf-arbitration-pdf .pdfViewer');
    if (!source?.getClientRects().length || !source.contains(range.endContainer)) return;
    const active = source.closest('section.page.on');
    const action = active?.querySelector('.arb-quote:enabled');
    if (!action || active.querySelector('#scrBody[aria-busy=true],#rf-arbitration-card[aria-busy=true]')) return;
    event.preventDefault();
    action.click();
  });

  // Keep the native menu and its selected option available to keyboard and screen-reader users.
  function fontMenu(select) {
    return el('span',{class:'sd-font'},el('span',{'aria-hidden':'true',text:T('desk.font')}),select);
  }

  window.RFReadingWorkspace={sync, mount, decisionMark, fontMenu,
    progressDock(stage) { return views.get(stage)?.progressDock; },
    attachScreeningDesk(create) {
      for (const stage of ['screen','fulltext']) {
        const view = views.get(stage);
        if (view && !view.desk) view.desk = create(view);
      }
    },
    async offlineContext() {
      try {
        if (window.opener) return null;
        const source=views.get('screen')?.source, token=source?.token(), saved=JSON.parse(sessionStorage.getItem('rf.offline-reading-context.v1') || 'null');
        if (!token || !saved || !crypto?.subtle) return null;
        const digest=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(token));
        const hash=Array.from(new Uint8Array(digest),x=>x.toString(16).padStart(2,'0')).join('');
        return token===source.token() && hash===saved.tokenHash ? saved : null;
      } catch (_) { return null; }
    },
    lastPosition(stage){const view=views.get(stage);const key=savedView(view ? view.source.scope() : '').key;return typeof key==='string'?key:null;},
    searchFor(stage, term) {
      const view = views.get(stage);
      if (!view?.ready || !view.source.showing()) return false;
      view.search.value = term;
      setOpen(view, true);
      view.search.dispatchEvent(new Event('input'));
      view.search.focus();
      return true;
    },
    openNote(stage,opener){const view=views.get(stage);if(view)openNote(view,opener);},
    /* The filter panel of a page, opened (the picked tags of a card's title line lead here). */
    closeFilters(stage) { views.get(stage)?.conditions.close(); },
    openFilters(stage){
      const view=views.get(stage);
      if(!view?.ready)return false;
      if (stage !== 'arbitration') setOpen(view,true);
      view.conditions.open?.();
      return true;
    },
    /* The same reader owns one set of marks across stages. Keep inactive lists in sync too.
       Quick search includes tag names and an open panel shows counts even without a selection. */
    tagsChanged(stage,key,tags){
      for (const view of views.values()) {
        if (view.scope !== view.source.scope()) continue;
        for (const {article} of view.rows) if (article.zotero_key===key) article.articleTags=tags;
        if (!view.ready || !view.source.showing()) continue;
        if (!wantsQuery(view)) {
          if (!view.source.features.serverList) countTags(view);
          drawList(view);
        } else if (!view.result || view.conditions.tagsActive?.() || view.conditions.isOpen() || view.search.value.trim()) {
          queryList(view,{anchor:stage === view.stage ? key : currentKey(view)});
        } else {
          for (const row of view.result.items) if (row.key===key) row.tags=tags;
          drawList(view);
        }
      }
    },
    /* The tag groups of the task changed (they are managed on a page of their own): a list the
       server filters asks again, so the counts of the tags follow; a list kept in memory counts
       its rows again. */
    tagsRedefined(stage){
      const view=views.get(stage);
      if (!view?.ready) return;
      if (view.source.features.serverList) {
        for (const {article} of view.rows) delete article.articleTags;
      }
      if (!view.source.showing()) return;
      if (wantsQuery(view)) queryList(view,{anchor:currentKey(view)});
      else {
        if (!view.source.features.serverList) countTags(view);
        drawList(view);
      }
    },
    /* The tags of the rows of a list the page keeps in memory were read: the rows show them, and
       the tag groups of the panel count them. */
    tagsListed(stage){
      const view=views.get(stage);
      if(view?.ready && view.source.showing() && !view.source.features.serverList) { countTags(view); drawList(view); }
    },
    /* 画下一篇卡片的那一会儿，页面把卡片上的按钮全置灰（renderScreen）。笔记按钮是同一个元素每张卡接着用的，
       新卡片画好了要把它恢复成能点的：不然从第二张卡起它一直是灰的。 */
    mountScreenNote(row){
      if(!row)return;
      const note=views.get('screen').note;
      note.disabled=false;
      row.append(note);
    }
  };
  wide.addEventListener('change', () => {
    for (const view of views.values()) {
      setOpen(view, preferredDock(view));
      view.progressDock.sync();
    }
  });
  reducedMotion.addEventListener('change', () => { for (const view of views.values()) setOpen(view, view.open); });
  document.addEventListener('reviewflow:language-changed', () => { for (const view of views.values()) relabel(view); });
  document.addEventListener('reviewflow:task-context-changed', () => { for (const view of views.values()) sync(view.stage); });
  document.addEventListener('reviewflow:workspace-changed', () => {
    for (const view of shownViews()) refreshList(view);
  });
  for (const event of ['reviewflow:workflow-changed','reviewflow:correction-committed','reviewflow:import-completed']) {
    document.addEventListener(event, () => {
      for (const view of shownViews()) refreshList(view,{delay:80});
    });
  }
  addEventListener('storage', event => {
    for (const view of views.values()) if (event.key === null || event.key === noteKey(view)) updateNotes(view);
  });

  /* ---- The screening pages: their source, and where the workspace is mounted on them.
     Everything in this file that reads the page's own variables is here. ---- */
  function queueSource(stage) {
    const screen = stage === 'screen';
    const ready = () => {
      const taskId = S.task?.task_id;
      return !!taskId && (screen ? S.screenLoadedTask : S.fulltextLoadedTask) === taskId;
    };
    const articles = () => {
      if (!ready()) return [];
      const queue = screen ? S.articles : S.ftQueue;
      // The list of all reports also shows the full-text reports that were not
      // retrieved, after the queue; they are never the active report.
      return !screen && S.ftNotRetrieved?.length ? queue.concat(S.ftNotRetrieved) : queue;
    };
    return {
      stage,
      features: {batch:true, offlinePack:true, serverList:true},
      showing: () => S.page === stage,
      ready,
      items() {
        const skipped = screen ? S.screenSkippedKeys : S.ftSkippedKeys;
        return articles().map(article => ({article,
          state: itemStatus(article, screen ? S.decisions[article.zotero_key]?.decision : S.ftDec[article.zotero_key], skipped)}));
      },
      current() {
        if (!ready()) return undefined;
        const queue = screen ? S.articles : S.ftQueue;
        return queue[screen ? S.scrIdx : S.ftIdx];
      },
      owner: () => ({userId:S.user?.user_id, username:S.user?.username, taskId:S.task?.task_id}),
      token: () => AUTH_TOKEN,
      scope: () => S.user?.user_id && S.task?.task_id ? 'rf.reading-view.v1:' +
        JSON.stringify([S.user.user_id,S.task.task_id,S.screener,stage,WorkflowControls.selectedSource(stage)]) : '',
      sourceId: () => WorkflowControls.selectedSource(stage),
      sourceName: () => WorkflowControls.selectedSource(stage)
        ? document.getElementById('wf-' + stage + '-source')?.selectedOptions[0]?.textContent : '',
      order: () => WorkflowControls.order(),
      ranked: () => screen && S.al.mode === 'ai',
      shuffled: () => screen && WorkflowControls.order() === 'random',
      canEditRetrieval: () => S.ftCanEditRetrieval,
      open: key => openReadingArticle(stage, key),
      query: body => apiRequest(taskApi() + '/work-queue/' + stage + '/filter',{method:'POST',body}),
    };
  }
  mount(queueSource('screen'),'screenQueueToggle');
  mount(queueSource('fulltext'),'ftQueueToggle');
})();
