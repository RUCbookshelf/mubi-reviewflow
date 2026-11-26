(() => {
  'use strict';

  const {t, text, hint, row, grid, card, field, button, input, option, select, detail, submit, label,
    setVersion, endpoint, paged} = window.RFSearchQualityUI;
  const PURPOSES = ['term_development', 'independent_validation'];
  const ELIGIBILITY = ['unknown', 'eligible', 'ineligible'];
  const purposes = () => PURPOSES.map(value => [value, label('purpose', value)]);
  const writable = ctx => ctx.capabilities.actions.write;
  const title = item => item.title || item.doi || item.pmid || item.report_id;
  const metadata = item => [item.authors, item.year, item.doi, item.pmid && 'PMID ' + item.pmid,
    item.report_id].filter(Boolean).join(' · ');
  const fieldSpecs = [
    ['title', '题名', {maxlength: 2000}], ['doi', 'DOI'], ['pmid', 'PMID'],
    ['report_id', 'search_quality.report_id'], ['authors', '作者'],
    ['year', '年份', {type: 'number', step: 1}],
    ['item_type', 'search_quality.item_type'], ['provenance', 'search_quality.provenance', {maxlength: 500}],
  ];

  function edit(host, ctx, record, cancel, saved) {
    const name = input(record?.name, {required: '', maxlength: 200});
    const purpose = select(purposes(), record?.purpose || PURPOSES[0]);
    const items = record ? record.items.map(item => ({...item})) : [{}];
    let index = 0;
    const form = el('form');
    const picker = select();
    const editor = el('div');
    const status = el('p', {class: 'hint', role: 'status'});
    const maxItems = ctx.capabilities.limits.benchmark_items;
    const add = button(t('add_reference'), () => {
      if (items.length >= maxItems) return;
      items.push({});
      index = items.length - 1;
      draw();
      editor.querySelector('input')?.focus();
    });
    const remove = button(t('remove_reference'), () => {
      if (items.length < 2) return;
      items.splice(index, 1);
      index = Math.min(index, items.length - 1);
      draw();
      picker.focus();
    });
    const draw = () => {
      picker.replaceChildren(...items.map((item, offset) => option(offset, title(item) || t('reference_number', {number: offset + 1}))));
      picker.value = String(index);
      add.disabled = items.length >= maxItems;
      remove.disabled = items.length < 2;
      const item = items[index];
      const inputs = fieldSpecs.map(([key, caption, attrs]) => {
        const control = input(item[key] ?? '', attrs);
        control.addEventListener('input', () => {
          item[key] = control.value;
          picker.options[index].textContent = title(item) || t('reference_number', {number: index + 1});
        });
        return field(T(caption), control);
      });
      const eligible = select(ELIGIBILITY.map(value => [value, label('expected', value)]),
        item.expected_eligibility || 'unknown');
      eligible.onchange = () => { item.expected_eligibility = eligible.value; };
      editor.replaceChildren(grid(...inputs, field(t('expected_eligibility'), eligible)));
    };
    picker.onchange = () => { index = Number(picker.value); draw(); };
    form.onsubmit = event => {
      event.preventDefault();
      const missing = items.findIndex(item => ![item.title, item.doi, item.pmid, item.report_id]
        .some(value => String(value ?? '').trim()));
      if (missing !== -1) {
        index = missing;
        draw();
        status.textContent = t('reference_identifier_required', {number: missing + 1});
        editor.querySelector('input')?.focus();
        return;
      }
      status.textContent = '';
      const body = {name: name.value, purpose: purpose.value, items: items.map(item => ({
        ...item, year: item.year === '' || item.year == null ? null : Number(item.year),
      }))};
      if (record) body.expected_revision = record.revision;
      ctx.run(() => ctx.fetch(record ? '/benchmark-sets/' + record.set_id : '/benchmark-sets',
        {method: record ? 'PUT' : 'POST', body}), saved);
    };
    form.append(grid(field(t('set_name'), name), field(t('purpose'), purpose)),
      hint(t('expected_hint')), grid(field(t('benchmark_reference'), picker)),
      row(add, remove), editor, row(submit(record ? t('save_revision') : T('保存')), button(T('取消'), cancel)), status);
    host.replaceChildren(text('h4', record ? t('edit_set') : t('new_set')), form);
    draw();
    name.focus();
  }

  function render(host, ctx) {
    const filters = select([['', t('all_purposes')], ...purposes()]);
    const showDetails = (header, revision = null) => ctx.run(
      () => ctx.fetch(endpoint('/benchmark-sets/' + header.set_id, {revision})), record => {
        const currentRevision = Number(record.current_revision ?? header.current_revision ?? record.revision);
        const previous = select(record.available_revisions.map(value =>
          [value, setVersion(record.set_id, value)]), record.revision);
        const canEdit = writable(ctx) && record.revision === currentRevision;
        const visit = () => showDetails(header, Number(previous.value));
        const entries = record.items.map(item => el('li', {},
          detail(title(item), hint(metadata(item)), item.item_type ? hint(item.item_type) : null,
            hint(label('expected', item.expected_eligibility)), item.provenance ? text('p', item.provenance) : null)));
        host.replaceChildren(row(button(t('back_to_sets'), showList),
          canEdit ? button(t('edit_set'), () => edit(host, ctx, record,
            () => showDetails(header, record.revision),
            updated => showDetails({...header, current_revision: updated.revision}))) : null),
        text('h4', record.name), hint(setVersion(record.set_id, record.revision) + ' · ' + label('purpose', record.purpose)),
        currentRevision > 1 ? row(field(t('set_revision'), previous), button(t('open_revision'), visit)) : null,
        el('ol', {class: 'rf-quality-issues'}, entries));
      });
    const list = paged(ctx, '/benchmark-sets', record => card(
      text('h4', record.name), hint(label('purpose', record.purpose) + ' · ' + setVersion(record.set_id, record.current_revision)),
      hint(t('reference_count', {count: record.item_count})),
      button(t('open_set'), () => showDetails(record), {'aria-label': t('open_named_set', {name: record.name})})),
    () => ({purpose: filters.value}));
    function showList() {
      filters.onchange = () => list.load();
      host.replaceChildren(text('h3', t('benchmark_sets')),
        grid(field(t('purpose'), filters)),
        writable(ctx) ? row(button(t('new_set'), () => edit(host, ctx, null, showList,
          created => showDetails({set_id: created.set_id, current_revision: created.revision})))) : hint(T('search_strategy.readonly')),
        list.node);
      list.load();
    }
    showList();
  }

  window.RFSearchQualityBenchmarks = Object.freeze({render, title, metadata});
})();
