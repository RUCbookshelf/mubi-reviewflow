/* Private, browser-local annotations for the screening abstract. */
(() => {
  'use strict';
  let current = null, popup = null, observer = null, frame = 0;
  const label = name => T('abstract_annotation.' + name);
  const style = document.createElement('style');
  style.textContent = `.rf-abstract-popup{position:fixed;z-index:10000;display:flex;align-items:center;gap:5px;flex-wrap:wrap;max-width:calc(100vw - 16px);padding:7px;background:var(--surface);color:var(--ink);border:1px solid var(--border);border-radius:10px;box-shadow:0 4px 18px #0003}.rf-abstract-popup small{flex-basis:100%;color:var(--muted)}.rf-abstract-highlight{background:#f5dfa1;color:#263536;border-radius:2px}.rf-abstract-underline{text-decoration:underline;text-decoration-color:#cf8b23;text-decoration-thickness:2px;text-underline-offset:3px}`;
  document.head.append(style);
  function close() { popup?.remove(); popup = null; }
  function key(article) {
    return S.user?.user_id && S.task?.task_id && article?.zotero_key
      ? 'rf.abstract-marks.v1:' + JSON.stringify([S.user.user_id, S.user.username, S.task.task_id, article.zotero_key]) : '';
  }
  /* Marks live per user + task + article on this machine; they work wherever
     the same article card is read (screening and the conflict page). */
  function valid(c) { return c && current === c && c.box.isConnected
    && (S.page === 'screen' || S.page === 'arbitration') && key(c.article) === c.key; }
  function read(c) {
    try {
      const data = JSON.parse(localStorage.getItem(c.key) || 'null');
      if (data?.text !== c.text || !Array.isArray(data.marks)) return [];
      return data.marks.filter(m => Number.isInteger(m.start) && Number.isInteger(m.end) && m.start >= 0 && m.end > m.start && m.end <= c.text.length && c.text.slice(m.start,m.end) === m.quote && ['highlight','underline'].includes(m.type) && typeof m.id === 'string');
    } catch (_) { return []; }
  }
  function save(c, marks) {
    try { localStorage.setItem(c.key, JSON.stringify({text:c.text, marks})); return true; }
    catch (_) { return false; }
  }
  function content(c) {
    // Keyword rendering uses an interface label followed by the verbatim value.
    const spans = c.box.children;
    return spans.length === 2 && spans[1].getAttribute('translate') === 'no' && spans[1].textContent === c.text ? spans[1] : null;
  }
  function removeMarks(value) {
    if (!value) return;
    value.querySelectorAll('[data-rf-abstract-mark]').forEach(mark => mark.replaceWith(...mark.childNodes));
    value.normalize();
  }
  function clear() {
    close();
    observer?.disconnect();
    cancelAnimationFrame(frame);
    removeMarks(current?.box);
    current = null;
  }
  function repaint(c) {
    if (!valid(c)) return;
    const value = content(c);
    if (!value) return;
    observer.disconnect();
    removeMarks(value);
    for (const mark of read(c)) {
      const walker = document.createTreeWalker(value, NodeFilter.SHOW_TEXT);
      const pieces = []; let node, offset = 0;
      while ((node = walker.nextNode())) {
        const start = Math.max(0, mark.start - offset), end = Math.min(node.length, mark.end - offset);
        if (end > start) pieces.push({node,start,end});
        offset += node.length;
      }
      for (const piece of pieces) {
        const range = document.createRange(); range.setStart(piece.node,piece.start); range.setEnd(piece.node,piece.end);
        const wrapper = document.createElement('span'); wrapper.className = 'rf-abstract-' + mark.type;
        wrapper.dataset.rfAbstractMark = mark.id; range.surroundContents(wrapper);
      }
    }
    observer.observe(c.box,{childList:true,subtree:true});
  }
  function menu(x,y, actions) {
    close();
    const box = document.createElement('div'); box.className = 'rf-abstract-popup'; box.setAttribute('role','group');
    box.setAttribute('aria-label', label('title'));
    box.addEventListener('keydown', e => { if (e.key === 'Escape') { e.preventDefault(); close(); } e.stopPropagation(); });
    for (const [name,fn] of actions) {
      const button = document.createElement('button'); button.type='button'; button.className='btn b-out sm'; button.textContent=name;
      button.addEventListener('mousedown', e => e.preventDefault());
      button.addEventListener('click', () => fn(box)); box.append(button);
    }
    const hint=document.createElement('small'); hint.textContent=label('local'); box.append(hint);
    document.body.append(box); popup=box;
    const rect=box.getBoundingClientRect(); box.style.left=Math.max(8,Math.min(x,innerWidth-rect.width-8))+'px';
    box.style.top=Math.max(8,Math.min(y+8,innerHeight-rect.height-8))+'px';
  }
  function failure(box) { box.querySelector('small').textContent=label('save_failed'); }
  function selected() {
    const c=current, value=c && content(c), selection=getSelection();
    if (!valid(c) || !value || !selection || selection.isCollapsed || !selection.rangeCount) return;
    const range=selection.getRangeAt(0);
    if (!value.contains(range.startContainer) || !value.contains(range.endContainer)) return;
    const before=document.createRange(); before.selectNodeContents(value); before.setEnd(range.startContainer,range.startOffset);
    const start=before.toString().length, end=start+range.toString().length;
    if (end<=start || !c.text.slice(start,end).trim()) return;
    const rect=range.getBoundingClientRect(), quote=c.text.slice(start,end);
    menu(rect.left,rect.bottom,['underline','highlight'].map(type => [label(type),box => {
      if (!valid(c) || !content(c)) { close(); return; }
      const marks=read(c); marks.push({id:Date.now().toString(36)+'-'+Math.random().toString(36).slice(2),start,end,quote,type});
      if (!save(c,marks)) { failure(box); return; }
      selection.removeAllRanges(); close(); repaint(c);
    }]));
  }
  document.addEventListener('mouseup', e => { if (!popup?.contains(e.target)) setTimeout(selected,0); });
  document.addEventListener('click', e => {
    if (popup?.contains(e.target)) return;
    const c=current, mark=e.target.closest?.('[data-rf-abstract-mark]');
    if (valid(c) && mark && c.box.contains(mark) && !getSelection()?.toString()) {
      const id=mark.dataset.rfAbstractMark;
      menu(e.clientX,e.clientY,[[label('remove'),box => {
        if (!valid(c)) { close(); return; }
        if (!save(c,read(c).filter(item => item.id !== id))) { failure(box); return; }
        close(); repaint(c);
      }]]); return;
    }
    close();
  });
  document.addEventListener('keydown', e => { if (e.key==='Escape') close(); });
  document.addEventListener('reviewflow:workspace-changed', close);
  document.addEventListener('reviewflow:language-changed', close);
  addEventListener('resize', close);
  document.addEventListener('reviewflow:task-context-changed', clear);
  function show(article,box) {
    clear();
    const scope=key(article);
    if (!scope || !box || !article.abstract) return;
    const c=current={article,box,key:scope,text:article.abstract};
    observer=new MutationObserver(() => { cancelAnimationFrame(frame); frame=requestAnimationFrame(() => repaint(c)); });
    observer.observe(box,{childList:true,subtree:true}); repaint(c);
  }
  window.RFAbstractAnnotations=Object.freeze({show});
})();
