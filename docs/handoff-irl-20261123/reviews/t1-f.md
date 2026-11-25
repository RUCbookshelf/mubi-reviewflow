VERDICT: PASS-with-notes

# T1-F 独立复审｜活动视图口径收尾（D1-72 / D1-73 / D1-76）

复审者：oc-ds（与作者 g-flash 异构）。受审范围 `e580570..b29cfcf`（8 提交；已快进并入主线）。
只读副本 `D:/rf-irl-rev1n`（detached @`b29cfcf`，全程零写入，`git status --porcelain` 为空）。
代码副本：`D:/rf-irl-scratch/t1/F/review/code`（= b29cfcf）与 `.../base`（= e580570），均用
`git archive` 导出，不在只读副本里改任何文件。

结论行：**PASS-with-notes** —— D1-72 主路径（`/progress` 三段、`/stage2/queue`、`team-progress`、
`coding_result` 单人、四路编码导出与 `/export/matrix`、research-trace current 三段）、D1-73、
D1-76 的写回执与召回证书、S1 激活不变量均已实测成立且有判别力；等价性在无归档任务上逐字节成立。
**必须修 0 条、应修 3 条、建议 5 条**。应修集中在「读接口/回执」在属主库读失败时的语义与
「剩余活动数字/导出」的两个漏网点，均为 D1-72/D1-76 字面口径内的收口缺口，不影响已实现的主路径。

---

## 1. 消费点全集核对（第 1 项）

我在 b29cfcf 上重跑 grep 面：`get_progress(`、`get_stage2_progress(`、`coding_progress(`、
`coding_progress_on(`、`stage2_queue(`、`coding_queue(`、`_coding_row_keys(`、
`coding_matrix_table(`、`coding_export_counts(`、`export_coding_*`、`list_articles(`、
`current_screening_total`、以及全部 `@app.get|post` 导出类端点。

### 1.1 作者表已覆盖且我实测成立的

| 消费点 | 实测 |
|---|---|
| `GET /progress` 三段 | ✅ 归档 B 后 stage1 total/remaining 同减一；归档 A 后三段全零（主控探针原样重跑：`total=1/remaining=0` → 全零，`/stage2/queue` 空、`/coding/queue` 空） |
| `GET /stage2/queue` | ✅ 过滤 + 读失败 503 |
| `GET /team-progress`（成员/属主） | ✅ 属主库归档键整批读一次、三方同口径；读失败结构化 503（属主与成员都 503） |
| `coding_result` 单人分支 | ✅ 归档后 `progress.total=0`；读失败按该模块既有字符串 503 |
| 编码导出四入口 + `/export/matrix` | ✅ 归档后四路都不含归档键/编码值/备注；restore 后复原 |
| research-trace `current_progress` 三段 | ✅ 成员视角按 `paths["shared"]`（= `_coding_owner_db`）过滤；读失败三段一起 `available:false` |
| 写回执 `progress`/`screening`（decision ×2、title-duplicate ×2、import） | ✅ 归档键读得到即过滤；读失败 200 + `archive_state_unknown: true`（存储级注入实测，见 §4） |
| `/al/stop-certificate/check` | ✅ 过滤；读失败结构化 503 |
| 团队写窗 `keyed_progress_queue` / `coding_progress_on` | ✅ 零改动（`git diff` 不含这两处调用；`coding_progress_on` 定义体未变） |

### 1.2 作者表**漏列**、我查出的剩余活动数字/导出（作者未在 §2 表出现）

| # | 位置 | 现象（实测） | 判定 |
|---|---|---|---|
| N-1 | `custom_backend/review_imports_api.py:679 detail()` → `store.batch_summary` 的 `current_screening_total`（`coscreen/review_imports.py:1421`） | 归档 A 后 `GET /import-batches/{id}` 仍返回 `current_screening_total: 2`，而 `/articles` total=1、`/progress.stage1.total=1`。前端 `index.html:6522` 把它渲染成「进入筛选（非重复总数）」——**用户可见的当前数字**，且与 `/progress` 自相矛盾 | **应修**（D1-72「任何当前活动数字」） |
| N-2 | `GET /export/highlights`（`coscreen/export.py:357`） | 归档 A（该篇有高亮）后导出仍含 `HP-A` 与高亮原文（209 字节，`has_archived_key=true`）。该端点不在作者 §2 表的导出清单里 | **应修**（D1-72「任何导出」；至少应在报告里列明为何不改） |
| N-3 | `GET /export/ris?decision=include&source=stage1`（`main.py:5628`） | 归档 A 后 RIS 仍导出 `HP-A`。它按 decisions 表行集合导出，「当前导出」口径下应排除 | **应修**（同 N-2；至少列入待裁） |
| N-4 | `GET /evidence-map`（`main.py:9375`） | 归档 A 后 `matrix_sum=2`（含归档篇），而 `/articles` total=1 | 建议（证据地图是否属「当前活动视图」需主控裁定） |
| N-5 | `GET /export/decisions`、`/export/stage2`（`main.py:5582/5592`） | 归档 A 后两路导出仍含 `XP-A` 行（决策历史导出）。语义上这可能是**历史读**（列已作决策），我倾向不改，但作者 §2 表未说明 | 建议（请作者在表里显式判定为「历史读」并写理由） |
| N-6 | `GET /package/export`（zip） | 归档A 后包内 `db/*.db` 与 `import-history.sqlite3` 含 `HP-A`——这是任务包快照，属历史读/快照，**不应改**；仅记录：作者 §2 未提及 | 不修（快照语义） |

结论：作者的消费点表**不是全集**——至少漏 N-1（用户可见的当前数字）与 N-2/N-3（当前导出）。

---

## 2. 等价性（第 2 项）

方法：对同一份合成数据，分别在 `base`(=e580570) 与 `code`(=b29cfcf) 上跑同样的一串读写请求，
逐键/逐字节比对（`eq_probe.py`）。两库的时间戳/UUID 天然不同，故按「同一 DB 上换代码」与
「同场景不同 DB」两路交叉验证。

| 对象 | 结果 |
|---|---|
| `get_progress_excluding(db, set())` / `(db, None)` / `(db, {"无关键"})` 对 `db_mod.get_progress` | ✅ **逐键相同**（含「标题重复待复核条目不计入 total」一段：构造了 pending 组成员 E4，两侧 old total 都为 4） |
| `get_stage2_progress(exclude_keys=None/set()/{"无关键"})` 对旧行为 | ✅ 逐键相同（含 stage2 的 include+maybe 资格子句：E3 maybe 计入 total=2） |
| 四个导出入口（同 DB、旧代码 vs 新代码） | ✅ matrix/long/notes/decisions/stage2/counts 的 sha256 **全部相同** |
| `/progress`、`/stage2/queue`、`/coding/queue`、`/stop-certificate/check`、`/tables/characteristics`、`/export/matrix`、`/export/ris`、`/export/highlights`、`/analysis/grade/export`（无归档） | ✅ JSON 逐键相同 / 字节相同 |
| `/team-progress` + `/progress` + `/stage2/queue`（无归档团队任务，成员与属主） | ✅ 归一化时间戳后**逐字节相同** |
| `/trace/summary`（无归档） | ✅ 归一化时间戳/UUID 后相同 |

两处「DIFF」经查均为**夹具非确定性**，非产品差异：`export/decisions` 与 `export/stage2` 的
`screened_at` 秒级时间戳、`/import` 回执的 batch_id/created_at、`/trace/summary` 的 store_id/event_id。
把时间戳与 UUID 归一后全部相等。排除集为空时的等价性成立。

---

## 3. 总数与已完成同时排除（第 3 项）

- 主控探针（`t1/D/coordinator3/probe_active_views.py` 原样重跑，单人）：归档未筛 B → `stage1.total 2→1`、
  `remaining 1→0`；再归档已筛 A → `stage1/stage2/coding` 三段全零、`/stage2/queue` 空、`/coding/queue` total=0。
  **未出现 `screened > total`，也未出现「剩余 N 而队列为空」**。
- `get_progress_excluding` 与 `get_stage2_progress(exclude_keys=)` 都在 **total 与逐决策计数上同时过滤**，
  `screened=sum(counts)`、`remaining=total-screened` 由同一次遍历推导——结构上无法 `screened>total`。
- `_coding_progress` 先过滤 queue，`completed` 只统计队列内键（`total=len(queue)` 同源）——同源。
- 团队写窗按键口径（`keyed_progress_queue`、`coding_progress_on`）：`git diff e580570..b29cfcf` 不含其调用行，
  `coding_progress_on` 函数体未变。✅

---

## 4. D1-76 故障注入实测（第 4 项）

全部为**存储级**注入（归档表改名重建为缺 `report_id` 列 → 真实 `OperationalError`），不得 mock。

| 端点/回执 | 归档表坏结构时实测 | 结论 |
|---|---|---|
| `GET /progress` | 503 `{"detail":{"error_code":"storage_unavailable","message_key":"import_review.storage_unavailable","params":{},"retryable":true}}` | ✅ |
| `GET /stage2/queue` | 同上 | ✅ |
| `GET /export/matrix` | 同上 | ✅ |
| `GET /team-progress`（属主 + 成员） | 同上（两侧都 503） | ✅ |
| `GET /al/stop-certificate/check` | 同上（读接口，结构化 503） | ✅ |
| `coding_result`（内部调用） | `HTTPException(503, "筛选员决策库暂时无法读取（可能正被其他操作占用），请稍后重试。")` | ✅ |
| `POST /decisions` 回执 | **200** + `progress` 旧口径快照 + `"archive_state_unknown": true` | ✅ D1-76 |
| `POST /stage2/decisions` 回执 | 同上 | ✅ |
| `POST /title-duplicate-reviews/{id}` 与 `-undo` | 200 + `screening` 旧口径 + `archive_state_unknown: true` | ✅ |
| `POST /import` 回执 | 200 + `progress` 旧口径 + `archive_state_unknown: true` | ✅ |
| `GET /trace/summary`（成员，属主库归档读失败） | 200，`current_progress.screen/fulltext/coding` 三段均 `{"available": false, "scope": "personal current result state"}` | ✅（模块既有降级口径，非 503） |

**应修 A（读失败路径的同类缺口）**：上述「读失败不 503」的实现里，`_receipt_progress` 只捕获
`HTTPException` 与 `CollaborationStoreCorruptError`；而 `_archived_report_keys_for_view` 在服务端模式下
先调 `collaboration_mod.get_owner(...)`，**它抛的是 `OwnerUnavailableError`（锁超时/读失败；`CorruptError`
只是其子类）**。我用真实的 `BEGIN EXCLUSIVE` 锁住 `collaboration.db` 实测：

- `POST /decisions` → **503**「任务属主状态暂时无法确认…」（写**未**提交，因属主判定在 `write_guard` 之前）；
- 用调用序号注入（`owner_sweep.py`，fail_on=7，server 模式）→ **写已提交、`db_changed=True`，但响应 503**
  （栈为 `_archived_report_keys_for_view ← _receipt_progress ← save_decision`）。
  即**写成功却报 503** —— 违反 D1-76「写已成功，回执必须如实报成功」。
  同一位置在 `e580570` 基线不存在该分支（基线回执直接 `db_mod.get_progress`，无归档读），
  故这是**本任务引入**的新失败面。
  位置：`custom_backend/main.py:2701-2709`（`_receipt_progress` 的 `except` 元组需加
  `collaboration_mod.OwnerUnavailableError`）。

**应修 B（同一根因，非回执）**：`/progress`、`/stage2/queue`、`/export/matrix`、`/coding/queue`、
`team-progress` 在**属主查询本身**失败时返回的是文本 503（`任务属主状态暂时无法确认…`）而不是结构化
`storage_unavailable`；而当属主查询成功、只有归档表坏时才走结构化 503。两者都是 503，D1-32 只要求
「503，不放行」，所以**不算违约**；但交接文档的「端点 × 载荷形状清单」若照作者表写成「一律结构化」
会不准确。**建议**在交接文档写明「属主库不可解析时是该端点既有文本 503」，并把
`_receipt_progress` 的异常口径与主路径对齐。

---

## 5. research-trace 团队场景前提（第 5 项）

作者称 `paths["shared"]` 就是属主库。核验：

- 唯一注册点 `main.py:9179-9181`：`register_research_trace_routes(app, ..., _trace_personal_store,
  _coding_owner_db, ...)`，第 5 参 = `shared_store`，`_coding_owner_db(info)` 返回
  `_screener_db(info, owner_username)`。✅ 前提在**所有**调用路径上成立：`_partition_paths` 是唯一
  构造 `paths` 的函数（`research_trace_api.py:424`），`"shared"` 只在这里赋值。
- legacy 任务 `shared=None`（`_coding_owner_db` 返回 `None`）→ `owner_or_personal = personal`，等价旧口径。✅
- 没有其他调用方传「非属主库」的 `shared`（全仓 grep 仅这一处注册）。✅
- 但我实测一个**语义疑点**：solo/desktop 任务的 `_coding_owner_db` 返回 None（无协作属主），
  此时成员视角不存在；团队任务的 `shared` 恒为属主库。因此作者的过滤对成员视角成立。
  **无新管道**我是认同的——不需 `paths["owner"]` 新键。

一处**建议**：`_current_progress` 在 `archived is None`（归档读失败）时把三段一起置 `available:false`，
但其 `scope` 仍是 `"personal current result state"` 而不是「归档未知」；前端无法区分「库坏了」与
「没有库」。建议补一个 `reason`/`archive_state: "unknown"` 型标记，避免把归档读失败伪装成「无数据」。

---

## 6. D1-73 GRADE（第 6 项）

独立探针（`grade_probe.py`，直接调 `build_sof_table`，不经 HTTP）：

- 受影响行（`review_required=True`）：`["Mortality","3 项研究","","","","","","", "待复核：…（dependent_inputs_undeclared）"]`
  —— 五列降级、总体置信度**全部空串**，Comments 有待复核说明，且**没有 ⊕⊕⊕⊕**（作者不按因子现算）。✅
- 未受影响行：`["Pain（12w）","3 项研究","无降级"×5,"高 ⊕⊕⊕⊕",""]` —— 与 golden 字面量逐字相同。✅
- `assessments` 原值：测试与我的 `eq_probe` 都验证 `final_quality="high"`、五降级/三升级原值保留。✅
- 稿件 GRADE 节：作者用例断言「受影响行前无 ⊕⊕⊕⊕、节内仍有 ⊕⊕⊕⊕（未受影响行）」，我用变异验证（§7 m11c/m11e 变红）。✅

**应修 C（双层防护的判别力问题，非产品缺陷）**：D1-73 由**两层**共同实现——
`main.py` 把 `final_quality/downgrades/upgrades` 置 None（单人 `grade_export:9667` 与团队
`_collect_manuscript_data:11112`），以及 `grade_assessor.build_sof_table` 的 `review_pending` 分支。
实测：**只改一层仍绿**——m11c（只把 `review_pending=False`）→ **红**（`'无降级' != ''` +
稿件里 `⊕⊕⊕⊕ unexpectedly found`）；m11d（只去掉 main.py 的置空）→ **绿**（builder 层的
`review_pending` 仍然挡住现算）；m11e（两层同去）→ **红**。
即 builder 层单独就足以守住 D1-73（这是好的纵深防御），但 `m11`（我最初的「仍渲染置信度」变异，
只把 `certainty_cell` 还原）**绿**，因为它等价于 m11d——builder 层已经在挡。
**建议**：这不构成产品缺陷，但意味着「main.py 置空」这条防线**没有独立用例锁住**（只有双层同去才红）。
若主控希望每层都有判别力，需补一个直接断言 `build_sof_table` 输入被置 None 的用例；若接受纵深防御，
请在报告里写明「单层变异仍绿是等价/纵深，不是缺口」。

---

## 7. S1 补锁的判别力（第 7 项）

我在 b29cfcf 上独立复现作者的双层变异与三种单层方向（`s1_repro.py`、`s1_inner.py`、`s1_detail.py`）：

| 变异 | 锚点 | `-k survives_both_entries` 结果 | 判读 |
|---|---|---|---|
| **双层**：`batch_summary` 去掉 `state!='withdrawn'` ＋ `activate` SELECT 放宽为 `state!='withdrawn'` | `review_imports.py:1341` + `:855` | **红**（`activated_new 1 != 0`，`test_irl_merge_scenarios.py:239` 前的 `:229` 命中） | ✅ 作者声明成立 |
| 双层：`batch_summary` ＋ `activate` SELECT **完全去掉状态过滤** | 同上 + `:855` | **红**（同 `:229`） | ✅ |
| 单层：只放宽 `activate` SELECT 为 `state!='withdrawn'`（= 作者 M4b'） | `:855` | **绿** | ✅ 与作者一致 |
| 单层：只去掉 `batch_summary` 的 withdrawn 过滤（= 作者 M4） | `:1341` | **红**（`:239` `raw_source_records 0` 断言命中） | ✅ 单层也有判别力 |
| 单层：`activate` SELECT 完全去掉状态过滤 | `:855` | **红**（`:229`） | 单层也能红（更强变异） |
| 单层：只放宽 `staged_ids` hold-check 列表（= 复审者 M4b 字面锚点） | `:848` | **绿** | ✅ **行为惰性**（该列表只喂 `_held_batches_for_records`，撤回行不 hold，没有路径通向复活） |
| 复审者 M4c 字面锚点（`_state_of`） | `:884` | 崩红（NameError） | ✅ 确认：`grep -c _state_of coscreen/review_imports.py` = **0**，作者的「无效变异」判断**正确** |

**单层仍绿的真实原因（我做了插桩，不是推断）**：
- 在 `activate()` 的 per-record 循环里插桩（`s1_trace3.py`）：单层放宽后，`records` 选择集里
  **根本没有那条撤回记录**（trace 显示 `records: []`，`members_in_batch` 里有
  `{"id": …, "state": "withdrawn"}`）。原因是该批次的撤回记录已不在 `workflow_import_members`
  的可见目标集里（`record_target`/批次成员解析把它排除），所以在 SELECT 之后就没有到达
  metadata-proposal 门槛。作者说的「内层守卫」方向正确，**具体守卫是成员/目标解析而不是
  proposal 门槛**（我插桩到 proposal 那一行时没有记录进循环）。
- 因此：**「单层仍绿」不是变异没打中**（锚点确实改到了 SQL 文本，且用完全去掉状态过滤的
  更强单层变异可以红），而是**产品里确实还有第二道拦截**。S1 新用例有判别力（双层红）。

**建议**：作者在报告里把「内层守卫」描述为「metadata proposal 门槛」不准确（插桩显示记录未进入
循环）。建议更正为「批次成员/目标解析不把撤回行交给激活循环」，并把这条写进交接文档。

---

## 8. 自造变异（第 8 项，9 个，均不与作者 m1–m5 / mr1–mr3 重样）

驱动：`mutate_reviewer.py`、`mutation_layer_probe.py`、`grade_layers.py`、`s1_repro.py`。
全部在 `git archive` 的代码副本上改、跑、还原。

| # | 变异 | 判定用例 | 结果 |
|---|---|---|---|
| m6 | `get_progress_excluding` 只从 total 排除、**不从各决策计数排除** | `SoloActiveViewTests` | **RED**（1 failed） |
| m7 | `/stage2/queue` 不过滤 | `SoloActiveViewTests` | **RED** |
| m8 | `team-progress` 成员的 **stage1 行**不过滤（只过滤编码/stage2） | `TeamActiveViewTests` | **RED** |
| m9 | `export_coding_long` 忽略 `exclude_keys` | `SoloActiveViewTests` | **RED** |
| m10 | 回执读失败改为 503 | `ReceiptProgressTests` | **RED**（2 failed） |
| m11 | GRADE 受影响行仍渲染置信度（只还原 certainty_cell） | `GradeAffectedRowTests` | **绿**（= m11d，builder 层仍挡——见 §6 应修 C） |
| m12 | research-trace 改回读 personal 库 | `TeamTraceCurrentProgressTests` | **RED** |
| m13 | `/al/stop-certificate/check` 不过滤 | `StopCertificateTests` | **RED** |
| m14 | `/progress.coding` 不过滤 | `SoloActiveViewTests` | **RED** |
| m15 | `coding_export_counts` 忽略 `exclude_keys` | `SoloActiveViewTests or EquivalenceTests` | **RED** |
| m16 | `team-progress` coding 段不过滤 | `TeamActiveViewTests` | **RED** |
| m17 | `team-progress` stage2 段不过滤 | `TeamActiveViewTests` | **RED** |
| m18 | `/progress.stage2` 不过滤 | `SoloActiveViewTests` | **RED** |
| m11c | 只把 `build_sof_table` 的 `review_pending` 置 False | `GradeAffectedRowTests` | **RED**（2 failed） |
| m11d | 只去掉 `main.py` 的置空 | `GradeAffectedRowTests` | **绿**（builder 层兜住） |
| m11e | 两层同去 | `GradeAffectedRowTests` | **RED**（2 failed） |

合计 **13 红 2 绿**（m11 与 m11d 是同一等价面；m11 绿是因为 builder 层单独守住了 D1-73，
已在 §6 说明为「纵深���御，非缺口」，但「main.py 置空」这一层没有独立判别力）。

---

## 9. 503 载荷清单（第 9 项，照抄实际响应 JSON）

单人模式（存储级注入，归档表缺 `report_id` 列）：

```json
GET /api/tasks/{id}/progress
GET /api/tasks/{id}/stage2/queue
GET /api/tasks/{id}/export/matrix
GET /api/tasks/{id}/al/stop-certificate/check
{"detail": {"error_code": "storage_unavailable",
            "message_key": "import_review.storage_unavailable",
            "params": {}, "retryable": true}}
```
```json
GET /api/tasks/{id}/team-progress      （服务端模式，属主与成员同形）
{"detail": {"error_code": "storage_unavailable",
            "message_key": "import_review.storage_unavailable",
            "params": {}, "retryable": true}}
```
```json
coding_result（内部调用，HTTPException）
{"detail": "筛选员决策库暂时无法读取（可能正被其他操作占用），请稍后重试。"}
```
```json
POST /decisions、/stage2/decisions、/title-duplicate-reviews/{id}、/title-duplicate-undo、/import
200 {"saved": true,
     "progress": {…旧口径未过滤快照…},
     "archive_state_unknown": true}
（读成功时不带 archive_state_unknown 字段）
```
```json
GET /trace/summary（成员视角，属主库归档读失败）
200 {"current_progress": {
       "screen":  {"available": false, "scope": "personal current result state"},
       "fulltext":{"available": false, "scope": "personal current result state"},
       "coding":  {"available": false, "scope": "personal current result state"},
       …}}
```
**另记（属主库自身不可解析时）**：`/progress`、`/stage2/queue`、`/export/matrix`、
`/al/stop-certificate/check`、`/team-progress`、`POST /decisions` 返回该端点既有的文本 503
`{"detail": "任务属主状态暂时无法确认（协作库锁定或读取失败），请稍后重试。"}`
（**不是**结构化 `storage_unavailable`）——见 §4 应修 A/B。

---

## 10. 禁改与范围（第 10 项）

| 项 | 核验方法 | 结果 |
|---|---|---|
| `coscreen/db.py` 整文件 | `git diff e580570..b29cfcf -- coscreen/db.py \| wc -l` | **0** ✅ |
| `custom_frontend/` | `git diff … -- custom_frontend/ \| wc -l` | **0** ✅ |
| `WorkflowRuntime.context`、`sync_catalog`（`review_workflow_api.py`）、`_screener_db`（`main.py`）、`sync_shared_articles`（`shared_corpus.py`）、`audit_response`（`analysis_audit_report.py`）、`ensure_analysis_storage`（`analysis_storage.py`） | 用 git `cat-file -p HEAD:<file>` 抽出两版本函数体逐字比对 | **六个全部 SAME** ✅ |
| `main.py` 行尾 | Python 字节计数 `git cat-file -p` | e580570: CRLF 11113 / LF-only **2**；b29cfcf: CRLF 11210 / LF-only **2** ✅（仅 LF 行数不变；CRLF 增加 97 行 = 局部插入） |
| 其余改动文件行尾 | `git ls-files --eol` | 全部 `i/lf w/lf`；仅 `main.py` 为 `i/mixed w/mixed` ✅ |
| 白名单钉集 | `test_scan_dynamic_sql.py` 在真实 repo 上跑 | **25 passed** ✅（在 `git archive` 副本里跑会因无 `.git` 报 1 failed——环境原因，非产品） |

---

## 11. 回归（第 11 项）

逐文件、每文件全新短临时目录，cwd = `D:/rf-irl-scratch/t1/F/review/code`（= b29cfcf）。

| 套件 | 结果 |
|---|---|
| test_irl_active_views.py | **15 passed** |
| test_irl_merge_scenarios.py | **8 passed** |
| test_irl_study_links.py | **33 passed** |
| test_irl_analysis_guard.py | **43 passed** |
| test_irl_remediation_round.py | **20 passed** |
| test_irl_remediation_team.py（`REVIEWFLOW_MODE=server`） | **4 passed** |
| test_r9_l2b_export.py | **13 passed** |
| test_216_team_trace_history.py | **8 passed + 2 subtests** |
| test_trace_migration_shapes.py | **1 passed** |
| test_2_1_5_sof_judgment.py | **25 passed + 6 subtests** |
| test_product_audit_synthesis_report.py | **4 passed** |
| test_r9_l4b_al_contracts.py | **73 passed + 100 subtests**（在 `D:/rf-irl-rev1n` 真实仓库里跑；`git archive` 副本里 9 failed 是缺 docs/工具，环境原因） |
| test_w7_recall_certificate_docs.py | **26 passed**（同上，真实仓库 2:58） |
| test_scan_dynamic_sql.py | **25 passed**（真实仓库；副本里 1 failed 因缺 `.git`） |
| test_w6_openapi_export.py | **15 passed**（真实仓库；副本里 9 error 因缺 `launcher` 模块与仓库根） |

**15/15 全绿**。三个「副本内失败」全部是 `git archive` 导出缺 `.git`/`docs`/`launcher` 的环境原因，
在真实只读副本上重跑全绿；不是产品回归。

---

## 12. 逐条结论（必须修 / 应修 / 建议）

**必须修：0 条。**

**应修：3 条**
1. **A（D1-76 · 回执读失败变 503）** `custom_backend/main.py:2701` `_receipt_progress` 的
   `except (HTTPException, collaboration_mod.CollaborationStoreCorruptError)` 需加
   `collaboration_mod.OwnerUnavailableError`。复现：服务端模式团队任务，`collaboration.db` 被
   `BEGIN EXCLUSIVE` 锁住（或调用序号注入 fail_on=7），`POST /decisions` 在**写已提交**的情况下返回
   503，违反「写已成功、回执必须 200 + `archive_state_unknown`」。证据 `owner_sweep.py`（server 模式
   fail_on=7：`db_changed=True`、status 503）、`lock_probe.py`。
2. **N-1（D1-72 · 漏网的当前数字）** `coscreen/review_imports.py:1421` `screening_total` 未排除归档键；
   归档 A 后 `GET /import-batches/{id}` 仍报 `current_screening_total: 2`，前端 `index.html:6522`
   显示「进入筛选（非重复总数）」。复现：`probe_residuals.py`。建议在 `batch_summary` 里用
   `archived_report_keys_for(属主库)` 排除（读失败按该端点既有 `_storage_unavailable`）。
3. **N-2/N-3（D1-72 · 漏网的当前导出）** `GET /export/highlights` 与 `GET /export/ris` 在归档后仍
   含已归档报告（含其高亮/题录）。复现：`probe_residuals.py`（`has_archived_key=true`）。若产品口径
   认定这两个是「历史读」，请在作者 §2 表显式判定并写明理由；否则按 `/export/matrix` 同款传
   `exclude_keys`。

**建议：5 条**
1. `research_trace_api._current_progress` 归档读失败时 `scope` 仍是 `personal current result state`，
   前端无法区分「库坏」与「无库」；建议加 `archive_state: "unknown"` 或 `reason`。
2. `/evidence-map`（`main.py:9375`）仍按含归档篇的文献集计数（`matrix_sum=2` 而 `/articles`=1）；
   请主控裁定是否属活动视图（`probe_more_views.py`）。
3. `/export/decisions`、`/export/stage2` 仍导出已归档篇的决策行；建议在报告 §2 表显式写「历史读，
   不改」的理由。
4. S1 报告里的「内层守卫 = metadata proposal 门槛」**不准确**；插桩显示撤回记录根本没进入
   per-record 循环（被批次成员/目标解析挡掉）。建议更正措辞。
5. 交接文档的 503 清单需补「属主库自身不可解析 → 各端点既有文本 503（非结构化 `storage_unavailable`）」
   一行，否则与实测不符。

---

## 13. 未验证范围

- 真浏览器/前端渲染（`custom_frontend/` 只读，未跑 Playwright）。`current_screening_total`
  的用户可见性是我按 `index.html:6522` 的静态调用判定，未在浏览器里目视。
- 已冻结快照 / 任务包 `snapshot_ids` 与 `exclude_keys` 的交互（代码上未触碰；`package/export` 内含归档键
  属快照语义，未深究）。
- Table 1（`tables_api._table1_payload`）的 `include_keys` 分支未接线 `exclude_keys`——作者已声明归 B4b-1；
  我未验证 B4b-1 是否收到该待办。
- PRISMA 格与稿件纳入集（B4a/B4b 范围，本任务明确不做）。
- 真实的 SQLite 忙等（>15s timeout）与磁盘 IO 错误（只测了锁与坏结构两种）。

## 清理

删除（显式路径，无通配符）：`D:/rf-irl-scratch/t1/F/review/` 下的
`code`、`base`、`mut`、`mut2`、`mut3`、`mut4`、`mut5`、`mut6`、`mut7`、`mtmp`、`rt`、
`t1`、`p0`、`p1`、`eqfix`、`eqbase`、`xp`、`xp_fix`、`xp_base`、`xpb`、`psolo`、`pteam`、`pop`、
`pown`、`powns`、`powns2`、`pownb`、`pq`、`ptq`、`plc`、`php`、`phpb`、`pmv`、`psq`、
`teqf`、`teqb`、`e2f`、`e2b`、`expfix`、`expbase`、`eqfix`、`eqbase`；
保留：`REVIEW.md`（本文件）、全部探针/变异脚本（`probe_*.py`、`mutate_*.py`、`*_probe.py`、
`owner_sweep.py`、`s1_*.py`、`grade_layers.py`、`eq_probe.py`、`mutate_reviewer.py`、
`run_regressions.sh`）与结果 JSON/日志（`mutation_reviewer.json`、`mutation_layers.json`、
`s1_repro.json`、`s1_inner.json`、`grade_layers.json`、`payload_*.json`、`regression_reviewer.txt`）。
只读副本 `D:/rf-irl-rev1n` 全程零写入（`git status --porcelain` 空），交还主控。

---

# Delta 复核 2（T1-F 第二次小整改，`b29cfcf..b56a079`）

DELTA-2 VERDICT: PASS-with-notes

复审者 oc-ds（异构；作者 g-flash）。受审：分支 `feature/irl-1f-active-views` 的 `08fa418`（三项产品改动）
+ `63d0e66`（二轮用例），并入主线的合并提交 `b56a079`（父 `6d14a66` + `63d0e66`）。
T1-F 自有改动只有 4 个文件（`git diff b29cfcf..63d0e66 --stat`：main.py +35/−8、
review_imports_api.py +11、export.py +12/−2、test_irl_active_views.py +256）；`b56a079` 里其余
17 个文件属于同期并入的别的阶段（B3b-1/B3b-2 等），**不归本轮审**，我只对 T1-F 的 4 个文件判责。
只读副本 `D:/rf-irl-rev1n`（detached @`b56a079`）全程零写入，`git status --porcelain` 为空。

**说明**：作者未把「第二次小整改」写进 `REPORT.md`（主控核实为真，我复核该文件末节仍是第一轮），
所以本节以 diff 与实测为准。

结论：上轮三条应修**全部关闭且实现正确**；`/team-progress` 那处改动**不是越界**（可达，但见 S-2 的
口径说明）；新增 2 条**应修**（都是测试判别力/测试构造，不是主路径产品缺陷）与 3 条建议。

## D2-1. 三条应修的关闭情况（逐条实测）

### ① D1-76：四类写回执在归档键读失败时仍 200 + 写入生效 + `archive_state_unknown`

方法：**两种确定性注入**，都不依赖调用计数（`rec_probe.py`，solo 与 team 各跑一遍）：
- A = 归档表改名重建为缺 `report_id` 列 → `archived_report_keys_for` 抛真实 `ArchiveUnavailable`；
- B = `collaboration_mod.get_owner` 恒抛 `OwnerUnavailableError`（属主不可解析）。

| 回执 | 健康库（读成功） | A 归档表读失败 | B 属主不可解析 | 写入生效 |
|---|---|---|---|---|
| `POST /decisions` | 200，**不带** `archive_state_unknown` | 200 + `true` | 200 + `true` | 是（库内 `RC-C=exclude`） |
| `POST /stage2/decisions` | 200，不带 | 200 + `true` | 200 + `true` | — |
| `POST /title-duplicate-reviews/{id}` | 200，不带 | 200 + `true` | 200 + `true` | 组 → `not_duplicate` |
| `POST /title-duplicate-undo` | 200，不带 | 200 + `true` | 200 + `true` | 组 → `pending` |
| `POST /import` | 200，不带 | 200 + `true` | 200 + `true` | 批次数 2→4 |

solo 与 team 两模式的结果完全一致。**四类回执全部成立**，无一返回 503、无一缺标记。

### 被跳过用例的诊断（`test_receipts_still_200_and_writes_effective`）

我把 `@unittest.skip` 去掉后单跑，**复现了作者说的红**，并定位到根因——**是测试构造缺陷，不是产品缺陷**：

```
E  AssertionError: 503 != 200 : {"detail":"任务属主状态暂时无法确认（协作库锁定或读取失败），请稍后重试。"}
build/tests/test_irl_active_views.py:1271
```

根因（`skip_diag.py` 三变体对照 + `order_trace.py` 调用序）：

- 该用例在「相位 2」把 `flag["fail"]=True` 打开后**从未关掉**，随后改用「归档表读失败」
  （`_break_archive_table`）去做 undo 回执。此时 `get_owner` 仍在抛 `OwnerUnavailableError`，
  undo 路由的**可见性层**（`require_user → _task_visible_to`）先于回执的归档读失败，
  全局处理器返回字符串 503。
- 三变体实测：
  - V1（作者原序列，flag 仍 armed）→ 503 字符串（= 失败点）；
  - V2（先 `flag["fail"]=False`，再 break 归档表，再 undo）→ **200 + `archive_state_unknown: true`**；
  - V3（新组：break 归档表下 decide 再 undo）→ decide 200+true、undo 200+true。
- 调用序（`order_trace.py`，team 模式，健康库）：`decision` 7 次 `get_owner`（第 7 次就是
  `_archived_report_keys_for_view ← _receipt_progress`），`tdup_decide`/`tdup_undo` 各 3 次
  （第 3 次即回执的归档读）。所以「undo 的归档读位置在 ≤6 次内、延迟注入打不中」的说法
  **不成立**——第 3 次就是它；打不中的原因是 flag 未撤。

**结论：产品侧无缺陷；该用例应改写为确定性版本**。要点（三条，任选其一即可，推荐第 1 条）：
1. **只注入一种失败、一种回执一段**：回执类用例统一用 A（`_break_archive_table` + 健康 `get_owner`），
   不要在同一个 `with` 里既 arm `get_owner` 又 break 归档表；把「属主不可解析」单独放一个用例，
   且只断言**回执 200 + 标记**（不要求 undo 走这条路，因为可见性层先失败是既有行为）。
2. 若保留 flag 式注入，`_owner_broken(..., "raise")` 的 `finally` 里必须 `state["fail"]=False`（或在
   切到 A 之前显式撤 flag）。当前实现没有这一步。
3. undo 回执的确定性注入应直接 patch `review_corrections.archived_report_keys_for` 抛
   `ArchiveUnavailable`（精确到回执的归档读），而不是靠 `get_owner` 的调用序号——后者一定会先撞上
   可见性层的那两次调用。

### ② `current_screening_total` 归档后与 `/articles` 一致

`close_probe.py`（独立于作者用例）：`before` 2/2 → `after_archive` **1/1**（与 `/articles` 相同）→
`after_restore` 2/2。作者用例（`ScreeningTotalTests`）断言同一个等式，变异 n1 变红，判别力成立。

### ③ `/export/ris`、`/export/highlights` 排除归档 + restore 复原 + 读失败同形

`close_probe.py` 三时点：

| 时点 | articles | current_screening_total | RIS 含归档键/标题 | 高亮含归档键/原文 | 保留篇仍在 |
|---|---|---|---|---|---|
| 归档前 | 2 | 2 | 是/是 | 是/是 | 是 |
| 归档后 | 1 | 1 | **否/否** | **否/否** | 是 |
| restore 后 | 2 | 2 | 是/是 | 是/是 | 是 |

读失败形状与 `/export/matrix` **完全同形**（结构化 `storage_unavailable`），`/import-batches/{id}`
也是同形。空排除集的等价性我也补了（`equiv_ris.py`）：`export_articles_ris` 三种调用
（缺省 / `exclude_keys=set()` / `None`）sha256 完全相同；`export_highlights_markdown`
（缺省 vs `set()`）也相同。

## D2-2. 503 形状事实表（交接文档用；照抄实际载荷）

注入两种，均为真实存储级/依赖级失败，覆盖 T1-F 触及的全部读端点 + 四类回执（`shape_table.py`）：

| 端点 | 失败点 = 属主不可解析（`OwnerUnavailableError`） | 失败点 = 归档表读失败（`ArchiveUnavailable`） |
|---|---|---|
| `GET /progress` | 503 **字符串** `任务属主状态暂时无法确认（协作库锁定或读取失败），请稍后重试。` | 503 **结构化** `{"error_code":"storage_unavailable","message_key":"import_review.storage_unavailable","params":{},"retryable":true}` |
| `GET /stage2/queue` | 同上（字符串） | 同上（结构化） |
| `GET /team-progress` | 同上（字符串） | 同上（结构化） |
| `GET /al/stop-certificate/check` | 同上（字符串） | 同上（结构化） |
| `GET /export/matrix` | 同上（字符串） | 同上（结构化） |
| `GET /export/ris` | 同上（字符串） | 同上（结构化） |
| `GET /export/highlights` | 同上（字符串） | 同上（结构化） |
| `GET /coding/queue` | 同上（字符串） | 同上（结构化） |
| `GET /articles` | 同上（字符串） | 同上（结构化） |
| `GET /import-batches/{id}` | 同上（字符串） | 同上（结构化） |
| `GET /export/decisions` | 同上（字符串） | **200**（不读归档键，见下表） |
| `GET /export/stage2` | 同上（字符串） | **200**（同上） |
| `GET /trace/summary` | 503 字符串（同全局处理器） | **200 降级**：`current_progress.screen/fulltext/coding` 三段 `{"available": false, "scope": "personal current result state"}` |
| `coding_result`（内部） | **200**（`ctx.owner_db` 由调用方给定，不走 `get_owner`；归档读成功） | 503 字符串 `筛选员决策库暂时无法读取（可能正被其他操作占用），请稍后重试。` |
| 四类写回执 | 200 + `archive_state_unknown: true`（写已提交；属主失败在**提交后**才发生时才成立；若属主失败发生在提交前，端点为 503 且未写入——见 D2-3 建议 S-1） | 200 + `archive_state_unknown: true` |

与作者报告的说法一致：**完整 HTTP 栈下，属主解析在路由体内先于辅助失败，得到全局处理器的字符串 503；
辅助的结构化译码只在「归档表读取本身是第一个失败点」时生效**。我独立复现，确认这一事实。

补充两条**实测出来的边界**（作者报告未写）：
- **`GET /trace/summary` 在属主不可解析下是 503 字符串**——因为 `context()` 里 `authorize_task → _task_visible_to`
  先失败；作者 §「trace 降级」的说法只在「归档表读失败、属主可解析」时成立。
- **`coding_result` 在属主不可解析下返回 200**（归档读成功、队列未过滤到空）；只有归档表读失败才 503。

## D2-3. `/team-progress` 那处改动是否越界

改动：`main.py:3859` 把「`list_participant_ids` 抛 `OwnerUnavailableError`」分支从
`HTTPException(503, "任务参与者状态暂时无法确认，请稍后重试。")` 改成结构化 `storage_unavailable`。

**可达性实测（`team_branch.py`，确定性 patch）**：
- `list_participant_ids` 抛 `OwnerUnavailableError` → **503 结构化**（该分支命中）；
- `list_participant_ids` 抛 `CollaborationStoreCorruptError` → 503 字符串（`raise` 交全局处理器，符合原设计）；
- `_coding_owner_db` 抛 `OwnerUnavailableError` → 503 结构化（第二处 except）。

即：该分支**可达**，而且改动确实改变了这个端点一种既有错误形状（字符串 → 结构化）。
在完整 HTTP 栈中，`/team-progress` 最常见的属主失败发生在更早的 `get_owner(store, ...)`（第 3 行），
那里仍是字符串 503；所以表面上「看不出来」，但用依赖级注入可以确认分支可达。

**建议：保留，但要在交接文档写明这是 D1-74/D1-77 范围内的第三种形状差异**。理由是：
① 它让同一端点「归档表读失败」与「参与者列表读失败」两种同为存储故障的形状一致（都是结构化），
   减少前端要处理的分支；② 它只影响一个服务端模式端点的罕见路径，不改任何正常路径；
③ 若要还原，只需把这两行改回字符串——但那样该端点内部就有两种形状（`_coding_owner_db` 分支结构化、
`list_participant_ids` 分支字符串），更难交接。**若主控坚持 D1-74「沿用各模块既有形状」，则应还原
这一处（1 行）并把结构化限制在「归档表读失败」**——这是主控的取舍，不是缺陷。

## D2-4. 变异（10 个：5 个针对本轮新代码 + 5 个上轮复跑）

驱动 `mutate_delta2.py`（每变异在 `git archive b56a079` 的独立副本上改、跑、丢弃）。

| # | 变异 | 判定用例 | 结果 |
|---|---|---|---|
| n1 | `current_screening_total` 不过滤（`if False`） | `ScreeningTotalTests` | **RED** |
| n2 | `/export/ris` 忽略 `exclude_keys` | `CurrentExportTests` | **RED** |
| n3 | 辅助不译 `OwnerUnavailableError`（去掉异常元组里的它） | `OwnerUnresolvableTests or ReceiptProgressTests` | **绿** ⚠ 见下 |
| n4 | 回执遇 `HTTPException` 直接重抛（= 回执 503） | `ReceiptProgressTests/ImportReceiptTests/StopCertificateTests` | **RED** |
| n5 | `/export/highlights` 忽略 `exclude_keys` | `CurrentExportTests` | **RED** |
| r-m6 | 初筛只排 total 不排各决策计数 | `SoloActiveViewTests` | **RED** |
| r-m7 | `/stage2/queue` 不过滤 | `SoloActiveViewTests` | **RED** |
| r-m10 | 回执读失败改 503 | `ReceiptProgressTests` | **RED** |
| r-m13 | 召回证书不过滤 | `StopCertificateTests` | **RED** |
| r-m14 | `/progress.coding` 不过滤 | `SoloActiveViewTests` | **RED** |

### n3 仍绿——是**测试缺口**（应修 S-1），不是等价变异

我直接构造判别探针（`one6.py`，`/progress` 第 3 次 `get_owner` 失败，即 `_archived_report_keys_for_view`
那次）：
- 原版：`503 structured:storage_unavailable`；
- **n3 变异体：`503 string`**。

即 n3 **有真实行为差异**，但没有任何用例锁住它——现有用例对属主不可解析只断言
`assertIsInstance(detail, str)`（`OwnerUnresolvableTests::test_read_endpoints_structured_503`
名字叫 structured，实际断言的是 **string**），因此变异存活。作者这一轮新增的「辅助统一译码」
（应修 A 的产品侧修复）**没有判别力用例**。
**应修 S-1**：把该用例改成两种失败点分别断言——归档表读失败 → `detail` 是 dict 且
`error_code == "storage_unavailable"`；属主解析失败（`get_owner` 抛）→ 断言**至少一种读端点**
返回结构化（用「让 `get_owner` 只在辅助那次调用抛」的确定性注入，即我 `one6.py` 的做法），
或明确记录「属主解析失败走全局字符串 503，辅助译码无独立用例」并把它写进交接文档的未覆盖项。
顺带：该用例名与断言矛盾（`structured_503` 里断言 `isinstance(detail, str)`），建议改名。

## D2-5. 导出端点全表（本轮由我补写；作者两轮都没写）

在 `b56a079` 上实测（`export_sweep2.py`）：归档一篇同时具备「初筛+复筛纳入、编码值、编码备注、
高亮、可见标题」的报告后，逐个端点检查是否仍含 `ES-A` / 归档高亮原文 / 归档编码备注。

| 端点 | 数据来源 | 排除已归档？ | 判定 / 理由 |
|---|---|---|---|
| `GET /export/matrix` | `coding_matrix_table`（编码队列∪有值） | **是** | 第一轮已修 |
| `GET /export/ris` | `list_articles` + decisions 表 | **是** | 本轮已修；空集等价性已验 |
| `GET /export/highlights` | `list_highlights` + 标题表 | **是** | 本轮已修；空集等价性已验 |
| `POST /tables/characteristics` | `coding_matrix_table(include_keys=…)` | **否** | 实测含归档键。`include_keys` 分支未接 `exclude_keys` —— **归 B4b-1**（作者 docstring 已写明接线点是 `tables_api._table1_payload`） |
| `GET /evidence-map` | `list_articles`（非重复） | **否** | 实测 `matrix_sum=2` 而 `/articles=1` —— **归 B4b-1** |
| `GET /export/decisions` | decisions 表全量 | **否** | 实测含归档键。**判定为历史读**（已作决策的完整清单），建议交接文档显式写明；若按当前口径则同款一行接 `exclude_keys` |
| `GET /export/stage2` | stage2_decisions 表全量 | **否** | 同上（历史读） |
| `GET /import-batches/{id}/export` | 批次全部源记录（含 withdrawn） | **否** | 实测含归档键。**历史读**（批次审计导出含撤回原文是设计意图），不改 |
| `GET /title-duplicate-reviews/export` | `title_duplicate_reviews` 全量 | 否 | 历史读，不改 |
| `GET /ai-suggestions/export` | `ai_suggestions`（actor 私有） | 否 | 审计读，不改 |
| `GET /report-evidence/export` | 属主库 report-evidence 状态 | 否 | 关系/证据状态导出，历史读，不改 |
| `GET /appraisal/export` | appraisal 状态 | 否（本次 400 因未配工具） | 历史读，不改 |
| `GET /import-review/ai-assist/audit/export` | 导入 AI 审计 | 否 | 审计读，不改 |
| `GET /protocol/export` | 任务方案 JSON | 不适用 | 无文献行集合 |
| `GET /analysis/grade/export` | grade_assessments | 不适用 | 按分层渲染，不按文献集合（D1-73 另管） |
| `GET /analysis/runs/{run_id}/export` | 冻结的分析运行 | 不适用 | 快照读 |
| `GET /analysis/risk-of-bias/v2/shared/runs/{run_id}/export` | 冻结共享运行 | 不适用 | 快照读 |
| `POST /trace/exports/preview` / `POST /trace/exports` | 研究轨迹事件 | 不适用 | 轨迹事件（含 control 事件），不是文献行集合（本次预检 422 因参数） |
| `POST /fulltext/archive-export` | 全文归档包 | 不适用（本次 0 条） | 附件包 |
| `POST /package/export` | 任务包 zip（含 `db/*.db`） | **否** | 实测包内 db 含归档键 —— **快照语义，不应改** |
| `GET /prisma-metrics` | PRISMA 计数 | 否 | 实测 `records_screened=2` —— 归 **B4a**（主控已裁定） |

**结论**：活动/当前导出的四路（matrix、ris、highlights、counts）已全部排除；`decisions`/`stage2`
两路是历史读，本报告显式列出并建议在交接文档写清；`tables/characteristics` 与 `evidence-map`
归 B4b-1；`package/export` 是快照不改。

## D2-6. 禁改与范围核验

| 项 | 方法 | 结果 |
|---|---|---|
| `coscreen/db.py` 整文件 | `git diff b29cfcf..b56a079 -- coscreen/db.py \| wc -l` | **0** ✅ |
| `custom_frontend/` | `git diff b29cfcf..63d0e66 --stat -- custom_frontend/` | **0 行** ✅ |
| `main.py` 仅 LF 行 | Python 字节计数（`git cat-file -p`） | b29cfcf CRLF 11210 / LF-only **2**；63d0e66 CRLF 11231 / LF-only **2**；b56a079 CRLF 11250 / LF-only **2** ✅ |
| 六个禁改符号函数体 | `git cat-file` 抽体逐字比对 b29cfcf vs b56a079 | `_screener_db` / `WorkflowRuntime.context` / `sync_catalog` / `sync_shared_articles` / `audit_response` / `ensure_analysis_storage` **全部 SAME** ✅ |
| 全局处理器 `_collaboration_owner_unavailable_handler` | 两版本函数体逐字比对 + diff 关键字 | **SAME**（作者曾越界改过、已还原：`b29cfcf` 与 `63d0e66` 均为 `任务属主状态暂时无法确认…` 字符串信封，函数体 1351 字节逐字相同）✅ |
| 改动文件行尾 | `git ls-files --eol` | `main.py` = `i/mixed w/mixed`；其余 4 个 T1-F 文件 `i/lf w/lf` ✅ |
| 全库 mojibake | `tools/mojibake_scan.py <tree>` | **564 文件，0 命中** ✅ |
| 白名单钉集 | `test_scan_dynamic_sql.py` 在 rev1n 真仓库跑 | **25 passed** ✅ |

## D2-7. 回归（14 个指定套件）

逐文件、各用全新短临时目录（`regression_delta2.txt`）。前 11 个在 `git archive b56a079` 全树副本里跑；
后 3 个依赖 `.git`/`docs`/`launcher`，在只读副本 `D:/rf-irl-rev1n` 里跑。

| 套件 | 结果 |
|---|---|
| test_irl_active_views.py | **18 passed + 1 skipped + 2 subtests**（跳过即本节诊断的那条） |
| test_irl_merge_scenarios.py | **8 passed** |
| test_irl_identity_occurrences.py | **24 passed** |
| test_irl_import_entries.py | **5 passed** |
| test_import_review_actions.py | **13 passed** |
| test_r9_l2b_export.py | **13 passed** |
| test_r9_l3_import_undo_files.py | **10 passed** |
| test_irl_remediation_team.py（server） | **4 passed** |
| test_216_team_trace_history.py | **8 passed + 2 subtests** |
| test_s2_trace_prepared.py（server） | **8 passed + 7 subtests** |
| test_irl_no_mojibake.py | **5 passed** |
| test_r9_l4b_al_contracts.py | **73 passed + 100 subtests** |
| test_scan_dynamic_sql.py | **25 passed** |
| test_w6_openapi_export.py | **15 passed** |

**14/14 全绿**（1 skipped 见 D2-1）。

## D2-8. 逐条结论

**必须修：0 条。**

**应修：2 条**
1. **S-1（测试判别力 · D1-76 应修 A 无独立用例）**：辅助把 `OwnerUnavailableError` 译成结构化 503
   这条产品修复**没有判别力用例**——变异 n3（去掉异常元组里的 `OwnerUnavailableError`）**全绿**，
   而 `one6.py` 证明它在 `/progress` 第 3 次 `get_owner` 失败时确实从 `structured` 变 `string`。
   位置：`build/tests/test_irl_active_views.py` 的 `OwnerUnresolvableTests::test_read_endpoints_structured_503`
   （名字说 structured、实际断言 `assertIsInstance(detail, str)`）。
2. **S-2（被跳过的用例必须改写，不能只留 skip）**：`test_receipts_still_200_and_writes_effective` 的
   红色是**测试自身把 `get_owner` 的失败 flag 留在 armed 状态**后去走归档表注入（V1/V2 已复现与复原）。
   四类回执在产品上全部成立（D2-1 表）。必须按 D2-1 的三点改写并取消 skip，否则 D1-76 的团队模式
   **属主**失败路径在正式套件里是零覆盖（现有 `ReceiptProgressTests`/`ImportReceiptTests` 只覆盖
   **归档表**失败）。

**建议：3 条**
1. **S-3**：`/team-progress` 的 `list_participant_ids` 分支改为结构化（可达，实测）改变了该端点一种既有
   形状；建议保留（理由见 D2-3），但交接文档须写明这第三种形状；若主控按 D1-74 要求「沿用既有形状」，
   还原 1 行即可。
2. **S-4**：交接文档的 503 清单按 D2-2 的**两种失败点**分列（属主不可解析 → 字符串；归档表读失败 →
   结构化），并补两条边界：`/trace/summary` 在属主不可解析下是 503 而非降级；`coding_result` 在属主
   不可解析下是 200。
3. **S-5**：`/export/decisions`、`/export/stage2` 应显式定性为「历史读、不排除」并写进交接文档
   （两轮报告都没提，容易被下一位复审者当成漏网）。

## D2-9. 未验证范围

- 真浏览器/前端渲染（`custom_frontend/` 只读、未跑 Playwright）；`current_screening_total` 的用户可见性
  按 `index.html:6522` 的静态调用判定。
- 真实 SQLite 忙等 >15s、磁盘 IO/ENOSPC（只测了锁（`BEGIN EXCLUSIVE`）、坏表结构、依赖级注入三种）。
- 任务包 `snapshot_ids` / 冻结快照与 `exclude_keys` 的交互（`package/export` 含归档键属快照语义，只记录）。
- `tables/characteristics` 的 B4b-1 接线（未验 B4b-1 任务书是否收到该待办）。
- `b56a079` 里同期并入的 17 个非 T1-F 文件（B3b-1/B3b-2 等）——不在本轮范围，未审。

## Delta-2 清理

删除（显式路径、无通配符）：`D:/rf-irl-scratch/t1/F/review2/` 下的全树代码副本
（`build`、`coscreen`、`custom_backend`、`custom_frontend`、`docs`、`out`、7 个文档/元数据文件）
与运行目录 `ds1`…`ds15`、`n3mut`；以及 `D:/rf-irl-scratch/t1/F/review2_code`、
`D:/rf-irl-scratch/t1/F/review2_mut`、`D:/rf-irl-scratch/t1/F/review2_tmp`、
`D:/rf-irl-scratch/t1/F/review2_rt`。清理后 `review2/` 205 KB（仅探针脚本与结果）。
保留：`rec_probe.py`、`owner_sweep2.py`、`order_trace.py`、`skip_diag.py`、`team_branch.py`、
`close_probe.py`、`equiv_ris.py`、`shape_table.py`、`export_sweep2.py`、`fail7_probe.py`、
`one6.py`、`read_sweep.py`、`mutate_delta2.py`、`run_regressions.sh` 与全部结果
（`rec_solo/team.json`、`sweep_team.json`、`order_team.json`、`skip_diag.out`、`team_branch.out`、
`close_probe.out`、`shape_table.out`、`export_sweep2.out`、`mutations_delta2.json`、
`regression_delta2.txt`）。D 盘余量 12 GiB → 9.4 GiB（其他会话持续占用）。只读副本
`D:/rf-irl-rev1n` 零写入（HEAD 仍 `b56a079`，`git status` 空）。
