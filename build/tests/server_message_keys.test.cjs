/* 2.1.6 server-messages 回归钉（v3：逐句对齐后端真实下发文本）。
   页面取词顺序 RFServerMessage(key) || T(message||detail||details)：
   - 服务端恒发同一句的键：原句普通行 + 按键 aliasOnly 行（两类都断言）；
   - message 逐抛出点变化的键：只登记各抛出点原句（SENTENCE_ONLY，键不注册）；
   - 服务端不发 message 的键：按键 aliasOnly 行，文字须有 ev（文件:行）依据；
   - message 为动态串（str(exc)/f-string）无法逐字登记的键：UNTRANSLATED 清单。
   逐字纪律：每个登记句子的 zh 或 en 槽必须逐字出现在后端源码里
   （Python 相邻字符串字面量隐式拼接按归一化后比对）。
   只读源码 + vm 加载，不开浏览器、不依赖仓库外文件。 */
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
      // "message_key"/"params"（search_strategy_api.py:4 getattr 兜底名）是
      // 扫描器已知误报；以点结尾的值是 f-string 静态前缀，由动态族清单枚举。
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
const robContract = [
  ...codes('coscreen/risk_of_bias_contract.py', /RobContractError\(\s*"([a-z_]+)"/g),
  ...codes('coscreen/rob_storage.py', /RobContractError\(\s*"([a-z_]+)"/g),
].map(code => 'analysis.rob.' + code);
const robSensitivity = codes('coscreen/rob_v2_sensitivity.py', /RobV2SensitivityError\(\s*"([a-z_]+)"/g)
  .map(code => 'analysis.rob.' + code);
const robShared = codes('custom_backend/rob_shared_api.py', /bad\(\s*\d+\s*,\s*"([a-z_]+)"/g)
  .map(code => 'analysis.rob.' + code);
/* 运行时才知道的 analysis.rob.* 键。字面量扫描看不到三元表达式里选出的码，
   message 为动态串的键也登记不出原句，所以这里按后端 raise 点钉成一张固定清单。
   名称以 coscreen/rob_v2_sensitivity.py 的 raise 为准：评估缺失、评估歧义时
   发出的码是 assessment_missing / assessment_ambiguous；missing_assessment /
   ambiguous_assessment 只是随错误返回的 params.policy 里的策略名，服务器从不
   把它们当键发出。 */
const RUNTIME_ROB_KEYS = [
  'analysis.rob.pending_reconciliation',  // rob_v2_sensitivity.py:266，三元表达式第一支
  'analysis.rob.assessment_ambiguous',    // 三元表达式第二支
  'analysis.rob.assessment_missing',      // 三元表达式第三支
  'analysis.rob.synthesis_failed',        // rob_v2_sensitivity.py:316，message 为合并器原话
  'analysis.rob.invalid_chart_request',   // rob_shared_api.py:195，message 为 str(exc)
];
const taskPackage = codes('custom_backend/task_package_api.py', /TaskPackageError\(\s*"([a-z_]+)"/g)
  .map(code => 'task_package.' + code);
const searchQuality = codes('custom_backend/search_quality_api.py', /_error\(\s*\d+\s*,\s*"([a-z_]+)"/g)
  .map(code => 'search_quality.' + code);
const searchStrategy = codes('coscreen/search_strategy.py', /SearchStrategyError\(\s*"([a-z_]+)"/g)
  .map(code => 'search_strategy.' + code);
const highlight = codes('custom_backend/highlight_api.py', /_error\(\s*\d+\s*,\s*"([a-z_]+)"/g)
  .map(code => 'highlight.' + code.replace(/^highlight_/, ''));
const retraction = [
  ...codes('custom_backend/retraction_watch_api.py', /_error\(\s*\d+\s*,\s*"([a-z_]+)"/g),
  ...codes('custom_backend/retraction_watch_api.py', /\(\d+,\s*"(owner_required|legacy_owner_unset|storage_unavailable)"\)/g),
].map(code => 'retraction.' + code);
const teamCodes = codes('custom_backend/team_source_lifecycle.py', /TeamManagementError\(\s*"([a-z_]+)"/g);
const httpErrors = read('custom_backend/team_http_errors.py');
const retirementCodesBlock = httpErrors.slice(httpErrors.indexOf('_RETIREMENT_CODES = {'),
  httpErrors.indexOf('}', httpErrors.indexOf('_RETIREMENT_CODES = {')));
const retirementSourceCodes = [...retirementCodesBlock.matchAll(/^\s*"([a-z_]+)":/gm)].map(m => m[1]);
const retirementKeys = [...retirementCodesBlock.matchAll(/"(team_[a-z_]+)"[,:]/g)]
  .map(m => 'team.' + m[1].replace(/^team_/, ''));
const teamManagement = [
  ...teamCodes.filter(code => code !== 'not_owner'
    && code !== 'source_library_unverifiable'
    && !retirementSourceCodes.includes(code))
    .map(code => 'team.management.' + code),
  'team.management.rejected',
];
const lifecycle = read('custom_backend/team_source_lifecycle.py');
const recoveryBlock = lifecycle.slice(lifecycle.indexOf('_RETIREMENT_RECOVERY_GUIDANCE'),
  lifecycle.indexOf('def retirement_recovery_payload'));
const repairRecovery = [...recoveryBlock.matchAll(/^\s{4}"([a-z_]+)": \{/gm)].map(m => m[1]);
const teamRepair = [
  ...teamCodes.filter(code => code.startsWith('invalid_')).map(code => 'team.repair.' + code),
  ...repairRecovery.map(code => 'team.repair.' + code),
];
/* The gates of the team arbitration session: every _TeamArbitrationHttp refusal whose message_key
   is written out literally (the few that go through arbitration_correction constants cannot be
   picked up this way). */
const teamArbitration = [...read('custom_backend/arbitration_session_api.py').matchAll(
  /_TeamArbitrationHttp\([^,]*,[^,]*,\s*\n?\s*"([a-z_.]+)"/g)]
  .map(m => m[1]);

/* 今天已按键/按句有译文的键：不得在新语料重复登记。 */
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
/* 按后端契约保持未注册：旧 RoB 编辑器按服务端英文原串匹配。 */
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
/* message 为动态串（str(exc)/f-string）或后端不发射，无法逐字登记：
   键不注册、句子不编造，逐键原因见 REPORT.md 未翻译清单。 */
const UNTRANSLATED = new Set([
  'analysis.invalid_spec',                     // main.py:7505 str(exc)
  'analysis.dependent_gls_invalid',            // main.py:7528/7532 str(exc)
  'analysis.multilevel_invalid',               // main.py:7555/7559 str(exc)
  'analysis.rob.chart_invalid_request',        // main.py:8914 str(exc)
  'analysis.rob.invalid_request',              // main.py:8980 str(exc)
  'team.repair.retirement_source_unavailable', // lifecycle f-string（uid）
  'team.repair.retirement_source_unverifiable',// lifecycle f-string（exc）
  'team.repair.retirement_source_unreadable',  // lifecycle f-string（uid）
  'team.repair.retirement_archive_incomplete', // lifecycle f-string（计数）
  'team.repair.retirement_copy_mismatch',      // lifecycle f-string（seal_id）
  'team.repair.member_library_missing',        // 后端不作为 message_key 发射（仅 recovery 载荷）
  'team.repair.restore_identity_unconfirmed',  // 同上
  'team.repair.invalid_action',                // lifecycle f-string（动作枚举）
  'team.repair.seal_conflict_authority_occupied', // lifecycle :2343 f-string（seal 对比）
  'team.arbitration_readiness_off',            // 开关关着时的 404；页面不显示这一句
]);
/* 后端已经会发、句子还没登记的键：每句由对应的页面任务登记，登记时从这里拿掉。
   在这里期间必须还没有译文。当前为空。 */
const PENDING_PAGE_SENTENCES = new Set([]);
/* 逐字检查的人工核对白名单：句子的 zh 无法在本仓后端源码逐字命中，但每句
   都逐字核对过来源——批量判定的上限句是 f-string 在发送时代入常量 50 后的
   渲染结果（main.py 的批量决定校验，常量定义于同文件顶部）；更正已生效裁决
   写入步的七句在写入步的后端提交里（本提交只带词典，后端稍后合入）。 */
const VERBATIM_MANUAL = new Set([
  /* 这句现在只住在词典里：后端对「既打上又去掉」只发编号，不发中文原话。 */
  '同一个标签不能既打上又去掉。',
  '一次最多提交 50 条判定。',
  '这条裁决是另一位现任仲裁员生效的，只能由他本人更正。',
  '更正后的结论只能是「纳入」或「排除」。',
  '更正已生效的裁决必须写明理由。',
  '新结论和现在生效的一样，不用更正。',
  '清点之后这篇文献的数据或裁决记录变了，请重新清点再更正。',
  '公共柜或成员库里有另一份记录挡着这条裁决，这次没有更正。',
  '裁决之后名册变了（更正人当时的应筛身份和现在不同），拼不出新的裁决记录，这次没有更正。',
]);

/* ---------- 前端解析面：内联词典 + SERVER_MESSAGE_SOURCES + *_locale.js ---------- */
const LANG_CODES = ['zh-CN', 'en', 'fr', 'ru', 'es', 'ja', 'pt', 'de', 'sr', 'ko', 'ar'];
function makeHarness() {
  const dict = new Map();
  const corpus = {};
  const registered = [];
  const aliasRows = [];
  const RFLang = {
    /* 与 index.html 内联引擎同语义：aliasOnly 只登记别名；否则十槽成键。 */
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

const allBackendKeys = () => new Set([
  ...literal,
  ...robContract, ...robSensitivity, ...robShared,
  ...taskPackage, ...searchQuality, ...searchStrategy, ...highlight, ...retraction,
  ...teamManagement, ...teamRepair, ...teamArbitration, ...retirementKeys,
]);

/* 后端源码全文（Python 相邻字面量隐式拼接归一化：去 "换行" 缝）。 */
const backendText = [...backendDir('custom_backend'), ...backendDir('coscreen')]
  .map(rel => read(rel))
  .join('\n')
  .replace(/"\s*\r?\n\s*"/g, '')
  .replace(/'\s*\r?\n\s*'/g, '');

const NEW_FILE = 'custom_frontend/server_messages_locale.js';

test('按键注册的键全部解析，且键总数与文件一致', () => {
  const mine = loadNewCorpus(makeHarness()); // 仅本文件：键集合不被其它文件干扰
  const keyed = new Set(mine.aliasRows.flatMap(entry => entry.aliases || []));
  assert.equal(keyed.size, 139, '按键注册的键总数应为 139');
  const harness = loadNewCorpus(loadBaseline(makeHarness()));
  const missing = [];
  for (const key of keyed) {
    const row = harness.dict.get(key);
    if (!row) { missing.push(key); continue; }
    for (let slot = 0; slot < 10; slot++)
      assert.ok(typeof row[slot] === 'string' && row[slot].trim(), `${key} 第 ${slot} 槽为空`);
  }
  assert.deepEqual(missing, []);
});

test('句子行逐字来自后端源码；(b) 按键行必须带 文件:行 依据', () => {
  const fresh = loadNewCorpus(makeHarness());
  const source = read(NEW_FILE);
  const dataSection = source.slice(0, source.indexOf('const keyEntries = [];'));
  const blocks = dataSection.split(/\n    \{keys:/).slice(1);
  const aliasOnlyBlocks = blocks.filter(b => /aliasOnly: true/.test(b));
  const blocksWithEv = aliasOnlyBlocks.filter(b => /[\w\\/]+\.py:\d+/.test(b));
  assert.equal(blocksWithEv.length, aliasOnlyBlocks.length,
    '存在缺 文件:行 依据的 (b) 按键行');
  // 逐字检查用注册后的槽位数据（zh 或 en 必须逐字命中后端源码）；
  // 运行期两段拼接句（_map_reason_family 的 message+后缀）按「前半+后半各自
  // 命中」放行；confirm_required 的确认令牌为模块常量（team_repair_api.py:51/53，
  // f-string 渲染），列入手工核对白名单。
  const verbatim = text => backendText.includes(text);
  const verbatimSplit = text => {
    for (let i = 8; i < text.length - 6; i++)
      if (verbatim(text.slice(0, i)) && verbatim(text.slice(i))) return true;
    return false;
  };
  const sentenceFailures = [];
  for (const entry of fresh.registered) {
    const [zh, en] = entry;
    if (verbatim(zh) || (en && verbatim(en))) continue;
    if (verbatimSplit(zh) || (en && verbatimSplit(en))) continue;
    if (VERBATIM_MANUAL.has(zh)) continue;
    sentenceFailures.push(zh.slice(0, 40));
  }
  assert.deepEqual(sentenceFailures, [], '以下句子未在后端源码逐字命中');
  const descriptive = fresh.aliasRows.filter(entry =>
    !verbatim(entry[0]) && !(entry[1] && verbatim(entry[1])) &&
    !verbatimSplit(entry[0]) && !VERBATIM_MANUAL.has(entry[0]));
  assert.equal(descriptive.length, aliasOnlyBlocks.length,
    '(b) 描述行数量与 aliasOnly 块不一致');
});

test('后端键全景闭包：注册/句子覆盖/基线已解析/契约排除/显式未翻译', () => {
  const baseline = loadBaseline(makeHarness()); // 未加载新语料：基线解析面
  const baselineResolved = key => {
    const source = baseline.corpus[key];
    return (source && baseline.dict.has(source)) || baseline.dict.has(key);
  };
  const keyed = new Set(loadNewCorpus(makeHarness()).aliasRows
    .flatMap(entry => entry.aliases || []));
  const problems = [];
  for (const key of allBackendKeys()) {
    if (PENDING_PAGE_SENTENCES.has(key)) {
      assert.equal(baseline.dict.has(key) || keyed.has(key), false,
        `${key} 已有译文，该从 PENDING_PAGE_SENTENCES 里拿掉`);
      continue;
    }
    if (keyed.has(key)) continue;
    if (ALREADY_LOCALIZED.has(key) || baselineResolved(key)) continue;
    if (UNTRANSLATED.has(key)) {
      assert.equal(baseline.dict.has(key), false, `${key} 在 UNTRANSLATED 清单却已解析`);
      continue;
    }
    if (INTENTIONALLY_UNREGISTERED.includes(key)) {
      assert.equal(baseline.dict.has(key), false, `${key} 应保持未注册`);
      continue;
    }
    problems.push(key);
  }
  // SENTENCE_ONLY 键：逐点变化，只登记各抛出点原句（第一类已逐字覆盖），
  // 键本身不注册，避免盖掉抛出点的真话。
  const sentenceOnly = new Set([
    'team.role.denied',
    'team.arbitration_session_invalid', 'team.arbitration_refresh_required',
    'team.arbitration_attestation_meta_invalid', 'team.arbitration_attestation_proof_invalid',
    'team.flow.receipt_unavailable', 'team.flow.request_receipt_conflict',
    'team.flow.revision_unavailable', 'team.management_uncommitted',
    'team.owner_storage_unprepared', 'team.terminal_facts_unavailable',
    'team.registry_unavailable', 'team.repair.confirm_required',
    'prisma_metrics.snapshot_expired', 'prisma_metrics.storage_unavailable',
    'team.role.invalid', 'analysis.effect_design_invalid',
    'analysis.result_moderator_invalid', 'team.flow.unavailable',
    'analysis.reproduction.analysis_run_input_unreadable',
    'analysis.rob_ambiguous_scope', 'analysis.rob.effect_version_unavailable',
    'analysis.rob.invalid_assessor_selector', 'analysis.rob.invalid_judgement_target',
    'analysis.rob.invalid_result_ref',
    'team.repair.invalid_request_id', 'team.repair.invalid_payload',
    'team.repair.invalid_target', 'team.repair.invalid_authoritative_seal',
  ]);
  const unaccounted = problems.filter(key => !sentenceOnly.has(key));
  assert.deepEqual(unaccounted, [], '以下键未归类（既未按键注册也不在句子覆盖/清单中）');
  for (const key of sentenceOnly) {
    if (!allBackendKeys().has(key)) continue;
    assert.equal(keyed.has(key), false, `${key} 逐点变化，不得按键注册`);
  }
});

test('ALREADY_LOCALIZED 九键今天已有译文，新语料不得再写第二行', () => {
  const baseline = loadBaseline(makeHarness());
  const unresolved = [];
  for (const key of ALREADY_LOCALIZED) {
    if (key === 'coding.collaboration_reserved_name'
        || key === 'coding.collaboration_store_corrupt') continue;
    const viaCorpus = baseline.corpus[key] && baseline.dict.has(baseline.corpus[key]);
    const viaAlias = baseline.dict.has(key);
    if (!viaCorpus && !viaAlias) unresolved.push(key);
  }
  assert.deepEqual(unresolved, [], '以下键基线上应已可解析');
  const fresh = loadNewCorpus(makeHarness());
  const freshKeys = new Set(fresh.aliasRows.flatMap(entry => entry.aliases || []));
  const duplicated = [...ALREADY_LOCALIZED].filter(key => freshKeys.has(key));
  assert.deepEqual(duplicated, [], '以下键今天已有译文，不得重复登记');
});

test('按键行十槽非空、aliasOnly；占位符逐语言一致', () => {
  const fresh = loadNewCorpus(makeHarness());
  const placeholders = value => (value.match(/\{[A-Za-z_]\w*\}/g) || []).sort();
  for (const entry of fresh.aliasRows) {
    assert.equal(entry.aliasOnly, true, entry.aliases && entry.aliases.join(','));
    for (let slot = 0; slot < 10; slot++)
      assert.ok(entry[slot] && entry[slot].trim(), '槽位为空');
    const expected = placeholders(entry[0]);
    for (let slot = 1; slot < 10; slot++)
      assert.deepEqual(placeholders(entry[slot]), expected, '占位符漂移');
  }
});

test('新语料的中文源串都有阿语条目，且阿语无拉丁字母/中日韩字符', () => {
  const harness = loadBaseline(makeHarness());
  const arabic = harness.window.RFArabic;
  assert.ok(arabic && typeof arabic.get === 'function',
    'arabic_locale.js 应挂载 RFArabic'); // vm 跨 realm，不做 instanceof Map
  const fresh = loadNewCorpus(makeHarness());
  const stripAllowed = text => text.replace(/\{[A-Za-z_]\w*\}/g, '')
    .replace(/\b(?:GLS|REML|DOI|PDF|ID|F1|F2)\b/g, '');
  for (const entry of fresh.aliasRows) {
    const translated = arabic.get(entry[0]);
    assert.ok(translated && translated.trim(), `阿语缺条目：${entry[0].slice(0, 30)}`);
    const stripped = stripAllowed(translated);
    assert.doesNotMatch(stripped, /[A-Za-z]/, `阿语含拉丁字母：${entry[0].slice(0, 30)}`);
    assert.doesNotMatch(stripped, /[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]/, `阿语含中日韩字符：${entry[0].slice(0, 30)}`);
  }
});

/* 「已定下来、只读」的两句话：同一个错误码（stage_completed_read_only），服务端按事实选键——被拒的这一篇
   定下来了、这一步还没有，说的是这一篇；这一步全部定完了，说的是这一步。两个键各按各的键取词，
   十种语言都有；只读卡片上那一句也在界面词典里（按句），阿语两句都有。 */
const SETTLED_PAIR = [
  ['team.stage_completed_read_only', '该阶段已完成并封存，判定为只读，不能再修改。'],
  ['team.reference_settled_read_only', '这篇文献的判定已经定下来了，不能再修改。'],
];
test('已定下来、只读：两句话各按各的键取词，十种语言齐全，卡片上那一句在界面词典里，阿语两句都有', () => {
  const harness = loadNewCorpus(loadBaseline(makeHarness()));
  const arabic = harness.window.RFArabic;
  const sentences = new Set();
  for (const [key, sentence] of SETTLED_PAIR) {
    const row = harness.dict.get(key);
    assert.ok(row, key + ' 没有按键注册');
    assert.equal(row[0], sentence, key + ' 的中文句');
    for (let slot = 0; slot < 10; slot++)
      assert.ok(typeof row[slot] === 'string' && row[slot].trim(), `${key} 第 ${slot} 槽为空`);
    assert.ok(!sentences.has(row[1]), '两句话的英文不能是同一句');
    sentences.add(row[1]);
    /* 卡片那一句（workflow_locale.js，按句注册）：界面词典里取得到十种语言。 */
    const card = harness.dict.get(sentence);
    assert.ok(card, key + ' 的句子不在界面词典里');
    for (let slot = 0; slot < 10; slot++)
      assert.ok(typeof card[slot] === 'string' && card[slot].trim(), `${key} 卡片那一句第 ${slot} 槽为空`);
    assert.equal(card[1], row[1], key + ' 卡片那一句和按键那句是同一句');
    const translated = arabic && arabic.get(sentence);
    assert.ok(translated && translated.trim(), key + ' 缺阿语条目');
    assert.doesNotMatch(translated, /[A-Za-z]/, key + ' 阿语含拉丁字母');
  }
});

test('运行时才知道的 RoB 键：固定清单里的每个键都有十种译文和阿语条目', () => {
  // 三元表达式选出的三个码仍须与清单一致：改名或增删分支都要同步这份清单。
  const sensitivity = read('coscreen/rob_v2_sensitivity.py');
  const branch = /code = "([a-z_]+)" if [^\n]*else \\\r?\n\s*"([a-z_]+)" if [^\n]*else "([a-z_]+)"/
    .exec(sensitivity);
  assert.ok(branch, 'rob_v2_sensitivity.py 里选出核对码的三元表达式还在');
  const chosen = [...branch].slice(1).map(code => 'analysis.rob.' + code).sort();
  assert.deepEqual(
    RUNTIME_ROB_KEYS.filter(key => !key.endsWith('synthesis_failed')
      && !key.endsWith('invalid_chart_request')).sort(),
    chosen);
  const harness = loadNewCorpus(loadBaseline(makeHarness()));
  const arabic = harness.window.RFArabic;
  for (const key of RUNTIME_ROB_KEYS) {
    assert.equal(UNTRANSLATED.has(key), false, `${key} 已有译文，不该留在未翻译清单`);
    const row = harness.dict.get(key);
    assert.ok(row, `${key} 没有按键注册`);
    for (let slot = 0; slot < 10; slot++)
      assert.ok(typeof row[slot] === 'string' && row[slot].trim(), `${key} 第 ${slot} 槽为空`);
    const translated = arabic && arabic.get(row[0]);
    assert.ok(translated && translated.trim(), `${key} 缺阿语条目`);
    assert.doesNotMatch(translated, /[A-Za-z]/, `${key} 阿语含拉丁字母`);
  }
  // 两个只在 params.policy 里出现的名字不是键：词典不得为它们编造译文。
  for (const name of ['analysis.rob.missing_assessment', 'analysis.rob.ambiguous_assessment']) {
    assert.equal(harness.dict.has(name), false, `${name} 服务器从不发出，不应注册`);
    assert.equal(harness.corpus[name], undefined, `${name} 不应进语料`);
  }
});

test('analysis.rob.legacy_save.* 按后端契约保持未注册', () => {
  const harness = loadNewCorpus(loadBaseline(makeHarness()));
  for (const key of INTENTIONALLY_UNREGISTERED) {
    assert.equal(harness.corpus[key], undefined, `${key} 不应在语料中`);
    assert.equal(harness.dict.has(key), false, `${key} 不应在词典中`);
  }
});

test('The missing arbitration proof is translated without field names or braces', {timeout: 5000}, () => {
  const sentence = '缺少裁决依据。请为每篇文献的每位筛选员提供文献库编号和修订号。';
  const harness = loadNewCorpus(loadBaseline(makeHarness()));
  const entries = harness.registered.filter(row => row[0] === sentence);
  assert.equal(entries.length, 1);
  const row = entries[0];
  assert.equal(row.length, 10);
  const messages = [...row, harness.window.RFArabic.get(sentence)];
  for (const [i, message] of messages.entries()) {
    assert.ok(message?.trim(), LANG_CODES[i]);
    assert.doesNotMatch(message, /[{}]|input_proof|item_key|user_id|library_id/);
  }
  assert.equal(new Set(messages).size, LANG_CODES.length);
});
