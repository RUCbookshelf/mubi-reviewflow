(() => {
  'use strict';

  const t = (key, params) => T('search_quality.' + key, params);
  const text = (tag, value, attrs) => el(tag, {text: value ?? '—', ...attrs});
  const hint = value => text('p', value, {class: 'hint'});
  const row = (...children) => el('div', {class: 'row'}, children);
  const grid = (...children) => el('div', {class: 'rf-strategy-fields'}, children);
  const card = (...children) => el('article', {class: 'card rf-strategy-card'}, children);
  const field = (label, control) => el('label', {class: 'rf-strategy-field'}, text('span', label), control);
  const button = (label, onclick, attrs) => el('button', {
    class: 'btn b-out sm', type: 'button', text: label, onclick, ...attrs,
  });
  const input = (value = '', attrs) => el('input', {class: 'input', value, ...attrs});
  const option = (value, label) => el('option', {value, text: label});
  const select = (choices = [], value) => {
    const control = el('select', {class: 'input'}, choices.map(([key, label]) => option(key, label)));
    if (value != null) control.value = String(value);
    return control;
  };
  const detail = (label, ...children) => el('details', {class: 'rf-plain-disclosure'}, text('summary', label), children);
  const submit = label => button(label, null, {type: 'submit', class: 'btn b-go'});
  const label = (prefix, value) => window.RFServerMessage('search_quality.' + prefix + '.' + value) || value;
  const setVersion = (id, revision) => t('set_version', {id, revision});
  const strategyVersion = ({strategy_id, version}) => T('search_strategy.version', {id: strategy_id, version});

  function endpoint(path, params) {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(params || {})) if (value != null && value !== '') query.set(key, value);
    return query.size ? path + '?' + query : path;
  }

  // The next cursor is valid only for the current filters and underlying records.
  function paged(ctx, path, renderItem, filters = () => ({}), accept = () => true) {
    const list = el('div');
    const status = el('p', {class: 'hint', role: 'status'});
    let cursor = null;
    const more = button(t('more'), () => load(true), {hidden: ''});
    const refresh = button(T('刷新'), () => load());
    const load = async (append = false) => {
      await ctx.run(async () => {
        const params = {...filters(), limit: 20};
        try {
          const data = await ctx.fetch(endpoint(path, {...params, cursor: append ? cursor : null}));
          return {data, append};
        } catch (error) {
          if (!append || error.errorCode !== 'stale_cursor') throw error;
          return {data: await ctx.fetch(endpoint(path, params)), append: false, refreshed: true};
        }
      }, ({data, append, refreshed}) => {
        if (!accept(data)) return;
        cursor = data.next_cursor;
        const cards = data.items.map(renderItem);
        if (!append) list.replaceChildren();
        list.append(...cards);
        more.hidden = !cursor;
        status.textContent = refreshed ? t('stale_cursor') : list.childElementCount ? '' : T('No records yet.');
      });
    };
    return {node: el('div', {}, row(refresh), status, list, more), load};
  }

  window.RFSearchQualityUI = Object.freeze({
    t, text, hint, row, grid, card, field, button, input, option, select, detail, submit, label,
    setVersion, strategyVersion, endpoint, paged,
  });
})();
