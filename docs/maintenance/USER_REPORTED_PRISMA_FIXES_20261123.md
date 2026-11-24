# 用户临时报告的 PRISMA 向导两处缺陷修复（2026-11-23）

> **给前端验收者**：这两处是**用户 2026-11-23 在使用中临时发现、并临时授权修复**的线上缺陷，
> **不属于** `import-report-lifecycle-20261123` 三项任务书（导入更正/PRISMA 对账、分析代码与
> R 复算、检索质检 M1–M4）的范围。单独成文是为了避免前端团队误以为正在接入的页面被人乱改。
>
> 迁移号、API 契约、`detail.code` 错误信封、OpenAPI 均**无变化**；本次只改 `custom_frontend/index.html`
> 的展示层逻辑。服务器版 v2.1.5 **暂不更新**（不做热修分支），修复随新功能集成分支发出。
>
> 分支：`fix/irl-prisma-wizard-user-reported`（自基线 `3083689` 开出），两个缺陷各一个提交。

---

## 缺陷 A：「校验并生成流程图」永远提示「纳入研究数 · 未填写」

### 现象
在 PRISMA 页面把必填项填好（例如「纳入研究数 = 84」），点「校验并生成流程图」仍然弹出
「请先补齐以下内容（1 项）· 纳入研究数 · 未填写」，且请求根本没有发出。三种综述模式
（新综述 / 更新综述 / DTA）全部被拦。

### 根因
`prMissingItems()` 把每个必填字段**无条件** `push` 进清单，从不剔除已填项：

```js
for (const id of ids) {
  ...
  items.push({ id, label, empty: raw === '', invalid: raw !== '' && !input.checkValidity() });
}
```

而生成按钮的处理器把「清单非空」当作「有缺项」：

```js
const missing = prMissingItems();
if (missing.length) { prShowMissing(missing); return; }
```

于是已填字段（`empty: false, invalid: false`）也留在清单里 → 面板永远弹出，请求永远不发出。
面板对非 `invalid` 的项一律显示「未填写」，所以文案看起来像「字段没填」。

引入提交：`bfd0a72`（2026-11-02，r10 UX 批 F07）；存在于 v2.1.4、v2.1.5 与基线 `3083689`。
既有测试没拦住的原因：`test_r10_u6_browser.cjs` 的 F07 用例填完后只点「自动填充」并断言面板
隐藏（由 input 事件触发 `prClearMissing`），从未在填完后**再次点「生成」**。

### 改法（1 处，4 行）
`custom_frontend/index.html` 的 `prMissingItems()` 末尾改为只返回真正缺失或非法的项：

```js
return items.filter(item => item.empty || item.invalid);
```

**没有改动**生成入口的 `const missing = prMissingItems();` 与
`if (missing.length) { prShowMissing(missing); return; }` 两行原文——`test_r10_u6_contract.py`
的 F07 用例逐字钉住它们与「先清单、后逐项拦截」的次序。

「识别来源（至少一行，含来源名称）」的既有门槛保持不变：它作为 `empty: true` 的候选进入清单，
过滤后仍然保留。

---

## 缺陷 B：流程图左侧第三阶段标签显示「纳入 / 纳入」

### 现象
中文界面生成流程图后，左侧三个阶段标签本应是「识别 / Identification」「筛选 / Screening」
「纳入 / Included」，但第三个的英文行变成了「纳入」。

### 根因
页面语言引擎有一段 DOM 自动翻译（`index.html` 的 `MutationObserver`）：对新增文本节点查
词典，命中就把文本替换成当前语言。只有当祖先带 `translate="no"` 或 `data-rf-verbatim` 时
才豁免。

流程图 SVG 由 `prismaDotToSvg` 拼字符串生成，标签已由 `prLocDotLabel`（`PR_DOT_WHOLE` 规则）
**显式本地化**完毕，却没有被标记为原样文本。第三阶段的英文行 `Included` 恰好是词典键
（`research_trace_locale.js` 的 `["纳入","Included",…]` 与 `PRISMA_ROWS` 的
`["纳入\nIncluded","Included",…]` 撞键），于是被观察器回译成「纳入」；
`Identification` / `Screening` 不是独立词条，所以没事。

后端 DOT 输出本身正确（`coscreen/stats/prisma_form.py` 生成 `纳入\nIncluded`），**后端与词典均未改动**。

### 改法（1 处，HTML 属性 + 注释）
给流程图容器加原样文本标记：

```html
<div class="prisma-view" id="prView" data-rf-verbatim hidden></div>
```

**为什么标在容器而不用改 SVG 生成器**：`#prView` 里由 `prRenderResult()` 生成的全部内容
（SVG 图形 + 末尾一行的导出说明 `pv-cap`）都已显式本地化——SVG 文字来自 `prLocDotLabel`
（规则表本地化）或 `T()`，`pv-cap` 也是 `T()`。切换语言时 `prRefreshLangUI()` →
`prRenderResult()` 会用新语言**整段重绘**，不依赖自动翻译，因此标记容器不会让文案停在旧语言。
标记在容器上而不是 SVG 根上，也顺带覆盖了 `pv-cap`。

因为 `#prView svg` 正是 `prSvgString()` 导出的来源（`cloneNode` + 注入 `metadata`），
标记落在容器上**不进入导出的 SVG 文件**——导出物与修复前逐字节同构（除原有 `metadata`）。

### 顺带修掉的同机制问题：图中的用户文本
同一个 `prLocArg`（模板参数本地化）还有一条**更早**的改写路径：`prLocTpl` 对**每个**参数都过
一遍词典。用户来源名恰好等于词典键时（例如来源名叫 `Included`）会被译成「纳入」，
「其他原因移除」的备注同理。缺陷 B 的容器标记管不到这条路径（它发生在拼 SVG 字符串之前）。

于是把 `prLocTpl` 改为**按模板声明哪些参数位是用户文本**（原样输出），其余参数位保持既有
行为（受控词表：来源类型等仍随界面语言本地化）：

```js
const verbatim = {
  "· {0}（{1}，n = {2}）": [0],          /* 0=来源名称（用户自由文本）；1=来源类型（枚举） */
  "其他原因移除（n = {0}）：{1}": [1]     /* 1=其他原因备注（用户自由文本） */
}[tpl] || [];
```

### 排除理由：预设词表照旧翻译，自由文本一律原样
上一版把理由当成「受控词表」处理，但「排除理由」其实有两个来源，必须分开：

| 来源 | 判据 | 处理 |
|---|---|---|
| 页面下拉的预设理由（初筛 10 条 / 全文 11 条） | 值 ∈ 下拉 `<option value>` | **翻译**（沿用既有词典） |
| 用户在「排除理由」自由输入框填的文本 | 不在上述词表 | **原样** |
| 从「常用理由库」选择的理由（运行时注入 `data-library` option） | 带 `data-library` | **原样**（用户文本） |
| 任务指标导入带入的自定义 `exclusion_reason` | 不在词表 | **原样** |

预设词表**不另抄一份清单**：`prLocTpl` 直接取页面两个「排除理由」下拉的 `<option value>`
（`#ftReason option` 与 `#excReason option` 的**并集**；值都是中文源串，不随界面语言变）。
并集里排除三类非预设项：占位项（空值）、动作项 `__custom__` / `__save_reason__`，以及
运行时由「常用理由库」插入的 `data-library` 选项（属用户文本，必须原样）。取并集而不是
只取 `#ftReason`，是为了不依赖「全文下拉 ⊇ 初筛下拉」这一子集关系（该关系仍由
`build/tests/test_r9_lx_cross_boundary.py` 逐项钉住，但本地化判据不建立在它上面）；
日后改词表只改下拉，本地化判据不会与下拉分叉。

> 维护提示：预设集合在页面生命周期内只解析一次（缓存在 `prLocTpl.presets`）。若将来有代码
> 向下拉注入**不带** `data-library` 的选项，该文本会被当成预设词而永久参与翻译——此时需
> 清空 `prLocTpl.presets`（或改用 `data-library` 反选）。
>
> 已知限制：分流判据只能按**值**匹配下拉 `<option value>`（都是中文源串），存在固有歧义——
> 用户自由文本恰好与某条预设源串同文（如手输「研究设计不符」）会被按预设理由处理（随界面
> 语言翻译）；反之恰为某条预设的英文译名（如手输 `Study design mismatch`）时不在词表、
> 原样输出。这是「只能按值匹配」的边界，不是缺陷；目前没有按输入来源（下拉选择 vs 手输）
> 区分的可靠手段（下拉值与手输文本在表单里同形）。

同一个判据覆盖以下 5 个理由模板，另有来源名/备注 2 个无条件原样模板：

| 模板 | 用户文本参数位 | 处理 |
|---|---|---|
| `· {0}（n = {1}）`（初筛侧框） | 0 | 词表分流 |
| `{0}（n = {1}）`（全文侧框兜底） | 0 | 词表分流 |
| `初筛排除理由重复：{0}` | 0 | 词表分流 |
| `数据库列排除理由重复：{0}` | 0 | 词表分流 |
| `初筛排除理由第 {0} 行「{1}」n 需 ≥ {2}（当前 {3}）` | 1 | 词表分流 |
| `· {0}（{1}，n = {2}）` | 0（来源名） | 无条件原样 |
| `其他原因移除（n = {0}）：{1}` | 1（备注） | 无条件原样 |

其余参数位（计数、行号、来源类型枚举等）仍随界面语言本地化。用户自己填 `Included` /
`Other` / `数据库` 时，图中与错误提示里都原样显示。

---

## 怎么验证

### 浏览器（真 Chromium，隔离实例）
新增 `build/tests/test_irl_prisma_wizard_browser.cjs`：缺陷 A 的三态（新综述模式）＋
缺陷 B 的标签/用户文本断言，另加「更新综述」「DTA」各三态（必填已填应放行并真正生成 /
未填应列出对应字段 / 格式非法应提示格式不正确）。注意 DTA 的 `prMetaN` 是**选填**，
不在必填清单里。

1. 填齐必填项 → 缺项面板不得出现，且必须真正走到生成（`S.prLast.ok === true`、流程图可见）。
2. 反向对照：清空「纳入研究数」再点生成 → 面板必须列出「纳入研究数」，且不得进入生成。
3. 中文界面生成后，六个阶段 `tspan` 逐字为 `识别 / Identification / 筛选 / Screening / 纳入 / Included`，
   且来源名为 `Included` 的那行保持 `Included`（等一个宏任务让自动翻译观察器跑完再断言）。
4. 「其他原因备注」填 `Included`（词典键）→ 图中该行原样为 `Included`，不得变成「纳入」。
5. 预设排除理由（如「研究设计不符」）在英文界面仍译为 `Study design mismatch`；用户自定义理由
   （填 `Included` / `Other`）在中英文界面都原样。
6. 向 `#ftReason` 注入一条带 `data-library` 的常用理由库选项（值取词典键 `Included`）后生成，
   该行必须原样为 `· Included（n = 20）`——库理由是用户文本，不得被当作预设词翻译。

每条用例都自备状态（自己填表、自己生成），因此 `REVIEWFLOW_PRISMA_ONLY=<子串>` 单独跑
任意一条都必须通过（逐条取证时不必先跑全量）。

```bash
# 起隔离实例（被测工作树）→ 备会话 → 跑
python build/tests/report_evidence_instance.py --port 18790 --data-dir <草稿>/data
python build/tests/report_evidence_prep.py --url http://127.0.0.1:18790 --data-dir <草稿>/data --session-out <草稿>/session.json
REVIEWFLOW_PLAYWRIGHT=<playwright 模块> PLAYWRIGHT_BROWSERS_PATH=<浏览器缓存> \
REVIEWFLOW_PRISMA_URL=http://127.0.0.1:18790 REVIEWFLOW_PRISMA_SESSION=<草稿>/session.json \
node build/tests/test_irl_prisma_wizard_browser.cjs
```

### 静态/契约 + 纯 JS 单测
新增 `build/tests/test_irl_prisma_wizard_static.py`（9 项）：钉住 `prMissingItems` 的过滤、
生成入口那两行原文不变、`#prView` 的 `data-rf-verbatim`、语言引擎确实识别该属性，并用 node
抽取真实函数在**中英两种界面语言**下回放：

- `prMissingItems`：已填齐 → 空清单 / 清空 → 只列该项 / 非法 → 列 invalid / 无来源 → 列来源；
- `prLocTpl`：每个声明为原样的模板都有存在性断言（少一条即红）；mock 词典同时登记正向键与
  反向键（`Included`、`Other`），因此「删掉某个原样声明后断言会不会恒真」这类缺口被堵住；
  预设理由仍翻译、自定义理由（含 `Included`/`Other`）在 zh 界面也原样；
- `prLocTpl` 的预设词表解析：普通预设项进入词表并照旧翻译，而带 `data-library` 的常用理由库
  选项（即使值等于预设源串）必须被排除、原样输出；占位项与 `__custom__` 动作项也不得进入词表；
- 一致性守护：`prLocTpl` 里 `reasons` 分流表的每个模板串必须能在 `PR_MSG_RULES` /
  `PR_DOT_LINES` 中找到逐字一致的条目（只改一边的标点即红），并反向钉住三条校验文案模板
  仍在 `PR_MSG_RULES` 中。

### 回归
`test_r10_u6_contract.py`、`test_r10_u1_static_gates.py`、`test_r10_u3_static_gates.py`、
`test_r9_l7c_static_gates.py`、`test_r7_frontsec_fixes.py`、`test_r13_import_counts_static.py`、
全部 `test_prisma_*.py` 与 `test_r8b_fl7_prisma_*.py` 逐文件通过；`test_r10_u6_browser.cjs` 中
与本修复相关的 F07 用例通过。

（`test_r10_u6_browser.cjs` 的 F66 用例在本环境既有失败——`#mp-screen-link` 位于默认折叠的
「文献工具」组内，测试未先展开即点击。基线 `3083689` 上失败方式与逐字日志一致，与本次改动无关。）

---

## 对前端团队正在接的页面有什么影响

- **无 API/契约变化**：没有新端点、没有改 `detail.code` / `detail.params`、没有改响应字段。
- **无迁移**：`workflow_migrations` 号段未被占用。
- **改动面**：仅 `custom_frontend/index.html` 三处（`#prView` 容器属性、`prMissingItems` 返回、
  `prLocTpl` 参数规则及配套注释）+ 两个测试文件 + 本文档。
- **用户可见行为**：PRISMA 生成按钮恢复可用；中文界面流程图阶段标签正确；图中来源名、移除备注
  与**非预设的排除理由**（含校验提示里的理由）不再被词典误译，预设理由仍随界面语言翻译。
  其余页面与交互未变。
- **`?v=` 令牌**：`index.html` 自身不需要令牌（令牌只用于它引用的外部 JS/CSS），本次未新增或
  修改任何外部引用，因此 `MM5-01` 计数守卫不受影响。
