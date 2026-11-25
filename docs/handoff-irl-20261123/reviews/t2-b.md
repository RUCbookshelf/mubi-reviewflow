# T2-B 独立复审（只读检出 `D:/rf-irl-rev2b`，detached @`362e55f`）

复审者：独立上下文；**未采信作者报告**，全部结论来自本机实测。
被审提交：`0bc3e56`（T2-A 整改 + 独立 R 对照台 + 效应重建）与 `362e55f`（11 个口径晋升）。
时间：2026-11-24 00:41–01:35（硬限内）。磁盘：D 62 GiB 可用，未触及停线。
环境：Python `E:/rf216-scratch/validation-venv312`（3.12.13，`-X utf8 -I -B`）；R `D:/R-4.6.1/bin/Rscript.exe`（R 4.6.1 / metafor 5.0.1，实测 `packageVersion` 为 `5.0.1`）。未安装任何包。
只读纪律：`D:/rf-irl-rev2b` 全程 `git status --porcelain` 为空、HEAD=`362e55f`；全部变异与 R 运行都在 `D:/rf-irl-scratch/t2/B/review/` 的 `git archive` 副本 `mut/` 中，跑后自动还原字节。

**VERDICT: FAIL**

判定理由（详见发现清单）：上一轮 FAIL 项确已关闭、三处口径实现正确、11 份证据的数值与索引 sha256 全部可复核；但存在三项与「已验证」这一对外声明直接冲突的问题——(a) 主控已裁定（D2-19 / T2-X2）的 `manifest.task_id` 隐私口径**仍未落实**，任务名随包外泄（实测中文任务名逐字出现在 `manifest.json` 与 `specification.json`）；(b) 晋升条目键比证据粒度粗，**近似 J 的 SMD** 与**无零格的 OR/RR** 运行会以「可复现本次试算」晋级却引用另一形状的证据（`smd-approx-reml.json` 已生成却无任何条目引用）；(c) 测试实际**未钉住**三处「必须按公式另算」中的两处：HKSJ 的 s2>1 放大分支与「预测区间用 HKSJ 缩放后的 SE」，这两处各自变异后 96 个用例全绿。

---

## 核心 1：上一轮 FAIL 项是否真正关闭 —— **全部关闭**

逐条亲手重做（不复用作者测试辅助函数，自写探针 `p0p1_probe.py`）。

| 上一轮项 | 实测 | 结论 |
|---|---|---|
| P0 复杂模型 `data_only` 包 500 | 用**真实保存入口**造运行：`create_dependent_gls_run` + `create_multilevel_run`（真实 DB、真实 effect_versions、`set_effect_design`）→ `/reproduction` 两者均 **200 / data_only / script=null**；`/bundle` 均 **200**、8 条目、无 `run_analysis.R` | **关闭** |
| P1① 损坏快照经 `/analysis/report?run_id=` 500 | 直接 INSERT 不可解析 `input_snapshot` 行 → **409** `analysis_run_input_unreadable`，`params.unreadable=["input_snapshot"]` | **关闭** |
| P1② 效应行 `estimate` 非数字 500 | 真实 `save_analysis_run` 存一行 `estimate="NaN-ish"` → 两个复算端点均 **409** `analysis_run_input_unreadable` | **关闭** |
| P2 `display_value()` 误用 `exp()` | 真实 OR/HKSJ 包跑 `run_analysis.R`：`pooled -1.4145→0.2430`、`ci_low→0.0135`、`pi_low→4.79e-5`；`se=0.6715`、`q=1.7802`、`q_df=2`、`q_p=0.4106`、`i2=0`、`n_studies=3` **全部原样** | **关闭** |
| P3 恒真断言 | 六个测试文件 `grep "or True"` 无命中；把 `run_id` 改成 keyword-only 后 `test_run_id_is_optional_query_parameter` 变红（实测） | **关闭** |

变异 M1–M4b 亲手重做（`mutate_review.py`，在 `review/mut/` 副本上）：

| 变异 | 结果 | 拦截用例 |
|---|---|---|
| M1 缺 `data_sha256`→`verified` | **红** | `test_m1_digest_absent_never_promotes_even_with_verified_profile` |
| M2 `adhoc`→`knha` | **红** | `test_m2_hksj_crosscheck_uses_adhoc_literal` |
| M3 README 塞 `C:\Users\reviewer\secret` | **红** | `test_m3_bundle_contains_no_absolute_local_path` |
| M4 `pilot_result` 丢 `warnings` | **红** | `test_m4_pilot_result_preserves_saved_values_verbatim` |
| M4b CI 四舍五入 6 位 | **红** | 同上（`1.4342071295290963 != 1.434207`） |

5/5 全红；上一轮的四处覆盖缺口确实补上了。

## 核心 2：晋升的完整性与可信度 —— **数值可信、覆盖不可信（FAIL）**

### 2.1 逐条核对（自写 `audit_evidence.py` / `audit_profiles.py`）

11 个条目逐项对照证据，全部通过：

- 证据文件**全部存在**；`status=passed`；`summary.passed=true`；`n_failed=0`；`failed_items=[]`；`items` 全部 `pass=true`；`not_comparable_items=[]`。
- 环境：证据 `environment.r="R version 4.6.1 (2026-06-24 ucrt)"`、`metafor="5.0.1"`，与条目 `4.6.1`/`5.0.1` 一致；`script_version=reviewflow.reproduction.r.v1` 与条目一致。
- 组合：`(algorithm, measure, model, ci_method)` 与证据 `algorithm_version/measure/model/ci_method` **逐项相等**（11/11）。
- `entry[9]`（申报最大相对差）≥ 证据实测 `max_rel_diff`（无虚报）；11 条键无重复。
- `index.json`：14 条 sha256 与磁盘字节**全部一致**（自算）；`files not in index = []`；evidence 内无 `C:\`/`/Users/`/`/home/` 绝对路径。
- 无「无证据却晋升」：11 条全部可追到文件。

### 2.2 独立三方数值抽检（不用产品脚本）

对 `analysis_input.csv` 手写 R（`rspot/mine.R`，只读 CSV，自算 pooled/τ²/CI/HKSJ/PI），与**包内 `r_results.csv`**、**保存的 `pilot_result.json`** 三方比对：

| 口径 | 最坏相对差 | 判定 |
|---|---|---|
| MD / PM / normal（6 研究） | 1.54e-6（`ci_low`，来自 τ² 根差） | 与申报一致 |
| OR / DL / HKSJ（3 研究，含零格） | 2.37e-15 | 逐位 |
| SMD / REML / normal | 1.56e-15 | 逐位 |
| MD / DL / HKSJ **高异质 s2≈1.53** | mine↔ship 5.3e-15；ship↔saved 8.9e-16 | 逐位 |

即：11 条晋升所依赖的合并内核数值是真实、可复现的；`smd-approx-reml`、`or-zero-cell-*`、`rr-zero-cell-*` 的 `rebuild_summary` 相对差均 ≤4.1e-15。

### 2.3 **FAIL：证据生成工具不在仓库（T2-X1 未落实）**

- `git ls-tree -r HEAD | grep -i make_evidence` → **无**；`test_irl2_r_evidence.py:3` 自述「证据文件由 `make_evidence.py`（草稿工具，不入库）…生成」。
- 草稿区 `D:/rf-irl-scratch/t2/tools/make_evidence.py` 写死 `REPO = Path("D:/rf-irl-2")`、`EVIDENCE = REPO/"build"/"tests"/"fixtures"/"irl2"/"r-evidence"`、`sys.path.insert(0, "D:/rf-irl-2/...")`。
- 后果：他人拿到仓库后**无法重新生成**这 14 份证据，只能读取既有 JSON；「可复现本次试算」的追溯链在仓库内断在证据生成这一步。主控 LEDGER 已把 T2-X1 列为「必须入库」，本提交未做。
- 最小修法：把 `make_evidence.py` 入库（如 `build/tools/` 或 `build/tests/fixtures/irl2/`），参数化 `--repo`/`--out`，默认输出到**调用者指定**目录，并在 README 写明「重新生成后须跑 `test_irl2_r_evidence.py` 再晋升」。

### 2.4 **FAIL：晋升键粒度 ≠ 证据粒度（证据覆盖不一致）**

`_profile_entry()`（`coscreen/reproduction.py:464`）的键固定为 `(algorithm, measure, model, ci_method, SCRIPT_VERSION)`，注释承认不区分「零格校正」「SMD 精确/近似 J」。实测两处不一致：

1. **SMD 近似 J 被算作 exact-J 证据**：用 `continuous_effect`（legacy 近似 J）造 3 研究 SMD/REML 运行 → `smd_correction` 声明为 `approximate_1_minus_3_over_4df_minus_1`，但 `support_level=reproducible_pilot`，`evidence_ref=smd-exact-reml.json`；同时 `smd-approx-reml.json` 已生成并通过，却**没有任何条目引用**（孤儿证据）。SMD 的 `yi` 在两路下相差 ~1e-4（DESIGN §1.4.3 已实测），而 RUN 的输入形状因此不同。
2. **无零格 OR/RR 被算作零格证据**：4 研究无零格 OR/DL/HKSJ（真实 `save_arm_effect` + `binary arms`）→ `zero_cell_policy="none (no correction in this run)"`，`support_level=reproducible_pilot`，`evidence_ref=or-zero-cell-dl-hksj.json`（证据是 +0.5 only0）。同时 `binary_or_iv` 的重建行如实标 `formula_not_verified_in_this_environment`、不生成重建脚本——合并侧却已「已验证」。

这与 06 §1.3「可复现本次试算表示此模型、区间口径与**输入形状**已经过独立对照」直接冲突；也是主控 T2-X3（无零格 OR/RR 应补对照）仍未落实的同一根因。

最小修法：把证据键扩为 `(algorithm, measure, model, ci_method, script, shape_flags)`，其中 `shape_flags` 至少含 `zero_cell_correction ∈ {none, 0.5}` 与 `smd_j ∈ {exact_gamma_ratio, approximate, reported_g, n/a}`；把 `smd-approx-reml.json` 绑到近似 J 条目（它已通过），`or-zero-cell-*` 条目标注 `0.5`；无零格 OR/RR 在补证据前**不得**沿用零格证据。

### 2.5 其他观察（不单独计级）

- `test_irl2_r_evidence.py` 只核 `status/passed/n_failed/组合/版本/max_rel`，**不核** `rebuild_summary`（重建 Formula 的通过记录）——重建公式的「证据追溯」没有对称的用例（见发现 F5）。
- 证据 `support_level` 为 `r_starter`（生成于晋升前），属预期先后，非缺陷。
- 11 条晋升只覆盖 11/28 个 phase1 组合（4 measure × 4 model × 2 ci 去 fixed×hksj），缺口如实但未在 README 列出「本包口径已验证 / 未验证」的完整矩阵。

## 核心 3：口径与脚本正确性 —— **实现正确，但两处未被测试钉住**

### 3.1 三处必须按公式另算的地方（`coscreen/reproduction.py` 内 `_R_TEMPLATE`）

- 固定 1.96 分支（:1135）：`if hksj → qt(0.975, df)`；`else if REML → qnorm(1-α/2)`；`else → 1.96`。与 DESIGN §1.4.7 第 8 步一致。真实 R 实测 `method` 标注 `reviewflow_normal_1.96` / `reviewflow_normal_exact` / `reviewflow_hksj_adhoc`，正确。
- HKSJ（:1148）：`s2 = Σw(y−μ)²/(k−1)`；`hksj_scale = sqrt(max(1,s2))`；`se_used = se*scale`；`critical = qt(0.975, k−1)`；并另用 `rma.uni(test="adhoc")` 交叉核对。公式与产品 `review_analysis.py:735-738` 一致。
- 预测区间（:1158-1159）：`pi_critical = qt(0.975, k−2)`；`spread = pi_critical*sqrt(tau2 + se_used²)`，`se_used` 是 HKSJ 缩放**之后**的值。公式正确。

**实测验证**：把 PI 自由度改成 k−1 → 相关用例变红（V2）；把 1.96 改成 qnorm → DL/fixed 用例变红（V8/V10b）；把 HKSJ 改成 `sqrt(pmin(1,s2))` → 变红（V15）。

### 3.2 `compare_branch()` 的判别力

- 自算每个证据的 `gap*se` 与 `|gap*se| / |ci_low|`：4.64e-6 ~ 2.42e-5 绝对；相对 `ci_low` 为 4.9e-6 ~ 2.5e-4，全部 `distinguishable=true`。
- 对照 PM/REML 的 `estimator_root` 容差 1e-5：`pm-normal` 的错分支相对位移 **4.77e-5 > 1e-5**（我另做了「PM-normal 自身数据 + 错分支」实测：`ci_low` rel=4.61e-5 → **红**），所以 1e-5 的放宽没有把分支选择掩盖掉。**D2-20 的维持结论成立**。
- 但 `compare_branch()` 的结果（`branch` 字段）**没有进入任何断言**——`run_r_comparison` 的 `status` 只由 `compare_results` 与 `rebuild_summary` 决定（`irl2_r_harness.py:198-201`）；`branch`/`distinguishable` 只被回显。这使「分支可分辨」沦为报告字段，而非闸门。

### 3.3 `rebuild_effects.R` 五个公式

- `binary_or_add_half` / `binary_rr_add_half`：`escalc(add=0.5, to="only0")`（:1550 `to <- if (add > 0) "only0" else "none"`）。改 `to="all"` → 红（V12）。
- `md_summary_arms`：`escalc(measure="MD")`。
- `smd_exact_j_ls2`：`escalc(measure="SMD", vtype="LS2")`。删掉 `vtype="LS2"`（回退本机默认 = LS）→ 红（V13）。
- `smd_approx_j_ls2`：手写 `J=1−3/(4df−1)`、`vi=J²(total/(n1n2)+d²/(2total))`，与 DESIGN §1.4.3 一致。
- 逐行按 `input_status` + `estimator_metadata` 选公式，不按 measure=SMD 猜（`test_rebuild_formula_choice_uses_metadata_not_measure` 通过）。
- 零格语义「只加到含零格的研究」由 `to="only0"` 表达，证据里 or/rr 重建相对差 2.2e-16 / 3.9e-16。

### 3.4 容差表

- Python 侧 `TOLERANCE_PROFILES`（`reproduction_compare.py:44-80`）与 DESIGN §4.4.2 分档一致，`estimator_root` 的 1e-5 附了实测依据（1.54e-6）与「1.96 分支位移 ≥4.8e-5」的对照理由。
- **不自洽处**：`compare_results()`（:246-256）把 PI 一律记为 `"prediction_interval"`（1e-6），而包内 `run_analysis.R` 写 `comparison.csv` 时用 `tolerance_pi = max(1e-6, tolerance_unstable)`（`reproduction.py:1310`）→ PM/REML 的 PI 容忍 1e-5。同一包的两张比较表对同一 item 用了不同门槛。
- **脆弱余量**：`pm-normal` 的 `pi_low` 实测相对差 9.60e-7，距 1e-6 只有 4%；换一个 metafor 补丁版本即会把已晋升条目打成红。
- 最小修法：R 侧与 Python 侧统一为同一张表（PM/REML PI 用 `estimator_root`）；把 `pm-normal` 的 PI 门槛改成 `max(1e-6, ...)` 的理由写进 `TOLERANCE_PROFILES`，或换一个 τ² 更小的 PM 样例让余量 >10×。

### 3.5 locale / 无 R 环境

- 模板先设 locale 再解析 `--file=`；中文目录 `中文 目录/` 实跑 rc=0（作者用例 + 我复核 `test_cjk_bundle_runs_with_utf8_locale` 通过）。
- 无 R：`REVIEWFLOW_RSCRIPT=D:/nonexistent` → **16 passed / 11 skipped**，防假绿桩 `test_reproduction_harness_reports_skip_not_pass` 仍运行并断言 `skipped_no_r`；把该返回值改成 `passed` → 红（V3）。**如实跳过，非假绿**。
- `sessionInfo.txt` 实测出现 `analysis_input.csv sha256: 9602…`（优先 sha256，非 md5）。

## 核心 4：安全、隔离与边界 —— **主体合格；隐私口径未落实（FAIL）**

| 项 | 实测 | 结论 |
|---|---|---|
| 包内绝对路径/令牌/账号 | 真实 4 研究 OR/PM 包 10 条目逐文件扫描 `[A-Za-z]:[\\/] /Users/ /home/ reviewer secret token Bearer` → 零命中 | 通过 |
| **任务名（T2-X2 / D2-19）** | 任务名「高度机密 阿尔茨海默 试验」→ `manifest.json` 的 `task.task_id="高度机密阿尔茨海默试验-4255"`、`specification.json` 的 `run.project_id` 同串，**逐字外泄**；`task_id` 是任务名 slug + 4 位十六进制，不是不透明键 | **FAIL** |
| ZIP 确定性 | 连续两次下载：除 `manifest.json`（仅 `generated_at`）外**全部条目字节相同**；条目按路径字典序；`ZIP_STORED`；固定 1980 时间戳 | 通过 |
| 双上限 | 效应数 >2000 → 413；包体上限（把 `MAX_BUNDLE_BYTES` 降到 256）→ **413 `analysis_reproduction_too_large`**，`params={limit_bytes:256,total_bytes:39207}` | 通过 |
| 成员隔离 | 代码路径 `require_user → _task_or_404 → _screener_db`（每人独立 SQLite）；用例含他人任务 404、只读成员 404 属主私有 run、成员自己的 run 200 | 通过 |
| `custom_backend/main.py` 范围 | `git diff 00204bc..362e55f` = **+9/−1**，仅 `analysis_synthesis_report` 的 `run_id` 分支（`snapshot` isinstance 守卫 + 409）；行尾仍为混合（CRLF 保持，未整文件翻动） | 通过 |
| 三个 CRITICAL 零改动 | `analysis_audit_report.py` 与 `analysis_storage.py` 相对基线 **sha256 完全相同**；`_screener_db` AST dump **identical=True** | 通过 |
| 新增依赖 | 全部新模块 import 仅 stdlib（`csv/hashlib/io/json/math/zipfile/contextlib/datetime/typing`）+ 既有 fastapi；R 侧无新包 | 通过 |
| OpenAPI 一致 | `test_w6_openapi_export.py` + `test_scan_dynamic_sql.py` 合跑 **40 passed** | 通过 |
| 测试隔离 | 各用例 `TemporaryDirectory(prefix=rf_*)`；`REVIEWFLOW_R_EVIDENCE_DIR` 只在设置时写，我指向草稿目录后仓库仍 `git status` 干净 | 通过 |

T2-X2 最小修法：`manifest` 的 `task` 只放 `run_id` 或 `sha256(project_id)[:16]`；`specification.json` 的 `run.project_id` 同样改为不透明摘要（保留 `project_id_present`）。若确需可读归属，放进**不随包下载**的预览响应（预览本身已鉴权）。

## 核心 5：测试质量 —— **六文件全绿；十二处自造变异，四处仍绿**

### 5.1 亲跑（逐文件、全新临时目录、真实 R）

| 文件 | 结果 |
|---|---|
| `test_irl2_reproduction_api.py` | **20 passed** |
| `test_irl2_reproduction_bundle.py` | **29 passed** |
| `test_irl2_reproduction_static_gates.py` | **15 passed** |
| `test_irl2_r_reproduction.py` | **17 passed, 1 skipped** |
| `test_irl2_acceptance_matrix.py` | **9 passed** |
| `test_irl2_r_evidence.py` | **6 passed** |
| `test_w6_openapi_export.py` + `test_scan_dynamic_sql.py` | **40 passed** |
| `test_irl2_r_reproduction.py`+`acceptance_matrix` 无 R | **16 passed, 11 skipped** |

### 5.2 自造变异（全部在 `review/mut/` 副本，跑后还原）

| # | 变异 | 结果 | 说明 |
|---|---|---|---|
| V1 | 一条证据路径指向不存在文件 | **红** | `test_profile_promotion_traces_to_evidence` |
| V2 | 预测区间自由度 k−2 → k−1 | **红** | `test_reml_normal_and_prediction_interval` |
| V3 | 无 R 时 `skipped_no_r` → `passed` | **红** | 防假绿桩 |
| V5 | `VERIFIED_REBUILD_FORMULAS` 塞入无证据的 `binary_or_iv` | **绿** | 重建公式晋升**无**证据追溯用例 |
| V11 | 预测区间改用**未缩放**的 `se` | **绿（96 通过）** | 「PI 用 HKSJ 缩放后 SE」未被钉住 |
| V14 | `hksj_scale <- 1`（HKSJ 从不放大） | **绿（96 通过）** | s2>1 放大分支未被钉住 |
| V4 | 驱动器 `pooled` +0.01，只跑 DL 用例 | **绿** | 独立重算值未进入断言 |
| V6 / V7 | 驱动器 `ci_low`/`tau2` 偏移 | **绿** | 同上（V4b 跨文件因 HKSJ 交叉核对间接变红，属偶然） |
| V12 | `to="only0"` → `"all"` | **红** | 零格语义 |
| V13 | SMD exact 去掉 `vtype="LS2"` | **红** | `escalc` 参数 |
| V8 / V10b | 1.96 → qnorm | **红** | 固定临界值分支 |
| V15 | HKSJ 加 `pmin(1,s2)` | **红** | 封底方向 |
| V16 | REML `qnorm` → 1.96 | **红（5 用例）** | REML 精确分位分支 |

**关键缺口（FAIL 级）**：V11 与 V14 各自都不产生任何红。原因：所有 HKSJ 用例的 `s2 < 1`（`test_or_zero_cell_rebuild_matches` 的 OR 数据 s2=0.0、`test_pm_hksj_matches_adhoc` 的 s2=0.9999927），封底 `max(1,·)` 生效，于是「缩放」与「不缩放」在测试数据上数值恒等；PI 里 `se_used` 与 `se` 也恒等。这意味着三处「必须按公式另算」中的两处（HKSJ 的向上缩放、PI 用缩放后 SE）在仓库内**完全没有判别力**——而作者报告 §3 明说「HKSJ：`reviewflow_hksj_adhoc`，并用 `rma(test="adhoc")` 交叉核对」，交叉核对里 `hksj_se` 恰好也只比到封底情形。

最小修法：
1. 在 `test_irl2_r_reproduction.py` 增一例 **s2>1** 的高异质数据（我实测 `yi=±1.5, se≈0.1, k=6` 时 s2≈1.53），断言 HKSJ `se_used > se` 且 `pi_*` 用缩放后 SE；这条一加，V11 与 V14 同时变红。
2. 在 `test_irl2_r_evidence.py` 或 bundle 测试里加 `VERIFIED_REBUILD_FORMULAS` 的追溯断言（每个 id 必须能追到含 `rebuild_summary.passed=true` 的证据文件），使 V5 变红。
3. `run_r_comparison` 的 `status` 纳入 `branch.distinguishable` 与驱动器 `independent_values` 的逐项比较（或至少把 `own_r_results` 的 `abs_diff` 超阈值视为失败），使 V4/V6/V7 变红。

## 发现清单

### FAIL

1. **`manifest.task_id` / `specification.run.project_id` 仍带任务名，违反 06 §2 隐私清单与主控 D2-19/T2-X2。**
   `coscreen/reproduction.py:1896`（`"task": {"task_id": plan["task_id"]}`）、`:903`（`"project_id": specification.get("project_id")`）。实测任务名「高度机密 阿尔茨海默 试验」逐字出现在包内两文件。仅 `test_irl2_r_evidence` 的绝对路径扫描覆盖不到它。
   最小修法：manifest 与 specification 里改存 `sha256(project_id)[:16]`（或只留 `project_id_present`）；预览响应可保留原值（已鉴权）。

2. **晋升条目的证据粒度粗于口径粒度：近似 J 的 SMD 与无零格 OR/RR 会以「可复现本次试算」晋级却引用另一形状的证据。**
   `coscreen/reproduction.py:464-476`（`_profile_entry` 键无 shape 维度）、`:78-112`（11 条均只按 measure/model/ci 登记）；孤儿证据 `smd-approx-reml.json`。实测：近似 J 的 SMD/REML 运行 → `reproducible_pilot` + `evidence_ref=smd-exact-reml.json`；4 研究无零格 OR/DL/HKSJ → `reproducible_pilot` + `or-zero-cell-dl-hksj.json`，而 `zero_cell_policy="none"`。
   最小修法：键增 `shape_flags`（`zero_cell_correction`、`smd_j`），把 `smd-approx-reml.json` 绑到近似 J；无零格 OR/RR 在补证据（T2-X3）前不得沿用零格条目。

3. **证据生成工具仍不入库（T2-X1），仓库内无法复现这 14 份晋升证据。**
   `build/tests/test_irl2_r_evidence.py:3` 自述「`make_evidence.py`（草稿工具，不入库）」；`git ls-tree -r HEAD` 无该文件；草稿副本写死 `D:/rf-irl-2` 与仓库证据目录。
   最小修法：`make_evidence.py` 入库并参数化 `--repo/--out`（默认不写仓库），README 写明重生成后须重跑证据闸再晋升。

4. **两处「必须按公式另算」的口径在测试中无判别力（变异全绿）。**
   `coscreen/reproduction.py:1148`（`hksj_scale` 放大）与 `:1159`（PI 用 `se_used`）。V11、V14 各自令 96 个用例全绿；原因是所有 HKSJ 用例 s2<1，封底后两式数值恒等。
   最小修法：补一个 s2>1（如 `yi=±1.5, se≈0.1, k=6`）的 HKSJ 用例，同时断言 `se_used>se` 与 `pi` 用 `se_used`。

### 须修

5. **`VERIFIED_REBUILD_FORMULAS` 的晋升无证据追溯用例（V5 全绿）。**
   `build/tests/test_irl2_r_evidence.py` 只核 `VERIFIED_PROFILES`。最小修法：对称加一例，每个 rebuild id 必须追到 `rebuild_summary.passed=true` 的证据文件。

6. **独立驱动的重算值未参与判定（V4/V6/V7 全绿）。**
   `build/tests/fixtures/irl2/compare_driver.R:198-229`（`independent_values`/`own_r_results`）；`irl2_r_harness.py:136-201` 只把 `hksj_crosscheck` 与 `branch` 回显，`status` 只由 `compare_results`+`rebuild_summary` 决定。最小修法：`status` 纳入 `branch.distinguishable` 与 `own_r_results` 的超阈值项。

7. **两张容差表不自洽，且 PM 的 PI 余量只有 4%。**
   `coscreen/reproduction_compare.py:246-256`（PI 恒为 `prediction_interval` 1e-6）vs `coscreen/reproduction.py:1310`（R 侧 `tolerance_pi=max(1e-6, 1e-5)`）。实测 `pm-normal` `pi_low` rel=9.60e-7。最小修法：两侧统一为同一表；PM/REML 的 PI 用 `estimator_root`，或在 `TOLERANCE_PROFILES` 里写明该档，并换一个余量 >10× 的样例。

8. **`compare_driver.R:201-204` 的 `recomputed` 死代码**（`computed <- own_value(names(items)[[1]])` 恒取 `pooled`，结果未使用）。最小修法：删除该块。

### 建议

9. README 未列出「本包口径已验证 / 未验证」的完整矩阵（11/28 组合），用户无法判断某个具体组合为何不是「可复现」。
10. `test_irl2_reproduction_api.py:184` `assertIn((403,404))` 对「非参与者」过宽（描述说 403，实现走 404），建议明确期望值。
11. 证据里 11 份 `support_level=r_starter`（生成于晋升前），建议在 index 里加 `promoted: true` 字段，避免复核者误判先后。
12. `pm-hksj` 与 `pm-normal` 证据的 `ci_low` 相对差 1.88e-8，但 `tau2` 相同——两个用例数据相同、只是区间不同，可考虑合并以减证据维护面。

## 变异自证汇总

| 变异 | 结果 |
|---|---|
| M1 摘要缺失→verified | 红 |
| M2 `adhoc`→`knha` | 红 |
| M3 README 绝对路径 | 红 |
| M4 丢 `warnings` | 红 |
| M4b 四舍五入 | 红 |
| V1 证据路径不存在 | 红 |
| V2 PI 自由度 k−1 | 红 |
| V3 无 R→passed | 红 |
| V5 rebuild 公式无证据 | **绿（缺口）** |
| V11 PI 用未缩放 SE | **绿（缺口）** |
| V14 HKSJ 从不放大 | **绿（缺口）** |
| V4/V6/V7 驱动器重算偏移 | **绿（缺口）** |
| V12 `only0`→`all` | 红 |
| V13 去掉 `vtype="LS2"` | 红 |
| V8/V10b 1.96→qnorm | 红 |
| V15 HKSJ 加 `pmin` | 红 |
| V16 REML qnorm→1.96 | 红 |

## 亲跑命令（摘要）

```bash
# 六个文件逐个、全新临时目录、真实 R（cwd=D:/rf-irl-rev2b）
d=D:/rf-irl-scratch/t2/B/review/tmp/run_<name>; mkdir -p $d
TEMP=$d TMP=$d COBOOKSHELF_DATA_DIR=$d REVIEWFLOW_RSCRIPT=D:/R-4.6.1/bin/Rscript.exe \
  E:/rf216-scratch/validation-venv312/Scripts/python.exe -X utf8 -I -B -m pytest build/tests/<file>.py -q -p no:cacheprovider
# → api 20P / bundle 29P / static 15P / r_repro 17P+1S / matrix 9P / evidence 6P
# → w6_openapi + scan_dynamic_sql 40P
# → 无 R（REVIEWFLOW_RSCRIPT=D:/nonexistent/Rscript.exe）16P+11S
```

R 实跑：包内 `run_analysis.R` rc=0（OR/HKSJ、MD/PM、SMD/REML、高异质 HKSJ），自写 `mine.R` 同数据独立复算，三方最大相对差 1.54e-6（PM τ² 根差）/ 2.4e-15（其余）。`REVIEWFLOW_R_EVIDENCE_DIR` 只指向 `review/tmp/` 草稿目录，跑后 `git status` 干净。

## 未覆盖范围

- 只验证本机单一 R 环境（Windows ucrt / R 4.6.1 / metafor 5.0.1）；Linux/macOS locale 候选未测。
- 未验证 GLS/多层 REML 的数值复算（本期只交付 `data_only`）。
- 未测 8 MiB 临界值本身（只把上限调低验证 413 路径）；未测 2000 行边界的最大包。
- 团队角色矩阵只复核「只读成员 + 属主」，coder/reconciler/共享 RoB run 沿用既有 `require_user` 闸，未新增实测。
- 未做前端（A3）与真实浏览器。
- `make_evidence.py` 的“正确改写版”未尝试跑通（只读草稿原件确认写死路径），故「入库后可复现」属推断。

VERDICT: FAIL
