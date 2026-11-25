# 独立复审（第二轮）— PRISMA 向导补充修复提交 `14515ee`

VERDICT: PASS-with-notes

- 被审范围：`616284e..14515ee`（4 文件 +485/−95），在整条分支 `fix/irl-prisma-wizard-user-reported`（`0bc59c3` → `616284e` → `14515ee`）语境下审。
- 复审副本：`D:/rf-irl-revfix2`（detached @ `14515ee`，全程只读，`git status --porcelain` 为空）；红侧用 `git archive 616284e | tar -x` 导出的 `D:/rf-irl-scratch/fix-prisma/review-r2/red616`。
- 结论要点：首轮须修项 ①–④ 全部**真的关闭**，且判别力经 10 组变异亲测（其中 8 组变红、方向正确）。无「必须修」。剩余问题都是**新测试自身的判别力/可维护性缺口**与**说明与实现的小偏差**，不影响用户可见行为。

---

## 1. 须修项 ①–⑥ 逐条判定

首轮 `REVIEW.md` 的编号对应关系：①–④ 为其 §2.3/§5/§6.1 的「须修」四项，⑤–⑥ 按其 §6 的编号观察项（GitNexus / `prMetaN`；另把 §6.1 注释措辞、§6.2 更新综述·DTA 无回归钉、§6.3 交接文档落点、§6.4 默认产物路径一并核对）。

| # | 首轮要求 | 判定 | 证据（已实测） |
|---|---|---|---|
| ① | 排除理由残留误译：`· {0}（n = {1}）` 与兜底 `{0}（n = {1}）` 的参数位 0 按「预设/自由文本」分流 | **已关闭** | `index.html:8834-8840` 新增 `reasons` 表（5 条理由模板）；`:8854` `if (reasons.includes(index) && !prLocTpl.presets.has(String(value))) return String(value);`。实测（真浏览器，zh 界面，源数据 `Included`/`Other`）：14515ee 图中为 `· Included（n = 20）` 与 `Other（n = 10）`；616284e 同表单为 `· 纳入（n = 20）` / `其他（n = 10）`（逐 tspan diff，见 §4） |
| ② | `PR_MSG_RULES` 三条校验文案同残留 | **已关闭** | 规则 `:8715/:8716/:8719` 的模板串与 `reasons` 表键 `:8837/:8838/:8839` 逐字一致。实测 en 界面：`Duplicate screening exclusion reason: Included`、`Duplicate databases/registries column exclusion reason: Other`、`Screening exclusion reason row 1 “数据库”: n must be >= 1 (currently 0)`；预设理由同时仍翻译（`初筛排除理由重复：重复文献` → `Duplicate reference`） |
| ③ | 注释与随码说明曾夸大「排除理由已修」 | **已关闭（措辞已如实）** | `index.html:1366-1372` 改为「此标记只挡 DOM 自动翻译，管不到拼 SVG 字符串之前 的 prLocTpl 参数本地化；用户文本（来源名、其他原因备注、非预设的排除理由）由 prLocTpl 的表单独声明原样」；`docs/...md:111-139` 补逐模板判定表，与实现逐条对得上（5 条词表分流 + 2 条无条件原样）。仅一处轻微不实，见 §3「应修-3」 |
| ④ | 测试判别力缺口（只删「其他原因移除（n = {0}）：{1}」一条时静态套件仍全绿） | **已关闭** | 亲跑变异 M4（只删该条原样声明）：静态 `2 failed`，报 `AssertionError: '其他原因移除（n = {0}）：{1}' not found ...`（存在性断言）与 `其他原因备注（用户文本）被本地化：'其他原因移除（n = 5）：纳入'`（mock 词典已补 `Included` 反向键，行为断言不再恒真） |
| ⑤ | GitNexus 对 `index.html` 内联函数零覆盖 | **不适用（维持现状）** | 亲跑 `node E:/mubi-reviewflow/.gitnexus/run.cjs impact prLocTpl -d upstream -r E:/mubi-reviewflow` → `Target 'prLocTpl' not found / impactedCount:0 / risk:UNKNOWN`；`detect-changes -s compare -b 616284e` → `No changes detected`（索引停在 3083689，不含前端内联脚本）。与作者自述一致，无法用 GitNexus 复核，改用源码普查（见 §2） |
| ⑥ | `prMetaN` 空值语义（选填） | **已关闭（测试按选填口径钉住）** | `PR_REQUIRED`（`:8349`）= `{new:['prIncluded'], dta:['prIncluded'], updated:[…]}`，`prMetaN` 不在其中；浏览器用例「A DTA：必填已填且 Meta 分析数留空应放行」显式清空 `prMetaN` 后断言 `prMissingItems()` 为空并真正生成成功（亲跑 PASS） |

首轮 §6 的其余观察：**注释措辞**已改（③）；**更新综述/DTA 三态无回归钉**已补（浏览器套件现 10 checks，含 updated 三态 + DTA 三态，亲跑全 PASS）；**默认产物路径**仍是作者草稿绝对路径（见 §3 建议-5）；**交接文档落点**（`BACKEND_TO_FRONTEND.md` 未写入本说明）维持原状，作者已在 REPORT-R2 §8 声明待主控确认 —— 仍需主控裁定，非本轮新增。

---

## 2. 参数位分类的完备性（逐模板枚举，已实测）

枚举方式：正则抽取 `PR_DOT_LINES`（26 条模板，20 条含参）与 `PR_MSG_RULES`（50 条模板，44 条含参）的全部占位符，脚本 `review-r2/tmpl_scan.py`；再对照后端 `coscreen/stats/prisma_form.py` 每个参数的真实来源（`%s` 出血点：`:1155-1299` 的 DOT 行、`:948/:956` 的 R8/R13 理由行、`:608/:621/:637` 的计数行、`:728` 的筛前移除行）。

| 模板 | 参数位 | 真实来源 | 判定 | 实测（14515ee） |
|---|---|---|---|---|
| `· {0}（{1}，n = {2}）` | 0 / 1 | `identified_rows[*].name`（用户）/ `SOURCE_TYPE_LABELS` | 原样 / 翻译 | 正确：`· Included`（zh）与 `· WOS (Database, n = 100)`（en） |
| `其他原因移除（n = {0}）：{1}` | 1 | `removed_other_note`（用户） | 原样 | 正确：zh/en 均 `…: Included`（en 整句翻译、备注不动） |
| `· {0}（n = {1}）` | 0 | 初筛逐条理由 | 词表分流 | 正确：`· 研究设计不符/Study design mismatch`（预设）、`· Included`（自定义，zh） |
| `{0}（n = {1}）` | 0 | 全文侧框兜底理由（含 v2「其他方法列」） | 词表分流 | 正确：`Other（n = 10）`、`数据库（n = 2）`（自定义原样） |
| `初筛排除理由重复：{0}` / `数据库列排除理由重复：{0}` / `初筛排除理由第 {0} 行「{1}」…` | 0 / 0 / 1 | 行级理由 | 词表分流 | 正确（见 §1 ②） |
| 其余 `PR_DOT_LINES` 含参位（计数、`人工/自动化`） | 各 | 整数 | 翻译（无影响） | 正确 |
| `筛前移除行「{0}」` | 0 | 三个**受控行名**（词典键） | 应翻译 | 正确：`Duplicate records removed` / `Removed for other reasons` / `Marked ineligible by automation tools` |
| `sources_scope='{0}'` / `review_mode='{0}'` / `字段 {0}` / 来源类型 `'{1}'` | 各 | 机器标识/枚举原值 | 无需翻译（不撞词典键） | 正确：`Field duplicates_removed is negative`、`sources_scope='xx'`、`source_type 'xx'` |
| `数据库列排除理由第 {0} 行「{1}」n 需 ≥ {2}（当前 {3}）` / `其他方法列排除理由*` | — | **规则表里根本没有这两条规则** | 整条回退裸中文 | 已实测：en 界面输出 `数据库列排除理由第 1 行「Included」n 需 ≥ 1（当前 0）`、`其他方法列排除理由重复：Included`。**基线 3083689 同样如此**（三提交 grep 均 0 命中），非本提交引入；见 §3 建议-1 |

**边界值（已实测，`probe2.cjs`）**：参数为 `''` → 空串；`null` → `"null"`；`undefined` → `"undefined"`；数组 → `A,B`；对象 → `toString()` 结果；参数缺位 → 模板占位符原样保留（`· {0}（n = {1}）`）。后端对理由先行 `.strip()` 且 `active_reason_rows` 过滤空理由行，因此这几种取值在当前调用链**不可达**，不构成缺陷。同一模板 `{0}` 出现两次：`RFLang` 的 `interpolate` 全局替换，实测 `X 与 X（n = 3）` 正确；现有 76 条模板无重复占位符。

**结论**：分类完备（所有可达的用户文本位都已覆盖，没有误把受控位改成原样——M2 过度修复变异被静态与浏览器双双抓住）。

---

## 3. 词表来源与时序（独立验证，未采信主控探针）

| 问题 | 结果（已实测） |
|---|---|
| (a) 全新会话（`localStorage.rf_lang` 清除、从未打开初筛/复筛页）词表是否完整 | **是**。`S.page='home'`、`#excReason` 不存在、`#ftReason` 存在且 13 个 option（占位 + 11 条 + `__custom__`）。清缓存后首次调用 `prLocTpl` 得到的 `presets` = `全文无法获取` + 10 条初筛预设，共 11 条；`· 研究设计不符（n = 5）` 正常翻译路径 |
| (b) 其他「预设理由」来源 | `#excReason` 的 10 条是 `#ftReason` 子集（`test_r9_lx_cross_boundary.py` 22 passed 逐项钉住）；语言切换后两个下拉的 `option.value` **仍为中文源串**（en 界面实测 `ftValues` 全是中文），所以「切换语言后判据失效」不成立；「常用理由库」注入项带 `data-library`，实测被排除（注入 `data-library="true"` 的 `Included` 后 `presets` 不含它、渲染 `· Included（n = 5）`），去掉该属性则被吸收（M6 变异 `· 纳入（n = 5）`）——即过滤确实生效且是必需的；任务指标导入（`prisma_task_ui.js:93`）填的是同一 `prReasonRow` 自由文本，落进「不在词表 → 原样」分支，符合说明 |
| (c) 缓存是否可能混入非预设项 | **结构上有此敞口，当前不可达**。缓存是首次调用时的快照（`index.html:8842-8851`），且取两个下拉的**并集**。实测人为让 `#excReason` 在首调前就存在并含一条非预设 option（`Other`），`presets` 会包含 `Other`，随后该理由被翻译成「其他」。生产路径下 `#excReason` 只由 `renderScreen` 生成（预设 10 条 + `__custom__`），`#ftReason` 由静态 HTML + `decorateReasons` 注入（均带 `data-library`），故当前不可达；见 §3 建议-4 |

---

## 4. 回归面（已实测）

- **中文界面修复前后一致**：同一份「纯预设理由」表单（`研究设计不符`/`重复文献`/`结局指标不符`，来源名 `WOS`）在 616284e 与 14515ee 上生成的图中 tspan **逐字相同**（zh 与 en 各 21/25 条全等，`dump2.cjs`）。只有「自定义理由」场景才产生预期差异（`· 纳入` → `· Included`）。
- **英文界面**：非预设自定义理由原样（`· Included (n = 20)`、`Other (n = 10)`、`数据库 (n = 2)`）；预设理由翻译（11 条全部实测出英文：`Population mismatch` … `Not an empirical study`、`Full text unavailable`）。
- **跨语言预设词不被改写**：英文界面用户填 `Study design mismatch` → `· Study design mismatch (n = 4)`（原样）；中文界面填 `Duplicate reference` → `· Duplicate reference（n = 4）`（原样）；中文界面填 `数据库` → 原样。**注意**：这是「用户文本恰为另一语言预设**译文**」的原样；若用户文本恰等于**中文预设源串**（如手输「研究设计不符」），会被当作预设翻译——见 §3 建议-3。
- **生成入口两行逐字不变**：`3083689:8549/8550` → `14515ee:8558/8559`，`git diff 3083689..14515ee` 对该区域无 `-/+` 行；静态 `test_generate_guard_source_lines_unchanged` 与 `test_r10_u6_contract.py`（19 passed）双钉。
- **更新综述 / DTA / v2 其他方法列**：三模式必填三态 6 条用例全 PASS；v2（`db_reg_other`）+ updated 表单实测 `ok=true`，图中 28 条 tspan 中英文均正确（含「其他方法列」的 `· 数据库 (Website, n = 10)`、`数据库 (n = 2)` 原样）。

---

## 5. 测试判别力（全部亲跑，不复用作者日志）

| 用例 | 结果 |
|---|---|
| 静态 `test_irl_prisma_wizard_static.py` @ 14515ee | **7 passed** |
| 静态套件放进 616284e 源码树 | **2 failed**：`prLocTpl 未声明排除理由参数位：· {0}（n = 1）`、`自定义理由被回译：customReasonZh='· 纳入（n = 60）'` |
| 浏览器 `test_irl_prisma_wizard_browser.cjs` @ 14515ee（18785 实例） | **ALL PASS (10 checks)** |
| 浏览器套件打进 616284e 源码树（18786 实例） | **FAIL**：`未找到自定义初筛理由行 · Included（n = 20）`，实测 tspan 清单含 `· 纳入（n = 20）` 与 `其他（n = 10）`（用户报告现象逐字复现） |

变异（每份都是 `default` 树复制后只改一处，正本与副本仓库均未被改写）：

| 变异 | 静态 | 浏览器 | 说明 |
|---|---|---|---|
| M1 `reasons` 表清空 | 2 failed | B 中文 FAIL（同 §5 上行） | 覆盖 |
| M2 理由位一律原样（过度修复） | 1 failed（`预设排除理由未本地化 … '· 研究设计不符 (n = 60)'`） | B 英文 FAIL（`· 研究设计不符 (n = 40)` 未翻译） | 覆盖 |
| M3 只删「数据库列排除理由重复」 | 2 failed | — | 覆盖 |
| M4 只删备注原样位 | 2 failed | — | 首轮缺口④已堵 |
| M5 只删来源名原样位 | 2 failed | — | 覆盖 |
| M7 `prLocTpl.presets` 恒为空集 | 1 failed | — | 覆盖 |
| M8 只删行级理由模板 | 1 failed | — | 覆盖 |
| M10 `初筛排除理由重复` 索引 `0→1` | 1 failed | — | 索引写错可判 |
| **M6 去掉 `!option.hasAttribute('data-library')`** | **7 passed（全绿）** | **2 checks 全绿** | **判别力缺口**（§3 应修-2） |
| **M9 `PR_MSG_RULES` 模板改半角冒号（`reasons` 表未同步）** | **7 passed（全绿）** | — | **判别力缺口**（§3 应修-3）；node 回放证实后果：`初筛排除理由重复:纳入`（理由又被打回翻译） |

---

## 6. 改动范围与行尾（已实测）

- `git diff --stat 616284e..14515ee`：仅 `index.html` 41/5、`browser.cjs` 300/71、`static.py` 97/10、doc 47/9，共 4 文件 +485/−95；`--name-status` 只有这 4 个 `M`。
- `git ls-files --eol` 4 文件均 `i/lf w/lf`；`index.html` 在 `3083689`/`616284e`/`14515ee` 三个提交的 CRLF 计数均为 **0**（无整体换行事故）。`git diff --check` 无输出。
- 未改动 `custom_frontend/` 之外的产品代码；`?v=`/外部引用/后端/词典/迁移号均未动（4 文件清单即证据）。

---

## 7. 新发现（分级）

### 必须修
无。

### 应修

1. **新增的 `REVIEWFLOW_PRISMA_ONLY` 对英文用例失效**（`build/tests/test_irl_prisma_wizard_browser.cjs:80-82` 与 `:401-430`）。「B 英文界面」用例复用上一条中文用例留下的 `S.prLast`、自己不生成；单独跑时 `#prView` 为空。
   复现：`REVIEWFLOW_PRISMA_ONLY="B 英文界面" node build/tests/test_irl_prisma_wizard_browser.cjs`（正本树、18785 实例）→ `FAIL 英文阶段标签缺少 Included: []`；全量跑则 PASS。这会让红侧逐条取证的人误判「英文界面坏了」。修法：英文用例自己走一遍 `generateThroughUi()`（或复用其返回值而非 DOM 状态）。

2. **`data-library` 排除分支无任何测试钉**。`index.html:8847` 的 `!option.hasAttribute('data-library')` 是「常用理由库理由原样」的唯一实现点，文档 `docs/...md:118` 也把它列为行为承诺，但删掉该条件后静态 7 passed、浏览器 2 checks 全绿（M6），且实测行为确实退化为 `· 纳入（n = 5）`。修法：静态 node 回放里 stub 一条带 `hasAttribute → true` 的 option，断言它不在 `presets` 中且渲染为原样。

3. **`reasons` 表与 `PR_MSG_RULES` 模板串之间无一致性守护**。`index.html:8837-8839` 的键是对 `PR_MSG_RULES`（`:8715/:8716/:8719`）第二元素的**字符串复制**。把规则模板改一个标点（M9）而不同步 `reasons`，静态 7 passed 全绿，运行时恰好失去「理由原样」（node 回放：`初筛排除理由重复:纳入`）。修法：加一条静态断言——`reasons` 表的每个键必须能在 `PR_MSG_RULES`/`PR_DOT_LINES` 的模板串集合中找到。

4. **文档称「取 `#ftReason` 即覆盖两者」，实现是两者并集**（`docs/maintenance/USER_REPORTED_PRISMA_FIXES_20261123.md:121-124` vs `index.html:8845` `document.querySelectorAll('#ftReason option, #excReason option')`）。行为本身更好（不依赖子集关系），但说明与实现不符；且取并集正是 §3(c) 缓存被非预设项污染的入口。建议同时改说明，并在注释里写明「若将来向下拉注入不带 `data-library` 的选项，需同步清空 `prLocTpl.presets`」。

### 建议

1. **既有缺口（非本提交引入）**：`数据库列排除理由第 {0} 行「{1}」n 需 ≥ {2}（当前 {3}）` 与 `其他方法列排除理由重复/第 N 行` 在 `PR_MSG_RULES` 里没有规则（三提交均 0 命中），非中文界面整条回退裸中文（实测 en 输出 `数据库列排除理由第 1 行「Included」n 需 ≥ 1（当前 0）`）。因为理由位在回退路径上不会被翻译，用户报告的现象没有复发；但这三条是**唯一会带用户理由的可达文案**，与「校验文案三条理由模板同口径」的表述容易被读成已全覆盖。建议补规则 + 十语言词典行，或把文档口径收窄为「已登记的 3 条」。

2. **自定义理由恰等于预设中文源串时会被翻译**（实测：zh 界面 `· 研究设计不符（n = 4）` 走翻译分支；用户手输同样的串无法与下拉选择区分）。这是「判据只能是值匹配」的固有歧义，不是缺陷，但文档只写了「不在词表 → 原样」，未写明该边界。建议补一句已知限制。

3. **`prLocTpl.presets` 是页面生命周期内的一次性快照**（`index.html:8842`）。当前两个下拉在运行期不会新增非 `data-library` 项，所以安全；一旦未来有代码向下拉注入普通 option，该文本会被永久判为「预设」并被翻译（实测注入 `Other` 后 `presets` 含 `Other`、渲染成「其他」）。建议至少在注释里写明失效条件，或改为按 `data-library` 反选。

4. **测试默认产物路径仍是作者草稿绝对路径** `D:/rf-irl-scratch/fix-prisma/bt/artifacts`（`test_irl_prisma_wizard_browser.cjs:40`）。与首轮 §6.4 同一问题，未改；可用 `REVIEWFLOW_PRISMA_ARTIFACTS` 覆盖，属可移植性小瑕疵。

---

## 8. 实际跑过的命令与结果

```
# 静态（cwd=D:/rf-irl-revfix2 或导出的树，-X utf8 -I -B，独立 TEMP/TMP）
pytest build/tests/test_irl_prisma_wizard_static.py -q -p no:cacheprovider          # 7 passed
  （导出树 red616 内换入新测试文件）                                                # 2 failed
  （M1/M2/M3/M4/M5/M7/M8/M10/M6/M9 各自一份副本）  # M6/M9 全绿；其余 1–2 failed
pytest test_r10_u6_contract.py              # 19 passed
pytest test_r9_lx_cross_boundary.py         # 22 passed
pytest test_prisma_frontend_parser.py       # 4 passed
pytest test_prisma_friendly_msg.py          # 11 passed + 12 subtests
pytest test_r8b_fl7_prisma_frontend.py      # 21 passed + 14 subtests
pytest test_r10_u1_static_gates.py          # 26 passed
pytest test_r10_u3_static_gates.py          # 33 passed
pytest test_r9_l7c_static_gates.py          # 29 passed (186s)
pytest test_r7_frontsec_fixes.py            # 6 passed
pytest test_prisma_form_u6_regressions.py   # 19 passed

# 实例（均从被测树启动，数据目录在草稿区）
report_evidence_instance.py --port 18785 --data-dir review-r2/bt/data     # 14515ee
report_evidence_instance.py --port 18786 --data-dir review-r2/red616data  # 616284e
report_evidence_instance.py --port 18787 --data-dir review-r2/M1…data     # M1
report_evidence_instance.py --port 18788/18789/18790 …                    # M2/M6/M7（后三者已提前停）

# 浏览器
test_irl_prisma_wizard_browser.cjs @18785                    # ALL PASS (10 checks)
test_irl_prisma_wizard_browser.cjs @18786（新套件+旧代码）    # FAIL，tspan 含 · 纳入（n = 20）
REVIEWFLOW_PRISMA_ONLY=B @18787/18788/18789                  # M1/M2 红、M6 绿
REVIEWFLOW_PRISMA_ONLY="B 英文界面" @18785                    # FAIL（空 tspan）→ 应修-1

# 探针（草稿区 review-r2/probe*.cjs, dump*.cjs）
probe-presets/probe2  # 词表、语言切换、data-library、边界值
probe3/probe8/probe9  # 校验文案与受控位翻译
probe4               # 全新会话 + 跨语言预设 + 生成入口
probe7/probe10       # updated 与 v2 其他方法列，中英对照
dump/dump2 + 比对脚本 # 616284e↔14515ee 逐 tspan diff

# GitNexus
impact prLocTpl -d upstream -r E:/mubi-reviewflow     # Target not found / UNKNOWN
detect-changes -s compare -b 616284e -r E:/mubi-reviewflow  # No changes detected
```

## 9. 没有验证到的范围

- 十语言只逐语目视了 zh-CN 与 en；fr/ru/es/ja/pt/de/sr/ko 未逐语在真浏览器看（`prLocTpl` 的翻译路径由 mock 词典 node 回放覆盖 2 语，其余 8 语依赖同一 `RFLang.t` 机制）。
- 导出物（SVG/PNG/PDF）未做逐字节 diff：本轮未改 `prSvgString` 路径，只确认图中文字正确。
- M7（空词表）只跑了静态，未跑浏览器。
- `test_r10_u6_browser.cjs` 的既有 F66 红灯未复跑（与本提交无关，作者与首轮复审均已披露）。
- v2.1.5 服务器产物未验证（用户裁定不更新）。

## 10. 环境与收尾

- 复核副本 `D:/rf-irl-revfix2` 与主检出 `E:/mubi-reviewflow` 的 `git status --porcelain` 均为空；未提交、未 push、未改任何受跟踪文件。
- **需要披露的一次操作失误**：第一次启动隔离实例时命令用了相对脚本路径且当前目录是 `E:/mubi-reviewflow`，实例曾短暂（约 1 分钟）从主检出树启动在 18785 端口。已立即 `taskkill`（返回 000）并从 `D:/rf-irl-revfix2` 重新启动。该次运行只读取主检出代码、数据目录始终指向草稿区，主检出 `git status` 与 `__pycache__` 复查均干净，未产生残留。
- 我起的实例：18785/18786/18787 在报告完成后已停止；18788/18789/18790 更早停止。最终 `curl` 对 18785–18790 全部返回 `000`（连接失败），`netstat` 无 LISTENING。
- 磁盘：开工与收尾 `/d` 可用 62 GiB、`/c` 24 GiB，未触发停线。
- 草稿（均在 `D:/rf-irl-scratch/fix-prisma/review-r2/`）：`red616/`、`mut1/`、`M1…M10*/`、`*data/`、`logs/`、`probe*.cjs`、`dump*.cjs`、`dump-*.json`、`preset-*.json`、`dotdump.py`、`tmpl_scan.py`、`NOTES.md`。`session.json` 含临时令牌，仅留草稿区，未写入本报告。
