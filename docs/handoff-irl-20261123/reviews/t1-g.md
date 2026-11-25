# T1-G 字段来源与更正 · 独立复审报告（g-flash）

PASS-with-notes

复审对象：`feature/irl-1g-field-provenance` HEAD `9b857a3`（合并提交，含作者 `0a21313`→`f824cf3`→`12e4fae`→`435003f`→`6dc2f39` 与主线 `fc855ac`）。复审副本 `E:/rf-irl-wt/rev-t1g`（detached），全程未动作者工作树；变异在 `E:/rf-irl-tmp/rev-t1g/mut/` 的代码副本上做，做完还原，复审结束 `git status --porcelain` 为空（产品工作树与副本树都干净）。

## 1. 结论

**PASS-with-notes：无「须修」。** 我用自己的夹具、自己算的期望独立复现了 §4.4 算例与判定表全部十行（加情形 A、暂存行、锁行的从严扩展），全部与裁定一致；保险丝次序、首次响应 = 同键重放 = `GET …/operations/{id}` = 库列四处一致；回执 `field_changes` 四类全列、与 B4b-2 的独立期望逐条对上（仅 label 文案一处已声明差异）；性能在验收线内。以下三条 **建议**（都不是「字段被错误重算/清空、人工修订丢失、与裁定不符、性能不达标」级别的缺陷）与若干通过项。

### 建议（Should）

- **S-1｜恢复的「keep_* 不得计入 fields_restored」没有钉子（变异 M6 全绿）**。把 `_plan_restore_fields` 的判定从 `action == recompute` 放宽到 `recompute + keep_manual`（keep_manual 行的当前值==after 恒真，会被计成可恢复），作者的 `test_t10_restore` 与我的恢复用例都不变红。值不会被真的回写（`_apply_restore_fields` 只执行 `action=="restore"` 的行），所以只是**计数口径**可能被将来的改动悄悄带偏。最小修法：在 T10c（或我的 rev-r1）里给撤回计划含 `keep_manual` 行的操作断言恢复预览/回执的 `fields_restored` 精确值。变异复现：`E:/rf-irl-tmp/rev-t1g/mutate_rev.py`（驱动保留）M6。
- **S-2｜语句计数守卫的判别范围要在文档里写死**。守卫（200/600 语句数比 < 4）只逮**语句条数的超线性**增长：把投影改回「每报告一次全表扫描 + 逐行两次解析查询」（老 `occurrence_records` 的忠实复刻，M10）→ `test_t2b` 红（实测）；但「每个报告重建一次投影」（每报告 +5 条常量语句，仍是线性）守卫**不红**（我实测过这个弱变异，比值 2.86→≈2.87）。后者是真实的性能回退（行读取量仍是二次方），守卫按设计逮不到——交接文档应写明「守卫只防语句数超线性，行扫描量靠探针盯」。
- **S-3｜预览 details 的存储上限是 `MAX_SCOPE`（1000 行），字段行与 occurrence 行共享这个预算**（`review_corrections_api.py` preview：`stored = rows[:corrections.MAX_SCOPE]`）。单命令范围本身可到 1000 个 occurrence，字段行排在其后；极端命令（~1000 occurrence + 大量字段行）会把字段行挤出可分页范围——有 `details_truncated=true` 标记，但 §4.5 要求「`details` 必须经既有分页完整可达」。这是既有 N-P1 决策被新的字段行消费面放大的边角，代码读证、未实测构造（T11 用的是 240 行）。建议后续把字段行与 occurrence 行分开预算，或把存储上限改为「行数无上限、只截响应内联」。

### 观察（给主控，不属 T1-G 缺陷）

- **身份候选待决（`awaiting_identity_review`）的重复来源不影响「报告是否仍是最后来源」判定**：复审夹具早期版本实测到，三来源同 DOI、后两个停在身份待核（未确认元数据）时，撤回唯一已解析来源 → 报告按 `retain_active` 缺省走**归档**（`_remaining_reports` 解析不到待决记录的记录→报告映射）。这是 B2 既有报告层语义（D1-82 §4.2 明令复用同一判定），字段层因此不做处理也是符合裁定的；但「有未确认重复在场时撤已解析来源会归档报告」值得主控在报告层复核一次是否合意。
- 刷新失败（`_write_rows` 注入 `sqlite3.OperationalError`）实测：导入失败、事务回滚（来源行 0 落库）、响应是 FastAPI 裸 500（无 `detail.code` 结构化信封）。D1-82 §4.3 规定不吞异常、与触发写入同生共死——行为符合裁定；「无结构化错误码」如实记录（导入接口对 `sqlite3.DatabaseError` 的既有 `_storage_error` 包裹没有盖到这一段，原因未深究）。
- `Projection._canonical_of` 对**循环指向**返回 `None`（不可解析），与 `store.canonical` 的「抛错→调用方按不可解析」口径等价但路径不同；T22 钉了重复指向链/已归档/暂存 target 链，未显式钉循环。

## 2. 我自己造的夹具与独立验证（全部通过）

探针 `E:/rf-irl-tmp/rev-t1g/probe_indep/probe_indep.py`（12 用例，29.95 s 全绿；数据与作者用例不同，期望全部按 D1-82 手算）：

| 用例 | 覆盖 | 结果 |
|---|---|---|
| rev-w1 | **§4.4 算例独立复现**（我的数据：撤 A → journal 置空、abstract 取 B、url 保留、year `keep_manual`；计数 2/1/0；details 字段行恰 3 个；提交后库值逐列核对；**首次响应 = 同键重放 = `GET operations/{id}` = 库里 `review_required` 列** 逐字相等；幸存来源行 `value_hash`、识别数减 1） | 通过 |
| rev-w2 | 行 9 产品路径：人工改 year → 再导入同 DOI（导入收口刷新在 providers 为空时**不写行**）→ 撤 A → year 仍 `keep_manual` | 通过 |
| rev-e1 | 行 4：幸存值 `" J   Alpha  "` vs `"J   Alpha"` 经 `norm` 去重后 D 恰一值 → `recompute` | 通过 |
| rev-e2 | 行 5：幸存两真值矛盾 → `needs_review`、值不变、`review_required`、待核行按 S 的每个来源记录各一行且 `flagged_by` = 操作号、capabilities 逐条列出 | 通过 |
| rev-e3 | 行 6：值只匹配早已撤回的来源行 → 不列、不变（其余字段照常重算，计数 3/0/0/0） | 通过 |
| rev-e4a | 行 7：哈希相等的来源行 `source_id` ∈ 被撤来源 → 按幸存值重算（顺带证实非提供者来源行的 `source_id` 记的是提供者的来源） | 通过 |
| rev-e4b | 行 8：同状态但哈希相等行不属被撤来源 → 不列、不变 | 通过 |
| rev-e5 | 行 10：无来源行 → 待核、值不变、capabilities 列出且 `flagged_by_operation_id` 正确；**经接口再导入相同值 → 待核清除、`rechecked_at` 非空** | 通过 |
| rev-e6/e6b | 行 1：S 的行 `locked=1` → `keep_manual`；**只有被撤行的行被锁（作者从严扩展）→ 同样 `keep_manual`**（按字面这里会是重算，扩展判定我独立复算后认可：锁定即不重算） | 通过 |
| rev-e7 | 情形 A：最后一行来源被撤、显式保留 → 8 个非空字段全部 `keep_no_source`、不写待核、值不变 | 通过 |
| rev-e8 | 被撤来源停在暂存/待核：报告字段不受影响、计数 0 | 通过 |
| rev-f1 | **保险丝先于版本比对**：预览后 SQL 改掉计划内字段（版本同时失效）→ 409 `field_changed_since_preview`（不是 `stale_preview`）、params 带 report_id/field、库无任何计划落库、occurrence 未置撤回 | 通过 |
| rev-r1/r2 | 恢复：只回写 `recompute`（fields_restored=1）、`needs_review` 只清标记不计入、撤回后被改字段列 `requires_review`/`field_changed_since_withdraw` 不恢复、预览与回执冲突数一致 | 通过 |
| rev-x1 | 刷新失败不吞异常、事务回滚（见「观察」） | 通过 |

需要 SQL 构造的状态（契约无接口，均已在用例注释注明）：幸存来源互相矛盾的值（同 DOI 冲突值会走身份候选，进不了字段层）、`article_json` 变异（造 P(v)=∅ 哈希相等）、`locked` 位、删字段来源行（模拟旧库）。

## 3. 与 B4b-2 §5 D-2 独立期望的对照（逐条）

| D-2 期望 | 我的复测（rev-w1/rev-e2/rev-e5） | 结论 |
|---|---|---|
| `counts` 四键：0/1/0/0（journal 人工修订场景） | 作者整改 R1 的 B4b2 夹具实测一致；我的算例同构（计数 2/1/0/0 同口径成立） | 一致 |
| `details` 恰一行 `object_kind=field`、`object_id=<report_id>/journal`、`effect=keep_manual` | 一致（我的算例是 3 行字段 + occurrence 行混排，`object_id` 形状相同） | 一致 |
| `label` 形如 `<旧值> → <新值>` | keep_manual 行的 label 是「当前值 → 当前值」（`1988 → 1988`）；recompute 行是「旧 → 新」 | **唯一差异**：label 文案。作者已在报告 §8/整改 R1 声明并给理由（保留类不改值）；属性名与 `action` 完全一致，我判定可接受（建议交接文档写明 label 对 keep_* 是「现值 → 现值」） |
| 提交后人工值不被覆盖 | 一致 | 一致 |
| 回执 `fields == {0,1,0,0}` | 一致 | 一致 |
| 回执 `field_changes` 含 keep_manual 行 | 一致（四类全列，T3b/T3c 钉子 + 我复放 A-R2M1 变异红证明钉子有效） | 一致 |
| `review_required` 不因 keep_manual 为 true | 一致（库列与回执都是 0/false） | 一致 |
| 未知字段：待核/值不变/capabilities 列出/`flagged_by_operation_id` 正确/再导入同值清除 | 一致（rev-e5） | 一致 |
| 仅无有效来源的字段重算（置空或取幸存唯一值） | 一致（rev-w1 journal/abstract、rev-e3） | 一致 |

## 4. 改动面与静态项

- 禁改零 diff：`coscreen/db.py`、`custom_frontend/`、`custom_backend/main.py`（`git diff 201558d..9b857a3 --stat` 为空）✅；工作树 clean ✅。
- 行尾：9 个改动文件 `git ls-files --eol` 全 `i/lf w/lf` ✅。
- 静态闸门：`test_scan_dynamic_sql.py` + `test_irl_no_mojibake.py` **30 passed** ✅（SQL 全为字面量常量）。
- 回归抽查：`test_irl_corrections_commands.py` **14 passed**（与基线一致）✅。其余 10 个回归文件未逐个重跑（见 §7），依赖作者日志 + 主控在 `6dc2f39`/`816df48` 的重跑。

## 5. 测试与性能实测

| 项 | 结果 |
|---|---|
| `test_irl_field_provenance.py`（作者 26 用例） | **26 passed**（50.6 s） |
| `test_irl_field_provenance_team.py`（`REVIEWFLOW_MODE=server`） | **3 passed**（3.25 s；权限 403/409、成员库字段不动沿用既有机制） |
| 我的独立探针 12 用例 | **12 passed** |
| 导入性能（主控探针原样重跑，`9b857a3`） | **N=2000：1.86 s**（主控 `435003f`：1.56 s；基线 1.34–2.00 s）——远在「≤+25%」验收线内 |
| 撤回 500 条预览+提交探针 | **未重跑**（时间限制；主控在 `435003f` 实测 0.68 s vs 基线 2.95 s，`6dc2f39` 未改投影路径） |

## 6. 变异（作者 22 个抽样复放 2 + 自己 10 个；9 红 1 绿 2 个口径结论）

驱动 `E:/rf-irl-tmp/rev-t1g/mutate_rev.py`（产品副本注入、每轮还原、源树零触碰）；结果 `mutation-results-rev.json`。

| # | 变异 | 侦察用例 | 结果 |
|---|---|---|---|
| M1 | `_survivor_choice` 去掉 norm 去重 | 我的 rev-e1 | **红** |
| M2 | 情形 A 分支关掉（retain_active 也走十行表） | 我的 rev-e7 | **红** |
| M3 | 刷新在 providers 为空时也写行 | 我的 rev-w2（行 9 产品路径） | **红** |
| M4 | 行 9/10 判定对调 | 我的 rev-w2 + rev-e5 | **红（双双）** |
| M5 | 提交保险丝跳过 | 我的 rev-f1 | **红** |
| M6 | 恢复把 keep_manual 计入可恢复 | 作者 test_t10 | **绿 → 建议 S-1** |
| M7 | capabilities 不列待核 | 我的 rev-e5/rev-e2 | **红（双双）** |
| M8 | 清理不删字段来源行 | 作者 test_t16 | **红** |
| M9 | `norm` 去掉占位串处理 | 作者 test_t1 | **红** |
| M10 | 投影退回「每报告全表扫描 + 逐行解析」（老二次方忠实复刻） | 作者 test_t2b | **红**（弱变体「每报告重建投影」守卫不红 → 建议 S-2） |
| A-R2M1（作者整改 R2-M1 复放） | `_field_receipt` 方向错误（`.get(action)`） | 作者 test_t3b | **红** |
| A-M4（作者首轮 M4 复放） | 提交不执行 recompute | 作者 test_t3 | **红** |

作者其余 20 个变异（首轮 12 + 整改 R1 6 + R2 3）未逐个复放（90 分钟上限）；其中 R2-M2/M3（Projection 链式解析）由 T22 的逐位比对用例覆盖、R1-M1 与我的 M10 同族已红、R1-M2 与 A-R2M1 同族已红。**全绿缺口只有 M6 一处**（S-1），如实列出。

## 7. 未验证范围

1. 撤回 500 条 / 5000 occurrence 的耗时探针未在 `9b857a3` 重跑（`fc855ac`/`9b857a3` 两次合并没有触碰投影路径，主控 `435003f` 实测仍适用，但严格说是推断）。
2. 作者 22 个变异中 20 个未逐个复放（抽样 2 个 + 同族覆盖，见 §6）。
3. 回归清单另外 10 个文件未逐个重跑（`test_irl_identity_occurrences`、`test_irl_remediation_round/team`、`test_irl_corrections_team`、`test_import_review_actions`、`test_irl_import_entries`、`test_2_1_5_import_ai_assist`、`test_irl_prisma_reconcile`、`test_irl_study_links`、`test_irl_merge_scenarios`）。
4. S-3（details 1000 行预算）是代码读证，未构造 >1000 行的真实命令实测。
5. OpenAPI 增量为零（作者声称）未用工具复跑；从改动面看没有新路由/新请求体，可信但未独立验证。
6. 团队模式只跑了作者 3 个用例（绿）；跨成员多来源字段层与「成员库字段不被改动」之外的场景未自造夹具。
7. `Projection` 循环指向（canonical 环）无显式用例（代码读证判定语义等价）。
8. GitNexus `impact`/`detect-changes` 未重跑（作者已记录索引陈旧、`detect-changes` 列不出本段符号，复审无从改善，不重复）。

## 8. 交接文档订正意见

1. **接口形状**：`POST …/review-corrections/commit` 的回执新增 `fields`（四桶）、`field_changes`（≤200 条，超出 `field_changes_truncated`）、`review_required`；预览响应的 `counts` 追加四个 `fields_*` 键、`effects`/`details` 里字段行 `object_kind="field"`、`object_id="<report_id>/<field>"`；恢复的 `effect` 取值有**四个**（`restore`/`requires_review`/`keep`/`clear_flag`，后两个是整改 R2 补录）。交接文档（07 模板）按此写，别按 D1-82 原文只写两个。
2. **迁移 19**：`workflow_field_provenance` 惰性补三列（`needs_review`/`rechecked_at`/`flagged_by`），备份后缀 `.pre-irl19-fieldprov.bak`；另有两列**不在**迁移里：`review_correction_previews.field_changes_json`（惰性补，提交保险丝的数据源）、`field_changes_json` 之外的 `field_counts_json` 已废弃不写。交接文档若只写迁移 19 会漏掉预览表补列。
3. **无人工编辑字段接口**：确认契约没有 `PATCH …/articles/{key}`（作者全量复核 34 个 PUT/PATCH 路由，我抽看一致）——测试与人工修订场景只能 SQL 造，这不是缺陷，写进交接说明免得前端/后续任务再找。
4. **待核清除方式**：只有「后续导入/收口刷新 providers 非空」一条路径（rev-e5 实测含 `rechecked_at` 写实）；本期没有人工确认字段命令。前端如需「确认」按钮，等后续任务，不要对着 `rechecked_at` 发明语义。
5. **keep_* 行的 label**：交接文档写明 `keep_manual`/`keep_no_source` 行 label 为「现值 → 现值」（与 B4b-2 D-2 的示意不同，见 §3）。

## 9. 主控已做、未重复

性能探针在 `435003f` 的成对实测、`6dc2f39` 的 `_field_receipt` 直接调用与 19 套件重跑、`816df48` 合并验证、B4a 复审探针——均未重复。

## 10. 清理

已删除 `E:/rf-irl-tmp/rev-t1g/` 下我建的全部运行目录（`x1`–`x6`、`y1`–`y4`、`dbg`、`p2000`、`tm1`、`reg1`、`reg2`、`mut`、`mut-run`、`probe`、`r1`、`__pycache__` 与一次性日志/补丁脚本，均显式路径）。保留：`probe_indep/`（我的独立探针）、`mutate_rev.py` + `mutation-results-rev.json`（变异驱动与结果，复放用）。复审副本 `E:/rf-irl-wt/rev-t1g` 未留任何改动（`git status --porcelain` 空）。磁盘：C 25 GiB / D 62 GiB / E 18 GiB 可用（全程 > 5.5 GiB）。

---

# 收尾差额复审（提交 `70627a4`，g-flash，25 分钟口径）

PASS

对象：`70627a4`（= `9b857a3` + 3 文件 +239/−12）。副本 `E:/rf-irl-wt/rev-t1g` 已在 `70627a4`、`git status --porcelain` 空；只跑了测试与变异，产品代码零触碰。

## 逐条复核

1. **S-1 恢复计数钉子 —— 成立**。新用例 `test_t23_restore_excludes_keep_rows_from_restored_count`（撤回计划含 `keep_manual`：恢复预览与回执 `fields_restored == 2`、`fields_restore_conflicts == 0` 精确断言，且人工修订值未被回写覆盖）与 `test_t23b_…keep_no_source…`（情形 A 的 8 条 keep_no_source 行，预览与回执都是 0）。两个方向的变异都变红：
   - 放宽到 `recompute + keep_manual`（我的 M6）→ **T23 红**（实测 `1 failed`）；
   - 放宽到全部 action（`if True:`）→ **T23b 红**（实测 `1 failed`）。
2. **S-3 预览 details 预算 —— 成立**。实现把行按 `object_kind == 'field'` 分成两个桶：非字段行仍截 `MAX_SCOPE`（1000），字段行单独 `FIELD_DETAILS_LIMIT = 1000 × 8 = 8000`。**上限与理由核对无误**：一个字段行 = 报告 × 字段，报告数被单命令范围（≤1000 occurrence）夹住、字段恒 8 个 → 全部可列字段行 ≤ 8000，取 8000 即「不截断」，同时把单次预览存储钉在 ~8000 行 × 约 200 B ≈ 1.6 MB；常量注释里已写明「字段集合扩张必须跟着涨」。`details_total`/`details_truncated` 改按真实总数计算，语义正确；存储顺序（非字段在前、字段行在后）与旧实现一致，游标仍是 `{p,v,n}` 按 seq 偏移，混合行下 T11b 翻页实测无重复无遗漏。**T11b 真的在考「分开预算」**：500 报告 × 2 来源行 = 1000 occurrence + 500 报告 keep 行（1000 非字段行）+ 4000 字段行（`fields_needs_review == 4000`、`details_total == 5000`、`details_truncated == false`），翻页取全 500 + 4000；把实现改回共享预算（`(non_field + field_rows)[:MAX_SCOPE]`）→ **T11b 红**（实测 `1 failed`，字段行被挤出后 `seen_field` 不再等于期望集合）。
3. **循环指向等价 —— 成立**。T22 扩展三段断言：记录级循环（`resolve` → None vs `store.record_target` 抛 ValueError/KeyError）、articles 级循环（`_canonical_of` → None vs `store.canonical` 抛 ValueError）、指向循环的暂存行两侧同为不可解析。等价口径由此钉住（此前我的「观察」已闭环）。
4. **回归**：`test_irl_field_provenance.py` 在 `70627a4` **29 passed**（48.7 s，含新 T23/T23b/T11b/T22 扩展），与主控在 `70627a4` 的重跑一致。
5. **存储/并发风险评估**：预算是**库行**不是内存；单次预览上界 1.6 MB、TTL 15 分钟随既有过期清理；并发多次预览按次数线性叠加、有上界（8000 行硬顶），无新的无界风险。残留一点：非字段行预算仍是 1000——报告级工作依赖行（study_link/effect 等）在理论上可超（每报告可有多条），这是既有 N-P1 预算的原样保留，不是本提交引入，未构造成用例，仅记录。

## 变异（3 个，全部变红）

| # | 变异 | 侦察用例 | 结果 |
|---|---|---|---|
| W-S1a | 恢复判定放宽到 `recompute + keep_manual`（原 M6） | test_t23 | **红** |
| W-S1b | 恢复判定放宽到全部 action | test_t23b | **红** |
| W-S3 | 字段行预算改回共享 `MAX_SCOPE` | test_t11b | **红** |

变异驱动与结果保留在 `E:/rf-irl-tmp/rev-t1g/`（`mutate_rev.py`、`mutation-results-rev.json`）；本轮建的运行目录与变异副本已删（`rev-t1g2`、`mut`、`mut-run`、`probe`、`add_specs.py`，显式路径）。磁盘 E 16 GiB 可用（全程 > 5.5 GiB）。

未验证：本轮未重跑其它回归套件（依赖主控已跑的 6 套件结果）；「非字段行 1000 预算可被工作依赖行挤超」只做了代码读证。
