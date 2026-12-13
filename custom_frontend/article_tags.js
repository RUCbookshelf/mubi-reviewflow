/* 文献标签在页面上的部分：阅读卡上的标签区（摘要下面、决定行上面）、题名下面的已选标签、
   列表每一行上的标签。定义和每个人打的标签都在服务器上（custom_backend/article_tags_api）：
   标签组全任务共用，标记每人一份、只看得到自己的。筛选面板里的「标签」组在 reading_filters.js。

   什么时候什么都不出现：服务器的开关关着（进入应用时从 /api/runtime 读一次）、任务里没有
   还在用的标签组、或者定义读不到。其余代码都在本文件里；页面和阅读工作区各留一行挂钩。 */
(() => {
  'use strict';
  const pages = ['screen', 'fulltext'];
  const rowLimit = 3;
  const definitionsAfter = 60000;
  let switchedOn = false;
  let definitions = null;            // {scope, groups}
  let definitionsFlight = null;
  const blocks = new Map();          // page → the tag block on the reading card of that page
  const rowOf = new WeakMap();       // report → its row in the list
  const unread = new Map();          // page → reports whose tags are not read yet
  let unreadTimer = 0;
  let lastChange = null;             // {page, key, undo}: what "undo" sends back
  const tagsPath = () => taskApi() + '/article-tags';
  const scopeNow = () => JSON.stringify([S.user?.user_id || '', S.task?.task_id || '']);
  const activeGroups = () => (definitions?.groups || []).filter(group => group.active);
  const tagGroup = id => definitions?.groups.find(group => group.tags.some(tag => tag.tag_id === id));

  /* The groups of the open task and the signed-in reader. A minute after they were read they are
     read again on the next card (another window may have added a group); a read that fails leaves
     what was read before. A first read that fails answers null: nothing shows. */
  function definitionsFor() {
    const scope = scopeNow();
    if (definitions?.scope === scope && Date.now() - definitions.at < definitionsAfter) return Promise.resolve(definitions);
    if (definitionsFlight?.scope === scope) return definitionsFlight.promise;
    const flight = {scope};
    flight.promise = api(tagsPath() + '/definitions').then(result => {
      if (flight.scope === scopeNow()) {
        definitions = {scope, groups: Array.isArray(result.groups) ? result.groups : [], at: Date.now()};
      }
      return definitions?.scope === scope ? definitions : null;
    }, () => {
      if (definitions?.scope !== scope) return null;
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
  const hostOf = page => page === 'screen' ? document.querySelector('#scrBody .scr-decisions')
    : document.querySelector('section[data-p="fulltext"] .ft-decide');

  function block(page) {
    let state = blocks.get(page);
    if (state) return state;
    const title = el('strong', {id: 'rf-tags-title-' + page, text: T('标签')});
    const undo = el('button', {type: 'button', class: 'btn b-out sm rf-tags-undo', text: T('撤销刚才的修改'), hidden: ''});
    const groups = el('div', {class: 'rf-tags-groups', 'data-rf-verbatim': ''});
    const status = el('p', {class: 'rf-tags-status', role: 'status', hidden: ''});
    const node = el('section', {class: 'rf-tags', 'aria-labelledby': title.id, hidden: ''},
      el('div', {class: 'rf-tags-head'}, title, undo), groups, status);
    state = {page, node, title, undo, groups, status, key: '', article: null, ticket: 0,
      marks: new Set(), built: '', chain: Promise.resolve(), busy: 0, failed: false, inputs: new Map()};
    undo.addEventListener('click', () => undoLast(state));
    /* The number keys decide and Shift with an arrow picks a reason wherever the focus is on the card.
       On a box of this block the page would take the focus for a text field and do nothing, so the
       key is handed on as if it was pressed on the card itself. Boxes keep Tab, Space and (for the
       one-choice groups) the plain arrows. */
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

  function build(state) {
    const groups = activeGroups();
    const signature = JSON.stringify(groups.map(group => [group.group_id, group.name, group.selection,
      group.tags.filter(tag => tag.active).map(tag => [tag.tag_id, tag.name])]));
    if (state.built === signature) return;
    state.built = signature;
    state.inputs.clear();
    state.groups.replaceChildren(...groups.map(group => {
      const single = group.selection === 'single';
      const name = el('span', {class: 'rf-tags-group-name', id: 'rf-tags-group-' + state.page + '-' + group.group_id,
        text: group.name, title: group.name});
      const options = group.tags.filter(tag => tag.active).map(tag => {
        const input = el('input', {type: single ? 'radio' : 'checkbox', 'data-tag-id': tag.tag_id});
        if (single) input.name = 'rf-tags-' + state.page + '-' + group.group_id;
        input.addEventListener('change', () => toggle(state, group, tag, input.checked));
        state.inputs.set(tag.tag_id, input);
        return el('label', {class: 'rf-tags-option'}, input, el('span', {text: tag.name}));
      });
      return el('div', {class: 'rf-tags-group', role: 'group', 'aria-labelledby': name.id}, name,
        el('span', {class: 'rf-tags-options'}, ...options));
    }));
  }

  /* How many groups the block shows: three rows on a wide card, two groups (each on two rows) on a
     narrow one. The rest scrolls inside. The limit is measured from the rows themselves, so the cut
     always falls between two rows whatever the font or the direction of writing. With few groups
     there is no limit: the block is as short as its rows. Measured once the block is on show: a
     hidden block has no layout to measure. */
  function cap(state) {
    const rows = [...state.groups.children];
    const shown = matchMedia('(max-width: 480px)').matches ? 2 : 3;
    state.groups.style.maxHeight = rows.length > shown ? rows[shown].offsetTop - rows[0].offsetTop + 'px' : '';
  }

  /* The boxes show what is saved (or, until the server answers, what was just ticked). */
  function sync(state) {
    for (const [id, input] of state.inputs) {
      input.checked = state.marks.has(id);
      input.disabled = state.failed;
    }
    state.node.classList.toggle('is-saving', state.busy > 0);
    state.node.setAttribute('aria-busy', String(state.busy > 0));
    state.undo.hidden = !(lastChange && lastChange.page === state.page);
    state.undo.disabled = state.busy > 0;
    state.node.hidden = false;
    cap(state);
    paintPicked(state);
  }

  /* A change that was sent for the report that was on show before this one: only the undo
     button and the waiting state of the block follow it. */
  function syncMoved(state) {
    state.node.classList.toggle('is-saving', state.busy > 0);
    state.node.setAttribute('aria-busy', String(state.busy > 0));
    state.undo.hidden = !(lastChange && lastChange.page === state.page);
    state.undo.disabled = state.busy > 0;
  }

  function hide(state) {
    state.node.hidden = true;
    state.node.removeAttribute('aria-busy');
    const picked = document.querySelector('#scrBody .rf-tags-picked');
    if (picked) picked.hidden = true;
  }

  /* What the page asks for when it draws a report: the block under the abstract (or above the
     decision row of the full-text page) with this report's tags. */
  async function showCard(page, article) {
    if (!pages.includes(page)) return;
    const state = block(page), host = hostOf(page);
    if (!host) { state.node.remove(); return; }
    const ticket = ++state.ticket, key = article?.zotero_key || '';
    Object.assign(state, {key, article, marks: new Set(), failed: false});
    state.status.hidden = true;
    state.status.textContent = '';
    hide(state);
    /* Off, or no report on show: nothing of the tags is in the page. */
    if (!switchedOn || !key) { state.node.remove(); return; }
    const place = () => {
      if (ticket !== state.ticket || !host.isConnected) return false;
      if (page === 'screen') host.before(state.node); else host.prepend(state.node);
      return true;
    };
    if (!await definitionsFor() || !place()) return;
    /* A task without a group in use has no block. */
    if (!activeGroups().length) { state.node.remove(); return; }
    let marks;
    try { marks = (await api(tagsPath() + '/marks/' + encodeURIComponent(key))).tags; }
    catch (error) {
      if (!place()) return;
      build(state);
      state.failed = true;
      state.status.textContent = error.message;
      state.status.hidden = false;
      sync(state);
      return;
    }
    if (!place()) return;
    state.marks = new Set((Array.isArray(marks) ? marks : []).map(tag => tag.tag_id));
    build(state);
    sync(state);
  }

  /* One change of one report. The box shows the tick at once; the server's answer is what counts:
     on a refusal the tick goes back and the block says why. */
  function send(state, key, body, {rollback, undoed} = {}) {
    state.busy++;
    sync(state);
    state.chain = state.chain.then(async () => {
      try {
        const result = await api(tagsPath() + '/marks/' + encodeURIComponent(key), {method: 'PUT', body});
        if (undoed) lastChange = null;
        else if ((result.undo?.add || []).concat(result.undo?.remove || []).length) {
          lastChange = {page: state.page, key, undo: result.undo};
        }
        settle(state, key, result.after?.tag_ids || []);
      } catch (error) {
        if (undoed) lastChange = undoed;
        if (state.key !== key) return;
        rollback?.();
        state.status.textContent = (rollback ? T('标签没有保存，已改回原来的样子。') + ' ' : '') + error.message;
        state.status.hidden = false;
      } finally {
        state.busy--;
        if (state.key === key) sync(state); else syncMoved(state);
      }
    });
  }

  function toggle(state, group, tag, checked) {
    const add = [], remove = [];
    if (checked) add.push(tag.tag_id); else remove.push(tag.tag_id);
    /* A one-choice group: ticking one ticks off the other that was on. */
    if (checked && group.selection === 'single') {
      for (const id of state.marks) if (id !== tag.tag_id && tagGroup(id)?.group_id === group.group_id) remove.push(id);
    }
    for (const id of remove) state.marks.delete(id);
    for (const id of add) state.marks.add(id);
    state.status.hidden = true;
    send(state, state.key, {stage: state.page, add, remove}, {rollback: () => {
      for (const id of add) state.marks.delete(id);
      for (const id of remove) state.marks.add(id);
    }});
  }

  function undoLast(state) {
    const change = lastChange;
    if (!change || change.page !== state.page || state.busy) return;
    lastChange = null;
    send(state, change.key, change.undo, {undoed: change});
  }

  /* The server saved a change: the list row shows the tags now, and a list narrowed by tags asks
     the server again (a report whose tags no longer match leaves it). */
  function settle(state, key, ids) {
    const tags = describe(ids);
    if (state.key === key) state.marks = new Set(ids);
    window.RFReadingWorkspace?.tagsChanged?.(state.page, key, tags);
  }

  /* The picked tags under the title of the title/abstract card; a chip opens the filter panel. */
  function paintPicked(state) {
    if (state.page !== 'screen' || state.node.hidden) return;
    const meta = document.querySelector('#scrBody .scr-meta');
    if (!meta) return;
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
      chip.addEventListener('click', () => window.RFReadingWorkspace?.openFilters?.('screen'));
      return chip;
    }));
    line.hidden = !tags.length;
  }

  /* ---- The rows of the list ----
     A list the server filtered carries the tags on its rows. The plain list does not, so the tags
     of its rows are read in one request and kept for the report until the queue is loaded again. */
  function rowTags(item, article, page) {
    if (!switchedOn || !article) return;
    rowOf.set(article, item);
    const tags = Array.isArray(article.tags) ? article.tags : article.articleTags;
    if (tags) return drawRow(item, tags);
    let bucket = unread.get(page);
    if (!bucket) unread.set(page, bucket = new Set());
    bucket.add(article);
    clearTimeout(unreadTimer);
    unreadTimer = setTimeout(readUnread, 0);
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
    const jobs = [...unread];
    unread.clear();
    for (const [page, bucket] of jobs) {
      const reports = [...bucket];
      try {
        const result = await api(tagsPath() + '/marks/keyed', {method: 'POST',
          body: {zotero_keys: reports.slice(0, 200).map(article => article.zotero_key)}});
        for (const article of reports) {
          article.articleTags = describe(result.marks?.[article.zotero_key] || []);
          const item = rowOf.get(article);
          if (item?.isConnected) drawRow(item, article.articleTags);
        }
      } catch (_) { /* The rows show no tags this time; the next draw asks again. */ }
    }
  }

  function relabel() {
    for (const state of blocks.values()) {
      state.title.textContent = T('标签');
      state.undo.textContent = T('撤销刚才的修改');
      if (!state.node.hidden) { state.status.textContent = ''; state.status.hidden = true; sync(state); }
    }
  }

  window.RFArticleTags = {
    /* The server's switch, read once when the app is entered; off, unreadable or an older server: off. */
    setSwitch(on) {
      switchedOn = on === true;
      if (!switchedOn) for (const state of blocks.values()) hide(state);
    },
    isOn: () => switchedOn,
    showCard, rowTags,
    scopeChanged() { if (lastChange) lastChange = null; }
  };
  document.addEventListener('reviewflow:language-changed', relabel);
  /* The number of rows a narrow card shows differs from a wide one: measure again after a turn or a resize. */
  let capTimer = 0;
  addEventListener('resize', () => {
    clearTimeout(capTimer);
    capTimer = setTimeout(() => { for (const state of blocks.values()) if (!state.node.hidden) cap(state); }, 120);
  });
  document.addEventListener('reviewflow:task-context-changed', () => {
    if (lastChange) lastChange = null;
    for (const state of blocks.values()) state.undo.hidden = true;
  });
})();
