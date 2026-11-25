# INT-C 第二轮（重跑）报告 —— 在最终提交上重跑全量验证

## 0. 交付摘要

| 项 | 值 |
|---|---|
| 工作树 | `E:/rf-irl-wt/int`，分支 `feature/import-report-lifecycle-20261123` |
| 验证时 HEAD | `0a71692`（= 第一轮日志提交 `7a3bf46` + 小修 `15b136d` 的合并；干净） |
| 最终提交 | `5b284ad593a67c9c6422cb0a27cf80d59f824810` |
| 最终 `git status --porcelain` | 空 |
| 已 push | 否 |
| 八步 | 第 1 步 1 条已知负载抖动（与基线、预演同一条）；第 2–8 步全绿 |
| 对照 | 对基线 0 回归 / 0 消失；对预演 0 回归 / 4 条系改名 |
| 闸门 | 15/15 文件 exit 0，262 条用例 |
| 入库日志 | 5 个（全部 LF，整体替换第一轮同名文件） |

## 1. 八步结果

入口 `build/run_validation.py` 以脱离父进程方式启动（`launch_validation.py`，
`DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP`）；环境变量照任务书 §1，临时根
`E:/rf-irl-tmp/final`；junit → `D:/rf-irl-scratch/int/final/final.junit.xml`。

| 步 | id | 结果 | 耗时 |
|---|---|---|---|
| 1 | `pytest-suite` | exit 1：`1 failed, 5762 passed, 12 skipped, 4 warnings, 2136 subtests passed`（3872.79 s） | 3878.2 s |
| 2 | `validate_import_review` | exit 0，`status: passed` | 14.1 s |
| 3 | `validate_screening_rounds` | exit 0，四组检查全 passed | 5.7 s |
| 4 | `validate_team_prisma` | exit 0，`status: passed` | 11.0 s |
| 5 | `validate_import_review_static` | exit 0（156 语法文件 / 3 内联脚本 / 翻译覆盖 complete） | 8.6 s |
| 6 | `validate_team_prisma_static` | exit 0 | 0.7 s |
| 7 | `validate_evidence_locale_static` | exit 0 | 0.3 s |
| 8 | `node-test-suites` | exit 0，21 个 `.cjs` 套件 `# fail 0` | 5.2 s |

入口按设计 fail-fast，第 1 步后停止（`FAILED at step 1/8 ... stopping (fail-fast)`）；
第 2–8 步用 `D:/rf-irl-scratch/tools/run_validation_steps.py` 跑同一份 `--list --json`
计划，`STEPS-EXIT 0`。

第 1 步唯一失败：

```
build/tests/test_upload_security_regression.py::UploadSecurityTests::
test_u5p2_delete_rejected_while_inflight_same_process
AssertionError: ValueError not raised   (build\tests\test_upload_security_regression.py:158)
```

任务书 §2 的已知负载抖动；基线 `3083689` 与预演 `dcfcfe9` 的 junit 同样红这一条。

相对第一轮（`c62654a`：5756 passed）本轮多 6 条 passed，正是小修新增的
`CsvSnapshotRejectionTests` 六条；失败/跳过数不变。

## 2. 两张逐用例对照

脚本复用 `D:/rf-irl-scratch/int/dryrun/compare_junit.py`（`(classname, name)` 对齐），
另存 `compare_junit_labeled.py`（唯一差别：标题带对照对象名）。

| 对照 | 对照侧键数（passed/failed/skipped） | 本轮键数 | 新增 | 对照通过→现失败 | 对照失败→现通过 | 跳过变化 | 消失 |
|---|---|---|---|---|---|---|---|
| 基线 `3083689` | 4984（4973/1/10） | 5775（5762/1/12） | 791 | **0** | 0 | 0 | **0** |
| 预演 `dcfcfe9` | 5270（5256/3/11） | 5775（5762/1/12） | 509 | **0** | 2 | 0 | 4（改名） |

- 对基线：零回归、零跳过变化、零消失；新增 791 条中 790 通过，唯一红是与基线/预演
  同一条的已知抖动。
- 对预演：零回归；2 条由红转绿（`test_nav_browser_nails`、
  `test_r6s2_list_read_delete_drains_then_moves`，均属已知抖动，本轮满负载下通过）。
- 4 条"消失"= 改名：均在 `test_irl3_capabilities_contract.py`，由预演之后的
  `2ccec7f`（备份「只增不改」，D3-32/33/34）一对一改名，新旧名与结果见
  `junit-compare-vs-dryrun.md`；新名下套件 21 条全绿。
- 本轮 vs 第一轮逐键对比：+6、-0。新增六条即 `CsvSnapshotRejectionTests` 的
  `test1_csv_with_unknown_snapshot_is_422` … `test6_team_csv_with_snapshot_is_422_after_read_gate`，
  全部 passed。这也印证了小修的测试面确实被本轮八步覆盖到。

## 3. 抖动用例单独重跑

| 用例 | 整目录 | 单独重跑 |
|---|---|---|
| `test_u5p2_delete_rejected_while_inflight_same_process` | failed | 单节点 1 passed（0.73 s）；文件级 50 passed（16.73 s） |
| `test_r6s2_list_read_delete_drains_then_moves` | passed | 随文件 50 passed |
| `test_nav_browser_nails` | passed | 单文件 1 passed（24.75 s） |

## 4. 额外闸门（任务书 §3，仅这 15 个文件）

| 文件 | exit | 结果 | 耗时 |
|---|---|---|---|
| `test_w6_openapi_export.py` | 0 | 15 passed | 15.5 s |
| `test_scan_dynamic_sql.py` | 0 | 25 passed | 7.1 s |
| `test_216_entrypoint_coverage.py` | 0 | 8 passed | 9.5 s |
| `test_216_team_entry_static_gate.py` | 0 | 5 passed | 6.4 s |
| `test_r9_l7c_static_gates.py` | 0 | 29 passed | 186.2 s |
| `test_irl_prisma_wizard_static.py` | 0 | 10 passed | 4.1 s |
| `test_irl_no_mojibake.py` | 0 | 5 passed | 4.8 s |
| `test_irl_joint_reproduction.py` | 0 | 6 passed | 8.5 s |
| `test_irl_handoff_seed.py` | 0 | 22 passed | 60.9 s |
| `test_irl2_r_reproduction.py` | 0 | 23 passed | 39.6 s |
| `test_irl2_r_evidence.py` | 0 | 15 passed | 61.9 s |
| `test_irl2_acceptance_matrix.py` | 0 | 9 passed | 6.0 s |
| `test_irl2_reproduction_api.py` | 0 | 28 passed | 14.5 s |
| `test_irl2_reproduction_bundle.py` | 0 | 42 passed | 8.7 s |
| `test_irl2_reproduction_static_gates.py` | 0 | 20 passed | 9.2 s |

合计 262 条用例，零失败。每个文件独立 pytest 进程 + 独立全新临时目录（跑完即删），
六个 `test_irl2_*` 设 `REVIEWFLOW_RSCRIPT=D:/R-4.6.1/bin/Rscript.exe` 与短路径
`REVIEWFLOW_R_EVIDENCE_DIR`。

## 5. 入库日志

提交 `5b284ad`，整体替换同名 5 个文件（全部 `i/lf w/lf`）：

- `docs/handoff-irl-20261123/logs/full-validation-summary.md`
- `docs/handoff-irl-20261123/logs/suite-results.txt`
- `docs/handoff-irl-20261123/logs/junit-compare-vs-baseline.md`
- `docs/handoff-irl-20261123/logs/junit-compare-vs-dryrun.md`
- `docs/handoff-irl-20261123/logs/review-index.md`（本轮 31 份，新增 INT-D、INT-E）

`review-index.md` 的条数按各报告「必须修 / 应修」标题下的条目重新统计（标题自带条数
照抄、正文写「无」记 0、无该标题记 `-`），不再把子项当条目；路径渲染为相对根名，
本机盘符路径抹为 `<本机路径>`。INT-D：`PASS-with-notes`，必须修 0 / 应修 1；
INT-E：`PASS-with-notes`，必须修 0 / 应修 0。

未入库（留草稿区）：`final.junit.xml`、`logs/01_pytest-suite.log`、
`logs-steps2-8/02..08_*.log`、`entry.out`、`steps2-8.out`、`gates.out`、
`probe-4a-r2.json` 及各脚本。

## 6. 交接素材（§4a 两项实测 · 本轮复核）

### 6a-1 启动步骤：仍成立

本轮按产品文档形态再走一遍，全部成功：

```bash
# 造数（一次；stdout 里的密码只用不存）
python -X utf8 build/scripts/irl_handoff_seed.py \
    --data-dir E:/rf-irl-tmp/final/seed-data --yes

# 服务器模式（不要用 build/launcher.py，它会以 2 退出）
cd E:/rf-irl-wt/int
REVIEWFLOW_MODE=server \
COBOOKSHELF_DATA_DIR=E:/rf-irl-tmp/final/seed-data \
python -c "import sys; sys.path.insert(0, 'build'); from launcher import build_app; \
import uvicorn; uvicorn.run(build_app(), host='127.0.0.1', port=18714, \
log_level='warning', proxy_headers=False)"
```

实测：造数 exit 0；`GET /api/health` 200；`GET /api/runtime` →
`{"version":"2.1.5","mode":"server","storage":"server",...}`；`irl_owner` 登录 200；
`GET /api/tasks` 200、12 条、**场景 01–11 全部命中**；
`GET …/review-corrections/capabilities` 200（`contract_version: 1`）；
`GET …/figures/prisma-flow?format=svg&snapshot_id=ps-nope` 200 之外的三格见 6a-2。
停实例后 `/api/health` 连接被拒（curl 000），进程退出码 1（terminate）。

需要的环境变量仍只有 `REVIEWFLOW_MODE=server` 与 `COBOOKSHELF_DATA_DIR=<数据目录>`；
端口是 `uvicorn.run(..., port=…)` 的参数（本轮用 18714 避开 8613）；`proxy_headers=False`
与文档一致。任务 id 含中文，拼 URL 需 percent-encoding。

结论：**第一轮的启动结论完全成立，无变化。**

### 6a-2 快照错误形状：重测一格 + 抽两格

| 入口 | 第一轮 | 本轮 | 结论 |
|---|---|---|---|
| `GET …/prisma-metrics?snapshot_id=ps-nope` | 404 `{code, params}` | 404 `{"code":"not_found","params":{"snapshot_id":"ps-nope"}}` | 未变 |
| `GET …/prisma-metrics/records?snapshot_id=ps-nope` | 200 CSV（静默忽略） | **422** `{"code":"invalid_command","params":{"field":"snapshot_id","reason":"csv_export_not_available_for_snapshot"}}` | **按预期修复** |
| `GET …/figures/prisma-flow?format=svg&snapshot_id=ps-nope` | 404 `{error_code, …}` | 404 `{"error_code":"not_found","message_key":"prisma_metrics.not_found","params":{"snapshot_id":"ps-nope"},"details":null,"message":"快照不存在或不属于所请求的导出模式。"}` | 未变 |

三格逐字符合任务书 §6 给出的预期（本轮 422 载荷与 brief 写的键、值、排序一致；
`set(detail) == {"code","params"}`，无自然语言文案）。

**其余入口沿用第一轮实测结论**（本轮未重测，brief 明示可沿用）：

- `{code, params}`：`GET prisma-metrics`、`GET prisma-metrics/records`（`cell_id` 的
  JSON 分页分支；本轮之后 CSV 分支改为 422 而不再 200）。
- `{error_code, message_key, params, details, message}`：稿件 preview、证据地图
  （需 `x`/`y`，缺参先 422）、流程图、稿件 generate。
- `package/preflight` / `package/export` 都不接受 `snapshot_id`：preflight 静默忽略
  （200），export 的 body `extra="forbid"` → 422。

第一轮指出、仍与交接文档 §2.1.3 不符的两点（本轮未变）：

1. 文档写 404 载荷含 `retryable`，实测没有——是 `details: null` + `message`；
   `retryable` 只出现在 409 `snapshot_expired`。
2. 文档未提示 `evidence-map` 的 `x`/`y` 为必填 Query（缺参 422 早于快照校验）。

第一轮第三条（records 的 CSV 模式忽略 `snapshot_id`）**已由 D1-88 修复**：现在恒 422，
不再有"用 records 探测快照是否存在"的歧义。交接文档 §2.1.3 的 PRISMA 表需要据此补一行
422 `invalid_command` / `csv_export_not_available_for_snapshot`（本轮只报告，不改文档）。

## 7. 未验证 / 未覆盖范围

- 仍只在 Windows 本机 `127.0.0.1` 验证，未在 Ubuntu / Nginx / systemd 下跑。
- §4a-1 只验 `irl_owner` 一个账号；其余三个角色的权限矩阵依赖第 1 步权限套件。
- §4a-2 按 brief 只重测指定一格 + 抽两格；`snapshot_expired`（409）、
  `snapshot_requires_review`（409）等其余快照错误形状沿用第一轮结论、本轮未复测。
- 未做浏览器端到端手工验收；前端行为以 `build/tests` 的 node/静态闸门与
  `test_nav_browser` 为准。
- 未验证生产规模数据（5k+ 报告的导出耗时/内存）。
- 第 1 步唯一红未修（既有抖动；本任务不改产品代码）。

## 8. 清理

`E:/rf-irl-tmp/final`（本轮全部临时数据的唯一根）按显式路径逐项删除，未用通配符。
清理前 2.4 GiB；清理后 0 字节（只剩空目录）。磁盘：清理前 E 可用 16 GiB / C 24 GiB /
D 61 GiB，清理后 E 回到 18 GiB，C、D 不变。
- 保留在草稿区供主控复核：`D:/rf-irl-scratch/int/final/` 下的 `final.junit.xml`、
  `logs/01_pytest-suite.log`、`logs-steps2-8/02..08_*.log`、`entry.out`、`steps2-8.out`、
  `gates.out`、`probe-4a-r2.json`，以及脚本 `launch_validation.py`、`run_gates.py`、
  `probe_4a_round2.py`、`compare_junit_labeled.py`、`make_review_index.py`、`NOTES.md`。
