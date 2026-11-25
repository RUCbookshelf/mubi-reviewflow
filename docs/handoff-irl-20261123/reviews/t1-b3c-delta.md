VERDICT: FAIL

# 任务 1 · B3c delta 再审（范围 `597153c..76251fd`，七个提交）

- 只读副本：`D:/rf-irl-rev1l`（detached @ `76251fdfdb7678016d7b915cc9bf5ec2011dc2e0`，`git status --porcelain` 为空）。全程只读，未改副本、未提交/推送、未 stash/worktree。
- 基线对照：`D:/rf-irl-base` @ `30836898`（用于逐字节与哈希对照）。
- 草稿区：`D:/rf-irl-scratch/t1/B3c/review/r3/`（探针、变异副本、分别的临时目录）。全部用进程内 `TestClient` + 临时目录，未起监听实例（故无端口需关）。
- 磁盘：D 49G / E 22G 可用，全程未触 5.5 GiB 停线。
- GitNexus（cwd `E:/mubi-reviewflow`，仅 impact）：`selected_effects` MEDIUM(16 direct)、`save_study` LOW、`analysis_influence` LOW；新模块符号不在基线索引（`_guard_relations` / `check_dependent_selected_inputs` / `report_relation_index` 均 not found → UNKNOWN，与本轮前两次同口径）。未执行 analyze/index/remove/clean。

结论：**两次复审的 16 条发现中 15 条确已关闭、1 条未真正关（D1-66 的稿件 GRADE 节）；另有 1 条 D1-59 未完成（4 个触守卫端点未传属主库索引）与 1 条 N-2 精确性缺口（带引号/多空隔的外键引用漏判）。** 主体质量高、可逐条复现，但两条「必须修」的整改在没有用例保护的地方留了死角，因此判 **FAIL**。

---

## 一、两次复审发现逐条关闭表

| 编号 | 级别 | 结论 | 证据 |
|---|---|---|---|
| M-1（D1-60） | 必须修 | **已关闭** | 实测：桌面模式 legacy 任务首读 `GET /analysis/studies` → 200、`context_version: null`（`probe_legacy.py`）；`main.py:6252-6258` 先 `has_table(conn,"workflow_state")` 判表，无则给 `null`。二次读变不透明串（`store.migrate` 已补表）。 |
| S-1（D1-57） | 应修 | **已关闭** | 主控探针 `stale_backup_probe.py` 原样在 rev1l 上跑 → `STALE-BACKUP-PROBE: backup matches the migrated database (PASS)`；`_verified_backup` 已无「可用即复用」早返回（`review_report_links.py:175-208`，总是临时名→校验→`replace`）。 |
| S-2（D1-61） | 应修 | **已关闭** | 实测（`probe_d61.py`）：rowid 空洞 + 既存悬挂 `study_id=GHOST` → 升级成功、悬挂行原样保留；`articles` 一侧悬挂（`zotero_key` 不在 articles）同样保留；业务键差集（`_dangling_links`，`review_report_links.py:258-263`）能识别新注入悬挂。 |
| S-3（D1-61） | 应修 | **已关闭** | 实测（`probe_d61.py` B 组）：不传 `links` → role/locator/basis 与 `effective_version` 全部不变；省略 links 增挂新报告 → 新报告默认值 v1、既有保留；显式 `links=[]` 仍复位（v 1→2）；显式部分 links → 未列出者复位（全量保存语义，见 §新发现 S-1 注）。`living_review.py:543` 单报告位置参数调用仍安全。 |
| S-4（D1-62） | 应修 | **已关闭** | 用例 `test_ipd_request_for_archived_report_is_rejected`（`test_irl_study_links.py:869`）实测 400「each study source must be linked…」，docstring 写明 D1-46 有意收紧；reports[] 归档剔除、links[] `include_archived` 仍含。 |
| N-1 | 建议 | **已关闭** | 用例 `test_partial_composite_is_treated_as_single`（`:593`）；变异「layout 只看主键」→ 红。 |
| N-2 | 建议 | **部分关闭**（精确性仍漏引号式引用，见新发现 S-2） | `review_reports_history` 表 / 注释里的表名子串不再误判（实测 UPGRADED）；真 `REFERENCES review_reports` 表、view、trigger、大写写法仍判 `layout_conflict`。但 `REFERENCES "review_reports"`（带引号）与 `REFERENCES  review_reports`（双空格）**漏判**。 |
| N-3 | 建议 | **已关闭** | `main.py:6275-6278`：`retryable = exc.code != REASON_LAYOUT_CONFLICT`；既有用例断言翻转为 `assertFalse`（裁定内有意变更）。 |
| N-5 | 建议 | **已关闭** | `_has_study_updated_at` 与两列兜底分支已删（`git diff` 可见 -8 行），产品路径等价。 |
| F1（D1-65） | 必须修 | **已关闭** | 旁表 DDL 无外键（`review_analysis.py:574-578`）；实测写理由 → 模拟注册表追加码 → `_connect` 成功、新码进 CHECK、理由行保留（`probe_seq.py`、作者用例 `:650`）。 |
| F2（D1-66） | 应修 | **部分关闭**（稿件 GRADE 节未标待复核，见新发现 M-1） | SoF / sensitivity-view / 稿件合成节+Egger 节 / grade-export 均 200 + 待复核标记（实测 `probe_degrade2.py`）；运行级 409 保持；同输入 GET synthesis 与 POST runs 同码（`probe_same409.py` → `same_code: true`）。但稿件 GRADE 节因死代码未标（见下）。 |
| F3（D1-67①） | 建议 | **已关闭** | suggested pairs 与 confirmed 同键排序（`review_analysis.py:849-852`）；打乱 JSON links 顺序 → pairs 与 `data_sha256` 不变（`probe_hash.py` order_shuffle: sha_equal/pairs_equal 均 true）；变异删 suggested sort → 红。 |
| F4（D1-67②） | 建议 | **已关闭** | `data_sha256` 哈希体剔除 `selection_gaps`/`issues`（`analysis_storage.py:581-586`）；**同输入哈希与基线逐位相同**（base=`49a5871f…8fe`，head=`49a5871f…8fe`）；按基线键集复算 == 存储值；变异「哈希含 issues」→ 红。 |
| F5 | 建议 | **已关闭** | confirmed pairs sort 有用例；变异删 confirmed sort → 红（我另跑 M7 亦红）。 |
| F6 | 建议 | **已关闭** | `selection_gaps` 改升序 `sorted(...)`（`analysis_storage.py:572`）；变异改降序 → 红。 |
| D1-59 | 必须修 | **未完成**（4 端点 + SoF 未传属主库索引，见新发现 M-2） | 团队实测（`probe_team.py`）：synthesis / leave-one-out / influence / publication-bias / pet-peese / grade-auto-suggest / meta-regression / orwin / trim-fill / normal-meta 均 409 正确；但 rosenberg、bayesian/robust-meta、bayesian/prior-grid、subgroup-random 返回 200/400（单用户同输入 409/待复核），SoF 无待复核标记。 |
| D1-58 | 必须修 | **已关闭** | 实测（`probe_d58.py`）：合法 confirmed + 损坏个人行 → 仍 409（损坏行不能放行）；损坏 confirmed 行 → 200 + `issues=[{"code":"relations_unreadable","severity":"warn","rows":2}]`；`GET /analysis/synthesis` 回显 warn；leave-one-out/influence 不回显（D1-58 补充的已知限制，实测确认）。 |

---

## 二、12 项逐项结论与证据

### 1. 两次复审发现逐条关闭 —— 见上表（全部「已实测」，除 N-2 引号式、D1-59 全端点、D1-66 稿件 GRADE 节三项见新发现）。**已实测**。

### 2. D1-65 去外键后：重建成功 + 孤儿理由行行为 —— **已实测**
- 重建成功：写理由 → 模拟注册表追加 measure 码 → `_connect` 成功，`NEWMEASURE9` 进 CHECK，理由行保留、`list_effects` 正常（`probe_seq.py`）。
- **AUTOINCREMENT 序列延续**：`review_effects` 重建用 `result_id INTEGER PRIMARY KEY AUTOINCREMENT` + `ORDER BY rowid` 平移，`sqlite_sequence` 保留（实测 `seq` 重建前后一致，重建后新效应拿 `3`，不回收 `1/2`）；因此真实重建**不会**让旧理由「张冠李戴」——`result_id` 不变、理由仍归原效应（`list_effects` 实测 `(1,S1,'r-old')`）。
- **孤儿安全性**：只有「不保留 result_id 的极端重建」（旧表无 result_id 列时用 `rowid` 平移）才会产生孤儿；此时 `selection_reasons()` 仍安全返回含孤儿键的 dict（不抛错），`list_effects` 按存在行 `reasons.get(result_id)` 取值，孤儿不参与、不报错（实测 `B_selection_reasons`/`B_list_effects`）。
- **复用同一 id 的错配**：极端场景下若某新效应拿到与孤儿相同的 id，`list_effects` 会把旧理由显示到新效应上（按 id join，无其它身份核验）。但实测该路径被 `review_effect_versions` 的 `UNIQUE(result_id,revision)` 触发器挡住（直接 INSERT 复用 id → `IntegrityError`），且正常重建保留 id/序列，因此**产品路径不可达**。作者报告 §9-6 已如实列为未覆盖的极端时序；建议（非必须）在表注释或交接文档明确「理由按 result_id join，不校验效应身份」这一依赖。

### 3. D1-66 逐格/逐节降级 —— **已实测（1 处不达标）**
- SoF（CSV 与 DOCX）：守卫命中 → 200，受影响格留空、脚注含「待复核：同一样本的报告被挂在不同研究（dependent_inputs_undeclared）」；DOCX 内确含该文字（`probe_docx.py`：`docx_has_review: true`，位于 ListBullet 脚注）。
- sensitivity-view：200 + `{review_required:true, review_reason:…, cells:[], k:0}`（不论 `format` 参数，实测 None/docx/csv 三态都返同一个 JSON 信封 → 200）。
- 稿件合成节 `entry["error"]`、Egger 节 `entry["egger_note"]` 均带待复核（稿件 markdown 实测两处「待复核」）；GRADE 导出 `assessments[0].review_note` 有值、`n_studies=None`。
- **不达标**：稿件 GRADE 节。`_collect_manuscript_data` 返回的 `grade.sof` 表格行「№ of participants」= 「—」、「Comments」为空，**无任何待复核**；`grade` 里没有 `grade_review_note`（见新发现 M-1）。稿件 markdown 的「Results: GRADE」节照常渲染成一张看起来正常的 SoF 表（实测 `deg_head2.json`）。
- 无关系时派生端点与基线**逐字节相同**：SoF CSV sha=`053b1239…`、sensitivity-view JSON sha=`f95a61c6…`、grade payload 全等、稿件（归一化任务名/日期后）全等（`deg_base2.json` vs `deg_head2.json`）。
- 运行级端点保持 409；仅守卫命中时 GET synthesis 与 POST runs 同码（`dependent_inputs_undeclared`）；同时命中「已登记同 cluster」时旧 400 优先、两侧逐字节同形（`probe_same409.py`：both_get 400、both_post 400）。

### 4. D1-67 哈希与排序 —— **已实测**
- 打乱 `report_evidence_state` 内 links 顺序 → 同一效应运行 `data_sha256` 不变（`order_shuffle.sha_equal: true`）。
- 同输入哈希 == 按基线键集合算出的值：基线快照键 10 个、HEAD 12 个（多 `selection_gaps`/`issues`），但 `data_sha256` **逐位相同**（两侧 `49a5871f…8fe`）；把两个新键剔除后复算 == 存储值，只剔一个则不等（证明哈壳体确实只含基线键）。
- confirmed 与 suggested pairs 排序：删排序变异（M1 suggested / M7 confirmed）均变红；`pairs` 键序升序；`selection_gaps` 升序，降序变异（M8）变红。

### 5. D1-61 差量外键按业务键 —— **已实测**
- 既存悬挂 `study_id` 保留、升级成功（含 rowid 空洞）；注入新悬挂 → 回滚（`_dangling_links` 差集非空即抛 `REASON_UPGRADE_FAILED`）。
- 同一对 `(zotero_key, study_id)` 既存又「新增」：业务键是集合，同一个对只会出现一次，因此既存悬挂在迁移后不会被算作「新增」（实测 `A3_same_pair_preexisting` UPGRADED）——即"同一对既存又新增"在集合语义下必然判为既存，符合「不误杀」意图。
- 悬挂在 `articles` 一侧（`zotero_key` 不在 articles）：同样保留、升级成功（`A2_articles_dangling` UPGRADED）；`_DANGLING_LINKS_SQL` 的 `OR` 子句覆盖两侧。
- 注：`_DANGLING_LINKS_SQL` 用 `NOT IN (SELECT ...)`；若 `review_studies.id`/`articles.zotero_key` 无 NULL（都是主键/唯一，非空），`NOT IN` 不会因 NULL 退化。已核对 DDL 为主键，无风险。

### 6. D1-61 省略 `links` 保留元数据 —— **已实测**
- 不传 `links` → 既有关系 role/locator/basis 与 `effective_version` 不变（`B_after_omit_links` 与 `B_after_links` 完全相同）。
- 传 `links` 但漏了其中一条 → **那条被复位为默认值**（`B_explicit_partial_links`：r2 变 `primary/''/''`、`effective_version` 1→2），与「全量保存」语义一致；stderr 无声，但作者注释与用例已写明「显式传 links（含空表）仍按原语义复位」。建议在端点契约/OpenAPI 描述里显式写「传 links = 全量替换，漏传即复位」，当前只在代码注释。
- `living_review.py:543` 逐行 `save_study(db, id, label, [key])`（不传 links）仍安全：只同步该报告集合、保留其元数据（实测 omit 路径不变）。

### 7. N-2 引用检查精确性 —— **已实测（有缺口）**
- 不误判：`review_reports_history` 表、`review_reports_copy`、view 里出现 `review_reports_history` 标识符、注释含表名子串 → 均 UPGRADED（不误判）。
- 真引用仍判冲突：别的表 `REFERENCES review_reports(zotero_key)`、`CREATE VIEW … FROM review_reports`、`CREATE TRIGGER … FROM review_reports`、大写 `REFERENCES REVIEW_REPORTS` → 均 `layout_conflict`。
- **缺口**：`REFERENCES "review_reports"(zotero_key)`（引号标识符）与 `REFERENCES  review_reports`（双空格）**漏判** → 升级照常成功，但随后 `PRAGMA foreign_key_check` 对该库永久抛 `OperationalError: foreign key mismatch`（实测 `probe_quote.py`/`probe_quote2.py`：升级 upgraded=true，fk_check ERR；此后 `x_q` 的插入也失败）。这与 F1 同类——引擎级不一致却让库"看似可用"。当前仓库内无产品代码用引号写该 FK（grep 零命中），所以是「脏数据/外部工具建表」下的可用性缺陷，fail-open 方向（未误杀，但也没拦住）。建议表分支同样用 token 正则（先去掉双引号/反引号/方括号再匹配），或直接对候选表执行 `PRAGMA foreign_key_list` 判定真实引用。

### 8. D1-60 legacy `context_version: null` —— **已实测**
- 桌面模式 legacy 首读 200、字段 `null`（非空串）；有属主正常任务照旧给不透明串；任务从「无表」到「有表」（`store.migrate` 后）`context_version` 从 `null` 转有值，实测转换正常、无 500。
- **乐观锁语义**：`context_version` 在本端点只是**读响应字段**，不被前端当作提交令牌（更正命令的乐观锁用的是 `review_corrections.context_version` 的 `token`，由另一端点各自取；`custom_frontend/` 无 `context_version` 消费）。故「null==null 放行陈旧预览」不成立：本端点不参与写锁。实测两次读在 migrate 后 token 稳定相同，属正常（状态未变）。
- 更正命令端点对 legacy 库：`GET /review-corrections/capabilities` → 403「Import provenance requires verified task ownership.」（实测）；`preview` 因 body 校验先 422（我传的 scope 形状不对）。两者都**不是 500**——主控已在合并步骤另行根治，这里如实记录：legacy 库上该组端点按「无属主 → 403」处理，未见 `no such table: workflow_state` 型 500。

### 9. D1-59 团队可见性 —— **已实测（未完成）**
- 真实团队（属主≠成员，invite 201）：属主库 `actor='*'` 已确认 sample 关系、成员库有选中效应 → 成员 `GET /analysis/synthesis`、leave-one-out、influence、publication-bias、pet-peese、grade/auto-suggest、`POST /analysis/runs`、meta-regression/multiple、orwin、trim-fill、normal-meta 均 409 `dependent_inputs_undeclared`；属主自己同样 409。
- 成员库残留关系行不参与判定（`test_member_library_relations_do_not_affect_owner_guard` 实测 200、issues=[]）。
- 属主库**只读**打开：`_guard_relations` 用 `review_workflow.connect(owner_db, read_only=True)`（`mode=ro`），实测调用前后属主库 `mtime_ns`/`size` 不变、幽灵属主库路径不创建（`probe_d58.py` C 组）。
- 22 端点逐个核对传参：AST 枚举（见下）显示 main.py 内 20 个路由函数确实传了 `relation_index`；**但**另有 4 个独立路由模块（rosenberg_view / subgroup_view / bayesian_robust_view 的 fit+grid）与 tables_api 的 SoF 未传，见新发现 M-2。
- 禁改符号：`_screener_db` AST 比对 same（`_screener_db` 签名 `(info, screener, *, ensure=True)` 未变；`_guard_relations` 调用 `_screener_db(..., ensure=False)` 只是使用既有参数）。

### 10. D1-58 损坏关系行 —— **已实测**
- 不拦运行（损坏 confirmed 行 → 200）；warn 进运行快照 `issues` 与 `GET /analysis/synthesis`（实测 `rows: 2`）；其余读端点不回显（已知限制）。
- **409 判定不受损坏行影响**：合法 confirmed + 损坏个人行 → 仍 409；损坏行只让「那条」按无关系处理，不让应拦的输入放行（`A_valid_plus_corrupt: BLOCKED (correct)`）。

### 11. 测试质量 —— **已实测**
亲跑（cwd=rev1l，各文件独立 TEMP/TMP/COBOOKSHELF_DATA_DIR）：
- `test_irl_study_links.py` **33 passed**；`test_irl_analysis_guard.py` **42 passed**。
- 回归：`test_report_evidence.py` 40P+8sub、`test_r9_l5c_dependent_reml_runs.py` 49P+17sub、`test_2_1_5_review67_backend_lows.py` 27P、`test_r9_l6c_ipd_family.py` 38P、`test_r7_mm6_key_migration.py` 12P、`test_scan_dynamic_sql.py` 25P、`test_2_1_5_w7_tables.py` 44P+3sub、`test_2_1_5_sof_judgment.py` 25P+6sub、`test_w6_openapi_export.py` 15P、`test_216_entrypoint_coverage.py` 8P、`test_216_team_entry_static_gate.py` 5P、`test_r67_stat_fixes.py` 19P、`test_r67_identity_datalayer.py` 25P+3sub。全绿，无一放宽。

自造变异（fresh `git clone`，跑 guard+study_links；基线 42P/33P）：

| # | 变异（我自造） | guard | study_links | 判定 |
|---|---|---|---|---|
| M1 | 删 suggested pairs sort | 1 failed | 绿 | 有用例 ✔ |
| M3 | 哈希体偷偷含 `issues` | 1 failed | 绿 | 有用例 ✔ |
| M4 | 业务键悬挂检查退化成「只比行数」 | 绿 | 2 failed | 有用例 ✔ |
| M5 | `_guard_relations` 永远返回 None（不传属主索引） | 4 failed | 绿 | 有用例 ✔ |
| M7 | 删 confirmed pairs sort | 1 failed | 绿 | 有用例 ✔ |
| M8 | `selection_gaps` 改降序 | 4 failed | 绿 | 有用例 ✔ |
| M2 | SoF 降级标记恒空 | 1 failed | 绿 | 有用例 ✔ |
| M12 | grade/export `review_note` 丢弃 | 1 failed | 绿 | 有用例 ✔ |
| **M10** | **去掉 analysis_influence 的 relation_index** | **绿** | **绿** | **测试缺口** |
| **M11** | **rosenberg 不传 relation_index（no-op，证明缺失）** | **绿** | **绿** | **测试缺口** |
| **M6** | **稿件 GRADE 节 `if False:` 抑制 note** | **绿** | **绿** | **测试缺口**（对应真实死代码） |

测试缺口（明确列出）：
1. 非 `/runs` 的触守卫端点在**团队模式**下无用例 → `analysis_influence` 漏传 `relation_index`、或 rosenberg/bayesian/subgroup/SoF 漏传，全部无法被现有套件发现（M10/M11 全绿）。
2. 稿件 GRADE 节的待复核标记无用例（作者只断言 grade/export，未断言 manuscript 的 GRADE 表）→ 真实死代码 M6 全绿。

### 12. 范围、行尾、禁改项 —— **已实测**
- `git diff --stat 597153c..76251fd`：**12 文件**（1126 insert / 126 delete）。含 `custom_backend/{main,tables_api}.py`、`coscreen/{review_analysis,analysis_storage,review_report_links,advanced_analysis,network_analysis,rob_sensitivity}.py`、两个测试文件、whitelist、`test_scan_dynamic_sql.py`。与派单七个提交一致（`rev-list --count` = 7）。
- 行尾（Python 字节计数，未用含 `\r` 正则经管道）：除 `custom_backend/main.py` 外全部 `crlf=0`（`i/lf w/lf`）。`main.py` `i/mixed w/mixed`，`597153c` crlf=10892/lf_only=2 → `76251fd` crlf=11020/lf_only=2（**仅 LF 行数恒为 2**），净增 128 行全 CRLF，无整文件翻动。
- 禁改文件 diff 为空：`coscreen/db.py`、`coscreen/review_corrections.py`、`custom_backend/review_corrections_api.py`、`review_imports*`、`review_identity.py`、`custom_frontend/`。
- 禁改符号：AST 比对 `_screener_db`（main.py）、`WorkflowRuntime.context`（review_workflow_api.py）、`sync_shared_articles`/`sync_catalog`（shared_corpus.py）**函数体逐字节 same**；`ensure_analysis_storage`、`save_analysis_run` 签名、`analysis_runs` 触发器、`review_effect_versions` DDL 在 diff 内零命中（`grep -U0` 核对）。
- 白名单与钉集同提交：`768c5d6` 改 `analysis_storage.py:517→518`，`scan_dynamic_sql.whitelist` 与 `EXPECTED_WHITELIST_KEYS` 同步；实跑扫描器 `--whitelist` → `命中 62，白名单 62，未白名单 0`，`test_scan_dynamic_sql.py` 25P。

---

## 三、新发现

### 必须修

**M-1（D1-66 未真正落地）稿件 GRADE 节的待复核标记是死代码**
- 位置：`custom_backend/main.py:10903-10909`。`except analysis_mod.DependentSynthesisInputs:` 分支在 `:10906` 设 `grade_note = "待复核…"`，但**紧接着 `:10909` 无条件 `grade_note = None`**，把刚设的值清掉；`:10926` 的 `if grade_note:` 永不成立。
- 复现（实测）：`_collect_manuscript_data(info, user, "fixed", "normal")` 返回 `grade.sof.rows[0]` = `["O（T）", "—", "无降级", …, "高 ⊕⊕⊕⊕", ""]`（Comments 空、n_studies "—"），`grade` 中无 `grade_review_note`；`GET /analysis/manuscript/preview` 的「Results: GRADE」节渲染出一张**看起来正常**的 GRADE 表，无任何待复核提示（`deg_head2.json`）。而同一输入的 `GET /analysis/grade/export` 正确（另一份独立实现，`:9445-9499`）。
- 影响：D1-66 明确要求「稿件各节」降级并标「待复核」；稿件是导出物，读者看不到任何复核提示，等同于**把守卫命中的研究数当作"无研究数据"静默呈现**。这与作者 REPORT-R3 §2「稿件 GRADE 节逐行 n_studies=None + row_assessment["grade_review_note"]」的声明不符。
- 最小修法：把 `grade_note = None` 移到 `try:` 之前（`except ValueError` 之后不要再重置）；补一条断言 manuscript `grade` 节带 `待复核` 的用例。

**M-2（D1-59 未完成）4 个触守卫端点 + SoF 端点在团队模式下不读属主库关系**
- 位置：`custom_backend/rosenberg_view.py:30`、`custom_backend/subgroup_view.py:30`、`custom_backend/bayesian_robust_view.py:48`（robust-meta 与 prior-grid 共用 `calculate`）、`custom_backend/tables_api.py:564`（`_effect_cell` 的 synthesize）与 `:672`（`_sof_rows` 的 selected_effects）。这些模块拿的是 `(task_or_404, screener_db, bad)`，没有 `_guard_relations`，直接把成员自己的筛选库传给 `selected_effects`，库层于是「从传入连接算关系」——成员库没有属主库的共享裁决。
- 复现（实测 `probe_team.py`，真实团队、属主库已确认 sample 关系）：成员调
  `POST /analysis/publication-bias/rosenberg` → **200**（单用户同输入 → 409）；
  `POST /analysis/bayesian/robust-meta` → **200**（单用户 → 409）；
  `POST /analysis/bayesian/prior-grid` → **200**（单用户 → 409）；
  `POST /analysis/subgroup-random` → **400**（「study S1 has missing or conflicting characteristic」，单用户 → 409）；
  `POST /tables/sof` → **200 且无任何待复核**（单用户 → 200 带「待复核…dependent_inputs_undeclared」）。
  对照同一团队下 11 个 main.py 端点均 409。单用户对照 `probe_single.py`：上述五项在关系写在本人库时全部按守卫命中处理（409 / 带标记）。
- 影响：D1-59 的核心断言「关系来源固定为属主库、所有调用这两个函数的 HTTP 端点都要传」**没有兑现**。团队场景下这 5 个端点对"同一样本跨研究"重复计入既不拦也不标，是 B3c 想防的那类错误仍然漏过的路径。作者 REPORT-R3 与 LEDGER 的「22 个端点全量传参」不实（实际传参的是 main.py 内 20 个路由；独立路由模块 + tables_api 未纳入）。
- 最小修法：把这 5 处的 `screener_db` 调用改为先经 `_guard_relations(info, db)` 取属主索引再传 `relation_index`；rosenberg/subgroup/bayesian 的 `register_*_routes` 需要多接一个 `guard_relations` 可调用（或在 `main.py` 注册处包一层）。补团队模式下的端点矩阵用例（当前矩阵只在单用户 fixture 上跑）。

### 应修

**S-1 导出物里「待复核」出现在脚注/JSON 隐藏字段，表格主体仍像正常数据（合同口径需明确）**
- grade/export 的 `review_note` 只在 `assessments[]`，`build_sof_table` 渲染 `rows` 时只取 `override_notes`/`comments`，所以 `rows` 的 Comments 列为空、n_studies 显示「—」（实测）。机器消费方能读到，但把它当表格渲染的消费者看到一张"研究数未知、其余正常"的表。
- 建议：要么把 note 写进 `override_notes`/Comments 列（会改变无关系时的字节，需评估 D1-66「无关系逐字节不变」），要么在契约里明确「待复核只在 assessments[].review_note / sof.rows 之外」。

**S-2（N-2 精确性残留）带引号/多空隔的外键引用漏判**
- 位置：`coscreen/review_report_links.py:234` `referenced = "references review_reports" in text`。
- 复现：建 `CREATE TABLE x_q(k TEXT PRIMARY KEY, z TEXT REFERENCES "review_reports"(zotero_key))`（或双空格）→ `ensure_composite` 成功，但之后该库 `PRAGMA foreign_key_check` 永久报 `foreign key mismatch`（`probe_quote.py`/`probe_quote2.py`）。仓库内当前无此写法，属外部工具建表下的可用性缺陷（fail-open：不误杀，但没拦住）。
- 建议：表分支改用与 view/trigger 相同的「引号剥离 + token 正则」，或直接 `PRAGMA foreign_key_list(<table>)` 判父表是否为 `review_reports`。补一条引号式引用的负对照用例。

### 建议

- **N-a** 稿件 GRADE 节的 `grade_note` 死代码若只修一处，请顺带把 `_collect_manuscript_data` 里 `except DependentSynthesisInputs` 与 `except ValueError` 两条分支统一到同一 helper，避免再次出现「except 里赋值、except 外复位」这种结构。
- **N-b** `analysis_dose_synthesis` / `analysis_dta_synthesis` / `analysis_dta_threshold_meta_regression` 调的是 `dose_analysis.synthesize` / `dta_analysis.synthesize`（不经过 `selected_effects`，与综合输入守卫无关），AST 扫描会误报；建议在扫描/审阅清单里标注这三个为「非守卫端点」，避免下一轮把它当漏传。
- **N-c** D1-65 的「理由按 result_id join、不校验效应身份」依赖当前 AUTOINCREMENT 序列延续；建议在表注释补一句「若将来改为不保留 result_id 的重建，须同步清理/重映射理由行」，作为长期护栏。

---

## 四、自造变异汇总（见 §11 表）

11 个自造变异：8 个红（有用例）、3 个全绿（M10/M11/M6）——全绿者即测试缺口，其中 M6 直接对应真实缺陷 M-1。另 M9（`selection_reasons` 无操作）与 M11（rosenberg no-op）是"证明缺失"的对照，不构成行为变异。

## 五、没有验证到的范围

1. 真实浏览器/前端对降级标记、`review_required` 信封、`selection_reason_required` 的展示（`custom_frontend/` 只读）。
2. 稿件 docx 内 GRADE 表单元格的逐格渲染位置（只核对 markdown 与 docx 全文是否含「待复核」）。
3. `sensitivity-view` 在 `format=docx|csv` 下的产物：实测三种 format 都返回**同一个 JSON 信封**（降级分支先于 format 分支），未验证这是否是前端期望的契约形状。
4. living-review / check-now 端点的团队 409（需真实外部拉取，仅代码核验）。
5. 多进程/多 worker 下 `select_effect(reason=…)` 与 effect-schema 重建的并发竞态。
6. D1-65 极端路径：「旧表无 result_id 列 → 用 rowid 平移」的真实产品可达性（我以人工 renumber 模拟）；若可达，孤儿理由的长期堆积与 id 复用需容量/语义评估。
7. `test_r9_l7c_static_gates.py`（B3a 复审跑过，203s）本轮未跑。
8. 网络盘/SMB 上的备份与 only-read 属主库打开行为。

清理：删除 `D:/rf-irl-scratch/t1/B3c/review/r3/tmp/`（全部 pytest 临时目录与探针数据根）、`mut/`、`mut2/`、`mut3/`、`mut4/`（各为一次 git clone 副本）；保留 12 个探针脚本（`probe_orphan2.py`、`probe_degrade2.py`、`probe_hash.py`、`probe_d61.py`、`probe_quote.py`、`probe_quote2.py`、`probe_team.py`、`probe_single.py`、`probe_legacy.py`、`probe_d58.py`、`probe_same409.py`、`probe_docx.py`、`probe_seq.py`、`probe_svfmt.py`、`probe_stale.py`、`mutate_r3.py`、`mut2.py`、`mut3.py`、`mut4.py`）与证据摘要（`*.json`）、`NOTES.md`。`D:/rf-irl-rev1l` 复核后 `git status --porcelain` 仍为空（未改动任何仓库文件）。


---

## Delta 复核 2（`76251fd..b26f52c`）

DELTA-2 VERDICT: PASS-with-notes

- 受审：`feature/irl-1b-study-links`，`76251fd..b26f52c`（`4388661` D1-70 全量接线 + 稿件 GRADE 节 + D1-71；`b26f52c` N-2 残留）。8 文件 `+287/−30`。
- 只读副本 `D:/rf-irl-rev1l`（detached @ `b26f52c24a5e`，`git status --porcelain` 空）。基线对照 `git archive 76251fd` → `r4/base762`。
- 草稿 `D:/rf-irl-scratch/t1/B3c/review/r4/`；全程 TestClient + 临时目录，未起监听实例；无端口需关。D 46G 可用。
- 套件：`test_irl_study_links.py` 33P、`test_irl_analysis_guard.py` 43P（各自单独跑）。**两文件合并跑时 2 个 legacy 用例失败——该现象在 `76251fd` 同样存在**（guard 套件 import 期设 `REVIEWFLOW_MODE=server`，跨文件隔离伪影，非本 delta 回归）；关键回归 `test_2_1_5_w7_tables` 44P+3、`test_2_1_5_sof_judgment` 25P+6、`test_scan_dynamic_sql` 25P、`test_w6_openapi_export` 15P（合并跑 109P+9）。

### 1（必须修 1，稿件 GRADE 节死代码）—— 已修复（实测）
`main.py:10911` `grade_note=None` 已移到 `try:` 之前，`except` 分支赋值保留。
- 单用户：`GET /analysis/manuscript/preview` 的「Results: GRADE」表行末列 = `待复核：同一样本的报告被挂在不同研究（dependent_inputs_undeclared）`；`POST /analysis/manuscript/generate format=docx` 的同一表格单元格含该文字（`single_docx.grade_has=true`，XML 片段核过）。
- 团队：preview `待复核` 出现 3 次（合成节+Egger 节+GRADE 节）、`grade_has=true`；docx 同表单元格含该文字（`grade_sec_has=true`）。

### 2（必须修 2，5 个端点团队不读属主库）—— 已修复（实测）
真实团队（属主≠成员、invite 201、属主库 `actor='*'` sample、效应在成员库）：
- rosenberg / subgroup-random / bayesian/robust-meta / bayesian/prior-grid → **409 `dependent_inputs_undeclared`**（R3 时分别 200/400/200/200）。
- `POST /tables/sof` → 200，受影响行 `review_required:true`、`review_reason_code: dependent_inputs_undeclared`、`cells.effect:""`、CSV 脚注含待复核。
- 作者全量表逐项对照我的 R3 清单：**五个漏项（rosenberg、subgroup、robust-meta、prior-grid、SoF）全部在位且实测通过，无遗漏**。我另独立实测表中其余端点（synthesis / report / leave-one-out / influence / tau2 / advanced/subgroup / advanced/cumulative / publication-bias / orwin / trim-fill / pet-peese / meta-regression/multiple / network / risk-of-bias/sensitivity / bayesian/normal-meta / grade/auto-suggest / runs）→ 全部 409；grade/export、sensitivity-view、manuscript/preview → 200+标记。
- 新触守卫路径排查：AST 复扫全树只剩三处缺 `relation_index`——`living_review._run_meta`（**无生产 HTTP 调用方**，全树调用者仅 `build/tests/*`）、`analysis_dose_synthesis`/`analysis_dta_*`（走 `dose_analysis.synthesize`/`dta_analysis.synthesize`，不经 `selected_effects`，**非守卫端点**）。与作者标注一致，无新增漏项。
- 采纳路径（`tables_sof_judgment` adopt）：单用户实测 → 409 `dependent_inputs_undeclared`（守卫预检生效）；团队在 consensus 角色门先 403（既有门，非本轮）。
- 属主库**只读**：`_guard_relations` `mode=ro`；实测 guard 调用前后属主库 `mtime_ns`/`size` 不变；import `main` 不打开/创建任务库（注册期零副作用）。
- `WorkflowRuntime.context`、`_screener_db` 函数体 AST 逐字节 same（跨 `76251fd..b26f52c`）。

### 3（应修 3 N-2 引号/多空白；应修 4 导出物待复核）—— 已修复
- N-2（`probe_n2.py`）：`REFERENCES "review_reports"`、`[review_reports]`、`` `review_reports` ``、双空格、跨行、大写 → **全部 `layout_conflict`**；`review_reports_history` / 注释子串 / 无关表 → 照常 UPGRADED；view 真引用 → 冲突。零误杀。
- D1-71 逐形态（受影响行无数值、带标记；未受影响行不变）：
  - **SoF**：`detail=1` 行 `review_required:true` + 原因码，`cells.effect ""`、`cells.certainty ""`；CSV/DOCX 脚注含待复核。
  - **GRADE 导出**：`assessments[].review_required:true`、`review_reason_code`、`n_studies:null`、`review_note`；`rows[]` 的 Comments 列（末列）= 待复核文字。
  - **稿件**：markdown 与 docx 的 GRADE 表 Comments 列待复核（见 §1）。
  - **敏感性视图**：200 + `review_required:true` + `review_reason` + `cells:[]`（三形态 None/docx/csv 都返同一信封，`format` 分支在降级之后）。
  - **未受影响行**：同库第二结局行（无守卫命中）无 `review_required`、无待复核。
  - **无关系逐字节**：`clean_grade`/`clean_sof`/`clean_sens` 与 `76251fd` **完全相同**；`clean_md` 除时间戳外相同；clean 载荷零 `review_required`/待复核。

### 4（压本轮新机制）
- provider 注入：`tables_api.register_tables_routes(..., guard_relations=None)` 默认 None（向后兼容：缺参仍可注册，实测 `register_without_guard=ok`）；三个视图模块 `register_*_routes` 新增**必填**位置参数 `guard_relations` → 外部旧 5 参调用会 TypeError，但全树唯一调用方 `main.py` 已同步，且无测试直接注册（grep 证实）。
- 模式：desktop 与 server 单用户均从本人库取索引、端点正确 409/标记；legacy 桌面任务 `_guard_relations` 返回本人库索引（端点按无效应 400）；legacy 服务器任务在 team 门先 409 `collaboration_owner_unset`（既有门，非本轮）。
- `null` 索引退化：属主库不存在 → 返回 None → 库层沿「从传入连接算」旧行为，不 500。
- `review_required` 纯增量：端点无 `response_model`（dict 直出，多余键不被丢）；clean 路径不出现；`custom_frontend/` 零消费。

### 5 变异（自造，fresh clone，每变异一文件）
| # | 变异 | 结果 | 判定 |
|---|---|---|---|
| M1 | 删 suggested pairs sort | guard 1 failed | 红 ✔ |
| M2 | SoF 降级标记恒空 | guard 2 failed | 红 ✔ |
| M3 | 哈希体偷偷含 `issues` | guard 1 failed | 红 ✔ |
| M4 | 业务键悬挂退化成只比行数 | study_links 2 failed | 红 ✔ |
| M5 | `_guard_relations` 永返 None | guard 5 failed | 红 ✔ |
| M6 | 稿件 `grade_note` 抑制（if False） | guard 2 failed | **红 ✔（上轮全绿，本轮已补）** |
| M7 | 删 confirmed pairs sort | guard 1 failed | 红 ✔ |
| M8 | `selection_gaps` 降序 | guard 4 failed（首版变异体括号笔误 rc=2，已改正后复测） | 红 ✔ |
| M10 | 去掉 influence relation_index | guard 1 failed | **红 ✔（上轮全绿）** |
| M11 | rosenberg 不传 relation_index | guard 1 failed | **红 ✔（上轮全绿）** |
| M12 | grade/export `review_required` 丢弃 | guard 2 failed | 红 ✔ |
| R4a | SoF 忽略 provider（relations=None） | guard 1 failed | 红 ✔ |
| R4b | subgroup 不传 relation_index | guard 1 failed | 红 ✔ |
| R4c | N-2 归一化去掉（回退子串匹配） | study_links 1 failed | 红 ✔ |
| R4d | 稿件 Comments 列不写待复核 | guard 2 failed | 红 ✔ |
| R4e | robust-meta 不传 relation_index | guard 1 failed | 红 ✔ |

16/16 红（11 复跑 + 5 新造；上轮三个绿点 M6/M10/M11 现已全红）。实测计数：M1 1f/42p、M2 2f/41p、M3 1f/42p、M4 2f（study_links）、M5 5f/38p、M6 2f/41p、M7 1f/42p、M8 4f/39p、M10 1f/42p、M11 1f/42p、M12 2f/41p、R4a 1f、R4b 1f、R4c 1f（study_links）、R4d 2f、R4e 1f。

### 新发现
- **建议（非阻断，且 76251fd 已存在）**：受影响 GRADE 行在 grade/export 与稿件里仍渲染「总体置信度 = 高 ⊕⊕⊕⊕」与各降级列「无降级」——数值型合并估计（`n_studies`）已置 `null`、Comments 列有待复核，但「高 ⊕⊕⊕⊕」是**分类**评估非数值估计，D1-71「受影响格/行不得以正常数值出现」在字面上满足（无数值），但掠读表格的读者会看到"高"。是否也要把 certainty/降级列置空或改为「待复核」，建议主控裁定（本期不作必须修：D1-71 措辞针对数值型合并估计，且与基线一致）。
- 无其他必须修/应修。

### 没有验证到的范围
1. 真实浏览器/前端对 `review_required`/`review_reason_code`/Comments 待复核的展示（`custom_frontend/` 只读）。
2. `sensitivity-view` 在 `format=docx|csv` 下返回 JSON 信封（非对应文件流）——实测确认行为，但未判定是否前端期望契约（同上轮未验证项）。
3. living-review / check-now 团队 409（需真实外部拉取，仅代码核验；其 `_run_meta` 无生产 HTTP 调用方）。
4. 团队下判定采纳路径的 409（被 consensus 角色门先拦，未绕过角色门构造）；仅单用户实测 + 代码核验。
5. 多进程/多 worker 并发下 provider 只读打开属主库的竞态。
6. 三进程以上并发升级、网络盘、十万行级重建（沿前轮未验证清单）。

清理：删除 `review/r4/tmp/`、`mut/`、`mutfast/`、`mut_m8/`（各为一次 git clone 副本，约 6 份）与 `base762/`（76251fd 解包）与 `draft_d2.md`；保留探针 `probe_r4_team.py`、`probe_r4_exports.py`、`probe_r4_modes.py`、`probe_r4_adopt.py`、`probe_r4_adopt2.py`、`probe_r4_rest.py`、`probe_n2.py`、`probe_svfmt.py`、`mut_r4.py`、`mut_fast.py`、`mut_m8.py` 与证据 JSON/日志（`team_head.json`/`exports_head.json`/`exports_base.json`/`mutfast_results.json`/`mutfast.log`）、`NOTES-d2.md`；`review/r4` 现 172K。`D:/rf-irl-rev1l` 复核后 `git status --porcelain` 仍为空（未改动任何仓库文件）。D 卷 45G 可用，全程未触 5.5 GiB 停线。
