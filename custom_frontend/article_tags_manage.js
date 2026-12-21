/* 管理标签组的浮层：建组（显示名、单选 / 多选、导出用的名字）、改组名、组的顺序、组里加标签、改标签名、
   标签的顺序、停用 / 重新启用。接口都在后端（custom_backend/article_tags_api），这里不改任何规矩。
   入口（标签区块头、筛选面板末尾）由 article_tags.js 画，只给服务器说可以管理的人（定义里的 can_manage）。
   每个动作只发一个请求；后端的拒绝原样显示它那句话。改完让 article_tags.js 重新读定义，开着的阅读页跟着变。 */
(() => {
  'use strict';
  const hintKey = '一个任务最多 20 个标签组，每组最多 30 个标签。导出用的名字不填就用显示名。停用的标签组和标签保留已有的标记，可以重新启用。';
  let dialog = null, list = null, status = null, busy = false, renaming = null;
  const tags = () => window.RFArticleTags;
  const root = () => taskApi() + '/article-tags';

  function say(message, refused = false) {
    status.textContent = message;
    status.classList.toggle('is-refused', refused);
    status.setAttribute('role', refused ? 'alert' : 'status');
    status.hidden = !message;
  }

  /* A button of the page. ``focus`` is the key by which it (or what took its place) is found again
     after everything is drawn anew, so the keyboard stays where it was. */
  function control(label, run, focus) {
    const node = el('button', {type: 'button', class: 'btn b-out sm', text: label});
    node.setAttribute('data-focus', focus);
    node.addEventListener('click', run);
    return node;
  }
  /* The name of a group or of a tag is data: it is put in as it is, never translated. */
  function named(name) {
    const node = el('span', {class: 'rf-tags-manage-name', 'data-rf-verbatim': ''});
    node.textContent = name;
    return node;
  }
  const field = (label, maxlength = '80') =>
    el('input', {class: 'input', maxlength, placeholder: label, 'aria-label': label});
  const find = focus => [...dialog.querySelectorAll('[data-focus]')].find(item => item.dataset.focus === focus);
  function refocus(focus) {
    (focus && find(focus) || dialog.querySelector('.rf-tags-manage-close'))?.focus({preventScroll: true});
  }
  /* Nothing can be used while the server is asked; afterwards every control again, except the
     arrows that have nowhere to go. */
  function usable(yes) {
    for (const node of dialog.querySelectorAll('button, input, select')) node.disabled = !yes || node.getAttribute('data-edge') !== null;
  }

  /* One thing is asked of the server; then the groups are read again and everything is drawn anew.
     A refusal (a limit, a name that is taken) stays on show as the server said it. Answers whether
     the server did it. */
  async function run(work, after) {
    if (busy) return false;
    busy = true;
    const focus = dialog.contains(document.activeElement) ? document.activeElement.dataset.focus : '';
    dialog.setAttribute('aria-busy', 'true');
    say('');
    usable(false);
    try {
      await work();
    } catch (error) {
      busy = false;
      dialog.removeAttribute('aria-busy');
      usable(true);
      say(error.message, true);
      refocus(focus);
      return false;
    }
    /* Could the groups not be read again, the page closes: the reading card reads them on its next report. */
    if (!await tags().refresh()) { dialog.close(); return true; }
    /* ``after`` changes what must be changed before everything is drawn anew (a name is no longer
       being changed) and may say where the keyboard goes back to. */
    draw(after?.() || '');
    usable(true);
    return true;
  }

  /* A name is changed in place: it becomes a field with "save" and "cancel". */
  function renameForm(name, save, key) {
    const cancel = () => { renaming = null; draw(key + ':rename'); };
    const input = el('input', {class: 'input', maxlength: '80', 'aria-label': T('改名')});
    input.value = name;
    input.setAttribute('data-focus', key + ':rename:name');
    const form = el('form', {class: 'rf-tags-rename'}, input,
      el('button', {type: 'submit', class: 'btn b-out sm', text: T('保存')}), control(T('取消'), cancel, key + ':rename:cancel'));
    form.addEventListener('submit', event => { event.preventDefault(); save(input.value); });
    form.addEventListener('keydown', event => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      event.stopPropagation();
      cancel();
    });
    return form;
  }
  const startRename = key => { renaming = key; draw(key + ':rename:name'); };
  /* Saving a name: the form stays while the server is asked; it leaves when the name is saved. */
  const saveName = (key, work) => run(work, () => { renaming = null; return key + ':rename'; });

  /* The order the server wants: every item once, two neighbours swapped. */
  function order(items, idOf, index, step) {
    const ids = items.map(idOf);
    [ids[index], ids[index + step]] = [ids[index + step], ids[index]];
    return ids;
  }
  /* The two arrows in front of a group or a tag; at an end the arrow that has nowhere to go is grey. */
  function movers(key, index, count, move) {
    const arrow = (glyph, word, edge, step, way) => {
      const node = control(glyph, () => move(step), key + ':' + way);
      node.setAttribute('aria-label', T(word));
      if (edge) { node.disabled = true; node.setAttribute('data-edge', ''); }
      return node;
    };
    return [arrow('↑', '上移', index === 0, -1, 'up'), arrow('↓', '下移', index === count - 1, 1, 'down')];
  }
  const switchWord = item => T(item.active ? '停用' : '重新启用');
  const offWord = item => item.active ? null : el('small', {class: 'rf-tags-manage-off', text: T('已停用')});

  function groupNode(group, at, count) {
    const key = 'g:' + group.group_id;
    const [up, down] = movers(key, at, count, step => run(() => api(root() + '/groups/reorder',
      {method: 'POST', body: {group_ids: order(tags().groups(), item => item.group_id, at, step)}})));
    const changing = renaming === key;
    const meta = el('span', {class: 'rf-tags-manage-meta', 'data-rf-verbatim': ''});
    meta.textContent = T(group.selection === 'single' ? '单选' : '多选') + ' · ' + T('导出用的名字') + ': ' + group.export_name;
    const row = el('div', {class: 'rf-tags-manage-row'}, up, down,
      changing ? renameForm(group.name, value => saveName(key, () => api(root() + '/groups/' + group.group_id,
        {method: 'PATCH', body: {name: value.trim()}})), key) : named(group.name),
      meta, offWord(group),
      control(T('改名'), () => startRename(key), key + ':rename'),
      control(switchWord(group), () => run(() => api(root() + '/groups/' + group.group_id,
        {method: 'PATCH', body: {active: !group.active}})), key + ':switch'));
    /* A new tag goes to the end of the group. */
    const input = field(T('新标签的名字'));
    input.setAttribute('data-focus', key + ':add');
    const add = el('form', {class: 'rf-tags-add-tag'}, input, el('button', {type: 'submit', class: 'btn b-out sm', text: T('添加标签')}));
    const definition = field(T('desk.definition'), '2000');
    if (S.page === 'arbitration') input.after(definition);
    add.addEventListener('submit', event => {
      event.preventDefault();
      /* Nothing typed: nothing asked. */
      if (!input.value.trim()) return;
      const body = {name:input.value.trim()};
      if (definition.value.trim()) body.definition = definition.value;
      run(() => api(root() + '/groups/' + group.group_id + '/tags', {method:'POST', body}));
    });
    return el('li', {class: 'rf-tags-manage-group' + (group.active ? '' : ' is-off'), 'data-group': group.group_id}, row,
      el('ul', {class: 'rf-tags-manage-tags'}, ...group.tags.map((tag, index) => tagNode(group, tag, index, group.tags.length))), add);
  }

  function tagNode(group, tag, index, count) {
    const key = 't:' + tag.tag_id;
    const [up, down] = movers(key, index, count, step => run(() => api(root() + '/groups/' + group.group_id + '/tags/reorder',
      {method: 'POST', body: {tag_ids: order(group.tags, item => item.tag_id, index, step)}})));
    const details = el('details', {class:'arb-tag-edit'});
    if (S.page === 'arbitration') {
      const definition = field(T('desk.definition'), '2000');
      definition.value = tag.definition || '';
      const save = control(T('保存'), () => run(() => api(root() + '/tags/' + tag.tag_id,
        {method:'PATCH', body:{definition:definition.value}})), key + ':definition');
      details.append(el('summary',{text:T('desk.definition')}), definition, save);
    }
    return el('li', {class: 'rf-tags-manage-tag' + (tag.active ? '' : ' is-off')}, up, down,
      renaming === key ? renameForm(tag.name, value => saveName(key, () => api(root() + '/tags/' + tag.tag_id,
        {method: 'PATCH', body: {name: value.trim()}})), key) : named(tag.name),
      offWord(tag),
      control(T('改名'), () => startRename(key), key + ':rename'),
      control(switchWord(tag), () => run(() => api(root() + '/tags/' + tag.tag_id,
        {method: 'PATCH', body: {active: !tag.active}})), key + ':switch'), S.page === 'arbitration' ? details : null);
  }

  function newGroupForm() {
    const name = field(T('标签组的名字'));
    name.setAttribute('data-focus', 'new:name');
    const several = el('select', {class: 'input', 'aria-label': T('每条文献能选几个')},
      el('option', {value: 'multiple', text: T('多选')}), el('option', {value: 'single', text: T('单选')}));
    several.setAttribute('data-focus', 'new:selection');
    const exportName = field(T('导出用的名字'), '60');
    exportName.setAttribute('data-focus', 'new:export');
    const submit = el('button', {type: 'submit', class: 'btn b-out sm', text: T('新建标签组')});
    submit.setAttribute('data-focus', 'new:submit');
    const form = el('form', {class: 'rf-tags-new-group'},
      el('label', {}, el('span', {text: T('标签组的名字')}), name),
      el('label', {}, el('span', {text: T('每条文献能选几个')}), several),
      el('label', {}, el('span', {text: T('导出用的名字')}), exportName), submit);
    const entries = el('div', {class:'arb-tag-entries'});
    const append = () => {
      const name = field(T('desk.tagName'));
      const meaning = field(T('desk.definition'), '2000');
      meaning.placeholder = T('desk.tagExample');
      const remove = control('×', () => {
        if (entries.childElementCount > 1) row.remove();
        else { name.value = meaning.value = ''; name.focus(); }
      }, 'new:remove');
      remove.setAttribute('aria-label', T('移除'));
      const row = el('div', {class:'arb-tag-entry'}, name, meaning, remove);
      entries.append(row);
      return name;
    };
    const reset = () => { entries.replaceChildren(); append(); append(); };
    if (S.page === 'arbitration') {
      reset();
      exportName.parentElement.hidden = true;
      name.previousElementSibling.textContent = T('desk.group');
      name.setAttribute('aria-label', T('desk.group'));
      name.placeholder = T('desk.groupExample');
      several.previousElementSibling.textContent = T('desk.mode');
      form.prepend(el('h3', {text:T('新建标签组')}));
      const cancel = control(T('取消'), () => dialog.close(), 'new:cancel');
      submit.textContent = T('desk.create');
      const headings = el('div', {class:'arb-tag-headings'},
        el('strong', {text:T('desk.tagName')}), el('strong', {text:T('desk.definition')}));
      submit.before(headings, entries, control('+ ' + T('添加标签'), () => append().focus(), 'new:add'), cancel);
    }
    form.addEventListener('submit', event => {
      event.preventDefault();
      /* Without an export name the server uses the display name. Nothing typed as a name: nothing asked. */
      if (!name.value.trim()) { name.focus(); return; }
      const body = {name: name.value.trim(), selection: several.value};
      if (exportName.value.trim()) body.export_name = exportName.value.trim();
      if (S.page === 'arbitration') {
        body.tags = [];
        body.definitions = [];
        for (const row of entries.children) {
          const [tag, definition] = row.querySelectorAll('input');
          if (!tag.value.trim() && !definition.value.trim()) continue;
          if (!tag.value.trim()) { tag.focus(); return; }
          body.tags.push(tag.value.trim());
          body.definitions.push(definition.value.trim());
        }
        if (!body.tags.length) {
          entries.querySelector('input').focus();
          return;
        }
      }
      run(() => api(root() + '/groups', {method: 'POST', body}), () => {
        name.value = ''; exportName.value = '';
        if (S.page === 'arbitration') reset();
      });
    });
    return form;
  }

  /* Everything anew from what was read; the keyboard goes back to where it was. */
  function draw(focus = '') {
    const key = focus || (dialog.contains(document.activeElement) ? document.activeElement.dataset.focus : '');
    const groups = tags().groups();
    list.replaceChildren(...groups.map((group, at) => {
      const item = groupNode(group, at, groups.length);
      if (S.page === 'arbitration') {
        const details = el('details', {}, el('summary', {}, named(group.name),
          el('small',{text:T(group.selection === 'single' ? '单选' : '多选') + ' · ' + group.tags.length}),
          el('span',{text:T('desk.define')})), ...Array.from(item.children));
        details.open = !!key && (key.startsWith('g:' + group.group_id)
          || group.tags.some(tag => key.startsWith('t:' + tag.tag_id)));
        item.append(details);
      }
      return item;
    }));
    busy = false;
    dialog.removeAttribute('aria-busy');
    refocus(key);
  }

  function relabel() {
    dialog.querySelector('h2').textContent = T('管理标签组');
    dialog.querySelector('.hint').textContent = T(S.page === 'arbitration' ? 'desk.visibility' : hintKey);
    const close = dialog.querySelector('.rf-tags-manage-close');
    close.textContent = S.page === 'arbitration' ? '×' : T('关闭');
    close.setAttribute('aria-label', T('关闭'));
    draw();
  }

  /* The page that manages the groups. Nobody who may not manage them gets it: the entry is not on
     show, and a call from elsewhere ends here (the server would refuse all the same). */
  function open() {
    if (!tags()?.canManage?.()) return;
    if (dialog?.isConnected) { if (!dialog.open) dialog.showModal(); return; }
    busy = false;
    renaming = null;
    dialog = el('dialog', {class: 'rf-tags-dialog', 'aria-labelledby': 'rf-tags-dialog-title'});
    list = el('ol', {class: 'rf-tags-manage-list'});
    status = el('p', {class: 'rf-tags-dialog-status', role: 'status', hidden: ''});
    const close = control(T('关闭'), () => dialog.close(), 'close');
    close.classList.add('rf-tags-manage-close');
    dialog.append(el('header', {}, el('h2', {id: 'rf-tags-dialog-title', text: T('管理标签组')}), close),
      el('p', {class:'hint'}), status, newGroupForm(), list);
    if (S.page === 'arbitration') {
      dialog.classList.add('arb-tag-manager');
      dialog.querySelector('.rf-tags-new-group').before(list);
    }
    /* Escape ends a name being changed first; while the server is asked it ends nothing. */
    dialog.addEventListener('cancel', event => {
      if (busy) { event.preventDefault(); return; }
      if (renaming) { event.preventDefault(); renaming = null; draw(); }
    });
    dialog.addEventListener('close', () => { dialog.remove(); dialog = null; });
    document.body.append(dialog);
    relabel();
    dialog.showModal();
    close.focus();
  }

  window.RFArticleTagsManage = {open, isOpen: () => !!dialog?.isConnected};
  document.addEventListener('reviewflow:language-changed', () => { if (dialog?.isConnected) relabel(); });
  /* Another task is open: its groups are not these. */
  document.addEventListener('reviewflow:task-context-changed', () => { if (dialog?.isConnected) dialog.close(); });
})();
