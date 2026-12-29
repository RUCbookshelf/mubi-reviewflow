/* ReviewFlow 2.1.5 · Table 1 and Summary of Findings export and judgment. */
(function () {
  'use strict';

  const exportPage = document.querySelector('section[data-p="export"]');
  if (!exportPage || !window.AppraisalWorkspace) return;
  const { canAssess, fileResponse, popup, grid, select, toolsSelect, node, raw, tr, button, field, statusLine } = AppraisalWorkspace;
  const scope = () => [S.task?.task_id, S.taskVersion, S.user?.user_id, S.screener].join('|');
  const components = ['rob', 'inconsistency', 'imprecision', 'publication_bias'];
  const cellNames = ['label', 'n_studies', 'effect', ...components, 'certainty'];
  const formats = ['csv', 'docx'];
  const levels = ['none', 'serious', 'very_serious', 'very_very_serious'];
  const grades = ['high', 'moderate', 'low', 'very_low'];
  const controlsFor = (prefix, options, value) => select(options.map(option => [option, prefix + option]), value);
  const heading = (key, ...children) => node('fieldset', null, {}, tr('legend', key), children);
  const expanded = (key, ...children) => node('details', null, { class: 'rf-plain-disclosure' }, tr('summary', key), children);
  const fields = (...controls) => node('div', null, { class: 'rf-tables-fields' }, controls);
  const resultMessage = (error, fallback) => error?.message || T(fallback);
  const componentLabel = component => 'tables.sof.judgment.component_' + component;
  // E-14：常用信号用可读量显示，完整机器字段仅留在审计披露中。
  const formatEvidence = signal => {
    if (!signal || signal.available === false) return T('tables.polish.no_signal');
    const parts = [], number = value => typeof value === 'number' ? value.toLocaleString(undefined, { maximumSignificantDigits: 4 }) : value;
    if (signal.high_risk_studies != null) parts.push(T('tables.polish.high_risk', signal.high_risk_studies, signal.n_studies ?? '—'));
    if (signal.i2_percent != null) parts.push('I² = ' + number(signal.i2_percent) + '%');
    if (signal.ci_low != null && signal.ci_high != null) parts.push('CI: ' + number(signal.ci_low) + ' – ' + number(signal.ci_high));
    if (signal.ci_width_ratio != null) parts.push(T('tables.polish.ci_width', number(signal.ci_width_ratio)));
    if (signal.p_value != null) parts.push('p = ' + number(signal.p_value));
    if (signal.n_studies != null && signal.high_risk_studies == null) parts.push(T('tables.sof.n_studies') + ': ' + signal.n_studies);
    return parts.join(' · ');
  };

  function choices(items, keyOf, labelOf, changed, ordered = false) {
    const list = node('div', null, { class: 'rf-tables-choices' });
    const empty = tr('p', 'tables.all_by_default', { class: 'hint' });
    const rank = new Map();
    list.append(empty);
    for (const item of items) {
      const key = keyOf(item);
      const check = node('input', null, { type: 'checkbox', value: key });
      const position = node('span', '', { class: 'rf-tables-choice-order' });
      check.addEventListener('change', () => {
        if (check.checked) rank.set(key, position);
        else {
          rank.delete(key);
          position.textContent = '';
        }
        if (ordered) [...rank.values()].forEach((marker, index) => { marker.textContent = String(index + 1); });
        changed();
      });
      list.append(node('label', null, { class: 'rf-tables-choice' }, check, position, raw('span', labelOf(item))));
    }
    return { list, values: () => Array.from(rank.keys()) };
  }

  function table1Preview(data) {
    const names = [T('tables.authors_year'), T('appraisal.article_title'), ...(data.columns || []).map(column => column.column)];
    const rows = (data.rows || []).map(row => [row.authors_year, row.title, ...(data.columns || []).map(column => row.values[column.column])]);
    return node('div', null, {}, grid(names, rows), tr('p', 'tables.empty_cell_footnote', { class: 'hint' }), noteList(data.notes));
  }

  // Only the server's own explanations use this vocabulary. Labels, comparison
  // names, evidence, saved notes and article fields are always supplied verbatim.
  const explain = (key, ...args) => T('tables.polish.note_' + key, ...args);
  const tableExplanations = new Map(Object.entries({
    "空格表示该文献未提取该字段（不填 0、不臆造）。": 'blank',
    "效应：未评价（该任务还没有分析库）。": 'no_database',
    "效应：未评价（还没有已保存的分析条目）。": 'no_entries',
    "效应估计为已保存研究效应的合并结果（模型/区间见参数）；空单元格表示无可用数据，不填 0、不臆造。": 'pooled',
    "降级建议由 grade_assessor 自动生成，仅供研究者参考；研究者可通过判定写回端点把建议或手工判定定稿（留痕）。": 'advice',
    "间接性无法从数据自动推导，未评价，按无降级计入总体置信度。": 'indirect',
    "标记「已判定」的行：四构件与总体置信度以定稿判定为准展示，自动建议保留在明细中并列。": 'final_rows',
    "研究设计未另行指定：总体置信度按 RCT（初始质量=高）计算；可在向导中选择 observational / diagnostic 重算。": 'design',
    "未提供 rob_tool：研究局限性按「未评价」留空。": 'no_tool',
    "仅 1 项研究：展示该研究自身估计与 95% CI，未做合并。": 'single',
    "同一研究的关联报告有评价记录，未自动纳入本行汇总，请核对适用性。": 'related',
    "同一研究的关联报告有评价记录；存在未能确定已选效应来源的研究，请核对汇总与适用性。": 'unclear',
    "关联报告或评价库未能完整读取，相关评价可能未显示。": 'incomplete',
  }));
  const assessmentReasons = new Map(Object.entries({
    "未选择评价工具": 'no_selection',
    "当前来源无可用于汇总的评价": 'no_rating',
    "无可用数据": 'no_data',
    "无效应数据": 'no_effect',
    "仅 1 项研究，未做 GRADE 合成评价": 'one_grade',
    "无已选结果（该分层存在变体但未选定，或选择异常）": 'no_results',
    "无合成结果，需用户手动评估": 'missing_analysis',
    "无置信区间/事件数据，需用户手动评估": 'missing_ci',
    "无发表偏倚检验结果，需用户手动评估": 'missing_bias',
    "待复核：同一样本的报告被挂在不同研究（dependent_inputs_undeclared）": 'dependent',
    'rank correlation needs at least three studies for the asymptotic variance': 'rank',
  }));
  const factorNames = new Map([
    ['研究局限性', 'rob'], ['不一致性', 'inconsistency'],
    ['不精确性', 'imprecision'], ['发表偏倚', 'publication_bias'],
  ]);
  function tableExplanation(note, row) {
    if (RFLang.get() === 'zh-CN') return note;
    const prefix = row ? '「' + row.label + '」' : '';
    if (!note.startsWith(prefix)) return note;
    const source = note.slice(prefix.length);
    const factor = name => T(componentLabel(factorNames.get(name)));
    const reason = text => assessmentReasons.has(text) ? explain(assessmentReasons.get(text)) : text;
    const rendered = tableExplanationBody(source, factor, reason);
    return rendered ? (row ? row.label + ' · ' : '') + rendered : note;
  }

  function tableExplanationBody(source, factor, reason) {
    if (tableExplanations.has(source)) return explain(tableExplanations.get(source));
    let match = /^自动生成于 (\d{4}-\d\d-\d\d)(。|，字段以任务模板为准。)$/.exec(source);
    if (match) return explain(match[2] === '。' ? 'generated' : 'generated_table', match[1]);
    match = /^研究局限性来自评价模块 GRADE 输入聚合（工具：(.+)），多人评价取最严重档。$/.exec(source);
    if (match) return explain('tool', match[1]);
    match = /^评价库暂时不可读，已跳过 (\d+) 个库。$/.exec(source);
    if (match) return explain('skipped', match[1]);
    match = /^研究局限性：(\d+)\/(\d+) 项研究没有可用于汇总的来源评价，降级建议只按已评价的 (\d+) 项研究汇总。$/.exec(source);
    if (match) return explain('few', ...match.slice(1));
    match = /^总体置信度：(.+)未评价，按「无降级」计入（不臆造降级档位）。$/.exec(source);
    if (match) {
      const names = match[1].split('、');
      if (names.every(name => factorNames.has(name))) return explain('unrated', names.map(factor).join(' · '));
    }
    match = /^(.+?)：未评价（(.+)）。$/.exec(source);
    if (match) {
      const field = match[1];
      const title = field === '总体置信度' ? T('tables.sof.judgment.overall') :
        field === '效应估计' ? T('tables.sof.effect') : factorNames.has(field) ? factor(field) : '';
      if (title) return explain('not_rated', title, reason(match[2]));
    }
    match = /^效应选择异常：(.+)（未合并）。$/.exec(source);
    if (match) return explain('selection', reason(match[1]));
    match = /^已判定（(采纳自动建议|人工判定)）：四构件与总体置信度以判定为准，自动建议保留在明细中并列。$/.exec(source);
    if (match) return explain('judged', T(match[1] === '采纳自动建议' ? 'tables.sof.judged_by_adopted' : 'tables.sof.judged_by_manual'));
    const suffix = '其中有记录尚不能转换为风险档位。';
    if (source.endsWith(suffix)) {
      const key = tableExplanations.get(source.slice(0, -suffix.length));
      if (key) return explain(key) + ' ' + explain('ungradable');
    }
    return '';
  }

  function previewCell(key, value) {
    if (!value || RFLang.get() === 'zh-CN') return value;
    if (key === 'effect') return value.replace(/(95% CI \S+) to (?=\S+\)$)/, '$1 – ');
    if (key === 'certainty') {
      const match = /^(高|中|低|极低) ([⊕○]{4})$/.exec(value);
      const levels = { '高':'high', '中':'moderate', '低':'low', '极低':'very_low' };
      return match ? T('appraisal.rating.' + levels[match[1]]) + ' ' + match[2] : value;
    }
    if (!components.includes(key)) return value;
    // Preserve all evidence after the delimiter, including full precision.
    const match = /^(?:(低|严重|非常严重)（(\d+)\/(\d+) 项研究）｜)?(无降级|严重\(-1\)|非常严重\(-2\)|极其严重\(-3\))(｜.*)$/.exec(value);
    if (!match) return value;
    const ratings = { '低':'low', '严重':'serious', '非常严重':'very_serious' };
    const steps = { '无降级':'none', '严重(-1)':'serious', '非常严重(-2)':'very_serious', '极其严重(-3)':'very_very_serious' };
    const risk = match[1] ? explain('risk_count', T('appraisal.rating.' + ratings[match[1]]), match[2], match[3]) + '｜' : '';
    return risk + T('tables.level.' + steps[match[4]]) + match[5];
  }

  function noteList(notes, row) {
    return node('ul', null, { class: 'hint' }, (notes || []).map(line => raw('li', tableExplanation(line, row))));
  }

  function suggestionsBlock(values, overall, showEvidence) {
    const list = node('dl');
    for (const component of components) {
      const value = values?.[component];
      const level = typeof value === 'string' ? value : value?.level;
      const availability = value?.signal?.available;
      const reason = showEvidence ? formatEvidence(value?.signal) : '';
      list.append(tr('dt', componentLabel(component)), node('dd', level && availability !== false ? T('tables.level.' + level) : '', {},
        reason ? raw('small', ' · ' + reason) : null,
        showEvidence && value?.signal ? expanded('原始数据（保留字段名）', raw('pre', JSON.stringify(value.signal, null, 2))) : null));
    }
    list.append(tr('dt', 'tables.sof.judgment.overall'), node('dd', overall ? T('appraisal.rating.' + overall) : ''));
    return list;
  }

  function judgmentBlock(judgment, privileged, allowPrevious = true) {
    const area = node('div', null, {}, tr('span', 'tables.sof.judged', { class: 'chip' }),
      tr('span', judgment.source === 'adopted' ? 'tables.sof.judged_by_adopted' : 'tables.sof.judged_by_manual', { class: 'chip' }),
      suggestionsBlock(judgment.components, judgment.overall, false));
    if (judgment.note) area.append(raw('p', judgment.note));
    if (judgment.decided_at) area.append(raw('time', (typeof formatTaskDate==='function'?formatTaskDate(judgment.decided_at,true):new Date(judgment.decided_at).toLocaleString())));
    const snapshot = judgment.adopted_snapshot;
    if (snapshot) {
      const evidence = privileged && snapshot.evidence_redacted !== true;
      const contents = suggestionsBlock(snapshot.components, snapshot.overall, evidence);
      if (snapshot.initial_design) contents.append(tr('dt', 'tables.sof.design'), tr('dd', 'tables.design.' + snapshot.initial_design));
      if (evidence && snapshot.n_studies != null)
        contents.append(tr('dt', 'tables.sof.n_studies'), raw('dd', snapshot.n_studies));
      if (snapshot.params) {
        const params = snapshot.params;
        if (params.model) contents.append(tr('dt', 'tables.sof.model'), tr('dd', 'tables.model.' + params.model));
        if (params.ci_method) contents.append(tr('dt', 'tables.sof.ci'), tr('dd', 'tables.ci.' + params.ci_method));
        if (params.rob_tool) contents.append(tr('dt', 'appraisal.tool'), raw('dd', params.rob_tool));
      }
      area.append(expanded('tables.sof.judgment.snapshot', contents,
        evidence ? null : tr('p', 'tables.evidence_redacted')));
    }
    if (allowPrevious && judgment.prev)
      area.append(expanded('tables.sof.judgment.prev', judgmentBlock(judgment.prev, privileged, false)));
    return area;
  }

  function openJudgment(row, parameters, wizard) {
    const { dialog, body } = popup('tables.sof.judgment.title');
    const valid = () => wizard.valid() && dialog.open;
    const params = {
      model: parameters.model, ci_method: parameters.ci_method,
      rob_tool: parameters.rob_tool || null, initial_design: parameters.initial_design
    };
    const note = node('textarea', null, { class: 'input', rows: 3, translate: 'no' });
    note.value = row.judgment?.note || '';
    // E-07：来源与已存判定一致；切换来源需独立确认，避免默认值将采纳记录改为人工。
    const originalSource = row.judgment?.source === 'adopted' ? 'adopt' : 'manual';
    const source = controlsFor('tables.sof.judgment.', ['manual', 'adopt'], originalSource);
    const sourceAck = node('input', null, { type: 'checkbox' });
    const sourceNotice = node('label', null, { class: 'rf-tables-choice' }, sourceAck, tr('span', 'tables.polish.source_confirm'));
    sourceNotice.hidden = true;
    const chosen = Object.fromEntries(components.map(component => [
      component, controlsFor('tables.level.', ['', ...levels], row.judgment?.components?.[component] || '')
    ]));
    const overall = select([['', 'tables.level.'], ...grades.map(value => [value, 'appraisal.rating.' + value])], row.judgment?.overall || '');
    const manual = fields(...components.map(key => field(componentLabel(key), chosen[key])), field('tables.sof.judgment.overall', overall));
    manual.hidden = source.value === 'adopt';
    const message = statusLine();
    const save = button('tables.sof.judgment.submit', async () => {
      if (!valid() || save.disabled) return;
      if (row.judgment && source.value !== originalSource && !sourceAck.checked) {
        message.textContent = T('tables.polish.source_confirm');
        return;
      }
      const adopt = source.value === 'adopt';
      const payload = { comparison: row.comparison, outcome: row.outcome, timepoint: row.timepoint, measure: row.measure, note: note.value };
      if (adopt) Object.assign(payload, params, { adopt_from_suggestion: true });
      else {
        payload.components = Object.fromEntries(Object.entries(chosen).filter(([, input]) => input.value).map(([key, input]) => [key, input.value]));
        if (overall.value) payload.overall = overall.value;
      }
      const controls = [source, sourceAck, ...Object.values(chosen), overall, note, save, ...(restore ? [restore] : [])];
      controls.forEach(control => { control.disabled = true; });
      message.textContent = T('tables.generating');
      try {
        await api(wizard.path + '/sof/judgment', { method: 'PUT', body: payload });
        if (!wizard.valid()) return;
        if (dialog.open) dialog.close();
        await wizard.refresh();
      } catch (error) {
        if (valid()) message.textContent = resultMessage(error, 'tables.unavailable');
      } finally {
        controls.forEach(control => { control.disabled = false; });
      }
    }, true);
    const syncSource = () => {
      manual.hidden = source.value === 'adopt';
      sourceNotice.hidden = !row.judgment || source.value === originalSource;
      sourceAck.checked = false;
      message.textContent = '';
    };
    source.addEventListener('change', syncSource);
    // E-18：后端仅支持新版本写回，明确以人工修订恢复上一版值，不冒充快照撤销或清空。
    const restore = row.judgment?.prev ? button('tables.polish.previous_values', () => {
      const previous = row.judgment.prev;
      source.value = 'manual'; syncSource();
      for (const key of components) chosen[key].value = previous.components?.[key] || '';
      overall.value = previous.overall || '';
      note.value = previous.note || '';
      message.textContent = T('tables.polish.previous_loaded');
    }) : null;
    const current = row.detail?.grade;
    body.append(raw('b', row.label),
      tr('h3', 'tables.current_suggestion'),
      suggestionsBlock(current?.suggestions, current?.quality?.final_quality, true),
      field('tables.sof.judgment.source', source), sourceNotice, manual, field('tables.sof.judgment.note', note),
      tr('p', 'tables.sof.judgment.overwrite_hint', { class: 'hint' }),
      row.judgment ? tr('p', 'tables.polish.restore_limit', { class: 'hint' }) : null, restore, message,
      node('div', null, { class: 'row' }, save, button('tables.sof.judgment.cancel', () => dialog.close())));
  }

  function sofPreview(data, params, wizard, privileged) {
    const cols = [T('tables.sof.label'), T('tables.sof.n_studies'), T('tables.sof.effect'),
      ...components.map(key => T(componentLabel(key))), T('tables.sof.judgment.overall')];
    const rows = (data.rows || []).map(row => cellNames.map(key => {
      if (!row.judgment || ![...components, 'certainty'].includes(key)) return previewCell(key, row.cells?.[key] ?? '');
      const value = key === 'certainty' ? row.judgment.overall : row.judgment.components?.[key];
      return node('span', null, {}, tr('span', (key === 'certainty' ? 'appraisal.rating.' : 'tables.level.') + value),
        tr('span', 'tables.sof.judged', { class: 'chip' }));
    }));
    const rowNotes = new Set((data.rows || []).flatMap(row => row.footnotes || []));
    const area = node('div', null, {}, tr('p', 'tables.polish.provenance', { class: 'hint' }),
      button('tables.polish.open_grade', async () => {
        if (window.RFOpenGrade && await window.RFOpenGrade() !== false) wizard.close?.();
      }), grid(cols, rows), noteList((data.footnotes || []).filter(note => !rowNotes.has(note))));
    for (const row of data.rows || []) {
      const audit = node('section', null, { class: 'card rf-tables-audit' }, raw('h3', row.label));
      audit.append(raw('p', row.comparison), noteList(row.footnotes, row));
      const current = row.detail?.grade;
      audit.append(expanded('tables.current_suggestion',
        suggestionsBlock(current?.suggestions, current?.quality?.final_quality, privileged)));
      if (row.judgment) audit.append(judgmentBlock(row.judgment, privileged));
      if (privileged) audit.append(button('tables.sof.judgment.title', () => openJudgment(row, params, wizard)));
      area.append(audit);
    }
    return area;
  }

  function openWizard(sof) {
    if (!S.task) { toast(T('请先选择任务。'), 'warn'); return; }
    const identity = scope(), taskId = S.task.task_id;
    const path = taskApi() + '/tables';
    const resource = path + (sof ? '/sof' : '/characteristics');
    const title = sof ? 'tables.sof.title' : 'tables.table1.title';
    const { dialog, body } = popup(title);
    const status = statusLine(), preview = node('div', null, { class: 'rf-tables-preview' });
    const format = controlsFor('tables.format.', formats, 'csv');
    const valid = () => dialog.open && scope() === identity;
    const formatKey = sof ? 'tables.sof.format' : 'tables.table1.format';
    let payload, privileged = false, busy = false;
    let request = 0;
    const previewButton = button('tables.preview', () => refresh());
    const downloadButton = button('tables.download', () => download(), true);
    const wizard = { path, valid, refresh, close: () => dialog.close() };
    function changed() {
      ++request;
      // E-08：设置变化后保留明确恢复入口，避免无说明的空白。
      preview.replaceChildren(tr('p', 'tables.polish.preview_changed', { class: 'hint', role: 'status' }));
      status.textContent = '';
    }
    async function run(action) {
      if (!valid() || !payload || busy) return;
      const version = ++request;
      const same = () => valid() && version === request;
      busy = true;
      previewButton.disabled = downloadButton.disabled = true;
      status.textContent = T('tables.generating');
      try {
        await action(payload(), same);
        if (same()) status.textContent = '';
      } catch (error) {
        if (same()) {
          status.textContent = resultMessage(error, 'tables.unavailable');
          if (action.name === 'previewRequest')
            preview.replaceChildren(tr('p', 'tables.unavailable', { class: 'hint', role: 'alert' }));
        }
      } finally {
        busy = false;
        previewButton.disabled = downloadButton.disabled = false;
      }
    }
    function refresh() {
      return run(async function previewRequest(body, same) {
        const data = await api(resource + '?detail=1', { method: 'POST', body });
        if (!same()) return;
        preview.replaceChildren(sof ? sofPreview(data, body, wizard, privileged) : table1Preview(data));
      });
    }
    function download() {
      return run((body, same) => fileResponse(resource, { method: 'POST', body },
        (sof ? 'sof-' : 'table1-') + taskId + '.' + body.format, same));
    }
    async function init() {
      body.replaceChildren(status);
      status.textContent = T('tables.generating');
      const formatField = field(formatKey, format);
      try {
        if (sof) {
          const [baseline, canWrite] = await Promise.all([
            api(resource + '?detail=1', { method: 'POST', body: {} }), canAssess()
          ]);
          if (!valid()) return;
          privileged = canWrite;
          const outcomes = [...new Set((baseline.rows || []).map(row => row.outcome))];
          const chosen = choices(outcomes, name => name, name => name, changed);
          const model = controlsFor('tables.model.', ['fixed', 'random', 'random_pm', 'random_reml'], 'fixed');
          const ci = controlsFor('tables.ci.', ['normal', 'hksj'], 'normal');
          const design = controlsFor('tables.design.', ['rct', 'observational', 'diagnostic'], 'rct');
          const settings = fields(field('tables.sof.model', model), field('tables.sof.ci', ci), field('tables.sof.design', design));
          const params = heading('tables.sof.params', settings);
          let rob;
          if (privileged) {
            try {
              const registry = await api(taskApi() + '/appraisal/tools');
              if (!valid()) return;
              if (!registry.available) throw Error(RFServerMessage(registry.message_key, registry.params) || T('appraisal.registry_unavailable'));
              rob = toolsSelect(registry.tools, '', 'tables.rob_none');
              rob.addEventListener('change', changed);
              settings.append(field(componentLabel('rob'), rob));
              params.append(tr('p', 'tables.rob_tool_hint', { class: 'hint' }));
            } catch (error) {
              params.append(raw('p', resultMessage(error, 'appraisal.registry_unavailable')));
            }
          }
          if (!valid()) return;
          [model, ci, design].forEach(control => control.addEventListener('change', changed));
          payload = () => ({ outcomes: chosen.values(), model: model.value, ci_method: ci.value,
            initial_design: design.value, ...(rob?.value ? { rob_tool: rob.value } : {}), format: format.value });
          body.append(heading('tables.sof.outcomes', chosen.list), params, fields(formatField));
          preview.replaceChildren(sofPreview(baseline, payload(), wizard, privileged));
        } else {
          const scheme = await api(taskApi() + '/coding/scheme' + scrQ());
          if (!valid()) return;
          const dimensions = scheme.dimensions || [];
          let numericIds = new Map();
          // The portable scheme omits IDs. Decimal names can match a different
          // dimension's ID, so submit their actual IDs when such names exist.
          const numericName = name => /^\p{Decimal_Number}+$/u.test(name.trim());
          const numericFields = dimensions.filter(item => numericName(item.name));
          if (numericFields.length) {
            const catalog = await api(taskApi() + '/coding/dimensions' + scrQ());
            if (!valid()) return;
            numericIds = new Map(catalog.dimensions.filter(item => numericName(item.name)).map(item => [item.name, item.id]));
            if (numericFields.some(item => !numericIds.has(item.name))) throw Error(T('tables.unavailable'));
          }
          const chosen = choices(dimensions, item => numericIds.get(item.name) ?? item.name, item => item.name, changed, true);
          const inclusion = controlsFor('tables.inclusion.', ['stage1_stage2', 'stage1', 'matrix'], 'stage1_stage2');
          const sort = controlsFor('tables.sort.', ['import_order', 'author_year'], 'import_order');
          [inclusion, sort].forEach(control => control.addEventListener('change', changed));
          payload = () => ({ fields: chosen.values(), inclusion: inclusion.value, sort: sort.value, format: format.value });
          body.append(heading('tables.table1.fields', chosen.list),
            fields(field('tables.table1.inclusion', inclusion), field('tables.table1.sort', sort), formatField));
        }
        status.textContent = '';
        body.append(node('div', null, { class: 'row rf-tables-actions' }, previewButton, downloadButton), status, preview);
      } catch (error) {
        if (!valid()) return;
        status.textContent = resultMessage(error, 'tables.unavailable');
        body.append(tr('p', 'tables.unavailable', { class: 'hint' }), button('重试', init));
      }
    }
    init();
  }

  // E-05 / E-17：供 GRADE 面板互链；保留现有离页草稿守卫。
  window.RFOpenSoFWizard = async () => {
    if (typeof go === 'function' && (await go('export') === false || S.page !== 'export')) return false;
    openWizard(true);
    return true;
  };
  const title = tr('h3', 'tables.title');
  const table1 = button('tables.table1.title', () => openWizard(false));
  const sof = button('tables.sof.title', () => openWizard(true));
  const section = node('section', null, { class: 'card rf-export-tools', id: 'rfTablesEntry' }, title,
    node('div', null, { class: 'rf-export-tool-actions' }, table1, sof));
  (document.getElementById('io-export-panel') || exportPage).append(section);
  document.addEventListener('reviewflow:language-changed', () => {
    title.textContent = T('tables.title');
    table1.textContent = T('tables.table1.title');
    sof.textContent = T('tables.sof.title');
  });
})();
