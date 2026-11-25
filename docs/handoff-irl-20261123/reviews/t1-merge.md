# 任务 1 · 合并步骤 独立复审（复审者：异构模型 g-flash 新实例；受审 `f10ea24..e580570`）

VERDICT: PASS-with-notes

结论一句话：三次合并零丢改动、语义成立；小整改四项全部落实且行为等价；行尾事故无残留；
23 个回归文件全绿（3 个静态套件需完整仓库，在只读副本上复跑全绿）；补测的 8 个场景
全部符合预期。无「必须修」；2 条「应修」（测试判别力缺口、503 载荷双轨待统一）；
5 条「建议」。作者报告与实测一致，未发现自评虚高。

---

## 0. 复审方法与工作量

- 独立导出 `e580570` 代码副本（`git archive` → 草稿区 `review/code/`），全部变异与
  探针都在副本上做；只读副本 `D:/rf-irl-rev1n` 只跑了 git 只读命令与 3 个需要完整
  仓库的静态套件（各自独立临时目录，pytest 不落盘到副本）。
- 归一化 diff 比对（剔除 index/@@ 行号行后逐行比较）验证每个合并两侧的对称性。
- 真实 HTTP + 真实 SQLite 探针 3 组（probe_a / probe_b / probe_pf3）+ 激活复活探针
  （probe_m4）+ 变异 8 次（4 次有效变红、4 次未奏效并如实记录）。

## 1. 逐条结论

### 必须修（0 条）

无。

### 应修（2 条）

**A-1（应修·测试判别力）`test_irl_merge_scenarios.py` 对「撤回行被普通激活复活」无判别力。**
位置：`build/tests/test_irl_remediation_round.py`（C-B4 家族）与
`build/tests/test_irl_merge_scenarios.py`（S1/S2）。实测：三个方向的变异
（batch_summary 放宽 `state!='withdrawn'` 过滤、activate 的 SELECT 放宽
`state='staged'`、activate 的 UPDATE 不判状态）全部**未使任何用例变红**——
S1/S2 只覆盖「重导复活」，撤回后**同一批次直接 activate** 的复活路径只有我的
探针（probe_m4，证据 `logs/probe_pf3_evidence.json` 同目录）在无变异代码上
正向验证（activate 200、states 不变）。复现：对代码副本应用
`scripts/mutations2.py` 的 M4b / `mutations3.py` 的 M4c（锚点见
`logs/mutations.json`），`pytest build/tests/test_irl_merge_scenarios.py -q` 仍 8P。
建议：给 S1 补「撤回 → 对原批次 activate → 断言 states 不变」一步（现有夹具
顺手可加）。

**A-2（应修·交接决策）503 载荷双轨不统一，需主控在交接文档定统一方向。**
见 §4 端点清单。同一「属主库读不到」现状三种形态并存（字符串 detail / 结构化
`import_review.storage_unavailable` / 结构化 `search_strategy.storage_unavailable`
且无 `retryable` 字段）。不阻塞本合并（e580570 的两处新译码各自与**邻近既有**
端点一致，属于历史分叉的自然延伸），但 T1-F 马上要让 `/progress`、`/stage2/queue`
复用 `_archived_report_keys_for_view`，统一口径应在 T1-F 之前定。

### 建议（5 条）

**S-1** `POST /analysis/studies` 的「保存已成功、读回失败 → 503」重试安全：
实测同载荷重发幂等（probe_b P-G：同一 study 二次 POST → 200，单条研究、links
恰好 CB1+CB2 无重复）。`save_study` 按 study id upsert、按报告集合同步（D1-61），
同载荷重放不会产生重复行。残余风险：若客户端在重试前改了 body（换 links），
会覆盖他人刚补的关系元数据——这与合并前 save 语义相同，非本次引入；建议交接
文档写明「503 后原样重放安全、改载荷重放等同一次新的保存」。

**S-2** ERIC 入口的响应组装在写入之后（`custom_backend/eric_search_api.py`
`eric_import` 末段 provenance/history 组装引用 `fetched["endpoint"]` /
`"total_hits"`）：fetch 阶段有 never-500 闸门，组装阶段没有。我两次探针
（mock 契约缺键）实测「写入已发生（新 staged 行）而响应 500」。真实 fetcher
恒提供这些键，产品路径不可达，故仅建议：组装段也纳入降级 409 闸门，或注明
契约由 `fetch_eric_import` 保证。

**S-3** D1-69 交叉扫描结论：除已披露并修的 C-B4 外，全测试目录
（`grep 同题/不同刊/Journal C`）没有第二个「靠旧口径碰巧绿」的夹具——
`test_irl_entry_unification.py:561`（仅年差→弱相似）、`:611`（载体差→待核）
与 D1-69 一致。作者建议的后续扫描可以降级为常规检查。

**S-4** `context_version` 根治确认「只容忍缺表」：`review_corrections.py:347`
先 `has_table` 判否 → `{'token':None,'version':None,'catalog_revision':None}`；
表存在但行损坏/坏库/锁忙仍走裸 SELECT 上抛（M1 变异去掉容忍 → legacy 用例红，
`logs/mutations.json`）。无害；建议 T1-F 顺带确认前端对 `null` 的处理
（作者报告 §13.4 同条）。

**S-5** 白名单钉集注释 `test_scan_dynamic_sql.py:233` 保留了 re-key 历史
（2444→2469），当前值 2469/518 与白名单一致（`git show e580570` 实测，无 2444/517
残留）。

## 2. 三次合并逐文件核对（重点 1）

方法：对每个合并 M（父 P1=主线、P2=旁支），`git diff P2 M` 归一化后与
`git diff <merge-base> P1` 比对、`git diff P1 M` 与 `git diff <base> P2` 比对。

| 合并 | base（git 自算） | P2→M vs base→P1 | P1→M vs base→P2 | 结论 |
|---|---|---|---|---|
| M1 `28d6a13` | `54a4693` | 14 文件，除 `test_irl_remediation_round.py`（合并侧多 6 行）外逐字相等 | 5 文件 vs 4：差恰为该测试文件的夹具修正（27 行） | **吻合**：唯一差异就是披露的 C-B4 夹具修正，且就在合并提交内（§2.1） |
| M2 `331d33a` | `983a692` | 17 文件逐字相等 | 18 文件逐字相等 | **零丢失** |
| M3 `24c8c4f` | `dead9de` | 30 文件逐字相等 | 2 文件（新增 `task_package_api.py`、`test_irl_package_version.py`）逐字相等 | **零丢失**（确认 67ec142 相对 dead9de 只增两文件） |

关键文件均在上述文件清单内核对：`main.py`（注册区/`_UPLOAD_SIZE_RULES`/端点）、
`coscreen/review_corrections.py`、`review_imports.py`、`review_identity.py`、
`task_package_api.py`、白名单、钉集、`docs/openapi.json`（哈希链见 §3）、
`docs/API_REFERENCE.md`（含于 M2 的 18 文件清单）。

### 2.1 C-B4 夹具改法裁定：正当
diff 实测（`f10ea24..28d6a13`）：第三条改 `authors="Okafor, Ada"`（弱相似轴），
journal C / year 2019 保留，**断言行零改动**，docstring 写明原因。该用例的判别力
由本轮变异 M5（T1-D 报告所列「历史 awaiting 不并入排除集」家族）延续——本轮
M3/M4/M5c 变异中涉及 awaiting 分组的部分在 `test_irl_remediation_round.py`
20P 全绿下无法证伪其减弱，且该文件在合并 1 后无其他改动。无断言削弱。

## 3. 生成物 / 禁改 / 行尾（重点 4、6）

- **OpenAPI sha256**（`git show <rev>:docs/openapi.json`）：
  `f10ea24`=7208…、`28d6a13`=7208…（合并 1 未动）、`b26f52c`=`331d33a`=`24c8c4f`=
  `e580570`=ae3ce230…（与旁支逐字节相同，哈希实证）、`67ec142`=dda7…（旁支自基
  未动，合并取主线侧正确）。「与旁支版本逐字节相同」成立；`test_w6_openapi_export.py`
  在 rev1n 复跑 rc=0。
- **白名单 re-key**：`main.py:2469`、`analysis_storage.py:518` 在白名单与钉集
  （`test_scan_dynamic_sql.py:173/233`），无旧值残留；`test_scan_dynamic_sql.py`
  rev1n 复跑 25P。
- **禁改零改动**（f10ea24..e580570）：`coscreen/db.py`、`shared_corpus.py`、
  `review_workflow_api.py`、`analysis_audit_report.py` 整文件 diff 为空；
  `WorkflowRuntime.context`、`_screener_db`、`ensure_analysis_storage` 函数体
  提取逐字相同；`custom_frontend/` 零 diff。
- **行尾**：Python 字节计数（非 grep）`f10ea24`→`e580570` 五个时点
  `main.py` 均为 CRLF 10891→10891→11101→11101→11113、**仅 LF 行恒 2**、
  lone-CR 0；`24c8c4f..e580570` 改动的 4 文件中 3 个 `i/lf w/lf`、
  `main.py` `i/mixed w/mixed`（`git ls-files --eol`）。CRLF 事故**无残留**；
  e580570 对 main.py 的 diff 仅含披露的四段（辅助函数、两处调用点、
  `/analysis/studies` 两处 503 译码）。

## 4. 两种 503 载荷端点清单（重点 3，给交接文档）

**形态一：字符串 detail** `HTTPException(503, SCREENER_LIBRARY_UNAVAILABLE_MESSAGE)`
（前端经 interface_locale.js 翻译）：
`WorkflowRuntime._screener_library_503()`（review_workflow_api.py，工作流读写入口）、
`_screener_db`（main.py 1762/1765）、`_coding_evidence_read`（3081/3083）、
`_register_fresh_team_protocol`（3594）、`export_matrix_ep`（5548）、
`_arbitration_double_blind_guard`（5798）、`server_merge_screening_arbitration`（5926）、
`import_scheme_ep`（6274/6276）、**`analysis_studies`（6328）与 `analysis_save_study`
读回段（6354）＝e580570 新增**、`_collect_manuscript_data`（11029/11033）。

**形态二：结构化** `{error_code:"storage_unavailable", message_key, params, retryable}`：
`_archived_report_keys_for_view`（main.py 2690，服务 `GET /articles` 与
`GET /coding/queue`；`message_key=import_review.storage_unavailable`、
`retryable:true`）＝e580570 抽取的两端点；
`analysis_save_study` 的 `layout_conflict` 升级失败段（6343；同 error_code、
`params={"reason":…}`、`retryable` 按冲突类型）；
`_living_review_library`（10224/10231；`message_key=search_strategy.storage_unavailable`、
**无 retryable 键**——第三种变体）。

**统一建议**：以形态二（含 `retryable`）为目标——机器可读、`message_key` 已被
前端词条覆盖、`_archived_report_keys_for_view` 是 T1-F 要复用的卡点；但 `/analysis/studies`
两处新译码此刻跟随邻近端点用形态一并非错误，统一涉及响应形状变更与前端适配，
应作为独立小任务（附回归：现有断言 503 的用例分布在这两形态上），不要在 T1-F
顺手改。

## 5. 合并后语义补测（重点 2）

**任务包 × `layout()`（probe_b，全过）**：
- single（legacy 单键）：导出 data_version=1/min_reader=1 → 导入 200。
- composite（`save_study` 触发惰性迁移）：data_version=2/min_reader=2 → 导入 200，
  导入库主键 `(study_id, zotero_key)`、studies/links（role=primary、
  lifecycle_state=live）完整保留。
- absent（成员库 DROP review_reports 模拟旧库）：清单如实报、data_version 保持 1
  → 导入 200。
- 篡改 `min_reader=3`：preflight 与 import 均 409 结构化
  `package_requires_newer_reader`（params 带 min_reader/reader_version），
  **任务数零增长**（写入前拒绝）。
- **撤回 × 任务包**：源任务撤回行随包迁移后保持 `withdrawn`，导入端对全部批次
  activate（200）后仍 `withdrawn`、articles=1——包迁移不是复活通道。

**成员视角待核计数（probe_a，server 模式真实团队）**：属主导入
seed+冲突对（回执 awaiting=1、n_duplicates=0、activated=0）；成员与属主的
/articles（total=1，仅 PS1）、screen/coding 队列（空）、progress（三段完全一致）、
`analysis/studies`（200）逐项一致——待核记录不进任何成员视图。

**五入口 × 撤回重导**：RIS/CSV 同字节（作者已测，不重复）；本轮补：
- **Zotero 风味 RIS**（带 SP/VL/AB/LA 字段）经 `/import`：撤回后重发回执
  pending=0/awaiting=0/staged=0，states 保持 `[withdrawn, active]`。
- **更新检索路径**（`/import` + `hold_for_replacement=true`；`/living-review/import-update`
  本身固定 409 引导到受保护导入，代码注释与实测一致）：200、pending=0/awaiting=0、
  撤回行不复活、articles=1。
- **ERIC**（`fetch_eric_import` 在网络边界打桩、其余全真实）：写缝确为同一
  `review_imports.upload`（撤回行未复活、articles=1；新生成 RIS 字节不同 → 合法的
  新 staged 源行）。见 S-2 的 500 注记（mock 契约缺键所致，产品路径不可达）。

## 6. 变异表（重点 5，`logs/mutations.json` 全记录）

| 变异 | 锚点文件 | 结果 | 判定 |
|---|---|---|---|
| M1 去掉 `context_version` 缺表容忍 | review_corrections.py | **RED**（1 failed） | 有效 |
| M2 `list_studies` 改开第二连接（裸 sqlite3） | review_analysis.py | green | 未奏效（测试打点的是 `workflow.connect`） |
| M2b 同义变异改经 `workflow.connect(ro)` | review_analysis.py | **RED**（`test_list_studies_does_not_open_a_second_connection`） | 有效 |
| M3 `_archived_report_keys_for_view` 吞异常返回空集 | main.py | **RED**（remediation_round 存储故障注入 2 failed） | 有效 |
| M4 batch_summary 放宽 withdrawn 过滤 | review_imports.py | green | 未奏效（回执不走该投影） |
| M4b activate SELECT 放宽 staged 过滤 | review_imports.py | green | 未奏效（下游仍按行状态处理）→ A-1 |
| M4c activate UPDATE 加状态分支 | review_imports.py | green | 未奏效（行未入选）→ A-1 |
| M5b `n_duplicates=len(articles)`（db.py ImportSummary） | db.py（副本） | green | 未奏效（S3 回执字段走 activation 分支） |
| M5c 回执 `n_duplicates` 置错误常数 | review_imports_api.py | **RED**（S3 failed） | 有效 |

有效变异 4/9；「撤回行激活复活」方向三次尝试未打出红（A-1 的依据）。所有变异
均在草稿区代码副本上做并即时还原（.mutbak 恢复，变异后副本已删除）。

## 7. 回归结果（重点 7）

23 文件，在导出副本（18 文件）+ 只读副本 rev1n（3 个需完整仓库的静态套件）分两批，
逐文件、独立短路径临时目录，team 套件单设 `REVIEWFLOW_MODE=server`：

- 全部 rc=0：11 个 `test_irl_*`（merge_scenarios 8P、corrections_commands 14P、
  corrections_team 4P(server)、identity_occurrences 24P、import_entries 5P、
  remediation_round 20P、remediation_team 4P(server)、entry_unification 22P+43sub、
  study_links 33P、analysis_guard 43P、package_version 17P+10sub）；
  `test_report_evidence` 40P+8sub、`test_r9_l1_history_sources` 22P、
  `test_216_entrypoint_coverage` 8P、`test_216_team_entry_static_gate` 5P、
  `test_2_1_5_w7_tables` 44P+3sub、`test_2_1_5_sof_judgment` 25P+6sub、
  `test_product_audit_synthesis_report` 4P、`test_2_1_5_w5_archive_package`
  104P+22sub、`test_r9_l6c_ipd_family` 38P；
  rev1n 上 `test_scan_dynamic_sql`、`test_w6_openapi_export`、
  `test_r9_l7c_static_gates` 全绿。
- 说明：这 3 个静态套件在我的部分导出副本首跑出现 29F/1F/9E，定因为副本无 git、
  无 `custom_frontend/`（失败信息自证「git 不可用或不在仓库内」），非产品回归。

与作者自报「50 文件全绿」无矛盾（本轮只跑任务书点名的 23 个 + 复审自选 0 个）。

## 8. 未验证范围

1. Zotero 桌面客户端入口与 ERIC 入口用的是**打桩/同缝推断**+真实 HTTP 管线
   （ERIC 真实联网未测，遵守只用合成数据）；`/living-review/check-now` 的外层
   编排未端到端跑（其写缝与 `/import hold_for_replacement` 相同已实测）。
2. 跨进程并发（撤回/重导/包操作互斥锁语义）未测；沿用旁支复审结论。
3. `test_irl_merge_scenarios` 之外的 27 个作者自报套件未逐个复跑（无抽查冲突信号）。
4. 浏览器/UI 与 `custom_frontend/` 行为零 diff 已验证、运行时行为未测。
5. GitNexus `impact/detect_changes` 未在本轮重跑（作者报告 §9/§10 的 MEDIUM 归因
   为陈旧索引行号漂移，与其 diff hunk 人工核对一致；本轮逐 hunk 抽核 e580570 的
   84 行仅落披露区段）。

## 9. 清理

保留：本报告、`review/probes/`（probe_a/probe_b/probe_m4/probe_pf3）、
`review/scripts/`（run_suite.sh、run_three.sh、merge_check.py、mutations*.py）、
`review/logs/`（summary.log、23 份套件日志、mutations.json、3 份探针证据 JSON）。
删除（显式路径）：`D:/rf-irl-scratch/t1/MERGE/review/tmp`（全部 pytest/变异/探针
临时目录）、`D:/rf-irl-scratch/t1/MERGE/review/code`（导出代码副本）。
只读副本 `D:/rf-irl-rev1n` 未写入任何文件。
