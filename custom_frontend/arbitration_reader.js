/* Conflict adjudication reader shared by online and uploaded decisions. */
(function () {
  'use strict';

  const launch = document.getElementById('mergeSession');
  const page = document.getElementById('rf-arbitration-reader');
  const heading = document.getElementById('rf-arbitration-title');
  const body = document.getElementById('rf-arbitration-body');
  const footer = document.getElementById('rf-arbitration-footer');
  const mergeStage = document.getElementById('mergeStage');
  if (!launch || !page || !heading || !body || !footer || !mergeStage) return;
  const toolbar = el('div', {class:'arb-toolbar', hidden:''});
  const parking = document.getElementById('rf-arbitration-top');
  const criteria = page.querySelector('.rf-criteria-panel');
  // The static disclosure belongs to the introductory view. Each paper has its own status.
  const controls = ['arbitrationQueueToggle','arbitrationConditionsToggle'].map(id => document.getElementById(id));
  const workspace = page.querySelector('.rf-reading-workspace');
  (workspace || body).before(toolbar);

  function parkControls() {
    if (!parking) return;
    const filters = document.getElementById('rf-reading-conditions-arbitration');
    for (const control of [...controls, filters]) if (control) parking.append(control);
  }

  const node = (tag, source, attrs = {}, ...children) =>
    el(tag, {...attrs, text: source == null ? null : T(source)}, children);
  const literal = (tag, value, attrs = {}) =>
    el(tag, {...attrs, 'data-rf-verbatim':'', text:String(value ?? '')});
  const button = (source, onclick, disabled = false, primary = false) =>
    node('button', source, {
      type:'button', class:'btn ' + (primary ? 'b-inc' : 'b-out'),
      disabled: disabled ? '' : null, onclick
    });

  let view = null;
  let wasAvailable = false;
  const hub = window.RFArbitrationHub;
  const taskKind = () => window.WorkflowControls?.settings()?.task_kind;
  const canEnter = () => hub?.enabled() ? !!S.task && !!S.user : runtimeMode === 'server' && !!S.task && !!S.user
    && (taskKind() == null || taskKind() === 'team');
  const available = () => canEnter() && (hub?.enabled() ? hub.visible() : taskKind() === 'team');
  const isCurrent = session => view === session && S.page === 'arbitration' && (session.hub ? canEnter() : available())
    && session.taskId === S.task?.task_id && session.userId === S.user?.user_id;
  const paramsFor = (stage, key) => new URLSearchParams(
    key ? {stage, zotero_key:key} : {stage});
  const currentItem = session => session.data?.items.find(item => item.zotero_key === session.key);
  const errorText = error => RFServerMessage(error.messageKey, error.params) || error.message;
  /* 归档被拒、重新载入后才能继续的情况：还有冲突未裁决、裁决期间票面变了、
     条目已被别的裁决员生效。 */
  const RELOAD_ON_FINISH = new Set(['arbitration_session_incomplete',
    'arbitration_votes_changed', 'arbitration_item_finalized']);
  /* 流程设置里筛选阶段的显示名（服务器拒绝里给的是阶段 id）。 */
  const STAGE_LABEL = {screen:'文献初筛', fulltext:'文献复筛', coding:'数据提取与编码'};
  /* 筛选没全部暂停的拒绝：新服务器带结构化说明（error_code + params），
     老服务器只有一句原来的话（409、没有 error_code）。两种都按引导显示，不当报错。 */
  const isPauseRefusal = error => error.errorCode === 'arbitration_screening_not_paused' ||
    (error.status === 409 && !error.errorCode);
  /* 已生效的标记只在打开与归档的返回值里带；单条裁决的返回值不带，沿用上一次的。
     settled 为真：这份回答不是这一页自己写出来的（重新打开、回头问）。里面新
     出现的「已生效」有两种来路——自己归档过、一直在等的那几条这回签上了；别的
     只能是另一位裁决员让它生效的。后一种记下来，列表里那一行换一句话。
     回来的是这样记下的条数。 */
  const rememberFinalized = (session, data, settled = false) => {
    if (!data.workflow) return 0;
    const before = session.finalized;
    const waiting = new Set(Object.keys(session.data?.workflow?.pending || {}));
    let marked = 0;
    if (settled && before) {
      if (!session.byPeer) session.byPeer = new Set();
      for (const item of data.items) {
        if (item.finalized === true && !before.has(item.zotero_key) && !waiting.has(item.zotero_key)) {
          session.byPeer.add(item.zotero_key);
          marked += 1;
        }
      }
    }
    session.finalized = new Set(data.items.filter(item => item.finalized).map(item => item.zotero_key));
    return marked;
  };
  const isFinalized = (session, item) =>
    item.finalized === true || !!session.finalized?.has(item.zotero_key);
  const decisionLabel = decision => T(DEC_LABEL[decision] || '未决');
  window.RFArbitrationReader = {
    available,
    canEnter,
    /* 回头问一次（页面开着时看出了变化、回到标签页，走的都是它）。 */
    refresh() { return view ? refresh(view) : Promise.resolve(false); },
    /* 看一眼团队进度：变了才回头问。 */
    look() { return view ? watch(view) : Promise.resolve(false); },
    sync() {
      const ready = available();
      launch.hidden = !ready || !!hub?.enabled();
      launch.disabled = !S.task || mergeBusy;
      for (const entry of document.querySelectorAll('[data-nav="arbitration"],[data-rfma-route="arbitration"]')) {
        entry.hidden = !ready;
      }
      if (ready !== wasAvailable) {
        wasAvailable = ready;
        window.RFWorkspaceShell?.refresh();
        window.RFMobileAppPreview?.refresh();
      }
      syncPage();
    }
  };

  function clearPdf(session) {
    session.pdfReader?.stop();
    session.pdfReader = null;
    if (session.pdfUrl) URL.revokeObjectURL(session.pdfUrl);
    session.pdfUrl = null;
  }

  // Keep one read-only text layer across rerenders of the same adjudication.
  function openDecisionPdf(session, blob) {
    const host = el('div',{class:'pdfstage rf-arbitration-pdf'});
    const pages = el('div',{class:'pdfViewer',translate:'no'});
    const container = el('div',{class:'pdf-container',tabindex:'0','aria-label':T('打开裁决全文')},pages);
    const waiting = el('div',{class:'arb-pdf-wait',role:'status',text:T('正在载入 PDF…')});
    host.append(container,waiting);
    const controller = new AbortController();
    const {signal} = controller;
    let task, viewer;
    function stop() {
      if (signal.aborted) return;
      controller.abort();
      viewer?.setDocument(null);
      task?.destroy().catch(()=>{});
    }
    function fallback() {
      if (signal.aborted || !isCurrent(session)) return;
      stop();
      host.replaceChildren(el('iframe',{src:session.pdfUrl,title:T('打开裁决全文')}));
    }
    async function load() {
      const libs = await loadPdfLibs();
      if (signal.aborted || !libs) return fallback();
      const data = new Uint8Array(await blob.arrayBuffer());
      if (signal.aborted) return;
      task = libs.pdfjs.getDocument({data});
      const doc = await task.promise;
      if (signal.aborted) return;
      await doc.getPage(1);
      if (signal.aborted) return;
      const {EventBus,PDFViewer,PDFLinkService} = libs.pdfjsViewer;
      const eventBus = new EventBus();
      const linkService = new PDFLinkService({eventBus});
      viewer = new PDFViewer({container,viewer:pages,eventBus,linkService,abortSignal:signal,
        textLayerMode:1,removePageBorders:true,imageResourcesPath:'./pdfjs/images/'});
      linkService.setViewer(viewer);
      linkService.setDocument(doc);
      eventBus.on('pagesinit',()=>{ if (!signal.aborted) viewer.currentScaleValue='page-width'; });
      eventBus.on('pagerendered',event=>{ if (event.error) fallback(); else waiting.remove(); });
      viewer.setDocument(doc);
      const resize = new ResizeObserver(()=>{
        if (container.clientWidth && viewer.currentScaleValue === 'page-width') viewer.currentScaleValue='page-width';
      });
      resize.observe(container);
      signal.addEventListener('abort',()=>resize.disconnect(),{once:true});
    }
    session.pdfReader = {host,stop};
    globalThis.RFWait?.(waiting);
    load().catch(fallback);
  }

  function report(session, error) {
    if (isCurrent(session) && error.name !== 'AbortError') session.error = error;
  }

  async function run(session, action) {
    if (!isCurrent(session) || session.busy) return;
    session.busy = true;
    session.error = null;
    render(session);
    try {
      if (await flushPersonal(session) && isCurrent(session)) await action();
    }
    catch (error) { report(session, error); }
    finally {
      if (isCurrent(session)) {
        session.busy = false;
        render(session);
        if (!page.contains(document.activeElement) && !window.RFModalActive?.()) {
          heading.focus({preventScroll:true});
        }
      }
    }
  }

  /* 这一页写过几回：回头问的那份回答到手时，中间写过就作废（手里的是新的）。 */
  function request(session, suffix, options = {}) {
    if ((options.method || '').toUpperCase() === 'POST') session.writes = (session.writes || 0) + 1;
    return api(session.path + suffix, {...options, signal:session.controller.signal});
  }

  async function readReveal(session) {
    const item = currentItem(session);
    if (item?.status !== 'decided') return;
    if (session.external) {
      session.reveal = {...item, screeners:[]};
      return;
    }
    const reveal = await request(session, '/reveal?' + paramsFor(session.stage, item.zotero_key));
    if (isCurrent(session) && reveal.zotero_key === session.key) session.reveal = reveal;
  }

  /* 新的一份回答到手以后停在哪儿：明确要的那一条（翻页、保存后重载、正在输入的
     那一条），不然上次看到的那条，不然第一条待裁决，不然第一条。「已生效」的标记
     也在这里跟着换；回来的是这回记成「他人生效」的条数。 */
  const place = (session, data, wanted) => {
    const marked = rememberFinalized(session, data, true);
    session.data = data;
    /* 重进页面回到上次看到的那条（位置记忆按用户 + 任务 + 阶段记在本机）；明确的
       key（翻页、保存后重载）照旧优先；记不住的键落回第一篇待裁。
       这里读的是工作区 saveView 存的那份偏好（工作区要等第一张卡片画出来
       才挂载，此刻还不能问它 lastPosition）。 */
    const remembered = wanted ? null
      : JSON.parse(localStorage.getItem(workspaceSource().scope()) || 'null')?.key || null;
    session.key = data.items.find(item => item.zotero_key === remembered)?.zotero_key ||
      data.items.find(item => item.zotero_key === wanted)?.zotero_key ||
      data.items.find(item => item.status === 'pending')?.zotero_key || data.items[0]?.zotero_key || null;
    return marked;
  };
  /* 正在输入的理由：表单开着就是在输入。 */
  const draft = session => ({key: session.key, status: currentItem(session)?.status,
    open: !!(session.excluding || session.editing), excluding: session.excluding, editing: session.editing,
    reason: session.reason});
  /* 重载以后草稿去哪儿。那一条还在、状态没变、还能裁：表单和字原样回去。
     不能裁了（它自己被别人生效了，或者不在列表里了）：字亮在页面上，可以复制
     了用在别处——不悄悄丢掉。 */
  function settle(session, held) {
    if (!held || !held.open) return false;
    const item = currentItem(session);
    if (item && item.zotero_key === held.key && item.status === held.status && session.data.status === 'open'
        && !isFinalized(session, item)) {
      session.excluding = held.excluding;
      session.editing = held.editing;
      session.reason = held.reason;
      if (held.excluding) Object.assign(workingCopy(session), {choice:'exclude', reason:held.reason});
      return true;
    }
    if (held.reason.trim()) session.kept = {key: held.key, text: held.reason};
    return false;
  }

  /* held：这一下是服务器拒了「别人生效了」之后的重新打开，带着正在输入的草稿。 */
  async function load(session, key = null, held = null) {
    session.reveal = null;
    clearPdf(session);
    if (session.hub) {
      if (!await session.hub.online()) return;
      // Permission is resolved after askAgain starts. Take the baseline before opening
      // the online session so an early team decision is seen on the next interval.
      if (session.seen === undefined) void watch(session, true).catch(() => {});
    }
    const data = await request(session, '?' + paramsFor(session.stage) + '&include_personal=true');
    if (!isCurrent(session)) return;
    session.personal = new Map(Object.entries(data.personal || {}));
    delete data.personal;
    /* 正在输入的那一条还问得到：停回它上面，不跳到别的文献去。 */
    place(session, data, held?.open ? held.key : key);
    restoreChoice(session);
    await readReveal(session);
    settle(session, held);
  }

  /* 正在看的那一条没变（还在，状态一样，是不是已生效也一样）。 */
  const sameSpot = (before, after) => !!after && before.status === after.status
    && !!before.finalized === !!after.finalized;
  const announce = marked => {
    if (marked) toast(T('其他裁决员已确认 {0} 条裁决生效，列表已更新。', marked), 'info');
  };

  /* 重新打开会话而不打断输入（什么时候打开由下面的 watch 和回到标签页决定）：
     回答和手里的一样就什么都不动；有变化时列表、计数、页脚跟着换，正在看的那
     一条没变就不重画卡片——输入框、光标、输入法里的字都不受影响。打不开不出声
     （下一次操作照常会报）。 */
  async function refresh(session) {
    if (session.external || session.hub?.summaryOnly || session.hub?.inactive) return false;
    if (!isCurrent(session) || session.busy || session.asking || !session.data) return false;
    session.asked = Date.now();
    const writes = session.writes;
    session.asking = true;
    let data;
    try {
      data = await request(session, '?' + paramsFor(session.stage));
    } catch (error) {
      return false;
    } finally {
      session.asking = false;
    }
    /* 问的这段时间里这一页自己写过东西，或者正写着：手里的是新的，这份作废。 */
    if (!isCurrent(session) || writes !== session.writes || session.busy) return false;
    if (JSON.stringify(data) === JSON.stringify(session.data)) return false;
    const was = currentItem(session);
    const stays = !!was && data.status === session.data.status
      && sameSpot(was, data.items.find(item => item.zotero_key === was.zotero_key));
    if (stays) {
      announce(place(session, data, was.zotero_key));
      render(session, true);
      return true;
    }
    /* 正在看的那一条变了（没了、生效了、票面变了）：和重新打开落在同一处。 */
    const held = draft(session);
    session.reveal = null;
    clearPdf(session);
    announce(place(session, data, held.key));
    restoreChoice(session);
    settle(session, held);
    render(session);
    await readReveal(session);
    if (isCurrent(session) && session.reveal) render(session);
    return true;
  }

  /* 别人让某条生效时服务器不通知这一页（生效不走投票那条通知）。会话本身不拿来
     轮询：团队任务里每打开一次会话，服务器都把记住的团队进度作废，下一回从头
     算。所以看团队进度——团队面板本来每 15 秒问一次的那个只读回答，里面有每位
     裁决员每个阶段的小结：别人归档了，他那一行就变。变了才重新打开会话。 */
  const footprint = answer => JSON.stringify((Array.isArray(answer?.members) ? answer.members : [])
    .map(member => [member.username, member.arbitration]));
    /* first：页面刚打开时的那一次只记下起点，不比（它和第一份会话同时在路上）。 */
  async function watch(session, first = false) {
    if (session.external || session.hub?.summaryOnly || session.hub?.inactive) return false;
    if (!isCurrent(session) || session.asking || (!first && (session.busy || !session.data))) return false;
    const writes = session.writes;
    session.asking = true;
    let answer;
    try {
      answer = await api(session.taskPath + '/team-progress', {signal:session.controller.signal});
    } catch (error) {
      return false;
    } finally {
      session.asking = false;
    }
    if (!isCurrent(session) || (!first && (writes !== session.writes || session.busy))) return false;
    const seen = footprint(answer);
    const known = session.seen;
    session.seen = seen;
    return known !== undefined && known !== seen ? refresh(session) : false;
  }

  /* 多久看一次：和团队面板同一个节奏。标签页在后台、或者窗口没有焦点时不看
     （人不在，看了也白看）；人回来的时候马上问一回，见下面。 */
  const ASK_EVERY = 15000;
  let asking = null;
  function askAgain(session) {
    if (asking || document.visibilityState !== 'visible') return;
    void watch(session, true).catch(() => {});
    asking = setInterval(() => {
      if (!isCurrent(session)) { stopAsking(); return; }
      if (document.hasFocus && !document.hasFocus()) return;
      void watch(session).catch(() => {});
    }, ASK_EVERY);
  }
  const stopAsking = () => {
    if (asking) clearInterval(asking);
    asking = null;
  };

  function selectItem(session, key) {
    window.RFReadingWorkspace?.closeFilters?.('arbitration');
    return run(session, async () => {
      session.key = key;
      session.reveal = null;
      restoreChoice(session);
      clearPdf(session);
      render(session);
      body.scrollTop = 0;
      await readReveal(session);
    });
  }

  function decide(session, decision) {
    const item = currentItem(session);
    if (session.data?.status !== 'open' || !item || (item.status === 'decided' && !session.editing)) return;
    const wasPending = item.status === 'pending';
    const reason = session.reason.trim();
    if (decision === 'exclude' && !reason) return;
    run(session, async () => {
      /* 保存时明说「只要这一条」：服务器采纳时只回这一条加汇总（就地更新
         列表里那一行，不重取整份）；没采纳（开关关着的老服务器）时回整份
         会话（整份替换）。两种回答页面都照常能用。 */
      const entry = workingCopy(session);
      const body = {stage:session.stage, zotero_key:item.zotero_key, decision, item_only:true,
        personal_version:entry.version};
      if (decision === 'exclude') body.reason = reason;
      let result;
      try {
        result = session.external ? session.hub.record(item, body) :
          await request(session, '/item', {method:'POST', body});
      } catch (error) {
        /* 条目在裁决期间被别的裁决员生效：重新载入。正在输入的理由跟着回来——
           这一条还能裁就原样留着；不能了（多半是它自己被生效了）字亮在页面上。 */
        if (error.errorCode !== 'arbitration_item_finalized') throw error;
        await load(session, null, draft(session));
        session.error = error;
        return;
      }
      if (!isCurrent(session)) return;
      if (Array.isArray(result.items)) {
        session.data = result;
        rememberFinalized(session, result);
      } else if (result.item && result.item.zotero_key) {
        const at = Array.isArray(session.data?.items)
          ? session.data.items.findIndex(entry => entry.zotero_key === result.item.zotero_key) : -1;
        if (at >= 0) session.data.items[at] = result.item;
        if (result.summary) session.data.summary = result.summary;
        if (result.workflow) session.data.workflow = result.workflow;
        if (result.item.finalized === true && session.finalized) session.finalized.add(result.item.zotero_key);
      } else {
        /* 认不出的回答：重取整份兜底，页面照常能用。 */
        await load(session, session.key);
        return;
      }
      entry.choice = entry.reason = '';
      if (entry.version) entry.version++;
      const next = nextPending(session);
      session.reveal = next ? null : result.reveal;
      if (next) {
        session.key = next.zotero_key;
        session.expanded = true;
        clearPdf(session);
      }
      restoreChoice(session);
      document.getElementById('rf-arbitration-body').scrollTop = 0;
      if (!next && session.hub) session.hub.completed();
      if (!next && wasPending && currentItem(session)?.status === 'decided') window.WorkflowControls?.celebrateCompletion?.();
      if (typeof toast === 'function') toast(T(next ? 'desk.continued' : 'desk.allDone'), 'inc', 2600, decision);
    });
  }

  // Server-side, private working copy. Only one save is in flight for an item.
  function workingCopy(session) {
    const key = session.key;
    if (!session.personal.has(key)) {
      let legacy = '';
      try {
        legacy = localStorage.getItem('rf.personal-reading-note.v1:' +
          JSON.stringify([session.userId, S.user.username, session.taskId, key])) || '';
      } catch (_) { /* Old local notes may be unavailable. */ }
      session.personal.set(key, {choice:'', reason:'', evidence:'', note:legacy, version:0});
    }
    return session.personal.get(key);
  }

  function restoreChoice(session) {
    session.editing = false;
    const entry = session.key && workingCopy(session);
    session.excluding = currentItem(session)?.status === 'pending' && entry?.choice === 'exclude';
    session.reason = entry?.reason || '';
  }

  function hasDraft(entry) {
    return !!(entry && (entry.choice || entry.reason || entry.note || entry.evidence));
  }

  function nextPending(session) {
    const items = session.data.items;
    const start = items.indexOf(currentItem(session));
    for (let offset = 1; offset < items.length; offset++) {
      const item = items[(start + offset) % items.length];
      if (item.status === 'pending' && !isFinalized(session, item)) return item;
    }
  }

  function updateDraftStatus(session) {
    const count = session.data.items.filter(item => item.status === 'pending' &&
      hasDraft(session.personal.get(item.zotero_key))).length;
    const badge = page.querySelector('#rf-arbitration-drafts');
    if (badge) {
      badge.textContent = T('desk.drafts', count);
      const {decided,total} = session.data.summary;
      window.RFReadingWorkspace?.progressDock('arbitration')?.update(decided,total,count);
    }
    const status = body.querySelector('#rf-arbitration-status');
    if (status && currentItem(session)?.status === 'pending') {
      const draft = hasDraft(workingCopy(session));
      status.textContent = draft ? T('desk.draft') : T('待裁决');
      status.setAttribute('data-state', draft ? 'draft' : 'pending');
    }
  }

  function saveMessage(session, entry) {
    if (!isCurrent(session) || session.personal.get(session.key) !== entry) return;
    const line = body.querySelector('#rf-arbitration-save-status');
    if (!line) return;
    line.replaceChildren();
    if (entry.error) {
      line.setAttribute('data-state', 'failed');
      line.append(node('span', entry.error.errorCode === 'arbitration_personal_changed'
        ? 'desk.changed' : 'desk.failed', {role:'alert'}));
      if (entry.error.errorCode !== 'arbitration_personal_changed')
        line.append(button('重试', () => flushPersonal(session)));
      return;
    }
    const submitted = currentItem(session)?.status === 'decided' && !session.editing;
    const saved = submitted || entry.version > 0;
    line.setAttribute('data-state', entry.dirty ? 'saving' : saved ? 'saved' : 'empty');
    if (session.external) { line.textContent = T('hub.temporary'); return; }
    line.textContent = T(entry.dirty ? 'desk.saving' : submitted ? 'desk.submitted' :
      !saved ? 'desk.waiting' : hasDraft(entry) ? 'desk.draftSaved' : 'desk.saved');
  }

  function flushPersonal(session) {
    if (!session?.key || !isCurrent(session)) return Promise.resolve(true);
    const entry = workingCopy(session);
    clearTimeout(entry.timer);
    if (entry.saving) return entry.saving;
    if (session.external) { entry.dirty = false; return Promise.resolve(true); }
    if (!entry.dirty) return Promise.resolve(true);
    if (entry.error?.errorCode === 'arbitration_personal_changed') return Promise.resolve(false);
    entry.error = null;
    saveMessage(session, entry);
    const stage = session.stage, key = session.key;
    entry.saving = (async () => {
      while (entry.dirty) {
        if (!isCurrent(session) || session.stage !== stage || session.key !== key) return false;
        const {choice, reason, evidence, note, version} = entry;
        const revision = entry.revision;
        try {
          const saved = await api(session.path + '/personal', {method:'POST', keepalive:true,
            body:{stage, zotero_key:key, choice, reason, evidence, note, version}});
          entry.version = saved.version;
          entry.error = null;
          entry.dirty = revision !== entry.revision;
        } catch (error) {
          entry.error = error;
          return false;
        } finally {
          saveMessage(session, entry);
        }
      }
      return true;
    })().finally(() => { entry.saving = null; });
    return entry.saving;
  }

  function changePersonal(session, patch) {
    const entry = workingCopy(session);
    const wasDraft = hasDraft(entry);
    Object.assign(entry, patch);
    entry.dirty = true;
    entry.revision = (entry.revision || 0) + 1;
    clearTimeout(entry.timer);
    entry.timer = setTimeout(() => flushPersonal(session), 300);
    if (wasDraft !== hasDraft(entry) && !('choice' in patch)) syncWorkspace();
    updateDraftStatus(session);
    saveMessage(session, entry);
  }

  window.WorkflowControls?.registerDraft?.('arbitration-personal', {
    dirty: () => !!view?.personal.get(view.key)?.dirty,
    save: () => flushPersonal(view),
    discard: () => {
      const entry = view?.personal.get(view.key);
      if (entry) { clearTimeout(entry.timer); entry.dirty = false; }
    }
  });
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') void flushPersonal(view);
  });
  window.addEventListener?.('pagehide', () => void flushPersonal(view));

  function choose(session, choice) {
    if (session.busy) return;
    session.excluding = choice === 'exclude';
    if (!session.excluding) session.reason = '';
    changePersonal(session, {choice, reason:session.reason});
    render(session);
    const target = session.excluding ? '#rf-arbitration-reason' : '#rf-arbitration-include';
    page.querySelector(target)?.focus({preventScroll:true});
  }

  function closeReason(session) {
    session.reason = '';
    changePersonal(session, {reason:''});
    choose(session, '');
  }

  function renderPersonal(session, panel, actions, editable) {
    const entry = workingCopy(session);
    const folded = session.folded || (session.folded = new Set());
    const field = (id, label, value, placeholder) => {
      const area = node('textarea', null, {id, class:'input', rows:3, maxlength:20000, dir:'auto',
        'aria-label':T(label), placeholder:T(placeholder), disabled:session.busy ? '' : null});
      area.value = entry[value];
      area.addEventListener('input', () => changePersonal(session, {[value]:area.value}));
      area.addEventListener('blur', () => flushPersonal(session));
      const expand = open => {
        area.hidden = !open;
        fold.setAttribute('aria-expanded', String(open));
        if (open) folded.delete(id); else folded.add(id);
      };
      const fold = button(null, () => expand(area.hidden));
      fold.classList.add('arb-fold');
      fold.setAttribute('aria-controls', id);
      fold.append(node('strong', label), node('small', 'desk.optional'));
      const caption = el('div', {class:'arb-caption'}, fold);
      panel.append(el('section', {class:'arb-section arb-' + value}, caption, area));
      expand(!folded.has(id));
      return {caption, area, expand};
    };
    const evidence = field('rf-arbitration-evidence', 'desk.evidence', 'evidence', 'desk.excerpt');
    const quote = button('desk.quote', () => {
      const selection = window.getSelection();
      const range = selection?.rangeCount && selection.getRangeAt(0);
      const source = range && document.querySelectorAll(
        '#rf-arbitration-card .scr-title-text, #rf-arbitration-abstract, #rf-arbitration-full-title, .rf-arbitration-pdf .pdfViewer');
      const text = selection?.toString().trim();
      if (!text || !range || !Array.from(source).some(n => n.contains(range.commonAncestorContainer))) {
        toast(T('desk.quoteHelp'), 'info');
        return;
      }
      const value = [evidence.area.value, text].filter(Boolean).join('\n');
      if (value.length > evidence.area.maxLength) { toast(T('desk.tooLong'), 'warn'); return; }
      evidence.expand(true);
      evidence.area.value = value;
      changePersonal(session, {evidence:value});
      selection.removeAllRanges();
      evidence.area.focus();
      evidence.area.scrollTop = evidence.area.scrollHeight;
    }, session.busy);
    quote.classList.add('arb-quote');
    quote.setAttribute('aria-keyshortcuts','Q');
    quote.addEventListener('pointerdown', e => e.preventDefault());
    evidence.caption.append(quote);
    field('rf-arbitration-personal-note', '个人笔记', 'note', 'desk.noteHelp');
    const next = nextPending(session);
    const line = el('div', {id:'rf-arbitration-save-status', role:'status'});
    const keys = editable ? el('span', {class:'arb-keys'},
      el('bdi', {dir:'ltr'}, literal('kbd','Ctrl'), literal('span',' + '), literal('kbd','Enter')),
      node('span','desk.finish')) : null;
    const commit = el('div', {class:'arb-commit'});
    actions.append(el('div', {class:'arb-save-line'}, line, keys), commit);
    if (!editable) {
      const revise = renderRevise(session);
      if (revise) commit.append(revise);
      commit.append(button(next ? 'desk.todo' : 'desk.allDone',
        () => selectItem(session, next.zotero_key), session.busy || !next, true));
      return;
    }
    const skip = button('desk.skip', async () => {
      const message = hasDraft(entry) ? 'desk.kept' : 'desk.skipped';
      await selectItem(session, next.zotero_key);
      if (isCurrent(session) && !session.error && session.key === next.zotero_key && typeof toast === 'function')
        toast(T(message), 'info', 2600, 'skip');
    }, session.busy || !next);
    skip.id = 'rf-arbitration-skip';
    skip.title = T('desk.shortcuts');
    const submit = button(next ? 'desk.confirm' : 'desk.finish', () => decide(session, entry.choice),
      session.busy || !entry.choice || (session.excluding && !session.reason.trim()), true);
    submit.id = 'rf-arbitration-confirm';
    submit.setAttribute('aria-keyshortcuts', 'Control+Enter Meta+Enter');
    commit.append(skip, submit);
  }


  /* ---- 常用理由库（与初筛/复筛 F24 同款；stage1→screen、stage2→fulltext 共用同一库） ---- */
  const SAVE_REASON_VALUE = '__save_reason__';
  const libraryStage = stage => stage === 'stage2' ? 'fulltext' : 'screen';

  async function loadReasons(session) {
    const stage = libraryStage(session.stage);
    const requestId = ++session.reasonRequest;
    try {
      const data = await api(session.taskPath + '/reason-library?stage=' + stage,
        {signal:session.controller.signal});
      if (!isCurrent(session) || requestId !== session.reasonRequest || libraryStage(session.stage) !== stage) return;
      const activeId = page.contains(document.activeElement) ? document.activeElement.id : '';
      session.reasons = data.entries || [];
      session.canManage = data.can_manage === true;
      if (session.excluding) {
        render(session);
        if (activeId === 'rf-arbitration-reason' || activeId === 'rf-arbitration-custom') {
          const custom = page.querySelector('#rf-arbitration-custom:not([hidden])');
          (custom || page.querySelector('#rf-arbitration-reason'))?.focus({preventScroll:true});
        }
      }
    } catch (error) { /* 理由库暂不可用：保持纯文本退回，不阻断裁决。 */ }
  }

  function saveReasonToLibrary(session, text) {
    const reason = String(text || '').trim();
    if (!reason) { toast(T('请先选择或输入要保存的理由'), 'warn'); return; }
    const stage = libraryStage(session.stage), task = session.taskId, user = session.userId;
    api(session.taskPath + '/reason-library?stage=' + stage, {method:'POST', body:{text:reason, stage}})
      .then(async created => {
        if (!isCurrent(session)) return;
        if (libraryStage(session.stage) === stage) await loadReasons(session);
        if (!isCurrent(session)) return;
        const undoId = created?.id;
        if (!undoId) { toast(T('已存为常用理由，可在「筛选设置 · 可复用排除理由」中管理'), 'inc'); return; }
        undoToast(T('已存为常用理由：{0}', reason), async () => {
          if (task !== S.task?.task_id || user !== S.user?.user_id) throw Error(T('The task changed. Reload the queue.'));
          await api(session.taskPath + '/reason-library/' + encodeURIComponent(undoId) + '?stage=' + stage, {method:'DELETE'});
          if (view && isCurrent(view) && libraryStage(view.stage) === stage) await loadReasons(view);
          toast(T('已撤销保存该常用理由'), 'info');
        });
      })
      .catch(error => toast(T('保存失败：') + errorText(error), 'warn'));
  }

  /* toast 的可撤销版本：与主应用 #toasts 同款样式（workflow_controls.js 同源精简版）。 */
  function undoToast(message, undo) {
    const host = document.getElementById('toasts');
    if (!host) { toast(message, 'inc'); return; }
    const box = el('div', {class:'toast t-inc', role:'status'}, el('span', {text:message}));
    const action = el('button', {type:'button', class:'rf-link', text:T('撤销'), onclick:() => {
      action.disabled = true; box.remove();
      try { Promise.resolve(undo()).catch(error => toast(error.message, 'warn')); }
      catch (error) { toast(error.message, 'warn'); }
    }});
    box.append(action); host.append(box);
    setTimeout(() => box.classList.add('hide'), 6000);
    setTimeout(() => box.remove(), 6360);
  }

  function renderDecisions(session, card, extra) {
    const entry = workingCopy(session);
    const choice = (value, label, key) => {
      const control = button(label, () => choose(session, value), session.busy);
      control.id = 'rf-arbitration-' + value;
      control.setAttribute('aria-pressed', String(entry.choice === value));
      control.append(literal('kbd', key));
      return control;
    };
    card.append(el('div', {class:'rf-arbitration-decisions'},
      choice('include','纳入','1'), choice('exclude','排除','3')));
    if (session.editing) extra.append(button('取消', () => {
      session.editing = false;
      session.excluding = false;
      session.reason = '';
      changePersonal(session, {choice:'',reason:''});
      render(session);
    }, session.busy));
    if (session.excluding) {
      const hint = node('p', null, {class:'hint', role:'status'});
      const update = () => {
        const submit = card.querySelector('#rf-arbitration-confirm');
        if (submit) submit.disabled = session.busy || !session.reason.trim();
        hint.textContent = !session.reason.trim() ? RFServerMessage('team.arbitration_reason_required') : '';
        changePersonal(session, {reason:session.reason});
      };
      const label = node('label', 'desk.reason', {for:'rf-arbitration-reason'}, node('small','desk.required'));
      const library = Array.isArray(session.reasons) ? session.reasons : null;
      if (library) {
        /* 与初筛/复筛同款（F24）：常用理由下拉 + 自定义输入 +「＋存为常用」动作项。 */
        const select = el('select', {id:'rf-arbitration-reason', class:'input',
          'aria-keyshortcuts':'Shift+ArrowUp Shift+ArrowDown', 'aria-label':T('排除理由（必选）'), disabled:session.busy ? '' : null},
          el('option', {value:'', text:T('— 排除理由（必选）—')}));
        for (const entry of library)
          select.append(el('option', {value:entry.text, text:entry.text, translate:'no'}));
        select.append(el('option', {value:'__custom__', text:T('其他（自定义）')}));
        if (session.canManage)
          select.append(el('option', {value:SAVE_REASON_VALUE, text:T('＋ 将此理由存为常用')}));
        const custom = node('textarea', null, {id:'rf-arbitration-custom', class:'input',
          rows:'2', maxlength:'2000', placeholder:T('请输入自定义排除理由'),
          'aria-label':T('请输入自定义排除理由'), disabled:session.busy ? '' : null, hidden:''});
        const known = () => library.some(entry => entry.text === session.reason);
        select.value = session.reason ? (known() ? session.reason : '__custom__') : '';
        if (select.value === '__custom__') { custom.value = session.reason; custom.hidden = false; }
        select.addEventListener('change', () => {
          const picked = select.value;
          if (picked === SAVE_REASON_VALUE) {
            /* 动作项不是理由取值：还原先前选择，把当前理由写入常用库。 */
            select.value = session.reason ? (known() ? session.reason : '__custom__') : '';
            if (select.value === '__custom__') custom.hidden = false;
            saveReasonToLibrary(session, session.reason);
            return;
          }
          custom.hidden = picked !== '__custom__';
          if (picked === '__custom__') custom.focus();
          session.reason = picked === '__custom__' ? custom.value : picked;
          update();
        });
        custom.addEventListener('input', () => { session.reason = custom.value; update(); });
        extra.append(label, el('div',{class:'arb-reason-picker'},select), custom, hint);
      } else {
        /* 理由库尚未载入或不可用：退回纯文本输入，不阻断裁决。 */
        const input = node('textarea', null, {id:'rf-arbitration-reason', class:'input',
          rows:'3', maxlength:'2000', required:'', disabled:session.busy ? '' : null});
        input.value = session.reason;
        input.addEventListener('input', () => { session.reason = input.value; update(); });
        extra.append(label, input, hint);
      }
      if (!session.reason.trim()) hint.textContent = RFServerMessage('team.arbitration_reason_required');
    }
  }

  /* 「原筛选决定」里的时间：本地的日期和时分。服务器给的是带毫秒的 UTC 串，原样显示
     既难读，在从右到左的语言里还会被拆乱；认不出来的值照原样显示。 */
  function clockText(value) {
    if (!value) return '';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    const pad = number => String(number).padStart(2, '0');
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }
  /* 「原筛选决定」里每位筛选员自己打的标签（规则 6：裁决员做出结论以后才看得到）。数据只来自
     服务器这份 reveal 里每位筛选员的 tags；一位筛选员一条标签都没打时，那一行不多占地方。
     样式是题名下那一行同款的标签片（article_tags.js 的 chips），前面一个词说明这是谁的。 */
  function screenerLine(screener) {
    const words = [screener.name, decisionLabel(screener.decision)].filter(Boolean).join(' · ');
    const tags = window.RFArticleTags?.chips?.(screener.tags, screener.name) || null;
    /* 每一行同一个样子（都带列表的圆点）：先这位筛选员的名字和决定，标签片跟在后面，放不下时折到下一行。 */
    const line = el('li', {'data-rf-verbatim':''},
      el('span', {class:'rf-arbitration-screener'}, literal('span', words), tags));
    /* 这位筛选员当时写的理由，放在名字那一行下面；纳入时可以不填理由，没有就不画这一行。
       理由是筛选员自己写的字：照原样显示，标成不翻（data-rf-verbatim），页面不自动翻译它。
       这一行跟着页面的方向排（从右到左的界面里也从右边起），里面的字按自己的文字方向读。 */
    const reason = String(screener.reason ?? '');
    if (reason.trim()) line.append(literal('p', reason, {class:'rf-arbitration-screener-reason'}));
    return line;
  }
  function renderReveal(session, item, card) {
    const reveal = session.reveal;
    if (item.status !== 'decided' || reveal?.zotero_key !== item.zotero_key || session.editing) return;
    const panel = el('section', {id:'rf-arbitration-reveal'},
      node('h3', session.external ? 'hub.result' : '原筛选决定'),
      literal('p', [decisionLabel(reveal.decision), reveal.reason, clockText(reveal.decided_at)].filter(Boolean).join(' · ')),
      el('ul', {}, (reveal.screeners || []).map(screener => screenerLine(screener))));
    if (isFinalized(session, item)) {
      /* 团队任务里已在流程里生效的裁决不能改判：原位置换成一句说明。 */
      panel.append(literal('p', RFServerMessage('team.arbitration_item_finalized'), {class:'hint', role:'status'}));
    }
    card.append(panel);
  }

  function renderRevise(session) {
    const item = currentItem(session);
    if (item.status !== 'decided' || session.reveal?.zotero_key !== item.zotero_key ||
        session.data.status !== 'open' || isFinalized(session, item)) return null;
    const revise = button('desk.revise', () => {
      session.editing = true;
      render(session);
      page.querySelector('#rf-arbitration-include')?.focus();
    }, session.busy);
    revise.id = 'rf-arbitration-revise';
    return revise;
  }

  /* ---- 研究设计徽章：和初筛页是同一个开关（本机偏好，默认关）、同一个样式类、
     同一句悬停提示——徽章上的字出自初筛页那段脚本里的同一个函数。分类是服务器
     对整个任务的文献目录给的：一次会话只问一回，换阶段不再问；开关关着不问、
     不画。问不到（服务器忙、旧服务器）就没有徽章，不出声，也不留占位。 ---- */
  const DESIGN_PREFERENCE = 'rf_screen_design_detection';
  const designWanted = () => {
    try { return localStorage.getItem(DESIGN_PREFERENCE) === 'true'; } catch (_) { return false; }
  };
  const designOf = (session, item) => {
    const found = item && session.designItems ? session.designItems[item.zotero_key] : null;
    return found && typeof found === 'object' ? found : null;
  };
  function askDesigns(session) {
    if (session.designItems || session.designAsk) return;
    session.designAsk = api(taskApi() + '/study-designs', {signal:session.controller.signal})
      .then(data => data?.available !== false && data?.truncated !== true && data?.items && typeof data.items === 'object'
        ? data.items : {}, () => ({}))
      .then(items => {
        session.designAsk = null;
        if (!isCurrent(session)) return;
        session.designItems = items;
        /* 分类比卡片晚到：补到正在看的那一张上，卡片不重画（里面可能有人在输入）。 */
        mountDesign(session);
      });
  }
  /* 徽章放在作者一行、年份期刊那些小标签的前面。开关关着或这一篇没有被认出
     设计，就不放；已经放了的摘掉。 */
  function mountDesign(session, card = document.getElementById('rf-arbitration-card')) {
    const meta = card ? card.querySelector('.scr-meta') : null;
    if (!meta) return;
    const item = currentItem(session);
    const found = designWanted() && session.designItems && item ? designOf(session, item) : null;
    const made = found && window.RFDesignDetectionPreview ? RFDesignDetectionPreview.badge(found) : null;
    const shown = meta.querySelector('.rfl-design-badge');
    if (!made) { shown?.remove(); return; }
    const first = meta.querySelector('.chip');
    if (shown) { shown.before(made); shown.remove(); }
    else if (first) first.before(made);
    else meta.append(made);
  }
  /* 别的窗口里（比如初筛页）把开关拨了：这一张卡跟着出现或摘掉徽章。 */
  window.addEventListener?.('storage', event => {
    if (event.key !== DESIGN_PREFERENCE || !view) return;
    if (designWanted()) askDesigns(view);
    else mountDesign(view);
  });
  /* 新导入的文献还没有分类：下一次画卡片时再问一回。 */
  document.addEventListener('reviewflow:import-completed', () => {
    if (view) view.designItems = null;
  });

  function renderItem(session, item) {
    const card = el('section', {class:'arb-paper'});
    for (const control of controls) {
      if (!control) continue;
      control.classList.add('rf-corner');
      card.append(control, el('span', {class:'rf-corner-label', 'aria-hidden':'true', dir:'auto',
        text:control.title}));
    }
    card.append(el('div', {class:'hint scr-meta rf-reader-meta'},
      item.authors ? literal('span', item.authors, {class:'scr-authors',dir:'auto'}) : null,
      item.year ? literal('span', item.year, {class:'scr-year'}) : null),
      screenTitle(item, undefined, 'rf-arbitration-full-title'));
    const warning = window.RFRetraction?.badgeSlot(item.zotero_key);
    if (warning) card.append(warning);
    card.append(literal('div', [item.journal, item.item_type, item.doi].filter(Boolean).join(' · '),
      {class:'scr-journal', dir:'auto'}));
    if (designWanted()) { askDesigns(session); mountDesign(session, card); }
    if (item.abstract) {
      const abstract = literal('p', item.abstract, {
        id:'rf-arbitration-abstract',
        class:'absbox rf-reader-abstract' + (session.expanded ? '' : ' is-collapsed')
      });
      const toggle = button(session.expanded ? '收起裁决摘要' : '展开裁决摘要', () => {
        session.expanded = !session.expanded;
        render(session);
        page.querySelector('#rf-arbitration-abstract-toggle')?.focus({preventScroll:true});
      });
      toggle.id = 'rf-arbitration-abstract-toggle';
      toggle.classList.add('sm');
      toggle.setAttribute('aria-controls', abstract.id);
      toggle.setAttribute('aria-expanded', String(session.expanded));
      card.append(el('div', {class:'arb-abstract-heading'}, node('h3','摘要'), toggle), abstract);
    } else {
      card.append(node('p', '（无摘要）', {class:'hint'}));
    }

    if (session.stage === 'stage2') {
      const showPdf = button('打开裁决全文', () => run(session, async () => {
        const blob = await api(session.taskPath + '/fulltext/' + encodeURIComponent(item.zotero_key),
          {blob:true, signal:session.controller.signal});
        if (!isCurrent(session)) return;
        clearPdf(session);
        session.pdfUrl = URL.createObjectURL(new Blob([blob], {type:'application/pdf'}));
        openDecisionPdf(session,blob);
      }), session.busy || item.fulltext_available !== true);
      /* 全文按钮和它下面那句说明排成一行，不各占一行。 */
      card.append(el('div', {class:'row rf-arbitration-fulltext'}, showPdf,
        item.fulltext_available === true ? null : node('p', '该文献尚未上传全文。', {class:'hint'})));
      if (session.pdfReader) card.append(session.pdfReader.host);
    }
    const editable = session.data.status === 'open' && !isFinalized(session, item)
      && (item.status === 'pending' || session.editing);
    const submitted = item.status === 'decided' && !session.editing;
    card.append(node('p', submitted ? 'desk.revealed' : 'desk.blind',
      {class:'hint arb-disclosure' + (submitted ? ' is-submitted' : '')}));
    const resultKey = submitted && session.hub && (item.decision || session.reveal?.decision);
    const judge = el('aside', {class:'arb-judge'},
      el('div', {class:'arb-caption'}, node('h3','desk.judgment'),
        node('span', resultKey === 'include' ? '纳入' : resultKey === 'exclude' ? '排除' :
          submitted ? '已裁决' : '待裁决', {
          id:'rf-arbitration-status', 'data-state':submitted ? 'done' : 'pending', 'data-result':resultKey || null})));
    const extra = el('div', {class:'arb-extra'});
    if (editable) renderDecisions(session, judge, extra);
    if (submitted && session.reveal?.zotero_key === item.zotero_key) {
      const result = session.reveal.decision;
      judge.append(el('div', {class:'rf-arbitration-decisions'},
        ...['include','exclude'].map(key => node('button', key === 'include' ? '纳入' : '排除', {
          class:'btn', type:'button', disabled:'', 'data-choice':key, 'aria-pressed':String(key === result)}))));
    }
    renderReveal(session, item, extra);
    const fields = el('div', {class:'rf-arbitration-card-actions'});
    const actions = el('div', {class:'arb-actions'});
    renderPersonal(session, fields, actions, editable);
    judge.append(el('div', {class:'arb-sections'}, extra, fields), actions);
    const filters = document.getElementById('rf-reading-conditions-arbitration');
    const side = el('div', {class:'arb-side'}, judge, filters);
    if (filters) judge.hidden = !filters.hidden;
    window.RFKeywordHighlight?.show(item, {
      compact:true, title: card.querySelector('.scr-title-text'),
      abstract: card.querySelector('#rf-arbitration-abstract')});
    window.RFAbstractAnnotations?.show(item, card.querySelector('#rf-arbitration-abstract'));
    return el('article', {id:'rf-arbitration-card'}, card, side);
  }

  function finish(session) {
    run(session, async () => {
      try {
        const data = session.external ? await session.hub.archive() :
          await request(session, '/finish', {method:'POST', body:{stage:session.stage}});
        if (isCurrent(session)) {
          session.data = data;
          rememberFinalized(session, data);
          session.hub?.archived(data);
        }
      } catch (error) {
        if (!RELOAD_ON_FINISH.has(error.errorCode)) throw error;
        await load(session, null, draft(session));
        session.error = error;
      }
    });
  }

  function viewRecord(session) {
    if (session.hub) return session.hub.history(session.data.snapshot_id);
    run(session, async () => {
      const record = await api(session.taskPath + '/screening-arbitrations/' +
        encodeURIComponent(session.data.snapshot_id), {signal:session.controller.signal});
      if (!isCurrent(session)) return;
      if (mergeStage.value !== session.stage) {
        mergeStage.value = session.stage;
        mergeStage.dispatchEvent(new Event('change'));
      }
      S.savedArbitration = record;
      const remaining = record.records.filter(row => row.arbitration_status === 'unresolved').length;
      document.getElementById('mergeSaveStatus').textContent =
        T('最近记录 #{0}：{1} 条，{2} 条待仲裁。', record.id, record.records.length, remaining);
      document.getElementById('mergeDownload').hidden = false;
      if (await go('merge', {guarded:true})) {
        document.getElementById('mergeDownload').focus();
      }
    });
  }

  /* ---- 左侧文献列表（和初筛页同一套工作区）：列表问这个来源要一切。
     行上的状态只有本人自己的（先判后示：做出结论之前，列表里没有两位
     筛选员的任何选择、理由、笔记、标签）；数据是裁决会话一次给回的全部
     条目，全在页面内存里：不走队列接口、不分页，所以不开服务器的列表。
     第五种说法只给页面开着时被另一位裁决员生效的那几条：打开页面时已经
     生效的分不出来是谁生效的，照旧说「已生效」。 ---- */
  const ARBITRATION_STATUS_LABELS = {
    pending: '待裁决', include: '已裁决·纳入', exclude: '已裁决·排除', finalized: '已生效', decided: '已裁决',
    draft:'desk.draft', peer: '其他裁决员已确认生效'};
  let workspaceMounted = false;
  const itemState = (session, item) => {
    if (item.finalized === true || !!session.finalized?.has(item.zotero_key)) {
      return session.byPeer?.has(item.zotero_key) ? 'peer' : 'finalized';
    }
    if (item.status === 'decided') {
      return item.decision === 'include' || item.decision === 'exclude' ? item.decision : 'completed';
    }
    return hasDraft(session.personal.get(item.zotero_key)) ? 'draft' : 'pending';
  };
  function workspaceSource() {
    return {
      stage: 'arbitration',
      features: {batch:false, offlinePack:false, serverList:false},
      /* The status narrowing holds the arbitrator's own three views (all / to
         adjudicate / decided); the condition groups are the ones this page works
         out from its own rows. The reasons group reads only the arbitrator's own
         arbitration reason of each row — never a screener's exclusion reason
         (judge first, show later). */
      statusOptions: ['all', 'pending', 'draft', 'decided'],
      facetFields: ['abstract_state', 'fulltext_availability', 'arbitration_reason'],
      showing: () => S.page === 'arbitration',
      ready: () => !!(view && view.data),
      items: () => {
        const data = view && view.data;
        return Array.isArray(data && data.items)
          ? data.items.map(item => ({article:item, state:itemState(view, item)})) : [];
      },
      /* 离开这一页时：会话先清掉，列表再跟着清空——那一下没有会话，也就没有当前条目。 */
      current: () => (view ? currentItem(view) : null),
      owner: () => ({userId:S.user && S.user.user_id, username:S.user && S.user.username,
        taskId:S.task && S.task.task_id}),
      /* 这页没有用到登录令牌的功能：不给令牌，工作区也不会写离线阅读的上下文。 */
      token: () => null,
      /* 位置记忆与列表偏好按用户 + 任务 + 阶段记在本机（初筛同款）；
         没登录或没选任务就不记。 */
      scope: () => (S.user?.user_id && S.task?.task_id
        ? 'rf.conflict-view.v1:' + JSON.stringify([S.user.user_id, S.user.username,
            S.task.task_id, view ? view.stage : mergeStage.value, ...(view?.external ? ['csv'] : [])]) : ''),
      sourceId: () => '', sourceName: () => '',
      order: () => 'import', ranked: () => false, shuffled: () => false,
      canEditRetrieval: () => false,
      statusLabels: ARBITRATION_STATUS_LABELS,
      open: key => {
        if (!view || !view.data) return Promise.resolve(false);
        return Promise.resolve(selectItem(view, key)).then(() => !!view && view.key === key);
      }
    };
  }
  function syncWorkspace() {
    if (!window.RFReadingWorkspace) return;
    if (!workspaceMounted) {
      workspaceMounted = true;
      window.RFReadingWorkspace.mount(workspaceSource(), 'arbitrationQueueToggle');
    }
    window.RFReadingWorkspace.sync('arbitration');
  }

  /* 筛选没全部暂停时的引导页（替代原来的一张报错卡）：还差哪些阶段没暂停、
     只有负责人能暂停、当前账号是不是负责人，加一个「重新检查」按钮（点一下
     重新打开会话，暂停齐了就进裁决页）。老服务器只有一句原来的话时显示那句
     话（走词典）加同一个按钮。「先判后示」不变：引导页上不带任何条目。 */
  function renderPauseGuide(session, error) {
    const guide = el('section', {id:'rf-arbitration-guide'});
    /* 老服务器的拒绝只有一句话，没有参数。 */
    const stages = error.params?.stages;
    if (Array.isArray(stages) && stages.length) {
      guide.append(
        el('p', {class:'hint', role:'status',
          text:T('以下筛选阶段尚未暂停：{0}',
            stages.map(stage => T(STAGE_LABEL[stage] || stage)).join('、'))}),
        el('p', {class:'hint', text:T('只有任务负责人能暂停筛选阶段。')}),
        el('p', {class:'hint', text:error.params.can_pause
          ? T('您是任务负责人，请在任务流程设置中暂停上述阶段。')
          : T('您不是任务负责人。请联系负责人暂停上述阶段，再返回本页。')}));
    } else {
      guide.append(el('p', {class:'hint', role:'status', text:errorText(error)}));
    }
    guide.append(button('重新检查', () => run(session, () => load(session, session.key)), session.busy, true));
    return guide;
  }

  /* 不是裁决员的成员从旧书签 / 深链接进来（服务器打开会话回 403）：
     一句说明加「返回」，不是报错。 */
  function renderNotArbiterNote(session) {
    const note = el('section', {id:'rf-arbitration-not-arbiter'},
      el('p', {class:'hint', role:'status', text:T('您在此任务中没有裁决员权限。')}));
    note.append(button('返回', () => { dispose(); void go('home', {guarded:true}); }, session.busy));
    return note;
  }

  /* 重载没能放回去的那段理由：它那一条已由他人生效，字亮在这里，可以复制。 */
  function renderKept(session) {
    const note = el('section', {id: 'rf-arbitration-kept', 'data-rf-key': session.kept.key});
    note.append(node('p', '已保留正在编辑的理由，可复制以下内容。', {class:'hint', role:'status'}),
      literal('p', session.kept.text, {class:'rf-arbitration-kept-draft'}));
    note.append(button('知道了', () => { session.kept = null; render(session); }, session.busy));
    return note;
  }

  function navigation(session, index, total) {
    const next = nextPending(session);
    const prev = button('desk.previous', () => session.navigate(-1), session.busy || index === 0);
    const forward = button('desk.next', () => session.navigate(1), session.busy || index + 1 === total);
    prev.id = 'rf-arbitration-prev';
    forward.id = 'rf-arbitration-next';
    const jump = el('input', {class:'input', type:'number', id:'rf-arbitration-jump',
      min:1, max:total, step:1, value:index+1, required:'', disabled:session.busy ? '' : null});
    const locate = () => {
      if (!jump.reportValidity()) return;
      window.RFReadingWorkspace?.progressDock('arbitration')?.close();
      selectItem(session, session.data.items[jump.valueAsNumber - 1].zotero_key);
    };
    jump.addEventListener('keydown', event => {
      if (event.key === 'Enter') { event.preventDefault(); locate(); }
    });
    const size = el('select', {class:'input', id:'rf-arbitration-size', 'aria-label':T('desk.font')},
      ...['normal','large','small'].map(value => node('option','desk.' + value,{value})));
    size.value = session.size || 'normal';
    size.addEventListener('change', () => {
      session.size = size.value;
      body.setAttribute('data-arb-size', size.value);
    });
    const pending = button('desk.todo', () => selectItem(session, next.zotero_key), session.busy || !next);
    return el('div', {class:'arb-navigation'},
      el('div', {class:'rf-reader-pagination'}, prev, literal('span', (index + 1) + ' / ' + total,
        {id:'rf-arbitration-position','aria-live':'polite'}),
        forward, pending),
      el('div', {class:'arb-jump'}, node('label','desk.go',{for:jump.id}), jump,
        button('desk.locate', locate, session.busy), size));
  }

  function render(session, keepCard = false) {
    heading.textContent = T('冲突裁决');
    if (!keepCard) {
      window.RFTranslation?.unmount('arbitration');
      parkControls();
      body.replaceChildren();
    }
    body.setAttribute('aria-busy', String(session.busy));
    footer.replaceChildren();
    footer.hidden = true;
    session.navigate = null;
    /* 卡片不动的时候，工具条和页脚要重画：焦点如果在它们里面的一个控件上，
       画完回到同一个控件上（「暂未生效」面板里则是同一条文献的那颗按钮）。 */
    const active = keepCard ? document.activeElement : null;
    const rowKey = active?.closest?.('.rf-arbitration-pending-row')?.dataset.rfKey || '';
    const again = active && active.id && (toolbar.contains(active) || footer.contains(active)) ? active.id : '';
    const stage = el('select', {class:'input', id:'rf-arbitration-stage', 'aria-label':T('筛选阶段'),
      disabled:session.busy ? '' : null},
      node('option', '初筛裁决', {value:'stage1'}), node('option', '复筛裁决', {value:'stage2'}));
    stage.value = session.stage;
    stage.addEventListener('change', async () => {
      const selected = stage.value;
      stage.disabled = true;
      if (!await flushPersonal(session) || !isCurrent(session)) {
        stage.value = session.stage;
        stage.disabled = false;
        return;
      }
      session.hub?.changeStage();
      session.stage = selected;
      session.key = null;
      session.personal = new Map();
      window.RFReadingWorkspace?.closeFilters?.('arbitration');
      mergeStage.value = stage.value;   /* 重进页面回到这一阶段（位置记忆按阶段记）。 */
      rememberStage(session.stage);     /* 整页刷新以后也回到这一阶段。 */
      session.data = null;
      session.finalized = null;
      session.byPeer = null;
      session.reasons = null;
      session.canManage = false;
      session.expanded = true;
      run(session, () => load(session));
      loadReasons(session);
    });
    const manage = button('管理标签组', () => window.RFArticleTagsManage?.open());
    manage.id = 'rf-arbitration-manage';
    manage.hidden = !window.RFArticleTags?.canManage?.();
    const tools = el('div', {class:'arb-tools'}, stage, manage, criteria);
    const summary = el('div', {class:'arb-summary'}, tools);
    const progressDock = window.RFReadingWorkspace?.progressDock('arbitration');
    progressDock?.detach();
    toolbar.replaceChildren(summary);
    toolbar.hidden = false;
    session.hub?.paint(stage);
    if (!keepCard) {
      if (session.error) {
        if (isPauseRefusal(session.error)) body.append(renderPauseGuide(session, session.error));
        else if (session.error.status === 403) body.append(renderNotArbiterNote(session));
        else body.append(literal('p', errorText(session.error), {role:'alert', class:'mp-error'}),
          button('重新载入裁决会话', () => run(session, () => load(session, session.key))));
      }
      if (session.kept) body.append(renderKept(session));
    }
    const data = session.data;
    if (!data) {
      /* 会话还不在手（刚打开、刚换了阶段、正在重新打开）：列表、状态计数、位置徽标
         一起空下来，不留上一阶段的内容——否则那些旧行点下去只会说「记录不可用」。
         取不到的时候，列表里那一句就是右边那一句。 */
      syncWorkspace();

      /* 会话没到手，状态三个取值不带数（「全部 · 0」读起来像「没有条目」）。 */
      const filters = document.getElementById('rf-reading-list-arbitration')?.querySelector('.rf-reading-filters');
      for (const option of filters?.querySelectorAll('option') || []) {
        option.textContent = option.textContent.replace(/ · 0$/, '');
      }
      if (session.busy) {
        const waiting = node('p', '正在载入当前保存的工作…', {role:'status'});
        globalThis.RFWait?.(waiting);
        body.append(waiting);
      }
      else if (session.error) {
        const empty = document.getElementById('rf-reading-list-arbitration')?.querySelector('.rf-reading-empty');
        if (empty) empty.textContent = session.error.status === 403 ? T('您在此任务中没有裁决员权限。') : errorText(session.error);
      }
      return;
    }
    /* 会话在手：挂上（第一次）并刷新左侧列表——列表、徽标、进度都跟着这一份走。 */
    syncWorkspace();
    const {decided, total, remaining} = data.summary;
    const progress = T('裁决进度 {0} / {1} · 剩余 {2}', decided, total, remaining);
    summary.prepend(el('div', {class:'arb-stats', role:'status'},
      el('strong', {text:T('已裁决') + ' ' + decided + ' / ' + total}),
      el('span', {text:T('待裁决') + ' ' + remaining}),
      el('span', {id:'rf-arbitration-drafts'})));
    toolbar.append(el('progress', {max:Math.max(total, 1), value:decided, 'aria-label':progress}));
    const item = currentItem(session);
    if (item) {
      const index = data.items.indexOf(item);
      session.navigate = offset => {
        const target = data.items[index + offset];
        if (!target) return;
        session.expanded = true;
        selectItem(session, target.zotero_key);
      };
      const nav = navigation(session, index, total);
      toolbar.append(nav);
      const dock = window.RFReadingWorkspace?.progressDock('arbitration');
      if (dock) {
        const jump = nav.querySelector('.arb-jump');
        const track = el('div',{class:'sd-track'},toolbar.querySelector('progress'));
        const panel = el('div',{class:'sd-summary'},summary,track,jump);
        tools.prepend(RFReadingWorkspace.fontMenu(jump.querySelector('select')));
        dock.attach(panel,nav,toolbar);
        nav.append(tools);
      }
      if (!keepCard) {
        const article = renderItem(session, item);
        body.append(article);
        if (!session.busy && session.stage === 'stage1' && item.abstract?.trim()) {
          const paper = article.querySelector('.arb-paper');
          window.RFTranslation?.mount(paper, article.querySelector('.arb-side'), paper, {
            item,
            active:() => isCurrent(session) && session.stage === 'stage1' && session.key === item.zotero_key
          });
        }
        // Insert private marks in the scrollable column. Sealed items show only the saved tags.
        if (!session.busy)
          window.RFArticleTags?.showCard('arbitration', item, {readOnly: isFinalized(session, item)});
        saveMessage(session, workingCopy(session));
      }
      updateDraftStatus(session);
    } else if (!keepCard) {
      body.append(node('p', '当前阶段没有待裁决的分歧。', {class:'hint', role:'status'}));
    }
    if (data.status === 'completed') {
      footer.append(el('span', {class:'hint', role:'status', text:T('仲裁已归档 · 记录 #{0}', data.snapshot_id)}),
        button('查看或导出仲裁记录', () => viewRecord(session), session.busy));
    } else {
      const archive = button('完成并归档仲裁', () => session.hub ? session.hub.confirmArchive() : finish(session),
        session.busy || remaining > 0, true);
      archive.hidden = remaining > 0;
      footer.append(archive);
    }
    /* 团队任务：归档过但还没在团队流程里生效的裁决（个人任务的返回值没有 workflow）。
       这个数能点开——是哪些条、每条什么原因、该怎么办；面板在同目录的
       arbitration_pending.js 里（本页载入），没载到时照旧只显示一句话。 */
    const notSealed = Object.keys(data.workflow?.pending || {}).length;
    const opened = notSealed && window.RFArbitrationPending?.footer(footer, {
      owner:session, stage:session.stage, data, count:notSealed, busy:session.busy,
      redraw: () => render(session),
      /* 筛选意见变了的那一条：重新打开会话（服务器把它放回待裁决），停在它上面。 */
      jump: key => run(session, () => load(session, key))});
    const pendingHint = notSealed && !opened && RFServerMessage('team.arbitration_seal_pending', {n:notSealed});
    if (pendingHint) footer.append(literal('p', pendingHint, {class:'hint', role:'status'}));
    footer.hidden = false;
    if (rowKey) footer.querySelector(`.rf-arbitration-pending-row[data-rf-key="${rowKey}"] button`)
      ?.focus({preventScroll:true});
    else if (again && !toolbar.contains(active)) document.getElementById(again)?.focus({preventScroll:true});
  }

  function dispose() {
    window.RFTranslation?.unmount('arbitration');
    stopAsking();
    if (view) {
      view.hub?.dispose();
      for (const entry of view.personal.values()) clearTimeout(entry.timer);
      view.controller.abort();
      clearPdf(view);
      view = null;
    }
    if (workspaceMounted) syncWorkspace(); /* 会话没了：列表跟着清空。 */
    parkControls();
    body.removeAttribute('data-arb-size');
    body.replaceChildren();
    body.removeAttribute('aria-busy');
    window.RFReadingWorkspace?.progressDock('arbitration')?.detach();
    toolbar.replaceChildren();
    toolbar.hidden = true;
    footer.replaceChildren();
    footer.hidden = true;
  }

  /* 整页刷新以后回到上次停的那个阶段：按用户 + 任务记在本机（位置记忆的同一套口径）。
     没记过，或记的不是这一页给的两个阶段之一，就从初筛裁决开始。 */
  const STAGE_MEMORY = 'rf.conflict-stage.v1:';
  const stageScope = () => S.user?.user_id && S.task?.task_id
    ? STAGE_MEMORY + JSON.stringify([S.user.user_id, S.user.username, S.task.task_id]) : '';
  const rememberedStage = () => {
    try {
      const stage = localStorage.getItem(stageScope());
      return stage === 'stage1' || stage === 'stage2' ? stage : '';
    } catch (_) { return ''; }
  };
  const rememberStage = stage => {
    try { if (stageScope()) localStorage.setItem(stageScope(), stage); } catch (_) { /* 记不下也不碍事 */ }
  };

  function syncPage() {
    if (view && !isCurrent(view)) dispose();
    if (S.page !== 'arbitration' || view) return;
    if (!canEnter()) {
      if (S.user) void go('home', {guarded:true});
      return;
    }
    if (!available() && !hub?.enabled()) {
      if (!body.firstChild) {
        const waiting = node('p', '正在载入当前保存的工作…', {role:'status'});
        globalThis.RFWait?.(waiting);
        body.append(waiting);
      }
      return;
    }
    const stage = rememberedStage() || mergeStage.value;
    mergeStage.value = stage;
    rememberStage(stage);
    const taskPath = taskApi();
    const session = view = {controller:new AbortController(), taskPath,
      path:taskPath + '/screening-arbitrations/session', taskId:S.task.task_id,
      stage, userId:S.user.user_id, busy:false, reason:'', personal:new Map(),
      reasonRequest:0, reasons:null, canManage:false, navigate:null, expanded:true};
    if (hub?.enabled()) {
      session.hub = hub.open(session, {
        page, toolbar, criteria, body, isCurrent, selectItem, flushPersonal, restoreChoice, hasDraft,
        finish, render, clearPdf, load, run, readReveal, place, errorText, dispose
      });
    }
    heading.focus({preventScroll:true});
    loadReasons(session);
    askAgain(session);
    void run(session, () => load(session));
  }

  launch.addEventListener('click', async () => {
    if (available() && !mergeBusy) await go('arbitration');
  });

  document.addEventListener('keydown', event => {
    const session = view;
    if (session?.hub && !session.hub.reading()) return;
    if (!session || !isCurrent(session) || session.busy || window.RFModalActive?.() || document.querySelector('dialog[open]') ||
        event.defaultPrevented || event.isComposing || event.repeat ||
        event.altKey ||
        (!page.contains(event.target) && event.target !== document.body)) return;
    const filters = document.getElementById('rf-reading-conditions-arbitration');
    if (event.shiftKey) {
      if (event.ctrlKey || event.metaKey || event.keyCode === 229 || filters?.hidden === false ||
          !['ArrowUp','ArrowDown'].includes(event.key)) return;
      const reason = page.querySelector('select#rf-arbitration-reason:enabled');
      if (!reason || !reason.getClientRects().length || event.target.isContentEditable ||
          (event.target !== reason && event.target.closest('input,textarea,select,[role="textbox"]'))) return;
      // Follow the normal draft change path. Never activate Save to library or submit a ruling.
      event.preventDefault();
      const choices = [...reason.options].filter(option =>
        option.value && option.value !== SAVE_REASON_VALUE && !option.disabled && !option.hidden);
      const index = choices.indexOf(reason.selectedOptions[0]);
      const next = choices[index < 0 ? 0 : index + (event.key === 'ArrowDown' ? 1 : -1)];
      if (next) {
        reason.focus({preventScroll:true});
        reason.value = next.value;
        reason.dispatchEvent(new Event('change',{bubbles:true}));
      }
      return;
    }
    if (filters?.hidden === false) {
      if (event.key === 'Escape') {
        event.preventDefault();
        window.RFReadingWorkspace?.closeFilters?.('arbitration');
        controls[1]?.focus({preventScroll:true});
      }
      return;
    }
    const openList = controls[0]?.getAttribute?.('aria-expanded') === 'true';
    if (openList && event.key === 'Escape') {
      event.preventDefault();
      controls[0].click();
      return;
    }
    if (openList && window.matchMedia?.('(max-width:999px)').matches) return;
    if (event.ctrlKey || event.metaKey) {
      if (event.key === 'Enter') {
        event.preventDefault();
        page.querySelector('#rf-arbitration-confirm')?.click();
      }
      return;
    }
    if (event.key === 'Escape' && session.excluding) {
      event.preventDefault();
      closeReason(session);
      return;
    }
    if (event.target.closest('input,textarea,select,[contenteditable]')) return;
    if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
      event.preventDefault();
      session.navigate?.(event.key === 'ArrowRight' ? 1 : -1);
      return;
    }
    if (session.data?.status !== 'open') return;
    const item = currentItem(session);
    if (!item || (item.status !== 'pending' && !session.editing)) return;
    if (event.key === '1') { event.preventDefault(); choose(session, 'include'); }
    if (event.key === '3') { event.preventDefault(); choose(session, 'exclude'); }
  });
  for (const event of ['reviewflow:task-context-changed', 'reviewflow:workspace-changed']) {
    document.addEventListener(event, () => {
      window.RFArbitrationReader.sync();
    });
  }
  /* 人回到这个标签页或这个窗口：别人这时候多半已经动过，马上问一回；刚问过
     （十秒内）不重复问。 */
  function cameBack() {
    const session = view;
    if (!session || !isCurrent(session) || document.visibilityState !== 'visible') return;
    askAgain(session);
    if (Date.now() - (session.asked || 0) < 10000) return;
    void refresh(session).catch(() => {});
  }
  document.addEventListener('visibilitychange', cameBack);
  window.addEventListener?.('focus', cameBack);
  document.addEventListener('reviewflow:language-changed', () => {
    if (view && isCurrent(view)) render(view);
    else if (S.page === 'arbitration' && canEnter()) {
      dispose();
      syncPage();
    }
  });
  /* 「暂未生效」的面板在同目录的 arbitration_pending.js 里，由这里载入：载到以前
     （或者载不到时）页脚只显示一句话；载到时这一页正开着，就照新的画一次。 */
  if (!window.RFArbitrationPending && document.createElement) {
    try {
      const panel = document.createElement('script');
      panel.src = './arbitration_pending.js?v=20261228-reading-zh';
      panel.async = true;
      panel.onload = () => { if (view && isCurrent(view)) render(view); };
      (document.head || document.documentElement).append(panel);
    } catch (error) { /* 载不到：页脚照旧只显示一句话。 */ }
  }
  window.RFArbitrationReader.sync();
})();
