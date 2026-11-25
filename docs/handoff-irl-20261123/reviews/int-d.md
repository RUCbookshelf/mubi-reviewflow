# INT-D 独立复审报告（g-flash；作者 oc-ds）

VERDICT: PASS-with-notes

复审对象：`feature/irl-int-details-gate` @ `0ec6dc2`（父 `4ad3056`，单提交）。复审在只读副本 `E:/rf-irl-wt/rev-intd`（detached、干净）里做；修前树按派单许可用 `git archive 4ad3056` 导出副本但**只跑了 `test_irl_study_commands.py` 一个文件**（该文件不读前端源码）；变异在 `0ec6dc2` 的导出副本上做（规程 §13 口径：副本只用于变异，红绿结论以工作树与导出树的用例复放为准）。副本 `git status --porcelain` 全程为空。

## 结论一句话

两个裁定（D1-86 / D1-87）修法与裁定文本一致、修前红与修后绿属实、矩阵除裁定指明的格子与两处裁定文本直接要求的连带变化外逐格相同、属主路径逐字节不变、成员路径不写属主库不迁移成员库、6 个变异 5 红 1 个等价变异（有行为对照证据）、回归 12 文件全绿。**无必须修；1 条应修（测试缺口，V2 等价变异暴露的属主分支无钉子）；若干建议与观察。**

## 1. 修前红 / 修后绿（问题 1，D1-87 见 §1a）

- 修前树（`4ad3056` + `0ec6dc2` 的测试文件）跑两个新类：**6 failed / 8 passed** —— `test1`（details 403）、`test5`、`test6`、`test9`（成员确认 403）、`test10`、`test13`，与作者报告的修红清单逐条一致；任务书点名的第 1、9 条都在其中。
- 主控探针（`probe_details_gate.py` + `probe_run_review_gate.py`，复制成 `test_zz_*.py`）：
  - 修前树：**10 passed**（断言 403/404 的「现状」成立）；
  - 修复副本：`probe_details_gate` **1 failed**（`200 != 403`，断言的正是修复后的新行为）、`probe_run_review_gate` 的 `[3] CONFIRM as the member (own library): 200`（探针只记录不断言）、`probe_post_fix.py` 全部通过（属主 404、coder 403、成员确认 200 且 `cleared_by`=成员 id、重复确认 `cleared_at` 不变、属主库 ops 行数不变、成员确认不存在的运行 403）。

## 2. 结果矩阵逐格实测与修前对比（问题 2）

自造矩阵探针（复用作者的两个夹具类，`E:/rf-irl-tmp/intd/matrix_probe.py` 保留），修前 / 修后各跑一次，逐格 diff（时间戳与用户 id 归一化后）：

### D1-86（details 读门）

| 格 | 修前 | 修后 | 判定 |
|---|---|---|---|
| A01 reconciler × 自己的真实 `edit_study_links` 预览 × 阶段暂停 | 403 forbidden | **200** | 裁定指明的唯一行为变化（test1 修红即此格） |
| A02 同上 × 阶段恢复 | 403 forbidden | **200** | 同一格的「阶段恢复」子情形（读门不含阶段门） |
| A03 reconciler × 自己直插的 `set_retrieval` 预览 | 403 forbidden | **200** | 同一格的第二个 kind（TASK_FACT） |
| A04 reconciler × 自己直插的 `withdraw` 预览 | 403 forbidden | 403 forbidden | 不变 ✓（非 TASK_FACT 仍须属主） |
| A05 reconciler × 属主的预览 | 403 forbidden | 403 forbidden | 不变 ✓ |
| A06 reconciler × 不存在的 preview_id | 403 forbidden | 403 forbidden | 不变 ✓ |
| A07 属主 × reconciler 的预览 | 404 not_found | 404 not_found | 不变 ✓ |
| A08 属主 × 不存在的 preview_id | 404 not_found | 404 not_found | 不变 ✓ |
| A09 coder × 自己直插的 `edit_study_links` 预览 | 403 `forbidden` | 403 **`team.role.denied`**（required_role=reconciler, action=consensus:write） | 状态不变；**403 载荷变化**——裁定 §3 明文要求「与 `_require_study_write` 用同一个 authorize_team_action 调用、同样的结构化 403 载荷」，属裁定要求的连带变化 |
| A10 角色被收回的 reconciler × 自己的预览 | 403 「当前账号不是该任务的参与者。」 | 同左 | 不变 ✓（参与者判定在 `_context`，先于两处门） |
| A11 reconciler × 自己 TASK_FACT 预览 × 降级任务 | 409 task_read_only | 409 task_read_only | 不变 ✓ |
| A12 属主 × **别人**的 withdraw 预览 × 降级任务 | 409 task_read_only | **404 not_found** | 见下「观察 O-1」 |
| A13 reconciler 提交自己预览 × 阶段恢复 | 409 stage_locked | 409 stage_locked | 不变 ✓（写门的阶段检查保留） |

主控端点矩阵（`probe_perm_matrix.py`，17 端点 × 3 角色）我在修复副本上复跑，与 `perm-matrix-4ad3056.md` 逐格一致（含 `details` 之外的预览/提交/retry-cleanup/operations/runs review 等格）；两份主控 md（修前/修后）本身逐格相同，与我的复跑一致。

### D1-87（运行复核确认）

| 格 | 修前 | 修后 | 判定 |
|---|---|---|---|
| B01 普通成员（coder）× 自己库里的运行 | 403 forbidden | **200**（`review_status=current`、`cleared_by`=成员 id、`previous_reason` 如实带出） | 裁定指明的唯一行为变化 |
| B02 成员 × 属主库里的共享运行 | 403 forbidden | 403 forbidden | 不变 ✓（不泄露存在性） |
| B03 成员 × 不存在的运行 | 403 forbidden | 403 forbidden | 不变 ✓ |
| B04 属主 × 成员库里的运行 | 404 not_found | 404 not_found | 不变 ✓ |
| B05 属主 × 自己库里的运行 | 200 | 200；**回执 JSON 修前/修后逐字段一致**（run_id/review_status/cleared_at/cleared_by/note/previous_reason），同键重放返回首次回执 | 属主路径行为不变 ✓ |
| B05r 属主同键重放 | 200（同首回执） | 同左 | 不变 ✓ |
| B06 reconciler 成员 × 自己库里的运行 | 403 forbidden | **200** | 同 B01（裁决权成员也是成员） |
| B07 成员 × 自己库 × 降级任务 | 409 task_read_only | 409 task_read_only | 不变 ✓ |
| B08 成员第二把不同键重复确认 | 403 forbidden | **200 且 `cleared_at`/`cleared_by` 不变**（状态行前后快照相等） | 幂等空操作 ✓（裁定要求） |

**与「除两格必须逐格相同」的差异清单（全部有裁定文本依据，非偏离）**：A01/A02/A03/B01/B06/B08 是裁定指明的那两格的展开（同一行为变化按调用者×kind×阶段拆格）；A09 是裁定 §3 明文要求的结构化载荷。**真正的计划外角落是 A12**，见「观察 O-1」。

## 3. 角色判据同源、写门不变（问题 3）

代码 diff 确认：`_require_study_write` 现在是「`_require_study_role(ctx, user)` + `if ctx.task_kind == 'team'` 三阶段全暂停检查」；`_require_study_role` 含同一 `task_collaboration.authorize_team_action(..., 'consensus:write', task_id=...)` 调用与同一份结构化 403 载荷（`TeamRoleGateError` → `error_code/message_key/params`）。矩阵 A13 实测提交侧阶段门仍在（409 `stage_locked`）。`_require_manage` 本身零改动。

## 4. 属主路径逐字节不变、成员库不迁移（问题 4）

- 代码 diff：`confirm_run_review` 的属主路径（`operation_by_key` 幂等重放 + 属主库审计行 + owner/actor 两库查找 + 404）**未动一个字符**，新成员分支插在它之前、`return` 不落入属主路径；`preview` / `commit` 零改动。
- B05/B05r 实测：属主确认与同键重放的回执 JSON 修前/修后逐字段一致。
- **成员库完整性探针**（自造，实测）：成员两次确认自己库里的运行前后，**属主库全部表的行数逐表比对零变化**（`OWNERDB-DIFF {}`，含 `review_correction_operations`）；成员库 `workflow_migrations` 14 → 14（无新增迁移）；成员库 `analysis_runs` 内容不变；`analysis_run_review_status` 单行更新且第二次确认不改 `cleared_at`/`cleared_by`。已知混淆项已排除：`_context` 每请求对属主库的幂等迁移在本探针的「前后」两侧都发生，不影响 diff 结果。

## 5. 变异（问题 5；任务书五个 + 自加一个）

| # | 变异 | 侦察用例 | 结果 |
|---|---|---|---|
| V1（任务书①） | 去掉 details 的所有门（行检查整体 `if False`） | test2/test3/test7 | **红**（2 failed：coder 读任意 details、withdraw 预览 details 均变 200） |
| V2（任务书②） | 角色门放行所有团队成员（`if not allowed` 与个人分支 `can_manage` 双双跳过） | test3/test5 | **绿** → **等价变异**，证据见下 |
| V3（任务书③） | details 的 TASK_FACT 分支改调 `_require_study_write`（读门加阶段检查） | test6 | **红**（阶段恢复后 details 409） |
| V4（任务书④） | 去掉「非作者」判断（只挡 `row is None`） | test2/test4 | **红**（reconciler 读属主预览变 200/属主读别人预览变 403 等） |
| V5（D1-87⑤） | 去掉「只命中属主库仍须 can_manage」（成员可「确认」共享运行） | test11 | **红**（成员确认共享运行 200，且状态行写在成员库） |
| V6（自加） | 成员重复确认刷新 `cleared_at`（破坏幂等空操作） | test10 | **红** |

**V2 等价证据**：`authorize_team_action` 只在两种情况下返回 False——(a) 非参与者、(b) 协作库不存在（legacy）；在 details 读门的调用点这两条都不可达：非参与者在 `_context` 的任务可见性层就被拒（矩阵 A10 实测，先于门），团队任务没有协作库连 `_context` 都过不去；业务角色不符（coder）走 `TeamRoleDenied` **异常**路径（V2 不触碰），所以 `if not allowed: raise 403` 在该调用点是死代码。个人分支的 `can_manage` 被跳过不可达的理由相同：个人任务里非属主必然非参与者，`_context` 先拒。结论：等价变异，非测试缺口；但见「应修 W-1」。

## 6. 回归（问题 6）

逐文件（各自全新临时目录，副本 `rev-intd` 上）：

| 文件 | 结果 |
|---|---|
| test_irl_study_commands | **53 passed** |
| test_irl_corrections_commands | 14 passed |
| test_irl_corrections_team | 4 passed |
| test_irl_report_state | 31 passed |
| test_irl_field_provenance | 29 passed |
| test_irl_field_provenance_team | 3 passed |
| test_irl_remediation_round | 20 passed |
| test_irl_active_views | 20 passed + 2 subtests |
| test_irl_identity_occurrences | 24 passed |
| test_irl_cross_stage | 6 passed |
| test_w6_openapi_export | 15 passed |
| test_scan_dynamic_sql | 25 passed |

任务 1 整目录单进程（`build/tests/test_irl_*.py`，一次 pytest 调用、全新临时目录、不设 `REVIEWFLOW_MODE`，只读副本上）：**485 passed, 1 skipped, 55 subtests passed in 880.64 s（0:14:40），EXIT=0 —— 0 failed / 0 error**。1 skipped 为 `test_irl_joint_reproduction.py` 在未设 `REVIEWFLOW_R_EVIDENCE_DIR` 时的可选证据落盘用例（与本改动无关）。数字与作者报告的合跑结果一致。

## 7. 安全视角（问题 7）

新放行的响应只有 `review_correction_preview_details` 的行（`seq/object_kind/object_id/effect/label`），且**只有预览作者本人**能读到（别人的 403/404）。逐类看 TASK_FACT 命令的行来源：`edit_study_links` 的 label 是短码（实测 `supplementary`/`not_linked`；代码里 `move`/`keep`/`blocked`+`history_missing` 等），`object_id` 是共享的报告键（R2 这类）；`set_retrieval` / `set_report_disposition` 的行同一构造（处置名/关系码）。这些行与同一位成员在预览响应里本来就拿得到的 `effects` 例项**同源同构**（同一份 plan 写进 `review_correction_preview_details`，details 只是让分页能取全，行类型不多任何一种）；实测样例里没有筛选员笔记、库文件名、服务器路径或别的成员库内容。D1-87 侧：成员只能确认**自己库**里的运行，共享运行与不存在运行同为 403（不泄露存在性），`cleared_by` 记的是确认者（成员）自己的 user id，实测一致。

## 必须修

无。

## 应修

- **W-1（测试缺口，V2 等价变异暴露）**：`_require_study_role` 的**个人任务分支**（非属主 → 403）与团队分支的 `if not allowed` 死代码没有钉子——目前靠 `_context` 参与者判定「恰好」先拒。若将来 `_context` 的参与者判定顺序调整，这两处会静默变成放行。建议补一条「个人任务非属主直插预览 × details/commit → 403」的用例（或在 V2 变异点上补一条假变异告警）。

## 建议 / 观察

- **O-1（A12 格，裁定文本的连带角落）**：降级任务里属主读**别人**的预览 details 从 409 变 404——裁定 §2 第 2 步把「行存在与否 / 是否作者」的判定放在门**之前**，这个角落的次序变化是裁定命令的次序的直接结果（裁定里「与现在相同」的注记只对非降级成立）。无信息泄露（属主拿 404 而不是 409，反而少暴露降级状态）；如主控在意「降级任务一律先 409」的旧口径，把降级检查提到行查找之前即可（一行），不改其它格。
- **O-2**：成员确认路径的回执**不进** `review_confirmation_operations` 类审计（成员库无该表，裁定明令不迁移）——重复确认的幂等靠状态行本身。与裁定一致；提醒交接文档：成员路径没有按键幂等重放（同键重放会走 `already_current` 分支返回相同 `cleared_at`，行为等价但机制不同）。
- **O-3**：`docs/openapi.json` 只有 `confirm_run_review` 的 `description` 一处字符串变化（与 docstring 同步），operations/paths 计数不变；`test_w6_openapi_export` 绿。

## 未验证范围

1. 整目录合跑的结论以文末日志为准；未做任务 2 / 任务 3 的全量（不在回归清单）。
2. 团队里两个成员并发确认同一运行的竞态未造测（端点内 `BEGIN IMMEDIATE` + 幂等路径覆盖单线程语义）。
3. 浏览器 / 前端未验证（`custom_frontend/` 只读）。
4. 主控端点矩阵的 17 格我在修复副本复跑并与修前 md 逐格比对一致，但未逐格重跑修前树（复用了主控的修前 md 作对照基准）。
5. GitNexus `impact` 未跑（这些是路由内嵌套函数，索引未收录；沿用作者的人工调用点清点，我抽查 `_require_manage` / `_require_study_write` 的调用点与清点一致）。

## 清理

删除（显式路径）：`E:/rf-irl-tmp/intd/pre`（修前导出树）、`E:/rf-irl-tmp/intd/mut`（变异副本）、`E:/rf-irl-tmp/intd/pristine`、`E:/rf-irl-tmp/intd/mut-run`、`E:/rf-irl-tmp/intd/r-pre`、`r-pre2`、`r-fix`、`r-mx-fix`、`r-mx-fix2`、`r-mx-pre`、`r-mx-pre2`、`r-b06f`、`r-b06p`、`r-ig`、`r-e`、`reg-*`（12 个回归临时目录）、`cells.log`、`mx-pre.txt`、`mx-fixed.txt`、`mx-fixed-b06.txt`、`mx-pre-b06.txt`、`b06-fixed.txt`、`b06-pre.txt`。保留：`matrix_probe.py`、`integrity_probe.py`、`mutate_intd.py`（复放驱动）、`whole-dir.log`（整目录合跑日志）。只读副本 `E:/rf-irl-wt/rev-intd` 未动（`git status --porcelain` 空），由主控移除。
---

# 收尾 R1 差额复核（提交 `3e532ae`，g-flash，15 分钟口径）

DELTA-R1 VERDICT: PASS

对象：`3e532ae`（父 `0ec6dc2`，单提交，两文件 +59/−0）。副本 `E:/rf-irl-wt/rev-intd`（detached @`3e532ae`，`git status --porcelain` 空）。

## 逐条复核

1. **O-1 —— 成立**。产品 diff 恰 4 行：`preview_details` 在 `ctx = _context(...)` 之后、取预览行**之前**插入 `if ctx.info.degraded: raise _error(409, 'task_read_only', {})`，对**所有调用者**生效；其余逻辑零改动。矩阵格：**A12（属主 × 别人的预览 × 降级）回到 409**——我把 `test9_degraded_owner_reading_foreign_preview_is_409` 放到 `0ec6dc2` + 新测试文件的树上独立复放，实测 **红：`404 != 409`（`not_found`）**，与作者留的 `fixr1_pre_fix_o1.txt` 一致；在 `3e532ae` 上随全文件绿。**A11 仍 409**（`test8` 在 55 条内绿）。连带说明：降级 × 非作者 / 不存在预览的其余调用者组合也一并回到 409——这是 FIX-R1 §1 明文要求的口径（「对所有调用者生效（含读别人 / 不存在的预览）」），非偏离；非降级格 A01–A10 不受影响（新分支只在 `degraded=True` 触发）。
2. **W-1 —— 成立**。新用例 `PersonalRoleGatePinTests::test_personal_owner_preview_with_can_manage_false_is_forbidden`：白盒包 `app.state.review_workflow.context`，`dataclasses.replace` 只把 `can_manage` 置 False（断言 `task_kind == 'personal'` 前提），details → 403 `forbidden`。**把我上轮的 V2 变异（跳过个人分支 `can_manage` 与团队分支 `if not allowed`）原样打到 `3e532ae` 的代码副本上复放：现在红——`200 != 403`，正是这条新用例失败**。V2 从「等价变异」变为「被钉住的变异」，W-1 的缺口关闭。团队分支的 `if not allowed` 防御代码按裁定保留、未删除。
3. **改动面 —— 与声称一致**：`git diff --stat 0ec6dc2..3e532ae` 只有 `custom_backend/review_corrections_api.py`（+4）与 `build/tests/test_irl_study_commands.py`（+55）；`docs/openapi.json` 无 diff（本轮 docstring 未动）；两文件 `i/lf w/lf`；无其它文件。
4. **测试**：`test_irl_study_commands.py` 在 `3e532ae` 上**55 passed**（59.3 s；53 + 2 新增），与作者报告一致。

## 未验证范围

- 只跑了 `test_irl_study_commands.py` 一个文件（派单要求，机器让给全量验证）；FIX-R1 §2 列的其余回归文件未重跑（本轮产品改动只在 `preview_details` 开头插一个降级分支 + 新测试，触及面在我上轮 22 格矩阵的降级三个格内，已由 test8/test9 钉住）。
- 集成分支合并提交 `c62654a` 未单独验证（等价于 `3e532ae` 的内容由主控合并，未实测合并树）。

## 清理

删除（显式路径）：`E:/rf-irl-tmp/intd/d-pre`（0ec6dc2 修前树）、`d-rpre`、`d-mut`（V2 变异副本）、`d-rmut`、`d-run`。保留上轮的 `matrix_probe.py`、`integrity_probe.py`、`mutate_intd.py`、`whole-dir.log`（均在 `E:/rf-irl-tmp/intd/`）。只读副本未动。
