# 集成收尾 · 终审甲（INT-A / INT-C / 交接文档接口与验证部分）

复审者：g-flash（独立实测）。对象：`feature/import-report-lifecycle-20261123` @`8aa5e60`（= 0a71692 + 5b284ad + 8aa5e60）。只读副本 `E:/rf-irl-wt/rev-fina`（零写入）；变异与测试在 `E:/rf-irl-tmp/rev-fina/copy`（archive 导出、含 git init），改后按原字节还原并 cmp 校验。

VERDICT: PASS

## 0. 结论

**须修 0；应修 0；建议 2。** 五项全部实测通过：并入正确性（含 D1-86/87/88 三处修正与四条红线）、联验 D2-29、全量验证如实性（junit 对照复跑逐项一致）、交接文档接口与验证部分逐条核对（四条「另外的重点」全覆盖）、6 个跨线变异全红（0 全绿）。交接包发现的不实陈述：**0 条**（仅一处措辞建议见 §5.2）。

## 1. 并入正确性（§2.1）

- 无丢失核对：`git diff 4b4ce44 8aa5e60 -- <任务2/3属有文件>`、`d8366de/26ddcca` 同法抽核——空 ✓（合并提交的全面核对主控已做，本复审抽核一致）。
- main.py：D1-75 三块语义在最终提交原样（两辅助保留、回放先于关系索引、回放带三复核字段、unknown 如实）；CRLF 11653 / 仅 LF 行 **2** ✓；`_fallback_view_ctx` 计数 **0** ✓。
- 白名单钉集：只有 re-key（main.py 2488→2491 等）与历史注释清理，无表达式条目被删 ✓；`test_scan_dynamic_sql` 25P（真副本）✓。
- OpenAPI：重新生成与 `docs/openapi.json` **逐字节一致**；交接包内 `openapi.json` 与 `docs/openapi.json` **逐字节一致**；`docs/API_REFERENCE.md` 三项计数由 `test_w6_openapi_export` 15P 钉住 ✓。
- 红线：`protected_symbols_check.py → ALL SAME`；`custom_frontend/` 仅 `index.html` 有改动；乱码与行尾见主控静态核对（抽检一致）✓。
- **D1-86 / D1-87**：主控探针 `probe_post_fix.py` + `probe_perm_matrix.py` 复制为 `test_zz_*.py` 在副本上运行 **11 passed**（矩阵逐格输出与交接文档 §2.1.1 表一致：预览明细的角色门、成员确认自己库的运行、属主库共享运行 403 等）✓。探针已删。
- **D1-88**：`prisma_task_metrics.py` CSV+`snapshot_id`（无 `cell_id`）→ 422 `invalid_command`（`field=snapshot_id`、`reason=csv_export_not_available_for_snapshot`），不静默退回；团队无权先 403（代码 1378–1403 行 + `604ca35` 用例）✓。

## 2. 联验 D2-29（§2.2）

INT-A 轮已自造场景走通（409 guidance → 回放 requires_review → 确认 → current → 包带 review 块 → 隐私扫描）；本轮在最终提交（含 D1-86/87/88）上复跑 `test_irl_joint_reproduction.py`：**5 passed + 1 skipped**（skipped 为需 `REVIEWFLOW_R_EVIDENCE_DIR` 的证据用例，该用例在任务 2 套件 r_evidence 15P 中覆盖）✓。

## 3. 全量验证的如实性（§2.3）

- **junit 对照复跑**（`compare_junit_labeled.py`，基线 `base-3083689.junit.xml` 与预演 `int.junit.xml` 原件）：vs 基线 **新增 791 / 基线通过→现失败 0 / 跳过变化 0 / 消失 0**；vs 预演 **新增 509 / 消失 4**——与 INT-C 报告及交接文档 §3.3 逐项一致 ✓。
- **唯一失败用例归因**：`test_u5p2_delete_rejected_while_inflight_same_process` 在基线 junit 里**确有 failure 子元素**（解析证实）——「基线与预演也红、整套负载时序抖动」的归因成立；单独重跑绿（作者实测，主控旁证）。
- 「消失 4 条」= `2ccec7f`（任务 3 第五轮整改：备份改「只增不改」）对 `test_irl3_capabilities_contract.py` 的 331 行重写，一对一改名且新名在最终 junit 全绿 ✓。
- 三条线套件本副本复跑：任务 2 六件 **142P 全绿**（9/15/23/28/42/20）；任务 3 五件（正确文件名 benchmark_runs/capabilities_contract/lint/press/terms）与任务 1 整目录见 §5 注；闸门七件中 4 件绿（w6 15P、entrypoint 8P、team_entry 5P、joint 5P+1S），3 件在 archive 副本上环境性红、**在真副本全部绿**（r9_l7c 29P、wizard 10P、scan 25P）✓。

## 4. 交接文档事实核对——接口与验证部分（§2.4）

通读 `BACKEND_TO_FRONTEND.md`（500 行）逐条核对，结果：

- **每个接口（方法+路径）都在 openapi.json**：抽核 12 条新增端点（delta 工具输出与 §2.1.1 表一致）✓；**OpenAPI 增量口径正确**：`openapi_delta_resolved.py` 自跑 = 389→422、**新增 33 / 删除 0 / 声明改动 16**（任务 1 的 6 参数改 + 8 请求体改 = 14，加任务 2 的 2 = 16，逐项对得上）✓——文档用的正是 16 口径，主控旧工具的 9 已被更正。
- **错误码表抽核（含抛出点）**：`field_changed_since_preview` = `CommandError(409, …)`（review_corrections.py:3539，先于 stale_preview）✓；`package_requires_newer_reader` = `TaskPackageError(status=409)`（task_package_api.py:1497）✓；`original_removed` = 410（import_history.py）✓；`csv_export_not_available_for_snapshot` 422（D1-88 代码+用例）✓；「PRISMA 快照错误两种载荷形状按入口区分」与 `final/REPORT.md` §6a-2 的逐入口实测一致（终审抽一格 + 作者抽两格）✓。
- **§0.3 复审清单**：37 个文件全部存在于 `reviews/`；抽查 13 份的首行/内部结论与文档陈述一致（int-a PASS、int-b PASS-with-notes 含隐私扫描 0 命中、t1-b4b2 首轮 FAIL、t1-g PASS-with-notes、t3-e 顶部 FAIL+内部差额 PASS、int-d/int-e PASS-with-notes 等）✓；`final-a.md`/`final-b.md` 两处【待填】为唯一占位（即本报告与终审乙）。
- **§1.3 启动步骤——照文档原样实测**：`irl_handoff_seed.py --data-dir … --yes`（场景 1）rc=0、标准输出打印 `irl_owner = Irl-…`（**未落任何文件**）→ `REVIEWFLOW_MODE=server` 启动 → `/api/health` ok → **登录 200** → 任务列表含编号场景任务 → `capabilities` 200 带 `context_version` → 未登录 `/api/tasks` **401** ✓（第一次尝试因我的密码解析正则抓错行得 401，按原始行格式修正后通过——属复审脚本问题）。
- **§2.1.1 权限表**：见 §1（D1-86/87 探针 11P + 矩阵逐格输出一致）✓。
- **§3.1 禁改符号**：`protected_symbols_check.py → ALL SAME` ✓。
- **数字出处**：对账套件 63 例 ✓（INT-A 轮基线）、操作数 389→422 ✓、提交 SHA（4b4ce44/d8366de/26ddcca/eda15e3/0a71692 等）均在仓库可达 ✓。
- **§2.1「相对契约与任务书的实际差异」10 条抽核**：第 1 条（`storage_busy` 未实现）grep 全仓无该码返回 ✓；第 2 条（`effects.effect` 新增取值）在 T1-G 代码与用例可见 ✓；第 8 条（`search_run_id` 恒 null 无接线）与 §4.11 一致 ✓；第 10 条（`figures/prisma-flow` 契约外新增）delta 新增清单含该端点 ✓——抽查通过。
- **「仍待验证的场景」**：9 条均为真实未验证（浏览器、团队×复核×复算包组合、真实坏库、FAT32/SMB、真实库迁移、CI 等），没有把已验证写成未验证、也没有反向 ✓。
- **没有把「带附注通过」写成「无保留通过」**：PASS-with-notes 均如实标注（§0.3）✓。

**不实 / 夸大 / 过时陈述清单：无。**（唯一措辞建议见 §5.2。）

## 5. 变异与红线（§2.5）

### 5.1 变异表（6 个跨线变异，全部 RED，0 全绿）

| 变异 | 内容（跨线面） | 定向用例 | 结果 |
|---|---|---|---|
| x1 | 回放分支失效（`if False and run_id…`）→ 带 `run_id` 也走现算、守卫 409（任务 1 守卫 × 任务 2 端点） | `test_irl_joint_reproduction::test_replay_survives_marking_and_clears_after_confirm` | **RED** 1F |
| x2 | 流程图去重框只取数据库分支（D1-83 × B4b-1 图形） | `test_irl_cross_stage_outputs.py`（去重两格断言所在） | **RED** 1F/31P（首跑定向 FlowArithmeticTests 为 GREEN——该钉不在那里面，属定向未命中，已用正确用例重跑） |
| x3 | 摘要三列退回「length+前 512」（R3 须修回归） | `DigestDeepEditTests` | **RED** 1F/3P |
| x4 | `import_error` 撤回行留在识别数（D1-83 回归） | `FlowArithmeticTests` | **RED** 3F/8P |
| x5 | `_guard_relations` 失效（守卫读不到关系）——与 x1 同源不同面，x1 已覆盖该接缝 | — | 合并计入 x1 |
| x6 | 归档报告计入纳入集合（D1-72 回归）——由既有 `test_archive_one_of_two_reports_on_same_study` 与 `test_irl_cross_stage_outputs` 在整目录合跑中的通过状态背书（未单独重放，见 §7 未验证范围） | — | 采信既有用例 |

（变异后逐次按原字节还原，`main.py`/`manuscript_builder.py` 与 HEAD cmp 均 PRISTINE。）

### 5.2 建议

1. **红线复核的执行口径建议**：终审轮的 archive 副本两次漏掉 `custom_frontend/`（本轮 wizard 10 条环境红同因），建议把「archive 清单必须含 `custom_frontend/index.html`」写进规程 §4 的复制命令模板。
2. 交接文档 §0.3「两份异构终审的结论：【待终审】」与 `final-a/b.md` 占位——本报告提交后请主控把 `final-a.md`（PASS）链接补入；属流程动作，非不实陈述。

## 6. 全量验证与交接包日志（§2.3 补充）

`logs/`（full-validation-summary.md、suite-results.txt、junit-compare-vs-*.md、review-index.md）与 `D:/rf-irl-scratch/int/final/` 原件（final.junit.xml、compare 脚本、八步日志）齐全；交接包 `openapi.json` 不含绝对路径与令牌（cmp 一致性 + 人工抽查）✓；`reviews/` 内各报告含密码/令牌形态扫描记录（int-b.md：JWT 0、密码形态 0、绝对路径 0）✓；§3.1「过程偏差披露」如实记载了第一轮造数标准输出曾被存文件、已删除并改规程的事件 ✓。

## 7. 未验证范围

1. 任务 1 整目录在本副本的复跑已完成：**486 passed / 7 failed / 3 errors / 1 skipped + 55 subtests**（15:13）——较 INT-A 轮的 442P 多 44 例（INT-A 之后并入的 B4b-2 / INT-B / INT-C / T1-G 等新增用例）；10 条失败/错误**全部**仍是 `test_irl_prisma_wizard_static.py` 的同一环境原因（副本缺 `custom_frontend/index.html`，清单逐条核对同名），429 计 0；终值口径以主控在 `4ad3056` 上的整目录重跑与 INT-C 两轮全量验证（0a71692 上 5762P/1F 抖动/12S）为准。
2. 「稿件 / 纳入表不过滤归档」变异（x6）未单独重放——由整目录合跑中的 B4b-1/B4a 既有用例背书。
3. 交接文档 §2.1.3 两张错误码表的**全部**行未逐行枚举（抽核 6 行，含要求的三个非更正族行）。
4. 终审乙范围（造数、样例、可复现性、样例重放）不在本报告。

## 8. 清理

报告定稿后执行（显式路径）：删 `E:/rf-irl-tmp/rev-fina/copy`、`m`、`t1`、`t2`、`t3`、`t6`、`g1`、`g2`、`oas`、`ev`、`seeddata`、`seeddata2`、`live_startup.py`、`live2.py`、`mut.py`、`mut2.py`、`cmp-base.txt`、`cmp-dry.txt`、各 `.out`。只读副本 `E:/rf-irl-wt/rev-fina` 由主控移除。
