/* Task reconciliation and frozen exports share one explicit task/mode selection. */
(() => {
  'use strict';
  const mode = document.getElementById('prMetricMode');
  if (!mode) return;

  const scope = () => [S.task?.task_id, S.user?.user_id, S.screener, mode.value].join('|');
  const get = (suffix = '', params = {}, options) => api(taskApi() + '/prisma-metrics' + suffix +
    '?' + new URLSearchParams({mode: mode.value, ...params}), options);
  const node = (tag, text, attrs = {}, ...children) =>
    el(tag, {...attrs, ...(text == null ? {} : {text})}, ...children);
  const note = text => node('p', text, {class: 'hint'});
  const button = (label, onclick) => node('button', T(label), {type: 'button', class: 'btn b-out sm', onclick});
  const manualIds = ['search_hits_reported', 'records_exported'];
  const cellLabels = {
    'included_studies.all': '纳入研究', 'included_reports.all': '纳入综述的报告',
    search_hits_reported: '数据库网页命中数', records_exported: '数据库导出记录数',
    'records_identified.unclassified': '来源类型待核的题录',
    records_identified: '识别题录', duplicates_removed: '去重题录',
    records_screened: '已初筛题录', records_excluded_screening: '初筛排除题录',
    reports_sought: '拟获取全文', reports_not_retrieved: '未取得全文的报告',
    reports_assessed: '已评估全文', reports_excluded_fulltext: '全文排除报告',
    'records_staged.pending_activation': '待激活题录',
    'records_withdrawn.total': '已撤回题录',
    records_parsed: '已解析题录', parse_failed: '解析失败题录',
    'records_parsed.difference_from_exported': '解析数与导出数之差',
  };
  const branches = {db_registry: '数据库与注册平台', other_sources: '其他来源'};
  const statusLabels = {current: '已对账', requires_review: '待复核', incomplete: '待补全'};
  const issueLabels = {
    included_study_pending_confirmation: '纳入报告仍有待归组',
    cell_unknown: '计数待确认',
    retrieval_coverage_incomplete: '部分拟获取的报告尚无检索记录，无法确定未获取的报告数量。',
    cell_uncertain: '该项数量尚未确定。',
    included_study: '纳入研究',
    included_report: '纳入报告',
    report: '报告',
    study: '研究',
    snapshot_requires_review: '请先完成对账。',
    snapshot_expired: '此冻结版本无法还原。',
    stale_cursor: '明细已经变化，请关闭并重新打开。',
    team_partial_completion: '部分成员尚未完成筛选，团队汇总数据暂不完整。',
    library_unavailable: '暂时无法读取部分成员的个人库，团队汇总数据不完整。',
    flow_arithmetic_mismatch: '识别数与去重、去向及活动报告数之和不一致。',
    flow_arithmetic_not_checkable: '识别来源信息不完整，暂时无法核对识别数与各分支计数是否一致。',
    source_type_unknown: '来源类型未确认，识别数无法按分支拆分。',
    provenance_incomplete: '部分记录缺少导入来源，识别数无法与原始题录对账。',
    screening_incomplete: '筛选尚未完成，当前计数仅供起草时参考。',
    not_retrieved_not_recorded: '尚未记录任何检索结果，未获取数未知。',
    parse_failed_unknown: '解析失败数不可计数，保持未知。',
    manual_value_missing: '该项数量需手动填报。',
    title_review_pending: '同名核验尚未完成：重新核验中的记录暂不计入当前筛选数字。',
    not_derived_by_caliber: '该分支未纳入当前计数口径。',
  };
  const cellText = id => {
    const [name, branch] = id.split('.');
    if (cellLabels[id]) return T(cellLabels[id]);
    if (cellLabels[name] && branches[branch]) return T(cellLabels[name]) + ' · ' + T(branches[branch]);
    if (name === 'records_removed_before_screening') return T('筛前移除') + ' · ' + issueText({code: branch});
    return id.replaceAll('_', ' ').replace('.', ' · ');
  };
  const issueText = ({code, message, params} = {}) => {
    message ||= params?.message;
    if (!code) return message || '';
    if (Object.hasOwn(issueLabels, code)) return T(issueLabels[code]);
    const key = 'import_correction.' + code;
    const localized = T(key);
    return localized === key ? message || code.replaceAll('_', ' ') : localized;
  };
  const errorText = error => issueText({code: error.code || error.errorCode, message: error.message});
  const section = node('section', null, {class: 'pr-task-metrics rf-prisma-reconciliation'});
  const controls = node('div', null, {class: 'rf-prisma-actions'});
  const status = node('p', '', {class: 'hint', role: 'status', tabindex: '-1'});
  // Which task the numbers below belong to: the form and figure above may be another task's draft.
  const owner = node('p', '', {class: 'hint rf-prisma-owner'});
  const content = node('div');
  // Figure options of the task: the compact layout is the default; the extended
  // one lists each source and each exclusion reason. The figure is drawn in
  // Chinese or English.
  const layoutSelect = node('select', null, {class: 'input', 'aria-label': T('流程图版式')},
    node('option', T('紧凑版式'), {value: 'compact'}), node('option', T('扩展版式'), {value: 'extended'}));
  const languageSelect = node('select', null, {class: 'input', 'aria-label': T('流程图语言')},
    node('option', T('跟随界面语言'), {value: ''}), node('option', 'English', {value: 'en'}),
    node('option', '中文', {value: 'zh-CN'}));
  const figureOptions = node('div', null, {class: 'rf-prisma-figure-options'},
    node('label', null, {}, node('span', T('流程图版式')), layoutSelect),
    node('label', null, {}, node('span', T('流程图语言')), languageSelect));
  const figureHint = node('p', '', {class: 'hint rf-prisma-figure-hint'});
  const languageHint = node('p', '', {class: 'hint rf-prisma-figure-hint', hidden: ''});
  const figureNote = node('p', '', {class: 'hint rf-prisma-figure-note', role: 'status'});
  const figurePreview = node('img', null, {class: 'rf-prisma-figure'});
  // The block is narrow on wide screens: selecting the small figure opens it large.
  const figureLarge = node('img', null, {class: 'rf-prisma-figure-large'});
  const figureLargeCaption = node('p', '', {class: 'hint'});
  const figureDialog = node('dialog', null, {class: 'rf-prisma-figure-dialog', 'aria-label': T('流程图预览')},
    button('关闭', () => figureDialog.close()), figureLargeCaption, figureLarge);
  const figureOpen = node('button', null, {type: 'button', class: 'rf-prisma-figure-open',
    'aria-label': T('点击图片放大'), hidden: ''}, figurePreview);
  const figureOpenHint = node('p', T('点击图片放大'), {class: 'hint rf-prisma-figure-enlarge', hidden: ''});
  figureOpen.addEventListener('click', () => {
    figureLarge.src = figurePreview.src;
    figureLarge.alt = figurePreview.alt;
    figureLargeCaption.textContent = figurePreview.alt;
    figureDialog.showModal();
  });
  const snapshot = node('input', null, {class: 'input', type: 'text', maxlength: '128', autocomplete: 'off'});
  const snapshotField = node('label', null, {}, node('span', T('冻结版本编号')), snapshot);
  const live = button('查看当前对账', () => load());
  const open = button('打开冻结版本', () => {
    const id = snapshot.value.trim();
    if (!id) { status.textContent = T('请输入冻结版本编号。'); snapshot.focus(); return; }
    load(id);
  });
  const title = node('h3', T('PRISMA 对账与冻结版本'));
  controls.append(live, snapshotField, open);
  section.append(title, controls, status, owner, content, figureDialog);
  mode.closest('.pr-task-metrics').after(section);

  let view;
  let selection;
  let pending;
  const manualDraft = new Map();
  let recordDialog;
  let request = 0;
  const selected = () => selection?.scope === scope() ? selection.params : null;
  const changeSelection = params => {
    if (JSON.stringify(selected()) === JSON.stringify(params)) return;
    selection = params ? {scope: scope(), params} : null;
    document.dispatchEvent(new Event('reviewflow:prisma-export-selection-changed'));
  };
  const sameVersion = (actual, expected) => {
    if (expected && actual !== expected) throw new Error(T('导出版本与所选冻结版本不一致。'));
  };
  const preflightCells = new Set([
    'records_identified', 'duplicates_removed', 'records_screened', 'records_excluded_screening',
    'reports_sought', 'reports_not_retrieved', 'reports_assessed', 'reports_excluded_fulltext',
    'included_reports', 'included_studies', ...manualIds, 'records_staged', 'records_withdrawn',
  ]);
  function mountPreflight() {
    const heading = node('summary', T('prisma_preflight.title'));
    const body = node('div', null, {'aria-live': 'polite'});
    const panel = node('details', null, {class: 'rf-prisma-preflight'}, heading, body);
    let requestId = 0;
    async function refresh() {
      const ticket = ++requestId;
      heading.textContent = T('prisma_preflight.title');
      body.replaceChildren();
      if (!panel.open || !panel.isConnected || !S.task) return;
      const initialScope = scope();
      const params = selected() || {mode: 'reviewer'};
      const active = () => ticket === requestId && panel.open && scope() === initialScope;
      const version = params.snapshot_id
        ? T('冻结版本') + ' · ' + params.snapshot_id : T('prisma_preflight.live');
      body.append(note([S.task.name || S.task.task_id, version,
        T(params.mode === 'team' ? 'Team consolidated outcomes' : 'Current reviewer')].join(' · ')),
        note(T('Loading task metrics…')));
      try {
        const result = await get('', params);
        if (!active()) return;
        sameVersion(result.snapshot_id, params.snapshot_id);
        async function openReconciliation(cellId) {
          const taskScope = scope();
          if (!active() || !await go('prisma') || scope() !== taskScope) return;
          if (mode.value !== params.mode) {
            mode.value = params.mode;
            mode.dispatchEvent(new Event('change'));
          }
          section.scrollIntoView({block: 'start'});
          status.focus({preventScroll: true});
          const loaded = await load(params.snapshot_id);
          const cell = loaded?.result.cells.find(item => item.cell_id === cellId);
          if (cell && view === loaded && scope() === loaded.scope) records(cell, status);
        }
        const metrics = node('dl', null, {class: 'rf-prisma-cells'});
        for (const cell of (result.cells || [])) {
          if (!preflightCells.has(cell.cell_id.split('.')[0])) continue;
          const label = cellText(cell.cell_id);
          const value = cell.value == null ? T('Needs confirmation') : String(cell.value);
          const count = manualIds.includes(cell.cell_id) || cell.value == null
            ? value : button(value, () => openReconciliation(cell.cell_id));
          if (typeof count !== 'string') count.setAttribute('aria-label', label + ' · ' + value);
          metrics.append(node('div', null, {class: 'rf-prisma-cell'},
            node('dt', label), typeof count === 'string' ? node('dd', count) : node('dd', null, {}, count)));
        }
        const issues = (result.issues || []).filter(issue => issue.severity !== 'info');
        body.lastElementChild.remove();
        body.append(note(T(statusLabels[result.review_status] || '待复核')), metrics);
        if (issues.length) body.append(node('ul', null, {class: 'rf-prisma-issues'},
          ...issues.map(issue => node('li', [issue.params?.cell_id && cellText(issue.params.cell_id),
            issueText(issue)].filter(Boolean).join(' · ')))));
        body.append(button('prisma_preflight.details', () => openReconciliation()));
      } catch (error) {
        if (!active()) return;
        body.lastElementChild.remove();
        body.append(note(errorText(error)), button('Retry / refresh', refresh));
      }
    }
    panel.addEventListener('toggle', refresh);
    for (const event of ['prisma-export-selection-changed', 'task-context-changed',
      'correction-committed', 'workflow-changed', 'language-changed']) {
      document.addEventListener('reviewflow:' + event, refresh);
    }
    return panel;
  }
  window.RFPrismaSnapshots = {
    selection: selected,
    sameVersion,
    cellText,
    mountPreflight,
    describe: (id, reviewStatus) => id ? T('冻结版本') + ' · ' + id :
      reviewStatus ? T(statusLabels[reviewStatus] || '待复核') : '',
    exportContext: () => {
      const params = selected();
      const context = params?.snapshot_id ? T('冻结版本') + ' · ' + params.snapshot_id :
        T('当前纳入集合');
      return [context, T(params?.mode === 'team' ? 'Team consolidated outcomes' : 'Current reviewer')].join(' · ');
    },
  };

  function clear() {
    request++;
    figureRequest++;
    pending = null;
    manualDraft.clear();
    recordDialog?.close();
    figureDialog.close();
    snapshot.value = '';
    live.disabled = open.disabled = snapshot.disabled = false;
    content.inert = false;
    view = null;
    if (selection) {
      selection = null;
      document.dispatchEvent(new Event('reviewflow:prisma-export-selection-changed'));
    }
    status.textContent = '';
    owner.textContent = '';
    content.replaceChildren();
  }

  /* ---- The figure of the counts above ----
     The preview and the downloads ask for the same task, snapshot and mode as the
     counts. Without an explicit language the figure follows the interface language;
     it exists in Chinese and English only, so every other interface gets English. */
  const FIGURE_LANGUAGES = {'zh-CN': '中文', en: 'English'};
  const interfaceHasFigure = () => /^(zh|en)([-_]|$)/i.test(String(window.RFLang?.get() || ''));
  const figureLanguage = () => {
    if (languageSelect.value) return languageSelect.value;
    return /^zh([-_]|$)/i.test(String(window.RFLang?.get() || '')) ? 'zh-CN' : 'en';
  };
  const layoutName = () => T(layoutSelect.value === 'extended' ? '扩展版式' : '紧凑版式');
  function syncFigureHints() {
    figureHint.textContent = T(layoutSelect.value === 'extended'
      ? '按来源分列，并列出排除理由与数量、未取得全文数。' : '四个框：识别、初筛、全文评估、纳入。');
    languageHint.textContent = T('流程图只有中文和英文；界面是其他语言时，下载的流程图用英文。');
    languageHint.hidden = !!languageSelect.value || interfaceHasFigure();
  }
  let figureRequest = 0;
  async function showFigure() {
    const current = view, params = selected() || {}, ticket = ++figureRequest;
    const layout = layoutSelect.value, language = figureLanguage();
    const active = () => ticket === figureRequest && current === view;
    figureOpen.hidden = figureOpenHint.hidden = true;
    figureNote.setAttribute('aria-busy','true');
    figureNote.textContent = T('正在载入流程图…');
    globalThis.RFWait?.(figureNote);
    try {
      const response = await api(taskApi() + '/figures/prisma-flow?' +
        new URLSearchParams({format: 'svg', layout, lang: language, ...params}), {response: true});
      sameVersion(response.headers.get('X-ReviewFlow-Snapshot-Id'), params.snapshot_id);
      const svg = await response.text();
      if (!active()) return;
      const caption = [T('流程图预览'), layoutName(), FIGURE_LANGUAGES[language],
        window.RFPrismaSnapshots.exportContext()].join(' · ');
      figurePreview.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
      if (figurePreview.decode) await figurePreview.decode();
      if (!active()) return;
      figureNote.textContent = caption;
      figurePreview.alt = figureNote.textContent;
      figureOpen.hidden = figureOpenHint.hidden = false;
    } catch (error) {
      if (active()) {
        figureNote.textContent = errorText(error);
        figureNote.append(' ', button('重试', () => showFigure()));
      }
    } finally {
      if (active()) figureNote.removeAttribute('aria-busy');
    }
  }
  const refreshFigure = () => { syncFigureHints(); if (view) void showFigure(); };
  layoutSelect.addEventListener('change', refreshFigure);
  languageSelect.addEventListener('change', refreshFigure);
  document.addEventListener('reviewflow:language-changed', refreshFigure);

  async function load(id) {
    if (!S.task) { status.textContent = T('Select a task to import metrics. Manual entry is still available.'); return; }
    const token = ++request, taskScope = scope();
    recordDialog?.close();
    live.disabled = open.disabled = snapshot.disabled = true;
    content.inert = true;
    status.textContent = T('Loading task metrics…');
    try {
      const [result, capabilities] = await Promise.all([
        get('', id ? {snapshot_id: id} : {}),
        id ? null : api(taskApi() + '/review-corrections/capabilities'),
      ]);
      if (request !== token || taskScope !== scope()) return;
      sameVersion(result.snapshot_id, id);
      if (!Array.isArray(result.cells)) throw new Error(T('当前服务暂不支持冻结版本。'));
      view = {result, capabilities, id, scope: taskScope};
      pending = null;
      snapshot.value = id || '';
      changeSelection({mode: result.mode, ...(id ? {snapshot_id: id} : {})});
      render();
      return view;
    } catch (error) {
      if (request === token && taskScope === scope()) status.textContent = errorText(error);
    } finally {
      if (request === token && taskScope === scope()) {
        live.disabled = open.disabled = snapshot.disabled = false;
        content.inert = false;
      }
    }
  }

  function render() {
    const {result, capabilities, id} = view;
    const describe = window.RFPrismaSnapshots.describe;
    status.textContent = describe(id, result.review_status);
    owner.textContent = T('对账对象：当前任务《{0}》。', S.task?.name || S.task?.task_id || '');
    const pinned = button('使用最近确认的版本', () => load(result.snapshot_id));
    const actions = node('div', null, {class: 'rf-prisma-actions', role: 'group', 'aria-label': T('下载流程图')});
    if (!id && result.review_status === 'current' && result.snapshot_id) actions.append(pinned);
    actions.append(node('span', T('下载流程图')));
    for (const format of ['svg', 'png', 'pdf']) actions.append(button(format.toUpperCase(), event => figure(format, event.currentTarget)));
    if (id) {
      actions.append(button('复制版本编号', async () => {
        try {
          await navigator.clipboard.writeText(id);
          if (view?.id === id) status.textContent = T('版本编号已复制。');
        } catch (error) { if (view?.id === id) status.textContent = errorText(error); }
      }));
    }
    content.replaceChildren(figureOptions, figureHint, languageHint, figureNote, figureOpen, figureOpenHint, actions);
    syncFigureHints();
    void showFigure();
    const included = node('dl', null, {class: 'rf-prisma-cells'});
    const details = node('dl', null, {class: 'rf-prisma-cells'});
    for (const cell of result.cells) {
      const label = cellText(cell.cell_id);
      const metric = node('div', null, {class: 'rf-prisma-cell'});
      const value = cell.value == null ? T('Needs confirmation') : String(cell.value);
      const count = manualIds.includes(cell.cell_id) || cell.value == null ?
        node('strong', value) : button(value, event => records(cell, event.currentTarget));
      if (count.tagName === 'BUTTON') count.setAttribute('aria-label', label + ' · ' + value);
      const source = cell.origin === 'manual' ? cell.basis :
        cell.value != null && !cell.certain ? T('待复核') : '';
      metric.append(node('dt', label), node('dd', null, {}, count, source ? note(source) : null));
      (cell.cell_id.startsWith('included_') ? included : details).append(metric);
    }
    content.append(included);
    const issues = node('ul', null, {class: 'rf-prisma-issues'});
    const diagnostic = node('ul', null, {class: 'rf-prisma-issues'});
    for (const issue of result.issues || []) {
      (issue.severity === 'info' ? diagnostic : issues).append(node('li', [issue.params?.cell_id && cellText(issue.params.cell_id),
        issueText(issue)].filter(Boolean).join(' · ')));
    }
    if (issues.childElementCount) content.append(issues);
    if (!id && capabilities?.can_write_task_facts) content.append(freezeForm(result));
    else if (!id && capabilities?.task_fact_block) content.append(note(issueText({code: capabilities.task_fact_block})));
    content.append(node('details', null, {}, node('summary', T('查看全部对账指标')),
      diagnostic.childElementCount ? diagnostic : null, details));
  }

  function freezeForm(result) {
    const form = node('form', null, {class: 'rf-prisma-freeze'});
    const fields = manualIds.map(cellId => {
      const draft = manualDraft.get(cellId);
      const value = node('input', null, {type: 'number', min: '0', step: '1', class: 'input', value: draft?.value});
      const basis = node('input', null, {type: 'text', maxlength: '2000', class: 'input', value: draft?.basis});
      const save = () => manualDraft.set(cellId, {value: value.value, basis: basis.value});
      value.addEventListener('input', save);
      basis.addEventListener('input', save);
      return { cellId, value, basis, row: node('div', null, {class: 'rf-prisma-manual'},
        node('label', null, {}, node('span', cellText(cellId)), value),
        node('label', null, {}, node('span', T('填报依据')), basis)) };
    });
    const add = node('details', null, {}, node('summary', T('补录检索数（可选）')), ...fields.map(field => field.row));
    add.open = fields.some(field => field.value.value || field.basis.value);
    const submit = node('button', T('冻结当前对账版本'), {type: 'submit', class: 'btn b-inc sm'});
    const blockers = node('ul', null, {class: 'rf-prisma-issues', 'aria-live': 'polite'});
    form.append(add, submit, blockers);
    const version = request;
    form.addEventListener('submit', async event => {
      event.preventDefault();
      if (submit.disabled || view?.result !== result || view.scope !== scope()) return;
      const manualCells = [];
      for (const field of fields) {
        const value = field.value.value, basis = field.basis.value.trim();
        if (!value && !basis) continue;
        if (!value || !basis || !Number.isSafeInteger(Number(value))) {
          blockers.replaceChildren(node('li', T('请填写非负整数和依据，或将两项同时留空。')));
          add.open = true;
          (value ? field.basis : field.value).focus();
          return;
        }
        manualCells.push({cell_id: field.cellId, value: Number(value), basis});
      }
      const taskScope = scope(), current = view;
      const body = {context_version: result.context_version, mode: result.mode, manual_cells: manualCells};
      const signature = JSON.stringify(body);
      if (pending?.signature !== signature) pending = {signature, key: crypto.randomUUID()};
      const active = () => scope() === taskScope && view === current;
      const inputs = [submit, live, open, snapshot, ...fields.flatMap(field => [field.value, field.basis])];
      for (const input of inputs) input.disabled = true;
      blockers.replaceChildren();
      try {
        const frozen = await api(taskApi() + '/prisma-metrics/snapshots', {
          method: 'POST', body, idempotencyKey: pending.key,
        });
        if (!active()) return;
        if (!frozen.snapshot_id) throw new Error(T('未收到冻结版本编号。'));
        pending = null;
        manualDraft.clear();
        snapshot.value = frozen.snapshot_id;
        view = {...current, result: frozen, id: frozen.snapshot_id};
        changeSelection({mode: frozen.mode, snapshot_id: frozen.snapshot_id});
        render();
        status.focus();
      } catch (error) {
        if (!active()) return;
        blockers.append(node('li', errorText(error)));
        for (const blocker of error.params?.blockers || []) {
          blockers.append(node('li', [blocker.params?.cell_id && cellText(blocker.params.cell_id),
            issueText(blocker)].filter(Boolean).join(' · ')));
        }
      } finally {
        if (scope() === taskScope && request === version) {
          for (const input of inputs) input.disabled = false;
        }
      }
    });
    return form;
  }

  async function figure(format, trigger) {
    const current = view, params = selected() || {};
    const active = () => current === view && scope() === current.scope;
    const layout = layoutSelect.value, language = figureLanguage();
    trigger.disabled = true;
    try {
      const response = await api(taskApi() + '/figures/prisma-flow?' +
        new URLSearchParams({format, layout, lang: language, ...params}), {response: true});
      sameVersion(response.headers.get('X-ReviewFlow-Snapshot-Id'), params.snapshot_id);
      const blob = await response.blob();
      if (!active()) return;
      // The file name tells the layout and the language when they are not the defaults.
      download(blob, 'prisma-flow' + (layout === 'extended' ? '.extended' : '') +
        (language === 'zh-CN' ? '.zh-CN' : '') + '.' + format);
      status.textContent = [
        window.RFPrismaSnapshots.describe(
          response.headers.get('X-ReviewFlow-Snapshot-Id'), response.headers.get('X-ReviewFlow-Review-Status')),
        layoutName(), FIGURE_LANGUAGES[language]].filter(Boolean).join(' · ');
    } catch (error) { if (active()) status.textContent = errorText(error); }
    finally { trigger.disabled = false; }
  }

  function download(blob, filename) {
    const url = URL.createObjectURL(blob);
    const link = node('a', null, {download: filename, href: url});
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 3000);
  }

  function records(cell, trigger) {
    const current = view;
    const params = {cell_id: cell.cell_id, ...(current.id ? {snapshot_id: current.id} : {})};
    const dialog = node('dialog', null, {class: 'wf-source-dialog rf-prisma-records', 'aria-label': cellText(cell.cell_id)});
    const list = node('ul', null, {class: 'rf-prisma-issues'});
    const message = node('p', '', {role: 'status', class: 'hint'});
    const items = [];
    let cursor;
    const more = button('加载更多', () => loadPage());
    more.hidden = true;
    const close = button('关闭', () => dialog.close());
    const save = button('下载已载入明细 JSON', () => {
      const data = {snapshot_id: current.id, mode: current.result.mode, cell_id: cell.cell_id,
        complete: !cursor, items};
      download(new Blob([JSON.stringify(data, null, 2)], {type: 'application/json'}),
        'prisma-' + current.id + '-records.json');
    });
    save.hidden = true;
    dialog.append(node('h3', cellText(cell.cell_id)), list, message, close, more);
    if (current.id) dialog.append(save);
    document.body.append(dialog);
    dialog.addEventListener('close', () => {
      if (recordDialog === dialog) recordDialog = null;
      dialog.remove();
      if (trigger.isConnected) trigger.focus();
    }, {once: true});
    recordDialog = dialog;
    dialog.showModal();
    loadPage();

    async function loadPage() {
      const active = () => dialog.open && current === view && scope() === current.scope;
      more.disabled = true;
      message.textContent = T('Loading task metrics…');
      try {
        const page = await get('/records', {...params, ...(cursor ? {cursor} : {})});
        if (!active()) return;
        sameVersion(page.snapshot_id, current.id);
        for (const item of page.items) {
          items.push(item);
          list.append(node('li', [issueText({code: item.object_kind}), item.object_id,
            item.reason && issueText({code: item.reason}),
            item.counted === false && T('未计入本格')].filter(Boolean).join(' · ')));
        }
        cursor = page.next_cursor;
        more.hidden = !cursor;
        save.hidden = !items.length;
        message.textContent = list.childElementCount ? '' : T('此计数没有明细记录。');
      } catch (error) {
        if (!active()) return;
        more.hidden = error.code === 'stale_cursor' || !cursor;
        message.textContent = errorText(error);
      } finally { more.disabled = false; }
    }
  }

  mode.addEventListener('change', clear);
  document.addEventListener('reviewflow:task-context-changed', clear);
  const markLiveChanged = () => {
    if (view && !view.id) status.textContent = T('Task data changed. Refresh explicitly to review new metrics.');
  };
  document.addEventListener('reviewflow:correction-committed', markLiveChanged);
  document.addEventListener('reviewflow:workflow-changed', markLiveChanged);
  document.addEventListener('reviewflow:language-changed', () => {
    title.textContent = T('PRISMA 对账与冻结版本');
    live.textContent = T('查看当前对账');
    snapshotField.firstElementChild.textContent = T('冻结版本编号');
    open.textContent = T('打开冻结版本');
    if (view) owner.textContent = T('对账对象：当前任务《{0}》。', S.task?.name || S.task?.task_id || '');
    if (view?.id) render();
  });
})();
