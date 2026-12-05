/* 2.1.6 server-messages 回归钉：后端下发的 message_key 必须能在前端
   服务端消息语料（SERVER_MESSAGE_SOURCES / RFRegisterServerMessages）或
   十语言词典（键别名）里解析到十槽非空的行；新语料的中文源串必须有阿语
   条目。只读源码 + vm 加载，不开浏览器、不依赖仓库外文件。
   动态前缀族（f-string / 拼接键）在后端扫描拿不到字面量，这里按后端
   产生点逐一枚举完整键（每个族注明来源函数与文件:行号）。
   server_messages_locale.js 以 aliasOnly 只按键注册：本文件每行必须
   aliasOnly，且其键不得已被其它行命名（已有译文的键不得再写第二行），
   详见 ALREADY_LOCALIZED 与下方测试。 */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const root = path.resolve(__dirname, '../..');
const read = file => fs.readFileSync(path.join(root, file), 'utf8');

/* ---------- 后端键清单（字面量扫描，口径同 locale_static_sweep S4）---------- */
const KEY_VALUE_PATTERNS = [
  /["']message_key["']\s*:\s*(["'])([A-Za-z0-9_.\-]+)\1/g,
  /\bmessage_key\s*=\s*(["'])([A-Za-z0-9_.\-]+)\1/g,
  /["']message_key["']\s*,\s*(["'])([A-Za-z0-9_.\-]+)\1/g,
  /["']messageKey["']\s*:\s*(["'])([A-Za-z0-9_.\-]+)\1/g,
  /\bmessageKey\s*=\s*(["'])([A-Za-z0-9_.\-]+)\1/g,
];
function literalKeys(rel) {
  const text = read(rel);
  const keys = new Set();
  for (const re of KEY_VALUE_PATTERNS) {
    re.lastIndex = 0;
    let m;
    while ((m = re.exec(text))) {
      // "message_key", "params"（search_strategy_api.py:4 getattr 兜底名）
      // 不是下发键，是扫描器已知误报；以点结尾的值是 f-string 拼接键的
      // 静态前缀（如 "search_strategy." + exc.code），完整键由动态族清单枚举。
      if (m[2] !== 'message_key' && m[2] !== 'messageKey' && m[2] !== 'params'
          && !m[2].endsWith('.')) keys.add(m[2]);
    }
  }
  return keys;
}
const backendDir = dir => fs.readdirSync(path.join(root, dir), {withFileTypes: true})
  .flatMap(e => e.isDirectory()
    ? backendDir(path.join(dir, e.name))
    : (e.name.endsWith('.py') ? [path.join(dir, e.name).replaceAll('\\', '/')] : []));

const literal = new Set();
for (const rel of [...backendDir('custom_backend'), ...backendDir('coscreen')])
  for (const key of literalKeys(rel)) literal.add(key);

/* ---------- 动态前缀族的完整键（逐族枚举，注明后端依据）---------- */
const codes = (rel, re) => [...read(rel).matchAll(re)].map(m => m[1]);

// analysis.rob.<code>：_rob_contract_error / rob_shared_api.bad 的 exc.code 全集
// （custom_backend/main.py:1726、custom_backend/rob_shared_api.py:30/175）。
const robContract = [
  ...codes('coscreen/risk_of_bias_contract.py', /RobContractError\(\s*"([a-z_]+)"/g),
  ...codes('coscreen/rob_storage.py', /RobContractError\(\s*"([a-z_]+)"/g),
].map(code => 'analysis.rob.' + code);
// analysis.rob.<code>：RobV2SensitivityError（main.py:8975、rob_shared_api.py:175）
const robSensitivity = codes('coscreen/rob_v2_sensitivity.py', /RobV2SensitivityError\(\s*"([a-z_]+)"/g)
  .map(code => 'analysis.rob.' + code);
// analysis.rob.<code>：rob_shared_api.py bad() 直抛（文件内多处）
const robShared = codes('custom_backend/rob_shared_api.py', /bad\(\s*\d+\s*,\s*"([a-z_]+)"/g)
  .map(code => 'analysis.rob.' + code);

// task_package.<code>：_error 信封（task_package_api.py:373）由 TaskPackageError 携带
const taskPackage = codes('custom_backend/task_package_api.py', /TaskPackageError\(\s*"([a-z_]+)"/g)
  .map(code => 'task_package.' + code);

// search_quality.<code>：_error 信封（search_quality_api.py:136）
const searchQuality = codes('custom_backend/search_quality_api.py', /_error\(\s*\d+\s*,\s*"([a-z_]+)"/g)
  .map(code => 'search_quality.' + code);

// search_strategy.<code>：eric_incremental_api.py:300/312 经 SearchStrategyError 透传
const searchStrategy = codes('coscreen/search_strategy.py', /SearchStrategyError\(\s*"([a-z_]+)"/g)
  .map(code => 'search_strategy.' + code);

// highlight.<code removeprefix("highlight_")>：_error 信封（highlight_api.py:118）
const highlight = codes('custom_backend/highlight_api.py', /_error\(\s*\d+\s*,\s*"([a-z_]+)"/g)
  .map(code => 'highlight.' + code.replace(/^highlight_/, ''));

// retraction.<code>：_error 信封（retraction_watch_api.py:508）+ 模块级
// _storage_http_error（:310-321）+ _manage_state 返回码（:532-548）
const retraction = [
  ...codes('custom_backend/retraction_watch_api.py', /_error\(\s*\d+\s*,\s*"([a-z_]+)"/g),
  ...codes('custom_backend/retraction_watch_api.py', /\(\d+,\s*"(owner_required|legacy_owner_unset|storage_unavailable)"\)/g),
].map(code => 'retraction.' + code);

// TeamManagementError 全码（team_source_lifecycle.py 各 raise 点）经
// team_http_errors.team_management_http（:236-282）映射出三个动态族：
const teamCodes = codes('custom_backend/team_source_lifecycle.py', /TeamManagementError\(\s*"([a-z_]+)"/g);
const httpErrors = read('custom_backend/team_http_errors.py');
const retirementCodesBlock = httpErrors.slice(httpErrors.indexOf('_RETIREMENT_CODES = {'),
  httpErrors.indexOf('}', httpErrors.indexOf('_RETIREMENT_CODES = {')));
const retirementSourceCodes = [...retirementCodesBlock.matchAll(/^\s*"([a-z_]+)":/gm)].map(m => m[1]);
// team.retirement_*（team_http_errors.py:265：message_key=f"team.{mapped 去前缀}"）
const retirementKeys = [...retirementCodesBlock.matchAll(/"(team_[a-z_]+)"[,:]/g)]
  .map(m => 'team.' + m[1].replace(/^team_/, ''));
// team.management.<code|rejected>（team_http_errors.py:258/279 兜底）
const teamManagement = [
  ...teamCodes.filter(code => code !== 'not_owner'
    && code !== 'source_library_unverifiable'
    && !retirementSourceCodes.includes(code))
    .map(code => 'team.management.' + code),
  'team.management.rejected',
];
// team.repair.<code>（team_repair_api.py:77-90：invalid_* 与带 recovery 的码）
const lifecycle = read('custom_backend/team_source_lifecycle.py');
const recoveryBlock = lifecycle.slice(lifecycle.indexOf('_RETIREMENT_RECOVERY_GUIDANCE'),
  lifecycle.indexOf('def retirement_recovery_payload'));
const repairRecovery = [...recoveryBlock.matchAll(/^\s{4}"([a-z_]+)": \{/gm)].map(m => m[1]);
const teamRepair = [
  ...teamCodes.filter(code => code.startsWith('invalid_')).map(code => 'team.repair.' + code),
  ...repairRecovery.map(code => 'team.repair.' + code),
];

/* 按后端设计保持未注册的键：analysis.rob.legacy_save.<code>（main.py:1741-1750
   _LEGACY_ROB_SAVE_ERRORS）。注册译文会让 errOf 命中词典、替换掉旧 RoB 编辑器
   （analysis_rob_editor.js:108 serverError）做匹配所需的服务端英文原串。 */
const INTENTIONALLY_UNREGISTERED = [
  'analysis.rob.legacy_save.unsupported_framework',
  'analysis.rob.legacy_save.fields_required',
  'analysis.rob.legacy_save.invalid_overall',
  'analysis.rob.legacy_save.overall_rationale_required',
  'analysis.rob.legacy_save.domains_incomplete',
  'analysis.rob.legacy_save.source_unlinked',
  'analysis.rob.legacy_save.invalid_judgement',
  'analysis.rob.legacy_save.domain_rationale_required',
];

/* 今天已按键查出译文、或服务端 message 本身就是已登记十语言句的键：
   不是漏译，server_messages_locale.js 不得再写第二行（会改写既有文案）。
   - team.arbitration_decision_invalid / team.arbitration_reason_required：
     index.html SERVER_MESSAGE_SOURCES 已映射到内联词典已登记的中文行；
   - search_quality.write_forbidden / benchmark_items_invalid / export_unreadable：
     search_quality_m1_locale.js:96/100/101 按「前缀+键」别名登记；
   - search_quality.term_sources_required：search_quality_m2_locale.js:62 同上；
   - search_strategy.strategy_has_press_review：search_quality_m4_locale.js:70/74
     （namespace 切换为 search_strategy）同上；
   - coding.collaboration_reserved_name / coding.collaboration_store_corrupt：
     服务端 message 即已登记十语言的常量句（team_http_errors.py:58、
     main.py:895，interface_locale.js 注册），errOf 经 payload.message→T() 命中。 */
const ALREADY_LOCALIZED = new Set([
  'team.arbitration_decision_invalid',
  'team.arbitration_reason_required',
  'search_quality.write_forbidden',
  'search_quality.benchmark_items_invalid',
  'search_quality.export_unreadable',
  'search_quality.term_sources_required',
  'search_strategy.strategy_has_press_review',
  'coding.collaboration_reserved_name',
  'coding.collaboration_store_corrupt',
]);
/* coding 两键的服务端 message 常量句（errOf 兜底路径依赖其已登记）。 */
const COLLABORATION_MESSAGE_SENTENCES = [
  '该用户名与任务协作数据库保留文件名冲突，无法邀请其参与协作；请对方更换用户名后再试。',
  '任务的协作权限库（collaboration.db）已损坏。请先备份任务数据，再删除或改名该文件后重启应用修复。',
];

/* ---------- 前端解析面：内联词典 + SERVER_MESSAGE_SOURCES + *_locale.js ---------- */
const LANG_CODES = ['zh-CN', 'en', 'fr', 'ru', 'es', 'ja', 'pt', 'de', 'sr', 'ko', 'ar'];
function makeHarness() {
  const dict = new Map();
  const corpus = {};
  const registered = [];
  const aliasRows = []; // aliasOnly 行（引擎不另存，钉里单独收集以便断言）
  const RFLang = {
    /* 与 index.html 内联引擎同语义的注册：aliasOnly 只登记别名；
       否则十个语种槽全量成键，别名入词典。 */
    register(entries) {
      for (const entry of entries) {
        const [zh, en] = entry;
        const previous = dict.get(zh) || dict.get(en);
        const row = LANG_CODES.map((code, index) =>
          entry[index] || previous?.[index] || (code === 'ar' ? undefined : en));
        if (entry.aliasOnly) {
          aliasRows.push(entry);
          for (const alias of entry.aliases || []) dict.set(alias, row);
          continue;
        }
        registered.push(entry);
        for (const value of row) if (value) dict.set(value, row);
        dict.set(zh, row);
        dict.set(en, row);
        for (const alias of entry.aliases || []) dict.set(alias, row);
      }
    },
    has: key => dict.has(key),
    set() {},
    get: () => 'zh-CN',
  };
  const window = {RFLang};
  window.RFRegisterServerMessages = sources => {
    for (const [key, source] of Object.entries(sources)) corpus[key] = source;
  };
  const context = vm.createContext({window, RFLang, globalThis: {}});
  context.window = window;
  context.globalThis = window;
  return {dict, corpus, registered, aliasRows, window, context, RFLang};
}

/* 装载除新语料外的全部既有解析面（顺序即真实页面：内联词典最先）。 */
function loadBaseline(harness) {
  const index = read('custom_frontend/index.html');
  const langStart = index.indexOf('const languages = ');
  const pushMarker = 'rows.push(...APP_ROWS, ...PRISMA_ROWS);';
  const pushEnd = index.indexOf(pushMarker, langStart);
  assert.ok(langStart >= 0 && pushEnd > langStart, 'index.html 内联词典切片');
  vm.runInContext(index.slice(langStart, pushEnd + pushMarker.length)
    + '\nglobalThis.__INLINE_ROWS__ = rows;', harness.context,
    {filename: 'index.html#inline-rows'});
  harness.RFLang.register(harness.window.__INLINE_ROWS__);
  const start = index.indexOf('const SERVER_MESSAGE_SOURCES = Object.freeze({');
  const end = index.indexOf('const serverMessageSources', start);
  assert.ok(start >= 0 && end > start, 'SERVER_MESSAGE_SOURCES slice');
  vm.runInContext(index.slice(start, end) + '\nwindow.RFRegisterServerMessages(SERVER_MESSAGE_SOURCES);',
                  harness.context, {filename: 'index.html#SERVER_MESSAGE_SOURCES'});
  for (const file of fs.readdirSync(path.join(root, 'custom_frontend')).sort()) {
    if (!file.endsWith('_locale.js') || file === 'help_locale.js'
        || file === 'server_messages_locale.js') continue; // help_locale 需 DOM
    vm.runInContext(read(path.join('custom_frontend', file)), harness.context,
                    {filename: 'custom_frontend/' + file});
  }
  return harness;
}

function loadNewCorpus(harness) {
  vm.runInContext(read('custom_frontend/server_messages_locale.js'), harness.context,
                  {filename: 'custom_frontend/server_messages_locale.js'});
  return harness;
}

/* 本文件产出的全部行：aliasOnly 行进 aliasRows；历史上非 aliasOnly 的写法
   进 registered。红侧核对（未 aliasOnly 的旧写法）靠后者显形。 */
const allFileRows = harness => [...harness.aliasRows, ...harness.registered];

const allBackendKeys = () => new Set([
  ...literal,
  ...robContract, ...robSensitivity, ...robShared,
  ...taskPackage, ...searchQuality, ...searchStrategy, ...highlight, ...retraction,
  ...teamManagement, ...teamRepair, ...retirementKeys,
]);

test('后端下发的全部 message_key（含动态族）都能解析到十语词典行', () => {
  const harness = loadNewCorpus(loadBaseline(makeHarness()));
  const keys = allBackendKeys();
  assert.ok(keys.size > 150, `键清单过小：${keys.size}`);
  const missing = [];
  for (const key of keys) {
    if (ALREADY_LOCALIZED.has(key)) continue; // 见下一条测试：今天已不是漏译
    const source = harness.corpus[key];
    const row = (source && harness.dict.get(source)) || harness.dict.get(key);
    if (!row) { missing.push(key); continue; }
    for (let slot = 0; slot < 10; slot++)
      assert.ok(typeof row[slot] === 'string' && row[slot].trim(), `${key} 第 ${slot} 槽为空`);
  }
  assert.deepEqual(missing, []);
});

test('ALREADY_LOCALIZED 九键今天已有译文，新语料不得再写第二行', () => {
  const baseline = loadBaseline(makeHarness()); // 尚未加载新语料
  const unresolved = [];
  for (const key of ALREADY_LOCALIZED) {
    if (key === 'coding.collaboration_reserved_name'
        || key === 'coding.collaboration_store_corrupt') continue; // 见下方 message 兜底断言
    const viaCorpus = baseline.corpus[key]
      && baseline.dict.has(baseline.corpus[key]);
    const viaAlias = baseline.dict.has(key);
    if (!viaCorpus && !viaAlias) unresolved.push(key);
  }
  assert.deepEqual(unresolved, [],
    '以下键基线上应已可解析（语料映射或前缀+键别名）');
  for (const sentence of COLLABORATION_MESSAGE_SENTENCES)
    assert.ok(baseline.dict.has(sentence),
      '服务端 message 常量句应已登记十语言（errOf 兜底路径）');
  // 新语料不得包含这些键
  const fresh = loadNewCorpus(makeHarness());
  const freshKeys = new Set(allFileRows(fresh).flatMap(entry => entry.aliases || []));
  const duplicated = [...ALREADY_LOCALIZED].filter(key => freshKeys.has(key));
  assert.deepEqual(duplicated, [],
    '以下键今天已有译文，新语料不得再写第二行（会改写既有文案）');
});

test('新语料每行必须 aliasOnly，且键不得已被其它行命名', () => {
  const harness = loadBaseline(makeHarness());
  const namedBefore = new Set(harness.dict.keys()); // 其它行（含内联词典）已命名的键
  const corpusBefore = new Set(Object.keys(harness.corpus));
  const mine = loadNewCorpus(makeHarness()); // 仅本文件：其它文件也有 aliasOnly 行
  const rows = allFileRows(mine);
  const violations = [];
  const aliases = new Set();
  for (const entry of rows) {
    if (entry.aliasOnly !== true)
      violations.push(`${entry[0]}: 未以 aliasOnly 注册（中文/外语槽会进全局键）`);
    for (const alias of entry.aliases || []) {
      aliases.add(alias);
      if (namedBefore.has(alias))
        violations.push(`${alias}: 已被既有行命名，不得再写第二行`);
      if (corpusBefore.has(alias))
        violations.push(`${alias}: 已在服务端消息语料中映射，不得再写第二行`);
    }
  }
  assert.deepEqual(violations, []);
  assert.equal(rows.length, 133, '新语料行数应为 133');
  assert.equal(aliases.size, 137, '新语料键数应为 137');
});

test('新语料行十槽非空、占位符逐语言一致', () => {
  const fresh = makeHarness();
  loadNewCorpus(fresh);
  const placeholders = value => (value.match(/\{[A-Za-z_]\w*\}/g) || []).sort();
  for (const entry of fresh.aliasRows) {
    assert.equal(entry.length, 10, entry[0]);
    for (let slot = 0; slot < 10; slot++)
      assert.ok(entry[slot] && entry[slot].trim(), `${entry[0]} 第 ${slot} 槽为空`);
    const expected = placeholders(entry[0]);
    for (let slot = 1; slot < 10; slot++)
      assert.deepEqual(placeholders(entry[slot]), expected, `${entry[0]} 第 ${slot} 槽占位符漂移`);
  }
});

test('新语料的中文源串都有阿语条目，且阿语无拉丁字母/中日韩字符', () => {
  const harness = loadBaseline(makeHarness());
  const arabic = harness.window.RFArabic;
  assert.ok(arabic && typeof arabic.get === 'function',
    'arabic_locale.js 应挂载 RFArabic'); // vm 跨 realm，不做 instanceof Map
  const fresh = makeHarness();
  loadNewCorpus(fresh);
  /* 占位符与既有词典同款的模型/标识缩写（GLS、REML、DOI、PDF 等）允许保留。 */
  const stripAllowed = text => text.replace(/\{[A-Za-z_]\w*\}/g, '')
    .replace(/\b(?:GLS|REML|DOI|PDF|ID)\b/g, '');
  for (const entry of fresh.aliasRows) {
    const translated = arabic.get(entry[0]);
    assert.ok(translated && translated.trim(), `阿语缺条目：${entry[0]}`);
    const stripped = stripAllowed(translated);
    assert.doesNotMatch(stripped, /[A-Za-z]/, `阿语含拉丁字母：${entry[0]}`);
    assert.doesNotMatch(stripped, /[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]/, `阿语含中日韩字符：${entry[0]}`);
  }
});

test('analysis.rob.legacy_save.* 按后端契约保持未注册', () => {
  const harness = loadNewCorpus(loadBaseline(makeHarness()));
  for (const key of INTENTIONALLY_UNREGISTERED) {
    assert.equal(harness.corpus[key], undefined, `${key} 不应在语料中`);
    assert.equal(harness.dict.has(key), false, `${key} 不应在词典中`);
  }
});
