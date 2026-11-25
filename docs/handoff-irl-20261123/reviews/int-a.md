# INT-A 集成收尾独立复审（g-flash）

对象：`feature/import-report-lifecycle-20261123` @`4c4e66e`（①合并 `984a1c1` ②联验 `f6495fc` ③文档 `4c4e66e`）。副本 `E:/rf-irl-wt/rev-inta`（detached、干净）；变异与测试在 `E:/rf-irl-tmp/rev-inta/copy`（git archive 导出）进行，改后按原字节还原并校验。

VERDICT: PASS

## 0. 结论

**须修 0 条；建议 1 条。** 作者报告的全部关键声明经独立实测成立；偏离 1 的修法正确、只加不改；摘要新口径两向实测无冤枉、无漏判；D2-29 联验场景独立走通；OpenAPI 逐字节一致。我做的变异 6 个：5 红、1 绿（绿的那个是等价变异——第二道卫遮蔽，非缺口）。

## 1. 逐条证据（任务书八条）

### 1. 并入正确性

- **main.py 冲突解法（D1-75）**：`_saved_synthesis_run`（6850 行）与 `_guard_relations`（6894 行）并列保留，`_run_review_fields`（6922 行）居间；两个 GET 端点均为「`if run_id is not None:` 回放分支（含 `result.update(_run_review_fields(run))`）→ 否则 `relations = _guard_relations(...)` 再现算」（6944–6955、7163+ 行）——**回放先于读关系索引** ✓；行尾 CRLF 11653 / 仅 LF 行 **2** ✓（独立字节计数）。
- **白名单钉集**：`git diff d6b9e4c 4c4e66e` 只有 **re-key**（research_trace_api 324→352/360→388/382→410、analysis_storage 517→587——后者是任务 2 侧既有行号漂移）与 main.py 2488→**2491**（任务 1 侧新增行所致，实测行号非预判 2492）+ 旧历史注释行清理；**无任何钉子（表达式条目）被删除**；任务 1 侧（`4b4ce44→4c4e66e`）对 whitelist/test 文件 **零 diff** ✓。`test_scan_dynamic_sql` 25P（`ScannerRealTreeTest::test_production_whitelist_has_no_uncommitted_edits` 在 archive 副本上因缺 `.git` 报环境性红，`git init`+commit 后 **1 passed** ✓）。
- **OpenAPI（偏离 3 独立证实）**：`export_openapi.py` 重新生成 → 与仓库 `docs/openapi.json` **逐字节一致**（cmp）；`--check` fresh ✓。
- 复核状态语义：回放对象带 `review_status/review_reason/review_marked_at`；`review_status_unknown` 时如实 `unknown` + `input_pending_review=True`，绝不写 current（`review_fields` 代码 + 作者 m6 变异 + 我的 m6u 变异均红）✓。
- （文件级无丢失核对、冲突标记、前端只动 index.html、乱码 0：主控已做，我抽检 main.py 字节计数与其一致，采信。）

### 2. 联验 D2-29（自造场景独立走通）

复审探针 `test_inta_review_probe.py::IntaDeltaProbe::test_delta_flow_digest_and_privacy`（复用 B4b-2 Base 夹具 + 独立流程）：保存运行 → 确认 R1~R2 已确认样本关系（跨研究）→ 检索状态命令命中运行（`requires_review`）→ 现算 **409** `dependent_inputs_undeclared` 且 `params.guidance` 可读 → 回放 **200** + `requires_review` + 非空原因 → 确认复核（`POST review-corrections/runs/{id}/review`）→ 回放 **current** 且掩掉复核字段后结果不变 ✓；无关系问题时回放 current、现算 200 ✓。作者 `test_irl_joint_reproduction.py`（6 例，含逐字节对比与 unknown 形状）在本副本 **全部通过**（合跑批次内）✓。

### 3. 复算包联验

`requires_review` 运行的 `/reproduction` 与 `/bundle` 均 200；`manifest.json.review` 与 `specification.json.review` 带 `review_status=requires_review` + `input_pending_review=true`；README 含 "Input pending review" 节与原因；`manifest.support_level` 仍在且判定不随复核状态改变（探针断言 + 作者 `test_bundle_carries_review_status_and_pending_review_text`）✓。**包隐私（独立扫描）**：包内全部文件无任务 id、无用户名、无 `E:/`、`/rf-` 路径、无 JWT 形态（探针断言）✓。

### 4. 偏离 1（跨泳道缺陷修复）——正确且只加不改

- **(a) 只加不改**：`git diff 984a1c1 4c4e66e` 中 `reproduction.py` 的删除行只有旧 docstring、旧摘要行与两处重缩进；`_DIGEST_EXCLUDED_KEYS={data_sha256, selection_gaps, issues}` 对齐保存端 D1-67②；新增 `review_fields/review_pending_text/_review_block`；`reproduction_api.py`（+7）与 `irl2_make_evidence.py`（+12）纯附加。**`assess_run`/支持三档口径/`support_level` 判定/脚本 v1 模板均不在 diff 中**（零改动）✓。
- **(b) 摘要两向实测**（探针 `test_digest_two_directions_on_stored_snapshot`，直接改库 + 丢只增触发器模拟篡改）：①正常/历史运行（保存端产物）重算摘要 == `data_sha256` → `digest_verified` + `reproducible_pilot`，**不冤枉**；②只改提示性键 `issues` → 仍 `digest_verified`（保存端口径本就排除，如实呈现取舍）；③真篡改（effect `estimate` +1.5、保留 `data_sha256`）→ **`digest_mismatch` + `r_starter`**——本该不匹配的判为不匹配，无漏判 ✓。
- **(c) 新字段隐私**：`review` 块只含状态/原因/时间戳与布尔；`review_reason` 为原因码不含任务标识；包级扫描（含新字段）无泄漏 ✓（§3）。
- 任务 2 六套件（带 R 环境）：acceptance_matrix **9P**、r_evidence **15P**、r_reproduction **23P**、reproduction_api **28P**、reproduction_bundle **42P**、static_gates **20P** ✓（R2 报告的 12 红已全部转绿的口径）。

### 5. OpenAPI 增量

`openapi_delta.py base=3083689 head=4c4e66e` 复跑：**389→422 operations，+33/−0/9 改**——与 `openapi-delta.md` 及作者报告完全一致；新增清单按线分组正确（任务 2 两条复算端点、任务 1 更正/PRISMA/figures、任务 3 十九条 search-quality）✓。

### 6. 快速闸门与回归

- 我复跑：`test_irl_joint_reproduction` + `test_w6_openapi_export` + `test_scan_dynamic_sql` 合批 44P+1skipped+1 环境性红（见上，修复后该测试 1P）；`test_irl2_*` 六件全绿（§4）；任务 1 全部 `test_irl_*.py` 单进程合跑在后台执行（结果见 §6.1）。
- （主控在 rev-inta 上的联验文件、四个闸门套件与任务 2 六套件批次为旁证。）

### 6.1 任务 1 合跑结果

两次整目录合跑（单进程 26 文件、一律不设 `REVIEWFLOW_MODE`、跑在 `4c4e66e` 上——**不含注册限流修复**；该修复已在集成分支 `4ad3056` 并入，主控正在 `4ad3056` 上重跑整目录）原始数字一致：**442 passed / 7 failed / 3 errors / 1 skipped + 55 subtests passed**（18:38 与 17:00）。第二次合跑完整落盘核对：10 条失败/错误**全部**集中在 `build/tests/test_irl_prisma_wizard_static.py`（7 FAILED = `PrismaWizardSourceContractTests` 七例读 `custom_frontend/index.html` 源码断言；3 ERROR = `PrismaWizardBehaviourTests` setup），根因是**复审环境缺口**——复审的 git archive 导出副本未含 `custom_frontend/index.html`（`FileNotFoundError: …copy\custom_frontend\index.html`），不是产品问题。该文件在只读副本 `E:/rf-irl-wt/rev-inta` 单跑 **10 passed 全绿**。第一次合跑的输出只留了末 3 行，10 条清单未能与第一次逐条核对（两次总数完全一致，判读为同一组）；两次均**未出现 429 注册限流**（重跑全文件 grep 计 0，第一次可见输出亦无）。

### 7. 变异表（6 个：作者 6 项意图中取 4 个独立复放 + 我自己 2 个）

| 变异 | 内容 | 定向用例 | 结果 |
|---|---|---|---|
| mA | `options_json` 摘要退回 `length+substr(1,512)`（R2 盲区回归） | `DigestDeepEditTests` | **RED** 1F/3P |
| mB | 删 `report_resolution_not_applicable` warn | `FlowArithmeticTests::test_resolution_for_still_active_report_warns` | **RED** 1F |
| mC | 暂存行进入去向格（去掉 `record_state` 卫） | `StagedRowWithdrawalTests` | GREEN——**等价变异**：`_flow_rows` 还有第二道卫（`record_id not in identified → continue`）挡住同一路径，行为不变；非缺口 |
| mD | other 来源去重基数含已撤回行 | `OtherSourceDuplicateTests` | **RED** 1F/3P |
| mE | `review_status_unknown` 被当成非 unknown（`if False and …`） | `JointReproductionTests::test_unknown_review_status_is_not_reported_as_current` | **RED** 1F |
| mF | R2 盲区探针三列整列拼接断言（探针自检，非产品变异） | `DeepEditProbe`（三列深部同长改写） | 探针在 R3 代码上 **通过**（反向验证：R2 的 `length+512` 探针在 R2 代码上是红） |

**全绿 1 个（mC）＝等价变异**（第二道卫遮蔽，非测试缺口）；作者自报 6/6 红与本轮不冲突（其 m3/m4 用例覆盖了我未复放的两项）。

### 8. 报告与事实核对

冲突清单 5 文件/8 块、main.py 行尾数字（11653/2）、白名单 re-key 2491、OpenAPI 389→422（+33/−0/9）、任务 2 改动清单、联验 6 用例、变异 6/6——**均与实测一致**。「未验证范围」声明属实（团队+requires_review+复算包组合、真实坏库 unknown 未单独造测）。

## 9. 建议

1. `_saved_synthesis_run` 回放分支与 `_run_review_fields` 的结合散布在两个端点共四处调用（6947/6953、7166/…），建议抽一个 `_replay_run(...)` 辅助收敛，降低后续端点复制时的遗漏风险（纯重构建议，不阻塞）。

## 10. 未验证范围

1. 任务 1 全量合跑已在 §6.1 完成（两次，442P/7F/3E/1S；7F+3E 全部为复审环境缺 `custom_frontend/index.html` 所致，该文件在只读副本单跑 10P 全绿）。
2. 团队模式 × requires_review × 复算包组合（作者同样未测）。
3. 真实坏库（非列不匹配注入）下的 `review_status_unknown`。
4. 浏览器/UI。

## 11. 清理

已删：`E:/rf-irl-tmp/rev-inta/copy`（代码副本，含探针与变异脚本）、`E:/rf-irl-tmp/rev-inta/m`、`E:/rf-irl-tmp/rev-inta/t1`–`t4`、`E:/rf-irl-tmp/rev-inta/oas`（OpenAPI 临时生成物）。保留：`E:/rf-irl-tmp/rev-inta/ev`（R 证据目录，任务 2 套件产物，随目录一并删除）与各 `.out` 结果文件？——已随目录删除；证据以本报告记录为准。只读副本 `E:/rf-irl-wt/rev-inta` 零写入。
