/* Desktop presentation of the screening queues. All edits, shortcuts and
   navigation still go through the original controls and reading source. */
(() => {
  'use strict';
  const desktop = matchMedia('(min-width: 1000px)');
  const button = (cls, click) => el('button',{type:'button',class:'btn b-out '+cls,onclick:click});
  const label = (node, text) => { if (node.textContent !== text) node.textContent = text; };
  const pending = row => row.state === 'pending' || row.state === 'skip';

  function create(view) {
    const {stage, source, toggle, panel} = view;
    const screen = stage === 'screen';
    const page = panel.closest('section.page');
    const find = selector => page.querySelector(selector);
    const body = screen && find('#scrBody');
    const listToggle = el('summary',{class:'sd-list-toggle',text:'⋯'});
    const listItems = el('div',{class:'sd-list-items'});
    const listMenu = el('details',{class:'sd-list-more'},listToggle,listItems);
    listMenu.addEventListener('keydown',event=>{
      if (event.key === 'Escape' && listMenu.open) {
        event.preventDefault();
        event.stopPropagation();
        listMenu.open = false;
        listToggle.focus();
      }
    });
    listItems.addEventListener('click',event=>{
      if (event.target.closest('button')) listMenu.open = false;
    });
    document.addEventListener('pointerdown',event=>{
      if (listMenu.open && !listMenu.contains(event.target)) listMenu.open = false;
    });
    const reading = find(screen ? '#scrCard' : '.rf-fulltext-reading');
    const filters = find('.rf-reading-conditions');
    const filterToggle = find('.rf-reading-conditions-toggle');
    const annotations = !screen && find('#ftSide');
    const corners = el('div',{class:'sd-corners'});
    const listHelp = el('span',{class:'rf-corner-label','aria-hidden':'true'});
    const filterHelp = listHelp.cloneNode();
    const close = button('sd-close-list', () => toggle.click());
    close.textContent = '×';
    const back = button('arb-back', () => { view.conditions.close(); filterToggle.focus(); });
    const actions = el('div',{class:'sd-back'},back);
    const title = el('strong',{class:'sd-own'}), team = el('strong',{class:'sd-team',hidden:''});
    const waiting = el('span'), skipped = el('span');
    const stats = el('div',{class:'arb-stats',role:'status'},title,team,waiting,skipped);
    const progress = el('progress',{class:'sd-own'});
    const teamProgress = el('progress',{class:'sd-team',hidden:''});
    const track = el('div',{class:'sd-track'},progress,teamProgress);
    const position = el('span',{'aria-live':'polite',dir:'ltr'});
    const status = el('span',{class:'sd-state'});
    const caption = el('div',{class:'arb-caption sd-heading'},el('h3',{}),status);
    const footer = document.createComment('personal fields insertion point');
    const personal = RFScreeningPersonal.makeFields(view,footer);
    const reference = el('div',{class:'sd-reference'});
    const undoSlots = [];
    const moreLabel = el('summary',{});
    const documents = el('strong',{}), training = el('strong',{});
    const moreBody = el('div',{class:'rfl-group-body sd-more-body'},documents,training);
    const more = el('details',{class:'rfl-group sd-more'},moreLabel,moreBody);
    if (screen) {
      more.addEventListener('toggle', () => {
        if (!more.open) return;
        for (const group of command.querySelectorAll('details[open]')) {
          if (group !== more && !more.contains(group)) group.open = false;
        }
      });
      more.addEventListener('keydown', event => {
        if (event.key === 'Escape' && more.open && !event.defaultPrevented) {
          more.open = false;
          moreLabel.focus();
          event.preventDefault();
          event.stopPropagation();
        }
      });
      document.addEventListener('pointerdown', event => {
        for (const menu of page.querySelectorAll('.rfl-screen-commandbar .rfl-group[open]')) {
          if (!menu.contains(event.target)) menu.open = false;
        }
      }, true);
      moreBody.addEventListener('click', event => {
        if (event.target.closest('button,a')) more.open = false;
      });
    }
    let rows = [], index = -1, next = -1, moving = false, active = false;
    async function open(at) {
      const key = rows[at]?.article.zotero_key;
      if (!key || moving || !source.showing() || !source.ready() || key === source.current()?.zotero_key) return;
      moving = true;
      try { await source.open(key); }
      catch (error) { toast(error.message,'warn'); }
      finally { moving = false; update(); }
    }
    const prev = button('sd-prev', () => open(index-1));
    const forward = button('sd-next', () => open(index+1));
    const todo = button('sd-pending', () => open(next));
    const nav = el('div',{class:'rf-reader-pagination'},prev,position,forward,todo);
    const jump = el('input',{class:'input',type:'number',min:1,step:1,required:'',id:'sd-jump-'+stage});
    const locate = button('sd-locate', () => {
      if (!jump.reportValidity()) return;
      open(jump.valueAsNumber-1);
      view.progressDock.close();
    });
    jump.addEventListener('keydown', event => {
      if (event.key === 'Enter' && !event.isComposing) { event.preventDefault(); locate.click(); }
    });
    const go = el('label',{for:jump.id});
    const extras = el('div',{class:'arb-jump'},go,jump,locate);
    const size = el('select',{class:'input'}, ...['normal','large','small'].map(value=>el('option',{value})));
    const font = screen ? RFReadingWorkspace.fontMenu(size) : null;
    if (screen) {
      size.classList.add('sd-size');
      size.addEventListener('change', () => { page.dataset.arbSize = size.value; });
    }
    const toolbar = el('div',{class:'arb-toolbar sd-summary'},
      el('div',{class:'arb-summary'},stats),track,extras);
    const command = el('div',{class:'arb-navigation sd-command'},nav);
    function move(node, target, before = null) {
      if (!node || !node.parentNode) return;
      const mark = document.createComment('desktop position');
      node.before(mark);
      undoSlots.push(() => { if (mark.isConnected) mark.replaceWith(node); });
      target.insertBefore(node,before);
    }

    function keyLabels() {
      const prefix = screen ? '#btn' : '#ft';
      for (const [key,suffix,word] of [['1','Inc','desk.screenInclude'],['2','Skip','desk.skip'],['3','Exc','desk.screenExclude']]) {
        const choice = find(prefix+suffix);
        if (!choice) continue;
        choice.dataset.sdKey = key;
        choice.dataset.sdWord = T(word);
        choice.setAttribute('aria-keyshortcuts',key);
        choice.setAttribute('aria-label',key+' '+T(word));
      }
    }

    function renderProgress() {
      const total = rows.length;
      const shared = WorkflowControls.settings()?.task_kind === 'team';
      const counts = view.ready && view.scope === source.scope() && WorkflowControls.screeningProgress(stage);
      // Team settlement alone does not mean this reader submitted a decision.
      const done = rows.filter(row=>shared ? row.state==='include' || row.state==='exclude' : !pending(row)).length;
      // An unavailable queue and a successfully loaded, empty queue are different states.
      label(title,T(shared ? 'desk.personalCount' : 'desk.screenDone',view.ready ? done : '—',view.ready ? total : '—'));
      track.style.visibility = view.ready ? '' : 'hidden';
      progress.max = total || 1;
      progress.value = done;
      progress.setAttribute('aria-label',title.textContent);
      const paired = !!(shared && counts);
      toolbar.classList.toggle('sd-counted',!!counts);
      toolbar.classList.toggle('sd-paired',paired);
      team.hidden = teamProgress.hidden = !paired;
      if (paired) {
        label(team,T('desk.teamCount',counts.completed,counts.total));
        teamProgress.max = counts.total || 1;
        teamProgress.value = counts.completed;
        teamProgress.setAttribute('aria-label',team.textContent);
      }
      const nSkip = rows.filter(row => row.state === 'skip').length;
      label(skipped,view.ready ? T('desk.screenSkipped',nSkip) : '');
      // A personal skip is part of pending, never part of the team's completed count.
      view.progressDock.update(done,view.ready ? total : 0,nSkip,paired ? counts : null);
    }
    document.addEventListener('reviewflow:screening-progress',event=>{
      if (active && event.detail.stage === stage) renderProgress();
    });

    function update() {
      if (!active) return;
      keyLabels();
      personal.sync();
      listToggle.title = T('desk.more');
      listToggle.setAttribute('aria-label',T('reading.list')+' · '+T('desk.more'));
      rows = view.rows.filter(row => row.state !== 'not_retrieved');
      index = rows.findIndex(row => row.article.zotero_key === view.active?.zotero_key);
      next = rows.findIndex((row,i) => i > index && pending(row));
      if (next < 0) next = rows.findIndex((row,i) => i < index && pending(row));
      const total = rows.length, left = rows.filter(pending).length;
      label(waiting,view.ready ? T('desk.screenPending',left) : '');

      label(position,view.ready ? (index < 0 ? '–' : index+1)+' / '+total : '—');
      const state = rows[index]?.state;
      const stateText = T(({skip:'reading.skipped', include:'纳入', exclude:'排除', completed:'已完成'})[state] || 'desk.screenWaiting');
      if (status.textContent !== stateText || status.dataset.state !== (state || 'pending')) {
        status.dataset.state = state || 'pending';
        status.replaceChildren(RFReadingWorkspace.decisionMark(status.dataset.state,stateText));
      }
      status.hidden = index < 0;
      label(caption.firstChild,T('desk.screenOpinion'));
      label(prev,T('desk.previous'));
      label(forward,T('desk.next'));
      label(todo,T('desk.screenNext'));
      label(go,T('desk.go'));
      label(locate,T('desk.locate'));
      renderProgress();
      if (font) label(font.firstChild,T('desk.font'));
      size.setAttribute('aria-label',T('desk.font'));
      for (const opt of size.options) label(opt,T('desk.'+opt.value));
      prev.disabled = index <= 0;
      forward.disabled = index+1 >= total;
      todo.disabled = next < 0;
      jump.max = total || 1;
      jump.disabled = locate.disabled = !total;
      if (document.activeElement !== jump) jump.value = total ? Math.max(1,index+1) : '';
      close.setAttribute('aria-label',T('关闭'));
      label(back,T('desk.screenBack'));
      if (screen) {
        label(moreLabel,T('desk.more'));
        label(documents,T('文献工具'));
        label(training,T('训练与提醒'));
      }
      label(listHelp,T('reading.list'));
      label(filterHelp,T('reading.filter_panel'));
      toggle.title = listHelp.textContent;
      filterToggle.title = filterHelp.textContent;
      filterToggle.setAttribute('aria-label',filterHelp.textContent);
    }

    // renderScreen replaces its children on every item. Keep the original
    // buttons, note, tag inputs and their existing listeners together.
    function splitCard() {
      const row = body.querySelector(':scope > .scr-decisions');
      if (!active || !row) return;
      const paper = el('section',{class:'sd-paper'});
      const side = el('aside',{class:'sd-inspector'},caption);
      for (const child of [...body.children]) {
        (child.matches('.scr-decisions,.rf-tags,.scr-reason-tools,.scr-reason-carry,.scr-reason-error,#excReasonKeys')
          ? side : paper).append(child);
      }
      for (const field of paper.querySelectorAll('.scr-title-text,.absbox,.scr-authors')) field.dir = 'auto';
      const journal = paper.querySelector('.scr-journal');
      if (journal && journal.textContent !== '—') {
        const type = paper.querySelector('.scr-type')?.textContent;
        const text = [journal.textContent,type].filter(value => value && value !== '—').join(' · ');
        paper.querySelector('.scr-title-wrap')?.after(el('div',{class:'sd-journal','data-rf-verbatim':'',dir:'auto',text}));
      }
      side.append(footer);
      body.append(paper,side);
      window.RFTranslation?.mount(paper,side,corners);
      personal.sync();
      keyLabels();
    }
    if (screen) new MutationObserver(splitCard).observe(body,{childList:true});

    function showOpinion() {
      view.conditions.close();
      if (annotations && annotations.classList.contains('open')) find('#ftSideToggle').click();
    }
    // Let controls and dialogs handle their own arrows before navigating the queue.
    document.addEventListener('keydown', event => {
      if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
      if (!active || !source.showing() || !page.getClientRects().length || event.defaultPrevented ||
          event.repeat || event.isComposing || event.keyCode === 229 ||
          event.altKey || event.ctrlKey || event.metaKey || event.shiftKey ||
          event.target.isContentEditable || event.target.closest?.('input,textarea,select,[role="slider"],[role="tablist"],[role="menu"],[role="dialog"]') ||
          window.RFModalActive?.() || document.querySelector('dialog[open]')) return;
      const control = event.key === 'ArrowLeft' ? prev : forward;
      if (control.disabled) return;
      event.preventDefault();
      control.click();
    });
    // Keyboard exclusions must reveal the reason field even if a panel is open.
    document.addEventListener('keydown', event => {
      if (!active || !source.showing() || event.defaultPrevented || event.isComposing || event.repeat ||
          event.target.closest('input,textarea,select,[contenteditable=true],dialog') || document.querySelector('dialog[open]')) return;
      if (['1','2','3','Shift'].includes(event.key)) showOpinion();
    },true);
    if (annotations) {
      find('#ftSideToggle').addEventListener('click', () => {
        if (active && annotations.classList.contains('open')) view.conditions.close();
      });
      new MutationObserver(() => {
        if (active && !filters.hidden && annotations.classList.contains('open')) find('#ftSideToggle').click();
      }).observe(filters,{attributes:true,attributeFilter:['hidden']});
    }

    function enter() {
      const tools = find(screen ? '.rfl-screen-commandbar' : '.rf-document-toolbar');
      if (active || !desktop.matches || !tools) return;
      active = true;
      page.classList.add('rf-screening-desk');
      tools.before(command);
      view.progressDock.attach(toolbar,command);
      if (screen) tools.prepend(font);
      move(tools,command);
      move(find('[data-undo-stage]'),command,tools);
      move(toggle,corners);
      corners.append(listHelp);
      move(filterToggle,corners);
      corners.append(filterHelp);
      toggle.classList.add('rf-corner');
      filterToggle.classList.add('rf-corner');
      const head = panel.querySelector('header');
      for (const item of head.querySelectorAll(':scope > button')) move(item,listItems);
      head.append(listMenu,close);
      const query = find('.rf-reading-query');
      move(query.querySelector('.rf-reading-result'),filters.firstChild,filters.firstChild.lastChild);
      move(query,filters,filters.firstChild.nextSibling);
      filters.append(actions);
      if (screen) {
        // Keep the original menu bodies so late-mounted controls keep working.
        move(tools.querySelector('.rfl-documents > .rfl-group-body'),moreBody,training);
        move(tools.querySelector('.rfl-progress > .rfl-group-body'),moreBody);
        tools.append(more);
        body.before(corners);
        splitCard();
      } else {
        const menu = tools.querySelector('.rf-preview-evidence-menu');
        if (menu) move(find('#ftMatchPdfs'),menu,menu.firstChild);
        const inspector = find('.ft-decide');
        inspector.prepend(caption);
        inspector.append(footer);
        move(find('#ftScreeningNotice'),reading,reading.firstChild);
        move(find('#ftDocTitle'),reference);
        reference.prepend(corners);
        find('.ft-layout').prepend(reference);
      }
      update();
    }
    function leave() {
      if (!active) return;
      active = false;
      personal.sync(false);
      page.classList.remove('rf-screening-desk');
      for (const restore of undoSlots.reverse()) restore();
      undoSlots.length = 0;
      for (const control of [toggle,filterToggle]) control.classList.remove('rf-corner');
      listMenu.open = more.open = false;
      view.progressDock.detach();
      font?.remove();
      for (const node of [caption,footer,actions,toolbar,command,corners,reference,close,more,listMenu]) node.remove();
      find('.sd-journal')?.remove();
      for (const choice of page.querySelectorAll('[data-sd-key]')) {
        if (choice.dataset.sdKey !== '2') choice.removeAttribute('aria-keyshortcuts');
        choice.removeAttribute('aria-label');
        delete choice.dataset.sdKey;
        delete choice.dataset.sdWord;
      }
      if (screen) for (const group of body.querySelectorAll(':scope > .sd-paper,:scope > .sd-inspector'))
        group.replaceWith(...group.children);
      if (screen) {
        body.querySelector('#mt-reading')?.remove();
        window.RFTranslation?.compact(body);
      }
    }
    function adapt() {
      if (active && !source.showing()) { personal.sync(); listMenu.open = false; view.progressDock.close(); }
      if (!desktop.matches) leave();
      else requestAnimationFrame(enter);
    }
    // Restore before the mobile composer records its own control positions.
    window.addEventListener('resize',adapt,{capture:true});
    document.addEventListener('reviewflow:workspace-modules-ready',adapt);
    document.addEventListener('reviewflow:workspace-changed',adapt);
    adapt();
    return {update,get active(){return active;},refreshNote(){if (active) personal.refresh();}};
  }
  window.RFReadingWorkspace.attachScreeningDesk(create);
})();
