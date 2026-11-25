VERDICT: PASS-with-notes

# 任务 1 · B4-P 异构独立复审（g-flash 实施 → oc-ds 复审，按 PROTOCOL §11 异构）

- 受审对象：分支 `feature/irl-1d-package-version`，`dead9de..a7c44f7`（`ca5ab7e`、`4d9b9c0`、`a7c44f7`）
- 只读副本：`D:/rf-irl-rev1f`（detached @`a7c44f7`，`git status --porcelain` 空）
- 草稿：`D:/rf-irl-scratch/t1/B4P/review/`（探针 `probe*.py`、变异副本 `mut/`、日志 `probe3.log`）。未提交、未 push、未 stash、未 `git worktree`、未进 `D:/rf-irl-1d` / `D:/rf-irl-1b`、未起实例、未装依赖。磁盘全程 C 24G / D 53G / E 22G 可用。
- 结论摘要：任务书 9 项验收口径全部达成，实现方向正确、有真实判别力；但有 **1 条应修的契约违背（导出路径 500，可经导入持久化）**、**2 条应修/建议的校验口径洞**、**2 处测试缺口**。均不改变「数据版本/最低读取器/原件状态」的核心结论。

---

## 一、逐项结论

### 1. 导出清单四个字段 —— 已实测

| 检查 | 结果 | 证据 |
|---|---|---|
| 复合成员 → `data_version=2`、`min_reader=2` | ✅ | 探针：属主库 `save_study` 后 → `2/2`，`schema_versions[0].review_reports_layout=composite` |
| 旧布局 + 一个复合成员（混合）→ 2 | ✅ | 探针 probe3（`composite` + `single` → `2`）；作者用例 `test_mixed_layouts_are_version_two` |
| 全复合 → 2 | ✅ | 同上 |
| 库里根本没有 `review_reports` 表（`absent`） | ✅ 口径正确：`data_version=1`、`layout="absent"`、`workflow_migrations=null`（表在才是列表） | 探针 P1a/Q2；`task_package_api.py:996` |
| `min_reader ≡ data_version` | ✅ | `task_package_api.py:1095-1097`（同一变量两次写入） |
| `schema_versions` 逐库布局 + 迁移版本，表缺失不编 | ✅ | 缺表 → `null`（`_db_member_version:994-1002`）；表在 → 升序整数列表 |
| `originals_state` 计数；表不存在 → `null` 而非 0 | ✅ | 探针 P1a（`None`）、P2、probe4 R5（`workflow_import_file_meta` 是 view → `null`） |
| 脏 `archive_state` 的处理 | ✅ 如实：四种已知值分桶、未知值只进 `total` | 探针 P2 落 6 行（`available/quarantined/" "/""/removed/AVAILABLE`）→ `{available:1, removed:1, total:6}` |
| 预览/清点与包内清单逐字段相同 | ✅ | 探针 probe10 B：四字段 `True`（含脏状态）；共用同一 `_package_version_fields` |
| 备份 `*.bak` 不进包、成员集合不变 | ✅ | 探针 P12/P13（`.bak`、`stray.db.pre-...bak` 均不入包，`db/` 成员不变） |
| **清单生成路径只有两处** | ✅ 已独立 grep 确认 | 全仓 `PACKAGE_SCHEMA\|reviewflow.task-package` 仅 `task_package_api.py:115/1133/1205/1409`；`_build_package_zip`（`POST /package/export`）与 `_package_inventory`（`GET /package/preflight`）是唯一两个写清单处；`fulltext/archive-export` 的 `_build`（`:2929`）只有 `_add_file_to_zip` 循环，**无 manifest**；`coscreen/research_trace_export.py` 用另一常量 `reviewflow.research-trace/1`；没有独立的「团队包/个人包」导出端点（成员级差异只在导入侧 `_slug_map_for`） |

**`absent` 该算几？我的口径：算 1，理由如下（已实测佐证）**：`absent` 库没有任何复合键语义可丢，旧读取器的三条 SQL 在缺表时报 `no such table: review_reports`（探针 probe13：SELECT / INSERT…ON CONFLICT / DELETE **全部抛错**，不静默删数据），因此它不构成「需要 reader 2」的危险面。`data_version=1` 表达的是「数据不含复合语义」，而不是「旧读取器能正常读」——清单不承诺可读性，只承诺最低读取能力。这一点建议在交接文档里写清，避免被读成「v1 包一定兼容」（本项另见「建议 3」）。

**只读性（与 §4 联动）**：判定连接为 `file:<quoted>?mode=ro`（`:401-413`），实测 `mode=ro` 连接写表报 `attempt to write a readonly database`、快照字节 sha256 前后一致；且对**活库**零写入：旧布局任务导出前后 `PRAGMA table_info(review_reports)` 仍为 `['zotero_key']`、无 `.bak` 生成（探针 probe10 A）。**未触发任何惰性升级**，符合任务书。

### 2. 导入校验 —— 已实测

| 检查 | 结果 |
|---|---|
| 位置：schema 校验之后、任何写入之前 | ✅ `:1409`（schema）→ `:1416-1421`（版本门槛）→ `:1423`（members 摘要/解压）。函数本身零写入，落盘在 `_apply_import`（被挡在其前） |
| `min_reader` 缺省 1；旧包照常导入 | ✅ `_manifest_version_field:1344-1355`；探针（剥两字段）导入 200 |
| `> PACKAGE_READER_VERSION(2)` → 409 `package_requires_newer_reader{min_reader, reader_version}` | ✅ 探针 `min_reader=3` → `409 {"error_code":"package_requires_newer_reader","params":{"min_reader":3,"reader_version":2}}`，预检端点同码 |
| 目标目录零写入、无临时残留 | ✅ 独立复核：`tasks_root` 全条目 `(name, mtime_ns)` 快照前后**完全相等**，系统临时目录无 `rf-package-*` 残留（探针 probe5） |
| 非整数/布尔/<1 → 结构化 4xx，不 500 | ✅ 实测 `"2"`/`2.0`/`true`/`[]`/`{}`/`null`/`-1`/`0`/`1e3` 全部 `400 package_invalid{manifest_field_invalid, field}`；超大整数 `10**60` → 409（合理） |
| `data_version` 同口径 | ✅ 同上矩阵；`data_version` 非法时即拒（变异 M9 证明该检查有用例守护） |
| 两字段不一致时的行为 | ⚠️ 仅 `min_reader` 是门槛：`dv=2,mr=1` / `dv=1,mr=2` / `dv=5,mr=1` 全部 **200 放行**；`dv=1,mr=5` → 409。作者在报告 §10.6 声明不做跨字段一致性约束——**这是可被利用的口径洞，见「应修 2」** |
| 旧包（无两字段）照常 | ✅ |
| 往返：导出（复合）→ 导入 → 布局仍复合、关联行原样 | ✅ 探针 probe10 C：导入后 PK `['study_id','zotero_key']`、`review_reports` 行 `('R1','S1')` 原样；作者用例另覆盖两行两研究 |

### 3. 危险证据（旧读取器三条 SQL）—— 已实测（独立复跑，非只读）

- 证据确实在测试里：`build/tests/test_irl_package_version.py:260-286`。我在**打包后的成员库副本**上独立复跑：复合布局下 `INSERT … ON CONFLICT(zotero_key)` → `OperationalError: ON CONFLICT clause does not match any PRIMARY KEY or UNIQUE constraint`；`DELETE … WHERE zotero_key=?` → 把 R1 在 S1/S2 的 2 行**全删光**（`2 → 0`）。
- 判别力：**够**。该用例断言的是「行数从 2 变 0」，不是「语句没抛异常」，能区分「静默丢数据」与「只报错」。旧布局用例（`:210-227`）在同一批 SQL 上断言正常写入/删除，构成对照，排除「RLS 式一律报错」的假绿。
- 残余局限：只覆盖**规范复合布局**这一种危险形态。手工/损坏库的 `PRIMARY KEY(zotero_key, study_id)`（顺序颠倒）与三列 PK 同样会「ON CONFLICT 失败 + DELETE 删光」（探针 probe11/probe5 实测 `2 → 0`），但 `layout()` 判为 `single`、`data_version=1`——见「建议 1」。

### 4. 只读性与失败分支 —— 已实测（含作者未做的构造）

| 分支 | 实测结果 |
|---|---|
| 快照连接只读 | ✅ `mode=ro`，写被 SQLite 拒绝，快照字节不变 |
| 只读查询抛 `sqlite3.DatabaseError`（注入 `_db_member_version` 抛 `DatabaseError`） | ✅ **结构化 503** `{"error_code":"storage_unavailable"}`，导出与 `GET /package/preflight` 均 503（探针 P7）；且 `rf-package-export-*` 临时目录无残留 |
| 库文件是垃圾/截断（真实夹具，非注入） | ✅ 400 `package_member_invalid{sqlite_unreadable}`（在快照阶段先拒，早于新代码），协作库损坏 → 409 `storage_corrupt`（既有口径） |
| **`workflow_migrations.version` 为非整数文本** | ❌ **500**（不是 503）——`_db_member_version:998` 的 `int(row[0])` 抛 `ValueError`/`TypeError`，只捕 `sqlite3.DatabaseError`（`:1081`）。**且可经导入持久化**：伪造成员库（TEXT 列 + `'v9'`）→ 导入 200 → 该任务此后导出与预览**恒 500**（探针 probe7，连续三次复现）。见「应修 1」 |
| `workflow_migrations.version` 为 NULL | ❌ 同样 500（探针 probe9） |
| 缺 `version` 列 | 503 `storage_unavailable`（`OperationalError` 是 `DatabaseError` 子类）——口径可接受，但语义偏保守 |

### 5. 隐私 —— 已实测 + 读码

- 清单无绝对路径、无令牌：探针 P11 断言 `task_dir` / `TMP` / `"Bearer"` / `"eyJ"` 均**不在** manifest 序列化结果内。
- 新字段 `schema_versions[].member` 是 `db/<slug>.db`——**该字符串本来就已在既有 `members[].path` 里**（改动前就有），成员 slug 也早已在 `source_task.screeners` 与包成员名中出现。**不构成新增泄露**。`originals_state` 只有 5 个整数；`data_version`/`min_reader` 是整数。结论：新增字段零新增隐私面。

### 6. 并发与体积 —— 读码（未压测，任务书允许）

- 未新增线程锁/信号量：`_package_version_fields` 与 `_package_owner_slug` 只在既有 `_PACKAGE_OP_LOCK` 的临界段内被调用（`package_export:3017`、`package_preflight:2990`），新代码不碰该锁。
- 新加的连接全部是 `mode=ro`（成员快照 N 个 + `collaboration.db` 1 个，`busy_timeout=15000`），不取 `BEGIN IMMEDIATE`、不取任务锁，**不引入新的死锁面**；只读连接在 WAL 下不阻塞写者。
- 额外读 `collaboration.db` 一次（`_package_owner_slug` → `get_owner`），与 `_manage_info` 的既有读重复一次，代价可忽略；`OwnerUnavailable/Corrupt` 的 409/503 映射与 `_manage_info` 一致（probe4 R4 实测 409）。
- 体积：无新增成员、无新增临时大文件；判定在已有快照上做，不复制库。

### 7. 测试质量 —— 亲跑 + 17 个自造变异

**亲跑（cwd=`D:/rf-irl-rev1f`，每文件独立 TEMP/TMP/COBOOKSHELF_DATA_DIR，`-X utf8 -I -B`）**

| 文件 | 结果 |
|---|---|
| `test_irl_package_version.py` | **12 passed, 10 subtests** |
| `test_2_1_5_w5_archive_package.py` | **104 passed, 22 subtests** |
| `test_216_team_package_member_prepare.py` + `test_216_team_package_rebind.py` + `test_product_audit_legacy_package_identity.py`（`REVIEWFLOW_MODE=server`） | **12 passed** |
| `test_scan_dynamic_sql.py` | 25 passed |
| `test_w6_openapi_export.py` | 15 passed |
| `test_216_entrypoint_coverage.py` | 8 passed |
| `test_216_team_entry_static_gate.py` | 5 passed |
| `test_irl_study_links.py` | 22 passed |
| `test_r8_fl3_backend.py`（轨迹导入相关） | 45 passed, 8 subtests |
| `test_2_1_5_trace_doi.py` | 6 passed, 2 subtests |
| `test_r7_lastfix_api.py` | 6 passed, 16 subtests |
| `test_216_team_trace_history.py`（server） | 8 passed, 2 subtests |
| `test_216_management_routes.py`（server；desktop 模式下 4 failed 属既有模式要求，头注写「server only」） | 7 passed |
| `test_2_1_5_review67_backend_lows.py` | 27 passed |

**变异（草稿副本 `review/mut`，逐个注入、跑完还原；`MUT` 不含 `.git`）**

| 变异 | 内容 | 结果 |
|---|---|---|
| M1 | `absent` 也算 composite | **仍全绿 → 缺口** |
| M2 | `removed` 算进 `available` | 1 failed ✅ |
| M3 | 预览用另一套判定（写死 1/1） | 1 failed ✅ |
| M4 | 不检查 `min_reader` | 1 failed ✅ |
| M5 | 门槛偏移一位（`>3` 才拒） | 1 failed ✅ |
| M6 | 缺表报全零而非 null | 1 failed ✅ |
| M7 | `absent` 塌成 `single` | **仍全绿 → 缺口（与 M1 同族）** |
| M8 | 缺省按 0（旧包被拒） | 1 failed ✅ |
| M9 | 只校验 `min_reader`、不校验 `data_version` | 3 failed / 7 subtests ✅ |
| M10 | `PACKAGE_READER_VERSION=3` | 1 failed ✅ |
| M11 | `schema_versions` 只报第一个成员 | 1 failed ✅ |
| M12 | 删掉「唯一筛选员/唯一库」属主回退 | 仍全绿（低风险：混合用例的成员是裸落盘，不触发该回退） |
| M13 | 校验阶段在 `tasks_root` 建 `.import-x` 目录 | 1 failed ✅ |
| M14 | 校验阶段在 `tasks_root` 写散文件 | **仍全绿 → 断言粒度只到「目录数 + `.import-` 前缀」** |
| M16 | 把 `min_reader` 门槛挪到 `_apply_import` **之后** | 1 failed ✅（零写入断言确实有判别力） |
| M17 | 导出时对**活库**强制 `ensure_composite`（违反只读） | 3 failed ✅ |

（M15 为无效变异的占位，不计。）

**结论**：核心不变量都有真测试守护（复合判定、混合、门槛、缺省、字段校验、preview=manifest、缺表 null、零写入、只读性）。真正的缺口是 **`absent` 布局零断言**（M1/M7 双绿）与**零写入断言偏粗**（M14 绿）。

### 8. 改动范围与行尾 —— 已实测

- `git diff --stat dead9de..a7c44f7`：**2 files, +651/−0**（`custom_backend/task_package_api.py` +171，`build/tests/test_irl_package_version.py` +480），纯插入、零删改行。
- 行尾（PROTOCOL §10 两种许可方法，未用含 `\r` 的正则管道）：
  - `git ls-files --eol` → 两文件均 `i/lf w/lf`；
  - `git cat-file -p HEAD:<file>` 字节计数 → `task_package_api.py` crlf=0 / lf=3125；测试 crlf=0 / lf=480。无整文件行尾翻动。

### 9. 禁改符号零改动 —— 已核对

`git diff --numstat dead9de..a7c44f7 -- <file>` 对 `coscreen/db.py`、`coscreen/review_report_links.py`、`custom_backend/main.py`、`custom_backend/review_workflow_api.py`（含 `WorkflowRuntime.context`）、`custom_backend/shared_corpus.py`（`sync_shared_articles`）、`custom_backend/analysis_audit_report.py`（`audit_response`）、`coscreen/analysis_storage.py`（`ensure_analysis_storage`）**全部为空**。`_screener_db`、`sync_catalog` 所在文件同样未出现在 diff 中。`review_report_links` 仅被 import + 调用 `layout()`。

**GitNexus**（cwd=`E:/mubi-reviewflow`）：`impact _build_package_zip` → LOW/1 调用方；`_package_inventory` → LOW/0；`validate_import_package` → LOW/0；新符号 `_package_version_fields` 不在索引内（`UNKNOWN`，新增符号属预期）。`detect-changes -s compare -b dead9de` → 18 文件/28 符号/low/0 流程——该基线是主检出的当前 HEAD（`9183af8`），包含 B1/B2/B3a/T1-C 等前序阶段，**不是本阶段爆炸半径**（本阶段相对 `dead9de` 仅 2 文件纯插入）。未执行 analyze/index/remove/clean。

---

## 二、新发现（分级 + 复现 + 位置）

### 应修 1：`workflow_migrations.version` 非整数 → 导出/预览 500，且可经导入持久化（违背模块「绝不 500」契约）

- 位置：`custom_backend/task_package_api.py:998`（`versions = sorted(int(row[0]) for row in conn.execute("SELECT version FROM workflow_migrations"))`），调用处的 `except sqlite3.DatabaseError`（`:1081`）捕不到 `ValueError`/`TypeError`。
- 复现 A（本地夹具）：建任务 → 把 `workflow_migrations` 改为 `(version TEXT PRIMARY KEY, applied_at TEXT)` 并插入 `('v9','x')` → `POST /api/tasks/{id}/package/export` 返回 **500** `{"detail":"服务暂时无法完成请求…"}`；`GET .../package/preflight` 同 500。
- 复现 B（**远程可达、永久**）：把上述库作为 `db/<slug>.db` 成员打进包（重算成员 sha256）→ `POST /api/tasks/import-package` **200**（导入侧只验 SQLite 头，不验 schema）→ 对新任务再导出/预览**恒 500**（连续 3 次）。
- 影响：导出与预览对该任务永久不可用；用户无 UI 手段修复。无数据丢失，但属可用性 + 契约违背（模块头注 `:31-34` 明写「绝不 500」）。
- 建议修法：`_db_member_version` 内 `try: int(...) except (TypeError, ValueError): versions=None`（或抛 `TaskPackageError("storage_unavailable", 503)`）。三行以内，且不需要动既有断言。
- 备注：本仓库所有写 `workflow_migrations` 的代码（`review_workflow`/`coding_evidence`/`import_review_undo`/`binary_reset`）都写整数，正常产品路径不会产出非整数；触发面为损坏库与恶意/伪造包。

### 应修 2：`min_reader` 缺失而 `data_version=2` 的包被放行（门槛可被静默绕过）

- 位置：`_manifest_version_field:1344-1355` + 门槛 `:1416-1421`。
- 复现：取一个**复合布局**任务的导出包，仅删掉 `min_reader`（保留 `data_version=2`）→ 导入 **200**，新任务 PK 仍是 `['study_id','zotero_key']`，旧 `DELETE` 仍删光关联（实测 1 行）。
- 判断：任务书确实写「`min_reader` 缺省按 1」，作者照办并在报告 §10.6 声明不做跨字段约束；但既然 `data_version` 就是数据形态的事实声明，取 `effective_min = max(min_reader_default, data_version)` 不会破坏任何旧包语义（旧包两字段皆缺 → 1），却能堵住「声明了复合数据却不要新读取器」的自相矛盾。
- 建议：在 `_manifest_version_field` 之后加一行 `min_reader = max(min_reader, data_version)`，并补一条用例。若主控认为任务书口径优先，也可降为「建议」，但应在交接文档写明该不对称。

### 建议 1：`layout()` 只认「规范」复合键，其它同样危险的手工/损坏布局被报成 `single`（v1）

- 实测：`PRIMARY KEY(zotero_key, study_id)`（顺序颠倒）与三列 `PK(study_id,zotero_key,role)` 两种库，旧读取器 `ON CONFLICT` 硬失败、`DELETE` 删光两研究关联，但 `data_version=1`、`review_reports_layout=single`。
- 定性：这类布局产品自身不会产生（`ensure_composite` 只建规范形态），属外部篡改/损坏；任务书也明写「判据用 `review_report_links.layout(conn)`」，故**不算实现错误**。若要做纵深防御，可在 `has_reports` 为真但 `layout` 非规范复合、且 PK 含 `zotero_key` 时抛 `package_member_invalid{review_reports_layout_unsupported}`。

### 建议 2：`absent` 语义建议在文档中点明「旧读取器会 `no such table` 报错而非静默丢数据」

- 实测（probe13）：缺表时三条 SQL 全抛 `no such table`。所以 `data_version=1` 是安全的，但清单 v1 不等于「旧程序可用」。建议写进 `BACKEND_TO_FRONTEND.md` / 契约注。

### 建议 3：`originals_state` 只数属主库，团队任务的成员库原件不计入（与任务书一致，但易被误读）

- 实测：属主库无 `workflow_import_file_meta` 行、成员库有 1 行 `available` → `originals_state = {available:0,…,total:0}`。任务书明写「属主库里…计数」，作者照办；但消费方（PRISMA/交接界面）可能把 `total:0` 读成「没有原件」。建议在契约里注明「仅属主库口径」，或后续阶段扩展为按成员聚合。

### 建议 4（测试缺口）：补 `absent` 布局断言

- `schema_versions[].review_reports_layout == "absent"` 与「`absent` 不升 `data_version`」这两点**零用例**：M1（absent→composite）与 M7（absent→single）双变异全绿。任务书 §3.1 明确要求 `single|composite|absent` 三值，`absent` 分支目前只靠实现与探针。
- 建议在 `OriginalsStateTests` 或新类里加一例：`migrate=False` 且 `DROP TABLE review_reports` → 断言 `data_version==1`、`layout=="absent"`、`workflow_migrations` 仍为列表（表在时）。

### 建议 5（测试缺口/粒度）：零写入断言只覆盖「任务目录数」与 `.import-` 前缀

- M14（校验阶段在 `tasks_root` 写一个散文件）全绿。真实实现确实不写，但断言强度弱于「目录树快照相等」。建议把 `test_min_reader_three_rejected_before_any_write` 的 `task_dir_count()` 换成 `sorted((p.name, p.stat().st_mtime_ns) for p in root.iterdir())` 快照比较（我在 probe5 里就是这么验的）。

### 建议 6（交接事项，非本阶段可改）：`task_package.package_requires_newer_reader` 无前端词典条目

- `batch6_locale.js` 已有 14 个 `task_package.*` 键，恰好缺这一个；`index.html:5533` 的 `RFServerMessage` 未命中时返回 null，`task_transfer.js:43-46` 的 `describeError` 落到 `error.message`（结构化 detail 无 `message`/`detail` 字符串 → 落到通用「请求失败（409）」）。前端本阶段只读（PROTOCOL §6 / 任务书 §0），所以**不是作者的错**，但主控应在后续前端阶段补键，否则用户只看到「请求失败（409）」，看不到「此包需要更新版本的阅读器」这类可行动信息。

### 无以下问题（均已排除）

- 未新增锁/死锁面；未把 `.bak` 打进包；未出现绝对路径/令牌；未触发惰性升级（活库 PK 与 `.bak` 前后一致）；未出现半写入（409 后目录树逐字节不变、无 `.import-` 与系统临时残留）；两处清单生成点确实用同一函数；`data_version`/`min_reader` 类型非法一律 400 而非 500。

---

## 三、未验证范围（诚实声明）

1. 真实 v2.1.5 程序读新包：未在本机复现实程序，只有 DESIGN-B3 §B.5 的既有实测 + 我复跑的三条 SQL 级证据。
2. 超大包（近 2GB）与并发导出/导入下的字段行为：未压测（按任务书只要求读码确认无新增锁面，已做）。
3. 多 uvicorn worker 下的滚动兼容（`PACKAGE_READER_VERSION` 变更时新旧进程共存）：未验证，属部署议题。
4. 前端实际渲染预览新字段与 409 文案：`custom_frontend/` 只读且未起浏览器实例；建议 6 的结论来自读码（`index.html:5333/5475/5533`、`task_transfer.js:43`）。
5. Windows 只读属性/网络盘等「非 mode=ro」只读介质：未测（`mode=ro` 已测）。
6. 团队任务的**真实** invite 流程下的成员库（测试与我的探针都是裸落盘成员库，绕过 invite 需 server 模式）：字段判定只依赖任务目录内 `db/*.db`，与邀请无关，但端到端的「邀请后导出」未跑。
7. `workflow_migrations` 列名为 `version` 以外的历史别名（若有）：未逐一考古；本仓库当前 DDL 与全部写入方均用 `version INTEGER PRIMARY KEY`。

---

## 四、给主控的决定建议

1. **可合并**（PASS-with-notes）：9 项验收口径全部达成、核心安全语义有判别力测试。
2. 建议要求作者补一个 **3 行修复 + 1 条用例** 收口「应修 1」（非整数迁移版本 → 503/null），它与模块自述的「绝不 500」直接冲突且可经导入远程触发；这属于低风险高收益，不涉及设计变更。
3. 「应修 2」（`min_reader` 缺失时按 `data_version` 抬升）需要主控在「任务书字面口径」与「防御纵深」之间拍板；若拍「照任务书」，请在交接文档记录该不对称。
4. 建议在本阶段追加 `absent` 布局用例（建议 4），它是任务书 §3.1 明文三值中唯一无测试守护的分支。
5. 前端词典补 `task_package.package_requires_newer_reader` 归入后续前端任务，不阻塞本阶段。

---

## 五、证据文件索引（草稿区，均可再生）

| 文件 | 内容 |
|---|---|
| `D:/rf-irl-scratch/t1/B4P/review/probe_b4p.py` | P1–P13：absent、脏 archive_state、只读证明、导入字段矩阵、失败注入、隐私、`.bak` 排除 |
| `D:/rf-irl-scratch/t1/B4P/review/probe2.py` | 无 db 成员包、absent 包往返 |
| `D:/rf-irl-scratch/t1/B4P/review/probe3.py` / `probe3.log` | 跨账号导入、伪造 TEXT 迁移表包的持久 500 |
| `D:/rf-irl-scratch/t1/B4P/review/probe4.py` | 垃圾/截断库、损坏协作库、view 形式的 file_meta |
| `D:/rf-irl-scratch/t1/B4P/review/probe5.py` | 三列 PK 危险形态、零写入逐条快照 |
| `D:/rf-irl-scratch/t1/B4P/review/probe6.py` / `probe7.py` | absent 往返、伪造迁移表 → 永久 500 |
| `D:/rf-irl-scratch/t1/B4P/review/probe8.py` | `min_reader` 缺失绕过门槛 |
| `D:/rf-irl-scratch/t1/B4P/review/probe9.py` | 迁移列缺失/NULL/BLOB 三态 |
| `D:/rf-irl-scratch/t1/B4P/review/probe10.py` | 活库零升级、preflight==manifest、往返 |
| `D:/rf-irl-scratch/t1/B4P/review/probe11.py` | PK 顺序颠倒的危险形态 |
| `D:/rf-irl-scratch/t1/B4P/review/probe12.py` | 坏 view 形式的 `workflow_migrations`/`review_reports` |
| `D:/rf-irl-scratch/t1/B4P/review/probe13.py` | 缺表时旧读取器三条 SQL 全报错 |
| `D:/rf-irl-scratch/t1/B4P/review/probe14.py` | 属主库 vs 成员库的原件计数口径 |
| `D:/rf-irl-scratch/t1/B4P/review/mutations.py` / `mutations2.py` / `mutations3.py` / `mut4.py` / `mut5.py` | 17 个变异注入脚本（跑完自动还原） |
| `D:/rf-irl-scratch/t1/B4P/review/mut/` | 变异副本（已删 `.git`，仅草稿区） |

---

## Delta 复核（`a7c44f7..67ec142`）

DELTA VERDICT: PASS

- 受审范围：`feature/irl-1d-package-version`，`a7c44f7..67ec142`（`1457d40`、`cd33a59`、`67ec142`）
- 只读副本：`D:/rf-irl-rev1f`（detached @`67ec142`，`git status --porcelain` 空；未改、未提交）
- 改动面：`git diff --stat a7c44f7..67ec142` = 2 文件 **+140/−8**（`task_package_api.py` +15/−3；测试 +125/−5），仅删掉被替换的旧 `task_dir_count`/旧 `int()` 行/旧 `_manifest_version_field(data_version)` 行，无整文件翻动
- 行尾：`git ls-files --eol` → 两文件 `i/lf w/lf`；blob 字节计数 `task_package_api.py` crlf=0/lf=3137、测试 crlf=0/lf=600
- 禁改宿主：`coscreen/db.py`、`coscreen/review_report_links.py`、`custom_backend/main.py`、`custom_backend/review_workflow_api.py`、`custom_backend/shared_corpus.py`、`custom_backend/analysis_audit_report.py`、`coscreen/analysis_storage.py` 的 numstat **全空**

### 1. 应修 1（非整数 `workflow_migrations.version` → 500）—— 已修，已实测

- 实现：`custom_backend/task_package_api.py:999-1006` 把 `int(row[0])` 包进 `try/except (TypeError, ValueError)`，失败按 `versions = None`（与缺表同口径）。
- 实测（探针 `review/delta_probe.py`）：
  - TEXT 列 + `'v9'`：导出 **200**、`schema_versions[0].workflow_migrations = None`、`data_version = 1`；`GET /package/preflight` **200** 且同样 `null`；导入 **200**；对导入后的任务再导出 **200**、仍 `null`。**上一轮「导入后永久 500」的复现已消失。**
  - NULL 版本：导出 **200**、`null`。
  - BLOB 版本：导出 **200**（`int(b'10')` 合法 → `[10]`，如实）。
- 红侧证据：`build/tests/test_irl_package_version.py:508` 的 `test_non_integer_migration_versions_are_unknown_not_500` 覆盖导出+预览+导入三路径。我用 `a7c44f7` 的旧实现跑新测试 → **`FAILED …test_non_integer_migration_versions_are_unknown_not_500`**（红），确认该用例有判别力。
- 附注（不阻塞）：`version` 为 REAL 且值为 `9.5`/`10.25` 时，`int()` 会**静默截断**成 `[9, 10]`（探针 `delta_probe2.py`）。这与既有 `coscreen/review_workflow.py:106` 的 `{int(row[0])}` 同口径，属既有行为、不是本次引入；只在「损坏库」语义上有轻微不精确（声明的整数列表看起来像真的），建议归入后续清理，不必本阶段改。

### 2. 应修 2 / D1-64 纯 max 语义 —— 已按定稿实现，已实测

- 实现：`:1427-1437`，`min_reader = max(min_reader, data_version)`；两字段各自先过 `_manifest_version_field`（缺省 1、布尔/浮点/字符串/<1 一律 400）。
- 实测（探针 `delta_probe.py`，`tasks_root` 全树 `(相对路径, mtime_ns)` 逐条比对）：

| 清单形态 | 状态 | 有效门槛 | 零写入 |
|---|---|---|---|
| `dv=2` 缺 `min_reader` | **200**（定稿要求的「接受」） | 2 ≤ 2 | 不适用（已写入，正确） |
| `dv=3` 缺 `min_reader` | **409** `package_requires_newer_reader{min_reader:3, reader_version:2}` | 3 > 2 | **True** |
| `dv=1` 缺 `min_reader` | **200** | 1 | — |
| `dv=2, mr=1` | **200**（max 抬到 2） | 2 | — |
| `dv=1, mr=2` | **200** | 2 | — |
| `dv=5, mr=1` | **409**，`params.min_reader=5` | 5 > 2 | **True** |
| `dv=2, mr=null` | **400** `package_invalid{manifest_field_invalid, field:min_reader}` | — | **True** |
| `dv=null, mr=1` | **400** `…field:data_version` | — | **True** |

- 与定稿判据逐条一致；四处 409/400 分支零写入且无 `.import-` 残留。`test_data_version_{two,three,one}_without_min_reader_*`（`:391/:409/:429`）三例正反双向覆盖；红侧：旧实现（无 max）下 `test_data_version_three_without_min_reader_is_rejected` **FAILED**，确认该用例守护的是 max 语义而非巧合。
- 类型校验未回退：`data_version` 仍单独过 `_manifest_version_field`（`:1428`），`dv=None`/`dv=True`/`dv="2"` 仍 400（探针实测）。

### 3. 两处测试缺口 —— 已关闭，我的变异全部变红

- **`absent` 布局**：`test_absent_review_reports_layout_is_reported`（`:559`）断言 `review_reports_layout == "absent"`、迁移表在时版本列表仍为升序整数列表、`data_version == 1`、`min_reader == 1`。
  - **M1（absent 算 composite）→ 1 failed**（红）
  - **M7（absent 塌成 single）→ 1 failed**（红）
  - 上一轮双绿的两处缺口已确认关闭。
- **零写入断言**：`task_tree_snapshot()`（`:189`）改为 `tasks_root.rglob("*")` 的 `(相对路径, mtime_ns)` 全树快照，替换了 `task_dir_count()`；`test_min_reader_three_rejected_before_any_write` 与新增的 `dv=3` 用例都用它。
  - **M14（校验阶段在 `tasks_root` 写散文件）→ 2 failed**（红，两个断言点各命中一次）
  - 上一轮全绿的缺口已确认关闭。

### 4. 三个提交是否引入新问题

- **`null` 版本列表的下游影响**：全仓 `schema_versions` 的消费方只有 `task_package_api.py:1102/1149/1217` 本身（写入清单/预览），前后端均无其他读取点（`grep schema_versions` 在 `custom_frontend/`、`coscreen/`、`custom_backend/` 其余文件零命中）。`workflow_migrations` 的其他消费者（`review_workflow.migrate`/`review_corrections.missing_versions`/`review_identity.missing_versions`）读的是**活库**、且早于本次改动就存在，不消费清单字段；`null` 只出现在导出物里，不改变任何导入/升级路径。**无新风险。**
- **`data_version`/`min_reader` 类型校验**：未放宽——`max()` 在两个值都已通过 `_manifest_version_field` 之后才执行，所以 `None`/`True`/`"2"`/`2.0`/`<1` 仍在 `max()` 之前 400（探针逐条确认）。`dv=2, mr=null` 仍是 400 而非被 `max` 吞成 2。
- **快照比较在并发下的稳定性**：`task_tree_snapshot` 只在本测试自己的临时 `DATA_DIR` 上跑（`test_irl_package_version.py:39-40` 设 `COBOOKSHELF_DATA_DIR`，每类独立任务），同一进程内该端点持 `_PACKAGE_OP_LOCK`，无并发写者；mtime_ns 在 Windows/NTFS 精度足够区分「新增/改动」。连跑两遍均 `17 passed`（`tmp/dstab1`/`dstab2`），无抖动。
- **回归**：`test_irl_package_version.py` **17 passed + 10 subtests**（连跑两遍一致）；`test_2_1_5_w5_archive_package.py` **104 passed + 22 subtests**；团队三件套（server）**12 passed**；`test_scan_dynamic_sql` 25P、`test_w6_openapi_export` 15P、`test_216_entrypoint_coverage` 8P。
- **其余核心变异复跑**（新树）：M2 1 failed、M3 1 failed、M4 2 failed、M5 2 failed、M6 1 failed、M11 1 failed、**M18（删掉 `max()`）1 failed** —— 全部红，核心不变量未因整改松动。

### Delta 未验证范围

1. 真实 v2.1.5 程序对 `min_reader=2` 包的行为仍未在本机复现（同上一轮，依据 DESIGN-B3 §B.5 + SQL 级证据）。
2. `REAL` 型 `version` 的静默截断属既有行为，未提整改（建议归后续清理）。
3. 并发导出/导入压测仍未做（按任务书只读码确认无新增锁面）。
4. 前端对 `null` 版本列表的渲染未起浏览器实例验证（`custom_frontend/` 只读、且当前无任何前端读取该字段）。
5. 多 worker 滚动升级兼容、真实 invite 流程下的团队成员库端到端，仍未覆盖（同上一轮）。

### 清理

已删除本次全部临时目录：`D:/rf-irl-scratch/t1/B4P/review/tmp/`（`d1`、`dw5`、`dtest_*`、`dteam`、`dprobe*`、`dmut2`、`deltamut`、`redcheck`、`dstab1`、`dstab2` 等）；变异副本 `review/mut2` 与备份 `review/base2_tpa.py`/`base2_test.py` 保留在草稿区供追溯（非仓库内容）。`D:/rf-irl-rev1f` 仍为 `67ec142`、`git status --porcelain` 空；未提交、未 push、未起实例、未装依赖。磁盘 C 24G / D 55G / E 22G。
