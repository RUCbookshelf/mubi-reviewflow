VERDICT: FAIL

# T3-D 第三轮独立复审 · 任务 3 检索质检 M1–M4（`8bfcebad..0efa6f1`）

- 复审对象：只读检出 `D:/rf-irl-rev3d`，detached @ `0efa6f1`（三提交 `8f56fe6`、`491b71d`、`0efa6f1`，6 文件 +1030/−114）。全程 `git status --porcelain` 为空。
- 复审方式：**全部结论由本轮独立实测**；未采信 `t3/D/REPORT.md` 的自述与作者变异结论。基线对照用真树 `D:/rf-irl-base` @ `3083689`。
- 依据：`00-PROTOCOL.md`（含 §10 行尾口径）、`t3/C/REVIEW.md`、`t3/D/BRIEF.md`、`LEDGER.md`「2026-11-24 02:5x …」一节（D3-24～D3-28）。
- 探针：`D:/rf-irl-scratch/t3/D/review/probe/`（n1_backup、n1b_edge、n1_dir_isolate、n1_fallback_isolate、n1_readonly_attr、n2_matrix、n3_evidence、n3_conflict_bypass、n3_pool_width、n3_doi_conflict、n4567）；变异驱动 `D:/rf-irl-scratch/t3/D/review/mutD.py`（12 个 case）。
- 结论摘要：**N1 的主线三条（复用/留底/IO 失败可重试）与并发、只读约束全部实测关闭；N2 的常规非法值全部关闭；N3 的「无关记录 DOI」形态关闭。但三项都各留了未关闭的真实缺口，其中两条是本轮整改新机制引入的 500（违反"绝不 500"与 D3-24(c)），N3 的分子仍可被任意抬高（D3-26 验收用例的 PMID 那一半未达成）。**

---

## 一、N1（D3-24）逐款验证

### 1.1 关闭的部分（均已实测）

| 场景 | 实测行为 | 结论 |
|---|---|---|
| **(a) 旧版程序回写后既有 `.bak-v1` 可用 → 复用** | v1 库 → 新代码首写 201 并留 `.bak-v1` → **真基线 `3083689` 代码**（从 `D:/rf-irl-base` 起独立进程 `core.ensure_library`）打开同一库：rc=0、`OLD_MARKER 1`、`OLD_VERSION_CONST 1`（marker 回 1、库文件已变、`.bak-v1` 未变、二者 SHA 已不同）→ 新代码再写：`POST /search-strategies` **201**、`POST benchmark-sets` **201**、`GET /search-strategies` **200**；`.bak-v1` SHA 前后相同、meta 仍指向它 | **关闭** |
| **(b) 截断 48 字节 `.bak-v1` → 留底 + 新备份 + 首写成功** | 首写 **201**；出现 `search_strategies.sqlite3.bak-v1.corrupt-<stamp>`（内容仍 48 字节 `\x00`）；正式名备份 `_backup_store_usable=True`；meta `path/sha256/from_version` 三键齐；二次可写打开 `PRAGMA schema_version` 不变（零 DDL） | **关闭** |
| 0 字节 `.bak-v1` | 首写 201，留底 `.corrupt-*`，正式名新备份可用 | **关闭** |
| 只读属性（`S_IREAD`）的坏 `.bak-v1` | 首写成功（`ensure_library` OK），坏文件改名留底，无 `.tmp` 残留 | **关闭**（真实可恢复场景） |
| **(c) 注入 I/O 失败 → 503，消除后重试成功** | 打补 `shutil.copyfile` 抛 `OSError(5)`：首写 **503** + `{"error_code":"storage_unavailable","message_key":"search_quality.storage_unavailable","params":{}}`；marker 仍 `1`；正式名**未**留坏备份；**无** `.tmp` 残留。撤销注入后重试 **201**、marker→3、备份可验证；第三次再写 **201** | **关闭（不永久锁死）** |
| 两进程同时首次升级 | 5 轮 × 2 独立子进程：每轮 `codes=[0,0]`、marker=3、只一份 `*.bak-v1` 且可验证、无 `.tmp`、事后 HTTP 写 201 | **通过** |
| 只读打开约束 | `GET benchmark-sets` 200 + `store_schema=1`；文件 SHA/size/mtime **不变**；`*.bak*` 为空；`PRAGMA schema_version` 不变 | **通过** |
| 升级前确有备份（真实字节） | v1 库升级后 `.bak-v1` 的 SHA **等于**升级前源文件 SHA | **通过** |
| 二次可写打开零 DDL | 两次写之间 `schema_version` 不变 | **通过** |

### 1.2 未关闭的两条（本轮新机制引入，必须修）

**N1-A（必须修）· 既有 `.bak-vN` 是目录 → 未捕获 `PermissionError` → HTTP 500**
- 场景：磁盘上存在一个**同名目录** `search_strategies.sqlite3.bak-v1/`（备份被人工解压/杀毒软件残留/用户误建；Windows 上 `stat().st_size == 0`，因此 `_backup_store_usable` 判 False → 进入 (b) 分支）。
- 实测（最小隔离，`n1_dir_isolate.py`）：`_backup_store_usable` 返回 `False` → `ensure_library` 抛
  `PermissionError: [WinError 5] 拒绝访问 … .bak-v1.<uuid>.tmp -> … .bak-v1`。
  端点实测：`POST /search-strategies` → **500**，body `{"detail":"服务暂时无法完成请求，请稍后重试。"}`，marker 仍 `1`。删除该目录后同请求 **201**（即条件可消除，但首次响应是 500 而非结构化 503）。
- 机制：`coscreen/search_strategy.py:559-564` 的 `tmp.replace(backup)` 虽在 `try/except OSError` 内，但 `except` 分支里 `if not _backup_store_usable(backup): raise` 把原始 `PermissionError` 重抛；外层没有把它转成 `SearchStrategyError("storage_unavailable")`，于是穿透到上层的通用异常处理器。
- 违反：D3-24(c)「只有因 I/O 造不出可验证备份才允许失败，且必须是结构化 503」；以及本任务一贯的「绝不 500」。
- 修法建议：把 `tmp.replace(backup)` 及「另一进程已先落名」判定整体包在 `try/except OSError` 里，失败一律转 `SearchStrategyError("storage_unavailable", …)`；或先检测 `backup.is_dir()` 并视同 (b) 分支处理（改名/a 加后缀）。
- 现有用例覆盖不到：`test_truncated_existing_backup_is_quarantined_and_write_succeeds` 只造**文件**；`d1`/`d2` 变异也不触发该分支（我另做的 `n1_dir_isolate.py` 才复现）。

**N1-B（必须修）· SQLite 回退分支句柄未关闭 → `replace` 抛 `WinError 32` → 500 + 遗留 `.tmp`**
- 位置：`coscreen/search_strategy.py:478-486` 的 `_copy_verify_to_temp`：
  ```python
  with sqlite3.connect(tmp, timeout=10.0) as target:
      conn.backup(target)
  ```
  `sqlite3.Connection.__exit__` **只提交、不关闭**连接。回到调用方后 `tmp.replace(backup)` 在 Windows 上抛
  `PermissionError: [WinError 32] 另一个程序正在使用此文件`。
- 实测证据（两条独立）：
  1. 纯 CPython 对照（`/tmp/t_fb2.py`）：`with sqlite3.connect(...)` 退出后 `os.replace` 必失败；`gc.collect()` 后可 replace。
  2. 隔离复现（`n1_fallback_isolate.py`）：把「字节拷贝结果」造为**合法 SQLite 但内容不同**（模拟并发写入下拷贝快照不一致 / 中断后续写）→ `_copy_verify_to_temp` 返回成功，但紧接着 `tmp.replace(backup)` **失败**；`n1b_edge.py` s14 走 HTTP 时表现为 **500** + 遗留 `search_strategies.sqlite3.bak-v1.<uuid>.tmp`（且每次重试再留一个）。
- 为什么必须修：这条分支存在的唯一理由就是「字节复制得到不可验证快照」——正是并发/中断的场景；该分支失效等于把 D3-24(c) 的保证变成 500，并把"坏备份留底"的路径打断。同时 `.tmp` 越积越多会污染任务目录。
- 修法建议：`target = sqlite3.connect(tmp, …)` + `try: conn.backup(target) finally: target.close()`；并把 `replace` 失败统一转 `SearchStrategyError`。
- 现有用例覆盖不到：作者用例里字节复制永远成功（本地无并发写），所以回退分支从未被执行；`d8_fallback_leaks_handle` 变异（把 `with` 改成显式 `close`）**测试全绿**，证明该分支零覆盖。

### 1.3 备份机制触发场景全表

| # | 场景 | 实测行为 | 结论 |
|---|---|---|---|
| 1 | 首次升级，无既有 `.bak` | 201、`.bak-v1` 出现且 SHA==升级前源文件、meta 三键 | 通过 |
| 2 | 本进程新建库 | 不产生 `.bak`（`test_fresh_library_gets_no_backup_file` 亦绿） | 通过 |
| 3 | 既有 `.bak-v1` 可用（内容=源） | 复用、不重写、SHA 不变 | 通过 |
| 4 | 既有 `.bak-v1` 可用（内容≠源，旧版程序回写） | 复用、不重写、写路径 201/201 | 通过 |
| 5 | 既有 `.bak-v1` 可验证但来自**另一库**（含无关表） | 视为可用并复用，`meta.sha256` 记的是该外库 SHA | 按 D3-24(a) 字面合规；**建议**记录 `from_version` 之外的来源信息（见建议 S-1） |
| 6 | 既有 48 字节截断 | 留底 + 新备份 + 201 + 零 DDL | 通过 |
| 7 | 既有 0 字节 | 同上 | 通过 |
| 8 | 既有坏备份带只读属性 | 改名留底成功、201 | 通过 |
| 9 | 既有 `.bak-v1` 是**目录** | **500**（`PermissionError` 直穿） | **FAIL（N1-A）** |
| 10 | 字节复制结果不可验证（并发/中断快照） | 回退 SQLite backup 后 `replace` **WinError 32 → 500** + `.tmp` 残留 | **FAIL（N1-B）** |
| 11 | 注入 `shutil.copyfile` I/O 失败 | 503 结构化、不留坏备份、无 `.tmp`；撤销后 201 | 通过 |
| 12 | 两进程同时首次升级（5 轮） | 均 `[0,0]`、marker=3、一份可验证备份 | 通过 |
| 13 | 只读打开 v1 库 | 不升级、不建表、SHA/size/mtime 不变、无 `.bak` | 通过 |
| 14 | 二次可写打开 | 零 DDL、不新增备份 | 通过 |
| 15 | 库为 WAL 模式时升级 | 备份 `quick_check` 通过、行数完整、SHA==主文件 | 通过 |
| 16 | marker 为垃圾字符串（`'abc'`） | 201，但**不产生备份**（`int(current)` 失败 → 静默 return） | 与 D3-24 的"升级前确有备份"冲突；见建议 S-2 |

---

## 二、N2（D3-25）数值入参

### 2.1 常规非法值：全部结构化 4xx（已测）

字段 × `{"abc", 1.5, true, [], {}, null, -3, 10**30}`，逐条走 HTTP：

| 字段 | 结果 |
|---|---|
| `strategy_id` / `set_id` / `set_revision` / `snapshot_id` / `counted_total` / `export_bytes`（body） | 全部 400（`null`/`-3` 在可选字段按「未提供」201，语义正确） |
| `year` / `ordinal`（item） | 全部 400（`null`/`-3` 按既有「缺省用序号」口径 201） |
| `min_document_count` / `max_terms` / `n_max`（terms params） | 全部 400 |
| 查询串 `strategy_id/set_id/version` 超范围 | 400 `benchmark_items_invalid`（框架 422 拦截非整数） |
| 路径 id 超范围 | 404 对应 `*_not_found` |
| 游标内 `offset` 各非法值 | 409 `stale_cursor`（`reason` 为 malformed/offset） |

### 2.2 未关闭（必须修）

**N2-A（必须修）· Unicode 上标数字 `²`（U+00B2）→ 500**
- `_as_int` 的字符串分支用 `text.isdigit()` 判合法（`search_quality.py:447-452`）。`'²'.isdigit()` 为 **True**，但 `int('²')` 抛 `ValueError: invalid literal for int()` —— 未捕获，直穿 HTTP 层。
- 实测（`n2_matrix.py`）：值 `"²"` / `"²²"` / `"+²"` 对
  `strategy_id`、`set_id`、`set_revision`、`snapshot_id`、`counted_total`、`export_bytes`、`year`、`ordinal`、`min_document_count`、`max_terms`、`n_max`
  **全部 500**（共 33 个组合）。
- 对照：`'١٢'`（阿拉伯-印度数字）`isdigit()` 真且 `int()` 成功（→201/200，合法值），`'１.５'` 被 `isdigit()` 拒（400）。即只有"上标/分数类数字"这一类 isdigit-真但 int-不可解析的字符会打穿。
- 违反 D3-25「参数化用例覆盖 …… 不得出现 500」的实质要求（作者清点表只列了 ASCII 形态）。
- 修法：字符串分支改为 `try: result = int(text) except ValueError: raise QualityError(...)`，不要用 `isdigit()` 当合法性判据（或用 `re.fullmatch(r"[+-]?\d+", text)` + ASCII 限定）。
- 现有用例覆盖不到：`BAD_NUMBERS` 只有 `"abc"`；`d5b_as_int_unicode_digit` 变异（原样保留该缺陷代码）**测试全绿**，证明无覆盖。

---

## 三、N3（D3-26）强证据同一性

### 3.1 关闭的部分（已测）

| 用例 | 实测 |
|---|---|
| 两条**完全未出现**、**只有 DOI** 的条目，用导出里无关记录的 **DOI** 提交 | **400** `evidence_required` + `params.reason=identifier_mismatch` + `guidance=identifier_not_entry_own`；`hit_ratio` 仍 `0/2` |
| 条目自身 DOI 不在结果集 | **400** `identifier_mismatch` + `guidance=identifier_not_in_result_set`（F-1 用例不回归） |
| 条目自身 `report_id` 规范化（空白/casefold）与结果集记录一致 | 路径② 成立（`test_normalized_own_identifier_confirmed_by_result_set` 绿） |
| 条目完全无标识 + 用候选记录的报告号 | 路径① 成立（我的 D 场景：`ambiguous/title_author_year_match`，候选 `PMID-11111111`，用该报告号 → 可 matched） |
| 跨类型 THES vs JOUR 同 DOI | `ambiguous/type_conflict`（F-5 不回归） |
| 候选确认路径用「非候选」记录标识 | 被拒（我的 D 场景用无关 DOI → 400/409） |

### 3.2 未关闭（FAIL 级）

**N3-A · 「候选确认」路径把 `pmid_conflict`/`doi_conflict` 的记录全算作候选 → 分子仍可任意抬高**

- 机制：`evaluate_item`（`search_quality.py:282-293`）在 `ambiguous` 时把**所有**弱匹配记录塞进 `candidate_refs`；`_validate_evidence` 的路径① `if key in candidates: return`（`:1391`）无条件放行。`candidate_refs` 里的记录与条目**自身标识并不相等**——它们恰恰是"标识冲突/仅标题相似"的记录。
- 实测 A（`n3_evidence.py`，两条完全未出现的条目，一条 DOI、一条 PMID）：
  - ghost2（自身 `pmid=33333333`，导出里没有）初始 `ambiguous / pmid_conflict`，`candidate_refs` = `[{pmid:22222222, ref:PMID-22222222, title:"Unrelated record entirely"}]`；
  - 确认适用后 `hit_ratio = 0/2`；
  - 用 **22222222**（导出里那条无关记录的 PMID）提交 `matched` → **200 matched**，`hit_ratio → 1/2`。
- 实测 B（`n3_conflict_bypass.py`，两条只有 PMID 的 ghost 条目 + 导出仅一条无关记录 PMID 99999999）：两条均 `ambiguous/pmid_conflict`，`0/2`；用 `99999999` 分别提交 → **200/200**，`hit_ratio → 2/2`。
- 实测 C（`n3_pool_width.py`，1 条只有 PMID 的 ghost + 导出 5 条无关记录）：候选 5 条（PMID 90000001..5，DOI 10.7000/unrel1..5）；用 `10.7000/unrel4` → **200 matched**，`0/1 → 1/1`。
- 实测 D（`n3_doi_conflict.py`，1 条只有 DOI 的条目 + 导出同标题不同 DOI 的记录）：`ambiguous/doi_conflict`，候选 DOI `10.9000/different`；用它提交 → **200 matched**，`0/1 → 1/1`。
- 即 D3-26 的字面「①候选确认：`candidate_ref` 必须是该条目由服务端算出的候选记录之一」在实现上被满足，但**候选记录本身可能与该条目毫无同一性**（仅因"两边都有 PMID 但不同"或"标题相同 DOI 不同"入选）。D3-26 的兜底句子「只命中别的记录、与条目自身标识对不上 → 400」**未达成**。
- D3-26 的验收用例明确要求：「两条完全未出现的条目 → 用导出里无关记录的 DOI、**另一条无关记录的 PMID** 分别提交 → **均 400**」。作者用例 `test_unrelated_record_identifiers_cannot_lift_absent_items` 的两个 ghost 条目**只有 DOI、没有 PMID**，因此不产生 `pmid_conflict` 候选，恰好绕开该洞 → 用例绿但口径未达成。
- 修法建议：候选确认路径不能把「标识冲突」和「仅标题相似」当同一性证据。至少要求候选记录的标识与条目自身标识**在该类别上相等**（即 `key in candidates AND key in own`），或把 `doi_conflict`/`pmid_conflict` 记录排除出可确认候选；仅保留「弱匹配但无冲突 → 人工确认」这一窄义语义（标题+作者+年份全一致且不冲突）。
- 该缺陷把任务书 §1 的分子不变式（分子=在实跑导出中找回的基准文献数）再次击穿，且比 T3-C 的 N3 更容易触发（只要条目带 PMID 或同标题 DOI 即可）。

---

## 四、N4–N7

| 编号 | 实测 | 结论 |
|---|---|---|
| **N4** 自反断言 | AST 扫描 5 个 irl3 测试文件：`assertEqual(x, x)` 形态 **0 处**；`test_irl3_terms.py:411-414` 已是字面期望 `["ABC","ABG"]` 与 `["alpha beta gamma","ABC","ABG"]` | **已关闭** |
| **N5** 负 offset 游标 | 手工构造 `{"kind":"run_items","offset":-3}` 游标 → **409** `stale_cursor` + `params.reason="offset"`；`d4_negative_offset_clamped` 变异（恢复 `max(0,…)`）→ `test_negative_offset_cursor_is_stale_409` 变红 | **已关闭（有变异兜底）** |
| **N6** detail 端点 `store_schema` | `GET benchmark-sets/{id}`、`GET runs/{id}`、`GET press-reviews/{id}` 均 200 + `store_schema=3`；`d6_detail_store_schema_dropped` 变异 → 1 failed（`KeyError: 'store_schema'`） | **已关闭（有变异兜底）** |
| **N7** 缩写全称内部停用词 | `"Effects of cognitive load (CL) on learning"` → `{'CL': 'cognitive load'}`；`"quality of life (QOL)"` → `{'QOL': 'quality of life'}`（反例保住）；`"the role of self regulated learning (SRL)…"` → `{'SRL':'self regulated learning'}`；`d7_no_inner_stopword_strip` 变异 → 1 failed | **已关闭（有变异兜底）** |
| N7 附带观察（建议级） | `"a b (AB)"` → `{'AB': 'b'}`（两词全称被内部停用词规则收窄成单词）；`"theory of planned behavior (TPB)"` → `{'TPB': 'planned behavior'}`（丢了 theory）。属"尽力"范围内的质量退化，非功能错误 | 建议 S-3 |

---

## 五、回归面（亲跑，逐文件、各自全新临时目录、`-X utf8 -I -B`、`-p no:cacheprovider`）

| 文件 | 结果 |
|---|---|
| `test_irl3_benchmark_runs.py` | **36 passed, 64 subtests** |
| `test_irl3_capabilities_contract.py` | **21 passed, 3 subtests** |
| `test_irl3_lint.py` | **22 passed, 15 subtests** |
| `test_irl3_press.py` | **27 passed** |
| `test_irl3_terms.py` | **23 passed** |
| `test_w6_openapi_export.py` | **15 passed** |
| `test_scan_dynamic_sql.py` | **25 passed** |
| `test_216_entrypoint_coverage.py` | **8 passed** |
| `test_216_team_entry_static_gate.py` | **5 passed** |
| `test_upload_security_regression.py` | **50 passed** |
| `test_2_1_5_w3_strategy.py`（既有策略套件） | **44 passed, 16 subtests** |
| `test_2_1_5_review67_strategy_api_readonly.py` | **5 passed, 4 subtests** |
| `test_r9_l1_history_sources.py` | **22 passed** |
| `test_2_1_5_w4_eric_incremental.py` | **32 passed** |

无 skip / xfail / expectedFailure；未发现作者放宽既有断言。

---

## 六、变异（本轮自造 12 个 case，全部在草稿副本 `t3/D/review/mut/` 上做，逐次还原并 SHA 比对回 `0efa6f1`）

| # | 变异 | 目标套件 | 结果 |
|---|---|---|---|
| d1 | 恢复「既有可用备份也要求与源文件逐字节一致」（T3-C 回归形态） | capabilities | **1 failed**（503 != 201） ✅ |
| d2 | `_backup_store_usable` 恒 True（坏备份被信任） | capabilities | **1 failed**（坏备份未留底） ✅ |
| d3 | 强证据池放宽回「结果集任意记录」 | benchmark_runs | **3 failed** ✅ |
| d4 | 负 offset 回 `max(0,…)` | benchmark_runs | **1 failed**（200 != 409） ✅ |
| d5 | 去掉 `_sql_id` 的 SQLite 范围检查 | benchmark_runs | **10 failed** ✅ |
| d5b | `_as_int` 原样保留 `isdigit`+裸 `int`（= 当前缺陷代码） | benchmark_runs | **rc=0 全绿** ❌ 证明 unicode-digit 洞无覆盖 |
| d6 | `get_run` 去掉 `store_schema` | capabilities | **1 failed（3 subfailed）** ✅ |
| d7 | 去掉缩写内部停用词剥离 | terms | **1 failed** ✅ |
| d8 | 回退分支改成显式 `close()`（把缺陷修好） | capabilities | **rc=0 全绿** ❌ 证明 SQLite 回退分支零覆盖 |
| d9 | 升级前不备份（既有 `d318_no_backup`） | capabilities | **5 failed** ✅ |
| d10 | `export_bytes` 回到裸 `int()`（既有形态） | benchmark_runs | **6 failed** ✅ |

未变红的覆盖缺口恰好对应两条新发现：**d5b（N2-A）与 d8（N1-B）**。

---

## 七、改动范围 / 行尾 / main.py / OpenAPI

- `git diff --stat 8bfcebad..0efa6f1`：**只有 6 个文件**（`test_irl3_benchmark_runs.py`、`test_irl3_capabilities_contract.py`、`test_irl3_terms.py`、`coscreen/search_quality.py`、`coscreen/search_strategy.py`、`custom_backend/search_quality_api.py`），与派单一致。
- 行尾（`git ls-files --eol`）：6 个文件全部 `i/lf w/lf attr/`。Python 字节计数：`custom_backend/main.py` 相对 `0efa6f1` 未改动；相对基线 `3083689` 仍 **+7/−0**，blob CRLF 10726 / 工作树 10733（+7 行，均为 CRLF），无整文件换行翻动。
- `_task_visible_to`：定义体逐字节与基线相同（936 字节），本轮 diff 中 0 处提及；`def` 行仍在（行号 2794 vs 基线 2791，仅因上方 +7 行）。
- OpenAPI 与路由：`app.openapi()` 含 14 条 quality 路径，`test_w6_openapi_export` 15 passed；`docs/openapi.json` 相对 `8bfcebad` 零改动（响应体字段不进 OpenAPI schema）。

---

## 八、新发现清单

### 必须修

1. **N1-A · 既有备份路径是目录 → HTTP 500**（`coscreen/search_strategy.py:559-564` 的 `tmp.replace(backup)`；`except OSError` 里 `raise` 重抛原始 `PermissionError`，未转 `SearchStrategyError`）。复现：`n1_dir_isolate.py` + HTTP `POST /search-strategies` → 500。违反 D3-24(c) 结构化 503 要求。
2. **N1-B · SQLite 回退分支句柄泄漏 → `WinError 32` → 500 + `.tmp` 残留**（`coscreen/search_strategy.py:478-486` 的 `with sqlite3.connect(tmp) as target` 不关闭连接）。复现：`n1_fallback_isolate.py`、`n1b_edge.py` s14。该分支本该覆盖「字节复制快照不一致」，现反而成为新的 500 源。
3. **N2-A · Unicode 上标数字 `²` 使 `_as_int` 抛未捕获 `ValueError` → 500**（`coscreen/search_quality.py:447-452`）。33 个字段×值组合实测 500。
4. **N3-A · 候选确认路径把标识冲突记录当同一性证据 → 分子可任意抬高**（`search_quality.py:1391` + `:282-293`）。实测 0/2 → 2/2、0/1 → 1/1。D3-26 的 PMID 验收用例（无关记录 PMID → 400）**未达成**。

### 应修

5. **用例语义与实现不符（N3 规范化用例）**：`test_normalized_own_identifier_confirmed_by_result_set` 的注释说「自动匹配因报告号大小写不同而未命中 → ambiguous」，但我的同类 DOI 场景（`10.1000/BetaCase` vs `10.1000/betacase`）自动就是 `matched/doi_equal`（规范化在匹配阶段已统一）。该用例本身仍绿（它用 report_id 精确比较，确实会 ambiguous），但描述/意图需核实，建议钉死「确实走在人工路径上」。
6. **`marker` 为垃圾字符串时静默不备份**（`search_strategy.py:509-516`：`int(current)` 失败 → `return`）——这会让一个带真实数据的库在无备份状态下被 `_ensure_schema` 升级。建议至少在 meta 为不可解析值时按「未知旧版本」仍造备份，或返回结构化 503。

### 建议

7. **S-1** 复用「来自另一库」的可用备份时（场景 5），meta 只记 `path/sha/from_version`，不记来源，回滚时可能拿到错误库。建议加 `schema_backup_origin` 或校验备份内含本任务必有的表名集合。
8. **S-2** `.tmp` 命名无清理机制：异常路径若 `unlink` 也失败，会永久留下 `<bak>.<uuid>.tmp`。建议启动/升级时清扫超过 N 分钟的同类 `.tmp`。
9. **S-3** N7 内部停用词规则对两词全称过度收窄（`a b (AB)` → `b`；`theory of planned behavior` → `planned behavior`）。属"尽力"范围，但建议把「收窄后尾段必须仍能覆盖原全称的信息量」或维护一个已知固定短语白名单。
10. **S-4** 未验证 `guidance` 新字段的十语言词典登记（作者报告第 8 节已如实列为未验证）。

---

## 九、我实际跑过的命令（摘要）与未验证范围

### 已实测

- 14 个回归套件（见 §五），全部绿。
- N1：`probe/n1_backup.py`（8 场景 + 真基线代码回写 + 并发 + 只读 + WAL）、`probe/n1b_edge.py`（目录备份/0 字节/垃圾 marker/5 轮并发/WAL/外库备份/回退注入）、`probe/n1_dir_isolate.py`、`probe/n1_fallback_isolate.py`、`probe/n1_readonly_attr.py`。
- N2：`probe/n2_matrix.py`（6 body 字段 + 2 item 字段 + 3 terms 参数 + 3 press 字段 + expected_revision + 游标 × 16 值 = 数百组合）。
- N3：`probe/n3_evidence.py`（A–E 五场景）、`probe/n3_conflict_bypass.py`、`probe/n3_pool_width.py`、`probe/n3_doi_conflict.py`。
- N4–N7：AST 自反断言扫描、`probe/n4567.py`（detail `store_schema` + 负 offset + 直接调用 `_abbreviation_definitions` 8 例）。
- 变异：`mutD.py` 12 个 case（d1–d10、d5b、d8），每次还原后 SHA 比对回 `0efa6f1`（两文件均 MATCH）。
- 范围/行尾：`git diff --stat`、`git ls-files --eol`、Python 字节计数、`_task_visible_to` 函数体逐字节比对、`app.openapi()` 路径清点。

### 未验证 / 未覆盖

1. 真 uvicorn 多 worker（`--workers 2`）+ 中间件/连接池争用下的并发首升级；只做了两个独立 Python 进程（跨进程锁与 SQLite 层）。
2. 接近 100 MiB 的成功解析路径压测（沿用前轮未验证项）。
3. Embase/WoS/Scopus 真实导出列名差异；CSV 分支最小表头。
4. `search_quality.*` 新错误码与 `guidance` 的十语言词典登记；前端未接入（规程禁止）。
5. `docs/API_REFERENCE.md` 是否需补充 detail 端点的 `store_schema` 说明。
6. 未做 GitNexus `impact`/`detect_changes` 重跑（只读检出、未编辑任何符号）。
7. 未引用作者报告的影响表与变异结论（全部自测）。
8. 未测试「备份路径是符号链接 / 网络盘 / 文件系统只读整卷」等更极端 I/O 失败；只注入了 `shutil.copyfile` 与目录/权限两类。

### 实例与端口

本轮**未启动任何 uvicorn 实例**（全部用 `fastapi.testclient.TestClient` 在进程内）；`netstat -ano | grep 1877[5-9]` 无输出，确认 **18775–18779 无监听**。磁盘 D 盘可用 61 GiB（> 5.5 GiB 停线阈值），全程未触线。

---

## 十、结论

`VERDICT: FAIL`

- N1 的主线（复用/留底/IO 可重试/并发/只读约束/零 DDL）**实测关闭**；但**新增的两条 I/O 异常路径仍返回 500**（备份路径为目录、SQLite 回退句柄未关闭），违反 D3-24(c) 与「绝不 500」。
- N2 的常规非法值**实测关闭**；但 `isdigit()` 判据使 unicode 上标数字打穿为 500（33 组合），D3-25 的实质要求未达成。
- N3 的「无关 DOI」形态**关闭**；但**候选确认路径**把 `pmid_conflict`/`doi_conflict` 的无关记录当同一性证据，分子仍可从 0/2 抬到 2/2 —— 这是 FAIL 级，且 D3-26 的验收用例正是作者未覆盖的那一半。
- N4/N5/N6/N7 **全部关闭**，其中 N5/N6/N7 有能变红的变异兜底。
- 回归面 14 套件全绿；改动范围、行尾、`main.py`、`_task_visible_to`、OpenAPI 均合规。

**建议主控裁定**：以 N1-A、N1-B、N2-A、N3-A 四条退回作者再修（四条均为最小改动：两处 `try/except OSError → SearchStrategyError`、一处显式 `close()`、一处 `re.search` 替换 `isdigit`、一处候选池与条目自身标识取交集）；并补三个用例（目录备份、回退分支、unicode 数字、PMID 冲突候选）与两个能变红的变异。N3 的口径补丁需要重新明确「候选确认」到底允许什么，建议在 D3-26 增补一句：**候选确认只适用于「弱匹配但无标识冲突」的记录，且候选记录的标识必须与该条目自身标识在该类别上相等或条目该类别缺标识**。

---

## 附：证据文件位置

- 复审报告：`D:/rf-irl-scratch/t3/D/REVIEW.md`
- 中间记录：`D:/rf-irl-scratch/t3/D/review/NOTES.md`
- 探针：`D:/rf-irl-scratch/t3/D/review/probe/*.py`
- 变异驱动与副本：`D:/rf-irl-scratch/t3/D/review/mutD.py`、`mut/`（已还原）、`mut-orig/`
- 复跑套件脚本：`D:/rf-irl-scratch/t3/D/review/run_suites.sh`
