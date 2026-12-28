/* The "not yet in effect" panel of the conflict adjudication page.
   arbitration_reader.js loads this file. The server names, by reason code and
   item key, the archived adjudications of this arbitrator that have not taken
   effect in the team workflow; the page names each reason in its languages,
   groups the references by reason and says what to do about each group. The
   panel carries the arbitrator's own data only — the title and the year of a
   reference and the arbitrator's own conclusion — never a screener's choice,
   reason, note or tag (judge first, show later). */
(function () {
  'use strict';

  const TRIGGER = 'rf-arbitration-pending-toggle';
  const PANEL = 'rf-arbitration-pending';
  /* One of four reasons for every code the server may give. The first group is
     the one the arbitrator acts on themselves. A code this page does not know
     lands in the last group, whose advice (reopen the page to retry) holds for
     any of them. */
  const GROUPS = [
    {reason: 'votes_changed', codes: ['votes_changed']},
    {reason: 'pending_screening', codes: ['pending_screening']},
    {reason: 'unavailable', codes: ['unavailable', 'upstream_pending', 'upstream_conflict']},
    {reason: 'not_sealed', codes: ['not_sealed', 'not_ready']}
  ];
  const REASON_WORDS = {
    votes_changed: '筛选意见已变更，请重新裁决', pending_screening: '部分筛选员尚未提交意见',
    unavailable: '工作流程尚未就绪', not_sealed: '本次裁决未能确认生效'};
  const WHAT_TO_DO = {
    votes_changed: '请选择相应文献，重新裁决。',
    pending_screening: '所有筛选员提交该文献的筛选意见后，重新打开本页，裁决将自动生效。',
    unavailable: '请联系任务负责人检查团队设置。重新打开本页后，系统将自动重试。',
    not_sealed: '重新打开本页后，系统将自动重试。如问题仍未解决，请联系任务负责人检查团队设置。'};
  /* The arbitrator's own conclusion of a reference, in the words of the list. */
  const OWN_WORDS = {include: '已裁决·纳入', exclude: '已裁决·排除', decided: '已裁决'};
  const NOT_LISTED = '（该文献已不在当前裁决列表中）';

  /* Every not-yet-in-effect reference with its reason code. The server groups
     by reason when it can (pending_groups); an older server gives the reason of
     each reference only (pending). Both read the same here, and a reference is
     listed once however often the answer names it. */
  function entries(workflow) {
    const report = workflow && typeof workflow === 'object' ? workflow : {};
    const pending = report.pending && typeof report.pending === 'object' ? report.pending : {};
    const pairs = Array.isArray(report.pending_groups)
      ? report.pending_groups.flatMap(group => (group && Array.isArray(group.keys) ? group.keys : [])
        .map(key => [String(key), String((group && group.reason) || '')]))
      : Object.keys(pending).map(key => [key, String(pending[key])]);
    const seen = new Set();
    return pairs.filter(([key]) => !seen.has(key) && !!seen.add(key));
  }

  /* The panel's content: the groups that have references, in the page's order;
     inside a group the references follow the order of the list. */
  function model(data) {
    const items = Array.isArray(data && data.items) ? data.items : [];
    const at = new Map(items.map((item, index) => [item.zotero_key, index]));
    const last = GROUPS[GROUPS.length - 1];
    const byReason = new Map();
    for (const [key, code] of entries(data && data.workflow)) {
      const group = GROUPS.find(entry => entry.codes.includes(code)) || last;
      if (!byReason.has(group.reason)) byReason.set(group.reason, []);
      byReason.get(group.reason).push(key);
    }
    const place = key => at.has(key) ? at.get(key) : items.length;
    return GROUPS.filter(group => byReason.has(group.reason)).map(group => ({
      reason: group.reason,
      act: group.reason === 'votes_changed',
      keys: byReason.get(group.reason).sort((left, right) =>
        place(left) - place(right) || (left < right ? -1 : 1))
    }));
  }

  function chevron() {
    if (!document.createElementNS) return null;
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('aria-hidden', 'true');
    const path = document.createElementNS(svg.namespaceURI, 'path');
    path.setAttribute('d', 'M6 9l6 6 6-6');
    svg.append(path);
    return svg;
  }

  function row(data, key, act, actions, busy) {
    const item = (Array.isArray(data && data.items) ? data.items : [])
      .find(entry => entry.zotero_key === key);
    const own = item ? OWN_WORDS[item.decision] || OWN_WORDS[item.status] || '' : '';
    const meta = [item && item.year ? String(item.year) : '', own ? T(own) : '']
      .filter(Boolean).join(' · ');
    const listed = !!(item && item.title);
    const title = el('span', {class: 'rf-arbitration-pending-title', text: listed ? String(item.title) : T(NOT_LISTED)});
    /* The title of a reference is the user's own text; the sentence is not. */
    if (listed) title.setAttribute('data-rf-verbatim', '');
    const row = el('li', {class: 'rf-arbitration-pending-row', 'data-rf-key': key}, title);
    if (meta) row.append(el('small', {class: 'rf-arbitration-pending-meta', text: meta}));
    if (act) {
      /* While a request of the page is in flight the way back waits with it. */
      row.append(el('button', {type: 'button', class: 'btn b-inc sm', disabled: busy ? '' : null,
        onclick: () => actions.jump(key)}, el('span', {text: T('重新裁决')})));
    }
    return row;
  }

  function panel(data, actions, busy) {
    const region = el('div', {id: PANEL, class: 'rf-arbitration-pending', role: 'region',
      'aria-labelledby': TRIGGER, tabindex: '0'});
    /* Escape closes the panel from anywhere inside it and returns to the trigger. */
    region.addEventListener('keydown', event => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      event.preventDefault();
      actions.close();
    });
    for (const group of model(data)) {
      const heading = PANEL + '-' + group.reason;
      const section = el('section', {class: 'rf-arbitration-pending-group',
        'data-reason': group.reason, 'aria-labelledby': heading});
      section.append(el('h3', {id: heading, class: 'rf-arbitration-pending-reason'},
        el('span', {text: T(REASON_WORDS[group.reason])}),
        el('span', {class: 'chip', text: String(group.keys.length)})));
      section.append(el('p', {class: 'hint rf-arbitration-pending-advice', text: T(WHAT_TO_DO[group.reason])}));
      const list = el('ul', {class: 'rf-arbitration-pending-rows'});
      for (const key of group.keys) list.append(row(data, key, group.act, actions, busy));
      section.append(list);
      region.append(section);
    }
    return region;
  }

  /* What is open belongs to one session of one stage: a new session or the
     other stage starts closed, and nothing stays open without content. */
  let state = null;
  let queued = false;

  /* Draws the count in the footer while references are waiting: one control
     that keeps the server's sentence as its label and opens the panel
     underneath. Returns false when the sentence is not available, so the page
     shows what it showed before. */
  function footer(host, {owner, stage, data, count, busy, redraw, jump}) {
    /* The control names the count only. What to do about it differs by reason, so the
       panel says it once per group; a dictionary without the short sentence (an older
       one) gets the long one, as before. */
    const sentence = typeof window.RFServerMessage === 'function'
      ? window.RFServerMessage('team.arbitration_seal_pending_count', {n: count})
        || window.RFServerMessage('team.arbitration_seal_pending', {n: count}) : null;
    if (!sentence) return false;
    if (!state || state.owner !== owner || state.stage !== stage) state = {owner, stage, open: false, focus: ''};
    if (!(count > 0)) state.open = false;
    const here = state;
    const actions = {
      jump: key => { here.open = false; here.focus = ''; jump(key); },
      close: () => { here.open = false; here.focus = TRIGGER; redraw(); }
    };
    const trigger = el('button', {type: 'button', id: TRIGGER, class: 'rf-arbitration-pending-toggle',
      'aria-expanded': String(here.open), onclick: () => {
        here.open = !here.open;
        here.focus = here.open ? PANEL : TRIGGER;
        redraw();
      }});
    if (here.open) trigger.setAttribute('aria-controls', PANEL);
    trigger.append(el('span', {class: 'rf-arbitration-pending-toggle-text', text: sentence}));
    const arrow = chevron();
    if (arrow) trigger.append(arrow);
    host.append(trigger);
    if (here.open) host.append(panel(data, actions, busy));
    /* The footer is still hidden while it is drawn, so the focus moves once the
       page has shown it; the element is looked up then, so it is the new one. */
    if (here.focus && !queued) {
      queued = true;
      Promise.resolve().then(() => {
        queued = false;
        if (state !== here) return;
        const wanted = here.focus;
        here.focus = '';
        const target = (wanted === PANEL ? host.querySelector('#' + PANEL) : null)
          || host.querySelector('#' + TRIGGER);
        if (target) target.focus({preventScroll: true});
      });
    }
    return true;
  }

  window.RFArbitrationPending = Object.freeze({footer, model, entries});
})();
