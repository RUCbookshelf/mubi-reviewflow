(() => {
  'use strict';

  const {t, text, hint, row, grid, card, field, button, input, option, select, detail, submit, label,
    setVersion, strategyVersion, endpoint, paged} = window.RFSearchQualityUI;
  const {title: referenceTitle, metadata} = window.RFSearchQualityBenchmarks;
  const MATCH_STATES = ['matched', 'not_matched', 'ambiguous', 'not_evaluable'];
  const INDEX_STATES = ['confirmed_eligible', 'confirmed_ineligible', 'unknown'];
  const COMPLETENESS = ['complete', 'partial', 'count_only', 'unknown'];
  const EVIDENCE_TYPES = ['doi', 'pmid', 'report_id', 'attachment'];
  const choices = (prefix, values) => values.map(value => [value, label(prefix, value)]);
  const dbLabel = (ctx, value) => T(ctx.databaseLabel(value));
  const writable = ctx => ctx.capabilities.actions.write;
  const runTitle = id => t('backtest_id', {id});
  const referenceLabel = ref => setVersion(ref.set_id, ref.revision);
  const evidenceLabel = type => ({doi: 'DOI', pmid: 'PMID', report_id: t('report_id')})[type] || label('evidence', type);

  function summary(data) {
    const ratio = data.hit_ratio;
    const cells = [
      [t('matched'), data.matched], [t('eligible_count'), data.eligible],
      [t('pending_distinct'), data.pending_distinct], [t('ineligible_count'), data.ineligible],
      [t('not_matched_count'), data.not_matched], [t('unknown_count'), data.unknown],
      [t('ratio'), ratio?.text || t('ratio_unavailable')],
    ];
    return card(grid(...cells.map(([name, value]) => el('div', {},
      hint(name), text('strong', value)))),
    data.ratio_kind === 'lower_bound' ? hint(t('ratio_lower_bound')) : null,
    ...(data.issues || []).map(issue => el('div', {},
      hint(window.RFServerMessage(issue.code, issue.params) || issue.code),
      (issue.params?.messages || []).map(message => text('p', message, {translate: 'no'})))));
  }

  function formRun(host, ctx, cancel, saved) {
    // Finalized strategy records are immutable. The library's draft form can still edit its query.
    const strategies = ctx.strategies.filter(item => item.status !== 'draft');
    const strategy = select([['', t('choose_strategy')], ...strategies.map(item => [
      item.id, item.title + ' · ' + dbLabel(ctx, item.database) + ' · ' +
      strategyVersion({strategy_id: item.id, version: item.version}),
    ])]);
    const sets = select([['', t('choose_set')]]);
    const revision = select();
    const noSets = hint(t('requires_set'));
    noSets.hidden = true;
    const date = input('', {type: 'date'});
    const completeness = select([['', t('choose_completeness')], ...choices('completeness', COMPLETENESS)]);
    const total = input('', {type: 'number', min: 0, max: Number.MAX_SAFE_INTEGER, step: 1});
    const upload = ctx.capabilities.upload;
    const file = input(null, {type: 'file', accept: upload.extensions.join(',')});
    const fileField = field(t('result_file'), file);
    const limitNote = input('', {maxlength: 2000});
    const status = el('p', {class: 'hint', role: 'status'});
    const query = detail(t('pinned_query'));
    query.hidden = true;
    const save = submit(t('run_backtest'));
    let records = [], cursor, pinnedSet = null;
    const loadMore = button(t('more_sets'), () => loadSets(true), {hidden: ''});
    const refresh = button(T('刷新'), () => loadSets(false));
    function loadSets(append) {
      ctx.run(async () => {
        const request = cursor => ctx.fetch(endpoint('/benchmark-sets', {limit: 50, cursor}));
        try { return {data: await request(append ? cursor : null), append}; }
        catch (error) {
          if (!append || error.errorCode !== 'stale_cursor') throw error;
          return {data: await request(null), append: false};
        }
      }, ({data, append}) => {
        cursor = data.next_cursor;
        if (!append) records = [];
        records.push(...data.items);
        const old = sets.value;
        sets.replaceChildren(option('', t('choose_set')), ...records.map(item =>
          option(item.set_id, item.name + ' · ' + label('purpose', item.purpose))));
        sets.value = records.some(set => String(set.set_id) === old) ? old : '';
        if (!append) loadRevisions();
        loadMore.hidden = !cursor;
        noSets.hidden = records.length > 0;
      });
    }
    function loadRevisions() {
      const setId = sets.value;
      pinnedSet = null;
      revision.replaceChildren();
      update();
      if (!setId) return;
      ctx.run(() => ctx.fetch('/benchmark-sets/' + setId), record => {
        pinnedSet = record;
        revision.append(...record.available_revisions.slice().reverse().map(value =>
          option(value, setVersion(record.set_id, value))));
        revision.value = String(record.current_revision);
        update();
      });
    }
    function update() {
      const chosen = strategies.find(item => String(item.id) === strategy.value);
      query.hidden = !chosen;
      query.replaceChildren(text('summary', t('pinned_query')),
        chosen ? text('pre', chosen.query_text, {translate: 'no'}) : null);
      const countsOnly = completeness.value === 'count_only';
      fileField.hidden = !completeness.value || countsOnly;
      file.disabled = fileField.hidden;
      file.required = !file.disabled;
      total.required = countsOnly;
      save.disabled = !chosen || !pinnedSet || !revision.value || !completeness.value;
      status.textContent = '';
    }
    const form = el('form');
    sets.onchange = loadRevisions;
    revision.onchange = update;
    strategy.onchange = update;
    completeness.onchange = update;
    form.onsubmit = event => {
      event.preventDefault();
      if (save.disabled) return;
      const chosen = strategies.find(item => String(item.id) === strategy.value);
      const selected = file.disabled ? null : file.files[0];
      if (selected && (selected.size > upload.max_bytes ||
          !upload.extensions.some(ext => selected.name.toLowerCase().endsWith(ext)))) {
        status.textContent = selected.size > upload.max_bytes ? t('export_too_large') : t('export_unreadable');
        return;
      }
      const payload = {
        strategy_id: chosen.id, database: chosen.database, set_id: pinnedSet.set_id,
        set_revision: Number(revision.value), executed_at: date.value, completeness: completeness.value,
        counted_total: total.value === '' ? null : Number(total.value),
        limits: limitNote.value.trim() ? {note: limitNote.value.trim()} : {},
      };
      const multipart = new FormData();
      multipart.set('payload', JSON.stringify(payload));
      if (selected) multipart.set('file', selected);
      ctx.run(() => ctx.fetch('/runs', {method: 'POST', form: multipart}), created => saved(created.quality_run_id));
    };
    form.append(grid(field(t('strategy_version'), strategy), field(T('检索日期'), date)),
      query, grid(field(t('benchmark_sets'), sets), field(t('set_revision'), revision)),
      row(refresh, loadMore), noSets,
      grid(field(t('completeness'), completeness), field(t('result_count'), total)),
      fileField, field(t('result_limits'), limitNote),
      hint(t('backtest_scope')), row(save, button(T('取消'), cancel)), status);
    host.replaceChildren(text('h4', t('new_backtest')), strategies.length ? form : hint(t('requires_final_strategy')),
      strategies.length ? null : button(t('back_to_runs'), cancel));
    update();
    if (strategies.length) loadSets(false);
  }

  function evidenceForm(ctx, run, item, saved) {
    const editableMatch = run.completeness !== 'count_only';
    const allowedMatches = MATCH_STATES.filter(value => value !== 'not_matched'
      || run.completeness === 'complete' || item.match_state === value);
    const match = select(choices('match', allowedMatches), item.match_state);
    const index = select(choices('index', INDEX_STATES), item.index_status);
    const kind = select([['', t('choose_evidence')], ...EVIDENCE_TYPES.map(value => [value, evidenceLabel(value)])]);
    const value = input('', {maxlength: 2000});
    const note = input('', {maxlength: 2000});
    const status = el('p', {class: 'hint', role: 'status'});
    const blocked = new Set(['doi_conflict', 'pmid_conflict', 'type_conflict', 'metadata_conflict']);
    const candidates = item.candidate_refs.flatMap((candidate, offset) => {
      if (blocked.has(candidate.verdict)) return [];
      return Object.entries({doi: candidate.doi, pmid: candidate.pmid, report_id: candidate.ref})
        .filter(([, id]) => id).map(([type, id]) => ({
          key: offset + ':' + type, text: [candidate.title, evidenceLabel(type), id].filter(Boolean).join(' · '),
          type, id,
        }));
    });
    const picker = select([['', t('choose_candidate')], ...candidates.map(item => [item.key, item.text])]);
    picker.onchange = () => {
      const candidate = candidates.find(item => item.key === picker.value);
      if (!candidate) return;
      kind.value = candidate.type;
      value.value = candidate.id;
    };
    const form = el('form');
    form.onsubmit = event => {
      event.preventDefault();
      const matching = editableMatch ? match.value : item.match_state;
      const strong = matching === 'matched' && item.match_state !== 'matched';
      const changedIndex = index.value !== 'unknown' && index.value !== item.index_status;
      const withEvidence = !!(kind.value || value.value.trim() || note.value.trim());
      if (matching === item.match_state && index.value === item.index_status && !withEvidence) return;
      if ((strong || changedIndex || withEvidence) && (!value.value.trim() || !kind.value ||
          (strong && kind.value === 'attachment'))) {
        status.textContent = t(strong ? 'strong_evidence_required' : 'evidence_required');
        return;
      }
      status.textContent = '';
      const body = {expected_revision: item.revision, match_state: matching, index_status: index.value};
      if (withEvidence) body.evidence = {kind: kind.value, value: value.value.trim(), note: note.value.trim()};
      const path = '/runs/' + run.quality_run_id + '/items/' + encodeURIComponent(item.benchmark_item_id);
      ctx.run(() => ctx.fetch(path, {method: 'PUT', body}), saved);
    };
    form.append(grid(editableMatch ? field(t('match_state'), match) : null, field(t('index_status'), index)),
      candidates.length ? field(t('use_candidate_evidence'), picker) : null,
      grid(field(t('evidence_type'), kind), field(t('evidence_value'), value)),
      field(T('备注'), note), hint(t('strong_evidence_hint')),
      row(submit(T('保存'))), status);
    return form;
  }

  function itemCard(ctx, run, entry, item, saved) {
    const refs = item.candidate_refs.map(candidate => el('li', {},
      text('strong', candidate.title || candidate.ref || candidate.doi || candidate.pmid),
      hint([candidate.doi, candidate.pmid && 'PMID ' + candidate.pmid, candidate.ref].filter(Boolean).join(' · ')),
      hint(label('reason', candidate.verdict)),
      candidate.conflict_field ? hint(t('candidate_conflict', {
        field: candidate.conflict_field, entry: candidate.entry_value, result: candidate.conflict_value,
      })) : null));
    const evidence = item.evidence;
    return card(text('h4', entry ? referenceTitle(entry) : item.benchmark_item_id),
      entry ? hint(metadata(entry)) : null,
      row(text('span', label('match', item.match_state), {class: 'chip'}),
        text('span', label('index', item.index_status), {class: 'chip'})),
      item.reason_code ? hint(label('reason', item.reason_code)) : null,
      evidence?.value ? detail(t('saved_evidence'), hint(evidenceLabel(evidence.kind) + ' · ' + evidence.value),
        evidence.note ? text('p', evidence.note) : null,
        item.resolved_at ? hint([item.resolved_by, item.resolved_at].filter(Boolean).join(' · ')) : null) : null,
      refs.length ? detail(t('candidate_records', {count: refs.length}), el('ul', {class: 'rf-quality-issues'}, refs)) : null,
      writable(ctx) ? detail(t('review_item'), evidenceForm(ctx, run, item, saved)) : null);
  }

  function render(host, ctx) {
    const byState = select([['', t('all_match_states')], ...choices('match', MATCH_STATES)]);
    const byIndex = select([['', t('all_index_states')], ...choices('index', INDEX_STATES)]);
    const runHeader = item => {
      const strategy = ctx.strategies.find(entry => entry.id === item.strategy_ref.strategy_id);
      return [strategy?.title, strategyVersion(item.strategy_ref), dbLabel(ctx, item.database)].filter(Boolean).join(' · ');
    };
    const showRun = id => ctx.run(async () => {
      const run = await ctx.fetch('/runs/' + id);
      const set = await ctx.fetch(endpoint('/benchmark-sets/' + run.set_ref.set_id, {revision: run.set_ref.revision}));
      return {run, set};
    }, ({run, set}) => {
      const entries = new Map(set.items.map(item => [item.benchmark_item_id, item]));
      const downloadButton = format => button(t('download_results', {format: format.toUpperCase()}), event =>
        download(ctx.base + '/runs/' + id + '/export?format=' + format,
          'reviewflow-search-backtest-' + id + '.' + format, event.currentTarget, ctx.current));
      const showUpdated = () => showRun(id);
      const items = paged(ctx, '/runs/' + id + '/items', item =>
        itemCard(ctx, run, entries.get(item.benchmark_item_id), item, showUpdated),
        () => ({match_state: byState.value, index_status: byIndex.value}), page => {
          if (page.revision === run.revision) return true;
          showUpdated();
          return false;
        });
      byState.onchange = () => items.load();
      byIndex.onchange = () => items.load();
      const provenance = [label('completeness', run.completeness), run.executed_at,
        run.export?.name, run.counted_total == null ? null : t('reported_total', {count: run.counted_total})].filter(Boolean);
      host.replaceChildren(row(button(t('back_to_runs'), showList), downloadButton('csv'), downloadButton('json')),
        text('h4', runTitle(id)), hint(runHeader(run)), hint(set.name + ' · ' + referenceLabel(run.set_ref)),
        hint(provenance.join(' · ')),
        detail(t('pinned_query'), text('pre', run.query_copy, {translate: 'no'}),
          run.limits?.note ? hint(run.limits.note) : null,
          run.export?.sha256 ? text('p', 'SHA-256 ' + run.export.sha256) : null),
        summary(run.summary),
        grid(field(t('match_state'), byState), field(t('index_status'), byIndex)), items.node);
      items.load();
    });
    const list = paged(ctx, '/runs', item => card(
      text('h4', runTitle(item.quality_run_id)), hint(runHeader(item)),
      hint(referenceLabel(item.set_ref) + ' · ' + label('completeness', item.completeness)),
      button(t('open_backtest'), () => {
        byState.value = '';
        byIndex.value = '';
        showRun(item.quality_run_id);
      }, {'aria-label': runTitle(item.quality_run_id)})));
    function showList() {
      host.replaceChildren(text('h3', t('backtests')),
        writable(ctx) ? button(t('new_backtest'), () => formRun(host, ctx, showList, id => {
          byState.value = '';
          byIndex.value = '';
          showRun(id);
        })) : hint(T('search_strategy.readonly')), list.node);
      list.load();
    }
    showList();
  }
  window.RFSearchQualityRuns = Object.freeze({render});
})();
