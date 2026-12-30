/* The server determines correction eligibility and the effects of each command. */
(() => {
  'use strict';

  const t = (key, ...args) => T('import_correction.' + key, ...args);
  const enc = encodeURIComponent;
  const code = error => error.code || error.errorCode;
  const purgeKinds = new Set(['purge_original', 'purge_withdrawn']);
  const countDispositions = [
    'import_error_outside_scope', 'eligible_search_removed_before_screening',
    'correction_after_screening',
  ];
  const label = (key = '', ...args) => {
    const translation = t(key, ...args);
    return translation === 'import_correction.' + key ? String(key).replaceAll('_', ' ').replaceAll('.', ' · ') : translation;
  };
  // Effect captions are free text unless the code has a dictionary entry.
  const knownLabel = key => { const translation = t(key); return translation === 'import_correction.' + key ? key : translation; };
  const button = (text, onclick, primary = false) => el('button', {
    type: 'button', class: 'btn ' + (primary ? 'b-inc' : 'b-out'), text, onclick,
  });
  const note = text => el('p', {class: 'hint', text});
  const option = (value, text = label(value)) => el('option', {value, text});
  const query = values => {
    const params = new URLSearchParams();
    for (const [key, value] of Object.entries(values)) if (value) params.set(key, value);
    return '?' + params.toString();
  };

  let active;
  function open(batchId, trigger, reportId, taskFact, selectedFile) {
    if (!S.task || active) return;
    const taskId = S.task.task_id;
    const screener = S.screener;
    const task = taskApi();
    const apiRoot = task + '/review-corrections';
    const abort = new AbortController();
    const session = {abort};
    active = session;
    const current = () => dialog.open && active === session && S.task?.task_id === taskId && S.screener === screener;
    const get = (path, options) => api(path, {signal: abort.signal, ...options});
    const itemMode = !!selectedFile && !selectedFile.withdraw;
    const fromHistory = !selectedFile && !taskFact && !reportId;
    const head = el('header', {class: 'correction-heading'});
    const heading = el('h2', {id: 'correction-heading', text: itemMode ? T('import.library.manage') : taskFact?.title || t(reportId ? 'report_status' : batchId ? 'open' : 'history')});
    const close = button(T('关闭'), () => session.close());
    const defaultTitle = heading.textContent;
    const nav = el('div', {class: 'row correction-nav'});
    const feedback = el('p', {class: 'correction-feedback', role: 'status'});
    const body = el('div', {class: 'correction-content'});
    const dialog = el('dialog', {class: 'import-corrections-dialog', 'aria-labelledby': heading.id});
    head.append(heading, close);
    dialog.append(head, nav, feedback, body);
    dialog.addEventListener('close', () => {
      dialog.remove();
      if (active) return;
      if (trigger?.isConnected) trigger.focus();
      else if (taskFact?.returnFocus) taskFact.returnFocus();
      else document.querySelector('.import-history .correction-history-button')?.focus();
    }, {once: true});
    session.close = () => {
      abort.abort();
      if (active === session) active = null;
      dialog.close();
    };
    document.body.append(dialog);
    dialog.showModal();

    let capabilities;
    let initialFile=selectedFile;
    let section = 0;
    let writeInProgress = false;
    const namesByReport = new Map();
    const allowed = name => capabilities?.actions?.[name] === true;
    const canSplit = () => capabilities?.split_source_picker && allowed('preview_split_report') &&
      allowed('commit') && window.RFReportSplit;
    const errors = {
      stale_preview: 'preview_no_longer_valid', preview_expired: 'preview_no_longer_valid',
      stale_context: 'preview_no_longer_valid', field_changed_since_preview: 'preview_no_longer_valid',
      stale_cursor: 'list_changed',
      forbidden: 'permission', task_read_only: 'read_only', stage_locked: 'stage_locked',
      unknown_source: 'unknown_source',
    };
    function showError(error) {
      const {count, limit} = error.params || {};
      if (code(error) === 'scope_too_large' && Number.isInteger(count) && Number.isInteger(limit)) {
        feedback.textContent = t('scope_too_large', count, limit);
        return;
      }
      if (error.status === 413) {
        feedback.textContent = t('request_too_large');
        return;
      }
      const known = errors[code(error)];
      feedback.textContent = known ? t(known) : error.message || t('failed');
    }

    function startView(tab) {
      dialog.classList.remove('is-withdrawing');
      heading.textContent = defaultTitle;
      nav.hidden = !!selectedFile;
      for (const entry of nav.children) {
        if (entry === tab) entry.setAttribute('aria-current', 'page');
        else entry.removeAttribute('aria-current');
      }
      feedback.textContent = '';
      body.replaceChildren();
      const view = ++section;
      return () => current() && section === view;
    }

    function splitReport(id, name, initialSources = []) {
      if (!canSplit()) return;
      command('split_report', {report_id: id}, name, (host, same, setWrite) =>
        window.RFReportSplit.mount(host, {
          apiRoot, get, task, reportId: id, initialSources, current: same, showError, setWrite,
        }));
    }

    async function load() {
      session.fieldButton = button(t('field_review'), () => fieldReview());
      session.batchButton = batchId ? button(t('sources'), browse) : null;
      session.historyButton = button(t('history'), () => history());
      feedback.textContent = T('正在加载…');
      try {
        capabilities = await get(apiRoot + '/capabilities');
        if (!current()) return;
        if (taskFact) {
          if (!capabilities.can_write_task_facts) {
            feedback.textContent = t(errors[capabilities.task_fact_block] || 'permission');
            return;
          }
          command(taskFact.kind, taskFact.scope, taskFact.label, taskFact.editor);
          return;
        }
        if (reportId) {
          nav.append(button(t('report_status'), () => browseReport()));
          if (allowed('read_operations') && Array.isArray(capabilities.fields_needs_review)) {
            nav.append(session.fieldButton);
          }
          await browseReport();
          return;
        }
        if (selectedFile) {
          if (allowed('read_occurrences')) await browse();
          else feedback.textContent = t('permission');
          return;
        }
        if (session.batchButton && allowed('read_occurrences')) nav.append(session.batchButton);
        if (allowed('read_operations')) nav.append(session.historyButton);
        if (allowed('read_operations') && Array.isArray(capabilities.fields_needs_review)) {
          nav.append(session.fieldButton);
        }
        if (batchId && allowed('read_occurrences')) await browse();
        else if (allowed('read_operations')) await history();
        else feedback.textContent = t('permission');
      } catch (error) {
        if (!current()) return;
        if (error.status === 404) feedback.textContent = t('unavailable');
        else showError(error);
      }
    }

    async function fieldReview() {
      const same = startView(session.fieldButton);
      feedback.textContent = T('正在加载…');
      try {
        capabilities = await get(apiRoot + '/capabilities');
        if (!same()) return;
        const flags = (capabilities.fields_needs_review || []).filter(item => !reportId || item.report_id === reportId);
        feedback.textContent = '';
        const heading = el('h3', {text: t('field_review'), tabindex: '-1'});
        body.append(heading);
        if (capabilities.fields_needs_review_truncated) body.append(note(t('field_review_limited')));
        if (!flags.length) body.append(note(t(capabilities.fields_needs_review_truncated ? 'no_visible_flags' : 'no_field_flags')));
        const labels = {
          item_type: '文献类型', title: '题名', authors: '作者', journal: '期刊',
          year: '年份', doi: 'DOI', abstract: '摘要', url: 'URL',
        };
        const list = el('ul', {class: 'correction-list'});
        for (const flag of flags) {
          const item = el('li', {},
            el('strong', {text: T(labels[flag.field] || flag.field)}),
            el('span', {text: namesByReport.get(flag.report_id) || flag.report_id}));
          const operationId = flag.flagged_by_operation_id;
          if (operationId) item.append(button(t('view_flag_correction'), async event => {
            const control = event.currentTarget;
            control.disabled = true;
            try {
              const result = await get(apiRoot + '/operations/' + enc(operationId));
              if (same()) history(result);
            } catch (error) { if (same()) showError(error); }
            finally { control.disabled = false; }
          }));
          list.append(item);
        }
        if (flags.length) body.append(list);
        heading.focus();
      } catch (error) { if (same()) showError(error); }
    }

    function sourceEditor(editor, same) {
      const source = el('select', {}, option('', t('source_choose')));
      editor.append(note(t('source_unrecorded_help')), field('set_report_source', source));
      get(task + '/sources').then(result => {
        if (!same()) return;
        for (const entry of result.sources || []) if (!entry.reserved) source.append(option(entry.id, entry.name));
      }).catch(error => { if (same()) showError(error); });
      return () => source.value ? {source_id: source.value} : null;
    }

    async function browseReport(receipt) {
      const same = startView();
      feedback.textContent = T('正在加载…');
      try {
        const [catalogue, fresh] = await Promise.all([
          get(task + '/report-evidence?catalogue=true&status_report_id=' + enc(reportId)),
          get(apiRoot + '/capabilities')]);
        if (!same()) return;
        capabilities = fresh;
        feedback.textContent = '';
        const report = catalogue.reports?.find(entry => entry.zotero_key === reportId);
        if (!report) {
          feedback.textContent = t('report_missing');
          return;
        }
        body.append(el('h3', {text: report.title || reportId}), pairs([
          ['set_retrieval', label(report.retrieval_state || 'unrecorded')],
          ['set_report_disposition', label(report.full_text_disposition || 'unrecorded')],
        ]), note(t('report_fact_note')));
        if (canSplit()) body.append(button(label('split_report'), () => splitReport(reportId, report.title || reportId)));
        if (receipt) {
          feedback.textContent = label('completed');
          body.append(note(receipt.operation_id));
          if (receipt.review_required) body.append(note(t('analysis_review_required')));
        }
        const reportScope = {report_id: reportId};
        const actions = el('div', {class: 'row'});
        // Recovered citations whose source was never recorded: correction entry that leaves an identity event.
        const unrecorded = (capabilities.source_unrecorded?.items || []).some(item => item.report_id === reportId);
        if (unrecorded && allowed('preview_set_report_source') && allowed('commit')) {
          actions.append(button(label('set_report_source'), () => command('set_report_source', reportScope,
            report.title || reportId, (editor, live) => sourceEditor(editor, live))));
        }
        if (!capabilities.can_write_task_facts) {
          feedback.textContent = t(errors[capabilities.task_fact_block] || 'permission');
          if (actions.childElementCount) body.append(actions);
          return;
        }
        actions.append(button(label('set_retrieval'), () => command('set_retrieval', reportScope,
          report.title || reportId, editor => retrievalEditor(editor, report, catalogue.status_details?.retrieval))));
        actions.append(button(label('set_report_disposition'), async () => {
          if (writeInProgress) return;
          for (const control of actions.querySelectorAll('button')) control.disabled = true;
          feedback.textContent = T('正在加载…');
          try {
            const [studies, reasons] = await Promise.allSettled([
              get(task + '/analysis/studies?scope=shared'),
              get(task + '/reason-library?stage=fulltext'),
            ]);
            if (!same()) return;
            command('set_report_disposition', reportScope, report.title || reportId, editor =>
              dispositionEditor(editor, report, catalogue.reports, studies.value?.studies, reasons.value?.entries,
                catalogue.status_details?.disposition));
          } finally {
            for (const control of actions.querySelectorAll('button')) control.disabled = false;
          }
        }));
        body.append(actions);
      } catch (error) {
        if (same()) showError(error);
      }
    }

    function field(name, control) {
      return el('label', {}, el('span', {text: label(name)}), control);
    }

    function retrievalEditor(editor, report, previous) {
      const status = el('select', {}, option('', t('choose_status')),
        ...['sought', 'retrieved', 'not_retrieved', 'awaiting_classification'].map(value => option(value)));
      status.value = report.retrieval_state || '';
      const attempt = el('input', {type: 'date', class: 'input'});
      const evidence = el('textarea', {class: 'ta', rows: '2', maxlength: '2000'});
      attempt.value = previous?.attempt_date || '';
      evidence.value = previous?.evidence || '';
      editor.append(field('set_retrieval', status), field('attempt_date', attempt), field('retrieval_evidence', evidence));
      return () => status.value ? {status: status.value, attempt_date: attempt.value || null, evidence: evidence.value.trim()} : null;
    }

    function dispositionEditor(editor, report, reports, studies, reasons, previous) {
      const statuses = ['included_report', 'companion_not_used', 'excluded_protocol', 'awaiting_classification'];
      const status = el('select', {}, option('', t('choose_status')), ...statuses.map(value => option(value)));
      status.value = report.full_text_disposition || '';
      const study = el('select', {}, option('', t('choose_study')));
      for (const entry of studies || []) study.append(option(entry.id, entry.label || entry.id));
      const primary = el('select', {});
      const reason = el('select', {}, option('', t('choose_reason')));
      for (const entry of reasons || []) reason.append(option(entry.id, entry.text));
      const savedReason = (reasons || []).find(entry => [entry.id, entry.text].includes(previous?.reason_code));
      reason.value = savedReason?.id || '';
      const notes = el('textarea', {class: 'ta', rows: '2', maxlength: '2000'});
      notes.value = previous?.note || '';
      const noteField = field('disposition_note', notes);
      const companionFields = el('div', {class: 'correction-editor'}, field('study', study),
        field('primary_report', primary), note(t(studies?.length ? 'companion_help' : 'no_studies')));
      const reasonField = field('protocol_reason', reason);
      if (!reasons?.length) reasonField.append(note(t('no_reasons')));

      function setReports() {
        primary.replaceChildren(option('', t('choose_primary')));
        if (!study.value) return;
        for (const entry of reports) {
          if (entry.zotero_key !== reportId && entry.study_ids?.includes(study.value)) {
            primary.append(option(entry.zotero_key, entry.title || entry.zotero_key));
          }
        }
      }

      function setStatus() {
        companionFields.hidden = status.value !== 'companion_not_used';
        reasonField.hidden = status.value !== 'excluded_protocol';
      }
      study.addEventListener('change', setReports);
      status.addEventListener('change', setStatus);
      study.value = previous?.study_id || '';
      setReports();
      primary.value = previous?.primary_report_id || '';
      setStatus();
      editor.append(field('set_report_disposition', status), companionFields, reasonField, noteField);

      return () => {
        const options = {status: status.value, note: notes.value.trim()};
        if (!options.status) return null;
        if (options.status === 'companion_not_used') {
          if (!study.value || !primary.value || !options.note) return null;
          options.study_id = study.value;
          options.primary_report_id = primary.value;
        }
        if (options.status === 'excluded_protocol') {
          if (!reason.value) return null;
          options.reason_code = reason.value;
        }
        return options;
      };
    }

    async function browse() {
      const same = startView(session.batchButton);
      feedback.textContent = T('正在加载…');
      const batchPath = task + '/import-batches/' + enc(batchId);
      try {
        const batch = await get(batchPath + '?limit=1');
        if (!same()) return;
        feedback.textContent = '';
        const target=initialFile;
        initialFile=null;
        const file=(batch.files||[]).find(entry=>entry.file_id===target?.id);
        if (target && !file) {
          feedback.textContent=t('list_changed');
          return;
        }
        if (target?.withdraw) {
          if (!allowed('preview_withdraw') || !allowed('commit') || capabilities.context_version == null) {
            feedback.textContent = t('permission');
            return;
          }
          command('withdraw',{file_ids:[file.file_id]},file.filename);
          return;
        }
        sourceList(batchPath, batch, same, file?.file_id);
      } catch (error) {
        if (same()) showError(error);
      }
    }

    function sourceList(path, batch, same, initialFileId) {
      const files = (batch.files || []).filter(file => file.file_id);
      const file = el('select', {'aria-label': t('file')}, option('', t('all_files')));
      for (const entry of files) file.append(option(entry.file_id, entry.filename));
      file.value = initialFileId || (files.length === 1 ? files[0].file_id : '');
      const search = el('input', {type: 'search', class: 'input', 'aria-label': t('search'), placeholder: t('search')});
      const filter = el('select', {'aria-label': t('status')}, option('', t('all_statuses')));
      for (const status of ['active', 'confirmed_duplicate', 'staged', 'awaiting_identity_review', 'withdrawn', 'purged']) {
        filter.append(option(status));
      }
      file.className = filter.className = 'input';
      const form = el('form', {class: 'correction-filters'}, file, filter, search,
        el('button', {type: 'submit', class: 'btn b-out', text: t('filter')}));
      const list = el('ul', {class: 'correction-list'});
      const status = el('p', {class: 'hint', role: 'status'});
      const actions = el('div', {class: 'row correction-actions'});
      const more = button(t('more'), () => fetchPage(cursor));
      more.hidden = true;
      const selected = new Map();
      const metadata = el('dl', {class: 'correction-metadata', id: 'correction-metadata'});
      metadata.hidden = true;
      const view = button(t('view_item'), () => {
        const [entry] = selected.values();
        if (!entry || selected.size !== 1) return;
        metadata.hidden = !metadata.hidden;
        view.setAttribute('aria-expanded', String(!metadata.hidden));
        if (metadata.hidden) return;
        const fields = [
          [T('题名'), entry.title], [T('作者'), entry.authors], [T('年份'), entry.year],
          [T('期刊'), entry.journal], [T('文献类型'), entry.item_type], ['DOI', entry.doi],
          ['URL', entry.url], [T('摘要'), entry.abstract], [t('file'), entry.filename],
          [t('status'), label(entry.disposition)],
        ];
        metadata.replaceChildren();
        for (const [name, value] of fields) {
          if (value == null || value === '') continue;
          metadata.append(el('dt', {text: name}), el('dd', {text: String(value), dir: 'auto', translate: 'no'}));
        }
        metadata.scrollTop = 0;
      });
      view.setAttribute('aria-controls', metadata.id);
      const remove = button(T('删除'), () => {
        if (selected.size && !remove.disabled) {
          command('withdraw', {occurrence_ids: [...selected.keys()]}, t('selected', selected.size));
        }
      });
      remove.classList.add('correction-delete');
      let params = {};
      let cursor;
      let version;
      let request = 0;
      let loading = false;
      let loaded = false;

      function showActions() {
        actions.replaceChildren();
        const writable = allowed('commit') && capabilities.context_version != null;
        status.textContent = selected.size ? t('selected', selected.size) : '';
        if (itemMode) {
          metadata.hidden = true;
          view.setAttribute('aria-expanded', 'false');
          view.disabled = !loaded || selected.size !== 1;
          remove.disabled = !loaded || !selected.size ||
            [...selected.values()].some(entry => ['withdrawn', 'purged'].includes(entry.disposition));
          actions.append(status, view);
          if (writable && allowed('preview_withdraw')) actions.append(remove);
          return;
        }
        if (loading || !loaded) return;
        function add(kind, scope, scopeLabel, actionLabel) {
          if (writable && allowed('preview_' + kind)) {
            actions.append(button(actionLabel || label(kind), () => command(kind, scope, scopeLabel)));
          }
        }
        const source = files.find(entry => entry.file_id === params.file_id);
        const filename = source?.filename;
        const scope = filename ? {file_ids: [params.file_id]} : {batch_id: batchId};
        if (!selected.size) {
          if (source?.identified_occurrences !== 0) {
            add('withdraw', scope, filename || t('whole_batch'), filename ? t('withdraw_file') : t('withdraw_batch'));
            add('replace', scope, filename || t('whole_batch'));
          }
          if (fromHistory && source?.withdrawn_occurrences > 0 && !source.identified_occurrences &&
              !source.disposition_counts?.purged) add('purge_withdrawn', scope, filename);
          if (fromHistory && source?.archive_state === 'available') add('purge_original', scope, filename);
        } else {
          const rowScope = {occurrence_ids: [...selected.keys()]};
          const rows = [...selected.values()];
          if (rows.some(row => ['withdrawn', 'purged'].includes(row.disposition))) {
            if (fromHistory && rows.every(row => row.disposition === 'withdrawn')) {
              add('purge_withdrawn', rowScope, t('selected', selected.size), t('purge_selected'));
            }
            return;
          }
          add('withdraw', rowScope, t('selected', selected.size), t('withdraw_selected'));
          add('replace', rowScope, t('selected', selected.size), t('replace_selected'));

          const id = rows[0].report_id;
          if (canSplit() && rows.every(row => window.RFReportSplit.eligible(row) && row.report_id === id)) {
            actions.append(button(label('split_report'), () => splitReport(id, rows[0].title || id, rows)));
          }
        }
      }

      async function fetchPage(after) {
        const id = ++request;
        loading = true;
        if (!after) {
          params = {file_id: file.value, q: search.value.trim(), disposition: filter.value};
          selected.clear();
          status.textContent = '';
          loaded = false;
          metadata.hidden = true;
          list.replaceChildren();
          list.scrollTop = 0;
          cursor = null;
        }
        feedback.textContent = T('正在加载…');
        if (itemMode && !after) showActions();
        else if (!itemMode) actions.replaceChildren();
        more.disabled = true;
        try {
          const response = await get(path + '/occurrences' + query({...params, include_metadata: itemMode, cursor: after, limit: 50}));
          if (!same() || id !== request) return;
          if (after && version !== response.context_version) {
            await fetchPage();
            if (same()) feedback.textContent = t('list_changed');
            return;
          }
          version = response.context_version;
          loaded = true;
          cursor = response.next_cursor;
          feedback.textContent = '';
          for (const entry of response.items || []) {
            const name = entry.title || entry.occurrence_id;
            if (entry.report_id && entry.title) namesByReport.set(entry.report_id, entry.title);
            const caption = el('span', {},
              el('strong', {text: name}),
              el('small', {text: [t('row', entry.row_index), label(entry.disposition),
                files.find(f => f.file_id === entry.file_id)?.filename, entry.doi].filter(Boolean).join(' · ')}));
            const row = el('li', {});
            if (itemMode || allowed('preview_withdraw') || allowed('preview_purge_withdrawn')) {
              const checkbox = el('input', {type: 'checkbox'});
              checkbox.addEventListener('change', () => {
                if (checkbox.checked && selected.size >= 1000) {
                  checkbox.checked = false;
                  feedback.textContent = t('selection_limit');
                  return;
                }
                if (checkbox.checked) selected.set(entry.occurrence_id, entry);
                else selected.delete(entry.occurrence_id);
                showActions();
              });
              row.append(el('label', {}, checkbox, caption));
            } else row.append(caption);
            list.append(row);
          }
          if (!list.children.length) list.append(el('li', {text: t('no_sources')}));
        } catch (error) {
          if (!same() || id !== request) return;
          if (after && code(error) === 'stale_cursor') {
            await fetchPage();
            if (same()) feedback.textContent = t('list_changed');
            return;
          }
          showError(error);
        } finally {
          if (same() && id === request) {
            loading = false;
            more.disabled = false;
            more.hidden = itemMode || !cursor;
            if (!itemMode || !after) showActions();
          }
        }
      }
      form.addEventListener('submit', event => { event.preventDefault(); fetchPage(); });
      file.addEventListener('change', () => fetchPage());
      filter.addEventListener('change', () => fetchPage());
      if (itemMode) {
        list.classList.add('correction-items');
        list.addEventListener('scroll', () => {
          if (cursor && !loading && list.scrollTop + list.clientHeight >= list.scrollHeight - 100) fetchPage(cursor);
        });
        body.append(form, actions, metadata, list);
      } else body.append(form, status, actions, list, more);
      fetchPage();
    }

    const pairs = entries => el('dl', {class: 'correction-facts'}, ...entries.flatMap(([key, value]) =>
      [el('dt', {text: label(key)}), el('dd', {text: String(value)})]));
    function effects(items, impactEditor, onChange) {
      return items.map(item => {
        const screening = item.object_kind === 'decision' || item.object_kind === 'fulltext_decision';
        const decisions = {include: '纳入', exclude: '排除', maybe: '暂不确定'};
        const caption = screening && decisions[item.label] ? T(decisions[item.label])
          : item.label ? knownLabel(item.label) : '';
        const row = el('li', {},
          el('strong', {text: label(item.effect)}),
          el('span', {text: [label(item.object_kind), caption || item.object_id].filter(Boolean).join(' · ')}));
        const controls = impactEditor?.(item, onChange);
        if (controls) row.append(controls);
        return row;
      });
    }

    function command(kind, scope, scopeLabel, reportEditor) {
      const splitting = kind === 'split_report';
      const canWrite = reportEditor && !splitting && kind !== 'set_report_source' ? capabilities.can_write_task_facts :
        allowed('preview_' + kind) && allowed('commit');
      if (!canWrite || capabilities.context_version == null) return;
      const same = startView();
      const destructive = purgeKinds.has(kind);
      const removesSources = kind === 'withdraw' || kind === 'replace';
      const reason = el('textarea', {class: 'ta', rows: '2', maxlength: '2000'});
      const editor = el('div', {class: 'correction-editor'});
      const resolutions = new Map();
      let preview;
      let idempotencyKey;
      let uncertain = false;
      let busy = false;
      const outcome = el('div', {class: 'correction-outcome'});
      const count = el('select', {}, option('', t('select_count')),
        ...countDispositions.map(value => option(value)));
      const acknowledgement = el('input', {type: 'checkbox'});
      const includeAttachments = el('input', {type: 'checkbox'});
      const replacement = el('select', {}, option('', t('select_replacement')));
      const replacementStatus = note('');
      let replacementOffset = 0;
      const loadReplacements = button(t('more'), fetchReplacementBatches);
      if (kind === 'replace') {
        editor.append(el('label', {}, el('span', {text: t('replacement_batch')}), replacement),
          replacementStatus, loadReplacements);
        fetchReplacementBatches();
      }
      const withdrawing = kind === 'withdraw';
      const step = el('h3', {tabindex: '-1', text: t('withdraw_reason')});
      if (withdrawing) {
        dialog.classList.add('is-withdrawing');
        heading.textContent = t(scope.occurrence_ids ? 'withdraw_selected' : 'withdraw');
        nav.hidden = true;
        const choices = el('fieldset', {class: 'withdraw-reasons'},
          el('legend', {text: t('withdraw_count_help')}));
        for (const value of countDispositions) {
          const choice = button(label(value), () => {
            if (busy || uncertain) return;
            count.value = value;
            refreshPreview();
          });
          choice.className = 'withdraw-choice';
          choices.append(choice);
        }
        editor.append(step, choices, field('withdraw_note', reason));
      } else if (removesSources) {
        count.className = 'input';
        editor.append(field('prisma_count', count));
      }
      const extension = reportEditor?.(editor, same, setBusy);
      if (!extension && !withdrawing) editor.append(field(destructive ? 'withdraw_note' : 'reason', reason));
      if (kind === 'purge_withdrawn') editor.append(el('label', {class: 'correction-check'},
        includeAttachments, el('span', {text: t('include_attachments')})));
      if (destructive) editor.append(el('label', {class: 'correction-check'},
        acknowledgement, el('span', {text: t('irreversible')})));
      const previewButton = button(t('preview'), refreshPreview, true);
      const purgeConfirm = button(t('confirm_purge'), event => commit(event.currentTarget));
      purgeConfirm.className = 'btn b-exc';
      purgeConfirm.disabled = true;
      const back = button(t('withdraw_back'), () => {
        if (busy || uncertain) return;
        resetOutcome();
        step.focus();
      });
      if (withdrawing) {
        body.append(el('strong', {class: 'withdraw-target', text: scopeLabel}), editor, outcome);
        step.focus();
      } else {
        if (destructive) {
          nav.hidden = true;
          heading.textContent = label(kind);
        } else body.append(el('h3', {text: label(kind)}));
        body.append(note(scopeLabel), editor);
        if (destructive) body.append(outcome, purgeConfirm);
        else body.append(previewButton, outcome);
      }

      function setBusy(value) {
        busy = writeInProgress = value;
        close.disabled = value;
        for (const control of nav.querySelectorAll('button')) control.disabled = value;
        for (const region of [editor, outcome]) {
          for (const control of region.querySelectorAll('input, select, textarea')) control.disabled = value || uncertain;
        }
        previewButton.disabled = value || uncertain;
        if (destructive) purgeConfirm.disabled = value || !acknowledgement.checked ||
          !preview?.can_commit || !preview.preview_id || !preview.context_version || !idempotencyKey;
        if (withdrawing) {
          back.disabled = value || uncertain;
          for (const btn of editor.querySelectorAll('button')) btn.disabled = value || uncertain;
        }
      }

      function resetOutcome() {
        preview = null;
        idempotencyKey = null;
        feedback.textContent = '';
        purgeConfirm.disabled = true;
        outcome.replaceChildren();
        editor.hidden = false;
      }
      editor.addEventListener('input', event => {
        resetOutcome();
        if (!destructive) return;
        if (event.target !== acknowledgement) acknowledgement.checked = false;
        else if (acknowledgement.checked) refreshPreview();
      });

      async function fetchReplacementBatches() {
        if (busy) return;
        loadReplacements.disabled = true;
        replacementStatus.textContent = T('正在加载…');
        try {
          const result = await get(task + '/import-batches?limit=100&offset=' + replacementOffset);
          if (!same()) return;
          for (const entry of result.batches || []) {
            if (!entry.hold_for_replacement || entry.batch_id === batchId || entry.status !== 'held') continue;
            const date = new Date(entry.created_at);
            const names = (entry.files || []).map(file => file.filename).filter(Boolean).join(', ');
            replacement.append(option(entry.batch_id, [names || entry.batch_id,
              Number.isNaN(date.getTime()) ? '' : (typeof formatTaskDate==='function'?formatTaskDate(date,true):date.toLocaleString(RFLang.get()))].filter(Boolean).join(' · ')));
          }
          replacementOffset = result.next_offset;
          loadReplacements.hidden = replacementOffset == null;
          replacementStatus.textContent = replacement.options.length > 1 ? '' : t('no_replacements');
        } catch (error) {
          if (same()) showError(error);
        } finally {
          loadReplacements.disabled = false;
        }
      }

      async function refreshPreview() {
        if (busy || uncertain) return;
        const disposition = count.value;
        if (destructive && !acknowledgement.checked) {
          feedback.textContent = t('ack_required');
          acknowledgement.focus();
          return;
        }
        if (kind === 'replace' && !replacement.value) {
          feedback.textContent = t('select_replacement');
          replacement.focus();
          return;
        }
        const draft = extension?.read ? extension.read() : {options: extension ? extension() : {}};
        const options = draft?.options;
        if (!options) {
          feedback.textContent = splitting ? T('report_split.no_selection') : t('complete_report_options');
          return;
        }
        resetOutcome();
        setBusy(true);
        if (withdrawing || destructive) feedback.textContent = T('正在加载…');
        if (destructive) options.acknowledged = true;
        if (kind === 'purge_withdrawn' && includeAttachments.checked) options.include_unreferenced_attachments = true;
        if (kind === 'replace') options.replacement_batch_id = replacement.value;
        if (removesSources && disposition) options.count_disposition = disposition;
        if (removesSources && resolutions.size) options.report_resolutions = [...resolutions.values()];
        try {
          const response = await get(apiRoot + '/preview', {method: 'POST', body: {
            kind, scope: draft.scope || scope,
            reason: {code: disposition, note: draft.note || reason.value.trim()}, options,
          }});
          if (!same()) return;
          feedback.textContent = '';
          preview = response;
          idempotencyKey = crypto.randomUUID();
          renderPreview(response, disposition);
        } catch (error) {
          if (same()) {
            if (destructive) acknowledgement.checked = false;
            showError(error);
          }
        } finally {
          if (same()) setBusy(false);
        }
      }

      function renderPreview(response, disposition) {
        let confirm;
        const requirePreview = () => {
          preview = null;
          idempotencyKey = null;
          if (confirm) confirm.disabled = true;
        };
        const resultHeading = el(withdrawing ? 'h3' : 'h4', {
          text: t(withdrawing ? 'withdraw_review' : destructive ? 'cleanup_targets' : 'preview'), tabindex: '-1',
        });
        outcome.append(resultHeading);
        if (withdrawing) {
          editor.hidden = true;
          outcome.append(note(label(disposition)));
          if (reason.value.trim()) outcome.append(note(reason.value.trim()));
        }
        outcome.append(pairs(Object.entries(response.counts || {}).filter(([key, value]) =>
          value !== 0 || (withdrawing && ['reports_archived', 'reports_retained'].includes(key)))));
        const metricChanges = response.metric_changes;
        if (!destructive || metricChanges?.length) outcome.append(el('h4', {text: t('prisma_count')}));
        if (metricChanges?.length) {
          const cellText = window.RFPrismaSnapshots?.cellText || label;
          const countText = value => value == null ? T('计数待确认') : String(value);
          outcome.append(el('ul', {class: 'correction-list'}, ...metricChanges.map(item =>
            el('li', {text: [cellText(item.cell_id),
              countText(item.before) + ' → ' + countText(item.after)].join(' · ')}))));
        } else if (!destructive) outcome.append(note(t(metricChanges != null ? 'metrics_unchanged' :
          splitting ? 'split_prisma_recalculate' : 'metrics_unavailable')));

        const reportLabels = new Map((response.effects || []).filter(item => item.object_kind === 'report' && item.label)
          .map(item => [item.object_id, item.label]));
        const purgeWarnings = new Set();
        for (const issue of response.issues || []) {
          if (destructive && issue.code === 'purge_blocked' && issue.params?.reason) {
            const reason = issue.params.reason;
            if (!purgeWarnings.has(reason)) outcome.append(note(label(reason)));
            purgeWarnings.add(reason);
            continue;
          }
          const target = issue.params?.report_id;
          const issueText = el('p', {text: label(issue.code,
            ...(issue.params?.in_use == null ? [] : [issue.params.in_use]))});
          outcome.append(issueText);
          if (removesSources && ['report_resolution_required', 'basis_required'].includes(issue.code) && target) {
            const choice = el('select', {}, option('', t('select_report_action')),
              option('retain_active'), option('archive_with_history'));
            const basis = el('input', {type: 'text', class: 'input', maxlength: '1000', 'aria-label': t('basis')});
            const basisLabel = el('label', {}, el('span', {text: t('basis')}), basis);
            choice.value = resolutions.get(target)?.action || '';
            basis.value = resolutions.get(target)?.basis || '';
            const update = () => {
              basisLabel.hidden = choice.value !== 'retain_active';
              if (choice.value) resolutions.set(target, {report_id: target, action: choice.value, basis: basis.value.trim()});
              else resolutions.delete(target);
            };
            choice.addEventListener('change', update);
            basis.addEventListener('input', update);
            update();
            outcome.append(el('div', {class: 'correction-editor'},
              el('label', {}, el('span', {text: reportLabels.get(target) || namesByReport.get(target) || target}), choice), basisLabel));
          }
        }

        if (response.effects?.length) {
          const seenEffects = new Set();
          const renderEffects = items => {
            const distinct = taskFact ? items.filter(item => {
              const key = JSON.stringify([item.object_kind, item.object_id, item.effect, item.label]);
              if (seenEffects.has(key)) return false;
              seenEffects.add(key);
              return true;
            }) : items;
            return effects(distinct, extension?.impact, requirePreview);
          };
          const rows = el('ul', {class: 'correction-list'}, ...renderEffects(response.effects));
          const detailCount = taskFact && !response.details_next_cursor && !response.details_truncated ?
            rows.childElementCount : response.details_total;
          const details = el('details', {}, el('summary', {text: t('details', detailCount)}));
          if (splitting || taskFact && !response.can_commit) details.open = true;
          details.append(rows);
          if (response.details_truncated) details.append(note(t('details_truncated')));
          let cursor = response.details_next_cursor;
          if (cursor && allowed('read_preview_details')) {
            const next = button(t('more'), async () => {
              next.disabled = true;
              try {
                const page = await get(apiRoot + '/preview/' + enc(response.preview_id) + '/details' + query({cursor}));
                if (!same() || !outcome.contains(rows)) return;
                rows.append(...renderEffects(page.items || []));
                cursor = page.next_cursor;
                next.hidden = !cursor;
              } catch (error) {
                if (same() && outcome.contains(rows)) showError(error);
              } finally { next.disabled = false; }
            });
            details.append(next);
          }
          outcome.append(details);
        }
        if (response.can_commit && response.preview_id && response.context_version) {
          confirm = destructive ? purgeConfirm : button(t(withdrawing ? 'withdraw_confirm' : 'confirm'),
            event => commit(event.currentTarget), true);
          if (withdrawing) {
            confirm.classList.replace('b-inc', 'b-exc');
            outcome.append(note(t('withdraw_preview_hint')), el('div', {class: 'withdraw-footer'}, back, confirm));
          } else if (!destructive) outcome.append(confirm);
        } else {
          if ((!withdrawing && !destructive) || !response.issues?.length) outcome.append(note(t('blocked')));
          if (withdrawing) {
            const footer = el('div', {class: 'withdraw-footer'}, back);
            if (response.issues?.some(issue => issue.code === 'scope_requires_split')) {
              footer.append(button(t('sources'), () => {
                initialFile = scope.file_ids ? {id: scope.file_ids[0]} : null;
                browse();
              }));
            }
            else if (outcome.querySelector('select')) footer.append(button(t('withdraw_recheck'), refreshPreview, true));
            outcome.append(footer);
          }
        }
        resultHeading.focus();
      }

      async function commit(control) {
        if (busy || !preview?.can_commit || !idempotencyKey) return;
        feedback.textContent = '';
        control.disabled = true;
        setBusy(true);
        try {
          const receipt = await get(apiRoot + '/commit', {
            method: 'POST', idempotencyKey,
            body: {preview_id: preview.preview_id, context_version: preview.context_version},
          });
          if (!same()) return;
          uncertain = false;
          setBusy(false);
          publish(receipt);
          if (taskFact) {
            startView();
            feedback.textContent = label('completed');
            body.append(note(receipt.operation_id), pairs(Object.entries(receipt.counts || {})));
            if (receipt.review_required) body.append(note(t('analysis_review_required')));
          } else if (splitting) history(receipt);
          else if (reportId) await browseReport(receipt);
          else history(receipt);
        } catch (error) {
          if (!same()) return;
          if (error.status === 0 || error.status >= 500) {
            uncertain = true;
            feedback.textContent = t('retry_same');
          } else {
            resetOutcome();
            if (destructive) acknowledgement.checked = false;
            showError(error);
          }
        } finally {
          if (same()) { control.disabled = false; setBusy(false); }
        }
      }
    }

    function publish(receipt) {
      document.dispatchEvent(new CustomEvent('reviewflow:correction-committed', {detail: receipt}));
      if (receipt.invalidate?.includes('imports')) {
        document.dispatchEvent(new CustomEvent('reviewflow:import-completed'));
        refreshProgress();
      }
    }

    function history(latest) {
      const same = startView(session.historyButton);
      const list = el('div', {class: 'correction-history'});
      const detail = el('div', {class: 'correction-outcome'});
      let cursor;
      const more = button(t('more'), () => fetchPage(cursor));
      more.hidden = true;
      const directReceipt = selectedFile && latest?.kind === 'withdraw';
      if (directReceipt) {
        nav.hidden = true;
        heading.textContent = t(itemMode ? 'withdraw_selected' : 'withdraw');
        body.append(detail);
      } else body.append(el('h3', {text: t('history')}), detail, list, more);

      function showReceipt(receipt) {
        if (writeInProgress) return;
        const date = new Date(receipt.created_at);
        const title = el('h4', {text: label(receipt.kind) + ' · ' + label(receipt.status), tabindex: '-1'});
        if (directReceipt) title.textContent = label(receipt.status);
        detail.replaceChildren(title);
        if (!Number.isNaN(date.getTime())) detail.append(note((typeof formatTaskDate==='function'?formatTaskDate(date,true):date.toLocaleString(RFLang.get()))));
        if (receipt.operation_id && !directReceipt) detail.append(note(receipt.operation_id));
        const counts = Object.entries(receipt.counts || {});
        if (receipt.kind === 'withdraw') {
          const main = new Set(['files', 'occurrences', 'reports_archived', 'reports_retained', 'active_queue_removed']);
          detail.append(pairs(counts.filter(([key]) => main.has(key))));
          const other = counts.filter(([key]) => !main.has(key));
          if (other.length || directReceipt) detail.append(el('details', {},
            el('summary', {text: t('details', other.length)}), pairs(other),
            directReceipt ? note(receipt.operation_id) : ''));
        } else detail.append(pairs(receipt.kind === 'split_report' ? counts.filter(([, value]) => value) : counts));
        if (receipt.fields && (!directReceipt || Object.values(receipt.fields).some(Boolean))) {
          detail.append(el('h4', {text: t('fields')}),
            pairs(Object.entries(receipt.fields).map(([key, value]) => ['fields_' + key, value])));
        }
        if (!directReceipt && receipt.fields?.needs_review) detail.append(button(t('field_review'), () => fieldReview()));
        if (receipt.field_changes?.length) {
          const changes = el('details', {}, el('summary', {text: t('details', receipt.field_changes.length)}));
          const value = entry => {
            if (entry == null || entry === '') return '—';
            return typeof entry === 'object' ? JSON.stringify(entry) : String(entry);
          };
          changes.append(el('ul', {class: 'correction-list'}, ...receipt.field_changes.map(item => el('li', {},
            el('strong', {text: [namesByReport.get(item.report_id) || item.report_id, label(item.field)].join(' · ')}),
            el('span', {text: value(item.before) + ' → ' + value(item.after)})))));
          if (receipt.field_changes_truncated) changes.append(note(t('details_truncated')));
          detail.append(changes);
        }
        if (receipt.cleanup_targets?.length) {
          detail.append(el('h4', {text: t('cleanup_targets')}),
            el('ul', {class: 'correction-list'}, ...receipt.cleanup_targets.map(target => el('li', {text: target}))));
        }
        const actions = el('div', {class: 'row'});
        if (receipt.kind === 'split_report') {
          for (const id of receipt.created_report_ids || []) {
            actions.append(button(t('open_split_report'), () => {
              reportId = id;
              nav.replaceChildren(button(t('report_status'), () => browseReport()),
                session.historyButton);
              browseReport();
            }));
          }
        }
        if (fromHistory && receipt.restore_available && allowed('preview_restore') && allowed('commit')) {
          actions.append(button(t('restore'), () => command('restore', {operation_id: receipt.operation_id},
            label(receipt.kind) + ' · ' + receipt.operation_id)));
        }
        // Restorability is derived when the list is read; say why it no longer holds.
        if (['withdraw', 'replace', 'split_report'].includes(receipt.kind)) {
          for (const conflict of receipt.restore_conflicts || []) detail.append(note(t('restore_unavailable_' + conflict.code)));
        }
        if (fromHistory && ['cleanup_failed', 'cleanup_pending'].includes(receipt.status) && allowed('retry_cleanup')) {
          actions.append(button(t('retry_cleanup'), async event => {
            if (writeInProgress) return;
            const control = event.currentTarget;
            writeInProgress = close.disabled = control.disabled = true;
            for (const entry of nav.querySelectorAll('button')) entry.disabled = true;
            try {
              const result = await get(apiRoot + '/operations/' + enc(receipt.operation_id) + '/retry-cleanup', {method: 'POST'});
              if (same()) { publish(result); history(result); }
            } catch (error) {
              if (same()) showError(error);
            } finally {
              if (current()) {
                writeInProgress = close.disabled = control.disabled = false;
                for (const entry of nav.querySelectorAll('button')) entry.disabled = false;
              }
            }
          }));
        }
        detail.append(actions);
        title.focus();
      }

      async function fetchPage(after) {
        feedback.textContent = T('正在加载…');
        more.disabled = true;
        try {
          const page = await get(apiRoot + '/operations' + query({batch_id: batchId, cursor: after, limit: 30}));
          if (!same()) return;
          cursor = page.next_cursor;
          feedback.textContent = '';
          if (!page.items?.length && !after) list.append(note(t('no_operations')));
          for (const receipt of page.items || []) {
            const date = new Date(receipt.created_at);
            const when = Number.isNaN(date.getTime()) ? '' : (typeof formatTaskDate==='function'?formatTaskDate(date,true):date.toLocaleString(RFLang.get()));
            list.append(button([label(receipt.kind), label(receipt.status), when].filter(Boolean).join(' · '), () => showReceipt(receipt)));
          }
        } catch (error) {
          if (same()) showError(error);
        } finally {
          if (same()) { more.hidden = !cursor; more.disabled = false; }
        }
      }
      if (latest) showReceipt(latest);
      if (!directReceipt) fetchPage();
    }

    dialog.addEventListener('cancel', event => {
      event.preventDefault();
      if (!writeInProgress) session.close();
    });
    load();
  }

  document.addEventListener('reviewflow:task-context-changed', () => active?.close());
  window.RFImportCorrections = {
    open,
    openFile: (batchId,fileId,trigger,withdraw=false) => open(batchId,trigger,null,null,{id:fileId,withdraw}),
    openReport: (reportId, trigger) => open(null, trigger, reportId),
    openTaskFact: (taskFact, trigger) => open(null, trigger, null, taskFact),
  };
})();
