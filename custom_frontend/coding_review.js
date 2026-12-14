/* Coding review desk of a team task: the entry button on the toolbar of the coding page, the
 * dialog that holds the desk and what it says while there is nothing to review in it.
 *
 * The button is put on the page at run time, right after the personal worklist button, so the
 * toolbar's markup is not touched. Who sees it is the server's verdict (GET …/coding/review/access),
 * asked for each task the coding page is opened on and again every time the desk is opened, so a
 * role taken away is honoured the next time: a coder does not see the button, the adjudicator sees
 * it, the owner who is not an adjudicator sees it marked read-only, and a task that is not a team
 * task has no button at all.
 *
 * The server's switch is read once when the app is entered (window.RFCodingReview.setSwitch). Off:
 * no button, the desk does not open and nothing is asked of the review routes. An older server whose
 * answer has no such item shows the desk.
 *
 * Narrower than 900px the dialog fills the window. The desk closes when the task changes and
 * follows a change of language.
 */
(() => {
  'use strict';
  const label = (key, ...args) => T('coding_review.' + key, ...args);
  const style = el('style', {text: [
    'dialog.rf-coding-review{box-sizing:border-box;width:min(1180px,94vw);max-width:none;max-height:92vh;overscroll-behavior:contain}',
    '.rf-coding-review-head{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:12px}',
    '.rf-coding-review-head h3{margin:0}',
    '.rf-coding-review-coders{margin:0 0 8px;overflow-wrap:anywhere}',
    /* Narrower than 900px the desk fills the window. The page's own mobile rules give every modal
       dialog a margin and a width short of the window (body.rf-mobile-app-preview dialog:modal);
       the second selector and the "important" flags are what outlasts them, as the pilot dialog's
       full-screen rule does. */
    '@media(max-width:900px){dialog.rf-coding-review,body.rf-mobile-app-preview dialog.rf-coding-review:modal{inset:0!important;width:100vw!important;height:100dvh!important;max-width:none!important;max-height:none!important;margin:0!important;border:0!important;border-radius:0!important;padding:12px!important}}',
  ].join('\n')});
  document.head.append(style);

  const button = (text, onclick, attrs = {}) => el('button', {type: 'button', class: 'btn b-out sm', ...attrs, text, onclick});
  const entry = button('', () => open(), {id: 'rfCodingReviewEntry', hidden: ''});
  const title = el('h3', {id: 'rf-coding-review-title', tabindex: '-1'});
  const close = button('', () => dialog.close());
  const notice = el('p', {class: 'hint', role: 'note', hidden: ''});
  const coders = el('p', {class: 'hint rf-coding-review-coders'});
  const status = el('p', {role: 'status'});
  const body = el('div', {class: 'rf-coding-review-body'});
  const dialog = el('dialog', {class: 'wf-source-dialog rf-coding-review', 'aria-labelledby': title.id},
    el('div', {class: 'rf-coding-review-head'}, title, close), notice, coders, body, status);
  /* After the personal worklist button; that one is put after the "next" button of the toolbar. */
  const anchor = document.getElementById('rfCodingWorklist') || document.getElementById('cbNext');
  if (anchor) anchor.after(entry);
  document.body.append(dialog);

  let switchedOn = true;
  /* The verdict behind the entry button, by task: only a task with a verdict that lets the desk be
     opened shows the button. */
  const verdicts = new Map();
  let asking = 0;
  let opening = 0;
  let openedTask = null;
  let shown = null;

  const writable = verdict => verdict?.can_write === true && verdict?.can_freeze === true;
  const mayOpen = verdict => verdict?.team === true && verdict?.can_open === true;
  /* The server names a coder with the account number when the account cannot be found any more (a
     task package imported on another server): say so, instead of a bare number or another person. */
  const coderName = coder => {
    const name = String(coder?.name ?? '').trim();
    const id = String(coder?.rater_id ?? '').trim();
    return name && name !== id ? name : label('coder_left', id);
  };
  /* What the desk says while there is nothing to review in it. The coders are the ones the server
     has values of; before the first fetch there are none. */
  const emptyKeys = cells => [
    ...(cells.total === 0 ? ['no_records'] : []),
    ...((cells.coders || []).length === 0 ? ['no_coders'] : []),
  ];

  function syncEntry() {
    const verdict = verdicts.get(S.task?.task_id);
    const show = switchedOn && mayOpen(verdict);
    entry.hidden = !show;
    if (show) entry.textContent = label(writable(verdict) ? 'entry' : 'entry_readonly');
  }

  /* Asks the server who this account is on this task; a refusal is a verdict without the desk. */
  async function askEntry() {
    const taskId = S.task?.task_id;
    if (!switchedOn || !taskId) return;
    const ticket = ++asking;
    let verdict = null;
    try {
      verdict = await api(taskApi() + '/coding/review/access');
    } catch (error) {
      verdict = error?.status === 403 ? {team: false, can_open: false} : null;
    }
    if (ticket !== asking || S.task?.task_id !== taskId) return;
    if (verdict) verdicts.set(taskId, verdict);
    else verdicts.delete(taskId);
    syncEntry();
  }

  function render() {
    const {verdict, cells, error} = shown || {};
    const readonly = !writable(verdict);
    title.textContent = label('entry');
    close.textContent = T('关闭');
    dialog.classList.toggle('rf-readonly', readonly);
    /* The owner sees everything the adjudicator sees, but may not write: say so at the top. */
    notice.hidden = !(verdict?.is_owner === true && readonly);
    notice.textContent = notice.hidden ? '' : label('owner_readonly');
    coders.replaceChildren();
    body.replaceChildren();
    const lines = [];
    if (error) lines.push(label('load_failed', error.message));
    else if (!cells) lines.push(label('loading'));
    else {
      const names = (cells.coders || []).map(coderName);
      coders.textContent = names.length ? label('coders', names.join(' · ')) : '';
      if (cells.total > 0) lines.push(label('records', cells.total));
      lines.push(...emptyKeys(cells).map(key => label(key)));
    }
    status.textContent = lines.join(' ');
  }

  /* Reads the first page of the desk. What was read when the task or the opening changed on the
     way is dropped. */
  async function load() {
    const ticket = opening;
    try {
      const cells = await api(taskApi() + '/coding/review/cells?offset=0&limit=50');
      if (ticket !== opening) return;
      shown = {...shown, cells, error: null};
    } catch (error) {
      if (ticket !== opening) return;
      shown = {...shown, cells: null, error};
    }
    render();
  }

  /* Opens the desk for the task on screen. The verdict is asked for again, so a role taken away
     since the button appeared is honoured now: the desk does not open and the button goes. */
  async function open() {
    const taskId = S.task?.task_id;
    if (!switchedOn || !taskId || dialog.open) return false;
    const ticket = ++opening;
    let verdict = null;
    try {
      verdict = await api(taskApi() + '/coding/review/access');
    } catch (error) {
      if (ticket !== opening || S.task?.task_id !== taskId) return false;
      if (error?.status !== 403) {
        toast(label('load_failed', error.message), 'warn');
        return false;
      }
    }
    if (ticket !== opening || S.task?.task_id !== taskId) return false;
    if (!mayOpen(verdict)) {
      verdicts.delete(taskId);
      syncEntry();
      toast(label('no_access'), 'warn');
      return false;
    }
    verdicts.set(taskId, verdict);
    syncEntry();
    shown = {verdict, cells: null, error: null};
    openedTask = taskId;
    render();
    dialog.showModal();
    title.focus({preventScroll: true});
    await load();
    return true;
  }

  function contextChanged(event) {
    if (dialog.open && openedTask !== (S.task?.task_id || null)) dialog.close();
    /* Entering the coding page, or another task on it: ask again. Loading another record of the
       same task changes nothing about who may open the desk. */
    if (event.type !== 'reviewflow:coding-form-loaded' && S.page === 'bench') askEntry();
    else syncEntry();
  }
  for (const name of ['workspace-changed', 'task-context-changed', 'coding-form-loaded']) {
    document.addEventListener('reviewflow:' + name, contextChanged);
  }
  document.addEventListener('reviewflow:language-changed', () => {
    syncEntry();
    if (dialog.open) render();
  });
  /* The word that the dialog closed arrives a step after it closed. It must not call off an
     opening asked for in between: what was being read for the desk before is dropped by the next
     opening itself (it counts the openings). */
  dialog.addEventListener('close', () => { openedTask = null; });
  syncEntry();

  window.RFCodingReview = {
    /* The server's switch, read once when the app is entered. Off: the button goes, an open desk
       closes and nothing more is asked of the review routes until the page says otherwise. */
    setSwitch(on) {
      switchedOn = on !== false;
      asking++;
      verdicts.clear();
      if (!switchedOn && dialog.open) dialog.close();
      syncEntry();
    },
    isOn: () => switchedOn,
    open,
    writable,
    mayOpen,
    coderName,
    emptyKeys,
  };
})();
