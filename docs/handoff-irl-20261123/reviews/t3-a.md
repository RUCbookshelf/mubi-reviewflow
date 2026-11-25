# T3-A 独立复审报告 · 检索质检 M1 基准文献回测

- 复审对象：`D:/rf-irl-rev3`，detached @ `3d37a4bb490a6b99d4cfa955e92eb968e18cecde`（基线 `3083689`）
- 复审方式：只读检出；所有结论均由本轮独立实测得出（未采信作者 REPORT 自述）
- 变异实验：`D:/rf-irl-scratch/t3/A/rvw/mut/`（`D:/rf-irl-rev3` 的完整复制，去掉 `.git`）
- 探针脚本：`D:/rf-irl-scratch/t3/A/rvw/scripts/`
- 复审时间：2026-11-23 23:1x → 2026-11-24 00:3x

## VERDICT

**VERDICT: FAIL**

M1 的骨架（表结构、路由、判定矩阵、计数表达、旧库容忍、升级幂等）实测成立，`7/8` 由数据驱动而非特判；但两条与验收直接相关的语义存在**可复现的功能缺陷**：人工确认路径可用「基准条目自带的 DOI」自证把 `not_matched` 改成 `matched`（分子可被任意抬高，D3-3 的服务端校验形同自证），以及"任何解析告警（含与截断无关的来源键降级）都会把声明完整的导出降为 `partial`"（真实漏项被吞成 `not_evaluable`，「漏了哪篇」失效）。二者都是任务书 §1/§3.1 的核心口径。另有 500 未结构化、413 信封自相矛盾、列表游标不绑定修订等问题。

---

## 一、五核心结论与证据

### 1. 契约与路由 —— 基本一致，3 处偏差

逐条对照 DESIGN §9.1 与任务书 §2，端点集合齐全（9 个 + capabilities），路径/方法一致；`limit` 1–100 越界 422、`benchmark-sets` 游标分页可用、`items` 游标 `next_cursor` 结束、`expected_revision` 缺失 400 `expected_revision_required`、冲突 409 `revision_conflict`（带 `actual_revision`）均已实测复现。

偏差：

1. **`benchmark-sets` / `runs` 列表游标不绑定修订**。DESIGN §9.1 明确「游标绑定 `(run_id/set_id + 筛选条件 + revision)`，数据变更 → 409 `stale_cursor`」。实测（`contract_probe.py`）：3 个集合分页取第 1 页后 `PUT` 了其中一个（`updated_at` 变化），旧游标仍返回 `200` 且结果从 `[3,2]` 漂成 `[1]`——分页既会漏项也会重项；`runs` 列表同样（新增运行后旧游标仍 200）。只有 `runs/{id}/items` 真正绑定了 `(kind,run_id,revision,filters,offset)`（实测换 filter → 409、跨 run 复用 → 409，正确）。`search_quality.py:649 / :986` 只是 `str(offset+limit)` 明文偏移。
2. **`capabilities` 的 `dialects` 有 4 个方言**（pubmed/wos/eric/ebscohost），任务书 §2 只要「`dialects[]` 明示校验和各目标库转译能力及支持的语法范围」；实现全部 `full_parse:false`、`checks:[]`、`translate_to:[]`，属如实标注，可接受。但 DESIGN §9.1 的 `capabilities` 未含 `modules` 键，实现新增了它（作者已在报告披露，收敛性增补，不阻碍）。
3. **`GET T/benchmark-sets` 返回的 `store_schema`** 是 DESIGN 表格未列字段（旧库容忍所需），合理增补；但同一个键在 `GET T/benchmark-sets/{id}`、`GET T/runs/{id}` 不出现，形状不一致（建议统一）。

补充实测：`PUT .../items/{bid}` 缺 `expected_revision` → 400 `expected_revision_required`；`?revision=99` → 404；`?revision=1` 可回读旧 summary；`available_revisions=[1,2]`。

### 2. M1 算法正确性 —— 主干成立，两处语义缺陷

**自造夹具端到端**（9 项，`own_e2e.py`，与作者的 10 项完全不同）：B01 DOI 带 `https://doi.org/` 前缀+大写+尾点、B02 PMID 前导零、B03 同标题不同 DOI、B04 THES 对 JOUR、B05 同标题但作者/年份可证不同、B06 重复来源两行、B07 真漏项、B08 不适用 THES、B09 待核。结果：

- B01 `matched/doi_equal`（前缀、大小写、尾点全部归一）——规范化稳妥；`10.1000/ABC` vs `10.1000/abc`、`doi:`/`https://doi.org/`、尾点三种形态实测均相等。
- B02 `matched/pmid_equal`（`PMID-000123` → `123`、`000123` → `123`）。
- B03 `ambiguous/doi_conflict`、B04 `ambiguous/type_conflict`、B05 `ambiguous/metadata_conflict`、B06 `matched/doi_equal` 且 `duplicate_records=2`（只算一篇：确认适用后分子 3/7，B06 计 1）。
- B07 在完整导出下 `not_matched`，确认适用后计入 `not_matched=1`。
- 汇总 `matched=3, eligible=7, not_matched=1, ineligible=1, unknown=1, pending=4, hit_ratio=3/7, ratio_kind=confirmed`——与逐篇事实自洽。**未发现任何 `bi-<id>`/序号特判**（`grep 'bi-' coscreen/search_quality.py` 只命中 ID 生成与 docstring）。

**缺陷 A（FAIL）：强证据可由基准条目自身自证，`not_matched → matched` 可随意发生。**
`search_quality.py:1187-1189` 把 `_evidence_values(候选记录)` 与 `_benchmark_evidence_values(条目自身 DOI/PMID/report_id)` 并成一个 `known` 池，再在 `:1138-1144` 只做「值 ∈ 池」校验。实测（`evidence_probe.py`）：

- 条目 DOI `10.8000/x`，导出里同题记录 DOI 是 `10.8000/y`（`doi_conflict`）：用户提交 `{kind:doi, value:10.8000/x}` → **200，`match_state=matched`**，而 `candidate_refs` 里唯一候选的 DOI 仍是 `10.8000/y`。
- 条目 `10.8000/z` 在导出中**完全没有出现**（`not_matched/no_identifier_match`，`candidate_refs=[]`）：同样用条目自身 DOI → **200 matched**，`hit_ratio` 从 `0/2` 变成 `2/2`。

即：任何条目都能靠"把自己的 DOI 再填一遍"进入分子，D3-3 要求的"服务端校验用户人工匹配与证据"退化为自证；任务书 §1 定义分子为"**在实跑导出中找回的**基准文献数"，该不变式被破坏。设计只要求「人工把 `ambiguous` 改成 `matched` 必须带证据」，**从未要求**支持 `not_matched → matched`（DESIGN §5.3 硬约束、§5.4 矩阵均无此转移）。

**缺陷 B（须修→按验收口径应视为 FAIL 级影响）：详见证 2 之后「发现清单」F-2。** 任何 `_parse_warnings`（包括与截断无关的"来源键降级"）都把 `completeness=complete` 降为 `partial`（`search_quality.py:841-844`），随后真实漏项被判 `not_evaluable/result_set_incomplete`（`:876-881`）。实测（`warn_probe.py` / `partial2.py`）：一份**完整**的 RIS，仅因某条 `AN` 是自由文本（Zotero 导出的 `archiveLocation` 常见形态），`completeness` 变 `partial`、两条都找到的记录之外的真漏项 B 变成 `not_evaluable`，`ratio_kind=lower_bound`。任务书要求"未在**部分**导出中出现无法证明未命中"；把**完整**导出误判为部分，等于让"漏了哪篇"系统性失效。

**跨类型规则（须修）：同 DOI / 同 PMID 的 THES vs JOUR 仍自动 `matched`。** `matrix_probe.py`：条目 `THES` + DOI `10.12/same` 对导出 JOUR 同 DOI → `matched/doi_equal`；同 PMID 亦然。任务书 §1 明文「跨类型/冲突不得被自动视为同一报告」、DESIGN §5.3 硬约束「跨类型…永远不得自动视为同一报告」；实现把 DOI/PMID 短路放在类型冲突检查（`:218-221`）之前，只有标题相同才走到 `type_conflict`（`:227`）。

**其它实测项**（均成立）：仅命中数运行 `hit_ratio=null`、`ratio_kind=unavailable`、逐篇 `not_evaluable/result_set_not_provided`（9/9）；两个不同 DOI 且标题不同 → `not_matched`（不自动匹配）；重复来源 `duplicate_records=2` 只计一篇；`count_only` 缺 `counted_total` → 400；`count_only` + 带文件 → 400 `export_format_invalid/count_only_with_export`；条目无任何标识且无标题 → 400 `benchmark_items_invalid`；`purpose` 缺省 → `term_development`；1000 条 → 201。

**10 项夹具 `7/8` 真实性**：作者测试 `test_ten_item_benchmark_reports_seven_of_eight` 我亲跑通过，且我用自己的 9 项得到 `3/7`、自己的 2 项得到 `2/2`（在缺陷 A 触发前为 `0/2`）——判定是数据驱动，不存在"靠特判凑 7/8"。`pending=1` 的来源是 B10 `index_status=unknown`（B06 被人工确认后不再是 ambiguous），与 DESIGN §5.5 示例一致。

### 3. 「不写活动筛选与 PRISMA」——已被真正证明（双向验证通过）

测试不是"没报错"式断言，而是三重防线（`test_irl3_benchmark_runs.py:768-873`）：

1. **哨兵**：`mock.patch.object(coscreen.db, "upsert_articles"/"save_decision", side_effect=AssertionError)` 包住整条 M1 流程（建基准集 → 建运行 → 逐篇 PUT）；
2. **字节指纹**：筛选员库 `sha256` + `articles/decisions` 行数 + `PRAGMA schema_version`，前后四元组全等；
3. **目录指纹**：任务目录逐文件 `(size, mtime_ns)`，剔除 `-wal/-shm/-journal` 后只允许 `search_strategies.sqlite3` 变化；
4. 另有 `/prisma-metrics` 响应逐字节比对。

**反向验证（本轮的强制要求）**：在复制件里注入写操作，两次都变红：

- M4（在 `create_run` 前调 `coscreen.db.upsert_articles(None, [])`）：哨兵触发，**13 failed**，含 `NoScreeningWritesPins::test_quality_run_does_not_touch_screening_or_prisma`；
- M4b（绕过哨兵，在 API 层直接 `UPDATE articles SET title=title`）：`AssertionError: ... M1 不得写入筛选员库`，`sha256 cf00541b… != 6c277765…` → **变红**。

结论：该断言是真实的、可失败的；代码路径（`parse_file` 到内存 + 只写 `search_strategies.sqlite3`）与测试一致。

### 4. 存储升级与降级 —— 成立，降级噪声如设计所述

`storage_probe.py` 实测（v1 旧库：仅策略表 + `schema_version=1`）：

| 检查 | 结果 |
|---|---|
| 只读打开新增表 | `[]`（不建表） |
| 只读打开改变 size / mtime | `false` / `false`（零写盘） |
| 首次可写打开：`PRAGMA schema_version` 增量 | `+22`，marker → `"2"` |
| 新建质检表 | 9 张全就位（含 M2/M4 预留表）+ 索引 |
| 既有策略行 | 保留（1 行） |
| 二次可写打开 `PRAGMA schema_version` | `25 → 25`（**零 DDL 写**） |
| 模拟旧版程序（`SCHEMA_VERSION=1`）打开 v2 库 | marker 写回 `"1"`；质检表全保留；策略行保留 |
| 再被新版打开 | marker 恢复 `"2"`；数据仍在 |

- **幂等**：成立（`_ensure_schema` marker 短路，`CREATE TABLE IF NOT EXISTS`）。
- **升级前备份**：**没有**（目录只有 `search_strategies.sqlite3`，无 `.bak`）。DESIGN §4.1 未强制要求；升级是纯追加 DDL，风险低，但交付说明应写明；建议而已。
- **旧库走质检读端点**：`test_legacy_v1_store_returns_empty_and_store_schema` 亲跑通过；`benchmark-sets` / `runs` 返回 `items: []` + `store_schema: 1`，不 500、不建表、size/mtime 不变（我独立复现一致）。`GET T/runs/1` 在旧库上 404（不是 500），合理。
- **降级噪声**：与 DESIGN §4.1 描述一致（marker 振返、每次多跑一次空操作 DDL、数据不损坏）——已实测。
- **任务整包不含该库**：核实成立。`custom_backend/task_package_api.py:303-308` 的 `_MEMBER_NAME_RE` 只允许 `manifest.json|task.sanitized.json|collaboration.db|import-history.sqlite3|db/*.db|fulltext/*`，无 `search_strategies.sqlite3`；`grep search_strateg` 在该文件 0 命中。既有缺口，本任务未引入。
- **提示项（按派单）**：后续 `b6dfc01e` 在同一版本号 2 下再加表，「已被 3d37a4b 升到 v2 的库」如何补表由另一位复审者负责；本轮不重复评估。需注意：由于 marker 已是 `"2"`，`_ensure_schema` 会**短路**，后续同一版本号新增的 `CREATE TABLE` 在已升级库上不会执行——这正是该提示指向的风险，请主控合并时确保 `b6dfc01e` 改了版本号或加了显式补表步骤。

另：`GET capabilities` 在库不存在时也返回 `200`，`store_schema` 不在 capabilities 中（旧库/空库不可见），前端无法从 capabilities 判断"库未升级"。DESIGN 未要求，记建议。

### 5. 权限与边界 —— 门齐全，若干细节问题

| 场景 | 实测 | 判定 |
|---|---|---|
| 无关用户读/写 | 403 `task_forbidden`，`message_key=search_strategy.task_forbidden` | 与 DESIGN §9.2「沿用 search_strategy.* 信封」一致 |
| 持 grant 的参与者读 | 200 | 正确 |
| 持 grant 的参与者写 | 403 `write_forbidden`（`search_quality.write_forbidden`） | 正确 |
| 单人任务（桌面模式，无 owner）写 | 201 放行 | 正确 |
| legacy 任务（无 owner，server 模式） | 409 `collaboration_owner_unset`（`coding.*` 前缀，来自 main.py 中间件） | 与既有 `/search-strategy/*` 行为**完全一致**（我对比实测），但**不是** DESIGN §9.3 声称的 `legacy_owner_unset`；属文档偏差，不是回归 |
| 上传 `.pdf` | 415 `export_unreadable` | 正确 |
| 上传 >101MiB | 413 | 正确（预检） |
| 上传 100MiB+1KB..101MiB | 413，但信封 `error_code=run_upload_required` + `message_key=search_quality.export_unreadable` | **自相矛盾**（见 F-6） |

- **SQL 参数绑定**：全文件无 f-string/`.format`/`%` 拼接；`grep -E "execute\(f\"|\.format\(|% \("` 0 命中；`scan_dynamic_sql` 静态闸 25 passed（白名单只因 `main.py` 插入 3 行 re-key 2435→2438，钉集同步，合理）。
- **CSV 公式注入防护**：实测 `report_id="=cmd|calc"` 导出为 `'=cmd|calc`，BOM 存在（`\ufeff` 开头），9 列表头正确。
- **样例文件**：`D:/rf-irl-scratch/t3/samples/` 53 份，`grep Bearer|eyJ|token` 0 命中，用户名形如 `irl3q...@example.test`（合成）。**但**新增测试把样例写到**硬编码共享目录** `BASE = "D:/rf-irl-scratch/t3/samples"`（两个测试文件第 47/40 行），而非各自临时目录——测试有跨运行副作用，`_dump` 还吞掉 `OSError`；属测试卫生问题（F-8）。
- **`main.py` 改动**：`git diff --numstat` = `7 + / 0 -`；两个 hunk（`_UPLOAD_SIZE_RULES` 3 行 + 注册区 4 行）；`git diff -U0 | grep '^+'` 显示新增行全部 CRLF（`^M$`），无整文件行尾翻动；`git status --porcelain` 干净。
- **提交内容**：8 个文件，全部预期（2 产品新文件 + 2 改 + 2 测试 + 2 白名单 re-key），无临时件/日志/`__pycache__`。
- **OpenAPI 已知缺口（实测确认）**：`test_w6_openapi_export.py` **2 failed, 13 passed**——`API_REFERENCE.md 写 389 个操作，schema 实算 400 个`，且 `openapi.json` 与现导出不一致。按派单记为已知缺口，**不计入本次 FAIL 判定**，但合并前必须重新生成。

---

## 二、发现清单

### FAIL

**F-1 人工确认可用基准条目自身标识自证，`not_matched → matched` 无门槛，分子可任意抬高**
- 位置：`coscreen/search_quality.py:1181-1189`（`requires_strong` + `known` 池含 `_benchmark_evidence_values`）、`:1138-1144`（校验只做「值 ∈ 池」）
- 证据：`evidence_probe.py`——`doi_conflict` 条目用自身 DOI 提交 → 200 `matched`，候选记录 DOI 仍冲突；完全未出现的条目用自身 DOI → 200 `matched`，`0/2 → 2/2`。
- 最小修法：`requires_strong` 时的 `known` 只取 `_evidence_values(current_dict)`（导出候选记录）；并且当 `current["match_state"] == "not_matched"` 时拒绝改 `matched`（400 `evidence_required`，`reason="no_candidate"`）——DESIGN 只要求 `ambiguous → matched`。若产品确需支持"无共同标识的人工同一性判定"，把该转移单独建模（例如记 `evidence.source="manual_identity"` 且不计入分子），不要复用强证据白名单。

### 须修

**F-2 与截断无关的解析告警也会把声明完整的导出降为 `partial`，真实漏项被吞**
- 位置：`coscreen/search_quality.py:841-844`（`if completeness == "complete" and warnings:`）、`:876-881`
- 证据：`warn_probe.py` / `partial2.py`——完整 RIS，仅一条 `AN` 为自由文本（`Zotero archiveLocation` 常见）→ `completeness=partial`、真漏项 B 成 `not_evaluable/result_set_incomplete`、`ratio_kind=lower_bound`。
- 最小修法：只对"截断/丢弃记录"类告警降级。`coscreen/parsers/ris_parser.py:file_level_warnings` 的两种告警可识别（`"缺少结束标签 ER"` / `"出现新的 TY 标签"`）；在 `search_quality_api.py` 收集告警时打结构标记（例如只把含 `缺少结束标签 ER` 的告警放进 `truncation_warnings`），`create_run` 只看该集合。

**F-3 请求体/游标里的非整数直接 500（违反"结构化 4xx、绝不 500"）**
- 位置：`coscreen/search_quality.py:805`（`int(data.get("strategy_id") or 0)`）、`:810`（`int(set_revision)`）、`:853`（`int(data["snapshot_id"])`）、`:1031/1033/1037`（游标 `int(...)`）；`custom_backend/search_quality_api.py:219 / :343`（`int(cursor)` 只接 `TypeError/ValueError`，但 `decode` 后的 `offset` 未校验）
- 证据：`badinput2.py`——`set_id:"abc"` / `set_revision:"abc"` / `snapshot_id:"abc"` → **500**「服务暂时无法完成请求」；`cursor_probe.py`——游标内 `offset:"abc"`、`run_id:null`、`revision:"x"` → **500**。
- 最小修法：在 `create_run` 用统一的 `_as_int(value, code)`（`TypeError/ValueError → QualityError("benchmark_items_invalid", field=...)`）；`decode_cursor` 后对 `run_id/revision/offset` 逐个 `int()` 并包 `try/except (TypeError, ValueError) → QualityError("stale_cursor", reason="malformed")`。

**F-4 列表游标不绑定修订，分页会漏项/重项且不返回 `stale_cursor`**
- 位置：`coscreen/search_quality.py:619-650`（benchmark-sets）、`:967-987`（runs）；`search_quality_api.py:219 / :343`
- 证据：`contract_probe.py`——更新集合后旧游标 200 且结果 `[3,2] → [1]`；新增运行后旧游标仍 200。
- 最小修法：这两个列表改用 `encode_cursor({"kind":"benchmark_sets"|"runs","offset":N,"filters":signature,"snapshot":max_id_or_count})`，分页前比对；或（更简单）把 `next_cursor` 绑到"最后一条的 `(updated_at,id)` 键集分页"，与 `items` 同一套 `decode_cursor`。

**F-5 同 DOI / 同 PMID 的跨类型（THES vs JOUR）仍自动 `matched`**
- 位置：`coscreen/search_quality.py:218-221`（DOI/PMID 短路先于 `:227` 的类型冲突）
- 证据：`matrix_probe.py` C/D——同 DOI 或同 PMID 的 THES/JOUR → `matched/doi_equal|pmid_equal`。
- 最小修法：在 `:218` 与 `:220` 两处 `matched` 返回前插入 `if _thesis_conflict(...): return "ambiguous","type_conflict"`。

**F-6 413 错误信封自相矛盾**
- 位置：`custom_backend/search_quality_api.py:282-288`
- 证据：`envelope413.py`——`{"error_code":"run_upload_required","message_key":"search_quality.export_unreadable"}`，`error_code` 与 `message_key` 不对应；该路径的测试只 `_dump({"status":413})` 不校验 body（`test_irl3_benchmark_runs.py:664-677`）。
- 最小修法：`error_code` 用 `"export_unreadable"`（`413` 走 `export_too_large` 更准确，并在 DESIGN §9.3 补码）；测试改为断言 `detail["error_code"]` 与 `message_key == "search_quality."+code`。

**F-7 测试断言弱化 / 名不符实，掩盖了 F-1**
- 位置：`build/tests/test_irl3_benchmark_runs.py:520`（`assertIn(ok.status_code, (200, 400))`——两个分支都算过，等于没断言）；`:524-546`（`test_matched_with_benchmark_own_doi_is_accepted` 的 docstring 说"条目自带 DOI 可接受"，函数体却只提交 `report_id:"auto-06"` 并断言 400，从未覆盖"基准自身 DOI"这条最危险的路径）
- 最小修法：`:520` 改为 `assertEqual(ok.status_code, 200)` 并断言 `item.match_state=="matched"`；`:524` 按名称重写：先断言用条目自身 DOI 会被**拒绝**（修复 F-1 后），再单独覆盖合法路径（候选记录 DOI）。

### 建议

- **S-1 `pending` 与 §5.4 矩阵不一致**：`search_quality.py:324` 为 `unknown + ambiguous + not_evaluable`，不看 `index_status`。实测（`matrix_probe.py` B）`confirmed_ineligible + ambiguous` → `pending=1`，而 §5.4 矩阵该格为「—」。验收样例不受影响（D3-12 的解释只覆盖 `unknown`），但建议按矩阵把 `ambiguous` 限定在 `confirmed_eligible` 行内，或在报告/交付说明里明确"全局 pending"口径（作者已在待裁项 2 提出，等同于已知）。
- **S-2 `unknown + ambiguous` 重叠导致 `pending` 双计**：实测 1 个条目（`index_status=unknown` 且 `match_state=ambiguous`）→ `pending=2`。这是 DESIGN §5.5 公式的直译结果，属设计口径；建议在响应里另给 `pending_distinct`（去重条目数），避免前端"待核 N"与条目数对不上。
- **S-3 升级无备份**：建议在 `_ensure_schema` 首次 1→2 前复制 `search_strategies.sqlite3.bak-v1`（与 W13 迁移既有 `.bak` 惯例一致），或在交付说明明确"纯追加 DDL、无需备份"。
- **S-4 测试写共享目录**：`test_irl3_benchmark_runs.py:47` / `test_irl3_capabilities_contract.py:40` 的 `BASE` 硬编码 `D:/rf-irl-scratch/t3/samples`，应改为测试自建临时目录并按需导出。
- **S-5 `legacy_owner_unset` 文档偏差**：实测 legacy 任务返回 `409 collaboration_owner_unset`（main.py 中间件），与既有 `/search-strategy/*` 一致但与 DESIGN §9.3 列的 `legacy_owner_unset` 不同；建议改 DESIGN 或在路由层映射。
- **S-6 未使用的死代码**：`_raw_pmid_candidates`（`search_quality.py:108`）无调用方；建议删或接入 `extract_pmid`（当前 `extract_pmid` 手工重复了同一取值序）。
- **S-7 capabilities 无 `store_schema`**，前端无法判断"库未升级"；建议在 `capabilities` 增加 `"store_schema"`（与列表端点同口径）。

---

## 三、变异自证结果（在 `rwv/mut` 复制件内）

| # | 变异 | 预期变红的用例 | 实测 |
|---|---|---|---|
| M1 | 删除"类型冲突优先于弱匹配"分支（`search_quality.py:227`） | `ConflictPins::test_thesis_versus_journal_same_title_is_type_conflict` | **1 failed, 19 passed** ✅ |
| M2 | 重复来源不再计数（`duplicate_records` 固定 1，`:274`） | `FullExportPins::test_repeat_source_counts_once_with_duplicate_evidence` | **1 failed, 19 passed** ✅ |
| M3 | "声明完整但解析器报截断"不再降级（删除 `:841-844`） | `IncompleteExportPins::test_truncated_export_is_lower_bound_and_never_not_matched` | **1 failed, 19 passed** ✅ |
| M4 | 在 `create_run` 注入 `coscreen.db.upsert_articles(None, [])` | `NoScreeningWritesPins`（应被哨兵拦下） | **13 failed, 7 passed**，含 NoScreeningWrites ✅ |
| M4b | 绕过哨兵，API 层直接 `UPDATE articles` | `NoScreeningWritesPins`（sha256 指纹） | **1 failed**：`sha256 cf00541b… != 6c277765… : M1 不得写入筛选员库` ✅ |
| M5 | 部分导出未出现者不再降级（`if False:` 替换 `:876-878`） | `test_truncated_export_is_lower_bound_and_never_not_matched` | **1 failed, 19 passed** ✅ |

**覆盖缺口（变异后仍绿的情况）**：未发现。但注意 F-7 指出的弱断言——把 `_validate_evidence` 改成"对 `matched` 恒拒绝"时，`test_ambiguous_to_matched_requires_strong_evidence:520` 的 `assertIn((200,400))` 仍会通过，真正的红来自 `_confirm_all_eligible` 的 200 断言，说明该用例自身那一步是空断言。另：**F-1 的自我自证路径没有任何用例覆盖**（F-7 第二点），属实质性覆盖缺口。

---

## 四、亲跑命令与结果（规程 §4：逐文件、全新临时目录）

解释器 `E:/rf216-scratch/validation-venv312/Scripts/python.exe -X utf8 -I -B`，`TEMP/TMP/COBOOKSHELF_DATA_DIR` 指向同一新建目录，`-p no:cacheprovider`。

| 文件 | 结果 |
|---|---|
| `build/tests/test_irl3_benchmark_runs.py` | **20 passed**（20.57s） |
| `build/tests/test_irl3_capabilities_contract.py` | **13 passed**（6.05s） |
| `build/tests/test_w6_openapi_export.py` | **2 failed, 13 passed**（已知缺口，见 §5） |
| `test_2_1_5_w3_strategy.py` | 44 passed, 16 subtests |
| `test_2_1_5_review67_strategy_api_readonly.py` | 5 passed, 4 subtests |
| `test_w3_living_review_pubmed.py` | 19 passed, 23 subtests |
| `test_2_1_5_review67_round2.py` | 7 passed |
| `test_parser_regressions.py` | 76 passed, 4 subtests |
| `test_scan_dynamic_sql.py` | 25 passed |
| `test_216_entrypoint_coverage.py` | 8 passed |
| `test_216_team_entry_static_gate.py` | 5 passed |
| `test_upload_security_regression.py` | 50 passed |

回归抽跑 5 个检索/策略/解析相关套件（任务要求 ≥4）全部绿，无回归。

独立探针（`D:/rf-irl-scratch/t3/A/rvw/scripts/`）：`own_e2e.py`（9 项自造夹具、截断、partial、count_only、单条截断、两 DOI、强证据、边界）、`identity_probe`（纯函数规范化）、`evidence_probe.py`（F-1）、`matrix_probe.py`（矩阵组合 + F-5）、`warn_probe.py` / `partial2.py`（F-2）、`badinput2.py` / `cursor_probe.py`（F-3）、`contract_probe.py` / `cursor2.py`（F-4）、`storage_probe.py`（升级/降级/备份/旧库）、`extra_probe.py`（空库/桌面模式/CSV）、`envelope413.py`（F-6）、`legacy_owner.py` / `legacy_cmp.py`（legacy 口径对比）、`state_probe.py`（状态机）。

---

## 五、未覆盖 / 未验证范围

1. **真实大规模 RIS/CSV**（接近 100MB）的内存与耗时未压测；只用 100MiB+1KB 探针验证了 413 路径，未验证接近上限的解析成功路径。
2. **真实数据库导出形态**（Embase/WoS/Scopus 的 `.txt`/`.csv` 列名差异）未覆盖；仅用 RIS + 一个最小 CSV 头（`title,authors,year,doi,pmid`）验证 CSV 分支可用。
3. **前端/词典未涉及**（派单禁止）；`search_quality.*` 的 `message_key` 未登记十语言词典。
4. **并发**：未做多请求并发写同一 `run_items` 的竞争测试（`_WRITE_LOCK` 是进程内锁，跨进程仅靠 SQLite `BEGIN IMMEDIATE`；本轮未验证）。
5. **`b6dfc01e` 在同版本号 2 下加表的兼容问题**：按派单不重复评估（见 §一-4 末尾风险提示）。
6. **`workflow_migrations` 号段**：未使用（符合 D3-1），仅核对了 `_SCHEMA` 追加方式。
7. 未做 GitNexus 重跑（只读检出不能 `analyze`；`impact`/`detect-changes` 需主索引，本任务只读复审，且我没有编辑任何符号，故不适用；作者的 impact/detect 摘要仅作参考，未采信）。

---

## 六、结论

`VERDICT: FAIL`

骨架可交付（存储升级幂等、旧库容忍、权限门、上传限制、SQL 绑定、CSV 防护、"不写筛选/PRISMA"三重证明均实测成立），但 **F-1**（强证据自证使分子可被任意抬高）与 **F-2**（任何解析告警误降 partial 吞掉真实漏项）直接击穿任务书 §1/§3.1 的核心口径（"在实跑导出中找回的基准文献数"、"漏了哪篇"），必须修复后重审；**F-5**（跨类型同 DOI 自动 matched）违反任务书明文的"跨类型不得自动视为同一报告"。F-3/F-4/F-6 是输入校验与分页契约的实质缺陷，F-7 是掩盖 F-1 的测试覆盖缺口。**OpenAPI 未重新生成**（`test_w6_openapi_export.py` 2 红）为已知缺口，不计入本次判定，但合并前必须刷新。
