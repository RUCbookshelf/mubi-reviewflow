# IRL-1 交接样例：逐动作的请求 / 响应

本目录是**造数脚本自动生成**的样例，配合 `build/scripts/irl_handoff_seed.py`
使用。每个场景一个子目录，里面：

- `NN-<动作>.json`：一步「请求 → 响应」。请求记方法、路径、查询、请求体、
  除 `Authorization` 外的请求头（含 `Idempotency-Key`）；响应记状态码、
  关心的响应头与响应体。
- `README.md`：这一串请求在做什么、看哪几个字段、脚本运行时的实测状态。

## 重新生成

```bash
python -X utf8 build/scripts/irl_handoff_seed.py \
  --data-dir <临时数据目录> \
  --samples docs/handoff-irl-20261123/samples \
  --yes
```

造数脚本会在 `<临时数据目录>` 里建四个合成账号与十一个场景任务；`--samples`
指定的目录里另建**演示任务**（任务名带「演示」）并把每个场景的动作链完整走一遍。
**演示任务与 `--data-dir` 里的起始状态任务是两个独立的任务**：起始状态任务
停在「前端可以直接把动作做完」那一刻（例如场景 10 的 B 库来源行仍可撤回、
场景 3 的撤回操作仍可恢复），演示任务上才把撤回 / 恢复等动作真正提交。
脚本运行的输出里会打印账号密码
（**只打印一次**，文档不保存），并说明这批任务需要
`REVIEWFLOW_MODE=server` 才能在界面上看到团队入口。

## 脱敏规则

- 令牌类键（`token` / `access_token` / `refresh_token` / `idempotency_key`）
  的值替换为 `"<redacted>"`；
- 口令类键（`password` / `new_password` / `secret`）**整个键移除**，只留
  `_omitted_credential_fields` 计数——所以样例 JSON 全文不会出现口令键名；
- 临时数据目录的绝对路径替换为 `<tmp>`；
- 时间戳原样保留（便于对照）。

## 场景 → 文件 → 看点

| # | 子目录 | 步数 | 看点 |
|---|---|---|---|
| 1 | `01-identity-review/` | 7 | 第二批同 DOI 异类型的导入回执 `awaiting_identity_review_count`、`/candidates` 的 `identity_conflict` |
| 2 | `02-withdraw-after-screening/` | 13 | 初筛 / 复筛决定回执、撤回预览的 `counts` 与 `metric_changes`、提交回执 |
| 3 | `03-restore-after-withdraw/` | 11 | 撤回回执的 `operation_id` / `reports_archived`、`/operations` 列表、restore 的 `counts.occurrences` |
| 4 | `04-split-merged-report/` | 7 | 两次导入后 `confirmed_duplicate_count=1`、报告只有一份、两条 occurrence |
| 5 | `05-two-reports-one-study/` | 17 | 检索状态命令、`edit_study_links` 预览 / 提交回执的 `created_study_ids`、`included_reports.all=2` / `included_studies.all=1` |
| 6 | `06-one-report-two-studies/` | 20 | 三次 `edit_study_links` 后同一报告出现在两项研究里（`/analysis/studies` 的 `links`） |
| 7 | `07-fulltext-not-retrieved/` | 16 | `set_retrieval(not_retrieved)` 回执、`reports_not_retrieved.db_registry=1` 且 `certain=true`、目录端点 `retrieval_state` |
| 8 | `08-team-roles-and-conflict/` | 22 | 邀请三名成员、设置业务角色、成员登录与写决定、**旧预览提交 409 `stale_preview`** |
| 9 | `09-blocked-cleanup/` | 14 | 撤回后的 `purge_withdrawn` 预览 `can_commit=false` + `purge_blocked`、原件已清理的下载 **410 `original_removed`** |
| 10 | `10-field-provenance/` | 16 | 「接受元数据」把 B 库 url 取进来、撤回预览的**字段行**（`object_kind="field"`、`effect="recompute"`）与四个 `fields_*` 计数、提交回执 `field_changes`、**恢复**的字段层逆操作（`fields_restored=1` / `fields_restore_conflicts=0`、`field_changes[].action="restore"`）、`capabilities.fields_needs_review` |
| 11 | `11-prisma-baseline-snapshot/` | 43 | 六行基准的 PRISMA 数字、冻结快照 `snapshot_id`、同一 `snapshot_id` 的流程图 / 稿件 / 证据地图、对照任务的草稿标记头 `X-ReviewFlow-Review-Status` |

| 20 | `20-task2-reproduction/` | 15 | 同一 `run_id` 的复算预览（`support_level` / `script` / `files`）；包下载步记**包内文件清单**（成员名 + 未压缩大小 + sha256）与四份**文本成员原文**（`manifest.json` 的 `review` 块 / `specification.json` / `README.md` / `run_analysis.R`）；不支持语言 400、不存在的运行 404 |
| 21 | `21-task3-search-quality/` | 13 | 基准集（`benchmark_items`）、一次回测（`quality_run_id` / `summary`）、候选词提取、语法校验与非法方言 400、PRESS 自查、基准集不存在 404 |

合计 **215 个文件** = 201 步 JSON + 13 个子目录 `README.md` + 本总索引 `README.md`（口径：`samples/` 下的全部文件，**含本索引**）。

## 未覆盖 / 边界（如实登记）

- **字段层的人工修订**：后端没有编辑题录字段的接口，脚本**不直接改库**冒充。
  场景 10 的样例演示的是「两库字段不同 → 接受 B 库 url → 撤回 B 库来源行 →
  该字段被重算」；「用户手工改过一个字段」这一路径在界面上暂无入口，识别
  依据是值比对（与 `test_irl_field_provenance.py::T4` 同一口径）。
- **任务 2 / 任务 3 的样例**：`20-task2-reproduction/` 与
  `21-task3-search-quality/` 覆盖模板 §2 要求的主要接口链（复算预览与 ZIP、
  基准集与回测、候选词、语法校验、PRESS）。少数边角（复算的「仅数据」状态与
  损坏快照、任务 3 的「旧策略修订 / 导出不全 / 过期写入」）没有单独造数，
  见报告「未验证范围」。
- **团队成员的只读对照**：`irl_readonly` 是「有 reconciler 授权但关闭筛选
  参与权」。产品的参与权开关**只对 reconciler 目标开放**（coder 目标返回
  400 `invalid_target`），所以 `irl_member`（coder）不能演示「被关掉参与权」，
  只用它演示「成员可写自己的库」。
