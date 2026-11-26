/* Read a reproducibility bundle for the saved run shown in the analysis workspace. */
(() => {
  'use strict';
  const trigger = document.getElementById('anReproduction');
  const key = name => 'analysis.reproduction.' + name;
  const label = name => T(key(name));
  const support = new Set(['reproducible_pilot', 'r_starter', 'data_only', 'unavailable']);
  const models = {fixed:'固定效应', random:'随机效应 · DL', random_pm:'随机效应 · PM', random_reml:'随机效应 · REML'};
  const intervals = {normal:'正态 / Wald · 95%', hksj:'修正 HKSJ · 95%（随机效应）'};
  const scope = () => JSON.stringify([S.task?.task_id, S.user?.id, S.user?.username]);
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

  function showPreview(content, preview, path, isCurrent) {
    const analysis = preview.analysis || {};
    const verification = preview.verification || {};
    const tier = support.has(preview.support_level) ? preview.support_level : 'unavailable';
    const date = new Date(preview.created_at ?? NaN);
    const status = el('p', {class:'hint', role:'status', 'aria-live':'polite'});
    const observed = verification.environment;
    const scheme = el('p', {class:'hint', text:label(tier)});
    content.replaceChildren(scheme, facts([
      [label('run'), preview.run_id],
      [label('saved_at'), Number.isNaN(date.getTime()) ? null : date.toLocaleString(RFLang.get())],
      [T('比较组'), analysis.comparison],
      [T('结局'), analysis.outcome],
      [T('时间点'), analysis.timepoint],
      [T('效应指标'), analysis.measure],
      [T('合并模型'), analysis.model && T(models[analysis.model] || analysis.model)],
      [T('置信区间方法'), analysis.ci_method && T(intervals[analysis.ci_method] || analysis.ci_method)],
      [label('studies'), analysis.n_studies],
      [label('effects'), analysis.n_effects],
      [label('software'), preview.software_version],
      [label('verified_environment'), verification.status === 'verified' && observed
        ? [observed.r, observed.metafor && 'metafor ' + observed.metafor].filter(Boolean).join(' · ') : null],
    ]));
    if (preview.review_status !== 'current' || preview.input_pending_review) {
      const warning = preview.review_status === 'requires_review' ? 'requires_review' : 'review_unknown';
      content.append(el('p', {class:'hint', text:label(warning)}));
    }
    const reasons = [...new Set([
      ...(preview.limitations || []), ...(preview.support_reasons || []), ...(verification.unreproducible_reasons || []),
    ])].filter(reason => typeof reason === 'string' && reason.trim());
    if (reasons.length) {
      const details = el('details', {}, el('summary', {text:label('limitations')}));
      details.append(el('ul', {}, ...reasons.map(reason => el('li', {text:reason, translate:'no'}))));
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
    content.append(status);
  }

  function open() {
    if (!anLastForestResult || panel?.open) return;
    const requestedScope = scope();
    const base = taskApi();
    const dialog = el('dialog', {class:'analysis-r-dialog', 'aria-labelledby':'analysis-r-title'});
    const body = el('div', {class:'analysis-r-content'});
    const title = el('h2', {id:'analysis-r-title', tabindex:'-1', text:label('open')});
    const close = button(T('Close'), () => dialog.close());
    dialog.append(title,
      el('p', {class:'hint', text:label('pilot')}), body, el('div', {class:'row'}, close));
    panel = dialog;
    document.body.append(dialog);
    dialog.addEventListener('close', () => {
      if (panel === dialog) panel = null;
      dialog.remove();
      if (scope() === requestedScope && !trigger.disabled) trigger.focus({preventScroll:true});
    }, {once:true});
    dialog.showModal();
    title.focus({preventScroll:true});

    const stillOpen = () => dialog.open && scope() === requestedScope;
    async function load(runId) {
      if (!stillOpen()) return;
      const version = anSynthesisGeneration;
      const current = () => stillOpen() && version === anSynthesisGeneration && anLastForestResult?.run_id === runId;
      const path = base + '/analysis/runs/' + encodeURIComponent(runId) + '/reproduction';
      body.replaceChildren(el('p', {role:'status', text:label('loading')}));
      try {
        const preview = await api(path + '?language=r');
        if (!current()) return;
        if (preview.run_id !== runId) throw new Error(label('unavailable'));
        showPreview(body, preview, path, current);
      } catch (error) {
        if (current()) {
          const fallback = error.status === 403 ? 'forbidden' : error.status === 404 ? 'unavailable' : 'load_failed';
          body.replaceChildren(el('p', {role:'alert', text:label(fallback)}),
            button(T('Retry'), () => load(runId)));
        }
      }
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

  trigger.addEventListener('click', open);
  document.addEventListener('reviewflow:analysis-synthesis-invalidating', () => {
    trigger.disabled = true;
    if (!startingSave) closePanel();
  });
  document.addEventListener('reviewflow:analysis-synthesis-ready', updateTrigger);
  document.addEventListener('reviewflow:language-changed', () => { updateTrigger(); closePanel(); });
  updateTrigger();
})();
