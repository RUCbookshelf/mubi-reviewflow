# 任务 1 · T1-D「B2 复审 FAIL 整改」异构独立复审（6f51f69 + 034fe73）

VERDICT: PASS-with-notes

- 复审人：g-flash 独立实例（异构；与整改作者 oc-ds 不同模型），不采信作者报告结论，全部证据来自本人实测或亲自读码。
- 受审副本：`D:/rf-irl-rev1j`（detached @`034fe73`），复核期间零写入、未提交；探针与变异全部在 `D:/rf-irl-scratch/t1/D/review/`（变异副本用后已删，探针脚本保留）。
- 时间：约 75 分钟（硬限）。磁盘：开工 D 55 GiB → 收尾 55 GiB，未触发停线。
- 结论一句话：五条 FAIL 与六条须修**真实关闭**（逐条实测），两处作者自述未测的疑点实测均为**无影响**；但实测揪出 **1 条必须修的残留面**（`/coding/queue` 不过滤归档）、**1 条应修的测试缺口**（归档读失败的存储级故障注入无用例，变异全绿）、3 条建议。

---

## 1. 上一轮五条 FAIL 的关闭情况（逐条实测）

| 项 | 结论 | 我的实测证据（全部为本人复测，非引用作者用例） |
|---|---|---|
| **F-A** 撤回未激活行不离开待激活 | **已关闭** | 探针：撤回后源记录 `state='withdrawn'`；批次 `pending_records/attention/view_total` 全 0、批次 status='staged'（撤回-only 不算 active，`refresh_statuses` 新增 EXISTS(active) 条款）；`/import-history` 的 `pending_import_records=0`；occurrence disposition='withdrawn'；重新取版本后普通 `/activate` 返回 **activated_new=0**、articles 不变；restore→`state='staged'`→activate=1。**重导同一文件**：旧行保持 withdrawn、新导入产生**新** staged 行（旧行未被放回；新行是新导入语义，可接受）。**PRISMA `staged_records`（作者自述未验证）**：实测**无影响**——`prisma_task_metrics.py:283` 公式是 `sum(r['state']=='staged')`，withdrawn 行状态已改，天然不计。 |
| **F-B** split assignments 不校验归属 | **已关闭** | 探针：报告 A 拆出时给 B 的对象——annotation(行 id)、coding_value(rowid)、coding_note(id)、attachment(B 键) 全部预览即 **422 invalid_command / reason=not_in_report / owner_report_id=FB1**；决定用 B 键也 422（作者用例覆盖）。合法路径：A 自己的决定+批注经 preview→commit 正确搬到 `split-…`、B 的工作原样；缺省（无 assignments）拆出 `assignments_moved=0`、原报告决定不复制（b4 用例绿）。提交侧 `_execute_split` 事务内再查一次 `_assignment_rows`（纵深，读码确认）。 |
| **F-C** 清理后前端下载 200+空字节 | **已关闭** | 作者用例（历史 id + batch_id 两路径 410 `original_removed`）亲跑绿。边角实测：**未标记的 0 字节行**（直改库 `content=X''`、`archive_state='available'`）经历史 id 下载仍 **200/0 字节**（不误伤）；**旧 schema 库**（按 54a4693 的原始建表脚本手工造、无 `archive_state` 列）打开即 `PRAGMA table_info` 判缺 ALTER 补列，旧行可读。 |
| **F-D** 归档读失败放行 | **已关闭（含一条测试缺口，见 §4 应修-1）** | 单元级：对坏字节库文件调 `archived_report_keys_for` → **ArchiveUnavailable**；无表/缺文件 → 空集（反例守住：纯读路径旧任务 `/articles` 200）。HTTP 故障注入：`/articles`、`/work-queue/{screen,fulltext,coding}` 单人全 503 `storage_unavailable`；**团队** member `/articles` 与 `/work-queue/screen` 503（作者自述未测的团队队列 503，已补测）。全仓仅 3 个调用点（main.py:4322、review_workflow_api.py:1110/1468），全部带 503 译码，无其他吞错处。 |
| **F-E** 成员视图不过滤归档 | **已关闭（残留面见 §4 必须修-1）** | 真实团队探针（属主 + coder + reconciler；本仓协作角色只有 coder/reconciler 两种，「三种角色」物理不可达，作者测试同构）：属主撤 DT-A 后 owner/m1/m2 三方 `/articles` 均只剩 DT-B，`work-queue/{screen,fulltext,coding}` 三方一致（DT-A 不再现）；restore 后恢复（作者团队用例绿）。`_screener_db`(main.py:1689) 函数体零 diff、`sync_shared_articles`(shared_corpus.py) 整文件零 diff、`sync_catalog`(review_workflow_api.py:1019) 不在任何 hunk。成员「自己的私人数据仍可见」未能真实演练（成员导入在团队写窗未开时 403），代码论证：过滤是**减集**运算，不会误删成员私有键——列入未验证范围。 |

## 2. 六条须修的关闭情况（全部实测）

| 项 | 结论 | 证据 |
|---|---|---|
| **N-C1** 批注不进 context_version | **已关闭** | `_DIGEST_SQL` 14 张表与 `work_counts` 逐行核对：`_WORK_SOURCES` 11 表 + `analysis_runs` + `title_duplicate_reviews/members` 全部入摘要，作者 §4 对照表属实。**本人把 14 个存储全部做完「预览后直写 → 提交」**：decisions/stage2_decisions/highlights/fulltexts/coding_values/coding_notes（作者参数化用例）+ review_reports/review_effects/review_rob/review_dta_results/review_qual_findings/analysis_runs/title_duplicate_reviews/title_duplicate_members（我补的探针）——**全部 409 stale_preview**。注意：作者参数化用例只覆盖 6/14（建议级缺口）。 |
| **N-P1** >200 行不可达 | **已关闭** | `stored = rows[:MAX_SCOPE]`（1000）；240 行用例翻到尽头 seq=51..240 无缺失无重复（亲跑绿）；1200 行直插详情表翻到尽头无缺失无重复（亲跑绿）。 |
| **N-P2** 51–200 无标记 | **已关闭** | `len(rows)>50` 即给 `details_next_cursor` + 新增 `details_total/details_truncated`；60 行预览有游标（探针）。 |
| **N-F2b** 来路不刷新 | **已关闭** | `sync_occurrence_dispositions` 同步重算 provenance（列位移动后 row[4..7] 核对无误）；`test_provenance_complete_after_activation` 亲跑绿。 |
| **N-R1** 补录计入待核 | **已关闭** | capabilities 的 `pending_identity_review` 与 main.py:4788 的 `pending_import_records` 均排除 `import_type='recovery'` 批次（NOT EXISTS 子查询）；用例亲跑绿。 |
| **N-S1** 附件清理无包含性校验 | **已关闭** | `_contained_attachment`：**junction**（任务目录内 mklink /J 指向任务外）→ `cleanup_failed` + `attachment_path_outside_task` 进回执、外部文件保留（实测）；`pdfs/../../escape.pdf` 解析出任务目录 → 拒绝；任务目录内正常附件照常清理（completed、文件删除）。UNC/大小写差异未测（见 §7）。 |

## 3. 十一项派单核实项

1. **F-A 读点枚举**：作者 §3 表逐项核对**无遗漏**：`activate`（review_imports.py:743 staged 查询，withdrawn 天然排除）、`initial_save`（review_imports_api.py:475，同）、`prepare`（显式 `state!='withdrawn'`）、标题/模糊组（staged 集合不含 withdrawn + awaiting 并入历史 awaiting，C-B4）、`batch_summary`（显式排除）、`review_projection`（显式排除）、`refresh_statuses`（三态重写）、`legacy_disposition`（withdrawn→withdrawn 首分支）、`import_review_undo`（按快照）。`candidate_rows` 不读 state——撤回行的候选决定只改 outcome 不改 state，不能放回（读码）。**唯一偏差：作者表里 `prisma staged_records=否(未改)` 的担忧经实测不成立**（公式只数 `state=='staged'`）。
2. **F-D 失败即关闭**：见 §1；反例（无表=空集）由 `has_table` 短路守住，纯旧任务读路径 200。**无其他调用方吞错**。
3. **F-E 成员视图**：见 §1；三角色上限说明如上；`/coding/queue` 例外见 §4。
4. **F-B 归属校验**：见 §1；「缺省=待核」语义未变（无 assignments 拆出移动数为 0、原决定留在原报告）。
5. **F-C 原件状态**：见 §1。清理失败状态读码：异常入 `purge_queue state='failed'` + `last_error`，retry-cleanup 可重入（B2 已验，本轮未重做）。导入旧任务包（整包级）未演练，只演练了旧 schema 库打开（见 §7）。
6. **N-C1 对照表**：见 §2，逐行核实**一致**；「表里没有的两个写入路径」思考：`articles` 行更新（报告本身）与 `coding_dimensions` 新建维度均不改变任何 `work_counts`/预览效果依赖，不进摘要属合理设计而非缺口。
7. **N-P1/N-P2**：见 §2；游标反用：他预览的游标 → **409 stale_cursor**（探针实测）；>1000 范围 → **413 scope_too_large**（探针实测，契约上限兑现）。
8. **N-S1**：见 §2。
9. **S-2 判断**：**结论维持「本期不做」，但作者论据一半站不住**。（a）「无单一按报告写入公共卡点」**成立**：`/decisions`(main.py:4969)、`/stage2/decisions`(5045)、`/highlights`(8219)、`/coding/values`(6061)、coding batch、`/fulltext` 上传、title-review、report-evidence、candidates——各带独立 solo/team 分支与写窗，插入点远超 2 处，逐点插入不现实。（b）「触碰 HIGH 符号」**与 GitNexus 基线索引不符**：`impact save_decision --file custom_backend/main.py`（cwd=E:/mubi-reviewflow）返回 **LOW / 0 direct / 0 processes**（FastAPI 端点无上游边）。现状定性（写入落 decisions/highlights、不进 /articles 与队列、不进 biopsy active 域、下次预览 work_counts 如实列为依赖）与作者 §6 一致，本人确认 `work_counts` 读这些表。建议主控按「插入点过多」记档，HIGH 说法不要照抄进交接文档。
10. **测试质量**：亲跑 17 个文件**全绿**：commands 14P / team 4P / identity 23P / entries 5P / **remediation_round 16P / remediation_team 2P** / actions 13P / projection 6P / r9_l1 22P / r9_l3 10P / r10_u2 29P+2s / dedup_u1 47P+38sub / r6_dedup 35P+14sub / scan_dynamic_sql 25P / w6_openapi 15P / 216_entry 8P / 216_team_gate 5P。变异见 §5。
11. **范围/行尾/禁改**：`git diff --stat 54a4693..034fe73` = 13 文件（8 产品 + 5 测试/白名单），**custom_frontend 零改动**；行尾 `git ls-files --eol` 全部 i/lf w/lf，唯 main.py `i/mixed w/mixed`——字节计数（Python `count(b'\r\n')`）：54a CRLF=10829/LF-only=2 → HEAD CRLF=10849/LF-only=2，**仅新增 20 行、无整文件翻动**，diff 只有两个 hunk（list_articles、list_import_history），局部插入属实。四个禁改符号函数体零改动：main.py 无 1689 (_screener_db) hunk；review_workflow_api.py hunk 仅 1104/1459（eligible/_team_queue），571 (`WorkflowRuntime.context`) 与 1019 (`sync_catalog`) 不在任何 hunk；shared_corpus.py（`sync_shared_articles`）整文件零 diff；`git diff | grep -E "^[-+].*(四符号)"` = 0。白名单 re-key 1847→1854 与代码行号一致（test_scan_dynamic_sql 25P 亲跑绿，钉集逐条对得上）。

## 4. 新发现

### 必须修（1 条）

**NF-1　`/coding/queue` 不过滤已归档报告（单人与团队同病，F-E/D1-33 残留面）**
- 位置：`custom_backend/main.py:6141-6157` `coding_queue_ep`——直接 `coding_mod.coding_queue(db)` + 未过滤的 `list_articles(db)` 做标题回填，**完全不读归档键**，也无 ArchiveUnavailable 503 分支。
- 复现（已实测，探针 `probe_d1_extra.py`）：报告 CQ1 走完 screen+stage2 include（进入 coding/queue，total=1）→ 撤回唯一来源 `report_resolutions=[{action:'archive_with_history'}]` 提交成功 → `/articles`=[]、`work-queue/{screen,fulltext,coding}` 全 0、归档表=[CQ1]，但 **`GET /coding/queue` 仍返回 CQ1（total=1，含标题）**。团队模式下该端点读成员库且不查属主归档键，成员同样看到（本轮团队探针因该任务无编码队列行未复现编码项，机制相同）。
- 影响：已归档报告仍出现在一个用户可见队列里并可继续编码写入（与 S-2 同族的残留入口）；不会进 /articles、work-queue、biopsy active 域。上一轮 B2 的 F-E 证据只测了 work-queue，此面当时未暴露。
- 定级理由：D1-33 字面「`/articles` 与其可见的各队列都不再出现」未完全兑现；但它不是本轮改动引入的回归（属主自己也能看到，T1-B/C 归档功能自带的缺口），且五条 FAIL 的机制面已封死。若主控对 D1-33 从字面从严，可将 F-E 记为「关闭不完整」并升 FAIL 携带项——交主控裁定。修法便宜：该端点照 `list_articles` 的模式补一次属主库归档键过滤 + 同款 503 try/except，单点插入、不碰 HIGH 符号。

### 应修（1 条）

**NF-2　归档读失败的存储级故障注入无用例（变异 m-b 全绿）**
- 作者的 F-D 用例用 `mock.patch.object(corrections, "archived_report_keys_for", boom)` 在**函数级**替换——恰好绕过了 `archived_report_keys_for` 内部的 fail-open 回退。我把内部 `except → return set()` 变异回去（变异 m-b），**commands/team/remediation 全部用例保持绿**：即 D1-32 的核心修复本身没有判别力，现有绿全靠调用点的 503 译码。
- 建议补一个单元级用例：对坏字节 `.db` 调 `archived_report_keys_for` 断言抛 `ArchiveUnavailable`（我的探针已证明真实路径会抛）。一分钟成本的用例，堵住回退变异。

### 建议（3 条）

- **NF-3** `_MOVABLE_KINDS`（review_corrections.py:107）定义后无任何引用——死代码，S-4 同款清理。
- **NF-4** 作者参数化「每存储写入→409」只覆盖 6/14 存储；我实测其余 8 个行为正确，属测试覆盖缺口（把 §2 表里缺的 8 个存储补进参数化列表即可）。
- **NF-5** 0 字节行两条下载路径判据不对称：历史 id 路径按 `archive_state` 判（未标记→200），batch_id 路径 `_history_payload_missing` 按 `length(content)` 判（0 字节→410）。实际上传层拒空文件（413），仅在直呼存储层造行时可见；建议统一到显式标记口径。

## 5. 自造变异（7 个，作者未做过；均在草稿区副本上）

| # | 变异 | 结果 |
|---|---|---|
| m-a | `import_review_presentation.review_projection` 去掉 `AND r.state!='withdrawn'` | **红**：`FailA::test_withdraw_staged_leaves_pending_and_blocks_activate`（view_total/attention 断言） |
| m-b | `archived_report_keys_for` 的 except 改回 `return set()`（撤销 D1-32 核心） | **绿（全部用例）——测试缺口 = 应修 NF-2** |
| m-c | `list_articles` 成员分支改回读成员自己库（撤销 F-E） | **红**：`TeamRemediation::test_members_do_not_see_archived_report`（:234） |
| m-d | `_assignment_rows` 去掉归属不等判断 | **红**：`FailB::test_split_rejects_foreign_decision` |
| m-e | `_DIGEST_SQL` 删 highlights 项 | **红**：`Nc1::test_annotation_write_invalidates_preview` + `test_each_work_store_write_invalidates_preview` |
| m-f | `_execute_withdraw` 不置 `state='withdrawn'`（回退 D1-29 核心） | **红**：`FailA::test_withdraw_staged_leaves_pending_and_blocks_activate` |
| m-g | 详情存储截断回退 `rows[:200]`（回退 N-P1） | **红**：`Np::test_preview_details_reachable_240` |

6 红 + 1 绿；绿的那条就是 NF-2 的证据。变异副本与一次性输出已删。

## 6. 作者两项自述的独立核实

- **`prisma_task_metrics.staged_records` 未排除 withdrawn（自述未验证）**：**实测无影响**——公式只数 `state=='staged'`（prisma_task_metrics.py:283），withdrawn 行已换状态，天然不计。作者可以关闭这项担忧。
- **团队 `/work-queue/{stage}` 503 只改未测**：**已补测**——故障注入下 member `/work-queue/screen` 503（探针），eligible/_team_queue 两个调用点均验证。

## 7. 未验证范围（如实声明）

- 未跑浏览器/前端用例（本轮无前端改动，custom_frontend 零 diff）。
- 成员「自己的私人数据仍可见」未真实演练（团队写窗未开时成员导入 403）；仅代码论证（过滤为减集）。
- 旧任务包**整包**导入（带/不带 archive_state 列）未演练；只演练了旧 schema 库的打开 + ALTER + 读取。
- 更新检索增量入库、held 批次替换提交两条链路对 withdrawn 行的排除为**读码确认**（`initial_save` staged 查询 `state='staged'`、`prepare` 显式排除），未端到端构造。
- N-S1 的 UNC 路径与大小写差异（Windows）未构造夹具（junction、`..` 已测）。
- 1000 行整边界未端到端（1001 → 413 scope_too_large 已测；端点侧 1200 行由作者用例覆盖）。
- 新测试文件 703+264 行未逐断言复核语义（以变异与亲跑代替）。
- 未做跨进程并发；GitNexus 索引基于主检出（落后工作树 5 提交），新符号 impact 为 UNKNOWN（与作者报告一致），已按 diff 人工核对调用方。

## 清理

- 删除：`D:/rf-irl-scratch/t1/D/review/tmp/`（全部 pytest/探针临时目录）、变异副本 `mut/` 与备份 `mut_orig/`、一次性调试脚本 `tmp/pd/dbg.py`。
- 保留：`probe_d1_solo.py`、`probe_d1_extra.py`、`probe_d1_team.py`、`NOTES.md`（第 50 分钟进度落盘）与本 REVIEW.md。
- 磁盘：清理前后 D 盘均约 55 GiB 可用，未触发 §7 停线。

---

## Delta 复核（`034fe73..f10ea24`）

DELTA VERDICT: PASS

- 复审副本 `D:/rf-irl-rev1m`（detached @`f10ea24`，零写入）；探针与变异在 `D:/rf-irl-scratch/t1/D/review/delta/`。时间约 25 分钟。

**1) 必须修 NF-1（/coding/queue 不过滤归档）——已关闭（实测）**
- 单人探针：归档后 `GET /coding/queue` total=0、`progress.total=0`、队列键为空；restore 后恢复 total=1（`probe_d2.py` DELTA-1/3）。作者活动视图矩阵（`ACTIVE_VIEWS`=/articles、work-queue×3、/coding/queue）+ 团队三账号矩阵用例亲跑绿（round 20P / team 4P）。`coding_queue_ep` 成员分支读属主库归档键、读失败 503，与 `list_articles` 同构（读码核对 main.py:6160-6196）。
- **漏网扫查发现 1 条残留（应修 NF-6）**：`GET /progress` 的 `coding.total` 仍按未过滤的 `coding_queue(db)` 计数——归档后实测 **`/progress.coding.total=1`（归档报告仍被计入）**，`coding_queue_ep` 的同口径修复只传给了自己端点的 progress（main.py:6195），没有传到 `/progress`（main.py:4913）。仅泄露计数、不暴露键与标题、不构成写入口，定**应修**（严于此前 coding/queue 露键定「必须修」的梯度）。同族嫌疑（读码未实测）：`review_workflow_api.py:860` 与 `team_progress.py` 的团队编码进度也未传过滤队列。修法同款：把过滤后的键集传进 `coding_progress(queue=…)`。

**2) 应修 NF-2（存储级故障注入）——已关闭（变异实证）**
- 注入方式真实为存储级：属主库里 `ALTER TABLE … RENAME` 后重建**同名但缺 `report_id` 列**的归档表（`has_table` 仍真、同库其它表可读，SELECT 触发真实 `OperationalError`）——不是再 mock 内部函数（test_irl_remediation_round.py:379-396）。
- **我的变异 m-b（except 改回 `return set()`）在 delta 上重做：两个存储级用例全红**（`test_archive_helper_raises_on_storage_fault`、`test_archive_storage_fault_returns_503_on_every_active_view`）——上一轮 m-b 全绿的缺口已补上判别力。
- 用例断言五端点 503、`error_code=storage_unavailable` 且**响应体不含归档键**（`assertNotIn(archived_key, response.text)`）；团队三方矩阵用例亲跑绿。

**3) 14 存储参数化——已关闭**
- 用例内有硬对照：`assertEqual({参数化表名}, {t for t,_,_ in _DIGEST_SQL})` + `len==14`（:617-621），漏表即红；14 个「预览后写入→409」亲跑绿。表外写入路径再想两个：`articles` 行更新与 `coding_dimensions` 新建维度——均不改变任何 `work_counts`/预览效果依赖，不入摘要属合理设计，非缺口（维持上一轮结论）。

**4) 两个提交未引入新问题（1 条残留除外）**
- `coding_progress` 签名变化是**纯增参**（`queue=None` 缺省走原 `coding_queue`），全部既有调用方（main.py:4913、review_workflow_api.py:860、research_trace_api.py:235）行为不变。
- `_history_payload_missing` 改显式 `archive_state`：升级前旧库由 `_connect` 的 PRAGMA ALTER 补列（默认 'available'，旧行不受影响，读码+上一轮实测）；`content IS NULL` 分支保留「行不存在/已修剪→缺失」旧 410 语义（本 schema `content NOT NULL`，NULL 仅历史修剪形态）。未标记 0 字节行：历史 id 路径 200（0 字节）、batch 路径 404（该路径本就不能按工作流 batch id 定位历史行）——两路径都不再误报 410，对称性可接受（实测 DELTA-4）。
- 禁改符号零改动：本范围 diff 无任何触及四符号的 +/- 行；review_workflow_api.py/shared_corpus.py/dedup.py/db.py 整文件零 diff；main.py hunk 仅 4844/4851/6147。行尾：新范围文件全 `i/lf w/lf`；main.py 仍 `i/mixed`，字节计数 CRLF=10891、**LF-only 恒为 2**（仅新增行走 CRLF）。
- delta 测试亲跑：round **20 passed** / team **4 passed** / commands 14 passed / scan_dynamic_sql 25 passed / w6_openapi 15 passed（全新临时目录、逐文件）。作者自报 m-q、m-d2 变异红未重做（其红迹象与用例结构自洽，且 m-b 我已独立重做红）。

**未验证范围**：团队 coding/queue 的成员私有键保留场景（团队写窗 403，与上轮同限）；`/progress` 与 review_workflow_api:860、team_progress 的团队侧计数残留未逐一实测（仅 `/progress` 单人实测，其余读码）；m-q、m-d2 未重做；整库损坏形态的故障注入未测（作者已如实申报）；OpenAPI 未重新导出核对（无新路由，test_w6_openapi_export 绿）。

清理
- 删除 `D:/rf-irl-scratch/t1/D/review/delta/tmp/`（全部 pytest/探针临时目录）、`delta/mut/`（m-b 变异副本）；保留 `delta/probe_d2.py`。
- 磁盘：D 盘约 55 GiB 可用，未触发停线。
