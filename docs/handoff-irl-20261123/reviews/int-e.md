# INT-E 独立复审报告（g-flash；作者 oc-ds）

VERDICT: PASS-with-notes

复审对象：`feature/irl-int-records-snapshot` @ `15b136d`（父 `7a3bf46`，单提交，三文件 +111）。副本 `E:/rf-irl-wt/rev-inte`（detached，`git status --porcelain` 空）；修前树按派单许可用 `git archive 7a3bf46` 导出、只跑了 `build/tests/test_irl_prisma_reconcile.py` 一个文件。

## 1. 修前红（自己复放）

`7a3bf46` + `15b136d` 的测试文件 → `CsvSnapshotRejectionTests`：**2 failed / 3 passed** —— `test1_csv_with_unknown_snapshot_is_422` 与 `test2_csv_with_existing_frozen_snapshot_is_422` 双双红，失败输出是 **`200 != 422`** 且响应体就是「当前数据」的 CSV（含 BOM、十二列表头、两行 Synthetic K1/K2），与作者 `pre_fix_red.txt` 一致。其余三条（不带 snapshot 的 CSV、团队 403、JSON 分支）修前即绿——它们是不变量，方向正确。

## 2. 修法 = D1-88（逐条）

- **422 载荷逐字**：`HTTPException(422, {"code": "invalid_command", "params": {"field": "snapshot_id", "reason": "csv_export_not_available_for_snapshot"}})`；测试辅助 `_assert_csv_snapshot_422` 逐字断言 code / params 且 `set(detail) == {"code","params"}`（无自然语言文案）。代码位置：`custom_backend/prisma_task_metrics.py` 的 `metric_records`，在 `cell_id` JSON 分支之后、CSV 返回之前。
- **不泄露存在性**：422 的判断不查快照是否存在（test1 用不存在的 id、test2 用真实冻结成功的 id，同载荷同码）。
- **团队读门先于 422**：`mode='team'` 且团队任务时先 `require_team_read(ctx)`（第 168 行的**既有**同一个门，未另写一套），再 raise 422；无权成员实测 403（test4），与修前一致。
- **不忽略、不静默回退**：带 `snapshot_id` 的 CSV 一定 422，任何路径都不返回当前数据 CSV。

## 3. 不带 snapshot_id 的 CSV 逐字节不变（自造探针实测）

自造探针（`E:/rf-irl-tmp/inte/byte_probe.py`，保留）：同一夹具（`csv-snap-plain`）向修前 / 修后各发一次真实 `GET …/prisma-metrics/records`（不带 snapshot_id），对响应字节做随机 id 归一化（`source_record_id`/`source_id` 是每次运行随机的 32 位 hex）后取 SHA-256：**修前 `f37253b0…` == 修后 `f37253b0…`，逐字节相同**（466 字节；未归一化前的差异仅在随机 id 本身，其余十一列与结构完全一致）。带 `cell_id` + 不存在 `snapshot_id` 的 JSON 分支：两棵树都是 **404 `not_found`**，行为不变。另外 `test3` 的结构断言（BOM、表头、`content-disposition`、`cache-control`、行数）在修前也绿——它本身就是不变量。

## 4. 变异（2 个，各自红在预期用例）

| # | 变异 | 侦察用例 | 结果 |
|---|---|---|---|
| M1 | 去掉整个「CSV + snapshot_id → 422」判断（恢复静默忽略） | test1/test2 | **红（2 failed：200 != 422）** |
| M2 | 去掉 422 之前的团队读门（`require_team_read` 两行删除） | test4 | **红（`test4_team_member_without_read_gets_403_before_422`：成员拿到的从 403 变 422）** |

（复审过程说明：第一轮变异驱动因我的锚点文件被 Windows 换行转换污染而**未真正应用**、假绿；已修正并加了「422 字符串必须被移除」的应用验证后重跑，上表为修正后的结果。）

## 5. 改动面与 OpenAPI

`git diff --stat 7a3bf46..15b136d`：`custom_backend/prisma_task_metrics.py`（+18）、`build/tests/test_irl_prisma_reconcile.py`（+92）、`docs/openapi.json`（+1，仅 `metric_records` 的 `description` 加入 D1-88 一句，operations/parameters 未变）；三个文件 `i/lf w/lf`。`build/scripts/export_openapi.py --check` 实测：**EXIT=0，`"status": "fresh"`**——仓库文件与重新生成结果一致。禁改符号 / `coscreen/` / `custom_backend/main.py` 零 diff（diff --stat 只含上述三文件）。

## 6. 回归（副本 `rev-inte` 上，各自全新临时目录）

| 文件 | 结果 |
|---|---|
| test_irl_prisma_reconcile.py | **68 passed** |
| test_w6_openapi_export.py | 15 passed |
| test_scan_dynamic_sql.py | 25 passed |

## 必须修

无。

## 应修

无。

## 建议

- **S-1**：「有裁决权的成员 / 属主 × 团队任务 × CSV+snapshot_id → 422」这一格没有专属用例——现有 test1/test2 都是单人（属主）任务、test4 只钉了「无权成员 403」。团队门**通过后**的 422 路径（`require_team_read` 放行 → raise 422）目前只由代码顺序保证。补一条「团队属主（或 reconciler 成员）CSV+snapshot_id → 422」用例即可钉死。

## 未验证范围

1. 按派单只跑三个点名文件；BRIEF §4 的其余回归（`test_irl_common_counts` / `test_216_current_team_results` / `test_irl_cross_stage` / `test_irl_joint_reproduction` / `test_216_entrypoint_coverage`）未重跑——本轮产品改动只在 `metric_records` 的 CSV 分支，作者已跑全绿（`regress.txt` 与各 `.log` 在 INT-E 目录）。
2. 团队 CSV 的字节比对只做了不带 snapshot_id 的 mode=reviewer（个人）路径；团队投影 CSV 的字节不变性沿用现有团队用例绿 + 该分支零改动。
3. 浏览器 / 前端未验证。

## 清理

删除（显式路径）：`E:/rf-irl-tmp/inte/pre`（修前树）、`r-pre`、`r-preb`、`r-preb2`、`r-fix`、`r-fix2`、`r-reg`、`r-reg2`、`rg-test_w6_openapi_export`、`rg-test_scan_dynamic_sql`、`oapi-check.log`、`dump-pre.txt`、`dump-fixed.txt`、`mut`、`r-m1`、`r-m1b`、`r-m2`、`r-m2b`、`r-m2c`、`m1.txt`、`m2.txt`。保留：`byte_probe.py`（复放探针）。只读副本 `E:/rf-irl-wt/rev-inte` 未动，由主控移除。
