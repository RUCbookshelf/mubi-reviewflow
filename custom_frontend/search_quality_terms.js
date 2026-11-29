(() => {
  'use strict';

  const {
    t, text, hint, row, grid, card, field, button, input, option, select, detail, submit, label,
    setVersion, endpoint,
  } = window.RFSearchQualityUI;
  const pageSize = 20;
  const number = (value, max) => input(value, {type: 'number', min: 1, max, required: ''});
  const check = (value, caption) => {
    const control = input('', {type: 'checkbox'});
    control.checked = Boolean(value);
    return {control, node: el('label', {}, control, ' ', caption)};
  };
  const visibleStatus = () => el('p', {class: 'hint', role: 'status'});
  const termLanguages = [['en', 'English'], ['zh', '简体中文']];

  function pagedChoices(ctx, path, refreshLabel, update) {
    let records = [];
    let cursor = null;
    const more = button(t('more'), () => load(true), {hidden: ''});
    async function load(append = false) {
      await ctx.run(async () => {
        const request = token => ctx.fetch(endpoint(path, {limit: 50, cursor: token}));
        try { return {data: await request(append ? cursor : null), append}; }
        catch (error) {
          if (!append || error.errorCode !== 'stale_cursor') throw error;
          return {data: await request(null), append: false};
        }
      }, result => {
        cursor = result.data.next_cursor;
        records = (result.append ? records : []).concat(result.data.items);
        more.hidden = !cursor;
        update(records);
      });
    }
    return row(button(refreshLabel, () => load()), more);
  }

  function chosenList(map, renderLabel, onChange) {
    const list = el('ul');
    const update = () => {
      list.hidden = !map.size;
      list.replaceChildren(...[...map.values()].map(item => el('li', {}, row(
        text('span', renderLabel(item)),
        button(t('remove_source'), event => {
          const index = [...list.querySelectorAll('button')].indexOf(event.currentTarget);
          map.delete(item.key);
          update();
          onChange();
          const targets = list.querySelectorAll('button');
          (targets[index] || targets[index - 1] || list.previousElementSibling?.querySelector('button'))?.focus();
        }, {'aria-label': t('remove_named_source', {name: renderLabel(item)})}),
      ))));
    };
    update();
    return {list, update};
  }

  function benchmarkSources(ctx, draft, changed) {
    const sets = select([['', t('choose_set')]]);
    const versions = select();
    let selection;
    const chosen = chosenList(draft.sets, entry => entry.name + ' · ' + setVersion(entry.set_id, entry.revision), changed);
    const add = button(t('select_source'), () => {
      if (!selection || !versions.value) return;
      const key = String(selection.set_id);
      draft.sets.set(key, {
        key, set_id: selection.set_id, revision: Number(versions.value),
        name: selection.name, purpose: selection.purpose,
      });
      chosen.update();
      changed();
    }, {disabled: ''});
    sets.onchange = () => {
      selection = null;
      versions.replaceChildren();
      add.disabled = true;
      if (!sets.value) return;
      ctx.run(() => ctx.fetch('/benchmark-sets/' + sets.value), result => {
        selection = result;
        versions.append(...result.available_revisions.slice().reverse().map(rev =>
          option(rev, setVersion(result.set_id, rev))));
        versions.value = String(result.current_revision);
        add.disabled = !versions.value;
      });
    };
    const load = pagedChoices(ctx, '/benchmark-sets', t('load_source_sets'), items => {
      const previous = sets.value;
      sets.replaceChildren(option('', t('choose_set')), ...items.map(item =>
        option(item.set_id, item.name + ' · ' + label('purpose', item.purpose))));
      if (items.some(item => String(item.set_id) === previous)) sets.value = previous;
      else sets.onchange();
    });
    return detail(t('benchmark_sets'), load,
      grid(field(t('benchmark_sets'), sets), field(t('set_revision'), versions)),
      row(add), chosen.list);
  }

  function articleSources(ctx, draft, changed) {
    let records = [];
    let shown = pageSize;
    const search = input('', {type: 'search', disabled: ''});
    const status = visibleStatus();
    const choices = el('div');
    const more = button(t('more'), () => { shown += pageSize; update(); }, {hidden: ''});
    const chosen = chosenList(draft.articles, entry => entry.title + ' · ' + entry.key, () => {
      update();
      changed();
    });
    function update() {
      const query = search.value.trim().toLowerCase();
      const filtered = records.filter(item => item.searchText.includes(query) && !draft.articles.has(item.key));
      choices.replaceChildren(...filtered.slice(0, shown).map(item => {
        const add = button(t('select_source'), () => {
          draft.articles.set(item.key, item);
          chosen.update();
          update();
          changed();
          chosen.list.querySelector('li:last-child button')?.focus();
        }, {'aria-label': t('select_named_source', {name: item.title})});
        return row(text('span', item.title + ' · ' + item.key), add);
      }));
      status.textContent = filtered.length ? '' : T('No records yet.');
      more.hidden = filtered.length <= shown;
    }
    search.oninput = () => { shown = pageSize; update(); };
    const load = button(t('load_source_articles'), () => ctx.run(ctx.articles, data => {
      records = data.articles.filter(item => item.zotero_key).map(item => {
        const key = String(item.zotero_key);
        const title = item.title || key;
        return {key, title, searchText: (title + ' ' + key).toLowerCase()};
      });
      search.disabled = false;
      shown = pageSize;
      update();
      search.focus();
    }));
    return detail(t('own_article_sources'), hint(t('article_fields_hint')), row(load), chosen.list,
      field(t('filter_title_or_id'), search), status, choices, more);
  }

  function controlledSources(draft, changed) {
    const term = input('', {type: 'text', maxlength: 120});
    const vocabularies = [['mesh', 'MeSH'], ['eric', 'ERIC'], ['manual', t('manual_vocab')]];
    const vocabulary = select(vocabularies);
    const verified = check(false, t('attest_term'));
    const chosen = chosenList(draft.controlled, entry => [
      entry.term, vocabularies.find(([key]) => key === entry.vocabulary)[1],
      t(entry.verified ? 'verification.verified' : 'verification.pending'),
    ].join(' · '), changed);
    const add = button(t('select_source'), () => {
      const value = term.value.trim();
      if (!value) return;
      const key = vocabulary.value + ':' + value.toLowerCase();
      draft.controlled.set(key, {key, term: value, vocabulary: vocabulary.value, verified: verified.control.checked});
      term.value = '';
      verified.control.checked = false;
      add.disabled = true;
      chosen.update();
      changed();
      term.focus();
    }, {disabled: ''});
    term.oninput = () => { add.disabled = !term.value.trim(); };
    term.onkeydown = event => {
      if (event.key === 'Enter' && !event.isComposing) {
        event.preventDefault();
        add.click();
      }
    };
    return detail(t('controlled_terms'), grid(field(t('controlled_term'), term), field(t('vocabulary'), vocabulary)),
      row(verified.node, add), chosen.list);
  }

  function diagnosticSources(ctx, draft, includeHoldout) {
    const choice = select([['', t('no_diagnostic')]]);
    const update = () => {
      const eligible = (draft.diagnosticRuns || []).filter(run => {
        const set = draft.sets.get(String(run.set_ref.set_id));
        return run.completeness !== 'count_only' && set?.revision === run.set_ref.revision
          && (set.purpose !== 'independent_validation' || includeHoldout());
      });
      choice.replaceChildren(option('', t('no_diagnostic')), ...eligible.map(run =>
        option(run.quality_run_id,
          t('diagnostic_number', {id: run.quality_run_id}) + ' · '
          + setVersion(run.set_ref.set_id, run.set_ref.revision))));
      const stored = String(draft.missingRun || '');
      choice.value = eligible.some(run => String(run.quality_run_id) === stored) ? stored : '';
      if (!choice.value) draft.missingRun = null;
    };
    choice.onchange = () => { draft.missingRun = choice.value ? Number(choice.value) : null; };
    const load = pagedChoices(ctx, '/runs', t('load_diagnostic_runs'), items => {
      draft.diagnosticRuns = items;
      update();
    });
    return {node: detail(t('optional_diagnostic'), hint(t('diagnostic_eligible')), load,
      field(t('diagnostic_run'), choice)), update, value: () => draft.missingRun || null};
  }

  function extractionForm(ctx, draft, result) {
    draft.sets ||= new Map();
    draft.articles ||= new Map();
    draft.controlled ||= new Map();
    const language = select(termLanguages, draft.language || 'en');
    const maxTerms = ctx.capabilities.limits.terms;
    const minimum = number(draft.minimum ?? 2);
    const limit = number(draft.limit ?? maxTerms, maxTerms);
    const phraseSize = number(draft.phraseSize ?? 3, 6);
    const phraseField = field(t('phrase_size'), phraseSize);
    const manual = el('textarea', {class: 'input', rows: 3});
    manual.value = draft.manual || '';
    const holdout = check(draft.holdout, t('include_holdout'));
    const save = submit(t('extract_terms'));
    const diagnostic = diagnosticSources(ctx, draft, () => holdout.control.checked);
    const manualTerms = () => [...new Set(manual.value.split(/\r?\n/).map(value => value.trim()).filter(Boolean))];
    const changed = () => {
      save.disabled = !(draft.sets.size || draft.articles.size || draft.controlled.size || manualTerms().length);
      diagnostic.update();
    };
    function updateLanguage() {
      draft.language = language.value;
      phraseField.hidden = language.value === 'zh';
      phraseSize.disabled = phraseField.hidden;
    }
    language.onchange = updateLanguage;
    minimum.oninput = () => { draft.minimum = minimum.value; };
    limit.oninput = () => { draft.limit = limit.value; };
    phraseSize.oninput = () => { draft.phraseSize = phraseSize.value; };
    holdout.control.onchange = () => { draft.holdout = holdout.control.checked; changed(); };
    manual.oninput = () => { draft.manual = manual.value; changed(); };
    const form = el('form', {},
      hint(t('holdout_default')),
      benchmarkSources(ctx, draft, changed), articleSources(ctx, draft, changed),
      field(t('manual_terms'), manual), controlledSources(draft, changed),
      row(holdout.node),
      detail(t('extraction_settings'), grid(field(t('term_language'), language),
        field(t('minimum_term_docs'), minimum), field(t('maximum_terms'), limit), phraseField)),
      diagnostic.node, row(save));
    form.onsubmit = event => {
      event.preventDefault();
      if (save.disabled) return;
      const sources = {
        benchmark_sets: [...draft.sets.values()].map(({set_id, revision}) => ({set_id, revision})),
        manual_terms: manualTerms(),
      };
      if (draft.articles.size) sources.article_keys = [...draft.articles.keys()];
      const body = {
        sources, language: language.value, normalization: 'nfkc_casefold_space',
        params: {min_document_count: Number(minimum.value), max_terms: Number(limit.value),
          n_max: language.value === 'zh' ? 6 : Number(phraseSize.value)},
        include_independent_validation: holdout.control.checked,
        controlled_vocabulary: [...draft.controlled.values()].map(({term, vocabulary, verified}) =>
          ({term, vocabulary, verified})),
        missing_run_id: diagnostic.value(),
      };
      ctx.run(() => ctx.fetch('/terms', {method: 'POST', body}), result);
    };
    updateLanguage();
    changed();
    return form;
  }

  function sourceSnippets(title, hits, total) {
    if (!hits.length) return null;
    return detail(title + ' · ' + hits.length + '/' + total, el('ul', {}, hits.map(item =>
      el('li', {}, text('strong', [item.source && t('snippet.' + item.source), item.ref,
        item.field && t('snippet.' + item.field)].filter(Boolean).join(' · ')),
      text('p', item.snippet, {translate: 'no'})))));
  }

  function candidate(ctx, entry, canUse) {
    const spellings = [entry.term, ...entry.variants];
    const variant = select(spellings.map(value => [value, value]));
    const vocabulary = entry.controlled_source.split(',').filter(Boolean)
      .map(value => ({mesh: 'MeSH', eric: 'ERIC', manual: t('manual_vocab')})[value] || value);
    const source = vocabulary.length ? vocabulary.join(', ') + ' · ' + t('verification.' + entry.verification) : '';
    const status = visibleStatus();
    const use = canUse ? button(t('use_candidate'), () => ctx.useTerm(variant.value)) : null;
    const copy = button(t('copy_candidate'), () => ctx.run(
      () => navigator.clipboard.writeText(variant.value),
      () => { status.textContent = t('candidate_copied'); }));
    return card(text('h5', entry.term, {translate: 'no'}),
      hint(t('candidate_count', {docs: entry.document_count, hits: entry.occurrence_count})),
      source ? hint(source) : null,
      entry.abbreviation ? hint(t('candidate_abbreviation')) : null,
      spellings.length > 1 ? field(t('term_spelling'), variant) : null,
      sourceSnippets(t('term_sources'), entry.source_hits, entry.source_hits_total),
      sourceSnippets(t('term_misses'), entry.missing_hits, entry.missing_hits_total),
      row(copy, use), status);
  }

  function renderResult(host, ctx, run, canUse) {
    const sources = run.sources_used;
    const excluded = run.excluded;
    const settings = run.params;
    const diagnostic = sources.missing_run;
    const status = el('h4', {tabindex: -1}, t('term_run_title', {id: run.run_id, count: run.terms.length}));
    const summary = detail(t('term_run_sources'),
      hint(t('run_inputs', {articles: sources.article_count, manual: sources.manual_terms})),
      el('ul', {}, sources.benchmark_sets.map(set => text('li',
        setVersion(set.set_id, set.revision) + ' · ' + label('purpose', set.purpose)))),
      hint(t('run_parameters', {language: termLanguages.find(([key]) => key === settings.language)?.[1] || settings.language,
        minimum: settings.min_document_count, limit: settings.max_terms, n: settings.n_max})),
      hint([settings.normalization, settings.stopwords_version].join(' · ')),
      diagnostic ? hint(t('diagnostic_revision', {id: diagnostic.run_id, revision: diagnostic.revision})
        + (diagnostic.applied ? '' : ' · ' + t('diagnostic_not_applied'))) : null);
    const list = el('div');
    let shown = 0;
    const more = button(t('more'), paint);
    function paint() {
      const next = run.terms.slice(shown, shown + pageSize);
      list.append(...next.map(entry => candidate(ctx, entry, canUse)));
      shown += next.length;
      more.hidden = shown >= run.terms.length;
    }
    host.replaceChildren(...[status, summary,
      excluded.independent_validation_items ? hint(t('holdout_excluded', {count: excluded.independent_validation_items})) : null,
      excluded.development_set_reuse ? text('p', t('development_set_reused'), {role: 'status'}) : null,
      run.terms.length ? list : hint(t('no_term_candidates')), more].filter(Boolean));
    paint();
    return status;
  }

  function render(host, ctx, draft) {
    const canUse = ctx.capabilities.actions.write;
    const result = el('section');
    const runId = number(draft.result?.run_id ?? '');
    const showResult = run => {
      draft.result = run;
      runId.value = run.run_id;
      renderResult(result, ctx, run, canUse).focus();
    };
    const open = el('form', {}, field(t('term_run_id'), runId), row(submit(t('open_term_run'))));
    open.onsubmit = event => {
      event.preventDefault();
      ctx.run(() => ctx.fetch('/terms/' + encodeURIComponent(runId.value)), showResult);
    };
    host.append(card(text('h4', t('candidate_terms')),
      canUse ? extractionForm(ctx, draft, showResult) : null,
      detail(t('saved_term_run'), open)), result);
    if (draft.result) renderResult(result, ctx, draft.result, canUse);
  }

  window.RFSearchQualityTerms = Object.freeze({render});
})();
