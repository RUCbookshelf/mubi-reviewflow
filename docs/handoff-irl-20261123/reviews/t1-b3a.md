VERDICT: FAIL

# 任务 1 · B3a 结构阶段 独立复审

- 受审：`feature/irl-1b-study-links`，`983a692..dead9de`（`a124712` / `4487f09` / `dead9de`，9 文件）
- 复审副本：`D:/rf-irl-rev1d`（detached @ `dead9de`，`git status --porcelain` 为空，`git rev-parse HEAD` = `dead9dee7e205bdc1ede3de39c448b4006477b45`）。全程只读，未改副本/未提交/未 worktree/stash。
- 草稿区：`D:/rf-irl-scratch/t1/B3a/review/`（探针、变异副本、日志）。
- 未从 `E:/mubi-reviewflow` 启动应用或 pytest；未起任何监听实例（全部用进程内 `TestClient` + 临时目录），故无端口需要关闭（`netstat` 复查 18770–18774 零监听）。
- 磁盘：D 59G / E 22G 可用，未触停线。

失败的根因只有一条，但足以判 FAIL：**`dead9de` 引进的 `context_version` 调用让桌面模式 legacy（无属主）任务首次 `GET /analysis/studies` 由基线的 200 变成 500**。另有备份复用（主控点名疑点）确认会丢失本次升级前的回退点。

---

## 逐项结论

### 1. 禁改文件 / 禁改符号零改动 —— 已实测（PASS）

- `git diff --stat 983a692..dead9de -- coscreen/db.py`：空。`custom_frontend/`：空。`coscreen/review_corrections.py`、`custom_backend/review_corrections_api.py`、`coscreen/review_identity.py`、`coscreen/review_imports.py`：空。
- 禁改符号：`custom_backend/review_workflow_api.py` 与 `custom_backend/shared_corpus.py` 与基线**逐字节相同**（`git show 983a692:<path> == 工作区内容` 为 True），即 `WorkflowRuntime.context` / `sync_catalog` / `sync_shared_articles` 零改动。`_screener_db`：对 `custom_backend/main.py` 做 AST 级函数体比对，基线→HEAD 只有 `analysis_studies`、`analysis_save_study` 两个函数体变化，`_screener_db` 不在其中。
- `git diff 983a692..dead9de` 只有 9 个文件（`--stat` 见下 §8）。

### 2. 迁移机制 —— 已实测（机制本身可用，但备份复用与差量 FK 两处有缺陷）

独立探针（`probe_migration.py`、`probe_backup_reuse.py`、`probe_fail_http.py`、`probe_edges.py`），结果：

| 场景 | 我的实测 | 结论 |
|---|---|---|
| 旧单键首次写入 → 升级 | 行数不变、PK=`[study_id,zotero_key]`、`foreign_key_check=[]`、`integrity_check=ok`、备份为旧布局 | 成立 |
| 再次保存零写入 | 观察者连接 `PRAGMA data_version` 前/后 = 2/2（无写）；`schema_version`/`sqlite_master` 不变 | 成立 |
| 读路径不升级不写 | `list_studies` / `list_studies(include_archived=False)` / `_linked` / `coding_summary` / `coding_cross_tab` / `_characteristics` / `_check_links` / PRISMA `summary` 全跑完，`sha256(文件)` 前后相同、PK 仍单键、无 `.bak` | 成立 |
| **同连接写事务内 `backup()`** | 子进程 20s 超时被杀（死锁）；作者「>20s 无返回」**属实** | 成立 |
| **第二只读连接在写锁内 `backup()`** | 0.03s 成功；备份行 = 锁前已提交的 `R1/S1,R2/S2`、38 表、`quick_check=ok`；同时别的连接 `BEGIN IMMEDIATE` 得 `database is locked` | 成立（作者的持锁备份实现正确） |
| 两进程并发首次保存 | 两进程都 rc=0，输出 `upgraded=True` / `upgraded=False` 各一，只留 1 份 `.bak`，`integrity_check=ok` | 成立 |
| view 引用 `review_reports` | `layout_conflict`，文件字节不变，`foreign_keys` 仍 =1 | 成立 |
| 拷贝失败 / 建索引失败 / 新增 FK 违例 | 三者均 `library_upgrade_failed`，`in_transaction=False`、`foreign_keys` 恢复 1、PK 仍单键、行不变、可重试成功 | 成立（三种失败都实测了，含作者只做了 mock 的两条） |
| HTTP 升级失败 | `503 {"detail":{"error_code":"storage_unavailable","params":{"reason":"layout_conflict"},"retryable":true}}`，库零改动；旧布局 GET 仍 200 | 成立（信封形状符合 §1） |
| `layout()` 表不存在 | 返回 `single`；`ensure_composite` 直接建复合表、不取备份（实测 `upgraded=True, backup=None`）。产品路径**不可达**（`_connect` 的 `_ANALYSIS_SCHEMA` 必建该表）。`review_studies` 缺表时若 `review_reports` 存在会因 FK 差量报 `library_upgrade_failed`（实测 E2）；若两者都缺则表不存在分支只建 `review_reports`，随后 `save_study` 会在 `review_studies` 上抛 `OperationalError`（500 而非 503）——但产品路径不可达 | 同作者自述，可达性低 |

#### 2a. 主控点名疑点：备份「已存在且校验可用即复用」——**实测确认会丢失本次回退点**

复现（`probe_backup_reuse.py`，B 组）：
1. 造旧布局库 B（内容 `X1→SA`），另造一份**内容不同**的旧布局库；
2. 把后者拷成 `B.db.pre-review-reports-composite.bak`（`quick_check=ok`、38 表、行 `Z9→SZ`，可"验证可用"）；
3. `analysis.save_study(B, "SB", ..., ["X1","X2"])` 成功升级（主库变 `X1→SA, X1→SB, X2→SB`）；
4. **升级后的备份仍是 `[('Z9','SZ')]`** —— 本次升级前的真实回退点（`X1→SA`）没有被保存，回退会用一份别的研究的库覆盖本库。

结论：**成立，是真缺陷**。BRIEF §3.1 第 4 步写的「已存在且校验可用的备份直接复用、不比内容」本身是设计缺陷（与 D1-18 的「备份 == 迁移前最后的已提交状态」自相矛盾）；作者照做，不是自作主张。仓库既有 `import_sources._verified_backup:198` 有同样的复用语义，但这个库的备份是**一次性回退点**，语义不同。

**最小修法（我已实测可行）**：每个库至多升级一次，所以根本不需要"复用"——**总是取新备份，校验通过后原子替换**。`probe_fix5` 验证：在写锁内用只读连接 backup 到 `.tmp`，`quick_check=ok` 后 `tmp.replace(bak)`，得到的是本次升级前状态（`[('R1','S1')]`），且没有并发争用问题（第二进程在写锁内复检后根本不会走到备份）。改动仅 `review_report_links._verified_backup`：删掉 173–181 行的"可用即复用"早返回即可，代码更短。

#### 2b. 差量外键检查按 rowid 比较，表重建后 rowid 重排 → 既存悬挂 FK 被误判为「新增」，升级永久失败（**新发现**）

`review_report_links.py:232,251`：`pre_violations` 取自**旧表**的 `PRAGMA foreign_key_check`（元组含 rowid），`new_violations` 取自**重建后的新表**——新表 rowid 是重新分配的。若库里有既存悬挂 `study_id`，迁移前后 rowid 不同即被判「新增」→ 回滚 → 每次写入都 503。

复现（实测）：旧表 `(rowid=1,R1,S1), (rowid=3,R3,GHOST)`，删除 R2 造成 rowid 空洞；`PRAGMA foreign_key_check` 迁移前 `[('review_reports',3,'review_studies',0)]`，迁移后同一条变成 rowid 2 → `new_violations=[('review_reports',2,...)]` → `library_upgrade_failed`，PK 未升级。修法：差量比较只取 `(table, parent)`（丢掉 rowid），或按业务键比较；`migrate_overlong_keys` 的同一写法因不重建表所以无此问题。

现有产品路径不生成悬挂 `study_id`（无 `DELETE FROM review_studies`；purge 有 `work_counts` 闸），所以是「脏数据下的可用性缺陷」，不是当前用户可触发的必然。作者自述的「同 `migrate_overlong_keys` 口径」在**表重建**场景下并不等价。

#### 2c. `_LAYOUT_CONFLICT_SQL` 判据过宽（建议）

`_LAYOUT_CONFLICT_SQL`（56–61 行）用 `lower(COALESCE(sql,'')) LIKE '%review_reports%'` 扫所有 view/trigger/**table** 的 `sql` 文本，并只排除名为 `review_reports` 的对象。实测：库里有 `CREATE TABLE review_reports_history(...)` 时被判 `layout_conflict`，**永久无法升级**（虽 fail-closed 不丢数据）。应只检查真正的引用（`REFERENCES review_reports` 或 view/trigger 的 SQL 中出现表名 token），或至少不要对 `table` 类型做子串匹配。

### 3. `save_study` —— 已实测（依赖检查保留；有一处元数据复位隐患）

- **依赖检查逐条保留**：从本研究移除带效应的报告仍 `ValueError: report R1 is used by an analysis result; update that source first`，行未变（probe V4）。8 张引用表的字面量分支原样保留（diff 可见只是缩进外移）。
- **早返回是否跳过必要校验**：没有。`_link_details()` 与 `articles` 存在性/重复标记检查都在早返回**之前**；实测把一份报告标成 duplicate 后再"全等保存"仍被拒（`probe_early`）。早返回只跳过依赖检查，而依赖检查只对 `removed` 非空有意义（`removed` 为空时无差别）。
- **全等保存零写入**：观察者连接 `data_version` 不变；改名保存则 +1 并刷新 `updated_at`。
- **`effective_version` 1→2→3**：新插入=1；`locator p1→p2`=2；`p2→p1`=3；再全等=3（probe V1）。语义与作者 §8.3 一致。
- **位置参数调用方零破坏**：`living_review.py:543` 仍是 `save_study(db_path, id, label, [key])` 四位置参；`main.py` 两处、`ipd_extended_view` 走 `list_studies`。9 个调用点全部兼容（AST + grep 核对）。
- **元数据复位隐患（应修）**：`save_study(..., reports=[...])` 不传 `links` 时，`details` 为空 → 每条已存在的 `(role,locator,basis)` 都被当成"变更"，`pending` 非空 → **把已填的 role/locator/basis 静默改回 `primary/''/''` 并把 `effective_version` +1**。实测：先带 `R2 supplementary/App A/companion` 保存，再按 `living_review` 的写法（不传 links）保存 → 变 `R2 primary/''/'' version=2`。注意两点精度：(a) 当前前端与 `living_review.process_incremental_update` 都不传 `links`，而元数据目前也只能经 `links` 写入，所以**今天不可见**；(b) 一旦 B3b 前端开始传 `links`，任何"只回传 reports 的旧客户端/另一种调用"都会把别的客户端填的元数据清空——这是真实的未来触发路径，不是假设。另外 `living_review` 逐行 `save_study(..., [单个 key])` 本身就是"全量保存"（基线的 `removed` 逻辑也会移除同研究其他报告），属已存在语义，本发现只针对新增的元数据复位。建议：`links is None` 时保留已存在关系的元数据（只同步 reports 集合），或在契约里明确「省略 links = 重置元数据」并要求所有调用方回传。

### 4. `list_studies` —— 已实测（HTTP 语义正确；"内部调用方逐字不变"的说法不成立）

- HTTP：缺省 `include_archived=false` 时 `links[]` 与 `reports[]` 都不含归档；`true` 时 `links[]` 带 `lifecycle_state:"archived"`、`reports[]` 仍不含（`probe_archived_default` + 作者用例复跑）。
- **内部调用方并非"逐字不变"**：`list_studies(db)` 缺省 `include_archived=True` 时，`reports[]` 仍只含在用报告——但基线 `reports[]` 是**全量**（实测：基线 `['R1','R2']`，新版 `['R1']`）。这符合 D1-46「`reports[]` 恒为在用报告」，但作者 REPORT §3.2 与 §2 写的"内部调用方默认值不变"只对 `links[]` 成立、对 `reports[]` 不成立。**行为后果**：IPD 三个端点与稿件的 `linked = {id: set(row["reports"])}` 现在会把**归档报告**判为"未关联"→ 用户对归档报告发的 IPD 请求会被 `each study source must be linked ...` 拒绝（基线可过）。这可能是有意的收紧，但未在任何地方声明，也没测试覆盖。
- 未扩大 T1-D 的已知问题：`coscreen/review_corrections.py` 零改动，`archived_report_keys_for` 的"读失败按空集"原样；但 **`list_studies` 每次调用都多开一个只读连接**（`_archived_report_keys` 经 `archived_report_keys_for`）并吞掉 sqlite 错误——读失败时归档过滤静默退化为"不剔除"，与 T1-D 同一根因，本阶段没有新增写入路径去放大它。

### 5. `scope` 与越权 —— 已实测（权限矩阵正确，未发现越权）

实测（`probe_scope.py`，真实建队 + 真实 HTTP）：

| 角色 | `scope=shared` | `scope=personal` |
|---|---|---|
| 单人任务属主 | 200，与 personal 同一图 | 200 |
| 团队属主 | 200，读属主图 | 200 |
| 普通 coder 成员 | **403** `Task access denied.` | 200，读自己草稿 |
| reconciler 成员 | 200，读到属主图 | 200，`studies=[]`（自己的库） |
| 非参与者 | 403 `当前账号不是该任务的参与者。` | 403 |
| 已撤权成员 | 403 | 403 |
| 成员业务角色由 reconciler 降为 coder | 由 200 变 **403**（`authorize_team_read` 按当前有效角色） | 200 |

- 作者自述的「`_coding_owner_db` 为 None 或与 `actor_db` 同文件时不额外授权」这条分支：`owner_db is None` 只出现在 legacy（无属主）任务，此时 `db = ctx.actor_db`（**本人**库），不会读到他人库；同文件只出现在属主==actor（`context()` 已先校验属主/参与者）。我逐个角色测过，**没有**让无权用户读到他人研究图的路径。
- 另一个角度：`context()` 对「有属主 + 非参与者」先 403，比基线（`_screener_db` 无属主校验、返回调用者自己的空库 200）更严，属于收紧，不是泄漏。
- `POST` 仍写个人库：coder POST 后 `coder.db` 出现 `S-post`，`owner.db` 不变（实测）。`links[]` 校验：非法 role → 422（模型层），report 不在 reports → 400，幽灵报告 → 400。

### 6. PRISMA multimap —— 已实测（PASS）

- 单关联数据：用**基线工作树**（`983a692` 解包副本）与新代码分别对同一个库跑 `prisma_task_metrics.summary`，`fields` 全 17 项**逐项相同**（`DIFFS: none`），且读后 PK 仍单键（未升级）。
- 一报告两研究：基线 `studies_included=1`（错误），新版 `=2`；两报告一研究：新版 `=1`、`reports_of_included_studies=2`。改动符合"只修正确性"。

### 7. 测试质量 —— 已实测（套件质量总体好，但有明确盲区）

- 亲跑：`test_irl_study_links.py` **22 passed**；`test_r7_mm6_key_migration.py` **12 passed**；`test_scan_dynamic_sql.py` **25 passed**。29 个回归文件逐文件独立 TEMP 全绿（见文末命令清单，含 `test_r9_l7c_static_gates.py` 29 passed/203s）。
- 我做的**变异**（副本在 `review/mut/repo`，脚本 `mutation_run.py` / `mutation_extra.py`）：

| 变异 | 结果 |
|---|---|
| 去掉写锁内布局复检 | 红（`test_two_processes_first_save_upgrades_once`） |
| 备份移到锁外 | 红（`test_backup_is_taken_while_holding_write_lock`） |
| 去掉差量外键检查 | 红（`test_new_fk_violation_rolls_back`） |
| `removed` 改回按单键删 → 我改的是"早返回扩大到有移除" | 红（`test_l04_one_report_two_studies_then_remove_one`） |
| `links()` 在旧布局返回空（`if True:`） | 红（`test_read_paths_do_not_upgrade_or_write`，`no such column`） |
| `scope=shared` 不做授权 | 红（`test_worker_shared_denied_for_plain_coder`） |
| **`layout()` 只看一个信号（去掉列集合判据）** | **绿 22 passed（盲区）** |
| 去掉差量 FK 检查（我另跑一次） | 红 |

- 第七行是真实盲区：我构造「PK 已是复合、但缺 `role/locator/basis/effective_version`」的半升级表，双信号判 `single`（然后 `_rebuild` 修好），单信号判 `composite` → `links()` / `save_study` 直接 `OperationalError: no such column: role`。也就是说"第 32 行要求的第二个独立信号"没有任何用例保护，而它正是防这类半升级表的唯一屏障。建议补一条 `test_partial_composite_is_treated_as_single`。
- 另：`test_two_processes...` 的断言"只升级一次"依赖 `upgraded=True` 只出现一次，能抓复检缺失，OK。

### 8. 改动范围与行尾 —— 已实测（PASS）

- `git diff --stat 983a692..dead9de`：9 文件（`scan_dynamic_sql.whitelist`、`test_irl_study_links.py`、`test_r7_mm6_key_migration.py`、`test_scan_dynamic_sql.py`、`review_analysis.py`、`review_report_links.py`、`main.py`、`prisma_task_metrics.py`、`openapi.json`）。
- Python 字节计数（不用含 `\r` 的正则经管道）：所有改动文本文件 `crlf=0`（whitelist 105 LF / 基线 103；两个新文件 crlf=0；`openapi.json` crlf=0）。`custom_backend/main.py`：`crlf 10829→10863`（+34）、LF `10831→10865`（+34），`lf-only=2` 不变；`--numstat` 38 增 4 删（净 +34），**未整文件换行**。`git ls-files --eol` 交叉一致（`main.py` `i/mixed w/mixed`，其余 `i/lf w/lf`）。

### 9. 静态闸门 —— 已实测（PASS）

- 白名单 re-key：`build/scripts/scan_dynamic_sql.whitelist` 的 `main.py:2435→2444` 与 `custom_backend/main.py:2444` 实际命中的 `"IN (" + ",".join("?" ...)` 站点一致（我 `awk NR==2444` 核过），`test_scan_dynamic_sql.py` 的 `EXPECTED_WHITELIST_KEYS` 同步改 2444，测试 25 passed。
- 新模块动态 SQL：`review_report_links.py` 的全部 `execute` 都是字面量常量或常量二选一（`_FK_ON_SQL if previous else _FK_OFF_SQL`），唯一可变部分 `("%review_reports%",)` 是 `?` 绑定值不是 SQL 文本；无未登记动态 SQL（扫描器通过）。

---

## 新发现

### 必须修

**M-1 桌面模式 legacy（无属主）任务首次 `GET /api/tasks/{id}/analysis/studies` 从基线 200 变成 500（回归）**
- 位置：`custom_backend/main.py:6228` `token = corrections.context_version(conn, ctx.info.dir, owner_db or db)["token"]`；`coscreen/review_corrections.py:328` `SELECT version,catalog_revision FROM workflow_state ...`。
- 成因：`dead9de` 把该端点从 `_screener_db(...)` 改成 `app.state.review_workflow.context(...)`。`WorkflowRuntime.context` 的 legacy 分支（`review_workflow_api.py:594-619`）只在 `actor_db.is_file()` 为真时才跑 `store.migrate`；若调用者的筛选库**尚不存在**，`context()` 不建库，随后 `db_mod._connect(db)` 只建 `_ANALYSIS_SCHEMA`（38 表，**不含 `workflow_state`**），`context_version` 抛 `OperationalError: no such table: workflow_state` → 全局兜底 500。
- 复现（实测）：桌面模式（不设 `REVIEWFLOW_MODE=server`），建一个只有 `task.json`、无属主记录的 legacy 任务目录，用任一账号第一次 `GET .../analysis/studies` → **500 `{"detail":"服务暂时无法完成请求，请稍后重试。"}`**；基线同一场景 → **200 `{"studies":[]}`**。第二次请求变 200（第一次的 `_connect` 把库建出来了，第二次 `context()` 走 `store.migrate` 补上 `workflow_state`）。有库但仍缺 `workflow_migrations` 的 legacy 库、由**非库主**用户首次读取时同样 500。
- 影响面：所有桌面版 legacy/迁移前任务的**首次**研究图读取；`analysis/effects` 等仍走 `_screener_db` 的端点不受影响（实测 200）。
- 最小修法：不要对 legacy（`owner_db is None` 或 `ctx.owner is None`）调用 `context_version`，或先确保 `workflow_state` 存在（`workflow.has_table` 判空后给 `context_version=None`，或对 legacy 先 `store.migrate(db)`）。注意不能因此把 `context_version` 变成静默空串误导乐观锁——契约只要求该字段存在。

### 应修

**S-1 备份「已存在且可用即复用」会丢失本次升级前的回退点**（主控点名疑点，见 §2a）。位置 `coscreen/review_report_links.py:173-203`（`_verified_backup` 的 180-181 行早返回）。最小修法：删掉复用早返回，总是取新备份、校验后原子替换（实测可行）。

**S-2 差量外键检查在表重建场景下按 rowid 比较，既存悬挂 FK 被误判为新增 → 升级永久 503**（见 §2b）。位置 `review_report_links.py:232,251`。修法：差量集合只比较 `(table, parent, fkid)` 或业务键。

**S-3 `save_study` 省略 `links` 时静默复位已填的 role/locator/basis 并抬 `effective_version`**（见 §3）。位置 `review_analysis.py:179`（`pending` 计算）。今天不可见（元数据只能经 `links` 写入、现无调用方传 `links`），但 B3b 前端开始传 `links` 后，任何只回传 `reports` 的调用都会清空元数据。修法：`links is None` 时保留已存在关系的元数据。

**S-4 REPORT 对 `list_studies` 兼容性的说法不实**：§3.2 表「内部调用方默认值不变」与 §2「`reports[]` 保留」只在没有归档报告时成立；有归档报告时 `reports[]` 会剔除（基线不会），IPD/稿件会把归档报告当"未关联"而拒绝。位置 `review_analysis.py:311-321`。要么在报告/契约里写明这是 D1-46 的有意收紧并补一条 IPD 用例，要么让内部调用方用 `include_archived=True` 取全量 `reports`。

### 建议

- **N-1**：`layout()` 的第二信号（列集合）无用例保护（§7 变异"只看 PK"全绿）；补一条半升级表用例。
- **N-2**：`_LAYOUT_CONFLICT_SQL` 用表名/SQL 子串匹配，会把 `review_reports_history` 这类无关表判成冲突并永久拒绝升级（§2c）。
- **N-3**：`layout_conflict` 是不可自动恢复的错误，但 503 信封给了 `retryable: true`，会诱使客户端无限重试；建议对 `layout_conflict` 给 `retryable: false`。
- **N-4**：`list_studies` 每次调用额外开一个只读连接读归档（`archived_report_keys_for`），并吞掉 sqlite 错误；与 T1-D 同源，B3a 未扩大，但可在 T1-D 合并后改为传入已开的 `conn`。
- **N-5**：`save_study` 的 `review_studies.updated_at` 兜底分支（无该列时退回两列写法）在产品路径不可达，属死代码；可删或用断言替代。

---

## 实际跑过的命令（摘要）与结果

```
# 环境
E:/rf216-scratch/validation-venv312/Scripts/python.exe -X utf8 -I -B -m pytest <file> -q -p no:cacheprovider
# 每文件独立 TEMP/TMP/COBOOKSHELF_DATA_DIR = D:/rf-irl-scratch/t1/B3a/review/tmp/reg/<唯一名>

test_irl_study_links.py                    22 passed
test_r7_mm6_key_migration.py               12 passed
test_2_1_5_review67_rob_state_machine.py   19 passed
test_r67_identity_datalayer.py             25 passed, 3 subtests
test_r67_stat_fixes.py                     19 passed
test_r7_dayfix_network_spd.py               3 passed
test_r7_importsec_fixes.py                 10 passed
test_r9_l5c_dependent_reml_runs.py         49 passed, 17 subtests
test_report_evidence.py                    40 passed, 8 subtests
test_prisma_stats_u6_regressions.py        24 passed
test_r7_mm6_prisma_caliber.py               5 passed
test_r8b_fl7_prisma_backend.py             13 passed, 2 subtests
test_r9_l6d1_glass_binary.py               26 passed
test_2_1_5_w7_tables.py                    44 passed, 3 subtests
test_2_1_5_sof_judgment.py                 25 passed, 6 subtests
test_2_1_5_review67_backend_lows.py        27 passed
test_216_team_read_routes.py                6 passed
test_216_current_team_results.py            5 passed
test_2_1_6_rob_save_errors.py              20 passed
test_216_team_arbitration_session.py        6 passed
test_scan_dynamic_sql.py                   25 passed
test_w6_openapi_export.py                  15 passed
test_216_entrypoint_coverage.py             8 passed
test_216_team_entry_static_gate.py          5 passed
test_r9_l7c_static_gates.py                29 passed (203s)
test_irl_identity_occurrences.py           18 passed
test_irl_import_entries.py                  5 passed
test_irl_corrections_commands.py           14 passed
test_irl_corrections_team.py                4 passed
```
（共 29 个文件，全绿；作者 REPORT §7 列的 29 个我全部复跑，未发现需要"随正"的既有断言被放宽。）

- 变异：`review/mutation_run.py`（4 条）+ `review/mutation_extra.py`（3 条），结果见 §7 表（6 红 1 绿）。
- 迁移/备份/失败/HTTP：`review/probe_migration.py`、`probe_backup_reuse.py`、`probe_fail_http.py`、`probe_edges.py`、`probe_fix5`（内联）。
- save_study：`review/probe_save_study.py`、`probe_early`（内联）。
- scope/角色：`review/probe_scope.py`、`probe_role`（内联）、`probe_revoke2`（内联）。
- PRISMA：`review/probe_prisma_parity.py`（基线副本 `review/base/repo` 由 `git archive 983a692` 解包）。
- 回归/基线对照：`review/probe_ctx_change.py`、`review/probe_dsk*`、`srvcmp`/`owncmp`/`legcmp`（内联，基线 vs 新版对比 legacy 与 non-participant）。
- GitNexus（cwd=`E:/mubi-reviewflow`）：`node .gitnexus/run.cjs impact list_studies -d upstream --file coscreen/review_analysis.py -r E:/mubi-reviewflow` → risk **LOW**，direct 2（`ipd_extended_view.calculate`、`main`），processes 0；`impact save_study` → risk **LOW**，direct 1（`living_review`）。与作者表一致。未执行 analyze/index/remove/clean。

## 没有验证到的范围

1. 三进程及以上并发首次升级；SMB/NFS/网络盘上的 `backup()` 行为。
2. 十万行级 `review_reports` 的重建耗时与备份体积。
3. `review_studies.updated_at` / `effective_version` 对 `context_version` 的贡献（D1-52 明确划到 B3b-1，本轮确认仍不敏感：改 role/locator 不改 token，属已声明依赖）。
4. 前端对 `links[]` / `scope` / `lifecycle_state` 的消费（`custom_frontend/` 只读，未跑浏览器）。
5. `scope=shared` 在「属主与成员同人」以外的更复杂边界（多 reconciler、覆盖性角色冲突），以及 `authorize_team_read` 的 503/修库异常路径。
6. 只读介质下 `ensure_composite` 的错误形状（DESIGN-B3 结论是 `_connect` 的 `journal_mode=WAL` 先失败，未复测）。
7. 任务包导出/导入是否会把 `.pre-review-reports-composite.bak` 带进包：我只验证了 `*.db` glob 不匹配该后缀、代码里没有别的 `.bak` 收集点（读代码，未跑真实导出/导入）。
8. 我**没有**在 `D:/rf-irl-1b` 或 `D:/rf-irl-1` 里做任何操作；未触碰真实数据、`build/data/`、8613。

## 结论

结构与迁移的**主干**（惰性升级、持锁备份、并发、fail-closed、可回滚、读路径兼容、scope 权限、PRISMA multimap、静态闸门、行尾）经我独立复现**均成立**，作者的多数核心结论属实。但有 **1 条新回归（桌面 legacy 首次读取 500）** 与 **1 条主控点名疑点被证实（备份复用丢回退点）**，另有 1 条差量 FK 的可用性缺陷和 1 条元数据复位隐患。因此本阶段 **FAIL**，修复 M-1 与 S-1 后重审即可（S-2/S-3/S-4 建议同批处理）。
