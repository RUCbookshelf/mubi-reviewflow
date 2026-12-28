/* 任务库整理在页面上的两处（接口在 custom_backend/library_compaction，只有数、时间和状态）：

- 任务设置里的一块（首页「任务与团队」页签，任务流程那张卡的最后）：一句说明、一行状态、
  「现在整理」。只有负责人看得到——能改流程设置的人（workflow-settings 的 can_manage）；
  别人连空壳都没有。
- 导入被整理挡住的时候（导入接口回 409 library_compaction_in_progress）：导入页上写服务器
  那句话，下面一行当前进度；整理一结束那句话收起来（它说的是「正在整理」），换成「可以重新
  导入了」，导入按钮恢复，选好的文件还在。不自动重新导入。读不到状态（比如没有权限）就只有
  服务器那句话。

什么时候什么都不出现、一个请求都不发：/api/runtime 没报 library_compaction（开关关着、
老服务器、读不到）——进入应用时读一次。桌面模式和服务器模式是同一块界面。

进度是活的：排队中 / 正在做时每一两秒读一次，做完停在结果上；离开这一页（换了应用页面、
换了首页页签、切到别的浏览器标签页、换了任务）就不再读，回来看再读。 */

(() => {
  'use strict';
  const TICK = 1500;                       // 排队中 / 正在做：隔这么久再读一次
  const STALE = 10000;                     // 回到这一页时，上一次读已经这么久：再读一次
  const FRESH_MS = 5 * 60 * 1000;          // 五分钟以内做完的算「刚刚整理完」
  const UNFINISHED = new Set(['queued', 'running']);
  const STEPS = {check: '正在整理：检查记录…', size: '正在检查待处理记录数…', backup: '正在备份任务库…',
    verify: '正在检查任务库完整性…'};
  /* 失败原因（error.code）各一句；不认识的原因只说前一句，不把代码给用户看。 */
  const REASONS = {
    insufficient_disk_space: '磁盘空间不足，本次未执行整理。',
    backup_failed: '无法创建任务库备份。',
    backup_unverified: '任务库备份未通过验证。',
    library_busy: '任务库持续被占用。',
    integrity_check: '整理后的任务库未通过完整性检查。'};
  let switchedOn = false;

  const scopeNow = () => JSON.stringify([S.user?.user_id || '', S.task?.task_id || '']);
  const number = value => value === null || value === undefined || value === '' || !Number.isFinite(Number(value))
    ? null : Number(value);
  const locale = () => (typeof RFLang === 'undefined' ? undefined : RFLang.get());
  function theTime(iso) {
    const at = new Date(iso);
    return Number.isNaN(at.getTime()) ? '' : at.toLocaleString(locale(), {dateStyle: 'medium', timeStyle: 'short'});
  }
  const codeIs = (error, code) => !!error && (error.errorCode === code || error.messageKey === code);

  /* 一份状态回答，页面上怎么说。lines 是状态行的几句；spinner：转圈（没有可量的进度）；
     bar：一根进度条（只有整理那一步有数，别的时候 null）。tone 给样式用。 */
  const words = (tone, lines, {spinner = false, bar = null} = {}) => ({tone, spinner, bar, lines});
  function describe(view, now = Date.now()) {
    const state = typeof view?.state === 'string' ? view.state : '';
    if (state === 'queued') return words('busy', [T('已加入队列，等待整理。')], {spinner: true});
    if (state === 'running') {
      const total = number(view.records_total);
      if (view.phase === 'compact' && total !== null) {
        const done = Math.max(0, Math.min(total, number(view.records_done) || 0));
        return words('busy', [T('正在整理，已处理 {0} 条记录，共 {1} 条', done, total)], {bar: {done, total}});
      }
      return words('busy', [T(STEPS[view.phase] || '正在整理…')], {spinner: true});
    }
    if (state === 'done') {
      const handled = number(view.records_done) ?? number(view.records_total) ?? 0;
      const cleared = (number(view.cleared_article_json) || 0) + (number(view.cleared_original_json) || 0);
      const ended = Date.parse(view.finished_at || '');
      const fresh = !Number.isFinite(ended) || (now - ended >= 0 && now - ended < FRESH_MS);
      const lines = [fresh
        ? T('整理完成。已处理 {0} 条记录，清除 {1} 处冗余内容。', handled, cleared)
        : T('上次整理时间为 {0}，共处理 {1} 条记录，清除 {2} 处冗余内容。', theTime(view.finished_at), handled, cleared)];
      if (view.vacuum?.done === false) lines.push(T('本次未整理数据库碎片。可手动整理任务库以释放磁盘空间。'));
      if (view.backup_kept === true) lines.push(T('已保留整理前的备份。后续打开任务时，系统会在任务库通过检查后自动删除备份。'));
      return words(fresh ? 'fresh' : 'ok', lines);
    }
    if (state === 'nothing_to_do') return words('ok', [T('没有需要整理的记录。')]);
    if (state === 'needs_manual') return words('warn', [
      T('待处理记录共 {0} 条，超过自动整理上限（5 万条）。请手动整理任务库。', number(view.records_total) ?? 0)]);
    if (state === 'failed') {
      const reason = view.error && typeof view.error.code === 'string' ? REASONS[view.error.code] : null;
      return words('danger', [T('上次任务库整理未完成。'), ...(reason ? [T(reason)] : [])]);
    }
    if (state === 'interrupted') return words('warn', [T('上次整理已中断。下次打开任务时，系统将重新检查任务库。')]);
    return words('idle', [T('尚未整理任务库。')]);
  }

  /* 把一份说法画到一个状态容器里（转圈、一句一行、它后面那根进度条）。 */
  function paint(host, what) {
    const track = host.parentElement.querySelector('.rf-libcomp-track');
    host.replaceChildren(...what.lines.map(text => el('span', {class: 'rf-libcomp-line', text})));
    if (what.spinner) host.firstElementChild.prepend(el('i', {class: 'rf-libcomp-spinner', 'aria-hidden': 'true'}));
    host.dataset.tone = what.tone;
    if (!track) return;
    track.hidden = !what.bar;
    if (!what.bar) return;
    const percent = Math.max(0, Math.min(100, what.bar.total ? Math.round(what.bar.done * 100 / what.bar.total) : 0));
    track.setAttribute('aria-valuemax', String(what.bar.total));
    track.setAttribute('aria-valuenow', String(what.bar.done));
    track.firstElementChild.style.width = percent + '%';
  }
  const trackOf = label => {
    const track = el('div', {class: 'rf-libcomp-track', role: 'progressbar', 'aria-label': T(label),
      'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': '0', hidden: ''}, el('i', {class: 'rf-libcomp-fill'}));
    return track;
  };

  /* ---- 任务设置里的那一块 ---- */
  const block = {node: null, about: null, status: null, track: null, start: null, view: null,
    scope: '', readAt: 0, timer: 0, ticket: 0, inFlight: false, known: false};
  const ownerNow = () => window.WorkflowControls?.settings?.()?.can_manage === true;
  const allowed = () => switchedOn && !!S.task && ownerNow();
  const shown = () => !!block.node && !block.node.hidden && block.node.isConnected && S.page === 'home'
    && !document.getElementById('wf-panel-tasks')?.hidden && !document.hidden;
  const statusPath = () => taskApi() + '/library-compaction';

  function ensureBlock() {
    if (block.node) return;
    const host = document.getElementById('wf-team-management');
    if (!host) return;
    const title = el('h4', {id: 'rf-libcomp-title', text: T('任务库整理')});
    block.start = el('button', {type: 'button', class: 'btn b-out sm rf-libcomp-start', text: T('现在整理')});
    block.start.addEventListener('click', startNow);
    block.about = el('p', {class: 'hint rf-libcomp-about',
      text: T('系统在打开任务时和文献导入完成后自动整理任务库。整理时，系统先备份原始数据，再清理导入记录中的冗余内容，以减少存储占用并提高保存效率。')});
    block.status = el('p', {class: 'rf-libcomp-status', role: 'status', 'aria-live': 'polite'});
    block.track = trackOf('任务库整理进度');
    block.node = el('section', {class: 'rf-libcomp', id: 'rf-library-compaction', 'aria-labelledby': title.id, hidden: ''},
      el('div', {class: 'team-heading'}, title, block.start), block.about,
      el('div', {class: 'rf-libcomp-live'}, block.status, block.track));
    host.append(block.node);
  }
  const stop = () => { clearTimeout(block.timer); block.timer = 0; };

  /* 排队中 / 正在做才接着读；这一页不在眼前就不读。 */
  function follow() {
    stop();
    if (UNFINISHED.has(block.view?.state) && shown()) block.timer = setTimeout(() => read(), TICK);
  }
  function renderBlock() {
    if (!block.node) return;
    const busy = UNFINISHED.has(block.view?.state);
    block.start.textContent = T(busy ? '正在整理…' : '现在整理');
    block.start.disabled = busy;
    block.start.setAttribute('aria-busy', String(busy));
    block.node.classList.toggle('is-busy', busy);
    if (block.known) paint(block.status, describe(block.view));
  }
  function show(view) {
    const wasBusy = UNFINISHED.has(block.view?.state);
    block.view = view;
    block.known = true;
    /* 这一页看着它做完的：状态行亮一下，看得出是刚做完的（不弹窗）。 */
    if (wasBusy && view?.state === 'done') {
      block.node.classList.remove('is-fresh');
      void block.node.offsetWidth;
      block.node.classList.add('is-fresh');
    }
    renderBlock();
  }
  /* 连空壳都不留：不是负责人，或者服务器说这个功能关着。 */
  function close() {
    stop();
    block.ticket++;
    block.inFlight = false;
    block.view = null;
    block.known = false;
    block.readAt = 0;
    if (block.node) block.node.hidden = true;
  }
  /* 读一次状态。同一个任务同一时候只读一份；换了任务，老任务那份还没回来也不挡新的。 */
  async function read() {
    const scope = scopeNow();
    if (!allowed() || (block.inFlight && block.readingScope === scope)) return;
    const ticket = ++block.ticket;
    block.inFlight = true;
    block.readingScope = scope;
    let view;
    try { view = await api(statusPath()); }
    catch (error) {
      if (ticket === block.ticket && scope === scopeNow()) {
        block.readAt = Date.now();
        if (codeIs(error, 'library_compaction_disabled') && error.status === 409) turnOff();
        else { block.view = null; block.known = false; renderBlock(); paint(block.status, words('danger',
          [error.message || T('请求失败（{0}）', error.status)])); }
      }
      return;
    } finally { if (ticket === block.ticket) block.inFlight = false; }
    if (ticket !== block.ticket || scope !== scopeNow()) return;
    block.readAt = Date.now();
    show(view);
    follow();
  }
  /* 流程设置读回来了（workflow_controls 每次读完都叫）：是负责人才有这一块；换了任务、或者
     很久没读，就读一次状态。 */
  function policy() {
    if (!allowed()) { close(); return; }
    ensureBlock();
    if (!block.node) return;
    block.node.hidden = false;
    const scope = scopeNow();
    if (block.scope !== scope) {
      block.scope = scope;
      stop();
      block.view = null;
      block.known = false;
      block.readAt = 0;
      block.node.classList.remove('is-fresh');
    }
    renderBlock();
    wake();
  }
  /* 回到这一页（页面、页签、浏览器标签页）：状态放久了再读一次；在做的话接着读。 */
  function wakeBlock() {
    if (!allowed()) { close(); return; }
    if (!block.node) return;
    if (!shown()) { stop(); return; }
    if (!block.readAt || Date.now() - block.readAt > STALE || (UNFINISHED.has(block.view?.state) && !block.timer)) read();
  }
  const wake = () => { wakeBlock(); wakeImport(); };
  async function startNow() {
    if (!allowed() || UNFINISHED.has(block.view?.state)) return;
    const scope = scopeNow();
    block.start.disabled = true;
    try {
      show(await api(statusPath(), {method: 'POST'}));
    } catch (error) {
      if (scope !== scopeNow()) return;
      if (error?.status === 409 && codeIs(error, 'library_compaction_in_progress')) { block.readAt = 0; await read(); }
      else if (error?.status === 409 && codeIs(error, 'library_compaction_disabled')) turnOff();
      else toast(error?.message || T('请求失败（{0}）', error?.status), 'warn');
    } finally {
      if (scope === scopeNow()) { follow(); renderBlock(); }
    }
  }
  function relabel() {
    if (!block.node) return;
    document.getElementById('rf-libcomp-title').textContent = T('任务库整理');
    block.about.textContent = T('系统在打开任务时和文献导入完成后自动整理任务库。整理时，系统先备份原始数据，再清理导入记录中的冗余内容，以减少存储占用并提高保存效率。');
    block.track.setAttribute('aria-label', T('任务库整理进度'));
    renderBlock();
    importRelabel();
  }

  /* ---- 导入被整理挡住 ---- */
  const refused = {node: null, said: null, progress: null, track: null, view: null, key: '', params: null,
    raw: '', taskId: '', timer: 0, ticket: 0, inFlight: false, held: false, waiting: false, over: false};
  /* 整理停下来以后，导入页那一行怎么说（按钮照旧恢复、选好的文件照旧留着、不自动重新导入）。
     做完了才说「整理完了」；没做完、中途停下按实情说。别的结束（要处理的记录太多、自动整理没接；
     读不出是什么状态）都说「停下了」那一句：不说做完了，也不编原因。 */
  const ENDED = {
    done: ['fresh', '任务库整理完成，可重新导入文献。'],
    failed: ['warn', '任务库整理已停止，可重新导入文献。'],
    interrupted: ['warn', '任务库整理已中断，现可重新导入文献。下次打开任务时，系统将重新检查任务库。'],
  };
  const endedWords = state => ENDED[state === 'nothing_to_do' ? 'done' : state] || ENDED.failed;
  const importShown = () => !!refused.node && refused.node.isConnected && S.page === 'import' && !document.hidden;

  function ensureNotice() {
    if (refused.node) return refused.node;
    const upload = document.getElementById('io-upload');
    if (!upload) return null;
    refused.said = el('p', {class: 'rf-libcomp-import-said'});
    refused.progress = el('p', {class: 'rf-libcomp-status rf-libcomp-import-progress', role: 'status', 'aria-live': 'polite'});
    refused.track = trackOf('任务库整理进度');
    refused.node = el('div', {class: 'rf-libcomp-import', id: 'rf-libcomp-import', hidden: ''}, refused.said,
      el('div', {class: 'rf-libcomp-live'}, refused.progress, refused.track));
    /* Under the list of the chosen files, right above the import button. */
    const submit = upload.querySelector('.upload-submit');
    if (submit) submit.before(refused.node); else upload.append(refused.node);
    document.getElementById('ioImportStart')?.addEventListener('click', clearNotice);
    return refused.node;
  }
  const stopWaiting = () => { clearTimeout(refused.timer); refused.timer = 0; };
  /* 等整理的时候导入按钮不能点；整理完了再放行（选好的文件还在队列里）。 */
  function hold(on) {
    refused.held = on;
    window.ImportExportWorkspace?.refreshQueue?.();
  }
  function clearNotice() {
    if (!refused.node) return;
    stopWaiting();
    refused.ticket++;
    refused.view = null;
    refused.waiting = false;
    refused.node.hidden = true;
    refused.node.classList.remove('is-over');
    hold(false);
  }
  function paintProgress() {
    if (!refused.node) return;
    /* 服务器那句话说的是「正在整理」：整理一结束它就不对了，收起来，只留「可以重新导入了」那一句怎么说
       结束的（读不到状态时不知道结束没有，那句话照旧留着）。 */
    refused.said.hidden = refused.over;
    refused.node.classList.toggle('is-over', refused.over);
    if (refused.over) {
      const [tone, words_] = endedWords(refused.view?.state);
      paint(refused.progress, words(tone, [T(words_)]));
    } else if (refused.view && UNFINISHED.has(refused.view.state)) paint(refused.progress, describe(refused.view));
    else { refused.progress.replaceChildren(); refused.track.hidden = true; }
  }
  function followImport() {
    stopWaiting();
    refused.waiting = UNFINISHED.has(refused.view?.state);
    if (refused.waiting && importShown()) refused.timer = setTimeout(readImport, TICK);
  }
  /* 回到导入页（换了页面、浏览器标签页）：还在等就接着读；不在这一页就不读。 */
  function wakeImport() {
    if (!refused.waiting) return;
    if (!importShown()) { stopWaiting(); return; }
    if (!refused.inFlight && !refused.timer) readImport();
  }
  async function readImport() {
    if (!refused.node || refused.inFlight || !importShown()) return;
    const taskId = refused.taskId, ticket = ++refused.ticket;
    refused.inFlight = true;
    let view;
    try { view = await api(statusPath()); }
    catch (_) {
      /* 读不到（没有权限、一时连不上）：这一行停在最后一次读到的样子，不再读。 */
      if (ticket === refused.ticket) { refused.waiting = false; stopWaiting(); }
      return;
    } finally { refused.inFlight = false; }
    if (ticket !== refused.ticket || S.task?.task_id !== taskId) return;
    settled(view);
  }
  function settled(view) {
    refused.view = view;
    refused.over = !UNFINISHED.has(view?.state);
    paintProgress();
    hold(!refused.over);
    followImport();
  }
  /* 导入请求被整理挡住了（409 library_compaction_in_progress）。导入页上说：服务器那句话，
     下面一行进度。接下了回答 true（页面不再提示那句话）；这一页没有导入那块、或者功能
     关着，回答 false（页面照原来的做法提示）。 */
  function importRefused(error) {
    if (!switchedOn || !S.task) return false;
    if (!(error?.status === 409 && codeIs(error, 'library_compaction_in_progress'))) return false;
    if (!ensureNotice()) return false;
    const taskId = S.task.task_id, ticket = ++refused.ticket;
    stopWaiting();
    refused.taskId = taskId;
    refused.key = error.messageKey || error.errorCode || '';
    refused.params = error.params || null;
    refused.raw = error.message || '';
    refused.view = null;
    refused.over = false;
    refused.waiting = false;
    refused.node.hidden = false;
    refused.node.classList.remove('is-over');
    refused.said.textContent = refused.raw;
    paintProgress();
    hold(false);
    api(statusPath()).then(view => {
      if (ticket !== refused.ticket || S.task?.task_id !== taskId) return;
      settled(view);
    }, () => { /* 读不到状态：只有服务器那句话，不加进度那一行。 */ });
    return true;
  }
  /* 那句话换了语言怎么说：还是服务器的那一句（按它的键取词），取不到就留原来那句。 */
  const saidWords = () => (refused.key && window.RFServerMessage?.(refused.key, refused.params || {})) || refused.raw || '';
  function importRelabel() {
    if (!refused.node || refused.node.hidden) return;
    refused.said.textContent = saidWords();
    refused.track.setAttribute('aria-label', T('任务库整理进度'));
    paintProgress();
  }
  /* 换了任务、退出了登录、功能关着：这一块收走，导入按钮放行。 */
  function importReset() {
    if (!refused.node) return;
    clearNotice();
  }
  /* 功能关着（进入应用时服务器没报，或者后来接口回 409 library_compaction_disabled）：这次打开的
     页面从这时起当作关着——什么都不显示，也不再问。 */
  function turnOff() {
    switchedOn = false;
    close();
    importReset();
  }

  document.addEventListener('reviewflow:task-context-changed', () => { block.scope = ''; close(); importReset(); });
  document.addEventListener('reviewflow:language-changed', relabel);
  document.addEventListener('reviewflow:workspace-changed', wake);
  /* 切到别的浏览器标签页就不读了，回来接着读。 */
  document.addEventListener('visibilitychange', () => { if (document.hidden) { stop(); stopWaiting(); } else wake(); });
  /* 首页换了页签：这一块在眼前才读。 */
  const watchTabs = new MutationObserver(() => wake());
  const panels = document.getElementById('wf-panel-tasks');
  if (panels) watchTabs.observe(panels, {attributes: true, attributeFilter: ['hidden']});

  window.RFLibraryCompaction = {
    /* 服务器上的开关，进入应用时读一次；没报、不是 true、读不到：都当作关着。 */
    setSwitch(on) {
      switchedOn = on === true;
      if (!switchedOn) turnOff();
    },
    isOn: () => switchedOn,
    /* 流程设置每读回一次叫一次（workflow_controls.js）。 */
    policy,
    /* 回到任务设置那一页时叫一次（换了页面或页签）。 */
    wake,
    /* 一份状态回答页面上怎么说（任务设置里和导入页用的是同一份说法）。 */
    describe,
    importRefused,
    importHeld: () => refused.held
  };
})();
