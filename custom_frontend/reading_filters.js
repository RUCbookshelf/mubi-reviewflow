/* Filter controls shared by the title/abstract and full-text reading lists. */
(() => {
  'use strict';
  const normalize = value => String(value ?? '').trim().normalize('NFKC').toLowerCase();
  const facets = ['year', 'journal', 'authors', 'item_type', 'doi'];
  /* The groups a page without a server list also works out from the rows its
     source gave: whether the abstract is there, whether the full text is
     available, and the reader's own arbitration reasons. */
  const localFacets = ['abstract_state', 'fulltext_availability', 'arbitration_reason'];
  const filterFields = [...facets, ...localFacets];
  const facetValue = {
    year: article => [article.year],
    journal: article => [article.journal],
    authors: article => String(article.authors ?? '').split(/\s*;\s*/),
    item_type: article => [article.item_type],
    doi: article => [article.doi ? 'present' : 'missing'],
    abstract_state: article => [article.abstract ? 'present' : 'missing'],
    fulltext_availability: article => article.fulltext_available == null ? []
      : [article.fulltext_available ? 'available' : 'unavailable'],
    arbitration_reason: article => {
      const reason = String(article.reason ?? '').trim();
      return reason ? [reason] : [];
    }
  };
  /* A row without a value counts under the missing option of its group — unless
     the group means something the page does not record for every row (whether
     the full text is available, the reader's own reason): those carry no
     missing option at all. */
  const withoutMissing = new Set(['fulltext_availability', 'arbitration_reason']);
  const missing = '';
  const backendField = field => field === 'doi' ? 'doi_presence' : field;
  const fulltextFacets = ['retrieval_state','attachment_state'];
  const title = key => T('reading.filter_' + key);
  /* The tag groups the server counts come with the first filtered answer, after the panel is
     built, so they are told apart from the other groups by their name. A group has one value per
     tag (the tag's id) and one for the reports that carry none of its tags. */
  const isTag = field => field.startsWith('tag:');
  const noTags = 'tag:none';
  const action = (label, onClick, className = 'btn b-out sm') =>
    el('button', {type:'button', class:className, text:label, onclick:onClick});

  function metadata(article) {
    const values = Object.fromEntries(filterFields.map(field =>
      [field, [...new Set(facetValue[field](article).map(normalize))].filter(Boolean)]));
    return {
      values,
      fields: [article.title, article.authors, article.year, article.journal, article.doi, article.item_type]
        .filter(Boolean).map(normalize)
    };
  }

  function statusMatches(filter, state) {
    return filter === 'all' || filter === state || (filter === 'pending' && (state === 'skip' || state === 'draft')) ||
      (filter === 'decided' && state !== 'pending' && state !== 'draft');
  }

  /* The tags a row of a list the page keeps in memory carries (the conflict page): the reader's
     own, read with the list. null while they are not read yet. */
  const tagsOf = row => Array.isArray(row.article?.articleTags) ? row.article.articleTags : null;

  function matches(row, chosen, term = '', inspector = false) {
    const hasText = value => row.fields.some(field => field.includes(value));
    const hasPhrase = inspector ? value =>
      normalize(row.article.title).includes(value) || normalize(row.article.abstract).includes(value) : hasText;
    const tags = tagsOf(row);
    /* The quick search also finds a report by the name of a tag the reader put on it. */
    if (term && !hasText(normalize(term)) && !(tags || []).some(tag => normalize(tag.name).includes(normalize(term)))) return false;
    if (chosen.contains.size && ![...chosen.contains.keys()].some(hasPhrase)) return false;
    if ([...chosen.omits.keys()].some(hasPhrase)) return false;
    /* A tag group of a list the page keeps in memory narrows its rows here: within the group "or"
       (a picked tag, or the reports without a tag of the group that is in use), from group to group
       "and", as the server narrows a list it filters. */
    for (const [field, picked] of Object.entries(chosen)) {
      if (!isTag(field) || !picked?.size) continue;
      const own = (tags || []).filter(tag => tag.group_id === field.slice(4));
      if (own.some(tag => picked.has(tag.tag_id))) continue;
      if (picked.has(noTags) && !own.some(tag => tag.active !== false && tag.group_active !== false)) continue;
      return false;
    }
    return filterFields.every(field => {
      const picked = chosen[field];
      /* A group the page does not carry narrows nothing. */
      if (!picked || !picked.size) return true;
      return row.values[field].length
        ? row.values[field].some(value => picked.has(value))
        : picked.has(missing);
    });
  }

  function optionsByField(rows) {
    const options = Object.fromEntries(filterFields.map(field => [field, new Map()]));
    for (const {article, values} of rows) {
      for (const field of filterFields) {
        const names = field === 'doi' ? values[field] : facetValue[field](article);
        const labels = new Map(names.map(name => [normalize(name), String(name ?? '').trim()]));
        const buckets = values[field].length ? values[field]
          : withoutMissing.has(field) ? [] : [missing];
        for (const value of buckets) {
          const entry = options[field].get(value);
          if (entry) entry.count++;
          else options[field].set(value, {label:labels.get(value), count:1});
        }
      }
    }
    return Object.fromEntries(filterFields.map(field => [field, [...options[field]].sort((a,b) =>
      field === 'year' ? b[0].localeCompare(a[0], undefined, {numeric:true})
        : b[1].count - a[1].count || a[0].localeCompare(b[0]))]));
  }

  function optionLabel(field, value, label) {
    if (isTag(field)) return value === noTags ? T('未添加标签') : label === value ? T('已停用') : label;
    if (field === 'doi') return title(value);
    if (field === 'fulltext_availability') return title('fulltext_' + value);
    if (field === 'attachment_state') return T('workspace.attachment_' + (value || 'unavailable'));
    if (field === 'retrieval_state') return T('workspace.' + (value || 'unrecorded'));
    if (field === 'abstract_state') return title('abstract_' + value);
    return value === missing ? title('missing') : label;
  }

  function mount({stage, workspace, change, reveal, showList, glyph, opened, closed, searchFacet, facetFields}) {
    /* A page may name the extra groups its panel computes on its own rows (the
       conflict page's local ones); a page without it keeps the screening panel. */
    const fields = Array.isArray(facetFields) ? [...facets, ...facetFields]
      : [...facets,'source','abstract_state','exclusion_reason',...(stage==='fulltext'?fulltextFacets:[])];
    const groups = ['contains','omits',...fields];
    const fresh = () => Object.fromEntries(groups.map(field => [field, new Map()]));
    const tagNames = new Map();
    /* The name a group of tags goes by: the task's own name for it. A pick whose tag the server
       has not named yet goes by the word for a tag that is out of use. */
    const tagName = field => tagNames.get(field) || T('标签');
    const fieldTitle = field => isTag(field) ? T('标签') + ' · ' + tagName(field) : title(field);
    let chosen = fresh();
    let scope;
    let options = Object.fromEntries(fields.map(field => [field,[]]));
    let facetTimer;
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
      if (desk) for (const entry of entries) {
        entry.input.value = '';
        entry.live = '';
      }
      quickSearch.value = '';
      statusSelect.value = 'all';
      redrawOptions();
      change();
      trigger.focus({preventScroll:true});
    }, 'btn b-out sm rf-reading-clear-filters');
    let quickSearch, statusSelect;
    const desk = stage === 'arbitration';
    const statusCopy = desk ? el('select', {class:'input', 'aria-label':T('desk.filterStatus')}) : null;
    if (desk) {
      bar.append(expression);
      panel.append(el('header',{},heading,result,close), bar);
      statusCopy.addEventListener('change', () => {
        statusSelect.value = statusCopy.value;
        reveal();
        statusSelect.dispatchEvent(new Event('change'));
      });
      panel.append(el('div', {class:'arb-filter-tools'},
        action('', () => {setPanel(false); trigger.focus({preventScroll:true});}, 'btn arb-back'), clear));
    } else {
      bar.append(result,expression,clear);
      panel.append(el('header',{},heading,close));
      workspace.before(bar);
    }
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
      const input = el('input',{id:stage + '-filter-' + field,type:desk ? 'search' : 'text',class:'input',maxlength:120});
      const entry = {field,label,input,live:''};
      // A phrase in progress filters immediately. The plus button keeps it for a second phrase.
      if (desk) input.addEventListener('input', () => {
        if (entry.live) chosen[field].delete(entry.live);
        const value = normalize(input.value);
        entry.live = '';
        if (value && !chosen[field].has(value) && chosen[field].size < 20) {
          chosen[field].set(value, input.value.trim());
          entry.live = value;
        }
        change();
      });
      const add = action('+', () => {
        const value = normalize(input.value);
        if (!value || chosen[field].size >= 20 && !chosen[field].has(value)) return;
        chosen[field].set(value,input.value.trim());
        entry.live = '';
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
      return Object.assign(entry,{add});
    });
    /* The hint comes last; the sections are put in front of it, also the ones a page adds later. */
    const guidance = el('p',{class:'hint rf-reading-filter-hint'});
    if (desk) panel.append(el('label', {class:'arb-status-filter'}, el('span',{}), statusCopy));
    panel.append(guidance);
    if (desk) panel.append(el('div',{class:'arb-filter-foot'},
      action('', () => { setPanel(false); showList(); }, 'btn b-inc arb-show-list')));
    const yearSelect = desk ? el('select',{class:'input arb-years'}) : null;
    const tagSelect = desk ? el('select',{class:'input arb-tag-filter'}) : null;
    const tagLabel = desk ? el('label',{class:'arb-status-filter'},el('span',{}),tagSelect) : null;
    if (desk) {
      // Quick picks and the multi-select details below share the same maps and counts.
      const pick = (select, fields) => {
        for (const field of fields) chosen[field].clear();
        if (select.value) {
          const [field, value] = JSON.parse(select.value);
          chosen[field].set(value, new Map(options[field]).get(value).label);
        }
        redrawOptions();
        change();
      };
      yearSelect.addEventListener('change', () => pick(yearSelect, ['year']));
      tagSelect.addEventListener('change', () => pick(tagSelect, fields.filter(isTag)));
    }
    function refreshPicks(select, names, all) {
      const choices = [el('option',{value:'',text:T(all)})];
      const selected = [];
      for (const field of names) {
        const group = isTag(field) ? el('optgroup',{label:tagName(field),'data-rf-verbatim':''}) : null;
        if (group) choices.push(group);
        for (const [value,entry] of options[field]) {
          const id = JSON.stringify([field,value]);
          const option = el('option',{value:id,text:optionLabel(field,value,entry.label),translate:'no'});
          if (group) group.append(option); else choices.push(option);
          if (chosen[field].has(value)) selected.push(id);
        }
      }
      if (selected.length > 1) choices.push(el('option',{value:'multiple',disabled:'',text:T('desk.several')}));
      select.replaceChildren(...choices);
      select.value = selected.length > 1 ? 'multiple' : selected[0] || '';
    }
    const nameSection = ({field,label,search}) => {
      label.textContent = fieldTitle(field);
      search.placeholder = title('find');
      search.setAttribute('aria-label',search.placeholder + ' · ' + label.textContent);
    };
    const addSection = field => {
      const label = el('summary',{});
      const list = el('div',{class:'rf-reading-values'});
      const search = el('input',{class:'input',type:'search',maxlength:120});
      const details = el('details',{},label,search,list);
      search.hidden = field === 'doi' || isTag(field);
      search.addEventListener('input', () => {
        clearTimeout(facetTimer);
        facetTimer = setTimeout(() => searchFacet?.(), 240);
        redrawSection(section);
      });
      const section = {field,details,label,search,list};
      nameSection(section);
      guidance.before(details);
      if (desk && field === 'year') guidance.before(yearSelect,tagLabel);
      return section;
    };
    const sections = fields.map(addSection);

    function redrawSection({field, details, search, list}) {
      const focused = list.contains(document.activeElement) ? document.activeElement.dataset.filterValue : null;
      const available = new Map(options[field]);
      const selected = [...chosen[field]].filter(([value]) => !available.has(value))
        .map(([value,label]) => [value,{label,count:0}]);
      const query = normalize(search.value);
      const visible = [...selected,...options[field]].filter(([value, entry]) =>
        normalize(optionLabel(field,value,entry.label)).includes(query));
      const rows = visible.slice(0,80).map(([value, entry]) => {
        const input = el('input',{type:'checkbox'});
        input.dataset.filterValue = value;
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
      /* A page that named its own groups has no use for an empty one: a group
         with no value on any row and nothing picked stays out of sight. */
      if (facetFields) details.hidden = !chosen[field].size && !options[field].length;
      list.replaceChildren(...rows);
      if (focused != null) [...list.querySelectorAll('input')].find(input=>input.dataset.filterValue===focused)
        ?.focus({preventScroll:true});
    }

    function redrawOptions() {
      if (panel.hidden) return;
      sections.forEach(redrawSection);
      if (desk) {
        refreshPicks(yearSelect, ['year'], 'desk.years');
        const tags = fields.filter(isTag);
        tagLabel.hidden = !tags.length;
        if (tags.length) refreshPicks(tagSelect, tags, 'desk.allTags');
      }
    }

    function setPanel(open) {
      const wasOpen = !panel.hidden;
      panel.hidden = !open;
      trigger.setAttribute('aria-expanded',String(open));
      bar.hidden = desk ? !expression.childElementCount : !open && !expression.childElementCount;
      const judge = desk && panel.parentElement?.querySelector('.arb-judge');
      if (judge) judge.hidden = open;
      if (open) {
        redrawOptions();
        heading.focus({preventScroll:true});
        opened?.();
      } else if (wasOpen) closed?.();
    }

    function relabel() {
      const name = title('panel');
      heading.textContent = name;
      triggerLabel.textContent = name;
      if (desk) {
        trigger.title = name;
        panel.querySelector('.arb-back').textContent = T('desk.back');
        panel.querySelector('.arb-show-list').textContent = T('desk.showList');
        panel.querySelector('.arb-status-filter').children[0].textContent = T('desk.filterStatus');
        yearSelect.setAttribute('aria-label', title('year'));
        tagLabel.children[0].textContent = T('desk.tags');
        statusCopy.setAttribute('aria-label', T('desk.filterStatus'));
        if (trigger.nextElementSibling?.classList.contains('rf-corner-label'))
          trigger.nextElementSibling.textContent = name;
      }
      close.setAttribute('aria-label',T('关闭'));
      clear.textContent = title('clear');
      bar.setAttribute('aria-label',name);
      guidance.textContent = desk ? T('desk.onlyList') : title('logic');
      for (const {field,label,input,add} of entries) {
        label.textContent = title(field);
        input.placeholder = desk ? T('desk.term') : title('phrase');
        add.setAttribute('aria-label', title('add') + ' · ' + label.textContent);
      }
      for (const section of sections) nameSection(section);
      redrawOptions();
    }

    function summarize(count, total, ready, search, status, statusLabel, sourceLabel, pendingKey) {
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
      if (sourceLabel) join(el('span',{class:'rf-reading-operator',text:sourceLabel,'data-rf-verbatim':''}));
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
          const entry = desk && entries.find(item => item.field === field && item.live === value);
          wrap.append(chip(negative ? '' : isTag(field) ? tagName(field) : title(field),optionLabel(field,value,label),() => {
            chosen[field].delete(value);
            if (entry) { entry.live = ''; entry.input.value = ''; }
          }));
        }
        if (grouped) wrap.append(operator(')'));
        join(wrap);
      }
      result.textContent = pendingKey ? T(pendingKey) :
        ready ? T(desk ? 'desk.count' : 'reading.filter_results',count,total) : T('正在载入文献队列…');
      if (desk) {
        statusCopy.replaceChildren(...Array.from(status.options, option =>
          el('option',{value:option.value,text:option.textContent})));
        statusCopy.value = status.value;
      }
      expression.replaceChildren(...parts);
      const filtered = parts.length > (sourceLabel ? 1 : 0);
      clear.hidden = !desk && !filtered;
      if (desk) clear.disabled = !filtered;
      bar.hidden = (desk || panel.hidden) && !parts.length;
      trigger.classList.toggle('has-filters', filtered);
    }

    function setRows(rows, nextScope, saved) {
      if (scope !== nextScope) {
        scope = nextScope;
        chosen = fresh();
        for (const field of groups) {
          if (!Array.isArray(saved?.[field])) continue;
          const max = field === 'contains' || field === 'omits' ? 20 : 100;
          for (const label of saved[field].slice(0,max)) {
            if (typeof label==='string' && label.length<=350) chosen[field].set(normalize(label),label);
          }
        }
        /* A tag group narrowed earlier is remembered by the ids of its tags. Its group is only
           known once the server counts the tags, so it is taken along now and shown then. */
        for (const [field, labels] of Object.entries(saved || {})) {
          if (!isTag(field) || groups.includes(field) || !Array.isArray(labels)) continue;
          groups.push(field);
          fields.push(field);
          chosen[field] = new Map();
          for (const id of labels.slice(0,100)) {
            if (typeof id==='string' && id.length<=350) chosen[field].set(normalize(id),id);
          }
        }
        entries.forEach(entry => {entry.input.value = ''; entry.live = '';});
        sections.forEach(({search}) => {search.value = '';});
        /* What was counted for the tag groups belongs to the list that is left: it goes. */
        for (const field of fields) if (isTag(field)) options[field] = [];
      }
      /* The values of the tag groups are not worked out from the rows here: a list the server
         filters gets them from the server, a list kept in memory counts them on its tags
         (setTagFacets). Rows handed over again must not empty them. */
      const local = optionsByField(rows);
      for (const field of fields) if (!isTag(field)) options[field] = local[field] || [];
      redrawOptions();
    }

    /* What is picked in every group. The tags of a tag group go by their ids: that is what the
       remembered list keeps and what a request names. */
    /* A remembered tag the task no longer has (stopped since, or its group was) leaves the
       conditions before the server is asked, so the first request is not refused. It is not put
       back: nothing of the page asks for it again. */
    function pruneTags() {
      const known = window.RFArticleTags?.knownTags?.();
      if (!known) return;
      for (const field of groups) {
        if (!isTag(field)) continue;
        const tags = known.get(field.slice(4));
        for (const id of [...chosen[field].keys()]) {
          /* The pick of the reports without a tag stays as long as the group is in use. */
          const keep = id === noTags ? !!tags : !!tags?.has(id);
          if (!keep) chosen[field].delete(id);
        }
      }
    }
    const selection = () => { pruneTags(); return Object.fromEntries(groups.map(field => [field,
      [...(isTag(field) ? chosen[field].keys() : chosen[field].values())]])); };
    function setFacets(facets) {
      for (const field of fields) {
        if (isTag(field)) continue;
        options[field] = (facets[backendField(field)]?.values || [])
          .map(({value,count}) => [normalize(value),{label:value,count}]);
      }
      redrawOptions();
    }
    /* What the server counted for the tags of each group in use: one section per group, in the
       order of the task. A group that is no longer in use leaves the panel with its picks. */
    function setTagFacets(blocks) {
      const counted = Array.isArray(blocks) ? blocks : [];
      const inUse = new Set();
      for (const block of counted) {
        const field = 'tag:' + block.group_id, known = new Map();
        inUse.add(field);
        tagNames.set(field, block.name);
        for (const tag of block.tags || []) known.set(tag.tag_id, tag.name);
        if (!sections.some(section => section.field === field)) {
          if (!fields.includes(field)) { fields.push(field); groups.push(field); }
          chosen[field] ||= new Map();
          sections.push(addSection(field));
        }
        /* A pick the server no longer counts (its tag is out of use) leaves without a word; the
           pick of the reports without a tag is not a tag and stays. */
        for (const id of [...chosen[field].keys()]) if (id !== noTags && !known.has(id)) chosen[field].delete(id);
        for (const [id, name] of known) if (chosen[field].has(id)) chosen[field].set(id, name);
      }
      for (const field of [...fields]) {
        if (isTag(field) && !inUse.has(field)) {
          fields.splice(fields.indexOf(field), 1);
          groups.splice(groups.indexOf(field), 1);
          delete chosen[field];
          const at = sections.findIndex(one => one.field === field);
          if (at >= 0) { sections[at].details.remove(); sections.splice(at, 1); }
        }
      }
      for (const block of counted) {
        const field = 'tag:' + block.group_id;
        options[field] = [...(block.tags || []).map(tag => [tag.tag_id, {label: tag.name, count: tag.count}]),
          [noTags, {label: '', count: block.untagged}]];
        const section = sections.find(one => one.field === field);
        /* A group something is picked in lies open, so the ticks are in sight. */
        if (chosen[field].size) section.details.open = true;
      }
      redrawOptions();
    }
    function query(search, status) {
      const selected = selection();
      redrawOptions();
      const filters = Object.fromEntries(fields.filter(field=>!isTag(field) && selected[field].length)
        .map(field=>[backendField(field),selected[field]]));
      if (status !== 'all') filters.status = [status === 'skip' ? 'skipped' : status];
      /* Within one group the tags are "or", from group to group "and". Without a pick the request
         has no tag condition at all, as before. */
      const tags = fields.filter(isTag).map(field => [field.slice(4), chosen[field]])
        .filter(([,picked]) => picked.size)
        .map(([group_id,picked]) => ({group_id,
          tag_ids:[...picked.keys()].filter(id=>id!==noTags), untagged:picked.has(noTags)}));
      return {
        query:{text:search.trim(),positive:selected.contains,negative:selected.omits},
        filters,
        ...(tags.length ? {tags:{groups:tags}} : {}),
        facet_query:Object.fromEntries(sections.filter(({field,search})=>!isTag(field) && search.value.trim())
          .map(({field,search})=>[backendField(field),search.value.trim()]))
      };
    }
    const active = () => groups.some(field => chosen[field].size);
    const tagsActive = () => groups.some(field => isTag(field) && chosen[field].size);
    return {setRows, setFacets, setTagFacets, summarize, relabel, selection, query, active, tagsActive,
      isOpen:()=>!panel.hidden, open:()=>setPanel(true), close:()=>setPanel(false), matches:(row,term) => matches(row,chosen,term,desk)};
  }

  window.RFReadingFilters = {mount, metadata, matches, statusMatches};
})();
