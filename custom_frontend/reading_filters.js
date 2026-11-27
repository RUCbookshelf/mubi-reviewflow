/* Filters the authorized work queue in memory. It has no decision or queue writes. */
(() => {
  'use strict';
  const normalize = value => String(value ?? '').trim().normalize('NFKC').toLowerCase();
  const facets = ['year', 'journal', 'authors', 'item_type', 'doi'];
  const groups = ['contains', 'omits', ...facets];
  const missing = '';
  const title = key => T('reading.filter_' + key);
  const action = (label, onClick, className = 'btn b-out sm') =>
    el('button', {type:'button', class:className, text:label, onclick:onClick});

  function metadata(article) {
    const values = {
      year: [article.year],
      journal: [article.journal],
      authors: String(article.authors ?? '').split(/\s*;\s*/),
      item_type: [article.item_type],
      doi: [article.doi ? 'present' : 'missing']
    };
    for (const field of facets) values[field] = [...new Set(values[field].map(normalize))].filter(Boolean);
    return {
      values,
      fields: [article.title, article.authors, article.year, article.journal, article.doi, article.item_type]
        .filter(Boolean).map(normalize)
    };
  }

  function statusMatches(filter, state) {
    return filter === 'all' || filter === state || (filter === 'pending' && state === 'skip');
  }

  function matches(row, chosen, term = '') {
    const hasText = value => row.fields.some(field => field.includes(value));
    if (term && !hasText(normalize(term))) return false;
    if (chosen.contains.size && ![...chosen.contains.keys()].some(hasText)) return false;
    if ([...chosen.omits.keys()].some(hasText)) return false;
    return facets.every(field => {
      const picked = chosen[field];
      if (!picked.size) return true;
      return row.values[field].length
        ? row.values[field].some(value => picked.has(value))
        : picked.has(missing);
    });
  }

  function optionsByField(rows) {
    const options = Object.fromEntries(facets.map(field => [field, new Map()]));
    for (const {article, values} of rows) {
      const names = {
        year:[article.year], journal:[article.journal], authors:String(article.authors ?? '').split(/\s*;\s*/),
        item_type:[article.item_type], doi:values.doi
      };
      for (const field of facets) {
        const labels = new Map(names[field].map(name => [normalize(name), String(name ?? '').trim()]));
        for (const value of values[field].length ? values[field] : [missing]) {
          const entry = options[field].get(value);
          if (entry) entry.count++;
          else options[field].set(value, {label:labels.get(value), count:1});
        }
      }
    }
    return Object.fromEntries(facets.map(field => [field, [...options[field]].sort((a,b) =>
      field === 'year' ? b[0].localeCompare(a[0], undefined, {numeric:true})
        : b[1].count - a[1].count || a[0].localeCompare(b[0]))]));
  }

  function optionLabel(field, value, label) {
    if (field === 'doi') return title(value);
    return value === missing ? title('missing') : label;
  }

  function mount({stage, workspace, change, reveal, glyph}) {
    const fresh = () => Object.fromEntries(groups.map(field => [field, new Map()]));
    let chosen = fresh();
    let scope;
    let options = optionsByField([]);
    const panel = el('aside', {id:'rf-reading-conditions-' + stage, class:'rf-reading-conditions', hidden:'',
      'aria-labelledby':'rf-reading-conditions-title-' + stage});
    const heading = el('strong',{id:'rf-reading-conditions-title-' + stage,tabindex:'-1'});
    const bar = el('div',{class:'rf-reading-query',hidden:'',role:'region'});
    const expression = el('div',{class:'rf-reading-expression'});
    const result = el('span',{class:'rf-reading-result',role:'status'});
    const trigger = document.getElementById(stage + 'ConditionsToggle');
    const triggerLabel=el('span',{});
    trigger.append(glyph,triggerLabel);
    trigger.addEventListener('click', () => setPanel(panel.hidden));
    trigger.setAttribute('aria-controls',panel.id);
    trigger.setAttribute('aria-expanded','false');
    const close = action('×', () => {setPanel(false); trigger.focus();}, 'btn b-out sm rf-reading-conditions-close');
    const clear = action('', () => {
      for (const field of groups) chosen[field].clear();
      quickSearch.value = '';
      statusSelect.value = 'all';
      redrawOptions();
      change();
      trigger.focus({preventScroll:true});
    }, 'btn b-out sm rf-reading-clear-filters');
    let quickSearch, statusSelect;
    bar.append(result,expression,clear);
    panel.append(el('header',{},heading,close));
    workspace.before(bar);
    workspace.append(panel);
    trigger.hidden = false;
    panel.addEventListener('keydown', event => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        setPanel(false);
        trigger.focus();
      }
    });

    const entries = ['contains','omits'].map(field => {
      const label = el('label',{for:stage + '-filter-' + field});
      const input = el('input',{id:stage + '-filter-' + field,type:'text',class:'input',maxlength:120});
      const add = action('+', () => {
        const value = normalize(input.value);
        if (!value || chosen[field].size >= 20 && !chosen[field].has(value)) return;
        chosen[field].set(value,input.value.trim());
        input.value = '';
        reveal();
        change();
        input.focus({preventScroll:true});
      },'btn b-out sm rf-reading-conditions-add');
      input.addEventListener('keydown', event => {
        if (event.key === 'Enter' && !event.isComposing) {
          event.preventDefault();
          add.click();
        }
      });
      panel.append(el('div',{class:'rf-reading-phrase'},label,el('div',{},input,add)));
      return {field,label,input,add};
    });
    const sections = facets.map(field => {
      const label = el('summary',{});
      const list = el('div',{class:'rf-reading-values'});
      const search = el('input',{class:'input',type:'search',maxlength:120});
      const details = el('details',{},label,search,list);
      search.hidden = field === 'doi';
      search.addEventListener('input', () => redrawSection(section));
      const section = {field,details,label,search,list};
      panel.append(details);
      return section;
    });
    const guidance = el('p',{class:'hint rf-reading-filter-hint'});
    panel.append(guidance);

    function redrawSection({field, search, list}) {
      const available = new Map(options[field]);
      const selected = [...chosen[field]].filter(([value]) => !available.has(value))
        .map(([value,label]) => [value,{label,count:0}]);
      const query = normalize(search.value);
      const visible = [...selected,...options[field]].filter(([value, entry]) =>
        normalize(optionLabel(field,value,entry.label)).includes(query));
      const rows = visible.slice(0,80).map(([value, entry]) => {
        const input = el('input',{type:'checkbox'});
        input.checked = chosen[field].has(value);
        input.addEventListener('change', () => {
          if (input.checked) chosen[field].set(value,entry.label);
          else chosen[field].delete(value);
          reveal();
          change();
        });
        return el('label',{}, input,
          el('span',{text:optionLabel(field,value,entry.label),translate:'no'}),
          el('small',{text:String(entry.count),'aria-hidden':'true'}));
      });
      if (visible.length > rows.length) rows.push(el('p',{class:'hint',text:title('narrow')}));
      if (!rows.length) rows.push(el('p',{class:'hint',text:T('无匹配记录')}));
      list.replaceChildren(...rows);
    }

    function redrawOptions() {
      if (!panel.hidden) sections.forEach(redrawSection);
    }

    function setPanel(open) {
      panel.hidden = !open;
      trigger.setAttribute('aria-expanded',String(open));
      bar.hidden = !open && !expression.childElementCount;
      if (open) {
        redrawOptions();
        heading.focus({preventScroll:true});
      }
    }

    function relabel() {
      const name = title('panel');
      heading.textContent = name;
      triggerLabel.textContent = name;
      close.setAttribute('aria-label',T('关闭'));
      clear.textContent = title('clear');
      bar.setAttribute('aria-label',name);
      guidance.textContent = title('logic');
      for (const {field,label,input,add} of entries) {
        label.textContent = title(field);
        input.placeholder = title('phrase');
        add.setAttribute('aria-label', title('add') + ' · ' + label.textContent);
      }
      for (const {field,label,search} of sections) {
        label.textContent = title(field);
        search.placeholder = title('find');
        search.setAttribute('aria-label',search.placeholder + ' · ' + label.textContent);
      }
      redrawOptions();
    }

    function summarize(count, total, ready, search, status, statusLabel) {
      quickSearch = search;
      statusSelect = status;
      const parts = [];
      const operator = word => el('span',{class:'rf-reading-operator',text:word,translate:'no'});
      const chip = (field, value, remove) => {
        const label = field ? field + ': ' + value : value;
        const node = action('', () => {
          remove();
          redrawOptions();
          change();
          (expression.querySelector('button') || trigger).focus({preventScroll:true});
        }, 'rf-reading-condition-chip');
        node.title = label;
        node.setAttribute('aria-label',title('remove') + ' · ' + label);
        node.append(el('span',{text:label,translate:'no'}),el('span',{text:'×','aria-hidden':'true'}));
        return node;
      };
      const join = node => {
        if (parts.length) parts.push(operator('AND'));
        parts.push(node);
      };
      if (status.value !== 'all') join(chip('',T(statusLabel[status.value]),() => {status.value = 'all';}));
      if (search.value.trim()) join(chip(title('search'),search.value.trim(),() => {search.value = '';}));
      for (const field of groups) {
        if (!chosen[field].size) continue;
        const wrap = el('span',{class:'rf-reading-condition-group'});
        const negative = field === 'omits';
        const grouped = chosen[field].size > 1;
        if (negative) wrap.append(operator('NOT'));
        if (grouped) wrap.append(operator('('));
        for (const [value,label] of chosen[field]) {
          if (wrap.querySelector('button')) wrap.append(operator('OR'));
          wrap.append(chip(negative ? '' : title(field),optionLabel(field,value,label),() => chosen[field].delete(value)));
        }
        if (grouped) wrap.append(operator(')'));
        join(wrap);
      }
      result.textContent = ready ? T('reading.filter_results',count,total) : T('正在载入文献队列…');
      expression.replaceChildren(...parts);
      clear.hidden = !parts.length;
      bar.hidden = panel.hidden && !parts.length;
      trigger.classList.toggle('has-filters', !!parts.length);
    }

    function setRows(rows, nextScope, saved) {
      if (scope !== nextScope) {
        scope = nextScope;
        chosen = fresh();
        for (const field of groups) {
          if (!Array.isArray(saved?.[field])) continue;
          for (const label of saved[field].slice(0,80)) {
            if (typeof label==='string' && label.length<=350) chosen[field].set(normalize(label),label);
          }
        }
        entries.forEach(({input}) => {input.value = '';});
        sections.forEach(({search}) => {search.value = '';});
      }
      options = optionsByField(rows);
      redrawOptions();
    }

    const selection = () => Object.fromEntries(groups.map(field => [field,[...chosen[field].values()]]));
    return {setRows, summarize, relabel, selection, matches:(row,term) => matches(row,chosen,term)};
  }

  window.RFReadingFilters = {mount, metadata, matches, statusMatches};
})();
