/* Current reviewer's coding and appraisal worklist. */
(() => {
  'use strict';
  const anchor = $('#cbNext');
  if (!anchor) return;
  const W = window.WorkflowControls;
  const label = (key, ...args) => T('coding_worklist.' + key, ...args);
  const button = (text, onclick) => el('button', {type: 'button', class: 'btn b-out sm', text, onclick});
  const dialog = el('dialog', {class: 'wf-source-dialog', 'aria-labelledby': 'rf-coding-worklist-title'});
  const title = el('h3', {id: 'rf-coding-worklist-title'});
  const kind = el('select', {class: 'input'});
  const kindLabel = el('label', {}, el('span'), kind);
  const filter = el('select', {class: 'input'});
  const filterLabel = el('label', {}, el('span'), filter);
  const status = el('p', {class: 'hint', role: 'status'});
  const rows = el('ul', {});
  const list = el('div', {}, status, rows);
  const pageSize = 50;
  const previous = button('', () => load(Math.max(0, offset - pageSize)));
  const next = button('', () => load(offset + pageSize));
  const close = button('', () => dialog.close());
  dialog.append(title, kindLabel, filterLabel, list, el('div', {class: 'row'}, previous, next, close));
  document.body.append(dialog);
  const scope = () => JSON.stringify([S.page, W.scope(), W.selectedSource('coding'), WorkflowEvidence.context()]);
  let request = 0;
  let offset = 0;
  let openedScope = '';
  /* The button that opens the coding review desk, in the shared mode only. coding_review.js loads
     after this script; it hands the button over when it says it is there. */
  let openDesk = null;
  const seatDeskButton = () => {
    if (openDesk || !window.RFCodingReview?.worklistButton) return;
    openDesk = window.RFCodingReview.worklistButton(() => dialog.close());
    filterLabel.after(openDesk);
  };

  async function openRecord(key, {guarded = false} = {}) {
    const context = scope();
    if (S.page !== 'bench' || (!guarded && !await W.guard()) || context !== scope()) return false;
    const index = S.cbQueue.findIndex(article => article.zotero_key === key);
    if (index < 0) return false;
    S.cbIdx = index;
    await renderBench();
    if (context !== scope() || S.cbQueue[S.cbIdx]?.zotero_key !== key) return false;
    await window.AppraisalWorkspace?.showCoding();
    return context === scope() && S.cbQueue[S.cbIdx]?.zotero_key === key;
  }
  window.RFCodingWorklist = {openRecord};

  function relabel() {
    trigger.textContent = title.textContent = label('title');
    kindLabel.firstElementChild.textContent = label('mode');
    const mode = kind.value || 'coding';
    /* The shared mode is offered to whom the coding review desk opens (coding_review.js says who;
       without that script, with the server's switch off, or on a server without the desk, as before).
       A shared mode that is no longer offered falls back to the coding one. */
    const shared = !window.RFCodingReview || window.RFCodingReview.sharedAllowed();
    kind.replaceChildren(el('option', {value: 'coding', text: T('数据提取与编码')}),
      el('option', {value: 'appraisal', text: T('appraisal.title')}),
      ...(shared ? [el('option', {value: 'shared', text: label('shared')})] : []));
    kind.value = shared || mode !== 'shared' ? mode : 'coding';
    /* The button of the desk shows in the shared mode only, and only while the desk can be opened
       (not with the server's switch off, not on a server without the desk). */
    if (openDesk) openDesk.hidden = kind.value !== 'shared' || !window.RFCodingReview.fromWorklist();
    filterLabel.firstElementChild.textContent = label('filter');
    const selected = filter.value;
    const choices = mode === 'coding' ? ['not_started', 'missing_values', 'missing_evidence', 'complete', 'no_scheme'] : mode === 'shared' ? ['not_started', 'pending_review', 'disagreement', 'consensus', 'revision_mismatch', 'no_scheme'] : ['not_started', 'saved'];
    filter.replaceChildren(el('option', {value: '', text: label('all_statuses')}),
      ...choices.map(value => el('option', {value, text: label(value)})));
    filter.value = choices.includes(selected) ? selected : '';
    previous.textContent = label('previous');
    next.textContent = label('next');
    close.textContent = T('关闭');
  }

  async function jump(row, tool, active, target) {
    if (!active() || !await W.guard() || !active()) return;
    /* A record of the shared mode is reviewed on the coding review desk, on that record. When the
       desk did not open (its switch is off, a server without it) the record opens as before. */
    if (kind.value === 'shared' && window.RFCodingReview?.openAt) {
      const opened = await window.RFCodingReview.openAt(row.zotero_key);
      if (opened !== false) { dialog.close(); return; }
    }
    const index = S.cbQueue.findIndex(article => article.zotero_key === row.zotero_key);
    if (index < 0) { status.textContent = label('stale'); return; }
    const appraisal = kind.value === 'appraisal';
    const context = scope();
    dialog.close();
    if (appraisal) { S.cbIdx = index; await renderBench(); }
    else if (!await openRecord(row.zotero_key, {guarded:true})) return;
    if (context !== scope() || S.cbQueue[S.cbIdx]?.zotero_key !== row.zotero_key) return;
    if (appraisal) await window.AppraisalWorkspace?.open(tool);
    if (!target || context !== scope() || S.cbQueue[S.cbIdx]?.zotero_key !== row.zotero_key) return;
    let control;
    if (appraisal) {
      control = [...document.querySelectorAll('#rfAppraisal [data-appraisal-answer]')]
        .find(input => input.dataset.appraisalAnswer === String(target.id));
    } else {
      const card = document.getElementById('wf-field-' + target.id);
      if (target.evidence) {
        const details = card?.querySelector('details.wf-evidence');
        if (details) details.open = true;
        control = details?.querySelector('.wf-note:not(:disabled)') || details?.querySelector('summary');
      } else control = card?.querySelector('.cb-v:not(:disabled)') || card;
    }
    if (control) {
      if (!control.matches('input,select,textarea,button,summary')) control.tabIndex = -1;
      control.focus({preventScroll: true});
      control.scrollIntoView({block: 'center'});
    }
  }

  async function load(start = 0) {
    const context = scope(), token = ++request;
    const active = () => token === request && context === scope() && dialog.open;
    rows.replaceChildren();
    status.textContent = T('Loading current saved work…');
    previous.disabled = next.disabled = true;
    const params = new URLSearchParams({workspace: kind.value === 'shared' ? 'coding' : kind.value, offset: start, limit: pageSize});
    if (kind.value === 'shared') params.set('scope', 'shared');
    if (filter.value) params.set('status', filter.value);
    const source = W.selectedSource('coding');
    if (source) params.set('source_id', source);
    try {
      const result = await api(taskApi() + '/workspace-worklist?' + params);
      if (!active()) return;
      offset = result.offset;
      previous.disabled = offset === 0;
      next.disabled = offset + result.items.length >= result.total;
      if (!result.items.length && result.total && offset) {
        load(Math.floor((result.total - 1) / pageSize) * pageSize);
        return;
      }
      const range = result.total ? label('range', offset + 1, offset + result.items.length, result.total) : label('empty');
      status.textContent = result.paused ? label('paused') + ' · ' + range : range;
      const descriptions = {
        no_scheme: 'no_scheme', complete: 'complete', not_started: 'not_started',
        missing_values: 'missing_values', missing_evidence: 'missing_evidence', saved: 'saved',
        consensus: 'consensus', disagreement: 'disagreement', pending_review: 'pending_review', revision_mismatch: 'revision_mismatch',
      };
      for (const row of result.items) {
        const link = button(row.title || row.zotero_key, () => jump(row, undefined, active));
        link.setAttribute('translate', 'no');
        const item = el('li', {}, link, el('span', {text: ' · ' + label(descriptions[row.status] || 'saved')}));
        for (const field of row.fields || []) {
          item.append(el('div', {class: 'row'}, el('span', {text: field.name, translate: 'no'}),
            el('span', {class: 'hint', text: label(field.status)})));
        }
        for (const effect of row.effect_versions || []) {
          item.append(el('div', {class: 'hint', text: label('effect_links', effect.result_id,
            effect.revision, effect.current ? label('effect_current') : label('effect_historical'),
            effect.linked_assessments, effect.linked_revisions)}));
        }
        if (kind.value === 'coding') {
          const addGap = (id, evidence) => {
            const dimension = S.dims.find(d => String(d.id) === String(id));
            const name = dimension?.name || String(id);
            const gap = button(T(evidence ? 'Required evidence missing' : 'Missing value') + ' · ' + name,
              () => jump(row, undefined, active, {id, evidence}));
            gap.setAttribute('translate', 'no');
            item.append(el('div', {class: 'row'}, gap));
          };
          for (const id of row.missing_dimensions || []) addGap(id, false);
          for (const gap of row.missing_evidence || []) addGap(gap.dimension_id, true);
        }
        for (const assessment of row.assessments || []) {
          const detail = assessment.complete === null ? 'read_error' : assessment.complete ? 'complete' : 'missing_items';
          item.append(el('div', {class: 'row'},
            button(assessment.tool_id, () => jump(row, assessment.tool_id, active)),
            el('span', {class: 'hint', text: label(detail, assessment.missing_items?.length || 0)})));
          for (const id of assessment.missing_items || []) {
            const gap = button(String(id), () => jump(row, assessment.tool_id, active, {id}));
            gap.setAttribute('translate', 'no');
            item.append(el('div', {class: 'row'}, gap));
          }
        }
        rows.append(item);
      }
    } catch (error) {
      if (active()) {
        status.textContent = W.errorText(error);
        rows.append(el('li', {}, button(T('Retry / refresh'), () => load(start))));
      }
    }
  }

  const trigger = button('', () => {
    if (!S.task || WorkflowEvidence.context() !== 'personal' || dialog.open) return;
    kind.value = $('#rfAppraisal') && !$('#rfAppraisal').hidden ? 'appraisal' : 'coding';
    relabel();
    openedScope = scope();
    dialog.showModal();
    load();
  });
  trigger.id = 'rfCodingWorklist';
  /* This button and the one of the coding review desk (coding_review.js puts it right after this
     one) lead elsewhere; they sit together in one group at the end of the save row, so that a panel
     too narrow for the whole row wraps them together onto a line of their own and the button of
     the desk never stands alone. */
  const elsewhere = el('span', {class: 'rf-coding-elsewhere'});
  anchor.after(elsewhere);
  elsewhere.append(trigger);
  relabel();
  kind.addEventListener('change', () => { relabel(); load(); });
  filter.addEventListener('change', () => load());
  for (const name of ['workspace-changed', 'task-context-changed', 'coding-form-loaded']) {
    document.addEventListener('reviewflow:' + name, () => {
      trigger.hidden = !S.task || WorkflowEvidence.context() !== 'personal';
      if (dialog.open && scope() !== openedScope) dialog.close();
    });
  }
  document.addEventListener('reviewflow:language-changed', () => {
    relabel();
    if (dialog.open) load(offset);
  });
  /* The coding review desk says when it is there and whenever it learnt who may open it: the shared
     mode and its button follow, and a list whose mode went away is read again in the coding mode. */
  document.addEventListener('reviewflow:coding-review-verdict', () => {
    seatDeskButton();
    if (!dialog.open) return;
    const was = kind.value;
    relabel();
    if (was === 'shared' && kind.value !== 'shared') load();
  });
})();
