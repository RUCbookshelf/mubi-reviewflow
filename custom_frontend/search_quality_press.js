(() => {
  'use strict';

  const {
    t, text, hint, row, grid, card, field, button, input, select, detail, submit, label,
    strategyVersion, endpoint, paged,
  } = window.RFSearchQualityUI;
  const basePath = '/press-reviews';
  const checkStates = ['not_started', 'in_progress', 'comment', 'confirmed', 'not_applicable'];
  const strategyRef = strategy => ({strategy_id: strategy.id, version: strategy.version});
  const modeLabel = mode => label('press.mode', mode);
  const statusLabel = status => label('press.status', status);
  const dimensionLabel = dimension => label('press.dimension', dimension);
  const stateLabel = state => label('press.state', state);
  const actorIs = (actor, person) => Number(actor.user_id) === person.user_id;
  const isAuthor = (actor, person) => actorIs(actor, person) || actor.username === person.username;

  function exportControls(ctx, ref) {
    const formats = ['csv', 'json'].map(format => button(format.toUpperCase(), event => {
      const filter = ref();
      const path = endpoint('/appendix-quality', {...filter, format});
      const suffix = filter.strategy_id ? '-' + filter.strategy_id + '-v' + filter.version : '';
      download(ctx.base + path, 'press-reviews' + suffix + '.' + format, event.currentTarget, ctx.current);
    }, {'aria-label': t('download_press', {format: format.toUpperCase()})}));
    return detail(t('press_appendix'), el('div', {class: 'rf-press-inline'}, formats));
  }

  function badges(review) {
    const chip = value => text('span', value, {class: 'chip'});
    return el('div', {class: 'rf-press-inline'}, chip(strategyVersion(review.strategy_ref)), chip(modeLabel(review.mode)),
      chip(statusLabel(review.status)));
  }

  function reviewProgress(review) {
    return hint(t('press_progress', review.progress));
  }

  function renderList(host, ctx, draft, openReview) {
    const heading = text('h4', t('press_entry'), {tabindex: '-1'});
    const picked = select();
    const actions = row();
    const versionFilters = () => {
      const strategy = strategies.find(item => String(item.id) === picked.value);
      return strategy ? strategyRef(strategy) : {};
    };
    const listing = paged(ctx, basePath, review => {
      const strategy = strategies.find(item => item.id === review.strategy_ref.strategy_id);
      return card(text('h5', strategy?.title || t('press_receipt', {id: review.review_id})),
        badges(review), hint(t('press_reviewer', {name: review.reviewer.username})),
        reviewProgress(review),
        row(button(t('open_press', {id: review.review_id}), () => openReview(review.review_id))));
    }, versionFilters);
    let strategies = ctx.strategies;

    function setupOptions() {
      const opts = [['', t('press_all_versions')], ...strategies.map(strategy => [strategy.id,
        strategy.title + ' · ' + T(ctx.databaseLabel(strategy.database)) + ' · ' + strategyVersion(strategyRef(strategy))])];
      picked.replaceChildren(...opts.map(([key, caption]) => el('option', {value: key, text: caption})));
      picked.value = opts.some(([key]) => String(key) === draft.strategyId) ? draft.strategyId : '';
    }
    function updateActions() {
      const strategy = strategies.find(item => String(item.id) === picked.value);
      const author = strategy && ctx.actor.username === strategy.created_by;
      const allowedMode = author && (ctx.capabilities.actions.write || ctx.capabilities.actions.peer_review) ? 'self'
        : strategy && !author && ctx.capabilities.actions.peer_review ? 'peer' : null;
      const action = allowedMode && button(t('start_press.' + allowedMode), () => {
        const body = {
          strategy_id: strategy.id, strategy_version: strategy.version, mode: allowedMode,
        };
        ctx.run(() => ctx.fetch(basePath, {method: 'POST', body}), review => openReview(review.review_id, review));
      }, {class: 'btn b-go'});
      actions.replaceChildren(...[action, exportControls(ctx, versionFilters)].filter(Boolean));
    }
    picked.onchange = () => {
      draft.strategyId = picked.value;
      updateActions();
      listing.load();
    };
    const refresh = button(t('refresh_press_strategies'), () => ctx.run(ctx.refreshStrategies, data => {
      strategies = data.strategies;
      setupOptions();
      updateActions();
      listing.load();
    }));
    setupOptions();
    updateActions();
    host.replaceChildren(card(heading, hint(t('press_version_scope')),
      grid(field(t('press_strategy_version'), picked)), actions, row(refresh)), listing.node);
    listing.load();
    return heading;
  }

  function queryPanel(review) {
    if (!review.strategy) {
      return {node: hint(t('press_query_missing')), locate: () => {}};
    }
    const lines = review.strategy.query_text.split(/\r\n|\r|\n/).map(value =>
      text('li', value || ' ', {tabindex: '-1', translate: 'no'}));
    const node = detail(t('press_pinned_query'), hint(review.strategy.title),
      el('ol', {class: 'rf-press-query'}, lines));
    node.open = true;
    return {
      node, locate(start, end) {
        if (!lines[start - 1]) return;
        node.open = true;
        lines.forEach((line, i) => line.toggleAttribute('data-selected', i >= start - 1 && i <= end - 1));
        lines[start - 1].focus();
      },
    };
  }

  function storedLocator(locator, locate) {
    if (locator.kind === 'concept_block' && locator.concept_key) {
      return hint(t('press_concept_at', {key: locator.concept_key}));
    }
    if (locator.kind === 'line' && locator.start_line) {
      const start = locator.start_line;
      const end = locator.end_line ?? start;
      return row(button(t('press_line_range', {start, end}), () => locate(start, end)));
    }
    return null;
  }

  function editLocator(locator, locate) {
    const kind = select([['line', t('press_line')], ['concept_block', t('press_concept')]], locator.kind);
    const start = input(locator.start_line ?? '', {type: 'number', min: '1'});
    const end = input(locator.end_line ?? '', {type: 'number', min: '1'});
    const concept = input(locator.concept_key, {type: 'text'});
    const position = grid(field(t('press_start_line'), start), field(t('press_end_line'), end));
    const conceptField = field(t('press_concept_key'), concept);
    const preview = button(t('press_locate'), () => locate(start.valueAsNumber, end.valueAsNumber || start.valueAsNumber));
    const update = () => {
      position.hidden = start.disabled = end.disabled = kind.value !== 'line';
      conceptField.hidden = concept.disabled = kind.value !== 'concept_block';
      const hasStart = start.value !== '';
      end.min = hasStart ? start.value : '1';
      start.required = !position.hidden && end.value !== '';
      preview.hidden = position.hidden || !hasStart;
    };
    kind.onchange = start.oninput = end.oninput = update;
    update();
    return {
      node: detail(t('press_locator'), grid(field(t('press_location_kind'), kind)), position, conceptField, row(preview)),
      value: () => ({
        kind: kind.value,
        concept_key: concept.disabled ? '' : concept.value.trim(),
        start_line: start.disabled || !start.value ? null : start.valueAsNumber,
        end_line: end.disabled || !end.value ? null : end.valueAsNumber,
      }),
    };
  }

  function checkCard(check, role, locate) {
    const reviewer = role === 'reviewer' || role === 'self';
    const heading = text('h5', dimensionLabel(check.dimension));
    const state = select(checkStates.map(value => [value, stateLabel(value)]), check.state);
    const comment = el('textarea', {class: 'input', rows: 3});
    const response = el('textarea', {class: 'input', rows: 3});
    comment.value = check.comment;
    response.value = check.response;
    const loc = reviewer ? editLocator(check.locator, locate) : null;
    const canRespond = (role === 'author' || role === 'self') &&
      (!check.response_by || check.response_by === 'author' || role === 'self');
    const body = card(heading,
      reviewer ? field(t('press_check_state'), state) : hint(stateLabel(check.state)),
      reviewer ? loc.node : storedLocator(check.locator, locate),
      reviewer ? field(t('press_comment'), comment) : (check.comment ? text('p', check.comment, {translate: 'no'}) : null),
      canRespond ? field(t('press_response'), response)
        : (check.response ? hint(t('press_read_response', {text: check.response})) : null),
      check.confirmed_at && check.state === 'confirmed'
        ? hint(t('press_confirmation', {name: check.confirmed_by, date: check.confirmed_at})) : null);
    const changes = () => {
      const payload = {};
      if (reviewer) {
        if (state.value !== check.state) payload.state = state.value;
        if (comment.value !== check.comment) payload.comment = comment.value;
        const locator = loc.value();
        if (Object.keys(locator).some(key => locator[key] !== check.locator[key])) payload.locator = locator;
      }
      if (canRespond && response.value !== check.response) payload.response = response.value;
      return Object.keys(payload).length ? {...payload, dimension: check.dimension} : null;
    };
    return {node: body, changes};
  }

  function eventHistory(review) {
    if (!review.events?.length) return null;
    return detail(t('press_history', {count: review.events.length}), el('ul', {}, review.events.map(event =>
      text('li', [
        event.created_at, event.actor.username, label('press.event', event.action),
        event.after.dimension ? dimensionLabel(event.after.dimension) : '',
      ].filter(Boolean).join(' · ')))));
  }

  function renderReview(host, ctx, review, showList, openReview, restored = false) {
    const path = basePath + '/' + review.review_id;
    const role = actorIs(ctx.actor, review.reviewer) ? review.mode === 'self' ? 'self' : 'reviewer'
      : isAuthor(ctx.actor, review.author) ? 'author' : 'read';
    const reviewer = role === 'self' || role === 'reviewer';
    const heading = text('h4', t('press_receipt', {id: review.review_id}), {tabindex: '-1'});
    const query = queryPanel(review);
    const checks = review.checks.map(check => checkCard(check, role, query.locate));
    const notice = el('p', {class: 'hint', role: 'status'});
    const reload = button(t('press_reload'), () => openReview(review.review_id), {hidden: ''});
    const save = submit(reviewer ? t('press_save_checks') : t('press_save_responses'));
    const send = reviewer ? submit(t('press_submit')) : null;
    const form = el('form', {}, checks.map(check => check.node),
      role !== 'read' ? row(save, send, reload) : null, notice);
    const changes = () => checks.map(check => check.changes()).filter(Boolean);
    save.disabled = true;
    form.oninput = () => { save.disabled = !changes().length || !reload.hidden; };
    form.onchange = form.oninput;
    form.onsubmit = event => {
      event.preventDefault();
      if (role === 'read' || !reload.hidden) return;
      const checks = changes();
      const submit = reviewer && event.submitter === send;
      if (!submit && !checks.length) return;
      const body = {expected_revision: review.revision, checks, submit};
      ctx.run(async () => {
        try {
          return {review: await ctx.fetch(path, {method: 'PUT', body})};
        } catch (error) {
          if (error.errorCode !== 'revision_conflict') throw error;
          return {conflict: true};
        }
      }, result => {
        if (result.conflict) {
          reload.hidden = false;
          save.disabled = true;
          if (send) send.disabled = true;
          notice.textContent = t('press_stale');
          reload.focus();
        } else {
          openReview(review.review_id, result.review, true);
        }
      });
    };
    const allowRevise = ctx.capabilities.actions.write && review.strategy && review.status !== 'superseded';
    host.replaceChildren(card(button(t('press_back'), showList), heading, badges(review),
      hint(t('press_author', {name: review.author.username})),
      hint(t('press_reviewer', {name: review.reviewer.username})), reviewProgress(review),
      review.status === 'superseded' ? hint(t('press_superseded_hint')) : null,
      role === 'author' ? hint(t('press_author_only')) : null,
      query.node,
      exportControls(ctx, () => review.strategy_ref),
      allowRevise ? row(button(T('search_strategy.revise'), () => ctx.revise(review.strategy_ref.strategy_id))) : null),
    form, ...[eventHistory(review)].filter(Boolean));
    if (restored) notice.textContent = t('press_saved');
    return heading;
  }

  function render(host, ctx, draft) {
    function openReview(id, current, saved) {
      const display = review => renderReview(host, ctx, review, showList, openReview, saved).focus();
      if (current) display(current);
      else ctx.run(() => ctx.fetch(basePath + '/' + id), display);
    }
    function showList(focus = true) {
      const heading = renderList(host, ctx, draft, openReview);
      if (focus) heading.focus();
    }
    showList(false);
  }

  window.RFSearchQualityPress = Object.freeze({render});
})();
