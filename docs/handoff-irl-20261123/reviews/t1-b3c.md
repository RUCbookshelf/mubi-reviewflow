VERDICT: FAIL

异构独立复审（g-flash 复审 g-flash 同族但小模型产出，按 §11 口径由本实例独立复跑；不复用作者结论）。
受审：`feature/irl-1b-study-links`，`dead9de..597153c`（`ebd8365` + `597153c`，9 文件）。
只读副本 `D:/rf-irl-scratch/t1/B3c/review/wt`（`git archive 597153c`）；基线对照 `D:/rf-irl-base` @`3083689`。
结论：主体实现质量高、声称的每一条基本都实测成立；但**新旁表把仓库既有的「整表重建升级路径」变成了会
让整个任务库打不开的炸弹**（1 条理由行 + 下一次 measure 码追加 = 该库永久 503，产品内无修复入口）。
这是本提交引入的、必须修的缺陷，因此判 FAIL；其余为应修/建议，均不涉及返工大改。

---

## 一、逐项结论

### 1. 判据与读写一致 —— 已实测

- `check_dependent_selected_inputs` 是唯一判据：读 `selected_effects`（`coscreen/review_analysis.py:869`）
  与写 `create_synthesis_run`（`coscreen/analysis_storage.py:527`）都调用同一函数，无第二份实现
  （`grep` 全树只有这两个调用点）。
- 自造 11 种关系配置逐一对读/写两路径取证（`probe_guard.py` → `review/guard.json`）：

| 配置 | read | write | pairs 相同 |
|---|---|---|---|
| confirmed sample / study / partial | `DependentSynthesisInputs` | 同 | 是 |
| confirmed uncertain / independent | 放行 | 放行 | — |
| suggested（私有） | 放行 | 放行 | — |
| 无表 / `{}` / 坏 JSON / `links` 非 list / 自环 / 对端未选中 | 放行 | 放行 | — |

  未出现「读拦写不拦」或反向的分歧。
- pairs 逐层展开：两个选层（C/O/T 与 C2/O2/T）各一对 → 两个选层分别给出自己的 pairs（result_id 4/5）。
  3 份报告两两成对（3 条关系）→ 3 个 pair 全部给出。
- 排序：confirmed pairs 有显式 `sort`（`review_analysis.py:823`），把 JSON 里 links 顺序打乱后 pairs 完全一致。
  **suggested pairs 无排序**（见 F3）。
- 一处实测分歧（**F2**）：`GET /analysis/synthesis` 给 409、同 spec `POST /analysis/runs` 给 400——
  写路径先 `require_compatible_effects`（`analysis_storage.py:508`）再守卫，读路径先守卫再兼容性检查。
  两者「同一判据」成立，但**同一输入下两路径的首个错误不同**。

### 2. (d) 行为不变的反面 —— 已实测（有一条需主控注意）

同一组 2 研究 / 2 效应的库，基线 `3083689` 与 HEAD 各跑一次 `create_synthesis_run`（`probe_snapshot.py`）：

- `cluster_assumption`、`n_studies`、`n_effects`、`n_clusters`、`coding_freeze`、`method_sources`、
  `method_source_refs`、`source_articles`、`effects[].result_id`、`result` 全部逐项相同；`result` 键集全同。
- 新增键仅 `selection_gaps`、`issues`（任务书要求的附加字段）。
- **`data_sha256` 变了**：基线 `d23624fb…`，HEAD `421351e1…`；把两个新键从 body 里剔掉重算，
  得到的正是基线摘要 `d23624fb…`（逐位相同）。即变化**完全由新键引起**，不是数值或键序问题。
  任务 2 的复算导出把该值当 `snapshot_hash` 写入证据包，并用 `snapshot_digest()`（剔除
  `data_sha256` 后 canonical dumps）自校验——**新 run 的自校验仍一致**，不是破坏；
  但「同输入同哈希」的跨版本可比性消失，作者报告未提（见 F4）。

### 3. (c) 旧错误形状 —— 已实测，逐字节相同

基线工作树与 HEAD 各跑同一 HTTP 流程（`probe_http.py` → `http_base.json` / `http_head.json`）：

- 已登记同 cluster/sample：`POST /analysis/runs` 400，响应体 **sha256 两侧相同**
  （`2a51a98e0568f72f…`），状态码同。
- 读路径 `GET /analysis/synthesis` 的旧 400 也逐字节相同。
- 优先级：已登记设计 + 同时存在已确认关系 → 仍是旧 400（`both_bytes` 两侧相同）；
  库层两条路径均抛 `ValueError`（`_reject_shared_recorded_design` 在前）。

### 4. 私有建议只警告 —— 已实测

- 读/写都不拦（`guard.json` 的 `suggested_sample`）。
- 快照 `issues` 形状：`[{"code":"suggested_dependent_inputs","severity":"warn","pairs":[…]}]`，
  pair 字段与 confirmed 的一致（含 `relation_id`）。
- 无关研究上的建议关系 → `issues==[]`（不误报）。
- **但 warn 的 pairs 顺序不稳定**（F3，实测：仅调换 JSON 内 links 顺序，`issues` 顺序变、`data_sha256` 变）。

### 5. 异常类与处理器 —— 已实测

- 处理器注册在共享 `app` 上（`custom_backend/main.py:876`），与既有 `@app.exception_handler`
  并列；**只按类型 `DependentSynthesisInputs` 匹配**，不吞其他异常（实测：同端点其他 `ValueError`
  仍走 400 信封，`PoolCompatibilityError` 未被改写）。
- `DependentSynthesisInputs` **不是** `ValueError` 子类（实测 `is_valueerror=False`）。
- 库层其他调用方拿到的是**向上抛的异常**，不是 400：
  - `coscreen/living_review._run_meta` 只捕获 `ValueError` → 异常穿透（`probe_guard.py`
    的 `living_review_run_meta` 返回 `DependentSynthesisInputs`）。生产链路上该模块目前
    无 HTTP 调用方（`grep` 只命中测试），影响面小，但语义上不再是「不可得占位」。
  - `tables_api` / `main.py` 的三处「尽力补充 n_studies」`except ValueError` 也不再兜住。
- **HTTP 端点上，若干原本「单格降级」的端点变成整端点 409**（F2，详见下）。
- 事务：写路径抛出后 `analysis_runs` 0 行、`review_effect_versions` 行数不变、
  `conn.in_transaction=False`（已回滚）。

### 6. 选择理由 —— 已实测（除一项隐患，见 F1）

- 旁表惰性建表；`analysis_storage._SCHEMA` 与 `ensure_analysis_storage` 零改动
  （`git diff` 只含 `create_synthesis_run` 两个 hunk，已核）。
- 表不存在时：`selection_reasons`→`{}`、`list_effects` 正常、`create_synthesis_run` 正常。
- `select_effect` keyword-only：既有位置参数调用方（`test_2_1_5_review67_backend_lows.py:360`
  与 main.py:6325）不受影响；不传 reason 时旁表**完全不建**（实测 `sqlite_master` 无该表）。
- 端点：不传 body → 200；`{"reason":"   "}` → 400（且**事务已回滚**，选中状态与旁表均未变）；
  `{"reason":""}` → 422。
- `selection_reason_required`：选中 + 同选层有未选中备选 + 无理由 → true；其余 false（三种组合实测）。
- 重新选择 → 同 `result_id` 的旁表行被替换；切换到别的行时旧行理由保留（作者 §11-6 已自陈）。
- `list_effects` 全部消费方（`main.py` 8 处、`tables_api.py:549`、`network_analysis.py:25`、
  `rob_sensitivity.py:35`、`paired_binary_entry.py:49`、`summary_stats_entry.py:95`、
  `survival_summary_entry.py:95`、`subprocess` 无关）都按**具名键**取值或整 dict 透传，
  新增两个键零破坏；`test_r7_*` / `test_r9_l6c_ipd_family` / `test_2_1_5_w7_tables` 全绿可证。
- **隐患 F1**：旁表带 `REFERENCES review_effects(result_id)`，与仓库既有的整表重建路径冲突。

### 7. D1-57 备份修复 —— 已实测，PASS

- 主控探针原样复用（cwd=只读副本根）→ `STALE-BACKUP-PROBE: backup matches the migrated database (PASS)`。
- 自造三种它没覆盖的场景（`probe_backup_tmp.py`）：
  1. 目录里留一个 100 字节的 `.tmp` 残片（模拟写到一半被杀）+ 一个属于**别的库**的 `.bak`
     → 升级成功，备份内容 = 本库升级前状态，`.tmp` 残片未被误认、也不影响（残留仍在，
     但 `finally: tmp.unlink()` 只删本次自己的随机名，旧的不会误删——可接受）。
  2. 注入 `_backup_usable=False` → 抛 `ReviewReportsUpgradeError`，**旧 `.bak` 字节不变**、
     库仍是 `single`、重试成功且备份被替换。
  3. `.bak` 名字被一个**目录**占用 → 干净抛 `ReviewReportsUpgradeError`（`PermissionError(13)` 被包），
     库仍 `single`，未留半成品。
- 并发「第二个进程在写锁内复检为复合直接返回、不重复取备份」：`ensure_composite` 在
  `BEGIN IMMEDIATE` 后复检（`review_report_links.py` 内），既有用例
  `test_two_processes_first_save_upgrades_once` 仍绿（本轮未重跑该文件，作者报告 24 passed；
  属「只读代码未单独实测」项）。

### 8. 性能与读放大 —— 已实测

- 每次 `selected_effects` 恰好 **1 次** `SELECT actor,state FROM report_evidence_state`
  （SQL trace 计数=1），`list_effects` 0 次，无重复读取。
- 只读端点无写事务：一次 `selected_effects` 的全部语句只有 4 条，写类语句 **0** 条。
- 0.9 MB 关系 JSON（4000 条 links）下 `selected_effects` 11 ms vs 无表 5 ms——单次成本可忽略；
  但 `network_analysis.synthesize` 之类会按 comparison 循环调用，是「N 次全表读」，
  与作者自陈的未测项一致（**只读代码未实测该循环**，量级估算 <100 ms）。

### 9. 测试质量 —— 已实测

亲跑（cwd=只读副本根，每文件独立临时目录）：

`test_irl_analysis_guard.py` 26 passed；`test_irl_study_links.py` 24 passed；
`test_scan_dynamic_sql.py` 25 passed（在真 git 工作树里；在 `git archive` 解出的副本里
`test_production_whitelist_has_no_uncommitted_edits` 因「不是 git 仓库」失败，属环境差异，
非产品问题）；`test_report_evidence.py` 40+8；`test_2_1_6_rob_save_errors.py` 20；
`test_r67_identity_datalayer.py` 25+3；`test_r67_stat_fixes.py` 19；
`test_2_1_5_review67_backend_lows.py` 27；`test_2_1_5_w7_tables.py` 44+3；
`test_2_1_5_sof_judgment.py` 25+6；`test_product_audit_synthesis_report.py` 4；
`test_r9_l5c_dependent_reml_runs.py` 49+17；`test_r9_l6d1_glass_binary.py` 26；
`test_w6_openapi_export.py` 15；`test_216_entrypoint_coverage.py` 8；
`test_216_team_entry_static_gate.py` 5；`test_r7_dayfix_network_spd.py` 3；
`test_r7_final_numerical.py` 9；`test_r7_mm5be_backend_caliber.py` 12；
`test_r9_l6c_ipd_family.py` 38 —— 与作者 §9 逐项一致，无一放宽。

自造变异 6 个（作者做过 5 个，方向不同）：

| # | 变异 | 结果 |
|---|---|---|
| M1 | `SHARED_RELATION_TYPES` 只留 `{"study"}` | **6 failed**（sample/partial 用例全红）✔ |
| M2 | 删掉 confirmed pairs 的 `sort` | **50 passed（全绿）** → **测试缺口** |
| M3 | `selection_reason_required` 恒 `False` | **2 failed** ✔ |
| M4 | 备份校验失败时仍然 `tmp.replace(backup)`（覆盖旧文件） | **1 failed**（`test_backup_verification_failure_keeps_old_file`）✔ |
| M5 | 去掉 `a["study_id"] != b["study_id"]` 过滤 | 26 passed（全绿）→ 该过滤在唯一索引下**不可达**，死代码，非缺口 |
| M6 | 读路径不调 `check_dependent_selected_inputs` | **3 failed** ✔ |

### 10. 改动范围 / 行尾 / 禁改符号 —— 已实测

- `git diff --stat dead9de..597153c` = **9 文件**（1005 insert, 13 delete），与派单一致。
- 行尾（`git ls-files --eol` + `git cat-file -p <rev>:<file>` 字节计数，未用含回车正则）：
  8 个文件 `i/lf w/lf`、`crlf=0`；`custom_backend/main.py` `i/mixed w/mixed`，
  `dead9de` crlf=10863 / lf_only=2 → `597153c` crlf=10892 / lf_only=2（净增 29 行全 CRLF，
  lf_only 恒为 2），无整文件翻动。
- 禁改符号：`coscreen/db.py`、`review_corrections*.py`、`review_identity.py`、`custom_frontend/`
  diff 为空；`-U0` diff 内 `def context` / `def _screener_db` / `def sync_shared_articles` /
  `def sync_catalog` / `def audit_response` / `def ensure_analysis_storage` / `def save_analysis_run` /
  `_SCHEMA =` / `CREATE TRIGGER` **零命中**。
- 白名单 re-key：`build/scripts/scan_dynamic_sql.whitelist:100` 为 `custom_backend/main.py:2469`，
  `sed -n 2469p` 正是 `SELECT id, username FROM users WHERE id IN (` 那条 IN(?) 站点；
  `EXPECTED_WHITELIST_KEYS` 同步为 2469。真树扫描：`文件 255，命中 62（直接 41，间接 21），
  白名单 62，未白名单 0`，扫描器退出 0。
- GitNexus（cwd=`E:/mubi-reviewflow`）：`selected_effects` MEDIUM（16/7）、
  `create_synthesis_run` LOW（1）、`list_effects` LOW（4）——与作者表一致。
  `detect-changes -s compare -b 3083689` 返回「8 files / 10 symbols / low」，命中的是
  `docs/product-audit/*` 的文本符号（索引口径问题），不是本分支代码符号。

---

## 二、新发现

### 必须修

**F1 — 新旁表的外键会让「measure 码追加」升级路径整库打不开（产品内无修复入口）。**

- 位置：`coscreen/review_analysis.py:578`
  `"result_id INTEGER PRIMARY KEY REFERENCES review_effects(result_id),"`。
- 机制：`coscreen/db.py:515-607` 的 `_ensure_effect_schema` 在 `layout()` 发现
  `review_effects` 的 CHECK 缺任一 `MEASURE_CODES` 时就**整表重建**
  （`CREATE review_effects_new` → `DROP TABLE review_effects` → `RENAME`），
  **全程没有 `PRAGMA foreign_keys=OFF`**，而 `_connect` 在 `:622` 已 `PRAGMA foreign_keys=ON`。
  `DROP TABLE` 触发子表外键检查 → `IntegrityError: FOREIGN KEY constraint failed`。
  review67 M-04 明确把「注册表追加第 23 码时旧库经本路径自动升级」写成设计行为，
  `measure_registry.py:21-23` 也写明「新增代码一律追加在尾部」。
- 复现（本回复审实测，`probe_fk_rebuild.py`）：
  1. 新库 + 一条效应 + `select_effect(..., reason="documented choice")`（旁表 1 行）；
  2. 模拟下一版追加一个 measure 码（`db_mod.MEASURE_CODES += ("NEWMEASURE9",)` 并同步
     `_MEASURE_CHECK_SQL`，即 review67 M-04 的同一条路径），清 `_MIGRATED_SCHEMAS` 模拟新进程；
  3. `_connect(db)` → `IntegrityError: FOREIGN KEY constraint failed`。
  对照（同一流程、**不写理由**的库）→ 正常打开并完成重建。
  删掉旁表里的理由行 → 重新打开成功（说明唯一堵点就是这 1 行）。
- HTTP 端到端同结论：写一条理由后模拟注册表追加，`GET /analysis/effects` 与
  `GET /analysis/synthesis` 均返回 **503「筛选员决策库暂时无法读取」**（`_screener_db` 的
  `DatabaseError` 兜底），该任务所有分析/效应端点全不可用。
- 为什么是「必须修」而不是「建议」：①触发条件只要「有人用过理由功能」+「未来加一个 measure 码」
  同时成立，而后者是仓库公开的既定流程；②一旦触发，库打不开 → 产品内无法删除理由行 →
  用户**没有任何自助恢复路径**；③B3c 之前全库**没有任何表**以 `review_effects` 为外键父表
  （`git show dead9de:...` 实测零命中），这个风险是本提交新引入的。
- 建议改法（最小）：去掉 `REFERENCES review_effects(result_id)`，与同域既有旁表
  `review_effect_design` 保持一致（`analysis_storage.py:168-171` 就只有
  `result_id INTEGER PRIMARY KEY`，无外键）。若坚持保留外键，则必须在 `db.py` 重建前关
  `foreign_keys`——但 `db.py` 是禁改文件，所以前者才是本阶段可落地的做法。
  补一条用例：有理由行 + 模拟 measure 码追加 → `_connect` 成功且理由行保留。

### 应修

**F2 — 守卫把「逐格/逐节降级」的导出与表格端点整体打断（200→409），超出任务书范围且报告未披露。**

- 位置与既有语义：
  - `custom_backend/tables_api.py:670-676`：原本 `except ValueError` → 「该格留空 + `selection_error`
    文字」，SoF 表照常出。
  - `custom_backend/main.py:8522+`（`/analysis/sensitivity-view`）、`main.py:10717-10725`
    （稿件逐层合成 `try/except ValueError` → `entry["error"]`）、`main.py:9364/9375`
    （GRADE 导出的 `n_studies` 尽力补充）。
  - 这些 `except ValueError` 都不捕获 `DependentSynthesisInputs`（非 ValueError 子类），
    于是异常穿到全局处理器 → **整个端点 409**。
- 实测（`probe_degrade.py`，有 1 条确认 sample 关系的 2 研究报告）：
  | 端点 | 基线 | HEAD |
  |---|---|---|
  | `POST /tables/sof` | 200（正常表格） | **409** |
  | `POST /analysis/sensitivity-view` | 200 | **409** |
  | `GET /analysis/manuscript/preview` | 200（markdown） | **409** |
  | `POST /analysis/manuscript/generate` | 200 | **409** |
  | `GET /analysis/grade/export` | 200（GRADE SoF 表） | **409** |
  对照：**没有任何关系时，上述全部端点与基线逐字节相同**（`probe_degrade_norel.py`，
  6/6 same_body=True），所以 (d) 口径本身没被破坏。
- 判断：任务书 §3.1 只要求「综合输入守卫」（读 `selected_effects` / 写 `create_synthesis_run`），
  并要求 (c)(d)；没有要求把稿件、SoF 表、GRADE 导出整体拒掉。作者报告 §3 也只对
  `/analysis/synthesis` 做了端点断言，未披露这些端点从「降级出表」变成「整端点 409」。
  请主控裁定期望口径：若「有确认关系就不许出表/出稿」是意图，应写进任务书并补端点用例；
  若不是，应在这些端点把 `DependentSynthesisInputs` 当 `ValueError` 一并处理（降级 + 注明原因）。
- 附带（同一根因）：`GET /analysis/synthesis` 与 `POST /analysis/runs` 对**同一输入**
  给出不同首个错误（409 vs 400 兼容性），因为写路径先做 `require_compatible_effects`。
  建议把守卫放在兼容性检查之后，或明确记录该差异。

### 建议

**F3 — `suggested`（warn）pairs 无排序，且因此污染 `data_sha256`。**
`review_analysis.py:812-826`：`confirmed_pairs` 有 `sort`，`suggested_pairs` 直接
`sink.extend(...)` 后原样返回。实测：同一份关系数据，仅调换 JSON 内 links 顺序，
`issues[0].pairs` 顺序变（`['Z','A']` vs `['A','Z']`），`data_sha256` 也随之不同。
补 4 行 sort 即可（与 confirmed 同一 key）。

**F4 — 报告「(d) 行为不变」未提 `data_sha256` 变化。**
实测基线 `d23624fb…` vs HEAD `421351e1…`；剔除 `selection_gaps`/`issues` 后重算 = `d23624fb…`，
说明变化只来自新键。任务 2 的复算导出用它做 `snapshot_hash`，并用同一 body 自校验，
**新 run 仍然 verified**，不构成破坏；但「同输入同哈希」的跨版本可比性没有了。
建议在交接文档写明（或裁定把新键排除在 hash body 之外）。
现有用例 `test_r67_stat_fixes.py:120` 只比同进程两次运行，覆盖不到跨版本。

**F5 — 测试缺口：confirmed pairs 的排序没有用例钉住**（M2 变异全绿）。
建议补一条「打乱 JSON links 顺序 → pairs 完全相同」的断言。

**F6 — 报告措辞**：`selection_gaps` 被描述为「排序稳定」，实测是确定的但**不是数值升序**
（按 `study_id, result_id` 的 SQL 顺序，S10 先于 S2 → `[2, 1]`）。确定性成立，
「排序」一词易被读成升序；用例本身用 `sorted()` 比较，没问题。

---

## 三、确认（不重复计为新发现）

- D1-59（团队任务关系来源应为属主库）：`analysis_storage.py:526` 与
  `review_analysis.py:860` 都从「传入连接」读，团队下看不到属主库共享裁决——**属实**，
  已在整改。
- D1-58（关系行损坏按「无关系」放行且无提示）：实测坏 JSON / `links` 非 list 均静默放行、
  `issues==[]`——**属实**。
- `selected_effects` 其余读端点在守卫命中时的响应：本回复审实测了 synthesis / SoF /
  sensitivity-view / manuscript / GRADE 导出（后四个见 F2），leave-one-out 与
  publication-bias 因缺 `method` 参数先返回 422，未覆盖到守卫分支。

## 四、没有验证到的范围

1. 真实浏览器/前端对 409 信封、`selection_reason_required` 的展示（`custom_frontend/` 只读）。
2. `subgroup-random` / `rosenberg` / `bayesian` 三个 view 端点在守卫命中时的 409（代码路径同
   `except ValueError`，未逐一实测）。
3. `network_analysis` 多 comparison 循环下的读放大实测（只做了量级估算）。
4. 多进程/多 worker 下 `select_effect(reason=…)` 的并发写与 F1 升级竞态。
5. `test_irl_study_links.py` 的并发两个进程用例本轮未单独重跑（只读了代码与作者结果）。
6. 真实 `MEASURE_CODES` 追加后的生产升级（用模拟字段名替代，路径与 review67 M-04 相同）。

## 五、作者声称已做到、本回复审实测成立的清单

`(b)` 结构化 409 + pairs 字段完整；`(c)` 旧 400 逐字节不变且优先；`(d)` 无关系时快照除新增键外
逐项相同（含 `cluster_assumption`/`n_studies`/`n_effects`/`coding_freeze`/`method_sources`）；
私有建议只 warn；专用异常非 ValueError；写路径零落行且已回滚；旁表惰性建表不改 `_SCHEMA`；
`select_effect` keyword-only 不破坏位置调用；端点不传 body 200、blank 400、空串 422；
`selection_gaps` 确定性；D1-57 主控探针 PASS + 自造三场景通过；9 文件范围；行尾；禁改符号零改动；
白名单 re-key 与 main.py 行漂移一致；19 个回归套件逐文件全绿。

清理：删除了 `D:/rf-irl-scratch/t1/B3c/review/tmp/`（全部 pytest 临时目录与探针数据根）、
`review/mut/`（变异副本 95 MB）、6 个 `mut_M*.py` 变异补丁、`err_*.txt` 空文件；保留
`review/wt`（报告引用的只读副本，供主控复验后再删）、7 个探针脚本与 `*.json`/`log_*.txt` 证据摘要、
`NOTES.md`、`REVIEW.md`。磁盘 D 卷：开工 50 G 可用 → 清理后 55 G 可用（全程 > 5.5 GiB）；
`D:/rf-irl-rev1h` 复核后 `git status --porcelain` 仍为空（未改动任何仓库文件）。
