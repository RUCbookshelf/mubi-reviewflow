/* Team consensus review of risk of bias (团队共评).
 *
 * The card of the analysis page (in the "data" group, after the personal tool), the notice and the
 * button on top of the personal tool in a team task, the button of the appraisal workspace, and the
 * one word the navigation and the home page ask: is the task on screen a team task, and may the
 * review be shown. Who the one who asks is (a coder, the adjudicator, the task owner, no role) and
 * what they may do come from the server with the catalog of the review; the page does not guess a
 * role. The server's switch is read once when the app is entered (window.AnalysisRobShared.setSwitch).
 * Off: no entry, no notice, no button, and the address of the review leads to the personal tool. An
 * older server, whose /api/runtime has no item for the switch, shows the review.
 *
 * Nothing is asked of the review routes unless the card is the tool on screen and the task is a
 * team task. The address of every request is fixed when its action starts, so a task switch on the
 * way cannot send it to another task.
 *
 * The tab "My assessments" (for the one the catalog says may write assessments): the list of the
 * studies of one result scope with the one who asks's own assessments, the form that records or
 * revises one, the draft of a form that was not saved, the mark of an assessment linked to an older
 * version of its result with the way to update it, one assessment per person per result scope and
 * tool, and the fields marked red when a save is refused. */
(function () {
  'use strict';
  const host = document.getElementById('anJumpTeamRob');
  const personal = document.getElementById('anJumpRob');
  if (!host || !personal) return;
  const registry = window.RFNavigation;
  const TOOL = 'team-rob';
  /* On a real page an element names its tag in localName (or tagName); a page built by hand for a
     test may name it in tag. */
  const tagOf = node => String(node?.localName || node?.tagName || node?.tag || '').toLowerCase();
  const headingOf = card => [...(card.children || [])].find(node => tagOf(node) === 'b') || null;
  const route = () => ({page: 'analysis', group: registry?.tool(TOOL)?.group || 'data', tool: TOOL});
  const errorText = error => window.WorkflowControls?.errorText?.(error) || error?.message || '';

  /* ---------- is the task on screen a team task, and may the review be shown ---------- */
  let switchedOn = true;
  let team = null, teamTaskId = null, teamTicket = 0;
  /* The business role of the task owner when the one who asks is the owner (custom_backend.main,
     GET …/collaboration/business-role): the catalog lets the owner read everything whatever the
     owner's role, so it does not say whether the owner may record a consensus. */
  let ownerRole = null;
  const taskId = () => S?.task?.task_id || null;
  /* true / false once the server said it; null while it has not (yet) said it for the task on screen. */
  const teamTask = () => teamTaskId === taskId() ? team : null;
  const offers = () => switchedOn;
  /* The entry, the notice and the button are shown: the switch is on and the task is a team task. */
  const teamEntry = () => switchedOn && teamTask() === true;
  const base = id => '/api/tasks/' + encodeURIComponent(id);
  async function learnTeam() {
    const id = taskId(), mine = ++teamTicket;
    teamTaskId = id; team = null; ownerRole = null;
    /* Offline there is no team progress to ask; the home page keeps its team panel away as well. */
    if (!id || runtimeMode !== 'server') team = false;
    else {
      const url = base(id) + '/team-progress', roles = base(id) + '/collaboration/business-role';
      try {
        const data = await api(url);
        if (mine !== teamTicket) return;
        team = data?.team === true;
        if (team && data?.owner_user_id !== undefined && String(data.owner_user_id) === String(S?.user?.user_id)) {
          const listed = await api(roles);
          if (mine !== teamTicket) return;
          const own = (listed?.roles || []).find(row => String(row.user_id) === String(S?.user?.user_id));
          ownerRole = own?.role || null;
        }
      } catch (_) {
        /* Not a member, or the team state cannot be confirmed now: nothing of the review is offered. */
        if (mine !== teamTicket) return;
        team = false;
      }
    }
    syncPersonal(); changed();
    if (onScreen()) { draw(); load(); }
  }
  /* The word changed (the task, its being a team task, or the switch): the navigation lists the
     review again and leaves it when it may no longer be shown; the appraisal workspace draws its
     button again. */
  function changed() {
    document.dispatchEvent(new CustomEvent('reviewflow:team-rob-offer-changed', {detail: {task_id: teamTaskId, team}}));
    window.RFAnalysisWorkspace?.refreshOffer?.();
  }

  /* ---------- the personal tool in a team task: the notice and the way to the review ---------- */
  const goButton = el('button', {class: 'btn b-out', type: 'button', id: 'anRobTeamOpen', text: T('robTeam.go_team')});
  goButton.addEventListener('click', open);
  const notice = el('div', {class: 'an-team-notice', id: 'anRobTeamNotice', role: 'note'},
    el('span', {text: T('robTeam.personal_notice')}), goButton);
  const sensitivityNote = el('p', {class: 'hint an-team-note', id: 'anRobTeamSensitivityNote', text: T('robTeam.personal_sensitivity_notice')});
  const sensitivity = document.getElementById('anRobSensitivityPanel');
  function syncPersonal() {
    const away = !teamEntry();
    notice.hidden = away; sensitivityNote.hidden = away;
  }
  (headingOf(personal) || personal).after(notice);
  if (sensitivity) (sensitivity.querySelector('summary') || sensitivity).after(sensitivityNote);
  syncPersonal();

  /* ---------- the card ---------- */
  /* What a tab is called; the tabs a role has. The task owner sees what the adjudicator sees; when
     the owner is an assessor as well, the owner's own assessments come first. */
  const TABS = {mine: 'robTeam.tab_mine', overview: 'robTeam.tab_overview', compare: 'robTeam.tab_compare',
    consensus: 'robTeam.tab_consensus', chart: 'robTeam.tab_chart', sensitivity: 'robTeam.tab_sensitivity', export: 'robTeam.tab_export'};
  const VIEW = ['overview', 'compare', 'consensus', 'chart', 'sensitivity', 'export'];
  const tabsFor = role => role === 'reconciler' ? VIEW
    : role === 'owner' ? (me?.can_submit === true ? ['mine', ...VIEW] : VIEW)
    : role === 'coder' ? ['mine'] : [];
  /* The role the server gave. A member: the catalog says so itself (me.can_reconcile,
     me.can_submit). The owner reads everything whatever the owner's role, so for the owner the
     business role decides between the adjudicator's banner and the owner's. */
  const roleOf = who => !who ? 'none'
    : who.is_owner === true ? (ownerRole === 'reconciler' ? 'reconciler' : 'owner')
    : who.can_reconcile === true ? 'reconciler' : who.can_submit === true ? 'coder' : 'none';
  const BANNERS = {reconciler: 'robTeam.reconciler_banner', owner: 'robTeam.owner_banner', coder: 'robTeam.coder_banner', none: 'robTeam.no_role'};
  const lede = el('p', {class: 'hint', id: 'anTeamRobLede', text: T('robTeam.lede')});
  const banner = el('p', {class: 'an-team-rob-banner', id: 'anTeamRobBanner', role: 'note'});
  const ownerHint = el('p', {class: 'hint', id: 'anTeamRobOwnerHint', hidden: true, text: T('robTeam.owner_assessor_hint')});
  const tabs = el('div', {class: 'an-team-rob-tabs', id: 'anTeamRobTabs', role: 'tablist', 'aria-labelledby': 'anTeamRobLede'});
  const status = el('p', {class: 'hint', id: 'anTeamRobStatus', role: 'status', 'aria-live': 'polite'});
  const panel = el('div', {class: 'an-team-rob-panel', id: 'anTeamRobPanel', role: 'tabpanel', tabindex: '-1'});
  (headingOf(host) || host).after(lede, banner, ownerHint, tabs, status, panel);
  let me = null, known = false, failure = '', loading = false, loadTicket = 0, active = '';
  const onScreen = () => S?.page === 'analysis' && window.RFAnalysisWorkspace?.currentRoute?.().tool === TOOL;
  async function load() {
    if (!onScreen() || !teamEntry() || loading) return;
    /* Both addresses are fixed now: the catalog and, for the one who may write assessments, the list
       of the records (which answers the one who asks's own assessments and nothing of anyone else's). */
    const url = taskApi() + CATALOG, list = taskApi() + RECORDS, mine = ++loadTicket, id = taskId();
    me = null; known = false; failure = ''; loading = true; draw();
    try {
      const data = await api(url);
      if (mine !== loadTicket || id !== taskId()) return;
      me = data?.me || null;
      known = true;
      catalog = data || null;
      if (me?.can_submit === true) {
        try {
          const listed = await api(list);
          if (mine !== loadTicket || id !== taskId()) return;
          records = ownOf(listed, me.username);
        } catch (error) {
          if (mine !== loadTicket || id !== taskId()) return;
          /* The list of the one's own assessments cannot be read: said as it came, and the tabs wait. */
          failure = errorText(error);
        }
      }
    } catch (error) {
      if (mine !== loadTicket || id !== taskId()) return;
      /* Refused for this account: it has no role in the team (the catalog lets coders, the adjudicator
         and the owner in), which is an answer too. Any other answer is said as it came. */
      me = null;
      known = error?.status === 403;
      failure = known ? '' : errorText(error);
    } finally {
      if (mine === loadTicket) loading = false;
    }
    if (mine === loadTicket) draw();
  }
  /* Read the list of the records again (after a conflict): the form on screen keeps what was typed. */
  async function readRecords() {
    const url = taskApi() + RECORDS, id = taskId(), mine = ++loadTicket;
    const listed = await api(url);
    if (mine !== loadTicket || id !== taskId()) return false;
    records = ownOf(listed, me?.username);
    return true;
  }
  function forget() {
    loadTicket++; me = null; known = false; failure = ''; loading = false;
    catalog = null; records = [];
    form = null; baseline = null; scopeChoice = null; draftRead = false; invalid = new Set();
    note = {text: '', reload: false}; formNote = {text: '', reload: false};
  }
  function selectTab(key, focus = false) {
    const keys = tabKeys();
    /* The tab on screen is remembered while there are none (while the server is asked again). */
    if (keys.length) {
      if (!keys.includes(key)) key = keys[0];
      active = key;
      for (const tab of tabs.children) {
        const chosen = tab.dataset.anTeamTab === key;
        tab.setAttribute('aria-selected', String(chosen)); tab.tabIndex = chosen ? 0 : -1;
      }
      panel.setAttribute('aria-labelledby', 'anTeamRobTab-' + key);
      if (focus) tabs.querySelector('#anTeamRobTab-' + key)?.focus();
    }
    drawPanel();
  }
  /* The tabs there are: none while the review may not be shown on this task or the server has not
     said who the one who asks is. */
  const tabKeys = () => teamEntry() && (known || me) && !loading && !failure ? tabsFor(roleOf(me)) : [];
  function drawPanel() {
    panel.replaceChildren(); panel.hidden = true; status.textContent = '';
    /* Loading as well while the server has not yet said whether this is a team task. */
    if (loading || (offers() && teamTask() === null)) { status.textContent = T('robTeam.loading'); return; }
    if (failure) { status.textContent = failure; return; }
    if (!tabKeys().length) return;
    panel.hidden = false;
    if (active === 'mine') drawMine();
    else panel.append(el('p', {class: 'hint', text: T('robTeam.empty')}));
  }
  function draw() {
    if (!onScreen()) return;
    const role = roleOf(me), keys = tabKeys(), answered = teamEntry() && !loading && !failure && (known || me);
    /* The banner says who the one who asks is once the server said it; a member with no role is told so. */
    banner.textContent = answered ? T(BANNERS[role]) : '';
    banner.hidden = !banner.textContent;
    /* The owner is an assessor too: say why the others' assessments stay folded. */
    ownerHint.hidden = !answered || role !== 'owner' || me.can_submit !== true;
    const changedTabs = tabs.dataset.keys !== keys.join(' ');
    if (changedTabs) {
      tabs.replaceChildren(); tabs.dataset.keys = keys.join(' ');
      keys.forEach(key => {
        const tab = el('button', {class: 'an-team-rob-tab', type: 'button', id: 'anTeamRobTab-' + key, role: 'tab',
          'data-an-team-tab': key, 'aria-controls': 'anTeamRobPanel', text: T(TABS[key])});
        tab.addEventListener('click', () => selectTab(key));
        tabs.append(tab);
      });
    }
    /* The tab on screen stays when it is still there; one that is gone gives way to the first. */
    if (!keys.includes(active)) selectTab(keys[0]); else selectTab(active);
  }
  tabs.addEventListener('keydown', event => {
    const tab = event.target.closest?.('[data-an-team-tab]');
    if (!tab) return;
    const keys = tabKeys(), at = keys.indexOf(tab.dataset.anTeamTab);
    let next = null;
    if (event.key === 'ArrowRight') next = keys[(at + 1) % keys.length];
    if (event.key === 'ArrowLeft') next = keys[(at - 1 + keys.length) % keys.length];
    if (event.key === 'Home') next = keys[0];
    if (event.key === 'End') next = keys[keys.length - 1];
    if (next) { event.preventDefault(); selectTab(next, true); }
  });

  /* ---------- the tab of one's own assessments: what follows from the data alone ----------
   * Functions of the catalog, of the one who asks's own records and of the form, with nothing of the
   * page in them. The page script tests cut this block out of the file and run it as it is. */
  const CATALOG = '/analysis/risk-of-bias/v2/shared/catalog';
  const RECORDS = '/analysis/risk-of-bias/v2/shared';
  const sameText = (a, b) => String(a ?? '') === String(b ?? '');
  /* A result scope (comparison × outcome × time point) and a tool are each told apart by three parts. */
  const scopeKey = scope => JSON.stringify([scope.comparison, scope.outcome, scope.timepoint]);
  const toolKey = tool => JSON.stringify([tool.framework, tool.tool_version, tool.variant]);
  const scopeLabel = scope => [scope.comparison, scope.outcome, scope.timepoint].join(' · ');
  const inScope = (row, scope) => !!scope && sameText(row.comparison, scope.comparison)
    && sameText(row.outcome, scope.outcome) && sameText(row.timepoint, scope.timepoint);
  /* The three parts of the tool a key names, back as a tool (null for no key). */
  const toolOfKey = key => {
    const parts = JSON.parse(key || 'null');
    return parts ? {framework: parts[0], tool_version: parts[1], variant: parts[2]} : null;
  };
  const mappingOf = (catalog, tool) => tool ? (catalog?.mappings || []).find(item => toolKey(item) === toolKey(tool)) || null : null;
  const stratumOf = (catalog, key) => (catalog?.strata || []).find(item => scopeKey(item) === key) || null;
  const studyOf = (catalog, study_id) => (catalog?.studies || []).find(item => sameText(item.study_id, study_id)) || null;
  /* The one who asks's own assessments: the list route answers a coder these and nothing else, and
     the owner everyone's, so the owner's own are picked out here all the same. */
  const ownOf = (listed, username) => (Array.isArray(listed?.records) ? listed.records : [])
    .filter(row => row?.record_kind === 'independent' && row.reviewer_id === username);
  /* The results of one study in one result scope, one row per result at its current version (a result
     with several saved versions has several rows in the catalog). */
  const currentResults = (catalog, study_id, scope) => {
    const latest = new Map();
    for (const item of (scope?.results || []).filter(row => sameText(row.study_id, study_id)))
      if (item.is_current || !latest.has(String(item.result_id))) latest.set(String(item.result_id), item);
    return [...latest.values()];
  };
  /* "RoB 2 · 2019-08-22 · 分配效应", "ROBINS-I · 2016", "QUADAS-2 · 2011". */
  const toolLabel = tool => [tool.framework, tool.tool_version, tool.framework === 'RoB 2'
    ? T(tool.variant === 'individually_randomized_parallel_group_starting_and_adhering_effect' ? 'robTeam.variant_starting' : 'robTeam.variant_assignment') : '']
    .filter(Boolean).join(' · ');
  /* One row per study of the result scope, and one more per tool the one who asks assessed it with;
     a study without an assessment of theirs is one row without a record. Their assessments of the
     scope whose study is no longer offered are rows as well. */
  function rowsOf(catalog, mine, scope) {
    if (!scope) return [];
    const own = mine.filter(row => inScope(row, scope));
    const studies = [...new Set((scope.results || []).map(item => String(item.study_id)))];
    for (const row of own) if (!studies.includes(String(row.study_id))) studies.push(String(row.study_id));
    const rows = [];
    for (const study_id of studies) {
      const label = studyOf(catalog, study_id)?.label || study_id;
      const theirs = own.filter(row => String(row.study_id) === study_id).sort((a, b) => toolKey(a).localeCompare(toolKey(b)));
      if (!theirs.length) rows.push({study_id, label, record: null});
      for (const record of theirs) rows.push({study_id, label, record});
    }
    return rows;
  }
  /* Is a record linked to the current version of each of its results? null when it is. Otherwise old
     and now are the versions it links and the current ones, links the links that update it, and
     updatable is false when a result of the record is no longer offered (nothing to update to). */
  function linkState(record, catalog) {
    const offered = (catalog?.strata || []).flatMap(stratum => stratum.results || []);
    let stale = false, updatable = true;
    const old = [], now = [];
    const links = (record.result_links || []).map(link => {
      const current = offered.find(item => item.is_current && sameText(item.result_id, link.result_id)) || null;
      old.push(String(link.effect_version_id));
      /* A result the catalog no longer offers (its study's reports were all archived, or it is gone):
         the assessment is behind, and there is nothing to update it to. */
      if (!current) { updatable = false; stale = true; return null; }
      now.push(String(current.effect_version_id));
      if (!sameText(current.effect_version_id, link.effect_version_id)) stale = true;
      return {result_id: current.result_id, effect_version_id: String(current.effect_version_id)};
    });
    if (!stale) return null;
    return {old, now, updatable, links: updatable ? links : null};
  }
  /* The values of the form. versions: the version of each result a check of that result links (the
     current one for a new assessment, the one the record links when the record is revised). */
  const blankForm = (study_id, scope) => ({editing: null, revision: 0, study_id: study_id === undefined || study_id === null ? '' : String(study_id),
    scope: scope ? scopeKey(scope) : '', tool: '', versions: {}, links: [], report_id: '', locator: '', domains: {},
    overall: {judgement: '', rationale: ''}, hasOverall: true});
  function formOf(record) {
    return {editing: record.record_id, revision: record.revision, study_id: String(record.study_id), scope: scopeKey(record), tool: toolKey(record),
      versions: Object.fromEntries((record.result_links || []).map(link => [String(link.result_id), String(link.effect_version_id)])),
      links: (record.result_links || []).map(link => ({result_id: link.result_id, effect_version_id: String(link.effect_version_id)})),
      report_id: record.source?.report_id || '', locator: record.source?.locator || '',
      domains: Object.fromEntries(Object.entries(record.domains || {}).map(([key, value]) => [key, {
        judgement: value?.status === 'recorded' ? value.judgement || '' : '', rationale: value?.rationale || ''}])),
      overall: {judgement: record.overall?.status === 'recorded' ? record.overall.judgement || '' : '', rationale: record.overall?.rationale || ''},
      hasOverall: !!record.overall && record.overall.status !== 'not_recorded'};
  }
  /* What the form offers to link: every result of the study in the result scope, and the results the
     record links that are no longer offered. latest is the current version the catalog knows (null
     when it no longer offers the result). */
  function linkOptions(form, current) {
    const ids = [...new Set([...current.map(item => String(item.result_id)), ...Object.keys(form.versions)])];
    return ids.map(id => {
      const item = current.find(row => String(row.result_id) === id) || null;
      const effect_version_id = form.versions[id] ?? (item ? String(item.effect_version_id) : '');
      return {result_id: item ? item.result_id : Number(id), effect_version_id, measure: item?.measure || '',
        latest: item ? String(item.effect_version_id) : null,
        current: !!item && sameText(effect_version_id, item.effect_version_id),
        checked: form.links.some(link => sameText(link.result_id, id))};
    }).sort((a, b) => Number(a.result_id) - Number(b.result_id));
  }
  /* The fields a form leaves empty, in the order of the form. A field is named as the form names it:
     study, tool, scope, links, source, then "domain:<assessment domain>" and
     "rationale:<assessment domain>", then overall and overall_rationale. */
  function missingOf(form, mapping) {
    const absent = [];
    if (!form.study_id) absent.push('study');
    if (!mapping) absent.push('tool');
    if (!form.scope) absent.push('scope');
    if (!(form.links || []).length) absent.push('links');
    if (!form.report_id) absent.push('source');
    for (const domain of mapping?.domains || []) {
      const value = form.domains?.[domain.key] || {};
      if (!value.judgement) absent.push('domain:' + domain.key);
      if (!String(value.rationale || '').trim()) absent.push('rationale:' + domain.key);
    }
    if (mapping?.overall_supported) {
      if (!form.overall?.judgement) absent.push('overall');
      if (!String(form.overall?.rationale || '').trim()) absent.push('overall_rationale');
    }
    return absent;
  }
  const fieldParts = field => {
    const at = field.indexOf(':');
    return at < 0 ? [field, ''] : [field.slice(0, at), field.slice(at + 1)];
  };
  /* What is said about an empty field. */
  function complaintOf(field) {
    const [kind, key] = fieldParts(field);
    switch (kind) {
      case 'study': return T('robEditor.required', T('robEditor.study_id'));
      case 'tool': return T('robEditor.required', T('robTeam.tool_version'));
      case 'scope': return T('robEditor.required', T('robTeam.result_scope'));
      case 'links': return T('robEditor.required', T('robTeam.link_results'));
      case 'source': return T('robEditor.required', T('robTeam.source_report'));
      case 'domain': return T('robEditor.domain_judgment', T(key));
      case 'rationale': return T('robEditor.domain_reason', T(key));
      case 'overall': return T('robEditor.required', T('robEditor.overall'));
      case 'overall_rationale': return T('robEditor.overall_required');
      default: return '';
    }
  }
  /* The body that records an assessment. The version of every result link is a string (the contract
     asks for text), and nothing the storage assigns is in it: no record_id, revision, record_kind,
     reviewer_id, consensus_set_id, created_by or updated_by. QUADAS-2 has no overall judgement. */
  function bodyOf(form, mapping, scope) {
    const trimmed = value => String(value ?? '').trim();
    const body = {study_id: form.study_id, comparison: scope.comparison, outcome: scope.outcome, timepoint: scope.timepoint,
      framework: mapping.framework, tool_version: mapping.tool_version, variant: mapping.variant,
      source: {report_id: form.report_id, locator: trimmed(form.locator)},
      result_links: [...form.links].sort((a, b) => Number(a.result_id) - Number(b.result_id))
        .map(link => ({result_id: link.result_id, effect_version_id: String(link.effect_version_id)})),
      domains: {}, overall: null};
    for (const domain of mapping.domains) {
      const value = form.domains?.[domain.key] || {};
      body.domains[domain.key] = {status: 'recorded', judgement: value.judgement, rationale: trimmed(value.rationale)};
    }
    if (mapping.overall_supported) body.overall = {judgement: form.overall.judgement, rationale: trimmed(form.overall.rationale)};
    return body;
  }
  /* What a revision sends: only the fields of the form that differ from the record as it was read
     (result links, source, the assessment domains, the overall judgement). The study, the tool and
     the result scope are not sent: they cannot change in a revision. The domains go whole when one
     of them changed, since a revision replaces them all. */
  function changesOf(record, form, mapping, scope) {
    const body = bodyOf(form, mapping, scope), changes = {};
    const linkSet = links => JSON.stringify((links || []).map(link => [String(link.result_id), String(link.effect_version_id)]).sort());
    if (linkSet(body.result_links) !== linkSet(record.result_links)) changes.result_links = body.result_links;
    const oldSource = {report_id: record.source?.report_id, locator: String(record.source?.locator ?? '').trim()};
    if (JSON.stringify(body.source) !== JSON.stringify(oldSource)) changes.source = body.source;
    let domainsChanged = false;
    for (const [key, value] of Object.entries(body.domains)) {
      const old = record.domains?.[key] || {};
      if (old.status !== value.status || old.judgement !== value.judgement || String(old.rationale ?? '').trim() !== value.rationale) domainsChanged = true;
    }
    if (domainsChanged) changes.domains = body.domains;
    const oldOverall = record.overall?.status === 'recorded'
      ? {judgement: record.overall.judgement, rationale: String(record.overall.rationale ?? '').trim()} : null;
    if (JSON.stringify(body.overall) !== JSON.stringify(oldOverall)) changes.overall = body.overall;
    return changes;
  }
  /* The field a refusal of the server names (custom_backend.rob_shared_api: error_code with the
     details of the contract error in params), or null when it names none. */
  function fieldOfFailure(error) {
    const code = error?.errorCode || '', params = error?.params || {};
    const named = {'study_id': 'study', comparison: 'scope', outcome: 'scope', timepoint: 'scope',
      'source.report_id': 'source', 'source.locator': 'locator',
      'overall.judgement': 'overall', 'overall.rationale': 'overall_rationale'};
    const byPath = () => {
      const path = typeof params.field === 'string' ? params.field : '';
      const domain = /^domains\.(.+)\.(judgement|rationale)$/.exec(path);
      if (domain) return (domain[2] === 'judgement' ? 'domain:' : 'rationale:') + domain[1];
      return named[path] || null;
    };
    const byDomain = () => {
      const key = typeof params.domain === 'string' ? params.domain : (Array.isArray(params.domains) ? params.domains[0] : '');
      return key ? 'domain:' + key : null;
    };
    switch (code) {
      case 'invalid_field': case 'invalid_json_value': return byPath();
      case 'invalid_judgement': return 'domain' in params ? byDomain() : 'overall';
      case 'invalid_domain': case 'invalid_domain_status': case 'unsupported_not_applicable': return byDomain();
      case 'invalid_overall': return 'overall';
      case 'unsupported_framework': case 'unsupported_mapping': case 'immutable_mapping': return 'tool';
      case 'invalid_source': case 'source_unlinked': return 'source';
      case 'result_link_required': case 'invalid_result_link': case 'duplicate_result_link':
      case 'result_version_missing': case 'result_scope_mismatch': case 'run_link_mismatch': return 'links';
      default: return null;
    }
  }
  /* The name of a judgement in the language of the page: the review's own words for the judgements
     of the three tools ("低", "有一些问题", "高"), the common dictionary's for any other. */
  const judgementLabel = value => {
    const key = 'robTeam.judgement_' + String(value).replace(/ /g, '_');
    return typeof window !== 'undefined' && window.RFLang?.has && !window.RFLang.has(key) ? T(value) : T(key);
  };
  /* "结果 17（当前版本：第 2 版） · MD · Chen 2021". */
  const resultLabel = (option, study) => [
    T(option.current ? 'robTeam.result_current' : 'robTeam.result_version', option.result_id, option.effect_version_id),
    option.measure, study].filter(Boolean).join(' · ');
  /* ---------- end of the block the page script tests cut out ---------- */

  /* ---------- the tab of one's own assessments ---------- */
  let catalog = null, records = [], scopeChoice = null, form = null, baseline = null, openerId = '', saving = false, draftRead = false;
  /* The fields found wrong (by the page or by the server): marked red while the form is on screen. */
  let invalid = new Set();
  /* What the status lines say; reload: a conflict was met, so a button to read the list again is offered. */
  let note = {text: '', reload: false}, formNote = {text: '', reload: false};
  const DRAFT = 'rf_team_rob_draft:';
  const draftKey = () => DRAFT + [S?.task?.task_id, S?.user?.user_id, S?.user?.username].join('|');
  const recordOf = id => records.find(row => row.record_id === id) || null;
  /* The result scopes on offer: those of the catalog, then those of the one who asks's assessments
     whose results the catalog no longer lists. */
  function scopeOptions() {
    const strata = [...(catalog?.strata || [])];
    for (const row of records) if (!strata.some(item => inScope(row, item))) strata.push(row);
    return strata;
  }
  const chosenScope = () => scopeOptions().find(item => scopeKey(item) === scopeChoice) || scopeOptions()[0] || null;
  /* The scope of a form: the one it names, or (a record whose scope the catalog no longer lists) the record itself. */
  const scopeFor = open => stratumOf(catalog, open.scope) || recordOf(open.editing) || {comparison: '', outcome: '', timepoint: '', results: []};
  const toolOf = open => toolOfKey(open.tool) || {};
  /* The tool catalog entry of a form: of a new assessment only once a tool of the catalog is chosen.
     A record made with a tool the catalog no longer knows is still revised with its own domains. */
  function mappingFor(open) {
    const tool = toolOf(open), known = mappingOf(catalog, tool);
    if (known || !open.editing) return known;
    return {...tool, overall_supported: open.hasOverall,
      domains: Object.keys(open.domains).map(key => ({key, judgements: [open.domains[key].judgement].filter(Boolean)}))};
  }
  /* The assessment of the one who asks that already covers this study, result scope and tool. */
  const clashOf = (open, scope) => open.editing ? null
    : records.find(row => sameText(row.study_id, open.study_id) && inScope(row, scope) && toolKey(row) === open.tool) || null;
  const dirty = () => !!form && JSON.stringify(form) !== JSON.stringify(baseline);
  /* The draft of a form that was not saved is kept for this task and account while the form is open;
     a form that is what it was when it was opened has none. */
  function persist() {
    try {
      if (dirty()) sessionStorage.setItem(draftKey(), JSON.stringify({form, baseline}));
      else sessionStorage.removeItem(draftKey());
    } catch (_) { /* no storage to keep a draft in: the form stays on screen all the same */ }
    /* The button that gives up the draft is shown only while there is a draft. */
    const discard = byId('anTeamRobDiscard');
    if (discard) discard.hidden = !dirty();
  }
  /* While a save is on its way the buttons of the form wait. */
  function paintSaving() {
    for (const id of ['anTeamRobSave', 'anTeamRobCancel', 'anTeamRobDiscard']) { const button = byId(id); if (button) button.disabled = saving; }
  }
  /* A draft kept for this task and account is put back on screen, once per visit of the card. */
  function restore() {
    draftRead = true;
    let kept = null;
    try { kept = JSON.parse(sessionStorage.getItem(draftKey()) || 'null'); } catch (_) {}
    if (!kept?.form || typeof kept.form.study_id !== 'string' || !kept.baseline) return false;
    if (kept.form.editing && !recordOf(kept.form.editing)) return false;
    if (!kept.form.editing) {
      if (!stratumOf(catalog, kept.form.scope)) kept.form.scope = chosenScope() ? scopeKey(chosenScope()) : kept.form.scope;
      if (!mappingOf(catalog, toolOfKey(kept.form.tool))) { kept.form.tool = ''; kept.form.domains = {}; }
    }
    form = kept.form; baseline = kept.baseline; openerId = 'anTeamRobNew';
    note = {text: T('robEditor.restored'), reload: false};
    return true;
  }
  /* A new assessment links every result of its study in the result scope at the current version and,
     when the study has one report, cites that report. */
  function settle(open) {
    const current = currentResults(catalog, open.study_id, stratumOf(catalog, open.scope));
    open.versions = Object.fromEntries(current.map(item => [String(item.result_id), String(item.effect_version_id)]));
    open.links = current.map(item => ({result_id: item.result_id, effect_version_id: String(item.effect_version_id)}));
    const reports = studyOf(catalog, open.study_id)?.reports || [];
    open.report_id = reports.length === 1 ? reports[0].report_id : '';
    return open;
  }
  const byId = id => panel.querySelector('#' + id);
  const controlOf = name => panel.querySelector('[data-an-team-field="' + name + '"]');
  const markInvalid = name => controlOf(name)?.setAttribute('aria-invalid', 'true');
  const unmark = name => { invalid.delete(name); controlOf(name)?.removeAttribute('aria-invalid'); };
  const focusControl = name => controlOf(name)?.focus();
  const discardAsk = () => RFConfirm({title: 'robTeam.discard_draft', message: T('robTeam.discard_draft_ask'), danger: true});
  /* Open the form on a record (to revise it), or empty for a study of the result scope on screen (or
     for none, when the list's own button is used). opener: the id of the button to come back to. */
  async function openForm(record, studyId, opener = '') {
    if (!catalog || saving) return false;
    /* A form with unsaved changes is on screen: it is given up only on the owner's word. */
    if (form && dirty() && !(await discardAsk())) return false;
    if (!onScreen()) return false;
    const fresh = record ? recordOf(record.record_id) : null;
    if (record && !fresh) return false;
    invalid = new Set(); formNote = {text: '', reload: false};
    /* What was said of an earlier save does not belong to the form that opens now. */
    note = {text: '', reload: false};
    form = fresh ? formOf(fresh) : settle(blankForm(studyId, chosenScope()));
    baseline = JSON.parse(JSON.stringify(form)); openerId = opener; draftRead = true; persist();
    drawMine();
    focusControl(fresh ? 'links' : 'study');
    return true;
  }
  /* Fold the form; what was typed is given up (a draft was kept only while the form was on screen). */
  function fold() {
    const back = openerId;
    form = null; baseline = null; openerId = ''; invalid = new Set(); formNote = {text: '', reload: false};
    persist();
    drawMine();
    (byId(back) || byId('anTeamRobNew'))?.focus();
  }
  async function cancelForm() {
    if (saving || !form) return false;
    if (dirty() && !(await discardAsk())) return false;
    fold();
    return true;
  }
  /* The form goes back to what it was when it was opened and stays on screen. */
  async function discardDraft() {
    if (saving || !form || !dirty() || !(await discardAsk())) return false;
    form = JSON.parse(JSON.stringify(baseline)); invalid = new Set(); formNote = {text: '', reload: false};
    persist(); drawMine();
    focusControl(form.editing ? 'links' : 'study');
    return true;
  }
  /* A revision met a record changed elsewhere: the list is read again. A form with unsaved changes
     gives them up only on the owner's word, and then shows the record as it is now. */
  async function reload() {
    if (saving) return false;
    const open = form;
    if (open && dirty() && !(await discardAsk())) return false;
    const id = taskId();
    try { await readRecords(); } catch (error) { if (id === taskId()) note = {text: errorText(error), reload: false}; }
    if (id !== taskId()) return false;
    if (open && form) {
      invalid = new Set();
      form = formOf(recordOf(open.editing) || open); baseline = JSON.parse(JSON.stringify(form));
      formNote = {text: T('robEditor.editing'), reload: false};
    } else note = {text: '', reload: false};
    persist(); drawMine();
    return true;
  }
  /* "Update to the current version": the same assessment, linked to the current version of each of
     its results, as its next revision. */
  async function relink(record) {
    const state = linkState(record, catalog);
    if (!state?.updatable || saving) return false;
    const id = taskId(), url = taskApi() + RECORDS + '/' + encodeURIComponent(record.record_id) + '?expected_revision=' + record.revision;
    saving = true; note = {text: T('robEditor.saving'), reload: false}; drawMine();
    let done = false;
    try {
      const saved = await api(url, {method: 'PATCH', body: {result_links: state.links}});
      if (id === taskId()) { records = [...records.filter(row => row.record_id !== saved.record_id), saved]; done = true; }
    } catch (error) {
      if (id === taskId()) note = error?.status === 409 ? {text: T('robTeam.reload_conflict'), reload: true} : {text: errorText(error), reload: false};
    } finally { saving = false; }
    if (id !== taskId()) return done;
    if (done) note = {text: T('robEditor.saved_notice'), reload: false};
    drawMine();
    return done;
  }
  function refuse(fields, text) {
    invalid = new Set(fields); formNote = {text, error: true, reload: false};
    drawMine();
    focusControl(fields[0]);
    return false;
  }
  /* Save the form: a new assessment, or the next revision of the record on screen. What was typed
     while the save was on its way stays on screen as a draft of the revision that was saved. */
  async function saveForm() {
    const open = form;
    if (!open || saving) return false;
    const mapping = mappingFor(open), scope = scopeFor(open), absent = missingOf(open, mapping);
    if (absent.length) return refuse(absent, complaintOf(absent[0]));
    const clash = clashOf(open, scope);
    if (clash) return refuse(['tool'], T('robTeam.one_per_scope'));
    const changes = open.editing ? changesOf(recordOf(open.editing), open, mapping, scope) : bodyOf(open, mapping, scope);
    const id = taskId(), sent = JSON.stringify(open);
    const url = taskApi() + RECORDS + (open.editing ? '/' + encodeURIComponent(open.editing) + '?expected_revision=' + open.revision : '');
    saving = true; formNote = {text: T('robEditor.saving'), reload: false}; paintNote('anTeamRobFormStatus', formNote); paintSaving();
    let saved = null, wrong = '';
    try {
      /* A revision that changes nothing sends nothing. */
      saved = open.editing && !Object.keys(changes).length ? recordOf(open.editing)
        : await api(url, open.editing ? {method: 'PATCH', body: changes} : {method: 'POST', body: changes});
      if (id !== taskId()) return true;
      records = [...records.filter(row => row.record_id !== saved.record_id), saved];
    } catch (error) {
      if (id !== taskId()) return false;
      if (error?.status === 409) formNote = {text: T('robTeam.reload_conflict'), reload: true};
      else { wrong = fieldOfFailure(error) || ''; invalid = new Set(wrong ? [wrong] : []); formNote = {text: errorText(error), error: true, reload: false}; }
    } finally { saving = false; paintSaving(); }
    if (saved) {
      const typed = JSON.stringify(open) !== sent;
      open.editing = saved.record_id; open.revision = saved.revision; baseline = JSON.parse(sent);
      note = {text: T('robEditor.saved_notice'), reload: false};
      if (!typed) {
        /* The focus comes back to the row of the assessment. */
        const at = rowsOf(catalog, records, chosenScope()).findIndex(row => row.record?.record_id === saved.record_id);
        openerId = at < 0 ? '' : 'anTeamRobAct-' + at + '-edit';
        fold();
      } else { formNote = {text: T('robEditor.saved_earlier'), reload: false}; persist(); drawMine(); }
      return true;
    }
    drawMine();
    if (wrong) focusControl(wrong);
    return false;
  }
  function paintNote(id, value) {
    const line = byId(id);
    if (!line) return;
    line.replaceChildren();
    if (value.text) line.append(el('span', {class: value.error ? 'an-team-rob-error' : '', text: value.text}));
    if (value.reload) {
      const again = el('button', {class: 'btn b-out sm', type: 'button', id: id + 'Reload', text: T('robTeam.reload')});
      again.addEventListener('click', reload);
      line.append(again);
    }
    line.hidden = !value.text;
  }
  const act = (index, name, key, run) => {
    const button = el('button', {class: 'btn b-out sm', type: 'button', id: 'anTeamRobAct-' + index + '-' + name, text: T(key)});
    button.addEventListener('click', run);
    return button;
  };
  function rowOf(row, index) {
    const record = recordOf(row.record?.record_id) || row.record, state = record ? linkState(record, catalog) : null;
    const status = el('td', {class: 'an-team-rob-state'});
    if (!record) status.textContent = T('robTeam.not_assessed');
    else {
      status.append(el('span', {text: T('robTeam.revision', record.revision)}));
      if (state) {
        const first = state.old.findIndex((version, at) => version !== state.now[at]);
        status.append(el('span', {class: 'an-team-rob-stale', role: 'note', text: ' ' + (state.updatable
          ? T('robTeam.link_stale', state.old[first], state.now[first]) : T('robTeam.pending_version'))}));
      }
    }
    const actions = el('td', {class: 'an-team-rob-act'});
    if (!record) actions.append(act(index, 'start', 'robTeam.start', () => openForm(null, row.study_id, 'anTeamRobAct-' + index + '-start')));
    else {
      actions.append(act(index, 'edit', 'robEditor.edit', () => openForm(record, null, 'anTeamRobAct-' + index + '-edit')));
      if (state?.updatable) actions.append(act(index, 'relink', 'robTeam.relink_current', () => relink(record)));
    }
    return el('tr', {}, el('td', {class: 'an-team-rob-study', translate: 'no', text: row.label}),
      el('td', {class: 'an-team-rob-tool', text: record ? toolLabel(record) : '—'}), status, actions);
  }
  /* The form on screen, built from its values. */
  function renderForm() {
    const host = byId('anTeamRobForm');
    if (!host) return;
    host.replaceChildren(); host.hidden = !form;
    if (!form) return;
    const mapping = mappingFor(form), scope = scopeFor(form), study = studyOf(catalog, form.study_id);
    const current = currentResults(catalog, form.study_id, stratumOf(catalog, form.scope));
    const field = (name, label, control, required = true) => {
      control.setAttribute('data-an-team-field', name);
      if (required) control.setAttribute('aria-required', 'true');
      return el('label', {class: 'an-team-rob-field'}, el('span', {text: label + (required ? ' *' : '')}), control);
    };
    const fixed = (label, text) => el('p', {class: 'an-team-rob-fixed'}, el('span', {text: label + ': '}), el('b', {translate: 'no', text}));
    /* A select of the form. When the choice changes, the form is drawn again from its values (what
       the choice decides follows it) and the focus comes back to the same field. */
    const pick = (value, choices, name, change) => {
      const control = el('select', {class: 'input'});
      control.append(el('option', {value: '', text: T('robTeam.choose')}));
      for (const [option, text] of choices) control.append(el('option', {value: option, translate: 'no', text}));
      control.value = value || '';
      control.addEventListener('change', () => { unmark(name); change(control.value); persist(); renderForm(); focusControl(name); });
      return control;
    };
    host.append(el('b', {text: T(form.editing ? 'robEditor.edit' : 'robEditor.new')}));
    /* In a revision the study, the tool and the result scope cannot change: a different one is another assessment. */
    if (form.editing) host.append(fixed(T('robEditor.study_id'), study?.label || form.study_id));
    else host.append(field('study', T('robEditor.study_id'), pick(form.study_id,
      [...new Set((scope?.results || []).map(item => String(item.study_id)))].map(id => [id, studyOf(catalog, id)?.label || id]),
      'study', value => { form.study_id = value; settle(form); })));
    if (form.editing) host.append(fixed(T('robTeam.tool_version'), toolLabel(toolOf(form))));
    else host.append(field('tool', T('robTeam.tool_version'), pick(form.tool, (catalog?.mappings || []).map(item => [toolKey(item), toolLabel(item)]),
      'tool', value => {
        const chosen = mappingOf(catalog, toolOfKey(value));
        form.tool = chosen ? value : '';
        form.domains = Object.fromEntries(Object.entries(form.domains).filter(([key]) => chosen?.domains.some(domain => domain.key === key)));
      })));
    if (form.editing) host.append(fixed(T('robTeam.result_scope'), scopeLabel(scope)));
    else host.append(field('scope', T('robTeam.result_scope'), pick(form.scope, scopeOptions().map(item => [scopeKey(item), scopeLabel(item)]),
      'scope', value => { form.scope = value; form.study_id = ''; settle(form); })));
    const links = el('div', {class: 'an-team-rob-links', role: 'group', tabindex: '-1', 'data-an-team-field': 'links',
      'aria-label': T('robTeam.link_results'), 'aria-required': 'true'});
    links.append(el('span', {class: 'an-team-rob-label', text: T('robTeam.link_results') + ' *'}));
    for (const option of linkOptions(form, current)) {
      const box = el('input', {type: 'checkbox', value: String(option.result_id)});
      box.checked = option.checked;
      box.addEventListener('change', () => {
        form.links = form.links.filter(link => !sameText(link.result_id, option.result_id));
        if (box.checked) form.links.push({result_id: option.result_id, effect_version_id: option.effect_version_id});
        unmark('links'); persist();
      });
      const line = el('label', {class: 'an-team-rob-check'}, box, el('span', {translate: 'no', text: resultLabel(option, study?.label || form.study_id)}));
      /* A result the record links at an older version than the catalog's current one says so. */
      if (option.latest && !option.current) line.append(el('span', {class: 'an-team-rob-stale', role: 'note',
        text: ' ' + T('robTeam.link_stale', option.effect_version_id, option.latest)}));
      links.append(line);
    }
    host.append(links);
    const reportLabel = item => (item.title || study?.label || form.study_id) + ' (' + item.report_id + ')';
    /* The report a record cites stays a choice when the catalog no longer lists it. */
    const reports = [...(study?.reports || [])];
    if (form.report_id && !reports.some(item => sameText(item.report_id, form.report_id))) reports.push({report_id: form.report_id, title: ''});
    host.append(field('source', T('robTeam.source_report'), pick(form.report_id, reports.map(item => [item.report_id, reportLabel(item)]),
      'source', value => { form.report_id = value; })));
    const locator = el('input', {class: 'input', type: 'text'});
    locator.value = form.locator || '';
    locator.addEventListener('input', () => { form.locator = locator.value; unmark('locator'); persist(); });
    host.append(field('locator', T('robTeam.locator'), locator, false));
    const judgementRow = (name, label, choices, value, put) => {
      const select = el('select', {class: 'input'});
      select.append(el('option', {value: '', text: T('robTeam.choose')}));
      for (const choice of choices) select.append(el('option', {value: choice, text: judgementLabel(choice)}));
      select.value = value || '';
      select.addEventListener('change', () => { put({judgement: select.value}); unmark(name); persist(); });
      return field(name, label, select);
    };
    const rationaleBox = (name, label, value, put) => {
      const box = el('textarea', {class: 'ta', rows: '3'});
      box.value = value || '';
      box.setAttribute('aria-label', label);
      box.addEventListener('input', () => { put({rationale: box.value}); unmark(name); persist(); });
      return field(name, T('robTeam.rationale'), box);
    };
    for (const domain of mapping?.domains || []) {
      const value = () => form.domains[domain.key] || {judgement: '', rationale: ''};
      const name = T(domain.key);
      host.append(el('div', {class: 'an-team-rob-domain'},
        judgementRow('domain:' + domain.key, name, domain.judgements, value().judgement, change => { form.domains[domain.key] = {...value(), ...change}; }),
        rationaleBox('rationale:' + domain.key, name + ' · ' + T('robTeam.rationale'), value().rationale, change => { form.domains[domain.key] = {...value(), ...change}; })));
    }
    if (mapping?.overall_supported) {
      const value = () => form.overall;
      host.append(el('div', {class: 'an-team-rob-domain'},
        judgementRow('overall', T('robEditor.overall'), mapping.judgements.overall, value().judgement, change => { form.overall = {...value(), ...change}; }),
        rationaleBox('overall_rationale', T('robEditor.overall_rationale'), value().rationale, change => { form.overall = {...value(), ...change}; })));
    }
    /* The study, result scope and tool are already assessed by the one who asks: the assessment is revised, not doubled. */
    const clash = clashOf(form, scope);
    if (clash) {
      const line = el('p', {class: 'hint an-team-rob-error', role: 'note', text: T('robTeam.one_per_scope')}, ' ');
      line.append(act(0, 'clash', 'robEditor.edit', () => openForm(recordOf(clash.record_id), null, openerId)));
      host.append(line);
    }
    host.append(el('p', {class: 'hint an-team-rob-note', id: 'anTeamRobFormStatus', role: 'status', 'aria-live': 'polite'}));
    const actions = el('div', {class: 'an-team-rob-actions'});
    const save = el('button', {class: 'btn b-inc', type: 'button', id: 'anTeamRobSave', text: T('robTeam.save')});
    save.addEventListener('click', saveForm); save.disabled = saving;
    const cancel = el('button', {class: 'btn b-out', type: 'button', id: 'anTeamRobCancel', text: T('robTeam.cancel')});
    cancel.addEventListener('click', cancelForm); cancel.disabled = saving;
    actions.append(save, cancel);
    const discard = el('button', {class: 'btn b-out', type: 'button', id: 'anTeamRobDiscard', text: T('robTeam.discard_draft')});
    discard.addEventListener('click', discardDraft);
    discard.hidden = !dirty(); discard.disabled = saving;
    actions.append(discard);
    host.append(actions);
    for (const name of invalid) markInvalid(name);
    paintNote('anTeamRobFormStatus', formNote);
  }
  /* The tab: the result scope on screen, the list, the button of a new assessment and the form. */
  function drawMine() {
    if (!form && !draftRead) restore();
    const scope = chosenScope(), rows = rowsOf(catalog, records, scope), options = scopeOptions();
    const view = el('div', {class: 'an-team-rob-mine', id: 'anTeamRobMine'});
    if (options.length) {
      const choose = el('select', {class: 'input', id: 'anTeamRobScope'});
      for (const item of options) choose.append(el('option', {value: scopeKey(item), translate: 'no', text: scopeLabel(item)}));
      choose.value = scope ? scopeKey(scope) : '';
      choose.addEventListener('change', () => { scopeChoice = choose.value; drawMine(); byId('anTeamRobScope')?.focus(); });
      view.append(el('label', {class: 'an-team-rob-field an-team-rob-scope'}, el('span', {text: T('robTeam.result_scope')}), choose));
    }
    view.append(el('p', {class: 'hint an-team-rob-note', id: 'anTeamRobMineStatus', role: 'status', 'aria-live': 'polite'}));
    if (!options.length) view.append(el('p', {class: 'hint', id: 'anTeamRobNothing', text: T('robTeam.no_results')}));
    else {
      const head = el('tr', {}, ['robEditor.study_id', 'robEditor.framework', 'robTeam.status_col', 'robTeam.actions_col']
        .map(key => el('th', {scope: 'col', text: T(key)})));
      const body = el('tbody');
      rows.forEach((row, index) => body.append(rowOf(row, index)));
      view.append(el('table', {class: 'an-team-rob-list'}, el('thead', {}, head), body));
      const add = el('button', {class: 'btn b-out', type: 'button', id: 'anTeamRobNew', text: T('robEditor.new')});
      add.addEventListener('click', () => openForm(null, '', 'anTeamRobNew'));
      add.disabled = saving;
      view.append(add);
    }
    const host = el('div', {class: 'an-team-rob-form', id: 'anTeamRobForm', tabindex: '-1', hidden: true});
    view.append(host);
    /* The tab is drawn again in place: whatever it showed before goes. */
    const shown = byId('anTeamRobMine');
    if (shown) shown.replaceWith(view); else panel.append(view);
    renderForm();
    paintNote('anTeamRobMineStatus', note);
  }

  /* ---------- what the page tells ---------- */
  document.addEventListener('reviewflow:task-context-changed', () => { forget(); learnTeam(); });
  document.addEventListener('reviewflow:analysis-task-changed', () => { forget(); draw(); });
  /* The role of someone in the team was changed: the banner follows the role. */
  document.addEventListener('reviewflow:team-role-changed', () => { forget(); learnTeam(); });
  document.addEventListener('reviewflow:analysis-view-changed', () => {
    if (!onScreen()) { forget(); return; }
    draw(); load();
  });
  document.addEventListener('reviewflow:analysis-core-loaded', () => { if (onScreen()) load(); });
  document.addEventListener('reviewflow:language-changed', () => {
    lede.textContent = T('robTeam.lede'); ownerHint.textContent = T('robTeam.owner_assessor_hint');
    notice.querySelector('span').textContent = T('robTeam.personal_notice'); goButton.textContent = T('robTeam.go_team');
    sensitivityNote.textContent = T('robTeam.personal_sensitivity_notice');
    tabs.dataset.keys = ''; draw();
  });
  /* Coming back to the analysis page shows the tool that was on screen; leaving it drops what was read. */
  document.addEventListener('reviewflow:workspace-changed', () => {
    if (onScreen()) { draw(); load(); } else forget();
  });

  async function open() {
    if (!teamEntry()) return false;
    if (window.RFWorkspaceShell) await RFWorkspaceShell.navigate(route());
    else if (await go('analysis') !== false && S.page === 'analysis') {
      window.RFAnalysisWorkspace?.applyRoute(route());
      const hash = registry?.href(route());
      if (hash && location.hash !== hash) history.pushState(null, '', hash);
    }
    return onScreen();
  }
  window.AnalysisRobShared = Object.freeze({
    /* The server's switch, read once when the app is entered. Off: the entry, the notice and the
       button go, what was read is dropped and the review on screen gives way to the personal tool. */
    setSwitch(on) {
      switchedOn = on !== false;
      forget(); syncPersonal(); changed(); draw(); load();
    },
    isOn: () => switchedOn,
    /* Is the task on screen a team task: true, false, or null while the server has not said. */
    teamTask,
    /* May the entry, the notice and the button be shown. */
    teamEntry,
    /* The role the server gave to the one who asks: coder, reconciler, owner, none; null until said. */
    role: () => (known || me) ? roleOf(me) : null,
    open,
  });
  learnTeam();
})();
