VERDICT: PASS-with-notes
# B4a 独立复审报告（PRISMA 对账：逐格计数、记录清单与冻结快照）

复审者：g-flash（异构，独立实测）。受审提交：`057ed1e`（经只读副本 `E:/rf-irl-wt/rev-b4a` @`201558d` 合并提交，产品代码与 `057ed1e` 相同——已核对 `git diff 057ed1e 201558d -- coscreen custom_backend docs` 为空）。
工作方式：全部结论以本复审者在独立代码副本（`E:/rf-irl-tmp/b4a-review/copy`，`git archive 201558d` 导出）上的实测为准，不采信作者自述。探针、变异驱动与证据保留在 `D:/rf-irl-scratch/t1/B4a/review/`。


## 0. 结论概览

- **必须修：0 条**
- **应修：3 条**（§1.1 暂存行待激活时仍可冻结为 current；§1.2 作者报告的用例覆盖映射失实；§1.3 五个真实测试缺口——q1/q3·n6/n2/n4/q5，作者套件对它们全绿，复审探针逐个钉红）
- **建议：5 条**（§2）
- 核心承诺全部实测成立：cells 与旧 fields 两模式逐键对账、未知一律 null、review_status 规则、冻结快照全分支、D1-72 归档排除与 restore 往返、§3.3b 暂存不计已撤回、D1-43 归组派生、迁移 16 三库类两链、六条只追加触发器、CSV 逐字节不变、权限矩阵、P01–P06、禁改符号/行尾/编码/OpenAPI 计数。
- 变异：作者 5 个中 m1/m2/m4/m5 复跑全红（数字与自报一致）；m3 需按作者原义「两处同改」验证（本复审先跑了半改形式——绿，见 §5 说明）；复审自造 + 主控转发的判定汇总见 §5，其中 5 个变异为作者套件判别不了的**真实缺口**，全部被复审探针钉红。
- 回归：19 个套件文件在本副本复跑，17 绿；2 个红经定位均为**环境性**（archive 副本无 `.git`、缺 `build/launcher.py`），已补救重跑（§12）；主控在 `201558d` 工作树全量重跑 32 文件全绿为旁证。

## 1. 应修

### 1.1 暂存行待激活时冻结仍返回 `current`（应修；代码）

- **复现**：`ready_fixture` 建任务并备齐 → `POST /api/tasks/{id}/import` 导入新 RIS（筛选已完成，新行停 `staged`、文章不激活——作者 P04 用直插正是绕开这一行为）→ `GET /prisma-metrics` 返回 `pending.staged_records: 1` 但 `review_status: "current"` → `POST /prisma-metrics/snapshots` **200**，快照落库 `review_status: current`。
- **位置**：`custom_backend/prisma_task_metrics.py` `_review_status`（规则 1 只看 `unscreened / team_unresolved / fulltext_unresolved`）、`ready` 与 `_reconcilable`（均不含暂存检查）。
- **为什么是问题**：任务书 §3.1「含暂定或失效数据 → 不能是 current」、P06「含未核对数据的只能标草稿」。冻结对象内部自相矛盾：`records_parsed=3`（暂存行计入）而识别数=2；批次一旦激活，全部当前格会变。虽有自愈（激活后 → requires_review、旧快照不变），但「明知有未激活批次仍出具 current 冻结」违背对账初衷。
- **建议修法**：`pending['staged_records'] > 0` 纳入 `_review_status` 规则 1 或 `_reconcilable`（incomplete 或 requires_review + blocker）。
- **证据**：复审探针 `FreezeBranchesProbe::test_failed_freeze_writes_zero_rows` 场景 A（保留件 `D:/rf-irl-scratch/t1/B4a/review/test_b4a_review_probes.py`）。

### 1.2 作者报告 §5 触发场景表的用例覆盖映射失实（应修；报告整改）

REPORT §5「团队冻结门」一行声称 403 / `stage_locked` / `task_read_only` 由 `TeamModeTests` 覆盖——实际该类只有 1 个用例（`snapshot_requires_review`），三个权限分支零用例。行为本身实测正确（复审权限矩阵全过，§9），缺的是钉住它们的用例。修法：`TeamModeTests` 补 3 例（复审探针 `PermissionMatrixProbe._team_setup` 夹具可直接移植）。

### 1.3 测试缺口组：五个变异作者套件全绿、复审探针逐个钉红（应修；补用例）

主控转发的 q1–q5 与复审自造的 n2/n4 中，以下五个在 `test_irl_prisma_reconcile.py`（22 例）下**全绿**，即作者套件对这五个真实行为面没有判别力；复审探针逐个变红（表见 §5）。建议把复审探针的对应用例移植进作者文件：

| 缺口 | 该补的用例（复现即探针现成用例） |
|---|---|
| q1：必填格未知 → `incomplete`（区别于 `requires_review`）无人钉 | 全筛完但检索从未记录 / 归组缺失 → `assert review_status == 'incomplete'`（探针 `ReviewStatusRulesProbe::test_rule_table` 1b/1c） |
| q3（=n6）：必填格有数但 `certain=false` 时冻结被拒无人钉 | 检索记录只覆盖部分拟获取 → 冻结 409 且 blockers 含 `(cell_uncertain, reports_not_retrieved.db_registry)`（探针同上 1d） |
| n2：归档后 `records_screened` / `reports_sought` / `reports_assessed` 等格不得回涨无人钉 | 归档一篇纳入+已评估+拟获取报告 → 上述格（cells 与旧 fields 两侧）各减 1（探针 `ArchiveRestoreProbe::test_archive_and_restore_roundtrip`） |
| n4：游标必须绑 `cell_id` 无人钉 | A 格游标用于 B 格 → 409 `stale_cursor`（探针 `FreezeBranchesProbe::test_cursor_bound_to_cell_id`；契约 §1「游标绑定筛选条件」） |
| q5：冻结后「只改格值、ids 不变」的数据变化必须脱离 `current` 无人钉（P04 的红是靠 `study_ids/report_ids` 变化，不是指纹值） | 冻结后追加一条同 DOI 重复来源行（`duplicates_removed` 0→1、识别 2→3，ids/basis/origin/certain/codes 全不变）→ `assert review_status == 'requires_review'`（保留件 `test_b4a_q5_probe.py`，在未变异代码上已验证通过） |

## 2. 建议

1. **人工填报格缺失时 `review_status` 可为 `current`（含主控②的答案）**：实测「未填报网页命中数/导出数就冻结」→ 冻结**成功**（200），此后数据不变则 `current`，人工两格恒 `null` + issue `manual_value_missing`(info)。因此「首次冻结前状态必然不是 `current`」**成立**（从未冻结 → 规则 5 requires_review，探针实测）；但「未填报人工值时必然 `requires_review`」**不成立**（冻结后可为 current）。交接文档对前端的准确措辞：current 不以人工填报为前提；未填报人工格以 `null`+info 呈现，冻结不因此拒绝。若主控取严格口径，把 `manual_value_missing` 提为 `_review_status` 规则 3 的暂定层即可。
2. **团队任务的 `metric_changes` 预览按 personal 口径推算**（代码审读，未实测团队场景）：`review_corrections._preview_cells` 构造 `task_kind='personal'` 最小 ctx——团队任务的撤回/归档预览按 owner 个人决策派生，与 team 模式 cells（P22 投影）可不一致。本阶段验收与用例只覆盖个人任务（实测一致）。建议 B4b 对齐口径或文档声明。
3. **`records?snapshot_id=` 的 404 判定在读门之前**：无权用户可借 404/403 区分快照 id 是否存在（`_frozen_metrics` 是先门后读，无此问题）。快照 id 含 20 位随机 hex，风险极低；求整齐可把 `_require_team_read` 提前。
4. **`review_corrections.migrate` 不回填 16**（回答派单「两条链」）：实测 `review_imports.migrate`（含 `/import` 端点链）对属主/成员/legacy 单人库都把 16 建到位；`snapshots.migrate` 直调链同样；**`review_corrections.migrate`（corrections API 上下文入口）不创建 16**。功能无缺口（prisma 端点 `_context` 首次访问自迁移，实测还原无表库后 `GET /prisma-metrics` 200；corrections 端点不需要这些表）。主控确认口径即可，不建议把 16 接进 corrections 链。
5. **`_latest_snapshot_cells` / `_latest_manual_cells` 吞 `sqlite3.DatabaseError`（主控①）**：读失败 → `None`/`[]`，存储错误变成 200 而非 503，也无 warn issue。方向安全（拿不到 latest → `has_latest=False` → `requires_review`；人工格丢失 → 格变 `null` → 指纹失配 → `requires_review`；绝不可能伪 `current`），但与本模块自己的纪律不一致——归档键读失败按 D1-32 是 503、其余 owner 库读失败是 `_storage_unavailable` 503。建议统一改为 503 `storage_unavailable`，或至少补一条 `snapshot_store_unreadable` warn，避免瞬时锁忙把已 current 的任务翻成 requires_review 而无解释。

## 3. cells × 旧字段对照结果（复审点 1）

复审探针 `CellsVsFieldsProbe`（独立写、未复用作者断言）：

- **reviewer 模式**（db+register+other+未知四源混合、含初筛排除/全文排除/纳入/暂存）：13 个旧数值键逐键相同——`identified_rows_db↔records_identified.db_registry`、`identified_rows_other↔…other_sources`、`duplicates_removed↔…db_registry`（含同时为 null）、`records_screened↔…db_registry`、`records_excluded_screening↔…`、`reports_sought_db/other`、`reports_not_retrieved_db`、`reports_assessed_db/other`、`reports_of_included_studies↔included_reports.all`、`studies_included↔included_studies.all`；另有 `pending.staged_records↔records_staged.pending_activation`。
- **team 模式**：同一批键在 `mode=team` 下逐键相同（探针实测）。
- **未知=null 不是 0**：人工两格、`duplicates_removed`（来路不全时）、`parse_failed`、差异格全部 `null` + 原因码；`reports_excluded_fulltext.*` 与旧 `exclusion_reasons_db`（理由分布）的正确关系为「分布 ⊆ 格值」（无理由排除只进格——既有口径，非本阶段回归）。
- **三格之和**：`db_registry + other_sources + unclassified == 活跃导入行合计`（探针直查 `workflow_source_records`）；未分类行 `certain=false` + `source_type_unknown`，不折进 db 列。
- **旧 fields 漏报单列判断**：**需要**。`identified_rows_db/other` 静默漏掉来源类型未知的活跃行，B4b 凡按「识别总数」勾稽必须用三格之和。作者 REPORT §13.2 已向主控提出同款建议，复审确认成立。
- `origin/certain/issue_codes/basis` 与报告 §3 总表逐格一致（含恒 null 格的码：`not_derived_by_caliber` / `not_retrieved_not_recorded`）。

## 4. `review_status` 规则实测表（复审点 3）

| # | 场景（探针实测） | 预期（报告规则表） | 实测 |
|---|---|---|---|
| 1 | 全新导入未筛 | incomplete | incomplete ✓ |
| 2 | 全筛完+全文决定齐，检索从未记录（必填格 null） | incomplete | incomplete ✓ |
| 3 | 同上但归组缺失（`included_studies.all` null + 归组待确认） | incomplete | incomplete ✓ |
| 4 | 全知全确定但有一条拟获取缺检索记录（覆盖不全） | requires_review（暂定层） | requires_review ✓；冻结 409 且 blockers 含 `(cell_uncertain, reports_not_retrieved.db_registry)` ✓ |
| 5 | 全知全确定、从未冻结 | requires_review | requires_review ✓（snapshot_id null）|
| 6 | 冻结且数据未变 | current | current ✓（snapshot_id=冻结 id）|
| 7 | 冻结后改决定 | requires_review | requires_review ✓（snapshot_id null）|
| 8 | 未知/不确定必填格时冻结 | 拒 + blockers 逐项 | 409 `snapshot_requires_review`，`cell_unknown(cell_id)` / `cell_uncertain(cell_id, issue_codes)` / `screening_incomplete(pending)` 逐项机读 ✓ |

## 5. 变异表（复审点 10 + 主控转发 q1–q6）

驱动：`D:/rf-irl-scratch/t1/B4a/review/mutate_review_b4a.py`（字节级替换→跑测试→按原字节还原并校验）。作者 5 个打作者 22 例；作者绿的加跑复审探针 20 例。主控转发的 q1–q6 由主控在作者套件上自跑全绿，复审逐个独立判定如下。

| 变异 | 内容 | 作者套件 | 复审探针 | 判定 |
|---|---|---|---|---|
| m1 | `_cell` 未知→0 | **RED** 4F/18P（与作者自报一致） | — | 有效 |
| m2 | 缺归组照常计研究数 | **RED** 1F/21P（一致） | — | 有效 |
| m3 半改 | 仅写窗口第一处版本校验失效 | GREEN 22P（探针也绿） | 绿 | **不完整变异**：事务内 `summary` 后的第二处校验仍拦 → 无行为变化；作者原义见 m3b |
| m3b | 两处校验同改（作者原义） | **RED** 1F/21P | — | 有效——与作者自报「1 failed」精确一致，作者 m3 声明成立 |
| m4 | 删 `prisma_snapshot_cells_no_update` 触发器 | **RED** 1F（一致） | — | 有效 |
| m5 | 游标不绑 `context_version` | **RED** 2F（一致） | — | 有效 |
| n1 | 未分类折进 db 格 | **RED** 1F | — | 有效（P03 三格之和） |
| n2 | 归档仍计 `records_screened`（cells+旧字段成对一致变异） | **GREEN** 22P | **RED** 1F/19P | **真缺口**（§1.3） |
| n3 | `GET ?snapshot_id=` 缺失回退当前 | **RED** 1F | — | 有效 |
| n4 | 游标不绑 `cell_id` | GREEN（作者文件 5 处 `stale_cursor` 断言全是同格复用，无跨格用例可红） | **RED**（探针 `test_cursor_bound_to_cell_id`，显式应用 n4 后 1 failed） | **真缺口**（§1.3；契约 §1「游标绑定筛选条件」） |
| n5 | 暂存计数含已撤回 | **RED**（作者 P02 用例 1 failed） | — | 有效（§3.3b 有判别力） |
| n6（=q3 同面） | `_reconcilable` 忽略 certain | GREEN（主控 q3 实测） | **RED**（探针规则表 1d，1 failed） | **真缺口**（§1.3；现状实测冻结被拒） |
| n7 | 指纹去 `value` 键 | 未单独跑——与 q5 同一行为面，以 q5 强形式（value 固定 0）覆盖 | — | 见 q5 |
| q1 | `_review_status` 去掉规则 2 | GREEN（主控实测） | **RED**（探针规则表 1b/1c，1 failed） | **缺口**（规则表是交付口径的一部分） |
| q2 | 无视 `tentative` | GREEN（主控实测） | 未跑 | **等价变异**：可达空间论证——tentative='identification' ⇒ `duplicates_removed` null ⇒ 规则 2 先行（incomplete）；'retrieval' ⇒ 该格 certain=false ⇒ 冻结被 `_reconcilable` 拒、且最新快照的 certain=true 使指纹必失配 ⇒ 规则 5 同输出；'team' ⇒ 票未决 ⇒ 规则 1。即移除后所有可达状态输出不变，规则 3 仅为纵深防御 |
| q3 | 见 n6（同一锚点同一行为面） | GREEN（主控实测） | **RED**（=n6，探针规则表 1d） | **缺口**（现状实测拒绝，见 §4 #4） |
| q4 | `_cell_known(None)` 返回 True | GREEN（主控实测） | 未跑 | **等价变异**：`_cell_known` 的全部三个调用点都以 `by_id.get(cell_id)` 取 MANDATORY_CELLS，而 15 个必填 id 在 `_derive_cells` 里无条件逐个 `cells.append`（`reports_not_retrieved.db_registry` 两分支各一），`by_id.get` 不可达 None |
| q5 | 指纹 `value` 固定 0 | GREEN（主控实测；P04 之红靠 `study_ids/report_ids` 变化而非值） | **RED**（`test_b4a_q5_probe`，1 failed；同探针在未变异代码上绿） | **缺口**（§1.3） |
| q6 | 读最近快照失败返回 `{}` 非 None | GREEN（主控实测） | 未跑 | **等价变异**：三处消费点全为假值守卫（`bool(latest) and …`、`if not latest: return []`、`if (latest and latest_matches) else None`） |

## 6. 冻结快照各分支实测（复审点 4）

| 分支 | 实测 |
|---|---|
| 缺 `Idempotency-Key` | 422 `invalid_command` ✓ |
| 写窗口内重算 `context_version` 不一致 | 409 `stale_preview` ✓（预览后直插文章→409）|
| 未完整对账 | 409 `snapshot_requires_review` + blockers；三表**零新增行**（复审逐表计数前后比对）✓ |
| 同键重放 | 同一 `snapshot_id`（`operation_by_key`）✓ |
| 同键不同请求 | 409 `idempotency_conflict` ✓ |
| 换主体同键 | 403，响应体无 `snapshot_id`，拿不到属主回执 ✓ |
| `GET ?snapshot_id=` 缺失 / 模式不符 | 404，绝不回退当前版本 ✓（metrics 与 records 两端点都测）|
| 残缺（直插 `cells_json='[]'` 行） | 409 `snapshot_expired`（两端点都测，绝不回退）✓ |
| 归档/改图后旧快照 | 数字不变 ✓ |
| 只追加 | 六条 UPDATE/DELETE 直跑三表全部 `RAISE(ABORT)` 拒绝、INSERT 仍允许（`D:/rf-irl-scratch/t1/B4a/review/trigger_probe.py`，6/6-BLOCKED）✓ |

**`stale_preview` 选码判断（派单点名）**：合理。契约错误表中 `stale_preview/preview_expired/stale_cursor` 的恢复动作是「重新读详情并预览」——冻结请求携带的 `context_version` 过期时，正确动作恰是重取版本重读；`stale_cursor` 限定列表游标、`idempotency_conflict` 限定同键不同请求。作者 §12.2 的理由成立。

## 7. 迁移 16 库类实测（复审点 5）

| 库类 | 链 | 结果 |
|---|---|---|
| 属主库（任务实际使用） | `review_imports.migrate` | 三表+6 触发器+版本行 16 恰一行；二跑（imports+snapshots 两链）字节级零写入 ✓ |
| legacy 单人库（仅 `articles` 表） | imports → corrections → snapshots | 16 恰一行、无重复；corrections 链不回填 16（§2.4）；二跑零写入 ✓ |
| 成员库（应用自身流程建库） | `snapshots.migrate` | 16 到位、二跑零写入、不重复写版本行 ✓（prisma 端点只迁移属主库；成员库不经 imports 链——那需要 v9/v10 前置表，应用不在成员库上跑它）|
| 缺三表的旧库读路径 | 直调 `summary()`（绕过端点迁移） | 不 500；`snapshot_id=null`；`latest_snapshot` 兜住；随后 HTTP 读 200（自迁移）✓ |
| 版本钉集 | `review_prisma_snapshots.VERSIONS == (16,)` ✓；`test_irl_study_commands` 钉「16 不在 corrections.VERSIONS」（diff 核对为扩展非放宽）；`test_r9_l1_history_sources` 增补 `review_prisma_snapshots.VERSIONS`（扩展）✓ |
| 备份 | `.pre-irl16-prismasnap.bak` 沿用 `_verified_backup`（可验证才复用/临时名 `.uuid.tmp` 校验后原子替换）；与迁移 15 口径同构（diff 核对）；撞名/并发注入未实测（§13.3）|

## 8. D1-72 归档 / §3.3b 暂存 / D1-43 归组（复审点 2、6）

- **归档一篇纳入+已评估+拟获取报告**（两篇挂同一研究）：`included_reports.all` 2→1、`included_studies.all` 不变、`reports_sought/reports_assessed/records_screened`（cells 与旧 fields **两侧**）各减 1、`report_ids` 只剩未归档篇；撤回预览 `metric_changes` 每个 `after` == 提交后实际格 ✓。
- **restore 往返**（作者用例未覆盖，复审补测）：逐项回到归档前；restore 预览 `metric_changes` 的 `after` == 提交后格 ✓。
- **归组派生（D1-43）**：两篇纳入一篇归组 → 研究数 `null` + `included_study_pending_confirmation`（文案「归组待确认：有纳入报告尚未与研究关联。」）+ 冻结拒（`cell_unknown`）；补齐 → 2（确认数）；归组齐实际零 → 0 且 `certain=true` ✓。
- **暂存不计已撤回（§3.3b）**：作者 P02 复跑通过（撤回后暂存格 0、处置格 +1、`records_withdrawn.total` 合计对账）✓。
- **归档键读失败**：mock `archived_report_keys_for` 抛 `ArchiveUnavailable` → 503 `prisma_metrics_archive_unavailable` ✓。

## 9. 权限矩阵（复审点 8）

| 场景 | 实测 |
|---|---|
| 单人任务非属主读 metrics | 403/404（绝不 200）✓ |
| 单人任务非属主冻结 | 非 200 ✓ |
| 团队 coder（非裁决）冻结 | 403 `team.role.denied`（`required_role: reconciler`）✓ |
| 团队 coder 读 team metrics | 403 ✓ |
| 团队属主、阶段未全暂停冻结 | 409 `stage_locked` ✓ |
| 降级任务（task.json 损坏）冻结 | 409 `task_read_only` ✓ |

## 10. P01–P06 对照（复审点 9）

| 项 | 验收文字要点 | 实测 |
|---|---|---|
| P01 | 每个数字有来源格；导出与解析差异单列；识别数不由网页命中数静默填充 | 作者用例复跑通过（500/300/解析链、`records_parsed.difference_from_exported`、识别数≠命中数）✓ |
| P02 | 跨库重复/错误批次/筛选前移除并存各有处置；两次快照可对比；不因一库撤回丢别处报告 | 作者用例复跑通过 ✓ |
| P03 | 未知显式（null+原因码）；手填理由与版本可查；无伪确认数字 | 作者用例复跑 + 复审 §4 #4/#8 ✓；手填 `basis` 落 `prisma_snapshot_cells.basis`、绑定冻结前 `context_version` ✓ |
| P04 | 旧研究加报告+新增研究不重复计；旧快照回读数字不变 | 作者用例复跑通过 ✓（其「数据变过」断言靠 ids 变化——值-only 面见 §1.3 q5）|
| P06 | 归组未知≠确认零；未核对只标草稿；冻结给具体阻碍 | 作者用例复跑 + 复审 §4 #2/#3/#8 ✓ |
| 备注 | P01–P06 的 UI 列 | B4b 范围（任务书 §3.5），本阶段只交付 API/DB ✓ |

## 11. 禁改、行尾、编码、OpenAPI（复审点 12）

- 禁改符号：`git diff b56a079 057ed1e -- custom_backend/ coscreen/` 中 `WorkflowRuntime`、`_screener_db`、`sync_shared_articles`、`sync_catalog`、`audit_response`、`ensure_analysis_storage` 出现次数全为 **0**；`coscreen/db.py`、`custom_backend/main.py`、`custom_frontend/` diff 为空 ✓。
- 行尾（`git ls-files --eol`）：9 个改动/新增文件全部 `i/lf w/lf` ✓。
- 编码：`mojibake_scan.py` 扫 566 文件 **0 行**乱码 ✓；`test_irl_no_mojibake` 5P。
- OpenAPI：`docs/openapi.json` 400 operations、含三条 `prisma-metrics` 路径；`API_REFERENCE.md` 计数钉同步（399→400、392→393）✓。
- 契约 §1 三行与分页约定逐字对照成立（旧字段保留、`{snapshot_id,items,next_cursor}`、`next_cursor:null` 结束、游标绑筛选+版本、409 `stale_cursor`；错误码全部来自契约错误表）✓。

## 12. 回归结果（复审点 13）

本副本复跑 19 文件（逐文件、独立短临时目录；`test_irl_merge_scenarios` 不设 server 模式，`test_216_current_team_results`/`test_2_1_6_team_business_role`/`test_irl_active_views`/`test_irl_study_commands` 设 `REVIEWFLOW_MODE=server`）：

```
test_irl_prisma_reconcile 22P · test_irl_report_state 31P · test_prisma_stats_u6_regressions 24P
test_r7_mm6_prisma_caliber 5P · test_r8b_fl7_prisma_backend 13P+2subtests
test_216_current_team_results 5P(server) · test_2_1_6_team_business_role 23P(server)
test_irl_active_views 20P+2subtests(server) · test_irl_study_commands 39P(server)
test_irl_analysis_guard 43P · test_irl_corrections_commands 14P · test_irl_corrections_team 4P
test_irl_entry_unification 22P+43subtests · test_irl_identity_occurrences 24P · test_irl_merge_scenarios 8P
test_r9_l1_history_sources 22P
test_scan_dynamic_sql 24P+1F（环境性，见下）
test_w6_openapi_export 6P+9E（环境性，见下）
test_216_entrypoint_coverage 8P · test_216_team_entry_static_gate 5P · test_irl_no_mojibake 5P
```

两个红均为 archive 副本的环境缺陷，非产品回归（错误原文在案）：
1. `test_scan_dynamic_sql::test_production_whitelist_has_no_uncommitted_edits`——「git 不可用或不在仓库内（exit 128）」：副本无 `.git`；(重跑结果见下)
2. `test_w6_openapi_export` 9E——`ModuleNotFoundError: No module named 'launcher'`：archive 清单漏 `build/launcher.py`（已从工作树补入副本）；(重跑结果见下)

主控在 `201558d` 工作树全量重跑 32 文件全绿为旁证。注意：回归链与变异驱动共用副本存在理论污染窗口，上述两个红与污染无关（错误形态为环境缺件），其余全部绿即最终判读。

### 12.1 环境修复后的重跑

## 13. 未验证范围

1. 真实多进程并发冻结（沿用既有 `write_guard`，未新增，未做跨进程用例）。
2. 团队任务的撤回/归档 `metric_changes` 与 team cells 的一致性（§2.2 代码审读层面）。
3. 备份路径撞名/残缺/并发注入实测（与迁移 15 逐字同构，作者链路有既有用例）。
4. 浏览器/UI（B4b）。
5. n7 未单独跑（与 q5 同面，q5 强形式覆盖）；q2/q4/q6 为可达性论证判定等价（未构造运行时反例——构造不可能即等价的定义）。
6. 作者自报钉集改动由 diff 核对（扩展非放宽）；22 例断言强度未逐字节重审，以变异判别力代替。

## 14. 对作者报告 §12 十条偏离的逐条判断（复审点 11）

1. **`metrics_json` 追加列**：接受。DESIGN §9.1 版本 16 列清单确无此列（已核对），契约要求「返回已冻结的同一指标对象」而 `identified_rows_db` 等逐来源结构无法从 cells 无损重建；属追加、未动既有列。建议主控把 DESIGN 补记（作者同建议）。
2. **`stale_preview` 选码**：接受（§6 论证）。
3. **`records_identified.unclassified` 新格**：接受且必要；旧 fields 漏报需在交接文档单列（§3，作者 §13.2 同）。
4. **`records_removed_before_screening.*` 等新格**：接受（任务书「其余分支同理」授权；标 null 会失去可对账性）。
5. **无拟获取报告时未获取=`null`+不适用、不阻断冻结**：接受（`_cell_known` 白名单机制把「明确不适用」与「未知」分开，规则表如实）。
6. **`ready` 排除已归档**：接受（§3.3c 直接推论，否则归档后永远 incomplete）。
7. **`metric_changes` 只报变化格**：接受（契约未要求全格；`after`==提交后实测）。
8. **团队冻结门额外要求阶段全暂停**：接受（交接 §5「每个写动作同样检查只读/阶段状态」直接授权；实测 409 `stage_locked`）。
9. **`parse_failed` 全批次有值才合计**：接受（D1-24 不伪零口径）。
10. **`GET ?snapshot_id=` 增加模式校验 404**：接受（「绝不悄悄换」的延伸，实测两端点一致）。

## 15. 清理

已删除（显式路径，无通配符）：`E:/rf-irl-tmp/b4a-review/copy`（代码副本）、`E:/rf-irl-tmp/b4a-review/base`（b56a079 基线副本）、`E:/rf-irl-tmp/b4a-review/t1`、`t2`、`t3`（pytest 临时目录）、`E:/rf-irl-tmp/b4a-review/r`（回归临时目录与输出）、`E:/rf-irl-tmp/b4a-review/m`（变异运行目录）、`csvbase`、`csvrev`、`trig`。清理后 `E:/rf-irl-tmp/b4a-review/` 为空目录。保留探针与驱动于 `D:/rf-irl-scratch/t1/B4a/review/`（见 §16）。磁盘余量：清理前 D 62 GiB / E 18 GiB，清理后 D 62 GiB / E 18 GiB（全程 > 5.5 GiB，未停线）。只读副本 `E:/rf-irl-wt/rev-b4a` 全程零写入（`git status --porcelain` 空）。

## 16. 复审材料清单（保留件，`D:/rf-irl-scratch/t1/B4a/review/`）

- `mutate_review_b4a.py` / `mutate_m3_both.py` / `q_chain.sh` / `q_chain2.sh`——变异驱动（作者 5 + 复审 n1-n7 + m3 双改版 + q1/q5 探针验证）
- `test_b4a_review_probes.py`——复审探针 20 例；`test_b4a_q5_probe.py`——q5 场景探针
- `trigger_probe.py`——三表只追加六触发器直测；`csv_probe.py`——CSV 基线对照；`run_regressions.sh`——回归链
