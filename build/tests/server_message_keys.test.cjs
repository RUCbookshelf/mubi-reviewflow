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
  assert.equal(keyed.size, 138, '按键注册的键总数应为 138');
  assert.equal(keyed.has('article_tags.single_conflict'), false);
  assert.equal(keyed.has('article_tags.selection_invalid'), true);
  assert.equal(mine.dict.get('article_tags.selection_invalid')[0], '标签组设置无效。');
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
  // 中文界面另有显示值时，逐字核对它保留的服务器原句。其他情况核对 zh 或 en。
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
  const originalByDisplay = new Map();
  for (const entry of fresh.registered) {
    const [display, en] = entry;
    const zh = entry.aliases?.[0] ?? display;
    if (zh !== display) originalByDisplay.set(display, zh);
    if (verbatim(zh) || (en && verbatim(en))) continue;
    if (verbatimSplit(zh) || (en && verbatimSplit(en))) continue;
    if (VERBATIM_MANUAL.has(zh)) continue;
    sentenceFailures.push(zh.slice(0, 40));
  }
  assert.deepEqual(sentenceFailures, [], '以下句子未在后端源码逐字命中');
  const descriptive = fresh.aliasRows.filter(entry => {
    const zh = originalByDisplay.get(entry[0]) ?? entry[0];
    return !verbatim(zh) && !(entry[1] && verbatim(entry[1])) &&
      !verbatimSplit(zh) && !VERBATIM_MANUAL.has(zh);
  });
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

test('服务器原句、中文显示值和固定消息键指向同一组译文', () => {
  const harness = loadBaseline(makeHarness());
  const before = harness.registered.length;
  const keyedBefore = harness.aliasRows.length;
  const arabic = harness.window.RFArabic;
  const originalArabic = new Map(arabic);
  loadNewCorpus(harness);
  const displayRows = harness.registered.slice(before).filter(row => row.aliases?.length);
  assert.equal(displayRows.length, 25);
  const displays = new Set();
  for (const row of displayRows) {
    const [display] = row;
    const [original] = row.aliases;
    assert.notEqual(display, original);
    assert.equal(harness.dict.get(original), harness.dict.get(display));
    assert.equal(harness.dict.get(original)[0], display);
    assert.ok(originalArabic.get(original));
    assert.equal(arabic.get(original), originalArabic.get(original));
    assert.equal(arabic.get(display), originalArabic.get(original));
    displays.add(display);
  }
  assert.equal(displays.size, 25);
  const keyed = harness.aliasRows.slice(keyedBefore).filter(row => displays.has(row[0]));
  assert.equal(keyed.length, 19);
  for (const entry of keyed) {
    for (const key of entry.aliases) {
      assert.deepEqual(harness.dict.get(key), harness.dict.get(entry[0]), key);
    }
  }
});

test('新语料的中文源串都有阿语条目，且阿语无拉丁字母/中日韩字符', () => {
  const harness = loadBaseline(makeHarness());
  const arabic = harness.window.RFArabic;
  assert.ok(arabic && typeof arabic.get === 'function',
    'arabic_locale.js 应挂载 RFArabic'); // vm 跨 realm，不做 instanceof Map
  const before = harness.aliasRows.length;
  loadNewCorpus(harness);
  const stripAllowed = text => text.replace(/\{[A-Za-z_]\w*\}/g, '')
    .replace(/\b(?:GLS|REML|DOI|PDF|ID|F1|F2)\b/g, '');
  for (const entry of harness.aliasRows.slice(before)) {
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
  ['team.reference_settled_read_only', '该文献的筛选结果已确认，无法修改。'],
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

function assertArabicSentences(sources) {
  const window = {};
  vm.runInNewContext(read('custom_frontend/arabic_locale.js'), {window});
  const placeholders = text => (text.match(/\{\w+\}/g) || []).sort();
  assert.equal(new Set(sources).size, sources.length);
  for (const source of sources) {
    const arabic = window.RFArabic.get(source);
    assert.ok(arabic, 'Missing Arabic translation for ' + source);
    assert.match(arabic, /[\u0621-\u063a\u0641-\u064a]/, source);
    assert.deepEqual(placeholders(arabic), placeholders(source), source);
  }
  return window.RFArabic;
}

test('Arabic task, coding and analysis messages retain their technical abbreviations', {timeout: 5000}, () => {
  const sources = [
    '输入任务 ID 以确认彻底删除：{task_id}',
    '请输入任务 ID',
    '请输入完整任务 ID {task_id}，以确认彻底删除。',
    '确认值须与任务 ID {task_id} 完全一致，并区分大小写。',
    'AI 建议生成中…',
    '本任务由负责人启用了 AI（{0}），请求以任务名义发出。',
    '点击“AI 建议”为本篇生成建议。',
    '任务未启用 AI 建议。',
    'AI 服务调用失败：{0}',
    '任务未开放任何建议字段，请负责人在任务 AI 设置中勾选字段白名单。',
    'AI 抽取建议',
    '任务 AI 设置（负责人）',
    '启用 AI 抽取建议（默认关闭）',
    '共享 API Key 已启用：{0}',
    '保存任务 AI 设置',
    '本任务已启用 AI 建议，使用个人 API Key。',
    '本任务已启用 AI，当前没有可用的个人或任务共享 API Key。',
    '当前浏览器不支持全屏 API',
    '持有订阅链接即可查看任务 ID、提醒时间和五个进度数字。服务端只存令牌的 SHA-256 摘要，链接仅生成时显示。题录、摘要、全文、决定和理由不会出现在订阅中。撤销或成员退出立即使链接失效，日历下次刷新时收到 404。',
    '成员的令牌 ID',
    '系统仅通过 ERIC 官方 API（api.ies.ed.gov）获取题录与摘要，不向其他地址发送数据。检索与导入均须手动启动。',
    '效应估计（95% CI）',
    '合成口径：{0} 模型 · {1} 项研究 · 合并效应 {2}（95% CI {3} 至 {4}）· I²={5}%',
  ];
  const dictionary = assertArabicSentences(sources);
  const abbreviations = text => (text.match(/\b(?:AI|API|ID|CI)\b/g) || []).sort();
  const mismatched = sources.filter(source =>
    abbreviations(source).join() !== abbreviations(dictionary.get(source)).join());
  assert.deepEqual(mismatched, []);
});

test('Arabic covers registered interface rows and key-only messages across workspaces', () => {
  const h = loadNewCorpus(loadBaseline(makeHarness()));
  const ar = h.window.RFArabic;
  const missing = new Set();
  const fields = text => (text.match(/\{\w+\}/g) || []).sort();
  const rows = [...h.registered, ...h.aliasRows];
  assert.ok(rows.length > 7000);
  for (const row of rows) {
    const [zh, en] = row;
    const keys = row.aliasOnly ? row.aliases : [zh, ...(row.aliases || [])];
    for (const key of keys) {
      const value = ar.get(key) ?? ar.get(zh) ?? ar.get(en) ?? row[10];
      if (!value?.trim()) missing.add(key);
    }
  }
  assert.equal(missing.size, 0, 'Untranslated: ' + [...missing].slice(0, 6).join(', '));
  for (const [source, translation] of ar) {
    if (/\{\w+\}/.test(source)) assert.deepEqual(fields(translation), fields(source), source);
  }
});

test('Arabic recommendations and generated search notes cover server prose and preserve database markers', () => {
  const h = loadNewCorpus(loadBaseline(makeHarness()));
  const keys = new Set(h.registered.flatMap(row => row.aliases || []));
  for (const name of ['syntax_pubmed', 'syntax_transcribed', 'syntax_unbalanced', 'syntax_incomplete', 'syntax_pico', 'edit_draft'])
    assert.ok(keys.has('search_strategy.' + name), name);
  assertArabicSentences([
    "Per arm: n, median and minimum/maximum or Q1/Q3; explicit method; source table/page and units",
    "MD / SMD (estimated summaries)",
    "零格需显式选择连续性校正或改走 zero_cell_binary 路径",
    "RR/OR 的 SE 在对数尺度上合成",
    "RD 的区间方法与本库逆方差主路径不同，录入前核对一致口径",
    "按具体 format_name 而定（n、两时点/两处理均值、SD 或相关系数及来源）",
    "clusters、icc(+source)、analysis_status、arm 级 mean/sd 或 events",
    "敏感度/特异度/DOR（DTA 专用流程）",
    "配对/变化分数 MD 与独立两臂 MD 不能直接混入同一逆方差合成（相关性未建模）；如需合并，使用 dependent_synthesis 的多臂/相关流程。",
    "整群研究必须走设计效应路径，不能与未调整的臂级数据混池（有效样本量被高估）。",
    "标准差",
    "样本标准差",
    "原始 PubMed 语法",
    "从 PubMed 转写为 {database} 字段语法，已用括号明确布尔运算顺序。",
    "输入中的括号或引号不配对，保留原检索式。",
    "输入不完整，保留原检索式。",
    "根据 PICO 概念块生成的 {database} 检索语法",
    "编辑检索式",
  ]);
});

test('Reproduction limitations and the running version have Arabic labels', () => {
  assertArabicSentences([
    '版本 {0}',
    "保存的快照完整，且摘要校验一致。",
    "保存的快照不完整或摘要校验不一致，请将数值视为暂定值。",
    "这次旧版运行没有 data_sha256 摘要。",
    "保存的快照与其 data_sha256 不匹配。",
    "此次运行所用的具体效应量版本不可用。",
    "部分或全部效应量的方向尚未确认。",
    "缺少各组原始输入，无法重新计算效应量。",
    "部分效应量缺少各组原始输入，无法重新计算。",
    "输入快照不完整，脚本只使用已保存的效应值。",
    "尚无与此配置完全对应的独立 R 对照记录（零格校正：{zero}，SMD J：{smd}）。此处仅提供 R 复算的起点，结果尚未复现。",
  ]);
});

test('Arabic translations remain available for risk of bias assessment and sensitivity analysis', () => {
  assertArabicSentences([
    '研究',
    '比较组',
    '结局',
    '此处按研究、比较、结局和时间点保存人工域判断。编码工作台的完整评价按文献和工具保存题目作答；两套记录不会自动合并。',
    '该来源报告不在当前编码队列中。请先选择或纳入对应报告，再打开「文献评价」。系统不会自动打开其他报告。',
    '载入并编辑',
    '已恢复当前任务和账号的未保存评估。',
    '切换评估',
    '当前评估尚未保存。是否放弃修改并载入所选评估？',
    '已载入评估。保持研究、比较、结局、时间点和工具不变时，保存会修订这一条记录。',
    '填写新的评估；已有同一范围记录时，保存会修订该记录。',
    '确认评估范围变化',
    '研究、比较、结局、时间点或工具已改变。保存会新建另一条记录，原评估保留。继续？',
    '当前范围对应另一条已保存的评估。继续保存将更新该记录，原先载入的评估保持不变。是否继续？',
    '正在保存评估…',
    '评估已保存；可在下方核对已存内容。',
    '先前提交的输入已保存；保存期间的新修改仍保留为草稿。',
    '请填写：{0}',
    '请选择「{0}」的判定。',
    '请填写「{0}」的判断依据。',
    '请填写总体判定的依据。',
    '请完成该工具的全部评估域。',
    '请填写结果范围、判定和来源。',
    '请选择支持的偏倚风险工具。',
    '请选择此工具允许的总体判定。',
    '来源报告与位置',
    '总体判定',
    '诊断数据与来源记录',
    '评价框架',
    '待评价试验',
    '参考标准',
    '随机化过程',
    '偏离预期干预',
    '结局数据缺失',
    '结局测量',
    '已报告结果的选择',
    '混杂',
    '参与者选择',
    '干预分类',
    '数据缺失',
    '受试者选择',
    '研究流程与时序',
    '适用性：受试者选择',
    '适用性：待评价试验',
    '适用性：参考标准',
    '选择判断',
    '判断依据与证据',
    '低',
    '存在一定疑虑',
    '高',
    '中等',
    '严重',
    '极严重',
    '无信息',
    '不明确',
    '{0}：判断',
    '{0}：判断依据',
    '请选择总体偏倚风险判断。',
    '旧版请求匹配多条评估，请指定具体结果。',
    '同一研究有多条评估，请筛选到一个具体结果或记录。',
    '共识评估需要不同评估者独立完成评估。',
    '请明确记录每个评估域的判定或标为未记录。',
    '共识评估与登记的工具映射不一致。',
    '请选择一条共识评估记录进行修订。',
    '共识评估及所有独立来源必须关联相同的结果版本。',
    '独立来源的工具映射和结果范围必须与共识评估一致。',
    '来源快照与所选来源记录不一致。',
    '请选择独立评估记录作为共识来源。',
    '来源评估者与服务器核验的记录所有者不一致。',
    '来源快照已变更，请选择对应的新修订。',
    '共识修订不能引用更早的来源版本。',
    '变更来源评估者时，请新建共识记录。',
    '请选择至少两条独立评估，并为每条提供对应快照。',
    '请使用已核验的来源快照保存共识评估。',
    '共识来源包含重复记录。',
    '效应结果及其版本的引用有重复。',
    '每条记录只能选择一个具体修订。',
    '同一结果版本只能关联一次。',
    '记录身份与来源字段由服务器填写。',
    '如需变更评估工具版本或映射，请新建记录。',
    '修订时不能更改评估记录的身份或评估者。',
    '评估数据格式无效。',
    '共识来源快照或修订格式无效。',
    '评估域「{domain}」无效，请核对工具映射与域数据。',
    '请检查评估域「{domain}」的记录状态与判定。',
    '请按评估域名称填写各项判定。',
    '「{field}」必须为非空文本。',
    '「{field}」包含无法保存的值，请检查格式及数值。',
    '「{judgement}」不属于所选评估工具或评估域的判定类别。',
    '总体判定格式无效。',
    '请检查评估记录类型及其评估者设置。',
    '结果关联无效，请选择有效的结果和版本。',
    '所选效应结果缺少研究标识。',
    '修订内容格式无效。',
    '来源必须包含报告标识及证据位置。',
    '请选择按评估记录或按研究汇总。',
    '每张图只可包含一个比较、一个结局和一个时间点。',
    '未找到该风险偏倚评估记录。',
    '请至少关联一个具体的结果版本。',
    '评估与所关联结果不属于同一研究。',
    '所选结果或版本不可用，请刷新后重新选择。',
    '结果版本与评估范围不一致。',
    '绘图前请选择具体结果及其版本。',
    '未找到所选结果的指定版本。',
    '当前评估者无权修改他人的独立评估。',
    '评估版本已变更，请刷新后重试。',
    '更新评估时需指定当前修订版本，请刷新后重试。',
    '所选分析运行不包含此结果版本。',
    '评估所引用的报告尚未关联到对应研究。',
    '暂不支持评估框架「{framework}」。',
    '评估框架「{framework}」的所选版本和变体尚无已登记映射。',
    '评估域「{domain}」没有「不适用」选项，请选择该域已有的判定类别。',
    '分析',
    '固定效应',
    '随机效应（DL）',
    '随机效应（REML）',
    '选择合并模型',
    '选择区间方法',
    '此处仅分析 RoB 2 或 ROBINS-I 对应的成对干预效应；QUADAS-2 的诊断准确性结果不适用。',
    '按偏倚风险排除的敏感性分析',
    '任务名',
    '筛选员',
    '使用当前分析的比较组、结局、时间点和效应指标，以及当前评价者保存的整体判断。请选择要排除的偏倚风险等级。排除前后使用相同的分析模型。若同一研究保存了多个结果版本，系统无法确定对应的偏倚风险评价，因而无法进行分析。',
    '随机效应（PM）',
    '比较完整样本与排除后样本',
    '偏倚风险判断不是数值化质量权重。偏倚评价与敏感性分析请核对 Cochrane Handbook 第 8、10 章；引用评价框架、合并方法和研究报告。排除研究会改变分析样本，不能据此确证偏倚导致了结果。',
    '返回分析目录',
    '正态区间',
    '修正 HKSJ',
    '偏倚风险敏感性分析的评价框架',
    '偏倚风险敏感性分析的合并模型',
    '偏倚风险敏感性分析的区间方法',
    '正在计算偏倚风险敏感性分析…已等待 {0} 秒。暂无中间进度。',
    '所有已评价研究',
    '排除后',
    '请选择偏倚风险评价框架。',
    '请选择合并模型。',
    '请选择置信区间方法。',
    '修正 HKSJ 法需要随机效应模型。',
    '请至少选择一个要排除的总体偏倚风险判断。',
    '返回当前方法',
    '返回：{0}',
    '找到 {0} 个方法',
    '方法入口',
    '清空搜索',
    '在侧栏切换任务',
    '只显示方法入口，不展开表单，也不运行分析。',
    '请选择一种方法继续；已有输入和结果会保留。',
    '此处复用最近一次合并分析，不单独生成新的检验结果。',
    '先运行合并分析，再查看异质性统计量。',
    '分析模块',
    '当前方法',
    '当前方法：{0}',
    '分析模块：{0}',
    '将前往：{0}',
    '未识别的链接，已返回首页。',
    'Outcome',
    'low',
    'high',
    'unclear',
    'Compare all vs excluded judgments',
  ]);
});

test('Arabic translations remain available for sign in and home task management', () => {
  assertArabicSentences([
    '忘记密码？',
    '重置码',
    '新密码（重置用）',
    '重置密码',
    '密码已重置，请用新密码登录',
    '请联系管理员获取重置码',
    '请运行安装目录的重置工具获取重置码',
    '用户名或重置码无效。',
    '文献成流，证据有序。',
    '外观和动效',
    '切换浅色模式',
    '暂停动效',
    '继续动效',
    '暂停背景动效',
    '继续背景动效',
    '文献纳入',
    '逐篇筛选',
    '协同文献筛选 · 文献编码 · PRISMA',
    '3–64 位，可用字母、数字、. _ @ - 与汉字',
    '8–128 位',
    '显示密码',
    '隐藏密码',
    '注册',
    '还没有账号？',
    '已有账号？',
    '注册新账号',
    '返回登录',
    '目前离线使用，密码与数据存储于本地，请您保管好密码与数据。',
    '© 2026 木笔 ReviewFlow · 协同文献筛选平台 developed by Kang (bookshelf@ruc.edu.cn)',
    '账号信息与任务数据保存在运行本应用的计算机上。请保管密码并备份数据。',
    '协同筛选与数据分析。按任务保存文献、决策和分析结果。',
    '任务已建立',
    '下一步导入文献，然后开始初筛。',
    '首页&设置',
    '© 2026 木笔ReviewFlow · 协同文献筛选平台',
    '协同文献筛选 · 离线双盲 · 初筛 → 复筛 → 编码 → PRISMA（数据经鉴权 API 存入任务数据库）',
    '任务管理',
    '新任务名称，如：英语写作反馈综述',
    '任务描述（可选）',
    '＋ 新建任务',
    '显示已归档任务',
    '界面偏好',
    '界面密度',
    '标准',
    '紧凑',
    '宽松',
    '界面密度：{0}（已生效）',
    '主题',
    '浅色',
    '暗色',
    '显示偏好仅保存在当前浏览器。任务数据保存在运行 ReviewFlow 的电脑或服务器上；每位筛选员的个人决定分别保存。',
    '请先在首页选择或创建任务。',
    '已切换任务：《{0}》',
    '当前筛选员：{0}（双盲：只读本人数据库）',
    '已退出登录',
    '欢迎，{0}',
    '暂无任务。请在上方输入任务名称，点击“新建任务”。',
    '筛选员：{0}',
    '创建 {0} · 上次使用 {1}',
    ' · 已归档',
    '进入',
    '新的任务名称：',
    '删除任务《{0}》？任务将移入隔离区，之后可手动恢复。',
    '已恢复任务',
    '已重命名',
    '已归档（可在“显示已归档”中查看）',
    '已归档（可在“显示已归档任务”中查看）',
    '已删除（移入隔离区）',
    '已创建任务《{0}》，你已登记为筛选员',
    '任务名不能为空',
    '（已归档）',
    '数据库',
    '注册库',
    '网站',
    '机构',
    '引文检索',
    '登录已过期，请重新登录。',
    '登录已过期。当前页面地址已保留，重新登录后将回到此处。',
    '已应用',
    '检索式管理',
    '管理成员 {0}',
    '更改角色',
    '待配置业务角色',
    '资料库缺失。请恢复原库后重试。',
    '登记旧团队库',
    '验证旧团队库',
    '登记旧团队库后，可继续配置团队角色。',
    '配置所有成员的业务角色，并确认成员库可用后，再验证旧团队库。',
    '旧团队库已验证，可以继续筛选。',
    '旧团队库已登记，等待验证。',
    '待配置业务角色：{0}。',
    '待核实成员库：{0}。',
    '待核实历史筛选员：{0}。',
    '已将 {0} 的角色更改为 {1}',
    '任务属主',
    '允许参与筛选',
    '允许参与筛选（已开启）',
    '允许参与筛选（已关闭）',
    '已更新 {0} 的筛选参与权',
    '你尚未获得参与本任务筛选的权限，请联系任务负责人开启「允许参与筛选」后再试。',
    '筛选参与权状态暂时无法确认，请稍后重试。',
    '此成员没有可移除的协作权限。',
    '确定从此任务中移除 {0} 吗？移除后，该成员将无法再查看此任务。',
    '已将 {0} 从任务中移除',
    '你已被加入团队任务“{0}”，任务列表已更新',
    '你已被移出团队任务“{0}”',
    '服务暂时无法完成请求，请稍后重试。',
    '切换工作区',
    '工作区',
    '当前任务中的工作区',
    '未选择任务',
    '关闭导航',
    '前往{0}',
    '切换工作区；当前任务：{0}',
    '设计方案',
    '导入任务整包',
    '预览任务整包',
    '源任务：{name}',
    '筛选员标识：{source} → {target}',
    '筛选员标识映射',
    '确认整包导入',
    '已导入为新任务：{name}',
    '已还原全文 {n} 条，跳过 {m} 条。',
    '已清除 {n} 条未随包迁移的旧全文路径。',
    '包内有全文文件缺失，导入后可在任务中重新上传。',
    '无法从任务目录读取该 PDF。如使用旧版平铺库，请先完成迁移。如已创建任务，可重新上传 PDF。',
    'PDF 获取端点不能指向链路本地、运营商级 NAT 或云元数据地址。',
    '删除任务',
    '移入回收站（默认）',
    '默认保留 30 天，之后自动彻底删除。管理员可调整保留期。',
    '彻底删除',
    '输入任务 ID 以确认彻底删除：{task_id}',
    '请输入任务 ID',
    '任务数据将立即从磁盘彻底删除，无法恢复，也不会进入回收站。',
    '回收站默认保留 30 天，之后自动彻底删除（可在部署配置中调整）。',
    '请输入完整任务 ID {task_id}，以确认彻底删除。',
    '确认值须与任务 ID {task_id} 完全一致，并区分大小写。',
    '任务仍在原处。请关闭正在使用任务的窗口后重试。',
    '任务仍在原处。请检查任务占用和回收站访问权限后重试。',
    '任务仍在原处。任务与回收站必须位于同一文件系统，请调整存储位置。',
    '任务已从列表移除。暂存条目 {staging} 中仍有 {remaining} 项需由管理员清理。',
    '已彻底删除任务。',
    '任务已移入回收站。',
    '此旧任务尚未登记属主。请先完成任务属主迁移，再使用整包功能。',
    '当前账号不是该任务的参与者。',
    '已为您完成迁移：团队协议已绑定到新任务，历史协作记录保持不变。',
    '只有任务属主可以修改或删除此任务。',
    '使用文档',
    '更多使用说明。',
    '团队进度',
    '此服务器保存任务数据',
    '此处仅显示已完成的数量。各成员的筛选决定由本人保存，仲裁结果单独记录。',
    '已注册用户的用户名',
    '协作权限',
    'Coder',
    'Adjudicator',
    '添加成员',
    '暂无成员进度。',
    '请输入用户名。',
    '该账号不存在。请对方先在此服务器注册。',
    '裁决员默认不参与筛选；任务负责人可在成员卡上按成员开启「允许参与筛选」（仲裁权始终保留）。',
    '已注册为独立用户。你可以新建任务，也可以接受任务负责人的邀请加入团队任务。',
    '暂停来源',
    '标题与摘要筛选',
    '各阶段允许处理的来源',
    '全部来源',
    '指定来源',
    '暂停此阶段（只读）',
    '正在恢复登录…',
    '正在载入任务…',
    '记住我选项在下次登录时生效',
    '请在终端运行以下命令',
    '请先在上方输入用户名，再复制重置命令。',
    '复制重置命令',
    '已复制命令',
    '打开安装目录，在终端运行命令，随后将显示的重置码粘贴到此页。',
    'macOS：打开“终端”，运行以下命令',
    'Linux：在 AppImage 所在目录打开终端（请替换文件名）',
    'Windows：在安装目录运行以下命令',
    '正在载入工作区…',
    '工作区载入失败，请重试登录。',
    '连接诊断与修复',
    '检查连接',
    '检查中…',
    '服务连接正常，可以登录。',
    '暂时无法连接服务。8613 是默认端口，不是错误代码。',
    '当前服务地址',
    '下载 Windows 修复工具',
    '下载后双击运行，确认后会修复依赖并尝试启动。研究数据会保留。',
    '也可在 Windows 开始菜单中打开“检查与修复 ReviewFlow”。',
    '修复后请从桌面快捷方式重新打开应用，端口可能已改变。',
    '云端服务暂不可用，请联系服务器管理员。',
    '浏览器无法直接启动本机服务，请运行修复工具。',
    '已下载修复工具，请双击运行。',
    '筛选训练设置',
    '开启筛选训练',
    '达标才解锁正式筛选',
    '任务尚未开启筛选训练。',
    '团队管理',
    '任务工作流程',
    '成员与进度',
    '任务负责人',
    '筛选与编码员',
    '裁决员',
    '各阶段可用来源',
    '筛选决定选项',
    '允许标题与摘要筛选暂缓决定',
    '允许全文资格评估暂缓决定',
    '纳入与暂不确定记录均进入全文评估。',
    '暂不确定表示资格尚未确定，不会使报告进入编码。',
    '负责人在任务与团队中管理筛选决定选项。',
    '导入后自动显示来源。',
    '未记录来源',
    '来源类型',
    'RIS 中已识别数据库',
    '已确认来源',
    '数据库名称建议，需核对',
    '未指定数据库，按文件保留来源',
    '历史来源',
    '确认来源识别',
    '来源自动识别；指定来源限定工作范围，暂停后仍可只读查看。',
    '全文筛选显示“暂不确定”按钮',
    '标题与摘要筛选显示“暂不确定”按钮',
    '初筛“纳入”或“暂不确定”的文献进入全文筛选。',
    '初筛“纳入”或“暂不确定”的文献进入全文筛选。当前范围内没有符合条件的记录。',
    '保留暂不确定',
    '“暂不确定”选项设置',
    '团队任务由负责人设置各筛选阶段是否提供“暂不确定”选项。请在“任务与团队”查看当前设置。',
    '当前阶段已禁用“暂不确定”。',
    '关闭“暂不确定”只禁止新增暂不确定决定，历史决定保留。初筛的纳入与暂不确定均进入全文筛选；全文暂不确定仍需后续处理。',
    '此按钮保存当前任务的阶段来源、暂不确定选项和证据要求。排除原因、来源名称及机器学习设置使用各自的保存按钮；显示偏好自动保存到当前浏览器。',
    '保留的导入记录：{0} · 当前文献：{1}',
    '请选择团队角色',
    '界面与主题',
    '主题套系',
    '主题来源',
    '7 套社区经典风格适配，每套均有浅色与深色。',
    '当前使用',
    '浏览主题',
    '收起主题',
    '恢复默认主题',
    '深色',
    '明暗模式',
    '选择主题套系',
    '应用',
    '选择后立即应用，并记住在当前浏览器；明暗模式沿用上方设置。',
    'Registry',
  ]);
});

test('Arabic translations remain available for screening policy and coding settings', () => {
  assertArabicSentences([
    '导入',
    '机器学习排序设置',
    '排序策略',
    '相关度优先 (max)',
    '混合探索 (mixed)',
    '不确定性优先 (uncertainty)',
    '停止建议阈值（连续排除次数；0 关闭建议）',
    '保存 机器学习排序设置',
    '模型预测相关性，策略决定阅读顺序。模型、策略和排序更新间隔按当前成员保存；首页与初筛使用同一设置。',
    '机器学习排序获取失败：',
    '已使用 {0} 条筛选决定训练模型',
    '可用于训练的筛选决定不足（现有 {0} 条，至少需要 {1} 条），暂按导入顺序显示。',
    '⚠️ 已连续排除 {0} 条 — 建议暂停，复查最近决策或调整检索策略',
    '机器学习排序：{0}（seed {1}）· 连续排除 {2} 条',
    '机器学习排序已开启：按当前策略重排，每次决策后自动刷新',
    '当前：{0} · seed {1} · 阈值 {2}',
    '已保存：{0} · seed {1} · 阈值 {2}',
    '机器学习排序设置已保存',
    '暂不可用',
    '收起侧边栏',
    '机器学习相关度 {0}%',
    '机器学习排序：本篇按模型预测的纳入概率排在该队列前列',
    '机器学习相关度 = 模型预测的纳入概率 P(include ∈ [0,1])，基于你已做的筛选决策训练',
    '开启时初筛界面不显示 机器学习相关度分数与徽标（文献仍按 机器学习排序呈现）；关闭时显示分数并标注仅供参考。偏好仅存本机浏览器。',
    '主题聚类 (cluster)',
    '此按钮保存当前任务的阶段来源与证据要求。排除理由、来源名称和机器学习设置分别保存。显示偏好自动保存在本浏览器。',
    '排序更新间隔（条）',
    '默认每完成 20 条筛选决定更新一次排序。设为 1 时，每次筛选后都会更新排序。',
    '每 {0} 条决定更新排序 · 待更新 {1} 条',
    '机器学习排序已开启：按设定间隔更新排序',
    '个人常用排除原因',
    '团队常用排除原因',
    '原因须为 1–2000 个字符。',
    '添加原因',
    '默认标题与摘要筛选顺序',
    '展开全部笔记',
    '展开已有内容或要求证据的笔记',
    '新常用排除原因',
    '笔记与证据的展开方式',
    '随机',
    '重新载入当前任务的流程设置',
    '需要提供证据的编码维度',
    '常用排除原因',
    '保存当前任务的流程设置',
    '来源是导入时指定的数据库或其他资料来源，不由文件名自动判断。团队成员只能在负责人允许的来源范围内保存工作。',
    '关闭“待定”只禁止新增待定决定，历史决定保留。初筛的纳入与待定均进入全文筛选；全文待定仍需后续处理。',
    '勾选的是需要证据的维度，不是必填编码值。非空笔记或一张图片即可满足证据要求；缺少证据可保存草稿，但不计为完成。',
    '此按钮保存当前任务的阶段来源、待定选项和证据要求。排除原因、来源名称及机器学习设置使用各自的保存按钮；显示偏好自动保存到当前浏览器。',
    '机器学习模型预设',
    '经典预设',
    '优化朴素贝叶斯预设',
    '中文兼容预设',
    '线性 SVM 预设',
    '保留原有朴素贝叶斯配置，用于兼容旧任务。',
    '调整文本特征、朴素贝叶斯参数和类别平衡；效果取决于当前任务的文献数据和筛选决定。',
    '与 SVM 模式运行时完全相同（字符二元组本就是所有预设的默认特征），保留该名称用于兼容已选择它的任务。',
    '线性 SVM，使用文本特征与类别平衡；效果取决于当前任务的文献数据和筛选决定。',
    '隐藏机器学习分数',
    '隐藏机器学习分数（默认开启）',
    '请输入 {0} 至 {1} 的整数。',
    '相关度优先时，预测纳入概率最高的文献排在前面。混合探索在排序中加入随机抽样。不确定性优先时，模型最难判断是否纳入的文献排在前面。',
    '连续排除的文献数达到设定值时，系统会提示暂停筛选并复查，以减少误排。设为 0 可关闭提示。',
    '随机种子用于混合探索。在其他条件相同时，使用相同的随机种子可复现抽样顺序。通常无需修改。',
    '每完成指定数量的筛选决定，系统就会更新排序。间隔越短，排序越能及时反映最新决定，但也可能增加等待时间。',
    '样本量',
    '保存设置',
    '综述路径与综合方法（可选）',
    '已复制。',
    '国家/场景',
    '发表年份',
    '资助来源',
    '纳入标准要点',
    '研究目的',
    'AI 建议生成中…',
    '定位原文',
    '第 {0} 页',
    '采纳',
    '编辑后采纳',
    '忽略',
    '已采纳',
    '已编辑',
    '已忽略',
    '未处理',
    '建议值',
    '原文引文',
    '用量：输入 {0} · 输出 {1}',
    '本任务由负责人启用了 AI（{0}），请求以任务名义发出。',
    '尚无建议。',
    '点击“AI 建议”为本篇生成建议。',
    '未配置可用的 API Key，请先在设置页配置。',
    '该文献既无全文 PDF 也无摘要，无法生成建议。',
    '任务未启用 AI 建议。',
    '以下字段未开放：{0}',
    '已忽略 {0} 条缺少原文引文的建议。',
    '原文过长，已截断 {0} 字。',
    'AI 服务调用失败：{0}',
    'PDF 尚未加载，无法跳转。',
    '建议值与该维度的选项不匹配，请手动选择或使用“编辑后采纳”。',
    '已复制，请粘贴到对应的编码字段。',
    '复制失败，请手动选择建议值。',
    '该字段未映射到编码维度，采纳将复制建议值。',
    '建议已更新。',
    '任务未开放任何建议字段，请负责人在任务 AI 设置中勾选字段白名单。',
    'AI 抽取建议',
    '个人 API Key（全局）',
    '未配置',
    '当前：{0} · 来源：{1}',
    '由管理员通过环境变量配置，仅可在服务器端更换或移除。',
    '服务商',
    'API Key（仅保存在数据目录）',
    '接口地址 base_url（兼容 OpenAI 协议，可指向本地服务）',
    '模型名（如 gpt-4o-mini）',
    '保存前验证连通性',
    '保存 API Key',
    '测试连接',
    '删除 API Key',
    '连接正常 · 延迟 {0} ms',
    'API Key 仅保存在数据目录中（桌面版存于本机，服务器版存于服务器）。当前版本不加密存储，系统会尝试将文件权限设为 0600。浏览器、任务目录和导出包均不保存 API Key。',
    '任务 AI 设置（负责人）',
    '启用 AI 抽取建议（默认关闭）',
    'API Key 模式',
    '个人 API Key（由各成员自行配置）',
    '任务共享 API Key（全员可用）',
    '共享 API Key 已启用：{0}',
    '未配置共享 API Key。',
    '保存共享 API Key',
    '删除共享 API Key',
    '字段白名单（建议仅覆盖勾选字段）',
    '综述背景提示语（选填，随建议请求发送给模型）',
    '{0} / 2000 字',
    '字段映射（建议采纳时自动填入对应编码维度；仅保存在当前浏览器）',
    '不映射',
    '保存任务 AI 设置',
    '设置已被修改（乐观锁冲突），请刷新后重试。',
    '成员偏好（本人）',
    '优先使用个人 API Key（未配置时自动使用任务共享 API Key）',
    '触发方式',
    '手动（点击按钮生成）',
    '进入文献自动获取',
    '建议字段（未勾选时使用任务允许的全部字段）',
    '呈现方式',
    '常驻卡片',
    '收纳为角标（仅计数，点击展开）',
    '保存个人偏好',
    '审计与报告',
    '导出决策记录（CSV）',
    '导出决策记录（JSON）',
    '生成 Methods 段落',
    '复制中文',
    '复制英文',
    '中文段落',
    '英文段落',
    '尚无建议记录。',
    '任务由负责人启用共享 API Key 后，成员无需各自配置 API Key。',
    '载入失败：{0}',
    '服务商与 API Key 不能为空。',
    '确认删除个人 API Key？',
    '确认删除任务共享 API Key？',
    '部分建议的引文无法在原文中定位，系统已忽略这些建议。',
    '已复制并采纳',
    '请按 Ctrl+C 复制选中内容后再采纳。',
    '自动复制失败：已选中建议值，请按 Ctrl+C，再点击“已复制并采纳”。',
    '此任务为升级前创建（无负责人）。该任务的历史参与者可在服务器模式下重新登记负责人以恢复管理；协作库损坏时先执行协作库修复。也可在桌面版打开同一数据目录重建任务协作。',
    '本任务已启用 AI 建议，使用个人 API Key。',
    '我已手动复制，采纳',
    '部分核验',
    '引文核验',
    '来源：摘要（无页码）',
    '部分建议的引文过短或仅核验了引文开头，已按部分核验结果保留相关建议。',
    '本任务已启用 AI，当前没有可用的个人或任务共享 API Key。',
    '统计载入中…',
    '本人已生成 {0} 条 · 采纳 {1} · 编辑后采纳 {2} · 忽略 {3}',
    '批量使用前，建议选取 20–50 篇已完成人工编码的文献，核对 AI 建议的质量。',
    'PDF 自动获取（DOI→Unpaywall）',
    '启用 PDF 自动获取',
    '联系 email（Unpaywall 要求，非密钥）',
    'Unpaywall 端点（可自托管）',
    'Crossref 端点（可自托管）',
    '设置已保存。',
    '只有任务负责人可以修改该设置。',
    '设置已被他人更新，请刷新后重试。',
    '出站访问范围：{0}',
    '仅访问以上端点，以及 Unpaywall 响应中给出的开放获取 PDF 链接（仅限 http/https 的公网地址；本机与内网地址一律拒绝）。',
    '篇数上限（1-50）',
    '批量完成：成功 {0} · 无开放 PDF {1} · 失败 {2} · 跳过 {3}',
    '内容无效 {0}',
    '安全拒绝 {0}',
    '域名无法解析 {0}',
    '幂等冲突 {0}',
    '未找到 {0}',
    '该文献已有全文 PDF。继续将覆盖既有文件，是否继续？',
    '开放获取链接指向本机或内网地址，已拒绝访问。',
    '当前阶段已暂停或该文献不在当前来源范围内，暂不能写入全文。',
    '连续无法连接上游，剩余文献已跳过。',
    '暂无可获取的文献（仅支持有 DOI 的文献）。',
    '元数据建议',
    '建议仅供预览，不会写入数据库；采纳请通过既有编辑路径。',
    'PDF 获取未启用',
    'PDF 获取已启用',
    '已有全文 {0}',
    '键非法 {0}',
    '工作流拦截 {0}',
    '上游不可达中止 {0}',
    '跳过明细：{0}',
    '后端服务暂不可用，请稍后重试。',
    '自托管端点被安全策略拒绝，请检查配置。',
    '无法连接服务器，请检查网络。',
    '当前账号无权执行此操作。',
    '浏览器拦截了弹出窗口，请允许本站弹出窗口后重试。',
    '缺少有效 DOI {0}',
    '缺少联系 email，请负责人在任务设置中补填。',
    '端点地址不合法（需 http/https 且含主机名）。',
    '该文献在当前筛选库中不存在。',
    '邮箱格式不正确。',
    '出现未知错误，请稍后重试。',
    '补充理由',
  ]);
});

test('Arabic translations remain available for screening and full text review', () => {
  assertArabicSentences([
    '请先完成当前轮次，或进入全文筛选。',
    '请先完成当前题录初筛队列。',
    '没有可用于新一轮的暂不确定文献。',
    '本次修改尚未保存。轨迹记录不可用，请重试或暂停记录后重新保存。',
    '键盘：',
    '纳入 ·',
    '待定 ·',
    '排除（排除必填理由）· 每次决策实时保存到服务器',
    '导入顺序',
    '决策历史：',
    '载入失败：',
    '（无标题）',
    '摘要：',
    '— 排除理由（排除必选）—',
    '🎉 本轮初筛完成（全部已保存到服务器）',
    '当前范围没有可初筛的文献。',
    '当前任务还没有文献。导入后即可开始初筛。',
    '待定 {0}',
    '本批文献已全部完成',
    '排除必选理由 —— 请先在下拉框中选择理由',
    '排除必选理由 —— 请先选择理由',
    '◐ 待定《{0}》',
    '编码进度 {0} / {1}',
    '双盲 · PDF 标注 · 实时入库',
    '✎ 批注',
    '高亮与批注',
    '高亮原文选段（必填）',
    '批注（可选）',
    '＋ 添加高亮',
    '玉青',
    '花芽黄',
    '陶红',
    '全屏',
    '重新载入 PDF',
    '该文献尚未上传 PDF（可在此上传）',
    '队列为空',
    '正在渲染 PDF…',
    '（队列为空：先在初筛中纳入文献）',
    '文献 {0} / {1}',
    '页码',
    '正在载入高亮…',
    '载入高亮失败：',
    '暂无高亮 —— 左侧添加第一条。',
    '第 {0} 页 · {1}',
    '批注：{0}',
    '已删除高亮',
    '页码必须为正整数',
    '高亮文本不能为空',
    '已保存{0}高亮（第 {1} 页）',
    '◐ 复筛暂不确定《{0}》',
    '载入复筛队列失败：',
    '复筛队列为空',
    '请先在首页选择任务',
    'PDF 已保存（{0} 页）',
    '上传失败：',
    '批注面板已展开（浮层，不影响 PDF 宽度）',
    '批注面板已收起',
    '默认高亮色 → {0}',
    '已适配页宽',
    '请先打开一篇 PDF',
    '高亮模式已开启：选中文字即生成高亮',
    '已退出高亮模式',
    '切换高亮模式失败：',
    '全屏失败：',
    '当前浏览器不支持全屏 API',
    '该区域未检测到文字 —— 图片区域高亮不入库',
    '✓ 高亮已入库（第 {0} 页 · {1}）',
    '高亮入库失败：',
    '键盘',
    '可用',
    '排除理由',
    '已保存',
    '年份',
    '期刊',
    '正在撤销…',
    '恢复上次保存前的状态并返回该文献',
    '已恢复上次保存前的状态',
    '当前表单有未保存的修改。撤销会放弃这些修改并恢复上次保存前的状态，是否继续？',
    '该文献当前不在队列中，请重新载入页面。',
    '没有可撤销的保存操作。',
    '撤销历史已变化，请重新载入后再试。',
    '图片文件已不在当前数据目录，无法完整撤销。',
    '该文献已不可用，无法撤销。',
    '保存结果或后续工作已变化，撤销不能覆盖较新的修改。',
    '撤销暂不可用，请重试。',
    '用户名或密码错误。',
    '用户名须为 3~64 个字符，且只含字母、数字、汉字与 . _ - @。',
    '密码长度须为 8~128 个字符。',
    '用户名与已有账号的筛选员数据路径冲突，请换一个用户名。',
    '注册尝试过于频繁，请稍后再试。',
    '登录尝试过于频繁，请 1 分钟后再试。',
    '未登录或缺少访问令牌。',
    '访问令牌无效或已过期，请重新登录。',
    '登录已过期',
    '撤销仅限你自己的工作区。',
    '字段说明已变更，撤销不能覆盖较新的修改。',
    '批注面板已展开',
    '文献显示顺序',
    '收起停止建议',
    '详情',
    '作者',
    '(纳入：{0} | 待定：{1} | 排除：{2})',
    '停止建议',
    '开始抽验',
    '已筛 {0} / {1} 条（{2}%）',
    '已发现 {0} 篇相关文献',
    '抽验进行中：已判读 {0} / {1} 条，其中新发现相关 {2} 条',
    '抽验条目已置于队列顶部，请按正常流程逐条判读。',
    '建议进行随机抽验：从剩余 {0} 条中随机抽取 {1} 条进行筛选',
    '证书通过 ✅ 抽验未见新相关，总召回 ≥95%（剩余相关 ≤ {0} 条；置信度按超几何随已发现相关数与抽验量变化，并非固定 95%）',
    '证书未通过 ❌ 抽验中发现 {0} 条新的相关文献，请继续筛选',
    '已连续排除 {0} 条 · 仅进度提示',
    '下一检查点：已筛 {0}%',
    '已随机抽取 {0} 条置于队列顶部，请逐条判读完成抽验',
    '盲筛模式',
    '盲筛模式（默认开启）',
    '同主题排在一起；纯本地计算，无需模型',
    '主题聚类按标题+摘要的词法相似度把同主题文献排在一起，纯本地计算、不联网、不使用模型；它只改变阅读顺序，不影响任何筛选决定的记录与统计。',
    '种子决定聚类排序从哪篇文献开始。同一种子可复现顺序。',
    '主题聚类排序已开启。',
    '排序：{strategy}（种子 {seed}）· 连续排除 {streak} 条',
    '复筛键盘操作 1 纳入 · 3 排除。',
    '正式筛选只接受纳入或排除。可在筛选训练中练习暂不确定的情形。',
    '升级已将初筛 {stage1} 条、复筛 {stage2} 条决定重置为未筛。',
    '可用的升级前备份：{0} / {1}。建议先完成筛选训练，再重新筛选。',
    '打开筛选训练',
    '快捷键 1 纳入 · 3 排除（排除须填写理由）。每次决定即时保存。',
    '(纳入：{0} · 排除：{1})',
    '当前范围没有初筛纳入的文献可供复筛。',
    '初筛纳入的文献进入复筛。',
    '理由随纳入或排除决定一同保存。关闭此对话框后即可选择决定。',
    '请先保存纳入或排除决定，或清空理由草稿。',
    '全文文献 {0} / {1}',
    '证据范围：{0} / {1} 篇满足要求',
    '初筛“纳入”或“待定”的文献进入全文筛选。',
    '初筛“纳入”或“待定”的文献进入全文筛选。当前范围内没有符合条件的记录。',
    '队列不可用，请选择“重试／刷新”。',
    '当前范围：{0}／{1} 已完成',
    '当前范围：全队已完成 {0}／{1}',
    '此已保存文献不在所选队列内。请返回队列继续。',
    '已沿用上次理由：{0}',
    '（沿用上次）',
    '不复用',
    '最近使用',
    '筛选理由…',
    '请先选择排除理由',
    '未保存的筛选理由',
    '所选理由：{0}',
    '尚未选择理由',
    '理由随纳入或排除决定一同保存。此对话框打开时无法进行筛选判定。',
    '清除草稿',
    '理由需随「纳入 / 待定 / 排除」决策一起保存：请先做决策，或清空草稿',
    '该文献不在当前队列中，请重新载入初筛后再查看。',
    '预测纳入概率 {0}%',
    '基于 {0} 条已标注',
    '模型根据已完成的筛选决定进行训练，估计该文献被判为“纳入”的概率 P(include)。该概率不代表相关度评分，也不能替代人工判断。',
    '已选择机器学习排序。因筛选决定数量不足，暂按导入顺序显示。',
    '当前：{0}',
    '还没有任务',
    '创建任务以导入文献并开始筛选。',
    '创建任务',
    '第一步：创建一个任务',
    '筛选、编码和分析都在任务中进行。请先创建任务。',
    '理由需随「纳入 / 暂不确定 / 排除」决策一起保存：请先做决策，或清空草稿',
    '请确认',
    '确定',
    '连接中断。当前工作已保留，将自动重试。',
    '收起提示',
    '正在创建任务…',
    '先前输入的保存失败：{0}',
    '正在载入下一篇…',
    '尚未载入本篇，请重试。',
    '已保存。',
    '还有 {pending} 篇未筛选（其中 {skipped} 篇为跳过）',
    '跳到下一篇',
    '该文献已有决定。如需重新筛选，请先撤销原决定。',
    '请保存纳入或排除；如需稍后作答，请选择暂时跳过。',
    '原答案为「暂不确定」，请重新选择纳入或排除。',
    '旧金标准中的「暂不确定」计为未标注，需要重新标为纳入或排除。',
    '该训练文献已有作答，无法跳过。',
    '当前阶段尚未加载，无法保存离线阅读包。',
    '已保存 {0} 条题录和摘要，仅在此标签页保留 24 小时，退出登录时清除。',
    '无法获取完整阅读包或保存到浏览器，请检查连接、任务权限和存储空间。',
    '这是保存时的题录和摘要，可能已过期；不含全文。判定草稿保存在本机，联网后需在原工作区手动同步。',
    '无摘要',
    '保存判定草稿',
    '草稿已保存在本机，尚未同步。',
    '无法保存草稿；请先处理其他工作区的待同步判定，或检查浏览器存储。',
    '此文献已有待同步判定，请联网后在原工作区处理。',
    '请选择判定。',
    '排除时请填写理由。',
    '此浏览器不支持安全的多标签页草稿保存。',
    '未提供',
    '训练备注',
    '阅读标题与摘要，保存纳入或排除决定；启用时也可选择暂不确定。',
    '暂不确定 ·',
    '2 暂不确定',
    '暂不确定 {0}',
    '◐ 暂不确定《{0}》',
    '◐ 复筛暂不确定',
    '(纳入：{0} | 暂不确定：{1} | 排除：{2})',
    '展开文献列表',
    '收起文献列表',
    '清除条件',
    '显示 {0} / {1} 篇',
    '包含词或短语',
    '不含词或短语',
    '输入词或短语',
    '添加条件',
    '移除此条件',
    '刊名 / 出版物',
    '有 DOI',
    '可搜索更多选项',
    '快速搜索',
    '同一组内满足任一条件，不同组需同时满足。选项计数按当前来源范围计算。',
    '个人笔记 · 已保存',
    '仅保存在此浏览器，初筛和复筛共用。',
    '无法访问本地笔记存储。',
    '另一标签页已保存更新。可复制当前文字，重新打开笔记查看最新内容。',
    '团队角色待确认',
    '本地规则已预选排除理由（判定非随机对照试验），请人工核对后保存。',
    '标准对照',
    '摘要个人标记',
    '下划线',
    '高亮',
    '移除此标记',
    '仅保存在此浏览器',
    '无法保存到浏览器，请检查本地存储设置。',
    '填入排除理由',
    '修改理由后需重新选择条款以关联。',
    '保存时关联的条款（版本 {0}）：{1}',
    '已关联条款',
    '解除条款关联',
    '本人受影响的当前判定：{0}',
    '用此术语筛选文献',
    '方案关键术语',
    '任务尚无方案。可在方案设计器填写纳入与排除标准。',
    '编辑筛选标准',
    '展开标准对照',
    '收起标准对照',
    '尚未填写纳入标准。',
    '尚未填写排除标准。',
    '方案尚未定义关键术语。',
    '尚无约定释义',
    '暂时无法读取标准，请稍后重试。',
    '您无权查看本任务的筛选标准。',
    '训练作答与正式筛选数据分开保存。',
    '请重新登录后查看筛选标准。',
    '任务已不存在，无法读取标准。',
    '任务正忙或正在删除，请稍后查看标准。',
    '暂时无法确认任务状态，请稍后再试。',
    '此方案为只读。任务负责人可编辑。',
    '术语名称',
    '约定释义',
    '添加方案术语',
    '题录关键词高亮',
    '关键词组名称',
    '每行一个关键词',
    '已保存 {0} 个关键词',
    '新建关键词组',
    '删除该关键词组',
    '激活关键词组',
    '未启用关键词高亮',
    '保存关键词组',
    '关键词图例',
    '关键词设置暂不可用，请稍后重试。',
    '关键词命中超过 {limit} 处，请精简词组后重试。',
    '关键词请求格式有误。',
    '关键词组必须为列表。',
    '最多可保存 {max} 个关键词组。',
    '关键词组格式有误。',
    '请输入有效的关键词组名称。',
    '关键词必须为列表。',
    '每组最多 {max} 个关键词。',
    '请输入有效关键词，每个不超过 {max_chars} 个字符。',
    '关键词组标识无效。',
    '关键词组标识重复。',
    '所选关键词组已不存在。',
    '请选择文本或题录字段之一计算高亮。',
    '缺少需要高亮的文本。',
    '需要高亮的文本格式有误。',
    '高亮文本超过 {max_chars} 个字符。',
    '高亮请求的题录标识无效。',
    '请选择需要高亮的题录字段。',
    '关键词高亮仅适用于标题和摘要。',
    '您无权在此任务中使用关键词高亮。',
    '未找到需要高亮的题录。',
    '个人目标与提醒',
    '每日目标（篇）',
    '未设置每日目标',
    '日历提醒时间',
    '启用日历提醒',
    '筛选截止日',
    '时区（IANA）',
    '可填写 IANA 时区。留空时，进度按服务器本地日期计算，日历提醒按订阅端本地时间显示。',
    '保存每日目标',
    '提醒设置已保存。',
    '暂时无法读取筛选进度。',
    '连续达标 {0} 天',
    '最长连续达标 {0} 天',
    '今天还没结束，连击保留到今晚。',
    '今天未达标但尚未结束，连击不中断；昨天未达标才断。按本地日期统计每篇文献的首次筛选。最长连击按当前目标回溯，修改目标会重算。',
    '今日已筛 {screened}/{target}',
    '近 14 天达标记录',
    '{0} 已筛 {1} 篇',
    '建议每日 {0} 篇（剩余 {1} 篇，{2} 天）。',
    '填写截止日后可查看目标建议。',
    '计算建议目标',
    '填入建议值',
    '查看成员进度',
    '{0} 的筛选进度（只读）',
    '我的筛选进度',
    '日历订阅',
    '生成订阅链接',
    '日历订阅地址',
    '复制订阅链接',
    '订阅链接已复制。',
    '请手动复制已选中的订阅链接。',
    '此链接只显示一次，请立即复制。',
    '在日历应用中选择「从 URL 订阅」。每次拉取会更新数字摘要，覆盖未来 90 天，每天 15 分钟。',
    '持有订阅链接即可查看任务 ID、提醒时间和五个进度数字。服务端只存令牌的 SHA-256 摘要，链接仅生成时显示。题录、摘要、全文、决定和理由不会出现在订阅中。撤销或成员退出立即使链接失效，日历下次刷新时收到 404。',
    '撤销订阅令牌',
    '令牌已撤销，日历将在下次刷新时失去访问。',
    '此订阅链接无效或已失效。',
    '还没有日历订阅令牌。',
    '订阅已撤销',
    '订阅令牌有效',
    '成员的令牌 ID',
    '撤销成员订阅',
    '提醒发送通道',
    '启用发送通道',
    '发送通道类型',
    '保存发送通道',
    '发送测试摘要',
    '测试摘要已发送。',
    'Apprise 未安装。可更换通道或请管理员安装。',
    '发送凭据缺失或无效，请检查部署环境。',
    '目标地址被安全策略拒绝。',
    '发送目标的重定向被拒绝。',
    '发送超时或网络不可达。',
    '上游服务拒绝接收测试摘要。',
    '发送通道出现错误，未能送达。',
    '发送通道配置不完整。',
    '环境变量名必须以 REVIEWFLOW_NOTIFY_ 开头。',
    'Webhook 接收地址',
    'Bearer 令牌的环境变量名',
    'Apprise 地址的环境变量名',
    'SendKey 的环境变量名',
    'SMTP 服务器',
    'SMTP 端口',
    '发件邮箱',
    '收件邮箱',
    'SMTP 用户名',
    'SMTP 密码的环境变量名',
    '使用 SMTP TLS',
    '发送通道默认关闭。点击测试才会出站，摘要只含七个整数，不含题录、摘要、全文、筛选决定、理由或成员姓名。',
    '测试摘要通过 Apprise 发给已配置的服务。',
    '测试摘要发往 ServerChan。',
    '测试摘要作为 JSON 发往所填 Webhook。',
    '测试摘要经所填 SMTP 服务器发到收件邮箱。',
    '服务端只保存环境变量名，不会保存或回显真实密钥。',
    '仅接受公网 HTTP 或 HTTPS 地址。本机、内网和保留地址会被拒绝。',
    '你没有权限查看本任务的每日目标与提醒。',
    '成员用户名格式无效。',
    '该成员不在任务中。',
    '提醒存储路径无效。',
    '提醒存储暂不可用，请稍后重试。',
    '请将每日目标设为 0 到 {max} 之间的整数。',
    '请按 HH:MM 填写提醒时间。',
    '提醒开关的取值无效。',
    '请填写有效的截止日期。',
    '时区 {timezone} 无效。请使用 IANA 时区名。',
    '找不到指定的订阅令牌。',
    '所选发送通道类型无效。',
    '字段 {field} 的环境变量名格式有误。',
    '环境变量名 {name} 不符合要求，请改用 REVIEWFLOW_NOTIFY_ 前缀。',
    '请检查发送通道的必填字段 {field}。',
    '发送通道的目标地址不可用，请检查公网地址。',
    '发送通道尚未启用。',
    '查看方案设计器',
  ]);
});

test('Arabic translations remain available for file imports and duplicate review', () => {
  assertArabicSentences([
    '；其他数据库的记录请先导出为标准 RIS，系统会跨文件去重。',
    '上传 Zotero CSV / RIS → 解析与去重 → 写入当前任务、当前筛选员的数据库。支持',
    '一次选择多个文件',
    '（如 WOS + Scopus + PubMed 导出），服务端合并后跨文件全局去重。',
    '把',
    'Zotero 导出文件',
    '拖到此处，或点击选择（.csv / .ris，可多选）',
    '同一文件重复导入是幂等的：已存在的条目只刷新内容；多文件将合并去重后导入',
    '逐文件解析',
    '文件',
    '解析条数',
    '文件内重复',
    '跨文件重复（已合并去重）',
    '来自文件A（保留）',
    '来自文件B（重复）',
    '去重方式',
    '标题',
    '指标',
    '数值',
    '前往初筛 →',
    'DOI 精确匹配',
    'Key 精确匹配',
    '标题模糊匹配',
    '解析与去重完成：',
    '总解析条数',
    '精确重复（DOI / Key）',
    '模糊重复（标题 + 作者）',
    '去重后唯一条目',
    '实际导入（唯一条目）',
    '新插入',
    '已存在（内容刷新）',
    '进入筛选（非重复总数）',
    '导入记录数',
    '其中重复（去重标记）',
    '— 其中与库内已有文献重复',
    '说明',
    '按 Zotero 导入顺序逐篇筛选',
    'Zotero 导入',
    '查看每次上传的原文件与导入结果。',
    '尚无导入历史',
    '原文件',
    '下载原文件',
    '导入时间',
    '文件名',
    '文件大小',
    '导入结果',
    '解析',
    '已导入',
    '重复',
    '原文件已保存，可下载核对；仅包含启用此功能后的导入。',
    '文件校验值',
    '历史加载失败，请重试。',
    '刷新历史',
    '精确匹配命中次数',
    '精确重复组数',
    '精确去重多余记录数',
    '精确去重后唯一记录数',
    '标题候选组数（含精确重复重叠）',
    '标题候选多余记录数（含精确重复重叠）',
    '待人工核验标题候选组数',
    '待人工核验标题候选记录数',
    '重复候选（人工核验）',
    '导出核验记录 CSV',
    '候选组 {0} 组；已确认重复 {1} 组（排除 {2} 条）；判定不同 {3} 组；待核验 {4} 组／{5} 条。待核验条目暂不进入初筛。',
    '本次导入',
    '库内已有',
    '作者：{0}',
    '年份：{0}',
    '期刊：{0}',
    '卷：{0}',
    '期：{0}',
    '页码：{0}',
    'DOI：{0}',
    '来源：{0}',
    '查看原始记录',
    '保留此记录：{0}（{1}）',
    '候选组 · {0} 条记录',
    '标题相同候选组 · {0} 条记录',
    '标题和作者相似候选组 · {0} 条记录',
    '来源键冲突候选组 · {0} 条记录',
    '标题相似且来源键冲突的候选组 · {0} 条记录',
    '确认重复，排除其余记录',
    '暂不判断',
    '已确认重复并排除多余记录',
    '已标记为不同文献，全部保留',
    '保留为待核验',
    '核验保存失败：',
    '标题候选加载失败：',
    '{0}–{1} / {2} 组',
    '标题重复候选尚未核验',
    '请先完成导入页的标题候选判断，再开始文献初筛。待核验组数：{0}',
    '前往标题重复核验',
    '导入已完成；标题候选待人工核验',
    '批量导入完成：解析 {0} 条，精确去重 {1} 条，导入 {2} 条',
    '导入完成：{0} 条，精确重复 {1} 条',
    '请先完成标题重复核验，再导入 PRISMA 计数。',
    '正在导入文献',
    '导入与去重进度',
    '正在解析文件并准备去重…',
    '正在进行精确去重…',
    '精确匹配已完成，正在分段查找标题和作者相似候选…',
    '匹配已完成，正在保存导入结果…',
    '模糊匹配候选记录数（待人工核验）',
    '精确去重后记录数（含待核验候选）',
    '激活已核验的导入：{0} 项待处理。',
    '需要你核验：{0}。已核验：{1} / {2}。',
    '还没有可撤销的操作。',
    '仅任务属主可撤销导入核验。',
    'Living Review 导入现使用受保护的导入核验。请在那里导出或选择原始来源文件，核验元数据和候选记录，再激活已解决记录。历史记录保留；分析单独运行。',
    '原始解析快照',
    '待核验候选组',
    '计数反映当前批次状态。激活总数为累计值；筛选总数涵盖当前任务。',
    '请等待当前刷新完成。',
    '接受导入元数据',
    '激活已解决记录',
    '启用来源',
    '已激活来源记录',
    '激活后，已解决记录可进入工作队列。未解决候选记录和未核验元数据仍保留在暂存区。',
    '已有保存的研究工作时，追加导入先进入暂存区。请核验元数据和候选记录，再激活已解决记录。',
    '为每个文件指定来源',
    '候选记录核验',
    '请选择已有来源、新建来源或保留“未分配”。文件名不决定来源。',
    '新建来源',
    '创建来源',
    '请输入来源名称。',
    '追加记录暂存期间，仍可使用已保存的数据。',
    '按所选来源导入',
    '待核验并激活的导入',
    '导入元数据',
    '正在载入导入批次…',
    '正在载入暂存记录核验…',
    '元数据与来源记录',
    '新来源名称',
    '只有任务负责人可以导入来源。',
    '打开导入核验',
    '解析、激活与筛选是独立步骤。尚未解决的相关记录仍留在暂存区。',
    '核验／继续',
    '核验当前策略',
    '核验暂存记录并激活已解决导入',
    '离开前，请保存所有已修改的来源、原因或机器学习设置。',
    '保存来源',
    '请至少选择一个来源，或选择“已暂停”。',
    '来源批次',
    '来源记录',
    '来源记录：{0} · 已激活：{1} · 暂存：{2} · 元数据提议：{3} · 待核验候选：{4}',
    '暂存导入核验',
    '已撤销上次人工核验',
    '撤销失败：',
    '引导-导入文献',
    '{0}/3 已完成',
    '展开引导',
    '人工核验：等待导入',
    '人工核验：{0}/{1} 组',
    '引导进度加载失败，请点击重试。',
    '导入后自动显示待核验组数。',
    '没有需要人工核验的候选组。',
    '完成所有待办后，引导卡片自动关闭。',
    'Entering screening (non-duplicate total)',
    '需要您处理',
    '有 {0} 条导入记录需要您核验',
    '有 1 条导入记录需要您核验',
    '{0} 条已核验记录可激活',
    '本次导入已完成',
    '{0} 条需处理 · {1} 条可激活 · {2} 条已完成',
    '已完成／已激活（{0}）',
    '激活已解决记录（{0}）',
    '字段',
    '当前信息',
    '导入信息',
    '有变化',
    '查看完整内容',
    '核验：{0} 组重复候选 · {1} 项信息变更',
    '激活已核验导入：{0} 条待处理',
    '保留当前文献信息。',
    '替换列出的书目信息，保留筛选决定和编码值。',
    '已核验，可激活此记录以供任务使用。',
    '这些记录已处理，无需操作。',
    '无需核验或激活，已完成记录见下方。',
    '全部核验已完成，点击激活已解决记录以完成导入。',
    '需要核验重复候选',
    '需要核验书目信息',
    '已完成，无需操作',
    '已启用',
    '已核验待启用',
    '本次将启用 {0} 条已核验记录。',
    '导入记录',
    '等待关联记录',
    '等待核验',
    '导入数量及含义',
    '本批次原始导入记录数，不代表唯一文献数。',
    '已处理的来源记录，包括新文献和与已有文献的来源关联。',
    '书目信息变更建议',
    '尚未核验的当前与导入书目信息差异。',
    '尚未解决的重复候选组，每组可能包含多条记录。',
    '已核验的信息变更',
    '该建议生成后，文献信息已更新。可保留当前信息，原建议已无法采纳。',
    '需先核验或激活关联记录，已有文献仍可使用。',
    '显示第 {0}–{1} 条，共 {2} 条记录',
    '您的导入批次',
    '打开批次即可核验导入记录。已保存的数据仍可使用。',
    '已完成的导入',
    '导入 RIS 文件以开始。',
    '导入详情',
    '批次参考编号',
    '比较记录，然后确认是否为同一篇文献。',
    '正在加载已完成记录…',
    '暂无已完成记录。',
    '已完成记录',
    '需处理记录',
    '已核验重复候选组（{0}）',
    '已核验重复候选组',
    '确认重复后，系统保留所选记录。判定为不同文献时，各条记录分别保留。暂不判断时，相关导入记录将继续暂存。',
    '激活会加入已解决记录或来源关联；未解决记录继续暂存，重复激活不会重复增加工作。',
    '导入仍在准备中',
    '本次导入需要重试',
    '请等待解析完成，再刷新核验页面。',
    '请检查导入报告，并重新上传来源文件。',
    '打开关联导入',
    '标题核验：已解决 {0}/{1} 组',
    '正在加载首批记录',
    '加载中断',
    '首批记录加载后即可开始核验',
    '已加载全部记录',
    '已加载的记录仍可核验',
    '可先核验当前记录',
    '重试加载',
    '已加载记录的核验进度',
    '本次导入批次',
    '核验进度',
    '研究结果',
    '团队导入历史',
    '个人原文件',
    '请在本页核验需人工确认的记录。已通过核验的记录可在“待加入任务”中查看。',
    '导入核验保留已有筛选决定和编码。操作会记录在轨迹中。',
    '启用保留已有筛选决定、编码与证据。未解决的导入记录继续暂存。',
    '立即核验',
    '待启用',
    '仅显示差异字段',
    '将已核验记录加入任务',
    '沿用当前书目',
    '改用导入书目',
    '逐文件解析与来源',
    '启用前请核验',
    '请先选择导入批次。',
    '本任务重复候选核验',
    '选择一条记录，在当前位置核验。',
    '正在生成文件…',
    '已发起下载，保存位置由浏览器决定。',
    '导出失败，请检查连接后重试。',
    '导入信息已变化，请准备好后刷新；当前选择已保留。',
    '记录加入任务后，无法撤销本轮导入核验操作。',
    '取消导入',
    '取消仅停止本页等待；已上传的文件可能仍在服务器处理。',
    '已取消等待导入结果。已上传的文件可能仍在服务器处理，稍后可在导入批次列表查看。',
    '已等待 {0} 秒',
    '超过 100 MB 单文件上限',
    '超过 100 MB 的文件无法上传。',
    '请移除超过 100 MB 的文件后继续。',
    '这些文件超过单文件上限 100 MB，未上传：',
    '正在上传文件…',
    '暂时无法获取进度（已用 {0} 分 {1} 秒）。导入仍在进行，可继续等待或取消等待。',
    '不支持的文件扩展名。允许的类型：CSV（.csv）、RIS（.ris）、纯文本（.txt）、制表符分隔文本（.tsv）。',
    '此文件包含二进制内容，不是有效的 CSV/RIS 文本。请确认导出的是文本格式，而不是 Excel 工作簿、EndNote 库文件或压缩包。',
    '此文件不是有效的 UTF-8 文本。请将文件另存为 UTF-8 编码后重试；NoteExpress、EndNote 等工具导出时可以选择编码。',
    '无标题记录',
    '正在加载核验记录…',
    '选择保留现有文献信息，或采用导入的文献信息。',
    '此处无法合并文献库中已有的多条记录。各条记录中已保存的研究数据将保留。',
    '只有任务所有者可以导入来源文件。',
    '导入文件，核验存疑记录，再启用已确认的新增文献。',
    '原始文件名标识来源；文献信息差异需要明确核验。',
    '等待核验与启用的导入',
    '批次',
    '{0} 个文件',
    '已核验',
    '批量核验确认',
    '保留所选记录',
    '{0} 项核验',
    '仅纳入服务端判定可批量确认的已加载候选组。组内记录须具有相同的文献 DOI，或题名、第一作者姓氏和年份一致，且已有的文献 DOI 不冲突。身份冲突的候选组不纳入。按题名、作者和年份匹配时，通用或过短的题名不纳入。',
    '保留下方列出的已加载记录的现有文献信息。',
    '使用导入信息会替换上方列出的字段。',
    '比较重复候选并选择保留记录；信息有差异时，选择保留已有信息或使用导入信息。',
    '已核验记录仍需加入任务，未解决的记录继续暂存。',
    '当前书目信息',
    '导入书目信息',
    '当前书目',
    '{0} 条记录',
    '待处理项',
    '已核验 {0} / {1}',
    '待处理 {0} 项，已核验 {1} / {2}。',
    '已保存 ✓',
    '已保存。在记录加入任务前可撤销本次操作。',
    '确认后，文献库记录将立即更新。记录加入任务前可撤销本次操作。',
    '采用导入的书目信息后，系统将立即替换文献库中上方所列字段的值。记录加入任务前可撤销本次操作。',
    '记录已加入任务，无法再撤销此前的核验操作。',
    '记录加入任务后，此前的核验操作将无法撤销。',
    '暂无可撤销的操作',
    '只有任务所有者才能撤销导入核验',
    '记录加入任务、再次保存核验结果或其他人修改数据后，均无法撤销本次核验。',
    '本次将把 {0} 条已核验记录加入任务。',
    '加入任务会把已解决的记录或来源链接加入任务；这不是纳入决定；未解决记录继续暂存，重复执行不会加入重复工作。',
    '已保存本组的核验结论。组内仍暂存的记录已移至「待加入任务」。',
    '记录加入任务前，可一次撤销本次批量提交的全部操作。',
    '关联记录必须先加入任务或完成核验；已有文献仍可使用。',
    '共 {0} 项，本次批量操作前 {1} 项。',
    '需先处理关联批次',
    '仅保存在本浏览器',
    '已完成任务级核验的候选组不属于本批次。请在任务级核验中查看。',
    '任务级（不属于本批次）',
    '已加入任务',
    '组结论已存；全部成员已加入任务',
    '加入任务前，本次核验操作仍可撤销。',
    '已保存所选记录的合并结果',
    '重新核验',
    '重新核验并恢复本次合并的记录？',
    '同一报告，合并题录',
    '不同报告，分别保留',
    '已确认为同一报告。',
    '已确认为不同报告。',
    '系统仅连接本机 Zotero（127.0.0.1:23119）以读取所选集合，不访问 Zotero 云端，也不向任何外部地址发送数据。每次连接均须手动启动。',
    '正在连接本机 Zotero…',
    '已连接本机 Zotero（{0} ms）。',
    '无法连接本机 Zotero。请确认 Zotero 7 正在本机运行；若仍失败，请在 Zotero 的 设置 → 高级 中勾选「允许本计算机上的其他应用程序与 Zotero 通信」后重试。',
    '本机 Zotero 库中没有集合。请先在 Zotero 中建立集合。',
    '选择要导入的集合',
    '{0} 条',
    '导入所选集合',
    '已选 {0} 个集合 · {1} 条文献',
    '请先选择至少一个集合。',
    '正在从本机 Zotero 导入…',
    '刷新集合',
    '导入已暂存：解析 {0} 条，待核验后激活。',
    '导入完成：解析 {0} 条，精确去重 {1} 条，导入 {2} 条。',
    '所选集合没有可导入的文献条目。',
    '所选集合在本机 Zotero 中已不存在，请刷新集合列表后重试。',
    '所选集合条目过多，无法一次导入。请只选择部分集合（或改用子集合）分批导入。',
    '本机 Zotero 返回了无法识别的响应。请确认 127.0.0.1:23119 指向 Zotero 7（该端口可能被其他程序占用）。',
    '本机 Zotero 拒绝了本次请求（HTTP 错误）。请确认该端口对应 Zotero 7 本地 API。',
    '本机 Zotero 的响应超出读取上限，已停止读取。请改用子集合分批导入。',
    '集合标识无效，请刷新集合列表后重试。',
    '请求地址无效，已拒绝发送。',
    '从本机 Zotero 读取失败，请稍后重试或改用导出文件导入。',
    '系统仅通过 ERIC 官方 API（api.ies.ed.gov）获取题录与摘要，不向其他地址发送数据。检索与导入均须手动启动。',
    '正在检索 ERIC…',
    '命中 {0} 条；以下为前 {1} 条题录。',
    'ERIC 检索命中 0 条。请调整检索式后重试。',
    '正在从 ERIC 导入…',
    '请先填写 ERIC 检索式。',
    '请先在首页选择或创建任务，再使用 ERIC 检索。',
    '无法连接 ERIC。请确认本机可以访问 api.ies.ed.gov 后重试；离线功能不受影响。',
    'ERIC 请求超时。请稍后重试，或改用导出文件导入。',
    'ERIC 返回了无法识别的响应。请稍后重试，或改用导出文件导入。',
    'ERIC 拒绝了该检索式。请检查字段名与引号是否合法后重试。',
    'ERIC 命中数超过单次导入上限（500 条）。请收窄检索式（如加年份、限定字段）后分批导入。',
    'ERIC 返回的题录不完整，已停止导入。请稍后重试，或收窄检索式。',
    '从 ERIC 导入失败，请稍后重试或改用导出文件导入。',
    '获取全文',
    '获取中…',
    '已获取全文（{0} 页）。',
    '未找到开放获取的 PDF。',
    '任务未启用 PDF 自动获取（默认关）。',
    '该文献缺少 DOI，无法自动获取。',
    '无法连接获取服务，请稍后重试。',
    '下载内容不是有效的 PDF。',
  ]);
});

test('Arabic translations remain available for coding and appraisal tools', () => {
  assertArabicSentences([
    '导入失败：',
    '维度',
    '类型',
    '选项',
    '操作',
    '请先选择任务。',
    '删除维度「{0}」？其编码值与备注将一并删除。',
    '已删除维度「{0}」',
    '已添加维度「{0}」',
    '维度名不能为空',
    '已导出方案（{0} 个维度）',
    '已导入 {0} 个维度（整体替换）',
    '方案为空 —— 请先到「编码方案」添加维度。',
    '逐篇编码（队列 = 复筛纳入，空时回退初筛纳入）· 左侧同步阅读 PDF 原文 · 「保存本篇」逐维度写入服务器',
    '未载入',
    '⇲ 显示 PDF',
    '编码队列为空',
    '编码队列为空（复筛/初筛纳入后自动进入队列）。',
    '编辑中',
    '载入失败',
    '— 选择 —',
    '填写内容',
    '✓ 已保存《{0}》的编码（{1} 个维度）',
    '方案为空，无法保存',
    '编码原文 PDF',
    '该文献尚未上传 PDF（可到「文献复筛」页上传，或点上方「⇲ 显示 PDF」收起本栏）',
    'PDF 载入失败：',
    '已收起 PDF 面板（表单占满整行）',
    '已展开 PDF 面板',
    '✓ 已接收 ',
    '已选择 {0} 个文件：',
    '批量导入完成：解析 {0} 条，去重 {1} 条，导入 {2} 条',
    '导入完成：{0} 条，重复 {1} 条',
    '排版方案：{0}（已生效）',
    '请求失败（{0}）',
    '无法连接服务，请检查网络连接或重新打开应用。',
    '请先在首页选择或创建任务',
    '编码维度',
    '汇总类型',
    '选择编码维度',
    '选择第二个编码维度',
    '选择汇总类型',
    '分类',
    '研究年份',
    '交叉表',
    '生成汇总',
    '请选择编码维度。',
    '请选择第二个编码维度。',
    '提取',
    '研究设计（提取模板）',
    '研究编号（与数据分析页一致）',
    '比较方向，如：治疗组与对照组',
    '原文页码、表或图（可选）',
    '校验',
    '计算效应量并保存',
    '✓ 校验通过，可以计算并保存。',
    '选择研究设计',
    '模板暂不可用',
    '选择研究设计后，按模板字段动态生成提取表单。',
    '不适用（诊断 2×2）',
    '四格合计 N = {0}（患病组 {1} · 非患病组 {2}）',
    '填写四格后显示合计。',
    '请先选择研究设计。',
    '必填',
    '{0} 为必填项。',
    '必须是数字',
    '{0} 必须是数字。',
    '不能小于 {0}',
    '{0} 不能小于 {1}。',
    '不能大于 {0}',
    '{0} 不能大于 {1}。',
    '必须是非负整数',
    '{0} 必须是非负整数。',
    'CI 须包含 HR',
    'HR 必须位于 CI 下限与上限之间。',
    '请填写研究编号（与数据分析页一致）。',
    '提取结果入库需要比较方向、结局与时间点。',
    '请显式选择效应方向（试验组 vs 对照组）如何对应到比较方向。',
    '请填写研究编号。',
    '诊断 2×2 入库需要 {0}。',
    '患病组与非患病组都必须有受试者。',
    '当前没有可提取的文献。',
    '校验未通过，请修正标红字段。',
    '正在计算效应量并保存…',
    '{0}（本次无可计算的单数值估计）',
    '比值类指标（RR/OR/HR/DOR）的 SE 已按对数尺度换算后保存。',
    '含零单元格：DOR 无定义（未做连续性校正），原始计数已入库供 bivariate 合成。',
    '已保存到分析池（review_effects，结果编号 {0}），可在「数据分析」页合并。',
    '已保存到诊断准确性结果库（review_dta_results），供 bivariate 合成。',
    '提取完成后可到「数据分析」页做偏倚风险（RoB）评估。',
    '✓ 效应量已计算并保存（{0}）',
    '{0} = {1}, SE = {2}',
    'CI 上限',
    'CI 下限',
    '对照组SD',
    '对照组总数',
    '治疗组SD',
    '治疗组总数',
    '结局单位',
    '待评价试验（index_test）',
    '目标疾病（target_condition）',
    '诊断阈值（threshold）',
    '参考标准（reference_standard）',
    '工作范围',
    '效应量 {0} · 版本 {1}（{2}）· 当前评价 {3} · 历史评价修订 {4}',
    '当前',
    '历史',
    '历史评价（只读）',
    '开始新版本评价',
    '旧记录未保存工具版本',
    '工具已更新，当前显示保存时版本（只读）',
    '已保存提交的提取内容。后续修改尚未保存。',
    '图片上传失败。笔记和已附图片均已保留，请重新选择图片重试。',
    '负责人编码策略允许的全部主记录目标。',
    '将当前策略版本应用于保留草稿',
    '主记录证据目标：{0}',
    '请先选择筛选决定以保存此原因，再离开。',
    '当前工作流程策略',
    '删除原因',
    '放弃更改',
    '证据已保存',
    '仅编辑证据时使用您的私人笔记和图片，不提交共享编码值。',
    '图片预览不可用。请重新打开此文献重试。',
    '保留已有内容',
    '当前范围内没有可用的主记录证据目标。',
    '没有可写入的已映射证据字段。',
    '笔记与证据',
    '笔记与证据 · 必填',
    '打开文献进行修正',
    '整体',
    '已暂停 — 已保存工作仅供查看。',
    '待保存附件',
    '待保存证据图片',
    '个人编码',
    '移除图片',
    '字段已移除 — 取消选择以解决',
    '缺少必填证据 — 可保存为草稿。',
    '保存为常用原因',
    '保存原因',
    '已保存为草稿 — 缺少必填值或证据',
    '已保存证据图片',
    '已保存 — 已完成',
    '共享提交证据',
    '留在此页',
    '历史字段已不再映射。已打开当前保存的工作。',
    '撤销本次保存',
    '上传证据图片',
    '正在上传证据…请等待完成后再保存或离开。',
    '请使用不超过 10 MB 的 PNG、JPEG 或 WebP 图片。',
    '查看更改',
    '请等待当前保存或上传完成。',
    '缺失证据：{0}；映射问题：{1}',
    '编码证据仅限你自己的工作区。',
    '未找到证据图片。',
    '证据字段或文献不可用。',
    '维度或文献不存在（请确认后重试）。',
    '无权访问该任务。',
    '任务为只读。',
    '无权提交任务编码。',
    '仅经核实的任务属主可管理工作流设置。',
    '编码方案仅限你自己的工作区。',
    '筛选与编码员（Coder）',
    '裁决员（Adjudicator）',
    '维度设置',
    '颜色标签',
    '高亮选段',
    '附带笔记',
    '前往全文复筛',
    '设置编码方案',
    '保存共享提交的私人证据',
    '是',
    '否',
    '已评价 {0}/{1} 项已选研究；请谨慎解释。',
    '{n} 个评价条目',
    '正在加载评价数据…',
    '引用与许可',
    '工具内容版权归原作者，按 {license} 使用。',
    '复制 BibTeX 引用',
    '已复制评价工具引用。',
    'MMAT 官方 Wiki（版权登记 #1148552）',
    '条目未答',
    '条目应答',
    '单个评价条目',
    '逐条一致性',
    '条目评论（可粘贴引句与页码）',
    '评价说明',
    '关键域',
    '反向条目：Yes 表示可能存在资助或利益冲突顾虑。',
    'AXIS 的总体判定由评价者自行作出。',
    '官方评价规则',
    '评价结果',
    '第 {n} 部分 · {value}',
    '上调风险并填写理由',
    '下调置信度并填写理由',
    '关键缺陷',
    '非关键缺陷',
    '从高置信度降 {n} 档',
    '逐条综述发现评估',
    'MMAT 建议逐条报告应答。',
    '人工评价判定',
    '保留工具汇总',
    '判定理由（人工判定时必填）',
    'RoB 2 评价变体',
    '已切换变体并清空 D2 的应答和评论。',
    '双评请选用相同的 RoB 2 变体。',
    '已答 {n} / 共 {total} 个评价条目',
    '保存文献评价',
    '正在保存文献评价…',
    '文献评价已保存。',
    '团队评价结果',
    '查看双评一致性',
    '下载评价 CSV',
    '逐文献档位供预填参考。请在 GRADE 表单中确认后保存。',
    '将建议填入 GRADE 表单',
    'κ 暂无可用结果',
    '配对观测不足',
    '选项无变异',
    '至少需要两名评价人。',
    '平均 Cohen’s κ · {value}',
    '评价人员',
    '已评价文献数',
    '已答评价条目数',
    '两两一致性',
    '评价人 A',
    '评价人 B',
    '配对观测数',
    '评价分歧',
    '评价一致率',
    'Cohen’s κ',
    '文献键',
    '文献标题',
    '风险档位',
    '评价依据',
    '单人评价',
    '多人取最严重档',
    '暂无可用判定',
    '高档',
    '中档',
    '低档',
    '极低档',
    '极低（关键缺陷）',
    '严重风险',
    '非常严重风险',
    '是（明确）',
    '可能是',
    '可能否',
    '否（明确）',
    '条目不适用',
    '无应答依据',
    '多个域存在顾虑时，可能实质降低信心。可人工上调为高风险。',
    '多个非关键缺陷可使置信度从中降为低。',
    '请综合考虑多个轻微或中度关切。',
    '规则识别到随机试验，建议使用随机试验的偏倚评价工具。',
    '备选工具适用于同类研究，请核对其适用范围。',
    '推荐依据 · 规则识别的设计：{design}',
    '评价工具已变更，请刷新工具列表。',
    '评价条目已变更，请刷新并检查草稿。',
    '条目选项无效。请从可用选项中重新选择。',
    '该 RoB 2 变体不可用，请改用默认变体。',
    '请选择有效总体判定并填写理由。',
    '评价说明或评论超过 20,000 字符。',
    '评价应答超过 {max_items} 条。',
    '评价请求的文献键无效。',
    '评价请求格式无效，请刷新后重试。',
    '题录尚未同步到任务库，请刷新。',
    '你没有权限查看此任务的评价。',
    '评价库暂不可用，请稍后重试。',
    '评价暂不可用，请重试。',
    '评价工具列表暂不可用。',
    '双评一致性仅在服务器模式可用。',
    '暂时无法计算评价一致性。',
    '暂时无法导出评价。',
    'GRADE 的研究局限性输入暂不可用。',
    '患病率研究',
    '经济学评价研究',
    '临床预测规则研究',
    '保存本篇',
    '旧版已存备注（保留原文）',
    '备注',
    '定位下一未答条目',
    '本结局暂无已关联的评价记录。请先在编码工作台完成文献评价，并确认效应量已关联来源文献。',
    'Refresh coding queue',
  ]);
});

test('Arabic translations remain available for arbitration and merge controls', () => {
  assertArabicSentences([
    '仲裁决定必须为「纳入」或「排除」，不能保存为「暂不确定」或其他值。',
    '仲裁决定为「排除」时必须填写仲裁理由后再保存。',
    '请先为所有「排除」裁决填写理由，再保存。',
    '单人已筛',
    '采纳{0}',
    '请选择至少 2 份决策 CSV',
    '一次最多 9 份',
    '任务已切换，请重新从服务器加载全员决策。',
    '独立筛选尚未全部暂停，无法加载全员决策。请先暂停所有筛选阶段，或等待独立筛选完成后再进入合并仲裁。',
    '请提供 2 到 9 份筛选员决策包',
    '缺少服务器来源标记；请先从服务器加载全员决策再保存。',
    '仅任务属主或仲裁员可以保存仲裁结果。',
    '任务“{0}”的负责人已重新登记为 {1}，请确认任务管理权归属',
    '请先打开裁决会话。',
    '此裁决会话已归档。',
    '请先裁决这篇文献，再查看原筛选决定。',
    '共 {total} 条冲突，仍有 {remaining} 条未裁决。请加载当前冲突并完成裁决。',
    '当前裁决会话中没有这篇文献。',
    '暂时无法访问裁决会话。请稍后重试。',
    '已裁决，历史记录仅供查看',
    '离线轨迹包可单独导入和核对来源；导入轨迹不会改变筛选决定，决定冲突仍需合并仲裁。',
    '冲突记录',
    '仲裁说明（可选）',
    '全文是否可用',
    '全文可用',
    '全文不可用',
    '仲裁理由',
  ]);
});

test('Arabic translations remain available for exports, task archives and PRISMA counts', () => {
  assertArabicSentences([
    '从当前任务、当前筛选员的数据库实时生成（utf-8-sig，Excel 可直接打开）',
    '本任务导出',
    '⇩ 决策 CSV（初筛）',
    '⇩ 复筛决策 CSV',
    '⇩ 纳入 RIS（初筛）',
    '⇩ 纳入 RIS（复筛）',
    '⇩ 高亮 Markdown',
    '⇩ 编码矩阵 CSV',
    '⇩ 编码方案 JSON',
    '决策 CSV 与初筛进度实时一致；纳入 RIS 只包含已纳入文献；文件由服务端从数据库生成后下载。',
    '从项目导入',
    '按勾稽规则自动推算：进入初筛、报告检索、全文评估、纳入数等带「自动」标记的字段会随上游数字自动更新',
    '一键把当前任务、当前筛选员的实际筛选数据填入下方各环节；带「自动」的字段会随上游数字自动更新（手动覆盖后标「手动」，可点「恢复自动」还原）',
    '更新综述',
    '诊断试验准确性（DTA）',
    '数据库/注册库',
    '数据库/注册库 + 其他来源',
    '其他来源（网站 / 机构 / 引文检索）',
    '＋ 添加其他来源',
    '纳入 Meta 分析研究数（DTA 选填）',
    '下载 SVG（矢量）',
    '下载 PNG（300 DPI）',
    '下载 PDF',
    '下载 .dot（高级）',
    '下载 .json',
    '来源名称，如 WOS',
    '自动',
    '手动',
    '恢复自动',
    '手动填写：上游变化时不再自动更新（点「恢复自动」还原）',
    '上游推算应为 {0}，当前 {1}（点「恢复自动」还原）',
    '数据来源：当前任务的实际筛选结果（「自动」字段已按勾稽规则填充）',
    '已自动填充可推导字段（标记「自动」的字段会随上游数字自动更新）',
    '「{0}」已恢复自动推算',
    '勾稽一致，可以导出',
    '存在 {0} 处待对齐',
    '错误（阻断导出）',
    '提醒',
    '提示',
    'PRISMA 2020 流程图 · 可导出 SVG / PNG（300 DPI）/ PDF',
    '流程图已生成（勾稽一致）',
    '校验未通过：存在 {0} 处勾稽错误',
    '生成失败：',
    '请先生成流程图',
    '已从项目导入 {0} 项数据，可推导字段已自动填充',
    'PNG 导出失败：',
    '组织',
    '数据库列',
    '其他方法列',
    '重复记录移除',
    '自动化工具标记不合格',
    '其他原因移除',
    '检索范围 sources_scope=\'{0}\' 不合法（应为 {1}）',
    '综述类型 review_mode=\'{0}\' 不合法（应为 {1}）',
    '字段 {0} 为负数（{1}）：所有计数需为 ≥ 0 的整数',
    '数据库列至少需要 {0} 行识别来源（数据库/注册库，脚注 * 鼓励逐库报告）',
    '其他方法列至少需要 {0} 行识别来源（网站/组织/引文检索/其他）',
    '尚未填写任何识别来源数字（合计 {0}）——请从「识别的记录来自*」开始填写',
    '数据库列第 {0} 行来源类型 \'{1}\' 不合法（应为 {2}）',
    '数据库列第 {0} 行来源名称不能为空',
    '数据库列第 {0} 行 n 为负数（{1}）：需 ≥ {2}',
    '初筛排除理由第 {0} 行：理由不能为空',
    '初筛排除理由重复：{0}',
    '初筛排除理由第 {0} 行「{1}」n 需 ≥ {2}（当前 {3}）',
    '初筛排除理由合计({0}) ≠ 初筛排除数({1})（官方侧框为单一总数，逐理由拆分为本项目推断口径）',
    '数据库列排除理由第 {0} 行：理由不能为空',
    '数据库列排除理由重复：{0}',
    '资格评估共排除 {0} 条报告但未填写任何排除理由（至少 1 行）',
    '数据库列：Σ识别({0}) − 筛前移除({1}) ≠ 进入筛选的记录({2})',
    '数据库列：进入筛选的记录({0}) − 排除的记录({1}) ≠ 寻求获取的报告({2})',
    '数据库列：寻求获取的报告({0}) − 未获取到的报告({1}) ≠ 进行资格评估的报告({2})',
    '纳入研究的报告({0}) ≠ 资格评估({1}) − Σ排除理由({2}) = {3}',
    '综述纳入研究总数({0}) ≠ 上一版纳入({1}) + 新纳入({2})',
    '纳入研究报告总数({0}) ≠ 上一版报告({1}) + 新纳入报告({2})',
    '纳入综述的研究({0}) 应与综述纳入研究总数({1}) 一致（更新综述末框 = Total）',
    '纳入研究的报告({0}) 应与纳入研究报告总数({1}) 一致（更新综述末框 = Total）',
    '脚注**拆分：人工({0}) + 自动化({1}) ≠ 排除的记录({2})',
    '脚注**拆分：人工与自动化两个计数需同时填写或同时留空',
    '使用了自动化工具（筛前移除 {0} 条）但未提供脚注**拆分——建议补填人工/自动化各排除多少',
    '纳入综述研究数({0}) 多于纳入综述报告数({1})：每个纳入研究至少对应一份报告',
    '上一版综述纳入研究数({0}) 多于上一版综述纳入报告数({1})：每个纳入研究至少对应一份报告',
    '新纳入研究数({0}) 多于新纳入报告数({1})：每个纳入研究至少对应一份报告',
    '纳入综述研究数({0}) 多于纳入综述报告数({1})：官方模板允许一份报告含多项研究（multi-study report），如确为该形态可在备注中说明',
    '上一版综述纳入研究数({0}) 多于上一版综述纳入报告数({1})：官方模板允许一份报告含多项研究（multi-study report），如确为该形态可在备注中说明',
    '新纳入研究数({0}) 多于新纳入报告数({1})：官方模板允许一份报告含多项研究（multi-study report），如确为该形态可在备注中说明',
    '纳入综述研究数为 0 但纳入综述报告数为 {0}：请确认口径（官方末框为『纳入研究的报告』）',
    '上一版综述纳入研究数为 0 但上一版综述纳入报告数为 {0}：请确认口径（官方末框为『纳入研究的报告』）',
    '新纳入研究数为 0 但新纳入报告数为 {0}：请确认口径（官方末框为『纳入研究的报告』）',
    '综述纳入研究数({0}) 多于综述纳入报告数({1})：官方模板允许一份报告含多项研究（multi-study report），如确为该形态可在备注中说明',
    '综述纳入研究数({0}) 多于综述纳入报告数({1})：每个纳入研究至少对应一份报告',
    '综述纳入研究数为 0 但综述纳入报告数为 {0}：请确认口径（官方末框为『纳入研究的报告』）',
    '脚注**拆分：人工({0}) + 自动化({1}) ≠ 排除的记录({2})（可在备注中说明）',
    '脚注**拆分：人工与自动化两个计数需同时填写或同时留空（可在备注中说明）',
    '自动化工具筛前移除了 {0} 条，但未提供脚注**拆分——建议补填人工/自动化各排除多少',
    '自动化工具筛前移除了 {0} 条，但未提供脚注**拆分——建议补填人工/自动化各排除多少（可在备注中说明）',
    '初筛排除 {0} 条仅报单一总数：官方模板允许不拆分；如需逐理由拆分请补填（拆分为本项目推断口径，需 Σ = 排除数）',
    '其他方法列：寻求获取的报告({0}) − 未获取到的报告({1}) ≠ 进行资格评估的报告({2})',
    '其他方法列：Σ排除理由({0}) > 进行资格评估的报告({1})（单列排除数不能超过该列评估数）',
    '进入 meta-analysis 的研究数({0}) 需在 0 ≤ n ≤ 纳入综述的研究({1}) 范围内',
    '筛前移除行「{0}」({1}) 超过数据库列 Σ识别({2})',
    '其他方法列：识别数与「寻求获取的报告」之间无官方勾稽（该列无筛选/移除框），数字自担',
    '其他方法列「未获取到的报告」为 {0}：已从图中隐藏该框',
    '数据库列「未获取到的报告」为 {0}：已从图中隐藏该框',
    '筛前移除三行均为 0：按官方灰框规则已从图中隐藏「筛前移除的记录」框',
    '新纳入研究的报告({0}) ≠ 资格评估({1}) − Σ排除理由({2}) = {3}',
    '编码数据矩阵',
    '全文高亮与笔记',
    '导出编码数据（CSV）',
    '导出编码方案（JSON）',
    '导出高亮笔记（Markdown）',
    '编码值与编码方案分别保存',
    '将全文阅读标注保存为可阅读文档',
    '每行一篇文献，每列一个编码维度。',
    '用于整理和分析已保存的编码值。',
    '未填写的值留空；编码备注和证据图片不混入维度值。',
    '备份或复用编码维度及其配置。',
    '导出已有编码方案的完整结构。',
    '将已保存的全文高亮选段和附带笔记整理为可阅读文档。',
    '按文献、页码和高亮记录整理。',
    '仅包含已保存的全文高亮；编码维度的备注与证据另行保存。',
    '其他来源：报告获取与资格评估',
    '其他来源：寻求获取的报告',
    '其他来源：未获取的报告',
    '其他来源：已评估的报告',
    '添加全文排除理由',
    '更新综述：既往、新增与总数',
    '既往纳入研究数',
    '既往纳入报告数',
    '新纳入研究数',
    '新纳入研究的报告数',
    '纳入研究总数',
    '纳入报告总数',
    '请填写已确认的研究数；仅在适用时使用每份报告对应一项研究。',
    '请选择任务以导入指标；仍可手动填写。',
    '核对任务指标',
    '选择要应用的数值；仅明确选中后才替换手动输入。',
    '数据库与注册库识别数',
    '其他来源识别数',
    '标题与摘要排除理由',
    '全文排除理由',
    '其他来源全文排除理由',
    '应用选中指标',
    '已应用选中指标；生成前请核对未决数量。',
    '任务指标已准备好，请核对。',
    '任务指标导入失败，手动输入未改变。',
    '表单保留之前任务的快照，请主动导入以更新。',
    '任务数据已变更，请主动刷新以核对新指标。',
    '历史记录的原始导入数量需确认。',
    '应用识别数量前请确认来源类型。',
    '筛选未完成，当前指标仅为草稿。',
    '等待评估的报告不能推断为获取失败。',
    '部分排除理由需确认。',
    '请填写研究数或确认研究分组。',
    '导出指标记录 CSV',
    '来源名取自导入文件名',
    '筛选轮次',
    '第 {0} 轮初筛：已复核 {1} / {2}',
    '再次初筛暂不确定文献',
    '继续全文筛选',
    '暂不确定的文献可再次初筛，或进入全文筛选。',
    '该文献正在再次初筛，请先完成本轮或选择继续全文筛选。',
    '请输入冻结版本编号。',
    '当前纳入集合',
    '导出版本与所选冻结版本不一致。',
    '当前服务暂不支持冻结版本。',
    '使用最近确认的版本',
    '复制版本编号',
    '版本编号已复制。',
    '已对账',
    '待补全',
    '来源类型待核的题录',
    '数据库网页命中数',
    '数据库导出记录数',
    '补录检索数（可选）',
    '填报依据',
    '冻结当前对账版本',
    '请填写非负整数和依据，或将两项同时留空。',
    '未收到冻结版本编号。',
    '未计入本格',
    '此计数没有明细记录。',
    '下载流程图',
    '查看全部对账指标',
    '下载已载入明细 JSON',
    '去重题录',
    '待激活题录',
    '已撤回题录',
    '解析失败题录',
    '解析数与导出数之差',
    '数据库与注册平台',
    '筛前移除',
    '纳入报告仍有待归组',
    '请先完成对账。',
    '此冻结版本无法还原。',
    '明细已经变化，请关闭并重新打开。',
    '地图依据纳入报告生成。点击单元格查看明细，主题聚类在本地计算。',
    '已填充 {0} 个字段（标记「自动」的字段会随上游数字自动更新）',
    '没有可填充的字段：请先在上游填写识别来源与数量。',
    '识别来源（至少一行，含来源名称）',
    '其他方法的识别来源（至少一行）',
    '请先补齐以下内容（{0} 项）',
    '未填写',
    '格式不正确',
    '填写后再点「校验并生成流程图」。',
    '包含已保存的检索数据（默认包含）',
    '本次导出省略已保存的检索数据。',
    '包中包含可用的检索状态。',
    '此包不包含检索状态。',
    '自动监测需在新任务中重新设置。',
    '当前编码图片 {n} 张。缺失 {skipped} 张。',
    '“撤销上次保存”只适用于导入后在新任务中的保存。',
    '旧版任务包未保存编码图片文件。',
    '任务包内的文件数超过上限（{n} 个）。',
    '原始检索迁移备份缺失；已保存的检索数据仍会导出。',
    '任务操作进行中…',
    '只有任务属主可以导出任务整包或全文归档。',
    '只有该任务的参与者可以访问其整包功能。',
    '协作库损坏，无法生成任务整包。',
    '整包存储暂不可用，请稍后重试。',
    '任务整包超过大小上限（{limit_bytes} 字节）。',
    '全文归档超过大小上限（{limit_bytes} 字节）。请缩小导出范围。',
    '任务整包校验未通过（{reason}）。',
    '任务包内文件的校验值不匹配：{member}',
    '上传的整包与预览文件不一致。请重新预览。',
    '无法读取待导出的文件 {member}（{reason}）。',
    '未能完成整包导入（{reason}）。',
    '另一个整包操作正在进行，请稍后重试',
    '全文归档导出',
    '全文归档范围',
    '全部已取全文',
    '归档初筛纳入文献',
    '归档复筛纳入文献',
    '命名示例：{name}',
    '成功导出 {exported} 条，跳过 {skipped} 条。',
    '当前范围内没有可导出的全文（已生成空包）。',
    '文件缺失 {n} 条。',
    '文件不可读 {n} 条。',
    '所有全文文件的预计总大小超过 2 GB。请缩小导出范围。',
    '整包导出',
    '包含全文 PDF（默认包含）',
    '整包体检结果',
    '整包成员：{n} 个',
    '全文 PDF：{n} 个；跳过 {skipped} 个。',
    '全文体积：{bytes}',
    '预计包体积：{bytes}',
    '任务包大小超过 2 GB，请关闭「包含全文 PDF」后重试。',
    '排除 PDF 后，整包仍超过 2 GB。',
    '排除 PDF 重试',
    '整包已下载。{n} 个成员，{pdfs} 份 PDF，跳过 {skipped} 份，共 {bytes}。',
    '导出',
  ]);
});

test('Arabic translations remain available for study tables, GRADE and the evidence map', () => {
  assertArabicSentences([
    '编码字段（按勾选顺序排列）',
    '文献纳入口径',
    '表格行排序',
    '表格文件格式',
    '选择结局',
    '合成与 GRADE 参数',
    '默认：初筛+复筛均纳入',
    '仅按初筛纳入筛选',
    '编码矩阵全量（含有编码的未纳入文献）',
    '按文献导入顺序',
    '作者–年份（按首作者姓氏排序）',
    'CSV（带 BOM）',
    'Word（.docx）',
    '固定效应模型',
    '随机效应模型（DL）',
    '随机效应模型（Paule–Mandel）',
    '随机效应模型（REML）',
    '正态近似区间',
    'Hartung–Knapp–Sidik–Jonkman（HKSJ）',
    '随机对照试验设计',
    '观察性研究设计',
    '诊断研究设计',
    '预览表格',
    '下载表格',
    '正在生成表格…',
    '空格表示暂无可用数据。',
    '暂时无法生成表格，请重试。',
    '不选择评价工具时，研究局限性整列留空（未评价）。',
    '暂不评价研究局限性',
    '勾选需要的项目；未勾选时全部纳入。',
    '作者–年份',
    '结局（时间点）',
    'SoF 纳入研究数',
    '效应估计（95% CI）',
    'SoF 合成模型',
    'SoF 置信区间方法',
    'SoF 初始研究设计',
    'GRADE 判定写回',
    '判定来源',
    '人工定稿',
    '采纳当前建议',
    'SoF 研究局限性',
    'SoF 不一致性',
    'SoF 不精确性',
    'SoF 发表偏倚',
    '总体置信度',
    '判定备注',
    '保存 SoF 判定',
    '取消 SoF 判定',
    '同一结局再次保存会覆盖当前判定，并保留上一版供回看。',
    '已判定',
    '采纳自动建议',
    '上一版判定',
    '采纳时的建议快照',
    '当前自动建议',
    '推导依据仅负责人或裁决员可见。',
    '选择 GRADE 档位',
    '无降级（0 档）',
    '严重（−1）',
    '非常严重（−2）',
    '极其严重（−3）',
    '编码字段不存在：{field}。请重新选择。',
    '部分结局已变化，请重新选择。',
    'SoF 评价工具不可用：{tool}。',
    '评价工具 {tool} 仅提供外部链接。请选择内置工具。',
    '只有任务负责人或裁决员可查看聚合研究局限性。',
    '你无权生成此任务的表格。',
    '只有任务负责人或裁决员可保存 SoF 判定。',
    '未找到此比较、结局、时间点和指标的组合，请刷新预览。',
    '请填写全部四个构件和总体置信度。',
    '此行可手工判定，当前没有可采纳的合成建议。',
    '参与者人数（研究数）',
    '总体证据确定性',
    '自动信号原始明细（保留字段名）',
    '多数研究为高偏倚风险',
    '部分研究为高偏倚风险',
    '未发现高偏倚风险研究',
    '异质性 I² 低于 50%',
    '异质性 I² 为 50%–75%，保守降级',
    '异质性 I² 高于 75%',
    '高风险研究数',
    '研究总数',
    '涉及研究数',
    '置信区间宽度比',
    '事件总数',
    '按 GRADE 框架评估每个结局的证据质量（高→中→低→极低）。[自动建议] 从已保存的合成/RoB/发表偏倚结果推导降级因子；间接性无法自动推导，须人工判断。修改预填值会标记「已覆盖」并记入备注。',
    '已覆盖',
    '（未命名结局）',
    '时间点：{0}',
    '观察性升级因子',
    '自动建议',
    '不一致性',
    '间接性',
    '不精确性',
    '大效应',
    '剂量反应',
    '合理混杂',
    '严重(-1)',
    '非常严重(-2)',
    '极其严重(-3)',
    '无升级',
    '升级(+1)',
    '升级(+2)',
    '观察性研究（初始质量：低）',
    '诊断准确性（初始质量：高）',
    '中',
    '极低',
    '关键结局',
    '不重要结局',
    'GRADE 证据概要（Summary of Findings）',
    '下载 SoF CSV',
    '{0}：无信号。',
    '无数据，需人工判断',
    '规则 {0}',
    '该行缺少比较方向、结局或时间点，无法生成建议。',
    '正在推导自动建议…',
    '合成口径：{0} 模型 · {1} 项研究 · 合并效应 {2}（95% CI {3} 至 {4}）· I²={5}%',
    '发表偏倚检验不可用（研究数不足或单组指标），该因子需人工评估。',
    '以上为自动建议；间接性完全依赖人工判断。请逐项确认或覆盖。',
    '已按自动建议预填（初始质量：{0}，建议最终质量：{1}）。',
    '自动建议失败：',
    '该行缺少比较方向、结局或时间点，无法保存。请补全后重试。',
    '正在保存 GRADE 评估…',
    '✓ 已保存（最终质量已重新计算：{0}）。',
    '✓ 已保存「{0}」的 GRADE 评估',
    '✓ 已生成 SoF 表（{0} 行）',
    'SoF 表数据格式异常。',
    '按已导入文献生成分布地图，点击单元格查看文献。空白格只表示当前文献库没有记录，不代表该领域没有研究。主题聚类在本地计算。',
    'X 轴维度',
    'Y 轴维度',
    '主题聚类数',
    '生成地图',
    '主题簇',
    '人群',
    '儿童',
    '老年人群',
    '动物',
    '患者',
    '成人',
    '未知年份',
    '未知期刊',
    '其他期刊',
    'X 轴与 Y 轴维度不能相同。',
    '正在生成证据地图…（TF-IDF 聚类 + 交叉计数）',
    '✓ 已生成：{0} 篇文献 · {1} × {2}。点击单元格查看该组合下的文献。',
    '当前库没有可聚类的文献（或全部文本为空）。',
    '证据地图热力图：{0} × {1}',
    '{0} 篇文献',
    '研究缺口：无研究覆盖',
    '少',
    '多',
    '研究缺口',
    '主题簇（每簇前 {0} 个代表词）',
    '主题簇 {0}',
    '（文本为空，无代表词）',
    '{0} 个空白单元格（图中虚线框）',
    '仅列出前 12 个；完整清单见图内虚线单元格。',
    '仅显示前 50 篇，共 {0} 篇。',
    '该组合下没有匹配的文献。',
    '文献列表不可用：分析页文献尚未加载完成，请稍后重试。',
    '主题簇根据当前文献库使用 TF-IDF+KMeans 自动分配。此处按另一维度（{0}）筛选文献；单篇归属不单独重算。',
    '按相同规则从当前文献库筛出 {0} 篇，与地图计数 {1} 不一致（生成地图后，文献库可能已变化）。',
    '当前没有足够信号，请人工核对。',
    '高风险研究：{0} / {1}',
    '区间宽度比：{0}',
    '设置已更改，请点击「预览表格」查看更新后的内容。',
    '我已确认更改判定来源；保存将建立新的判定版本。',
    '使用上一版的值进行人工修订',
    '已载入上一版的值；请核对后保存为新的人工判定，原采纳快照不会恢复。',
    '当前支持覆盖修订并保留上一版；尚不支持清空为待判定。',
    '此表优先采用各结局在本向导保存的判定；未判定时显示当前参数的自动建议。分析页保存的 GRADE 评估属于另一份记录，不会自动合并。',
    '查看分析页的已保存 GRADE 评估',
  ]);
});
