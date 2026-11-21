/* Personal, read-only feedback from the original submitted training attempt. */
(function () {
  'use strict';

  const page = document.getElementById('rfPilotReview');
  if (!page) return;

  const route = 'pilot-review';
  const prefix = 'pilotReview.';
  const directions = ['false_exclude', 'false_include'];
  const tiers = { pattern: 0, isolated: 1, flag: 2 };
  let active = null;

  const tr = (key, params) => T(prefix + key, params);
  const scope = () => JSON.stringify([S.user?.user_id ?? S.user?.username, S.task?.task_id]);
  const isCurrent = model => Boolean(model && active === model && scope() === model.scope && S.page === route);
  const button = (key, onClick, attrs) => el('button', {
    type: 'button', class: 'btn b-out sm', text: tr(key), onclick: onClick, ...attrs,
  });
  const literal = (tag, text, attrs) => el(tag, { translate: 'no', text, ...attrs });
  const directionLabel = direction => tr(direction);
  const decisionLabel = decision => {
    const key = { include: '纳入', exclude: '排除', maybe: 'pilot.historical_maybe' }[decision];
    return key ? T(key) : tr('noDecision');
  };

  function errorLabel(error, fallback) {
    const key = {
      attempt_not_submitted: 'pilot.attempt_not_submitted',
      task_forbidden: 'pilot.task_forbidden',
      set_not_found: 'pilot.set_not_found',
    }[error?.errorCode];
    return (key && window.RFServerMessage?.(key, error.params)) ||
      (error?.rfLocalized && error.message) || tr(fallback);
  }

  function prepare(review, context) {
    const patternOrder = new Map();
    review.patterns.forEach((pattern, index) => pattern.keys.forEach(key => patternOrder.set(key, index)));
    const items = review.items.slice().sort((a, b) =>
      tiers[a.tier] - tiers[b.tier] ||
      (patternOrder.get(a.zotero_key) ?? Infinity) - (patternOrder.get(b.zotero_key) ?? Infinity));
    const positions = new Map(items.map((item, index) => [item.zotero_key, index]));
    const storageKey = 'rf_pilot_review:' + JSON.stringify([context.scope, review.set.id, review.attempt.id]);
    const model = {
      ...context, review, items, positions, storageKey, index: 0, group: null, seen: new Set(), exporting: false,
    };
    try {
      const saved = JSON.parse(localStorage.getItem(storageKey) || 'null');
      const valid = index => Number.isInteger(index) && index >= 0 && index < items.length;
      if (valid(saved?.index)) model.index = saved.index;
      if ([...directions, 'flags'].includes(saved?.group)) model.group = saved.group;
      if (Array.isArray(saved?.seen)) model.seen = new Set(saved.seen.filter(valid));
    } catch { /* The reader also works when browser storage is unavailable. */ }
    return model;
  }

  function remember(model) {
    if (!model.items.length) return;
    model.seen.add(model.index);
    try {
      // Store only positions in the immutable snapshot, scoped to its account and task.
      localStorage.setItem(model.storageKey, JSON.stringify({ index: model.index, group: model.group, seen: [...model.seen] }));
    } catch { /* The active reader keeps progress in memory. */ }
  }

  async function open({ setId, base, isCurrent: resultIsCurrent, closeResult, reopenResult }) {
    const context = { scope: scope(), returnPage: S.page, reopenResult };
    const path = base + '/pilot/sets/' + encodeURIComponent(setId) + '/my-review';
    let review;
    try {
      ({ review } = await api(path));
      if (!review || Number(review.set?.id) !== Number(setId) || !review.attempt?.id ||
          !Array.isArray(review.items) || !Array.isArray(review.patterns) || !Array.isArray(review.flags) ||
          !review.groups || !review.counts) throw new Error();
    } catch (error) {
      if (resultIsCurrent() && context.scope === scope()) {
        throw new Error(errorLabel(error, 'loadError'));
      }
      return;
    }
    if (!resultIsCurrent() || context.scope !== scope()) return;

    const model = prepare(review, { ...context, path });
    active = model;
    if (!await go(route) || !resultIsCurrent() || !isCurrent(model)) {
      if (active === model) active = null;
      return;
    }
    closeResult();
    page.querySelector('h2')?.focus({ preventScroll: true });
  }

  async function returnToResults(model) {
    const returnPage = model?.returnPage || 'screen';
    if (await go(returnPage) && model?.scope === scope()) await model.reopenResult();
  }

  function jump(model, index, group = model.group) {
    if (!isCurrent(model) || !Number.isInteger(index) || index < 0 || index >= model.items.length) return;
    model.index = index;
    model.group = group;
    draw(model);
    const title = page.querySelector('#rfPilotReviewItemTitle');
    title?.focus({ preventScroll: true });
    title?.closest('.rf-reader-card').scrollIntoView({ block: 'start' });
  }

  function keyIndex(model, keys) {
    return keys.map(key => model.positions.get(key))
      .filter(Number.isInteger).sort((a, b) => a - b);
  }

  function readingOrder(model) {
    const defaultOrder = model.items.map((_, index) => index);
    if (!model.group) return defaultOrder;
    const keys = model.group === 'flags'
      ? model.review.flags.map(flag => flag.zotero_key)
      : model.review.groups[model.group] || [];
    const first = new Set(keyIndex(model, keys));
    return [...first, ...defaultOrder.filter(index => !first.has(index))];
  }

  function step(model, delta) {
    const order = readingOrder(model);
    jump(model, order[order.indexOf(model.index) + delta]);
  }

  function summary(model) {
    const { review } = model;
    const content = el('details', { class: 'card rf-plain-disclosure rf-pilot-review-summary', open: '' },
      el('summary', { text: tr('patterns') }));
    if (!review.patterns.length) {
      content.append(el('p', { class: 'hint', text: tr('noPatterns') }));
      return content;
    }
    const list = el('ul', { class: 'rf-pilot-review-patterns' });
    for (const pattern of review.patterns) {
      const reason = pattern.reason || T('未填写理由');
      const line = button('patternCount', () => jump(model, keyIndex(model, pattern.keys)[0], null), {
        text: tr('patternCount', { direction: directionLabel(pattern.direction), count: pattern.count }),
      });
      list.append(el('li', {}, literal('span', reason), line));
    }
    content.append(list);
    return content;
  }

  function groupNav(model, current) {
    const { review } = model;
    const nav = el('nav', { class: 'rf-pilot-review-groups', 'aria-label': tr('groups') });
    for (const group of directions) {
      const keys = review.groups[group] || [];
      const indices = keyIndex(model, keys);
      nav.append(button(group, () => jump(model, indices[0], group), {
        text: tr('groupCount', { group: directionLabel(group), count: keys.length }),
        disabled: indices.length ? null : '',
        'aria-current': current?.direction === group && model.group !== 'flags' ? 'true' : null,
      }));
    }
    const flagged = keyIndex(model, review.flags.map(flag => flag.zotero_key));
    nav.append(button('flags', () => jump(model, flagged[0], 'flags'), {
      text: tr('groupCount', { group: tr('flags'), count: review.counts.flags }),
      disabled: flagged.length ? null : '',
      'aria-current': current?.flag && (!current.direction || model.group === 'flags') ? 'true' : null,
    }));
    return nav;
  }

  function flagsPanel(model) {
    const { flags } = model.review;
    if (!flags.length) return null;
    const panel = el('details', { class: 'card rf-plain-disclosure rf-pilot-review-flags' },
      el('summary', { text: tr('groupCount', { group: tr('flags'), count: model.review.counts.flags }) }));
    const list = el('ul', { class: 'rf-pilot-review-patterns' });
    for (const flag of flags) {
      const position = model.positions.get(flag.zotero_key);
      if (!Number.isInteger(position)) continue;
      const item = model.items[position];
      list.append(el('li', {}, literal('span', item.title || flag.zotero_key),
        button(flag.kind, () => jump(model, position, 'flags'))));
    }
    panel.append(list);
    return panel;
  }

  function comparison(label, decision, reason) {
    return el('section', { class: 'rf-pilot-review-answer' },
      el('h4', { text: tr(label) }),
      el('strong', { text: decisionLabel(decision) }),
      reason ? literal('p', reason) : el('p', { class: 'hint', text: T('未填写理由') }));
  }

  function readingCard(item) {
    return el('article', { class: 'card rf-reader-card', 'aria-labelledby': 'rfPilotReviewItemTitle' },
      el('div', { class: 'rf-pilot-review-markers' },
        item.direction ? el('span', { class: 'chip', text: tr(item.direction + '_detail') }) : null,
        el('span', { class: 'chip', text: tr('tier_' + item.tier) })),
      literal('h3', item.title || item.zotero_key, { id: 'rfPilotReviewItemTitle', class: 'scr-title', tabindex: '-1' }),
      item.authors ? literal('p', item.authors, { class: 'scr-meta rf-reader-meta' }) : null,
      item.journal || item.year || item.doi ? literal('p', [item.journal, item.year, item.doi ? 'DOI: ' + item.doi : '']
        .filter(Boolean).join(' · '), { class: 'scr-meta rf-reader-meta' }) : null,
      item.abstract ? el('details', { class: 'rf-plain-disclosure rf-pilot-review-abstract' },
        el('summary', { text: tr('abstract') }),
        literal('p', item.abstract, { class: 'absbox rf-reader-abstract' })) : null,
      el('div', { class: 'rf-pilot-review-compare' },
        comparison('yourAnswer', item.trainee_decision, item.trainee_reason),
        comparison('goldAnswer', item.gold_decision, item.gold_reason)),
      item.flag ? el('p', { class: 'hint rf-pilot-review-flag', text: tr(item.flag) }) : null);
  }

  async function exportReport(model, trigger, status) {
    if (!isCurrent(model) || model.exporting) return;
    model.exporting = true;
    trigger.disabled = true;
    trigger.setAttribute('aria-busy', 'true');
    status.textContent = tr('exporting');
    try {
      const blob = await api(model.path + '/export', { blob: true });
      if (!isCurrent(model)) return;
      if (!blob.size || !blob.type.includes('wordprocessingml.document')) throw new Error();
      const objectURL = URL.createObjectURL(blob);
      const link = el('a', { href: objectURL, download: 'pilot-review-set' + model.review.set.id + '.docx' });
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(objectURL), 3000);
      model.exportStatus = 'exported';
    } catch (error) {
      if (isCurrent(model)) {
        model.exportStatus = 'exportError';
        model.exportError = error;
      }
    } finally {
      model.exporting = false;
      if (isCurrent(model)) syncExport(model);
    }
  }

  function syncExport(model) {
    const trigger = page.querySelector('#rfPilotReviewExport');
    const status = page.querySelector('#rfPilotReviewExportStatus');
    trigger.disabled = model.exporting;
    trigger.setAttribute('aria-busy', String(model.exporting));
    if (model.exporting) status.textContent = tr('exporting');
    else if (model.exportStatus === 'exportError') status.textContent = errorLabel(model.exportError, 'exportError');
    else status.textContent = model.exportStatus ? tr(model.exportStatus) : '';
  }

  function draw(model) {
    const oldSummary = page.querySelector('.rf-pilot-review-summary');
    const oldFlags = page.querySelector('.rf-pilot-review-flags');
    const bar = el('header', { class: 'rf-reader-bar' },
      el('h2', { id: 'rfPilotReviewTitle', tabindex: '-1', text: tr('title') }),
      button(model ? 'backResults' : 'backTraining', () => returnToResults(model)));
    page.replaceChildren(bar);
    if (!isCurrent(model)) {
      page.append(el('p', { class: 'card hint', text: tr('unavailable') }));
      return;
    }
    remember(model);
    const { items, index, seen, review } = model;
    const item = items[index];
    const stats = el('div', { class: 'rf-pilot-review-stats' },
      el('span', { role: 'status', text: tr('progress', { seen: seen.size, total: review.counts.total }) }),
      items.length ? el('progress', { max: items.length, value: seen.size, 'aria-label': tr('progressLabel') }) : null);
    const patterns = summary(model);
    const flags = flagsPanel(model);
    if (oldSummary) patterns.open = oldSummary.open;
    if (flags && oldFlags) flags.open = oldFlags.open;
    const position = readingOrder(model).indexOf(index);
    const pager = el('nav', { class: 'rf-pilot-review-pager', 'aria-label': tr('pageNavigation') },
      button('previous', () => step(model, -1), { disabled: position === 0 ? '' : null }),
      el('span', { role: 'status', text: tr('position', { current: position + 1, total: items.length }) }),
      button('next', () => step(model, 1), { disabled: position === items.length - 1 ? '' : null }));
    const status = el('span', { id: 'rfPilotReviewExportStatus', class: 'hint', role: 'status' });
    const exportButton = button('export', event => exportReport(model, event.currentTarget, status), {
      id: 'rfPilotReviewExport', class: 'btn b-out sm rf-pilot-review-export',
    });
    page.append(stats, patterns, groupNav(model, item),
      item ? readingCard(item) : el('p', { class: 'card', text: tr('empty') }), flags,
      el('footer', { class: 'rf-reader-footer rf-pilot-review-footer' },
        items.length ? pager : null,
        el('div', { class: 'rf-pilot-review-export-slot' }, exportButton, status)));
    syncExport(model);
  }

  document.addEventListener('keydown', event => {
    if (!active || !isCurrent(active) || event.defaultPrevented || event.altKey || event.ctrlKey ||
        event.metaKey || event.shiftKey || window.RFModalActive?.() ||
        document.body.classList.contains('mobile-nav-open') ||
        event.target.closest('input, textarea, select, [contenteditable], dialog')) return;
    const delta = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (!delta) return;
    event.preventDefault();
    step(active, delta);
  });
  document.addEventListener('reviewflow:workspace-changed', () => {
    if (S.page === route) draw(active);
    else page.replaceChildren();
  });
  document.addEventListener('reviewflow:language-changed', () => {
    if (S.page === route) draw(active);
  });
  document.addEventListener('reviewflow:task-context-changed', () => {
    if (active && active.scope !== scope()) {
      active = null;
      page.replaceChildren();
    }
    if (S.page === route) draw(active);
  });

  window.RFPilotReview = Object.freeze({ open });
})();
