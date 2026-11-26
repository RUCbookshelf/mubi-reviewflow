/* Saves a run of the declared model using the effect versions displayed in its form. */
(() => {
  'use strict';
  const name = key => T('analysis.complex_run.' + key);
  const field = (text, control) => el('label', {}, text, control);
  const button = (text, click, primary = false) =>
    el('button', {type:'button', class:'btn ' + (primary ? 'b-go' : 'b-out'), text, onclick:click});
  const note = text => el('p', {class:'hint', text});
  const input = attrs => el('input', {class:'input', ...attrs});
  const option = (value, text) => el('option', {value, text});
  const scope = () => JSON.stringify([S.task?.task_id, AUTH_TOKEN]);
  const advancedFields = {
    'dependent-gls': ['recode_directions','design_columns','design_matrix','additive_covariance','inference','diagnostics'],
    'multilevel-reml': ['recode_directions','moderators','moderator_refs','inference'],
  };

  function selectedEffect(row, base, isCurrent) {
    const check = input({type:'checkbox', ...(row.effect_version_id ? {} : {disabled:''})});
    const heading = [row.study_id, row.outcome, row.timepoint, row.source_key].join(' · ');
    const meta = '#' + row.result_id + ' · v' + (row.effect_revision ?? '—') + ' · ' +
      Number(row.estimate).toPrecision(5) + ' (SE ' + Number(row.se).toPrecision(5) + ')';
    const wrapper = el('li', {}, field(heading, check), note(meta));
    if (!row.effect_version_id) {
      wrapper.append(note(name('no_version')));
      return {row, check, node:wrapper};
    }

    let design = row.design;
    let saving = false;
    const cluster = input({type:'text', maxlength:200, value:design?.cluster_id || ''});
    const sample = input({type:'text', maxlength:200, value:design?.sample_id || ''});
    const basis = input({type:'text', maxlength:1000, value:design?.structure_note || ''});
    const summary = el('summary');
    const updateSummary = () => {
      summary.textContent = design
        ? [name('sample') + ' ' + design.sample_id, name('cluster') + ' ' + design.cluster_id].join(' · ')
        : name('design');
    };
    updateSummary();
    const details = el('details', {}, summary);
    const status = el('span', {role:'status', class:'hint'});
    const values = () => ({cluster_id:cluster.value.trim(), sample_id:sample.value.trim(),
      structure_note:basis.value.trim(), expected_revision:design?.revision || 0});
    const revision = () => {
      const value = values();
      if (saving || !design || !['cluster_id','sample_id','structure_note'].every(key => value[key] === design[key])) {
        return null;
      }
      return design.revision;
    };
    const saveDesign = button(name('save_design'), async () => {
      if (!isCurrent() || saving) return;
      const body = values();
      if (!body.cluster_id || !body.sample_id || !body.structure_note) {
        status.textContent = name('design_required');
        return;
      }
      saving = saveDesign.disabled = cluster.disabled = sample.disabled = basis.disabled = true;
      status.textContent = T('analysis.reproduction.saving');
      try {
        const saved = await api(base + '/analysis/effects/' + row.result_id + '/design', {method:'PUT', body});
        if (isCurrent()) {
          design = saved;
          updateSummary();
          status.textContent = name('design_saved');
          details.open = false;
        }
      } catch (error) {
        if (isCurrent()) status.textContent = error.status === 409 ? name('stale_design') : error.message;
      } finally {
        saving = saveDesign.disabled = cluster.disabled = sample.disabled = basis.disabled = false;
      }
    });
    details.append(el('div', {class:'analysis-run-design'}, field(name('cluster'), cluster),
      field(name('sample'), sample), field(name('basis'), basis), el('div', {class:'row'}, saveDesign, status)));
    if (!design) details.append(note(name('design_required')));
    check.addEventListener('change', () => {
      details.hidden = !check.checked;
      if (check.checked && !design) details.open = true;
    });
    details.hidden = true;
    wrapper.append(details);
    return {row, check, revision, node:wrapper};
  }

  function open(origin, model) {
    const comparison = anValue('anComparison'), measure = anValue('anMeasure');
    const requestedScope = scope();
    const base = taskApi();
    const title = el('h2', {id:'analysis-complex-title', tabindex:'-1', text:origin.textContent});
    const panel = el('dialog', {class:'analysis-r-dialog', 'aria-labelledby':title.id});
    const body = el('div', {class:'analysis-r-content'});
    const close = button(T('Close'), () => panel.close());
    const isCurrent = () => panel.open && scope() === requestedScope;
    let busy = false;
    panel.append(title, body, el('div', {class:'row'}, close));
    document.body.append(panel);
    const taskChange = () => panel.close();
    document.addEventListener('reviewflow:analysis-task-changed', taskChange);
    panel.addEventListener('cancel', event => { if (busy) event.preventDefault(); });
    panel.addEventListener('close', () => {
      document.removeEventListener('reviewflow:analysis-task-changed', taskChange);
      panel.remove();
      if (scope() === requestedScope) origin.focus({preventScroll:true});
    }, {once:true});
    panel.showModal();
    title.focus({preventScroll:true});

    const cov = el('select', {class:'input'},
      option('', name('choose_cov')), option('independent', name('independent')),
      option('block_correlation', name('correlated')), option('user', name('matrix')));
    const rho = input({type:'number', min:-1, max:1, step:'any'});
    const matrix = el('textarea', {class:'ta', rows:3, placeholder:'[[0.04,0.01],[0.01,0.09]]'});
    const basis = input({type:'text', maxlength:1000});
    const rhoField = field('ρ', rho), matrixField = field(name('matrix'), matrix);
    const basisField = field(name('cov_basis_label'), basis);
    const updateCovariance = () => {
      rhoField.hidden = cov.value !== 'block_correlation';
      matrixField.hidden = cov.value !== 'user';
      basisField.hidden = !cov.value || cov.value === 'independent';
    };
    cov.addEventListener('change', updateCovariance);
    updateCovariance();
    const confirmed = input({type:'checkbox'});
    const config = el('textarea', {class:'ta', rows:4, spellcheck:'false', placeholder:'{}'});
    const advanced = el('details', {}, el('summary', {text:name('advanced')}),
      note(advancedFields[model].join(' · ')), field(name('advanced'), config));
    const response = el('div', {role:'status', class:'analysis-run-status'});
    const prepare = button(T('Retry'), () => void load());
    const effects = el('ol', {class:'analysis-run-effects'});
    const unavailable = el('p', {role:'alert'});
    let candidates = [];
    const run = button(name('fit_save'), submit, true);
    const form = el('fieldset', {class:'analysis-run-form'}, effects, note(name('matrix_order')),
      field(name('choose_cov'), cov), rhoField, matrixField, basisField, advanced,
      field(name('construct'), confirmed), el('div', {class:'row'}, run));
    body.append(note([comparison, measure].filter(Boolean).join(' · ')), unavailable, form, response);

    async function load() {
      form.hidden = true;
      unavailable.replaceChildren();
      if (!comparison || !measure) {
        unavailable.textContent = name('choose_scope');
        return;
      }
      response.textContent = T('analysis.reproduction.loading');
      const params = new URLSearchParams({comparison, measure});
      try {
        const data = await api(base + '/analysis/complex-run-inputs?' + params);
        if (!isCurrent()) return;
        response.replaceChildren();
        candidates = data.effects.map(row => selectedEffect(row, base, isCurrent));
        effects.replaceChildren(...candidates.map(item => item.node));
        if (!candidates.length) unavailable.textContent = name('no_rows');
        else form.hidden = false;
      } catch (error) {
        if (!isCurrent()) return;
        response.replaceChildren(el('p', {text:error.message}), prepare);
      }
    }

    async function submit() {
      if (!isCurrent() || busy) return;
      const selected = candidates.filter(candidate => candidate.check.checked);
      const reject = key => { response.textContent = name(key); };
      if (selected.length < 2 || selected.length > 500) return reject('count');
      const revisions = selected.map(item => [item.row.result_id, item.revision()]);
      if (revisions.some(([, revision]) => revision == null)) return reject('design_required');
      if (!confirmed.checked) return reject('construct');
      if (!cov.value) return reject('choose_cov');
      const working_covariance = {kind:cov.value};
      const ids = selected.map(item => String(item.row.result_id));
      let extra;
      try {
        extra = JSON.parse(config.value.trim() || '{}');
        if (!extra || Array.isArray(extra) || typeof extra !== 'object' ||
            Object.keys(extra).some(key => !advancedFields[model].includes(key))) return reject('configuration');
        if (cov.value !== 'independent') {
          if (!basis.value.trim()) return reject('cov_basis');
          working_covariance.source_note = basis.value.trim();
        }
        if (cov.value === 'block_correlation') {
          if (rho.value === '' || !rho.checkValidity()) return reject('cov_number');
          working_covariance.rho = rho.valueAsNumber;
        }
        if (cov.value === 'user') {
          working_covariance.matrix = JSON.parse(matrix.value);
          working_covariance.effect_ids = ids;
        }
      } catch (_) {
        return reject('configuration');
      }
      const request = {...extra, measure, working_covariance, construct_confirmed:true,
        effect_refs:selected.map(({row}) => ({result_id:row.result_id, effect_version_id:row.effect_version_id})),
        expected_design_revisions:Object.fromEntries(revisions)};
      if (model === 'dependent-gls') {
        request.design_effect_ids = ids;
        request.design_matrix ??= ids.map(() => [1]);
        request.design_columns ??= ['Intercept'];
      }
      busy = close.disabled = form.disabled = true;
      response.textContent = T('analysis.reproduction.saving');
      try {
        const saved = await api(base + '/analysis/' + model + '/runs', {method:'POST', body:request});
        if (!isCurrent()) return;
        const result = saved.result;
        const view = button(T('analysis.reproduction.open'), () => {
          panel.addEventListener('close', () => {
            window.RFAnalysisReproduction.openSaved(origin, saved.run_id);
          }, {once:true});
          panel.close();
        }, true);
        response.replaceChildren(note(T('analysis.reproduction.run') + ' · ' + saved.run_id),
          note([T('analysis.reproduction.studies') + ' ' + result.n_studies,
            T('analysis.reproduction.effects') + ' ' + result.n_effects].join(' · ')),
          el('ul', {}, ...result.coefficients.map(coef => el('li', {text:
            coef.name + ' · ' + Number(coef.estimate).toPrecision(5) +
            ' (' + name('model_se') + ' ' + Number(coef.model_based_se).toPrecision(5) + ')'}))), view);
        run.disabled = true;
      } catch (error) {
        if (isCurrent()) {
          if ((error.errorCode || error.code) === 'effect_design_conflict') {
            response.replaceChildren(el('p', {text:name('stale_design')}), prepare);
          } else response.textContent = error.message;
        }
      } finally {
        busy = close.disabled = form.disabled = false;
      }
    }
    void load();
  }

  const origins = document.querySelectorAll('[data-analysis-complex-run]');
  function localizeButtons() {
    origins.forEach(origin => {
      const key = origin.dataset.analysisComplexRun === 'dependent-gls' ? 'open_gls' : 'open_reml';
      origin.textContent = name(key);
    });
  }
  origins.forEach(origin => origin.addEventListener('click', () => open(origin, origin.dataset.analysisComplexRun)));
  document.addEventListener('reviewflow:language-changed', localizeButtons);
  localizeButtons();
})();
