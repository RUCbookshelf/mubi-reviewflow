/* Coding review desk of a team task: the entry button on the toolbar of the coding page, the
 * dialog that holds the desk, and in it the fetch of the coders' latest coding, the list of the
 * records with its filters and its pages, the table of the cells and the area where one cell is
 * reviewed; then what works on many cells at once: taking every cell all coders filled alike, the
 * keys of the desk, and the dialog that freezes a version.
 *
 * The button is put on the page at run time, right after the personal worklist button, so the
 * toolbar's markup is not touched. Who sees it is the server's verdict (GET …/coding/review/access),
 * asked for each task the coding page is opened on and again every time the desk is opened, so a
 * role taken away is honoured the next time: a coder does not see the button, the adjudicator sees
 * it, the owner who is not an adjudicator sees it marked read-only, and a task that is not a team
 * task has no button at all. The owner who may only read sees what the adjudicator sees and none
 * of the controls that write.
 *
 * The server's switch is read once when the app is entered (window.RFCodingReview.setSwitch). Off:
 * no button, the desk does not open and nothing is asked of the review routes. An older server whose
 * answer has no such item shows the desk.
 *
 * Fetching copies what every coder saved on the coding page into the shared store, for the whole
 * coding queue whatever the list is filtered to, 100 records a request; a request that is sent
 * again after a failure keeps its request number, so the server answers the retry from its
 * receipt. Saving a review result sends what was seen (the numbers of the coder records) and keeps
 * its request number for a retry as well; when the server answers that a coder changed the value
 * meanwhile, the cell is read again and what was typed is kept.
 *
 * Every address is fixed when a request begins, and when the task on the page changes while the
 * desk is open nothing that was on its way goes on: the fetch of the old task waits in the memory
 * of the task and is taken up from where it stopped.
 *
 * Narrower than 900px the desk fills the window and the list of the records becomes a picker;
 * narrower than 700px every field is a card instead of a table row. The desk is drawn again only
 * when the window crosses one of these two widths. It closes when the task changes and follows a
 * change of language.
 */
(() => {
  'use strict';
  const label = (key, ...args) => T('coding_review.' + key, ...args);
  /* The states of a cell, in the order of the filter. */
  const STATUSES = ['disagreement', 'stale', 'pending_review', 'revision_mismatch', 'not_started', 'consensus'];
  /* A cell that holds a coder's value and is not settled yet; the field that changed is reviewed
     only after the next fetch. */
  const needsReview = field => field.raters.length > 0 && field.status !== 'consensus'
    && field.status !== 'revision_mismatch';
  const PAGE = 50;         /* records on a page of the list */
  const BATCH = 100;       /* records in one request of the fetch: one team write window */
  const SEARCH_PAUSE = 300; /* milliseconds of pause in the typing before the titles are searched */
  const ADOPT_BATCH = 500; /* cells in one request of taking every agreed cell */
  const FREEZE_LIMIT = 10000; /* the most cells one frozen version holds */
  const FREEZE_PAGE = 100;  /* versions on a page of their list */
  const DIFF_PAGE = 50;     /* differences on a page of the list of two versions compared */
  const NARROW = 900;      /* below this the desk fills the window and the list becomes a picker */
  const CARDS = 700;       /* below this every field is a card */
  const SOURCE = {page: 'coding_review'};
  const STALE = 'coding_consensus_inputs_stale';
  const style = el('style', {text: [
    'dialog.rf-coding-review{box-sizing:border-box;width:min(1180px,94vw);max-width:none;max-height:92vh;overscroll-behavior:contain}',
    '.rf-coding-review-head{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:12px}',
    '.rf-coding-review-head h3{margin:0}',
    '.rf-coding-review-coders{margin:0 0 8px;overflow-wrap:anywhere}',
    '.rf-coding-review-tools{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px;margin:0 0 10px}',
    '.rf-coding-review-filters{display:flex;flex-wrap:wrap;align-items:center;gap:8px 16px;margin:0 0 12px}',
    '.rf-coding-review-search{flex:1 1 180px;min-width:0}',
    '.rf-coding-review-search .input{width:100%;box-sizing:border-box}',
    '.rf-coding-review-main{display:grid;grid-template-columns:minmax(220px,300px) minmax(0,1fr);gap:16px;align-items:start}',
    '.rf-coding-review-list{list-style:none;margin:0;padding:0;max-height:52vh;overflow:auto}',
    '.rf-coding-review-list button{display:block;width:100%;text-align:start;white-space:normal;margin:0 0 4px}',
    '.rf-coding-review-list li[aria-current=true] button{font-weight:600;outline:2px solid var(--primary);outline-offset:-2px}',
    '.rf-coding-review-dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-inline-end:6px;background:var(--muted)}',
    '.rf-coding-review-dot[data-status=disagreement],.rf-coding-review-dot[data-status=stale],.rf-coding-review-dot[data-status=revision_mismatch]{background:var(--amber)}',
    '.rf-coding-review-dot[data-status=consensus]{background:var(--primary)}',
    '.rf-coding-review-pager{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-top:8px}',
    '.rf-coding-review-picker{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px;margin:0 0 12px}',
    '.rf-coding-review-picker select{flex:1 1 200px;min-width:0}',
    '.rf-coding-review-detail-head{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px;margin:0 0 10px}',
    '.rf-coding-review-detail-head h4{margin:0;flex:1 1 240px;min-width:0;overflow-wrap:anywhere}',
    '.rf-coding-review-grid{overflow:auto}',
    '.rf-coding-review-table{width:100%;border-collapse:collapse;font-size:.9rem}',
    '.rf-coding-review-table th,.rf-coding-review-table td{border-bottom:1px solid var(--border);padding:6px 8px;text-align:start;vertical-align:top}',
    '.rf-coding-review-table th{white-space:nowrap}',
    '.rf-coding-review-note{display:block;margin-top:2px;color:var(--muted);font-size:.82rem}',
    '.rf-coding-review-name{background:none;border:0;padding:0;color:var(--primary);font:inherit;text-align:start;cursor:pointer}',
    '.rf-coding-review-card{border:1px solid var(--border);border-radius:10px;padding:10px 12px;margin:0 0 10px}',
    '.rf-coding-review-card-line{display:flex;justify-content:space-between;gap:12px;margin:2px 0}',
    '.rf-coding-review-area{border-top:1px solid var(--border);margin-top:14px;padding-top:12px}',
    '.rf-coding-review-area:empty{border-top:0;margin-top:0;padding-top:0}',
    '.rf-coding-review-area h4{margin:0 0 8px}',
    '.rf-coding-review-area label{display:block;margin:6px 0}',
    '.rf-coding-review-area textarea{width:100%;min-height:72px;box-sizing:border-box}',
    '.rf-coding-review-area .input{max-width:100%;box-sizing:border-box}',
    '.rf-coding-review-actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:10px}',
    /* What the page hides stays hidden: a row that carries a display rule of its own (the picker,
       the pager) would otherwise be laid out again in spite of its "hidden". */
    '.rf-coding-review [hidden]{display:none!important}',
    '.rf-coding-review-foot{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px 12px;margin-top:12px}',
    'dialog.rf-coding-review-ask{width:min(520px,94vw)}',
    '.rf-coding-review-ask p{margin:8px 0 14px;overflow-wrap:anywhere}',
    'dialog.rf-coding-review-freeze{width:min(560px,94vw)}',
    '.rf-coding-review-freeze p{margin:6px 0;overflow-wrap:anywhere}',
    '.rf-coding-review-freeze label{display:block;margin:12px 0 4px}',
    /* The frozen versions: the list grouped by name, one version, two compared. Narrower than
       700px the checksum column of the list is not shown. */
    'dialog.rf-coding-review-records{width:min(960px,94vw)}',
    '.rf-coding-review-records-view{overflow:auto}',
    '.rf-coding-review-versions tbody+tbody tr:first-child td{border-top:2px solid var(--border)}',
    '.rf-coding-review-mark{display:inline-block;margin-inline-start:8px;padding:0 7px;border:1px solid var(--primary);border-radius:10px;font-size:.78rem;white-space:nowrap}',
    '.rf-coding-review-diff td{white-space:pre-wrap;overflow-wrap:anywhere}',
    /* The kind of a difference and the two values are never broken in the middle of a word or a
       number, on a phone too; the report and the reason wrap instead. */
    '.rf-coding-review-diff td:nth-child(1),.rf-coding-review-diff td:nth-child(n+3):nth-child(-n+5){white-space:nowrap;overflow-wrap:normal}',
    /* The reason wraps at its spaces, as any sentence does, and not in the middle of a word. On a
       phone the table keeps the width it needs and scrolls sideways inside the dialog instead. */
    '.rf-coding-review-diff td:nth-child(6){overflow-wrap:normal}',
    '.rf-coding-review-diff{min-width:560px}',
    /* Narrower than 700px the differences do not scroll sideways: each one is a card of its own.
       The kind, then the report and the field, take the whole width; the old value, the arrow and
       the new value share one line (from right to left the old value stands on the right, as in
       the table); the reason comes last with its word in front of it. */
    '@media(max-width:700px){.rf-coding-review-diff{min-width:0}.rf-coding-review-diff thead{display:none}.rf-coding-review-diff tbody{display:block}.rf-coding-review-diff tbody tr{display:grid;grid-template-columns:minmax(0,1fr) auto minmax(0,1fr);gap:4px 8px;border:1px solid var(--border);border-radius:10px;padding:8px 10px;margin:0 0 10px}.rf-coding-review-diff tbody td{display:block;min-width:0;border:0!important;padding:0!important;white-space:normal!important;overflow-wrap:anywhere!important}.rf-coding-review-diff td:nth-child(-n+2),.rf-coding-review-diff td:nth-child(6){grid-column:1/-1}.rf-coding-review-diff td:nth-child(1){font-weight:600}.rf-coding-review-diff td:nth-child(4){text-align:center}.rf-coding-review-diff td:nth-child(6)::before{content:attr(data-label) " ";color:var(--muted)}}',
    /* The block that chooses a frozen version in the panel that saves an analysis (a dialog of
       another script, watched for and dressed at run time). */
    '.rf-coding-review-cite{margin:10px 0 12px}',
    '.rf-coding-review-cite label{display:block;margin:6px 0}',
    '.rf-coding-review-cite select{max-width:100%;box-sizing:border-box}',
    '.rf-coding-review-cite p{margin:6px 0;overflow-wrap:anywhere}',
    '.rf-coding-review-cite [hidden]{display:none!important}',
    '.rf-coding-review-kind select{width:auto;min-width:160px}',
    '@media(max-width:700px){.rf-coding-review-versions th:last-child,.rf-coding-review-versions td:last-child{display:none}}',
    /* Narrower than 900px the desk fills the window. The page's own mobile rules give every modal
       dialog a margin and a width short of the window (body.rf-mobile-app-preview dialog:modal);
       the second selector and the "important" flags are what outlasts them, as the pilot dialog's
       full-screen rule does. */
    '@media(max-width:900px){dialog.rf-coding-review,body.rf-mobile-app-preview dialog.rf-coding-review:modal{inset:0!important;width:100vw!important;height:100dvh!important;max-width:none!important;max-height:none!important;margin:0!important;border:0!important;border-radius:0!important;padding:12px!important}}',
    '@media(max-width:900px){.rf-coding-review-main{grid-template-columns:minmax(0,1fr)}}',
  ].join('\n')});
  document.head.append(style);

  const button = (text, onclick, attrs = {}) => el('button', {type: 'button', class: 'btn b-out sm', ...attrs, text, onclick});
  const entry = button('', () => open(), {id: 'rfCodingReviewEntry', hidden: ''});
  const title = el('h3', {id: 'rf-coding-review-title', tabindex: '-1'});
  const close = button('', () => leaveDesk());
  const notice = el('p', {class: 'hint', role: 'note', hidden: ''});
  const coders = el('p', {class: 'hint rf-coding-review-coders'});
  const status = el('p', {role: 'status'});
  /* The fetch of the coders' latest coding, and what takes every cell they filled alike. */
  const fetchedAt = el('span', {class: 'hint'});
  const fetchButton = button('', () => fetchLatest(), {id: 'rf-coding-review-fetch'});
  const adoptButton = button('', () => adoptAll(), {id: 'rf-coding-review-adopt'});
  const tools = el('div', {class: 'rf-coding-review-tools'}, fetchButton, fetchedAt, adoptButton);
  /* The filters of the list. */
  const statusFilter = el('select', {class: 'input'});
  const sourceFilter = el('select', {class: 'input'});
  const statusWord = el('span');
  const sourceWord = el('span');
  const sourceWrap = el('label', {class: 'rf-coding-review-filter'}, sourceWord, sourceFilter);
  const statusWrap = el('label', {class: 'rf-coding-review-filter'}, statusWord, statusFilter);
  /* The search of the titles, with the filters. The box is made once: what is typed in it stays
     while the desk is drawn again. */
  const searchBox = el('input', {type: 'search', id: 'rf-coding-review-search', class: 'input rf-coding-review-search', autocomplete: 'off'});
  const filters = el('div', {class: 'rf-coding-review-filters'}, statusWrap, sourceWrap, searchBox);
  /* The list of the records (wide), the picker in its place (narrow). */
  const list = el('ul', {class: 'rf-coding-review-list'});
  const range = el('span', {class: 'hint'});
  const previousPage = button('', () => turnPage(-1));
  const nextPage = button('', () => turnPage(1));
  const listPager = el('div', {class: 'rf-coding-review-pager'}, previousPage, range, nextPage);
  const listPane = el('div', {class: 'rf-coding-review-list-pane'}, list, listPager);
  const picker = el('select', {class: 'input'});
  const position = el('span', {class: 'hint'});
  const previousRecord = button('', () => stepRecord(-1));
  const nextRecord = button('', () => stepRecord(1));
  const pickerPane = el('div', {class: 'rf-coding-review-picker'}, picker,
    el('div', {class: 'rf-coding-review-pager'}, previousRecord, position, nextRecord));
  /* The record on screen: its cells, then the area where one of them is reviewed. */
  const detailHead = el('h4', {class: 'rf-coding-review-detail-head'});
  const grid = el('div', {class: 'rf-coding-review-grid'});
  const review = el('div', {class: 'rf-coding-review-area'});
  const detail = el('div', {class: 'rf-coding-review-detail'}, detailHead, grid, review);
  const columns = el('div', {class: 'rf-coding-review-main'}, listPane, detail);
  const body = el('div', {class: 'rf-coding-review-body'}, tools, filters, pickerPane, columns);
  /* Under the desk: the keys, the way to the dialog that freezes a version, and the way to the
     versions that were frozen. */
  const keysHint = el('span', {class: 'hint'});
  const freezeButton = button('', () => openFreeze(), {id: 'rf-coding-review-freeze'});
  const recordsButton = button('', () => openRecords(), {id: 'rf-coding-review-records'});
  const foot = el('div', {class: 'rf-coding-review-foot'}, keysHint, freezeButton, recordsButton);
  /* The way from the shared mode of the coding worklist to the desk; the worklist takes the button
     and shows it under its option, and says here how it closes itself. */
  let closeWorklist = null;
  const worklistButton = button('', async () => { closeWorklist?.(); await open(); }, {id: 'rf-coding-review-open', hidden: ''});
  /* Every sentence of the desk is asked for through the page's dictionary by the script itself,
     and a change of language renders it again; so the page's automatic translation is told to
     leave the dialog alone: the titles, the names of fields and coders and the values are the
     users' own words and are shown as they are (a field called like a sentence of the page would
     otherwise be translated). */
  const dialog = el('dialog', {class: 'wf-source-dialog rf-coding-review', 'aria-labelledby': title.id, translate: 'no'},
    el('div', {class: 'rf-coding-review-head'}, title, close), notice, coders, body, status, foot);
  /* A question with two ways out: before a reason that was typed is left, and before many cells
     are written at once. It closes with the way that was chosen. */
  const askTitle = el('h3', {id: 'rf-coding-review-ask-title', tabindex: '-1'});
  const askText = el('p');
  const askNo = button('', () => askDialog.close('cancel'));
  const askYes = button('', () => askDialog.close('ok'), {class: 'btn b-inc sm'});
  const askDialog = el('dialog', {class: 'wf-source-dialog rf-coding-review rf-coding-review-ask', translate: 'no',
    'aria-labelledby': askTitle.id}, askTitle, askText, el('div', {class: 'rf-coding-review-actions'}, askNo, askYes));
  /* The dialog that freezes a version: its name, what goes in and what does not, the warning, and
     the one request that writes it. */
  const freezeTitle = el('h3', {id: 'rf-coding-review-freeze-title', tabindex: '-1'});
  const freezeClose = button('', () => freezeDialog.close());
  const freezeNameLabel = el('label', {for: 'rf-coding-review-freeze-name'});
  const freezeName = el('input', {id: 'rf-coding-review-freeze-name', class: 'input', maxlength: '200', autocomplete: 'off'});
  const freezeNameHint = el('p', {class: 'hint'});
  const freezeCounts = el('p');
  const freezeWarning = el('p', {role: 'note', hidden: ''});
  const freezeConfirm = el('p');
  const freezeCancel = button('', () => freezeDialog.close());
  const freezeSend = button('', () => sendFreeze(), {id: 'rf-coding-review-freeze-send', class: 'btn b-inc sm'});
  const freezeStatus = el('p', {role: 'status'});
  const freezeDialog = el('dialog', {class: 'wf-source-dialog rf-coding-review rf-coding-review-freeze', translate: 'no',
    'aria-labelledby': freezeTitle.id},
    el('div', {class: 'rf-coding-review-head'}, freezeTitle, freezeClose),
    freezeNameLabel, freezeName, freezeNameHint, freezeCounts, freezeWarning, freezeConfirm,
    el('div', {class: 'rf-coding-review-actions'}, freezeCancel, freezeSend), freezeStatus);
  /* The frozen versions in one dialog with three views, of which the one on screen is shown: the
     list of the versions grouped by their name; one version with the value and the reason of every
     cell, report by report; and two versions compared. */
  const recordsTitle = el('h3', {id: 'rf-coding-review-records-title', tabindex: '-1'});
  const recordsClose = button('', () => recordsDialog.close());
  const recordsStatus = el('p', {role: 'status'});
  const recordsTable = el('table', {class: 'rf-coding-review-table rf-coding-review-versions'});
  const recordsListView = el('div', {class: 'rf-coding-review-records-view'}, recordsTable);
  const versionHead = el('p', {class: 'hint'});
  const compareButton = button('', () => openCompare(), {id: 'rf-coding-review-compare'});
  const previousVersion = button('', () => stepVersion(-1));
  const nextVersion = button('', () => stepVersion(1));
  const versionActions = el('div', {class: 'rf-coding-review-actions'}, compareButton, previousVersion, nextVersion);
  const versionPicker = el('select', {class: 'input'});
  const versionPosition = el('span', {class: 'hint'});
  const previousReport = button('', () => stepReport(-1));
  const nextReport = button('', () => stepReport(1));
  const versionPickerRow = el('div', {class: 'rf-coding-review-picker'}, versionPicker,
    el('div', {class: 'rf-coding-review-pager'}, previousReport, versionPosition, nextReport));
  const versionReportTitle = el('h4', {class: 'rf-coding-review-detail-head'});
  const versionTable = el('table', {class: 'rf-coding-review-table rf-coding-review-version'});
  const versionGrid = el('div', {class: 'rf-coding-review-grid'}, versionTable);
  const versionView = el('div', {class: 'rf-coding-review-records-view'}, versionHead, versionActions,
    versionPickerRow, versionReportTitle, versionGrid);
  const compareBase = el('select', {class: 'input'});
  const compareHead = el('select', {class: 'input'});
  const compareBaseWrap = el('label', {class: 'rf-coding-review-filter'}, el('span'), compareBase);
  const compareHeadWrap = el('label', {class: 'rf-coding-review-filter'}, el('span'), compareHead);
  const compareForm = el('div', {class: 'rf-coding-review-filters'}, compareBaseWrap, compareHeadWrap);
  const compareSummary = el('p');
  const compareKind = el('select', {class: 'input'});
  const compareKindWrap = el('label', {class: 'rf-coding-review-filter rf-coding-review-kind'}, el('span'), compareKind);
  const compareNotice = el('p', {class: 'hint', role: 'note', hidden: ''});
  const compareTable = el('table', {class: 'rf-coding-review-table rf-coding-review-diff'});
  const compareGrid = el('div', {class: 'rf-coding-review-grid'}, compareTable);
  const comparePrevious = button('', () => stepDiff(-1));
  const compareRange = el('span', {class: 'hint'});
  const compareNext = button('', () => stepDiff(1));
  const comparePager = el('div', {class: 'rf-coding-review-pager'}, comparePrevious, compareRange, compareNext);
  const compareView = el('div', {class: 'rf-coding-review-records-view'}, compareForm, compareSummary,
    compareKindWrap, compareNotice, compareGrid, comparePager);
  const recordsDialog = el('dialog', {class: 'wf-source-dialog rf-coding-review rf-coding-review-records',
    'aria-labelledby': recordsTitle.id, translate: 'no'},
    el('div', {class: 'rf-coding-review-head'}, recordsTitle, recordsClose), recordsStatus,
    recordsListView, versionView, compareView);
  /* After the personal worklist button; that one is put after the "next" button of the toolbar. */
  const anchor = document.getElementById('rfCodingWorklist') || document.getElementById('cbNext');
  if (anchor) anchor.after(entry);
  document.body.append(dialog, askDialog, freezeDialog, recordsDialog);

  let switchedOn = true;
  /* The verdict behind the entry button, by task: only a task with a verdict that lets the desk be
     opened shows the button. */
  const verdicts = new Map();
  /* What the page remembers of the desk, by task: when its coding was last fetched, which cells a
     coder cleared since, a fetch that stopped half way and waits to be sent on, and the number of
     the last review result that was sent. */
  const memory = new Map();
  let asking = 0;
  let opening = 0;
  let openedTask = null;
  /* The search of the titles waits for a pause in the typing, and not while an input method is
     still putting a word together; a page that comes back after a newer one was asked for is
     dropped. */
  let searchTimer = null;
  let composing = false;
  let readings = 0;
  let shown = null;
  /* How the desk is laid out now; the desk is drawn again only when the window changes it. */
  const layoutOf = width => width < CARDS ? 'cards' : width < NARROW ? 'picker' : 'list';
  let layout = layoutOf(window.innerWidth);
  /* What the freeze dialog holds between its opening and its answer. */
  let freeze = null;
  /* What the dialog of the frozen versions holds between its opening and its closing, and the
     number of its openings and readings: an answer that comes back after a newer one was asked for,
     or after the dialog closed, is dropped. */
  let records = null;
  let recordings = 0;
  /* The question that is open and waits for its way out. */
  let asked = null;
  /* The controls of the review area that take the focus after a save or a key. */
  let firstOption = null;
  let manualControl = null;

  const writable = verdict => verdict?.can_write === true && verdict?.can_freeze === true;
  const mayOpen = verdict => verdict?.team === true && verdict?.can_open === true;
  /* Tasks whose server does not know the desk: an old server answers "not found" for its route.
     There the shared mode of the coding worklist stays as it was before the desk existed. */
  const legacy = new Set();
  /* Whether the desk can be opened from the coding worklist now: the server's switch is on, the
     server has the desk, and this account may open it on this task. */
  const fromWorklist = () => switchedOn && !legacy.has(S.task?.task_id) && mayOpen(verdicts.get(S.task?.task_id));
  /* Whether the shared mode of the coding worklist is offered on this task: to whom the desk can be
     opened. With the server's switch off, or on a server without the desk, it is offered as before
     the desk existed. A task whose verdict is not known yet does not offer it. */
  const sharedAllowed = () => fromWorklist() || !switchedOn || legacy.has(S.task?.task_id);
  /* The server names a coder with the account number when the account cannot be found any more (a
     task package imported on another server): say so, instead of a bare number or another person. */
  const coderName = coder => {
    const name = String(coder?.name ?? '').trim();
    const id = String(coder?.rater_id ?? '').trim();
    return name && name !== id ? name : label('coder_left', id);
  };
  /* The value of a cell as it is read: "not filled" for nothing, a list with commas. */
  const valueText = value => value === null || value === undefined || value === '' ? label('unfilled_cell')
    : Array.isArray(value) ? (value.length ? value.map(String).join(', ') : label('unfilled_cell'))
      : String(value);
  const optionName = option => typeof option === 'string' ? option : String(option?.label ?? option?.value ?? '');
  const optionValue = option => typeof option === 'string' ? option : option?.value;
  /* The moment a record was saved, as month-day hour:minute of this computer. */
  const two = number => String(number).padStart(2, '0');
  const moment = text => {
    const date = new Date(text);
    return Number.isNaN(date.getTime()) ? String(text) : `${two(date.getMonth() + 1)}-${two(date.getDate())} ${two(date.getHours())}:${two(date.getMinutes())}`;
  };
  const cellId = (itemKey, fieldKey) => JSON.stringify([itemKey, fieldKey]);
  const itemOf = () => shown.cells?.items.find(item => item.item_key === shown.selected) || null;
  const fieldOf = () => itemOf()?.fields.find(field => String(field.field_key) === shown.cell) || null;
  const indexOfRecord = () => shown.offset + Math.max(0, shown.cells.items.findIndex(item => item.item_key === shown.selected));
  /* The page remembers the desk of a task from its first fetch or save on. */
  const remember = taskId => {
    if (!memory.has(taskId)) memory.set(taskId, {cleared: new Set(), job: null, fetchedAt: null, sent: null});
    return memory.get(taskId);
  };
  /* A typed value is something: not nothing, not an empty list. */
  const hasValue = value => value !== null && value !== undefined && value !== '' && !(Array.isArray(value) && value.length === 0);
  /* Two saved values are the same value when they read the same. */
  const sameValue = (one, other) => JSON.stringify(one ?? null) === JSON.stringify(other ?? null);
  /* The address of a page of the list. ``base`` is the task's own address, fixed by the caller.
     ``words`` is the search of the titles, when there is one: the server looks for them in every
     title, without regard to case, after the state and the source. */
  const cellsPath = (base, offset, filter, source, limit = PAGE, words = '') => {
    const params = new URLSearchParams({offset: String(offset), limit: String(limit)});
    if (filter) params.set('status', filter);
    if (source) params.set('source_id', source);
    if (words) params.set('q', words);
    return base + '/coding/review/cells?' + params;
  };
  /* One row of the versions of one name: the list of a name is the oldest first, so the row at
     ``offset`` is the version that came into being after ``offset`` versions of that name. */
  const freezesOf = (base, name, offset) =>
    base + '/coding/freezes?name=' + encodeURIComponent(name) + '&offset=' + offset + '&limit=1';
  /* What the status line says while nothing else is announced. Before the first fetch of this page
     there are no coder values in the shared store: say that the fetch is what is missing (to the one
     who may fetch), not that the team has no coder. */
  const emptyLines = (cells, verdict) => {
    const remembered = memory.get(openedTask);
    /* Nothing found is said once: there is no coder value to wait for then. */
    if (cells.total === 0) return [label(shown.status || shown.source || shown.q ? 'empty' : 'no_records')];
    const lines = [];
    if ((cells.coders || []).length === 0) {
      lines.push(remembered?.fetchedAt || !writable(verdict) ? label('no_coders') : label('not_fetched'));
    }
    /* A fetch that stopped is taken up from where it stopped, not started over. */
    if (writable(verdict) && remembered?.job) lines.push(label('snapshot_unfinished'));
    return lines;
  };
  /* The sentence of a message and those that come with it. */
  const messageLines = message => [label(message.key, ...(message.args || [])),
    ...(message.more || []).map(part => label(part.key, ...(part.args || [])))];
  const focus = control => control?.focus?.({preventScroll: true});
  /* Tells the page that who may open the desk was learnt (the coding worklist shows or hides its
     shared mode by it). */
  const announce = type => document.dispatchEvent(typeof Event === 'function' ? new Event(type) : {type});
  /* After a save the focus is on the first choice of the cell on screen; where there is none
     (the one who may only read, a cell that waits for the next fetch) it stays where it is. */
  const focusFirstOption = () => focus(firstOption);
  /* A question with two ways out. The way that leaves things as they are is the one the focus is
     on, and the one Esc takes. The heading names the desk, or else what the question is about. */
  function ask(text, yes, no = T('取消'), heading = label('entry')) {
    /* A question that still waits is ended by the one asked now, with the way that changes
       nothing: ended here and now, before the word of its own closing can arrive. */
    asked?.resolve(false);
    if (askDialog.open) askDialog.close('cancel');
    askTitle.textContent = heading;
    askText.textContent = text;
    askYes.textContent = yes;
    askNo.textContent = no;
    askDialog.showModal();
    askNo.focus({preventScroll: true});
    return new Promise(resolve => {
      asked = {resolve: answer => {
        asked = null;
        resolve(answer);
      }};
    });
  }

  function syncEntry() {
    const verdict = verdicts.get(S.task?.task_id);
    const show = switchedOn && mayOpen(verdict);
    entry.hidden = !show;
    if (show) entry.textContent = label(writable(verdict) ? 'entry' : 'entry_readonly');
    /* The worklist shows its button only in the shared mode; whether that mode is offered is asked
       of sharedAllowed, which is why the word goes out with every verdict. */
    worklistButton.textContent = label('open_desk');
    announce('reviewflow:coding-review-verdict');
  }

  /* Asks the server who this account is on this task; a refusal is a verdict without the desk. */
  async function askEntry() {
    const taskId = S.task?.task_id;
    if (!switchedOn || !taskId) return;
    const ticket = ++asking;
    let verdict = null;
    let found = true;
    try {
      verdict = await api(taskApi() + '/coding/review/access');
    } catch (error) {
      verdict = error?.status === 403 ? {team: false, can_open: false} : null;
      /* "Not found" is no refusal: this server does not have the desk. */
      found = error?.status !== 404;
    }
    if (ticket !== asking || S.task?.task_id !== taskId) return;
    if (verdict) {
      verdicts.set(taskId, verdict);
      legacy.delete(taskId);
    } else verdicts.delete(taskId);
    if (!found) legacy.add(taskId);
    syncEntry();
  }

  /* ---------- the shell ---------- */

  function render() {
    const {verdict, cells, error, message} = shown || {};
    const readonly = !writable(verdict);
    const remembered = memory.get(openedTask);
    title.textContent = label('entry');
    close.textContent = T('关闭');
    dialog.classList.toggle('rf-readonly', readonly);
    /* The owner sees everything the adjudicator sees, but may not write: say so at the top. */
    notice.hidden = !(verdict?.is_owner === true && readonly);
    notice.textContent = notice.hidden ? '' : label('owner_readonly');
    coders.replaceChildren();
    /* What writes is not shown to the one who may only read; a fetch on its way cannot be asked
       for again. */
    fetchButton.hidden = readonly;
    fetchButton.disabled = !!shown?.fetching || !!shown?.adopting;
    fetchedAt.textContent = remembered?.fetchedAt ? label('snapshot_at', remembered.fetchedAt) : '';
    /* What takes every agreed cell, and what freezes a version, wait while something else is on
       its way. */
    adoptButton.hidden = readonly;
    adoptButton.disabled = readonly || !cells || !!shown?.fetching || !!shown?.adopting || !!shown?.saving;
    adoptButton.textContent = label('adopt_all');
    freezeButton.hidden = readonly;
    freezeButton.disabled = !!shown?.fetching || !!shown?.adopting || !!shown?.saving;
    freezeButton.textContent = label('freeze.action');
    recordsButton.textContent = label('freeze_list');
    keysHint.textContent = label('keys');
    let lines = [];
    if (error) lines.push(label('load_failed', error.message));
    else if (!cells) lines.push(label('loading'));
    else {
      const names = (cells.coders || []).map(coderName);
      coders.textContent = names.length ? label('coders', names.join(' · ')) : '';
      lines = message ? messageLines(message) : emptyLines(cells, verdict);
      renderFilters();
      renderList();
      renderDetail();
    }
    status.textContent = lines.join(' ');
  }

  function renderFilters() {
    const {status: picked, source} = shown;
    statusFilter.replaceChildren(el('option', {value: '', text: label('status.all')}),
      ...STATUSES.map(state => el('option', {value: state, text: label('status.' + state)})));
    statusFilter.value = picked;
    const controls = window.WorkflowControls;
    const settings = controls?.settings?.();
    const sources = (settings?.sources || []).filter(source => source?.active);
    sourceFilter.replaceChildren(el('option', {value: '', text: label('all_sources')}),
      ...sources.map(source => el('option', {value: String(source.id), text: controls.sourceLabel ? controls.sourceLabel(source) : String(source.name ?? source.id)})));
    sourceFilter.value = sources.some(one => String(one.id) === source) ? source : '';
    shown.source = sourceFilter.value;
    sourceWrap.hidden = sources.length === 0;
    statusWord.textContent = T('coding_worklist.filter');
    sourceWord.textContent = label('source');
    /* The words of the search are not written here: the box keeps what was typed. */
    searchBox.setAttribute('placeholder', label('search'));
    searchBox.setAttribute('aria-label', label('search'));
    fetchButton.textContent = label('snapshot');
  }

  /* The selected record stays selected while it is on the page; otherwise the first one is. A
     coder's record that was picked is kept only while it is still one of the cell's records: a
     fetch may have brought newer ones. */
  function keepSelection() {
    const items = shown.cells.items;
    if (!items.some(item => item.item_key === shown.selected)) {
      shown.selected = items[0]?.item_key ?? null;
      shown.cell = null;
      shown.pick = null;
    }
    if (!fieldOf()) shown.cell = null;
    if (shown.pick?.kind === 'coder' && !fieldOf()?.raters.some(record => record.record_id === shown.pick.recordId)) shown.pick = null;
  }

  function renderList() {
    const {cells, offset} = shown;
    const aside = layout !== 'list';
    const empty = cells.total === 0;
    listPane.hidden = aside;
    /* Without any record there is no picker and no pager to show. */
    pickerPane.hidden = aside ? empty : true;
    listPager.hidden = empty;
    const word = (control, text) => { control.textContent = empty ? '' : text; };
    list.replaceChildren(...(empty ? [] : cells.items.map(item => {
      const row = button('', () => selectRecord(item.item_key), {class: 'btn b-out sm rf-coding-review-row'});
      row.append(el('span', {class: 'rf-coding-review-dot', 'data-status': item.status}),
        item.title || item.item_key, ' · ' + label('status.' + item.status));
      const line = el('li', {}, row);
      if (item.item_key === shown.selected) line.setAttribute('aria-current', 'true');
      return line;
    })));
    const from = cells.total ? offset + 1 : 0;
    const to = offset + cells.items.length;
    word(range, T('coding_worklist.range', from, to, cells.total));
    previousPage.disabled = empty || offset === 0;
    nextPage.disabled = empty || to >= cells.total;
    picker.replaceChildren(...(empty ? [] : cells.items.map(item => el('option', {value: item.item_key,
      text: (item.title || item.item_key) + ' · ' + label('status.' + item.status)}))));
    picker.value = shown.selected ?? '';
    const at = indexOfRecord() + 1;
    word(position, cells.total ? label('record_of', at, cells.total) : '');
    previousRecord.disabled = empty || at <= 1;
    nextRecord.disabled = empty || at >= cells.total;
    word(previousPage, T('coding_worklist.previous'));
    word(nextPage, T('coding_worklist.next'));
    word(previousRecord, label('prev_record'));
    word(nextRecord, label('next_record'));
  }

  /* One field of the record: a row of the table (wide) or a card (narrow). Both say the same. */
  function fieldParts(item, field, remembered) {
    const coders = shown.cells.coders || [];
    const values = coders.map(coder => {
      const record = field.raters.find(one => String(one.rater_id) === String(coder.rater_id));
      return {name: coderName(coder), text: record ? valueText(record.value) : label('unfilled_cell')};
    });
    const notes = [];
    if (field.status === 'revision_mismatch') notes.push(label('mismatch_hint'));
    if (remembered?.cleared.has(cellId(item.item_key, String(field.field_key)))) notes.push(label('cleared'));
    return {values, notes, name: field.name + (field.unit ? '（' + field.unit + '）' : '')};
  }

  function renderDetail() {
    const item = itemOf();
    detailHead.replaceChildren();
    grid.replaceChildren();
    if (!item) {
      review.replaceChildren();
      return;
    }
    detailHead.textContent = item.title || item.item_key;
    const remembered = memory.get(openedTask);
    if (!item.fields.length) {
      grid.append(el('p', {class: 'hint', text: label('no_fields')}));
      review.replaceChildren();
      return;
    }
    const pick = field => () => selectCell(String(field.field_key));
    const names = (shown.cells.coders || []).map(coder => el('th', {text: coderName(coder), translate: 'no'}));
    if (layout === 'cards') {
      grid.append(...item.fields.map(field => {
        const parts = fieldParts(item, field, remembered);
        const card = el('div', {class: 'rf-coding-review-card'},
          el('div', {class: 'rf-coding-review-card-line'}, button(parts.name, pick(field), {class: 'rf-coding-review-name'}),
            el('span', {class: 'hint', text: label('status.' + field.status)})),
          ...parts.values.map(value => el('div', {class: 'rf-coding-review-card-line'},
            el('span', {text: value.name, translate: 'no'}), el('span', {text: value.text}))));
        if (field.consensus) card.append(el('span', {class: 'rf-coding-review-note', text: label('previous', valueText(field.consensus.value))}));
        for (const note of parts.notes) card.append(el('span', {class: 'rf-coding-review-note', text: note}));
        card.append(el('div', {class: 'rf-coding-review-actions'}, button(label('review'), pick(field))));
        return card;
      }));
    } else {
      const width = names.length + 2;
      const head = el('tr', {}, el('th', {text: label('field_column')}), ...names, el('th', {text: T('coding_worklist.filter')}));
      const rows = item.fields.flatMap(field => {
        const parts = fieldParts(item, field, remembered);
        const row = el('tr', {},
          el('td', {}, button(parts.name, pick(field), {class: 'rf-coding-review-name'})),
          ...parts.values.map(value => el('td', {text: value.text})),
          el('td', {text: label('status.' + field.status)}));
        /* The result of the last review and the notes of the cell go under its row. */
        const notes = [
          ...(field.consensus ? [label('previous', valueText(field.consensus.value))] : []),
          ...parts.notes];
        if (!notes.length) return [row];
        return [row, el('tr', {class: 'rf-coding-review-notes'},
          el('td', {colspan: String(width)}, ...notes.map(text => el('span', {class: 'rf-coding-review-note', text}))))];
      });
      grid.append(el('table', {class: 'rf-coding-review-table'}, el('thead', {}, head), el('tbody', {}, ...rows)));
    }
    renderReview();
  }

  /* The manual box follows the type of the field; ``checked`` is what was typed before. */
  function manualBox(field, checked) {
    const before = checked ?? '';
    if (field.dtype === 'choice' && !field.multi_select) {
      const select = el('select', {class: 'input'}, el('option', {value: '', text: ''}),
        ...(field.options || []).map(option => el('option', {value: String(optionValue(option)), text: optionName(option)})));
      select.value = String(before ?? '');
      return {control: select, read: () => select.value ? {ok: true, value: select.value} : {ok: false}};
    }
    if (field.dtype === 'choice') {
      const boxes = (field.options || []).map(option => {
        const box = el('input', {type: 'checkbox'});
        box.value = String(optionValue(option));
        box.checked = Array.isArray(before) && before.includes(optionValue(option));
        return {box, option};
      });
      const wrap = el('span', {}, ...boxes.map(({box, option}) => el('label', {}, box, ' ' + optionName(option))));
      return {control: wrap, read: () => ({ok: true, value: boxes.filter(one => one.box.checked).map(one => optionValue(one.option))})};
    }
    if (field.dtype === 'numeric') {
      const input = el('input', {type: 'number', class: 'input', step: 'any'});
      input.value = before === '' || before === undefined ? '' : String(before);
      return {control: input, read: () => input.value.trim() !== '' && Number.isFinite(Number(input.value))
        ? {ok: true, value: Number(input.value)} : {ok: false}};
    }
    const input = el('input', {type: 'text', class: 'input'});
    input.value = before ?? '';
    return {control: input, read: () => input.value.trim() ? {ok: true, value: input.value.trim()} : {ok: false}};
  }

  function renderReview() {
    const {verdict, pick, rationale, saving} = shown;
    firstOption = null;
    manualControl = null;
    review.replaceChildren();
    const item = itemOf();
    if (!item) return;
    if (!shown.cell) {
      review.append(el('p', {class: 'hint', text: label('no_cell')}));
      return;
    }
    const field = fieldOf();
    if (!field) return;
    const readonly = !writable(verdict);
    const at = item.fields.indexOf(field) + 1;
    review.append(el('h4', {}, label('review_title', item.title || item.item_key, field.name), ' ', label('cell_of', at, item.fields.length)));
    /* What the coders saved, each with its moment; then the result of the last review, if any. */
    const names = new Map((shown.cells.coders || []).map(coder => [String(coder.rater_id), coderName(coder)]));
    review.append(el('p', {class: 'hint', text: label('seen')}),
      ...field.raters.map(record => el('p', {text: label('seen_value', names.get(String(record.rater_id)) ?? String(record.rater_id), valueText(record.value), moment(record.created_at))})));
    if (field.consensus) {
      review.append(el('p', {class: 'hint', text: label('previous', valueText(field.consensus.value))}),
        el('p', {class: 'hint', text: label('reason') + ': ' + field.consensus.rationale}));
    }
    if (field.status === 'revision_mismatch') {
      review.append(el('p', {class: 'hint', text: label('mismatch_hint')}));
      return;
    }
    if (readonly) return;
    /* Whose value is taken, or a value typed here. The radio buttons keep their own state; what is
       picked is written down here, so the box that is typed in is not rebuilt while it is used. */
    const chosen = pick || (field.raters.length === 1 ? {kind: 'coder', recordId: field.raters[0].record_id} : null);
    const radio = (value, on) => {
      const control = el('input', {type: 'radio', name: 'rf-coding-review-pick', value});
      control.checked = on;
      return control;
    };
    const coderRadios = field.raters.map(record => {
      const control = radio('coder:' + record.record_id, chosen?.kind === 'coder' && chosen.recordId === record.record_id);
      control.addEventListener('change', () => { if (control.checked) shown.pick = {kind: 'coder', recordId: record.record_id}; });
      return el('label', {}, control,
        ' ' + label('adopt', names.get(String(record.rater_id)) ?? String(record.rater_id)) + ': ' + valueText(record.value));
    });
    const manual = radio('manual', chosen?.kind === 'manual');
    const box = manualBox(field, pick?.kind === 'manual' ? pick.value : '');
    const typed = () => {
      const read = box.read();
      return read.ok ? read.value : '';
    };
    manual.addEventListener('change', () => { if (manual.checked) shown.pick = {kind: 'manual', value: typed()}; });
    const watch = () => { if (shown.pick?.kind === 'manual') shown.pick = {kind: 'manual', value: typed()}; };
    box.control.addEventListener('input', watch);
    box.control.addEventListener('change', watch);
    const rationaleBox = el('textarea', {class: 'input', placeholder: label('rationale_placeholder')});
    rationaleBox.value = rationale;
    rationaleBox.addEventListener('input', () => { shown.rationale = rationaleBox.value; });
    review.append(el('div', {class: 'rf-coding-review-picks'}, ...coderRadios,
      el('label', {}, manual, ' ' + label('manual'), ' ', box.control),
      el('label', {}, label('rationale'), rationaleBox)));
    /* The coders changed the value after the last review: that result may be kept as it is. */
    const busy = saving ? {disabled: ''} : {};
    const actions = [];
    if (field.status === 'stale' && field.consensus) actions.push(button(label('keep_previous'), () => keepPrevious(), busy));
    actions.push(button(label('save_cell'), () => saveCell(false), busy),
      button(label('save_next'), () => saveCell(true), busy));
    review.append(el('div', {class: 'rf-coding-review-actions'}, ...actions));
    /* The first choice of the cell (the first coder's value, or the manual box when no coder filled
       it) is where the focus goes after a save; the manual box is where the key for it goes. */
    firstOption = coderRadios[0]?.children[0] || manual;
    manualControl = box.control.querySelector?.('input, select') || box.control;
  }

  /* ---------- moving in the desk ---------- */

  function selectRecord(itemKey) {
    if (shown.selected === itemKey) return;
    shown.selected = itemKey;
    shown.cell = null;
    shown.pick = null;
    shown.rationale = '';
    render();
  }

  function selectCell(fieldKey) {
    if (!itemOf()) return;
    shown.cell = fieldKey;
    shown.pick = null;
    shown.message = null;
    render();
  }

  async function turnPage(step) {
    const offset = Math.max(0, shown.offset + step * PAGE);
    if (offset === shown.offset) return;
    shown.offset = offset;
    await loadPage();
  }

  /* To the record before or after: across the edge of the page the list turns too. */
  async function stepRecord(step) {
    const items = shown.cells.items;
    const at = items.findIndex(item => item.item_key === shown.selected) + step;
    if (at >= 0 && at < items.length) selectRecord(items[at].item_key);
    else if (at >= items.length && shown.offset + items.length < shown.cells.total) {
      shown.offset += PAGE;
      await loadPage();
    } else if (at < 0 && shown.offset > 0) {
      shown.offset -= PAGE;
      await loadPage(true);
    }
  }

  /* The cell after or before the one on screen, for the keys of the desk: the next field of the
     record, else the first or last field of the record after or before (the list turns with it). */
  async function stepCell(step) {
    const items = shown.cells.items;
    const item = itemOf();
    if (!item) return false;
    /* With no cell on screen the first (or the last) field of the record is where the key goes. */
    const at = item.fields.findIndex(one => String(one.field_key) === shown.cell);
    const field = at < 0 ? (step > 0 ? item.fields[0] : item.fields[item.fields.length - 1]) : item.fields[at + step];
    if (field) {
      selectCell(String(field.field_key));
      return true;
    }
    let target = items[items.findIndex(one => one.item_key === item.item_key) + step];
    if (!target) {
      const offset = shown.offset + step * PAGE;
      if (offset < 0 || offset >= shown.cells.total) return false;
      shown.offset = offset;
      await loadPage(step < 0);
      const page = shown.cells?.items || [];
      target = step > 0 ? page[0] : page[page.length - 1];
    }
    if (!target?.fields.length) return false;
    selectRecord(target.item_key);
    selectCell(String((step > 0 ? target.fields[0] : target.fields[target.fields.length - 1]).field_key));
    return true;
  }

  /* The next cell to review: after this one in the record, else in the next record of the page. */
  function nextCell() {
    const items = shown.cells.items;
    const item = itemOf();
    if (!item) return null;
    const at = Math.max(0, item.fields.findIndex(field => String(field.field_key) === shown.cell));
    const later = item.fields.slice(at + 1).find(needsReview);
    if (later) return {item: item.item_key, field: String(later.field_key)};
    const index = items.findIndex(one => one.item_key === item.item_key);
    for (const next of items.slice(index + 1)) {
      const field = next.fields.find(needsReview);
      if (field) return {item: next.item_key, field: String(field.field_key)};
    }
    return null;
  }

  /* ---------- reading ---------- */

  /* Reads the page of the list, as it is filtered and searched now. What was read when the
     opening changed on the way is dropped, and so is a page that comes back after a newer one
     was asked for (the typing went on, or a filter changed while it was on its way). */
  async function loadPage(keepLast = false) {
    const ticket = opening;
    const read = ++readings;
    const base = taskApi();
    const gone = () => ticket !== opening || read !== readings;
    try {
      const cells = await api(cellsPath(base, shown.offset, shown.status, shown.source, PAGE, shown.q));
      if (gone()) return false;
      shown.cells = cells;
      shown.error = null;
      /* The record on screen stays selected while it is on the page, and so does its cell. */
      keepSelection();
      if (keepLast && cells.items.length && shown.selected !== cells.items[cells.items.length - 1].item_key) {
        shown.selected = cells.items[cells.items.length - 1].item_key;
        shown.cell = null;
        shown.pick = null;
        shown.rationale = '';
      }
    } catch (error) {
      if (gone()) return false;
      shown.cells = null;
      shown.error = error;
    }
    render();
    return true;
  }

  /* The records of the whole coding queue, asked for once: their keys, in the order of the queue.
     Whatever the list is filtered to, the fetch does not leave out a record. */
  async function keysOfQueue(base) {
    const queue = await api(base + '/coding/review/keys');
    return (queue.items || []).map(item => item.item_key);
  }

  /* ---------- fetching ---------- */

  /* The right to write may be gone while the desk is open (a 403): the desk is read-only from
     then on, and says so. */
  function becameReadOnly() {
    shown.verdict = {...shown.verdict, can_write: false, can_freeze: false};
    verdicts.set(openedTask, shown.verdict);
    syncEntry();
    shown.message = {key: 'no_access'};
  }

  /* Fetches the coders' latest coding for every record of the coding queue. They are read first,
     then sent 100 at a time, each request with its own number that a retry keeps. A fetch that
     stopped waits in the memory of the task and goes on where it stopped, without reading the
     queue again. The progress and the result are told in the status line, and when it is done the
     focus comes back to the button that started it. */
  async function fetchLatest() {
    const taskId = openedTask;
    if (!taskId || !shown || shown.fetching || shown.adopting || !writable(shown.verdict)) return false;
    const remembered = remember(taskId);
    const ticket = opening;
    /* The address is the one of the task on screen now, for the whole fetch: were the task to
       change while a request is on its way, nothing more would go to the other task's address. */
    const base = taskApi();
    let done = false;
    shown.fetching = true;
    let job = null;
    try {
      if (!remembered.job) {
        let keys = [];
        try {
          keys = await keysOfQueue(base);
        } catch (error) {
          if (ticket === opening) shown.message = {key: 'snapshot_failed', args: [error.message]};
          return false;
        }
        if (ticket !== opening) return false;
        remembered.job = {batches: [], next: 0, total: keys.length, done: 0,
          counts: {updated: 0, unchanged: 0, skipped: 0}, members: 0};
        for (let at = 0; at < keys.length; at += BATCH) remembered.job.batches.push({keys: keys.slice(at, at + BATCH), requestId: null});
      }
      job = remembered.job;
      while (job.next < job.batches.length) {
        if (ticket !== opening) return false;
        const batch = job.batches[job.next];
        shown.message = {key: 'snapshot_running', args: [job.done, job.total]};
        render();
        batch.requestId ||= crypto.randomUUID();
        const result = await api(base + '/coding/review/snapshot',
          {method: 'POST', body: {item_keys: batch.keys}, requestId: batch.requestId});
        if (ticket !== opening) return false;
        job.counts.updated += Number(result.updated) || 0;
        job.counts.unchanged += Number(result.unchanged) || 0;
        job.counts.skipped += (result.skipped || []).length;
        job.members += (result.skipped_members || []).length;
        for (const cell of result.cleared || []) remembered.cleared.add(cellId(cell.item_key, String(cell.field_key)));
        job.done += batch.keys.length;
        job.next += 1;
      }
      done = true;
    } catch (error) {
      if (ticket === opening) {
        if (error?.status === 403) becameReadOnly();
        else shown.message = {key: 'snapshot_failed', args: [error.message]};
      }
      return false;
    } finally {
      shown.fetching = false;
      if (ticket === opening) render();
    }
    remembered.job = null;
    const now = new Date();
    remembered.fetchedAt = two(now.getHours()) + ':' + two(now.getMinutes());
    shown.message = {key: 'snapshot_done', args: [job.counts.updated, job.counts.unchanged, job.counts.skipped],
      more: job.members ? [{key: 'snapshot_members', args: [job.members]}] : []};
    await loadPage();
    if (ticket === opening && dialog.open) focus(fetchButton);
    return done;
  }

  /* ---------- taking every cell the coders agree on ---------- */

  /* The cells that may be taken at once: every coder filled the same value and nobody reviewed
     the cell yet. They are read from the whole queue, 100 records at a time, without looking at
     the state of the record: a record the coders disagree on in one cell, or one they changed
     after its review, may hold other cells they all agree on. A cell a coder cleared since the
     last fetch is left alone. */
  async function cellsToAdopt(base) {
    const remembered = remember(openedTask);
    const coders = (shown.cells.coders || []).length;
    const cells = [];
    for (let offset = 0; ; offset += BATCH) {
      const page = await api(cellsPath(base, offset, '', '', BATCH));
      for (const item of page.items || []) {
        for (const field of item.fields || []) {
          const first = field.raters[0];
          if (field.status !== 'pending_review' || field.consensus || !coders || field.raters.length !== coders) continue;
          if (!hasValue(first?.value) || !field.raters.every(record => sameValue(record.value, first.value))) continue;
          if (remembered.cleared.has(cellId(item.item_key, String(field.field_key)))) continue;
          cells.push({item_key: item.item_key, field_key: String(field.field_key), value: first.value,
            source: {...SOURCE}, rater_record_ids: field.raters.map(record => record.record_id)});
        }
      }
      if (!page.items.length || offset + page.items.length >= page.total) return cells;
    }
  }

  /* Asks first, saying how many cells will be written and with what reason; then writes them 500
     cells at a time, all-or-nothing per request. The progress and the result are told in the status
     line; what was not written is left as it is, so asking again takes only what is left. */
  async function adoptAll() {
    if (!shown?.cells || shown.fetching || shown.adopting || shown.saving || !writable(shown.verdict)) return false;
    const taskId = openedTask;
    const ticket = opening;
    const base = taskApi();
    shown.adopting = true;
    render();
    let cells = [];
    let failure = null;
    try {
      cells = await cellsToAdopt(base);
    } catch (error) {
      failure = error;
    }
    /* The desk closed meanwhile (by its close button): nothing more is asked for or written. */
    if (ticket !== opening || !dialog.open) {
      shown.adopting = false;
      return false;
    }
    if (failure) {
      if (failure?.status === 403) becameReadOnly();
      else shown.message = {key: 'adopt_all_failed', args: [failure.message]};
      shown.adopting = false;
      render();
      return false;
    }
    /* Only what was written, or refused, needs the list read again. */
    const finish = async (message, reload) => {
      shown.adopting = false;
      shown.message = message;
      if (reload) await loadPage(); else render();
      return true;
    };
    if (!cells.length) return finish({key: 'adopt_all_none'}, false);
    const reason = label('adopt_all_reason');
    const yes = await ask(label('adopt_all_confirm', cells.length, reason), label('adopt_all'), undefined, label('adopt_all_title'));
    if (ticket !== opening || !dialog.open) {
      shown.adopting = false;
      return false;
    }
    if (!yes) {
      await finish(shown.message, false);
      focus(adoptButton);
      return false;
    }
    const job = {batches: [], next: 0, total: cells.length, written: 0};
    for (let at = 0; at < cells.length; at += ADOPT_BATCH) job.batches.push({cells: cells.slice(at, at + ADOPT_BATCH), requestId: null});
    try {
      while (job.next < job.batches.length) {
        if (ticket !== opening) break;
        const batch = job.batches[job.next];
        shown.message = {key: 'adopt_all_running', args: [Math.min(job.next * ADOPT_BATCH, job.total), job.total]};
        render();
        batch.requestId ||= crypto.randomUUID();
        const result = await api(base + '/coding/consensus/batch',
          {method: 'POST', body: {cells: batch.cells, reason}, requestId: batch.requestId});
        if (ticket !== opening) break;
        job.written += Number(result.written) || 0;
        job.next += 1;
      }
    } catch (error) {
      failure = error;
    }
    if (ticket !== opening) {
      shown.adopting = false;
      return false;
    }
    if (failure?.status === 403) {
      becameReadOnly();
      shown.adopting = false;
      await loadPage();
      return false;
    }
    if (failure) {
      return finish({key: 'adopt_all_failed', args: [failure.message],
        more: job.written ? [{key: 'adopt_all_done', args: [job.written]}] : []}, true);
    }
    return finish({key: 'adopt_all_done', args: [job.written]}, true);
  }

  /* ---------- saving a review result ---------- */

  /* What goes to the server for the cell on screen: the value that was picked or typed, the
     reason, and the numbers of the coder records that were seen. */
  function reviewBody(value, rationale) {
    const item = itemOf();
    const field = fieldOf();
    return {item_key: item.item_key, field_key: String(field.field_key), value,
      source: {...SOURCE}, rationale, rater_record_ids: field.raters.map(record => record.record_id)};
  }

  async function sendReview(body, {andNext = false} = {}) {
    const view = shown;
    const signature = JSON.stringify(body);
    /* A retry of the same content keeps the number of its first attempt. */
    const remembered = remember(openedTask);
    if (remembered.sent?.signature !== signature) remembered.sent = {signature, requestId: crypto.randomUUID()};
    view.saving = true;
    const ticket = opening;
    let saved = false;
    try {
      await api(taskApi() + '/coding/consensus', {method: 'POST', body, requestId: remembered.sent.requestId});
      saved = true;
    } catch (error) {
      if (ticket !== opening) return false;
      if (error?.status === 403) becameReadOnly();
      else if (error?.status === 409 && error.errorCode === STALE) {
        /* A coder changed the value while it was reviewed: the cell is read again; what was typed
           stays, the choice of a coder's value is taken back (that record is no longer the latest). */
        view.pick = view.pick?.kind === 'manual' ? view.pick : null;
        view.message = {key: 'stale_inputs'};
      } else view.message = {key: 'save_failed', args: [error.message]};
    }
    view.saving = false;
    if (ticket !== opening) {
      /* The task on the page changed while the answer was on its way: nothing more is read. When
         the server did write, the number of that attempt is not kept for another one. */
      if (saved) remembered.sent = null;
      return false;
    }
    if (!saved) {
      await loadPage();
      return false;
    }
    remembered.sent = null;
    view.rationale = '';
    view.pick = null;
    view.message = {key: 'saved'};
    await loadPage();
    /* "Save and next": the next cell that waits for a review, in this record or in the next one. */
    const next = andNext && ticket === opening ? nextCell() : null;
    if (next) {
      if (next.item !== shown.selected) {
        shown.selected = next.item;
        shown.pick = null;
        shown.rationale = '';
      }
      shown.cell = next.field;
      shown.message = {key: 'saved'};
      render();
    }
    /* The focus goes to the first choice of the cell on screen, and leaves the button of the save. */
    if (ticket === opening && dialog.open) focusFirstOption();
    return true;
  }

  /* The value that will be saved for the cell on screen: the one typed, the one of the coder that
     was picked, or the only coder's value. Nothing when nothing was picked or typed. */
  function pickedValue() {
    const field = fieldOf();
    const pick = shown.pick;
    if (pick?.kind === 'manual') return hasValue(pick.value) ? pick.value : undefined;
    if (pick?.kind === 'coder') return field.raters.find(record => record.record_id === pick.recordId)?.value;
    if (field.raters.length === 1) return field.raters[0].value;
    return undefined;
  }

  async function saveCell(andNext) {
    if (!shown || shown.saving || shown.adopting || !writable(shown.verdict) || !fieldOf()) return false;
    const value = pickedValue();
    if (value === undefined) {
      shown.message = {key: 'pick_required'};
      render();
      return false;
    }
    const rationale = shown.rationale.trim();
    if (!rationale) {
      shown.message = {key: 'rationale_required'};
      render();
      return false;
    }
    return sendReview(reviewBody(value, rationale), {andNext});
  }

  /* For a cell the coders changed after its review: the result of that review is written once more,
     now with the coder records that are the latest. */
  async function keepPrevious() {
    if (!shown || shown.saving || shown.adopting || !writable(shown.verdict)) return false;
    const field = fieldOf();
    if (!field?.consensus) return false;
    return sendReview(reviewBody(field.consensus.value, field.consensus.rationale));
  }

  /* ---------- the keys of the desk ---------- */

  /* A reason that was typed and not saved is asked about before the desk is closed. */
  const unsavedReason = () => !!shown?.rationale?.trim();
  /* The next or the previous cell by key. What was typed stays as it does when a cell is picked
     with the mouse: with the record, gone when the move reaches another record. */
  async function stepByKey(step) {
    if (!shown || shown.saving) return false;
    const moved = await stepCell(step);
    focusFirstOption();
    return moved;
  }
  /* The key of a coder's number picks that coder's value. */
  function pickCoder(at) {
    const field = fieldOf();
    const record = field?.raters[at];
    if (!record || !shown || !writable(shown.verdict) || field.status === 'revision_mismatch' || shown.saving) return false;
    shown.pick = {kind: 'coder', recordId: record.record_id};
    shown.message = null;
    render();
    return true;
  }
  /* The key of the manual box picks it, empty, and puts the focus in it. */
  function pickManual() {
    const field = fieldOf();
    if (!field || !shown || !writable(shown.verdict) || field.status === 'revision_mismatch' || shown.saving) return false;
    shown.pick = {kind: 'manual', value: ''};
    shown.message = null;
    render();
    focus(manualControl);
    return true;
  }
  /* Alt and a letter or a number, with no other modifier: nothing of the page's own shortcuts
     (plain number keys, Shift and Enter or an arrow) starts with Alt. The keys are heard on the
     page, not on the dialog: a control of the desk that was clicked is drawn again and is gone
     when the key comes, and the key then goes to the body of the page. Not from a dialog lying
     over the desk (the question, the freeze dialog): they have their own keys. */
  document.addEventListener('keydown', event => {
    if (!event.altKey || event.ctrlKey || event.metaKey || event.isComposing || !shown || !dialog.open) return;
    const over = event.target?.closest?.('dialog');
    if (over && over !== dialog) return;
    /* The letter is read from the key's place on the keyboard when the page knows it (event.code):
       with Alt held down, some systems hand over a sign instead of the letter. */
    const code = String(event.code || '');
    const letter = (code.startsWith('Key') ? code.slice(3) : String(event.key || '')).toLowerCase();
    const figure = code.startsWith('Digit') ? code.slice(5) : code.startsWith('Numpad') ? code.slice(6) : String(event.key || '');
    const digit = /^[1-9]$/.test(figure) ? Number(figure) - 1 : null;
    if (letter === 's') {
      event.preventDefault();
      saveCell(true);
    } else if (letter === 'm') {
      event.preventDefault();
      pickManual();
    } else if (digit !== null) {
      event.preventDefault();
      pickCoder(digit);
    } else if (letter === 'j' || letter === 'k') {
      event.preventDefault();
      stepByKey(letter === 'j' ? 1 : -1);
    }
  });
  /* Closing the desk: with a reason that was typed and not saved, ask first. */
  const leaveDesk = async () => {
    if (unsavedReason() && !await ask(label('close_unsaved'), label('close_discard'))) return;
    if (dialog.open) dialog.close();
  };
  dialog.addEventListener('cancel', event => {
    if (!unsavedReason()) return;
    event.preventDefault();
    leaveDesk();
  });
  /* While a version is being written the freeze dialog stays: the request may still be answered. */
  freezeDialog.addEventListener('cancel', event => { if (freeze?.busy) event.preventDefault(); });

  /* ---------- freezing a version ---------- */

  /* The words of the freeze dialog in the language of the page. */
  function freezeWords() {
    freezeTitle.textContent = label('freeze.action');
    freezeClose.textContent = T('关闭');
    freezeNameLabel.textContent = label('freeze.name');
    freezeNameHint.textContent = label('freeze.name_hint');
    freezeConfirm.textContent = label('freeze.confirm');
    freezeCancel.textContent = T('取消');
    freezeSend.textContent = freeze?.busy ? label('freeze.saving') : label('freeze.button');
  }
  /* What may be pressed while a version is being written, and what may not. */
  function freezeBusy(busy) {
    freeze.busy = busy;
    freezeName.disabled = busy;
    freezeClose.disabled = busy;
    freezeCancel.disabled = busy;
    freezeSend.disabled = busy || !!freeze.blocked;
    freezeSend.textContent = busy ? label('freeze.saving') : label('freeze.button');
  }
  /* What goes into the version and what does not. */
  function freezeCoverage() {
    const {records, fields, total, reviewed, stale} = freeze.counts;
    freezeCounts.textContent = label('freeze.coverage', records, fields, total, reviewed, Math.max(0, total - reviewed));
    freezeWarning.textContent = stale ? label('freeze.stale_warning', stale) : '';
    freezeWarning.hidden = !stale;
  }

  /* Opens the freeze dialog and counts: the records of the queue, the cells they have, how many of
     them carry a review result (those go in), and how many of those the coders changed since. */
  async function openFreeze() {
    if (!shown?.cells || !writable(shown.verdict) || askDialog.open || freezeDialog.open) return false;
    const ticket = opening;
    const base = taskApi();
    freeze = {ids: [], before: null, blocked: '', busy: false, signature: '', requestId: null, counts: null};
    freezeName.value = '';
    freezeName.disabled = false;
    freezeSend.disabled = true;
    freezeWarning.hidden = true;
    freezeCounts.textContent = '';
    freezeStatus.textContent = label('loading');
    freezeWords();
    freezeDialog.showModal();
    focus(freezeName);
    let latest = null;
    let queue = null;
    try {
      [latest, queue] = await Promise.all([
        api(base + '/coding/review/latest-consensus'), api(cellsPath(base, 0, '', '', 1))]);
    } catch (error) {
      if (ticket !== opening || !freezeDialog.open) return false;
      if (error?.status === 403) {
        freezeDialog.close();
        becameReadOnly();
        render();
        return false;
      }
      freezeStatus.textContent = label('load_failed', error.message);
      return false;
    }
    if (ticket !== opening || !freezeDialog.open) return false;
    const cells = Array.isArray(latest?.cells) ? latest.cells : [];
    const reviewed = Number(latest?.total_cells) || cells.length;
    const records = Number(queue?.total) || 0;
    const fields = records ? (queue.items?.[0]?.fields || []).length : 0;
    freeze = {...freeze, ids: cells.map(cell => cell.consensus_id),
      counts: {records, fields, total: records * fields, reviewed, stale: cells.filter(cell => cell.is_stale === true).length}};
    freezeCoverage();
    freeze.blocked = reviewed === 0 ? label('freeze.no_consensus')
      : reviewed > FREEZE_LIMIT ? label('freeze.too_many') : '';
    freezeStatus.textContent = freeze.blocked;
    freezeSend.disabled = !!freeze.blocked;
    return true;
  }

  /* Writes the version: one request, whose number stays with the same content. What the server
     answers for certain is told. When the answer is lost, the versions of that name say whether the
     version was written: how many there were is read before the request (one row of the list of that
     name is enough to learn the number), and the row that comes after them is this one. Two reads at
     most, however many versions the task has. The list of every version would not do: it is ordered
     by name, so a new version lands on any of its pages. */
  async function sendFreeze() {
    if (!freeze || !shown || !writable(shown.verdict) || freeze.busy) return false;
    const name = freezeName.value.trim();
    if (!name) {
      freezeStatus.textContent = label('freeze.name_required');
      focus(freezeName);
      return false;
    }
    const body = {name, consensus_ids: freeze.ids};
    const signature = JSON.stringify(body);
    /* The same content sent again after an unknown outcome keeps the number of its first attempt, and
       the count of the versions read before that attempt (the next of that name is this one, written
       or not). Other content starts again. */
    if (freeze.signature !== signature) freeze = {...freeze, signature, requestId: crypto.randomUUID(), before: null};
    const ticket = opening;
    const base = taskApi();
    let row = null;
    let refused = null;
    freezeStatus.textContent = '';
    freezeBusy(true);
    /* How many versions of that name exist before the request; not a number when that could not be
       read, and then a lost answer cannot be confirmed. */
    let before = null;
    if (freeze.before === null) {
      try {
        const counted = Number((await api(freezesOf(base, name, 0))).total);
        if (Number.isFinite(counted)) before = counted;
      } catch (_) { before = null; }
      if (ticket !== opening || !freezeDialog.open) { freezeBusy(false); return false; }
      freeze = {...freeze, before};
    }
    try {
      row = await api(base + '/coding/freezes', {method: 'POST', body, requestId: freeze.requestId});
    } catch (error) {
      if (error?.status === 403) refused = {key: 'no_access'};
      else if (error?.status >= 400 && error.status < 500) refused = {key: 'freeze_failed', args: [error.message]};
      else if (typeof freeze.before === 'number') {
        try {
          row = (await api(freezesOf(base, name, freeze.before))).freezes?.[0] || null;
        } catch (_) {
          row = null;
        }
      }
    }
    freezeBusy(false);
    if (ticket !== opening || !freezeDialog.open) return false;
    if (!row) {
      if (refused?.key === 'no_access') {
        freezeDialog.close();
        becameReadOnly();
        render();
        return false;
      }
      freezeStatus.textContent = label(refused?.key || 'freeze.uncertain', ...(refused?.args || []));
      return false;
    }
    freezeDialog.close();
    shown.message = {key: 'freeze.done', args: [String(row.name ?? name), row.version]};
    render();
    return true;
  }

  /* ---------- the frozen versions: the list, one of them, and two compared ---------- */

  const shortDigest = text => text ? String(text).slice(0, 6) + '…' : '';
  const versionLabel = row => label('freeze_version', String(row?.name ?? ''), row?.version ?? '');
  /* The versions grouped by their name, the names in the order the server lists them; in a group
     the newest version comes first, and ``latest`` is that version. */
  const groupVersions = rows => {
    const groups = [];
    for (const row of rows) {
      let group = groups.find(one => one.name === String(row.name ?? ''));
      if (!group) groups.push(group = {name: String(row.name ?? ''), versions: [], latest: null});
      group.versions.push(row);
      if (!group.latest || (Number(row.version) || 0) > (Number(group.latest.version) || 0)) group.latest = row;
    }
    for (const group of groups) group.versions.sort((one, other) => (Number(other.version) || 0) - (Number(one.version) || 0));
    return groups;
  };
  /* Among some versions, the one of the same name whose number is just before or just after. */
  const neighbour = (rows, row, step) => rows.find(one => String(one.name ?? '') === String(row?.name ?? '')
    && (Number(one.version) || 0) === (Number(row?.version) || 0) + step) || null;
  /* How a field is called now; when it was called otherwise when the version was frozen, that name
     follows in brackets. A field without a name of its own is named by its key. */
  const fieldName = (record, names = new Map()) => {
    const key = String(record?.field_key ?? '');
    const then = String(record?.source?._reviewflow_field?.name ?? '').trim();
    const now = names.get(key) ?? '';
    if (!now || now === then) return then || key;
    const note = label('freeze_field_then', then || key);
    /* A bracket of its own width (Chinese, Japanese) needs no space before it; the others do. */
    return now + (/^\s|（/.test(note) ? '' : ' ') + note;
  };
  /* The records of a version, report by report, in the order they are stored. */
  const reportsOf = list => {
    const reports = [];
    for (const record of list) {
      const key = String(record.item_key ?? '');
      let report = reports.find(one => one.item_key === key);
      if (!report) reports.push(report = {item_key: key, records: []});
      report.records.push(record);
    }
    return reports;
  };
  /* The value on one side of a difference; a side that has none is a dash. */
  const sideValue = half => hasValue(half?.value) ? valueText(half.value) : '—';
  const titleOf = (key, titles) => titles.get(String(key)) || String(key);
  const recordsHeading = () => label(records.view === 'version' ? 'freeze_detail' : records.view === 'compare' ? 'compare' : 'freeze_list');

  /* One of the three views is on screen: the list, one version, or two compared. */
  function showRecords(view) {
    records.view = view;
    recordsListView.hidden = view !== 'list';
    versionView.hidden = view !== 'version';
    compareView.hidden = view !== 'compare';
  }

  /* The words of the dialog in the language of the page; what was read is drawn again with them. */
  function recordsWords() {
    recordsClose.textContent = T('关闭');
    recordsButton.textContent = label('freeze_list');
    recordsTitle.textContent = recordsHeading();
    compareButton.textContent = label('compare');
    previousVersion.textContent = label('freeze_prev');
    nextVersion.textContent = label('freeze_next');
    previousReport.textContent = label('prev_record');
    nextReport.textContent = label('next_record');
    compareBaseWrap.children[0].textContent = label('compare_base');
    compareHeadWrap.children[0].textContent = label('compare_head');
    compareKind.replaceChildren(el('option', {value: '', text: label('compare_all')}),
      ...['changed', 'added', 'removed'].map(kind => el('option', {value: kind, text: label('change.' + kind)})));
    compareKind.value = records?.diff?.kind || '';
    comparePrevious.textContent = T('coding_worklist.previous');
    compareNext.textContent = T('coding_worklist.next');
    if (records?.view === 'compare') fillCompareSelects();
  }

  /* Both lists of the comparison hold every version, oldest first as the server lists them. */
  function fillCompareSelects() {
    const options = () => records.rows.map(row => el('option', {value: String(row.id), text: versionLabel(row)}));
    compareBase.replaceChildren(...options());
    compareHead.replaceChildren(...options());
    compareBase.value = records.diff?.base ?? '';
    compareHead.value = records.diff?.head ?? '';
  }

  /* The view on screen, drawn again from what was read. */
  function renderRecords() {
    if (!records) return;
    if (records.view === 'list') renderRecordsList();
    else if (records.view === 'version') renderVersion();
    else renderCompare();
  }

  /* Opens the dialog on the list of the versions and reads all of them, page after page: the
     server lists the oldest first, a hundred at a time. */
  async function openRecords() {
    if (!dialog.open || askDialog.open || freezeDialog.open || recordsDialog.open) return false;
    const ticket = ++recordings;
    const base = taskApi();
    records = {view: 'list', rows: [], byId: new Map(), groups: [], version: null, diff: null};
    recordsTable.replaceChildren();
    showRecords('list');
    recordsWords();
    recordsStatus.textContent = label('loading');
    recordsDialog.showModal();
    recordsTitle.focus({preventScroll: true});
    let rows = null;
    try {
      rows = await readVersions(base);
    } catch (error) {
      if (ticket !== recordings || !recordsDialog.open) return false;
      recordsStatus.textContent = label(error?.status === 403 ? 'no_access' : 'load_failed', error.message);
      return false;
    }
    if (ticket !== recordings || !recordsDialog.open) return false;
    records.rows = rows;
    records.byId = new Map(rows.map(row => [String(row.id), row]));
    records.groups = groupVersions(rows);
    renderRecordsList();
    return true;
  }

  /* Every version, page after page; a list that never ends is not followed past two hundred pages. */
  async function readVersions(base) {
    const rows = [];
    for (let page = 0; page < 200; page++) {
      const answer = await api(base + '/coding/freezes?offset=' + page * FREEZE_PAGE + '&limit=' + FREEZE_PAGE);
      const found = Array.isArray(answer?.freezes) ? answer.freezes : [];
      rows.push(...found);
      if (found.length < FREEZE_PAGE || rows.length >= (Number(answer?.total) || 0)) return rows;
    }
    return rows;
  }

  /* The versions by name, the newest first in each group: the newest of a name is marked as the
     latest one, the others say which version superseded them. A row opens its version. */
  function renderRecordsList() {
    const head = el('tr', {}, ...[label('freeze.name'), label('freeze_list_version'), label('freeze_list_by'),
      label('freeze_list_when'), label('freeze_list_scale'), label('freeze_list_digest')].map(text => el('th', {text})));
    const bodies = records.groups.map(group => el('tbody', {}, ...group.versions.map((row, at) => {
      const mark = row === group.latest
        ? el('span', {class: 'rf-coding-review-mark', text: label('freeze_latest')})
        : el('span', {class: 'hint', text: label('freeze_superseded', group.latest.version)});
      const cells = [el('td', {}, button(label('freeze_n', row.version), () => openVersion(row.id), {class: 'rf-coding-review-name'}), ' ', mark),
        el('td', {dir: 'auto', text: String(row.frozen_by_display ?? '')}),
        el('td', {text: moment(row.created_at)}),
        el('td', {text: label('freeze_cols', row.n_items, row.n_fields, row.n_records)}),
        el('td', {text: shortDigest(row.content_sha256), title: String(row.content_sha256 ?? '')})];
      if (at === 0) cells.unshift(el('td', {dir: 'auto', text: group.name, rowspan: String(group.versions.length)}));
      return el('tr', {}, ...cells);
    })));
    recordsTable.replaceChildren(el('thead', {}, head), ...bodies);
    recordsStatus.textContent = bodies.length ? '' : label('freeze_list_empty');
  }

  /* Opens one version: its records (the value and the reason of every cell), the names the fields
     carry now (to tell a name that changed since), and the titles of the reports. The two latter
     are asked for as well as they can be: without them the fields are named as they were frozen
     and the reports by their keys. */
  async function openVersion(id) {
    if (!records || !recordsDialog.open) return false;
    const ticket = ++recordings;
    const base = taskApi();
    const row = records.byId.get(String(id)) || null;
    records.version = {id: String(id), row, data: null, reports: [], report: 0, names: new Map(), titles: new Map()};
    showRecords('version');
    recordsWords();
    versionHead.textContent = '';
    versionTable.replaceChildren();
    versionReportTitle.textContent = '';
    recordsStatus.textContent = label('loading');
    let data = null;
    let names = null;
    let titles = null;
    try {
      [data, names, titles] = await Promise.all([api(base + '/coding/freezes/' + encodeURIComponent(id)),
        api(cellsPath(base, 0, '', '', 1)).catch(() => null), api(base + '/coding/review/keys').catch(() => null)]);
    } catch (error) {
      if (ticket !== recordings || !recordsDialog.open) return false;
      recordsStatus.textContent = label(error?.status === 403 ? 'no_access' : 'load_failed', error.message);
      return false;
    }
    if (ticket !== recordings || !recordsDialog.open) return false;
    const list = Array.isArray(data?.records) ? data.records : [];
    records.version = {...records.version, data, reports: reportsOf(list),
      names: new Map(((names?.items || [])[0]?.fields || []).map(field => [String(field.field_key), String(field.name ?? '').trim()])),
      titles: new Map((titles?.items || []).map(item => [String(item.item_key), String(item.title ?? '')]))};
    renderVersion();
    return true;
  }

  /* One version on screen: who froze it and when, how big it is and its checksum; then one report
     at a time with the value and the reason of every cell; and the ways to the version before it
     and after it under the same name, and to the comparison. */
  function renderVersion() {
    const version = records.version;
    const row = version.row || {};
    const data = version.data || {};
    const list = Array.isArray(data.records) ? data.records : [];
    const items = new Set(list.map(record => String(record.item_key)));
    const fields = new Set(list.map(record => String(record.field_key)));
    const by = String(row.frozen_by_display ?? '');
    versionHead.textContent = [versionLabel({name: row.name ?? data.name, version: row.version ?? data.version}),
      by ? label('freeze_by', by) : '', moment(row.created_at ?? data.created_at ?? ''),
      label('freeze_cols', items.size, fields.size, list.length),
      data.content_sha256 ? label('freeze_digest', shortDigest(data.content_sha256)) : ''].filter(Boolean).join(' · ');
    versionHead.title = String(data.content_sha256 ?? '');
    previousVersion.hidden = !neighbour(records.rows, row, -1);
    nextVersion.hidden = !neighbour(records.rows, row, 1);
    compareButton.disabled = records.rows.length < 2;
    const reports = version.reports;
    version.report = Math.min(Math.max(0, version.report), Math.max(0, reports.length - 1));
    const report = reports[version.report] || {item_key: '', records: []};
    versionPickerRow.hidden = reports.length < 2;
    versionPicker.replaceChildren(...reports.map(one => el('option', {value: one.item_key, text: titleOf(one.item_key, version.titles)})));
    versionPicker.value = report.item_key;
    versionPosition.textContent = label('record_of', version.report + 1, reports.length);
    previousReport.disabled = reports.length < 2 || version.report === 0;
    nextReport.disabled = reports.length < 2 || version.report >= reports.length - 1;
    versionReportTitle.textContent = titleOf(report.item_key, version.titles);
    /* The cells hold the users' own words (names, values, reasons): each is read in its own
       direction, so a Latin sentence keeps its full stop on the right on a page read from right to
       left. */
    versionTable.replaceChildren(
      el('thead', {}, el('tr', {}, el('th', {text: label('field_column')}), el('th', {text: label('value')}), el('th', {text: label('reason')}))),
      el('tbody', {}, ...report.records.map(record => el('tr', {},
        el('td', {dir: 'auto', text: fieldName(record, version.names)}),
        el('td', {dir: 'auto', text: valueText(record.value)}),
        el('td', {dir: 'auto', text: String(record.rationale ?? '')})))));
    recordsStatus.textContent = '';
  }

  async function stepVersion(step) {
    const next = neighbour(records?.rows, records?.version?.row, step);
    return next ? openVersion(next.id) : false;
  }

  function stepReport(step) {
    const version = records?.version;
    if (!version) return;
    version.report += step;
    renderVersion();
  }

  /* Compares the version on screen with another one: by default the one before it under the same
     name; without such a one, the version listed just before it (or after it, when it is the first). */
  async function openCompare() {
    const version = records?.version;
    if (!version || !recordsDialog.open || records.rows.length < 2) return false;
    const at = records.rows.findIndex(row => String(row.id) === version.id);
    const head = records.rows[at] || version.row || {id: version.id};
    const base = neighbour(records.rows, head, -1) || records.rows.slice(0, Math.max(0, at)).at(-1) || records.rows[at + 1] || head;
    records.diff = {base: String(base.id), head: String(head.id), kind: '', page: 0, answer: null};
    showRecords('compare');
    recordsWords();
    compareSummary.textContent = '';
    compareTable.replaceChildren();
    return runCompare();
  }

  /* Asks the server for the differences between the two versions chosen; the same version on both
     sides is not asked for. An answer that comes back after another one was asked for is dropped. */
  async function runCompare() {
    const diff = records?.diff;
    if (!diff || !recordsDialog.open) return false;
    if (diff.base === diff.head) {
      diff.answer = null;
      renderCompare();
      return true;
    }
    const ticket = ++recordings;
    const base = taskApi();
    recordsStatus.textContent = label('loading');
    let answer = null;
    try {
      answer = await api(base + '/coding/freezes/compare?base=' + encodeURIComponent(diff.base) + '&head=' + encodeURIComponent(diff.head));
    } catch (error) {
      if (ticket !== recordings || !recordsDialog.open) return false;
      diff.answer = null;
      renderCompare();
      recordsStatus.textContent = label(error?.status === 403 ? 'no_access' : 'load_failed', error.message);
      return false;
    }
    if (ticket !== recordings || !recordsDialog.open) return false;
    diff.answer = answer;
    renderCompare();
    return true;
  }

  /* The two versions, what is the same and what is not (the four numbers), and the differences of
     the kind chosen, a page at a time; when the server cut its list, the list says so with the
     true total. */
  function renderCompare() {
    const diff = records.diff || {kind: '', page: 0, answer: null};
    const answer = diff.answer;
    const summary = answer?.summary || {};
    const cells = Array.isArray(answer?.cells) ? answer.cells : [];
    const total = Number(answer?.total_changes) || 0;
    compareSummary.textContent = answer ? label('compare_summary', summary.unchanged ?? 0, summary.changed ?? 0,
      summary.added ?? 0, summary.removed ?? 0) : '';
    compareNotice.textContent = !answer ? (records.diff?.base === records.diff?.head ? label('compare_same') : '')
      : total === 0 ? label('compare_identical')
        : answer.truncated === true ? label('compare_truncated', cells.length, total) : '';
    compareNotice.hidden = !compareNotice.textContent;
    const ofKind = diff.kind ? cells.filter(cell => cell.change === diff.kind) : cells;
    const pages = Math.max(1, Math.ceil(ofKind.length / DIFF_PAGE));
    diff.page = Math.min(Math.max(0, diff.page), pages - 1);
    const shown = ofKind.slice(diff.page * DIFF_PAGE, (diff.page + 1) * DIFF_PAGE);
    compareRange.textContent = ofKind.length ? T('coding_worklist.range', diff.page * DIFF_PAGE + 1,
      diff.page * DIFF_PAGE + shown.length, ofKind.length) : '';
    comparePager.hidden = pages < 2;
    comparePrevious.disabled = diff.page === 0;
    compareNext.disabled = diff.page >= pages - 1;
    const titles = records.version?.titles || new Map();
    const names = records.version?.names || new Map();
    /* In a page read from right to left the old value stands on the right and the new one on the
       left, so the arrow points the other way. */
    const arrow = document.documentElement?.dir === 'rtl' ? '←' : '→';
    /* The head names the columns: the kind of a difference, the report and the field, the old
       value, the new one (the column of the arrow between them has no name) and the reason. */
    const head = shown.length ? el('thead', {}, el('tr', {},
      ['diff_kind', 'diff_report_field', 'diff_old', '', 'diff_new', 'reason'].map(key =>
        el('th', key ? {scope: 'col', text: label(key)} : {text: ''})))) : null;
    compareTable.replaceChildren(...(head ? [head] : []), el('tbody', {}, ...shown.map(cell => el('tr', {},
      el('td', {text: label('change.' + cell.change)}),
      el('td', {dir: 'auto', text: titleOf(cell.item_key, titles) + ' · ' + (names.get(String(cell.field_key)) || String(cell.field_key ?? ''))}),
      el('td', {dir: 'auto', text: sideValue(cell.base)}), el('td', {text: arrow}), el('td', {dir: 'auto', text: sideValue(cell.head)}),
      /* On a phone the card of a difference says "reason" in front of the sentence. */
      el('td', {dir: 'auto', 'data-label': label('reason'), text: String(cell.head?.rationale ?? '')})))));
    recordsStatus.textContent = '';
  }

  function stepDiff(step) {
    if (!records?.diff) return;
    records.diff.page += step;
    renderCompare();
  }

  /* ---------- the analysis page: citing a frozen version when a synthesis is saved ---------- */

  /* The panel that saves a synthesis, and the one that shows a saved run, are made by another
     script each time it opens. This script watches for them and adds what the frozen versions
     need: the choice of a version above the save button, and the version a saved run cites among
     the facts of the run. Nothing is asked while the switch is off, and nothing is added when the
     server does not let this account cite a version, or when there is no version: the save is
     then as it was. */
  /* The versions read for the choice, by their number: the moment of a version is looked up here. */
  let cited = new Map();
  /* The choice of the panel that is open; the synthesis is saved with what it holds. */
  let citeSelect = null;
  /* The synthesis is saved from that panel: the version chosen there goes with the save. */
  const pageSynthesis = typeof window.anRunSynthesis === 'function' ? window.anRunSynthesis : null;
  if (pageSynthesis) {
    window.anRunSynthesis = (saveRun, ...rest) => pageSynthesis(saveRun, saveRun ? chosenCitation() : null, ...rest);
  }
  /* What the preview of a saved run said about the frozen version it cites, by run: taken from the
     answer the page itself got. For that the request helper of the page is wrapped — every call
     and every answer pass on as they came; only what a preview says about the version is kept.
     The preview makes the server verify the run in R, so reading it a second time for the row
     would keep the row back as long again: it is read again only when nothing was kept for the
     run on screen (a panel filled another way). */
  /* The two models that take effects with a design (the dependent GLS and the multilevel model)
     are saved by another script, which makes its request itself: the version chosen in their panel
     goes with that request here. The synthesis of the page is saved by the page, which puts the
     version into its request itself. Both are a save that may cite a version. */
  const COMPLEX_SAVE = /\/analysis\/(?:dependent-gls|multilevel-reml)\/runs(?:[?#]|$)/;
  const CITED_SAVE = /\/analysis\/(?:runs|dependent-gls\/runs|multilevel-reml\/runs)(?:[?#]|$)/;
  const isPost = options => String(options?.method || 'GET').toUpperCase() === 'POST';
  /* The choice of the panel that is open and its number; a choice left in a panel that went is
     not asked. */
  const openChoice = () => citeSelect?.closest('dialog')?.open === true ? citeSelect : null;
  /* The request of the saving of one of the two models with the version chosen in the panel, as a
     copy: the request of the other script is not touched. Any other request passes as it came. */
  const withCitation = (path, options) => {
    if (typeof path !== 'string' || !COMPLEX_SAVE.test(path) || !isPost(options)) return options;
    const body = options?.body;
    /* Asked of the object itself, not of the prototype of this page: the answer is the same for
       an object made by another script. */
    const plainObject = !!body && typeof body === 'object' && Object.prototype.toString.call(body) === '[object Object]';
    if (!plainObject || !openChoice()) return options;
    const id = chosenCitation();
    return id ? {...options, body: {...body, coding_freeze_id: id}} : options;
  };
  /* The contents of the panels from which the choice was taken: it is not put back into them. */
  const withdrawn = new WeakSet();
  /* The choice goes from the panel it was made in: the server refused the version it cited (the
     role that lets an account cite one was taken away meanwhile). What the server said is passed
     on to the page, which says it; the save can go on without a version. */
  const withdrawCitation = () => {
    const block = citeSelect?.closest('.rf-coding-review-cite');
    const content = block?.closest('.analysis-r-content');
    citeSelect = null;
    if (content) withdrawn.add(content);
    if (block) block.remove();
    looked('the choice of a frozen version was taken away: the server refused the version it cited');
  };
  const previews = new Map();
  const pageApi = typeof window.api === 'function' ? window.api : null;
  if (pageApi) {
    window.api = async (path, options) => {
      const sent = withCitation(path, options);
      let answer;
      try {
        answer = await pageApi(path, sent);
      } catch (error) {
        const cited = typeof path === 'string' && CITED_SAVE.test(path) && isPost(sent) && sent?.body?.coding_freeze_id != null;
        if (error?.status === 403 && cited) withdrawCitation();
        throw error;
      }
      const run = typeof path === 'string' ? path.match(/\/analysis\/runs\/([^/?#]+)\/reproduction/) : null;
      if (run) {
        const id = decodeURIComponent(run[1]);
        previews.delete(id);
        previews.set(id, answer?.provenance?.coding_freeze ?? null);
        if (previews.size > 20) previews.delete(previews.keys().next().value);
      }
      return answer;
    };
  }
  /* What went wrong while a panel of the analysis was dressed, and what the desk saw there: the
     last few of each, read from the page by the browser gate. Nothing is swallowed without a word. */
  const faults = [];
  const looks = [];
  const keep = (list, text) => { list.push(text); if (list.length > 30) list.shift(); };
  const fault = (what, error) => keep(faults, what + ': ' + String(error?.message ?? error));
  const looked = what => keep(looks, what);
  /* The number of the version chosen in the panel that is open; nothing for "none". */
  const chosenCitation = () => {
    const value = citeSelect ? Number(citeSelect.value) : 0;
    return Number.isInteger(value) && value > 0 ? value : null;
  };
  /* Whether a frozen version may be cited for the synthesis of this task, and the versions there
     are. Asked for each time the panel opens, so that a version frozen since is among them. */
  async function citationsOf() {
    const taskId = S.task?.task_id;
    if (!switchedOn || !taskId) return [];
    const base = taskApi();
    const verdict = await api(base + '/coding/review/access');
    if (!(verdict?.team === true && verdict?.can_reference_in_analysis === true)) {
      looked('no choice: this account may not cite a frozen version here');
      return [];
    }
    const rows = await readVersions(base);
    if (!rows.length) looked('no choice: the task has no frozen version');
    cited = new Map(rows.map(row => [String(row.id), row]));
    return rows;
  }
  /* The newest frozen first. */
  const byMoment = (one, other) => {
    const mine = String(one.created_at ?? ''), theirs = String(other.created_at ?? '');
    return mine < theirs ? 1 : mine > theirs ? -1 : 0;
  };
  /* The block that chooses the frozen version: "none", then the names by the moment of the version
     frozen last in each, the newest version of a name first. The newest version of a name is what
     is chosen to begin with: of them, the one frozen last. A version that is not the newest of its
     name says which one is. */
  function citeBlock(rows) {
    const select = el('select', {class: 'input', id: 'rf-coding-review-cite'});
    const note = el('p', {class: 'hint', role: 'note', hidden: ''});
    const lastFrozen = group => group.versions.slice().sort(byMoment)[0];
    const groups = groupVersions(rows).sort((one, other) => byMoment(lastFrozen(one), lastFrozen(other)));
    const latestOf = new Map(groups.map(group => [group.name, group.latest]));
    select.replaceChildren(el('option', {value: '', text: label('analysis.none')}),
      ...groups.flatMap(group => group.versions.map(row => el('option', {value: String(row.id),
        text: label('analysis.option', group.name, row.version, moment(row.created_at))}))));
    const newest = groups.map(group => group.latest).sort(byMoment)[0];
    select.value = newest ? String(newest.id) : '';
    const tell = () => {
      const chosen = rows.find(row => String(row.id) === select.value);
      const latest = chosen && latestOf.get(String(chosen.name ?? ''));
      const behind = !!latest && String(latest.id) !== String(chosen.id);
      note.textContent = behind ? label('analysis.not_latest', latest.version) : '';
      note.hidden = !behind;
    };
    select.addEventListener('change', tell);
    tell();
    citeSelect = select;
    return el('div', {class: 'rf-coding-review-cite'},
      el('label', {}, el('span', {text: label('analysis.freeze')}), select),
      el('p', {class: 'hint', text: label('analysis.hint')}), note);
  }
  /* The preview lists that are getting their row, so that a second look while the versions are
     read does not add a second row. */
  const dressing = new WeakSet();
  /* The tag of a node of the page: a real element keeps it in ``localName``, in small letters; a
     node of the page tests keeps it in ``tag``. The panel is made by another script, of real
     elements: a look at ``tag`` alone finds nothing there. */
  const tagOf = node => String(node?.localName ?? node?.tag ?? '').toLowerCase();
  /* The version a saved run cites, as the last fact of its preview: its name, its number and the
     moment it was frozen (its digest when the moment cannot be known). What the preview said is
     kept from the answer the page got; when nothing is kept for the run on screen (the run is the
     first fact of the list) the preview is read once more. The moment is not in the preview: it is
     looked for among the versions when they were not read. */
  async function citeRow(facts) {
    const titled = node => tagOf(node) === 'dt' && node.textContent === label('analysis.freeze');
    const runOf = () => ([...facts.children].find(node => tagOf(node) === 'dd')?.textContent || '').trim();
    if (!switchedOn || dressing.has(facts)) return false;
    if ([...facts.children].some(titled)) return false;
    const base = taskApi();
    const run = runOf();
    if (!run) {
      looked('a preview without its run: no row');
      return false;
    }
    let freeze = null;
    let asked = false;
    if (previews.has(run)) {
      freeze = previews.get(run);
    } else {
      /* Nothing was kept for this run: the preview is read for it. */
      dressing.add(facts);
      asked = true;
      try {
        const preview = await api(base + '/analysis/runs/' + encodeURIComponent(run) + '/reproduction?language=r');
        freeze = preview?.provenance?.coding_freeze ?? null;
      } catch (error) {
        fault('the saved run ' + run + ' could not be read for the frozen version it cites', error);
      }
    }
    if (freeze && !cited.has(String(freeze.id))) {
      if (!asked) dressing.add(facts);
      asked = true;
      try {
        const rows = await readVersions(base);
        cited = new Map(rows.map(row => [String(row.id), row]));
      } catch (error) {
        fault('the versions could not be read for the moment of version ' + freeze.id, error);
      }
    }
    if (asked) dressing.delete(facts);
    /* The panel went on to something else while the server answered. */
    if (asked && (!facts.parentElement || runOf() !== run)) {
      looked('the run ' + run + ': the panel went on before its version was known');
      return false;
    }
    if (!freeze) {
      looked('the run ' + run + ' cites no frozen version: no row');
      return false;
    }
    const known = cited.get(String(freeze.id));
    facts.append(el('dt', {text: label('analysis.freeze')}),
      el('dd', {translate: 'no', text: label('analysis.option', String(known?.name ?? freeze.name ?? ''), freeze.version,
        known ? moment(known.created_at) : shortDigest(freeze.content_sha256))}));
    looked('the run ' + run + ' cites version ' + freeze.id + ': the row was added');
    return true;
  }
  /* The first node under ``root`` that ``keep`` holds, ``root`` itself not counted; real elements
     and the nodes of the page tests both keep their children in ``children``. */
  const within = (root, keep) => {
    for (const child of [...(root?.children || [])]) {
      if (keep(child)) return child;
      const below = within(child, keep);
      if (below) return below;
    }
    return null;
  };
  /* The contents of the panels whose choice is being made: a second look while the versions are
     read does not add a second choice. */
  const choosing = new WeakSet();
  /* What the panel of the analysis on screen still needs, and whether something was added. The
     save button waits while it is found out whether a version can be cited. Two panels save: the
     synthesis of the page, whose save button is a child of the content of the panel, and one of the
     two models that take effects with a design, whose save button sits in the last row of its form
     (the form is hidden until its effects are read). The choice goes right above the save button. */
  async function dressReproduction(panel) {
    const content = [...(panel?.children || [])].find(node => node.classList?.contains('analysis-r-content'));
    if (!content) return false;
    const kids = () => [...content.children];
    const added = () => !!within(content, node => node.classList.contains('rf-coding-review-cite'));
    const isSave = node => tagOf(node) === 'button' && node.classList.contains('b-go');
    const facts = kids().find(node => tagOf(node) === 'dl' && node.classList.contains('analysis-r-facts'));
    if (facts) return citeRow(facts);
    let save = kids().find(isSave);
    let form = null;
    if (!save) {
      form = kids().find(node => tagOf(node) === 'fieldset' && node.classList.contains('analysis-run-form'));
      /* No form of the two models, or its effects are not read yet: nothing is asked. */
      if (!form || form.hidden) return false;
      save = within(form, isSave);
    }
    if (!save || added() || choosing.has(content) || withdrawn.has(content)) return false;
    choosing.add(content);
    save.disabled = true;
    let rows = [];
    try {
      rows = await citationsOf();
    } catch (error) {
      fault('the choice of a frozen version could not be made', error);
    }
    choosing.delete(content);
    save.disabled = false;
    /* The panel went, or was filled otherwise, while the server answered. */
    if (!save.parentElement || added()) return false;
    if (!rows.length) return false;
    if (form) {
      /* The row of the save button stays the last one of the form; the choice goes before it. */
      const row = save.parentElement;
      row.remove();
      form.append(citeBlock(rows), row);
    } else {
      save.remove();
      content.append(citeBlock(rows), save);
    }
    looked('the choice of ' + rows.length + ' frozen versions was added above the save button');
    return true;
  }
  /* The panel is looked for whenever one is put on the page; its content is watched for changing
     (the save gives way to the preview of the saved run). What goes wrong in there is kept, not
     swallowed: the browser gate reads it from the page. */
  if (typeof MutationObserver === 'function') {
    const dress = panel => {
      dressReproduction(panel).catch(error => fault('the panel of the analysis could not be dressed', error));
    };
    try {
      new MutationObserver(changes => {
        try {
          for (const change of changes) for (const node of change.addedNodes) {
            if (node.nodeType === 1 && node.matches('dialog.analysis-r-dialog')) {
              dress(node);
              new MutationObserver(() => dress(node)).observe(node, {childList: true, subtree: true});
            }
          }
        } catch (error) {
          fault('a panel of the analysis came and could not be watched', error);
        }
      }).observe(document.body, {childList: true});
    } catch (error) {
      fault('the panel of the analysis is not watched', error);
    }
  }

  /* ---------- opening ---------- */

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
    shown = {verdict, cells: null, error: null, message: null, offset: 0, status: '', source: '', q: '',
      selected: null, cell: null, pick: null, rationale: '', saving: false};
    openedTask = taskId;
    /* A desk that opens starts without a search; a search that was still waiting is not asked for. */
    clearTimeout(searchTimer);
    searchTimer = null;
    composing = false;
    searchBox.value = '';
    layout = layoutOf(window.innerWidth);
    render();
    dialog.showModal();
    title.focus({preventScroll: true});
    await loadPage();
    return true;
  }

  /* Opens the desk on one record of the coding queue (the shared mode of the coding worklist): the
     page of the list that holds the record, without a filter, and the record chosen there. False
     when the desk did not open, so that the caller goes the way it went before the desk. */
  async function openAt(itemKey) {
    const taskId = S.task?.task_id;
    /* With the switch off, or on a server without the desk, the caller goes its old way; whether
       this account may open the desk is asked by the opening itself. */
    if (!switchedOn || legacy.has(taskId)) return false;
    if (!(await open())) return false;
    const ticket = opening;
    let keys = [];
    try { keys = await keysOfQueue(taskApi()); } catch (error) { keys = []; }
    /* Another opening, or another task: this move is dropped. */
    if (ticket !== opening || S.task?.task_id !== taskId || !dialog.open) return true;
    const at = keys.findIndex(key => key === itemKey);
    if (at < 0) return true;
    const page = Math.floor(at / PAGE) * PAGE;
    if (page !== shown.offset) {
      shown.offset = page;
      await loadPage();
    }
    if (ticket !== opening || !dialog.open) return true;
    if ((shown.cells?.items || []).some(item => item.item_key === itemKey)) selectRecord(itemKey);
    return true;
  }

  function contextChanged(event) {
    const taskId = S.task?.task_id || null;
    /* Another task came on the page while the desk was open: the desk and what it asked close, and
       everything that was on its way for the old task is dropped (the count of the openings moves
       on): no request, no reading and no move to a next cell goes on from here. */
    if (dialog.open && openedTask !== taskId) {
      opening += 1;
      if (askDialog.open) askDialog.close('cancel');
      if (freezeDialog.open) freezeDialog.close();
      if (recordsDialog.open) recordsDialog.close();
      recordings += 1;
      dialog.close();
    }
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
    /* The freeze dialog keeps its counts; only its words change. */
    if (freezeDialog.open && freeze) {
      freezeWords();
      freezeCoverage();
      freeze.blocked = freeze.counts.reviewed === 0 ? label('freeze.no_consensus')
        : freeze.counts.reviewed > FREEZE_LIMIT ? label('freeze.too_many') : '';
      freezeStatus.textContent = freeze.blocked;
      freezeSend.disabled = freeze.busy || !!freeze.blocked;
    }
    /* The dialog of the versions keeps what it read; its words and the view on screen change. */
    if (recordsDialog.open && records) {
      recordsWords();
      renderRecords();
    }
  });
  window.addEventListener('resize', () => {
    const next = layoutOf(window.innerWidth);
    if (next === layout) return;
    layout = next;
    /* Only the crossing of one of the two widths draws the desk again: what is being typed keeps
       its focus, and the list its place. */
    if (dialog.open) render();
  });
  statusFilter.addEventListener('change', () => {
    shown.status = statusFilter.value;
    shown.offset = 0;
    shown.message = null;
    loadPage();
  });
  sourceFilter.addEventListener('change', () => {
    shown.source = sourceFilter.value;
    shown.offset = 0;
    shown.message = null;
    loadPage();
  });
  /* The search of the titles: the words trimmed of their spaces, with the filters; the server is
     asked after a pause in the typing, not after every key. Enter asks at once. While an input
     method is still putting a word together the words are not whole: the input events of the
     composition start nothing, its end does (browsers differ on whether it comes before or after
     the last input event), and the Enter that ends the composition is not the Enter that asks. */
  const searchNow = () => {
    clearTimeout(searchTimer);
    searchTimer = null;
    if (!dialog.open) return;
    loadPage();
  };
  const wordsChanged = () => {
    shown.q = searchBox.value.trim();
    shown.offset = 0;
    shown.message = null;
    clearTimeout(searchTimer);
    searchTimer = setTimeout(searchNow, SEARCH_PAUSE);
  };
  searchBox.addEventListener('compositionstart', () => { composing = true; });
  searchBox.addEventListener('compositionend', () => {
    composing = false;
    wordsChanged();
  });
  searchBox.addEventListener('input', () => {
    if (!composing) wordsChanged();
  });
  searchBox.addEventListener('keydown', event => {
    if (event.key === 'Enter' && !event.isComposing) {
      event.preventDefault();
      searchNow();
    }
  });
  picker.addEventListener('change', () => { if (picker.value) selectRecord(picker.value); });
  /* The dialog of the frozen versions: the report on screen, the two sides of the comparison (each
     change of a side compares again), and the kind of differences listed. */
  versionPicker.addEventListener('change', () => {
    const at = (records?.version?.reports || []).findIndex(report => report.item_key === versionPicker.value);
    if (at < 0) return;
    records.version.report = at;
    renderVersion();
  });
  const chooseSide = side => {
    if (!records?.diff) return;
    records.diff[side] = side === 'base' ? compareBase.value : compareHead.value;
    records.diff.page = 0;
    runCompare();
  };
  compareBase.addEventListener('change', () => chooseSide('base'));
  compareHead.addEventListener('change', () => chooseSide('head'));
  compareKind.addEventListener('change', () => {
    if (!records?.diff) return;
    records.diff.kind = compareKind.value;
    records.diff.page = 0;
    renderCompare();
  });
  /* The word that a question closed arrives a step after it closed: it ends the question that is
     open now, not one that was asked again in between. */
  askDialog.addEventListener('close', () => {
    if (askDialog.open || !asked) return;
    asked.resolve(askDialog.returnValue === 'ok');
  });
  /* The word that the dialog closed arrives a step after it closed. It must not call off an
     opening asked for in between: what was being read for the desk before is dropped by the next
     opening itself (it counts the openings). */
  dialog.addEventListener('close', () => { openedTask = null; });

  window.RFCodingReview = {
    /* The server's switch, read once when the app is entered. Off: the button goes, an open desk
       closes and nothing more is asked of the review routes until the page says otherwise. */
    setSwitch(on) {
      switchedOn = on !== false;
      asking++;
      verdicts.clear();
      if (!switchedOn && dialog.open) dialog.close();
      if (!switchedOn && recordsDialog.open) recordsDialog.close();
      syncEntry();
    },
    isOn: () => switchedOn,
    open,
    writable,
    mayOpen,
    coderName,
    /* The shared mode of the coding worklist: whether it is offered on this task, whether the desk
       can be opened from it now, the button that opens the desk (the worklist says how it closes
       itself), and the desk opened on one record of the queue. */
    sharedAllowed,
    fromWorklist,
    worklistButton: close => { closeWorklist = close; return worklistButton; },
    openAt,
    /* What the panel of the analysis on screen still needs (it is dressed by the script; the page
       tests call it on a panel of their own), and what the desk saw and what went wrong there. */
    dressReproduction,
    looks: () => looks.slice(),
    faults: () => faults.slice(),
    /* The states of a cell and the cells that wait for a review, as the list shows them. */
    needsReview,
    valueText,
    /* The versions grouped by their name, and the name of a field as a frozen version shows it. */
    groupVersions,
    fieldName,
  };
  /* After the desk said it is there: the word that goes out with the entry tells the coding
     worklist so, and it takes the button of the desk then. */
  syncEntry();
})();
