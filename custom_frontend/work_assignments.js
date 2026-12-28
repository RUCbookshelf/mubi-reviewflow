/* Screening assignments organize work without changing access rights. */
(function () {
  'use strict';
  const shell = document.getElementById('rfAssignments');
  const host = document.getElementById('rfAssignmentsBody');
  if (!shell || !host) return;
  let epoch = 0;
  const tr = (zh, en) => {
    const locale = window.RFLang;
    if (!locale || locale.get() === 'zh-CN') return zh;
    return locale.has(zh) ? locale.t(zh) : locale.t(en);
  };
  const node = (tag, text, attrs = {}) => {
    const item = document.createElement(tag);
    if (text != null) item.textContent = text;
    Object.assign(item, attrs);
    return item;
  };
  const button = (text, handler) => {
    const b = node('button', text, {type: 'button', className: 'btn b-out sm'});
    b.addEventListener('click', handler);
    return b;
  };
  async function open() {
    if (!shell.open || !S.task) return;
    const current = ++epoch, taskId = S.task.task_id;
    const base = '/api/tasks/' + encodeURIComponent(taskId) + '/work-assignments';
    const valid = () => epoch === current && shell.open && S.task?.task_id === taskId;
    host.replaceChildren(node('p', tr('正在载入…', 'Loading…')));
    try {
      const team = await api('/api/tasks/' + encodeURIComponent(taskId) + '/team-progress');
      if (!valid()) return;
      if (team.team === false) {
        host.replaceChildren(node('p', tr('任务分配适用于团队任务。', 'Assignments are available for team tasks.')));
        return;
      }
      const stageNames = ['screen', 'fulltext', 'coding'];
      const mineResults = await Promise.allSettled(stageNames.map(s => api(base + '/mine/' + s)));
      if (!valid()) return;
      host.replaceChildren();
      host.append(node('p', tr('分配用于组织工作，不改变现有权限。', 'Assignments organize work and do not change access rights.'), {className:'hint'}));
      for (const [index, stageName] of stageNames.entries()) {
        const outcome = mineResults[index];
        if (outcome.status !== 'fulfilled') {
          if (outcome.reason?.status !== 403) host.append(node('p', tr('有一项分配清单暂不可用，请稍后重试。', 'An assignment list is temporarily unavailable. Try again later.'), {className:'hint'}));
          continue;
        }
        const mine = outcome.value;
        const myList = node('details');
        const label = stageName === 'screen' ? tr('分配给我的初筛文献：', 'My assigned screening reports: ') : stageName === 'fulltext' ? tr('分配给我的复筛文献：', 'My assigned full-text reports: ') : tr('分配给我的编码文献：', 'My assigned coding reports: ');
        myList.append(node('summary', label + mine.total));
        const list = node('ul');
        for (const row of mine.queue) {
          const item = node('li');
          item.append(button(row.title || row.key, async () => {
            if (!valid() || !await go(stageName === 'coding' ? 'bench' : stageName)) return;
            if (S.task?.task_id !== taskId) return;
            let opened;
            if (stageName === 'coding') {
              opened = await window.RFCodingWorklist?.openRecord(row.key);
            } else opened = await openReadingArticle(stageName, row.key);
            if (!opened)
              alert(tr('当前阅读范围中没有该报告，请检查来源筛选。', 'This report is not in the current reading scope. Check the source filter.'));
          }));
          list.append(item);
        }
        myList.append(list);
        host.append(myList);
      }
      if (!team.can_manage) return;
      const sourceData = await api('/api/tasks/' + encodeURIComponent(taskId) + '/sources');
      if (!valid()) return;
      const form = node('div', null, {className:'card'});
      const recipient = node('select', null, {className:'input', 'ariaLabel':tr('分配给', 'Assign to')});
      for (const member of team.members || []) recipient.append(node('option', member.username || String(member.user_id), {value:String(member.user_id)}));
      const stage = node('select', null, {className:'input', 'ariaLabel':tr('筛选阶段', 'Screening stage')});
      stage.append(node('option', tr('初筛', 'Title and abstract'), {value:'screen'}), node('option', tr('复筛', 'Full text'), {value:'fulltext'}), node('option', tr('编码', 'Coding'), {value:'coding'}));
      const kind = node('select', null, {className:'input', 'ariaLabel':tr('范围', 'Scope')});
      kind.append(node('option', tr('按来源', 'Sources'), {value:'sources'}), node('option', tr('按报告 ID', 'Report IDs'), {value:'sample'}));
      const sources = node('select', null, {className:'input', multiple:true, 'ariaLabel':tr('选择来源', 'Select sources')});
      for (const source of sourceData.sources || []) if (source.active) sources.append(node('option', source.name, {value:source.id}));
      const reports = node('textarea', null, {className:'input', rows:3, hidden:true, placeholder:tr('每行一个报告 ID', 'One report ID per line')});
      reports.style.display = 'none';
      reports.setAttribute('aria-label', reports.placeholder);
      const status = node('p', '', {className:'hint'}); status.setAttribute('role','status');
      const previewBox = node('div');
      let preview = null, pending = null;
      function invalidate() { preview = null; pending = null; previewBox.replaceChildren(); status.textContent = ''; }
      function selection() {
        return {recipient:Number(recipient.value), stage:stage.value, scope_kind:kind.value,
          source_ids:kind.value === 'sources' ? [...sources.selectedOptions].map(x=>x.value) : [],
          report_ids:kind.value === 'sample' ? reports.value.split(/[\s,]+/).filter(Boolean) : []};
      }
      for (const field of [recipient, stage, kind, sources, reports]) field.addEventListener('change', invalidate);
      reports.addEventListener('input', invalidate);
      kind.addEventListener('change', () => {
        sources.hidden = kind.value !== 'sources'; reports.hidden = kind.value !== 'sample';
        sources.style.display = sources.hidden ? 'none' : '';
        reports.style.display = reports.hidden ? 'none' : '';
      });
      const previewButton = button(tr('预览分配', 'Preview assignment'), async () => {
        invalidate(); previewButton.disabled = true;
        try {
          const input = selection();
          const result = await api(base + '?preview=true', {method:'POST', body:input});
          if (!valid() || JSON.stringify(input) !== JSON.stringify(selection())) return;
          preview = result;
          pending = {...input, expected_version:result.version, expected_catalog_revision:result.catalog_revision,
            expected_report_ids:result.report_ids, request_id:crypto.randomUUID()};
          const ids = node('pre', result.report_ids.join('\n'));
          ids.style.cssText = 'max-height:12rem;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere';
          const submit = button(tr('确认分配', 'Confirm assignment'), async () => {
            if (!preview || !pending) return;
            submit.disabled = true;
            try {
              const receipt = await api(base, {method:'POST', body:pending});
              if (!valid()) return;
              status.textContent = tr('已分配，回执修订号：', 'Assigned. Receipt revision: ') + receipt.revision;
              preview = null; pending = null; previewBox.replaceChildren();
              try { await audit(); } catch (_) {
                if (valid()) status.textContent += tr('；记录暂不可用，请稍后查看。', ' History is temporarily unavailable; check it later.');
              }
            } catch (error) {
              if (!valid()) return;
              if (error.status === 409) invalidate();
              status.textContent = error.status === 409 ? tr('范围或权限已改变，请重新预览。', 'The scope or permission changed. Preview again.') : error.message;
            } finally { submit.disabled = false; }
          });
          previewBox.replaceChildren(node('p', tr('将分配报告数：', 'Reports to assign: ') + result.total), ids, submit);
        } catch (error) { if (valid()) status.textContent = error.message; }
        finally { previewButton.disabled = false; }
      });
      const history = node('div');
      async function audit() {
        const who = recipient.value, whichStage = stage.value;
        const data = await api(base + '?stage=' + encodeURIComponent(whichStage) + '&recipient=' + encodeURIComponent(who));
        if (!valid() || who !== recipient.value || whichStage !== stage.value) return;
        history.replaceChildren(node('h4', tr('分配记录', 'Assignment history')));
        const latest = new Map();
        for (const event of data.events) latest.set(event.assignment_id, event);
        for (const event of latest.values()) {
          const line = node('p', (event.event === 'assign' ? tr('有效', 'Active') : tr('已撤销', 'Revoked')) + ' · ' + event.report_ids.length + ' · ' + event.created_at + ' · #' + event.revision);
          if (event.event === 'assign') line.append(' ', button(tr('撤销分配', 'Revoke'), async () => {
            const ok = await RFConfirm({message: tr('撤销分配后，系统将从该成员的分配清单中移除这批报告，已保存的记录和成员权限均不受影响。之后可重新分配。',
              'Once revoked, these reports leave the recipient’s assignment list. Saved work and access rights are unchanged, and you can assign them again later.')});
            if (!ok || !valid()) return;
            try { await api(base + '/' + encodeURIComponent(event.assignment_id) + '/revoke', {method:'POST', body:{expected_revision:event.revision}}); if (valid()) { status.textContent = tr('分配已撤销。', 'Assignment revoked.'); await audit(); } }
            catch (error) {
              if (!valid()) return;
              status.textContent = error.message;
              /* 409 = the assignment changed elsewhere (or is gone): re-read the
                 history so the row shows what the server has now. Other failures
                 (connection, 5xx) leave the row alone. */
              if (error.status === 409) { try { await audit(); } catch (_) { /* keep the refusal message. */ } }
            }
          }));
          history.append(line);
        }
      }
      const auditButton = button(tr('查看分配记录', 'View assignment history'), () => audit().catch(error => { if(valid()) status.textContent=error.message; }));
      form.append(node('p', tr('请选择成员和阶段，再按来源或报告 ID 指定范围并预览分配结果。', 'Choose a member and sources or reports, then preview.')),
        recipient, stage, kind, sources, reports, previewButton, previewBox, status, auditButton, history);
      host.append(form);
    } catch (error) { if (valid()) host.replaceChildren(node('p', error.message, {role:'status'})); }
  }
  shell.addEventListener('toggle', () => { if (shell.open) open(); else epoch++; });
  document.addEventListener('reviewflow:task-context-changed', () => { epoch++; shell.open = false; host.replaceChildren(); });
})();
