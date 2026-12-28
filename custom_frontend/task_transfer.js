/* W5 task package transfer and full-text archives. */
(function () {
  'use strict';

  const {text, literal, button, context, open} = window.RFTaskDialog;
  const prefix = 'taskPackage.';
  const dialogId = 'rf-task-transfer-dialog';
  const scopes = ['all', 'stage1_include', 'stage2_include'];
  const fmt = value => new Intl.NumberFormat(RFLang.get()).format(Number(value) || 0);
  const bytes = value => fmt(value) + ' B';
  const t = (key, params) => T(prefix + key, params || {});
  const copy = (tag, key, params, attrs) => text(tag, prefix + key, params, attrs);
  const entry = (key, action, id) => button(prefix + key, action, {id});
  const hint = {class:'hint'};
  const taskPath = id => '/api/tasks/' + encodeURIComponent(id);
  function codingImageSummary(counts) {
    if (!counts?.count && !counts?.skipped) return null;
    return copy('p', 'package.codingImages', {n:fmt(counts.count), skipped:fmt(counts.skipped)}, hint);
  }

  document.head.append(el('style', {text: `
    #rf-task-transfer-exports>p:empty{display:none}
    #rf-task-transfer-exports>p{grid-column:1/-1;margin:0}
    #rf-task-transfer-dialog[open]{display:flex;flex-direction:column}
    #rf-task-transfer-dialog>.rf-task-content{min-height:0;overflow:auto;
      grid-template-columns:minmax(0,1fr);grid-auto-rows:max-content;overscroll-behavior:contain;
      padding:3px;scroll-padding:6px}
    #rf-task-transfer-dialog>.rf-dialog-actions{flex:none}
    #rf-task-transfer-dialog>p[role=status]{max-height:18dvh;overflow:auto}
    #rf-task-transfer-dialog .rf-task-transfer-field{display:grid;gap:6px}
    #rf-task-transfer-dialog .rf-task-transfer-check{display:flex;align-items:baseline;gap:8px;cursor:pointer}
    #rf-task-transfer-dialog .rf-transfer-privacy{display:grid;gap:8px;margin-block:0 14px}
    #rf-task-transfer-dialog .rf-transfer-privacy p{margin:0;line-height:1.6;color:var(--ink)}
    #rf-task-transfer-dialog .rf-transfer-privacy select{min-width:0;width:100%;font:inherit}
    #rf-task-transfer-dialog .rf-transfer-privacy select:disabled{opacity:1;cursor:default}
    #rf-task-transfer-dialog .rf-transfer-consent{margin-block:12px 0;font-weight:600}
    #rf-task-transfer-dialog .rf-task-transfer-check[hidden]{display:none}
    #rf-task-transfer-dialog input[type=checkbox]{accent-color:var(--primary)}
    #rf-task-transfer-dialog input[type=file]::file-selector-button{font:inherit;
      margin-inline-end:8px;padding:5px 8px;border:1px solid var(--border);border-radius:6px;
      color:var(--primary-dark);background:var(--primary-light);cursor:pointer}
  `}));

  const exportPage = document.querySelector('.page[data-p=export]');
  const taskPanel = document.getElementById('wf-panel-tasks') || document.querySelector('.page[data-p=home]');
  const taskGrid = document.getElementById('hubGrid');
  const importButton = entry('import.entry', openImport, 'rf-package-import');
  const archiveButton = entry('archive.entry', () => openExport(true), 'rf-archive-export');
  const packageButton = entry('package.entry', () => openExport(false), 'rf-package-export');
  const exportNotice = el('p', {...hint, role:'status'});
  const exportCard = el('section', {class:'card rf-export-tools', id:'rf-task-transfer-exports', hidden:''},
    copy('h3', 'exports.title', null, {'data-io-text':prefix + 'exports.title'}),
    el('div', {class:'rf-export-tool-actions'}, archiveButton, packageButton), exportNotice);
  (document.getElementById('io-export-panel') || exportPage)?.append(exportCard);
  const importCard = el('div', {class:'row'}, importButton);
  if (taskGrid?.parentElement === taskPanel) taskGrid.before(importCard);
  else taskPanel?.append(importCard);

  /* The page shows what the server said. For a task without an owner on record
     that is the server's own sentence, which tells who can register as its owner. */
  function describeError(error) {
    return error.message;
  }

  let permissionTicket = 0;
  async function refreshPermission() {
    const ticket = ++permissionTicket;
    exportCard.hidden = true;
    archiveButton.hidden = packageButton.hidden = true;
    exportNotice.textContent = '';
    if (!S.task || !S.user || S.page !== 'export') return;
    const scope = context();
    try {
      const policy = await api(taskApi() + '/workflow-settings');
      if (ticket !== permissionTicket || scope !== context() || S.page !== 'export') return;
      archiveButton.hidden = packageButton.hidden = policy.can_manage !== true;
      exportCard.hidden = policy.can_manage !== true;
    } catch (error) {
      if (ticket !== permissionTicket || scope !== context() || S.page !== 'export') return;
      exportNotice.textContent = describeError(error);
      exportCard.hidden = false;
    }
  }

  function memberList(members) {
    return el('ul', {class:'rf-task-list'},
      (members || []).map(member => el('li', {}, literal('b', member.path), ' · ',
        literal('span', bytes(member.size)))));
  }

  function downloadName(disposition, fallback) {
    const extended = disposition?.match(/filename\*\s*=\s*UTF-8''([^;]+)/i);
    let name;
    if (extended) {
      try { name = decodeURIComponent(extended[1].trim()); } catch (_) { /* Use the quoted filename. */ }
    }
    name ||= disposition?.match(/filename\s*=\s*(?:"([^"]*)"|([^;]+))/i)?.slice(1).find(Boolean)?.trim();
    return (name || fallback).replace(/[\\/\x00-\x1f\x7f]/g, '_');
  }

  async function download(response, fallback, active) {
    const blob = await response.blob();
    if (!active()) return;
    const url = URL.createObjectURL(blob);
    const link = el('a', {href:url, download:downloadName(response.headers.get('content-disposition'), fallback)});
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  }

  function archiveSummary(headers) {
    const exported = Number(headers.get('x-archive-exported')) || 0;
    const skipped = Number(headers.get('x-archive-skipped')) || 0;
    const reasons = new URLSearchParams((headers.get('x-archive-skipped-reasons') || '').replace(/,/g, '&'));
    const details = [copy('p', 'archive.summary', {exported:fmt(exported), skipped:fmt(skipped)})];
    if (!exported && !skipped) details.push(copy('p', 'archive.empty'));
    const missing = Number(reasons.get('missing_file'));
    const unreadable = Number(reasons.get('unreadable'));
    if (missing) details.push(copy('p', 'archive.skippedMissing', {n:fmt(missing)}), copy('p', 'fulltext.recovery'));
    if (unreadable) details.push(copy('p', 'archive.skippedUnreadable', {n:fmt(unreadable)}));
    return details;
  }

  function packageSummary(headers) {
    return [copy('p', 'package.downloaded', {
      n:fmt(headers.get('x-package-members')),
      pdfs:fmt(headers.get('x-package-pdfs')),
      skipped:fmt(headers.get('x-package-pdfs-skipped')),
      bytes:bytes(headers.get('x-package-bytes'))
    })];
  }

  async function openExport(archive) {
    const scopeKey = context();
    if (!S.task || !S.user || !await WorkflowControls.guard() || scopeKey !== context()) return;
    const taskId = S.task.task_id;
    const ui = open(dialogId, prefix + (archive ? 'archive.entry' : 'package.entry'), {taskScoped:true});
    if (!ui) return;
    const active = () => ui.active && scopeKey === context();
    const scope = el('select', {id:'rf-archive-scope', class:'input', 'aria-label':t('archive.scope.label')},
      scopes.map(value => copy('option', 'archive.scope.' + value, null, {value})));
    const include = el('input', {type:'checkbox'});
    include.checked = true;
    const includeSearch = el('input', {type:'checkbox'});
    includeSearch.checked = true;
    const backupOption = copy('option', 'package.backup', null, {value:'backup'});
    backupOption.hidden = backupOption.disabled = true;
    const kind = el('select', {id:'rf-package-type', class:'input', 'aria-describedby':'rf-package-privacy'},
      copy('option', 'package.handoff', null, {value:'handoff'}), backupOption);
    kind.value = 'handoff';
    const privacy = el('p', {role:'status', id:'rf-package-privacy'});
    const consent = el('input', {id:'rf-confirm-backup', type:'checkbox'});
    const confirmRow = el('label', {class:'rf-task-transfer-check rf-transfer-consent'},
      consent, copy('span', 'package.confirmPrivate'));
    const isBackup = () => !archive && kind.value === 'backup';
    let canBackup = false;
    const preflight = el('div', {class:'rf-task-section'});
    const summary = el('div', {class:'rf-task-section', role:'status'});
    const retryNoPdfs = entry('package.retryWithoutPdfs', () => {
      include.checked = false;
      void loadPreflight(true);
    }, 'rf-package-without-pdfs');
    retryNoPdfs.hidden = true;
    const action = button('导出', runExport, {class:'btn b-inc'});
    action.disabled = true;
    const retryPreflight = button('Retry / refresh', () => loadPreflight());
    retryPreflight.hidden = true;
    ui.actions.prepend(action, retryNoPdfs, retryPreflight);
    ui.content.append(literal('p', S.task.name),
      archive
        ? el('div', {class:'rf-task-transfer-field'}, el('label', {for:scope.id}, t('archive.scope.label')), scope,
          copy('p', 'archive.nameExample', {name:'AB12CD34-王-2022.pdf'}, hint))
        : el('div', {},
          el('div', {class:'rf-transfer-privacy'},
            copy('label', 'package.type', null, {for:'rf-package-type'}), kind, privacy),
          el('label', {class:'rf-task-transfer-check'}, include, el('span', {text:t('package.includePdfs')})),
          el('label', {class:'rf-task-transfer-check'}, includeSearch, el('span', {text:t('package.includeSearch')})),
          confirmRow),
      preflight, summary);

    let limits = null;
    let mustExcludePdfs = false;
    function setBusy(value) {
      ui.setBusy(value);
      include.disabled = value;
      includeSearch.disabled = value;
      kind.disabled = value || (!canBackup && !isBackup());
      consent.disabled = value || !isBackup() || !canBackup || !limits;
      scope.disabled = value;
      retryNoPdfs.disabled = value;
      retryPreflight.disabled = value;
      action.disabled = value || !limits || (!archive && (limits.over_limit || mustExcludePdfs))
        || (isBackup() && (!canBackup || !consent.checked))
        || (archive && scope.value === 'all' && limits.archive_export?.over_limit === true);
    }
    scope.addEventListener('change', () => setBusy(false));
    kind.addEventListener('change', () => loadPreflight());
    consent.addEventListener('change', () => setBusy(false));
    include.addEventListener('change', () => loadPreflight());
    includeSearch.addEventListener('change', () => loadPreflight());

    async function loadPreflight(exportAfter = false) {
      if (!active() || ui.busy) return;
      limits = null;
      mustExcludePdfs = false;
      consent.checked = false;
      confirmRow.hidden = !isBackup();
      privacy.textContent = t(isBackup() ? 'package.backupNotice' : 'package.handoffNotice');
      setBusy(true);
      retryNoPdfs.hidden = retryPreflight.hidden = true;
      summary.replaceChildren();
      preflight.replaceChildren();
      ui.status.textContent = t('working');
      try {
        limits = await api(taskPath(taskId) + '/package/preflight?include_pdfs=' + String(include.checked)
          + '&include_search=' + String(!archive && includeSearch.checked)
          + (archive ? '&archive_only=true' : '&package_type=' + kind.value));
        if (!active()) return;
        if (!archive) {
          canBackup = limits.full_backup_allowed === true;
          if (limits.package_type !== kind.value || (isBackup() && !canBackup)) {
            limits = null;
            throw new Error(t('package.unsupported'));
          }
          backupOption.hidden = backupOption.disabled = !canBackup;
        }
        ui.status.textContent = '';
        if (archive) {
          const estimate = limits.archive_export;
          if (estimate) preflight.append(copy('p', 'package.fulltextBytes', {bytes:bytes(estimate.bytes)}, hint));
          if (estimate?.over_limit) preflight.append(copy('p', 'archive.overLimit', null, hint));
        } else {
          const counts = limits.fulltexts || {};
          preflight.append(copy('h3', 'package.preflight'),
            copy('p', 'package.members', {n:fmt(limits.members?.length)}, hint),
            copy('p', 'package.fulltexts', {n:fmt(counts.count), skipped:fmt(counts.skipped)}, hint),
            copy('p', 'package.fulltextBytes', {bytes:bytes(counts.bytes)}, hint),
            copy('p', 'package.totalBytes', {bytes:bytes(limits.total_bytes)}, hint),
            el('p', {...hint, text:T('筛选员：{0}', (limits.source_task?.screeners || []).join('、') || '—')}),
            memberList(limits.members));
          const images = codingImageSummary(limits.coding_images);
          if (images) preflight.append(images);
          preflight.append(copy('p', !includeSearch.checked ? 'package.searchOmitted' : limits.features?.includes('search_state') ? 'package.searchIncluded' : 'package.searchMissing', null, hint),
            copy('p', 'package.portability', null, hint));
          if (limits.search_backup === 'missing') preflight.append(copy('p', 'package.backupMissing', null, hint));
          if (limits.members_over_limit) {
            preflight.append(copy('p', 'package.memberLimit', {n:fmt(limits.member_limit)}, hint));
          } else if (limits.over_limit) {
            preflight.append(copy('p', include.checked ? 'package.tooLarge' : 'package.overLimit', null, hint));
          }
          retryNoPdfs.hidden = limits.suggest_exclude_pdfs !== true;
        }
      } catch (error) {
        if (!active()) return;
        ui.status.textContent = describeError(error);
        retryPreflight.hidden = false;
      } finally {
        if (active()) setBusy(false);
      }
      if (exportAfter && active() && !action.disabled) await runExport();
    }

    async function runExport() {
      if (!active() || action.disabled) return;
      if (!archive && (limits?.package_type !== kind.value || (isBackup() && !consent.checked))) return;
      const includePdfs = include.checked;
      const includeSearchData = includeSearch.checked;
      const path = archive ? '/fulltext/archive-export' : '/package/export';
      summary.replaceChildren();
      ui.status.textContent = t('working');
      setBusy(true);
      try {
        const response = await api(taskPath(taskId) + path, {
          method:'POST', body:archive ? {scope:scope.value} : {
            include_pdfs:includePdfs, include_search:includeSearchData, package_type:kind.value,
            confirm_private_data:isBackup() && consent.checked
          }, response:true
        });
        if (!archive && response.headers.get('x-package-type') !== kind.value) {
          throw new Error(t('package.unsupported'));
        }
        await download(response, archive ? 'fulltext_archive.zip' : 'task_' + kind.value + '.zip', active);
        if (!active()) return;
        ui.status.textContent = '';
        summary.replaceChildren(...(archive ? archiveSummary(response.headers) : packageSummary(response.headers)));
      } catch (error) {
        if (!active()) return;
        ui.status.textContent = describeError(error);
        if (!archive && error.status === 413 && includePdfs) {
          mustExcludePdfs = true;
          retryNoPdfs.hidden = false;
          summary.replaceChildren(copy('p', 'package.tooLarge', null, hint));
        }
      } finally {
        consent.checked = false;
        if (active()) setBusy(false);
      }
    }

    await loadPreflight();
  }

  function slugList(mapping) {
    const pairs = Object.entries(mapping || {});
    if (!pairs.length) return null;
    return el('div', {}, copy('h3', 'import.slugMapTitle'),
      el('ul', {class:'rf-task-list'}, pairs.map(([source,target]) => copy('li', 'import.slugMap', {source,target}))));
  }

  async function openImport() {
    const auth = AUTH_TOKEN;
    if (!S.user || !await WorkflowControls.guard() || auth !== AUTH_TOKEN) return;
    const ui = open(dialogId, prefix + 'import.entry');
    if (!ui) return;
    const active = () => ui.active && auth === AUTH_TOKEN;
    const input = el('input', {type:'file', accept:'.zip,application/zip', class:'input',
      'aria-label':t('import.entry')});
    const previewBox = el('div', {class:'rf-task-section'});
    const previewButton = entry('import.preview', preview, 'rf-package-preview');
    const confirmButton = entry('import.confirm', confirm, 'rf-package-confirm');
    confirmButton.className = 'btn b-inc';
    ui.actions.prepend(previewButton, confirmButton);
    ui.content.append(input, previewBox);
    let checked = null;
    let completed = false;

    function setBusy(value) {
      ui.setBusy(value);
      input.disabled = value || completed;
      previewButton.disabled = value || completed || !input.files.length;
      confirmButton.hidden = !checked || completed;
      confirmButton.disabled = value;
    }
    setBusy(false);
    input.addEventListener('change', () => {
      checked = null;
      ui.status.textContent = '';
      previewBox.replaceChildren();
      setBusy(false);
    });

    async function preview() {
      const file = input.files[0];
      if (!active() || !file || ui.busy) return;
      checked = null;
      previewBox.replaceChildren();
      setBusy(true);
      ui.status.textContent = t('working');
      try {
        const form = new FormData();
        form.append('package', file);
        const data = await api('/api/tasks/import-package/preflight', {method:'POST', form});
        if (!active()) return;
        checked = {file, sha256:data.package_sha256};
        const parts = [
          copy('h3', 'import.sourceTask', {name:data.source_task?.display_name || data.source_task?.task_id || '—'}),
          data.package_type === 'handoff' ? copy('p', 'package.handoffNotice')
            : data.package_type === 'backup' ? copy('p', 'package.backupNotice')
            : copy('p', 'import.legacyPrivacy'),
          copy('p', 'package.members', {n:fmt(data.members?.length)}, hint),
          copy('p', 'package.totalBytes', {bytes:bytes(data.total_bytes)}, hint),
          copy('p', 'package.fulltexts', {n:fmt(data.fulltexts?.count), skipped:fmt(data.fulltexts?.skipped)}, hint),
          codingImageSummary(data.coding_images),
          el('p', {...hint, text:T('筛选员：{0}', (data.source_task?.screeners || []).join('、') || '—')}),
          memberList(data.members),
          slugList(data.slug_map)
        ];
        if (data.warnings?.includes('fulltext_files_missing')) parts.push(copy('p', 'import.skippedWarning', null, hint));
        if (data.schema && !data.features?.includes('coding_images')) {
          parts.push(copy('p', 'import.legacyCodingImages', null, hint));
        }
        parts.push(copy('p', data.features?.includes('search_state') ? 'package.searchIncluded' : 'package.searchMissing', null, hint),
          copy('p', 'package.portability', null, hint),
          copy('p', 'import.workspaceUndo', null, hint));
        if (data.search_backup === 'missing') parts.push(copy('p', 'package.backupMissing', null, hint));
        previewBox.replaceChildren(...parts.filter(Boolean));
        ui.status.textContent = '';
      } catch (error) {
        if (active()) ui.status.textContent = describeError(error);
      } finally {
        if (active()) setBusy(false);
      }
    }

    async function confirm() {
      if (!active() || !checked || checked.file !== input.files[0] || ui.busy) return;
      setBusy(true);
      ui.status.textContent = t('working');
      const form = new FormData();
      form.append('package', checked.file);
      form.append('preview_sha256', checked.sha256);
      try {
        const result = await api('/api/tasks/import-package', {method:'POST', form});
        if (!active()) return;
        completed = true;
        ui.status.textContent = '';
        previewBox.replaceChildren(...[
          copy('p', 'import.done', {name:result.display_name}),
          copy('p', 'import.restored', {n:fmt(result.fulltexts_restored), m:fmt(result.fulltexts_skipped)}),
          codingImageSummary(result.coding_images),
          result.fulltexts_neutralized ? copy('p', 'import.neutralized', {n:fmt(result.fulltexts_neutralized)}, hint) : null,
          slugList(result.member_slug_map)
        ].filter(Boolean));
        await loadTasks();
        if (!active()) return;
        await pickTask(result.task_id, {silent:true});
        if (active()) await go('home', {guarded:true});
        if (active()) document.getElementById('wf-tab-tasks')?.click();
      } catch (error) {
        if (active()) {
          ui.status.textContent = describeError(error);
          if (error.messageKey === 'task_package.package_preview_mismatch') checked = null;
        }
      } finally {
        if (active()) setBusy(false);
      }
    }
  }

  document.addEventListener('reviewflow:task-context-changed', refreshPermission);
  document.addEventListener('reviewflow:workspace-changed', refreshPermission);
  void refreshPermission();
})();
