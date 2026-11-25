VERDICT: PASS-with-notes
# B4a 整改差额复审（R1 `32a6025` + R2 `1497520` + R2 补充 `fc855ac`）

复审者：g-flash（独立实测）。对象：`feature/irl-1-import-corrections` @ `fc855ac`（副本 `E:/rf-irl-wt/rev-b4a2`，`git status --porcelain` 空）。基线：作者 55 例在复审副本 **55 passed**（2:48）。


## 0. 结论

- **须修 1 条**（§1.1：三列「length+前 512」残余盲区——深部同长改写不可检出，且请求路径可达）。
- **建议 5 条**（§2）。
- 首轮复审 8 条（应修 3 + 缺口 5 + 建议 2）**全部修到位**（§3 逐条销项）；D1-83 口径与算术自检独立复算成立（§4）；摘要内容敏感、行序稳定、旧布局回退成立（§5）；预览形状与隐私合规（§6–7）。

## 1. 须修

### 1.1 三列「`length()` + 前 512 字符」存在可复现的残余盲区（须修）

- **复现**：构造 `coding_dimensions.options_json`（约 40 项、>512 字节）→ 直接改写第 513 字节之后的 5 个字符、**总长度不变** → `_digest_table(...)` 摘要**不变**（复审探针 `DigestProbe::test_length512_blind_spot_on_coding_dimensions`，`LENGTH512: deep same-length edit detected=False`）；改长度则可检出。
- **可达性**：`DimensionIn.options` 是 `list[str]`、最多 100 项但**元素无长度上限**（`custom_backend/main.py:1112`，与作者的上限表一致）；「重命名第 N 个选项、保持总长」是正常编辑动作，走真实 HTTP 即可产生这种改写。`review_rob.domains_json`（自由 dict）、`title_duplicate_reviews.members_json`（成员数无上限）同理。
- **为什么是须修**：C06/D-1 的规则是「预览依赖的存储发生**任何**写入后 `context_version` 必须变」。该盲区把这条绝对规则在这三列上破了——同长深部改写后旧预览仍可提交。作者已如实登记为取舍，但「前 512 字节覆盖键名与结构前缀，足够检出真实编辑」的论证被本探针证伪：深部同长改写真实存在且不可检出。
- **建议修法（成本低）**：三列改为 `length()` + `substr(col,1,512)` + `substr(col,-512)`（头部+尾部覆盖，中间盲区缩到极小），或对这三列恢复整列拼接——`coding_dimensions` 每库行数是个位到百位级，整列拼接的实际成本远小于 `analysis_runs` 那种 500 KB×100 的场景（`analysis_runs` 不拼内容有只增触发器背书，维持现状正确）。

## 2. 建议

1. **归档 resolution 与 `import_error` 处置组合时被静默丢弃**：撤 B 行 + `import_error_outside_scope` + `archive_with_history`（同报告另一来源行仍活动）→ `can_commit=True`、commit 200，但 `counts.reports_archived=0`、`review_correction_report_archive` 零行——用户明确要求的归档没有发生也没有 warn/block（复审探针 `D183Probe::test_archive_via_import_error_leaving_sibling_active`，`COUNTEREXAMPLE` 输出）。数字本身保持一致（归档未发生 → 格不变 → 无 D1-72 违反），但「预览受理了 resolution、提交悄悄不做」会误导用户；建议预览给 warn（或 can_commit=false）。
2. **`_preview_cells`（未注入求值器时的回退）仍保留 `except Exception: return None`**（`review_corrections.py:3266` 一带）：HTTP 路径已注入 `preview_cell_values` 不受影响，但既有直调方走回退时编程错误仍被吞。与第 III 部分「禁止 `except Exception`」的精神不一致，建议一并收窄。
3. **highlights 无 `_DIGEST_FALLBACK` 条目**：旧布局（若出现缺列）下该表片段=`highlights:unavailable`（实测），库级摘要仍是合法 hex（逐表 fail-closed 设计性质成立）。实测 `highlights.color` 在基础 schema（`coscreen/db.py:135`，NOT NULL DEFAULT），无真实旧布局 → 纯理论；登记即可。
4. **摘要的 NULL 与空串不区分**（`COALESCE(col,'')`，实测相等）：现无写路径写 NULL，登记即可。
5. **摘要控制字符碰撞**：`char(30)/(31)` 分隔 + 子查询按键排序 + COUNT 前缀使构造碰撞需要「内容含控制字符且行数相同」；实测一组含 `\x1e/\x1f` 的重分布构造未碰撞（COUNT 分量区分）。理论残余，登记即可。

## 3. 首轮复审逐条销项（8/8 全部修到位）

| 首轮条目 | 整改落点 | 复审证据 |
|---|---|---|
| 应修 1.1 暂存行不得冻结 current | `_reconcilable` 加 `pending.staged_records` 门 | 探针：HTTP 导入后冻结 409 ✓；作者钉 `test_staged_rows_force_incomplete_and_block_freeze` |
| 应修 2（报告映射失实） | 补团队权限 3 用例（R1 报告 §整改 R1） | 用例在文件内（`TeamPermissionTests` 等）；作者三变异复核输出在案 |
| 缺口 q1 | `test_unknown_required_cell_is_incomplete_not_requires_review` | 在文件（1174 行）；作者复放 q1 红（1F/32P） |
| 缺口 q3·n6 | `test_uncertain_required_cell_blocks_freeze` | 在文件（1191 行）；作者复放 q3 红 |
| 缺口 n2 | 归档后各当前格（cells+fields 两侧）断言入 `FlowArithmeticTests` | 归档用例断言逐分量 |
| 缺口 n4 | 记录端点读门先于 404 判定 + `SnapshotProbeParityTests` | 在文件（2293 行） |
| 缺口 q5 | `test_value_only_change_leaves_current` | 在文件（1285 行）；作者复放 q5 红 |
| 建议（读门先于 404；报告映射） | 同上两条 | R1 报告偏离 3 声明用「门序消除 + 快照随机 id」覆盖探测风险，并补了 parity 钉子 ✓ |
| （复核）q1/q3/q5 变异 | 主控三变异在整改后必须红 | 作者复放全红（各 1F/32P）——本轮未重跑，变异集见 §8 |

## 4. D1-83 撤回后流程图口径（独立复算，复审点 2）

独立 6 行夹具（DB A：R1/R2/R3；DB B：R1/R3 同 DOI 同题跨库重复；Other：R5；筛选分布 R1 纳入、R2 初筛排除、R3 纳入、R5 拟获取后全文排除、R5 未获取 1）：

- **基准**：`flow_arithmetic 6 = 2 + 0 + 4`（left=right=6）✓；识别 db 5 / other 1、去重 2、初筛 3+1、拟获取 2+1、未获取 1、评估 2、纳入 2、研究 1 ✓（与验收基准的十个数一致）。
- **撤 R1 的 B 行（`import_error_outside_scope`+`retain_active`）**：识别 db 5→**4**（合计 6→**5**）、去重 2→**1**、初筛/拟获取/评估/纳入逐项不变 ✓——**验收矩阵第 50 行「5 识别、1 去重」独立复现**；信息格 +1 且 `subtracted_from_identified=false` ✓；`flow_arithmetic 5 = 1 + 0 + 4` ✓。
- **预览 `metric_changes` 与提交后真实变化集合相等（双向）**：宣布集合 == 值变化集合，且每条 before/after 与实测一致 ✓。
- **旧 `fields` 同口径**：`identified_rows_db` 求和撤后=4、`duplicates_removed`=1，与格一致 ✓。
- **自检判定条件评估（§1.2 反例猎捕）**：
  - `active_reports` 取**目录侧**未归档非重复键数（独立于 flow 行），自检有真实判别力——不是恒真式（代码 `summary` 调用点注释与实现一致）。
  - 前提门（来路完整、来源类型全确认、六格有数且确定）恰当地把不可判状态引到 `not_checkable`（info，不改变冻结行为）；`duplicates_removed.other_sources` 在 R2 起可派生（同前提门），自检可达。
  - **「活动报告数」定义（识别行覆盖的非重复键、排除归档）vs 任务书字面（已筛+未筛）**：在合法状态两者等价——识别行覆盖键的集合就是「有来源行的报告」集合；已筛+未筛的口径会把「行全部撤光但报告保留活动」（retained_last）的键错算成 0。作者的替换定义与规则表自洽，等价性在基准与撤回两种夹具上均实测成立。
  - **反例猎捕结果（未发现误报/漏报）**：①同报告多 occurrence 同键混撤——`_live_record_ids` 按 occurrence 聚合、`_flow_rows` 按记录判 retained_last，实测路径闭合；②归档报告×`import_error` 撤单行留兄弟行——实测该 resolution 被静默丢弃（§2.1），未产生「归档 + 行仍计」的非法状态，自检保持 ok；③未知处置保守处理（留识别、不进去向）与规则表一致；④legacy 直插行（无 occurrence）按活动处理 ✓。
  - `restore` 逆运算、团队模式同口径：作者 `FlowArithmeticTests` 8 例覆盖（`test_team_preview...` 等），55 例基线全绿。

## 5. 上下文版本摘要（复审点 3）

- **逐存储内容敏感**：作者通用用例遍历 22 张表（含新增 `coding_dimensions`）「插入→原地改（时间列保持原值）→删除」三步版本必变；`analysis_runs` 只测插入（库层不可变触发器，非摘要盲区）✓（55 例基线含 `DigestContentSensitivityTests`）。
- **B4b2 四探针**：本轮以等效方式复核——同秒翻转 409（作者用例 3）、批注 PATCH 两次跨秒版本变（用例 4）、效应/DTA/样本范围原地改写（用例 5）、无写入两次相等（用例 2）均在基线内；`rev_probe_exploit` 的「旧预览被接受」路径已被 409 钉死。
- **分隔符**：`char(30)` 字段 / `char(31)` 行分隔（不可打印控制符）+ 子查询按键排序 + 片段自带 COUNT。逗号歧义数据（`'a,b'+'c'` vs `'a'+'b,c'`）实测摘要不同 ✓。控制字符碰撞构造（含 `\x1e/\x1f` 的重分布）实测未碰撞（COUNT 分量参与）——理论残余见 §2.5。
- **NULL vs 空串**：不区分（实测相等）——§2.4。
- **行序/VACUUM 稳定**：删后倒序重插 + `VACUUM` 摘要不变（实测）✓。
- **旧布局回退**：`_DIGEST_FALLBACK` 逐表回退、仍失败仅该表 `unavailable`（实测 `highlights:unavailable`，库级摘要仍为合法 hex）；`review_reports` 回退升级为内容敏感（键+study）超出任务书要求 ✓；highlights 无回退条目为纯理论（基础 schema 含全部列）——§2.3。
- **耗时**：主控实测小任务 11.0→11.8 ms、作者 2 万决定+5 万批注 101.7 ms、R2 补充后 `analysis_runs` 大夹具 138→4.09 ms（500 KB 档）。团队任务（5 成员库）估计：摘要按库串行，成本 ≈ 5×(单库 12 ms) + 属主库 5 张更正表查询 ≈ **60–70 ms**，远低于 300 ms 预算；大库（2 万决定级）单库 102 ms 时 5 库 ≈ 0.5 s——仍可接受但接近预览延迟的可感知门槛，建议 B4b 如实测超标再考虑按库缓存。

## 6. 预览 `metric_changes` 形状与快照隐私（复审点 5 + 主控补充点）

- 存储故障 → 503（与读端点同码）；无权读团队数字 → 200 + `metric_changes: null` + issue `metric_changes_unavailable`（warn，`reason: forbidden`）；`[]` 仅确无变化（`_metric_changes_or_mark` None/[] 双形状实测——None 加 issue、[] 不加）；`except Exception` 已从 `preview_cell_values` 移除（403→None、其余原样抛）✓。
- 无权成员用存在/不存在的 `snapshot_id` → 同一状态码（`SnapshotProbeParityTests`）✓。
- **隐私（主控补充点）**：冻结后直读三张 `prisma_snapshot_*` 表全部列 + `GET ?snapshot_id=` 响应——**无** `Bearer `/JWT（`eyJ`）形态字符串、无盘符路径、无 `password/token` 字样（断言全过，探针 `PrivacyAndShapesProbe`）；`created_by='1'`（用户 id，治理所需最小记录）✓。**行为没有问题但没有用例钉住 → 建议**：补一条断言即可——`blob = json.dumps(frozen.json()) + json.dumps(三表 SELECT *); assert "eyJ" not in blob and not re.search(r"[A-Za-z]:[\\\\/]", blob)`。

## 7. R2 补充（`fc855ac`）专项（复审点 4）

- `analysis_runs` 改回 `COUNT(*) + MAX(created_at)`：依据成立（`analysis_runs_no_update/no_delete` 触发器 + 全仓无 UPDATE/DELETE，作者附 `test_analysis_runs_stays_append_only` 钉子）；耗时收益实测（138→4.09 ms）。**正确**。
- 三列「length+前 512」：**不够**——见 §1.1（须修）。上限表抽查属实（`DimensionIn.options` max 100 项无元素上限实测；`scope_json ≤ 20000 字节` 有界、保持整列拼接正确；decisions/highlights/locator 等有界列保持整列拼接正确）。

## 8. 变异表（作者 11 复放 + 复审 8 个；定向用例）

| 变异 | 内容 | 定向用例 | 结果 |
|---|---|---|---|
| m01 | `import_error` 行不离开识别数 | FlowArithmeticTests + P02 | **RED** 4F/7P |
| m02 | 去重基数仍含已撤回行 | 同上 | **RED** 1F/10P |
| m03 | retained_last 也进去向格 | 同上 | **RED** 2F/9P |
| m04 | 撤回时停在暂存的行进去向格 | 同上 | **GREEN 11P——缺口**：作者夹具从未撤过「撤回时停在暂存」的行（X1 撤回时 state=active），规则表第 5 行无钉（建议补例：造 staged 行 → 撤回 → 断言三去向格 +0、`records_withdrawn.total` +1） |
| m05 | `subtracted_from_identified` 写反（swap） | 同上 | **RED** 3F/8P |
| m06 | 自检恒返回 ok | 同上 | **RED** 1F/10P（测试 6 的 mismatch 钉） |
| m07 | 自检在来路不全时也判 | 同上 | **RED** 3F/8P（测试 7 的 not_checkable 钉） |
| m08 | digest 去掉 highlights 的 note 聚合 | DigestContentSensitivityTests | **RED** 2F/5P |
| m09 | `analysis_runs` 只测插入 | 未复放——作者附触发器存在断言 + 库层不可变实证（`analysis_runs_no_update/no_delete`），补充分变异红在案 | 采信 |
| m10 | `preview_cell_values` 把一切 HTTPException 吞成 None | PreviewCellValuesShapeTests + 探针形状用例 | GREEN——**等价变异判读**：作者 503 用例 mock 的是 `ptm.summary` 抛 `DatabaseError`（非 HTTPException，仍走原样抛出路径），403 用例行为不变；两层钉子（SnapshotStoreFaultTests + 本测试类）覆盖的都是本变异不触达的路径。非缺口 |
| m11 | R1 暂存冻结门去掉 | StagedRecordsDraftTests + 探针 | **RED** 2F（首轮应修 1.1 双层钉） |
| nA | `active_reports` 含已归档键 | FlowArithmeticTests | **RED** 2F/9P |
| nB | `_metric_changes_or_mark` None→[] 吞 | PreviewCellValuesShapeTests + 探针 | **RED** 3F/2P |
| nC | `_latest_snapshot_cells` 吞 DatabaseError | SnapshotStoreFaultTests + 探针 | **RED** 2F（首轮建议 5 双层钉） |
| nD | digest 去掉 decisions 的 `ORDER BY` | 探针行序/VACUUM 用例 | **RED** 1F/10P（行序稳定性有钉） |
| nE | other 来源去重基数含已撤回行 | FlowArithmeticTests | **GREEN 11P——夹具缺口**：作者全部夹具没有 other 来源的重复行，`duplicates_removed.other_sources` 的撤回规则从未被数字检验（建议：共同计数夹具给 R5 加一条同题同 DOI 的 other 来源行再撤回） |
| nF | retained_last 行同时离开识别数 | FlowArithmeticTests | **RED** 1F/10P |

合计 17 次运行（作者意图 11 项中 m09 采信、m10 等价判读，其余 9 项全部独立复放；m11/nD 修正节点后补跑）：**RED 14、GREEN 3（m04/nE 为真实测试缺口，m10 为等价变异）**。每次变异后按原字节还原并 `cmp` 校验（PTM/RC 均 PRISTINE）。

（全绿 = 缺口，逐个注明）

## 9. 回归复跑（复审点 8）

复审副本独立复跑：`test_irl_prisma_reconcile.py` **55 passed**（基线，2:48）；变异定向用例 17 次运行全部按预期（上表）。其余 30 个套件未在 90 分钟窗口内逐文件复跑——以作者两轮报告（R2 配对 32a6025 全绿、补充后 7 文件全绿）与主控（1497520 27 套件、fc855ac 13 套件全绿）为旁证，如实列为未验证范围 §11.4。

作者报 31 套件配对 `32a6025` 全绿、对账套件 55 例（本副本基线独立复现 55P ✓）；主控 1497520 上 27 套件全绿、fc855ac 上 13 套件全绿（`E:/rf-irl-tmp/coord/b4a-r2s/summary.txt`）为旁证。

## 10. 给交接文档的订正意见

1. D1-83 口径表照 R2-BRIEF §2.1 收录，补一句「活动报告数 = 识别行覆盖的非重复键数、排除已归档（目录侧派生）」与「信息格不参与减法，`subtracted_from_identified` 前端据此画线」。
2. `flow_arithmetic_mismatch`（block，params 带 left/right 与四分量）会阻断冻结；`flow_arithmetic_not_checkable`（info，params 带原因）不改变冻结行为——前端按严重度区别呈现。
3. `metric_changes` 三态：列表（确有变化）、`[]`（确无变化）、`null` + issue `metric_changes_unavailable`（reason=forbidden，仅无权读团队数字）——前端不得把 null 当 0。
4. 撤回命令的 `report_resolutions: archive_with_history` 与 `count_disposition: import_error_outside_scope` 组合当前被静默忽略（见 §2.1）——交接文档写明「归档 resolution 只对参与更正/筛选口径撤回的行生效」，或等产品补 warn。
5. 快照表隐私口径：`created_by` 只存用户 id，无令牌/路径——可写入交接说明。

## 11. 未验证范围

1. 作者 11 个变异按 R2 报告的自报数字采信与我的定向复放并行（见 §8 注）；未逐字节对照 `r2_mutate.py` 的原始锚点。
2. 团队 5 成员库的摘要耗时为推算（未搭真实 5 库团队夹具）。
3. `title_duplicate_*` / `analysis_*` 的真实 HTTP 路径（作者同样未测，只有摘要直测）。
4. 31 套件全量复跑（选取最相关子集，其余以作者+主控两轮全绿为旁证）。
5. 浏览器/UI（B4b）。

## 12. 清理

已删除（显式路径）：`E:/rf-irl-tmp/rev-b4a2/copy`（代码副本）、`E:/rf-irl-tmp/rev-b4a2/m`（变异运行目录）、`E:/rf-irl-tmp/rev-b4a2/t0`、`t1`（pytest 临时目录）。保留：`D:/rf-irl-scratch/t1/B4a/review/delta_probes.py`（复审探针）、`delta_mutate2.py`（变异驱动）、`delta_mutate.py`（初次失败的草稿，留作记录）。只读副本 `E:/rf-irl-wt/rev-b4a2` 全程零写入。磁盘：D 62 GiB / E 18 GiB（全程 > 5.5 GiB）。


## R3 差额（复审者 g-flash，对象 `5cd2628`/主线 HEAD `e8e5cd4`）

PASS——须修 0 条；R2 的须修 1.1 已修复并有双层证据；3 条建议落实；2 个测试缺口补钉；1 个判读修正（m04 为等价变异而非缺口，见下）。

**逐条确认**：

1. **须修 1.1（三列残余盲区）——已修复**：diff 确认三列恢复整列拼接（`length()/substr()` 移除，`coscreen/review_corrections.py` 501/521/565 行一带）；复审独立探针（自造三表、各 >1 KB JSON、总长不变改第 513 字节后）**三列全部检出**（`DeepEditProbe::test_all_three_columns_detect_deep_same_length_edit`）；`analysis_runs` 仍 `COUNT(*)`+`MAX(created_at)`、不含 JSON 列（探针断言）✓。变异 mA：`options_json` 改回 `length+substr(1,512)` → 作者 `DigestDeepEditTests` **RED**（1F/3P）✓。真实接口路径由作者 `test_real_http_dimension_option_rename_same_length_changes_version` 覆盖（63 例基线内，定向 8P 复跑确认）✓。
2. **建议①（归档选择静默忽略）——已修复**：`_preview_withdraw` 对「仍有其它活动来源」的报告给 `report_resolution_not_applicable`（warn，params `report_id`/`requested_action`）——复审探针实测：恰一条 warn、`can_commit=True`、commit 200、`counts.reports_archived=0`、归档表零行；不误伤（最后一行来源的归档照旧生效，included 不变 + 作者既有归档用例全绿）✓。变异 mB：删 warn → `test_resolution_for_still_active_report_warns` **RED**（1F）✓。
3. **建议②——已修复**：`_preview_cells` 的 `except Exception: return None` 已删（diff），与第 III 部分同口径（503 原样上抛、编程错误冒 500）✓。
4. **两个测试缺口——已补钉**：`StagedRowWithdrawalTests` 与 `OtherSourceDuplicateTests` 在基线内通过；变异 nE（other 去重基数含已撤回行）→ `OtherSourceDuplicateTests` **RED**（1F/3P）✓。变异 mC（暂存行进去向格）→ **GREEN，判读为等价变异而非缺口**：`_flow_rows` 里还有第二道卫（`record_id not in identified` → continue），staged 行本来就不在识别集合，去向格由该卫挡住——行为不变。**据此修正本报告 R2 轮对 m04 的「缺口」判读：同为等价变异**（作者 R3 新用例钉的是「结果不变」这一产出，由双重防线共同保证）。作者对 nE 用例从 `import_error` 改 `eligible` 的选择正确——只有 `eligible` 才区分「留在识别数但离开去重基数」。
5. **建议⑤（隐私钉子）——到位**：`SnapshotPrivacyTests` 在基线内通过（定向复跑确认），覆盖三表全列 + `GET ?snapshot_id=` 响应、令牌/口令/绝对路径形态、`created_by` 恰为用户 id ✓。
6. **摘要耗时**：作者报 2 万决定 + 5 万批注 = 122.4 ms（R2 101.7 ms，+20% 来自三列整列拼接）——量级合理。复审大对象估计（合成单行）：`members_json` 1.6 MB 行摘要聚合 5.4 ms、`domains_json` 2.4 MB 行 9.5 ms——即使病态单行 MB 级，每库每次预览增加 ~10–20 ms；典型任务（成员数/维度数在个位到百位、单行 KB 级）增加可忽略，**不会把 122 ms 拖到不可接受**。
7. **回归**：对账套件 **63 passed**（复审副本独立复跑，2:15）；作者 5 个新用例类定向复跑 8P ✓。其余套件以主控 `5cd2628` 26 套件批次与作者 R3 报告为旁证（未逐文件复跑，见下）。

**R3 未验证范围**：①真实浏览器/`title_duplicate_*` HTTP 路径；②其余 25 个套件未逐文件复跑；③`domains_json`/`members_json` 耗时估计基于合成单行（非真实团队任务）。

**R3 清理**：已删 `E:/rf-irl-tmp/rev-b4a3/copy`（代码副本）、`E:/rf-irl-tmp/rev-b4a3/m`、`t1`、`t2`（pytest 临时目录）。保留探针于 `E:/rf-irl-tmp/rev-b4a3/mchain.py` 与副本内 `test_r3_delta_probe.py`（副本目录即删，探针内容已并入本节证据描述）。只读副本 `E:/rf-irl-wt/rev-b4a3` 零写入。