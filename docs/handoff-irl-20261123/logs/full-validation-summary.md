# 集成分支全量验证汇总（INT-C）

- 工作树 `E:/rf-irl-wt/int`，分支 `feature/import-report-lifecycle-20261123`，验证时 HEAD `c62654a`
  （干净，未改任何产品代码）。
- 入口：`build/run_validation.py`（八步统一入口），脱离父进程启动；环境变量按任务书 §1，
  临时根 `E:/rf-irl-tmp/final`；junit 落在 `D:/rf-irl-scratch/int/final/final.junit.xml`。
- 第 1 步耗时 3951.27 s；入口按 fail-fast 在 1/8 停止（退出码 1）。第 2–8 步用
  `D:/rf-irl-scratch/tools/run_validation_steps.py` 逐条执行同一份计划（同一 argv、同一 cwd），
  全部 exit 0。

## 1. 八步结果

| 步 | id | 类型 | 结果 | 耗时 |
|---|---|---|---|---|
| 1 | `pytest-suite` | pytest（`build/tests` 整目录单进程） | exit 1 —— `1 failed, 5756 passed, 12 skipped, 4 warnings, 2136 subtests passed`；唯一红为已知负载抖动 | 3956.7 s（1:05:57） |
| 2 | `validate_import_review` | validator-py | exit 0，`status: passed` | 14.4 s |
| 3 | `validate_screening_rounds` | validator-py | exit 0，四组检查全 passed | 6.4 s |
| 4 | `validate_team_prisma` | validator-py | exit 0，`status: passed` | 11.4 s |
| 5 | `validate_import_review_static` | validator-node | exit 0，156 个语法文件 / 3 处内联脚本，翻译覆盖 complete | 8.7 s |
| 6 | `validate_team_prisma_static` | validator-node | exit 0，`status: passed` | 0.7 s |
| 7 | `validate_evidence_locale_static` | validator-node | exit 0，`status: passed` | 0.3 s |
| 8 | `node-test-suites` | node --test（21 个 .cjs 套件） | exit 0，`# pass` 全部通过、`# fail 0` | 5.1 s |

第 1 步唯一红：

```
build/tests/test_upload_security_regression.py::UploadSecurityTests::
test_u5p2_delete_rejected_while_inflight_same_process
AssertionError: ValueError not raised（coscreen 层直调 delete_task 未按写口径拒绝）
```

该用例在任务书 §2 的已知负载抖动名单内，且**基线 `3083689` 与集成预演 `dcfcfe9` 也都红同一条**；
第 1 步是整目录单进程（2136 subtests、5.7k 用例）的满负载场景。单独重跑见第 3 节。

## 2. 与基线、与集成预演的逐用例对照

完整输出见同目录 `junit-compare-vs-baseline.md`、`junit-compare-vs-dryrun.md`。

| 对照 | 对照侧键数（passed/failed/skipped） | 本次键数 | 新增 | 对照侧通过→现失败/出错 | 对照侧失败→现通过 | 跳过变化 | 消失 |
|---|---|---|---|---|---|---|---|
| 基线 `3083689` | 4984（4973/1/10） | 5769（5756/1/12） | 785 | **0** | 0 | 0 | **0** |
| 集成预演 `dcfcfe9` | 5270（5256/3/11） | 5769（5756/1/12） | 503 | **0** | 2 | 0 | 4（改名） |

结论：

1. **对基线零回归**：没有一条「基线通过而本次失败/出错」，也没有跳过状态变化或用例消失；
   新增 785 条全部通过（唯一红是基线与预演都红的同一条已知抖动）。
2. **对预演零回归**：新增 503 条、2 条由红转绿
   （`test_r10_u4_nav_browser.NavBrowserLaneTests::test_nav_browser_nails`、
   `test_upload_security_regression.UploadSecurityTests::test_r6s2_list_read_delete_drains_then_moves`
   ——两者都是抖动，本次满负载下通过）。
3. **4 条"消失"是改名，不是丢失**：全部属 `test_irl3_capabilities_contract.py`，在预演之后的
   `2ccec7f`（备份改「只增不改」，D3-32/33/34）里一对一改名——

   | 预演旧名 | 本次新名 | 本次结果 |
   |---|---|---|
   | `test_byte_copy_fallback_leaves_no_handle_and_no_tmp` | `test_backup_internal_error_leaves_no_residue` | passed |
   | `test_directory_at_backup_path_is_structured_503_and_retryable` | `test_directory_at_backup_path_is_kept_and_extra_backup_taken` | passed |
   | `test_foreign_backup_is_quarantined_and_new_backup_taken` | `test_foreign_backup_is_preserved_and_extra_backup_taken` | passed |
   | `test_truncated_existing_backup_is_quarantined_and_write_succeeds` | `test_existing_unusable_backup_is_kept_and_extra_backup_taken` | passed |

   同次改动另加 3 条（`test_landing_filesystem_error_is_structured_503_and_retryable`、
   `test_version_label_forms_are_normalized_before_filename`、
   `test_extra_backups_are_pruned_to_two_per_version_label`），本次均 passed；该套件新名下 21 条全绿。

## 3. 三条已知负载抖动用例的单独重跑

三条均用全新临时目录、单文件（或单节点）pytest 跑，未与整目录负载并发：

| 用例 | 整目录结果 | 单独重跑结果 |
|---|---|---|
| `test_upload_security_regression.py::UploadSecurityTests::test_u5p2_delete_rejected_while_inflight_same_process` | failed | 单节点 1 passed（0.77 s）；该文件整文件 50 passed（15.95 s） |
| `test_upload_security_regression.py::UploadSecurityTests::test_r6s2_list_read_delete_drains_then_moves` | passed（本次已绿） | 随文件 50 passed |
| `test_r10_u4_nav_browser.py::NavBrowserLaneTests::test_nav_browser_nails` | passed（本次已绿） | 单文件 1 passed（25.44 s） |

判定：三条都是满负载下的时序抖动，单跑稳定通过；本次满负载只中了一条，与基线的表现一致。

## 4. 额外闸门

见同目录 `suite-results.txt`：15 个文件逐个（各自全新临时目录）全部 exit 0，合计 262 条用例，
零失败。其中六个 `test_irl2_*` 设了 `REVIEWFLOW_RSCRIPT` 与 `REVIEWFLOW_R_EVIDENCE_DIR`
（后者指向草稿区短目录）。

## 5. 说明

- junit XML 原件与各步原始日志不入库，留在草稿区：
  `D:/rf-irl-scratch/int/final/final.junit.xml`、`.../logs/01_pytest-suite.log`、
  `.../logs-steps2-8/02..08_*.log`、`.../entry.out`、`.../steps2-8.out`。
- 第 2–8 步的耗时以单独执行那次为准；两者用的是同一份 `--list --json` 计划与同一 argv。
