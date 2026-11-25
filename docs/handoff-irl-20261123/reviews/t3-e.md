VERDICT: FAIL

# T3-E 第五次独立复审（异构）· 任务 3 检索质检 M1–M4（`0efa6f1..35f9190`）

- 复审对象：只读副本 `D:/rf-irl-rev3e`，detached @ `35f9190`（`44393b2` N3-A+N2-A、`35f9190` 备份机制）。全程 `git status --porcelain` 空；未提交、未 push、未 worktree、未触碰 `D:/rf-irl-3`、`E:/mubi-reviewflow`、`build/data/`。
- 复审方式：**全部结论由本轮独立实测**，不采信 `t3/E/REPORT.md` 的自述（该报告只当线索）。TestClient 进程内，无 uvicorn 实例。
- 依据：`00-PROTOCOL.md`（§10 行尾、§12 时间/清理）、`t3/D/REVIEW.md`、`LEDGER.md`「2026-11-25 00:1x … T3-E」的 D3-29～D3-31 裁定、`t3/00-recon/DESIGN.md` §4。
- 一句话结论：**上一轮四条必须修与 D3-30/D3-31 的字面要求都已实现并实测生效（16 个触发场景 15 个通过 + 1 个"新口径下通过但留残留"）；但本轮新机制本身被压出 3 条新的 500/永久失败路径（整数长度上限 4300、长版本标记备份名超长、WAL 侧车残留），另有 D3-30 来源校验的一类假阴性（外来空库/仅簿记库被当同源复用）与 4 处测试缺口（含两处我自造的变异全绿）。按本任务线"绝不 500 / 备份必须真能回滚"的一贯口径，判 FAIL。**

---

## 一、上一轮四条必须修 + D3-30/D3-31 的关闭情况

| 编号 | 关闭情况 | 证据 |
|---|---|---|
| **N1-A** `.bak-vN` 是目录 → 500 | **关闭** | `_backup_store_before_upgrade` 的 `tmp.replace` 处改为 `except OSError as exc: if not _backup_store_usable(backup): raise SearchStrategyError("storage_unavailable", …)`（`coscreen/search_strategy.py:655-666`）。我的异常矩阵把 `Path.replace` 打成 `PermissionError(32)`/`PermissionError(5)`/`FileNotFoundError`/`IsADirectoryError`/`OSError(28)`/`OSError(36)`/`NotADirectoryError` **七类全试**：全部 **503 `storage_unavailable` / `search_quality.storage_unavailable`**，`marker` 仍 `"1"`，`.tmp` 残片 `[]`。目录占位真实场景亦 503、删除后重试 201。 |
| **N1-B** 回退分支句柄泄漏 → WinError 32 | **关闭（正常路径）** | `_copy_verify_to_temp` 改为 `target = sqlite3.connect(...)` + `try: conn.backup(target); target.commit() finally: target.close()`（`:478-486`）。`d8` 变异（拆掉显式 close）→ `test_byte_copy_fallback_leaves_no_handle_and_no_tmp` **1 failed**；正常代码下回退分支 201、零 `.tmp`。**但异常路径见 §八「应修 3」。** |
| **N2-A** `²` → 500 | **关闭（该形态）** | `_ASCII_INT_RE = re.compile(r"[+-]?[0-9]+")` + `fullmatch`（`:459,478-483`）；`_sql_id` 同口径并先做 `fullmatch` 判定（`:498-503`）。实测 `²`/`²²`/`+²`/`１２`/`١٢`/`1_000`/`１.５` 对 6 body 字段 + `year`/`ordinal` + terms 3 参数 + `expected_revision` + 游标全部结构化 4xx，**0 个 500**。**但新引入的 4301+ 位 ASCII 整数仍 500，见 §八「必须修 1」。** |
| **N3-A** 候选确认把无关记录算候选 | **关闭（主判据）** | `_CONFLICT_VERDICTS` + `_candidate_confirmable`（`search_quality.py:203-226, 1410-1449`）使 `pmid_conflict`/`doi_conflict`/`type_conflict` 候选一律 400 `identifier_conflict`。实测见 §二。**但遗留两处语义边角，见 §八「应修 1/2」+ 建议。** |
| **D3-30** 备份来源校验 | **已实现，主路径正确；有一类假阴性** | `_backup_rows_contained`（`:545-576`）：12 张业务表投影、行多重集 ⊆ 当前、备份多表/多列即外来。实测：改过一条策略标题 → 判外来（`.foreign-*` 留底 + 取新备份）；外来库（异源业务行）→ 外来；多一张表 → 外来；删除一条策略 → 外来（见 §三评估）。**空 schema 外来库 / 仅簿记表外来库 → 判同源并复用（假阴性），见 §八「必须修 2」。** |
| **D3-31** 垃圾标记不得静默跳过备份 | **关闭（主路径），新增长度带漏洞** | `int(current)` 失败 → `old_version=None` → 版本标签 `"unknown"` → `.bak-vunknown` + 幂等升级（`:606-614`）。实测 `''`/`'abc'`/`'3.0'`/`' 3 '`/`'-1'` 全部 201 + 可验证备份 + 二次零 DDL。**150～4300 位的合法整数字符串 → 备份名超文件系统上限 → 永久 503，见 §八「必须修 3」。** |

---

## 二、D3-29 候选确认新判据（已实测，13 组场景 + 2 组补充）

判决口径核对（我自造边角，全部走 HTTP，均取 `candidate_refs` 的 verdict 与 400 信封）：

| # | 场景 | 结果 | 与裁定是否一致 |
|---|---|---|---|
| 1 | 条目无 PMID、记录同 DOI 不同 PMID；用 DOI 确认 | 自动 `matched/doi_equal`（无需人工）；用 DOI 人工确认 200 | 一致（同一 DOI + 无类别冲突） |
| 2 | 条目 DOI+PMID 与记录全同但 **THES vs JOUR**；用 DOI / PMID 确认 | 两次均 **400 `identifier_conflict` `conflict=type_conflict` field=item_type value=JOUR entry_value=THES guidance=fix_entry_identifiers`**，计数 0/1 | 一致（type_conflict 永不确认） |
| 3 | 条目只有标题+作者+年份、记录带一个 DOI（无冲突） | `ambiguous/title_author_year_match` → 用候选 DOI 确认 **200**，1/1 | 一致（路径 ii） |
| 4 | 条目 DOI 带 `https://doi.org/` 前缀 + 大写，记录小写纯 DOI | 自动 `matched/doi_equal` | 一致（规范化生效） |
| 5 | 条目 PMID `PMID-123`，记录 `PMID-123` | 自动 `matched/pmid_equal`；人工确认 200 | 一致 |
| 6 | 一池两候选：一个弱匹配、一个 `metadata_conflict`；逐条试 | 弱匹配候选 200；metadata_conflict 候选 **400 `identifier_mismatch` guidance=identifier_not_entry_own`** | 一致（不设未验证人工断言） |
| 7 | 只标题相同、作者年份都不同（metadata_conflict） | 400 mismatch | 一致 |
| 8 | 条目年份 1999、记录无年份（兼容） | 200 | 一致（弱匹配成立） |
| 9 | 条目有 PMID、记录同标题同作者年份但带一个不同 DOI | `doi_conflict`？实测 `title_author_year_match`（记录无 PMID，`pmid_a and pmid_b` 不成立）→ 确认 **200** | 一致（无标识冲突） |
| 10 | 条目 report_id `"  KEY-Z "`，记录 AN `key-z` | 自动 `ambiguous/title_author_year_match`；用 pmid 种类提交非法值 400 `identifier_invalid` | 一致 |
| 11 | 条目无标识、弱匹配但**年份不同**（metadata_conflict） | 400 mismatch | 一致 |
| 12 | DOI 冲突（同标题不同 DOI） | 400 `identifier_conflict` `conflict=doi_conflict` field=doi value=10.9000/different entry_value=10.9000/same；同一记录的报告号 ref 也 400 同码 | 一致（`_category_conflict` 兜到 DOI） |
| 13 | 条目只有 PMID 55555555，导出 10 条无关记录（各带 DOI+PMID） | 逐条试 PMID / DOI / report_id → **全部 400 `identifier_conflict` `conflict=pmid_conflict`**，0/1 | **一致**——分子无法再从 0/1 抬高 |
| 补 A | 同 ref 两条记录（一条弱匹配、一条 type_conflict），用 ref 确认 | **200 → 1/1** | **不理想**（见 §八 应修 2） |
| 补 B | 升级前持久化的 `candidate_refs`（无 verdict） | **400 mismatch**（向后兼容断裂，见 §八 建议 2） | 分支内新建运行不受影响 |

**400 信封质量**：`params` 含 `kind/reason/conflict/field/value/entry_value/guidance`，给出冲突的标识类别与**两侧值**（如 `field=pmid, value=90000001, entry_value=55555555`），`guidance=fix_entry_identifiers` 可执行（回改基准集条目 → 新修订 → 重建运行）。**该条达标。**

反向（不被误伤）：条目无标识 + 弱匹配 → 200（路径 ii）；条目有 DOI、记录无 DOI 但标题/作者/年份一致 → 200；条目 DOI+PMID、记录同 PMID 不同 DOI → 自动 `pmid_equal`（不误判）。**合法弱匹配未被误伤。**

D 场景（条目完全无标识、用候选记录的报告号）仍成立：`title_author_year_match` 候选确认 200。

---

## 三、D3-30 备份来源校验（已实测）

| 场景 | 实测 | 评价 |
|---|---|---|
| 旧版程序回写后**改过**一条策略标题（业务行内容变化） | 判**外来**：`.foreign-*` 留底（原字节），正式名取新备份，201 | 合理（旧备份已不是当前库的历史快照），符合"备份 ⊆ 当前"的严格读法 |
| 当前库**删除**过一条策略（备份有、当前没有） | 判**外来**：`.foreign-*` 留底（含被删的 `beta`），新备份只含 `alpha`；201 | **口径上可辩护**（备份不是当前库的子集，回滚会复活已删数据）；但一次误删/旧版程序删行就会让"升级前备份"变成当前库的新快照，**原始回滚点丢失**——见 §八 建议 1 |
| 备份同源但**更早**（业务行更少，⊆ 成立） | **复用**、SHA 不变、无留底 | 合理（子集成立） |
| 备份多一张当前库没有的表 | 判外来 | 合理 |
| 备份与当前行数/内容完全一致（含 NULL 列） | 复用、无留底 | 合理 |
| 备份业务表存在但**零行**（外来空库） | **判同源复用**，`bak_sha == foreign_sha`，无 `.foreign-*`，meta 指向外来空库 | **假阴性（必须修 2）** |
| 备份只剩 **簿记表**（`search_strategy_meta` 一行、无业务表） | **判同源复用**，同上 | **假阴性（必须修 2）** |
| 投影覆盖 | `_SCHEMA` 14 张表中覆盖 12 张业务表，仅排除 `search_strategy_meta`/`search_strategy_migrations`（簿记） | 覆盖完整（`uncovered` 恰为两张簿记表；`covered_not_in_schema` 空） |
| 性能 | 5001 行策略：`_backup_rows_contained` **0.052 s** | 任务级库规模可忽略 |
| 混合 NULL/整数列的排序 | `_rows_contained` 用 `sorted()` 直接比行元组；同一行首列相同、后续列 `NULL` 与 `5` 并存时 **抛 `TypeError: '<' not supported…`** | `_backup_rows_contained` 捕获 `TypeError` → 判外来（fail-closed，不会误复用，但**会误丢同源备份**）；`search_quality_runs.counted_total` 正可空，见 §八 建议 3 |

---

## 四、D3-31 自愈（已实测）

| 标记形态 | 首写 | 备份 | meta `from` | 二次打开零 DDL |
|---|---|---|---|---|
| `''`（空串） | 201 | `.bak-vunknown` 可验证 | `unknown` | 是 |
| `'abc'`（既有用例） | 201 | `.bak-vunknown` | `unknown` | 是 |
| `'3.0'` | 201 | `.bak-vunknown` | `unknown` | 是 |
| `' 3 '`（带空白） | 201 | `.bak-v3`（先 strip 再 int） | `3` | 是 |
| `'-1'` | 201 | `.bak-v-1` | `-1` | 是 |
| `'1'*120`（合法超长整数，短目录） | 201 | `.bak-v<120 位>`（文件名 151 字符，未越界） | 长串 | 是 |
| `'1'*150 / 200 / 300`（短目录） | **503**（永久，重试仍 503） | 无 | 无 | — |
| `'1'*120`（长任务目录 +60 字符） | **503**（永久） | 无 | 无 | — |
| `'1'*4301 / 4302`（≥4301 位） | 201 | `.bak-vunknown` | `unknown` | 是 |

`from_version=unknown` 的后续处理：`schema_backup_from_version` 只是留痕键（`grep` 全仓仅 `_record_store_backup` 写、`test_irl3_capabilities_contract.py:406` 读断言），**无任何逻辑据它决策**，所以 `unknown` 不会污染下一次真升级。已验证：垃圾标记自愈后再次把 marker 改回 `'1'` 并写 → 复用 `.bak-v1` 路径正常（场景 4 同源回写）。

**新发现**：150～4300 位的**合法整数**标记会让备份名超出文件系统上限（Windows 单文件名 255、路径 260；实际阈值随任务目录绝对路径长度浮动），`_copy_verify_to_temp` 抛 `OSError [Errno 2]/[Errno 36]` → **503 且永久不可恢复**（marker 不前进、重试同错），与"条件消除后重试即成功"的 D3-24(c) 承诺冲突。见 §八「必须修 3」。

---

## 五、N1-A / N1-B 的错误转换面（已实测）

- **七类异常全部转 503 结构化**：`PermissionError(32)`、`PermissionError(5)`、`FileNotFoundError`、`IsADirectoryError`、`OSError(28 ENOSPC)`、`OSError(36 ENAMETOOLONG)`、`NotADirectoryError` → 全部 `503 storage_unavailable`，`marker` 不前进，`.tmp` 无残片。**`sqlite3.Error` 路径**：`_copy_verify_to_temp` 的 `except` 捕获后重试 3 次 → `SearchStrategyError` → 503（`d8` 语义已确认回退分支可达）。
- **`RuntimeError`（符号链接循环类）**：`Path.resolve()` 抛 `RuntimeError` **不被** `_backup_store_usable`（只捕 `sqlite3.Error/OSError/ValueError`）与 `_backup_rows_contained`（捕 `TypeError` 但不含 `RuntimeError`）捕获 → 直穿为 500。真实触发需要目录结构里有环（Python 3.12 的 `resolve()` 在环上抛 `RuntimeError`/`OSError` 视平台）；我实测该异常**确实直穿**（`_backup_store_usable → RAW RuntimeError`）。属"更极端 I/O 形态"，按前轮口径列为**建议**。
- **WAL 侧车残留（应修）**：任务库为 WAL 时（`coscreen/db.py` 对**其他**库设 WAL；策略库本身默认 `delete`，但若被外部/未来版本切到 WAL），备份后目录残留 `…bak-v1.<uuid>.tmp-shm` 与 `.tmp-wal`（`_backup_store_usable` 只读打开临时文件时 SQLite 建侧车，`tmp.unlink()` 只删主文件）。实测三种时序（已 checkpoint / 未 checkpoint / 源连接仍开）**都残留**。作者用例 `self.task_dir.glob("*.tmp")` 匹配不到 `-shm/-wal` 后缀，故全绿。
- **WAL 下字节拷贝丢行（应修/披露）**：源库 WAL 未 checkpoint 时，`shutil.copyfile` 只拷主文件，`_backup_store_usable` 对拷出的文件 `quick_check=ok`（因为它就是一份自洽但**缺最近行**的库）→ 备份丢了 `row-only-in-wal`，却仍被判"可验证"并记入 meta。实测：备份只有 `row-committed`，当前库有 2 行。这与"升级前备份必须能回滚"的实质目的有差距。
- **`.tmp` 残片**：正常代码在目录/权限/注入失败路径**均无** `.tmp`；仅 WAL 侧车例外。

---

## 六、N2-A 数值解析（已实测）

`_as_int` / `_sql_id` 边角矩阵（直接调用 + HTTP）：

| 值 | `_as_int` | `_sql_id` | HTTP（year/ordinal/terms） |
|---|---|---|---|
| `"0"` | ok(0) | ok | — |
| `"007"` | ok(7) | ok | 201 |
| `"+5"` | ok(5) | ok | 201 |
| `"-0"` | ok(0) | ok | 201 |
| `"  12  "` | ok(12) | ok | 201 |
| `"1_000"` | QualityError malformed | QualityError | 400 |
| `"０"` 全角 | QualityError | QualityError | 400 |
| `"1e3"` | QualityError | QualityError | 400 |
| `"²"` | QualityError | QualityError | 400 |
| `"١٢"` | QualityError | QualityError | 400 |
| `"9"*20` | out_of_range | QualityError | 400 |
| `"1"*4300` | out_of_range | QualityError | 400 |
| **`"1"*4301` / `"1"*5000` / `"+1"*4301`** | **RAW `ValueError`（4300 位上限）** | QualityError（有 except） | **500** |

**11 类字段是否全部换判据**：`coscreen/search_quality.py` 内已无 `.isdigit()`（唯一命中是注释行 458）；AST 扫 `int(...)` 调用 30 处，入参要么来自已校验的 `_as_int/_sql_id` 结果、要么是 SQLite 读回的行列（内部数据）。`custom_backend/search_quality_api.py` 内的 `int(...)` 均为 `payload[...]`/`body` 的 Pydantic 已类型化字段或内部 id。**无漏网的 `isdigit()` 判据。**
但 `_as_int` 的 `fullmatch` 与 `int()` 之间缺一个 `try`，`_sql_id` 有 `try/except (TypeError, ValueError)` 所以安全——**同一模块两个函数对同一输入一个 500 一个 4xx**，是本次整改的判据不一致。

HTTP 实测 500 组合（`TestClient(raise_server_exceptions=False)`）：
- 基准条目 `year` / `ordinal` = `"9"*4301` → **500**，body `{"detail":"服务暂时无法完成请求，请稍后重试。"}`
- terms `min_document_count` / `max_terms` / `n_max` = `"9"*4301` → **500**
- runs body `strategy_id` / `set_id` / `set_revision` / `snapshot_id` / `counted_total` / `export_bytes` = `"9"*4301` → **全部 500**
- terms `sources.benchmark_sets[].set_id` / `.revision` = `"9"*4301` → **500**
- 游标内 `run_id` / `revision` = `"9"*4301` → **500**（`offset` 恰被 `filters` 先拦成 409）
- 巨型 JSON 数字字面量（不走字符串分支）→ 400（框架解析层先拦）

---

## 七、16 个触发场景（全部亲跑）

| # | 场景 | 本轮实测 | 结论 |
|---|---|---|---|
| 1 | 首次升级无既有 `.bak` | 201、`.bak-v1` SHA==升级前源、meta 三键 | 通过 |
| 2 | 本进程新建库 | 201、无 `*.bak*` | 通过 |
| 3 | 既有 `.bak-v1` 可用（内容=源） | 复用、SHA 不变、零留底 | 通过 |
| 4 | 既有可用但内容≠源（旧版回写，新增行） | 复用、SHA 不变、201/201 | 通过 |
| 5 | 既有可验证但**来自另一库** | `.foreign-*` 留底（原字节）、取新备份、meta 不记外来 SHA | 通过（新口径） |
| 6 | 既有 48 字节截断 | `.corrupt-*`（内容仍 48 字节）+ 新备份 + 201 + 零 DDL | 通过 |
| 7 | 既有 0 字节 | `.corrupt-*`（0 字节）+ 新备份 + 201 | 通过 |
| 8 | 坏备份带只读属性 | 改名留底成功、201、无 `.tmp` | 通过 |
| 9 | 既有 `.bak-v1` 是**目录** | **503** 结构化、`marker` 不前进、无 `.tmp`；移除后 201 | 通过（N1-A 修复） |
| 10 | 字节拷贝不可验证 → SQLite 回退 | **201**、备份可验证、零 `.tmp`、meta 落痕 | 通过（N1-B 修复） |
| 11 | 注入 `shutil.copyfile` I/O 失败 | 503、无坏备份、无 `.tmp`、marker 不前进；撤销后 201、再写 201 | 通过 |
| 12 | 两独立子进程同时首升级（3 轮） | 每轮 `codes=[0,0]`、marker=3、恰好一份可验证备份、无 `.tmp` | 通过 |
| 13 | 只读打开 v1 | 200、`store_schema=1`、size/mtime 不变、无 `.bak` | 通过 |
| 14 | 二次可写打开 | 零 DDL、不新增备份 | 通过 |
| 15 | WAL 模式升级 | 备份 `quick_check=ok`、行数完整（已 checkpoint 时）、SHA==主文件 | 通过；**但留 `-shm/-wal/.tmp-shm/.tmp-wal` 侧车（§五 应修）** |
| 16 | 垃圾标记 `'abc'` | 201 + `.bak-vunknown` 可验证 + `from=unknown` + 自愈到 3 + 二次零 DDL | 通过（新口径） |

**15/16 完整通过；场景 15 功能正确但留侧车残片（记为应修，不推翻"通过"）。**

---

## 八、新发现清单

### 必须修

**1. N2-B · 4301+ 位 ASCII 整数字符串 → HTTP 500（新增，跨 11 类字段）**
- 位置：`coscreen/search_quality.py:478-483` — `_ASCII_INT_RE.fullmatch(text)` 通过后直接 `result = int(text)`；Python 3.12 默认 `sys.set_int_max_str_digits()=4300`，更长字符串抛 `ValueError: Exceeds the limit …`，未被 `try` 包裹 → 直穿 500。
- 复现：`POST /api/tasks/{id}/search-strategy/quality/benchmark-sets`，body `{"items":[{"doi":"10.1/x","title":"t","year":"9"*4301}]}` → **500**。同值对 `ordinal`、terms `min_document_count/max_terms/n_max`、runs 六个 body 字段、terms `sources.benchmark_sets[].set_id/.revision`、游标 `run_id/revision` **均 500**（共 11 类入口）。对照 `_sql_id` 同输入 → 4xx（有 `except ValueError`）。
- 违反：D3-25「数值入参只接受 ASCII 整数字面量，其余一律结构化 400；不得出现 500」（本任务线"绝不 500"）。
- 修法：`_as_int` 字符串分支改用 `try: result = int(text) except ValueError: raise QualityError(...)`，或在 `fullmatch` 前加长度上限（≥20 位必然 out_of_range，可先判 `len(text) > 20`）。
- 测试缺口：`test_unicode_digit_forms_are_structured_4xx` 的 `UNICODE_NUMBERS` 只有 unicode 形态；无 4301 位用例。我另做的 `probe/p_n2_int.py` 才复现。

**2. D3-30 假阴性 · 空 schema / 仅簿记表的外来备份被当作同源复用**
- 位置：`coscreen/search_strategy.py:561-565` — `if table not in b_tables: continue` 与 `if not found: continue`：备份里业务表全空（或一张业务表都没有）时，循环体一次都不比较，函数末尾 `return True`。
- 复现（`probe/p_backup_edges2.py`，模块级 + HTTP 双证）：造一个只有 `search_strategies` 表定义、零行的库，或只有 `search_strategy_meta` 一行的库，放到 `.bak-v1` 位置 → 版本标记回 1 → 写请求 **201**，`bak_sha == foreign_sha`（**未留底、未取新备份**），meta `schema_backup_path` 指向这个外来空库。
- 影响：D3-30 的唯一目的（回滚点必须是本任务的库）在这一形态下失效；用户点"回滚"会拿到空库。与场景 5（异源业务行→外来）的行为不一致。
- 修法：把"备份里所有业务表都为空"也判外来（例如要求至少一张业务表有行，或要求 `b_tables ∩ 业务表集合` 非空且其中至少一张有行）；或干脆把"备份 ⊆ 当前且至少一行业务数据"作为同源必要条件。

**3. D3-31 长度带 · 150～4300 位合法整数版本标记 → 永久 503**
- 位置：`coscreen/search_strategy.py:613-614` — `version_label = str(old_version)` 直接进备份文件名 `f"{path.name}.bak-v{version_label}"`；无长度上限。
- 复现（`probe/p_isolate.py`）：任务目录 `D:/…/t/<task>/search_strategies.sqlite3` 下把 `search_strategy_meta.schema_version` 设为 `"1"*150`（短根目录）→ 首次写 **503 `storage_unavailable`**（`schema_backup_failed: [Errno 2] No such file or directory`）；**重试仍 503**（marker 不前进、备份未生成）。阈值随任务目录绝对路径长度变化：+60 字符的长根下 `"1"*120` 就已 503。`"1"*4301` 反而成功（走 unknown 分支）。
- 影响：违反 D3-24(c)/D3-31「全程结构化错误、**可重试**」——这是**永久锁死**的写路径，且触发条件是"库被外部程序写入了一个偏长的数字版本标记"（比垃圾字符串更隐蔽）。作者用例只造 `'abc'`，未覆盖长度带。
- 修法：备份名里的版本标签加长度上限（如 `version_label if len ≤ 32 else "unknown"`），或先按"合法但不可用"归入 unknown 分支；同时 `_copy_verify_to_temp` 的 `ENAMETOOLONG` 应视为"标记不可用"而非永久 I/O 失败。

### 应修

**4. WAL 模式下备份侧车残留 + 字节拷贝丢未 checkpoint 的行**
- 位置：`_copy_verify_to_temp`（`:465-500`）的 `shutil.copyfile` 与 `tmp.unlink()`；`_backup_store_usable`（`:450-455`）只删主文件不删 `-shm/-wal`。
- 实测：源库 WAL 未 checkpoint 时，字节拷贝出的备份只有已落主文件的行（`row-only-in-wal` 丢失），`quick_check=ok` → 被判"可验证"并记入 meta；同时目录残留 `…tmp-shm`/`.tmp-wal`（三种时序均复现）。
- 修法：`_copy_verify_to_temp` 完成前 `PRAGMA wal_checkpoint(FULL)` 或统一走 `conn.backup()`（在线备份 API 天然一致）；`finally` 里把 `tmp`、`tmp-shm`、`tmp-wal` 一并 `unlink`；用例 `glob("*.tmp*")` 收紧。
- 备注：策略库当前默认 `journal_mode=delete`（`search_strategy.py` 未设 WAL），故这是"被外部/未来切到 WAL"的条件性缺陷；但 `coscreen/db.py`、`auth.py` 等多处对**其他**库设 WAL，同进程一旦共享连接配置即触发。

**5. 同 ref 多记录时逐条判定被"第一条匹配 ref 的 verdict"代表**
- 位置：`_candidate_confirmable`（`:1428-1432`）`for ref in refs: … if key not in keys: continue` → 命中第一个就 `return`。
- 实测（`probe/p_n3_edges.py` 补 A / 补 C）：同一导出 `AN` 键下有两条记录（一条 `title_author_year_match`、一条 `type_conflict` 或 `pmid_conflict`），`candidate_refs` 两条 ref 相同；用该 `AN` 确认 → **200 → 1/1**（取了第一条的 verdict）。裁定「带 type_conflict 的记录永不可确认」被这条路径绕过——同一 ref 既是"可确认"也是"冲突"。
- 修法：同一 `key` 的所有 ref 必须**全部**可确认才放行（`all(confirmable)`），任一冲突即拒；或在 `evaluate_item` 去重时按最坏 verdict 记录。

**6. `_rows_contained` 对含 NULL 的同一行区间抛 `TypeError`（fail-closed 但会误丢同源备份）**
- 位置：`coscreen/search_strategy.py:529-543` — `sorted(b_rows)`/`sorted(c_rows)` 对元组逐位比较；同一表内某行 `counted_total=None`、另一行 `=5` 时 `TypeError: '<' not supported between 'int' and 'NoneType'`。
- 实测：`search_quality_runs.counted_total` 可空（`_SCHEMA` `counted_total INTEGER`）；构造两行（一 NULL 一 5）→ `_rows_contained` 抛 `TypeError` → `_backup_rows_contained` 捕获 → **判外来**。即"同源备份被误判外来、留底 + 重取"（数据不丢，但回滚点被替换、directory 里多一份 foreign 副本）。
- 修法：排序键加 `(col is None, col)` 归一（`None` 视为小于一切），或按 `canonical_json` 逐行序列化后比较。

**7. 测试缺口（4 条，全部由我自造变异/探针证实）**
- **缺 7a**：`m1` 变异（`type_conflict` 移出 `_CONFLICT_VERDICTS`）→ `test_irl3_benchmark_runs.py` **rc=0 全绿**；语义探针显示此时跨类型同 DOI 候选可被确认（200 → 1/1）。作者用例 `test_thesis_versus_journal_same_title_is_type_conflict` 只断言自动 `ambiguous/type_conflict` + 确认适用后 0/1，**没有"用候选 DOI 确认必须 400"的断言**。
- **缺 7b**：`m4` 变异（回退分支改为"成功路径才 close"）→ capabilities 套件 **rc=0 全绿**；干净探针 `probe/p_m4_clean.py` 显示此时 `conn.backup` 抛错路径**留下 `.tmp`**（原代码 `finally: close()` + `except: unlink` 零残留）。现有 `test_byte_copy_fallback_leaves_no_handle_and_no_tmp` 只覆盖"回退成功"，不覆盖"回退内部抛错"。
- **缺 7c**：`m4b` 变异（`_copy_verify_to_temp` 的 `except BaseException` 去掉 `unlink`）→ capabilities **rc=0 全绿**；即 `.tmp` 清理分支零覆盖。
- **缺 7d**：`m7`（metadata_conflict 也当可确认）与 `m8`（路径 i 不查类别冲突）两个变异**均 rc=0 全绿** —— 说明 `metadata_conflict` 拒绝与"路径 i 的 `_category_conflict` 检查"这两条新判据**没有能变红的用例**（我用 `probe/p_n3_edges.py` 才确认当前行为正确）。`test_weak_match_without_conflicts_stays_confirmable` 只测正向。

（`m2`/`m3`/`m5`/`m6`/`m9`/`d5b`/`d8` 均变红，见 §九。）

### 建议

1. **D3-30 对"删行/改内容"判外来会丢原始回滚点**：旧版程序删掉一条策略或改动一条标题后，`.bak-v1`（真正升级前的库）被判外来并留底 `.foreign-*`，正式名换成"当前库的新快照"——用户拿到的"回滚点"其实回不到改动前。建议至少在同源校验失败时**保留原 `.bak-v1` 不动**（只追加新备份到带时间戳的名字），或在 meta 记两份（`schema_backup_path` + `schema_backup_prior_path`）。这是对 D3-30 字面口径的合理延伸，需主控确认。
2. **升级前持久化的 `candidate_refs`（无 `verdict`）向后兼容断裂**：`_candidate_confirmable` 对无 verdict 的 ref 一律 `return False, None` → 400。分支内新建运行不受影响（`evaluate_item` 一律写 verdict），但若存在 `0efa6f1` 时期创建的 run（本任务线尚未合并上线，风险低）则其人工确认会失效。建议对无 verdict 的 ref 按"无标识冲突 + 弱匹配由已存 `reason_code` 判定"恢复旧语义，或在读路径里对旧行补算 verdict。
3. **`_rows_contained` 的 `None` 排序**（见应修 6）与**`_backup_store_usable` 不捕 `RuntimeError`**（符号链接环 → 500）一并处理会更稳；后者我实测 `Path.resolve()` 抛 `RuntimeError` 时 `_backup_store_usable` **直穿**（`RuntimeError: Symlink loop`），`_backup_rows_contained` 同样直穿。
4. **`.foreign-*` / `.corrupt-*` 跨轮累积**：新旧程序交替回写每轮留一份整库副本，实测 4 轮 4 份、6 个文件（每份是完整 SQLite 库，任务库几十 MB 时线性吃盘）。建议同源校验失败时只保留最近 N 份，或超过 N 分钟清理。
5. **`guidance="fix_entry_identifiers"` 是新取值**，未见十语言词典登记（前轮 S-4 同口径，后端只产键值；前端未接入，规程禁止）。建议在交接文档登记。
6. **`_backup_rows_contained` 每次首次可写打开都全表读入内存**（5001 行 0.052 s，可接受）；若任务库涨到数十万行需换分页/哈希比对。作者报告已列为未验证项。

---

## 九、变异结果（自造 11 个 case，草稿副本上做；工作树全程干净）

| # | 变异 | 目标套件 | 结果 |
|---|---|---|---|
| d5b | `_as_int` 改回 `isdigit` + 裸 `int` | benchmark_runs | **45 failed** ✅ 由绿变红 |
| d8 | 回退分支去掉显式 `close` | capabilities | **1 failed** ✅ 由绿变红 |
| m1 | `type_conflict` 移出 `_CONFLICT_VERDICTS` | benchmark_runs | **rc=0 全绿** ❌ 缺口 7a（语义探针证明此时 1/1） |
| m2 | `_rows_contained` 改成只比行数 | capabilities | **1 failed** ✅ |
| m3 | 垃圾标记路径直接 `return`（跳过备份） | capabilities | **1 failed** ✅ |
| m4 | 回退分支改为"成功路径才 close" | capabilities | **rc=0 全绿** ❌ 缺口 7b（干净探针证明异常路径留 `.tmp`） |
| m4b | `_copy_verify_to_temp` 异常路径不 `unlink` | capabilities | **rc=0 全绿** ❌ 缺口 7c |
| m5 | D3-30 完全不校验来源（恒复用） | capabilities | **1 failed** ✅ |
| m6 | `_ASCII_INT_RE` 放松到 `\d+`（接受 unicode 数字） | benchmark_runs | **12 failed** ✅ |
| m7 | `metadata_conflict` 也当可确认 | benchmark_runs | **rc=0 全绿** ❌ 缺口 7d |
| m8 | 路径 i 不检查 `_category_conflict` | benchmark_runs | **rc=0 全绿** ❌ 缺口 7d |
| m9 | `candidate_refs` 去 verdict + 无 verdict 放行 | benchmark_runs | **4 failed** ✅ |

全绿的四条（m1/m4/m4b/m7/m8 中 m4b 与 m4 同源）恰对应 §八 应修 7 的测试缺口；**m1 与 m7/m8 说明 D3-29 新增判据有两处完全没有回归兜底**。

---

## 十、范围 / 行尾 / 禁改项 / OpenAPI / 动态 SQL

- `git diff --stat 0efa6f1..35f9190`：**恰好 4 文件**（`coscreen/search_quality.py` +139/−14、`coscreen/search_strategy.py` +150/−18、两个测试文件 +239、+186），与派单一致。
- `custom_backend/main.py`：**不在两个提交的文件清单**内；相对基线 `3083689` blob 590877→591375 字节（**+498 = 本线既有 +7 行，CRLF +7**，无整文件换行翻动）；`git ls-files --eol` 仍 `i/mixed w/mixed`。四个受审文件全部 `i/lf w/lf`（Python 字节计数亦可，未用含 `\r` 的正则经管道）。
- `def _task_visible_to`：AST 取函数体，`3083689`/`0efa6f1`/`35f9190` 三者 951 字节、SHA256 一致；本轮 diff **0 处**提及该符号。
- OpenAPI：`app.openapi()` 含 **14 条** quality 路径（与上一轮同），`test_w6_openapi_export` 15 passed；`docs/` 相对 `0efa6f1` 零改动（新增响应字段不进 schema）。
- 动态 SQL：新增 SQL 全部是常量字面量（`_BACKUP_BUSINESS_TABLES` 的 12 条 `SELECT * FROM <表>`、`_TABLES_LITERAL_SQL`），`test_scan_dynamic_sql` 25 passed，白名单文件相对 `0efa6f1` **零 diff**。

---

## 十一、我实际跑过的命令与未验证范围

### 已实测

- **回归 14 套件**（逐文件、各自全新临时目录、`-X utf8 -I -B -p no:cacheprovider`）：benchmark_runs **42P/124sub**、capabilities **25P/3sub**、lint **22P/15sub**、press **27P**、terms **23P**、w6_openapi **15P**、scan_dynamic_sql **25P**、entrypoint **8P**、team_entry **5P**、upload_security **50P**、w3_strategy **44P/16sub**、review67_readonly **5P/4sub**、r9_l1 **22P**、w4_eric **32P**。**全部绿，无 skip/xfail。**
- **探针**（`D:/rf-irl-scratch/t3/E/review/probe/`）：`p_n2_int.py`（16 值 × `_as_int`/`_sql_id` + 11 类字段 HTTP）、`p_n3_candidate.py`（16 组候选场景）、`p_n3_edges.py`（metadata_conflict / legacy refs / 同 ref 多记录）、`p_backup_edges.py`（D3-30 五边角 + D3-31 六形态 + 异常占位 + 场景 1/3）、`p_backup_edges2.py`（空 schema 外来、marker 长度带、缺失 marker 行、注入失败重试）、`p_isolate.py`（长 marker 短/长目录、unknown+注入、legacy refs、空外来、NULL 排序、交替累积）、`p_scenarios.py`（场景 7/8/11/12/15 + 7 类异常矩阵）、`p_wal.py`/`p_wal_integrity.py`（WAL 侧车与丢行）、`p_m4_clean.py`/`p_mut_semantics.py`（变异语义）。
- **变异**：`D:/rf-irl-scratch/t3/E/review/mutR.py`，11 个 case，草稿副本每次重建；工作树 `git status` 跑前跑后均空。

### 未验证 / 未覆盖

1. 真 uvicorn 多 worker（`--workers 2`）并发首升级；只做了两个独立 Python 进程 ×3 轮（跨进程锁与 SQLite 层）。
2. 接近 100 MiB 的成功解析压测；Embase/WoS/Scopus 真实列名差异（沿用前轮）。
3. 符号链接真实建库（Windows 需特权，`os.symlink` 报 `WinError 1314`，只能用 `mock` 证明 `RuntimeError` 直穿）；网络盘/整卷只读未测。
4. `guidance` 新键的十语言词典登记；前端未接入（规程禁止）。
5. 未重跑 GitNexus `analyze/impact/detect-changes`（只读副本、禁止改索引；未编辑任何符号）。
6. 空 schema 外来备份的成因（谁会产出这种库）未追查；只证明判定结果。

### 实例与端口

**未启动任何 uvicorn 实例**（全部 `fastapi.testclient.TestClient` 进程内）；未绑定 8613/1877x。

---

## 十二、结论与建议

`VERDICT: FAIL`

- **上一轮四条必须修与 D3-30/D3-31 的主路径均已实现并实测生效**：七类 FS 异常全部 503、回退分支正常路径不泄漏句柄、unicode 数字全部 4xx、候选冲突全部 400 且分子不可再抬高、外来异源备份留底取新、垃圾标记先备份再自愈；16 场景 15 条完整通过 + 场景 15 功能正确。
- **但新机制被压出三条真实的新失败路径**：① `_as_int` 4301+ 位串 → **500**（11 类字段）；② 150～4300 位合法整数版本标记 → 备份名超限 → **永久 503**；③ WAL 库的备份**丢未 checkpoint 的行**且留 `.tmp-shm/-wal` 残片。另有一条 D3-30 **假阴性**（空/仅簿记外来备份被复用）。
- **测试缺口 4 条**（m1/m4/m4b/m7/m8 变异全绿），其中 m1 与 m7/m8 说明 D3-29 的两条新判据**没有回归兜底**。
- 按本任务线"绝不 500、备份必须真能回滚、新机制必须有能变红的用例"的口径，判 **FAIL**，退回作者做最小整改：`_as_int` 包 `try/except`（或加长度上限）、备份名版本标签加长度上限、`_copy_verify_to_temp` 走 `conn.backup()` 并清 `.tmp*`、`_backup_rows_contained` 把"全空业务表"判外来且修 NULL 排序、同 key 多 ref 取 `all(confirmable)`；并补四个能变红的用例（跨类型候选拒绝、回退异常路径无 `.tmp`、metadata_conflict 拒绝、路径 i 类别冲突拒绝）。

---

## 清理

删除 `D:/rf-irl-scratch/t3/E/review/tmp/`（全部 pytest/探针临时目录，约 66 MB）与 `D:/rf-irl-scratch/t3/E/review/mut/`（base 副本 + 变异工作副本，约 30 MB），删后重建空 `tmp/`；保留 `REVIEW.md`、`NOTES.md`、`probe/`（15 个可复用探针 + 3 个 JSON 输出）、`mutR.py`、`suite-log.txt`、`mut_m5m9.log`、`mut_m6m4b.log`、`run_suites.sh`。只读副本 `D:/rf-irl-rev3e` 未改动（`git status --porcelain` 空）。D 盘余量：清理前 50 GiB → 清理后 49 GiB（复审总占用已释放，剩 225 KB 报告与探针）；远高于 5.5 GiB 停线阈值，全程未触线。


---

# Delta 复核（`35f9190..352135e`）

DELTA VERDICT: PASS-with-notes

- 受审范围：`D:/rf-irl-rev3e` detached @ `352135e`（`2ccec7f` 备份只增不改 / D3-32·33·34；`352135e` D3-35/D3-36 + 测试补齐）。`git status --porcelain` 全程空；未改副本、未提交。
- 判据以 `LEDGER.md`「2026-11-25 03:1x … T3-F」的 **D3-32 ～ D3-36** 为准（D3-32 取代 D3-30）。
- 方式：全部独立实测（TestClient 进程内；另起真实子进程做跨进程并发）。草稿区 `D:/rf-irl-scratch/t3/E/review/delta/`。

## 一、上一轮「必须修 1–3」与「应修 4–7」的关闭情况

| 上轮编号 | 关闭情况 | 证据 |
|---|---|---|
| **必须修 1（N2-B）** 4301+ 位 ASCII 串 → 500 | **关闭** | 新增 `_MAX_INT_DIGITS=18` + `_ascii_int_or_none()`（`search_quality.py:463-483`：先判位数、再 `fullmatch`、`int()` 包 `try/except ValueError`），`_as_int` 与 `_sql_id` 共用（`:500-505`、`:521-523`）。实测 4301/5000 位 × 11 类入口共 32 个组合，`count>=500 = 0`（最差 422），详见 §四。 |
| **必须修 2（D3-30 假阴性）** 空表/仅簿记备份被复用 | **关闭（随裁定改设计）** | `_backup_rows_contained` / `_rows_contained` / `_BACKUP_BUSINESS_TABLES` 整体删除（全仓 grep 零引用），不再判断「是不是同一个库」。实测：规范名位置放外来空库、仅簿记表库、无关的库、48 字节截断、0 字节、目录、只读文件 → 既有对象一律原样保留（字节不变），另写 `.bak-v<标签>-<UTC 时间戳>`，`kind=extra`、`prior_path` 指向既有文件、新备份可验证（§二）。 |
| **必须修 3（D3-31 长度带）** 150～4300 位标记 → 永久 503 | **关闭** | `_version_label()`（`search_strategy.py:504-517`）：仅 `-?[0-9]{1,6}` 进文件名，其余归 `unknown`。实测 12 种形态（`abc`/`''`/`' 3 '`/`-1`/`3.0`/`1`×120/150/4301/`123456`/`1234567`/`1`×18/`0`）全部 201，标签分别为 `unknown`/`3`/`-1`/`123456`/`0`，`.tmp` 残片 `[]`，二次打开零 DDL。文件名长度不再随标记变化。 |
| **应修 4（WAL 丢行 + 侧车）** | **关闭** | `_copy_verify_to_temp` 唯一走 `conn.backup(target)`（`:486-492`），不再字节拷贝；异常路径经 `_unlink_quiet(tmp, tmp-shm, tmp-wal)`，落名后再清一次 `target-shm/-wal`（`:601-607`）。实测：WAL 未 checkpoint 时备份含 `only-in-wal` 行（`bak_rows=[alpha, committed, only-in-wal]`），`tmp_sidecars=[]`、`bak_sidecars=[]`。 |
| **应修 5（同 ref 只取第一条 verdict）** | **关闭（D3-35）** | `_candidate_confirmable` 遍历全部命中 ref，任一 `_ref_confirmable` 不可确认即返回该冲突（`:1441-1462`）。实测见 §三。 |
| **应修 6（NULL 行排序 TypeError）** | **关闭（随删除）** | `_rows_contained` 已删除，不再有行元组排序比较。 |
| **应修 7（4 处测试缺口）** | **关闭** | 补 9 个判别用例（跨类型候选拒绝、metadata_conflict 拒绝、多 ref 单元、同 ref 冲突、备份内部错误零残片、落名 FS 错误 503 可重试、额外备份封顶 2、版本标签归一、超长数字 4xx）。**上轮 m1/m4/m4b/m7/m8 五个变异现全部变红**（§七）。 |

上轮建议项：符号链接环的 `RuntimeError` 已加进 `_backup_store_usable` 的 except（`:461-467`），实测 `Path.resolve()` 抛 `RuntimeError` 时返回 `False`（不再直穿）；`guidance="fix_entry_identifiers"` 十语言词典登记仍未见（作者称在交接文档，前端未接入）；升级前无 verdict 的 `candidate_refs` 仍不支持（作者已写明，本任务线未合并，风险低）。

## 二、D3-32「只增不改」边角（全部实测）

| 场景 | 实测 | 结论 |
|---|---|---|
| A. 规范名不存在 → canonical | 201、`.bak-v1` 出现、`kind=canonical`、`prior=""`、备份业务行完整 `[a,b]` | 正确 |
| B. 规范名已存在（同源，内容=源） | 201、规范名 SHA 不变、另写 `...bak-v1-<stamp>`、`kind=extra`、`prior=规范名`、meta 指向新备份 | 正确 |
| C. 旧版程序回写后新增行 | 201、规范名不变、新备份含 `[alpha, old]`（恰为升级前状态） | 正确（D3-32 的目标效果） |
| D. 规范名位置是外来库（异源业务行） | 201、外来文件字节不变、`kind=extra`、新备份含本库行 | 正确 |
| E. 规范名位置：48 字节截断 / 0 字节 / 目录 / 只读文件 | 四种全部 201、既有对象原样保留（截断仍 48 字节、目录仍是目录、只读文件字节不变）、`kind=extra`、新备份可验证、`.tmp` `[]` | 正确（N1-A 的 503 场景在新设计下正常成功） |
| F. 三轮回写 → 每标签封顶 2 份 | 额外备份数 `1→2→2→2`，删最旧那份，规范名始终在 | 正确 |
| G. 剪枝不碰非本程序命名文件 | 同前缀手工副本 `...bak-v1-manual-copy` 四轮后仍存在 | 正确（正则只认 `-<8位>T<6位><6位>Z`） |
| H. 同微秒碰撞·单进程 | 固定同一样本再写一轮：目标名相同 → `Path.replace` 覆盖上一份额外备份，最终只剩 1 份（无报错） | **应修**（违反「只增不改」），见 §六-2 |
| I. 同微秒碰撞·两进程 | 同 stamp → 一方 `WinError 5` → 503（可重试），文件不丢 | 建议，见 §六-3 |
| J. 两进程都走 extra（真实时间戳） | 3 轮实测 `[0,1]`、`[0,0]`、`[0,0]`；复测 12 轮 **2/12** 一方 503（同微秒 `WinError 5`）。两种情况下规范名都保留、无 `.tmp`、marker 均前进 | 建议（不丢数据、可重试） |
| K. 两进程同时首次升级（规范名不存在） | 10 轮 × 2 进程：`codes` 全 `[0,0]`、规范名 1 份、额外 0 份、无 `.tmp`、marker=3 | 正确（canonical 主路径无竞态） |
| L. 备份中途被杀（`conn.backup` 抛 `OSError(28)`） | 503 `storage_unavailable`、`.tmp*` `[]`、marker 不前进；撤销后重试 201 | 正确 |
| M. 旧库无 `prior_path`/`kind` 键 | 读回 `None`（不报错）；写后五键齐（`path/sha/from/prior/kind`） | 正确（向后兼容） |
| N. 只读打开 | 库 size/mtime 不变、无 `*.bak*`、meta 三键仍 `None` | 正确 |
| O. 回滚说明有效性 | 把 `meta.schema_backup_path` 指向的文件另存为 `rolled.sqlite3`：`marker="1"`、业务行 `[alpha,beta]`、`quick_check=ok`、不含质检表 → 按基线 `SCHEMA_VERSION=1` 语义可直接打开 | 正确 |

注：规范名备份不再与源文件逐字节相同（在线备份接口写出的页布局不同）。这是 D3-34 的必然结果，D3-32 也不再要求字节相等；我核对的是「业务行完整 + marker=1 + quick_check=ok + 旧版本程序可打开」。

## 三、D3-35 同 key 多候选（实测）

| 场景 | 实测 | 结论 |
|---|---|---|
| 同 ref：一条 `title_author_year_match` + 一条 `type_conflict` | `candidate_refs` 两条同 ref、verdicts `[title_author_year_match, type_conflict]`；用该 ref 确认 → **400 `identifier_conflict` `conflict=type_conflict` field=item_type value=THES entry_value=JOUR guidance=fix_entry_identifiers`**；计数 **0/1** | 正确（上轮的「补 A」原本 200→1/1，现为 400） |
| 同 ref：一条弱匹配 + 一条 `metadata_conflict` | verdicts `[title_author_year_match, metadata_conflict]` → **400 `identifier_mismatch`**，0/1 | 正确 |
| 同 ref：两条都弱匹配 | 200，1/1 | 正确（不误伤） |
| 同 ref：一条弱匹配 + 一条 `pmid_conflict` | 200，1/1 | 归因：RIS 解析器把带 `PMID-999` 的第二条记录的 ref 提升为 `PMID-999`，两条**实际不同 ref**，故不属 D3-35 管辖（用 `type_conflict` / `metadata_conflict` 两形态已验证判据本身） |
| 单条 `type_conflict` / `metadata_conflict` | 分别 400 `identifier_conflict` / 400 `identifier_mismatch`，0/1 | 正确（上轮 m1/m7 缺口已有用例） |
| 不同 ref 多条候选都弱匹配 | 200，1/1 | 正确 |

## 四、D3-36 位数上限（11 类入口 × 4301/5000 位，实测）

`items.year`/`items.ordinal`、`terms.min_document_count`/`max_terms`/`n_max`、`runs.strategy_id`/`set_id`/`set_revision`/`snapshot_id`/`counted_total`/`export_bytes`、`terms.sources.set_id`/`terms.sources.revision`（**这处旧 500 已一并修好**）、`expected_revision`（框架 422）、游标 `run_id`/`revision`/`offset`（409）—— 全部 ≤422，`count>=500 = 0`。对照 18 位仍 201。

边界观察：`'9223372036854775807'`（19 位、合法 int64）现被判非法（`reason=malformed`）。按 D3-36「超过 18 位直接判非法」合规，记为观察项（§六-5）。

## 五、16 个触发场景（新设计口径，全部亲跑）

| # | 场景 | 实测 | 结论 |
|---|---|---|---|
| 1 | 首次升级，无既有 `.bak` | 201、`.bak-v1`、`kind=canonical`、`prior=""`、备份业务行 `[a,b]`、marker→3 | 通过 |
| 2 | 本进程新建库 | 201、无 `*.bak*` | 通过 |
| 3 | 既有规范名可用（内容=源） | 201、规范名 SHA 不变、1 份额外备份、`kind=extra` | 通过 |
| 4 | 旧版程序回写（新增行） | 201、规范名不变、新备份含回写后的行（升级前状态） | 通过 |
| 5 | 既有规范名来自另一库 | 201、外来字节不变、`kind=extra`、`prior` 指向它、新备份是本库行 | 通过（新口径） |
| 6 | 48 字节截断 | 201、截断文件保留（48 字节）、额外备份可验证 | 通过（新口径：原样保留 + 追加，不再改名留底） |
| 7 | 0 字节 | 201、0 字节文件保留 | 通过 |
| 8 | 坏备份带只读属性 | 201、无 `.tmp`、额外备份可验证 | 通过 |
| 9 | 规范名是目录 | 201（新设计下不再 503）、目录保留、`kind=extra`、marker→3、无 `.tmp` | 通过 |
| 10 | 备份内部抛错 | 503 `storage_unavailable`、无 `.tmp*`、marker 不前进；撤销后 201、备份可验证 | 通过 |
| 11 | 注入 `shutil.copyfile` 失败 | 201（新代码不再用 `copyfile`，注入失效）、`kind=canonical` | 通过（预期） |
| 12 | 两进程同时首升级（3 轮 × 2 进程） | 每轮 `codes=[0,0]`、规范名 1 份、额外 0 份、无 `.tmp`、marker=3 | 通过 |
| 13 | 只读打开 v1 | 200、`store_schema=1`、size/mtime 不变、无 `.bak` | 通过 |
| 14 | 二次可写打开 | 零 DDL、不新增备份 | 通过 |
| 15 | WAL（未 checkpoint） | 201、备份含 `only-in-wal`、`tmp_sidecars=[]`、`bak_sidecars=[]` | 通过（应修 4 关闭） |
| 16 | 垃圾标记 10 形态 | 全部 201、标签归一正确（`unknown`/`3`/`-1`/`123456`/`0`）、备份可验证、二次零 DDL、无 `.tmp` | 通过（D3-31/33 关闭） |

**16/16 通过。**

## 六、新发现（本轮 delta）

### 应修

**1. 剪枝在「时钟回拨 / 既有额外备份时间戳更新」时删掉刚落地那份，`meta.schema_backup_path` 悬空**
- 位置：`coscreen/search_strategy.py:533-551` `_prune_extra_backups` —— 把 `landed` 与 glob 结果一起按文件名字典序排序后 `for stale in extras[:-_EXTRA_BACKUP_KEEP]`，缺「永不删 landed」的保护。
- 复现（`delta/d4_prune.py` B）：目录已有 `...bak-v1-20261124T200000000000Z`、`...T210000000000Z` → 标记回 1 → 以 `20261124T190000000000Z` 落地 → `extras=[T2000…,T2100…]`，`meta.path=T1900…` 但文件不存在（`meta_path_exists=false`）。用户按 `schema_backup_path` 回滚会找不到文件。
- 可达性：机器时钟曾快于当前（NTP 校正、虚拟机快照回滚、跨机拷贝任务目录）时真实发生；作者用例只用单调递增时间，覆盖不到。
- 修法：剪枝显式排除 `landed`（先 `extras = [x for x in extras if x != landed]` 再取 `[-(KEEP-1):]`），或把 `landed` 恒算作最新一份。

**2. 同微秒碰撞时单进程覆盖上一份额外备份（违反「只增不改」）**
- 位置：`_backup_store_before_upgrade` 的 `target = path.with_name(f"{path.name}.bak-v{version_label}-{_utc_stamp()}")`（`:585-597`）无「目标已存在则换名」分支；`tmp.replace(target)` 在 Windows 上覆盖同名目标。
- 复现（`delta/d1_backup.py` 3）：`mock` 固定 `_utc_stamp` 为同一值，两轮 extra → 最终只有 1 份额外备份，`second_attempt="ok"` 无任何报错。
- 修法：落地前若 `target.exists()` 则加后缀（`-1`/`-2` 或重新取 stamp）；两进程同 stamp 也顺带解决（见 3）。

### 建议

3. **两进程同走 extra 时同微秒碰撞的一方 503**（`WinError 5`），实测 2/12。不丢数据、可重试、marker 正常，但会让一个正常并发写失败；与应修 2 同一处修法可消除。
4. **`prior_path` 只记既有规范名，不记既有额外备份**：连续多轮 extra 时中间各轮的额外备份无 meta 指针（只能靠文件名发现）。D3-32 字面如此，但回滚指引只说「用 `schema_backup_path`」时用户不知还有哪些候选。建议交接文档补一句「同目录 `.bak-v<标签>-<时间戳>` 均为历史升级前快照」。
5. **19 位合法 int64 字符串被判非法**（§四）；按 D3-36 字面合规，仅记录。
6. **`_prune_extra_backups` 用 `glob(prefix + "*")`**：`path.name` 含 `[`/`*` 时 glob 语义会漂移（当前固定文件名无实际风险）。建议 `iterdir()` + `startswith`。

## 七、变异（自造 10 个，草稿副本；工作树全程干净）

| # | 变异 | 目标套件 | 结果 |
|---|---|---|---|
| m1 | `type_conflict` 移出 `_CONFLICT_VERDICTS` | benchmark_runs | **3 failed** ✅（上轮全绿） |
| m4 | 备份连接去掉 `try/finally` 关闭 | capabilities | **1 failed** ✅（上轮全绿） |
| m4b | 异常路径不清理 `.tmp*` | capabilities | **1 failed** ✅（上轮全绿） |
| m7 | `metadata_conflict` 也当可确认 | benchmark_runs | **1 failed** ✅（上轮全绿） |
| m8 | 路径 i 不查 `_category_conflict` | benchmark_runs | **1 failed** ✅（上轮全绿） |
| n1 | 「只增不改」退回恒写规范名（覆盖） | capabilities | **5 failed** ✅ |
| n2 | 剪枝不认本程序命名（同前缀任意文件当候选） | capabilities | **rc=0 全绿** ❌ 测试缺口；独立探针证明此时会删掉 `...bak-v1-20260101` 这类非本程序命名文件（`...bak-v1-manual-copy`、`...bak-v1-zzz` 因不含完整时间戳仍存活） |
| n3 | 同 key 只取第一条 verdict | benchmark_runs | **2 failed** ✅ |
| n4 | 位数上限失效（仅留 `try/except`） | benchmark_runs | **rc=0 全绿** —— 非缺口：`try/except ValueError` 独立挡住 4301 位（双层防御），删任一层都不 500；`_ascii_int_or_none('9'*4301)` 仍返回 `None` |
| n5 | 版本标签不归一（原样进文件名） | capabilities | **2 failed** ✅ |

缺口 **n2** 建议补一条用例：在任务目录放 `...bak-v1-manual-copy`、`...bak-v1-20260101` 等非本程序命名文件，跑三轮升级后断言它们仍在。

## 八、范围 / 行尾 / 禁改项 / API

- `git diff --stat 35f9190..352135e`：**5 文件** +635/−279（`coscreen/search_quality.py`、`coscreen/search_strategy.py`、`custom_backend/search_quality_api.py` 5+/4−、两个测试文件）。`custom_backend/main.py` 不在 diff 内；相对基线 `3083689` 仍 +498 字节 / CRLF +7（既有 +7 行，无换行翻动）。
- 行尾：5 个受审文件全 `i/lf w/lf`；`main.py` 仍 `i/mixed w/mixed`（`git ls-files --eol`）。
- `def _task_visible_to`：`3083689`/`35f9190`/`352135e` 三版本函数体均 951 字节、SHA256 `f00dae1f84657735…`；本轮 diff 中 0 处提及。
- API 改动面：仅 `search_quality_api.py:554-563`（把 `sources.benchmark_sets.revision` 的 `_as_int` 挪进 `try`），无路由/模型/schema 变化。
- OpenAPI：14 条 quality 路径 / 19 个操作（与上一轮同）；`docs/` 与动态 SQL 白名单相对 `35f9190` 零 diff。
- 14 个回归套件全绿：benchmark_runs **47P/139sub**、capabilities **28P/5sub**、lint **22P/15sub**、press **27P**、terms **23P**、w6 **15P**、scan **25P**、entrypoint **8P**、team_entry **5P**、upload_security **50P**、w3_strategy **44P/16sub**、review67_readonly **5P/4sub**、r9_l1 **22P**、w4_eric **32P**。
- 备份耗时：14 MB / 5 万行策略库 `ensure_library`（在线备份 + 校验 + SHA）**0.83 s**，备份 14 MB，未见异常。

## 九、未验证范围（delta）

1. 真 uvicorn 多 worker（`--workers 2`）+ 请求中间件下的并发升级；只做了两个独立 Python 进程。
2. 真实时钟回拨 / 跨机拷贝任务目录的端到端复现（用 `mock _utc_stamp` 注入证明机制，未改系统时钟）。
3. 网络盘 / 整卷只读 / 符号链接环的真实文件系统（`os.symlink` 本机需特权，`WinError 1314`；只做了 `mock resolve` 与目录/只读/截断占位）。
4. 数十万行大库的备份与剪枝耗时（只到 5 万行 / 14 MB）。
5. `guidance="fix_entry_identifiers"` 与 `schema_backup_prior_path` / `schema_backup_kind` 的十语言词典与前端展示（前端只读，规程禁止）。
6. `_prune_extra_backups` 在 >2 进程极端并发下的行为。

## 十、结论

`DELTA VERDICT: PASS-with-notes`

- 上一轮**必须修 1–3 与应修 4–7 全部关闭**（D3-32 改设计顺带消除应修 6）；上轮五个全绿变异（m1/m4/m4b/m7/m8）现全部变红；另自造 5 个新变异中 4 个变红、n4 属双层防御的正常现象。
- **16/16 触发场景通过**（新设计口径；9/11/16 为裁定收紧后的新行为）。
- 新发现**两条应修**（剪枝可能删掉刚落地备份致 meta 悬空；同微秒碰撞单进程覆盖既有额外备份），均在 `_prune_extra_backups` / 落地命名一处；一条测试缺口（剪枝命名保护，n2）。
- 建议主控：本 delta 可收口为 **PASS-with-notes**；两条应修与 n2 缺口同一处代码，并入下一次备份机制 delta 整改即可，不阻断合并。

## 清理

删除 `D:/rf-irl-scratch/t3/E/review/delta/` 下的 `mtmp/`、`mutbase/`、`mutwork_*/`、探针临时任务目录（`d_*`/`d2_*`/`d3_*`/`p2_*`/`cc_*`/`cd_*`/`ca_*`/`ce_*`/`mk_*`/`rl_*`/`rb_*`/`sym_*`/`big_*`/`n2_*`）与一次性输出；保留 `delta/d1_backup.py`、`d4_prune.py`、`mutF.py`、`run_n.py`、`d1.json`、`d4.json`、`suite-log.txt`、`mutB.log`、`mutC.log`、`mut-results.json`、`mutN1.json`。**如实说明**：`d2_semantics.py` 与 `d3_same_ref.py` 被我的一次通配清理（`rm -rf ... d2_* d3_*`，本意是删临时任务目录）误删，两个探针不可复用；其结论已完整写入本报告 §三/§四/§五（D3-35 同 ref 判据、D3-36 的 32 组合矩阵、16 场景表），不影响证据链。只读副本 `D:/rf-irl-rev3e` 未改动（`git status --porcelain` 空）。D 盘余量 44 GiB（本轮占用 < 200 MB 已释放；余量随主控并行任务波动）；远高于 5.5 GiB 停线阈值，全程未触线。


---

# Delta 复核 2（`352135e..d7917d2`）

DELTA-2 VERDICT: PASS-with-notes

- 受审：`D:/rf-irl-rev3e` detached @ `d7917d2`（单提交，`coscreen/search_strategy.py` +108/−23、`build/tests/test_irl3_capabilities_contract.py` +246/−0）。`git status --porcelain` 全程空；副本内零写入，所有探针/变异都在草稿区 `D:/rf-irl-scratch/t3/E/review/delta2/`。
- 判据：`LEDGER.md` 的 **D3-37**（落地永不覆盖、剪枝永不删刚落地、返回前校验 meta 不悬空）与 **D3-38**（补剪枝命名用例），任务书 `t3/G/BRIEF.md` 1.1–1.4。
- 方式：全部独立实测（TestClient 进程内 + 真实子进程；`mock` 只用于注入文件系统故障）。

## 一、四项整改关闭情况

| 任务书项 | 关闭情况 | 证据 |
|---|---|---|
| **1.1 落地不得覆盖** | **关闭** | 新增 `_land_extra_backup`（`search_strategy.py:566-620`）：候选名 = 首轮时间戳 → 重取 `_utc_stamp()` → `-1`…`-64` 序号；每个候选先 `os.link`（目标已存在即 `FileExistsError`，原子、内核级），非 `FileExistsError` 的 `OSError` 才退回 `O_CREAT\|O_EXCL` 独占创建 + 复制。实测：单进程同微秒两轮 → 两份都在（`…Z` 与 `…Z-1`），每轮 meta 指向自己刚写的那份；**24 轮（12 固定同微秒 + 12 真实时间戳）× 2 进程并发全部 `[0,0]` 成功**，每轮两份额外备份、`meta.schema_backup_path` 全部存在且 `quick_check=ok`、零 `.tmp*`、规范名一次未丢。 |
| **1.2 剪枝永不删刚落地 + meta 校验** | **关闭（主路径）** | `_prune_extra_backups` 显式 `item.name == landed.name: continue`（`:551-556`），保留口径为「刚落地 + 其余最新 KEEP-1」。实测时钟回拨三连轮（T1900/T1800/T1700 依次落地，既有 T2000/T2100）：**每轮 `landed_exists=True`、`meta_is_landed=True`、`meta_sha_match=True`、额外备份恒 2 份**。返回前校验（`:716-728`）：注入「剪枝后删掉落地文件」→ **503 `storage_unavailable`、marker 仍 `1`、零 `.tmp*`**；撤销后重试 201、marker→3、meta 存在。 |
| **1.3 剪枝命名用例（n2 缺口）** | **关闭** | 新增 `test_foreign_named_same_prefix_files_survive_three_rounds`（`:246` 段）：`-manual-copy`/`-20260101`/`-zzz` 三轮后仍在且字节不变。我的变异 `g3`（去掉正则过滤）→ 该用例 **1 failed**。 |
| **1.4 glob → iterdir** | **关闭** | `:551` 改 `path.parent.iterdir()` + `startswith(prefix)`；库名含 `[`/`*` 不再漂移。 |

## 二、新机制边角（逐条实测）

### 2.1 后缀正则扩成可选 `-<序号>` 后的外来命名

| 文件名（`search_strategies.sqlite3.` 前缀省略） | 被正则认领？ | 三轮升级后仍在？ |
|---|---|---|
| `bak-v1-manual-copy` | 否 | 是（字节不变） |
| `bak-v1-20260101` | 否 | 是 |
| `bak-v1-zzz` | 否 | 是 |
| `bak-v1-20261124T120000123456Z-manual` | 否 | 是 |
| `bak-v1-20261124T120000123456Z-1-copy` | 否 | 是 |
| `bak-v1-20261124T120000123456Z-1234567`（序号 >6 位） | 否 | 是 |
| `bak-v1-20261124T120000123456Z`（基准形态） | 是 | 参与封顶 |
| `bak-v1-20261124T120000123456Z-1`（合法序号） | 是 | 参与封顶 |

**结论**：6 种外来命名全部不被认领、三轮后字节不变；只有真正的本程序命名（含 1–6 位序号）参与剪枝。

### 2.2 硬链接落地与退回路径

| 检查 | 实测 |
|---|---|
| 同卷跨目录 `os.link` | 成功；`tmp` 保留（由 `finally` 清理），目标可验证 |
| 跨卷（tmp 在 C:、目标在 D:）→ `EXDEV` | 自动退回 `O_EXCL` 复制，返回的目标可用、`quick_check=ok` |
| `os.link` 恒抛 `OSError(1)`（模拟 FAT32/SMB） | 退回路径成功，201、`meta_path` 存在且可验证、零 `.tmp` |
| 退回路径复制中途抛 `OSError(28)` | **503 `storage_unavailable`**、`files_after` 只剩库文件与规范名、**零半截文件、零 `.tmp`**、marker 仍 `1`（`_unlink_quiet(candidate)` 只删自建占位） |
| `os.link` 成功后目标被外部立即删除 | 503 `storage_unavailable`、零残片、marker 不前进（返回前校验兜住） |

**结论**：退回路径确实「不覆盖」，且复制失败不留半截文件——因此不存在「半截文件导致下一轮换名、垃圾累积」的路径。

### 2.3 名字耗尽 / 目录占位 / 候选被占

| 场景 | 实测 |
|---|---|
| 65 个候选名全被占（基准 + `-1`…`-64`） | **503 `storage_unavailable`**（`schema_backup_failed`）、marker 仍 `1`、零 `.tmp*`、65 个占位文件**字节全部完好**（`occupied_all_intact=true`） |
| 首候选名是**目录** | 201、目录原样保留、落到 `…Z-1`、meta 指向它且存在、零 `.tmp` |
| 首候选名被另一进程刚落地的合法备份占 | 201、既有文件 SHA 不变、落到 `-1`、meta 指向 `-1` |
| 同微秒既有 `-1`/`-2`/`-3` 三个 | 201，落到基准名（空位），剪枝后保留基准名 + `-3`，`extra_count=2` |

### 2.4 时钟回拨 + 既有 2 份额外备份

| 轮次 | landed 存在 | meta 指向 landed | meta.sha 与文件一致 | 额外备份 | 总数 |
|---|---|---|---|---|---|
| T1900 | 是 | 是 | 是 | {T1900, T2100} | 2 |
| T1800 | 是 | 是 | 是 | {T1800, T2100} | 2 |
| T1700 | 是 | 是 | 是 | {T1700, T2100} | 2 |

连续三轮回拨**每轮都保住刚落地那份、总量恒为 2**，被删的始终是次旧那份（T2000 → 之后各轮的次旧）。

> 说明：实测里 `all_usable=false` 是因为我预先写入的 T2000/T2100 是 7 字节假文件（`b"older-extra"`），不是真实 SQLite；落地那份本身 `quick_check=ok`、SHA 与 meta 一致。作者用例用同样的假文件，判定口径一致。

### 2.5 两进程并发（≥12 轮）

| 组 | 轮数 | 每轮成功进程数 | 每轮额外备份数 | meta 全存在 | 全部可验证 | `.tmp*` | 规范名丢失 |
|---|---|---|---|---|---|---|---|
| 固定同微秒 | 12 | 全部 2/2 | 全部 2 | 是 | 是 | 无 | 无 |
| 真实时间戳 | 12 | 全部 2/2 | 全部 2 | 是 | 是 | 无 | 无 |

对照上一轮（2/12 一方 503）：**24/24 全部成功**，同微秒时一方自然落到 `-1`。

### 2.6 返回前校验（meta 悬空）

用 `mock` 包住 `_prune_extra_backups`，在剪枝动作后删掉落地的文件 → 503 `storage_unavailable`（`schema_backup_failed: backup_gone`）、marker 仍 `1`、`.tmp` 为空、目录只剩库与规范名；撤销注入后同请求 201、marker→3、`meta.schema_backup_path` 存在。

**测试缺口**：`backup_gone` 这条新分支**没有任何仓库用例**（`grep backup_gone build/tests/` 零命中）；我的 `g3/g4` 变异也都打不到它。见 §四「应修 1」。

### 2.7 用例拆两段是否有断言缺口

`test_two_processes_same_stamp_both_succeed` 的并发段确实断言了：`codes == [0,0]`、`len(new_names) == 2`、每个新名字 `_backup_store_usable`、`meta_final["path"] ∈ new_names`、meta 文件存在。**唯一未断言的是「两份都 `quick_check=ok`」**——它只对 `new_names` 调 `_backup_store_usable`（内部就含 `quick_check`），所以实质等价。**拆法没有留下真实断言缺口。**（串行段钉 per-process meta、并发段钉都成功，划分合理。）

## 三、sixteen 场景（备份机制）复跑

沿用上一轮 delta 的 16 个场景，本轮全部重跑（新代码）：

| # | 场景 | 本轮 | 结论 |
|---|---|---|---|
| 1 | 首次升级无既有 `.bak` | 201、`.bak-v1`、`kind=canonical`、`prior=""` | 通过 |
| 2 | 本进程新建库 | 201、无 `*.bak*` | 通过 |
| 3 | 既有规范名可用（内容=源） | 201、规范名不变、1 份 extra | 通过 |
| 4 | 旧版回写（新增行） | 201、规范名不变、新备份含回写后行 | 通过 |
| 5 | 既有规范名来自另一库 | 201、外来字节不变、`kind=extra` | 通过 |
| 6 | 48 字节截断 | 201、截断文件保留、extra 可验证 | 通过 |
| 7 | 0 字节 | 201、0 字节保留 | 通过 |
| 8 | 坏备份带只读属性 | 201、零 `.tmp` | 通过 |
| 9 | 规范名是目录 | 201（不再 503）、目录保留、`kind=extra` | 通过 |
| 10 | 备份内部抛错 | 503、零残片、marker 不前进；撤销后 201 | 通过 |
| 11 | 注入 `shutil.copyfile` 失败 | 201（不再用 copyfile） | 通过 |
| 12 | 两进程同时首升级 | 10 轮 × 2 全部成功、规范名 1 份、零 `.tmp` | 通过 |
| 13 | 只读打开 v1 | 200、`store_schema=1`、size/mtime 不变、无 `.bak` | 通过 |
| 14 | 二次可写打开 | 零 DDL、不新增备份 | 通过 |
| 15 | WAL（未 checkpoint） | 201、备份含 `only-in-wal`、零侧车 | 通过 |
| 16 | 垃圾标记 12 形态 | 全部 201、标签归一（`unknown`/`3`/`-1`/`123456`/`0`）、二次零 DDL | 通过 |

**16/16 通过。**

## 四、新发现（本轮）

### 应修

**1. `backup_gone` 分支零测试覆盖（D3-37 验收点没有回归兜底）**
- 位置：`coscreen/search_strategy.py:716-728`。这是本轮新增的「绝不带悬空 meta 返回 201」保证。
- 事实：`grep -rn backup_gone build/tests/` **零命中**；作者用例里没有任何一条能让 meta 在返回前悬空。
- 我用 `mock` 包住 `_prune_extra_backups`（剪枝后删掉落地文件）才验证到 503 + marker 不前进 + 零残片。**若把这段校验整段删掉，仓库套件仍全绿**（我的 g3/g4 变异均未触到它；`backup_gone` 不在任何断言里）。
- 建议补一条用例：`mock` 剪枝（或 `_record_store_backup` 后 unlink 落地文件）→ 断言 503 `storage_unavailable`、marker 未前进、零 `.tmp*`、撤销后重试 201。

**2. 同微秒 `-<序号>` 的剪枝按字典序而非数值序，`-10` 会排在 `-2` 之前**
- 位置：`_prune_extra_backups` 的 `extras.sort(key=lambda item: item.name)`（`:558`）。序号从 1 到 64，字典序下 `-10 < -2 < -9`，与「时间戳越新越靠后」的假设不成立（同一微秒内所有候选共享同一时间戳前缀）。
- 实测（8 份同微秒 `-1`…`-8` 后落地）：剪枝保留 `landed(-9 之类的最大数值)` + 字典序最大的那一个，**恰好正确**；但构造 9 份占位（基准 + `-1`…`-9`，落地落到 `-10`）时，字典序最大值是 `-9`，保留 `{-10, -9}` —— 本次仍正确。
- 真正的问题：若占位到 `-99` 边界（序号上限 64，构造不出），或时间戳跨秒时 `Z` 与 `Z-1` 混排，字典序与数值序会不一致，**可能删掉「次新」而保留「次旧」**。`_EXTRA_BACKUP_KEEP=2` 下影响面是「保留哪一份历史额外备份」，**不涉及刚落地那份（有显式保护）**，也不会让 meta 悬空。属**配额选择不精确**而非正确性错误。
- 修法：排序键改为 `(时间戳部分, 序号 or 0)` 的元组；或直接按 `st_mtime` 排序。

### 建议

3. **序号上限 64 的耗尽语义**：65 个名字全占 → 503（可重试）。这是病理性场景（需 65 份同秒备份），但 503 的 `params` 是空对象，前端无法区分「名字耗尽」与「磁盘满」。建议 `SearchStrategyError` 带 `reason`。
4. **`-<序号>` 尾巴放宽到 6 位后，外来文件「巧合撞形」概率上升**：任何 `…bak-v1-<8T6><6>Z-123` 形态都会被剪枝认领并可能被删。作者用例只覆盖了 `-manual-copy`/`-1-copy` 这类含非数字尾巴的形态；纯数字尾巴的「非本程序文件」（例如用户手工 `cp ... ...bak-v1-20261124T120000123456Z-7`）会被当本程序命名。风险很低（命名空间是本程序专用），但可在交接文档说明。
5. **`_land_extra_backup` 的 `os.link` 成功后 `tmp` 仍与目标同 inode**，`finally` 里 `_unlink_quiet(tmp)` 只解除临时名——已确认目标内容不受影响（硬链接语义）。无问题，仅记录实现细节供后续维护者。

## 五、变异（自造 5 个，草稿副本；工作树全程干净）

| # | 变异 | 目标套件 | 结果 |
|---|---|---|---|
| g1 | 额外备份退回 `tmp.replace`（覆盖语义，去掉独占创建） | capabilities | **2 failed** ✅（`test_same_microsecond_second_round_keeps_both_extras`、`test_two_processes_same_stamp_both_succeed`） |
| g2 | 剪枝不排除刚落地那份 | capabilities | **4 failed** ✅ |
| g3 | 剪枝不认命名（同前缀任意文件当候选） | capabilities | **1 failed** ✅（`test_foreign_named_same_prefix_files_survive_three_rounds`，即 D3-38 缺口已补） |
| g4 | 后缀正则放宽成 `.*\.bak-v.*` | capabilities | **3 failed** ✅ |
| g5 | 落地只用首个候选（撞名即 503，不换名） | capabilities | **2 failed** ✅ |

5/5 全部变红。**唯一无覆盖的新分支是 `backup_gone`**（见 §四 应修 1）。

## 六、范围 / 行尾 / 禁改项 / 偏离

- 改动：2 文件（`coscreen/search_strategy.py` +108/−23、`build/tests/test_irl3_capabilities_contract.py` +246/−0），与任务书预期一致。
- `custom_backend/`、`docs/`、`custom_frontend/` 相对 `352135e` **零 diff**（`git diff --stat` 空）。
- `custom_backend/main.py` 不在提交清单；相对基线 `3083689` 仍 +498 字节 / CRLF +7（既有 +7 行，无翻动）。
- `def _task_visible_to`：`3083689`/`352135e`/`d7917d2` 三版本函数体均 951 字节、SHA256 `f00dae1f84657735…`；本轮 diff 0 处提及。
- 行尾：两文件 `git ls-files --eol` 均 `i/lf w/lf`；字节计数 CRLF=0。
- **偏离核对**：① `import os` 入模块头 —— 必要（`os.link`/`os.open`/`O_BINARY`），属最小侵入；② 正则扩可选 `-<序号>` 尾巴 —— 与「换名加序号」机制一致，且实测 6 种外来命名均不被认领，**未越界**；③ 用例拆「串行钉 per-process meta + 并发钉都成功」—— 断言实质完整（见 §2.7），**未留缺口**。三项偏离均可接受。
- 回归套件（10 个，本次亲跑）：capabilities **32P/5sub**、benchmark_runs **47P/139sub**、lint **22P/15sub**、press **27P**、terms **23P**、w6 **15P**、scan **25P**、entrypoint **8P**、team_entry **5P**、upload_security **50P** —— 全绿，无 skip/xfail。
- 磁盘：D 盘本轮起 41 GiB → 收尾 38 GiB（探针与变异副本已清），远高于 5.5 GiB 停线。

## 七、未验证范围（delta 2）

1. FAT32 / SMB / NFS 真实文件系统上的 `os.link` 失败与 `O_EXCL` 行为（只用 `mock` 注入 `OSError` 与跨卷 `EXDEV` 真实失败各一次）。
2. 真 uvicorn 多 worker + 请求中间件下的并发落名；只做了两个独立 Python 进程。
3. 序号 `-10` 以上（需 9 份以上同秒占位）的剪枝选择精度——我构造了两例（`-9`、`-10`）观察，结论见 §四 应修 2；未做 64 份全序穷举。
4. 跨机拷贝任务目录后「时间戳完全打乱」的乱序组合（只测了单调回拨）。
5. `backup_gone` 的 HTTP 层真实触发（我用 `mock` 制造悬空；未找到自然路径）。

## 八、结论

`DELTA-2 VERDICT: PASS-with-notes`

- D3-37 的三条（落地不覆盖 / 剪枝保护刚落地 / 返回前校验 meta）与 D3-38（命名用例）**全部实测通过**；两进程并发从上轮 2/12 失败变为 **24/24 全成功**，时钟回拨连写三轮每轮保住刚落地那份、总量恒 2。
- 5 个自造变异全部变红，同类行为有回归兜底。
- 两条应修：① `backup_gone` 分支零测试覆盖（新保证没有回归用例，删掉仍全绿）；② 同微秒序号按字典序剪枝（`-10` 与 `-2` 排序错位），仅影响「保留哪一份历史额外备份」，不悬空 meta、不丢刚落地那份。建议主控把这两条并入下一次备份机制的微收尾，不阻断合并。

## 清理

显式删除：`delta2/mtmp`、`delta2/mutbase`、`delta2/p1_xkb96w8g`、`delta2/p2_rlvcq7m6`、`delta2/p3_d34diupx`、`delta2/hg_wsl9oq5n`、`delta2/vf_77t433yp`、`delta2/mutwork91a6fa59`（未用通配符）。保留 `delta2/p1_landing.py`、`p2_prune.py`、`p3_concurrent.py`、`mutG.py`、`run_suites.sh`、`p1.out`、`p2.out`、`p3.out`、`mut.log`、`suite-log.txt`、`mut-results.json`。只读副本 `D:/rf-irl-rev3e` 零写入（`git status --porcelain` 空）。D 盘 44 GiB 起 → 38 GiB 收尾（含主控并行占用），远高于 5.5 GiB 停线。


---

# Delta 复核 3（`d7917d2..26ddcca`）

DELTA-3 VERDICT: PASS-with-notes

- 受审：`D:/rf-irl-rev3e` detached @ `26ddcca`（单提交）。`git status --porcelain` 全程空；副本零写入，探针与变异全在草稿区 `D:/rf-irl-scratch/t3/H/review/`。
- 判据：`t3/H/BRIEF.md` §1.1–1.2 与「Delta 复核 2」§四的两条应修。
- 改动面：`coscreen/search_strategy.py` +23/−4（新增 `_extra_backup_order_key`、剪枝排序键改用它）、`build/tests/test_irl3_capabilities_contract.py` +271（5 新用例 + 1 处扩展）、`custom_backend/main.py` 1 行注释。

## 一、两条应修的关闭情况

| 上轮应修 | 关闭情况 | 证据 |
|---|---|---|
| **应修 1（`backup_gone` 零覆盖）** | **关闭，且用例有判别力** | 新用例 `test_backup_gone_returns_503_when_landed_backup_vanishes`（`capabilities:1032` 段）用 `mock` 包剪枝、剪枝执行后 `os.unlink(landed)`，断言 503 `storage_unavailable` + `message_key` + marker 未前进 + 零 `.tmp*` + 撤销后重试 201 且 meta 文件存在。**我独立复现**（不经用例）：`_prune_extra_backups` 注入后删落地文件 → `SearchStrategyError:storage_unavailable`、marker 仍 `1`、`.tmp` 空、目录只剩库与规范名、重试后 marker→3。**我的变异 h2**（`backup_gone` 分支改成 `pass` 只记日志不抛）→ 该用例 **1 failed**。主控 c1（去掉校验）→ 同用例 failed。 |
| **应修 2（序号字典序）** | **关闭，且用例有判别力** | 新增 `_extra_backup_order_key(name) -> (stamp, seq)`（`search_strategy.py:535-546`），剪枝改用 `key=lambda item: _extra_backup_order_key(item.name)`（`:569`）。新用例 `test_prune_orders_sequence_suffixes_numerically`（`capabilities:958` 段）预放 `Z`/`-1`/`-2`/`-10`、让 `-3` 落地，断言 `-2` 被删、`-10` 保留、保留集 `{landed(-3), -10}`。**判别力核对**：同集合按字典序排时 `-10` 排在第 3 位被删，按数值排则在最后被保留——两种口径结论相反，用例确实钉住了。**我的变异**：主控 c6（排序键回纯文件名）→ 该用例 **1 failed**。 |

## 二、排序辅助 `_extra_backup_order_key` 的边角（全部实测/单元断言）

| 边角 | 结果 |
|---|---|
| **库名含大写 Z**（`Zotero-strategies.sqlite3`） | `rpartition("Z")` 取的是**时间戳末尾**那个 Z：`('Zotero-strategies.sqlite3.bak-v1-20261124T120000123456', 0/1/10)`；时间戳段以 `123456` 结尾（`stamp_prefix_ok` 全真），库名里的 Z 未被误当分隔符。排序 `base < -1 < -10` 正确。 |
| 更极端：库名全 Z（`ZZZ.sqlite3`）+ `unknown` 标签 + `-2` | `('ZZZ.sqlite3.bak-vunknown-20261124T120000123456', 2)` —— 仍正确切到最后一个 Z。 |
| **版本标签为负数**（`.bak-v-1-…`） | `('x.bak-v-1-20261124T120000123456', 0)` / `-3`；正则接受；排序 `无尾巴(0) < -3` 正确。 |
| **`unknown` 标签** | 同上（`0` / `-4`），正则接受，排序正确。 |
| **序号 1 位与 6 位混排** | `-2 < -10 < -11 < -99 < -100 < -999999` 全部成立；`base`(0) 最前。6 位上限 `-999999` 可解析。 |
| **无尾巴 vs 有尾巴同时间戳** | 无尾巴 = 0，排在 `-1`/`-2` 之前（`base_first=true`）。 |
| **跨秒**：旧秒 `-999999` vs 新秒无尾巴 | 旧秒仍排在前面（`old_seq_lt_new_base=true`）——时间戳主键优先于序号，正确。 |
| 异常输入（调用方已过滤） | `不含 Z` / `Z-abc` / `Z-` 抛 `ValueError`；空串返回 `("",0)`。**这三种正则本来就不接受**（`F_regex_accepts_abnormal` 全 false），所以不会被剪枝调用到——无风险，记录行为。 |
| 同值碰撞：`-1` 与 `-01` | 两者键都是 `(stamp, 1)`（`-01` 正则也接受）。字典序下 `-01 < -1`，数值序下相等 → 稳定排序按目录顺序决定谁先被删。**不影响刚落地那份（有显式保护）**，只影响两份历史额外备份间的取舍；属可接受的边界，记录。 |

## 三、新用例的判别力逐条核对

| 用例 | 对应变异 | 我亲测 |
|---|---|---|
| `test_prune_orders_sequence_suffixes_numerically` | 主控 c6（排序键回纯文件名） | c6 → **1 failed** ✅；排序口径反证见 §一 |
| `test_backup_gone_returns_503_when_landed_backup_vanishes` | 主控 c1 / 我的 h2 | c1 → 1 failed ✅；h2 → 1 failed ✅ |
| `test_fallback_landing_without_hardlink_support` | 主控 c5（不支持硬链接时不退回） | c5 → 3 failed（含本条） ✅ |
| `test_fallback_midcopy_failure_leaves_no_partial_file` | 主控 c5 / 我的 h3（复制失败不删自建占位） | c5 → 含本条；h3 → **1 failed** ✅ |
| `test_fallback_never_overwrites_foreign_placeholder` | 主控 c5 | c5 → 含本条 ✅；断言「`…Z`/`…Z-1` 被占 → 落到 `…Z-2`」+ 外来字节不变 |
| `test_foreign_named_same_prefix_files_survive_three_rounds`（扩展） | 主控 c2（序号尾巴放宽） | 已加 `…Z-manual`、`…Z-1-copy` 两形态；c2 → **1 failed** ✅ |

主控四个变异（c1/c2/c5/c6）日志我逐个核对，与派单描述一致：c1 1 failed、c2 1 failed、c5 3 failed、c6 1 failed。

## 四、我自造的三个变异（不复用主控的 c1/c2/c5/c6）

| # | 变异 | 结果 |
|---|---|---|
| **h1** | `_extra_backup_order_key` 无尾巴时返回 `1` 而非 `0` | **rc=0 全绿**——**等价变异（非缺口）**：`base` 与 `-1` 同键 `(stamp,1)`，稳定排序按目录顺序保留其一；实测在 NTFS 上 `iterdir` 稳定给出 `base` 在前，因此两种口径下被删的都是 `base`，可观察行为完全一致（我另用真实 `ensure_library` 跑四组「创建顺序 × 变异」组合，survivors 与 meta 全部相同：`{Z-1, Z-2}` / meta `Z-2`）。**不能作为测试缺口**。 |
| **h2** | `backup_gone` 校验改成只 `pass` 不抛 | **1 failed** ✅（`test_backup_gone_returns_503_when_landed_backup_vanishes`） |
| **h3** | 退回路径复制失败后**不**删自建占位文件 | **1 failed** ✅（`test_fallback_midcopy_failure_leaves_no_partial_file`） |

即：3 个自造变异中 2 个有效变红，h1 经四组行为对照确认是等价变异。

## 五、顺手确认

- **`main.py` diff 仅一行注释**：行 8729 `SCHEMA_VERSION=2` → `3`；文件字节数 `591375` 前后**完全相同**（数字替换等长），`CRLF 10733 / lone-LF 2` 前后一致，无行尾翻动（`git ls-files --eol` 仍 `i/mixed w/mixed`）。
- **`_task_visible_to` 零改动**：`3083689`/`d7917d2`/`26ddcca` 三版本函数体均 951 字节、SHA256 `f00dae1f84657735…`。
- **`custom_backend/`、`docs/`、`custom_frontend/` 无别的 diff**：`git diff --stat d7917d2..26ddcca -- custom_backend/ docs/ custom_frontend/` 只列出 `custom_backend/main.py | 2 +-`（即那一行注释）；`docs/` 与 `custom_frontend/` 无输出。
- **回归抽查 4 个**（本次亲跑，各用独立临时目录）：capabilities **37P/5sub**、benchmark_runs **47P/139sub**、scan_dynamic_sql **25P**、lint **22P/15sub** —— 全绿。
- 两个受审 Python 文件 `git ls-files --eol` 均 `i/lf w/lf`。

## 六、未验证范围

1. 十四个套件的完整清单只抽查了 4 个（派单允许）；其余由主控并行重跑。
2. `os.link` / `O_EXCL` 在 FAT32、SMB、NFS 真实文件系统上的行为（仍只用 `mock` 与跨卷 `EXDEV` 各一次；本轮未重跑）。
3. 序号 `-01` 与 `-1` 同值碰撞的取舍（记录为边界，未构造端到端用例）。
4. 真 uvicorn 多 worker 下的并发落名。

## 七、结论

`DELTA-3 VERDICT: PASS-with-notes`

- 两条应修**全部关闭**：`backup_gone` 有能变红的正式用例（c1/h2 均 1 failed），序号排序改为 `(时间戳, 序号数值)` 且有口径相反的反证用例（c6 1 failed）；主控 c1/c2/c5/c6 四个变异我逐一核对均变红。
- 排序辅助的 8 类边角（库名含 Z、负数/unknown 标签、1 与 6 位序号混排、无尾巴 vs 有尾巴、跨秒、异常输入、`-01` 同值）**全部行为正确**；无必须修。
- 我自造 3 个变异：h2、h3 有效变红；h1 经四组行为对照确认为**等价变异**（不是测试缺口）。
- 唯一记录项：`-01` 与 `-1` 数值同键、按稳定排序取舍（不影响刚落地那份与 meta 一致性）。建议后续如再加用例，可补一条「`-01` 与 `-1` 并存」的取舍断言，但不必阻断合并。

## 清理

显式删除：`H/review/mtmp`、`H/review/mutbase`、`H/review/mutwork043ab7af`、`H/review/tsuite25318`，以及本轮各探针的一次性临时任务目录（均在 `H/review/` 下即时创建并已随运行结束 `shutil.rmtree`，含 `bg_*`、`h1_*`、`ord_*`）。保留 `H/review/p_orderkey.py`、`mutH.py`、`run_suites.sh`、`orderkey.json`、`mut.log`、`mut-results.json`、`suite-log.txt`。只读副本 `D:/rf-irl-rev3e` 零写入（`git status --porcelain` 空）。D 盘 36 GiB（本轮占用 < 100 MB 已释放），远高于 5.5 GiB 停线。
