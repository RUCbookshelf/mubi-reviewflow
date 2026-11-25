# T1-E 入口统一 · 独立复审报告（异构复审者）

VERDICT: PASS-with-notes

- 受审对象：分支 `feature/irl-1c-entry-unification`，范围 `54a4693..79518a0`（`92bf03b`→`5115b32`→`79518a0`）。
- 复审副本：`D:/rf-irl-rev1k`（detached @`79518a0`，全程只读、未改任何仓库文件、未提交/未 stash）。
- 复审方法：全部结论出自本复审者自造数据与亲跑命令，不采信作者用例结果；作者报告只当线索。
- 探针与驱动（草稿区，保留）：`review/probe_unit.py`（21 组分类边界）、`review/probe_e2e.py`（7 组端到端场景）、`review/probe_perf.py`（批量性能）、`review/mutate_apply.py`（变异驱动）、`review/NOTES.md`（第 45 分钟落盘）。

## 1. 矩阵 E1–E11 × 五入口（独立实测）

五入口 = RIS `/import`、CSV `/import`、Zotero 本地 `/zotero-local/import`、ERIC 站内检索 `/eric/import`、更新检索 `/living-review/check-now`（受保护）。判定层五入口同缝：`review_imports_api.py:203 store.prepare` 唯一写库判定点。

| 格 | 结论 | 独立证据（本复审者自造数据） |
|---|---|---|
| E1 同 DOI 相容 | **达标**（ERIC 有形态备注） | 自造探针 P1：csv/zotero/living `confirmed_duplicate_count=1`、文献 1 行、2 来源；eric `staged/exact_doi`、`confirmed_duplicate_count=0`——身份判定同（exact_doi），行留暂存等元数据提案（作者测试 `assert_confirmed` extra_metadata 分支如实断言；但作者 REPORT §2「非受保护四入口 confirmed_duplicate_count=1」措辞不实，eric 实为 staged）。作者探针 S3 表亦复现 |
| E2 同 DOI 类型冲突 | **达标** | 单元探针：同 DOI+THES/JOUR → `identity_conflict`，fields=[item_type]；同 DOI 载体不同 → fields=[journal] |
| E3 同题同作者同年无 DOI 类型不同 | **达标** | 作者探针 S1 五入口全部 `awaiting=1`（复现）；单元探针 I03 THES vs JOUR → identity_conflict(item_type)；重定标用例（见 §6）更严 |
| E4 同刊同作者同年同题卷页不同 | **达标** | 单元探针：同 vol/pages 差异 → identity_conflict(fields=volume/pages)；卷页全同的控制组 → identity_conflict(title_only_evidence)（无 DOI 完全同题本身即待核，两格一致） |
| E5 原样重导 | **达标**（口径备注） | 作者探针 S3/自造 P5：同字节重放幂等（记录不增、occurrence 按契约累加）；**同内容换新文件（无 DOI、非 RIS）→ awaiting_identity_review**——符合 handoff §3.1.1「不同来源不能证明同一次识别 → 待核」，但用户视角的「重导」若指换文件会见到待核而非幂等；RIS 生成键层（2.1.3）不受影响（`test_r7_mm6_key_migration` 11P、`LegacyAutoKeyReimportTests` 35P+14sub 亲跑绿） |
| E6 弱相似 | **达标** | 自造 P2：同题不同作者 → 2 active + 旧标题组 1 + await=0；年份差 1 → 同形态；单元探针：副标题/缩写展开/RCT 尾注/单方 DOI/共享 (issn) → broad_candidate；E9 两 DOI 同题 → distinct（2 active、无合并、旧组 1） |
| E7 不传递吞并 | **达标** | 自造 P6：A(THES)~B(JOUR)~C(JOUR 同刊) 三连导入 → 逐对 2 个 identity_conflict 候选、文献 1 行、无吞并 |
| E8 确认「不同报告」不覆写 | **达标** | 自造 P7：not_duplicate 确认后 csv 重导 → 重新待核 + 新候选，确认未被覆写（与既有 I07 用例一致，亲跑绿）；旧路由/AI 通道由既有用例钉住（`test_confirmed_different_not_overwritten_by_reimport_or_ai`，24P 内含） |
| E9 两个不同有效 DOI | **达标** | 单元探针 + P3：distinct、绝不自动合并；处置为两条激活（非待核）。「冲突优先转人工」不适用于此项：不同 DOI 是「证伪同一」而非「证据不足」，激活为两条独立记录正确 |
| E10 更新检索同规则 | **达标**（判定层） | E1–E6 的 living 列全部与其余入口一致（作者探针五行一致 + 自造 P1 living confirmed）；受保护不激活/摘要同形属实。`search_run_id` 接线不在本阶段（作者 §9.6 披露，D1-16 既有口径），`SearchRunBindingTests` 走 /import 路径绿 |
| E11 同批两文件/顺序无关 | **达标** | 作者用例 `test_e11_batch_and_reverse_order_agree` + 既有 `test_reverse_order_and_batch_same_disposition` 亲跑绿；变异 V4（丢 batch_new）使其变红，证明同批两文件确经批内判定 |

摘要同形：`summary_shape()` 断言六字段 + identity_summary 五子键（新套件逐格调用）；`test_irl_identity_occurrences` 24P 含受保护/旧路径不对称口径（D1-55）既有断言。

## 2. 九项复审结论（逐项）

### 2.1 矩阵边界压实（已实测）
`review/probe_unit.py`，21 组 × 对称性检查，全部亲测：
- 题名仅差大小写/全半角标点 → identity_conflict（`_norm_title` NFKC+casefold+标点折叠，与 review67 L-09 同源）；
- 题名尾部「: 一项随机对照试验」→ broad_candidate（token_set_ratio≥90，激活不阻断）；
- 年份差 1（同题同作者）→ broad_candidate（弱相似）；
- 期刊不同（同题同作者同年同型）→ identity_conflict(fields=[journal])——会议摘要 vs 期刊会拦成待核（偏严、安全方向）;
- 学位论文 vs 期刊（I03）→ identity_conflict(item_type)；预印本 vs 正式版（含年份差）→ **broad_candidate**（见新发现 N-2）；勘误/关注声明无专门形态（按题名/类型内容判定）；
- 共享 (issn) 样式 DOI → broad_candidate(journal_level_identifier)，对称处理正确；
- 分类函数对 (a,b)/(b,a) 对称。

### 2.2 入口清单（已实测接线）
唯一缝隙 `custom_backend/review_imports_api.py:203`（`store.prepare`）。接线核实：`main.py:4612`(/import)、`main.py:4631`(/import-batch)、`zotero_local_api.py:635`、`eric_search_api.py:798`、`eric_incremental_api.py`（合成虚拟 RIS 经 upload）、`living_review_plugin.py`（受保护 upload）。`upsert_articles` 另两处（`review_imports_api.py:472` initial_save、`review_imports.py:831` activate）只消费 prepare 产出的 plan。`/import-batches/{id}/activate`、AI 元数据端点、更正替换提交均不引入新的题录内容判定路径。**未发现绕过内容分类的产品入口。**

### 2.3 重导幂等与生成键层（已实测）
`_record_id`/`_fallback_id` 层零改动（diff 仅 `prepare` 三处 + import 一行）；`test_r7_mm6_key_migration` 11P、`test_r6_dedup_regressions`（含 `LegacyAutoKeyReimportTests`）35P+14sub、`test_r8b_fl2_web_stabilize_hash`（作者跑）均绿，前两者亲跑。

### 2.4 人工处置稳定性（部分实测）
E8 见 §1；「同一报告」确认合并（duplicate+keeper_key）由作者 E7 用例亲跑覆盖；「稍后处理」保持待核由候选 status 机制既有断言覆盖。**成员视角未测**（见 §6 未验证范围）——但改动不触 `sync_shared_articles`/`WorkflowRuntime.context`（零改动核实），投影路径无新逻辑。

### 2.5 摘要与计数同形（已实测）
六入口响应字段形状由 `summary_shape` 逐格断言（亲跑 9P+38sub）；`identity_summary` 由 `disposition_counts` 派生（`review_imports_api.py:535-541`）；受保护路径 staged 语义与旧路径激活语义分别有专断言（`assert_confirmed` 的 protected / extra_metadata / 激活三分支）。如实。

### 2.6 重定标合理性（已实测，读 diff + 亲跑）
`test_irl_identity_occurrences` I05 用例：旧断言 `awaiting==0 且 title_review_pending>=1`（第二条激活进文献表、只落旧标题组）→ 新断言 `awaiting==1、activated==0、conflict_fields 含 item_type、文献表只有 A、C 待核`。**更严而非放宽**：旧断言钉的恰是 D1-53 要根除的「两条都已激活」旧形态；I05 实质（共享来源键不自动合并，confirmed==0）保留。被点名四个套件（dedup_u1/r6/r9_l1_dedup_db/g5）零改动且全绿（亲跑）——核实成立：它们走 `find_duplicates`/`upsert_articles` 内部机制。**「内部机制与 Web 入口仍是两套」的隐患**：`coscreen/cli.py:278` 与 `coscreen/living_review.py:538` 仍直调 `upsert_articles`，不经内容分类；核实产品 HTTP 路径不引用它们（`custom_backend/main.py` 仅注释提及 living_review 纯计算模块），作者 §9.2 已如实披露。定性：脚本旁路，非产品路径，建议级（见 N-4）。

### 2.7 性能（已实测）
`review/probe_perf.py`（直调 `store.prepare`，同数据三档）：
- 1000 条无 DOI 全新题录 + 3000 行库：**11.7s**；2000 条：**56.7s**（负载下测量，倍率可信）——**2× 批量 ≈ 4.8× 耗时，二次增长**；
- 同规模但 incoming 带库内匹配 DOI（走既有 DOI 先验分支、跳过新分类块）：**0.2s**——隔离出新分类块的代价几乎全部来自新块；
- 根因（读码 `review_imports.py:614-617`）：每条 incoming 都 `peers.extend(... for seen in batch_new)` 重新 `json.loads` + `Article.from_dict` **全部**先前行 → 同批 O(n²) JSON 解析 + O(n²) classify（无早退时含 rapidfuzz）。库内索引（peers_by_doi/peers_by_title）预筛有效，但**同批记录没有走索引**。外推：4000 条 ≈ 4 分钟、8000 条 ≈ 16 分钟，批量导入几千条的真实场景会显著变慢。修复方向明确：把 batch_new 增量并入同一两路索引（与库内 peers 同模式），即可 O(n) 化（作者在 §8.6 声称「预筛与全量等价」，对库内成立、对同批未成立——报告未披露同批 O(n²)）。

### 2.8 测试质量（已实测）
新套件 9P+38sub、identity_occurrences 24P、import_entries 5P 亲跑绿；15 个回归套件见 §5（12 个已亲跑全绿，6 个在尾批）。作者声称的变异 M1–M4 我未复跑，改用**自造 6 变异**（见 §4）。

### 2.9 范围、行尾、禁改项（已实测）
- `git diff --stat 54a4693..79518a0`：仅 4 文件（review_identity.py +108、review_imports.py +69/−5、新测试 462 行、identity_occurrences 重定标），**custom_backend/ 零改动**（含 `review_imports_api.py`，作者声称属实）；
- 四个禁改符号所在文件 diff 0 行；`WorkflowRuntime.context`、`_screener_db`、`sync_shared_articles`、`sync_catalog` 零改动；
- 行尾（字节计数法，非管道正则）：4 文件 CRLF=0、bare CR=0，全 LF；
- 动态 SQL：新块仅常量 SQL 字符串，无新拼接；`test_scan_dynamic_sql` 在尾批亲跑（见 §5）；
- GitNexus `detect-changes -s compare -b 54a4693`（cwd=D:/rf-irl-rev1k，-r=E:/mubi-reviewflow）：4 files / 2 symbols（prepare + apply_keeper_fill 指纹随动）/ risk low / 0 processes——与作者报告一致。

## 3. 新发现（分级）

**必须修**：无。

**应修**：
- **N-1（性能）prepare 同批分类 O(n²)**：证据与数字见 §2.7。复现：`review/probe_perf.py <repo> <scratch> 3000 2000`。位置 `coscreen/review_imports.py:614-617`（batch_new 全量重解析）。批量导入几千条时新增分钟级耗时，且随批量平方增长；修复面小（batch_new 并入增量索引）。

**建议**：
- **N-2（边界裁定）无 DOI 路径「年份不同」优先于类型/载体冲突**：同题同作者、年份差 1、类型/载体也不同（如预印本 RPRT/2019/bioRxiv vs JOUR/2020/期刊）→ broad_candidate（两条激活+旧组提示），而同 DOI 同情形 → identity_conflict 待核。两路径不对称；不违反矩阵字面（E6「年份不同」→弱），但「预印本 vs 正式版」恰是误并风险形态，是否要升待核值得主控裁定。位置 `coscreen/review_identity.py:429-431`（year 检查先于 publication_conflict_fields）。
- **N-3（报告措辞）REPORT §2 E1 写「非受保护四入口 confirmed_duplicate_count=1」**：eric 实际 `staged/exact_doi`、confirmed=0（元数据提案留暂存）。代码与测试如实（extra_metadata 分支），仅报告措辞不实。
- **N-4（两套机制残留）**：`coscreen/cli.py:278`、`coscreen/living_review.py:538` 仍直调 `upsert_articles`，不 经内容分类。非产品 HTTP 路径（作者披露），建议在交接文档明示「仅 Web 导入走统一判定」，或后续任务给库函数接同一分类。
- **N-5（E5 语义）同内容换新文件重导 → 待核**（无 DOI、非 RIS 入口）：符合 handoff §3.1.1，但与「重导幂等」的用户预期有张力，建议在交付说明里写明「幂等=同字节重放/同生成键；换文件换键=按内容判定」。
- **N-6（测试缺口）弱相似四轴只钉两轴**：V2（年份差 1 → 弱）与 V6（单方 DOI → 不阻断）两条轴被过度收紧时无套件用例变红（见 §4）。建议按作者 E6 用例样式补钉。同分支的 V3/V5 绿说明 `classify_content_pair` 的同 DOI 分支无直接单测（行为由旧证据门执行且已钉）。

## 4. 自造变异（6 个，逐个打在草稿区副本 `review/mut/`）

| # | 变异 | 目标 | 结果 |
|---|---|---|---|
| V1 | 内容分类只对 RIS 生效（`source_format=='ris'` 门） | 绕过分类 | **红**：entry_unification 4 failed（csv/zotero/eric/living 子用例） |
| V2 | 年份兼容恒真（`_years_compatible_pair` → True） | 弱相似年份路径失效 | **绿**（9P+38sub、24P）＝套件缺钉（见 N-6） |
| V3 | 同 DOI 分类去掉 item_type 冲突（E2 弱化） | 类型冲突漏判 | **全绿**（9P+38sub、24P）——见下分析 |
| V4 | 同批 peers 丢掉 batch_new（同批两文件不经批内判定） | E11 缺口 | **红**：entry_unification 1 failed（E11 同批子用例） |
| V5 | 期刊级样式 DOI 当身份 DOI（去 (issn) 守卫） | E6 第三段弱化 | **绿**（两套件）＝可观察等价、缺直接钉（见下） |
| V6 | 单方 DOI 拦成 identity_conflict（过度收紧） | 反向过紧钉子 | **绿**（两套件）＝套件缺钉（见 N-6） |

每次变异 apply→跑 2 套件→restore（`review/mutations.log` 全程留档）。2 红 / 4 绿；绿者逐一分析如下。

**V3 全绿的分析（读码核实，非缺陷但值得知道）**：`classify_content_pair` 的「双方身份 DOI 相等」分支在 `prepare` 里**实际不可达**——同 DOI 的对子在此前总会被既有 DOI 先验路径（`by_doi`/`pending_dois` → `identity_evidence`）截走：库内活动行走 `by_doi`、既有暂存行走 preamble 预载的 `pending_dois`、同批前行走同轮 setdefault 的 `pending_dois`，且新块 peers 索引里同 DOI 的 ref 已被 `seen_keys` 从题名索引去重。因此 E1/E2 的行为由**旧证据门**（`identity_evidence`，其 publication_conflict_fields 含 item_type）执行并有测试钉住（V3 全绿恰证明 E2 断言不依赖新分支）。含义：①行为无缺口；②新分类函数的同 DOI 分支目前是**防御性冗余代码**，没有直接单测钉住（我的单元探针覆盖了它）；③作者报告「分类函数给出 E1/E2」的表述与实际执行路径（旧证据门）有出入。建议：给 `classify_content_pair` 补直接单元断言（或明确其同 DOI 分支与 `identity_evidence` 的单一事实源关系），避免日后两处分叉。

**V5 绿的分析**：E6 的 (issn) 子用例断言 await=0/confirmed=0/activated=1；去掉 (issn) 守卫后两条不同题记录走 no-DOI 路径 → distinct → 同样激活，可观察结果相同——该分支无套件级「禁止把样式 DOI 当身份键」的钉（只有我的单元探针直接钉住）。属测试钉薄弱，非行为缺陷。

**V2/V6 绿＝测试缺口（N-6）**：弱相似四轴里套件只钉了两轴（作者不同、期刊级标识）；「年份差 1 → 弱」（V2）与「单方 DOI → 不阻断」（V6）两条轴被过度收紧成待核时**没有任何套件用例变红**——而「弱相似被过度拦成待核会让大量正常导入卡住」正是任务书点名的风险方向。行为本身在 HEAD 上正确（我的单元探针 + P2/P4 端到端亲测），建议按作者 E6 用例的样式补这两轴的钉子。

## 5. 亲跑测试（逐文件，独立临时目录，cwd=D:/rf-irl-rev1k）

```
test_irl_entry_unification      9 passed, 38 subtests
test_irl_identity_occurrences   24 passed
test_irl_import_entries          5 passed
test_r7_mm6_key_migration       11 passed          （2.1.3 键层）
test_r6_dedup_regressions       35 passed, 14 subtests（LegacyAutoKeyReimportTests，零改动）
test_dedup_u1_regressions       47 passed, 38 subtests（零改动）
test_r9_l1_dedup_db             19 passed（零改动）
test_2_1_5_g5_merge_rules       41 passed, 33 subtests（零改动）
test_parser_regressions         76 passed, 4 subtests
test_import_review_actions      13 passed
test_import_review_projection    6 passed
test_r9_l3_import_undo_files    10 passed
test_zotero_local_api           35 passed, 32 subtests
test_r11_eric_search            43 passed, 1 skipped, 22 subtests
test_2_1_5_w4_eric_incremental  32 passed（派单写的 test_w4_eric_incremental.py 实际不存在，正确文件名如左）
test_2_1_5_import_ai_assist     23 passed
test_w6_openapi_export          15 passed
test_scan_dynamic_sql           25 passed
```

全部 18 文件亲跑全绿，0 failed。

## 6. 未验证范围

1. 成员视角（团队任务成员库投影与属主一致性）——未构造团队场景；风险低（改动不触共享/投影符号）。
2. 浏览器/UI；并发导入（两入口同内容同时 prepare）。
3. 空闲机器上的性能绝对值（本机测量时后台有并行测试负载，倍率可信、绝对值偏高）；>5k 行真实库基线对比。
4. 作者 M1–M4 变异未复跑（用自造 V1–V6 替代）。
5. AI 建议后重导的端到端组合（依赖既有 I07 用例的渠道结构断言）。
6. 更新检索 `search_run_id` 接线（不在本阶段范围，D1-16）。
7. 变异 V2/V6 已终态（全绿＝套件缺钉，见 §4 与 N-6；行为本身已由单元探针与端到端 P2/P4 证实正确）。

## 7. 结论

判定层、五入口接线、矩阵 E1–E11、重定标方向、范围纪律（custom_backend 零改动、四禁改符号零改动、全 LF、detect-changes 低风险）全部独立复核成立。E2/E3 强相似冲突与 E6 弱相似的边界判得干净，未见「该待核被激活」或「弱相似被过度拦」。**PASS-with-notes**：应修一条（同批 O(n²) 性能，修复面小、不阻塞语义），建议四条；无必须修。

清理：删除 `review/` 下 tmp1、probe1、probe2、e2e1–e2e6、perf1–perf8、rt/（18 个套件数据目录）、mt/（9 个变异运行目录）、mut/（变异副本树）、ri.bak、rid.bak、run_suites.sh、run_muts.sh、mutate_drive.py（废案驱动）及一次性输出；保留 `review/probe_unit.py`、`probe_e2e.py`、`probe_perf.py`、`mutate_apply.py`（含全部 6 个变异定义，可复打到整改后代码）、`NOTES.md`、`suites.log`、`mutations.log`。复审副本 `D:/rf-irl-rev1k` 全程只读未动（由主控处置）。D 盘余量：清理后 49 GiB 可用（远高于 5.5 GiB 停线；会话期间另有并行任务占用）。

## Delta 复核（`79518a0..0cf085c`）

DELTA VERDICT: PASS

- 受审：`f9aa9e7`（同批分类增量索引，D1-70）→ `0cf085c`（D1-69 类型/载体冲突优先于年份 + 弱相似四轴用例）。diff 仅 3 文件（`review_identity.py` +23/−7、`review_imports.py` +50/−16、`test_irl_entry_unification.py` +215）；`custom_backend/` 零改动；三个文件字节级全 LF（CRLF=0、bare CR=0）。副本 `D:/rf-irl-rev1k` @`0cf085c` 全程只读。

### 1. 性能（已实测，本复审者 probe_perf.py，n incoming over n library rows）
| n | 本轮 | 上一轮（改动前） |
|---|---|---|
| 1000 | **0.4s** | 11.7s |
| 2000 | **1.1s** | 56.7s |
| 5000 | **5.2s** | —（外推 ≈ 6 分钟） |
| 10000 | **16.5s** | —（外推 ≈ 数十分钟） |

与作者自报 0.4/1.1/4.9 吻合；2× 批量 ≈ 2.7–3.2× 耗时，近线性。带 DOI 先验路径仍 0.2s 量级无退化；Zotero/ERIC 入口经同一 `prepare` 缝隙（本次套件里 zotero/eric 子用例全绿）。同批内存持有已解析 Article 索引（万条规模实测可行）。

### 2. D1-69 边界（已实测，单元探针 21 组在 `0cf085c` 复跑）
- **全部 21 组 PASS，且上一轮 N-2 那一格按裁定翻转**：「预印本 RPRT/2019/bioRxiv vs JOUR/2020/期刊」同题同作者 → 现为 `identity_conflict`（fields=[item_type, journal, year]），与带 DOI 路径同结论（`test_d69_year_diff_type_conflict_with_equal_doi_awaits` 钉）；「年份差 1、同题同作者同型同刊」仍 `broad_candidate` 弱相似。
- **无过度拦截**：仅年份不同、仅作者不同、仅共享 (issn)、单方 DOI 四轴均保持 broad_candidate（新用例 `test_e6_axis_*` 四条 + `test_d69_preprint_vs_published_awaits_on_every_entry` 五入口待核，46P+43sub 亲跑绿）；作者检查仍先于类型检查（作者不同 → 弱），符合裁定「题名与作者强匹配且类型/载体冲突」才待核。

### 3. 矩阵不回归 + 用例判别力（已实测）
- `test_irl_entry_unification`（22 用例，含 E1–E11 五入口参数化、D1-69、四轴、解析计数）+ `test_irl_identity_occurrences` 24P：**46 passed, 43 subtests**。
- 复跑我的 V2（年份兼容恒真）→ **红**（entry_unification 3 failed）；V6（单方 DOI 拦待核）→ **红**（2 failed）——上一轮 N-6 缺口已闭合，`mutations-delta.log` 留档。
- 自造端到端 7 场景（P1–P7，含 E9、年份差 1、E5 换文件、E7 传递、E8 确认不覆写）在 delta 上与上一轮结果逐格相同，无回归。

### 4. 新引入问题检查（读码 + 实测）
- **增量索引等价性**：分类函数的决定性类（identity_conflict/confirmed_duplicate）只来自「同身份 DOI」（DOI 索引命中）或「同规范化题名」（题名索引命中）；broad_candidate 的模糊层不改变处置，跳过不影响可观察结果。`batch_hits` 按 seq 排序保持批内原始写入顺序（E11 顺序无关）；同记录双路命中按 setdefault+seq 去重；无题名无 DOI 的行不索引（本就不可能产生决定性类）。E11/E7/E8 端到端复测无回归。
- **规范化键**：题名键 `_norm_title`（NFKC+casefold+标点折叠）、DOI 键 `_identity_doi`（样式 DOI 视同缺）与库内索引同构；确认不同报告门（E8）在新块之前短路，不受影响。
- **V7 说明（如实）**：共享驱动 `mutate_apply.py` 里被外部追加的 v7 变异引用了不存在的 `_batch_raw`（NameError），我复跑的 49/24 failed 无判别意义，不予采信。有效判别器是新用例 `test_per_row_json_parse_count_does_not_grow_with_batch`（monkeypatch json.loads 计数，断言每行解析次数不随批量增长）——退回全量重解析会使 `large <= small*3.5` 变红，作者 V7 变红的声称经该测试机制核实成立。
- **未验证**：>10000 条批量；并发导入；空闲机以外环境的绝对耗时；browser/UI；作者自报的 254.4s 基线数字未复现（改动前代码已不在副本上，引用我上一轮实测 56.7s@2000 作对照）。

清理：删除 `review/` 下 du1、dp1000–dp10000、de2e、dmt、dst1、mut（delta 变异副本）、run_muts.sh；保留 probe_unit.py、probe_e2e.py、probe_perf.py、mutate_apply.py、NOTES.md、suites.log、mutations.log、mutations-delta.log。D 盘余量清理后约 49 GiB。
