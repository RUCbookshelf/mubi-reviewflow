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
 * way cannot send it to another task. */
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
    const url = taskApi() + '/analysis/risk-of-bias/v2/shared/catalog', mine = ++loadTicket, id = taskId();
    me = null; known = false; failure = ''; loading = true; draw();
    try {
      const data = await api(url);
      if (mine !== loadTicket || id !== taskId()) return;
      me = data?.me || null;
      known = true;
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
  function forget() {
    loadTicket++; me = null; known = false; failure = ''; loading = false;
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
    panel.append(el('p', {class: 'hint', text: T('robTeam.empty')}));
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
