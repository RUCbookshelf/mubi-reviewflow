# T2-A 独立复审（提交 `00204bc`，只读检出 `D:/rf-irl-rev2`）

复审者：独立上下文，全部结论基于本机实测（未采信作者报告）。
时间：2026-11-23 22:10–23:00（硬限内）。磁盘：D 65 GiB 可用，未触及停线。

**VERDICT: FAIL**

复核环境：Python `E:/rf216-scratch/validation-venv312`（3.12.13，`-X utf8 -I -B`）；R `D:/R-4.6.1/bin/Rscript.exe`（4.6.1 / metafor 5.0-1）；每个用例独立临时目录。

---

## 核心 1：契约与等级

**结论：接口形状与四档判定基本正确；“复杂模型=仅数据与参数”这一档在真实运行形状下 500，属契约破坏。**

证据（亲跑）：
- 路径/参数/响应键：`GET …/reproduction`（`language`）、`…/reproduction/bundle` 与 DESIGN §4.2.1 一致；响应 14 个键齐全，`Cache-Control: no-store`，`verification=null`（本阶段无已验证 profile）。
- 四档：完整运行仍为 `r_starter`（`profile_not_verified`），`VERIFIED_PROFILES` 实测为 `()`，静态闸钉住空表。
- 方向缺失 → `r_starter` + `direction_unverified`；`data_sha256` 缺失 → `partial`/`digest_absent` → `r_starter`；摘要不符 → `digest_mismatch` → `r_starter`；缺 `effect_version_id/revision` → `version_inexact` → `r_starter`；损坏 JSON → `unavailable`，两个端点均 409 `analysis_run_input_unreadable`（`params.unreadable=["input_snapshot"]`）；`RD` 等超范围 measure → `data_only` 且 `script=null`。
- `support_reasons`/`limitations` 逐条具体到原因码 + 英文说明，非空话。
- **反例**：真实 GLS 运行（`create_dependent_gls_run`，spec 无 `model`/`comparison` 键）与真实多层 REML 运行，`assess_run` 判 `data_only`，但 `build_plan` 在 `_tau2_estimator(None)` 抛 `KeyError: None`；HTTP 实测 `GET …/reproduction` 与 `/bundle` 均 **500**（`{"detail":"服务暂时无法完成请求…"}`）。提交信息与 D2-7 明示这两类应给 `data_only` 包，故为实质性契约缺口。
- 另：损坏运行（`input_snapshot` 为不可解析串，spec/result 正常）经 `/analysis/report?run_id=` 回放 → **500**（`main.py:6660` 对字符串调 `.get`）；effect 行 `estimate` 为非数字时两个复算端点 → **500**（`ValueError` 未捕获）。

## 核心 2：包内容与安全

**结论：主体合格；自由文本零注入、无路径/令牌泄漏、无双写旧决定；有三处合同偏差（预览文件清单不含 README、数据字典覆盖不全、task_id 含任务名）。**

亲手解真实包（`mkbag.py` 经真实 HTTP 生成，4 研究 OR/PM/HKSJ，中文层名）逐项核对：
- `analysis_input.csv`：`yi/vi/sei` 全精度未四舍五入（如 `0.04000000000000001`）；键列按字符串落盘（`effect_version_id` 文本化）；`estimate_stored` 与 `yi` 分列（比值 `ln`）；BOM+CRLF；`data_sha256` 逐行重复。
- `selection.csv`：仅快照已有键，`selection_reason` 空、`selection_reason_status=not_recorded_in_run_schema`、`alternative_versions_known=unknown` 并给不可回溯说明；**未**查当前库补旧决定（改库后旧包字节不变已复测）。
- `specification.json`：无 `generated_at`；两次生成字节相同；三处口径逐分支声明（`normal_non_reml=1.96`、`normal_reml`、`hksj t(k-1)`、`prediction t(k-2)`、`hksj_r_equivalent=metafor::rma(test='adhoc')`）。
- `pilot_result.json`：包装层 + `reviewflow_result` 为保存 result 的 canonical 再序列化；实测**数值解析严格相等**（含 warning 列表），仅键序/缩进规范化，未重算、未四舍五入。
- `README.md`/`manifest.json`：级别、`Rscript run_analysis.R`、run ID、脚本版本、软件版本、相对路径、逐文件 SHA-256/字节数、`content_sha256`（独立复算一致）；README 说 `manifest.json` 列出“包括自己在内的每个文件”，实际 manifest 不列自身。
- 安全：ZIP 9 条目无 `..`/绝对路径/驱动器号；全包 grep 无 `C:\`、`/Users/`、token、账号；`source_inputs.csv` 全为快照字段。注入探针（`comparison`/`study_id`/`source_key` 均为 `X") ; system("echo PWNED")`）→ 渲染脚本中**不出现**，只在 CSV/JSON 内被编码。
- 双上限：2001 行 → 413 `limit_effects/total_effects`；约 16 MB 包 → 413 `limit_bytes/total_bytes`。
- 偏差：预览 `files` 少 `README.md`（DESIGN 要求与 manifest 一致）；`data_dictionary.csv` 只描述 3 个 `source_inputs.csv` 列（实有 40 列，37 列未描述）；manifest `task.task_id` 由任务名派生（`复审合成任务-9b69`），与 DESIGN §4.2.3“包内不含任务文件名、只有不透明键”冲突（DESIGN §4.2.4 样例又要求该字段，属设计自相矛盾，需主控定性）。

## 核心 3：隔离与旧路径

**结论：隔离通过；不带 `run_id` 的旧路径逐行保留；带 `run_id` 的 404/409 语义正确，但存在一条损坏行 500 的例外。**

- 成员 B（同团队任务、有 coder 角色）请求属主创建的 run → 两个端点均 **404** `analysis_run_not_found`；属主 200。不泄露存在性。
- 单人任务：属主 200；未登录 401（用例覆盖）；非参与者 403/404。
- `analysis_synthesis` / `analysis_synthesis_report` 与基线的 AST 语句集对比：`synthesis` 仅新增 `run_id` 形参、回放分支与 `dict(run["result"])`；`report` 旧路径 47 条语句**全部逐条保留**（移入 `else`），新增的只是 `run_id` 分支与 `else`。`git diff` 删除行仅 17 条，且均为被包进 `else` 的旧行。
- `run_id` 范围不符 → 409 `analysis_run_scope_mismatch` + `mismatch_fields`，不静默取其一；`run_id` 不存在 → 404；结果列不可解析 → 409。回放不重算（改库后 GET 重算值变、回放值不变，用例与亲跑一致）。

## 核心 4：R 模板正确性

**结论：三处口径实现正确并经真实 R 运行核对；locale/路径处理按 §4.2.6；但 `r_results.csv` 的展示列把 `exp()` 误用到非效应量。**

- 实跑（4 组）：
  - OR / PM / HKSJ，4 研究，中文层名：退出码 0，`r_results.csv`/`comparison.csv`/`sessionInfo.txt` 齐全；`comparison.csv` 8 项全 `true`，CI 逐位一致。
  - MD / REML / normal，3 研究：8 项全 `true`（CI 相对差 2.4e-9，τ² 1.4e-8）。
  - PM+HKSJ 6 研究高异质：8 项全 `true`（τ² 1.1e-8）。
  - fixed / DL normal：全 `true`。
- 固定 1.96 分支：DL/PM 用 `1.96`，REML 用 `qnorm`，fixed 用 `1.96` —— 与 `review_analysis.py:735-740` 一致，且 `method` 列标注 `reviewflow_normal_1.96` / `reviewflow_normal_exact`。
- HKSJ：`s2=Σw(y-μ)²/(k-1)`、`sqrt(max(1,s2))`、`t(df=k-1)`；低异质用例（s2<1）`adhoc` 参考值与产品逐位一致（se=0.288675…），证明实现对应的确是 `adhoc` 而非 `knha`。
- 预测区间：`t(k-2)*sqrt(tau2+se_used²)`，`se_used` 为 HKSJ 缩放后的 SE；与产品 `prediction_interval_analysis_95` 一致（HKSJ 例逐位相同）。
- locale：C.UTF-8 启动告警仅噪声；脚本先设 locale 再解析 `--file=`；在含空格的中文目录 `中文 目录/` 实跑成功；中文 `study_id`（研究一/二）读入非空、比较全通过。
- 缺陷：`display_value()` 对 measure ∈ {RR,OR,HR,RATE_RATIO} 的时间无条件 `exp()`，导致 `se/q/q_df/q_p/i2_percent/n_studies/tau2` 的 `value_display` 变成 `1.16/2.99/20.09/2.18/1/54.6/1`，语义错误（分析尺度列正确，比较表也只读分析尺度，故不影响 `pass`）。
- 偏差（非缺陷）：脚本未 `fromJSON(spec_path)`，只做存在性校验；`sessionInfo.txt` 用 `md5sum` 而非 sha256（DESIGN 说 sha256，若无则跳过）。

## 核心 5：测试质量

**结论：三个新测试文件可独立跑绿，但四处变异中有三处+均为绿灯，覆盖缺口明确（其中一处是本次 FAIL 的直接漏检）。**

亲跑（逐文件、全新临时目录）：
- `test_irl2_reproduction_bundle.py` → 25 passed
- `test_irl2_reproduction_api.py` → 16 passed
- `test_irl2_reproduction_static_gates.py` → 13 passed（含 R `parse()` 8 profile 语法闸）
- 回归：`test_w6_openapi_export.py` 15 passed；`test_scan_dynamic_sql.py`+`test_216_entrypoint_coverage.py` 33 passed；`test_r67_stat_fixes.py`+`test_r7_final_export.py`+`test_product_audit_synthesis_report.py` 29 passed。

变异自证（在 `D:/rf-irl-scratch/t2/A/review/mut/` 的副本上做，每处跑三份测试）：

| # | 变异 | 结果 | 判定 |
|---|---|---|---|
| M1 | 缺 `data_sha256` 的运行被当作 `verified` | 54 passed（绿）；同 run 在 `VERIFIED_PROFILES` 登记后从 `r_starter` 变 `reproducible_pilot` | **覆盖缺口**：无用例覆盖 `digest_absent` |
| M2 | 模板 `test="adhoc"` → `"knha"` | 54 passed（绿）；低异质用例参考 se 从 0.288675 变 0.005774 | **覆盖缺口**：无用例钉 R 模板 `test=` 字面量 |
| M3 | README 塞入 `C:\Users\reviewer\secret` | 54 passed（绿）；生成包中确实出现该路径 | **覆盖缺口**：无“包内无绝对路径”扫描 |
| M4 | `pilot_result.json` 丢 `warnings` | 54 passed（绿） | **覆盖缺口**：无“逐字保留”断言 |
| M4b | `pilot_result.json` 浮点保留 6 位 | 54 passed（绿）；`ci_analysis_low 0.757931` vs 原 `0.7579311441248351` | **覆盖缺口**（同上） |
| M5 | 正对照：`snapshot_digest` 直接回显存储摘要 | `test_verified_profile_promotes_only_complete_runs` **变红** | 测试非全空转 |
| M6 | 最小修：`_tau2_estimator(...).get(model,"not_applicable")` | GLS/多层 `build_plan` 通过；GLS `/reproduction`、`/bundle` 均 200 | 证实 FAIL-1 的根因与修法 |

其他测试质量问题：`test_irl2_reproduction_static_gates.py:148` 有一句 `assert … or True`（恒真），属无效断言；`test_complex_model_family_is_data_only` 用手改 `model_scope` 但保留基础 spec 的 `model="random_reml"`，绕开了真实 GLS/多层 spec 形状（无 `model` 键），因此漏掉 FAIL-1。

---

## 发现清单

### FAIL

1. **复杂模型（GLS / 多层 REML）的 `data_only` 包整体 500。**
   `coscreen/reproduction.py:683-685` 的 `_tau2_estimator` 对 `None` 直接下标；`build_plan` 在 `:725` 调用它。真实 GLS spec 无 `model` 键 → `KeyError: None`；HTTP `/reproduction` 与 `/bundle` 均 500。多层 REML 同因。
   最小修法：`_tau2_estimator` 改为 `.get(model, "not_applicable")`（complex 分支同理处理 `design.measure` 等空值），并在 `test_irl2_reproduction_bundle.py` 增一例用真实 GLS/多层 spec 形状（无 `model`/`comparison`）生成包并断言 `data_only` + 200。

### 须修

2. **损坏运行在回放路径 500。** `custom_backend/main.py:6660` 直接 `(run.get("input_snapshot") or {}).get(...)`，当 `input_snapshot` 是不可解析字符串时 `AttributeError`。最小修法：该分支先 `isinstance(..., dict)`，否则抛与复算端点同码的 409 `analysis_run_input_unreadable`。
3. **效应行数值损坏时复算端点 500。** `coscreen/reproduction.py:475-478`（`_analysis_effect`/`_analysis_rows:613`）未校验 `float()` 失败；`assess_run` 已判 `partial` 但仍渲染 CSV。最小修法：`assess_run` 对 `_effect_scalars_ok` 失败的行记 `unreadable_effects`，`build_plan` 据此抛 `ReproductionUnavailable`（409），或渲染前逐行 `try/except` 转 422/409。
4. **R 模板展示列误用 exp。** `coscreen/reproduction.py:972-1002`：`display_value()` 只应按 `item ∈ {pooled, ci_low, ci_high, pi_low, pi_high}` 变换，`se/tau2/q/q_df/q_p/i2_percent/n_studies` 应原样。最小修法：`add_row` 增加 `transform` 参数或按 `item` 白名单判断。
5. **`test_irl2_reproduction_static_gates.py:148` 恒真断言。** 删除 `or True`，改为断言 `run_id` 为形参（非 kwonly）。
6. **测试覆盖缺口（四处变异全绿）**：`digest_absent` 无用例；R 模板 `test="adhoc"` 无字面量钉；包内绝对路径无扫描；`pilot_result.json` 逐字/数值保真无断言。最小修法：各补 1 例（见上表 M1–M4b）。

### 建议

7. 预览 `files` 与 manifest 不一致：`custom_backend/reproduction_api.py:106` 返回 `plan["files"]`，不含后加入的 `README.md`（`reproduction.py:1403` 早于 `:1406` 追加 README）。最小修法：在 `plan["files"]` 构造后再并入 README 条目，或 README 单独列 `support` 角色。
8. `data_dictionary.csv` 只描述 3/40 个 `source_inputs.csv` 列（`reproduction.py:564` 起）。最小修法：按 `_SOURCE_HEADER` 补齐逐列行。
9. `manifest.json` 的 `task.task_id` 由任务名派生（如 `复审合成任务-9b69`），与 DESIGN §4.2.3“不含任务文件名、只有不透明键”冲突。最小修法：manifest 只留 `run_id`/`snapshot_hash`，或主控裁定该字段按“不透明串”豁免。
10. README 称 manifest“列出包括自己在内的每个文件”，但 manifest 不列自身（`reproduction.py:1231` 附近文案）。最小修法：改为“列出除 manifest 自身外的每个文件”。
11. `sessionInfo.txt` 用 `md5sum`（`reproduction.py:1098`），DESIGN 要求 sha256；`run_analysis.R` 未读 `specification.json`（DESIGN §4.3 第 2 步）。建议在 T2-B 一并统一并在 README 明示。
12. `build_bundle` 的路径守卫接受 `C:/evil.txt` / `c:\evil.txt`（只查 `..` 与前导 `/`）；文件名全为常量，当前不可利用，建议加驱动器/冒号拒绝。
13. README 未写必需的 metafor 版本（只写“requires metafor”）；验证环境仅 verified 时输出。建议 r_starter 也写明“已测试 metafor 5.0-1”。

---

## 亲跑命令与结果摘要

- 测试（cwd=`D:/rf-irl-rev2`，独立 TEMP/TMP/COBOOKSHELF_DATA_DIR）：bundle 25P / api 16P / static 13P；w6_openapi 15P；scan_dynamic_sql+entrypoint_coverage 33P；r67+r7_final_export+product_audit_synthesis 29P。0 fail / 0 error。
- 真实包：`mkbag.py`（HTTP 造 4 研究 OR/PM/HKSJ + 3 研究 MD/REML）→ 9 条目、两次下载仅 `manifest.json` 不同（`generated_at`）→ 解压后 `Rscript run_analysis.R` 退出码 0，三份输出齐全，8 项比较全 `true`。
- 中文：`中文 目录/` 下同样退出码 0；中文 `study_id` 读入非空、比较全 `true`。
- 边界：2001 行 → 413（`limit_effects/total_effects`）；16 MB → 413（`limit_bytes/total_bytes`）；语言 `python` → 400。
- GitNexus：`impact analysis_synthesis` / `analysis_synthesis_report` 均 0 直接调用方、LOW；`detect-changes -s compare -b 3083689` 报 9 文件/9 符号/4 流程/medium（行号偏移假象，已用 AST 语句集核对确认语义未变）。
- 只读纪律：`D:/rf-irl-rev2` 全程 `git status --porcelain` 为空、HEAD=`00204bc`；所有变异/R 运行都在 `D:/rf-irl-scratch/t2/A/review/` 副本中。

## 未覆盖范围

- 未在 Linux/macOS 验证 locale 候选列表。
- 未做逐项数值 A4 对照（属 T2-B，本阶段不要求）；R 校验限于 `comparison.csv` 自比较。
- 未验证团队任务中“共享 run（rob_shared_api）”路径（该路径不在 T2-A 范围）。
- 未测 2000 行边界内的最大包与 8 MiB 边界的精确临界值。
- 前端接入（A3）不在本阶段。

VERDICT: FAIL
