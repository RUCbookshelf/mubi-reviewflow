# T3-B 独立复审 · 检索质检 M2 候选词 / M3 语法校验 / M4 PRESS 复核

- 复审对象：只读检出 `D:/rf-irl-rev3b`，detached @ `b6dfc01e`（含第一阶段 `3d37a4b`）
- 复审者：独立上下文（未采信作者 REPORT，全部自测）
- 规程：`D:/rf-irl-scratch/00-PROTOCOL.md`；裁定：`LEDGER.md` D3-1..15
- 临时件：`D:/rf-irl-scratch/t3/B/review/`（只读树未改一字节；变异在 `review/mut/` 副本）

VERDICT 见文末。

---

## 0. 结论摘要（每核心一句）

| 核心 | 结论 |
|---|---|
| 1 M2 候选词 | **不通过**：默认词序/两计数/独立验证集/受控词/上限/数据隔离全部正确，但 **`variants` 数组顺序跨进程不稳定**（同语料重启进程输出不同，非逐字一致），且**缩写定义式在真实散文里失配**（`The role of … (SRL)` 不合并）。 |
| 2 M3 语法校验 | **基本通过**：四类用例、行列定位（多行 2:5）、`original_query` 原样、能力位诚实、草案门槛、未知方言 400、零三方依赖均实测成立；瑕疵=转译器派生警告硬编码 `1:1`。 |
| 3 M4 PRESS 权限 | **不通过（边界缺口）**：两账号真实走查下作者改评审项/状态/提交、第三人改他人回执、同一用户提同行均被正确拒绝；但**评审人可覆盖作者写的 `response` 字段**，违反「不得改他人回执中不属于自己的字段」。 |
| 4 存储升级一致性 | **通过**：T3-A 与 T3-B 的 `_SCHEMA` 逐字节相同；被 T3-A 升到 v2 的库在本阶段代码下 9 张质检表齐全、端点 200/201；v1 库只读零写（size/mtime 不变、marker 保持 1），写入才升级到 2。无「缺表 500」。 |
| 5 附录与边界 | **通过**：无回执时附录与基线代码输出**逐字节相同**（242 B 对照）；有回执注明版本与未完成项；CSV 公式注入已加 `'` 前缀；SQL 全参数绑定；`main.py` 本阶段零改动、`_task_visible_to` 未编辑；`test_w6_openapi_export` 15 passed。 |

---

## 1. 亲跑命令与结果

解释器 `E:/rf216-scratch/validation-venv312/Scripts/python.exe -X utf8 -I -B`，每文件一次调用、每次全新临时目录、`-p no:cacheprovider`，`TEMP/TMP/COBOOKSHELF_DATA_DIR` 指向同一新建目录（规程 §4）。

| 文件 | 结果 |
|---|---|
| `build/tests/test_irl3_lint.py` | 20 passed, 15 subtests passed |
| `build/tests/test_irl3_terms.py` | 18 passed |
| `build/tests/test_irl3_press.py` | 26 passed |
| `build/tests/test_irl3_capabilities_contract.py` | 13 passed |
| `build/tests/test_irl3_benchmark_runs.py` | 20 passed |
| `build/tests/test_w6_openapi_export.py` | 15 passed |
| `build/tests/test_scan_dynamic_sql.py` | 25 passed |
| `build/tests/test_216_entrypoint_coverage.py` | 8 passed |
| `build/tests/test_216_team_entry_static_gate.py` | 5 passed |

只读树 `git status --short` 全程为空（未改受跟踪文件、未提交）。

---

## 2. 核心 1 · M2 候选词

### 2.1 通过项（实测）

- **同进程确定性**：`extract_terms` 同输入两次 JSON 完全相等；HTTP 两次 `/terms` 的 `terms`（去 `ordinal`）相等，`run_id` 递增（1、2）。排序主键 `(-document_count,-occurrence_count,normalized,first_seen)` 为全序。
- **连字符/大小写合并保原拼写**：`Self-Regulated Learning` / `Self regulated learning` / `self-regulated learning` → 同一 `normalized="self regulated learning"`，`variants` 保留各原拼写；`COVID-19`/`Covid-19` → `normalized="covid 19"`，两种拼写都在。
- **两计数区分且自洽**：自造语料（doc1 含 `alpha beta` 两次、doc2 含 `alpha` 一次）→ `alpha: document_count=2, occurrence_count=4`；`beta: 1/2`。
- **独立验证集默认排除**：`purpose=independent_validation` 的集合默认不进候选，`excluded={"independent_validation_items":1,"sets":[{set_id,revision,purpose}],"reason":"default_holdout"}`；显式 `include_independent_validation=true` → `excluded.development_set_reuse=true` + `issues:[search_quality.development_set_reused]`。
- **只读本人筛选员库**：团队任务里成员 private 库塞入专有词，属主 `/terms` 的 `article_count=1`（只含属主库），专有词不出现；成员本人调 `/terms` 得 403（D3-14 属主写）。
- **受控词待核**：同一词 `mesh(verified)+eric(unverified)` → `verification="pending"`、`controlled_source="mesh,eric"`；仅 mesh(verified) → `verified`。
- **`max_terms` 超限**：`max_terms=201` → 400 `search_quality.term_params_invalid`，`params.max_terms=200`（不静默截断）。

### 2.2 不通过项

**F1（FAIL）· `variants` 顺序跨进程不稳定 → 同输入重启后输出非逐字一致。**

- 证据（10 次独立进程调用同一语料）：两条标题分别给同一短语定义两个缩写 `SRL`、`SRLA`，`variants` 出现 `["SRL","SRLA"]`（6 次）与 `["SRLA","SRL"]`（4 次）两种字节序；纯函数级 12 次同现象。三缩写时出现 5 种排列。
- 根因：`coscreen/search_quality.py:1478` `abbreviations: dict[str, set[str]]`，`:1497` `set().add(abbr)`，`:1522-1527` 直接 `for abbr in abbrs` 遍历 `set` 并 append 到 `entries[phrase]["spellings"]`；`:1593-1600` 原样输出 `variants`。Python 的 `str` 哈希逐进程随机化，集合迭代序即随机。
- 最小修法：`:1525` 改为 `for abbr in sorted(abbrs):`；并在 `:1593` 输出前对 `variants` 排序（`term` 仍取 `spellings[0]`，`spellings` 的字面量部分由文档序决定、本已稳定）。

**F2（FAIL）· 缩写定义式在真实散文里不合并（简称合并能力名存实亡）。**

- 证据：`_abbreviation_definitions("The role of self-regulated learning (SRL) in MOOCs")` → `{'SRL': 'the role of self regulated learning'}`；`"Effects of cognitive load (CL) on learning"` → `{'CL': 'effects of cognitive load'}`。该「短语」在前面的 n-gram 表里不存在（首词为停用词被过滤），于是 `extract_terms` 中 `if phrase not in entries: continue` 直接跳过，`SRL` 不与 `self regulated learning` 合并：实测 `abbreviation=false`、`document_count` 分离（`srl` 与 `self regulated learning` 各算）。仅当短语恰好位于标题/句子开头（测试夹具形状）时才合并。
- 根因：`coscreen/search_quality.py:1328-1330` `_ABBR_DEF_RE` 的 `phrase` 组允许最多 7 个任意英文词（含 `the/role/of/and` 等），未限定为「多词短语」。
- 最小修法：在 `_abbreviation_definitions`（`:1487-1497`）取到 `phrase` 后剥离前导停用词并限制为末尾 ≤4 个实词（`while words and words[0] in _EN_STOPWORDS: words.pop(0)`），或把正则收紧为「1–4 个非停用词」。

---

## 3. 核心 2 · M3 语法校验

### 3.1 通过项（实测）

- **四类用例**（pubmed/wos/eric/ebscohost）：括号错误 `unbalanced_parentheses`（severity=error，指向未闭合的左括号）；混用字段 `mixed_dialect_syntax`（PubMed 的 `TS=`、WoS/ERIC/EBSCO 的 `[tiab]`）；邻近无法等价 `proximity_not_equivalent`（PubMed `[Title/Abstract:~3]`→WoS、WoS `NEAR/3`→PubMed）；正常检索式 `fatal=false` 且无 error。
- **`line,column` 指向真实位置**：多行 `a[tiab]\nAND (b[tiab]\nOR c[tiab]` → 未闭合左括号报 `(2,5)`，`line_text="AND (b[tiab]"`；`cancer AND (therapy OR "side effects"` → `(1,12)`（正是 `(` 的列）。
- **`original_query` 原样回传**：含前后空白、`\t\r\n`、全角 `（）` 的输入逐字符相同。
- **能力位诚实**：`full_parse:false`、`parser_backend:"builtin"`、`wos/eric/ebscohost` 的 `translate_to=[]`；`pubmed.translate_to=["wos","eric"]`；逐方言公布实际 `checks`。
- **草案门槛**：仅 PubMed→WoS/ERIC 且无致命错误时给 `translated_draft`（含 `degraded`/`warnings`/`manual_review`/`blocked`）；有 error → `null`；不支持组合 → `translation_unsupported` 警告 + `null`。
- **未知方言 400**：`dialect="medline"` → 400 `search_quality.dialect_invalid`（带允许列表）；空检索式 → 400 `query_required`；超 4000 字符 → 400。
- **零第三方依赖**：`coscreen/search_query_lint.py` 仅 import `re`/`typing`/`__future__` 与 `coscreen.search_strategy`；全仓 `3083689..b6dfc01e` 无任何 requirements/lock/notice/pyproject 变更（`git diff --name-only` 过滤为空）。

### 3.2 不通过 / 瑕疵项

**F4（须修）· 转译器派生警告的行列恒为 `1:1`，不指向真实字段。**
- 证据：`cancer[mh] AND 2010:2020[dp]` → `mesh_unmapped_semantics` 报 `1:1`，而 `[mh]` 实际在第 12 列；`x AND cancer[mh] AND y[mh]` 两条警告均 `1:1`。
- 位置：`coscreen/search_query_lint.py:579-590`（`"line":1,"column":1` 硬编码）。
- 最小修法：在 `_translate` 里按 `params["field"]` 在原文中定位 `[<field>]` 的 `start`，改调 `_issue(text, code, severity, start, ...)`。

**建议（非阻断）**
- 全角括号 `（…）` 被当普通词元，`（cancer AND therapy）`/`cancer AND（therapy` 均 `fatal=false`（不识别、不报错）。属方言符号级检查的已知边界，建议在能力位 `limits` 注明「仅识别半角括号」。
- `translation_unsupported` 用裸 `_issue(..., 0)`，行列无实际含义（可接受，属提示性 warning）。

---

## 4. 核心 3 · M4 PRESS 权限模型（重点）

### 4.1 两账号真实走查（owner / member / third，server 模式 + TestClient）

| 动作 | 结果 | 判定 |
|---|---|---|
| 作者自查 `mode=self` | 201，reviewer==author | ✅ |
| 作者自己提同行 `mode=peer` | 409 `peer_requires_other_user` | ✅ |
| 另一参与者（持 grant）提同行 | 201，reviewer=member/author=owner | ✅ |
| 作者改评审人的检查项状态 | 403 `not_review_owner` + `reason=author_response_only` | ✅ |
| 作者改评审人的 `locator` / `comment` | 403 同上 | ✅ |
| 作者对同行回执 `submit` | 403 `reason=author_cannot_submit` | ✅ |
| 作者写 `response` | 200，事件 `actor.role="author"`，状态仍由评审人决定 | ✅ |
| 第三人（非参与者）PUT 他人回执 | 403 `task_forbidden` | ✅ |
| 第三人提同行 | 403 `task_forbidden` | ✅ |
| 第三参与者（受邀、非作者/评审人）PUT 他人回执 | 403 `not_review_owner` | ✅ |
| 篡改请求体 `reviewer_user_id/username` | 被忽略，服务端取 JWT | ✅ |
| 旧 `expected_revision` | 409 `revision_conflict`（含 actual_revision） | ✅ |
| 缺 `expected_revision` | 400 `expected_revision_required` | ✅ |
| 并发两个 PUT（同一 revision） | 一个 200、一个 409，revision 只 +1 | ✅ |
| 事件留痕 | `create/set_check/add_comment/respond/confirm/submit`，每条含 `actor{user_id,username,role}` 与 `before/after` | ✅ |
| 策略修订后旧回执 | GET 200，`status=superseded`、`stored_status=confirmed`；`?strategy_id&version` 可列；`?current=true` 只汇总当前定稿行 | ✅ |
| 单人任务能力位 | `peer_review:false`；邀请成员后 `true`（成员与属主视角均 true） | ✅ |
| 六维状态机 | 全 confirmed/not_applicable→confirmed；有 comment 且全离开 not_started→submitted；submit 但有 not_started→400 `press_submit_incomplete`（列剩余维度） | ✅ |

### 4.2 不通过项

**F3（FAIL）· 评审人可以覆盖作者写的 `response`，违反「不得改他人回执中不属于自己的字段」。**
- 证据（同一 peer 回执，真实两账号）：member 评审人置 `free_text=comment` → 作者 PUT `response="author reply"`（rev 3）→ 评审人再 PUT `response="reviewer overwrote"` → **200，且响应里 `response` 已被覆盖为 `"reviewer overwrote"`**，事件再记一条 `respond`（actor=reviewer）。作者的回复内容被抹掉。
- 位置：`coscreen/search_quality.py:1870-1883`（`_clean_checks` 对 `response` 无条件覆盖）+ `custom_backend/search_quality_api.py:739-755`（API 只限制「作者」，未限制「评审人不许改 `response`」）。
- 最小修法：在 check 里持久化 `response_by`（`author`/`reviewer`）；写 `response` 时记录；`_clean_checks` 收到 reviewer 角色且 `response_by=="author"` 且新值与旧值不同 → 抛 `not_review_owner(reason="response_owned_by_author")`。自查（reviewer==author）不受此限。

**注（非缺陷）**：`?current=true` 对「当前定稿策略」返回的仍是 `superseded` 的旧回执（其策略已被 revise）。这符合设计「当前版按自身状态显示、旧回执可回看」，仅提示前端按 `status` 区分展示。

---

## 5. 核心 4 · 存储升级一致性（重点）

### 5.1 实测结论：无「缺表 500」

- `git diff 3d37a4b..b6dfc01e -- coscreen/search_strategy.py` **只有 12 行**（附录回执钩子 + helper），`_SCHEMA` 段 T3-A 与 T3-B **逐字节相同**（diff 无输出），9 张 `search_quality_*` 表在 T3-A 已全部进 `_SCHEMA`。本阶段没有新表、没有新列、`SCHEMA_VERSION` 仍 2。
- 用 `git archive 3d37a4b` 的**第一阶段代码**真实建库（marker=2、9 张质检表、含 `search_quality_term_runs/term_candidates/press_reviews/press_events`），再用第二阶段代码打开：`appendix` 200、`capabilities` 200、`benchmark-sets` 200、写基准集 201、`/terms` 200、`/press-reviews` 200；`press × term_candidates` 列数 14/12 与 DDL 一致。**不存在缺表导致的 500。**
- 被基线（v1）代码建库后：只读端点（appendix/benchmark-sets/press-reviews/lint/capabilities）全 200，且库文件 `(size,mtime_ns)` 前后完全相同、marker 仍 `1`（只读不升级、不建表）；只有写操作（创建基准集）才 `executescript(_SCHEMA)` 升到 marker `2` 并补齐全部 9 表。
- 结论：D3-1「读端点容忍旧库不升级」与「写时补建」均成立；本阶段 12 行改动不引入迁移风险。**通过，无修法要求。**

---

## 6. 核心 5 · 附录与边界（重点）

| 检查项 | 实测 |
|---|---|
| 无回执附录与基线逐字节相同 | **是**。同一任务（3 个 final 策略，含备注）分别用本阶段 HTTP 与**基线代码** `coscreen.search_strategy.appendix_text` 生成：`identical=True`，均 242 B，无「复核回执/未完成项」。 |
| 有回执附录 | 追加 `### 复核回执（版本 1）` + `自查：0/6 已完成，1 项待修改` + `未完成项：…`（含「第 N 行」/「概念块」）；版本取自回执绑定的策略版本，非「最新版」。 |
| 旧库守卫 | 真库删掉 `search_quality_*` 表后，附录仍 200 且不追加回执段（`except sqlite3.OperationalError` 生效），`press-reviews` 列表 200。 |
| CSV/JSON 导出公式注入 | 评论写 `=cmd\|' /C calc'!A0`，导出 CSV 单元格为 `'=cmd…`（已加前缀），BOM 存在；JSON 导出结构正常。 |
| SQL 参数绑定 | 全仓新增 `execute/executemany` 均为常量字面量 + `?`；对 `f"/%.format/+/SELECT` 拼接扫描为空。无 `eval/exec/subprocess`。 |
| `custom_backend/main.py` | 本阶段 `git diff 3d37a4b..b6dfc01e -- main.py` **为空**；累计 diff 仅 7 行（上传规则 + 一行注册），`def _task_visible_to` 定义未被编辑。 |
| `_task_visible_to` | 仅作为工厂回调传入，未编辑（累计 diff 无该定义行）。 |
| OpenAPI 一致 | `test_w6_openapi_export.py` 15 passed；`test_irl3_capabilities_contract` 校验了 10 条 quality 路径在 `app.openapi()` 中。 |

**结论：通过。**

---

## 7. 变异自证（在 `D:/rf-irl-scratch/t3/B/review/mut/` 副本上做，逐次还原）

| # | 变异 | 对应用例 | 结果 |
|---|---|---|---|
| M1a | M2 排序去掉 `normalized,first_seen`，只留 `(-doc,-occ)` | `test_irl3_terms.py` | **仍绿（18 passed）→ 覆盖缺口**：无「doc/occ 全等、仅 normalized 不同」的并列夹具 |
| M1b | M2 排序第三键改 `hash(normalized)`（即依赖哈希随机序） | `test_irl3_terms.py` + 跨进程探针 | **仍绿（18 passed）**；跨进程输出 `['beta','alpha','gamma']` vs `['alpha','beta','gamma']` → **覆盖缺口** |
| M2 | `_line_col` 恒返回 `(1,1)` | `test_irl3_lint.py` | **6 failed**（括号定位 ×4 方言子测试、多行定位、ebsco 列号） |
| M3 | 允许作者改评审人的检查项（删掉 `author_response_only` 判定） | `test_irl3_press.py` | **1 failed**（`test_only_reviewer_may_update_review`：403→200） |
| M3b | 允许同一用户提交同行（注释掉 `peer_requires_other_user`） | `test_irl3_press.py` | **1 failed**（`test_peer_requires_another_user`：409→201） |
| M4 | 无回执时也追加复核段（去掉 `if not rows: return []`） | `test_irl3_press.py` | **1 failed**（`test_appendix_unchanged_without_receipts`） |
| M5 | `document_count = occurrence_count` | `test_irl3_terms.py` | **3 failed**（两计数、连字符合并、本人库） |

红侧敏感：行列、作者越权、同一用户同行、附录零变化、两计数 —— 均能变红。**覆盖缺口**：M2 排序的两个变异（M1a/M1b）都不能变红，说明 `test_repeated_runs_are_byte_identical`（`build/tests/test_irl3_terms.py:356`）只做**同进程两次调用**且没有「并列/多缩写」夹具，无法兑现任务书「含重启进程后逐字一致」——这正是 F1/F2 漏网的原因。

---

## 8. 发现清单（分级）

### FAIL

1. **F1 `variants` 跨进程顺序不确定** — `coscreen/search_quality.py:1478,1497,1522-1527`（set 迭代）、`:1593-1600`（输出）。同语料重启进程 `variants` 可为 `["SRL","SRLA"]` 或 `["SRLA","SRL"]`，违反「同输入同配置两次运行逐字一致」。修法：`for abbr in sorted(abbrs)`，输出前对 `variants` 排序。
2. **F2 缩写定义式在真实散文里不合并** — `coscreen/search_quality.py:1328-1330`（正则 phrase 组可含 7 个任意词）、`:1487-1497`（`if phrase not in entries: continue` 直接丢弃）。`The role of self-regulated learning (SRL)` 得到 `SRL → "the role of self regulated learning"`，永不与短语候选合并，`abbreviation=false`、`document_count` 分离。修法：剥离前导停用词并限 1–4 实词。
3. **F3 评审人可覆盖作者的 `response`** — `coscreen/search_quality.py:1870-1883` + `custom_backend/search_quality_api.py:739-755`。两账号实测 200 覆盖成功。修法：check 增 `response_by`，评审人改作者回复 → 403 `not_review_owner(reason="response_owned_by_author")`。

### 须修

4. **F4 M3 转译器派生警告 `line/column` 恒为 1:1** — `coscreen/search_query_lint.py:579-590`。`[mh]` 在 12 列却报 1:1。修法：按 `params["field"]` 在原文定位后传真实 offset。
5. **F5 M2 确定性测试不足**（覆盖缺口，导致 F1/F2 漏网）— `build/tests/test_irl3_terms.py:356`。修法：新增 `subprocess` + 不同 `PYTHONHASHSEED` 的逐字节对比；夹具加入「两条 df 并列」「同一短语两个缩写」「散文前缀 + 括号定义」。

### 建议

6. M3 只识别半角括号，全角 `（）` 静默当词元（`search_query_lint.py:190-212`）；建议能力位 `limits` 注明。
7. M2 的 `source_hits/missing_hits` 截断 5 条（设计已声明），若前端需完整证据应另建端点（作者已在未完成项披露，同意）。
8. `test_irl3_terms.py` 的 `test_repeated_runs_are_byte_identical` 比较前把 `ordinal` 之外的字段取出；`variants` 虽包含在内，但同进程集合序稳定，故形同虚设（并入 F5）。

---

## 9. 未覆盖范围（如实）

- 未联网调用 PubMed/ERIC/WoS/EBSCO；M3 仅符号级本地探针。
- 未做 100 MB 级筛选员库压力/内存测试。
- 并发仅用 2 线程 in-process PUT（server 模式）；未做多进程/多 uvicorn worker 真并发。
- 未测桌面（非 server）模式下的 `legacy_owner_unset` 放行分支。
- 未测前端（规程禁止），`search_quality.*` 的十语言 `message_key` 未验证。
- 变异只针对 M2/M3/M4 与附录；M1 既有路径未变异（超出 T3-B 范围）。
- 未复核「任务整包不含 `search_strategies.sqlite3`」既有缺口（设计 §12.6 已声明，不属本阶段）。

---

VERDICT: FAIL

（三处 FAIL 级：F1 M2 `variants` 跨进程非逐字一致；F2 缩写合并在真实散文失效；F3 评审人可覆盖作者回复。其余 M2 计数/隔离/受控词/上限、M3 四类用例与能力位、M4 两账号越权矩阵、存储升级、附录逐字节不变、CSV 注入、SQL 绑定、main.py 零改动、OpenAPI 均实测通过。均为最小修法，未动手改。）
