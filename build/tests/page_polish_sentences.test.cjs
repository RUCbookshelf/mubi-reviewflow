'use strict';
/*
 * The sentences of the second page polish, checked with the engine of the page itself: the lookup
 * functions and the pieces of the page are cut out of custom_frontend/index.html and run over the
 * real dictionary files, loaded in the order the page loads them.
 *  - In the Arabic interface every sentence this batch added comes out in Arabic: of the tag groups
 *    dialog ("how many tags a record may carry"), of the merge arbitration page (the waiting lines,
 *    the line after loading from the server, the prefix of a failed merge, the refusals, the figures,
 *    the buttons and the names of the columns), of the import page, of the two analysis cards and of
 *    the panel of the code and the R reproduction, and of the states of a record in the coding worklist.
 *  - The two sentences that had no row in any language (the name of the column of the reference keys
 *    of the conflict table and the sub-title of the assignments in the team panel) have their ten
 *    languages, Serbian in Cyrillic letters, and their Arabic line.
 *  - The conflict table asks the dictionary for the name of the key column and keeps the names of
 *    the screeners as they are; the authors of a report on the screening card stay as they are too:
 *    the engine leaves alone what is under a "translate=no" mark.
 *  - The first page wrap-up: the reasons of a save the workflow refuses (asked for by their English
 *    sentence, said by the tag block and under the read-only form of the coding page) and the overlay
 *    of all the decided references of the screening page, opened by its own code (screen_reader.js):
 *    its heading, its note, the name of its filter, the word of its rows and the label of its way in
 *    are Arabic, with nothing left in English.
 *
 * Run the same file against the code before the change with RF_CORE_REPO=<that tree>: the Arabic
 * lines and the two marks are missing there, so every test is red.
 */
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const repo = process.env.RF_CORE_REPO || path.join(__dirname, '../..');
const read = name => fs.readFileSync(path.join(repo, 'custom_frontend', name), 'utf8').replace(/\r\n/g, '\n');
const html = read('index.html');
const between = (start, end, source = html) => {
  const at = source.indexOf(start);
  assert.ok(at >= 0, 'start marker: ' + start);
  const to = source.indexOf(end, at);
  assert.ok(to > at, 'end marker: ' + end);
  return source.slice(at, to);
};
const line = start => between(start, '\n');

const ARABIC = /[\u0600-\u06FF]/;
const CJK = /[\u3400-\u9fff\uf900-\ufaff]/;
const LATIN = /[A-Za-z]+/g;
/* Latin words that stay as they are in the Arabic sentences: kinds of file, names of methods and
 * software, the author of a method. */
const KEPT = new Set(['CSV', 'JSON', 'GLS', 'REML', 'SE', 'R', 'Rscript', 'run_analysis', 'ReviewFlow', 'Cheung', 'metafor', 'rma.mv', 'Cohen', 'Light']);

/* ---------- a small fake page ---------- */
/* A text node. Its parent is not enumerable: a failed assertion prints the nodes it compares. */
function textNode(value, parent) {
  return Object.defineProperties({ nodeType: 3, nodeValue: value }, {
    parentElement: { value: parent, enumerable: false, configurable: true, writable: true },
    textContent: { get() { return this.nodeValue; }, enumerable: false }
  });
}
function element(tag) {
  const attrs = {};
  const node = {
    nodeType: 1, tagName: String(tag).toUpperCase(), children: [], style: {}, dataset: {}, className: '',
    get textContent() { return this.children.map(child => typeof child === 'string' ? child : child.textContent).join(''); },
    set textContent(value) { this.children = []; if (String(value) !== '') this.append(textNode(String(value), this)); },
    get childNodes() { return this.children; },
    append(...nodes) {
      for (const child of nodes.flat(Infinity)) if (child !== null && child !== undefined) {
        if (typeof child === 'object') Object.defineProperty(child, 'parentElement', { value: this, enumerable: false, configurable: true });
        this.children.push(child);
      }
    },
    setAttribute(name, value) { attrs[name] = String(value); },
    getAttribute(name) { return Object.hasOwn(attrs, name) ? attrs[name] : null; },
    hasAttribute(name) { return Object.hasOwn(attrs, name); },
    addEventListener() {},
    /* The marks the engine looks for, on the element itself or on an ancestor. */
    closest(selector) {
      const wanted = selector.split(',').map(part => part.trim());
      for (let cur = this; cur; cur = cur.parentElement) {
        if (wanted.some(part => (part === '[translate="no"]' && cur.getAttribute('translate') === 'no')
          || (part === '[data-rf-verbatim]' && cur.hasAttribute('data-rf-verbatim')))) return cur;
      }
      return null;
    },
  };
  Object.defineProperty(node, 'parentElement', { value: null, enumerable: false, configurable: true, writable: true });
  return node;
}

/* ---------- the engine of the page and its dictionaries, loaded once ---------- */
let cached = null;
function page() {
  if (cached) return cached;
  const nodes = { '#confHead': element('tr'), '#mergeMetrics': element('div'), '#mergeCard': element('div') };
  const document = { createElement: tag => element(tag), querySelectorAll: () => [], getElementById: () => null,
    documentElement: {}, body: element('body'), addEventListener() {} };
  const sandbox = { console, document, nodes, FormData, File };
  sandbox.window = sandbox;
  const context = vm.createContext(sandbox);
  const failures = [];
  vm.runInContext([
    line('  const languages = '),
    between('  const rows = [', '  // Reverse-lookup index per language'),
    '  let languageIndex = 0;',
    '  let reverseIndex = null, reversePrefixes = null, reverseLanguage = -1;',
    line('  const attributes = ['),
    between('  function translateValue(value, previous) {', '  const observer = new MutationObserver('),
    '  const observer = { disconnect() {}, takeRecords() { return []; } };',
    '  function observe() {}',
    '  window.RFLang = {',
    between('    register(pairs) {', '    set: setLanguage,'),
    between('    t(tpl, ...args) {', '    /* RFLang.source(已译文案)'),
    '  };',
    line('function T(tpl, ...args) {'),
    '  const $ = selector => nodes[selector] || null;',
    '  const S = { merge: null };',
    '  const renderConf = () => {};',
    between('function el(tag, attrs, ...children) {', '/* ---------- API 层'),
    between('function nz(v) {', 'function nzArticle(a) {'),
    between('const mergeReasonHint = ', 'function syncMergeSave() {'),
    between('function renderMergeResult(d) {', 'const mergeReasonHint = '),
    '  globalThis.engine = { dictionary, localized, translateValue, translateTree, translateElement, nodes, el, nz,',
    '    renderMergeResult, T, RFLang: window.RFLang,',
    '    setLanguage(code) { languageIndex = languages.findIndex(([name]) => name === code); return languageIndex; } };'
  ].join('\n'), context, { filename: 'page.js' });
  /* The dictionary files in the order the page names them (the Arabic lines first, as the page loads them). */
  const files = [...html.matchAll(/src="\.\/([a-z0-9_]+_locale\.js)/g)].map(match => match[1]);
  for (const file of files) {
    try { vm.runInContext(read(file), context, { filename: 'custom_frontend/' + file }); }
    catch (error) { failures.push(file + ': ' + String(error.message).slice(0, 120)); }
  }
  cached = { engine: sandbox.engine, arabic: sandbox.RFArabic, failures, files, context };
  return cached;
}
/* What a text node holding ``text`` says in the interface ``code`` when nothing keeps it verbatim. */
function shown(code, text) {
  const { engine } = page();
  engine.setLanguage(code);
  const result = engine.translateValue(text, undefined);
  return result ? result.rendered : text;
}
const placeholders = text => [...text.matchAll(/\{(\w+)\}/g)].map(match => match[1]).sort().join(',');

/* ---------- the Arabic interface ---------- */
const EXACT = {
  '多选': 'اختيار متعدد',
  '已从服务器加载 {0} 位筛选员的决策。': 'تم تحميل قرارات {0} من المُفرِّزين من الخادم.',
  '合并失败：': 'فشل الدمج: ',
  'zotero_key': 'مفتاح المرجع',
  '仲裁': 'التحكيم',
  '筛选与编码任务分配': 'توزيع مهام الفرز والترميز',
  '添加文献': 'إضافة مراجع',
  '移除': 'إزالة',
  '这是 ReviewFlow 试算。正式分析请在 R 中按综述方案完成。': 'هذا تشغيل تجريبي في ReviewFlow. أنجز التحليل النهائي في R وفق بروتوكول المراجعة.',
  '保存新试算': 'حفظ تشغيل تجريبي جديد',
  'The task changed. Reload the queue.': 'تغيّرت المهمة؛ أعد تحميل قائمة الانتظار.'
};
const SENTENCES = {
  'the tag groups dialog': ['单选', '多选'],
  'the merge arbitration page': [
    '正在下载…已等待 {0} 秒。', '✓ 已下载：', '导出失败：', '请先选择任务', '正在从服务器加载全员决策…已等待 {0} 秒',
    '正在合并 {0} 份决策 CSV…已等待 {1} 秒', '服务器全员决策仅在联网团队模式下可用；单机/离线请继续使用 CSV 上传合并。',
    '已从服务器加载 {0} 位筛选员的决策。',
    '双盲保护：独立筛选未全部暂停，暂不能加载全员决策。请先在团队设置暂停所有筛选阶段，或等待独立筛选完成。',
    '无权加载全员决策：仅任务属主或具有裁决权限的成员可以操作。', '无法加载全员决策：{0}', '从服务器加载失败：{0}',
    '✓ 已选择（{0} 字节）', '已合并 {0} 份决策 CSV。', '合并失败：', '{0} / {1} · {2} 条', '待仲裁', '（当前筛选条件下无条目）',
    '请重新选择这一阶段的决策 CSV', '请先选择任务，并重新上传该任务的决策 CSV。',
    '仲裁记录 #{0} 已保存；{1} 条仍待仲裁。个人原始决策未改动。', '一致率（', '一致）', "Cohen's κ（两两）", "Light's 平均 κ",
    '冲突待仲裁', '逐条冲突表', '只看冲突', '保存仲裁记录', '仲裁理由（可选）', '一致', '导出仲裁记录', '仲裁', 'zotero_key',
    '任务已更改，请重新载入队列。',
    /* Asked for by its English sentence, as workflow_controls.js and arbitration_reader.js do. */
    'The task changed. Reload the queue.'],
  'the sub-title of the assignments in the team panel': ['筛选与编码任务分配'],
  'the import page': ['添加文献', '批次核验 · {0} 组待处理', '当前识别记录 · {0} 条', '撤回来源 {0}', '管理条目', '加载更多记录',
    '暂无导入来源', '此来源暂无记录', '此旧来源可从批次查看。', '核验：{0} 组候选 · {1} 项信息变更', '待完成', '移除'],
  'the card of the joint synthesis of correlated outcomes': [
    '先选定比较、时间点及效应指标，载入后勾选要纳入的结果。同一研究的多个结局需输入协方差。', '相关结局模型', '选择相关结局模型',
    '载入已选结果', '运行联合合并', '导出联合分析 JSON', '保存 GLS 试算',
    '固定效应 GLS 不估计研究间异质性。2–8 个结局的 REML 估计研究间方差及相关；三个及以上结局要求每对结局至少有三项重叠研究，并拒绝奇异边界拟合。5–8 个结局需要更多计算及足够研究来稳定估计协方差。协方差与 SE² 必须使用相同的分析尺度。',
    '仅当已知两个估计量的抽样相关系数 ρ 时，可用 ρ × SE₁ × SE₂ 计算协方差；原始结局的相关系数不能直接替代。',
    '方法参考：Cheung (2015),', ', ch. 5, pp. 121–133；', '。请核对原文并引用方法、协方差来源和研究报告。', '查看样本与结果选择'],
  'the card of the three-level meta-analysis': [
    '选择临床构念、单位和方向可比的结果变体及同一治疗比较。本模型估计一个共同均值，并分别估计研究间与研究内效应随机截距；不会单独估计各结局的效应。',
    '载入符合条件的已选结果', '我已核对所选效应代表相同的临床构念、单位和方向。', '研究内抽样误差', '请选择抽样误差假设',
    '假定研究内相互独立', '为每项研究提供完整协方差', '运行三层 REML', '保存三层 REML 试算',
    '请查阅书籍原文，核对模型定义，并在报告中引用实际使用的方法、抽样协方差来源和研究报告。模型使用正态区间并将抽样方差视为已知；若选择研究内抽样误差独立，须说明依据。稠密矩阵拟合最多支持 500 个效应。'],
  'the panel of the code and the R reproduction': ['这是 ReviewFlow 试算。正式分析请在 R 中按综述方案完成。',
    '当前试算尚未保存。保存时会用当前输入重新计算，并显示该次运行的结果与复算内容。', '保存新试算', '正在读取历史运行…',
    '当前任务暂无已保存的分析记录。', '读取历史运行失败。', '最新运行', '更早的运行', '查看复算', 'analysis.reproduction.save',
    'analysis.reproduction.save_explanation', 'analysis.reproduction.pilot'],
  'the states of a record in the coding worklist': ['未开始', '有保存记录', '尚无编码方案', '字段版本需核对', '编码阶段已暂停', '当前范围没有文献',
    '队列已变化，请刷新编码页面。', '有 {0} 项未完成', '需核对已保存的评估', '已保存工作中的待补项（{0}）', '缺少编码值', '缺少必需证据',
    'coding_worklist.range'],
  /* Asked for by their English sentence (workflow_controls.js): under the read-only form of the coding page and
     in the tag block of the reading card when the server refuses a save with its code alone. */
  'the reasons of a save the workflow refuses': [
    '根据当前工作流程策略，此记录为只读。', '当前阶段已暂停。', '此文献不符合当前阶段条件。', '此文献不在允许的来源范围内。',
    '证据字段映射需负责人核验。现有值已保留。', '您无权执行此操作。', '当前保存状态已更改，请重新载入后重试。', '此历史记录无法关联到当前任务。',
    '没有可撤销的关联最近保存。', '工作流程已更改。草稿已保留。请刷新策略、核验更改后重试。', '保存的证据图片已不在当前数据目录，无法完整撤销。',
    '该报告尚未取得全文，无法记录复筛决定。请先将全文获取状态改为「已取得」。'],
  /* The overlay of the screening page that lists every decided reference (screen_reader.js). */
  'the overlay of all the decided references': ['查看全部已决文献', '全部已决文献', '决策类型', '打开', '没有符合筛选条件的已决文献。', '只读列表；撤销请用「撤销上次保存」。']
};

test('in the Arabic interface every sentence of this batch is Arabic, with nothing left in Chinese or English', { timeout: 20000 }, () => {
  const { engine, arabic, failures } = page();
  /* Every dictionary file the page names must have been read without an error. */
  assert.deepEqual(failures, [], 'dictionary files read: ' + failures.join(' | '));
  let count = 0;
  for (const [where, keys] of Object.entries(SENTENCES)) {
    for (const key of keys) {
      const text = shown('ar', key);
      count += 1;
      assert.equal(CJK.test(text), false, `${where}: "${key}" still has Chinese: "${text}"`);
      assert.equal(ARABIC.test(text), true, `${where}: "${key}" has no Arabic: "${text}"`);
      const foreign = [...text.matchAll(LATIN)].map(match => match[0]).filter(word => !KEPT.has(word));
      assert.deepEqual(foreign, [], `${where}: "${key}" keeps English words: "${text}"`);
      const row = engine.dictionary.get(key);
      /* The placeholders are those of the sentence (of its row when the key is an alias). */
      assert.equal(placeholders(text), placeholders(row ? row[0] : key), `${where}: "${key}" loses a placeholder: "${text}"`);
      if (EXACT[key]) assert.equal(text, EXACT[key], `${where}: "${key}"`);
      /* The line sits under the Chinese sentence of its row, as the other Arabic lines do (or, for a
         row asked for by an alias, under that alias); a piece of the page that is in no row (it reads
         the same in Chinese and in English) has it under its own text. */
      assert.ok(arabic.get(row ? row[0] : key) === text || (row && arabic.get(key) === text),
        `${where}: "${key}" has its Arabic line under its sentence`);
    }
  }
  assert.ok(count >= 95, 'every list was walked: ' + count);
  assert.equal(engine.RFLang.t('多选'), 'اختيار متعدد', 'the dialog of the tag groups asks with T()');
  assert.equal(engine.RFLang.t('单选'), 'اختيار واحد');
  assert.equal(engine.RFLang.t('已从服务器加载 {0} 位筛选员的决策。', 2), 'تم تحميل قرارات 2 من المُفرِّزين من الخادم.');
});

test('the two sentences that had no row in any language have their ten languages, Serbian in Cyrillic, and their Arabic line', { timeout: 20000 }, () => {
  const { engine } = page();
  const KEY_COLUMN = '文献键（zotero_key）';
  const ASSIGNS = '筛选与编码任务分配';
  for (const key of [KEY_COLUMN, ASSIGNS]) {
    const row = engine.dictionary.get(key);
    assert.ok(row, key + ' is in the dictionary');
    /* The engine gives every row ten languages and an eleventh place that stays empty: Arabic has a dictionary of its own. */
    assert.equal(row.length, 11, key + ' is a row of the engine');
    assert.equal(row.slice(0, 10).every(Boolean), true, key + ' has a sentence in every language');
    assert.equal(row[0], key);
  }
  const words = {
    'zh-CN': [KEY_COLUMN, ASSIGNS], en: ['zotero_key', 'Screening and coding assignments'],
    fr: ['Clé d’enregistrement', 'Affectations du tri et du codage'], ru: ['Ключ записи', 'Назначения по отбору и кодированию'],
    es: ['Clave de registro', 'Asignaciones de cribado y codificación'], ja: ['レコードキー', 'スクリーニングとコーディングの割り当て'],
    pt: ['Chave do registro', 'Atribuições de triagem e codificação'], de: ['Eintragsschlüssel', 'Zuweisungen für Screening und Kodierung'],
    sr: ['Кључ записа', 'Доделе за скрининг и кодирање'], ko: ['레코드 키', '선별 및 코딩 할당'],
    ar: ['مفتاح المرجع', 'توزيع مهام الفرز والترميز']
  };
  for (const [code, expected] of Object.entries(words)) {
    assert.deepEqual([shown(code, KEY_COLUMN), shown(code, ASSIGNS)], expected, code);
    if (code === 'sr') for (const text of expected) assert.equal(/[A-Za-z]/.test(text), false, 'Serbian is written in Cyrillic letters: ' + text);
    if (code === 'ar') for (const text of expected) assert.equal(ARABIC.test(text), true, text);
  }
  /* The name of the data column is still what the English interface says, and nothing else took its place. */
  assert.equal(shown('en', 'zotero_key'), 'zotero_key');
  assert.equal(shown('zh-CN', 'zotero_key'), KEY_COLUMN);
});

test('the conflict table asks the dictionary for the name of the key column and keeps the names of the screeners as they are', { timeout: 20000 }, () => {
  const { engine } = page();
  engine.renderMergeResult({ summary: { agreement_rate: 0.5, n_agree: 1, n_conflict: 1, participation: { alice: 2, Analysis: 2 } },
    pairwise_kappa: [], light_kappa: null, merged: [] });
  const head = engine.nodes['#confHead'];
  const cells = () => head.children.map(cell => [cell.textContent, cell.getAttribute('translate')]);
  /* What the page writes: the Chinese sentence for the key column, the two words of the columns, and the names untouched. */
  assert.deepEqual(cells(), [['文献键（zotero_key）', null], ['alice', 'no'], ['Analysis', 'no'], ['状态', null], ['仲裁', null]]);
  /* What the page then shows when the engine goes over it, in the Arabic interface and in the Chinese one:
     a screener called by a sentence of the dictionary keeps the name. */
  for (const code of ['ar', 'zh-CN']) {
    engine.setLanguage(code);
    for (const cell of head.children) engine.translateTree(cell);
    assert.deepEqual(head.children.map(cell => cell.textContent),
      code === 'ar' ? ['مفتاح المرجع', 'alice', 'Analysis', 'الحالة', 'التحكيم'] : ['文献键（zotero_key）', 'alice', 'Analysis', '状态', '仲裁'], code);
  }
});

test('the authors of a report on the screening card stay as they are, in the text and in the tooltip', { timeout: 20000 }, () => {
  const { engine, context } = page();
  /* The line of the page that draws the authors, run as it is with the helpers of the page. */
  vm.runInContext([
    "  const r = { authors: 'Analysis' };",
    '  globalThis.authors = (',
    line("      el('span', {class:'scr-authors'").trim().replace(/,$/, ''),
    ');'
  ].join('\n'), context, { filename: 'screen.js' });
  const authors = context.authors;
  engine.setLanguage('zh-CN');
  engine.translateTree(authors);
  engine.translateElement(authors);
  assert.equal(authors.textContent, 'Analysis', 'the authors are not translated');
  assert.equal(authors.getAttribute('title'), 'Analysis', 'the tooltip of the authors is not translated');
  /* Without the mark the same text is translated: that is what the mark prevents. */
  const bare = engine.el('span', { text: 'Analysis', title: 'Analysis' });
  engine.translateTree(bare);
  engine.translateElement(bare);
  assert.equal(bare.textContent, '分析');
  assert.equal(bare.getAttribute('title'), '分析');
});

/* Runs one line of a page script as it is (``pattern`` picks the line out of ``source``) with the
 * helpers of the page and what ``prelude`` defines, inside a function of its own; returns what
 * ``result`` names (the line itself for an expression, or something the line drew for a statement). */
function run(source, pattern, prelude, result = null) {
  const { context } = page();
  const found = source.match(pattern);
  assert.ok(found, 'the line is in the page script: ' + pattern);
  const code = found[0].trim().replace(/;$/, '').replace(/,$/, '');
  const statement = result !== null;
  return vm.runInContext(['(function () {', prelude, statement ? code : 'return (' + code + ');', statement ? 'return ' + result + ';' : '', '})()'].join('\n'),
    context, { filename: 'drawn.js' });
}
/* Goes over a node with the engine in the Chinese interface: what stays then is kept verbatim. */
function goneOver(node) {
  const { engine } = page();
  engine.setLanguage('zh-CN');
  engine.translateTree(node);
  engine.translateElement(node);
  return node;
}

test('the names, the descriptions and the options of the coding fields stay as they are in the table of the scheme', { timeout: 20000 }, () => {
  const workspace = read('coding_scheme_workspace.js');
  /* A field called by a sentence of the dictionary, with a description and options that are sentences too. */
  const prelude = "  const dimension = { name: 'Study design', description: 'Analysis', options: ['Save', 'Analysis'] };";
  const nameCell = goneOver(run(workspace, /^\s*el\('td', \{[^}]*\}, el\('b', \{text:dimension\.name\}\),.*$/m, prelude));
  assert.equal(nameCell.textContent, 'Study designAnalysis', 'the name and the description of the field are not translated: ' + nameCell.textContent);
  const optionCell = goneOver(run(workspace, /^\s*el\('td', \{[^}]*\}, dimension\.options\?\.length.*$/m, prelude));
  assert.deepEqual(optionCell.children.map(chip => chip.textContent), ['Save', 'Analysis'], 'the options of the field are not translated');
});

test('the names of the screeners taken from the names of the decision files stay as they are', { timeout: 20000 }, () => {
  /* The line of the merge page that lists the chosen files; their names are the names of the screeners. */
  const wrap = run(html, /^ {2}for \(const f of files\) \{ fd\.append\('files', f, f\.name\); wrap\.append\(.*$/m,
    "  const fd = new FormData(); const wrap = document.createElement('div'); const files = [new File(['a'], 'Analysis.csv')];", 'wrap');
  assert.equal(wrap.children.length, 1, 'one file, one slot');
  for (const slot of wrap.children) goneOver(slot);
  assert.equal(wrap.children[0].children[0].textContent, 'Analysis', 'the name of the screener is not translated');
  assert.ok(wrap.children[0].children[1].textContent.endsWith('字节）'), 'the rest of the slot is the sentence of the page: ' + wrap.children[0].children[1].textContent);
});

test('the overlay of all the decided references of the screening page, opened by its own code, speaks Arabic in the Arabic interface', { timeout: 20000 }, () => {
  const { engine, context } = page();
  /* What the overlay needs: three reports of the queue, two of them decided. A dialog opened with
     showModal is "open" here. */
  vm.runInContext([
    '  const make = document.createElement.bind(document);',
    '  document.createElement = tag => { const node = make(tag); node.showModal = () => { node.open = true; }; return node; };',
    "  S.articles = [{zotero_key: 'K1', title: 'Report one'}, {zotero_key: 'K2', title: 'Report two'}, {zotero_key: 'K3', title: 'Report three'}];",
    "  S.decisions = {K1: {decision: 'include', title: 'Report one', screened_at: '2026-12-16T02:00:00'}, K3: {decision: 'exclude', title: 'Report three', screened_at: '2026-12-16T02:01:00'}};"
  ].join('\n'), context, { filename: 'prepared.js' });
  /* The part of screen_reader.js that opens the overlay, run as it is. */
  const reader = read('screen_reader.js');
  const start = reader.indexOf('  /* ---- F28');
  assert.ok(start > 0, 'the overlay is where it was');
  const words = {};
  for (const code of ['ar', 'en', 'zh-CN']) {
    engine.setLanguage(code);
    vm.runInContext(reader.slice(start, reader.indexOf('  window.RFScreenReason', start)), context, { filename: 'screen_reader.js' });
    vm.runInContext('openHistory();', context, { filename: 'opened.js' });
    const dialog = vm.runInContext('document.body.children[document.body.children.length - 1]', context);
    const under = node => [node, ...(node.children || []).flatMap(child => typeof child === 'object' && Array.isArray(child.children) ? under(child) : [])];
    const nodes = under(dialog);
    const byAttr = (name, value) => nodes.filter(node => node.getAttribute && node.getAttribute(name) === value);
    const byClass = name => nodes.filter(node => typeof node.className === 'string' && node.className.split(/\s+/).includes(name));
    assert.equal(dialog.open, true, 'the overlay is open');
    const rows = byClass('rf-hist-row');
    assert.equal(rows.length, 2, 'a row for every decided reference');
    const textOf = node => (node.children || []).map(child => typeof child === 'string' ? child : child.textContent).join('');
    words[code] = {
      heading: textOf(byAttr('id', 'rfHistTitle')[0]),
      hint: byClass('hint').map(textOf).join('|'),
      filterLabel: dialog.children[1].children[0].getAttribute('aria-label'),
      options: dialog.children[1].children[0].children.map(textOf),
      buttons: rows.map(row => textOf(row.children[row.children.length - 1])).join('|'),
      chips: rows.map(row => textOf(row.children[0])).join('|'),
      close: byClass('rf-hist-close')[0].getAttribute('aria-label')
    };
    /* The way in: the "…" of the bar of decided references, drawn by the line of the page. */
    const way = html.match(/: el\('button', \{type:'button',class:'chip rf-hist-more'.*$/m);
    assert.ok(way, 'the line of the "…" is in the page');
    const chip = vm.runInContext('globalThis.chip = (' + way[0].trim().replace(/^:\s*/, '').replace(/\);\s*$/, '') + ');', context, { filename: 'chip.js' });
    words[code].way = chip.getAttribute('aria-label') + '|' + chip.getAttribute('title');
    vm.runInContext('document.body.children.pop();', context, { filename: 'closed.js' });
  }
  /* What the user reads: Arabic in the Arabic interface, and the other interfaces as before. */
  assert.equal(words.ar.heading, 'جميع المراجع المحسومة');
  assert.equal(words.ar.hint, 'القائمة للقراءة فقط؛ للتراجع استخدم «التراجع عن آخر حفظ».');
  assert.equal(words.ar.filterLabel, 'نوع القرار');
  assert.deepEqual(words.ar.options, ['الكل', 'مدرج', 'مستبعد']);
  assert.equal(words.ar.buttons, 'فتح|فتح');
  assert.equal(words.ar.way, 'عرض جميع المراجع المحسومة|عرض جميع المراجع المحسومة');
  for (const text of Object.values(words.ar)) {
    for (const piece of String(text).split('|')) {
      assert.equal(/[A-Za-z]{2,}/.test(piece), false, 'no English left in the Arabic overlay: ' + piece);
    }
  }
  assert.equal(words.en.heading, 'All decided articles');
  assert.equal(words.en.buttons, 'Open|Open');
  assert.equal(words['zh-CN'].heading, '全部已决文献');
  assert.equal(words['zh-CN'].hint, '只读列表；撤销请用「撤销上次保存」。');
  engine.setLanguage('zh-CN');
});
