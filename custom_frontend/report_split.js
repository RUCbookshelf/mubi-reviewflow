/* Historical citation splits reuse the correction preview and commit. */
(() => {
  'use strict';
  const t = (key, ...args) => T('report_split.' + key, ...args);
  const assignable = new Set(['decision', 'fulltext_decision', 'attachment', 'annotation', 'coding_value', 'coding_note']);
  const actions = ['review_required', 'keep_original', 'move_to_split'];
  const eligible = entry => ['active', 'confirmed_duplicate'].includes(entry.disposition) && entry.report_id;
  const label = (text, control) => el('label', {}, el('span', {text}), control);
  const option = (value, text = t(value)) => el('option', {value, text});
  const note = text => el('p', {class: 'hint', text});
  const button = (text, onclick) => el('button', {type: 'button', class: 'btn b-out sm', text, onclick});
  const update = node => node.dispatchEvent(new Event('input', {bubbles: true}));

  function citation(record) {
    return el('div', {class: 'split-citation'},
      el('strong', {text: record.title || record.report_id || record.occurrence_id}),
      note([record.authors, record.year, record.item_type, record.doi].filter(Boolean).join(' · ')),
      record.filename && el('small', {text: [record.filename, record.row_index].filter(Boolean).join(' · ')}));
  }

  function mount(host, {apiRoot, get, reportId, initialSources, current, showError, setWrite}) {
    const selected = new Map(initialSources.map(record => [record.occurrence_id, record]));
    const pending = new Map();
    const assignments = new Map();
    const sourceMode = el('select', {}, option('original'), option('recovery'));
    const sourceList = el('ul', {class: 'correction-list'});
    const existing = el('section', {}, sourceList);
    const recoveryList = el('ul', {class: 'correction-list'});
    const recovery = el('section', {hidden: ''}, recoveryList);
    const originalCard = el('div', {class: 'split-citation-card'}, el('h4', {text: t('original_report')}));
    const target = el('div');
    const targetCard = el('div', {class: 'split-citation-card'}, el('h4', {text: t('split_sources')}), target);
    const status = el('p', {class: 'hint', role: 'status'});
    const reason = el('textarea', {class: 'ta', rows: '2', maxlength: '2000'});
    let recoveryId;
    let pageCursor;
    let loading = false;
    let ready = false;
    let retry = false;
    let saving = false;
    let attempt;
    const more = button(t('more_sources'), () => fetchSources(pageCursor));
    more.hidden = true;
    host.append(el('div', {class: 'split-citation-grid'}, originalCard, targetCard),
      label(t('choose_method'), sourceMode), existing, recovery, more, status,
      label(T('import_correction.reason'), reason), note(t('work_default')));

    function refreshSelection(notify = true) {
      const records = sourceMode.value === 'recovery' ? [pending.get(recoveryId)].filter(Boolean) : [...selected.values()];
      target.replaceChildren(...records.map(citation));
      if (!records.length) target.append(note(t('no_selection')));
      if (notify) update(sourceMode);
    }

    function showMode() {
      const manual = sourceMode.value === 'recovery';
      existing.hidden = manual;
      recovery.hidden = !manual;
      refreshSelection();
    }
    sourceMode.addEventListener('change', showMode);

    function row(record) {
      const isRecovery = record.disposition_reason === 'recovery_occurrence';
      if (isRecovery) pending.set(record.occurrence_id, record);
      else if (selected.has(record.occurrence_id)) selected.set(record.occurrence_id, record);
      const check = el('input', {type: isRecovery ? 'radio' : 'checkbox',
        value: record.occurrence_id,
        name: isRecovery ? 'rf-split-recovery' : null});
      check.checked = isRecovery ? record.occurrence_id === recoveryId : selected.has(record.occurrence_id);
      check.addEventListener('change', () => {
        if (isRecovery) recoveryId = record.occurrence_id;
        else if (check.checked) selected.set(record.occurrence_id, record);
        else selected.delete(record.occurrence_id);
        refreshSelection();
      });
      (isRecovery ? recoveryList : sourceList).append(el('li', {}, el('label', {}, check, citation(record))));
    }

    async function fetchSources(cursor) {
      if (loading) return;
      loading = more.disabled = true;
      status.textContent = T('正在加载…');
      try {
        const query = cursor ? '?' + new URLSearchParams({cursor}) : '';
        const result = await get(apiRoot + '/reports/' + encodeURIComponent(reportId) + '/split-sources' + query);
        if (!current()) return;
        ready = true;
        retry = false;
        more.textContent = t('more_sources');
        if (!cursor) {
          originalCard.replaceChildren(el('h4', {text: t('original_report')}), citation(result.report));
          sourceList.replaceChildren();
          recoveryList.replaceChildren();
          pending.clear();
        }
        result.items.forEach(row);
        pageCursor = result.next_cursor;
        status.textContent = !sourceList.childElementCount && !pageCursor ? t('no_saved_sources') : '';
        refreshSelection(false);
      } catch (error) {
        if (!current()) return;
        retry = true;
        more.textContent = t('reload_button');
        status.textContent = error.code === 'stale_cursor' ? t('reload_sources') : error.message;
        if (error.code === 'stale_cursor') pageCursor = null;
      } finally {
        loading = more.disabled = false;
        more.hidden = !pageCursor && !retry;
      }
    }

    const fields = [
      ['title', '题名', el('input', {class: 'input', required: '', maxlength: '2000'})],
      ['authors', '作者', el('input', {class: 'input', required: '', maxlength: '2000'})],
      ['year', '年份', el('input', {class: 'input', type: 'number', step: '1'})],
      ['item_type', '文献类型', el('select', {}, option('JOUR', T('期刊论文')),
        option('THES', T('学位论文')), option('BOOK', T('图书')), option('CHAP', T('图书章节')),
        option('CONF', T('会议论文')), option('RPRT', T('报告')), option('GEN', T('其他')))],
      ['doi', 'DOI', el('input', {class: 'input', maxlength: '256'})],
      ['basis', null, el('textarea', {class: 'ta', rows: '2', required: '', maxlength: '2000'})],
    ];
    const save = el('button', {type: 'submit', class: 'btn b-out', text: t('save_recovery')});
    const manualForm = el('form', {class: 'split-recovery-form'},
      ...fields.map(([key, text, control]) => label(text ? T(text) : t(key), control)), save);
    const details = el('details', {}, el('summary', {text: t('new_recovery')}), manualForm);
    recovery.append(note(t('recovery_note')), details);
    manualForm.addEventListener('submit', async event => {
      event.preventDefault();
      if (saving || loading || !ready) return;
      const body = {report_id: reportId};
      for (const [key,, control] of fields) {
        const value = control.value.trim();
        if (!value && control.required) {
          control.focus();
          status.textContent = t('enter_recovery_details');
          return;
        }
        body[key] = key === 'year' ? (value ? Number(value) : null) : value;
      }
      const signature = JSON.stringify(body);
      if (attempt?.signature !== signature) attempt = {signature, key: crypto.randomUUID()};
      saving = save.disabled = true;
      setWrite(true);
      try {
        const receipt = await get(apiRoot + '/recovery-occurrences', {
          method: 'POST', idempotencyKey: attempt.key, body,
        });
        if (!current()) return;
        const entry = {...body, occurrence_id: receipt.occurrence_id,
          disposition_reason: 'recovery_occurrence'};
        recoveryId = entry.occurrence_id;
        for (const radio of recoveryList.querySelectorAll('input')) radio.checked = radio.value === recoveryId;
        if (!pending.has(recoveryId)) row(entry);
        details.open = false;
        manualForm.reset();
        refreshSelection();
      } catch (error) { if (current()) showError(error); }
      finally {
        saving = save.disabled = false;
        if (current()) setWrite(false);
      }
    });
    refreshSelection(false);
    fetchSources();

    return {
      read() {
        if (!ready || saving || loading) return null;
        const manual = sourceMode.value === 'recovery';
        if (manual ? !pending.has(recoveryId) : !selected.size) return null;
        const scope = manual ? {recovery_occurrence_id: recoveryId} : {occurrence_ids: [...selected.keys()]};
        return {options: {...scope, assignments: [...assignments.values()]}, note: reason.value.trim()};
      },
      impact(item, onChange) {
        if (!assignable.has(item.object_kind)) return null;
        const key = JSON.stringify([item.object_kind, item.object_id]);
        const selector = el('select', {}, ...actions.map(action => option(action)));
        selector.value = assignments.get(key)?.action || 'review_required';
        selector.addEventListener('change', () => {
          if (selector.value === 'review_required') assignments.delete(key);
          else assignments.set(key, {object_kind: item.object_kind, object_id: item.object_id, action: selector.value});
          onChange();
        });
        const field = label(t('work_destination'), selector);
        field.className = 'split-work-destination';
        return field;
      },
    };
  }

  window.RFReportSplit = {mount, eligible};
})();
