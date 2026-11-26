(() => {
  'use strict';

  const t = (key, args) => T('search_quality.' + key, args);
  const hint = (key, args) => el('p', {class: 'hint', text: t(key, args)});
  const field = (title, input) => el('label', {class: 'rf-strategy-field'}, el('span', {text: title}), input);
  const option = (value, label) => el('option', {value, text: label});
  const select = () => el('select', {class: 'input'});
  const button = (label, onclick) => el('button', {class: 'btn b-out sm', type: 'button', text: label, onclick});
  const controls = (...children) => el('div', {class: 'row'}, children);
  const grid = (...children) => el('div', {class: 'rf-strategy-fields'}, children);
  const plain = (tag, text) => el(tag, {text, translate: 'no'});

  function textOffset(value, line, column) {
    const lines = value.split('\n');
    const row = line - 1;
    if (row < 0 || row >= lines.length) return value.length;
    // The API counts Unicode code points. Textarea selection counts UTF-16 units.
    return lines.slice(0, row).reduce((length, item) => length + item.length + 1, 0)
      + Array.from(lines[row]).slice(0, Math.max(0, column - 1)).join('').length;
  }

  function issueCard(issue, query) {
    const location = t('line_column', {line: issue.line, column: issue.column});
    const message = window.RFServerMessage('search_quality.issue.' + issue.code, issue.params);
    const severity = window.RFServerMessage('search_quality.severity.' + issue.severity) || issue.severity;
    const locate = button(location, () => {
      const value = query.value;
      query.focus();
      query.setSelectionRange(textOffset(value, issue.line, issue.column),
        textOffset(value, issue.end_line ?? issue.line, issue.end_column ?? issue.column + 1));
    });
    const guidance = [issue.suggestion, issue.manual_action].filter(Boolean);
    return el('li', {class: 'card rf-strategy-card'},
      controls(el('span', {class: 'chip', text: severity}), locate),
      el('p', {text: message || guidance[0] || issue.code}),
      issue.line_text ? plain('pre', issue.line_text) : null,
      guidance.length ? el('details', {class: 'rf-plain-disclosure'},
        el('summary', {text: t('server_guidance')}),
        guidance.map(text => plain('p', text))) : null);
  }

  function render(host, {dialects, draft, strategies, databaseLabel, check, copyDraft}) {
    const dialectMap = new Map((dialects || []).map(item => [item.dialect, item]));
    const label = value => T(databaseLabel(value === 'ebscohost' ? 'EBSCOhost' : value));
    const from = select();
    const to = select();
    from.append(option('', t('choose_dialect')), ...[...dialectMap.keys()].map(value => option(value, label(value))));
    from.value = dialectMap.has(draft.dialect) ? draft.dialect : '';
    const query = el('textarea', {class: 'input', rows: '7', required: '', maxlength: '4000',
      spellcheck: 'false', translate: 'no', dir: 'auto'});
    query.value = draft.query || '';
    const saved = select();
    saved.append(option('', t('choose_saved')), ...strategies.map(strategy =>
      option(strategy.id, [strategy.title, label(strategy.database), T('search_strategy.version', {
        id: strategy.id, version: strategy.version,
      })].join(' · '))));
    const form = el('form');
    const notice = el('p', {class: 'hint', role: 'status'});
    const result = el('div');
    const submit = el('button', {class: 'btn b-go', type: 'submit', text: t('check')});
    const updateTargets = () => {
      const targets = dialectMap.get(from.value)?.translate_to || [];
      to.replaceChildren(option('', t(targets.length || !from.value ? 'no_target' : 'no_translation')),
        ...targets.map(value => option(value, label(value))));
      to.value = targets.includes(draft.target_dialect) ? draft.target_dialect : '';
      to.disabled = targets.length === 0;
    };
    const updateInput = () => {
      draft.query = query.value;
      draft.dialect = from.value;
      draft.target_dialect = to.value;
      draft.result = null;
      notice.textContent = '';
      result.replaceChildren();
      submit.disabled = !from.value || !query.value.trim();
    };
    const renderResult = data => {
      const issues = data.issues || [];
      result.replaceChildren(issues.length ? el('ol', {class: 'rf-quality-issues'},
        issues.map(issue => issueCard(issue, query))) : null);
      notice.textContent = t(data.fatal ? 'fix_errors' : issues.length ? 'review_issues' : 'no_issues');
      if (data.target_dialect && !data.translated_draft) result.append(hint('no_draft'));
      const translated = data.translated_draft;
      if (!translated?.query_text || data.fatal || translated.blocked) return;
      result.append(el('section', {class: 'card rf-strategy-card'},
        el('h4', {text: t('draft_title', {database: label(translated.database)})}),
        hint(translated.degraded ? 'degraded_draft' : 'review_draft'),
        plain('pre', translated.query_text),
        button(t('copy_draft'), () => copyDraft(translated.query_text, () => {
          notice.textContent = T('search_strategy.copied');
        }))));
    };
    saved.onchange = () => {
      const strategy = strategies.find(item => String(item.id) === saved.value);
      if (!strategy) return;
      query.value = strategy.query_text;
      from.value = dialectMap.has(strategy.database) ? strategy.database : '';
      draft.target_dialect = '';
      updateTargets();
      updateInput();
      if (!from.value) notice.textContent = t('unsupported_source', {database: label(strategy.database)});
    };
    query.addEventListener('input', () => { saved.value = ''; updateInput(); });
    from.onchange = () => { updateTargets(); updateInput(); };
    to.onchange = updateInput;
    form.onsubmit = event => {
      event.preventDefault();
      if (submit.disabled) return;
      const body = {query: query.value, dialect: from.value, target_dialect: to.value || null};
      draft.result = null;
      result.replaceChildren();
      notice.textContent = '';
      check(body, (_, data) => {
        draft.result = data;
        renderResult(data);
      });
    };
    updateTargets();
    submit.disabled = !from.value || !query.value.trim();
    form.append(
      strategies.length ? field(t('load_saved'), saved) : null,
      grid(field(t('source_dialect'), from), field(t('target_dialect'), to)),
      field(T('检索式'), query), controls(submit));
    host.append(el('h3', {text: t('lint')}), hint('lint_scope'), form, notice, result);
    if (draft.query && draft.dialect && !from.value) {
      notice.textContent = t('unsupported_source', {database: label(draft.dialect)});
    }
    if (draft.result) renderResult(draft.result);
    if (draft.focus) {
      draft.focus = false;
      requestAnimationFrame(() => { if (query.isConnected) query.focus(); });
    }
  }

  window.RFSearchQualityLint = Object.freeze({render});
})();
