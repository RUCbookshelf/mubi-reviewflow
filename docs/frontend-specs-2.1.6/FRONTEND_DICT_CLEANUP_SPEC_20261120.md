# 前端规格八：词典冲突清理 — 2026-11-20（随七规格交接）

## 背景（现状即安全）

custom_frontend 词典共 **121 条"措辞类"重复注册**（同一中文串在多个 *_locale.js 各注册一份、措辞略有出入）。控制台会逐条 `[RFLang] 词典键/槽位冲突` 告警（后注册者胜）。**概念级冲突=0、生效结果被 `build/tests/test_r7_frontsec_fixes.py::DictionaryConceptConflictTests` 钉子精确锁死（121=白名单登记数）**——界面无任何用户可见问题；此任务 purely 消除告警噪音+统一措辞+少量术语裁定。

## 工作项

### 1. 机械统一（约 116 条，零用户可见变化）
- 工具：跑 `_replay_dictionary()`（test_r7_frontsec_fixes.py）取得 121 键清单与胜者行；将各文件中同键的败者行改为与胜者行**完全一致**（逐语言槽位对齐）→ 告警归零
- 完成后：`WORDING_ALLOWLIST` 清空、`EXPECTED_WORDING_CONFLICT_COUNT` 下调至 0、钉子测试绿
- 同类"措辞孪生"（en 相同仅外语槽差异）按 MM9-17 口径不告警，可顺手统一也可不动

### 2. 五条术语裁定（**用户已裁 2026-11-20：均按建议**；会改变个别外文显示）
| 中文串 | 选项 A | 选项 B | **裁定** |
|---|---|---|---|
| 合并分析 | Meta-analysis | Synthesis | **Meta-analysis**（"综合/Synthesis"场景如需另立中文源串） |
| 对照组总人数 | Control total | Control total people | **Control total people** |
| 留一法分析 | Leave-one-out | Leave-one-study-out | **Leave-one-study-out** |
| 批注面板已收起 | Notes panel collapsed | Annotations panel closed | **Annotations panel closed** |
| 单组总人数 | Group total | One-group total | **Group total** |

### 3. 槽位冲突（约 8 条，随 1/2 联动消除）
同外文串承载两个概念（如 fr"Méta-analyse"同载"合并分析/Meta 分析"）——1/2 完成后自然消解；若残留则说明确有两个概念共用一个外文译名，需改译名。

### 4. 控制台降噪（可选，index.html register 函数一处）
告警改为聚合一行的摘要（如 `[RFLang] 词典冲突 N 条（详见文档）`），保留 dev 可查全量。注意保持钉子测试对 conflictKeys 的计算口径不变（只改打印方式）。

### 5. 版本令牌（必做）
涉及 index.html 与改动的 *_locale.js 一律 `?v=` 提升（MM5-01 门会逮工作树变更未 bump）。

## 验收
- `_replay_dictionary()` conflictKeys = 0（或仅剩裁定后保留的已登记项）
- 钉子测试 `DictionaryConceptConflictTests` 全绿（计数同步更新）
- 控制台打开无刷屏告警
- 十语切换抽查改动词条显示正确

---

## 附：盲裁决卡显示边界（用户裁定 2026-11-20）
- 盲裁决阅读卡**不渲染**两位筛选员的排除理由（盲到底）；现状已合规，此条为显式约束防止未来误加。
- 卡上仅显示：文献信息+摘要（r16）+仲裁员自己的理由输入框（仅排除必填——用户裁定维持现状）。
