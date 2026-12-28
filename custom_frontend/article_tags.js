/* 文献标签在页面上的部分：阅读卡上的标签区（摘要下面、决定行上面）、题名下面的已选标签、
   列表每一行上的标签。定义和每个人打的标签都在服务器上（custom_backend/article_tags_api）：
   标签组全任务共用，标记每人一份、只看得到自己的。筛选面板里的「标签」组在 reading_filters.js。

   什么时候什么都不出现：服务器的开关关着（进入应用时从 /api/runtime 读一次）、任务里没有
   还在用的标签组、或者定义读不到。其余代码都在本文件里；页面和阅读工作区各留一行挂钩。

   三个页面：初筛、复筛、冲突裁决。裁决页上的标签是裁决员自己的那一份，和两位筛选员的无关：
     标签区挂在裁决卡的摘要下面（已经生效的条目没有勾选框，只有题名下那一行）；
     列表的条目全在页面内存里，所以每一行的标签一次读回（listTags），「标签」组的数量也
     从这些行里数出来（counted），搜索只看这些标签名——筛选员的标签只在结论以后、由
     「原筛选决定」面板拿出来显示（chips）。 */
(() => {
  'use strict';
  const pages = ['screen', 'fulltext', 'arbitration'];
  const rowLimit = 3;
  const definitionsAfter = 60000;
  /* 裁决页存标签时报给服务器的阶段：``arbitration``（裁决员个人的一份标记，
     服务器按裁决资格放行）；初筛、复筛照旧报 screen / fulltext。 */
  const stageOf = page => page;
  let switchedOn = false;
  let definitions = null;            // {scope, groups}
  let definitionsFlight = null;
  const blocks = new Map();          // page → the tag block on the reading card of that page
  const rowOf = new WeakMap();       // report → its row in the list
  const unread = new Map();          // page → reports whose tags are not read yet
  const listed = new Map();          // page → every report of a list kept in the page's memory
  const listing = new Map();         // page → the read of those tags that is on its way
  let unreadTimer = 0;
  let lastChange = null;             // {page, key, undo}: what "undo" sends back
  // The arbitration inspector undoes only changes made on the displayed reference.
  // Replace the map on a context switch so late replies cannot populate a new task.
  let tagHistory = new Map();
  // Removing an inactive tag is allowed. Its inverse would be a forbidden addition.
  function canRestore(change) {
    return !change?.undo.add?.length || change.undo.add.every(id =>
      activeGroups().some(group => group.tags.some(tag => tag.active && tag.tag_id === id)));
  }
  function updateUndo(state) {
    if (state.page !== 'arbitration') {
      if (!canRestore(lastChange)) lastChange = null;
      state.undo.hidden = lastChange?.page !== state.page;
      state.undo.disabled = state.busy > 0 || state.failed;
      return;
    }
    const history = tagHistory.get(state.key);
    while (history?.length && !canRestore(history.at(-1))) history.pop();
    state.undo.hidden = false;
    state.undo.disabled = state.busy > 0 || state.failed || !history?.length;
  }
  const tagsPath = () => taskApi() + '/article-tags';
  const scopeNow = () => JSON.stringify([S.user?.user_id || '', S.task?.task_id || '']);
  const activeGroups = () => (definitions?.groups || []).filter(group => group.active);

  /* The groups of the open task and the signed-in reader. A minute after they were read they are
     read again on the next card (another window may have added a group); a read that fails leaves
     what was read before. A first read that fails answers null: nothing shows. */
  function definitionsFor(force = false) {
    const scope = scopeNow();
    /* No task open: there are no groups to read (the page asks nothing of a task that is not there). */
    if (!S.task) return Promise.resolve(null);
    if (!force && definitions?.scope === scope && Date.now() - definitions.at < definitionsAfter) return Promise.resolve(definitions);
    if (!force && definitionsFlight?.scope === scope) return definitionsFlight.promise;
    const flight = {scope};
    flight.promise = api(tagsPath() + '/definitions').then(result => {
      if (flight !== definitionsFlight) return null;
      if (flight.scope === scopeNow()) {
        const previous = definitions;
        definitions = {scope, groups: Array.isArray(result.groups) ? result.groups : [],
          canManage: result.can_manage === true, at: Date.now()};
        panelEntries();
        if (!force && previous?.scope === scope && JSON.stringify(previous.groups) !== JSON.stringify(definitions.groups)) {
          notifyDefinitions();
        }
      }
      return definitions?.scope === scope ? definitions : null;
    }, () => {
      if (flight !== definitionsFlight || definitions?.scope !== scope) return null;
      if (force) { definitions.at = 0; return null; }
      definitions.at = Date.now();
      return definitions;
    }).finally(() => { if (definitionsFlight === flight) definitionsFlight = null; });
    definitionsFlight = flight;
    return flight.promise;
  }

  /* What the server says about the tags of a report, in the order of the task's groups.
     ``marks`` is what a read answers (tags with their names) or the ids of what is saved. */
  function describe(marks) {
    const idOf = tag => typeof tag === 'string' ? tag : tag.tag_id;
    const byId = new Map((Array.isArray(marks) ? marks : []).map(tag => [idOf(tag), tag]));
    const known = new Map((definitions?.groups || []).flatMap(group =>
      group.tags.map(tag => [tag.tag_id, {tag_id: tag.tag_id, group_id: group.group_id,
        group_name: group.name, export_name: group.export_name, name: tag.name,
        active: tag.active, group_active: group.active}])));
    const tags = [...byId.keys()].map(id => known.get(id) || byId.get(id));
    if (!definitions) return tags;
    const rank = new Map(definitions.groups.flatMap((group, at) =>
      group.tags.map((tag, index) => [tag.tag_id, [group.position ?? at, tag.position ?? index]])));
    return tags.sort((one, other) => {
      const a = rank.get(idOf(one)) || [Infinity, 0], b = rank.get(idOf(other)) || [Infinity, 0];
      return a[0] - b[0] || a[1] - b[1];
    });
  }
  const isOn = tag => !!(tag.active && tag.group_active);
  const named = tag => tag.group_name + ': ' + tag.name + (isOn(tag) ? '' : '（' + T('已停用') + '）');

  /* ---- The reading card ---- */
  /* Where the block sits. On the two cards with an abstract (the screening card, the arbitration
     card) it goes under the abstract, before the row that follows it; on the full-text page above
     the decision row. META: the cards that have a line of picked tags under their title. */
  const HOST = {screen: '#scrBody .scr-decisions', fulltext: 'section[data-p="fulltext"] .ft-decide',
    arbitration: '#rf-arbitration-card .rf-arbitration-card-actions'};
  const META = {screen: '#scrBody .scr-meta', arbitration: '#rf-arbitration-card .scr-meta'};
  const hostOf = page => HOST[page] ? document.querySelector(HOST[page]) : null;

  function block(page) {
    let state = blocks.get(page);
    if (state) return state;
    const inspector = page === 'arbitration';
    const title = el('strong', {id: 'rf-tags-title-' + page, text: T(inspector ? 'desk.tags' : '标签')});
    /* The way to the page that manages the groups: on show for a reader the server lets manage them. */
    const manage = el('button', {type: 'button', class: 'btn b-out sm rf-tags-manage', text: T('管理标签组'), hidden: ''});
    manage.addEventListener('click', () => window.RFArticleTagsManage?.open?.());
    const undo = el('button', {type: 'button', class: 'btn b-out sm rf-tags-undo',
      text: T(inspector ? 'desk.undo' : '撤销刚才的修改'), hidden: ''});
    const groups = el('div', {class: 'rf-tags-groups', 'data-rf-verbatim': ''});
    const caption = inspector ? el('button', {type:'button', class:'btn arb-fold',
      'aria-expanded':'true', 'aria-controls':'arb-tag-groups'}, title) : title;
    if (inspector) {
      groups.id = 'arb-tag-groups';
      caption.addEventListener('click', () => {
        groups.hidden = !groups.hidden;
        caption.setAttribute('aria-expanded', String(!groups.hidden));
      });
    }
    const status = el('p', {class: 'rf-tags-status', role: 'status', hidden: ''});
    const node = el('section', {class: 'rf-tags', 'aria-labelledby': title.id, hidden: ''},
      el('div', {class: 'rf-tags-head'}, caption, manage, undo), groups, status);
    state = {page, node, caption, title, manage, undo, groups, status, key: '', article: null, ticket: 0,
      marks: new Set(), built: '', chain: Promise.resolve(), busy: 0, failed: false, inputs: new Map()};
    undo.title = undo.textContent;
    undo.addEventListener('click', () => undoLast(state));
    /* The number keys decide and Shift with an arrow picks a reason wherever the focus is on the card.
       On a box of this block the page would take the focus for a text field and do nothing, so the
       key is handed on as if it was pressed on the card itself. Boxes keep Tab and Space. */
    node.addEventListener('keydown', event => {
      if (event.rfTagsRelay || event.defaultPrevented || event.isComposing || event.keyCode === 229 ||
          event.ctrlKey || event.metaKey || event.altKey) return;
      const decides = ['1', '2', '3'].includes(event.key);
      const picksReason = event.shiftKey && /^Arrow(Up|Down|Left|Right)$/.test(event.key);
      if (!decides && !picksReason) return;
      event.preventDefault();
      event.stopPropagation();
      const again = new KeyboardEvent('keydown', {key: event.key, code: event.code,
        shiftKey: event.shiftKey, bubbles: true, cancelable: true});
      again.rfTagsRelay = true;
      node.dispatchEvent(again);
    });
    blocks.set(page, state);
    return state;
  }

  /* What the block shows: the groups that have a tag in use and, only while this report carries a
     mark on them, a tag or a whole group that is out of use (or a group without a tag in use). Such
     a tag is a grey ticked box that can only be unticked: once it is, it does not come back. */
  function rowsOf(state) {
    const carries = group => group.tags.some(tag => state.marks.has(tag.tag_id));
    return (definitions?.groups || [])
      .filter(group => (group.active && group.tags.some(tag => tag.active)) || carries(group))
      .map(group => [group, group.tags.filter(tag => (group.active && tag.active) || state.marks.has(tag.tag_id))]);
  }
  const viewOf = (tag, group) => ({...tag, group_name: group.name, group_active: group.active});

  function showDefinitions(group, tags) {
    const dialog = el('dialog', {class:'rf-tags-dialog arb-definitions', 'aria-label':group.name});
    const close = el('button', {type:'button', class:'btn b-out sm', text:T('关闭'),
      onclick:() => dialog.close()});
    dialog.append(el('header', {}, el('h2', {'data-rf-verbatim':'',text:group.name}), close),
      el('dl', {}, tags.map(tag => [el('dt', {'data-rf-verbatim':'',text:tag.name}),
        el('dd', {'data-rf-verbatim':'',text:tag.definition || '—'})])));
    dialog.addEventListener('close', () => dialog.remove(), {once:true});
    document.body.append(dialog);
    dialog.showModal();
  }

  function build(state) {
    const rows = rowsOf(state);
    const signature = JSON.stringify(rows.map(([group, tags]) => [group.group_id, group.name, group.selection, group.active,
      tags.map(tag => [tag.tag_id, tag.name, tag.active, tag.definition])]));
    // The screening card disables its buttons while moving between records.
    // Rebuild the definition buttons along with the other disabled controls.
    if (state.built === signature && !state.manage.disabled) return;
    state.built = signature;
    state.inputs.clear();
    state.groups.replaceChildren(...rows.map(([group, tags]) => {
      const name = el('span', {class: 'rf-tags-group-name', id: 'rf-tags-group-' + state.page + '-' + group.group_id,
        text: group.name, title: group.name});
      const options = tags.map(tag => {
        const locked = !isOn(viewOf(tag, group));
        const input = el('input', {type: 'checkbox', 'data-tag-id': tag.tag_id});
        input.addEventListener('change', () => toggle(state, group, tag, input.checked));
        state.inputs.set(tag.tag_id, input);
        const words = T('已停用');
        if (locked) {
          input.setAttribute('aria-label', tag.name + '（' + words + '）');
          return el('label', {class: 'rf-tags-option is-locked', title: named(viewOf(tag, group))},
            input, el('span', {text: tag.name}), el('small', {text: words}));
        }
        return el('label', {class: 'rf-tags-option'}, input, el('span', {text: tag.name}));
      });
      const header = el('div', {class:'arb-caption'}, name,
        el('button', {type:'button',class:'btn',text:T('desk.define'),
          onclick:()=>showDefinitions(group,tags)}));
      return el('div', {class: 'rf-tags-group', role: 'group', 'aria-labelledby': name.id}, header,
        el('span', {class: 'rf-tags-options'}, ...options));
    }));
  }

  /* How many groups the block shows: three rows on a wide card, two groups (each on two rows) on a
     narrow one. The rest scrolls inside. The limit is measured from the rows themselves, so the cut
     always falls between two rows whatever the font or the direction of writing. With few groups
     there is no limit: the block is as short as its rows. Measured once the block is on show: a
     hidden block has no layout to measure. */
  function cap(state) {
    if (state.page === 'arbitration') return;
    const rows = [...state.groups.children];
    const shown = matchMedia('(max-width: 480px)').matches ? 2 : 3;
    state.groups.style.maxHeight = rows.length > shown ? rows[shown].offsetTop - rows[0].offsetTop + 'px' : '';
  }

  /* The boxes show what is saved (or, until the server answers, what was just ticked). The rows
     are made first: a tag that was just taken off while it is out of use leaves the block. */
  function sync(state) {
    build(state);
    for (const [id, input] of state.inputs) {
      input.checked = state.marks.has(id);
      input.disabled = state.failed;
    }
    state.node.classList.toggle('is-saving', state.busy > 0);
    state.node.setAttribute('aria-busy', String(state.busy > 0));
    updateUndo(state);
    state.manage.hidden = !canManage();
    /* While the page draws the next report it switches every control of the card off and then
       puts this block back as it is: the button is switched on again here. */
    state.manage.disabled = false;
    state.node.hidden = false;
    cap(state);
    paintPicked(state);
    panelEntries();
    if (!state.busy && !state.failed && !state.groups.children.length &&
        (state.page === 'arbitration' || !canManage())) state.node.remove();
  }

  /* Who may manage the groups of the open task: what the server said with the groups. Off, unread
     or another task: nobody (the server would refuse all the same). */
  const canManage = () => !!(switchedOn && definitions?.scope === scopeNow() && definitions.canManage);
  const groupsNow = () => definitions?.scope === scopeNow() ? definitions.groups : [];

  /* The way to the page that manages the groups at the end of every filter panel: the one place a
     reader who may manage them finds it while the task has no group yet. */
  function panelEntries() {
    const allowed = canManage();
    const entry = document.getElementById('rf-arbitration-manage');
    if (entry) entry.hidden = !allowed;
    for (const page of pages) {
      const panel = document.getElementById('rf-reading-conditions-' + page);
      if (!panel) continue;
      let line = panel.querySelector(':scope > .rf-reading-tag-manage');
      if (!line && (!switchedOn || !definitions)) continue;
      if (!line) {
        const button = el('button', {type: 'button', class: 'btn b-out sm rf-tags-manage', text: T('管理标签组')});
        button.addEventListener('click', () => window.RFArticleTagsManage?.open?.());
        line = el('div', {class: 'rf-reading-tag-manage'}, button);
        panel.append(line);
      }
      line.hidden = !allowed;
      line.querySelector('.rf-tags-manage').textContent = T('管理标签组');
    }
  }

  /* The groups changed: every block on show follows them; a card whose task has a group in use
     now gets its block. */
  function follow() {
    for (const state of blocks.values()) {
      if (!state.key) continue;
      if (state.node.isConnected && !state.node.hidden) {
        sync(state);
      } else if (rowsOf(state).length && hostOf(state.page)?.isConnected) showCard(state.page, state.article, {readOnly: state.readOnly});
    }
    panelEntries();
  }

  /* A change that was sent for the report that was on show before this one: only the undo
     button and the waiting state of the block follow it. */
  function syncMoved(state) {
    state.node.classList.toggle('is-saving', state.busy > 0);
    state.node.setAttribute('aria-busy', String(state.busy > 0));
    updateUndo(state);
  }

  function hide(state) {
    state.node.hidden = true;
    state.node.removeAttribute('aria-busy');
    const meta = META[state.page] && document.querySelector(META[state.page]);
    const picked = meta?.nextElementSibling;
    if (picked?.classList.contains('rf-tags-picked')) picked.hidden = true;
  }

  // A replacement record can fail to load before showCard is called. Retire the
  // previous record and its pending reads as soon as navigation starts.
  function clearCard(page) {
    const state = blocks.get(page);
    if (!state) return;
    state.ticket++;
    state.key = '';
    state.article = null;
    state.marks.clear();
    hide(state);
    state.node.remove();
  }

  /* What the page asks for when it draws a report: the block under the abstract (or above the
     decision row of the full-text page) with this report's tags. ``readOnly``: a report the reader
     may no longer change (its arbitration is in effect) gets no block with boxes, only the line
     of its tags under the title. */
  async function showCard(page, article, {readOnly = false} = {}) {
    if (!pages.includes(page)) return;
    const state = block(page), host = hostOf(page);
    clearCard(page);
    if (!host) return;
    const ticket = state.ticket, key = article?.zotero_key || '';
    Object.assign(state, {key, article, marks: new Set(), failed: false, readOnly});
    state.status.hidden = true;
    state.status.textContent = '';
    /* Off, or no report on show: nothing of the tags is in the page. */
    if (!switchedOn || !key) return;
    const place = () => {
      if (ticket !== state.ticket || !host.isConnected) return false;
      if (!readOnly) { if (page === 'fulltext') host.prepend(state.node); else host.before(state.node); }
      return true;
    };
    if (page === 'arbitration' && state.busy) await state.chain;
    if (!await definitionsFor() || !place()) return;
    // Managers can create the first group directly on an empty screening card.
    const showManager = page !== 'arbitration' && !readOnly && canManage();
    if (!definitions?.groups.length) {
      if (showManager) sync(state);
      else { state.node.remove(); panelEntries(); }
      return;
    }
    let marks;
    const awaiting = state.marks;
    try { marks = (await api(tagsPath() + '/marks/' + encodeURIComponent(key))).tags; }
    catch (error) {
      if (readOnly || awaiting !== state.marks || !place()) return;
      build(state);
      state.failed = true;
      state.status.textContent = error.message;
      state.status.hidden = false;
      sync(state);
      return;
    }
    if (awaiting !== state.marks || !place()) return;
    state.marks = new Set((Array.isArray(marks) ? marks : []).map(tag => tag.tag_id));
    if (readOnly) { panelEntries(); paintPicked(state); return; }
    if (!rowsOf(state).length && !showManager) { state.node.remove(); return; }
    build(state);
    /* Another report: the groups start from their first row. */
    state.groups.scrollTop = 0;
    sync(state);
  }

  /* The server refused a tag that was ticked: it may have been stopped a moment ago. The groups are
     read again at once, so the block shows what can still be ticked. */
  function reread() {
    if (definitions) definitions.at = 0;
    definitionsFor().then(fresh => { if (fresh) follow(); });
  }

  /* What the block says about a refusal of the server. Some refusals name the reason by its code
     alone and carry no sentence (the task is read-only, the stage is paused, the report is not
     eligible for its stage or outside its sources, its full text was not retrieved): the request
     helper of the page can only say the status number then. The block says the sentence the page
     has for that code (workflow_controls.js, the one under the read-only form of the coding page
     too). A refusal the server words itself is said as the server said it. ``stage`` only matters
     for the one code whose sentence depends on it. */
  function refusal(error, stage) {
    if (error.code === 'task_read_only') return T('任务现在是只读的，改不了标签。');
    const onlyStatus = error.message === T('请求失败（{0}）', error.status);
    const reason = onlyStatus && error.code && window.WorkflowControls ? window.WorkflowControls.reason(error.code, stage) : '';
    return reason && reason !== error.code ? reason : error.message;
  }

  /* One change of one report. The box shows the tick at once; the server's answer is what counts:
     on a refusal the tick goes back and the block says why. */
  function send(state, key, body, {rollback, undoed} = {}) {
    const owner = tagHistory;
    const history = state.page === 'arbitration' ? owner : null;
    const path = tagsPath() + '/marks/' + encodeURIComponent(key);
    state.busy++;
    sync(state);
    state.chain = state.chain.then(async () => {
      try {
        if (owner !== tagHistory) return;
        const result = await api(path, {method: 'PUT', body});
        if (owner !== tagHistory) return;
        const change = {page:state.page, key, undo:result.undo};
        if (undoed) {
          if (history) {
            const stack = history.get(key);
            if (stack?.at(-1) === undoed) stack.pop();
          } else lastChange = null;
        } else if (result.undo?.add?.length || result.undo?.remove?.length) {
          if (history && canRestore(change)) {
            const stack = history.get(key) || [];
            stack.push(change);
            if (stack.length > 20) stack.shift();
            history.set(key, stack);
          } else if (!history) lastChange = canRestore(change) ? change : null;
        }
        settle(state, key, result.after?.tag_ids || []);
      } catch (error) {
        if (owner !== tagHistory) return;
        const unavailable = error.errorCode === 'article_tags_tag_unavailable';
        if (undoed && !history && !unavailable) lastChange = undoed;
        if (unavailable) {
          const stack = history?.get(key);
          if (undoed && stack?.at(-1) === undoed) stack.pop();
          reread();
        }
        if (state.key !== key) return;
        rollback?.();
        state.status.textContent = (rollback ? T('标签没有保存，已改回原来的样子。') + ' ' : '') + refusal(error, state.page);
        state.status.hidden = false;
      } finally {
        state.busy--;
        if (owner === tagHistory) {
          if (state.key === key && !state.readOnly) sync(state); else syncMoved(state);
        }
      }
    });
  }

  function toggle(state, group, tag, checked) {
    if (!state.key || !state.node.isConnected || state.node.hidden || state.failed || state.readOnly) return;
    /* A tag that is out of use can only be taken off this report, never put on. */
    if (checked && !isOn(viewOf(tag, group))) { sync(state); return; }
    const add = [], remove = [];
    if (checked) add.push(tag.tag_id); else remove.push(tag.tag_id);
    for (const id of remove) state.marks.delete(id);
    for (const id of add) state.marks.add(id);
    state.status.hidden = true;
    send(state, state.key, {stage: stageOf(state.page), add, remove}, {rollback: () => {
      for (const id of add) state.marks.delete(id);
      for (const id of remove) state.marks.add(id);
    }});
  }

  function undoLast(state) {
    const inspector = state.page === 'arbitration';
    const change = inspector ? tagHistory.get(state.key)?.at(-1) : lastChange;
    if (!state.key || state.node.hidden || !change || change.page !== state.page || state.busy || state.failed) return;
    if (inspector) {
      state.groups.hidden = false;
      state.caption.setAttribute('aria-expanded', 'true');
      state.status.hidden = true;
    } else lastChange = null;
    send(state, change.key, change.undo, {undoed: change});
  }

  /* The server saved a change: the list row shows the tags now, and a list narrowed by tags asks
     the server again (a report whose tags no longer match leaves it). */
  function settle(state, key, ids) {
    const tags = describe(ids);
    if (state.key === key) state.marks = new Set(ids);
    window.RFReadingWorkspace?.tagsChanged?.(state.page, key, tags);
  }

  /* The picked tags under the title of the title/abstract card and of the arbitration card; a chip
     opens the filter panel. The arbitration card shows the line without the block while the report
     can no longer be changed. */
  function paintPicked(state) {
    const meta = META[state.page] ? document.querySelector(META[state.page]) : null;
    if (!meta || (state.node.hidden && !state.readOnly)) return;
    let line = meta.nextElementSibling;
    if (!line?.classList.contains('rf-tags-picked')) {
      line = el('div', {class: 'rf-tags-picked', 'data-rf-verbatim': ''});
      meta.after(line);
    }
    const tags = describe([...state.marks]);
    line.replaceChildren(...tags.map(tag => {
      const chip = el('button', {type: 'button', class: 'chip rf-tags-chip' + (isOn(tag) ? '' : ' is-off'),
        title: named(tag), 'aria-label': named(tag)});
      chip.append(el('span', {text: tag.name}));
      chip.addEventListener('click', () => window.RFReadingWorkspace?.openFilters?.(state.page));
      return chip;
    }));
    line.hidden = !tags.length;
  }

  /* ---- The chips of the tags somebody else tagged ---- */
  /* What a screener tagged, for the panel of the original screening decisions of the conflict page:
     the chips of the title line, not buttons, with a word in front that says whose they are. Only
     the page hands them over, and only once the arbitrator has concluded on the report; this file
     reads the tags of nobody but the reader. */
  function chips(tags, whose) {
    const list = Array.isArray(tags) ? tags : [];
    if (!list.length) return null;
    const line = el('span', {class: 'rf-screener-tags', 'data-rf-verbatim': ''});
    line.append(el('span', {class: 'rf-screener-tags-lead', text: T('标签') + ':'}));
    for (const tag of describe(list)) {
      line.append(el('span', {class: 'chip rf-tags-chip' + (isOn(tag) ? '' : ' is-off'), title: named(tag),
        'aria-label': [whose, T('标签'), named(tag)].filter(Boolean).join(' · '), text: tag.name}));
    }
    return line;
  }

  /* ---- The option of the export page ---- */
  /* "Export the tags" under the export buttons of the decisions: off every time the page is
     opened, and on show only while the switch is on. Ticked, the decisions export asks the server
     for the tags of the reader (what the file then holds is the server's business). */
  const exportTags = new Set();
  function exportOption() {
    for (const [stage, button, id] of [
      ['screen', 'dlDecisions', 'rf-tags-export'],
      ['fulltext', 'dlDecisions2', 'rf-tags-export-fulltext']
    ]) {
      const anchor = document.getElementById(button)?.parentElement;
      let label = document.getElementById(id);
      if (!label && anchor) {
        const box = el('input', {type: 'checkbox'});
        box.addEventListener('change', () => {
          if (box.checked && switchedOn) exportTags.add(stage);
          else exportTags.delete(stage);
        });
        label = el('label', {class: 'rf-tags-export', id}, box, el('span', {}));
        anchor.after(label);
      }
      if (!label) continue;
      label.lastElementChild.textContent = T('同时导出本人添加的文献标签');
      label.querySelector('input').checked = exportTags.has(stage);
      label.hidden = !switchedOn;
    }
  }
  /* What the decisions export asks in addition: nothing unless the option is ticked. */
  function exportQuery(stage = 'screen') {
    return exportTags.has(stage) && switchedOn ? (typeof scrQ === 'function' && scrQ() ? '&' : '?') + 'with_tags=true' : '';
  }

  /* ---- The rows of the list ----
     A list the server filtered carries the tags on its rows. The plain list does not, so the tags
     of its rows are read in one request and kept for the report until the queue is loaded again.
     A list the page keeps in memory (the conflict page) has its rows read as a whole (listTags). */
  function rowTags(item, article, page) {
    if (!switchedOn || !article) return;
    rowOf.set(article, item);
    const tags = Array.isArray(article.tags) ? article.tags : article.articleTags;
    if (tags) return drawRow(item, tags);
    /* Its list reads the tags of all its rows at once; the row is drawn again when they are in. */
    if (listed.has(page)) return;
    let bucket = unread.get(page);
    if (!bucket) unread.set(page, bucket = new Set());
    bucket.add(article);
    clearTimeout(unreadTimer);
    unreadTimer = setTimeout(readUnread, 0);
  }

  /* The tags of every row of a list the page keeps in memory: the reader's own, read at once (200
     reports to a request) and kept on the report. Asked again only for reports whose tags are not
     read yet. Once an answer is in, the list is told: its rows show the tags, and the counts of the
     tag groups of the filter panel are worked out from them. Never answers a tag of anybody else. */
  async function listTags(page, articles) {
    listed.set(page, articles);
    /* The same list asked for again while its read is on its way: that read answers both. */
    const flight = listing.get(page);
    if (flight?.articles === articles) return flight.promise;
    const own = {articles, promise: null};
    own.promise = readList(page, articles)
      .finally(() => { if (listing.get(page) === own) listing.delete(page); });
    listing.set(page, own);
    return own.promise;
  }

  async function readList(page, articles) {
    if (!switchedOn) return;
    const pending = articles.filter(article => article.zotero_key && !Array.isArray(article.articleTags));
    if (!pending.length) return;
    if (!await definitionsFor() || listed.get(page) !== articles) return;
    /* A task that never had a tag group has nothing to read, as with the tags of the card. */
    if (!(definitions?.groups || []).length) return;
    for (let at = 0; at < pending.length; at += 200) {
      const part = pending.slice(at, at + 200);
      try {
        /* readOnly：只读（用 POST 只是因为键放不进地址），页面不把它算成「正在保存」。 */
        const result = await api(tagsPath() + '/marks/keyed', {method: 'POST', readOnly: true,
          body: {zotero_keys: part.map(article => article.zotero_key)}});
        /* Another list took the place of this one while the server answered: that one reads for itself. */
        if (listed.get(page) !== articles) return;
        for (const article of part) {
          if (!Array.isArray(article.articleTags)) article.articleTags = describe(result.marks?.[article.zotero_key] || []);
        }
      } catch (_) { /* The rows show no tags this time; the next draw asks again. */ }
    }
    if (listed.get(page) === articles) window.RFReadingWorkspace?.tagsListed?.(page);
  }

  /* What the server counts for a list it filters, counted here on the rows of a list the page keeps
     in memory: for every group in use how many rows carry each of its tags in use, and how many
     carry none of them (a mark on a tag out of use counts for no column). null while the tags of a
     row are not read, or the switch is off: the panel is left as it is. */
  function counted(articles) {
    const rows = articles.map(article => article.articleTags);
    if (!switchedOn || definitions?.scope !== scopeNow() || rows.some(tags => !Array.isArray(tags))) return null;
    return (definitions.groups || []).filter(group => group.active).map(group => {
      const inUse = new Map(group.tags.filter(tag => tag.active).map(tag => [tag.tag_id, tag.name]));
      const marks = rows.map(tags => new Set(tags.map(tag => tag.tag_id).filter(id => inUse.has(id))));
      return {group_id: group.group_id, name: group.name, selection: group.selection,
        tags: [...inUse].map(([tag_id, name]) => ({tag_id, name, count: marks.filter(set => set.has(tag_id)).length})),
        untagged: marks.filter(set => !set.size).length};
    });
  }

  function drawRow(item, tags) {
    /* The line of a row is always appended last, under its title and its meta line. */
    let line = item.lastElementChild;
    if (!line?.classList.contains('rf-reading-record-tags')) line = null;
    if (!tags.length) { line?.remove(); return; }
    if (!line) {
      line = el('span', {class: 'rf-reading-record-tags', 'data-rf-verbatim': ''});
      item.append(line);
    }
    const shown = tags.slice(0, rowLimit), more = tags.length - shown.length;
    line.replaceChildren(...shown.map(tag => el('span', {class: 'rf-tag' + (isOn(tag) ? '' : ' is-off'),
      text: tag.name, title: named(tag)})));
    if (more > 0) line.append(el('span', {class: 'rf-tag rf-tag-more', text: '+' + more}));
  }

  async function readUnread() {
    const owner = tagHistory;
    const jobs = [...unread];
    unread.clear();
    for (const [, bucket] of jobs) {
      const reports = [...bucket];
      for (let at = 0; at < reports.length; at += 200) {
        if (owner !== tagHistory) return;
        const part = reports.slice(at, at + 200);
        try {
          /* readOnly：这是一次只读（用 POST 只是因为键放不进地址），页面不把它算成「正在保存」。 */
          const result = await api(tagsPath() + '/marks/keyed', {method: 'POST', readOnly: true,
            body: {zotero_keys: part.map(article => article.zotero_key)}});
          if (owner !== tagHistory) return;
          for (const article of part) {
            if (Array.isArray(article.articleTags)) continue; // a newer save already populated the row
            article.articleTags = describe(result.marks?.[article.zotero_key] || []);
            const item = rowOf.get(article);
            if (item?.isConnected) drawRow(item, article.articleTags);
          }
        } catch (_) { /* The rows show no tags this time; the next draw asks again. */ }
      }
    }
  }

  function relabel() {
    for (const state of blocks.values()) {
      const inspector = state.page === 'arbitration';
      state.title.textContent = T(inspector ? 'desk.tags' : '标签');
      state.manage.textContent = T('管理标签组');
      state.undo.textContent = T(inspector ? 'desk.undo' : '撤销刚才的修改');
      state.undo.title = state.undo.textContent;
      state.built = '';
      if (!state.node.hidden) { state.status.textContent = ''; state.status.hidden = true; sync(state); }
    }
    exportOption();
  }

  function notifyDefinitions() {
    for (const [page, articles] of listed) {
      for (const article of articles) if (Array.isArray(article.articleTags)) article.articleTags = describe(article.articleTags);
      listTags(page, articles);
    }
    for (const page of pages) window.RFReadingWorkspace?.tagsRedefined?.(page);
  }

  function resetScope() {
    lastChange = null;
    tagHistory = new Map();
    definitions = definitionsFlight = null;
    clearTimeout(unreadTimer);
    unread.clear();
    listed.clear();
    listing.clear();
    for (const page of blocks.keys()) clearCard(page);
    blocks.clear();
    exportTags.clear();
    exportOption();
    panelEntries();
  }

  window.RFArticleTags = {
    /* The server's switch, read once when the app is entered; off, unreadable or an older server: off. */
    setSwitch(on) {
      switchedOn = on === true;
      if (!switchedOn) resetScope();
      else exportOption();
    },
    isOn: () => switchedOn,
    showCard, clearCard, rowTags, exportQuery, listTags, counted, chips,
    /* The tags the task still has, group by group; null when this page does not know them (the
       switch is off, they could not be read, or another task is open). The filter panel drops a
       remembered condition whose tag or group is out of use before it asks the server. */
    knownTags() {
      if (!switchedOn || definitions?.scope !== scopeNow()) return null;
      return new Map(definitions.groups.filter(group => group.active)
        .map(group => [group.group_id, new Set(group.tags.filter(tag => tag.active).map(tag => tag.tag_id))]));
    },
    /* What the list awaits before it asks the server: the groups of the task, when they are not
       read yet; null when there is nothing to wait for. It never refuses. */
    definitionsPending() {
      return switchedOn && definitions?.scope !== scopeNow() ? definitionsFor().catch(() => null) : null;
    },
    /* For the page that manages the groups (article_tags_manage.js). */
    canManage,
    groups: groupsNow,
    /* The groups were changed there: read them again at once; the blocks, the panels and the
       lists of the open pages follow. Answers whether they could be read. */
    async refresh() {
      const fresh = await definitionsFor(true);
      if (!fresh) return false;
      follow();
      notifyDefinitions();
      return true;
    },
    scopeChanged: resetScope
  };
  document.addEventListener('reviewflow:language-changed', relabel);
  /* The number of rows a narrow card shows differs from a wide one: measure again after a turn or a resize. */
  let capTimer = 0;
  addEventListener('resize', () => {
    clearTimeout(capTimer);
    capTimer = setTimeout(() => { for (const state of blocks.values()) if (!state.node.hidden) cap(state); }, 120);
  });
  document.addEventListener('reviewflow:task-context-changed', resetScope);
  document.addEventListener('reviewflow:workspace-changed', () => {
    if (S.page !== 'export' && exportTags.size) {
      exportTags.clear();
      exportOption();
    }
  });
})();
