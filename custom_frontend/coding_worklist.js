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

  function relabel() {
    trigger.textContent = title.textContent = label('title');
    kindLabel.firstElementChild.textContent = label('mode');
    const mode = kind.value || 'coding';
    kind.replaceChildren(el('option', {value: 'coding', text: T('数据提取与编码')}),
      el('option', {value: 'appraisal', text: T('appraisal.title')}));
    kind.value = mode;
    filterLabel.firstElementChild.textContent = label('filter');
    const selected = filter.value;
    const choices = mode === 'coding' ? ['not_started', 'missing_values', 'missing_evidence', 'complete', 'no_scheme'] : ['not_started', 'saved'];
    filter.replaceChildren(el('option', {value: '', text: label('all_statuses')}),
      ...choices.map(value => el('option', {value, text: label(value)})));
    filter.value = choices.includes(selected) ? selected : '';
    previous.textContent = label('previous');
    next.textContent = label('next');
    close.textContent = T('关闭');
  }

  async function jump(row, tool, active) {
    if (!active() || !await W.guard() || !active()) return;
    const index = S.cbQueue.findIndex(article => article.zotero_key === row.zotero_key);
    if (index < 0) { status.textContent = label('stale'); return; }
    const appraisal = kind.value === 'appraisal';
    const context = scope();
    dialog.close();
    S.cbIdx = index;
    await renderBench();
    if (context !== scope() || S.cbQueue[S.cbIdx]?.zotero_key !== row.zotero_key) return;
    if (appraisal) await window.AppraisalWorkspace?.open(tool);
    else await window.AppraisalWorkspace?.showCoding();
  }

  async function load(start = 0) {
    const context = scope(), token = ++request;
    const active = () => token === request && context === scope() && dialog.open;
    rows.replaceChildren();
    status.textContent = T('Loading current saved work…');
    previous.disabled = next.disabled = true;
    const params = new URLSearchParams({workspace: kind.value, offset: start, limit: pageSize});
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
      };
      for (const row of result.items) {
        const link = button(row.title || row.zotero_key, () => jump(row, undefined, active));
        link.setAttribute('translate', 'no');
        const item = el('li', {}, link, el('span', {text: ' · ' + label(descriptions[row.status] || 'saved')}));
        for (const assessment of row.assessments || []) {
          const detail = assessment.complete === null ? 'read_error' : assessment.complete ? 'complete' : 'missing_items';
          item.append(el('div', {class: 'row'},
            button(assessment.tool_id, () => jump(row, assessment.tool_id, active)),
            el('span', {class: 'hint', text: label(detail, assessment.missing_items?.length || 0)})));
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
  anchor.after(trigger);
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
})();
