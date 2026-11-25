# INT-C0｜修掉任务 1 测试整目录单进程合跑时的注册限流 429 — 交付报告

工作树 `E:/rf-irl-wt/int-c`，分支 `feature/irl-int-tests-register-limit`，起点 `984a1c1`
（开工核对：`git log --oneline -1` = `984a1c1`、`git status --porcelain` 空）。
临时目录 `E:/rf-irl-tmp/intc/`。**只改 `build/tests/`，产品代码零改动。**

## 1. 方案选择：(a) 注册前复位 register 限流桶

先读 `custom_backend/security.py`：

- `login_limiter = RateLimiter(max_events=5, window_seconds=60.0)`；
- `check(key)` 原子占位（放行时把本次时刻写进桶；拒绝时返回 retry_after）；
- `refund(key)` 只退**本次**那一条占位；
- `reset(key)` 是 `self._events.pop(key, None)`——**只弹掉该对端的一个桶，无其它副作用**，
  不触碰其它 key、不修改限流器配置、不写盘；
- `rate_limit_key("register", host, None)` → `"register:<host>"`，XFF 不参与。

实测确认 TestClient 的对端 host 就是 `testclient`：

```
POST /api/auth/register → 200
rate_limit_key("register", "testclient", None) → "register:testclient"
login_limiter._events keys → ['register:testclient']
```

因此选 **(a)**：最小改动、仍走真实注册端点（保留注册响应体/令牌/校验路径的真实性），
且仓库已有完全同构先例 `build/tests/test_r7_g01_bcrypt.py:36,100`
（`_REGISTER_PEER_KEY = rate_limit_key("register", "testclient", None)` +
注册前 `login_limiter.reset(_REGISTER_PEER_KEY)`）。未选 (b) 的理由：改为直调
`auth_mod.create_user` 会绕过注册端点的限流/校验/令牌签发路径，等于把被测行为
换成另一条代码路径；本任务的问题是**测试间共享进程级限流桶**，不是端点不可用。

## 2. 逐文件改法

统一的模块级辅助（五份文件各自内联同一份，与 `test_r7_g01_bcrypt.py` 的单文件惯例一致）：

```python
from custom_backend.security import login_limiter, rate_limit_key  # noqa: E402

_REGISTER_PEER_KEY = rate_limit_key("register", "testclient", None)


def _reset_register_limit() -> None:
    login_limiter.reset(_REGISTER_PEER_KEY)
```

| 文件 | 辅助定义行 | 调用点行 | 调用位置 |
|---|---|---|---|
| `build/tests/test_irl_corrections_commands.py` | 49 | 74 | `Helpers.setUpClass`（注册前） |
| `build/tests/test_irl_active_views.py` | 81 | 152 | `Helpers.setUpClass`（`_SHARED` 首次注册前） |
| `build/tests/test_irl_identity_occurrences.py` | 51 | 80 | `IdentityHelpers.setUpClass`（注册前） |
| `build/tests/test_irl_field_provenance.py` | 43 | 87 | `Helpers.setUpClass`（注册前） |
| `build/tests/test_irl_remediation_round.py` | 56 | 91 | `Helpers.setUpClass`（首次注册前） |

注：`test_irl_identity_occurrences.py` 的 `IdentityHelpers` 被 5 个子类继承，每类各跑一次
`setUpClass` → 该文件自身就注册 5 次；只靠别的文件复位不足以覆盖它（见 §5 因果验证）。

## 3. 顺带：`test_irl_field_provenance_team.py` 环境变量自设自恢复

- 删掉模块级 `os.environ["REVIEWFLOW_MODE"] = "server"`（第 31 行，不恢复）；
- `TeamFieldProvenanceTests.setUpClass` 首行加
  `cls.enterClassContext(mock.patch.dict(os.environ, {"REVIEWFLOW_MODE": "server"}))`（第 74 行）；
- `from unittest import mock` 导入；头注「运行」一行改为不需要外部环境变量；
- 断言零改动。

**不设环境变量单跑：3 passed。**

## 4. 全仓扫描：`grep -rn "auth/register" build/tests`

33 个文件引用 `auth/register`。逐个看是否有 `login_limiter.reset` / `rate_limit_key`：

| 类别 | 文件 | 处理 |
|---|---|---|
| 任务 1（本任务修） | `test_irl_corrections_commands.py`、`test_irl_active_views.py`、`test_irl_identity_occurrences.py`、`test_irl_field_provenance.py`、`test_irl_remediation_round.py` | 已加复位 |
| 基线已有复位惯例 | `test_r7_g01_bcrypt.py`（`login_limiter.reset` + `rate_limit_key`）、`test_r8b_fl7_ratelimit.py`（`rate_limit_key`，测限流本身）、`test_2_1_5_auth_remember_reset.py`（`_reset_limiter`） | 不动 |
| 基线既有文件（非 `test_irl*`） | `report_evidence_prep.py`、`test_2_1_5_ai_formats.py`、`test_2_1_5_g5_merge_rules.py`、`test_2_1_5_review67_backend_lows.py`、`test_2_1_5_sec29_write_guard.py`、`test_2_1_5_sec29b_write_paths.py`、`test_2_1_5_task_delete.py`、`test_ai_suggest.py`、`test_collaboration_hardening.py`、`test_dedup_key_len_g02.py`、`test_import_review_actions.py`、`test_pdf_fetch_api.py`、`test_product_audit_report_validation.py`、`test_r10_u6_contract.py`、`test_r15_round_maybe_prep.py`、`test_r7_authsec_regression.py`、`test_r7_final_auth.py`、`test_r7_lastfix_api.py`、`test_r7_lastfix_svm.py`、`test_r7_luna_delete_race.py`、`test_r7_luna_lock_precheck.py`、`test_report_evidence.py`、`test_trace_migration_shapes.py`、`test_upload_security_regression.py`、`test_ux_frontend_review_fixes.py`、`test_w6_openapi_export.py` | **按规程不动**（基线既有） |
| 浏览器脚本（`.cjs`） | `test_r10_u3_mobile_browser.cjs` 等 | 不属 pytest 套件，不在本任务范围 |

**任务 2 / 3 的文件**：`grep` 结果里没有 `test_irl*` 之外的新任务文件引用
`auth/register`（任务 2/3 的测试目录不在本工作树或未使用该端点），故无需额外处理。

结论：除本任务 1 的五个文件外，仓库内**没有**「新测试文件在夹具里走 HTTP
`auth/register` 且未复位」的实例；其余引用全部是基线既有文件（按规程不动）。

## 5. 验收

### 5.1 整目录、单进程、不设环境变量（本工作树最终状态）

```
E:/rf216-scratch/validation-venv312/Scripts/python.exe -X utf8 -I -B \
  -m pytest build/tests/test_irl_*.py -q -p no:cacheprovider
（TEMP/TMP/COBOOKSHELF_DATA_DIR = E:/rf-irl-tmp/intc/whole2）
```

最终一行见 §7（修正格式后的最终跑）。此前同口径的逐文件/整目录结果：

- 修复前（主控日志 `E:/rf-irl-tmp/coord/intm/whole.log`）：`435 passed, 12 errors, 55 subtests passed`
  —— 12 个 error 全是 `test_irl_identity_occurrences.py::ReviewRegressionTests` setup 的
  `assert 429 == 200`（注册限流），与任务书描述一致。
- 修复后整目录：**447 passed, 55 subtests passed, 0 failed / 0 error**。

### 5.2 改过的每个文件逐文件单跑

| 文件 | 结果 |
|---|---|
| `test_irl_active_views.py` | 20 passed, 2 subtests |
| `test_irl_corrections_commands.py` | 14 passed |
| `test_irl_identity_occurrences.py` | 24 passed |
| `test_irl_field_provenance.py` | 29 passed |
| `test_irl_remediation_round.py` | 20 passed |
| `test_irl_field_provenance_team.py`（不设环境变量） | 3 passed |

### 5.3 加压对照（证明修的是限流，不是别的）

第一版把**两个「有复位」文件的复位去掉**后整目录重跑 → 仍 447 passed：因为这两个
文件的复位点不在同一分钟内与其余注册点叠加，**60 秒滑动窗口把累积冲掉了**，不构成
有效对照（如实记录，不掩饰）。

改用确定性对照：去掉 `test_irl_identity_occurrences.py` 与
`test_irl_corrections_commands.py` 两处的 `_reset_register_limit()`（其余三个文件保留），
两文件同一进程连续跑：

```
pytest build/tests/test_irl_identity_occurrences.py \
       build/tests/test_irl_corrections_commands.py -q
→ 24 passed, 14 errors（日志中 28 处 429）
```

即：**去掉复位就重新出现 429**；加回复位则本条 §5.1 全绿。因果链确认（`identity` 自身
5 个子类各注册一次 + `corrections_commands` 1 次 = 6 次 > 5 次/分钟）。

## 6. 行尾与提交

- 六个改动文件 `git ls-files --eol`：`i/lf w/lf`（编辑过程中曾因写入工具落 CRLF，
  已逐文件按字节归一回 LF 并复验）。
- `git status --porcelain` 提交后为空；不 push；不改写已有提交；产品代码零改动
  （`git diff --stat` 只含 `build/tests/`）。

## 7. 最终结果与提交

- 提交：**`020ab35`**（在 `984a1c1` 之上新增，未改写已有提交；不 push）
- 改动文件（6 个，全部 `build/tests/`，产品代码 `git diff --stat -- custom_backend/ coscreen/` 为空）：
  `test_irl_active_views.py`、`test_irl_corrections_commands.py`、
  `test_irl_field_provenance.py`、`test_irl_field_provenance_team.py`、
  `test_irl_identity_occurrences.py`、`test_irl_remediation_round.py`
- 整目录、单进程、不设环境变量最终一行：

```
447 passed, 55 subtests passed in 903.67s (0:15:03)
```

（0 failed / 0 error；修复前同口径为 `435 passed, 12 errors, 55 subtests passed`。）

- 加压对照：去掉 identity 与 corrections_commands 两处复位后，两文件同进程跑
  → `24 passed, 14 errors`（28 处 429）；加回后全绿。

## 清理

删除 `E:/rf-irl-tmp/intc/` 下：`probe`、`fpt`、`one_*`（5 个）、`p_*`（5 个）、
`whole1`、`whole2`、`press1`–`press3`、`piece1`、`piece2`、`whole1.log`、`whole2.log`、
`press1.log`–`press3.log`。
保留：本 `REPORT.md`。

