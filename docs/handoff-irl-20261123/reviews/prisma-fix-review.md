# 独立复审 — PRISMA 向导两处用户报告缺陷（2026-11-23/24）

- 被审对象：`D:/rf-irl-fix` 分支 `fix/irl-prisma-wizard-user-reported` @ `616284ef`（工作树全程干净，未改任何受跟踪文件，未提交）
- 被审提交：`0bc59c33`（缺陷 A）、`616284ef`（缺陷 B + 两个测试 + 随码说明）
- 复审方式：源码逐行 + 全模板枚举 + 隔离实例真浏览器（Chromium 156）三模式探针 + 4 组变异
- 临时数据全部在 `D:/rf-irl-scratch/fix-prisma/review/`；实例端口 18797（正本）/18798（变异件），已全部停止（curl 均 000）

## 结论行

**VERDICT: PASS-with-notes** — 用户报告的两个现象（生成按钮永远被拦、阶段标签 `Included` 回译）在本分支确已修好，两处修复的改动面、导出路径、语言重绘、更新综述/DTA 三态均实测正确；两个新增测试对 A/B 两处修复都能变红。发现的都是**同机制残留与测试判别力缺口**，无 FAIL。

---

## 1. 改动面

`git diff --numstat 3083689..HEAD -- custom_frontend/index.html` = `20 5`，仅三个 hunk：

| 位置（修复后行） | 提交 | 内容 |
|---|---|---|
| 1367–1371 | B | `#prView` 加 `data-rf-verbatim` + 4 行注释 |
| 8369–8372 | A | `prMissingItems()` 末尾 `return items.filter(item => item.empty \|\| item.invalid);` + 3 行注释 |
| 8801–8821 | B | `prLocArg` 注释改写（函数体未变）+ `prLocTpl` 参数位分流 |

- 生成入口两行与基线**逐字相同**（基线 8549/8550，本分支 8556/8557）：`const missing = prMissingItems();` / `if (missing.length) { prShowMissing(missing); return; }`。`test_r10_u6_contract.py` 实测 19 passed。
- 全仓 `prMissingItems` 只有 1 个消费方（生成按钮），与作者影响表一致。
- 无 `?v=` / 外部引用 / 后端 / 词典 / 迁移改动；`git diff --name-status` 仅 4 个预期文件。
- **未发现顺手改别处**。Markdown 产物为 LF 无 BOM，`index.html` 无行尾翻动。

## 2. `prLocTpl` 语义（重点）

`PR_DOT_LINES` 含参模板共 22 条、`PR_MSG_RULES` 含参模板共 50 条，逐条判定如下。

### 2.1 已声明原样的两个位置（判定正确）

| 模板 | 参数位 | 真实来源 | 判定 |
|---|---|---|---|
| `· {0}（{1}，n = {2}）` | 0 | `identified_rows[*].name`（用户输入） | 应原样 → 已声明 `[0]` ✅ |
| 同上 | 1 | `SOURCE_TYPE_LABELS` 六值枚举 | 应翻译 → 未声明 ✅（实测 EN 下 `Database`） |
| `其他原因移除（n = {0}）：{1}` | 1 | `removed_other_note`（用户自由文本） | 应原样 → 已声明 `[1]` ✅（实测 `Records removed for other reasons (n = 5): Included`） |

### 2.2 被误改为原样的受控词表位：**未发现**

反向验证：把 `· {0}（n = {1}）` 误标为 `[0,1]` 原样（过度修复），静态测试立即变红（`test_loc_tpl_keeps_user_text_but_localizes_enums` FAIL，报「来源类型未本地化」）。这证明「预设理由位保持翻译」的守卫是有效的，作者没有把受控词表位改坏。实测 EN 下预设理由仍为 `· Not an empirical study (n = 60)`。

### 2.3 仍会被误译的用户文本位（**残留，须修**）

排除理由的共同模板 `· {0}（n = {1}）`（index.html:8675，初筛侧框）与兜底规则 `^(.+)（n = (-?\d+)）$`（index.html:8699-8700，全文/其他方法排除理由）的第 0 位是**理由文本**，来源有两类：一是十个预设理由（应翻译），二是用户在「排除理由」自由输入框（`prReasonRow()`，index.html:8229，纯自由文本，无 datalist）或任务指标导入时由筛选决策带入的自定义 `exclusion_reason`——应原样。当前两处都走 `prLocArg`，于是：

- zh 界面、自定义理由写成 `Included` → 图中显示 `· 纳入（n = 60）` / `纳入（n = 15）`（实测）
- zh 界面、自定义理由写成 `Other` → `· 其他（n = 60）`（实测）
- `Database` / `纳入` 等同样中招；`Duplicate`/`Review`/`No full text` 恰好不是键故未变（实测，说明是键碰撞而非编码问题）

同一残留还存在于**校验文案**（`PR_MSG_RULES`）：

| 行 | 模板 | 实测 |
|---|---|---|
| 8713 | `初筛排除理由重复：{0}` | 用户填 `Other` → 渲染 `初筛排除理由重复：其他` |
| 8717 | `数据库列排除理由重复：{0}` | 同上，`Included` → `纳入` |
| 8714 | `初筛排除理由第 {0} 行「{1}」n 需 ≥ {2}（当前 {3}）` | `「Other」` → `「其他」` |

判定：**属缺陷 B 的同一机制（用户文本被词典误译），但不属用户本次报告的两个现象**（标签与来源名已修好）。作者在 `index.html:1370` 的注释里写「图中的来源名/**排除理由**等用户文本同理会误改」，与实现不符——`data-rf-verbatim` 只能阻止 DOM 观察器，管不到发生在拼 SVG 字符串之前的 `prLocTpl`。

**最小修法（不动手，给出方案）**：在 `prLocTpl` 的 `verbatim` 表中为这两个理由模板声明「受控词表例外」而非无条件原样，例如把映射值从数组改为判定函数：

```js
const verbatim = {
  "· {0}（{1}，n = {2}）": [0],
  "其他原因移除（n = {0}）：{1}": [1],
  "· {0}（n = {1}）": [0],          /* 仅当不在预设词表时原样 */
  "{0}（n = {1}）": [0],
}[tpl] || [];
```
并在 `prLocTpl` 内对理由模板加一句「若 `value` ∈ 十个预设理由则仍 `prLocArg`」。对应地，`PR_MSG_RULES` 的三条（8713/8714/8717）需要同样的例外表，否则错误提示仍会改写用户理由。**若主控裁定维持最小范围**，至少应把 `index.html:1370` 的注释改成「来源名与移除备注」，避免注释对排除理由作出未兑现的承诺。

### 2.4 其余含参模板判定

- `PR_DOT_LINES` 其余 19 条参数均为计数（`n = {N}`、`人工/自动化`），受控 ✅
- `PR_MSG_RULES` 其余含参位：`sources_scope`/`review_mode`/字段名（机器标识，不翻译，现状一致）、来源类型原始值（`database` 等，非词典键）、`筛前移除行「{0}」`（三个受控行名，是词典键，应翻译——实测 EN 下正确渲染 `Duplicate records removed`）、行号与计数。均无用户文本 ✅

## 3. `data-rf-verbatim` 的副作用

- `#prView` 是空容器（静态 HTML 无文本），内容只由 `prRenderResult()` 注入：`prismaDotToSvg(d.dot)` 的 SVG（文字全部经 `prLocDotLabel`/`T()`）+ `pv-cap`（`T()`）。**无依赖自动翻译的内容**。
- 语言切换：`refreshAllText()`→`prRefreshLangUI()`→`prRenderResult()` 整段重绘。实测 zh→ja（图内 `同定/スクリーニング/採用`、`pv-cap` 日文）、zh→en（`Included`/`Database`/`Records excluded**`）、en→zh 回切均正确；在 home 页切语言后再进 prisma（`go('prisma')` 触发 `prRefreshLangUI`）也正确。**无冻结旧语言的回归**。
- 导出：`prSvgString()` 只 `cloneNode` `#prView svg`，实测导出串中**不含** `data-rf-verbatim`、也不含 `prisma-view` 类（`exportHasAttr:false`）；PNG/PDF 都从 `prSvgString()` 派生（`prSvgToCanvas`/`prSvgToPdf`），同样不受影响。`.dot`/`.json` 取 `S.prLast` 原样。**导出物无污染**。
- 空状态提示 `p.hint.rf-prisma-empty` 是 `#prView` 的兄弟节点，仍在翻译范围；`prIssues` 校验列表也在容器外。**未被误豁免**。
- 次要观察：`prismaDotToSvg` 生成的 `<svg aria-label="PRISMA 2020 flow diagram">`（index.html:9055）是硬编码英文、词典无此键，以前也不会被改写；现在被永久豁免，等于确认这个 a11y 文案在所有语言下保持英文。属既有状态，非本次回归（建议后续用 `T()` 或补词典行）。

## 4. 更新综述 / DTA 三态（真浏览器实测）

先更正任务前提一处：`prMetaN` **不是必填项**——`PR_REQUIRED = {new:['prIncluded'], dta:['prIncluded'], updated:[...]}`（index.html:8349），后端契约也是 `studies_included_meta_analysis: int | None`（prisma_form.py:208）。实测空值/`0`/`2`/`99` 均不进缺项清单。

| 模式 | 状态 | 缺项清单 | 点「校验并生成」 |
|---|---|---|---|
| 更新综述 | 必填已填（0/0/6，自动推出 total 6/8） | `[]` | 发出 1 次 generate，`ok=true`，流程图可见 ✅ |
| 更新综述 | `prNewStudies` 清空 | `[prNewStudies 未填写]` | 0 次请求，面板列出「新纳入研究数 · 未填写」✅ |
| 更新综述 | `prPreviousStudies = -1` | `[prPreviousStudies 格式不正确]` | 0 次请求，面板文案为「格式不正确」✅ |
| DTA | 必填已填 | `[]` | `ok=true`，流程图可见 ✅ |
| DTA | `prIncluded` 清空 | `[prIncluded 未填写]` | 0 次请求 ✅ |
| DTA | `prIncluded = -3` | `[prIncluded 格式不正确]` | 0 次请求 ✅ |
| 任一模 | 识别来源行清空 | 额外列出 `prRowsDb`（旧门槛保留）✅ | 拦截 ✅ |
| `db_reg_other` | 其他来源清空 / 补齐 | 列出 `prRowsOther` / `[]` ✅ | — |

补充：`prMetaN` 填 `99`（> 纳入数）不会被前端预检拦，会发出请求并由后端 R11 返回阻断错误、前端渲染人话「进入 Meta 分析的研究数需在 0 到「纳入综述的研究」之间」——符合「后端是最后一道」的设计，非缺陷。

## 5. 测试有效性

### 亲跑（`-X utf8 -I -B`，每次全新临时目录，逐文件）

| 命令目标 | 结果 |
|---|---|
| `build/tests/test_irl_prisma_wizard_static.py`（本分支） | **7 passed** |
| `build/tests/test_irl_prisma_wizard_browser.cjs`（18797，被测工作树起实例） | **ALL PASS (3 checks)** |
| `build/tests/test_r10_u6_contract.py` | 19 passed |
| `build/tests/test_r10_u1_static_gates.py` + `test_r10_u3_static_gates.py` | 59 passed |
| `test_prisma_frontend_parser.py` | 4 passed |
| `test_r8b_fl7_prisma_frontend.py` | 21 passed + 14 subtests |
| `test_prisma_friendly_msg.py` | 11 passed + 12 subtests |
| `test_prisma_form_u6_regressions.py` + `test_r8b_fl7_prisma_backend.py` | 32 passed + 2 subtests |

### 变异（全部在 `D:/rf-irl-scratch/fix-prisma/review/mut*` 副本，正本未动）

| 变异 | 静态套件 | 浏览器套件 |
|---|---|---|
| 去掉 `prMissingItems` 末尾 filter（`return items;`） | **2 failed**（`test_missing_items_filters_filled_entries`、`test_missing_items_only_returns_truly_missing`） | **红**：`deepEqual` 处 `[{empty:false,id:'prIncluded',invalid:false}] != []` |
| 去掉 `#prView` 的 `data-rf-verbatim` | **1 failed**（`test_prisma_view_marked_verbatim`） | **红**：`期望 Included，实际 [..."纳入","纳入"...]` |
| `prLocTpl` 整段回退为旧实现 | **1 failed** | 红（B 用例报「来源名 Included 被改写：· 纳入（数据库，n = 100）」） |
| 原样位索引写错 `[0]`→`[1]`（来源名不再原样、来源类型不再翻译） | **1 failed**（报「来源类型未本地化」） | 未跑（静态已足够判别） |
| 过度修复：`· {0}（n = {1}）` 标为 `[0,1]` 原样 | **1 failed**（预设理由不再本地化） | 未跑 |

**两处指定变异均变红，且方向正确。** 另有两条自选变异把「过度修复」和「索引写错」也覆盖住了。

### 测试判别力缺口（须修，低危）

| 变异 | 结果 | 原因 |
|---|---|---|
| 从 `verbatim` 表里**只删掉**「其他原因移除（n = {0}）：{1}」一条 | **静态 7 passed（未变红）** | `test_irl_prisma_wizard_static.py:177-180` 的 mock 词典只有 `['纳入', ['纳入','Included']]` 这个**正向**键，没有 `Included` 反向键，所以 `prLocArg('Included')` 返回原串，:198–207 的 `out.note` 断言恒真；`test_user_text_args_stay_verbatim`（:105-110）只 `assertIn` 了来源名模板，没 `assertIn` note 模板；浏览器套件 `LEGAL_FORM`（:37-47）里 `removed_other:0 / note:''`，也不碰这条。 |

最小修法（测试侧，两行）：在 static 的 mock `DICT` 加 `['Included', ['纳入', 'Included']]`，并在 `test_user_text_args_stay_verbatim` 的 `assertIn` 清单里补 `"其他原因移除（n = {0}）：{1}"`。这样删掉任一原样位都会红。

## 6. 其他观察（建议，不影响结论）

1. **随码说明/注释措辞**：`index.html:1370` 与 `docs/maintenance/...md:96-99` 把「排除理由」列为已被修好的用户文本，实际未修（见 2.3）。要么按 2.3 补实现，要么改措辞。
2. **测试覆盖缺口**：新浏览器套件只覆盖 `new` 模式的必填三态；更新综述与 DTA 三态（本次任务要点 4）无回归钉（我手测全通过，但无人守着）。建议在 cjs 里加两条小用例（切 `#prMode` 后复用现有断言）。
3. **D5-3 的交接文档落点**：LEDGER 要求「必须在交接文档（BACKEND_TO_FRONTEND.md）中写明」，本分支只新增了 `docs/maintenance/USER_REPORTED_PRISMA_FIXES_20261123.md`；`E:/mubi-reviewflow/out/release_plan/import-report-lifecycle-20261123/` 下仍是模板（07），全目录 grep 不到该说明。若计划在集成分支成稿时一并写入则无问题，**需主控确认**，否则属披露遗漏。
4. **测试默认产物路径**：`test_irl_prisma_wizard_browser.cjs:32` 默认 `D:/rf-irl-scratch/fix-prisma/bt/artifacts`（作者的草稿路径）。与既有 `report_evidence_browser.cjs:31`（`E:/uxt-r4-frontend/artifacts`）同风格，可用环境变量覆盖，属轻微可移植性瑕疵。
5. **GitNexus**：对四个内联函数 `impact` 均返回 `impactedCount:0 / risk:UNKNOWN`（索引不含 `index.html` 内联脚本），与作者报告「零覆盖」一致；`detect-changes -s compare -b 3083689` 返回 `No changes detected`（索引停在旧提交，前端符号不可见）。作者用源码普查替代，结论与本复审一致。
6. **`prMetaN` 空值语义**：空 → `num()` → `0` 发送（而非 `null`），R11 以 0 通过。既有行为，非本次改动引入，仅记录。

## 未覆盖范围

- 除 zh/en/ja 外的其余七种语言未在真浏览器逐语言目视（`prLocTpl` 行为由静态 node 回放 + 模板表覆盖）。
- 导出物未做逐字节 diff：只验证 `prSvgString()` 输出不含该属性/类名，PNG/PDF 走同一字符串路径（静态论证 + PNG canvas 生成成功）。
- 更新综述/DTA 三态为临时探针实测，**不是仓库内测试**（见 6.2）。
- `test_r10_u6_browser.cjs` 的 F66 既有红灯未复跑（与本次改动无关，作者已披露，基线逐字相同）。
- v2.1.5 服务器产物未验证（用户裁定不更新）。

## 亲跑命令（摘要，均 cwd=`D:/rf-irl-fix`，`-X utf8 -I -B`，独立 `TEMP/TMP/COBOOKSHELF_DATA_DIR`）

```bash
python -m pytest build/tests/test_irl_prisma_wizard_static.py -q -p no:cacheprovider           # 7 passed
python build/tests/report_evidence_instance.py --port 18797 --data-dir .../review/bt/data       # 后台
python build/tests/report_evidence_prep.py --url http://127.0.0.1:18797 --data-dir ... --session-out ...
REVIEWFLOW_PLAYWRIGHT=D:/rf-playwright/node_modules/playwright \
PLAYWRIGHT_BROWSERS_PATH=C:/Users/16073/AppData/Local/ms-playwright \
REVIEWFLOW_PRISMA_URL=http://127.0.0.1:18797 REVIEWFLOW_PRISMA_SESSION=... \
node build/tests/test_irl_prisma_wizard_browser.cjs                                             # ALL PASS (3)
# 变异：copies under review/mut*，删 A 修复 / 删 verbatim 属性 / 回退 prLocTpl / 错索引 / 过度修复
# 每个变异各跑一次 static（结果见 §5）；A、B 变异另起 18798 实例跑 cjs（均红）
```

实例已停止（`taskkill`，18797/18798 均返回 000），正本工作树 `git status --porcelain` 为空。
