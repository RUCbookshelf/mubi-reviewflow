# T2-FINAL 异构终审（独立复审者，只读检出 `D:/rf-irl-rev2d` detached @`91392b2`）

复审者与作者（T2-A/B/C/D 执行者）非同一模型上下文；未采信作者自述，以下结论全部来自本机实测。
时间：2026-11-24（硬限 75 分钟内，第 50 分钟已落盘 `NOTES.md`）。磁盘 D 60 GiB 可用，未触停线。
环境：Python `E:/rf216-scratch/validation-venv312`（3.12.13，`-X utf8 -I -B`）；R `D:/R-4.6.1/bin/Rscript.exe`（4.6.1 / metafor 5.0.1）；未安装任何包。

**VERDICT: PASS-with-notes**

判定理由：九项逐一实测全部通过——隐私（自扫 0 命中、双任务字节恒等复现成功）、数值（12 组自造数据三方比对、独立 base-R 推导最坏 5.8e-13）、晋升诚实性（14 条逐项同形状绑定）、证据重生成（17/17 数值一致）、只读/安全/行尾/禁改项均净。唯一「应修」是一条**测试缺口**（回放冻结语义无回归钉），不是产品缺陷——已用行为探针证实当前实现正确，但无用例防回归。另有两条建议级观察。无「必须修」。

---

## 1. 隐私（06 §2）—— 已实测，通过

**方法**：不走作者测试，自建探针 `FINAL-REVIEW/probe_privacy.py`（TestClient 产品路径：POST /api/tasks → `save_effect` → POST analysis/runs → GET bundle）。任务名 `绝密樱花项目 蓝鲸第七试验组`；账号 `finalprobe7k@e.dev`；新令牌。

- **逐成员逐字节扫描**（9 个成员 × 原始字节 + UTF-8 解码 + UTF-16LE 解码）：任务名全形/去空格紧凑/逐段（≥2 字）/slug 形式 / sha256-sha1-md5 截断（8/12/16/32/全长）共 ~70 个派生体，加 用户名、邮箱、完整 Bearer 令牌、cwd、`~`、`16073`、正则 `[A-Za-z]:[\\/]`、`(?i)c:\\users|c:/users|/users/|/home/`、`(?i)authorization|bearer\s` → **0 命中**。
- **双任务同数据字节恒等**：自造 `绝密樱花项目 蓝鲸第七试验组` 与 `公开冬瓜档案 第二批观察记录` 两任务、完全相同数据，各自下载。掩码（run_id/任意 UUID/ISO 时间戳含 `+00:00`/64-hex 摘要）后 **9 个成员逐字节相同**（`probe_identity.py`，first-pass 我的掩码漏了 `+00:00` 格式，修正后复现）。
- **ZIP 形态**：全 STORED（compress_type=0）、条目时间恒 (1980,1,1,0,0,0)、成员集合固定 9 个、`Content-Disposition` 只含 run_id。
- **接口响应中的任务标识**：实测预览响应**连任务名都不含**（只有 run_id、snapshot_hash、analysis 规格、support_level、verification）。我的判断：**允许**在预览（已鉴权、参与者可见的 UI 上下文）出现任务标识——这是 UI 定位所需；实现选择更保守的口径（连预览也不放任务名，包内更无），合理且自洽。`manifest.json` 无 `task` 对象、`specification.run` 只留 7 个非任务键（D2-27 落实，`test_bundle_contains_no_task_level_identifier_keys` 在亲跑中绿）。

## 2. 包的确定性与边界 —— 已实测（部分依赖用例绿），通过

- 同一运行连续两次下载 ZIP：`probe_privacy.py` 实测两次下载的差异**仅 manifest.json 的 `generated_at`**（我掩掉该字段后逐字节相同；这正是 D2-27 设计的已知差异源，其余 8 成员原始字节全同）。
- STORED / 固定时间戳 / 路径字典序：由我的扫描实测 + `test_entries_sorted_and_stored_with_fixed_time` 绿钉住。
- 2000 行 / 8 MiB 边界：`test_exactly_max_effects_is_downloadable`（恰 2000 行可下载）、`test_bundle_over_size_limit_is_structured_413`（超限 413 + `limit_bytes/total_bytes`、非 ZIP content-type）、`test_limit_boundary_is_inclusive`（打包器层恰等于上限通过）、`test_default_limit_boundary_around_eight_mebibytes` —— 亲跑全绿。
- 成员集合固定且角色清楚：9 个文件名常量（README/analysis_input/data_dictionary/manifest/pilot_result/run_analysis.R/selection/source_inputs/specification）；**变异 M6（把 data_dictionary.csv 改名）→ `test_required_files_and_roles` 红**，证明成员集合被钉住。
- 未独立重造 2000 行包（用例已覆盖，标注为依赖用例绿）。

## 3. R 脚本与产品数值口径（心脏）—— 已实测，通过

**方法**：完全独立推导，不用作者的对照台。`probe_numeric.py` 用**自造数据**（非作者夹具值）走产品路径造 12 组运行 → 提取包 → 跑包内 `run_analysis.R`；同时用我自己的 base-R 实现（`mine.R`，**不加载 metafor**，PM 用估记方程 uniroot、REML 用 profile 得分函数 uniroot、HKSJ/PI 手写）重算；再读保存的 `pilot_result.json`。三方比对（每项相对差）：

| 组（自造数据） | 模型/区间 | k | mine↔ship 最坏 | mine↔saved 最坏 | ship↔saved 最坏 |
|---|---|---|---|---|---|
| MD6 | fixed/normal | 6 | 0（逐位） | 0 | 0 |
| MD6 | DL(DS²)/normal | 6 | 4.8e-16 | 0 | 0 |
| MD6 | PM/normal | 6 | 0 | τ² 1.03e-8, ci_low 1.79e-8 | 同左 |
| MD6 | REML/normal | 6 | ci_low 5.77e-13 | ci_low 2.00e-8 | 同左 |
| MD6 | DL/hksj | 6 | hksj_scale 2.1e-16 | 3.1e-15 | 同左 |
| MD-hetero（自造 s2=1.2137） | DL/hksj | 5 | **s2/scale/se/pi_spread ≤1.8e-16** | 0 | ≤2e-16 |
| OR 零格（自造含 0 格） | DL/hksj | 3 | 6.2e-16 | 0 | 3.2e-16 |
| OR 零格 | PM/normal | 3 | 4.9e-16 | τ² 2.60e-8 | 同左 |
| RR 零格 | REML/normal | 3 | 0 | 0 | 0 |
| OR 无零格 | DL/hksj | 3 | 0 | 0 | 0 |
| SMD 精确 J | REML/normal | 3 | 0 | 0 | 0 |
| SMD 近似 J | REML/normal | 3 | 0 | ci_low 1.55e-14 | 同左 |

- **全局最坏**：mine↔ship **5.77e-13**（REML ci_low）；mine↔saved **2.60e-8**（PM τ² 根迭代差；容差档 estimator_root=1e-5，余量 ~380×）。全部在申报容差内，无「放宽容差过关」痕迹。
- **HKSJ/PI 口径独立确认**：高异质组 s2=1.2137>1 时 scale=1.1017、`se=se·scale`、`pi_spread=qt(.975,k−2)·sqrt(τ²+se_缩放²)` 与包脚本逐位一致（≤1.8e-16）——模板 `se_unscaled/hksj_s2/hksj_scale/pi_spread` 四列落盘且进入判定。
- **效应量层从原始数据独立重推**：OR 零格 +0.5 仅当有零格（`to="only0"` 语义，9.5e-16）；RR 用**校正后分母** `a2+b2` 与 `b2/(a2·n_t)+d2/(c2·n_c)`（逐位）；SMD 精确 J=Γ(df/2)/(√(df/2)Γ((df−1)/2)) + LS2 方差（1.7e-15）；近似 J=1−3/(4df−1)（逐位）。乘积层与汇总层全部对上。
- **容差单一事实源**：R 模板无本地数值常量，`__TOLERANCE_BLOCK__` 占位符由 Python `TOLERANCE_PROFILES` 渲染（`_tolerance_block`），PM/REML 的 PI 归 estimator_root(1e-5) 有实测依据（pm-normal pi_low 实测差 9.6e-7→余量 10.4×，`TestPMPredictionIntervalMargin` 亲跑绿）。q_p 在 3.95e-59 量级时 mine↔saved 相对差 1.2e-14，浮点尾数噪声，不敏感。

## 4. 「可复现」标签诚实性 —— 已实测（脚本审计 + 用例绿），通过

自写审计脚本逐条核对 14 条 `VERIFIED_PROFILES`：

- 每条键 `(algorithm, measure, model, ci_method, script, zero_cell_correction, smd_j)` 与其引用证据文件的 `measure/model/ci_method/shape` **逐项相等**（14/14）；无跨形状引用、无重复键。
- 证据全部 `status=passed`、`summary.passed=true`；环境 R 4.6.1 / metafor 5.0.1 / `reviewflow.reproduction.r.v1` 逐条一致；**申报 max_rel ≥ 证据实测 max_rel**（无虚报）。
- 近似 J 的 SMD（条目 9）绑 `smd-approx-reml.json`；无零格 OR/RR（条目 12/14）各绑自身证据（`or-no-zero-cell-dl-hksj`、`rr-no-zero-cell-reml-normal`）——T2-X3/D2-24 落实。`promoted` 标记与晋升表一致（`test_index_sha256_matches_files_on_disk` 绿）。
- `index.json` 逐文件 sha256 与磁盘字节自算比对：**0 mismatch**（17 份）。
- 降档路径（依赖用例绿 + 代码读）：方向未知、`data_sha256` 缺失/不符、复杂模型 GLS/多层、缺版本 → 各自 `r_starter`/`data_only`/`unavailable`，`verification.status=not_verified` 且给原因码；s2>1 高异质样本 `dl-hksj-hetero.json` 以 `promoted=false` 保留判别力。

## 5. 只读与安全 —— 已实测（大部分）+ 用例绿，通过

- 两个端点：`reproduction_api.py` 全文只 `load_analysis_run` + 纯函数 build；无写库调用（模块文档明示首期不记下载审计）。
- 归属/隔离/错误语义：`run_id` 他人任务 404、非参与者 **403**（`test_non_participant_cannot_read` 精确断言）、范围不符 409、损坏快照/结果/specification 均 409 结构化信封、语言 400、413 —— 亲跑 api 26P 全绿。未每条自造复现（标注）。
- `custom_backend/main.py` 旧路径：diff 相对基线仅 `_saved_synthesis_run` 新增 + `run_id` 分支 + 旧重算路径整体包进 `else`（−17 行逐行核对，全部在 else 分支中保留）；不带 run_id 的行为保持。
- 三个 CRITICAL：`coscreen/analysis_storage.py`、`coscreen/analysis_audit_report.py` 相对基线 `git diff` 为 **空**；`_screener_db` 未改动（diff 无该函数）；静态闸 `test_audit_response_not_imported_by_new_endpoints` 绿。
- 依赖：新模块 import 仅 stdlib（csv/hashlib/io/json/math/zipfile/platform/shutil/subprocess/tempfile/argparse/…）+ 既有 coscreen/fastapi；R 侧模板 `requireNamespace("metafor")` 硬检查、README 明示 "requires metafor (tested with 5.0-1)" —— 依赖如实声明；装好 R+metafor 后离线可跑（本机全程离线实跑）。

## 6. 响应语义 —— 已实测（verified 侧）+ 用例绿，通过

- 实测 `MD/random`：`verification` 是对象、`status=verified`、`support_level=reproducible_pilot`、`shape={zero_cell_correction:n/a, smd_j:n/a}`、`shape_reason=null`、`unreproducible_reasons=[]`、`evidence_ref/tolerance_profile/max_relative_difference/environment` 齐全 —— 无自相矛盾。
- 未晋升/数据侧（RR+fixed、RD、空效应行）的 `status=not_verified` + `shape` 常在 + 原因码：`VerificationShapeTests` 5 例 + api `test_preview_shape_is_present_even_when_not_verified` 亲跑绿（此侧未亲自 HTTP 实测，标注）。
- 小观察：`evidence_ref` 暴露仓库内路径 `build/tests/fixtures/irl2/...json`（仅 verified 时）——对新前端可用，无安全问题；建议级。

## 7. 证据可复现 —— 已实测，通过

- 用仓库 `build/tests/irl2_make_evidence.py`（`--repo`/`--out` 参数化，`--out` 指向草稿区已存在目录）在临时目录重生成：**17/17 份证据数值逐键一致**（忽略 run_id/snapshot_hash/generated_at/support_level/promoted 六个 ephemeral 键后 deep-diff 零差异；唯一差异是重生成 index.json 里的 sha256，它们与重生成文件自洽——因为证据文件本身含 ephemeral 字段，属预期）。
- 工具无写死盘符（`test_make_evidence_tool_is_committed_and_path_parameterized` 绿 + 我 grep 无 `D:/` 字面量）。

## 8. 测试质量 —— 已实测，通过（一处缺口见「应修」）

亲跑（逐文件、全新临时目录、真实 R，cwd=干净 run/ 副本）：

| 文件 | 结果 |
|---|---|
| test_irl2_reproduction_api.py | **26 passed** |
| test_irl2_reproduction_bundle.py | **41 passed** |
| test_irl2_reproduction_static_gates.py | **20 passed** |
| test_irl2_acceptance_matrix.py | **9 passed** |
| test_irl2_r_reproduction.py | **23 passed** |
| test_irl2_r_evidence.py | **15 passed** |
| test_w6_openapi_export.py | **15 passed** |

**自造变异（作者 A/B/C/D 均未做过；在 `mut/` 副本上，跑后还原）：**

| # | 变异 | 目标 | 结果 |
|---|---|---|---|
| M1 | README 模板注入 `- Task reference: {plan['task_id']}`（任务名逐字进包） | api 套件 | **红（3 failed）**：`test_bundle_never_leaks_a_chinese_task_name` + 双任务恒等用例拦截 |
| M2 | 打包器 `ZIP_STORED` → `ZIP_DEFLATED`（两处全改；首跑只改 1 处被 `info.compress_type` 第二处救回——修正后全改） | bundle 套件 | **红**：`test_entries_sorted_and_stored_with_fixed_time` |
| M3 | R 模板 q_p 方向翻转（`lower.tail=FALSE` 删） | r_reproduction 套件 | **红（11 failed）** |
| M4 | rebuild 近似 J 常数 `4*df-1` → `4*df+1` | r_evidence 套件 | **红**：`test_evidence_can_be_regenerated_and_matches_numerically` |
| M5 | **report 回放改重算当前库**（`dict(run["result"])` → `synthesize(...)`） | api 套件 | **绿（26 passed）—— 测试缺口**；行为探针证实：改库后回放，净版字节不变、变异版字节改变（38334 vs 38333），变异确实施效 |
| M6 | 包成员 `data_dictionary.csv` 改名 | bundle 套件 | **红**：`test_required_files_and_roles` |

5/6 有用例变红；M5 全绿即为缺口（详见发现清单）。

## 9. 改动范围、行尾、禁改项 —— 已实测，通过

- 改动清单（相对 3083689）：34 文件 +14405/−19 —— `coscreen/reproduction*.py`(3 新)、`custom_backend/reproduction_api.py`(新)、`custom_backend/main.py`(+9/−… 局部)、docs(API_REFERENCE+6、openapi.json+178)、build/tests(irl2 系列 + 夹具 + 工具)。
- 行尾（`git ls-files --eol`，规程 §10 方法）：全部新文件 `i/lf w/lf`；`custom_backend/main.py` 仍 `i/mixed w/mixed`（无整文件翻动）；openapi.json/API_REFERENCE `i/lf w/lf`。
- `build/data/`、前端、8613 未触碰；未发现迁移（首期零迁移成立）；OpenAPI 与路由一致（`test_w6_openapi_export` + 新 178 行含 reproduction 端点，绿）。

---

## 新发现

### 必须修
无。

### 应修
1. **回放「冻结」语义没有回归用例（变异 M5 全绿）。** `custom_backend/main.py` 的 `/analysis/report?run_id=` 与 `/analysis/synthesis?run_id=` 承诺「只读回放、不重算、不按当前库补历史」（`_saved_synthesis_run` 文档字符串），但全部现有用例都在「保存后库未变」的场景下验证，重算与保存值恰好相等，无法区分两种实现。变异把回放改成 `synthesize(...)` 后 **api 套件 26 例全绿**；字节级探针证实行为已改变（保存运行 → 修改效应 → 回放旧 run_id：净版响应字节 38334 不变，变异版 38333 变化）。复现：对 `custom_backend/main.py:6659`（report 回放处 `result = dict(run["result"])`）做上述替换，跑 `test_irl2_reproduction_api.py`。最小修法：在该文件补一例「保存运行 → `save_effect` 改值 → GET report?run_id= → 断言 pooled/CI 与保存值逐字相等（且与当前库重算值不等）」，同时对 `/analysis/synthesis` 同型补一例。

### 建议
2. **README 泄漏扫描只在 HTTP 层有一道防线。** `test_bundle_never_leaks_a_chinese_task_name` 位于 `test_irl2_reproduction_api.py:555`（M1 变异对该文件红、对 bundle 套件绿——bundle 套件工作在 plan 层、不带任务名）。防线有效但单一，建议在 bundle 合同层加一条不依赖 HTTP 的对称字节扫描（任务名经 build_plan 传入即可），防未来重构挪走 HTTP 用例。
3. **预览响应的 `evidence_ref` 暴露仓库内相对路径**（`build/tests/fixtures/irl2/…json`，仅 verified 时）。无安全问题，但把仓库布局信息带给前端/用户；可改为仅文件名。

## 未验证到的范围
- 团队角色矩阵（owner/coder/只读成员跨库隔离）只依赖既有用例绿，未自造跨成员探针。
- 未晋升形状（RR+fixed/RD/空效应行）的 HTTP 预览未亲自实测（依赖 VerificationShapeTests 5 例 + api 预览用例绿）。
- 2000 行 / 8 MiB 边界未独立重造数据包（依赖 4 条边界用例绿 + 打包器层变异 M6/STORED 钉）。
- 单一 R 环境（Windows ucrt / R 4.6.1 / metafor 5.0.1）；Linux/macOS locale 候选、其他 R 版本未测。
- GLS / 多层 REML 的数值复算（本期 `data_only`，无数值承诺）。
- GitNexus `impact/detect-changes` 未跑（复审只读未编辑符号、未提交；改动面以 `git diff` 源码级核对代替，且新模块不在基线索引内）。
- 双任务恒等里的掩码含 64-hex 摘要：若某成员内容仅差在掩码覆盖不到的非 hex、非时间戳、非 UUID 字节且与任务名无关的派生（理论上仅剩 run_id 派生的 hex 与时间戳），掩码已覆盖；未对掩码规则做对抗性完备性证明。

## 亲跑命令摘要
```bash
# 测试（cwd=D:/rf-irl-scratch/t2/FINAL-REVIEW/run，全新临时目录）
TEMP=$d TMP=$d COBOOKSHELF_DATA_DIR=$d REVIEWFLOW_RSCRIPT=D:/R-4.6.1/bin/Rscript.exe \
  E:/rf216-scratch/validation-venv312/Scripts/python.exe -X utf8 -I -B -m pytest build/tests/<file>.py -q -p no:cacheprovider
# 证据重生成
... build/tests/irl2_make_evidence.py --repo . --out D:/rf-irl-scratch/t2/FINAL-REVIEW/tmp/evidence_regen
# 独立三方数值
E:/.../python.exe -X utf8 -I -B D:/rf-irl-scratch/t2/FINAL-REVIEW/probe_numeric.py <run副本> <tmp> D:/R-4.6.1/bin/Rscript.exe   # mine.R = 独立 base-R
# 隐私/恒等/回放探针
... probe_privacy.py / probe_identity.py / m5probe.py（各用独立临时数据目录）
```
探针脚本保留于 `D:/rf-irl-scratch/t2/FINAL-REVIEW/`（probe_privacy.py、probe_identity.py、probe_numeric.py、mine.R、m5probe.py）；证据重生成日志摘要已在 §7 记录（17/17 written，逐份 max_rel 见重生成 stdout，已摘录于本报告）。

**清理**：删除 `D:/rf-irl-scratch/t2/FINAL-REVIEW/{mut,run,tmp}` 全部变异副本、运行副本与一次性临时目录（清理前 D 盘余量 ~60 GiB，清理后见最终消息）；保留 REVIEW.md、NOTES.md、上述探针脚本与 evgen.log。
