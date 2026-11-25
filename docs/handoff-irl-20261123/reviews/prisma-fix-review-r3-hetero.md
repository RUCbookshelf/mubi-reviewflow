# 异构终审（R3-HETERO）— `fix/irl-prisma-wizard-user-reported` @ `33e92b8`

VERDICT: PASS-with-notes

- 复审者与作者非同一模型（本报告为 g-flash 异构终审；前两轮复审与作者均为 oc-ds）。
- 被审对象：`0bc59c3`（A）→ `616284e`（B）→ `14515ee`（理由分流）→ `33e92b8`（测试收尾），基线 `3083689`。
- 只读副本 `D:/rf-irl-revfix3`（detached @`33e92b8`，收尾时 `git status --porcelain` 为空）；基线对照 `D:/rf-irl-base`（detached @`3083689`，同样干净）。全程未改任何仓库文件、未提交、未 push。
- 结论：两处缺陷修复**真实、最小且自洽**；中文界面与基线逐字一致；测试判别力经 4 个新变异检验后只发现 1 处测试缺口（导出物无钉），无产品缺陷。以下 9 项逐项给结论，全部标注「已实测」或「只读代码未实测」。

---

## 1. 缺陷 A 修法 — 通过（已实测）

- `prMissingItems()`（`custom_frontend/index.html:8352-8375`）末尾 `return items.filter(item => item.empty || item.invalid);`（:8374）。逐项核对 `empty`/`invalid` 赋值来源：
  - 必填字段循环（:8355-8360）：`empty: raw === ''`，`invalid: raw !== '' && !input.checkValidity()`——已填且合法 → 双 false → 被过滤；空 → `empty`；填了但非法 → `invalid`。三种模式由 `PR_REQUIRED`（:8351）给出：`new/dta: ['prIncluded']`，`updated: ['prPreviousStudies','prPreviousReports','prNewStudies']`；DTA 选填 `prMetaN` **不在**清单，浏览器用例「DTA：必填已填且 Meta 留空应放行」亲跑 PASS。
  - 识别来源两处（:8363-8370）本来只在条件不满足时 `push({empty:true, invalid:false})`，过滤后保留，行为与基线一致。
- `prMissingItems` 全仓库唯一调用方是生成入口；两行逐字未变（实测 grep）：
  `index.html:8558: const missing = prMissingItems();` / `:8559: if (missing.length) { prShowMissing(missing); return; }`
  且被静态 `test_generate_guard_source_lines_unchanged` 与 `test_r10_u6_contract.py`（19 passed）双钉。
- 红侧实测（基线 18765 实例跑同一浏览器套件）：第一条即 `FAIL 已填齐的表单仍返回缺项：[{"id":"prIncluded","label":"纳入研究数","empty":false,"invalid":false}]`——缺陷 A 在基线真实存在，修复树 18760 上同用例 PASS。修复方向正确、非过修（变异 N1 见 §7）。

## 2. 缺陷 B 修法 — 通过（已实测 + 只读代码）

- 豁免判定亲读实现而非注释：语言引擎两条路径都查 `closest('[translate="no"], [data-rf-verbatim]')`——属性路径 `translateElement`（:5123）、文本/子树路径 `translateTree`（:5136，文本节点经 `parentElement`）。此外两处**全量重译**入口同样被豁免覆盖：每个词典文件 `register()` 尾部的 `translateTree(document.body)`（:5270）与 `setLanguage` 的 `translateTree(document.body)`（:5188）——都先过同一 closest 检查，`#prView`（:1373）命中即返回。
- 词典机制证实随码说明的「撞键」根因：`register()` 把**十语言槽位的每个值都设为字典键**（:5254-5266），因此 `Included` 在中文界面也是键、`RFLang.t('Included')` 返回「纳入」——观察器与 `prLocArg` 两条误译路径由此而来，标记 + 词表分流正好分别封住两条。
- 导出物：`prSvgString()`（:9143-9155）克隆的是 `$('#prView svg')`——`data-rf-verbatim` 在外层 div 上，**不进导出 SVG**；PNG/PDF 走 `prSvgToCanvas`（Blob URL → `new Image()`，:9162-9177）与 `prSvgToPdf`（canvas 位图，:9200+），不经过主 DOM，观察器不涉及。SVG 插入点 `view.innerHTML = svg`（:8603）在 `#prView` 内，受豁免。（变异 N6 证明「标记不进导出物」目前无测试钉，见 §7。）

## 3. `prLocTpl` 参数位分类 — 通过，自造反例未发现误判（已实测）

在**真实页面 + 真实词典**环境用 `page.evaluate` 逐例探针（草稿区 `zhcmp.cjs`，非 mock 回放），关键结果：

| 探针 | zh 界面输出 | en 界面输出 | 判定 |
|---|---|---|---|
| 预设理由 `研究设计不符` | `· 研究设计不符（n = 40）` | `· Study design mismatch (n = 40)` | 词表分流正确 |
| 自定义中文 `数据库`（恰为另一界面枚举译文） | 原样 | 原样（基线树译成 `Database`） | 修复意图内 |
| 用户词 `Included` | `· Included（n = 20）`（基线树 `· 纳入（n = 20）`） | 原样 | 缺陷 B 修复 |
| 伪占位文本 `{1}（伪占位）` | `{1}（伪占位）（n = 5）` | 同 | `interpolate` 是单遍 `String.replace`（:5058-5067），替换值不再扫描，无二次注入 |
| 空串来源名 | `· （database，n = 0）` | — | 与基线一致 |
| `0` / `null` 计数与理由 | `· 0（n = 0）` / `初筛排除理由重复：null` | — | `String(value)` 语义，无异常 |
| en 预设译名 `Study design mismatch` 在 zh 界面 | 原样（presets 只含中文源串） | — | 跨语言不误翻 |
| 行级/重复理由模板 | `初筛排除理由第 1 行「数据库」…` / `初筛排除理由重复：Other`（zh 界面 `Other` 原样；基线树译成「其他」） | — | 三条校验文案与两条 DOT 模板同口径 |
| 同模板双占位/重复占位 | 现有 76 条模板无重复占位符（沿 R2 普查复核未变） | — | 不适用 |

无条件原样（来源名位 0、备注位 1）与数字/枚举照译的逐模板核对与 `docs/maintenance/USER_REPORTED_PRISMA_FIXES_20261123.md` 的判定表逐条一致（:8831-8843 的 `verbatim`/`reasons` 两张表 vs 文档表格）。

## 4. 预设词表来源与时序 — 通过（已实测）

- **全新会话**（登录后直进 PRISMA 页，从未打开初筛页）：`#excReason` 不存在、`#ftReason` 13 个 option（占位 + 11 条 + `__custom__`），首次调用后 `prLocTpl.presets` = **11 条**（10 条初筛预设 + `全文无法获取`），与文档「全文 11 / 初筛 10、并集」一致。
- **语言切换后**：探针在 zh/en 两态下各自取词，`presets` 恒为中文源串集合——`option.value` 不随界面语言变化（option 由静态 HTML/`renderScreen` 以 `value=中文` 生成）。
- **缓存后注入**：向 `#ftReason` 追加**不带** `data-library` 的 option（值 `天外来客`）后查询 → 不在 `presets`、渲染原样——缓存隔离，误入方向（安全侧）成立。
- **全仓库唯一动态 option 注入点**：`workflow_controls.js:456-457`（常用理由库），必带 `data-library:'true'` + `translate:'no'`；`study_design_badge.js`/`mobile_concept.js` 只读写 select 的 value，不加 option。「预设集合页面生命周期内不变」的假设目前无违反路径；若未来违反，注释（:8826-8828）与文档「维护提示」已写明失效条件与处置（清空 `prLocTpl.presets`）。

## 5. 校验文案与图形标签同口径 — 通过（已实测）

- 三条理由校验文案模板（`PR_MSG_RULES` :8715/:8716/:8719）与 `reasons` 表键（:8837-8839）逐字一致，且有新静态守护 `test_reason_templates_consistent_with_message_rules`（M9 变异可判，REPORT-R3 声称，本轮未重放 M9——我的 4 个变异不含它）；两条 DOT 理由模板（:8867 区段）同走 `reasons` 分流。
- 实测 en 界面预设理由在图与文案两侧都翻译、自定义理由两侧都原样（`p8_dup_msg_en` / tspans 对照）。
- 已知遗留（R2 建议-1，非本分支引入）：`数据库列排除理由第 {0} 行「{1}」…`、`其他方法列*` 三条在 `PR_MSG_RULES` 无规则，en 界面整条回退裸中文；文档口径只声称「5 个理由模板」，未夸大，可接受。

## 6. 中文界面零回归 — 通过（已实测，逐字 diff）

方法：两树各起实例（18760/18765），同一登录会话、**强制 `RFLang.set('zh-CN')`**、同一表单（来源名 `万方`、预设理由 `研究设计不符` + 自定义 `数据库`、全文理由 `设计缺陷`、合法勾稽数字）经同一 API 生成（绕过基线的缺陷 A 拦截，后端两树同源），同一 `prRenderResult()` 渲染，抓全部 `tspan/text`、issues 文本、`prMsg` 对 6 条合成后端文案的输出，JSON 落盘逐项 diff：

- **zh tspan 39 项逐字一致**（含六个阶段标签 `识别/Identification/筛选/Screening/纳入/Included`、来源行、理由行）；
- **zh issues 与 prMsg 输出逐字一致**；API 返回一致（后端未动）。
- 与基线的全部差异只在 en 渲染段与探针里，且全部是**修复意图内**：en 界面自定义中文理由 `数据库`（基线 `Database` → 修复树 `数据库`）、zh 界面用户词 `Included`（基线 `纳入` → 修复树 `Included`）、`Other`（基线 `其他` → 原样）。预设理由 `研究设计不符` 在 en 两侧都照译（无过修）。
- 诚实披露：第一次跑 dump 时未强制语言且 `tspansEn` 别名赋值覆盖了首渲染，该次对比**作废**；上表为修正脚本（渲染前 set zh + 记录 `RFLang.get()`）后的结果。

## 7. 测试质量 — 通过；4 个新变异，发现 1 个测试缺口（已实测）

亲跑（全新 TEMP/COBOOKSHELF_DATA_DIR，cwd=被测树）：
- `test_irl_prisma_wizard_static.py` + `test_r10_u6_contract.py` + `test_r7_frontsec_fixes.py` 一次调用：**34 passed**（16.24s）。
- 浏览器全量 @18760（修复树）：**ALL PASS (11 checks)**。
- 基线 18765 同套件：缺陷 A 用例 FAIL（红侧证据，§1）。

自造变异（前两轮未做过；每份 `git archive HEAD | tar -x` 导出后仅改一处，正本未动）：

| 变异 | 改动 | 静态 | 浏览器 | 判定 |
|---|---|---|---|---|
| N1 | `prMissingItems` 过滤删 `|| item.invalid` | **2 failed**（filters_filled + only_returns_truly_missing） | 未跑（静态已红） | 覆盖 |
| N3 | `prShowMissing` 标签恒为「未填写」（丢「格式不正确」） | **9 passed（绿）** | **FAIL**「缺项面板未提示格式不正确」 | 覆盖（浏览器有断言） |
| N4h | `translateTree`（:5136）选择器删 `[data-rf-verbatim]`（保留 :5123） | **9 passed（绿）** | **FAIL**「阶段标签…实际 […纳入, 纳入…]」 | 覆盖（靠浏览器）；静态串出现性断言弱，见新发现-2 |
| N6 | `prSvgString` 克隆后给 svg 根加 `data-rf-verbatim` | **9 passed（绿）** | **ALL PASS（全绿）** | **测试缺口**（见下） |

## 8. 改动范围与行尾 — 通过（已实测）

- `git diff --stat 3083689..33e92b8`：恰 4 文件（`index.html` +64/−5、`test_irl_prisma_wizard_browser.cjs` +473、`test_irl_prisma_wizard_static.py` +402、`USER_REPORTED_PRISMA_FIXES_20261123.md` +216），共 +1150/−5；无其他文件。
- 行尾：`git show HEAD:<file>` 落盘后 Python 字节计数（§10 口径），4 文件 **CRLF=0、CR=0**（index.html 2,026,111 B / 10,466 LF，与 REPORT-R3 数字一致）。**披露**：第一次用 Python subprocess 调 `git cat-file` 因环境 PATH 问题拿到 0 字节，该次核验无效已弃用，改用落盘法通过。
- 两树收尾 `git status --porcelain` 均为空；`E:/mubi-reviewflow` 与 `D:/rf-irl-fix` 全程未进入。

## 9. 随码说明如实性 — 通过（已通读全文 216 行）

- 「用户 2026-11-23 临时发现并临时授权修复、不属于三项任务书、v2.1.5 暂不更新（不做热修分支）、修复随新功能集成分支发出」——开篇即写，无夸大。
- 机制描述与实现核对全部成立：根因代码引用逐字对得上（`bfd0a72` 引入提交经 `git log -S prMissingItems` 证实）；「撞键」机制经词典 `register` 源码证实；「标记在容器上不进导出物」经 `prSvgString` 源码证实；排除项四类（占位/`__custom__`/`__save_reason__`/`data-library`）与 :8847-8852 逐条一致；「全文 11 / 初筛 10、并集、子集关系由 `test_r9_lx_cross_boundary.py` 钉住但不建立在它之上」与实现及实测一致。
- 如实披露的既有问题保留（F66 红灯、十语言覆盖口径、逐条单跑承诺）——本轮实测「`REVIEWFLOW_PRISMA_ONLY` 逐条」未逐条复跑（全量 PASS 已覆盖同一断言集），不构成矛盾。

---

## 新发现

### 必须修
无。

### 应修
1. **「标记不得进导出物」无任何测试钉（变异 N6 全绿）**。文档明确承诺「标记落在容器上不进入导出的 SVG 文件」，但把 `data-rf-verbatim` 加到 `prSvgString()` 的克隆根上（或等价地改 `prSvgString` 序列化容器）后，静态 9 passed、浏览器 11 checks 全绿——导出路径完全无钉（与前两轮「导出物未做逐字节 diff」的未验证口径一致，本次用变异证实了这一点）。产品现状正确，属测试缺口非产品缺陷。建议补一条轻量断言：静态层钉 `prSvgString` 的克隆来源必须是 `#prView svg` 且不复制容器属性，或在浏览器套件里断言 `prSvgString()` 输出不含 `data-rf-verbatim`。

### 建议
2. **静态 `test_language_engine_honours_verbatim` 是全文出现性断言**（`assertIn('[translate="no"], [data-rf-verbatim]', html)`）：两处 closest 选择器只保留任意一处即保持绿色（变异 N4h 实测）。行为判别由浏览器用例兜住（N4h 浏览器 FAIL），故不要求必修；建议改为分别断言 `translateElement` 与 `translateTree` 两行各自包含该选择器（各一次计数）。
3. **值匹配判据的边界未写进文档**（R2 建议-2 遗留）：用户自由文本恰等于中文预设源串（如手输「研究设计不符」）时会被当作预设翻译；en 词恰为预设译名（如手输 `Study design mismatch`）则原样。实测两者行为如上，是「只能按值匹配」的固有歧义；文档的分流表未提这条边界，建议补一句「已知限制」。
4. 文档「怎么验证」声称 `test_r10_u6_browser.cjs` 的 F07 相关用例通过——本轮未复跑该套件（时间预算内优先了双树对比与变异），沿承 R2/R3 的披露口径记为未验证。

## 我自造的变异及结果（汇总）
N1（删 invalid 过滤）静态红；N3（面板标签恒「未填写」）静态绿/浏览器红；N4h（观察器文本路径去豁免）静态绿/浏览器红；N6（导出 SVG 根加 verbatim 标记）**双绿＝测试缺口**。加上亲跑 M6/M9 的替代验证未做（前两轮已做且 R3 声称已关，本轮以 N4h/N6 换了新角度）。

## 没有验证到的范围
- 十语言仅 zh-CN 与 en 在真浏览器实测（fr/ru/es/ja/pt/de/sr/ko 依赖同一 `RFLang.t` 机制，未逐语验证）。
- 导出 SVG/PNG/PDF 未做逐字节 diff（本轮从源码证实路径安全，并证实「无测试钉」这一缺口；未实际导出比对）。
- M1–M10 前两轮变异未重放（采信 R2/R3 记录，未独立复核）。
- `test_r10_u6_browser.cjs`（F07/F66）未复跑。
- v2.1.5 服务器产物未验证（用户已裁定不更新）。
- `REVIEWFLOW_PRISMA_ONLY` 逐条单跑未复跑（全量 PASS 覆盖同一断言集）。

## 实例收尾确认
本轮起过的实例：18760（修复树）、18765（基线树）、18761（N3）、18762（N4h）、18763（N6）。已全部 `taskkill //F`，最终 `curl` 对 18760–18765 相关端口全部返回 `000`，无残留监听。数据目录与 `session.json`（含临时令牌）只在 `D:/rf-irl-scratch/fix-prisma/review-r3/`，未写进任何报告或仓库。磁盘收尾 `/d` 52 GiB 可用，未触发停线。

## 草稿区产物（均在 `D:/rf-irl-scratch/fix-prisma/review-r3/`）
`zhcmp.cjs`（双树对比+探针脚本）、`dump-fix.json`/`dump-base.json`、`mut-N1|N3|N4h|N6/`（变异树）、`mut-*-data/`、`eol/`（行尾核验落盘）、`tmp/`、`NOTES.md`（40 分钟 checkpoint）。
