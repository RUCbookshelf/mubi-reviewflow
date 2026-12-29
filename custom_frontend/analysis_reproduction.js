/* Read a reproducibility bundle for the saved run shown in the analysis workspace. */
(() => {
  'use strict';
  const trigger = document.getElementById('anReproduction');
  const historyTrigger = document.getElementById('anRunHistory');
  const key = name => 'analysis.reproduction.' + name;
  const label = name => T(key(name));
  const support = new Set(['reproducible_pilot', 'r_starter', 'data_only', 'unavailable']);
  const models = {fixed:'固定效应', random:'随机效应 · DL', random_pm:'随机效应 · PM', random_reml:'随机效应 · REML'};
  const intervals = {normal:'正态 / Wald · 95%', hksj:'修正 HKSJ · 95%（随机效应）'};
  const reviewReasons = new Map([
    ['retrieval_changed', 'set_retrieval'], ['disposition_changed', 'set_report_disposition'],
    ['study_graph_changed', 'edit_study_links'], ['edit_study_links', 'edit_study_links'],
    ['merge_studies', 'merge_studies'], ['split_study', 'split_study'],
    ['withdraw_changed', 'withdraw_selected'], ['replace_changed', 'replace'],
    ['restore_changed', 'restore'], ['report_changed', 'split_report'],
  ]);
  const scope = () => JSON.stringify([S.task?.task_id, S.user?.id, S.user?.username, AUTH_TOKEN]);
  let panel;
  let startingSave = false;

  function button(text, action, primary = false) {
    const node = el('button', {type:'button', class:'btn ' + (primary ? 'b-go' : 'b-out'), text});
    node.addEventListener('click', action);
    return node;
  }

  function updateTrigger() {
    trigger.textContent = label('open');
    trigger.disabled = !anLastForestResult;
    historyTrigger.textContent = label('history');
  }

  function closePanel() {
    panel?.close();
  }

  function facts(rows) {
    const list = el('dl', {class:'analysis-r-facts'});
    for (const [title, value] of rows) {
      if (value == null || value === '') continue;
      list.append(el('dt', {text:title}), el('dd', {text:String(value), translate:'no'}));
    }
    return list;
  }

  function dateLabel(value) {
    const date = new Date(value || NaN);
    return Number.isNaN(date.getTime()) ? null : (typeof formatTaskDate==='function'?formatTaskDate(value,true):date.toLocaleString(RFLang.get()));
  }

  function modelLabel(analysis) {
    if (analysis.model_scope === 'fixed_gls_with_supplied_total_covariance') return label('gls');
    if (analysis.model_scope === 'three_level_random_intercept_meta_regression') return label('multilevel');
    if (analysis.analysis_type === 'rob_v2_exclusion_sensitivity') return label('rob_sensitivity');
    return analysis.model ? T(models[analysis.model] || analysis.model) : null;
  }

  function reviewState(run) {
    if (run.review_status_unknown || run.review_status === 'unknown') return 'review_unknown';
    if (run.review_status === 'requires_review') return 'requires_review';
    return run.review_status === 'current' && !run.input_pending_review ? null : 'review_unknown';
  }

  function reviewForm(preview, reviewPath, isCurrent, refresh) {
    const form = el('form', {class:'analysis-r-review'});
    const note = el('textarea', {rows:'2', maxlength:'2000'});
    const confirm = el('button', {type:'submit', class:'btn b-out', text:label('review_confirm')});
    const status = el('p', {role:'status', 'aria-live':'polite', class:'hint'});
    let attempt;
    form.append(el('p', {class:'hint', text:label('review_explanation')}),
      el('label', {}, label('review_note'), note), confirm, status);
    form.addEventListener('submit', async event => {
      event.preventDefault();
      if (!isCurrent() || confirm.disabled) return;
      const detail = note.value.trim();
      if (attempt?.detail !== detail) attempt = {detail, key:crypto.randomUUID()};
      confirm.disabled = note.disabled = true;
      status.textContent = '';
      try {
        const receipt = await api(reviewPath, {method:'POST', idempotencyKey:attempt.key,
          body:{verdict:'still_valid', note:detail, expected_marked_at:preview.review_marked_at}});
        if (!isCurrent()) return;
        if (receipt.run_id !== preview.run_id || receipt.review_status !== 'current') {
          throw new Error(label('review_failed'));
        }
        await refresh('review_saved');
      } catch (error) {
        if (!isCurrent()) return;
        if ((error.errorCode || error.code) === 'stale_preview') {
          await refresh('review_stale');
          return;
        }
        status.textContent = label(error.status === 403 ? 'review_forbidden' : 'review_failed');
        confirm.disabled = note.disabled = false;
      }
    });
    return form;
  }

  function showPreview(content, preview, path, isCurrent, reviewPath, refresh, feedback) {
    const analysis = preview.analysis || {};
    const verification = preview.verification || {};
    const tier = support.has(preview.support_level) ? preview.support_level : 'unavailable';
    const status = el('p', {class:'hint', role:'status', 'aria-live':'polite',
      text:feedback ? label(feedback) : ''});
    const observed = verification.environment;
    const scheme = el('p', {class:'hint', text:label(tier)});
    content.replaceChildren(status, scheme, facts([
      [label('run'), preview.run_id],
      [label('saved_at'), dateLabel(preview.created_at)],
      [T('比较组'), analysis.comparison],
      [T('结局'), analysis.outcome],
      [T('时间点'), analysis.timepoint],
      [T('效应指标'), analysis.measure],
      [T('合并模型'), modelLabel(analysis)],
      [T('置信区间方法'), analysis.ci_method && T(intervals[analysis.ci_method] || analysis.ci_method)],
      [label('studies'), analysis.n_studies],
      [label('effects'), analysis.n_effects],
      [label('software'), preview.software_version],
      [label('verified_environment'), verification.status === 'verified' && observed
        ? [observed.r, observed.metafor && 'metafor ' + observed.metafor].filter(Boolean).join(' · ') : null],
    ]));
    const warning = reviewState(preview);
    if (warning) {
      content.append(el('p', {class:'hint', text:label(warning)}));
      if (warning === 'requires_review') {
        const reason = reviewReasons.get(preview.review_reason);
        content.append(facts([
          [label('review_marked'), dateLabel(preview.review_marked_at)],
          [label('review_reason'), reason ? T('import_correction.' + reason) : preview.review_reason],
        ]));
        if (preview.review_marked_at) {
          content.append(reviewForm(preview, reviewPath, isCurrent, refresh));
        }
      }
    }
    const reasons = [...new Set([
      ...(preview.limitations || []), ...(preview.support_reasons || []), ...(verification.unreproducible_reasons || []),
    ])].filter(reason => typeof reason === 'string' && reason.trim());
    if (reasons.length) {
      const details = el('details', {}, el('summary', {text:label('limitations')}));
      // Localize only server-generated limitations. Keep the script and file names verbatim.
      const limitations = new Set(preview.limitations || []);
      const description = reason => {
        if (!limitations.has(reason)) return reason;
        const shape = /^No independent R comparison record exists for this exact profile shape \(zero-cell correction: ([^,]+), SMD J: ([^)]+)\); this is an R starting point, not a reproduced result\.$/.exec(reason);
        return shape ? T(key('limit_no_profile'), {zero:shape[1], smd:shape[2]}) : T(reason);
      };
      details.append(el('ul', {}, ...reasons.map(reason => el('li', {text:description(reason), translate:'no'}))));
      content.append(details);
    }
    const actions = el('div', {class:'row'});
    if (typeof preview.script === 'string' && preview.script) {
      content.append(el('p', {class:'hint', text:label('run_in_r')}),
        el('pre', {class:'analysis-r-code', tabindex:'0', 'aria-label':label('script'), translate:'no', text:preview.script}));
      actions.append(button(label('copy'), async () => {
        if (!isCurrent()) return;
        try {
          await navigator.clipboard.writeText(preview.script);
          if (isCurrent()) status.textContent = label('copied');
        } catch (_) {
          if (isCurrent()) status.textContent = label('copy_failed');
        }
      }));
    }
    if (preview.can_download === true) {
      actions.append(button(label('download'), event => {
        if (isCurrent()) download(path + '/bundle?language=r', 'reviewflow-r-reproduction.zip', event.currentTarget, isCurrent);
      }, true));
    }
    if (actions.childElementCount) content.append(actions);
    if (Array.isArray(preview.files) && preview.files.length) {
      const details = el('details', {}, el('summary', {text:label('inputs')}));
      details.append(el('ul', {}, ...preview.files.map(file => el('li', {translate:'no', text:file.path}))));
      content.append(details);
    }
  }

  function open(origin, browseHistory = false, savedRunId = null) {
    if (!S.task || (!browseHistory && !savedRunId && !anLastForestResult) || panel?.open) return;
    const requestedScope = scope();
    const base = taskApi();
    const dialog = el('dialog', {class:'analysis-r-dialog', 'aria-labelledby':'analysis-r-title'});
    const body = el('div', {class:'analysis-r-content'});
    const title = el('h2', {id:'analysis-r-title', tabindex:'-1', text:label(browseHistory ? 'history' : 'open')});
    const description = el('p', {class:'hint', text:label('pilot')});
    description.hidden = browseHistory;
    const returnToHistory = button(label('history'), () => void loadHistory());
    returnToHistory.hidden = true;
    const close = button(T('Close'), () => dialog.close());
    dialog.append(title, description, body, el('div', {class:'row'}, returnToHistory, close));
    panel = dialog;
    document.body.append(dialog);
    dialog.addEventListener('close', () => {
      if (panel === dialog) panel = null;
      dialog.remove();
      if (scope() === requestedScope && !origin.disabled) origin.focus({preventScroll:true});
    }, {once:true});
    dialog.showModal();
    title.focus({preventScroll:true});

    const stillOpen = () => dialog.open && scope() === requestedScope;
    let requestId = 0;
    async function loadHistory(before) {
      if (!stillOpen()) return;
      const request = ++requestId;
      const path = base + '/analysis/runs';
      title.textContent = label('history');
      description.hidden = returnToHistory.hidden = true;
      body.replaceChildren(el('p', {role:'status', text:label('history_loading')}));
      title.focus({preventScroll:true});
      try {
        const page = await api(before == null ? path : path + '?before=' + encodeURIComponent(before));
        if (!stillOpen() || request !== requestId) return;
        body.replaceChildren();
        const runs = el('ul', {class:'analysis-r-history'});
        for (const run of page.runs) {
          const analysis = run.analysis || {};
          const heading = [analysis.comparison, analysis.outcome, analysis.timepoint].filter(Boolean).join(' · ');
          const summary = [dateLabel(run.created_at), modelLabel(analysis)].filter(Boolean).join(' · ');
          const state = reviewState(run);
          const name = heading || summary || run.run_id;
          runs.append(el('li', {},
            el('strong', {text:name, translate:'no'}),
            summary && summary !== name ? el('span', {class:'hint', text:summary}) : null,
            state ? el('span', {class:'hint', text:label(state)}) : null,
            button(label('history_open'), () => void load(run.run_id, null, true))));
        }
        body.append(page.runs.length ? runs : el('p', {text:label('history_empty')}));
        const navigation = el('div', {class:'row'});
        if (before != null) navigation.append(button(label('history_latest'), () => void loadHistory()));
        if (page.next_before != null) {
          navigation.append(button(label('history_older'), () => void loadHistory(page.next_before)));
        }
        if (navigation.childElementCount) body.append(navigation);
      } catch (_) {
        if (stillOpen() && request === requestId) {
          body.replaceChildren(el('p', {role:'alert', text:label('history_failed')}),
            button(T('Retry'), () => loadHistory(before)));
        }
      }
    }

    async function load(runId, feedback = null, historical = false) {
      if (!stillOpen()) return;
      const request = ++requestId;
      const version = anSynthesisGeneration;
      const current = () => stillOpen() && request === requestId &&
        (historical || (version === anSynthesisGeneration && anLastForestResult?.run_id === runId));
      const runPath = '/runs/' + encodeURIComponent(runId);
      const path = base + '/analysis' + runPath + '/reproduction';
      title.textContent = label('open');
      description.hidden = false;
      returnToHistory.hidden = !historical;
      body.replaceChildren(el('p', {role:'status', text:label('loading')}));
      title.focus({preventScroll:true});
      try {
        const preview = await api(path + '?language=r');
        if (!current()) return;
        if (preview.run_id !== runId) throw new Error(label('unavailable'));
        showPreview(body, preview, path, current, base + '/review-corrections' + runPath + '/review',
          message => load(runId, message, historical), feedback);
      } catch (error) {
        if (current()) {
          const fallback = error.status === 403 ? 'forbidden' : error.status === 404 ? 'unavailable' : 'load_failed';
          body.replaceChildren(el('p', {role:'alert', text:label(fallback)}),
            button(T('Retry'), () => load(runId, feedback, historical)));
        }
      }
    }

    if (savedRunId) {
      void load(savedRunId, null, true);
      return;
    }
    if (browseHistory) {
      void loadHistory();
      return;
    }
    const runId = anLastForestResult.run_id;
    if (runId) {
      void load(runId);
      return;
    }
    const generation = anSynthesisGeneration;
    const save = button(label('save'), async () => {
      if (!stillOpen() || generation !== anSynthesisGeneration) return;
      save.disabled = true;
      body.replaceChildren(el('p', {role:'status', text:label('saving')}));
      startingSave = true;
      const request = anRunSynthesis(true);
      startingSave = false;
      const result = await request;
      if (!stillOpen()) return;
      if (result?.run_id) {
        await load(result.run_id);
      } else {
        body.replaceChildren(el('p', {role:'alert', text:label('save_failed')}));
      }
    }, true);
    const query = anAnalysisQuery();
    const selectable = ['comparison','outcome','timepoint'].every(field => query.get(field)?.trim());
    body.append(el('p', {text:label(selectable ? 'save_explanation' : 'select_scope')}));
    if (selectable) body.append(save);
  }

  trigger.addEventListener('click', () => open(trigger));
  historyTrigger.addEventListener('click', () => open(historyTrigger, true));
  window.RFAnalysisReproduction = {openSaved: (origin, runId) => open(origin, false, runId)};
  document.addEventListener('reviewflow:analysis-synthesis-invalidating', () => {
    trigger.disabled = true;
    if (!startingSave) closePanel();
  });
  document.addEventListener('reviewflow:analysis-synthesis-ready', updateTrigger);
  document.addEventListener('reviewflow:language-changed', () => { updateTrigger(); closePanel(); });
  updateTrigger();
})();
