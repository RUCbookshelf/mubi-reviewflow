/* Private, browser-local annotations for the screening abstract. */
(() => {
  'use strict';
  let current = null, popup = null, observer = null, frame = 0;
  const label = name => T('abstract_annotation.' + name);
  const style = document.createElement('style');
  style.textContent = `
    .rf-abstract-popup {
      position:fixed;z-index:10000;display:flex;align-items:center;gap:2px;
      box-sizing:border-box;width:max-content;max-width:calc(100vw - 16px);padding:4px;
      font:500 14px/1.4 var(--font-body);color:var(--ink);background:var(--surface);
      border:1px solid var(--border);border-radius:10px;box-shadow:0 3px 12px #0002,0 1px 3px #0001
    }
    .rf-abstract-popup::after {
      content:"";position:absolute;left:var(--tip);width:8px;height:8px;
      background:var(--surface);border:solid var(--border);border-width:0 1px 1px 0;
      bottom:-5px;transform:translateX(-50%) rotate(45deg);pointer-events:none
    }
    .rf-abstract-popup[data-below]::after {top:-5px;bottom:auto;transform:translateX(-50%) rotate(225deg)}
    .rf-abstract-popup button {
      display:inline-flex;align-items:center;justify-content:center;gap:6px;min-height:32px;min-width:0;
      padding:5px 9px;font:inherit;font-weight:600;cursor:pointer;color:inherit;
      background:transparent;border:0;border-radius:6px;overflow-wrap:anywhere
    }
    .rf-abstract-popup button:hover,.rf-abstract-popup button:focus-visible {
      background:var(--primary-light);color:var(--primary-dark)
    }
    .rf-abstract-popup button:focus-visible {outline:2px solid var(--primary);outline-offset:-2px}
    .rf-abstract-popup svg {width:17px;height:17px;flex:none;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
    .rf-abstract-popup small {
      padding-inline:10px 8px;margin-inline-start:3px;border-inline-start:1px solid var(--border);
      color:var(--muted);font:400 12px/1.5 var(--font-body);overflow-wrap:anywhere
    }
    .rf-abstract-popup small[role=alert] {color:var(--danger)}
    @media (max-width:480px) {
      .rf-abstract-popup {flex-wrap:wrap;justify-content:center}
      .rf-abstract-popup button {min-height:38px}
      .rf-abstract-popup small {flex-basis:100%;margin:0;border:0;padding:1px 6px 4px;text-align:center}
    }
    .rf-abstract-highlight{background:#f5dfa1;color:#263536;border-radius:2px}.rf-abstract-underline{text-decoration:underline;text-decoration-color:#cf8b23;text-decoration-thickness:2px;text-underline-offset:3px}
  `;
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
    // Compact cards omit the label before the verbatim abstract.
    const spans = c.box.children;
    if (spans.length !== 1 && spans.length !== 2) return null;
    const value = spans[spans.length - 1];
    return value.getAttribute('translate') === 'no' && value.textContent === c.text ? value : null;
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
  function markIcon(type) {
    const ns = 'http://www.w3.org/2000/svg';
    const icon = document.createElementNS(ns,'svg');
    icon.setAttribute('viewBox','0 0 24 24');
    icon.setAttribute('aria-hidden','true');
    const path = document.createElementNS(ns,'path');
    path.setAttribute('d', {
      underline:'M6 3v7a6 6 0 0 0 12 0V3M4 21h16',
      highlight:'M9 11l9-9 4 4-9 9zM9 11l-3 1-3 4h7l3-1',
      remove:'M3 13 13 3a2 2 0 0 1 3 0l5 5a2 2 0 0 1 0 3L11 21H7l-4-5a2 2 0 0 1 0-3ZM7 9l8 8M11 21h10'
    }[type]);
    icon.append(path);
    if (type === 'highlight') {
      const ink = document.createElementNS(ns,'path');
      ink.setAttribute('d','M3 21h16');
      ink.setAttribute('stroke','#d9a32b');
      ink.setAttribute('stroke-width','3');
      icon.append(ink);
    }
    return icon;
  }
  function positionMenu(box, anchor) {
    const {width,height} = box.getBoundingClientRect();
    const center = anchor.left + anchor.width/2;
    // Keep a selection near either margin from covering the adjacent panels.
    const card = current.box.closest('.sd-paper,.arb-paper')?.getBoundingClientRect();
    const fits = card && card.width >= width+16;
    const start = fits ? card.left+8 : 8;
    const end = (fits ? card.right : innerWidth)-width-8;
    const left = Math.max(start,Math.min(center-width/2,end));
    const above = anchor.top - 10, below = innerHeight - anchor.bottom - 10;
    const flip = above < height+8 && below > above;
    const top = flip ? anchor.bottom+10 : above-height;
    box.toggleAttribute('data-below',flip);
    box.style.left = left+'px';
    box.style.top = Math.max(8,Math.min(top,innerHeight-height-8))+'px';
    box.style.setProperty('--tip',Math.max(14,Math.min(center-left-1,width-14))+'px');
  }
  function menu(anchor, actions) {
    close();
    const box = document.createElement('div'); box.className = 'rf-abstract-popup'; box.setAttribute('role','group');
    box.setAttribute('aria-label', label('title'));
    box.addEventListener('keydown', e => { if (e.key === 'Escape') { e.preventDefault(); close(); } e.stopPropagation(); });
    for (const [type,fn] of actions) {
      const button = document.createElement('button'); button.type='button';
      button.append(markIcon(type), label(type));
      button.addEventListener('mousedown', e => e.preventDefault());
      button.addEventListener('click', () => {
        fn(box);
        if (box.isConnected) positionMenu(box,anchor); // A storage error can change the width.
      });
      box.append(button);
    }
    const hint=document.createElement('small'); hint.textContent=label('local'); box.append(hint);
    document.body.append(box); popup=box;
    positionMenu(box,anchor);
  }
  function failure(box) {
    const hint = box.querySelector('small');
    hint.setAttribute('role','alert');
    hint.textContent=label('save_failed');
  }
  function selected() {
    const c=current, value=c && content(c), selection=getSelection();
    if (!valid(c) || !value || !selection || selection.isCollapsed || !selection.rangeCount) return;
    const range=selection.getRangeAt(0);
    if (!value.contains(range.startContainer) || !value.contains(range.endContainer)) return;
    const before=document.createRange(); before.selectNodeContents(value); before.setEnd(range.startContainer,range.startOffset);
    const start=before.toString().length, end=start+range.toString().length;
    if (end<=start || !c.text.slice(start,end).trim()) return;
    const rect=range.getBoundingClientRect(), quote=c.text.slice(start,end);
    menu(rect,['underline','highlight'].map(type => [type,box => {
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
      menu(mark.getBoundingClientRect(),[['remove',box => {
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
    observer.observe(box,{childList:true,subtree:true});
    // The conflict reader attaches the card after show() returns.
    if (box.isConnected) repaint(c);
    else frame=requestAnimationFrame(() => repaint(c));
  }
  window.RFAbstractAnnotations=Object.freeze({show});
})();
