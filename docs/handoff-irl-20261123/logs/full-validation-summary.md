# 集成分支全量验证汇总（INT-C · 第二轮 / 重跑）

- 工作树 `E:/rf-irl-wt/int`，分支 `feature/import-report-lifecycle-20261123`，
  验证时 HEAD **`0a71692`**（= 第一轮日志提交 `7a3bf46` + 小修 `15b136d` 的合并），
  `git status --porcelain` 空；本轮未改任何产品代码。
- 重跑理由：第一轮（HEAD `c62654a`）全部通过之后并入了一个小修（D1-88：记录清单的
  CSV 导出带 `snapshot_id` 时返回 422，不再静默忽略），需让「全量验证跑在最终提交上」
  严格成立。
- 入口：`build/run_validation.py`（八步统一入口），脱离父进程启动；环境变量按任务书
  §1，临时根 `E:/rf-irl-tmp/final`；junit 落 `D:/rf-irl-scratch/int/final/final.junit.xml`。
  第 1 步 3872.79 s；入口 fail-fast 在 1/8 停止（退出码 1）。第 2–8 步用
  `D:/rf-irl-scratch/tools/run_validation_steps.py` 执行同一份 `--list --json` 计划
  （同一 argv、同一 cwd），全部 exit 0。

## 1. 八步结果

| 步 | id | 类型 | 结果 | 耗时 |
|---|---|---|---|---|
| 1 | `pytest-suite` | pytest（`build/tests` 整目录单进程） | exit 1 —— `1 failed, 5762 passed, 12 skipped, 4 warnings, 2136 subtests passed`；唯一红为已知负载抖动 | 3878.2 s（1:04:38） |
| 2 | `validate_import_review` | validator-py | exit 0，`status: passed` | 14.1 s |
| 3 | `validate_screening_rounds` | validator-py | exit 0，四组检查全 passed | 5.7 s |
| 4 | `validate_team_prisma` | validator-py | exit 0，`status: passed` | 11.0 s |
| 5 | `validate_import_review_static` | validator-node | exit 0，156 语法文件 / 3 内联脚本，翻译覆盖 complete | 8.6 s |
| 6 | `validate_team_prisma_static` | validator-node | exit 0，`status: passed` | 0.7 s |
| 7 | `validate_evidence_locale_static` | validator-node | exit 0，`status: passed` | 0.3 s |
| 8 | `node-test-suites` | node --test（21 个 `.cjs` 套件） | exit 0，`# fail 0` | 5.2 s |

第 1 步唯一红：

```
build/tests/test_upload_security_regression.py::UploadSecurityTests::
test_u5p2_delete_rejected_while_inflight_same_process
AssertionError: ValueError not raised
```

任务书 §2 点名的已知负载抖动之一，基线 `3083689` 与集成预演 `dcfcfe9` 的 junit 里
也各红同一条。单独重跑见第 3 节。

与第一轮（`c62654a`，5756 passed）相比，本轮 passed 多 6 条——正是小修新增的
`CsvSnapshotRejectionTests` 六条；失败数、跳过数不变。

## 2. 与基线、与集成预演的逐用例对照

完整输出见同目录 `junit-compare-vs-baseline.md`、`junit-compare-vs-dryrun.md`。

| 对照 | 对照侧键数（passed/failed/skipped） | 本轮键数 | 新增 | 对照侧通过→现失败/出错 | 对照侧失败→现通过 | 跳过变化 | 消失 |
|---|---|---|---|---|---|---|---|
| 基线 `3083689` | 4984（4973/1/10） | 5775（5762/1/12） | 791 | **0** | 0 | 0 | **0** |
| 集成预演 `dcfcfe9` | 5270（5256/3/11） | 5775（5762/1/12） | 509 | **0** | 2 | 0 | 4（改名） |

结论：

1. **对基线零回归**：没有「基线通过而本轮失败/出错」，无跳过状态变化，无消失用例；
   新增 791 条中 790 通过，唯一红与基线、预演同一条。
2. **对预演零回归**：新增 509 条、2 条由红转绿——`test_r10_u4_nav_browser` 的
   `test_nav_browser_nails` 与 `test_upload_security_regression` 的
   `test_r6s2_list_read_delete_drains_then_moves`（均为已知抖动，本轮满负载下通过）。
3. **4 条"消失"是改名**：全属 `test_irl3_capabilities_contract.py`，由预演之后的
   `2ccec7f`（备份改「只增不改」）一对一改名；新旧名对照：

   | 预演旧名 | 本轮新名 | 结果 |
   |---|---|---|
   | `test_byte_copy_fallback_leaves_no_handle_and_no_tmp` | `test_backup_internal_error_leaves_no_residue` | passed |
   | `test_directory_at_backup_path_is_structured_503_and_retryable` | `test_directory_at_backup_path_is_kept_and_extra_backup_taken` | passed |
   | `test_foreign_backup_is_quarantined_and_new_backup_taken` | `test_foreign_backup_is_preserved_and_extra_backup_taken` | passed |
   | `test_truncated_existing_backup_is_quarantined_and_write_succeeds` | `test_existing_unusable_backup_is_kept_and_extra_backup_taken` | passed |

4. **本轮相对第一轮的净增量：+6、零删除**。逐键对比第一轮 junit（5769 键）与本轮
   （5775 键），只多六条、一条不少，即 `CsvSnapshotRejectionTests`：
   `test1_csv_with_unknown_snapshot_is_422`、`test2_csv_with_existing_frozen_snapshot_is_422`、
   `test3_csv_without_snapshot_is_byte_identical`、`test4_team_member_without_read_gets_403_before_422`、
   `test5_json_branch_with_snapshot_unchanged`、`test6_team_csv_with_snapshot_is_422_after_read_gate`，
   本轮六条全部 passed。

## 3. 已知抖动用例的单独重跑

| 用例 | 整目录 | 单独重跑 |
|---|---|---|
| `test_upload_security_regression.py::UploadSecurityTests::test_u5p2_delete_rejected_while_inflight_same_process` | failed | 单节点 1 passed（0.73 s）；该文件整文件 50 passed（16.73 s） |
| `…::test_r6s2_list_read_delete_drains_then_moves` | passed | 随文件 50 passed |
| `test_r10_u4_nav_browser.py::NavBrowserLaneTests::test_nav_browser_nails` | passed | 本轮单文件 1 passed（24.75 s）；满负载下也直接通过 |

## 4. 额外闸门

见同目录 `suite-results.txt`：15 个文件逐个（各自全新临时目录、独立
`REVIEWFLOW_R_EVIDENCE_DIR`）全部 exit 0，合计 262 条用例，零失败。

## 5. 说明

- junit XML 原件与各步原始日志不入库，留在草稿区：
  `D:/rf-irl-scratch/int/final/final.junit.xml`、`.../logs/01_pytest-suite.log`、
  `.../logs-steps2-8/02..08_*.log`、`.../entry.out`、`.../steps2-8.out`、`.../gates.out`、
  `.../probe-4a-r2.json`。
- 本轮造数脚本的标准输出**没有重定向到任何文件**（由探针进程用管道读取、在内存里
  解析 `irl_owner` 密码后即丢弃），草稿区不存在 `seed.out` 一类含一次性密码的文件。
