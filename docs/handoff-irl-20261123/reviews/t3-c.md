# T3-C 限时再复审 · 检索质检 M1–M4 整改提交 `8bfcebad`

- 复审对象：只读检出 `D:/rf-irl-rev3c`，detached @ `8bfcebad`（`fix(irl-3): 整改检索质检两个阶段的独立复审发现`，10 文件 +1045/−170）
- 复审方式：全部结论由本轮独立实测；未采信作者 `t3/C/REPORT.md` 与主控验证摘要
- 依据：`t3/A/REVIEW.md`（FAIL）、`t3/B/REVIEW.md`（FAIL）、`t3/00-recon/DESIGN.md`、任务书 `08-search-quality-backend.md`、`LEDGER.md` D3-1..23
- 变异副本：`D:/rf-irl-scratch/t3/C/review/mut/`（`git archive HEAD` 展开，非 `.git` 副本）
- 探针：`D:/rf-irl-scratch/t3/C/review/probe/p1..p10*.py`；变异驱动：`D:/rf-irl-scratch/t3/C/review/mutate.py`（15 个 case）
- 只读树 `git status --porcelain` 全程为空；临时数据只在 `t3/C/review/` 下的隔离目录

---

## 一、结论

`VERDICT: FAIL`

两阶段 12 条发现（A 的 F-1..F-7、B 的 F1..F5）**逐条实测全部关闭**（A 的 7/7、B 的 5/5），四类变异防线（赎回路径、跨类型、告警降级、回复归属、游标绑定、帽子校验）均能变红。但本轮整改**引入了 1 条新的 FAIL 级回归**（策略库备份文件名冲突导致该任务**所有**写路径永久 503，且既有 `.bak` 残缺时同样锁死），另有 1 条"绝不 500"缺口（`export_bytes` 非整数 → 500）与 1 条分子仍可被任意抬高的残余（D3-16 字面合规、但击穿任务书 §1 的不变式）。

---

## 二、第一阶段（`t3/A/REVIEW.md`）发现逐条关闭状态

| 编号 | 原判定 | 本轮实测 | 状态 |
|---|---|---|---|
| **F-1** 基准条目自身 DOI/PMID 可自证，`not_matched→matched` | FAIL | 自造两条**完全未出现**在导出里的条目（DOI `10.8888/ghost`；另一条 `10.9999/unrelated2`）。确认适用后 `hit_ratio=0/2`；用条目自身 DOI 提交 `matched` → **400 `evidence_required` + `params.reason=identifier_mismatch`**，`hit_ratio` 仍 `0/2`。`not_matched→matched` 在指定场景被拒。 | **已关闭**（但见 N3 残余） |
| **F-2** 任何解析告警都降 partial | FAIL | 用**真实解析器告警**（RIS 第 1 条 `AN` 为自由文本 → "来源键…已回退为自动生成键"）：`completeness=complete`、`ratio_kind=confirmed`、`result_set_incomplete=false`，真漏项仍 `not_matched`，告警以 `search_quality.parse_warning` 如实附带。真截断（末条缺 ER）仍 `partial` + `lower_bound`。`_is_truncation_warning` 只认 `缺少结束标签 ER` / `出现新的 TY 标签`（`search_quality.py:799-806`）。 | **已关闭** |
| **F-3** 非整数 id/offset → 500 | 须修 | `strategy_id/set_id/set_revision/snapshot_id = "abc"` → 400 `benchmark_items_invalid`；`"1.5"`、`true`、`[1]` 同样 400；游标内 `offset:"abc"`/`run_id:null`/`revision:"x"`/`offset:1.5`/非 dict → 409 `stale_cursor`；`%%%bad` → 409。 | **已关闭**（`export_bytes` 见 N2） |
| **F-4** 列表游标不绑修订 | 须修 | `next_cursor` 已是非纯数字不透明串；第 2 页 `200 [2,1]` 正常；`PUT` 集合后旧游标 → **409 `stale_cursor`**；新增运行后运行列表旧游标 → **409**。三处列表（sets/runs/press-reviews）同一套 `_paged_offset`。 | **已关闭** |
| **F-5** 同 DOI/PMID 跨类型自动 matched | 须修 | THES 条目 vs JOUR 记录：同 DOI → `ambiguous/type_conflict`；同 PMID → `ambiguous/type_conflict`。类型冲突已置于全部强标识短路之前（`search_quality.py:222-227`）。 | **已关闭** |
| **F-6** 100–101 MiB 的 413 信封矛盾 | 须修 | 端点路径（100MiB+4KB）→ 413，`error_code=export_too_large`、`message_key=search_quality.export_too_large`（恒 `"search_quality."+code`）；用例断言了响应体。415 走 `export_unreadable`。 | **已关闭** |
| **F-7** 空断言 / 名不符实 | 须修 | 全仓 `test_irl3_*.py` 已无 `assertIn(...,(200,400))`；`test_matched_with_benchmark_own_doi_is_rejected` 真断言 400 + 分子不变；变异 f1 使其变红。 | **已关闭**（`test_irl3_terms.py:411-412` 另有自反断言，见 N4） |
| **S-1** pending 与 §5.4 矩阵文字 | 建议 | `pending` 保持"桶数之和"（D3-12/D3-21 裁定），`compute_summary` docstring 写明；口径未变。 | 按裁定接受 |
| **S-2** unknown+ambiguous 双计 | 建议 | 新增 `pending_distinct`。自测：1 条目（`unknown` 且 `ambiguous`）→ `pending=2, pending_distinct=1`。 | **已关闭** |
| **S-3** 升级无备份 | 建议 | 正常路径已留 `.bak-v1` 且 SHA-256 与升级前源文件一致、meta 三键留痕（详见 §四）。**但异常路径引入回归，见 N1**。 | **部分（正常路径关，异常路径开）** |
| **S-4** 测试写共享目录 | 建议 | 五个 `test_irl3_*.py` 的 `BASE` 均为 `RF_IRL3_SAMPLES` 或各测试自己的 `fixture.name/samples`；全仓无 `rf-irl-scratch` 硬编码。 | **已关闭** |
| **S-5** legacy 409 码与 DESIGN 不符 | 建议 | 代码保留 `legacy_owner_unset` 分支；实际 server 模式无属主任务仍由 `main.py` 中间件给 `collaboration_owner_unset`。按 D3-20 改设计文字、不改代码。 | 按裁定接受（文档项） |
| **S-6** `_raw_pmid_candidates` 死代码 | 建议 | `grep` 0 命中（与 `_benchmark_evidence_values` 一并删除）。 | **已关闭** |
| **S-7** capabilities 缺 `store_schema` | 建议 | `GET capabilities` 返回 `store_schema`（新库 3；未升级 v1 库返回 1）。 | **已关闭**（detail 端点仍无，见 N6） |

**A 阶段：FAIL 级 7/7 关闭；建议 7 条中 5 条关闭、2 条按裁定接受、1 条（S-3）异常路径见 N1。**

## 三、第二阶段（`t3/B/REVIEW.md`）发现逐条关闭状态

| 编号 | 原判定 | 本轮实测 | 状态 |
|---|---|---|---|
| **F1** `variants` 跨进程顺序不定 | FAIL | 自写子进程脚本 × 6 个 `PYTHONHASHSEED`（0/1/7/4242/99991/31337），同一含"两条 df 并列 + 同一短语两个缩写 + 三缩写"的语料：**6 份输出逐字节相同（unique=1）**，全部行的 `variants == sorted(variants)`。排序变异（`f1_variants_unordered`）→ 2 例变红。 | **已关闭** |
| **F2** 缩写定义式在真实散文中失配 | FAIL | `"The role of self-regulated learning (SRL) in MOOCs. Effects of cognitive load (CL) on learning."` → `{SRL: self regulated learning, CL: cognitive load}`；`"In this study, … (SRL) … Cognitive load (CL) …"` 同样正确；超长前缀被裁到 ≤4 实词。端到端：两篇文档（1 篇只有 `SRL`）→ `self regulated learning` 的 `document_count=2`、`variants=['SRL']`、`abbreviation=true`。 | **已关闭** |
| **F3** 评审人可覆盖作者 `response` | FAIL | 两账号真实走查：评审人置 comment → 作者写回复（200，`response_by=author`）→ 评审人再 PUT 覆盖 → **403 `not_review_owner` + `reason=response_owned_by_author`**，回读原文仍是"author reply"；作者可再改自己的回复（200）。同一矩阵另测：作者改评审人检查项 → 403 `author_response_only`；作者改 comment → 403；作者 submit 同行 → 403 `author_cannot_submit`；作者自提同行 → 409 `peer_requires_other_user`；无关用户 GET/PUT → 403 `task_forbidden`；成员改策略 → 403。 | **已关闭** |
| **F4** 转译器派生警告恒 `1:1` | 须修 | `cancer[mh] AND 2010:2020[dp]` → `mesh_unmapped_semantics` 报 **1:7**（`[mh]` 真实起列）；`x AND cancer[mh] AND y[mh]` → 1:13；`cancer AND heart[mh] AND lung[mh]` → 1:17；`line_text` 同步。 | **已关闭** |
| **F5** 确定性测试不足 | 须修 | 新增 `subprocess × 4 seed` 逐字节对比用例，以及并列/多缩写夹具；两处排序变异（`f1_variants_unordered`、`f2m2_no_suffix_resolve`）均变红。 | **已关闭** |
| 建议·全角括号 | 建议 | `（cancer AND therapy）` → `fatal=false`（等效处理）；`cancer AND（therapy` → `unbalanced_parentheses` 1:11（全角左括号按半角等效，长度不变故偏移仍实指）；能力位 `limits.fullwidth_parentheses="equivalent"` 全方言可见（D3-17）。 | **已关闭** |
| 建议·hits 截断 | 建议 | 新增 `source_hits_total` / `missing_hits_total`（落 `variants_json` 新键，旧行回读兼容）。 | **已关闭** |

**B 阶段：FAIL 级 3/3、须修 2/2、建议 2/2 全部关闭。**

---

## 四、回归面（此前通过、整改后不得破坏）

| 检查 | 实测 | 结论 |
|---|---|---|
| 回测不写活动筛选与 PRISMA | `test_quality_run_does_not_touch_screening_or_prisma` 绿；**两处自造变异**：①在 `create_run` 里往任务目录写 `tamper-prisma.txt` → 目录指纹断言失败（1 failed）；②在 `create_run` 里调 `coscreen.db.upsert_articles(None, [])` → 负向哨兵触发（**19 failed**，含 NoScreeningWrites）。 | 防线真实可失败 |
| 10 项夹具 `7/8` | 自写脚本独立重建（条目/导出均为本轮自写，未复用测试常量）：`matched=7, eligible=8, not_matched=1, ambiguous=0, ineligible=1, unknown=1, not_evaluable=0, pending=1, pending_distinct=1, hit_ratio="7/8", ratio_kind=confirmed`，逐篇 reason（`pmid_equal/doi_equal/report_id_equal/title_author_year_match`）与设计一致；`issues=[]`。 | 一致（D3-12/21 口径） |
| 权限矩阵 | 属主读 200 / 写 201；持 grant 参与者读 200 / 写 403 `write_forbidden`；无关用户读 403 `task_forbidden` / 写 403；单人任务 `peer_review=false`；桌面模式（无 `REVIEWFLOW_MODE`，无属主）写 201、`actions.write=true`。 | 通过 |
| 上传限制 | `.pdf` → 415 `export_unreadable`；101 MiB → 413（中间件）；100MiB+4KB → 413 `export_too_large`；`test_upload_security_regression` 50 passed。 | 通过 |
| SQL 参数绑定 | `search_quality.py`/`search_quality_api.py`/`search_query_lint.py` 无 `execute(f"...")`/`.format(`/`% (`；`test_scan_dynamic_sql` **25 passed**（白名单 1 行 re-key 与钉集同步）。 | 通过 |
| CSV 导出公式注入 | 条目 `report_id="=cmd|calc"` → 导出单元格 `'=cmd|calc`，BOM 存在，9 列表头不变。 | 通过 |
| 附录无回执 = 基线逐字节 | 同一含 2 条 final 策略的库：新代码 156 B，基线 `3083689` 代码（删质检表、marker 置 1 后只读打开）156 B，**完全相等**；有回执时含 `### 复核回执（版本 1）`、`未完成项：`，版本取回执绑定版本。 | 通过 |
| `custom_backend/main.py` | 相对基线 `7 + / 0 -`；新增 7 行全部 CRLF（保持混合行尾）；无整文件行尾翻动；`_task_visible_to` **定义未编辑**（仅作工厂参数出现在 3 行注册/调用处，定义行仍在 2794）。 | 通过 |
| OpenAPI 与路由一致 | `test_w6_openapi_export` **15 passed**；本提交对 `docs/openapi.json` 只有 +2 行。 | 通过 |
| 静态闸门 | `test_216_entrypoint_coverage` 8 passed、`test_216_team_entry_static_gate` 5 passed。 | 通过 |

---

## 五、存储升级（1→3）三条路径实测

策略库 `SCHEMA_VERSION=3`；`_SCHEMA` 相对 `b6dfc01e` 仅追加 `search_quality_run_records` + 索引（+11 行）。

### 路径 ① 旧 v1 库（有 1 行策略数据）→ 首次写前升 3

| 检查 | 结果 |
|---|---|
| 只读打开（`readonly=True`） | 质检表 **0 张**新增；文件 SHA-256 与 size 不变；**不产生 `.bak`** |
| 首次可写打开 | `PRAGMA schema_version` **+23**；marker `1 → 3`；10 张 `search_quality_*` 表全部就位（含 `search_quality_run_records`） |
| 升级前备份 | `search_strategies.sqlite3.bak-v1` 存在，**SHA-256 == 升级前源文件**；meta 记录 `schema_backup_path/sha256/from_version=1` |
| 数据保留 | 既有策略行 1 行仍在 |
| 二次可写打开 | `schema_version` 增量 **0**、size 增量 **0**（零 DDL 写）；不新增 `.bak` |

### 路径 ② 开发中间态 v2 库（用 `b6dfc01e` 代码真实建库，9 张质检表、marker=2、无 run_records）

| 检查 | 结果 |
|---|---|
| 旧代码建库 + 写入 1 策略 + 1 基准集 | rc=0，marker=2，9 张质检表，`search_quality_run_records` 不存在 |
| 新代码只读打开 | marker 仍 2；SHA-256/size 不变；不产生 `.bak` |
| 新代码首次可写 | marker `2 → 3`；`search_quality_run_records` 建好；`.bak-v2` 存在且 SHA-256 == 升级前；**数据零丢失**（strategy/sets/revisions 行数前后相同） |
| 二次可写打开 | DDL 增量 **0** |
| 端点 | 升级后各端点 200/201，无 500 |

### 路径 ③ 未升级旧库走质检**读**端点

只读路径（`readonly=True`）在 v1 库上：`benchmark-sets`/`runs`/`press-reviews` → **200 + `items: []` + `store_schema: 1`**；`capabilities` → 200 + `store_schema=1`；`appendix` → 200（无复核段）；`GET runs/1` → 404 `quality_run_not_found`；`POST lint` → 200（纯计算）。文件 SHA-256/size 不变、marker 仍 1、**未建任何质检表、未产生 `.bak`**。

### 路径 ④ 旧版程序打开新库

真基线 `3083689`（`SCHEMA_VERSION=1`）代码打开新代码升到 3 的库：rc=0，marker **3 → 1**（按设计 §4.1 的降级噪声），策略行与 `search_quality_run_records` **全部保留**，数据未损坏；新代码再开 → 3。**但降级后再被新代码写入会失败，见 N1。**

---

## 六、新发现清单

### FAIL

**N1（新回归，本提交引入）· 备份文件名冲突使该任务策略库的**全部写路径**永久 503（策略写也受影响）**
- 位置：`coscreen/search_strategy.py:458-469`（`backup = path.with_name(f"{path.name}.bak-v{old_version}")`；`if not backup.is_file(): shutil.copyfile(...)`；随后 `copy_sha != source_sha` → `storage_unavailable`）
- 证据（两条独立路径，均实测）：
  1. **旧版程序打开新库后**：v1 库 → 新代码首次写 → 201 并留 `.bak-v1`；用基线 `3083689` 代码打开同一库（marker 回 1，库文件已变，`.bak-v1` 未变）→ 新代码再写：`POST benchmark-sets` **503 `storage_unavailable`**、`POST strategies` **503**；`GET strategies` 仍 200。**每次写都失败，不是一次性**。
  2. **残留截断备份**：把 `.bak-v1` 写成 48 字节垃圾（模拟拷贝中途被杀）→ 首次写入即 503，且库保持 v1，后续所有写入继续 503。
- 影响：命中任一场景后该任务的检索式（含质检）完全只读，只能人工删 `.bak` 才能恢复；与"旧版本程序打开新库不会损坏数据"的共存要求直接冲突。
- 最小修法：不要因既有 `.bak-vN` 内容不等于当前源文件而失败。复用仓库既有模式（`coscreen/import_sources.py:169-230` 的 `_backup_usable` + `_verified_backup`：先校验既有备份是否可用，可用则复用；不可用或缺失则写独立临时名、校验通过后 rename；并发用 uuid 临时名），或对同版本名冲突时改用 `.bak-vN-<timestamp>` 并在 meta 里记录实际文件名。校验失败最多是"本次不写备份"，不能变成写路径的硬失败。

### 须修

**N2 · `export_bytes` 非整数 → 500（违反"结构化 4xx，绝不 500"）**
- 位置：`coscreen/search_quality.py:1002`（`export_bytes = int(data.get("export_bytes") or 0)`）
- 证据：`export_bytes="abc"` / `[1,2]` / `{"a":1}` → **500 `服务暂时无法完成请求`**（`TypeError` 直穿）；`2.5` 与 `true` 反而 201。同一请求里其它字段都已是结构化 400。
- 最小修法：改为 `export_bytes = _as_int(data.get("export_bytes"), field="export_bytes") if data.get("export_bytes") not in (None, "") else 0`（与 `counted_total` 同一防护），并补一个用例。

**N3（F-1 残余）· 强证据只需"命中本次结果集任意记录"，与条目无关即可抬高分子**
- 位置：`coscreen/search_quality.py:1244-1265`（`_result_record_values` 返回该运行**全部**记录身份）、`:1350-1351`（`known = candidates ∪ 全部结果集`）、`:1276-1290`（只做"值 ∈ 池"）
- 证据：两条**完全没出现**在导出里的条目，确认适用后 `0/2`；用导出里一条**无关**记录的 DOI（`10.9999/unrelated`）给条目 1 提交 → **200 `matched`，`1/2`**；再用另一条记录的 PMID `11111111` 给条目 2 提交 → **200，`2/2`**。D3-16 的字面要求（"该记录确在解析结果里"）满足，但任务书 §1 的"分子 = 在实跑导出中找回的基准文献数"仍可被任意绕过。
- 最小修法：`requires_strong` 时把合法池收窄到**该条目自己的 `candidate_refs`**（弱匹配候选/强匹配记录）；若产品确要允许"人工同一性判定"，单独建模并**不计入分子**（或要求同时提供题名+作者一致性比对结果）。

### 建议

**N4 · 自反断言**（`build/tests/test_irl3_terms.py:411-412`）：`assertEqual(sorted({term,*variants}), sorted({term,*variants}))` 两侧同表达式，恒真。改为断言期望字面序（如 `["ABG","ABC","alpha beta gamma"]` 的具体期望），或删除——下一行 `assertEqual(row["variants"], sorted(row["variants"]))` 才是真正的约束。

**N5 · 负 offset 游标被静默钳为 0**（`search_quality.py:1170` `max(0, _as_int(...))`）：`offset:-3` → 200 并返回第一页，而不是 409 `stale_cursor`。建议负值判 `stale_cursor(reason="offset")`。

**N6 · `store_schema` 形状不一致**：列表端点（sets/runs/press-reviews）与 `capabilities` 有，`GET benchmark-sets/{id}`、`GET runs/{id}`、`GET press-reviews/{id}` 没有。建议统一（A 阶段已提，未处理）。

**N7 · 缩写定义式内部停用词未剥离**：`"Effects of cognitive load (CL)"` → `"effects of cognitive load"`（只剥前导停用词）。当前靠 `_resolve_phrase` 的最长后缀匹配救回（`cognitive load` 命中），属可用但脆弱；若候选 n-gram 恰好含更长后缀会误配。建议内部停用词也切分取尾段。

**N8 · 规程 §6「新建 `.py` 一律 LF」未遵守**：本提交 8 个新 `.py` 在 git blob 中 **100% CRLF**（`search_quality.py` 2577/2577、`search_query_lint.py` 717/717、`search_quality_api.py` 784/784、五个 `test_irl3_*.py` 各自全 CRLF）。仓库既有文件（`dedup.py`、`ris_parser.py`）本身也是全 CRLF，故这更像是沿用仓库既成事实、而非功能问题；但与规程文字冲突，且会让跨平台 diff 噪声变大。最小处理：按规程转 LF 提交一次（或主控裁定豁免并在规程里注明）。

---

## 七、测试质量与变异自证

### 7.1 亲跑（规程 §4：逐文件、各自全新临时目录、`-X utf8 -I -B`、`-p no:cacheprovider`）

| 文件 | 结果 |
|---|---|
| `build/tests/test_irl3_benchmark_runs.py` | **29 passed, 9 subtests**（20.4s） |
| `build/tests/test_irl3_capabilities_contract.py` | **15 passed**（5.7s） |
| `build/tests/test_irl3_lint.py` | **22 passed, 15 subtests**（1.8s） |
| `build/tests/test_irl3_press.py` | **27 passed**（13.5s） |
| `build/tests/test_irl3_terms.py` | **22 passed**（10.5s） |
| `build/tests/test_w6_openapi_export.py` | **15 passed**（10.8s） |
| `test_scan_dynamic_sql` / `test_216_entrypoint_coverage` / `test_216_team_entry_static_gate` / `test_upload_security_regression` | 25 / 8 / 5 / 50 passed |

无 skip / xfail / expectedFailure。

### 7.2 本轮自造变异（15 处，逐处还原；副本与 `HEAD` 逐文件比对已复原）

| # | 变异 | 目标用例 | 结果 |
|---|---|---|---|
| 1 | 强证据池并回基准集里该条目自身的 DOI/PMID/report_id（原缺陷形态） | `test_irl3_benchmark_runs` | **2 failed** ✅ |
| 2 | 类型冲突检查移到标识短路之后（同 DOI/PMID 跨类型重新自动 matched） | 同上 | **11 failed** ✅ |
| 3 | 任何解析告警都降级 | 同上 | **10 failed** ✅ |
| 4 | 截断告警不再降级 | 同上 | **10 failed** ✅ |
| 5 | 列表游标不绑数据快照 | 同上 | **2 failed** ✅ |
| 6 | 非整数 body 字段退回裸 `int()`（→500） | 同上 | **7 failed** ✅ |
| 7 | 413 信封退回 `export_unreadable` | 同上 | **1 failed** ✅ |
| 8 | `create_run` 里绕过哨兵往任务目录写文件 | 同上（目录指纹） | **1 failed** ✅ |
| 9 | `create_run` 里真调 `coscreen.db.upsert_articles` | 同上（负向哨兵） | **19 failed** ✅ |
| 10 | `variants` 回到 set 迭代序且不排序 | `test_irl3_terms` | **2 failed** ✅ |
| 11 | 缩写全称不做后缀解析 | 同上 | **1 failed** ✅ |
| 12 | 去掉回复归属校验（评审人可覆盖作者回复） | `test_irl3_press` | **1 failed** ✅ |
| 13 | 转译器派生警告偏移固定 0 | `test_irl3_lint` | **1 failed** ✅ |
| 14 | 全角括号不做等效 | 同上 | **1 failed** ✅ |
| 15 | 升级前不留备份 | `test_irl3_capabilities_contract` | **1 failed** ✅ |

**未变红的覆盖缺口**：N4（自反断言）不参与任何变异判定；除此之外未发现"整改点无对应用例"的情况。特别地，`d318_no_backup` 只验证"正常路径留备份"，N1 的冲突路径**无用例覆盖**——这正是 N1 能通过测试的原因。

---

## 八、未覆盖 / 未验证范围

1. 未做接近 100 MiB 的**成功解析**路径压测（只验了 413 边界）；内存/耗时未知。
2. 未覆盖 Embase/WoS/Scopus 等真实导出列名差异；CSV 分支只用最小表头。
3. 未做多 uvicorn worker / 多进程真并发（只有进程内 `_WRITE_LOCK` 与 SQLite `BEGIN IMMEDIATE`）。
4. 未验证 `search_quality.*` / `new` 错误码的十语言词典登记；前端未接入（规程禁止）。
5. 未做 GitNexus `impact`/`detect_changes` 重跑（只读检出、且本轮未编辑任何符号；作者报告的影响表未采信）。
6. 未评估 D3-23 之外的迁移号段（本任务确实未用 `workflow_migrations`）。
7. 任务整包不含 `search_strategies.sqlite3`（既有缺口）未重复核实。
8. N1 的"并发两 worker 同时首升级"分支未压测（仅静态阅读 `_verified_backup` 的既有并发注释）。

---

## 九、结论

`VERDICT: FAIL`

A 的 7 条 FAIL 级与 B 的 5 条 FAIL 级发现**全部真实关闭**，且每条都有能变红的用例（本轮 15 处独立变异全部触发红灯）；核心口径（截断/告警降级、跨类型、强证据必须来自本次结果集、PRESS 字段分权、跨进程确定性、游标快照绑定、`.bak` 与 1→3 升级数据保全）均实测成立。

但整改引入了一条新的 FAIL 级回归：**N1 备份文件名冲突会让该任务策略库的所有写路径永久 503**（旧版程序打开新库后、或 `.bak` 残缺时必然触发，且现有用例不覆盖），必须修复；**N2**（`export_bytes` 非整数 → 500）与 **N3**（证据与条目无关仍可抬高分子）为须修。三项都是最小修法，本报告未改动任何实现。
