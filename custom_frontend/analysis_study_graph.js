/* Study membership uses the shared, versioned task-fact commands. */
(() => {
  'use strict';
  const host = document.getElementById('anSharedStudyGraph');
  if (!host) return;

  const t = (key, ...args) => T('study_graph.' + key, ...args);
  const correction = (key, ...args) => T('import_correction.' + key, ...args);
  const option = (value, text) => el('option', {value, text});
  const note = text => el('p', {class: 'hint', text});
  const button = (text, onclick, primary = false) => el('button', {
    type: 'button', class: 'btn ' + (primary ? 'b-inc' : 'b-out'), text, onclick,
  });
  const field = (text, control) => el('label', {}, el('span', {text}), control);
  const roleOptions = ['primary', 'supplementary', 'other'];
  const analysisKinds = new Set([
    'effect', 'rob', 'dta', 'qual', 'dose', 'binary_arm', 'network_study', 'single_group',
  ]);

  const scope = el('select', {}, option('shared', t('shared')), option('personal', t('personal')));
  const archived = el('input', {type: 'checkbox'});
  const search = el('input', {type: 'search', class: 'input', placeholder: t('search_studies'), 'aria-label': t('search_studies')});
  const results = el('div', {class: 'study-graph-results'});
  const detail = el('section', {class: 'study-graph-detail', 'aria-label': t('detail')});
  const status = el('p', {class: 'hint study-graph-status', role: 'status'});
  const refresh = button(T('刷新'), () => load());
  const create = button(t('create'), event => linkEditor(event.currentTarget), true);
  create.hidden = true;
  const header = el('div', {class: 'study-graph-actions'}, field(t('scope'), scope),
    el('label', {class: 'study-graph-check'}, archived, el('span', {text: t('show_archived')})), refresh, create);
  const list = el('div', {class: 'study-graph-list'}, search, results);
  const columns = el('div', {class: 'study-graph-columns'}, list, detail);
  host.append(header, status, columns);

  let loaded = null;
  let loading = null;
  let wantedStudy = '';
  let accessNotice = '';
  let limit = 100;
  let request = 0;
  let activeRequest;
  const context = () => [S.task?.task_id, S.screener].join('|');
  const key = () => [context(), scope.value, archived.checked].join('|');
  const sameScope = () => loaded?.key === key();
  const isReadablePage = () => S.page === 'analysis' && host.getClientRects().length > 0;
  const memberId = item => item.zotero_key;
  const studyName = study => study.label || study.id;
  const liveReports = () => (loaded?.reports || []).filter(item => item.lifecycle_state !== 'archived');
  const reportTitle = id => loaded?.reportNames.get(id) || id;

  function gate() {
    const status = loaded?.capabilities?.task_fact_block;
    return correction({stage_locked: 'stage_locked', task_read_only: 'read_only'}[status] || 'permission');
  }

  function graphCanWrite() {
    return scope.value === 'shared' && Boolean(loaded?.capabilities?.can_write_task_facts &&
      loaded.capabilities.context_version != null);
  }

  async function load(force = true, keepNotice = false) {
    if (!S.task) return;
    const currentKey = key();
    if (!force && (loaded?.key === currentKey || loading === currentKey)) return;
    const ticket = ++request;
    const activeContext = context();
    const queryScope = scope.value;
    const appendix = archived.checked ? '&include_archived=true' : '';
    const root = taskApi();
    activeRequest?.abort();
    const controller = new AbortController();
    activeRequest = controller;
    const get = path => api(root + path, {signal: controller.signal});
    loading = currentKey;
    if (!keepNotice) accessNotice = '';
    create.hidden = true;
    detail.replaceChildren();
    results.replaceChildren();
    status.textContent = T('正在加载…');
    try {
      const [graph, catalogue, capabilities] = await Promise.allSettled([
        get('/analysis/studies?scope=' + queryScope + appendix),
        get('/report-evidence?catalogue=true' + appendix),
        get('/review-corrections/capabilities'),
      ]);
      if (ticket !== request || activeContext !== context()) return;
      if (graph.status === 'rejected') {
        if (queryScope === 'shared' && graph.reason.status === 403) {
          scope.value = 'personal';
          search.value = '';
          wantedStudy = '';
          accessNotice = t('shared_denied');
          await load(true, true);
          return;
        }
        throw graph.reason;
      }
      const studies = [...(graph.value.studies || [])].sort((a, b) =>
        studyName(a).localeCompare(studyName(b), RFLang.get()) || a.id.localeCompare(b.id));
      const reportRows = catalogue.value?.reports;
      const reports = Array.isArray(reportRows) ? reportRows : [];
      const reportsError = !Array.isArray(reportRows);
      const memberships = new Map();
      for (const study of studies) {
        for (const reportId of study.links?.map(link => link.report_id) || study.reports || []) {
          if (!memberships.has(reportId)) memberships.set(reportId, []);
          memberships.get(reportId).push(study);
        }
      }
      loaded = {
        key: currentKey,
        studies,
        reports, reportsError, memberships,
        reportNames: new Map(reports.map(item => [memberId(item), item.title || memberId(item)])),
        capabilities: capabilities.value,
      };
      render();
    } catch (error) {
      if (ticket !== request || activeContext !== context()) return;
      loaded = null;
      status.textContent = error.message || correction('failed');
    } finally {
      if (ticket === request) loading = null;
    }
  }

  function render() {
    if (!sameScope()) return;
    const {studies, reportNames, memberships, reportsError} = loaded;
    const text = search.value.trim().toLocaleLowerCase();
    const ungrouped = liveReports().filter(report => !memberships.has(memberId(report))).length;
    const canWrite = graphCanWrite();
    create.hidden = !canWrite || !!reportsError;
    status.textContent = [accessNotice,
      reportsError ? t('catalogue_unavailable') : t('summary', studies.length, ungrouped),
      scope.value === 'shared' && !canWrite ? gate() : ''].filter(Boolean).join(' · ');

    const matches = studies.filter(study => [studyName(study), study.id,
      ...((study.links || []).map(link => reportNames.get(link.report_id) || link.report_id))].some(value =>
      String(value).toLocaleLowerCase().includes(text)));
    const selected = matches.find(study => study.id === wantedStudy) || matches[0];
    if (selected) wantedStudy = selected.id;
    const visible = matches.slice(0, limit);
    if (selected && !visible.includes(selected)) visible.unshift(selected);
    results.replaceChildren(...visible.map(study => {
      const item = button(studyName(study), () => {
        wantedStudy = study.id;
        render();
        results.querySelector('[aria-pressed="true"]')?.focus();
      });
      item.setAttribute('aria-pressed', String(study.id === selected?.id));
      item.append(el('small', {text: t('report_count', study.links?.length ?? study.reports?.length ?? 0)}));
      return item;
    }));
    if (!matches.length) results.append(note(t('no_studies')));
    if (matches.length > limit) results.append(button(correction('more'), () => { limit += 100; render(); }));
    detail.replaceChildren();
    if (!selected) return;

    const links = selected.links || (selected.reports || []).map(id => ({report_id: id}));
    const actions = el('div', {class: 'study-graph-actions'});
    if (canWrite) {
      if (!reportsError) actions.append(button(t('add_report'), event => linkEditor(event.currentTarget, selected)));
      if (studies.some(study => study.id !== selected.id)) {
        actions.append(button(t('merge_into'), event => mergeEditor(event.currentTarget, selected)));
      }
      if (links.some(link => link.lifecycle_state !== 'archived')) {
        actions.append(button(t('split'), event => splitEditor(event.currentTarget, selected)));
      }
    }
    detail.append(el('h3', {text: studyName(selected), tabindex: '-1'}), note(selected.id), actions);
    if (!links.length) detail.append(note(t('no_reports')));
    for (const link of links) {
      const id = link.report_id;
      const item = el('article', {class: 'study-graph-report'});
      const info = el('div', {class: 'study-graph-meta'});
      item.append(el('strong', {text: reportNames.get(id) || id}), info);
      info.append(el('span', {text: t(link.role || 'primary')}));
      if (link.lifecycle_state === 'archived') info.append(el('span', {text: t('archived')}));
      if (link.locator) info.append(el('span', {text: t('locator') + ' · ' + link.locator}));
      if (link.basis) item.append(note(link.basis));

      const siblings = (memberships.get(id) || []).filter(study => study.id !== selected.id);
      if (siblings.length) {
        const related = el('div', {class: 'study-graph-actions'});
        related.append(el('span', {text: t('also_in')}));
        for (const sibling of siblings) related.append(button(studyName(sibling), () => {
          search.value = '';
          wantedStudy = sibling.id;
          render();
          detail.querySelector('h3')?.focus();
        }));
        item.append(related);
      }
      const sample = link.sample_scope;
      if (sample) {
        item.append(note([t('sample_scope'), sample.independence ? t(sample.independence) : '',
          sample.sample_identifier, sample.group, sample.timepoint, sample.locator].filter(Boolean).join(' · ')));
        if (sample.basis) item.append(note(sample.basis));
        if (sample.source_restoration) item.append(note(sample.source_restoration));
      }

      if (canWrite && link.lifecycle_state !== 'archived') {
        const linkActions = el('div', {class: 'study-graph-actions'},
          button(t('edit_link'), event => linkEditor(event.currentTarget, selected, link)),
          button(t('unlink'), event => unlinkEditor(event.currentTarget, selected, link)));
        if (loaded.capabilities?.sample_scope_edit) linkActions.append(
          button(t(sample ? 'edit_sample_scope' : 'add_sample_scope'),
            event => sampleScopeEditor(event.currentTarget, selected, link)));
        item.append(linkActions);
      }
      detail.append(item);
    }
  }

  function command(trigger, kind, study, title, build, includeNote = true) {
    if (!sameScope() || !graphCanWrite()) return;
    const graphs = loaded.studies;
    window.RFImportCorrections?.openTaskFact({
      title, kind, label: study ? studyName(study) : title,
      returnFocus: () => search.focus(),
      scope: study ? {study_id: study.id} : undefined,
      editor: editor => {
        const resolutions = new Map();
        const noteInput = el('textarea', {class: 'ta', rows: '2', maxlength: '2000'});
        const readOptions = build(editor);
        if (includeNote) editor.append(field(correction('reason'), noteInput));
        editor.addEventListener('input', () => resolutions.clear());
        return {
          read() {
            const draft = readOptions();
            if (!draft) return null;
            if (resolutions.size) draft.options.resolutions = [...resolutions.values()];
            return {...draft, note: includeNote ? noteInput.value.trim() : draft.note};
          },
          impact(item, invalidate) {
            if (!analysisKinds.has(item.object_kind) ||
                !['requires_review', 'blocked'].includes(item.effect)) return null;
            const id = item.object_kind + '\x1f' + item.object_id;
            const action = el('select', {}, option('', t('choose_resolution')),
              option('move', t('move_analysis')), option('archive', t('archive_analysis')),
              option('review_required', t('review_analysis')));
            const target = el('select', {}, option('', t('choose_target')));
            if (kind === 'edit_study_links') {
              for (const entry of graphs) {
                if (entry.id === study?.id || !entry.links?.some(link =>
                  link.report_id === item.label && link.lifecycle_state !== 'archived')) continue;
                target.append(option(entry.id, studyName(entry)));
              }
              if (target.options.length <= 1) action.querySelector('[value="move"]').disabled = true;
            }
            const prior = resolutions.get(id);
            action.value = prior?.action || '';
            target.value = prior?.target_study_id || '';
            const targetField = field(t('target'), target);
            const update = () => {
              const needsTarget = kind === 'edit_study_links' && action.value === 'move';
              targetField.hidden = !needsTarget;
              if (!action.value || (needsTarget && !target.value)) resolutions.delete(id);
              else resolutions.set(id, {
                object_kind: item.object_kind, object_id: item.object_id, action: action.value,
                ...(needsTarget ? {target_study_id: target.value} : {}),
              });
            };
            action.addEventListener('change', () => { update(); invalidate(); });
            target.addEventListener('change', () => { update(); invalidate(); });
            update();
            return el('div', {class: 'correction-editor'},
              field(t('resolve_item', item.object_id), action), targetField);
          },
        };
      },
    }, trigger);
  }

  function sampleScopeEditor(trigger, study, link) {
    command(trigger, 'edit_study_links', study, t('sample_scope'), editor => {
      const prior = link.sample_scope || {};
      const fields = ['sample_identifier', 'group', 'timepoint', 'locator', 'source_restoration', 'basis'];
      const choices = ['independent', 'same', 'partially_overlapping', 'uncertain'];
      const independence = el('select', {}, option('', t('choose_independence')),
        ...choices.map(key => option(key, t(key))));
      independence.value = prior.independence || '';
      const values = new Map(fields.map(key => {
        const control = el('textarea', {class:'ta', maxlength:'2000', rows:key === 'basis' ? 3 : 1});
        control.value = typeof prior[key] === 'string' ? prior[key] : '';
        return [key, control];
      }));
      const hint = note(t('sample_scope_help'));
      hint.hidden = independence.value !== 'independent';
      independence.addEventListener('change', () => { hint.hidden = independence.value !== 'independent'; });
      editor.append(note(reportTitle(link.report_id)), field(t('choose_independence'), independence),
        hint, ...fields.map(key => field(t(key === 'sample_identifier' ? key : 'sample_' + key), values.get(key))));
      return () => {
        const data = Object.fromEntries(fields.map(key => [key, values.get(key).value.trim()]));
        if (!independence.value || !data.basis ||
            (independence.value === 'independent' && (!data.sample_identifier || !data.locator))) return null;
        return {options:{sample_scope:{...data, independence:independence.value,
          report_id:link.report_id, expected_version:prior._version ?? 0}}, note:data.basis};
      };
    }, false);
  }

  function linkEditor(trigger, study, existing) {
    const available = liveReports().filter(item => !study?.links?.some(link => link.report_id === memberId(item)));
    const headers = existing ? t('edit_link') : study ? t('add_report') : t('create');
    command(trigger, 'edit_study_links', study, headers, editor => {
      const title = el('input', {class: 'input', maxlength: '512'});
      if (!study) editor.append(field(t('study_name'), title));
      const id = existing?.report_id || '';
      const report = el('select', {}, option('', t('choose_report')));
      if (existing) editor.append(note(reportTitle(id)));
      else {
        const filter = el('input', {type: 'search', class: 'input', 'aria-label': t('filter_reports')});
        const update = () => {
          const text = filter.value.trim().toLocaleLowerCase();
          const selected = report.value;
          const matches = available.filter(item => [item.title, memberId(item), item.doi].some(value =>
            String(value || '').toLocaleLowerCase().includes(text)));
          const visible = matches.slice(0, 100);
          report.replaceChildren(option('', t('choose_report')), ...visible.map(item =>
            option(memberId(item), item.title || memberId(item))));
          if (visible.some(item => memberId(item) === selected)) report.value = selected;
        };
        filter.addEventListener('input', update);
        update();
        editor.append(field(t('filter_reports'), filter), field(t('report'), report));
      }
      const role = el('select', {}, ...roleOptions.map(value => option(value, t(value))));
      role.value = existing?.role || 'primary';
      const locator = el('input', {class: 'input', maxlength: '2000', value: existing?.locator || ''});
      const basis = el('textarea', {class: 'ta', rows: '2', maxlength: '2000'});
      basis.value = existing?.basis || '';
      editor.append(field(t('role'), role), field(t('locator'), locator), field(t('basis'), basis));
      return () => {
        if (!((id || report.value) && (study || title.value.trim()))) return null;
        return {
          scope: study ? undefined : {new_study_label: title.value.trim()},
          options: {add: [{report_id: id || report.value, role: role.value,
            locator: locator.value.trim(), basis: basis.value.trim()}]},
        };
      };
    });
  }

  function unlinkEditor(trigger, study, link) {
    command(trigger, 'edit_study_links', study, t('unlink'), editor => {
      editor.append(note(t('unlink_report', reportTitle(link.report_id))));
      return () => ({options: {remove: [{report_id: link.report_id}]}});
    });
  }

  function mergeEditor(trigger, target) {
    command(trigger, 'merge_studies', target, t('merge_into'), editor => {
      const source = el('select', {}, option('', t('choose_source')), ...loaded.studies
        .filter(study => study.id !== target.id).map(study => option(study.id, studyName(study))));
      editor.append(field(t('source'), source), note(t('merge_target', studyName(target))));
      return () => source.value ? {options: {source_study_ids: [source.value]}} : null;
    });
  }

  function splitEditor(trigger, study) {
    command(trigger, 'split_study', study, t('split'), editor => {
      const title = el('input', {class: 'input', maxlength: '512'});
      const entries = (study.links || []).filter(link => link.lifecycle_state !== 'archived').map(link => {
        const choice = el('select', {}, option('', t('keep_link')), option('move', t('move_link')),
          option('also_link', t('also_link')));
        editor.append(field(reportTitle(link.report_id), choice));
        return {link, choice};
      });
      editor.prepend(field(t('study_name'), title));
      return () => {
        const report_links = entries.filter(({choice}) => choice.value).map(({link, choice}) => ({
          report_id: link.report_id, role: link.role || 'primary', locator: link.locator || '',
          basis: link.basis || '', action: choice.value,
        }));
        return title.value.trim() && report_links.length ?
          {options: {new_study_label: title.value.trim(), report_links}} : null;
      };
    });
  }

  function refreshVisible() {
    if (isReadablePage()) load(false);
  }
  search.addEventListener('input', () => { limit = 100; render(); });
  scope.addEventListener('change', () => { wantedStudy = ''; load(); });
  archived.addEventListener('change', () => load());
  document.addEventListener('reviewflow:task-context-changed', () => {
    request++;
    activeRequest?.abort();
    wantedStudy = '';
    search.value = '';
    scope.value = 'shared';
    archived.checked = false;
    loaded = loading = null;
    refreshVisible();
  });
  document.addEventListener('reviewflow:analysis-view-changed', refreshVisible);
  document.addEventListener('reviewflow:analysis-loaded', refreshVisible);
  document.addEventListener('reviewflow:language-changed', () => {
    document.getElementById('anPersonalStudyEditorLabel').textContent = t('personal_editor');
    scope.options[0].textContent = t('shared');
    scope.options[1].textContent = t('personal');
    header.querySelector('label span').textContent = t('scope');
    header.querySelector('.study-graph-check span').textContent = t('show_archived');
    search.placeholder = t('search_studies');
    search.setAttribute('aria-label', t('search_studies'));
    refresh.textContent = T('刷新');
    create.textContent = t('create');
    detail.setAttribute('aria-label', t('detail'));
    render();
  });
  document.addEventListener('reviewflow:correction-committed', event => {
    if (!event.detail?.invalidate?.includes('studies')) return;
    wantedStudy = event.detail.created_study_ids?.[0] || wantedStudy;
    loaded = null;
    if (isReadablePage()) {
      load();
      if (['edit_study_links', 'split_study', 'merge_studies'].includes(event.detail.kind)) loadAnalysis();
    }
  });
  document.getElementById('anPersonalStudyEditorLabel').textContent = t('personal_editor');
  window.RFAnalysisStudyGraph = {showStudy(studyId) {
    scope.value = 'shared';
    search.value = '';
    wantedStudy = studyId;
    location.hash = '#workspace/analysis/data/studies';
    if (isReadablePage()) void load();
  }};
  refreshVisible();
})();
