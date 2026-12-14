/* Coding review desk of a team task: the entry button on the toolbar of the coding page, the
 * dialog that holds the desk, and in it the fetch of the coders' latest coding, the list of the
 * records with its filters and its pages, the table of the cells and the area where one cell is
 * reviewed.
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
 * Fetching copies what every coder saved on the coding page into the shared store, 100 records a
 * request; a request that is sent again after a failure keeps its request number, so the server
 * answers the retry from its receipt. Saving a review result sends what was seen (the numbers of
 * the coder records) and keeps its request number for a retry as well; when the server answers that
 * a coder changed the value meanwhile, the cell is read again and what was typed is kept.
 *
 * Narrower than 900px the desk fills the window and the list of the records becomes a picker;
 * narrower than 700px every field is a card instead of a table row. The desk closes when the task
 * changes and follows a change of language.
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
  const PAGE = 50;       /* records on a page of the list */
  const BATCH = 100;     /* records in one request of the fetch: one team write window */
  const NARROW = 900;    /* below this the desk fills the window and the list becomes a picker */
  const CARDS = 700;     /* below this every field is a card */
  const SOURCE = {page: 'coding_review'};
  const STALE = 'coding_consensus_inputs_stale';
  const style = el('style', {text: [
    'dialog.rf-coding-review{box-sizing:border-box;width:min(1180px,94vw);max-width:none;max-height:92vh;overscroll-behavior:contain}',
    '.rf-coding-review-head{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:12px}',
    '.rf-coding-review-head h3{margin:0}',
    '.rf-coding-review-coders{margin:0 0 8px;overflow-wrap:anywhere}',
    '.rf-coding-review-tools{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px;margin:0 0 10px}',
    '.rf-coding-review-filters{display:flex;flex-wrap:wrap;align-items:center;gap:8px 16px;margin:0 0 12px}',
    '.rf-coding-review-main{display:grid;grid-template-columns:minmax(220px,300px) minmax(0,1fr);gap:16px;align-items:start}',
    '.rf-coding-review-list{list-style:none;margin:0;padding:0;max-height:62vh;overflow:auto}',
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
    '.rf-coding-review-area h4{margin:0 0 8px}',
    '.rf-coding-review-area label{display:block;margin:6px 0}',
    '.rf-coding-review-area textarea{width:100%;min-height:72px;box-sizing:border-box}',
    '.rf-coding-review-area .input{max-width:100%;box-sizing:border-box}',
    '.rf-coding-review-actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:10px}',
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
  const close = button('', () => dialog.close());
  const notice = el('p', {class: 'hint', role: 'note', hidden: ''});
  const coders = el('p', {class: 'hint rf-coding-review-coders'});
  const status = el('p', {role: 'status'});
  /* The fetch of the coders' latest coding. */
  const fetchedAt = el('span', {class: 'hint'});
  const fetchButton = button('', () => fetchLatest(), {id: 'rf-coding-review-fetch'});
  const tools = el('div', {class: 'rf-coding-review-tools'}, fetchButton, fetchedAt);
  /* The filters of the list. */
  const statusFilter = el('select', {class: 'input'});
  const sourceFilter = el('select', {class: 'input'});
  const statusWord = el('span');
  const sourceWord = el('span');
  const sourceWrap = el('label', {class: 'rf-coding-review-filter'}, sourceWord, sourceFilter);
  const statusWrap = el('label', {class: 'rf-coding-review-filter'}, statusWord, statusFilter);
  const filters = el('div', {class: 'rf-coding-review-filters'}, statusWrap, sourceWrap);
  /* The list of the records (wide), the picker in its place (narrow). */
  const list = el('ul', {class: 'rf-coding-review-list'});
  const range = el('span', {class: 'hint'});
  const previousPage = button('', () => turnPage(-1));
  const nextPage = button('', () => turnPage(1));
  const listPane = el('div', {class: 'rf-coding-review-list-pane'}, list,
    el('div', {class: 'rf-coding-review-pager'}, previousPage, range, nextPage));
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
  /* Every sentence of the desk is asked for through the page's dictionary by the script itself,
     and a change of language renders it again; so the page's automatic translation is told to
     leave the dialog alone: the titles, the names of fields and coders and the values are the
     users' own words and are shown as they are (a field called like a sentence of the page would
     otherwise be translated). */
  const dialog = el('dialog', {class: 'wf-source-dialog rf-coding-review', 'aria-labelledby': title.id, translate: 'no'},
    el('div', {class: 'rf-coding-review-head'}, title, close), notice, coders, body, status);
  /* After the personal worklist button; that one is put after the "next" button of the toolbar. */
  const anchor = document.getElementById('rfCodingWorklist') || document.getElementById('cbNext');
  if (anchor) anchor.after(entry);
  document.body.append(dialog);

  let switchedOn = true;
  /* The verdict behind the entry button, by task: only a task with a verdict that lets the desk be
     opened shows the button. */
  const verdicts = new Map();
  /* What the page remembers of the desk, by task: when its coding was last fetched, which cells a
     coder cleared since, and a fetch that stopped half way and waits to be sent on. */
  const memory = new Map();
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
  const cellsPath = (offset, filter, source, limit = PAGE) => {
    const params = new URLSearchParams({offset: String(offset), limit: String(limit)});
    if (filter) params.set('status', filter);
    if (source) params.set('source_id', source);
    return taskApi() + '/coding/review/cells?' + params;
  };
  /* What the status line says while nothing else is announced. Before the first fetch of this page
     there are no coder values in the shared store: say that the fetch is what is missing (to the one
     who may fetch), not that the team has no coder. */
  const emptyLines = (cells, verdict) => {
    const lines = [];
    if (cells.total === 0) lines.push(label(shown.status || shown.source ? 'empty' : 'no_records'));
    if ((cells.coders || []).length === 0) {
      lines.push(memory.get(openedTask)?.fetchedAt || !writable(verdict) ? label('no_coders') : label('not_fetched'));
    }
    return lines;
  };
  /* The sentence of a message and those that come with it. */
  const messageLines = message => [label(message.key, ...(message.args || [])),
    ...(message.more || []).map(part => label(part.key, ...(part.args || [])))];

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

  /* ---------- the shell ---------- */

  function render() {
    const {verdict, cells, error, message} = shown || {};
    const readonly = !writable(verdict);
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
    fetchButton.disabled = !!shown?.fetching;
    const remembered = memory.get(openedTask);
    fetchedAt.textContent = remembered?.fetchedAt ? label('snapshot_at', remembered.fetchedAt) : '';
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
    const narrow = window.innerWidth < NARROW;
    listPane.hidden = narrow;
    pickerPane.hidden = !narrow;
    list.replaceChildren(...cells.items.map(item => {
      const row = button('', () => selectRecord(item.item_key), {class: 'btn b-out sm rf-coding-review-row'});
      row.append(el('span', {class: 'rf-coding-review-dot', 'data-status': item.status}),
        item.title || item.item_key, ' · ' + label('status.' + item.status));
      const line = el('li', {}, row);
      if (item.item_key === shown.selected) line.setAttribute('aria-current', 'true');
      return line;
    }));
    const from = cells.total ? offset + 1 : 0;
    const to = offset + cells.items.length;
    range.textContent = T('coding_worklist.range', from, to, cells.total);
    previousPage.disabled = offset === 0;
    nextPage.disabled = to >= cells.total;
    picker.replaceChildren(...cells.items.map(item => el('option', {value: item.item_key,
      text: (item.title || item.item_key) + ' · ' + label('status.' + item.status)})));
    picker.value = shown.selected ?? '';
    const at = indexOfRecord() + 1;
    position.textContent = cells.total ? label('record_of', at, cells.total) : '';
    previousRecord.disabled = at <= 1;
    nextRecord.disabled = at >= cells.total;
    previousPage.textContent = T('coding_worklist.previous');
    nextPage.textContent = T('coding_worklist.next');
    previousRecord.textContent = label('prev_record');
    nextRecord.textContent = label('next_record');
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
    if (window.innerWidth < CARDS) {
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

  /* Reads the page of the list. What was read when the opening changed on the way is dropped. */
  async function loadPage(keepLast = false) {
    const ticket = opening;
    try {
      const cells = await api(cellsPath(shown.offset, shown.status, shown.source));
      if (ticket !== opening) return false;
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
      if (ticket !== opening) return false;
      shown.cells = null;
      shown.error = error;
    }
    render();
    return true;
  }

  /* The records of the list as it is filtered now, read 100 at a time, for the fetch. */
  async function keysUnderFilter() {
    const keys = [];
    for (let offset = 0; ; offset += BATCH) {
      const page = await api(cellsPath(offset, shown.status, shown.source, BATCH));
      keys.push(...page.items.map(item => item.item_key));
      if (!page.items.length || offset + page.items.length >= page.total) return keys;
    }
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

  /* Fetches the coders' latest coding for the records of the list as it is filtered now. They are
     read first, then sent 100 at a time, each request with its own number that a retry keeps. A
     fetch that stopped waits in the memory of the task and goes on where it stopped, without
     reading the list again. The progress and the result are told in the status line. */
  async function fetchLatest() {
    const taskId = openedTask;
    if (!taskId || !shown || shown.fetching || !writable(shown.verdict)) return false;
    const remembered = remember(taskId);
    const ticket = opening;
    let done = false;
    shown.fetching = true;
    let job = null;
    try {
      if (!remembered.job) {
        let keys = [];
        try {
          keys = await keysUnderFilter();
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
        const result = await api(taskApi() + '/coding/review/snapshot',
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
    return done;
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
    if (ticket !== opening) return false;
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
    if (!shown || shown.saving || !writable(shown.verdict) || !fieldOf()) return false;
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
    if (!shown || shown.saving || !writable(shown.verdict)) return false;
    const field = fieldOf();
    if (!field?.consensus) return false;
    return sendReview(reviewBody(field.consensus.value, field.consensus.rationale));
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
    shown = {verdict, cells: null, error: null, message: null, offset: 0, status: '', source: '',
      selected: null, cell: null, pick: null, rationale: '', saving: false};
    openedTask = taskId;
    render();
    dialog.showModal();
    title.focus({preventScroll: true});
    await loadPage();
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
  window.addEventListener('resize', () => { if (dialog.open) render(); });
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
  picker.addEventListener('change', () => { if (picker.value) selectRecord(picker.value); });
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
    /* The states of a cell and the cells that wait for a review, as the list shows them. */
    needsReview,
    valueText,
  };
})();
