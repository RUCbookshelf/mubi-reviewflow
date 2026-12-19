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
 * tool, and the fields marked red when a save is refused.
 *
 * The tabs of the adjudicator and of the task owner (the progress, the comparison): the list of the
 * records answers them every record. The progress is one row per study in each result scope, with a
 * column per assessor and the state of the row (waiting, ready, done, blocked, stale); the
 * comparison puts the assessments of one row side by side, a line per assessment domain, and marks
 * the lines whose judgements differ. All of it follows from the records on the page; nothing else
 * is asked of the server. The owner who is an assessor as well is shown the owner's own assessments
 * only until the owner asks for everyone's. */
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
    /* Asked again for the task on screen (a role in the team changed): what the server said of it
       stays until the answer comes, and nothing of the card is emptied meanwhile. Another task
       starts with nothing. */
    if (teamTaskId !== id) { teamTaskId = id; team = null; ownerRole = null; }
    /* Offline there is no team progress to ask; the home page keeps its team panel away as well. */
    if (!id || runtimeMode !== 'server') team = false;
    else {
      const url = base(id) + '/team-progress', roles = base(id) + '/collaboration/business-role';
      let data = null;
      try {
        data = await api(url);
      } catch (_) {
        /* Not a member, or the team state cannot be confirmed now: nothing of the review is offered. */
        if (mine !== teamTicket) return;
        team = false;
      }
      if (mine !== teamTicket) return;
      if (data) {
        team = data?.team === true;
        if (team && data?.owner_user_id !== undefined && String(data.owner_user_id) === String(S?.user?.user_id)) {
          /* The method menu depends on team membership, not on the owner's role. */
          window.RFWorkspaceShell?.refresh?.();
          /* The owner's own role is a question of its own: an answer that does not come does not make
             the task a solo task. What was said of the role for this task stays (nothing, and so the
             banner of an owner, when nothing was); it is asked for again whenever a role in the team
             changes. */
          try {
            const listed = await api(roles);
            if (mine !== teamTicket) return;
            const own = (listed?.roles || []).find(row => String(row.user_id) === String(S?.user?.user_id));
            ownerRole = own?.role || null;
          } catch (_) {
            if (mine !== teamTicket) return;
          }
        }
      }
    }
    syncPersonal(); changed();
    if (onScreen()) { draw(); askAgain(); }
  }
  /* The review is asked again. Asked again while an answer is still on its way, it is asked once
     more when that one is in: the role may have changed meanwhile, and what that answer says of it
     would be old. What was to be done when the answer is in (the focus after a save) is done first. */
  function askAgain() {
    if (loading) { const done = afterLoad; afterLoad = () => { done?.(); load(); }; return; }
    load();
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
  const BANNERS = {reconciler: 'robTeam.reconciler_banner', owner: 'robTeam.owner_banner',
    assessingOwner: 'robTeam.owner_assessor_banner', coder: 'robTeam.coder_banner', none: 'robTeam.no_role'};
  const lede = el('p', {class: 'hint', id: 'anTeamRobLede', text: T('robTeam.lede')});
  const banner = el('p', {class: 'an-team-rob-banner', id: 'anTeamRobBanner', role: 'note'});
  const ownerHint = el('p', {class: 'hint', id: 'anTeamRobOwnerHint', hidden: true, text: T('robTeam.owner_assessor_hint')});
  /* The owner who is an assessor asks for the others' assessments with this; until then the progress
     and the comparison show the owner's own only. */
  const showAll = el('button', {class: 'btn b-out sm', type: 'button', id: 'anTeamRobShowAll', hidden: true, text: T('robTeam.show_all')});
  showAll.addEventListener('click', () => { showEveryone = true; draw(); });
  const tabs = el('div', {class: 'an-team-rob-tabs', id: 'anTeamRobTabs', role: 'tablist', 'aria-labelledby': 'anTeamRobLede'});
  /* Narrower than 720 pixels the tabs are one select (the style sheet hides the strip there): it
     says the same as the tabs and chooses the same. */
  const tabPick = el('select', {class: 'input an-team-rob-tab-pick', id: 'anTeamRobTabPick', 'aria-label': T('robTeam.tab_pick')});
  tabPick.addEventListener('change', () => tabTo(tabPick.value));
  const status = el('p', {class: 'hint', id: 'anTeamRobStatus', role: 'status', 'aria-live': 'polite'});
  const panel = el('div', {class: 'an-team-rob-panel', id: 'anTeamRobPanel', role: 'tabpanel', tabindex: '-1'});
  (headingOf(host) || host).after(lede, banner, ownerHint, showAll, tabs, tabPick, status, panel);
  let me = null, known = false, failure = '', loading = false, loadTicket = 0, active = '';
  /* Records as the server saved them since the list on screen was asked for. A list asked for before a
     save landed may not hold what was saved, so each kept record is put back when such a list arrives;
     a list asked for after the save came back holds it itself (asked: how many list requests had been
     sent by then). */
  let keptSaved = new Map(), listAsks = 0;
  /* What is done once the review asked again is drawn (null when nothing waits). */
  let afterLoad = null;
  const onScreen = () => S?.page === 'analysis' && window.RFAnalysisWorkspace?.currentRoute?.().tool === TOOL;
  async function load() {
    if (!onScreen() || !teamEntry() || loading) return;
    /* Both addresses are fixed now: the catalog and, for the one who may write assessments or may
       read everything, the list of the records (which answers a coder the coder's own assessments
       and nothing of anyone else's, and the adjudicator and the owner every record). */
    const url = taskApi() + CATALOG, list = taskApi() + RECORDS, mine = ++loadTicket, id = taskId();
    /* Who the one who asks is stays as the server last said while the review is asked again: the card
       does not lose its banner and its tabs for a moment, and nothing reads an empty account in that
       window. A refused answer (no role any more) clears it as before. */
    failure = ''; loading = true;
    try {
      draw();
      const data = await api(url);
      if (mine !== loadTicket || id !== taskId()) return;
      me = data?.me || null;
      known = true;
      catalog = data || null;
      if (me?.can_submit === true || me?.can_reconcile === true) {
        const asked = ++listAsks;
        try {
          const listed = await api(list);
          if (mine !== loadTicket || id !== taskId()) return;
          takeRecords(listed, asked);
        } catch (error) {
          if (mine !== loadTicket || id !== taskId()) return;
          /* The list of the records cannot be read: said as it came, and the tabs wait. */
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
    if (mine === loadTicket) {
      draw();
      /* What waited for this: the end of a save that came back while the review was being asked again. */
      const done = afterLoad; afterLoad = null; done?.();
    }
  }
  /* Read the list of the records again (after a conflict): the form on screen keeps what was typed.
     It takes the place of a review being asked meanwhile: that one's answer is dropped, and the
     card is not left waiting for it. */
  async function readRecords() {
    const url = taskApi() + RECORDS, id = taskId(), mine = ++loadTicket, asked = ++listAsks;
    try {
      const listed = await api(url);
      if (mine !== loadTicket || id !== taskId()) return false;
      takeRecords(listed, asked);
      return true;
    } finally {
      if (mine === loadTicket) loading = false;
    }
  }
  /* The list as the server answered it, with what was saved since it was asked for put back. */
  function takeRecords(listed, asked) {
    let list = Array.isArray(listed?.records) ? listed.records : [];
    for (const [recordId, kept] of keptSaved) {
      /* Asked for after the save came back: this list holds the record itself. */
      if (asked > kept.asked) { keptSaved.delete(recordId); continue; }
      const at = list.findIndex(row => row.record_id === recordId);
      list = at < 0 ? [...list, kept.record] : list.map(row => row === list[at] ? kept.record : row);
    }
    everyone = list;
    records = ownOf({records: list}, me?.username);
    legacy = Array.isArray(listed?.legacy_pending) ? listed.legacy_pending : [];
  }
  function forget() {
    loadTicket++; me = null; known = false; failure = ''; loading = false;
    catalog = null; records = []; everyone = []; legacy = []; keptSaved = new Map(); afterLoad = null;
    refreshConsensus = null;
    form = null; baseline = null; scopeChoice = null; draftRead = false; invalid = new Set();
    note = {text: '', reload: false}; formNote = {text: '', reload: false};
    /* The owner who is an assessor sees the others' assessments folded again; the row on screen in the comparison is not kept. */
    showEveryone = false; compareKey = null; onlyDiff = false;
    /* A consensus form on screen goes with what the card held of the task. */
    cform = null; cbase = null; copener = ''; cinvalid = new Set(); cnote = {text: '', reload: false};
    chartPick = null; chartData = null; chartBusy = false; chartNote = {text: '', studies: [], byRecord: false, error: false};
    /* A sensitivity analysis on screen, the saved analyses and the choice of the export go with what the card held of the task. */
    senPick = null; senResult = null; senView = null; senBusy = false; senNote = {text: '', studies: [], error: false}; runs = null; runPick = ''; exportNote = '';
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
      /* The select says the tab on screen (while there are no tabs it keeps what it had). */
      if (tabPick.querySelector('option[value="' + key + '"]')) tabPick.value = key;
      if (focus) tabs.querySelector('#anTeamRobTab-' + key)?.focus();
    }
    drawPanel();
  }
  /* The tabs there are: none while the review may not be shown on this task or the server has not
     said who the one who asks is. While the review is asked again they stay as they were (the strip
     is not emptied first): a tab that is no longer the one who asks's goes once the answer is in. */
  const tabKeys = () => teamEntry() && (known || me) && !failure ? tabsFor(roleOf(me)) : [];
  /* The tabs whose content is drawn again in place: the list of one's own assessments, with the form
     being filled on it, stays on screen while the review is asked again, as the others do. */
  const TABLE_TABS = {mine: 'anTeamRobMine', overview: 'anTeamRobOverview', compare: 'anTeamRobCompare', consensus: 'anTeamRobConsensus', chart: 'anTeamRobChart',
    sensitivity: 'anTeamRobSensitivity', export: 'anTeamRobExport'};
  /* The control inside the panel that has the focus: its id; "field:" and the name it gives its
     field (with or without a colon: an assessment domain's "rationale:…" or a consensus note's
     "consensus_rationale"); or "exclude:" and the judgement of a box of what to exclude on (""
     when the focus is elsewhere). An id never holds a colon. */
  const heldInPanel = () => {
    const node = document.activeElement;
    if (!node || node === document.body) return '';
    if (node.id && panel.querySelector('#' + node.id)) return node.id;
    const box = node.getAttribute?.('data-an-team-exclude');
    if (box && panel.querySelector('[data-an-team-exclude="' + box + '"]')) return 'exclude:' + box;
    const name = node.getAttribute?.('data-an-team-field');
    return name && panel.querySelector('[data-an-team-field="' + name + '"]') ? 'field:' + name : '';
  };
  /* The control a token names: a box of what to exclude on, a field by its name, or an element by
     its id. A control that is gone gets nothing: a field's name is never looked up as an id (as a
     selector it would not even be valid, and the card would fail on the spot). */
  const controlOfToken = token => token.startsWith('exclude:') ? panel.querySelector('[data-an-team-exclude="' + token.slice(8) + '"]')
    : token.startsWith('field:') ? panel.querySelector('[data-an-team-field="' + token.slice(6) + '"]')
    : byId(token);
  /* The control of the progress, the comparison or the consensus that had the focus when the review
     was asked again, or when the panel was emptied on the way: the focus goes back to it once the
     panel is drawn, unless somebody else took the focus meanwhile. Found again by its id or its
     field name: it is a new node then. */
  let resumeFocus = '', refreshConsensus = null;
  function drawPanel() {
    /* While the review is asked again (the core data of the analysis page arrived, or a role changed),
       what is on screen stays until the answer comes: only a card that holds nothing of the task yet
       (entered just now, or left and come back to) is emptied. */
    const kept = TABLE_TABS[active];
    if (loading && kept && catalog && byId(kept)) { resumeFocus = heldInPanel() || resumeFocus; return; }
    const focused = kept ? heldInPanel() : '';
    if (focused) resumeFocus = focused;
    /* The form of an assessment being filled is not replaced when the review was asked again and it
       is the same form: its tab is drawn again in place, the list above the form only (drawMine).
       The panel is not emptied on the way: the controls stay the nodes they are. */
    const filling = byId('anTeamRobForm');
    if (active === 'mine' && !loading && !failure && form && form === drawnForm && filling && !filling.hidden && tabKeys().includes('mine')) {
      panel.hidden = false; status.textContent = '';
      drawMine();
      return;
    }
    if (active === 'consensus' && !loading && mayRecord() && tabKeys().includes(active) && refreshConsensus?.()) {
      resumeFocus = '';
      return;
    }
    refreshConsensus = null;
    panel.replaceChildren(); panel.hidden = true; status.textContent = '';
    /* Loading as well while the server has not yet said whether this is a team task. */
    if (loading || (offers() && teamTask() === null)) { status.textContent = T('robTeam.loading'); return; }
    if (failure) { status.textContent = failure; return; }
    if (!tabKeys().length) return;
    panel.hidden = false;
    if (active === 'mine') drawMine();
    else if (active === 'overview') drawOverview();
    else if (active === 'compare') drawCompare();
    else if (active === 'consensus') drawConsensus();
    else if (active === 'chart') drawChart();
    else if (active === 'sensitivity') drawSensitivity();
    else if (active === 'export') drawExport();
    else panel.append(el('p', {class: 'hint', text: T('robTeam.empty')}));
    /* The focus comes back to the control that had it: the one found before the panel was emptied,
       or (when it was emptied on the way and the focus fell to the body) the one remembered from
       before that. A control that is gone gets nothing. */
    const back = focused || (document.activeElement === document.body ? resumeFocus : '');
    const control = back ? controlOfToken(back) : null;
    if (control) control.focus();
    resumeFocus = '';
  }
  function draw() {
    if (!onScreen()) return;
    const role = roleOf(me), keys = tabKeys(), answered = teamEntry() && !failure && (known || me);
    /* The banner says who the one who asks is once the server said it; a member with no role is told so. It stays while the review is asked again. */
    const assessingOwner = role === 'owner' && me.can_submit === true;
    banner.textContent = answered ? T(BANNERS[assessingOwner ? 'assessingOwner' : role]) : '';
    banner.hidden = !banner.textContent;
    /* The owner is an assessor too: say why the others' assessments stay folded, and offer to show them. */
    ownerHint.hidden = !answered || !assessingOwner;
    showAll.hidden = ownerHint.hidden || showEveryone;
    const changedTabs = tabs.dataset.keys !== keys.join(' ');
    if (changedTabs) {
      tabs.replaceChildren(); tabs.dataset.keys = keys.join(' ');
      tabPick.replaceChildren();
      keys.forEach(key => {
        const tab = el('button', {class: 'an-team-rob-tab', type: 'button', id: 'anTeamRobTab-' + key, role: 'tab',
          'data-an-team-tab': key, 'aria-controls': 'anTeamRobPanel', text: T(TABS[key])});
        /* A consensus form with what was not saved on screen gives it up only on the owner's word. */
        tab.addEventListener('click', () => tabTo(key));
        tabs.append(tab);
        tabPick.append(el('option', {value: key, text: T(TABS[key])}));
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
    if (next) { event.preventDefault(); tabTo(next, true); }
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
  /* ---------- the progress of the review and the comparison side by side: what follows from the
   * data alone (the page script tests cut this block out with the one above) ----------
   * A row of the progress is one study in one result scope: every assessment of it, whoever made
   * it, and the newest consensus made of them. The assessments of a row can be compared only when
   * they use one tool and link the same exact result versions. */
  const isIndependent = row => row?.record_kind === 'independent';
  const isConsensus = row => row?.record_kind === 'consensus';
  /* The result links of a record as one comparable value. */
  const linksOf = record => JSON.stringify((record?.result_links || [])
    .map(link => [String(link.result_id), String(link.effect_version_id)]).sort());
  /* The study and the result scope a record belongs to, as the key of its row. */
  const rowKeyOf = record => JSON.stringify([String(record.study_id), scopeKey(record)]);
  /* The sources of a consensus that changed since it was recorded: a consensus keeps a copy of each
   * source assessment as it was, and an assessment that was revised since (or is gone) no longer
   * matches it. */
  const changedSince = (consensus, assessments) => (consensus?.source_assessments || []).flatMap(snapshot => {
    const now = assessments.find(row => row.record_id === snapshot.record_id) || null;
    return !now || now.revision > snapshot.revision ? [{snapshot, now}] : [];
  });
  /* The rows of the progress from the catalog and the list of the records (every record, whoever
   * made it). A row per study with a result in each result scope of the catalog, and per study
   * assessed in a scope the catalog no longer lists. required: how many people must assess before
   * a consensus may be recorded. The state of a row is one of waiting (too few people have
   * assessed), ready (enough people, and their assessments can be compared), blocked (they cannot:
   * a tool or a result version differs), done (a consensus is recorded and is current) and stale
   * (a source assessment changed since the consensus was recorded). */
  function progressOf(catalog, listed, required) {
    const all = Array.isArray(listed?.records) ? listed.records : [], independent = all.filter(isIndependent);
    const strata = [...(catalog?.strata || [])];
    for (const row of independent) if (!strata.some(item => inScope(row, item))) strata.push(row);
    const assessors = (catalog?.assessors || []).map(item => item.username);
    for (const row of independent) if (row.reviewer_id && !assessors.includes(row.reviewer_id)) assessors.push(row.reviewer_id);
    const rows = strata.flatMap(stratum => {
      const studies = [...new Set([...(stratum.results || []).map(item => String(item.study_id)),
        ...independent.filter(row => inScope(row, stratum)).map(row => String(row.study_id))])];
      return studies.map(study_id => {
        const assessments = independent.filter(row => sameText(row.study_id, study_id) && inScope(row, stratum));
        const consensus = all.filter(row => isConsensus(row) && sameText(row.study_id, study_id) && inScope(row, stratum))
          .sort((a, b) => String(a.updated_at || '').localeCompare(String(b.updated_at || ''))).at(-1) || null;
        /* What keeps the assessments of the row apart: more than one tool, or more than one set of result versions. */
        const apart = new Set(assessments.map(toolKey)).size > 1 ? 'tool' : new Set(assessments.map(linksOf)).size > 1 ? 'version' : null;
        const people = new Set(assessments.map(row => row.reviewer_id)).size;
        const changed = changedSince(consensus, assessments);
        const state = consensus ? (changed.length ? 'stale' : 'done')
          : people < required ? 'waiting' : apart ? 'blocked' : 'ready';
        const first = assessments[0] || consensus || null;
        return {key: JSON.stringify([study_id, scopeKey(stratum)]), study_id, label: studyOf(catalog, study_id)?.label || study_id,
          scope: {comparison: stratum.comparison, outcome: stratum.outcome, timepoint: stratum.timepoint},
          tool: first ? {framework: first.framework, tool_version: first.tool_version, variant: first.variant} : null,
          apart, assessments, consensus, changed, state, people, needed: required};
      });
    });
    const count = state => rows.filter(row => row.state === state).length;
    return {assessors, rows, summary: {total: rows.length, done: count('done'), ready: count('ready'), waiting: count('waiting')}};
  }
  /* The comparison of one row: a line per assessment domain (the overall judgement last) with the
   * judgement and the reason each assessor gave. A line differs when the judgements recorded on it
   * are not all the same: two people who judged alike do not differ, whoever else left the domain
   * blank. */
  function comparisonOf(row, mapping) {
    const columns = [...(row.assessments || [])].sort((a, b) => String(a.reviewer_id).localeCompare(String(b.reviewer_id)));
    const keys = [];
    for (const domain of mapping?.domains || []) if (!keys.includes(domain.key)) keys.push(domain.key);
    for (const record of columns) for (const key of Object.keys(record.domains || {})) if (!keys.includes(key)) keys.push(key);
    const line = key => {
      const cells = columns.map(record => {
        const value = key === 'overall' ? record.overall : record.domains?.[key];
        return value ? {judgement: value.status === 'recorded' ? value.judgement || '' : '', rationale: value.rationale || ''} : null;
      });
      return {key, label: key === 'overall' ? T('robEditor.overall') : T(key), cells, differs: new Set(cells.flatMap(cell => cell?.judgement || [])).size > 1};
    };
    const domains = keys.map(line);
    const overall = mapping?.overall_supported !== false && columns.some(record => record.overall && record.overall.status !== 'not_recorded') ? line('overall') : null;
    const lines = overall ? [...domains, overall] : domains;
    return {columns, lines, differing: lines.filter(item => item.differs).length};
  }
  /* The tone of a judgement chip: the colour is a second signal only, the word says it. */
  const toneOf = value => /^(high|serious|critical)$/.test(String(value)) ? 'high'
    : /^(some concerns|moderate)$/.test(String(value)) ? 'mid' : value === 'low' ? 'low' : '';
  /* ---------- the consensus: what follows from the data alone ---------- */
  /* May a consensus be recorded for a row of the progress, and if not, why. The one who asks must be
     an adjudicator (the owner is one only with that role); at least the number of people the catalog
     asks for must have assessed the row; and their assessments must be comparable (one tool, the same
     result versions). sources: the assessments a consensus may be made of, in the order of the
     assessors' names. reason: owner, people, tool or version. */
  function recordableOf(row, mayRecord) {
    if (!mayRecord) return {ok: false, reason: 'owner', sources: [], count: row ? row.people : 0};
    if (!row || row.people < row.needed) return {ok: false, reason: 'people', sources: [], count: row ? row.people : 0};
    if (row.apart) return {ok: false, reason: row.apart, sources: [], count: row.people};
    return {ok: true, reason: '', count: row.people,
      sources: [...row.assessments].sort((a, b) => String(a.reviewer_id).localeCompare(String(b.reviewer_id)))};
  }
  /* What is said of why a consensus cannot be recorded for a row. */
  const recordBlockOf = why => ({owner: T('robTeam.owner_cannot_record'), people: T('robTeam.need_two', why.count),
    tool: T('robTeam.not_comparable_tool'), version: T('robTeam.not_comparable')})[why.reason] || '';
  /* The values of the consensus form of a row. picked: the sources the adjudicator keeps (all at
     first; at least two must stay). base: a record whose judgements and reasons the form starts from
     (a source when the adjudicator asks for a draft, the consensus itself when it is revised).
     editing: the consensus record revised (null for a new one): its set and its revision are kept. */
  function consensusFormOf(row, sources, base = null, editing = null) {
    const judged = value => ({judgement: value?.status === 'recorded' ? value.judgement || '' : '', rationale: value?.rationale || ''});
    return {key: row.key, editing: editing ? editing.record_id : null, revision: editing ? editing.revision : 0,
      set: editing ? editing.consensus_set_id : '',
      picked: sources.map(item => item.record_id),
      report_id: base?.source?.report_id || '', locator: base?.source?.locator || '',
      domains: Object.fromEntries(Object.entries(base?.domains || {}).map(([key, value]) => [key, judged(value)])),
      overall: judged(base?.overall), note: editing ? editing.consensus_rationale || '' : ''};
  }
  /* The judgements and reasons of a form become those of one source, for one assessment domain
     ("overall" for the overall judgement). */
  function useSource(form, record, key) {
    const got = key === 'overall'
      ? {judgement: record.overall?.status === 'recorded' ? record.overall.judgement || '' : '', rationale: record.overall?.rationale || ''}
      : {judgement: record.domains?.[key]?.status === 'recorded' ? record.domains[key].judgement || '' : '', rationale: record.domains?.[key]?.rationale || ''};
    if (key === 'overall') form.overall = got; else form.domains = {...form.domains, [key]: got};
    return form;
  }
  /* What the consensus form leaves empty, in the order the form is laid out: the sources (csources),
     then "cdomain:<assessment domain>" and "crationale:<assessment domain>" for every domain, then
     coverall and coverall_rationale, then the report (csource), then the consensus note. The names
     are those the form gives its controls, each with a c before the name of the field of an
     assessment. */
  function consensusMissingOf(form, mapping) {
    const absent = [];
    if ((form.picked || []).length < 2) absent.push('csources');
    for (const domain of mapping?.domains || []) {
      const value = form.domains?.[domain.key] || {};
      if (!value.judgement) absent.push('cdomain:' + domain.key);
      if (!String(value.rationale || '').trim()) absent.push('crationale:' + domain.key);
    }
    if (mapping?.overall_supported) {
      if (!form.overall?.judgement) absent.push('coverall');
      if (!String(form.overall?.rationale || '').trim()) absent.push('coverall_rationale');
    }
    if (!form.report_id) absent.push('csource');
    if (!String(form.note || '').trim()) absent.push('consensus_rationale');
    return absent;
  }
  /* What is said about an empty field of the consensus form: the rest is as for the assessment form,
     whose names these carry a c before. */
  function consensusComplaintOf(field, form) {
    if (field === 'csources') return T('robTeam.need_two', (form?.picked || []).length);
    if (field === 'consensus_rationale') return T('robTeam.consensus_required');
    return complaintOf(field.replace(/^c(?=source|domain:|rationale:|overall)/, ''));
  }
  /* The name of the set a consensus belongs to: every consensus made with one tool shares it, for
     the chart of the consensus is asked for by that name (a new consensus with other sources is
     another record of the same set; a revision keeps the set of the record it revises). */
  const consensusSetId = tool => 'consensus-' + [tool.framework, tool.tool_version, tool.variant].join('.');
  /* The body that records a consensus or revises one: exactly an assessment and the ids of its
     sources, in their order (a revision must name them in the order the consensus keeps). The
     assessment says it is a consensus and names its set, and carries nothing the storage assigns: no
     record_id, revision, reviewer_id, created_by, updated_by, reconciled_by, source_record_ids or
     source_assessments. Every assessment domain of the mapping is given; QUADAS-2 has no overall
     judgement. sources: the source records, in the order of the form. */
  function consensusBodyOf(form, mapping, sources) {
    const trimmed = value => String(value ?? '').trim(), first = sources[0] || {};
    const assessment = {record_kind: 'consensus', consensus_set_id: form.set || consensusSetId(mapping),
      study_id: String(first.study_id ?? ''), comparison: first.comparison ?? '', outcome: first.outcome ?? '', timepoint: first.timepoint ?? '',
      framework: mapping.framework, tool_version: mapping.tool_version, variant: mapping.variant,
      source: {report_id: form.report_id, locator: trimmed(form.locator)},
      result_links: [...(first.result_links || [])].sort((a, b) => Number(a.result_id) - Number(b.result_id))
        .map(link => ({result_id: link.result_id, effect_version_id: String(link.effect_version_id)})),
      domains: {}, overall: null, consensus_rationale: trimmed(form.note)};
    for (const domain of mapping.domains) {
      const value = form.domains?.[domain.key] || {};
      assessment.domains[domain.key] = {status: 'recorded', judgement: value.judgement, rationale: trimmed(value.rationale)};
    }
    if (mapping.overall_supported) assessment.overall = {judgement: form.overall.judgement, rationale: trimmed(form.overall.rationale)};
    return {assessment, source_record_ids: form.picked.slice()};
  }
  /* The consensus records shown to the one who asks: the owner who is an assessor as well, with the
     others' assessments folded, is shown those of the rows the owner did not assess (a consensus is
     made of the others' assessments of its row). */
  function consensusesOf(view, folded, username) {
    return view.rows.filter(row => row.consensus && (!folded || !row.assessments.some(item => item.reviewer_id === username)));
  }
  /* ---------- the chart: what follows from the data alone ---------- */
  const CHART = '/analysis/risk-of-bias/v2/shared/chart';
  /* The result scopes the chart can be drawn for: those of the catalog with a result at its current
     version, each with the exact result references the chart is asked for. */
  function chartScopes(catalog) {
    return (catalog?.strata || []).map(stratum => ({key: scopeKey(stratum),
      scope: {comparison: stratum.comparison, outcome: stratum.outcome, timepoint: stratum.timepoint},
      refs: (stratum.results || []).filter(item => item.is_current)
        .map(item => ({result_id: Number(item.result_id), effect_version_id: Number(item.effect_version_id)}))}))
      .filter(item => item.refs.length);
  }
  /* The tools the chart can be drawn with: every tool an assessment or a consensus of the task was
     made with, in the order of their names. */
  function chartTools(records) {
    const tools = new Map();
    for (const record of Array.isArray(records) ? records : []) {
      if (!isIndependent(record) && !isConsensus(record)) continue;
      const key = toolKey(record);
      if (!tools.has(key)) tools.set(key, {framework: record.framework, tool_version: record.tool_version, variant: record.variant});
    }
    return [...tools.values()].sort((a, b) => toolLabel(a).localeCompare(toolLabel(b)));
  }
  /* Whose judgements the chart can be drawn of, for one tool: the consensus, by the name of its set
     (a set that exists is named as its records name it, one choice per set), then every assessor with
     an assessment made with the tool, in the order of their names. kind and value are what the chart
     is asked with. */
  function chartWhos(records, tool) {
    const mine = (Array.isArray(records) ? records : []).filter(record => toolKey(record) === toolKey(tool));
    const sets = [...new Set(mine.filter(isConsensus).map(record => record.consensus_set_id).filter(Boolean))];
    const whos = (sets.length ? sets : [consensusSetId(tool)]).map(set => ({kind: 'consensus', value: set}));
    const names = [...new Set(mine.filter(isIndependent).map(record => record.reviewer_id).filter(Boolean))]
      .sort((a, b) => String(a).localeCompare(String(b)));
    return whos.concat(names.map(name => ({kind: 'reviewer', value: name})));
  }
  /* The body the chart is asked with: the exact result references of the scope, the tool, whose
     judgements, and whether a row is a study or an assessment record. */
  const chartBodyOf = (scope, tool, whose, unit) => ({result_refs: scope.refs, framework: tool.framework,
    tool_version: tool.tool_version, variant: tool.variant,
    selector: whose.kind === 'consensus' ? {kind: 'consensus', consensus_set_id: whose.value} : {kind: 'reviewer', reviewer_id: whose.value},
    statistical_unit: unit});
  /* Why a record could not be placed, as the page says it. */
  const PENDING_REASONS = {result_version_mismatch: 'version', legacy_result_unbound: 'legacy'};
  /* What the chart shows, from the answer of the chart route and the mapping of its tool. judged:
     the rows that are judged (the traffic-light table), one per study or per record. left: the
     results of the scope nobody judged in this view (a study without a consensus, or without an
     assessment of the assessor asked for). pending: the records the server could not place, with
     why. columns: the domains of the tool in its order; lines: the distribution of every domain and
     of the overall judgement, with the judgements in the order of the tool and what was not judged
     last. */
  function chartOf(answer, mapping) {
    const rows = Array.isArray(answer?.rows) ? answer.rows : [];
    const judged = rows.filter(row => row.assessment_status === 'recorded');
    const left = rows.filter(row => row.assessment_status !== 'recorded').map(row => ({study_id: row.study_id, reason: 'none'}));
    const pending = (Array.isArray(answer?.pending_reconciliation) ? answer.pending_reconciliation : [])
      .map(row => ({study_id: row.study_id, record_id: row.record_id, reason: PENDING_REASONS[row.reason] || 'mapping'}));
    const distributions = answer?.distributions || {};
    const line = (item, judgements) => {
      const counts = item.counts || {};
      const parts = (judgements || []).map(value => ({value, count: counts[value] || 0}));
      const none = item.n_not_recorded ?? 0;
      return {key: item.key, label: item.key === 'overall' ? T('robEditor.overall') : T(item.key), parts,
        none, total: parts.reduce((sum, part) => sum + part.count, 0) + none, recorded: item.n_recorded ?? 0};
    };
    const columns = [...(distributions.risk_of_bias || []), ...(distributions.applicability || [])]
      .map(item => ({key: item.key, label: T(item.key)}));
    const lines = [...(distributions.risk_of_bias || []).map(item => line(item, mapping?.judgements?.domain)),
      ...(distributions.applicability || []).map(item => line(item, mapping?.judgements?.domain))];
    const overall = distributions.overall ? line({key: 'overall', ...distributions.overall}, mapping?.judgements?.overall) : null;
    if (overall) lines.push(overall);
    return {judged, left, pending, columns, lines, hasOverall: !!overall, robvis: answer?.robvis_interchange || null,
      unit: answer?.selection?.statistical_unit || '', framework: answer?.mapping?.framework || ''};
  }
  /* The sentence that says why a study is not in the traffic-light table. */
  const pendingLabel = (item, kind) => T({none: kind === 'consensus' ? 'robTeam.pending_no_consensus' : 'robTeam.pending_no_assessment',
    version: 'robTeam.pending_version', legacy: 'robTeam.pending_legacy', mapping: 'robTeam.pending_mapping'}[item.reason] || 'robTeam.pending_mapping');
  /* The robvis import table as CSV text: one header row with the columns of the exchange format
     (Study, D1, …, A1, …; Overall last when the tool has an overall judgement and every row written
     has one), then one row per study judged on screen (the rows that are not judged are left out, so
     robvis gets no "not_recorded"). The values are robvis' own words (Low, Some concerns, High …) as
     the exchange format spells them; the overall judgement is spelled as the domains of the answer
     spell the same judgement. A field is quoted when it holds a comma, a quote or a line end; lines
     end with CRLF. */
  function robvisCsvOf(answer) {
    const risk = answer?.robvis_interchange?.risk_of_bias, applicability = answer?.robvis_interchange?.applicability || null;
    if (!risk) return '';
    const quote = value => { const text = String(value ?? ''); return /[",\r\n]/.test(text) ? '"' + text.replace(/"/g, '""') + '"' : text; };
    const rows = Array.isArray(answer.rows) ? answer.rows : [];
    const judged = row => row.assessment_status === 'recorded';
    const riskColumns = (risk.columns || []).map(column => column.key);
    const applicabilityColumns = applicability ? (applicability.columns || []).filter(column => column.type !== 'study').map(column => column.key) : [];
    /* robvis' word for a judgement: robvis' own spelling of the judgements (the spelling of the
       exchange format), and what the cells of the answer call it. */
    const words = {low: 'Low', 'some concerns': 'Some concerns', high: 'High', moderate: 'Moderate', serious: 'Serious',
      critical: 'Critical', 'no information': 'No information', unclear: 'Unclear'};
    const learn = (cell, word) => { if (cell?.status === 'recorded' && cell.judgement && word && word !== 'not_recorded') words[cell.judgement] = word; };
    const riskKeys = (answer.distributions?.risk_of_bias || []).map(item => item.key);
    const applicabilityKeys = (answer.distributions?.applicability || []).map(item => item.key);
    rows.forEach((row, at) => {
      riskKeys.forEach((key, index) => learn(row.domains?.[key], risk.rows?.[at]?.['D' + (index + 1)]));
      applicabilityKeys.forEach((key, index) => learn(row.domains?.[key], applicability?.rows?.[at]?.['A' + (index + 1)]));
    });
    const written = rows.filter(judged);
    const overallLast = !!answer.mapping?.overall_supported && written.length > 0 && !riskColumns.includes('Overall')
      && written.every(row => row.overall?.status === 'recorded' && !!row.overall.judgement);
    const columns = [...riskColumns, ...applicabilityColumns, ...(overallLast ? ['Overall'] : [])];
    const lines = [columns.map(quote).join(',')];
    rows.forEach((row, at) => {
      if (!judged(row)) return;
      const cells = risk.rows?.[at] || {};
      const values = [...riskColumns.map(key => cells[key] ?? ''), ...applicabilityColumns.map(key => applicability?.rows?.[at]?.[key] ?? '')];
      if (overallLast) values.push(words[row.overall.judgement] || row.overall.judgement);
      lines.push(values.map(quote).join(','));
    });
    return lines.join('\r\n') + '\r\n';
  }
  /* Why the robvis import table of this chart cannot go into robvis as it is: the sentences of the
     page for what robvis does not take (nothing judged; not one row per study; a cell without a
     judgement; no overall judgement where the tool has one). And what robvis' own templates do not
     take (said only when a row would be written): a tool whose assessments record no overall
     judgement, where the template wants an Overall column; applicability columns, which no template
     of robvis has; the judgement Unclear, which robvis does not take as a word and turns blank. Empty
     when it can. The download stays: the table serves as a plain table. */
  function robvisLimitsOf(answer) {
    const judged = (Array.isArray(answer?.rows) ? answer.rows : []).filter(row => row.assessment_status === 'recorded');
    const limits = [];
    if (!judged.length) limits.push('robTeam.robvis_nothing');
    if (answer?.selection?.statistical_unit !== 'study' || new Set(judged.map(row => String(row.study_id))).size !== judged.length) limits.push('robTeam.robvis_one_row');
    if (judged.some(row => Object.values(row.domains || {}).some(cell => cell?.status !== 'recorded'))) limits.push('robTeam.robvis_all_judged');
    if (answer?.mapping?.overall_supported && judged.some(row => row.overall?.status !== 'recorded')) limits.push('robTeam.robvis_overall');
    if (judged.length && answer?.mapping?.overall_supported === false) limits.push('robTeam.robvis_no_overall');
    if (judged.length && (answer?.robvis_interchange?.applicability?.columns || []).some(column => column.type !== 'study')) limits.push('robTeam.robvis_no_applicability');
    const cellsOf = row => [...Object.values(row.domains || {}), row.overall];
    if (judged.some(row => cellsOf(row).some(cell => cell?.status === 'recorded' && cell.judgement === 'unclear'))) limits.push('robTeam.robvis_wording');
    return limits;
  }
  /* The names of the two downloads carry the scope and the tool, in the characters every system
     takes in a file name. */
  const fileSlug = text => String(text ?? '').replace(/[^A-Za-z0-9._-]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 60) || 'chart';
  const robvisFileNameOf = (scope, tool) => ['robvis', fileSlug(scopeLabel(scope)), fileSlug(toolLabel(tool))].join('-') + '.csv';
  const chartFileNameOf = (scope, tool) => ['chart', fileSlug(scopeLabel(scope)), fileSlug(toolLabel(tool))].join('-') + '.json';
  /* ---------- the sensitivity analysis, the saved analyses and the export: what follows from the data alone ---------- */
  const SENSITIVITY = '/analysis/risk-of-bias/v2/shared/sensitivity', RUNS = '/analysis/risk-of-bias/v2/shared/runs';
  const MODELS = ['fixed', 'random', 'random_pm', 'random_reml'], INTERVALS = ['normal', 'hksj'];
  const FORMATS = ['docx', 'pptx', 'csv', 'tex'];
  const modelLabel = model => T({fixed: 'robTeam.model_fixed', random: 'robTeam.model_random', random_pm: 'robTeam.model_random_pm',
    random_reml: 'robTeam.model_random_reml'}[model] || 'robTeam.model_fixed');
  const intervalLabel = interval => T(interval === 'hksj' ? 'robTeam.ci_hksj' : 'robTeam.ci_normal');
  /* What the analysis may exclude on: the overall judgement when the tool has one, then every domain
     of the tool that is a risk-of-bias domain, in its order. The applicability domains of QUADAS-2
     are not offered: the server's analysis takes risk-of-bias domains only and refuses the others. */
  const sensitivityTargets = mapping => (mapping?.overall_supported === false ? [] : [{key: 'overall', label: T('robTeam.target_overall')}])
    .concat((mapping?.domains || []).filter(domain => domain.type !== 'applicability').map(domain => ({key: domain.key, label: T(domain.key)})));
  /* The judgements a target takes: those of the tool for it. */
  const judgementsOfTarget = (mapping, target) => (target === 'overall' ? mapping?.judgements?.overall : mapping?.judgements?.domain) || [];
  /* The body the analysis is asked with: the references of the scope, the tool, whose judgements, what to exclude on and by, the model and the interval. */
  const sensitivityBodyOf = ask => ({result_refs: ask.scope.refs, framework: ask.tool.framework, tool_version: ask.tool.tool_version, variant: ask.tool.variant,
    selector: ask.whose.kind === 'consensus' ? {kind: 'consensus', consensus_set_id: ask.whose.value} : {kind: 'reviewer', reviewer_id: ask.whose.value},
    judgement_target: ask.target, exclude_judgements: [...ask.exclude].sort(), model: ask.model, ci_method: ask.interval});
  /* Why the analysis cannot run with what the controls say (a sentence of the page), or "" when it can. The fixed effect model has no modified HKSJ interval (the server refuses the pair); at least one judgement must be excluded. */
  const sensitivityWhy = ask => !ask.exclude.length ? 'robTeam.no_exclusion' : ask.model === 'fixed' && ask.interval === 'hksj' ? 'robTeam.no_hksj_fixed' : '';
  /* A number as the page shows it: three decimals at most, a dash for what is missing. */
  const shownNumber = value => typeof value === 'number' && Number.isFinite(value) ? String(Number(value.toFixed(3))) : '—';
  /* The two lines of a result: all studies, then after the exclusion; the studies count, the pooled estimate, its interval, the studies excluded (by their labels). */
  const resultLines = (answer, labelOf) => [T('robTeam.all_studies'), T('robTeam.after_exclusion')].map((label, at) => {
    const line = at ? answer?.result?.exclusion_sensitivity : answer?.result?.all_studies;
    return {label, studies: line?.n_studies ?? 0, pooled: shownNumber(line?.pooled), low: shownNumber(line?.ci_low), high: shownNumber(line?.ci_high),
      excluded: (line?.excluded_study_ids || []).map(labelOf).join(' · ') || '—'};
  });
  /* A time the server wrote, as a date in the machine's own time zone (null when it is not a time).
     The server writes UTC with its offset; a time that came without offset or Z is the server's all
     the same, so it is read as UTC and not as the machine's. */
  const localDate = text => {
    let value = String(text || '');
    if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/.test(value)) value += 'Z';
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? null : date;
  };
  const twoOf = value => String(value).padStart(2, '0');
  /* A record (a consensus in the list of the consensus records): year, month, day, hour and minute. */
  const recordWhen = text => { const date = localDate(text); if (!date) return String(text || '');
    return date.getFullYear() + '-' + twoOf(date.getMonth() + 1) + '-' + twoOf(date.getDate()) + ' ' + twoOf(date.getHours()) + ':' + twoOf(date.getMinutes()); };
  /* The saved analyses as the list route answers them, one row each, with the line that says what one
     is. The time is shown in the machine's own time zone: the server writes UTC. */
  const runWhen = text => { const date = localDate(text); if (!date) return String(text || '');
    return twoOf(date.getMonth() + 1) + '-' + twoOf(date.getDate()) + ' ' + twoOf(date.getHours()) + ':' + twoOf(date.getMinutes()); };
  const runRows = answer => (Array.isArray(answer?.runs) ? answer.runs : []).map(run => ({id: String(run.run_id), at: runWhen(run.created_at), n: run.n_studies ?? null,
    target: run.judgement_target, exclude: run.exclude_judgements || [], model: run.model, interval: run.ci_method}));
  const runTitle = run => [T('robTeam.run_row', (run.exclude || []).map(judgementLabel).join(' / ') || '—', run.n ?? 0),
    run.target === 'overall' ? T('robTeam.target_overall') : T(run.target || ''), modelLabel(run.model), intervalLabel(run.interval)].join(' · ');
  /* What the page says of a refusal of the analysis: the sentence of the server's key, or the page's own for the two answers that carry no key; the studies concerned (those to reconcile, those without an assessment in this view, those with more than one, and those of a failed synthesis, each reason's), by their labels. say: how the page speaks a key. */
  const OWN_REFUSALS = {analysis_source_changed: 'robTeam.source_changed', analysis_review_state_unavailable: 'robTeam.state_unavailable'};
  const refusalOf = (error, say, catalog) => {
    const code = error?.errorCode || '';
    const key = OWN_REFUSALS[code] || error?.messageKey || (code ? 'analysis.rob.' + code : '');
    const said = key ? say(key) : '';
    const params = error?.params || {};
    const studyOfRef = ref => { for (const stratum of catalog?.strata || []) { const hit = (stratum.results || []).find(item => item.result_id === ref?.result_id); if (hit) return hit.study_id; } return ''; };
    /* A failed synthesis carries its reasons (a direction or a measure that does not go together), each with the studies it is about: only the studies are listed, the reason is said in the server's own sentence. */
    const studies = [...(params.pending || []).map(item => item.study_id), ...(params.missing_result_refs || []).map(studyOfRef), ...(params.ambiguous || []).map(item => studyOfRef(item.result_ref)),
      ...(params.reasons || []).flatMap(reason => Array.isArray(reason?.studies) ? reason.studies : [])]
      .filter(Boolean).map(id => studyOf(catalog, id)?.label || id);
    return {key, text: said && said !== key ? said : (error?.message || ''), studies: [...new Set(studies)]};
  };
  /* The files: a saved analysis in one of the four formats (the server names it), and the records of the review as JSON. */
  const exportUrlOf = (run, format) => RUNS + '/' + encodeURIComponent(run.id) + '/export?format=' + format;
  const exportNameOf = (run, format) => 'reviewflow_run_' + run.id + '.' + format;
  const recordsFileNameOf = taskId => 'team-rob-records-' + String(taskId) + '.json';
  /* ---------- the legacy personal records of the owner: what follows from the data alone ---------- */
  /* The legacy personal records of the owner as the list route answers them (read-only, no version, no
     result they are linked to): one row each for the folded box under the progress. */
  const legacyRows = (legacy, catalog) => (Array.isArray(legacy) ? legacy : []).map(record => ({id: String(record.record_id || ''),
    study: studyOf(catalog, record.study_id)?.label || record.study_id || '—',
    scope: [record.comparison, record.outcome, record.timepoint].filter(Boolean).join(' · ') || '—',
    tool: [record.framework, record.tool_version && record.tool_version !== 'unknown' ? record.tool_version : ''].filter(Boolean).join(' · ') || '—',
    overall: record.overall?.status === 'recorded' && record.overall.judgement ? judgementLabel(record.overall.judgement) : '—',
    by: record.reviewer_id || '—'}));
  /* Whether the chart or the analysis looks at the owner personally while the owner recorded this very
     scope in the personal tool: said on the page, because such records leave rows out of the chart and
     make the server refuse the analysis. A legacy record is of the scope when its comparison, outcome
     and time point are the scope's or empty. */
  const legacyViewBlocked = (ask, legacy) => !!ask && ask.whose?.kind === 'reviewer' && (Array.isArray(legacy) ? legacy : []).some(record =>
    record.reviewer_id === ask.whose.value && ['comparison', 'outcome', 'timepoint'].every(key => !record[key] || record[key] === ask.scope.scope?.[key]));
  /* ---------- end of the block the page script tests cut out ---------- */

  /* ---------- the tab of one's own assessments ---------- */
  let catalog = null, records = [], everyone = [], legacy = [], scopeChoice = null, form = null, baseline = null, openerId = '', saving = false, draftRead = false;
  /* The owner who is an assessor sees everyone's assessments only after asking for them; which row
     the comparison shows and whether it shows only the lines that differ. */
  let showEveryone = false, compareKey = null, onlyDiff = false;
  /* The consensus form on screen (cform) and what it was when it was opened (cbase); the row it is
     about and the button to come back to. Only an adjudicator opens it. */
  let cform = null, cbase = null, copener = '';
  let cinvalid = new Set(), cnote = {text: '', reload: false};
  /* The chart: what the controls ask it with (kept while the card holds the task), the answer on
     screen (null when the controls changed since), the note under it, and whether a request is on
     its way. */
  let chartPick = null, chartData = null, chartBusy = false;
  /* The sensitivity analysis: what its own controls say (what to exclude on and by, the model and the interval; the scope, the tool and whose judgements are the chart's), the result on screen (of a run or of a saved analysis being viewed), the note under it, whether a request is on its way; the saved analyses (null until asked) and the one chosen for the export; what the export says. */
  let senPick = null, senResult = null, senView = null, senBusy = false, runs = null, runPick = '', exportNote = '';
  let senNote = {text: '', studies: [], error: false};
  let chartNote = {text: '', studies: [], byRecord: false, error: false};
  const mayRecord = () => roleOf(me) === 'reconciler';
  const cdirty = () => !!cform && JSON.stringify(cform) !== JSON.stringify(cbase);
  /* The fields found wrong (by the page or by the server): marked red while the form is on screen. */
  let invalid = new Set();
  /* What the status lines say; reload: a conflict was met, so a button to read the list again is offered. */
  let note = {text: '', reload: false}, formNote = {text: '', reload: false};
  const DRAFT = 'rf_team_rob_draft:';
  const draftKey = () => DRAFT + [S?.task?.task_id, S?.user?.user_id, S?.user?.username].join('|');
  const recordOf = id => records.find(row => row.record_id === id) || null;
  /* A record as the server kept it goes into the list of the one who asks and into every record
     the progress and the comparison are made of, so that what was just saved is there at once; and it
     is kept as saved until a list asked for after this save comes back (one asked for before may not
     hold it). A consensus is nobody's own assessment: it goes among every record only. */
  const takeIn = (saved, own = true) => {
    if (own) records = [...records.filter(row => row.record_id !== saved.record_id), saved];
    everyone = [...everyone.filter(row => row.record_id !== saved.record_id), saved];
    keptSaved.set(saved.record_id, {record: saved, asked: listAsks});
  };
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
      if (!stratumOf(catalog, kept.form.scope)) {
        if (kept.form.fromLegacy) { kept.form.scope = ''; kept.form.links = []; kept.form.versions = {}; }
        else if (chosenScope()) kept.form.scope = scopeKey(chosenScope());
      }
      if (!mappingOf(catalog, toolOfKey(kept.form.tool))) {
        kept.form.tool = '';
        if (!kept.form.fromLegacy) kept.form.domains = {};
      }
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
  /* A legacy row is only a source for a new assessment. The old tool did not distinguish all
     variants. Leave the choice to the assessor if the catalog allows more than one reading. */
  const mayCopyLegacy = () => me?.is_owner === true && me.can_submit === true && tabKeys().includes('mine');
  function alignLegacyTool(open, mapping) {
    if (!mapping) return;
    for (const domain of mapping.domains) {
      const entry = open.domains[domain.key];
      if (entry && !domain.judgements.includes(entry.judgement)) entry.judgement = '';
    }
    if (mapping.overall_supported && !mapping.judgements.overall.includes(open.overall.judgement)) open.overall.judgement = '';
  }
  function fromLegacy(row) {
    const scope = (catalog.strata || []).find(item => inScope(row, item));
    const tools = (catalog.mappings || []).filter(item => row.framework === item.framework &&
      ['tool_version', 'variant'].every(key => !row[key] || row[key] === 'unknown' || row[key] === item[key]));
    const mapping = tools.length === 1 ? tools[0] : null;
    const study = studyOf(catalog, row.study_id);
    const open = settle(blankForm(study?.study_id, scope));
    open.fromLegacy = true;
    open.tool = mapping ? toolKey(mapping) : '';
    if (study?.reports?.some(report => report.report_id === row.source?.report_id)) {
      open.report_id = row.source.report_id;
      open.locator = row.source.locator || '';
    }
    const copy = value => ({judgement: value?.judgement || '', rationale: value?.rationale || ''});
    open.domains = Object.fromEntries(Object.entries(row.domains || {}).map(([key, value]) => [key, copy(value)]));
    open.overall = copy(row.overall);
    alignLegacyTool(open, mapping);
    return open;
  }
  /* Open the form on a record (to revise it), or empty for a study of the result scope on screen (or
     for none, when the list's own button is used). opener: the id of the button to come back to. */
  async function openForm(record, studyId, opener = '', legacyId = null) {
    if (!catalog || saving) return false;
    /* A form with unsaved changes is on screen: it is given up only on the owner's word. */
    if (form && dirty() && !(await discardAsk())) return false;
    if (!onScreen()) return false;
    const fresh = record ? recordOf(record.record_id) : null;
    if (record && !fresh) return false;
    const old = legacyId && legacy.find(item => item.record_id === legacyId && item.record_kind === 'legacy');
    if (legacyId !== null && (!old || !mayCopyLegacy())) return false;
    invalid = new Set(); formNote = {text: '', reload: false};
    /* What was said of an earlier save does not belong to the form that opens now. */
    note = {text: '', reload: false};
    form = old ? fromLegacy(old) : fresh ? formOf(fresh) : settle(blankForm(studyId, chosenScope()));
    baseline = old ? blankForm('', null) : JSON.parse(JSON.stringify(form));
    openerId = opener; draftRead = true; persist();
    if (old) {
      if (form.scope) scopeChoice = form.scope;
      selectTab('mine');
    } else drawMine();
    focusControl(fresh ? 'links' : 'study');
    return true;
  }
  /* Fold the form; what was typed is given up (a draft was kept only while the form was on screen). */
  function fold() {
    const back = openerId;
    form = null; baseline = null; openerId = ''; invalid = new Set(); formNote = {text: '', reload: false};
    persist();
    if (active !== 'mine') return;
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
    /* The focus was on the button that asked (gone with the status line): it goes to the tab of the form, not to the page. */
    tabs.querySelector('#anTeamRobTab-mine')?.focus();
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
      if (id === taskId()) { takeIn(saved); done = true; }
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
      takeIn(saved);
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
  /* The form whose controls are on screen: the same object means they are still its. */
  let drawnForm = null;
  function renderForm() {
    const host = byId('anTeamRobForm');
    if (!host) return;
    host.replaceChildren(); host.hidden = !form;
    drawnForm = form;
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
      [...new Set([...(form.fromLegacy && form.study_id ? [form.study_id] : []),
        ...(scope.results || []).map(item => String(item.study_id))])].map(id => [id, studyOf(catalog, id)?.label || id]),
      'study', value => { form.study_id = value; settle(form); })));
    if (form.editing) host.append(fixed(T('robTeam.tool_version'), toolLabel(toolOf(form))));
    else host.append(field('tool', T('robTeam.tool_version'), pick(form.tool, (catalog?.mappings || []).map(item => [toolKey(item), toolLabel(item)]),
      'tool', value => {
        const chosen = mappingOf(catalog, toolOfKey(value));
        form.tool = chosen ? value : '';
        if (form.fromLegacy) alignLegacyTool(form, chosen);
        else form.domains = Object.fromEntries(Object.entries(form.domains).filter(([key]) => chosen?.domains.some(domain => domain.key === key)));
      })));
    if (form.editing) host.append(fixed(T('robTeam.result_scope'), scopeLabel(scope)));
    else host.append(field('scope', T('robTeam.result_scope'), pick(form.scope, scopeOptions().map(item => [scopeKey(item), scopeLabel(item)]),
      'scope', value => {
        form.scope = value;
        if (form.fromLegacy) scopeChoice = value;
        if (!form.fromLegacy || !currentResults(catalog, form.study_id, stratumOf(catalog, value)).length) form.study_id = '';
        settle(form);
      })));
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
    paintForm();
  }
  /* What the state of the form says of its controls, put where they are: the empty marks, the status
     line, the buttons that wait while a save is on its way, the way to give the draft up. */
  function paintForm() {
    const host = byId('anTeamRobForm');
    if (!host) return;
    for (const control of host.querySelectorAll('[aria-invalid]')) control.removeAttribute('aria-invalid');
    for (const name of invalid) markInvalid(name);
    paintNote('anTeamRobFormStatus', formNote);
    paintSaving();
    const discard = byId('anTeamRobDiscard');
    if (discard) discard.hidden = !dirty();
  }
  /* The form can arrive before the analysis page releases its inert state. */
  function focusRestoredAssessment(restored) {
    const focus = () => {
      if (form !== restored || !onScreen() || active !== 'mine') return;
      const current = document.activeElement;
      if (current && current !== document.body && current !== host && current !== panel) return;
      focusControl(restored.editing ? 'links' : 'study');
    };
    const blocked = host.closest('[inert]');
    if (!blocked) { focus(); return; }
    const observer = new MutationObserver(() => {
      if (blocked.inert) return;
      observer.disconnect();
      focus();
    });
    observer.observe(blocked, {attributes: true, attributeFilter: ['inert']});
  }
  /* The tab: the result scope on screen, the list, the button of a new assessment and the form. */
  function drawMine() {
    const restored = !form && !draftRead && restore();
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
      /* Inside the scroll container of the card's own, as the other lists: the analysis page's script
         moves any table that is not in one into a container of its making, and a control of the list
         that has the focus (the row of the assessment just saved) loses it on the way. */
      view.append(scrollOf(el('table', {class: 'an-team-rob-list'}, el('thead', {}, head), body)));
      const add = el('button', {class: 'btn b-out', type: 'button', id: 'anTeamRobNew', text: T('robEditor.new')});
      add.addEventListener('click', () => openForm(null, '', 'anTeamRobNew'));
      add.disabled = saving;
      view.append(add);
    }
    const host = el('div', {class: 'an-team-rob-form', id: 'anTeamRobForm', tabindex: '-1', hidden: true});
    view.append(host);
    /* The tab is drawn again in place: whatever it showed before goes, except the controls of a form
       being filled when it is the same form (the review was asked again meanwhile, or a save came
       back while something was typed): they stay the nodes they are, so that a press on a button of
       the form ends where it began and what is being typed stays where it is. What is above them
       is drawn again. */
    const shown = byId('anTeamRobMine'), open = byId('anTeamRobForm');
    const kept = shown && open && form && form === drawnForm && !open.hidden;
    if (kept) {
      /* What was above the form goes once what replaces it is in its place. */
      /* The children of an element are a collection in a browser, not an array: it is spread first. */
      const above = [...shown.children].filter(child => child !== open);
      open.before(...[...view.children].filter(node => node !== host));
      for (const child of above) child.remove();
      paintForm();
    } else {
      if (shown) shown.replaceWith(view); else panel.append(view);
      renderForm();
    }
    paintNote('anTeamRobMineStatus', note);
    if (restored) focusRestoredAssessment(form);
  }

  /* ---------- the tab of the progress: a row per study in each result scope ---------- */
  /* Is the owner who is an assessor shown the owner's own assessments only? */
  const folded = () => roleOf(me) === 'owner' && me?.can_submit === true && !showEveryone;
  /* What the progress and the comparison are made of: every record, or (folded) the owner's own. */
  const progress = () => progressOf(catalog, {records: folded() ? everyone.filter(row => isIndependent(row) && row.reviewer_id === me.username) : everyone},
    catalog?.required_assessors ?? 2);
  const stateText = row => ({waiting: T('robTeam.st_waiting', row.people, row.needed), ready: T('robTeam.st_ready'), done: T('robTeam.st_done'),
    blocked: T('robTeam.st_blocked'), stale: T('robTeam.st_stale')})[row.state];
  function drawOverview() {
    const view = progress(), names = folded() ? [me.username] : view.assessors;
    const node = el('div', {class: 'an-team-rob-overview', id: 'anTeamRobOverview'});
    node.append(el('p', {class: 'hint an-team-rob-summary', id: 'anTeamRobSummary', role: 'status',
      text: T('robTeam.summary', view.summary.total, view.summary.done, view.summary.ready, view.summary.waiting)}));
    if (!view.rows.length) node.append(el('p', {class: 'hint', text: T('robTeam.no_results')}));
    else {
      const head = el('tr', {});
      for (const key of ['robEditor.study_id', 'robTeam.result_scope', 'robTeam.tool_version']) head.append(el('th', {scope: 'col', text: T(key)}));
      for (const name of names) head.append(el('th', {scope: 'col', translate: 'no', text: name}));
      for (const key of ['robTeam.view_consensus', 'robTeam.status_col', 'robTeam.actions_col']) head.append(el('th', {scope: 'col', text: T(key)}));
      const body = el('tbody');
      view.rows.forEach((row, index) => {
        /* The way to the comparison of this row; the tab opens on it. */
        const button = el('button', {class: 'btn b-out sm', type: 'button', id: 'anTeamRobCompare-' + index, text: T('robTeam.tab_compare')});
        button.addEventListener('click', () => { compareKey = row.key; onlyDiff = false; selectTab('compare', true); });
        /* The way to record a consensus for this row, or (a consensus is recorded) to revise it: grey,
           with the reason said, when it cannot be done; a revision too when one of the sources of the
           consensus is gone (as in the list of the consensus records). */
        const why = recordableOf(row, mayRecord()), settled = row.state === 'done' || row.state === 'stale';
        const gone = settled && sourcesNow(row.consensus?.source_record_ids || []).some(item => !item);
        const record = el('button', {class: 'btn b-out sm', type: 'button', id: 'anTeamRobRecord-' + index,
          text: T(settled ? 'robTeam.revise_consensus' : 'robTeam.record_consensus')});
        record.disabled = !why.ok || gone;
        if (record.disabled) { record.title = recordBlockOf(why) || T('robTeam.source_missing'); record.setAttribute('aria-description', record.title); }
        record.addEventListener('click', () => settled ? reviseConsensus(row.consensus, 'anTeamRobRecord-' + index) : openConsensus(row, 'anTeamRobRecord-' + index));
        const cells = [el('td', {class: 'an-team-rob-study', translate: 'no', text: row.label}),
          el('td', {translate: 'no', text: scopeLabel(row.scope)}), el('td', {text: row.tool ? toolLabel(row.tool) : '—'})];
        for (const name of names) {
          const own = row.assessments.find(item => item.reviewer_id === name);
          cells.push(el('td', {class: own ? 'an-team-rob-assessed' : 'an-team-rob-unassessed', title: own ? T('robTeam.revision', own.revision) : '',
            text: T(own ? 'robTeam.assessed' : 'robTeam.not_assessed')}));
        }
        cells.push(el('td', {class: 'an-team-rob-consensus', text: row.consensus ? T('robTeam.revision', row.consensus.revision) : '—'}),
          el('td', {class: 'an-team-rob-state', text: stateText(row)}), el('td', {class: 'an-team-rob-act'}, button, record));
        body.append(el('tr', {class: 'an-team-rob-row', 'data-an-team-state': row.state, 'data-an-team-row': row.key}, ...cells));
      });
      /* The table sits in a scroll wrapper that can be focused and says it scrolls (the analysis
         interface wraps every other table itself; this one is wrapped here, so that the focus of a
         control inside it is kept when the tab is drawn again). */
      node.append(scrollOf(el('table', {class: 'an-team-rob-list an-team-rob-progress'}, el('thead', {}, head), body)));
      /* The owner who is not an adjudicator is told why the way to a consensus is grey. */
      if (!mayRecord() && roleOf(me) === 'owner') node.append(el('p', {class: 'hint an-team-rob-explain', id: 'anTeamRobRecordWhy', text: T('robTeam.owner_cannot_record')}));
      /* Personal records stay read-only. The owner may use one to start an independent assessment. */
      if (legacy.length) {
        const box = el('details', {class: 'an-team-rob-legacy', id: 'anTeamRobLegacy'});
        const head = el('tr');
        for (const key of ['robEditor.study_id', 'robTeam.result_scope', 'robTeam.tool_version', 'robEditor.overall', 'robTeam.recorder_col']) head.append(el('th', {scope: 'col', text: T(key)}));
        const simple = el('tbody'), canCopy = mayCopyLegacy();
        if (canCopy) head.append(el('th', {scope: 'col', text: T('robTeam.actions_col')}));
        for (const [index, row] of legacyRows(legacy, catalog).entries()) {
          const line = el('tr', {}, ...[row.study, row.scope, row.tool, row.overall, row.by].map(text => el('td', {text})));
          if (canCopy) line.append(el('td', {}, act(index, 'copy', 'robTeam.copy_legacy', () => openForm(null, '', 'anTeamRobNew', row.id))));
          simple.append(line);
        }
        box.append(el('summary', {text: T('robTeam.legacy_title', legacy.length)}), el('p', {class: 'hint', id: 'anTeamRobLegacyNote', text: T('robTeam.legacy_note')}),
          scrollOf(el('table', {class: 'an-team-rob-list an-team-rob-legacy-list'}, el('thead', {}, head), simple)));
        node.append(box);
      }
    }
    /* The tab is drawn again in place: whatever it showed before goes. */
    const shown = byId('anTeamRobOverview');
    if (shown) shown.replaceWith(node); else panel.append(node);
  }
  /* ---------- the tab of the comparison: one row of the progress, the assessors side by side ---------- */
  /* "Mountain study · Treatment vs control · Mortality · 12 months · RoB 2 · 2019-08-22 · 分配效应". */
  const compareLabel = row => [row.label, scopeLabel(row.scope), row.tool ? toolLabel(row.tool) : ''].filter(Boolean).join(' · ');
  /* The tool of a row as the form meets it: the mapping of the catalog for its tool, or (a tool the
     catalog no longer knows) the domains the assessments name. */
  const mappingOfRow = row => mappingFor({tool: row.tool ? toolKey(row.tool) : '', editing: row.tool ? 'row' : null,
    hasOverall: row.assessments.some(item => item.overall?.status === 'recorded'),
    domains: Object.assign({}, ...row.assessments.map(item => item.domains || {}))});
  function drawCompare() {
    const rows = progress().rows.filter(row => row.assessments.length || row.consensus);
    const node = el('div', {class: 'an-team-rob-side', id: 'anTeamRobCompare'});
    if (!rows.length) node.append(el('p', {class: 'hint', text: T('robTeam.empty')}));
    else {
      if (!rows.some(row => row.key === compareKey)) compareKey = rows[0].key;
      /* The row on screen and whether only the lines that differ are shown are kept in the state
         of the card; what follows is drawn again from them. */
      const pick = el('select', {class: 'input', id: 'anTeamRobComparePick'});
      for (const item of rows) pick.append(el('option', {value: item.key, text: compareLabel(item)}));
      pick.value = compareKey;
      /* Another row: shown whole again, and the box says so (it stays on screen). */
      pick.addEventListener('change', () => { compareKey = pick.value; onlyDiff = false; box.checked = false; render(); });
      node.append(el('label', {class: 'an-team-rob-field'}, el('span', {text: T('robTeam.result_scope')}), pick));
      const box = el('input', {type: 'checkbox', id: 'anTeamRobOnlyDiff'});
      box.checked = onlyDiff;
      box.addEventListener('change', () => { onlyDiff = box.checked; render(); });
      node.append(el('label', {class: 'an-team-rob-check'}, box, el('span', {text: T('robTeam.only_diff')})));
      /* The way to record a consensus for the row on screen (also when one is recorded: another set
         of sources is another consensus). Grey, with the reason said, when it cannot be recorded. */
      const record = el('button', {class: 'btn b-inc sm', type: 'button', id: 'anTeamRobRecord', text: T('robTeam.record_consensus')});
      record.addEventListener('click', () => openConsensus(rows.find(item => item.key === compareKey), 'anTeamRobRecord'));
      node.append(record);
      node.append(el('div', {id: 'anTeamRobCompareBody'}));
      /* What the comparison shows. When another row is picked, or only the lines that differ are
         asked for, this part alone is drawn again in place: the controls above stay as they are, the
         focus with them. */
      const render = () => {
        const row = rows.find(item => item.key === compareKey);
        const why = recordableOf(row, mayRecord());
        record.disabled = !why.ok;
        record.title = why.ok ? '' : recordBlockOf(why);
        if (why.ok) record.removeAttribute('aria-description'); else record.setAttribute('aria-description', record.title);
        const side = comparisonOf(row, mappingOfRow(row));
        const lines = onlyDiff ? side.lines.filter(line => line.differs) : side.lines;
        const body = el('div', {id: 'anTeamRobCompareBody'});
        /* Asked for the lines that differ and there are none: said. */
        body.append(el('p', {class: 'hint an-team-rob-note', id: 'anTeamRobCompareStatus', role: 'status', text: onlyDiff && !lines.length ? T('robTeam.agree') : ''}));
        if (lines.length) {
          const head = el('tr', {}, el('th', {scope: 'col', text: T('robTeam.domain_col')}));
          for (const column of side.columns) head.append(el('th', {scope: 'col', translate: 'no', text: column.reviewer_id}));
          /* Whether the judgements agree is a column only when there is more than one assessor to compare. */
          if (side.columns.length > 1) head.append(el('th', {scope: 'col', text: T('robTeam.agreement_col')}));
          const listed = el('tbody');
          for (const line of lines) {
            /* The row names the domain. Every cell says whose judgement it holds, and the agreement
               cell what it is, in an attribute: on a narrow screen each line is a card and the head
               of the table is gone, and the style sheet shows that as a small caption above the cell. */
            const cells = [el('th', {scope: 'row', text: line.label})];
            line.cells.forEach((cell, at) => {
              /* No entry for this domain: an empty cell. */
              cells.push(!cell ? el('td') : el('td', {class: 'an-team-rob-given', 'data-an-team-who': side.columns[at].reviewer_id}, [
                cell.judgement ? el('span', {class: 'an-team-rob-judgement t-' + toneOf(cell.judgement), text: judgementLabel(cell.judgement)})
                  : el('span', {class: 'an-team-rob-judgement t-none', text: T('robTeam.not_assessed')}),
                cell.rationale ? el('div', {class: 'an-team-rob-reason', text: cell.rationale}) : null].filter(Boolean)));
            });
            if (side.columns.length > 1) cells.push(el('td', {class: line.differs ? 'an-team-rob-differs' : 'an-team-rob-same', 'data-an-team-label': T('robTeam.agreement_col'),
              text: T(line.differs ? 'robTeam.disagree' : 'robTeam.agree')}));
            listed.append(el('tr', {class: line.differs ? 'an-team-rob-line an-team-rob-diff' : 'an-team-rob-line'}, ...cells));
          }
          body.append(scrollOf(el('table', {class: 'an-team-rob-compare'}, el('thead', {}, head), listed)));
          /* The complete appraisal of the source report of each assessment, opened where it is recorded:
             one way per assessor under the table, so that it is there on a narrow screen too. */
          const ways = el('p', {class: 'an-team-rob-ways', id: 'anTeamRobCompareAppraise'});
          for (const column of side.columns) {
            if (!column.source?.report_id) continue;
            const way = el('button', {class: 'btn b-out sm', type: 'button', 'data-an-team-appraise': column.record_id,
              'aria-label': column.reviewer_id + ': ' + T('robEditor.open_appraisal')});
            way.append(el('span', {translate: 'no', text: column.reviewer_id}), el('span', {text: T('robEditor.open_appraisal')}));
            way.addEventListener('click', () => window.AnalysisRobEditor?.openCompleteAppraisal(column.source.report_id));
            ways.append(way);
          }
          if (ways.children.length) body.append(ways);
        }
        /* What is said under the table: too few assessments to compare, assessments that cannot be
           compared, a consensus that is behind its sources. */
        const notes = [];
        if (side.columns.length < row.needed) notes.push(T('robTeam.need_two', side.columns.length));
        if (row.apart) notes.push(T(row.apart === 'tool' ? 'robTeam.not_comparable_tool' : 'robTeam.not_comparable'));
        for (const {snapshot, now} of row.changed) if (now) notes.push(T('robTeam.source_updated', now.revision, snapshot.revision));
        for (const text of notes) body.append(el('p', {class: 'hint an-team-rob-explain', text}));
        /* The part as it was shown: in the panel once the tab is on screen, in the node being built at first. */
        const shown = byId('anTeamRobCompareBody') || node.querySelector('#anTeamRobCompareBody');
        if (shown) shown.replaceWith(body); else node.append(body);
      };
      render();
    }
    const shown = byId('anTeamRobCompare');
    if (shown) shown.replaceWith(node); else panel.append(node);
  }

  /* ---------- the tab of the consensus records, and the form that records or revises one ---------- */
  /* Every record of the task as the progress reads it, whoever made it: a consensus is made of the
     assessments of its row, so the owner whose view is folded reads it unfolded all the same. */
  const whole = () => progressOf(catalog, {records: everyone}, catalog?.required_assessors ?? 2);
  const rowOfKey = key => whole().rows.find(row => row.key === key) || null;
  /* The records a consensus names, as they are now (null for one that is gone), in the order named. */
  const sourcesNow = ids => ids.map(id => everyone.find(row => row.record_id === id) || null);
  const ccontrolOf = name => panel.querySelector('[data-an-team-field="' + name + '"]');
  const markC = name => ccontrolOf(name)?.setAttribute('aria-invalid', 'true');
  const unmarkC = name => { cinvalid.delete(name); ccontrolOf(name)?.removeAttribute('aria-invalid'); };
  const focusC = name => ccontrolOf(name)?.focus();
  /* What the status line of the consensus tab says; a conflict offers to read the records again. */
  function paintCNote(value) {
    const line = byId('anTeamRobConsensusStatus');
    if (!line) return;
    line.replaceChildren();
    if (value.text) line.append(el('span', {class: value.error ? 'an-team-rob-error' : '', text: value.text}));
    if (value.reload) {
      const again = el('button', {class: 'btn b-out sm', type: 'button', id: 'anTeamRobConsensusReload', text: T('robTeam.reload')});
      again.addEventListener('click', creload);
      line.append(again);
    }
    line.hidden = !value.text;
  }
  /* The page refuses what was left empty: the fields are marked red, the first is said and gets the
     focus, and nothing is sent. */
  function crefuse(fields, text) {
    cinvalid = new Set(fields);
    for (const name of fields) markC(name);
    cnote = {text, reload: false};
    paintCNote(cnote);
    focusC(fields[0]);
  }
  function paintCSaving() {
    for (const id of ['anTeamRobConsensusSave', 'anTeamRobConsensusCancel']) { const button = byId(id); if (button) button.disabled = saving; }
  }
  /* May the consensus form on screen be left for another tab? A form with what was not saved gives
     it up only on the owner's word; nothing is left while a save is on its way. */
  async function leaveConsensus() {
    if (!cform || !cdirty()) return true;
    return saving ? false : discardAsk();
  }
  /* Another tab is gone to: at once, unless a consensus form with what was not saved is on screen;
     then it is given up only on the owner's word. */
  function tabTo(key, focus = false) {
    if (!cform || !cdirty()) { selectTab(key, focus); return; }
    leaveConsensus().then(ok => {
      if (!ok) return;
      cform = null; cbase = null; cinvalid = new Set(); cnote = {text: '', reload: false};
      selectTab(key, focus);
    });
  }
  /* Open the form that records a consensus for a row of the progress. Only an adjudicator, and only
     for a row that can be recorded (the way to it is grey otherwise). */
  function openConsensus(row, opener = '') {
    const why = recordableOf(row, mayRecord());
    if (!row || !why.ok || saving || !onScreen()) return false;
    cform = consensusFormOf(row, why.sources);
    cbase = JSON.parse(JSON.stringify(cform)); copener = opener;
    cinvalid = new Set(); cnote = {text: '', reload: false};
    selectTab('consensus', true);
    return true;
  }
  /* Open the form that revises a consensus: its own sources, in their order, as they are now, and
     its judgements and its note. The sources cannot change here: another set is another consensus. */
  function reviseConsensus(record, opener = '') {
    if (!mayRecord() || saving || !onScreen()) return false;
    const now = everyone.find(row => row.record_id === record.record_id) || record;
    const sources = sourcesNow(now.source_record_ids || []);
    if (sources.some(item => !item)) return false;
    cform = consensusFormOf({key: rowKeyOf(now)}, sources, now, now);
    cbase = JSON.parse(JSON.stringify(cform)); copener = opener;
    cinvalid = new Set(); cnote = {text: '', reload: false};
    selectTab('consensus', true);
    return true;
  }
  async function cancelConsensus() {
    if (saving || !cform) return false;
    if (cdirty() && !(await discardAsk())) return false;
    cform = null; cbase = null; cinvalid = new Set(); cnote = {text: '', reload: false};
    selectTab('consensus', true);
    return true;
  }
  /* A revision met a consensus changed elsewhere: the records are read again and the form shows the
     consensus as it is now. What was typed is given up for it only on the owner's word. */
  async function creload() {
    if (saving || !cform) return false;
    if (cdirty() && !(await discardAsk())) return false;
    if (saving || !cform) return false;
    const id = taskId(), open = cform;
    try { await readRecords(); } catch (error) { if (id === taskId()) cnote = {text: errorText(error), reload: false}; }
    if (id !== taskId() || cform !== open) return false;
    const now = everyone.find(row => row.record_id === open.editing) || null;
    if (!now) { cnote = {text: T('robTeam.source_missing'), reload: false}; paintCNote(cnote); return false; }
    cform = consensusFormOf({key: open.key}, sourcesNow(now.source_record_ids || []), now, now);
    cbase = JSON.parse(JSON.stringify(cform)); cinvalid = new Set();
    cnote = {text: T('robEditor.editing'), reload: false};
    /* The focus was on the button that asked (gone with the status line): it goes to the tab of the form, as when the form is opened. */
    selectTab('consensus', true);
    return true;
  }
  async function saveConsensus() {
    if (!cform || saving || !mayRecord()) return false;
    const row = rowOfKey(cform.key), mapping = row ? mappingOfRow(row) : null;
    /* A revision names the sources of the consensus, in their order; a new one those the adjudicator kept. */
    const sources = cform.editing ? sourcesNow(cform.picked)
      : recordableOf(row, true).sources.filter(item => cform.picked.includes(item.record_id));
    if (!mapping || !sources.length || sources.some(item => !item)) {
      cnote = {text: T('robTeam.source_missing'), error: true, reload: false};
      paintCNote(cnote);
      return false;
    }
    const absent = consensusMissingOf(cform, mapping);
    if (absent.length) { crefuse(absent, consensusComplaintOf(absent[0], cform)); return false; }
    const body = consensusBodyOf(cform, mapping, sources), revising = !!cform.editing, id = taskId(), savedId = cform.editing;
    const url = taskApi() + RECORDS + '/consensus' + (revising ? '/' + encodeURIComponent(savedId) + '?expected_revision=' + cform.revision : '');
    saving = true; cnote = {text: T('robEditor.saving'), reload: false};
    paintCNote(cnote); paintCSaving();
    let saved = null, wrong = '';
    try {
      saved = await api(url, {method: revising ? 'PATCH' : 'POST', body});
      if (id !== taskId()) return true;
      /* The consensus as the server kept it goes among every record (it is nobody's own assessment),
         and stays there when a list asked for before this save landed arrives. */
      takeIn(saved, false);
    } catch (error) {
      if (id !== taskId()) return false;
      if (error?.status === 409) cnote = {text: T('robTeam.reload_conflict'), reload: true};
      else { wrong = fieldOfFailure(error) || ''; cinvalid = new Set(wrong ? [wrong] : []); cnote = {text: errorText(error), error: true, reload: false}; }
    } finally { saving = false; }
    if (saved) {
      cnote = {text: T('robTeam.consensus_saved', saved.revision), reload: false};
      cform = null; cbase = null; cinvalid = new Set();
      selectTab('consensus');
      /* The focus comes back to the row of the consensus in the list. While the review is being asked
         again the list stays as it was until the answer comes: then the focus follows. */
      const at = consensusesOf(whole(), folded(), me?.username || '').findIndex(row => row.consensus.record_id === saved.record_id);
      const focusRow = () => (at < 0 ? null : byId('anTeamRobConsensus-' + at + '-revise') || tabs.querySelector('#anTeamRobTab-consensus'))?.focus();
      if (loading) afterLoad = focusRow; else focusRow();
      return true;
    }
    paintCSaving();
    for (const name of cinvalid) markC(name);
    paintCNote(cnote);
    if (wrong) focusC(wrong);
    return false;
  }
  /* A table of the card in the scroll container of the card's own (the progress, the comparison and
     the list of the consensus): the container is not moved by the analysis page's script (the tables
     of the card are born inside it), so it carries what that script gives the ones it wraps itself:
     it can be focused, and it is named, so a wide table can be scrolled sideways from the keyboard
     and a screen reader says what it is. */
  function scrollOf(table) { return el('div', {class: 'an-team-rob-scroll rf-table-scroll', tabindex: '0', 'aria-label': T('表格可横向滚动')}, table); }
  /* The consensus records, one per row of the progress that has one: whose assessments it was made
     of, its revision and its note, who recorded it and when, whether an assessment changed since. */
  function drawConsensus() {
    if (cform && mayRecord()) { drawConsensusForm(); return; }
    const rows = consensusesOf(whole(), folded(), me.username);
    const node = el('div', {class: 'an-team-rob-consensus', id: 'anTeamRobConsensus'});
    if (!rows.length) node.append(el('p', {class: 'hint', id: 'anTeamRobConsensusNothing', text: T('robTeam.no_consensus')}));
    else {
      const head = el('tr', {});
      for (const key of ['robEditor.study_id', 'robTeam.result_scope', 'robTeam.tool_version', 'robTeam.consensus_sources', 'robTeam.view_consensus', 'robTeam.status_col', 'robTeam.actions_col']) {
        head.append(el('th', {scope: 'col', text: T(key)}));
      }
      const body = el('tbody');
      rows.forEach((row, index) => {
        const consensus = row.consensus, gone = sourcesNow(consensus.source_record_ids || []).some(item => !item);
        const study = el('td', {class: 'an-team-rob-study', translate: 'no', text: row.label});
        study.append(el('div', {class: 'an-team-rob-reason', translate: 'no',
          text: (consensus.reconciled_by || '') + ' · ' + recordWhen(consensus.updated_at)}));
        const made = el('td', {translate: 'no', text: (consensus.source_assessments || []).map(item => item.reviewer_id + '（' + T('robTeam.revision', item.revision) + '）').join('、')});
        const kept = el('td', {class: 'an-team-rob-consensus', text: T('robTeam.revision', consensus.revision)});
        if (consensus.consensus_rationale) kept.append(el('div', {class: 'an-team-rob-reason', text: consensus.consensus_rationale}));
        const state = el('td', {class: 'an-team-rob-state'}, el('span', {class: row.state === 'stale' ? 'an-team-rob-stale' : '', role: 'note', text: stateText(row)}));
        /* An assessment changed since the consensus was recorded: said, with the revisions. */
        for (const {snapshot, now} of row.changed) if (now) state.append(el('div', {class: 'an-team-rob-reason', text: T('robTeam.source_updated', now.revision, snapshot.revision)}));
        const revise = el('button', {class: 'btn b-out sm', type: 'button', id: 'anTeamRobConsensus-' + index + '-revise', text: T('robTeam.revise_consensus')});
        const why = recordableOf(row, mayRecord());
        revise.disabled = !why.ok || gone;
        revise.title = revise.disabled ? recordBlockOf(why) || T('robTeam.source_missing') : '';
        revise.addEventListener('click', () => reviseConsensus(consensus, 'anTeamRobConsensus-' + index + '-revise'));
        const compare = el('button', {class: 'btn b-out sm', type: 'button', id: 'anTeamRobConsensus-' + index + '-compare', text: T('robTeam.tab_compare')});
        compare.addEventListener('click', () => { compareKey = row.key; onlyDiff = false; selectTab('compare', true); });
        body.append(el('tr', {class: 'an-team-rob-row', 'data-an-team-state': row.state, 'data-an-team-row': row.key}, study,
          el('td', {translate: 'no', text: scopeLabel(row.scope)}), el('td', {text: row.tool ? toolLabel(row.tool) : '—'}),
          made, kept, state, el('td', {class: 'an-team-rob-act'}, revise, compare)));
      });
      node.append(scrollOf(el('table', {class: 'an-team-rob-list an-team-rob-consensus-list'}, el('thead', {}, head), body)));
      /* The owner who is not an adjudicator is told why the way to a consensus is grey. */
      if (!mayRecord() && roleOf(me) === 'owner') node.append(el('p', {class: 'hint an-team-rob-explain', id: 'anTeamRobRecordWhy', text: T('robTeam.owner_cannot_record')}));
    }
    node.append(el('p', {class: 'hint an-team-rob-note', id: 'anTeamRobConsensusStatus', role: 'status', 'aria-live': 'polite'}));
    const shown = byId('anTeamRobConsensus');
    if (shown) shown.replaceWith(node); else panel.append(node);
    paintCNote(cnote);
  }
  /* The consensus form: the sources with their judgements and reasons, the way to start from one of
     them ("as a draft") and to take one of them for one domain ("use this one"), the consensus on
     each domain, the report, and the note that must be written. The controls are not drawn again
     while the form is on screen: what was asked for is put into them where they are. */
  function drawConsensusForm() {
    const open = cform, task = taskId();
    const current = () => {
      const row = rowOfKey(open.key), mapping = row ? mappingOfRow(row) : null;
      const all = open.editing ? sourcesNow(open.picked).filter(Boolean) : recordableOf(row, true).sources;
      const study = studyOf(catalog, all[0]?.study_id);
      return {row, mapping, all, study, label: study?.label || String(all[0]?.study_id ?? '')};
    };
    let {row, mapping, all, study, label} = current();
    const kept = () => all.filter(item => cform.picked.includes(item.record_id));
    const node = el('div', {class: 'an-team-rob-consensus an-team-rob-form', id: 'anTeamRobConsensus', tabindex: '-1'});
    const mounted = () => cform === open && taskId() === task && byId('anTeamRobConsensus') === node;
    const title = el('b');
    const fixed = (key, text) => el('p', {class: 'an-team-rob-fixed'}, el('span', {text: T(key) + ': '}), el('b', {translate: 'no', text}));
    const studyName = fixed('robEditor.study_id', label);
    const titleText = () => T(cform.editing ? 'robTeam.revise_consensus' : 'robTeam.record_consensus')
      + (cform.editing && row?.consensus ? ' · ' + T('robTeam.revision', row.consensus.revision) : '');
    title.textContent = titleText();
    node.append(title, studyName, fixed('robTeam.result_scope', row ? scopeLabel(row.scope) : ''), fixed('robTeam.tool_version', row?.tool ? toolLabel(row.tool) : ''));
    /* The sources. A new consensus keeps at least two of them (all at first); a revision keeps those
       of the consensus, in their order, and says which of them changed since it was recorded. */
    const group = el('div', {class: 'an-team-rob-links', role: 'group', 'data-an-team-field': 'csources', 'aria-label': T('robTeam.consensus_sources'), 'aria-required': 'true'});
    group.append(el('span', {class: 'an-team-rob-label', text: T('robTeam.consensus_sources') + (cform.editing ? '' : ' *')}));
    const sourceLine = item => {
      const line = el('label', {class: 'an-team-rob-check'});
      if (!cform.editing) {
        const box = el('input', {type: 'checkbox', value: item.record_id});
        box.checked = cform.picked.includes(item.record_id);
        box.addEventListener('change', () => {
          cform.picked = all.filter(source => source.record_id === item.record_id ? box.checked : cform.picked.includes(source.record_id)).map(source => source.record_id);
          unmarkC('csources');
          followBoxes();
        });
        line.append(box);
      }
      line.append(el('span', {translate: 'no', text: item.reviewer_id}), el('span', {class: 'an-team-rob-reason', text: ' · ' + T('robTeam.revision', item.revision)}));
      const change = (row?.changed || []).find(item2 => item2.snapshot.record_id === item.record_id && item2.now);
      if (change) line.append(el('span', {class: 'an-team-rob-stale', role: 'note', text: ' · ' + T('robTeam.source_updated', change.now.revision, change.snapshot.revision)}));
      return line;
    };
    group.append(...all.map(sourceLine));
    node.append(group);
    /* The lines of the form: every assessment domain, the overall judgement last. name and rname are
       how the consensus on the line is named to the page. */
    const lines = (mapping?.domains || []).map(domain => ({key: domain.key, label: T(domain.key), judgements: domain.judgements, name: 'cdomain:' + domain.key, rname: 'crationale:' + domain.key}));
    if (mapping?.overall_supported) lines.push({key: 'overall', label: T('robEditor.overall'), judgements: mapping.judgements.overall, name: 'coverall', rname: 'coverall_rationale'});
    const valueOf = line => line.key === 'overall' ? cform.overall : cform.domains[line.key] || {};
    const put = (line, change) => {
      if (line.key === 'overall') cform.overall = {...valueOf(line), ...change};
      else cform.domains = {...cform.domains, [line.key]: {...valueOf(line), ...change}};
    };
    /* What the controls of a line show, put into them where they are. */
    const painters = [];
    const paintLine = line => { const paint = painters.find(item => item.key === line.key); if (paint) paint.run(); };
    /* The way to start from one source: its judgements, its reasons and its report fill the form. */
    const drafts = el('div', {class: 'an-team-rob-actions'});
    const baseButton = (item, at) => {
      const button = el('button', {class: 'btn b-out sm', type: 'button', id: 'anTeamRobBase-' + at, text: T('robTeam.use_as_base', item.reviewer_id)});
      button.addEventListener('click', () => {
        for (const line of lines) { useSource(cform, item, line.key); unmarkC(line.name); unmarkC(line.rname); paintLine(line); }
        cform.report_id = item.source?.report_id || cform.report_id;
        cform.locator = item.source?.locator || cform.locator;
        report.value = cform.report_id; locator.value = cform.locator; unmarkC('csource');
      });
      button.disabled = !cform.picked.includes(item.record_id);
      return button;
    };
    drafts.append(...all.map(baseButton));
    node.append(drafts);
    /* A column per source kept: in the head whose it is; in every line what that source judged on the
       domain, its reason, and the way to take it for this line. */
    const sourceHead = () => kept().map(item => el('th', {scope: 'col', translate: 'no', text: item.reviewer_id}));
    const sourceCells = (line, at) => kept().map((item, source) => {
      const value = line.key === 'overall' ? item.overall : item.domains?.[line.key];
      /* The cell says whose judgement it holds: on a narrow screen the line is a card and the head of the table is gone. */
      const cell = el('td', {class: 'an-team-rob-given', 'data-an-team-who': item.reviewer_id});
      cell.append(value?.status === 'recorded' ? el('span', {class: 'an-team-rob-judgement t-' + toneOf(value.judgement), text: judgementLabel(value.judgement)})
        : el('span', {class: 'an-team-rob-judgement t-none', text: T('robTeam.not_assessed')}));
      if (value?.rationale) cell.append(el('div', {class: 'an-team-rob-reason', text: value.rationale}));
      /* "Use this one": the judgement and the reason of this source become the consensus on this
         domain; the controls are filled where they are, and the focus stays on the button. */
      const use = el('button', {class: 'btn b-out sm', type: 'button', id: 'anTeamRobUse-' + at + '-' + source,
        'aria-label': T('robTeam.use_this') + ' · ' + line.label + ' · ' + item.reviewer_id, text: T('robTeam.use_this')});
      use.addEventListener('click', () => { useSource(cform, item, line.key); unmarkC(line.name); unmarkC(line.rname); paintLine(line); });
      cell.append(use);
      return cell;
    });
    const head = el('tr', {}, el('th', {scope: 'col', text: T('robTeam.domain_col')}));
    head.append(...sourceHead(), el('th', {scope: 'col', text: T('robTeam.view_consensus') + ' *'}));
    const body = el('tbody');
    lines.forEach((line, at) => {
      const tr = el('tr', {'data-an-team-line': line.key});
      tr.append(el('th', {scope: 'row', text: line.label}), ...sourceCells(line, at));
      const select = el('select', {class: 'input', 'data-an-team-field': line.name, 'aria-required': 'true', 'aria-label': line.label});
      select.append(el('option', {value: '', text: T('robTeam.choose')}));
      for (const choice of line.judgements) select.append(el('option', {value: choice, text: judgementLabel(choice)}));
      select.addEventListener('change', () => { put(line, {judgement: select.value}); unmarkC(line.name); });
      const box = el('textarea', {class: 'ta', rows: '2', 'data-an-team-field': line.rname, 'aria-required': 'true', 'aria-label': line.label + ' · ' + T('robTeam.rationale')});
      box.addEventListener('input', () => { put(line, {rationale: box.value}); unmarkC(line.rname); });
      painters.push({key: line.key, run: () => { select.value = valueOf(line).judgement || ''; box.value = valueOf(line).rationale || ''; }});
      painters.at(-1).run();
      tr.append(el('td', {'data-an-team-label': T('robTeam.view_consensus')}, select, box));
      body.append(tr);
    });
    node.append(scrollOf(el('table', {class: 'an-team-rob-compare'}, el('thead', {}, head), body)));
    /* The columns follow their boxes without the form being drawn again: the column of a source that
       is not kept goes from the head and from every line, the columns kept take their place, and on
       each line the controls of the consensus stay the nodes they were. The way to start from a source
       that is not kept is not offered meanwhile. (The children of an element are a collection in a
       browser: they are spread first.) */
    const followBoxes = () => {
      const headCells = [...head.children], last = headCells[headCells.length - 1];
      for (const cell of headCells.slice(1, -1)) cell.remove();
      last.before(...sourceHead());
      lines.forEach((line, at) => {
        const cells = [...body.children[at].children], own = cells[cells.length - 1];
        for (const cell of cells.slice(1, -1)) cell.remove();
        own.before(...sourceCells(line, at));
      });
      all.forEach((item, at) => { const button = byId('anTeamRobBase-' + at); if (button) button.disabled = !cform.picked.includes(item.record_id); });
    };
    /* The report the consensus cites (the same as its sources, unless changed) and where. */
    const report = el('select', {class: 'input', 'data-an-team-field': 'csource', 'aria-required': 'true'});
    const fillReports = () => {
      const reports = [...(study?.reports || [])];
      if (cform.report_id && !reports.some(item => sameText(item.report_id, cform.report_id))) reports.push({report_id: cform.report_id, title: ''});
      report.replaceChildren(el('option', {value: '', text: T('robTeam.choose')}));
      for (const item of reports) report.append(el('option', {value: item.report_id, translate: 'no', text: (item.title || label) + ' (' + item.report_id + ')'}));
      report.value = cform.report_id || '';
    };
    fillReports();
    report.addEventListener('change', () => { cform.report_id = report.value; unmarkC('csource'); });
    const locator = el('input', {class: 'input', type: 'text', 'data-an-team-field': 'clocator'});
    locator.value = cform.locator || '';
    locator.addEventListener('input', () => { cform.locator = locator.value; });
    const field = (control, key, required = true) => el('label', {class: 'an-team-rob-field'}, el('span', {text: T(key) + (required ? ' *' : '')}), control);
    node.append(field(report, 'robTeam.source_report'), field(locator, 'robTeam.locator', false));
    /* The note says how the consensus was agreed; it must be written. */
    const noteBox = el('textarea', {class: 'ta', rows: '3', 'data-an-team-field': 'consensus_rationale', 'aria-required': 'true', 'aria-label': T('robTeam.consensus_rationale')});
    noteBox.value = cform.note;
    noteBox.addEventListener('input', () => { cform.note = noteBox.value; unmarkC('consensus_rationale'); });
    node.append(field(noteBox, 'robTeam.consensus_rationale'));
    node.append(el('p', {class: 'hint an-team-rob-note', id: 'anTeamRobConsensusStatus', role: 'status', 'aria-live': 'polite'}));
    const actions = el('div', {class: 'an-team-rob-actions'});
    const save = el('button', {class: 'btn b-inc', type: 'button', id: 'anTeamRobConsensusSave', text: T('robTeam.save')});
    save.addEventListener('click', () => mounted() && saveConsensus());
    const cancel = el('button', {class: 'btn b-out', type: 'button', id: 'anTeamRobConsensusCancel', text: T('robTeam.cancel')});
    cancel.addEventListener('click', cancelConsensus);
    actions.append(save, cancel);
    node.append(actions);
    const shown = byId('anTeamRobConsensus');
    if (shown) shown.replaceWith(node); else panel.append(node);
    for (const name of cinvalid) markC(name);
    paintCNote(cnote);
    paintCSaving();
    /* Keep the editor mounted through a background refresh. Only a different form or tool
       needs new editing controls. Sources can change independently while a note is selected. */
    refreshConsensus = () => {
      if (!mounted()) return false;
      const next = current();
      if (JSON.stringify(next.mapping) !== JSON.stringify(mapping)) return false;
      const revisions = items => items.map(item => [item.record_id, item.revision]);
      const sourcesChanged = JSON.stringify(revisions(all)) !== JSON.stringify(revisions(next.all))
        || row?.consensus?.revision !== next.row?.consensus?.revision;
      const reportsChanged = label !== next.label || JSON.stringify(study?.reports) !== JSON.stringify(next.study?.reports);
      ({row, all, study, label} = next);
      if (sourcesChanged) {
        title.textContent = titleText();
        group.replaceChildren(group.children[0], ...all.map(sourceLine));
        drafts.replaceChildren(...all.map(baseButton));
        followBoxes();
      }
      if (reportsChanged) {
        studyName.querySelector('b').textContent = label;
        fillReports();
      }
      return true;
    };
  }

  /* ---------- the chart: the traffic-light table, the judgements per domain, what could not be
     charted and why, and the two downloads. The data comes from the chart route only; the page asks
     for it with the exact result references of one result scope, one tool, whose judgements are
     charted (the consensus, or one assessor) and whether a row is a study or an assessment record.
     Only an adjudicator and the owner have this tab. ---------- */
  const chartStudyLabel = study_id => studyOf(catalog, study_id)?.label || String(study_id ?? '');
  /* What the controls ask the chart with right now: null when one of its parts is gone. */
  function chartAsk() {
    const scope = chartScopes(catalog).find(item => item.key === chartPick?.scope) || null;
    const tool = chartTools(everyone).find(item => toolKey(item) === chartPick?.tool) || null;
    const split = String(chartPick?.whose || '').split(':');
    const whose = tool ? chartWhos(everyone, tool).find(item => item.kind === split[0] && item.value === split.slice(1).join(':')) || null : null;
    return scope && tool && whose ? {scope, tool, whose, unit: chartPick.unit || 'study'} : null;
  }
  /* The status line of the chart and its button, as the state of the card says. */
  function paintChartNote() {
    const line = byId('anTeamRobChartStatus');
    if (!line) return;
    line.replaceChildren();
    const text = chartBusy ? T('robTeam.loading') : chartNote.text;
    if (text) line.append(el('span', {class: chartBusy ? '' : chartNote.error ? 'an-team-rob-error' : '', text}));
    line.hidden = !text;
  }
  /* The button of the chart while the chart is on its way: not disabled (a button that is disabled
     lets the focus go); the ask itself does not start twice. */
  const paintChartGo = () => { const button = byId('anTeamRobChartGo'); if (button) button.setAttribute('aria-busy', String(chartBusy)); };
  /* Ask for the chart with what the controls say. The answer is drawn; a refusal is said: a study
     with several assessments in this view cannot be charted one row per study, and the way to chart
     one row per assessment is offered; anything else is said as it came. */
  async function askChart() {
    const ask = chartAsk();
    if (!ask || chartBusy) return false;
    const id = taskId();
    /* The control that asked keeps the focus when the body is drawn again (the button that offered
       one row per assessment goes with the body: the button of the chart takes its place). */
    const focused = document.activeElement?.id || '';
    chartBusy = true; chartNote = {text: '', studies: [], byRecord: false, error: false};
    paintChartNote(); paintChartGo();
    let answer = null, wrong = null;
    try {
      answer = await api(taskApi() + CHART, {method: 'POST', body: chartBodyOf(ask.scope, ask.tool, ask.whose, ask.unit)});
      if (id !== taskId()) return true;
    } catch (error) {
      if (id !== taskId()) return false;
      wrong = error;
    } finally { chartBusy = false; }
    if (wrong) {
      const code = wrong?.errorCode || '';
      chartData = null;
      chartNote = code === 'ambiguous_study_unit'
        ? {text: T('robTeam.chart_ambiguous'), studies: Array.isArray(wrong.params?.study_ids) ? wrong.params.study_ids : [], byRecord: ask.unit === 'study', error: true}
        : {text: code === 'mixed_result_strata' ? T('robTeam.chart_mixed') : errorText(wrong), studies: [], byRecord: false, error: true};
    } else chartData = answer;
    renderChart();
    if (focused) (byId(focused) || byId('anTeamRobChartGo'))?.focus();
    return !wrong;
  }
  /* A cell of the traffic-light table: a colour and the word (the word is there in every mode). */
  function lightOf(value) {
    const judged = value?.status === 'recorded' && !!value.judgement;
    const cell = el('td', {class: 'an-team-rob-light t-' + (judged ? toneOf(value.judgement) || 'mute' : 'none')},
      el('span', {class: 'an-team-rob-square', 'aria-hidden': 'true'}), el('span', {class: 'an-team-rob-word', text: judged ? judgementLabel(value.judgement) : T('robTeam.not_assessed')}));
    /* The reason of the judgement is said to the one who points at the cell or lets a reader read it. */
    if (judged && value.rationale) { cell.title = value.rationale; cell.setAttribute('aria-description', value.rationale); }
    return cell;
  }
  /* The counts of one line of the distribution in words: every judgement of the tool, then what was not judged. */
  const lineSummary = lineItem => lineItem.parts.map(part => judgementLabel(part.value) + ' ' + part.count)
    .concat(lineItem.none ? [T('robTeam.not_assessed') + ' ' + lineItem.none] : []).join(' · ');
  /* The body of the chart tab, drawn again in place: the controls above it stay as they are. */
  function renderChart() {
    const ask = chartAsk();
    const body = el('div', {id: 'anTeamRobChartBody'});
    body.append(el('p', {class: 'hint an-team-rob-note', id: 'anTeamRobChartStatus', role: 'status', 'aria-live': 'polite'}));
    /* A study with several assessments: said, with the studies and the way to chart one row per assessment. */
    if (chartNote.byRecord) {
      if (chartNote.studies.length) body.append(el('p', {class: 'hint an-team-rob-explain', id: 'anTeamRobChartAmbiguous', text: T('robTeam.chart_ambiguous_list', chartNote.studies.map(chartStudyLabel).join(' · '))}));
      const byRecord = el('button', {class: 'btn b-out sm', type: 'button', id: 'anTeamRobChartByRecord', text: T('robTeam.chart_by_record')});
      byRecord.addEventListener('click', () => {
        chartPick.unit = 'assessment_record';
        const unit = byId('anTeamRobChartUnit'); if (unit) unit.value = 'assessment_record';
        askChart();
      });
      body.append(byRecord);
    } else if (chartData && ask) {
      const view = chartOf(chartData, mappingOf(catalog, ask.tool));
      body.append(el('p', {class: 'hint an-team-rob-caption', id: 'anTeamRobChartCaption', text: scopeLabel(ask.scope.scope) + ' · ' + toolLabel(ask.tool) + ' · '
        + (ask.whose.kind === 'consensus' ? T('robTeam.view_consensus') : ask.whose.value)}));
      /* The owner recorded this result scope in the old personal tool: said why their personal chart
         and sensitivity analysis are hit. */
      if (legacyViewBlocked(ask, legacy)) body.append(el('p', {class: 'hint an-team-rob-explain', id: 'anTeamRobLegacyView', text: T('robTeam.legacy_view_blocked')}));
      /* The traffic-light table: a row per study judged (per assessment when asked so), a column per
         domain of the tool, the overall judgement last. */
      if (view.judged.length) {
        const head = el('tr', {}, el('th', {scope: 'col', text: T('robEditor.study_id')}));
        for (const column of view.columns) head.append(el('th', {scope: 'col', text: column.label}));
        if (view.hasOverall) head.append(el('th', {scope: 'col', text: T('robEditor.overall')}));
        const listed = el('tbody');
        for (const row of view.judged) {
          const cells = [el('th', {scope: 'row', translate: 'no', text: chartStudyLabel(row.study_id)
            + (view.unit === 'assessment_record' ? ' · ' + T('robTeam.revision', row.revision) : '')})];
          for (const column of view.columns) cells.push(lightOf(row.domains?.[column.key]));
          if (view.hasOverall) cells.push(lightOf(row.overall));
          listed.append(el('tr', {class: 'an-team-rob-line', 'data-an-team-row': row.record_id || String(row.study_id)}, ...cells));
        }
        body.append(scrollOf(el('table', {class: 'an-team-rob-traffic'}, el('thead', {}, head), listed)));
      }
      /* The judgements per domain: a bar per domain, one segment per judgement sized by its count. */
      if (view.judged.length || view.left.length) {
        body.append(el('b', {text: T('robTeam.chart_distribution')}));
        const bars = el('div', {class: 'an-team-rob-bars', id: 'anTeamRobChartBars'});
        for (const lineItem of view.lines) {
          const bar = el('div', {class: 'an-team-rob-bar'});
          bar.append(el('span', {class: 'an-team-rob-bar-label', text: lineItem.label}));
          const track = el('span', {class: 'an-team-rob-track', role: 'img', 'aria-label': lineSummary(lineItem)});
          for (const part of [...lineItem.parts, {value: 'not_recorded', count: lineItem.none}]) {
            if (!part.count) continue;
            const segment = el('span', {class: 'an-team-rob-segment t-' + (part.value === 'not_recorded' ? 'none' : toneOf(part.value) || 'mute'),
              'data-an-team-judgement': part.value, 'data-an-team-count': String(part.count)});
            /* A segment is as wide as its count is great. */
            if (segment.style) segment.style.flexGrow = String(part.count);
            track.append(segment);
          }
          bar.append(track, el('span', {class: 'an-team-rob-bar-words', text: lineSummary(lineItem)}));
          bars.append(bar);
        }
        body.append(bars);
      }
      /* What could not be charted, each with why: a study without a consensus (or without an
         assessment of the assessor asked for), a record linked to another result version, a legacy
         record not linked to a result, a record made with a tool the chart does not know. */
      const out = [...view.left, ...view.pending];
      if (view.left.length) body.append(el('p', {class: 'hint an-team-rob-explain', id: 'anTeamRobChartLeft', text: T(ask.whose.kind === 'consensus' ? 'robTeam.chart_left_consensus' : 'robTeam.explain_missing', view.left.length)}));
      if (out.length) {
        body.append(el('p', {class: 'hint an-team-rob-explain', id: 'anTeamRobChartPendingTitle', text: T('robTeam.pending_title', out.length)}));
        const items = el('ul', {class: 'an-team-rob-pending', id: 'anTeamRobChartPending'});
        /* A study left out for two reasons (its legacy record without a result and its consensus made with
           another tool, say) is one line that says both. */
        const lines = new Map();
        for (const item of out) { const same = lines.get(String(item.study_id)); if (same) same.push(item); else lines.set(String(item.study_id), [item]); }
        for (const [study, group] of lines) items.append(el('li', {}, el('span', {translate: 'no', text: chartStudyLabel(study)}),
          ...group.map(item => el('span', {class: 'an-team-rob-reason', text: pendingLabel(item, ask.whose.kind)}))));
        body.append(items);
      }
      /* The two downloads. The robvis import table is made on the page from the exchange format of
         the answer, for the rows on screen; why robvis would not take it is said. */
      const limits = robvisLimitsOf(chartData);
      if (limits.length) body.append(el('p', {class: 'hint an-team-rob-explain', id: 'anTeamRobRobvisLimit', text: T('robTeam.robvis_limit', limits.map(key => T(key)).join(' / '))}));
      const csv = el('button', {class: 'btn b-out sm', type: 'button', id: 'anTeamRobRobvisCsv', text: T('robTeam.robvis_csv')});
      csv.disabled = !view.judged.length;
      csv.addEventListener('click', () => download(robvisFileNameOf(ask.scope.scope, ask.tool), robvisCsvOf(chartData), 'text/csv;charset=utf-8', true));
      const json = el('button', {class: 'btn b-out sm', type: 'button', id: 'anTeamRobChartJson', text: T('robTeam.chart_json')});
      json.addEventListener('click', () => download(chartFileNameOf(ask.scope.scope, ask.tool), JSON.stringify(chartData, null, 2), 'application/json'));
      body.append(el('div', {class: 'an-team-rob-actions'}, csv, json));
    } else if (!chartNote.text && !chartBusy) body.append(el('p', {class: 'hint', text: T('robTeam.chart_hint')}));
    const shown = byId('anTeamRobChartBody') || byId('anTeamRobChart')?.querySelector('#anTeamRobChartBody');
    if (shown) shown.replaceWith(body); else byId('anTeamRobChart')?.append(body);
    paintChartNote(); paintChartGo();
  }
  /* The chart tab: the controls (the result scope, the tool, whose judgements, and whether a row is
     a study or an assessment record) and the body below them. What the controls say is kept in the
     state of the card; when one of them changes the chart on screen gives way to a hint until the
     chart is asked for again. Only the tools the catalog knows are offered: a record made with
     another one is said among what could not be charted. */
  function drawChart() {
    const node = el('div', {class: 'an-team-rob-side', id: 'anTeamRobChart'});
    const scopes = chartScopes(catalog), tools = chartTools(everyone).filter(tool => mappingOf(catalog, tool));
    if (!scopes.length || !tools.length) node.append(el('p', {class: 'hint', id: 'anTeamRobChartNothing', text: T('robTeam.empty')}));
    else {
      const whosFor = tool => chartWhos(everyone, tool);
      if (!chartPick || !scopes.some(item => item.key === chartPick.scope)) chartPick = {scope: scopes[0].key, tool: '', whose: '', unit: 'study'};
      if (!tools.some(item => toolKey(item) === chartPick.tool)) chartPick.tool = toolKey(tools[0]);
      let whos = whosFor(toolOfKey(chartPick.tool));
      if (!whos.some(item => item.kind + ':' + item.value === chartPick.whose)) chartPick.whose = whos[0].kind + ':' + whos[0].value;
      const field = (control, key, text) => el('label', {class: 'an-team-rob-field'}, el('span', {text: T(key)}), control);
      const scopePick = el('select', {class: 'input', id: 'anTeamRobChartScope'});
      for (const item of scopes) scopePick.append(el('option', {value: item.key, text: scopeLabel(item.scope)}));
      scopePick.value = chartPick.scope;
      scopePick.addEventListener('change', () => { chartPick.scope = scopePick.value; chartData = null; renderChart(); });
      const toolPick = el('select', {class: 'input', id: 'anTeamRobChartTool'});
      for (const item of tools) toolPick.append(el('option', {value: toolKey(item), text: toolLabel(item)}));
      toolPick.value = chartPick.tool;
      const whosePick = el('select', {class: 'input', id: 'anTeamRobChartWhose'});
      const fillWhos = () => {
        whosePick.replaceChildren();
        const sets = whos.filter(item => item.kind === 'consensus');
        for (const item of whos) whosePick.append(el('option', {value: item.kind + ':' + item.value, translate: 'no',
          text: item.kind === 'consensus' ? T('robTeam.view_consensus') + (sets.length > 1 ? ' · ' + item.value.slice(-8) : '') : item.value}));
        whosePick.value = chartPick.whose;
      };
      fillWhos();
      toolPick.addEventListener('change', () => {
        chartPick.tool = toolPick.value;
        whos = whosFor(toolOfKey(chartPick.tool));
        chartPick.whose = whos[0].kind + ':' + whos[0].value;
        fillWhos(); chartData = null; renderChart();
      });
      whosePick.addEventListener('change', () => { chartPick.whose = whosePick.value; chartData = null; renderChart(); });
      const unitPick = el('select', {class: 'input', id: 'anTeamRobChartUnit'});
      unitPick.append(el('option', {value: 'study', text: T('robTeam.unit_study')}), el('option', {value: 'assessment_record', text: T('robTeam.unit_record')}));
      unitPick.value = chartPick.unit || 'study';
      unitPick.addEventListener('change', () => { chartPick.unit = unitPick.value; chartData = null; renderChart(); });
      const go = el('button', {class: 'btn b-inc sm', type: 'button', id: 'anTeamRobChartGo', text: T('robTeam.chart_go')});
      go.addEventListener('click', askChart);
      const controls = el('div', {class: 'an-team-rob-controls'});
      controls.append(field(scopePick, 'robTeam.result_scope'), field(toolPick, 'robTeam.tool_version'), field(whosePick, 'robTeam.view_whose'),
        field(unitPick, 'robTeam.chart_unit'), go);
      node.append(controls, el('div', {id: 'anTeamRobChartBody'}));
    }
    const shown = byId('anTeamRobChart');
    if (shown) shown.replaceWith(node); else panel.append(node);
    /* Nothing to ask with: the empty sentence alone. */
    if (byId('anTeamRobChartGo')) renderChart();
  }

  /* ---------- the sensitivity analysis, the saved analyses and the export. The analysis is asked
     of the sensitivity route with the scope, the tool and whose judgements the chart chose, what to
     exclude on and by, the model and the interval; the server saves every run and the runs route
     lists the saved ones. A saved analysis can be viewed and exported in four formats; the records
     of the review can be downloaded as JSON. Only an adjudicator and the owner have these tabs. ---------- */
  const sayKey = key => window.RFServerMessage?.(key) || T(key);
  /* What the controls ask the analysis with right now: null when one of its parts is gone. */
  function sensitivityAsk() {
    const scope = chartScopes(catalog).find(item => item.key === chartPick?.scope) || null;
    const tool = chartTools(everyone).find(item => toolKey(item) === chartPick?.tool) || null;
    const split = String(chartPick?.whose || '').split(':');
    const whose = tool ? chartWhos(everyone, tool).find(item => item.kind === split[0] && item.value === split.slice(1).join(':')) || null : null;
    return scope && tool && whose && senPick ? {scope, tool, whose, target: senPick.target, exclude: senPick.exclude, model: senPick.model, interval: senPick.interval} : null;
  }
  /* The status line, the button of the analysis and the sentence that says why it cannot run, as the
     state of the card says. The button is not disabled while the analysis is on its way (aria-busy
     says so; the ask does not start twice): only when what the controls say cannot run. */
  function paintSensitivity() {
    const line = byId('anTeamRobSensitivityStatus');
    if (line) {
      line.replaceChildren();
      const text = senBusy ? T('robTeam.running') : senNote.text;
      if (text) line.append(el('span', {class: !senBusy && senNote.error ? 'an-team-rob-error' : '', text}));
      line.hidden = !text;
    }
    const button = byId('anTeamRobSenRun'), why = byId('anTeamRobSenWhy');
    if (!button) return;
    const ask = sensitivityAsk();
    const block = senBusy ? '' : ask ? sensitivityWhy(ask) : 'robTeam.empty';
    button.disabled = !!block;
    button.title = block ? T(block) : '';
    button.setAttribute('aria-busy', String(senBusy));
    if (why) { why.textContent = block ? T(block) : ''; why.hidden = !block; }
  }
  /* The saved analyses, read again (after a run, or the first time a tab that lists them is drawn). */
  async function loadRuns() {
    const id = taskId();
    try {
      const answer = await api(taskApi() + RUNS + '?limit=20');
      if (id !== taskId()) return false;
      runs = runRows(answer);
      return true;
    } catch (error) {
      if (id !== taskId()) return false;
      runs = [];
      return false;
    }
  }
  /* A run as the page names it: from the answer of the sensitivity route or of one saved analysis. */
  const runOf = answer => ({id: String(answer?.run_id ?? ''), at: '', n: answer?.result?.all_studies?.n_studies ?? answer?.result?.n_studies ?? null, target: answer?.specification?.judgement_target,
    exclude: answer?.specification?.exclude_judgements || [], model: answer?.specification?.model, interval: answer?.specification?.ci_method});
  /* The result of a run: two lines, all studies and after the exclusion, in the card's own scroll container. */
  function resultTable(result) {
    const listed = el('tbody');
    resultLines({result}, chartStudyLabel).forEach((line, at) => listed.append(el('tr', {'data-an-team-line': at ? 'after' : 'all'},
      el('th', {scope: 'row', text: line.label}), el('td', {text: String(line.studies)}), el('td', {text: line.pooled}),
      el('td', {text: '[' + line.low + ', ' + line.high + ']'}), el('td', {text: line.excluded}))));
    const table = el('table', {class: 'an-team-rob-result'}, el('thead', {}, el('tr', {},
      ...['robTeam.col_analysis', 'robTeam.col_studies', 'robTeam.col_pooled', 'robTeam.col_ci', 'robTeam.col_excluded'].map(key => el('th', {scope: 'col', text: T(key)})))), listed);
    return scrollOf(table);
  }
  /* The saved analyses, one per line: when, what it is, the way to view it, and the four formats. */
  function runsList() {
    const box = el('div', {id: 'anTeamRobRuns'});
    if (!runs) box.append(el('p', {class: 'hint', text: T('robTeam.loading')}));
    else if (!runs.length) box.append(el('p', {class: 'hint', id: 'anTeamRobNoRuns', text: T('robTeam.no_runs')}));
    else {
      const list = el('ul', {class: 'an-team-rob-runs'});
      runs.forEach((run, at) => {
        const view = el('button', {class: 'btn b-out sm', type: 'button', id: 'anTeamRobRun-' + at + '-view', text: T('robTeam.view_run')});
        view.addEventListener('click', () => viewRun(run, at));
        const actions = el('span', {class: 'an-team-rob-run-actions'}, view, el('span', {class: 'an-team-rob-run-report', text: T('robTeam.audit_report')}));
        for (const format of FORMATS) {
          const button = el('button', {class: 'btn b-out sm', type: 'button', id: 'anTeamRobRun-' + at + '-' + format, text: T('robTeam.fmt_' + format)});
          button.addEventListener('click', () => exportRun(run, format));
          actions.append(button);
        }
        list.append(el('li', {class: 'an-team-rob-run', 'data-an-team-run': run.id},
          el('span', {class: 'an-team-rob-run-when', text: run.at}), ' · ', el('span', {class: 'an-team-rob-run-title', text: runTitle(run)}), actions));
      });
      box.append(list);
    }
    return box;
  }
  /* Run the analysis with what the controls say. The answer is drawn and the list of the saved ones
     read again; a refusal is said with the studies concerned. */
  /* The result on screen gives way, with its caption and its status line: a control of the analysis
     was changed (as with the chart), so what was asked for before is no longer what is on screen. */
  const giveWay = () => { senResult = null; senView = null; senNote = {text: '', studies: [], error: false}; };
  async function runSensitivity() {
    const ask = sensitivityAsk();
    if (!ask || senBusy || sensitivityWhy(ask)) return false;
    const id = taskId(), focused = document.activeElement?.id || '', asked = JSON.stringify(sensitivityBodyOf(ask));
    senBusy = true; senNote = {text: T('robTeam.running'), studies: [], error: false}; senResult = null; senView = null;
    paintSensitivity();
    let answer = null, wrong = null;
    try {
      answer = await api(taskApi() + SENSITIVITY, {method: 'POST', body: sensitivityBodyOf(ask)});
    } catch (error) { wrong = error; }
    senBusy = false;
    if (id !== taskId()) return false;
    /* A control changed while the analysis was on its way: what came back is of what was asked before, and is not shown (it would be under the name of what is chosen now). */
    const now = sensitivityAsk();
    if (!now || asked !== JSON.stringify(sensitivityBodyOf(now))) { renderSensitivity(); return false; }
    if (wrong) senNote = {...refusalOf(wrong, sayKey, catalog), error: true};
    else {
      senResult = answer?.result || null; senView = runOf(answer);
      senNote = {text: senView.id ? T('robTeam.run_saved', senView.id) : '', studies: [], error: false};
      await loadRuns();
      if (id !== taskId()) return true;
    }
    renderSensitivity();
    if (focused) (byId(focused) || byId('anTeamRobSenRun'))?.focus();
    return !wrong;
  }
  /* View a saved analysis: its result is drawn where the result of a run is. */
  async function viewRun(run, at) {
    const id = taskId(), opener = 'anTeamRobRun-' + at + '-view';
    senBusy = true; senNote = {text: T('robTeam.loading'), studies: [], error: false}; senResult = null; senView = null;
    paintSensitivity();
    let answer = null, wrong = null;
    try { answer = await api(taskApi() + RUNS + '/' + encodeURIComponent(run.id)); } catch (error) { wrong = error; }
    senBusy = false;
    if (id !== taskId()) return false;
    if (wrong) senNote = {...refusalOf(wrong, sayKey, catalog), error: true};
    else { senResult = answer?.result || null; senView = runOf(answer); senNote = {text: '', studies: [], error: false}; }
    renderSensitivity();
    if (byId(opener)) byId(opener).focus();
    return !wrong;
  }
  /* A file as the browser downloads it. */
  function saveAs(name, blob) {
    if (typeof Blob === 'undefined' || typeof URL === 'undefined' || !URL.createObjectURL) return false;
    const url = URL.createObjectURL(blob);
    const link = el('a', {href: url, download: name});
    document.body.append(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    return true;
  }
  /* A text as a file the browser downloads. */
  function download(name, text, mime, bom = false) {
    if (typeof Blob === 'undefined' || typeof TextEncoder === 'undefined') return false;
    return saveAs(name, new Blob([new TextEncoder().encode((bom ? '\ufeff' : '') + text)], {type: mime}));
  }
  /* A saved analysis in one of its formats as a file. The export route answers a file, so it is asked with fetch and the token, not with api(). What is said of a refusal follows the rule of the analysis. */
  async function exportRun(run, format) {
    const id = taskId();
    if (typeof fetch !== 'function' || typeof Blob === 'undefined') return false;
    let said = '';
    try {
      const response = await fetch(taskApi() + exportUrlOf(run, format), {headers: {Authorization: 'Bearer ' + (sessionStorage.getItem('rf_token') || '')}});
      if (!response.ok) {
        const body = await response.json().catch(() => null);
        said = refusalOf({status: response.status, errorCode: body?.error_code || body?.detail?.error_code || '', messageKey: body?.message_key || body?.detail?.message_key || '',
          params: body?.params || body?.detail?.params || {}, message: body?.detail?.message || body?.message || String(response.status)}, sayKey, catalog).text;
      } else saveAs(exportNameOf(run, format), await response.blob());
    } catch (error) { said = errorText(error); }
    if (id !== taskId()) return false;
    exportNote = said;
    paintExport(); paintSensitivity();
    return !said;
  }
  /* The records of the review (every record and the legacy ones pending) as JSON. */
  async function exportRecords() {
    const id = taskId();
    let said = '';
    try {
      const answer = await api(taskApi() + RECORDS);
      if (id !== taskId()) return false;
      if (!saveAs(recordsFileNameOf(taskId()), new Blob([new TextEncoder().encode(JSON.stringify(answer, null, 2))], {type: 'application/json'}))) said = '';
    } catch (error) { said = errorText(error); }
    if (id !== taskId()) return false;
    exportNote = said;
    paintExport();
    return !said;
  }
  /* The status line of the export. */
  function paintExport() {
    const line = byId('anTeamRobExportStatus');
    if (!line) return;
    line.replaceChildren();
    if (exportNote) line.append(el('span', {class: 'an-team-rob-error', text: exportNote}));
    line.hidden = !exportNote;
  }
  /* The body of the sensitivity tab, drawn again in place: the controls above it stay as they are, except what follows the tool and the target. */
  function renderSensitivity() {
    const ask = sensitivityAsk();
    if (!byId('anTeamRobSensitivity') || !ask) return;
    const mapping = mappingOf(catalog, ask.tool), targets = sensitivityTargets(mapping);
    if (!targets.some(item => item.key === senPick.target)) senPick.target = targets[0].key;
    const judgements = judgementsOfTarget(mapping, senPick.target);
    senPick.exclude = senPick.exclude.filter(word => judgements.includes(word));
    const targetPick = byId('anTeamRobSenTarget'), keys = toolKey(ask.tool) + ':' + targets.map(item => item.key).join(' ');
    if (targetPick && targetPick.dataset.keys !== keys) {
      targetPick.replaceChildren();
      for (const item of targets) targetPick.append(el('option', {value: item.key, text: item.label}));
      targetPick.dataset.keys = keys;
    }
    if (targetPick) targetPick.value = senPick.target;
    const checks = byId('anTeamRobSenExclude'), boxes = toolKey(ask.tool) + ':' + senPick.target;
    if (checks && checks.dataset.keys !== boxes) {
      /* The box that had the focus is found again by its judgement: the boxes are new nodes. */
      const held = document.activeElement?.getAttribute?.('data-an-team-exclude') || '';
      checks.replaceChildren(); checks.dataset.keys = boxes;
      for (const word of judgements) {
        const box = el('input', {type: 'checkbox', 'data-an-team-exclude': word});
        box.checked = senPick.exclude.includes(word);
        box.addEventListener('change', () => {
          senPick.exclude = box.checked ? [...senPick.exclude, word] : senPick.exclude.filter(item => item !== word);
          paintSensitivity();
        });
        checks.append(el('label', {class: 'an-team-rob-check'}, box, el('span', {class: 'an-team-rob-judgement t-' + (toneOf(word) || 'mute'), text: judgementLabel(word)})));
      }
      if (held) checks.querySelector('[data-an-team-exclude="' + held + '"]')?.focus();
    }
    paintSensitivity();
    const body = el('div', {id: 'anTeamRobSensitivityBody'});
    body.append(el('p', {class: 'hint an-team-rob-note', id: 'anTeamRobSensitivityStatus', role: 'status', 'aria-live': 'polite'}));
    if (senNote.studies.length) body.append(el('p', {class: 'hint an-team-rob-explain', id: 'anTeamRobSensitivityStudies', text: T('robTeam.chart_ambiguous_list', senNote.studies.join(' · '))}));
    if (senResult) {
      /* The scope, the tool and whose judgements are said of a run just made; a saved one being viewed says what it is instead. */
      if (senNote.text) body.append(el('p', {class: 'hint an-team-rob-caption', id: 'anTeamRobSensitivityCaption',
        text: scopeLabel(ask.scope.scope) + ' · ' + toolLabel(ask.tool) + ' · ' + (ask.whose.kind === 'consensus' ? T('robTeam.view_consensus') : ask.whose.value)}));
      if (legacyViewBlocked(ask, legacy)) body.append(el('p', {class: 'hint an-team-rob-explain', id: 'anTeamRobLegacyView', text: T('robTeam.legacy_view_blocked')}));
      if (senView) body.append(el('p', {class: 'hint an-team-rob-caption', id: 'anTeamRobSensitivityViewing', text: T('robTeam.viewing_run', runTitle(senView))}));
      body.append(resultTable(senResult));
    }
    /* What this version does not do: the analysis needs effect sizes; a team with 2×2 tables has the assessments and the chart only. */
    body.append(el('p', {class: 'hint an-team-rob-explain', id: 'anTeamRobSensitivityLimit', text: T('robTeam.sensitivity_limit')}), el('b', {text: T('robTeam.saved_runs')}), runsList());
    const shown = byId('anTeamRobSensitivityBody');
    if (shown) shown.replaceWith(body); else byId('anTeamRobSensitivity')?.append(body);
    paintSensitivity();
  }
  /* The sensitivity tab: the controls (the result scope, the tool, whose judgements, what to exclude on and by, the model and the interval) and the body below them. The scope, the tool and whose judgements are the chart's choices: changed here, they are changed there. */
  function drawSensitivity() {
    const node = el('div', {class: 'an-team-rob-side', id: 'anTeamRobSensitivity'});
    const scopes = chartScopes(catalog), tools = chartTools(everyone).filter(tool => mappingOf(catalog, tool));
    /* Nothing here (a team whose results are 2×2 tables only): said so, and why (the sentence of what this version does not do), as under a run. */
    if (!scopes.length || !tools.length) node.append(el('p', {class: 'hint', id: 'anTeamRobSensitivityNothing', text: T('robTeam.empty')}),
      el('p', {class: 'hint an-team-rob-explain', id: 'anTeamRobSensitivityLimit', text: T('robTeam.sensitivity_limit')}));
    else {
      if (!chartPick || !scopes.some(item => item.key === chartPick.scope)) chartPick = {scope: scopes[0].key, tool: '', whose: '', unit: 'study'};
      if (!tools.some(item => toolKey(item) === chartPick.tool)) chartPick.tool = toolKey(tools[0]);
      const whosFor = tool => chartWhos(everyone, tool);
      let whos = whosFor(toolOfKey(chartPick.tool));
      if (!whos.some(item => item.kind + ':' + item.value === chartPick.whose)) chartPick.whose = whos[0].kind + ':' + whos[0].value;
      if (!senPick) senPick = {target: '', exclude: [], model: 'random', interval: 'normal'};
      const field = (control, key) => el('label', {class: 'an-team-rob-field'}, el('span', {text: T(key)}), control);
      const scopePick = el('select', {class: 'input', id: 'anTeamRobSenScope'});
      for (const item of scopes) scopePick.append(el('option', {value: item.key, text: scopeLabel(item.scope)}));
      scopePick.value = chartPick.scope;
      scopePick.addEventListener('change', () => { chartPick.scope = scopePick.value; chartData = null; giveWay(); renderSensitivity(); });
      const toolPick = el('select', {class: 'input', id: 'anTeamRobSenTool'});
      for (const item of tools) toolPick.append(el('option', {value: toolKey(item), text: toolLabel(item)}));
      toolPick.value = chartPick.tool;
      const whosePick = el('select', {class: 'input', id: 'anTeamRobSenWhose'});
      const fillWhos = () => {
        whosePick.replaceChildren();
        whos = whosFor(toolOfKey(chartPick.tool));
        const sets = whos.filter(item => item.kind === 'consensus');
        for (const item of whos) whosePick.append(el('option', {value: item.kind + ':' + item.value, translate: 'no',
          text: item.kind === 'consensus' ? T('robTeam.view_consensus') + (sets.length > 1 ? ' · ' + item.value.slice(-8) : '') : item.value}));
        whosePick.value = chartPick.whose;
      };
      fillWhos();
      toolPick.addEventListener('change', () => {
        chartPick.tool = toolPick.value;
        whos = whosFor(toolOfKey(chartPick.tool));
        chartPick.whose = whos[0].kind + ':' + whos[0].value;
        chartData = null; giveWay(); fillWhos(); renderSensitivity();
      });
      whosePick.addEventListener('change', () => { chartPick.whose = whosePick.value; chartData = null; giveWay(); renderSensitivity(); });
      const targetPick = el('select', {class: 'input', id: 'anTeamRobSenTarget'});
      targetPick.addEventListener('change', () => { senPick.target = targetPick.value; senPick.exclude = []; giveWay(); renderSensitivity(); });
      const checks = el('div', {class: 'an-team-rob-checks', id: 'anTeamRobSenExclude', role: 'group', 'aria-label': T('robTeam.exclude')});
      const modelPick = el('select', {class: 'input', id: 'anTeamRobSenModel'});
      for (const model of MODELS) modelPick.append(el('option', {value: model, text: modelLabel(model)}));
      modelPick.value = senPick.model;
      modelPick.addEventListener('change', () => { senPick.model = modelPick.value; giveWay(); renderSensitivity(); });
      const intervalPick = el('select', {class: 'input', id: 'anTeamRobSenInterval'});
      for (const interval of INTERVALS) intervalPick.append(el('option', {value: interval, text: intervalLabel(interval)}));
      intervalPick.value = senPick.interval;
      intervalPick.addEventListener('change', () => { senPick.interval = intervalPick.value; giveWay(); renderSensitivity(); });
      const run = el('button', {class: 'btn b-inc sm', type: 'button', id: 'anTeamRobSenRun', text: T('robTeam.run')});
      run.addEventListener('click', runSensitivity);
      const why = el('p', {class: 'hint an-team-rob-explain', id: 'anTeamRobSenWhy'});
      why.hidden = true;
      node.append(el('div', {class: 'an-team-rob-controls'},
        field(scopePick, 'robTeam.result_scope'), field(toolPick, 'robTeam.tool_version'), field(whosePick, 'robTeam.view_whose'), field(targetPick, 'robTeam.target'),
        field(checks, 'robTeam.exclude'), field(modelPick, 'robTeam.model'), field(intervalPick, 'robTeam.interval'), run), why, el('div', {id: 'anTeamRobSensitivityBody'}));
    }
    const shown = byId('anTeamRobSensitivity');
    if (shown) shown.replaceWith(node); else panel.append(node);
    if (byId('anTeamRobSenRun')) renderSensitivity();
    if (runs === null && byId('anTeamRobSensitivity')) loadRuns().then(renderSensitivity);
  }
  /* The export tab: a saved analysis (one of the list) in four formats, and the records of the review as JSON; the sentence of what the consensus is not written into. */
  function renderExport() {
    if (!byId('anTeamRobExport')) return;
    const body = el('div', {id: 'anTeamRobExportBody'});
    body.append(el('p', {class: 'hint an-team-rob-note', id: 'anTeamRobExportStatus', role: 'status', 'aria-live': 'polite'}));
    if (runs && runs.length) {
      const pick = el('select', {class: 'input', id: 'anTeamRobExportRun'});
      for (const run of runs) pick.append(el('option', {value: run.id, text: run.at + ' · ' + runTitle(run)}));
      if (!runs.some(run => run.id === runPick)) runPick = runs[0].id;
      pick.value = runPick;
      pick.addEventListener('change', () => { runPick = pick.value; paintExport(); });
      const chosen = () => runs.find(run => run.id === runPick) || runs[0];
      const actions = el('div', {class: 'an-team-rob-actions'});
      for (const format of FORMATS) {
        const button = el('button', {class: 'btn b-out sm', type: 'button', id: 'anTeamRobExport-' + format, text: T('robTeam.fmt_' + format)});
        button.addEventListener('click', () => exportRun(chosen(), format));
        actions.append(button);
      }
      body.append(el('label', {class: 'an-team-rob-field'}, el('span', {text: T('robTeam.pick_run')}), pick), actions);
    } else if (runs) body.append(el('p', {class: 'hint', id: 'anTeamRobNoRuns', text: T('robTeam.no_runs')}));
    else body.append(el('p', {class: 'hint', text: T('robTeam.loading')}));
    const records = el('button', {class: 'btn b-out sm', type: 'button', id: 'anTeamRobExportRecords', text: T('robTeam.export_records')});
    records.addEventListener('click', exportRecords);
    body.append(records);
    const shown = byId('anTeamRobExportBody');
    if (shown) shown.replaceWith(body); else byId('anTeamRobExport')?.append(body);
    paintExport();
  }
  function drawExport() {
    const node = el('div', {class: 'an-team-rob-side', id: 'anTeamRobExport'});
    node.append(el('p', {class: 'hint an-team-rob-explain', id: 'anTeamRobSofNote', text: T('robTeam.sof_note')}));
    const shown = byId('anTeamRobExport');
    if (shown) shown.replaceWith(node); else panel.append(node);
    if (runs === null) loadRuns().then(renderExport); else renderExport();
  }

  /* Register both editors with the same guard as task changes and application navigation.
     The guard already obtained consent when it asks to discard a draft. */
  window.WorkflowControls?.registerDraft?.('team-rob-assessment', {
    dirty, saving: () => saving,
    save: async () => {
      if (!tabKeys().includes('mine')) return false;
      if (active !== 'mine') selectTab('mine');
      return await saveForm() && !dirty();
    },
    discard: fold,
  });
  window.WorkflowControls?.registerDraft?.('team-rob-consensus', {
    dirty: cdirty, saving: () => saving,
    save: async () => mayRecord() && await saveConsensus() && !cdirty(),
    discard: () => {
      cform = null; cbase = null; copener = ''; cinvalid = new Set(); cnote = {text: '', reload: false};
      if (active === 'consensus') drawConsensus();
    },
  });

  /* ---------- what the page tells ---------- */
  document.addEventListener('reviewflow:task-context-changed', () => { forget(); learnTeam(); });
  document.addEventListener('reviewflow:analysis-task-changed', () => { forget(); draw(); });
  /* A role in the team was changed (the owner's own page says so; the page of every other member is
     told of it by the server): the card asks the team and the review again by itself, and the banner
     and the tabs follow the role of the one who asks. What is on screen stays while the answers are
     on their way (a form being filled is not taken off); a card that is not on screen forgets the task. */
  document.addEventListener('reviewflow:team-role-changed', () => {
    if (!onScreen()) { forget(); learnTeam(); return; }
    learnTeam();
  });
  document.addEventListener('reviewflow:analysis-view-changed', () => {
    if (!onScreen()) { forget(); return; }
    draw(); load();
  });
  document.addEventListener('reviewflow:analysis-core-loaded', () => { if (onScreen()) load(); });
  document.addEventListener('reviewflow:language-changed', () => {
    lede.textContent = T('robTeam.lede'); ownerHint.textContent = T('robTeam.owner_assessor_hint');
    showAll.textContent = T('robTeam.show_all');
    notice.querySelector('span').textContent = T('robTeam.personal_notice'); goButton.textContent = T('robTeam.go_team');
    sensitivityNote.textContent = T('robTeam.personal_sensitivity_notice');
    refreshConsensus = null;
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
