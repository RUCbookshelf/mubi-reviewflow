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
行为（受控词表：来源类型、预设排除理由等仍随界面语言本地化）：

```js
const verbatim = {
  "· {0}（{1}，n = {2}）": [0],          /* 0=来源名称（用户自由文本）；1=来源类型（枚举） */
  "其他原因移除（n = {0}）：{1}": [1]     /* 1=其他原因备注（用户自由文本） */
}[tpl] || [];
```

十个初筛预设排除理由（人群不符、干预不符、…、非实证研究）**仍是词典键**，这十项保持原样
本地化；只有自由文本位置改为原样输出。

---

## 怎么验证

### 浏览器（真 Chromium，隔离实例）
新增 `build/tests/test_irl_prisma_wizard_browser.cjs`，三条断言：

1. 填齐必填项 → 缺项面板不得出现，且必须真正走到生成（`S.prLast.ok === true`、流程图可见）。
2. 反向对照：清空「纳入研究数」再点生成 → 面板必须列出「纳入研究数」，且不得进入生成。
3. 中文界面生成后，六个阶段 `tspan` 逐字为 `识别 / Identification / 筛选 / Screening / 纳入 / Included`，
   且来源名为 `Included` 的那行保持 `Included`（等一个宏任务让自动翻译观察器跑完再断言）。

```bash
# 起隔离实例（被测工作树）→ 备会话 → 跑
python build/tests/report_evidence_instance.py --port 18790 --data-dir <草稿>/data
python build/tests/report_evidence_prep.py --url http://127.0.0.1:18790 --data-dir <草稿>/data --session-out <草稿>/session.json
REVIEWFLOW_PLAYWRIGHT=<playwright 模块> PLAYWRIGHT_BROWSERS_PATH=<浏览器缓存> \
REVIEWFLOW_PRISMA_URL=http://127.0.0.1:18790 REVIEWFLOW_PRISMA_SESSION=<草稿>/session.json \
node build/tests/test_irl_prisma_wizard_browser.cjs
```

### 静态/契约 + 纯 JS 单测
新增 `build/tests/test_irl_prisma_wizard_static.py`（7 项）：钉住 `prMissingItems` 的过滤、
生成入口那两行原文不变、`#prView` 的 `data-rf-verbatim`、语言引擎确实识别该属性，并用 node
抽取真实函数回放「已填齐 → 空清单 / 清空 → 只列该项 / 非法 → 列 invalid / 无来源 → 列来源」，
以及 `prLocTpl` 保留用户文本但本地化受控词表。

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
  `prLocTpl` 参数规则）+ 两个新增测试文件 + 本文档。
- **用户可见行为**：PRISMA 生成按钮恢复可用；中文界面流程图阶段标签正确；图中来源名/移除备注
  不再被词典误译。其余页面与交互未变。
- **`?v=` 令牌**：`index.html` 自身不需要令牌（令牌只用于它引用的外部 JS/CSS），本次未新增或
  修改任何外部引用，因此 `MM5-01` 计数守卫不受影响。
