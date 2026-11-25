# 任务 1 · B4b-2 整改差额复审（复审者 g-flash）

结论（第一行）：**PASS-with-notes**

复审对象：`feature/irl-1e-cross-stage` HEAD **`b1804ef`**；作者侧提交 `3f65095` → `53e20dc`（g-flash 首轮）→ `73f5efe`（oc-ds 整改 R1）→ `928860d`（oc-ds 续作）；`fb9588c`/`b1804ef` 为主控合并（并入 B4a 整改 R2 主线 `fc855ac`，其产品改动不在本复审范围）。
复审副本 `E:/rf-irl-wt/rev-b4b2`（detached @`b1804ef`，开工 `git status --porcelain` 为空；**收尾复核仍为空**，HEAD 未动）。变异在 `E:/rf-irl-tmp/rev-b4b2/mut/work` 代码副本上做（工作树副本、去 `.git`），改完还原。作者工作树 `E:/rf-irl-wt/irl-1e` 零触碰。
精力放在整改本身；首轮未触及部分沿用 oc-ds 复审结论（`REVIEW.md`），不重审。

---

## 0. 一句话定性

四条须修（M-1…M-4）与续作两项（D1-83 数字、整目录两处）**全部真实落地，且绝大部分经变异实测有判别力**：9 个变异中 6 个当场变红且红在预期用例上；3 个全绿/未确认的逐一归因——1 个是我的变异打错了点（MUT-4 首跑补丁产生非法 Python，修正后重跑即红）、1 个是团队夹具同步键段对当前流程无依赖（MUT-9，如实登记）、1 个是同秒防线用例对机器负载敏感（MUT-5，整目录并行下三次单跑均未命中同秒窗口，作者声明未获独立证实，已列建议）。未发现新的须修级缺口。

**重要环境说明**：本复审机上整目录跑测与变异跑测并行时互相严重争用（54 秒的 pytest 拖到 10 分钟级），第一次整目录在 16 个测试后主动终止重跑；其后所有变异红绿判定均在争用消除后取得。同秒用例（`SameSecondRewritePinTests`）在该负载下会**静默退化为跨秒用例**（仍绿、但不再覆盖同秒面）——这是本复审最实质的一条实证发现，见建议 1。

## 1. 须修（Must）

无。

## 2. 建议（Should）

1. **同秒防线用例把「静默退化」变成「显式降级」**：`test_same_second_rewrite_invalidates_old_preview` 依赖「对齐秒起点 + 预览与成员改写落在同一秒」；本复审在整目录并行负载下三次重放 D1-a 变异均 4 passed（同秒窗口未命中、退化为跨秒——作者续作偏离 1 已自报该方向），负载消除前无法复现作者「必红」。建议用例内记录对齐后的 `int(time())` 并断言预览与改写同秒，否则 `fail("degraded to cross-second; pin not exercised")`——全量验证机上若退化可立即识别，不会与「产品回归」混淆。
2. **MUT-9 全绿（如实登记）**：把团队夹具 `_irl_b4b2_common.py` 中「属主库规范键同步进成员库 articles」整段删掉，`test_irl_marking_pins.py` 仍 4 passed。两种可能：(a) 该同步段对这些流程是**死代码**（键发现回退注册库/属主库找键）；(b) 成员写决定确实不依赖成员库键面，夹具注释「键控写发现按注册库找键」描述的就是回退行为。无论哪种，都不是测试缺口，但夹具里一段无效造数会误导后来者——建议作者确认后删除或写明真实依赖。（任务书示例的「把成员库注册去掉」变体因时间未做。）
3. `_DIGEST_SQL` 的 `decisions`/`stage2_decisions` 内层子查询仍 SELECT 了不进 GROUP_CONCAT 的列（变异打补丁时发现的观察）——无害，登记备查。
4. 团队夹具三份同源（`_irl_b4b2_common.py` / `test_irl_prisma_reconcile.py` / `test_irl_corrections_team.py`）仍未合并（oc-ds 复审建议 3、R1 遗留 3，均明示超出本轮授权），主控可排后续重构。

## 3. 通过项（M-1 … M-4 逐条销项 + 证据位置）

### M-1 默认路径「撤一库不丢报告」防线 —— 销项
- 新用例存在且断言齐：`test_irl_common_counts.py::ThirdOutputDefaultPathTests::test_withdraw_one_cross_library_source_default_path`（只给 `count_disposition`，不传 `report_resolutions`；断言预览 `can_commit` 且无 `report_resolution_required`、`reports_retained==1`/`reports_archived==0`、报告仍 live、`included_reports.all` id 集合不变 `{R1,R3}`、变化格恰为撤回去向两格+识别/去重两格）；`test_irl_cross_stage.py::Combo2WithdrawKeepsSourceTests::test_c02_c03_p02_default_path_keeps_report` 同口径（显式 `retain_active` 原用例保留，符合 FIX-R1「保留」的要求）。
- 变异确认（MUT-1，`_remaining_reports` 开头 `return set()`）：common_counts **1 failed**（红在默认路径用例，4 passed）、cross_stage **1 failed**（红在组合 2 默认路径，5 passed）——显式 `retain_active` 的两条在变异下保持绿，与 oc-ds 复审「被短路」的机理分析吻合。**销项。**

### M-2 预览格变化与提交后实际变化双向对账 —— 销项
- 实现（`test_irl_common_counts.py:232 assert_changes_match_cells`）：提交前取 `{cell_id: value}`、提交后取，算真实差集，断言**键集合相等**且**逐键 `(before, after)` 相等**；`None` 值经 `.get()` 照常参与（`included_reports.all` 这类 null 格真实走过）。`assert_metric_changes_available`（`:214`）对 `metric_changes` 为 `null` 或带 `metric_changes_unavailable` **明确失败**（先查 issue、再 `assertIsNotNone`），不静默当空清单。
- 变异确认：MUT-2（预览整段置空）→ common_counts **3 failed**（输出三/默认路径/输出四归档恢复）、cross_stage **2 failed**（组合 2 两条）；MUT-3（少报 `records_screened.db_registry` 一格）→ common_counts **1 failed**（输出四归档步）；自选 MUT-7（每格 `after` 恒等 `before`）→ common_counts **3 failed**。P9 在 cross_stage 不红属场景使然（组合 2 撤重复行不动筛选面），判别力由输出四承担，作者 R1.2 的说明经核对成立。**销项。**

### M-3 环境隔离 —— 销项
- 静态：`grep` 全 `build/tests/test_irl_*.py` **无模块级** `os.environ["REVIEWFLOW_MODE"]=...` 残留；`test_irl_cross_stage.py:85`、`test_irl_marking_pins.py:60/190`、`test_irl_remediation_team.py` 均为类作用域 `cls.enterClassContext(mock.patch.dict(os.environ, {"REVIEWFLOW_MODE": "server"}))` + `super().setUpClass()`；续作 `928860d` 把四个原污染源（`test_irl_active_views.py`、`test_irl_analysis_guard.py`、`test_irl_entry_unification.py`、`test_irl_import_entries.py`）改成同一混入 `_ServerModeClassEnv`，抽查 diff：`test_irl_analysis_guard.py` **零断言改动**（只增 `from unittest import mock` 与混入挂载），`test_irl_import_entries.py` 同款。
- `test_irl_merge_scenarios.py` 不设该键（`:465` 注释明示），`test_legacy_first_requests_never_500` 改按模式断言：共同不变量先 `assertLess(status, 500)`，desktop 期望 200/403、server 期望 409 且 `detail.error_code == "collaboration_owner_unset"`；`test_irl_study_links.py` 两条 legacy 用例同法（`:713-780`，server 下 migrate 对照提前 return、理由在注释）。
- 实证：整目录单进程（文件名序）前两个文件 `test_irl_active_views.py`（20 例）与 `test_irl_analysis_guard.py`（43 例）**全通过点、无失败字符**——它们正是旧的被污染对象；`test_irl_merge_scenarios.py`/`test_irl_study_links.py` 在同进程里于它们之后跑，整目录结果见 §5。**销项。**

### M-4 两条防线（同秒翻转 / 批注 PATCH）—— 销项（附一条负载敏感注记）
- 用例落点 `test_irl_marking_pins.py::SameSecondRewritePinTests`：① `test_same_second_rewrite_invalidates_old_preview` 断言「版本变 + 旧预览 409 `stale_preview` + 库里零更正（报告仍 2 条 occurrence、operations 空）」；② `test_highlight_note_patch_invalidates_old_preview` 断言「跨秒 `PATCH /highlights/{id}` 改 note 后版本变 + 旧预览 409 + `retrieval_state` 仍 None」；组合 3 `test_c04_c05_c06_stale_preview_then_replay` 恢复「成员把同一键 include→exclude」触发（`:492` 注释）。
- 变异确认：MUT-6（`highlights` 摘要去掉 `COALESCE(note,'')`）→ pins **1 failed**，红在 `test_highlight_note_patch_invalidates_old_preview`（重跑复现：rc=1）。MUT-5（`decisions` 摘要去掉决定值列）**在本复审机上未获红**（三次尝试均 4 passed，详见 §4 与建议 1）——本条销项附此注记：批注防线判别力已独立证实；同秒防线的判别力依赖机器空闲，作者「D1-a 必红」的声明未被我独立复现，**但不构成产品或测试的错误证据**（绿侧行为在全部运行中正确）。**销项（带注记）。**

### 续作两项
- **D1-83 数字（任务书 Q5）**：`ThirdOutputDefaultPathTests` 断言撤回后 `records_identified.db_registry==4`（合计 5=db+other）、`duplicates_removed.db_registry==1`、`import_error_outside_scope==1` 且 `subtracted_from_identified` **is False**（`:407`），其余格与 id 集合不变；输出四 B 行步同口径（`:569`）、A 行步断言 `correction_after_screening` 的 `subtracted_from_identified` **is True**（`:612`，`test_irl_cross_stage.py:425` 亦然）——两个极性都钉住。独立复算 D1-83 算术自检：基准 6=2+0+4；撤一条错批重复行 5=1+0+4 ✓，与验收矩阵第 50 行「5 识别、1 去重，后面阶段数字一致」一致；输出四相应步骤按实测更新（续 1 表，A 行步 `records_screened 3→2` 等由双向对账+显式格值断言双保险）。**销项。**
- **整目录两处**：四个污染源改类作用域 + `study_links` 按模式断言（证据见 M-3）；整目录单进程见 §5（未能在 60 分钟窗口内跑完，如实登记）。**部分销项。**

## 4. 变异表

代码副本 `E:/rf-irl-tmp/rev-b4b2/mut/work`（改后还原）；驱动 `D:/rf-irl-scratch/t1/B4b2/drv_delta.py`（第一轮）与 `drv_delta2.py`（重跑，带 rc 与失败用例名；两个驱动均保留在草稿区）。每文件全新短路径 TEMP/TMP/COBOOKSHELF_DATA_DIR（`E:/rf-irl-tmp/rev-b4b2/m*/r*/t3`），用完即删。

| # | 变异 | 改了什么 | 打到的文件 | 结果 |
|---|---|---|---|---|
| MUT-1 | 任务书 Q1 复放 | `_remaining_reports` 开头 `return set()` | common_counts | **1 failed**（`ThirdOutputDefaultPathTests::…default_path`），4 passed ✓ |
| MUT-1 | 同上 | 同上 | cross_stage | **1 failed**（`Combo2…::…default_path_keeps_report`），5 passed ✓ |
| MUT-2 | 任务书 Q2（置空） | `_preview_cell_changes` 算完 before/after 后 `return []` | common_counts | **3 failed**（输出三/默认路径/输出四归档恢复），2 passed ✓ |
| MUT-2 | 同上 | 同上 | cross_stage | **2 failed**（组合 2 两条），4 passed ✓ |
| MUT-3 | 任务书 Q2（少报） | 变化循环跳过 `records_screened.db_registry` | common_counts | **1 failed**（`FourthOutputTests::test_archive_then_restore_returns_to_baseline`），4 passed ✓ |
| MUT-4 | 任务书指定 | `_unarchive` DELETE 参数改 `'__noop__'`（空操作） | common_counts | 首跑：**我的补丁把该行打成非法 Python**（相邻字符串与裸名拼接 → SyntaxError → 模块导入失败，rc=3、零 stdout，测试根本没跑）——不是被测代码问题，是复审者补丁问题，如实记录 |
| MUT-4r | 重跑（修正补丁） | 参数替换 `('__noop__',)`，合法 Python | common_counts | **1 failed**（`FourthOutputTests::test_archive_then_restore_returns_to_baseline`，恢复步抓到空操作），rc=1 ✓ |
| MUT-5 | 任务书指定 | `_DIGEST_SQL` decisions 聚合去掉 `decision` 决定值列 | marking_pins | 整目录并行负载下 **3 次均 4 passed**（含负载减轻后的单独重跑 rc=0）：同秒窗口未命中、用例退化为跨秒（作者自报的退化方向）→ **本复审环境未确认红**；作者「D1-a 必红」声明未获独立证实（见建议 1） |
| MUT-6 | 任务书指定 | `_DIGEST_SQL` highlights 聚合去掉 `COALESCE(note,'')` | marking_pins | **1 failed**（`test_highlight_note_patch_invalidates_old_preview`），3 passed，rc=1 ✓（两轮一致） |
| MUT-7 | 自选 A1 | 预览每格 `after` 改为恒等于 `before`（值对账失效） | common_counts | **3 failed**（输出三/默认路径/输出四）✓ |
| MUT-8 | 自选 A2 | `SUBTRACTED_FROM_IDENTIFIED['import_error_outside_scope']` 翻成 True | common_counts | **2 failed**（`ThirdOutputTests::test_withdraw_one_cross_library_source` + `FourthOutputTests::…restore…`）✓ |
| MUT-9 | 自选 A3（近似任务书示例） | 团队夹具删掉成员库同步键 INSERT 段 | marking_pins | **全绿**（4 passed）——如实登记，归因见建议 2；任务书示例的「成员库注册」变体未做（时间） |

**全绿/未确认 3 个**：MUT-5（同秒窗口负载敏感，建议 1）、MUT-9（夹具同步键段疑为死代码，建议 2）、MUT-9 的兄弟变体未执行（时间）。**红 6 个**（MUT-1/2/3/4r/6/7/8，其中 MUT-1/2 各打两文件），全部红在预期用例上。

## 5. 整目录单进程结果（未能在 60 分钟窗口内跑完——如实登记）

- 命令（与任务书一致，一次 pytest 调用、单进程、文件名序、不设环境变量）：
  `cd /e/rf-irl-wt/rev-b4b2 && E:/rf216-scratch/validation-venv312/Scripts/python.exe -X utf8 -I -B -m pytest build/tests/test_irl_*.py -q -p no:cacheprovider`
- **第一次尝试**：与变异跑测并行，机器争用严重（单独 54 秒的 pytest 被拖到 10 分钟级），19 个测试后**由我主动终止**（taskkill PID 32564），部分结果作废。
- **第二次尝试（最终留在后台继续跑）**：截至 60 分钟收尾读数，进度 **122 个测试+子测试全为通过点、零失败字符**（按文件序折算：`active_views` 20+2sub、`analysis_guard` 43、`common_counts` 5、`corrections_commands` 14、`corrections_team` 4 已完整通过，`entry_unification` 进行中）——本机当时同时承载多个其他智能体的进程，跑完整目录预计仍需 30 分钟以上。
- 处置：日志保留在 `E:/rf-irl-tmp/rev-b4b2/alldir.log`（**唯一未清理项**，进程还在写它）；跑完后主控可直接 `tail` 该文件拿最终行（预期与作者续 3.3 的 `360 passed, 55 subtests passed` 对账）。除此之外的临时目录已全部清理。

## 6. 回归复跑（逐文件）

- **三个 B4b2 文件一次 pytest 调用联合复跑**（全新临时目录 `t3`）：**15 passed in 90.36s** = common_counts 5 + cross_stage 6 + marking_pins 4，与作者续 5 的逐文件数字逐项一致。
- 既有回归文件的单文件逐个复跑**未做**（时间上限内取舍）：以整目录单进程的部分进度（已含 `active_views`/`analysis_guard`/`corrections_commands`/`corrections_team` 四个回归文件全绿）+ 整目录最终结果（后台）替代；作者续 5 报告的 prisma_reconcile 53 / remediation_round 20 / study_links 33 / merge_scenarios 8 未独立复算，列未验证范围。
- 改动面（作者侧）：`git show --stat` = `73f5efe` 6 文件 +407/−79、`928860d` 8 文件 +452/−92，**全部在 `build/tests/`**；53e20dc→928860d 之间产品路径的 diff 全部来自主控合并的 B4a R2（`1497520`、`fc855ac`），作者整改提交零产品改动。`git ls-files --eol` 11 个相关测试文件全 `i/lf w/lf`。

## 7. 未验证范围

1. **整目录单进程完整结果**（§5）：60 分钟窗口内只进行到 122 个测试（全绿点、零失败），完整结果以后台运行结束后的 `alldir.log` 为准；M-3 的两顺序专项验收（作者 R1.3）未由我重放。
2. MUT-5（D1-a）的红侧确认：三次尝试均在整目录并行负载下进行，未能复现作者「必红」；空闲机上的复现留给主控（命令：`drv_delta2.py 5`）。
3. 任务书示例变异「团队夹具把**成员库注册**去掉」未做（做了近似变体 MUT-9：同步键段删除，全绿，见建议 2）。
4. 既有回归文件（prisma_reconcile 53 / remediation_round 20 / study_links 33 / merge_scenarios 8）的单文件独立复跑未做。
5. 主线 B4a R2 的产品侧实现质量不在本差额复审范围，只经黑盒测试行为评价；真浏览器（`*.browser.cjs`）未跑（纯后端任务）。

## 8. 清理

- 已删（显式路径，均在 `E:/rf-irl-tmp/rev-b4b2/` 下）：`mut/`（含 `work` 代码副本 90MB）、`m1`–`m9`、`r4`、`r5`、`r6`、`t3`。清理前后 E 盘余量均约 18 GiB（> 5.5 GiB 停线）。
- **保留**：`E:/rf-irl-tmp/rev-b4b2/alldir.log`（后台整目录跑测仍在写入，跑完即为 §5 的最终证据；主控可销）与 `muts.log`（变异原始输出）。第一次整目录被 taskkill 时的临时数据散落在 zcode 会话 TEMP（不在本任务目录），体量可忽略，未清理、如实说明。
- 草稿区保留：`D:/rf-irl-scratch/t1/B4b2/` 的 `drv_delta.py`、`drv_delta2.py`（可复放变异；复放前按 drv_delta.py 的 `PRISTINE` 语义在副本上重建）、本报告。
- 复审副本 `E:/rf-irl-wt/rev-b4b2`：`git status --porcelain` 为空，HEAD 仍 `b1804ef`。

---

## 收尾差额（提交 `1f8f58a`，复审者 g-flash，2026-11-25）

结论：**PASS**

对象：`feature/irl-1e-cross-stage` 新 HEAD `1f8f58a`（`b1804ef` 之上；2 个测试文件 +63/−34，产品零 diff——静态核对主控已做，不重复）。副本 `E:/rf-irl-wt/rev-b4b2` @`1f8f58a`，收尾 `git status --porcelain` 为空。

### (a) 同秒/批注防线不依赖负载 —— 成立（变异双向实证）
- 新写法：`mock.patch.object(db_mod, "_now", return_value="2026-11-25T00:00:00")`（同秒条）与 `mock.patch.object(fulltext_mod, "_now", ...)`（批注条），`addCleanup` 收针；不再有 `_align_to_second`/`_sleep_past_second`（两函数已删，`import time` 移除）。钉法有效：`save_decision` 的时间列确实来自 `db.py::_now`（:2074 `stamp = screened_at if screened_at else _now()`、:2104 `_now()`），`highlights` INSERT 的 `created_at` 来自 `fulltext.py::_now`（:664）——两处都是**模块内动态全局调用**，`mock.patch.object` 打模块全局即可达。
- 变异（代码副本 `E:/rf-irl-tmp/rev-b4b2/mut/work`，改后还原）：
  - 去掉 `_DIGEST_SQL` decisions 的决定值列 → pins **1 failed**，红在 `test_same_second_rewrite_invalidates_old_preview`（rc=1，8.14s）✓
  - 去掉 `_DIGEST_SQL` highlights 的 `note` 列 → pins **1 failed**，红在 `test_highlight_note_patch_invalidates_old_preview`（rc=1，8.56s）✓
  - 与上轮「负载下三次 4 passed」对照：判定时间从 12–13s 降到 8s 且**与机器状态无关**——两笔写入的摘要输入列除 `decision` 外逐字相同是**构造保证**（前置证明断言 `updated_at == pinned`、`screened_at == pinned` 直接读成员库），不存在「窗口未命中就静默退化」的通道。
- 基线（未变异，副本同代码）：pins **4 passed in 8.08s**。

### (b) 正常代码 pins 全绿 —— 成立
4 passed（见上）；连同 (a) 的基线即主控所述四套件全绿的独立复核中 pins 一项。

### (c) 死代码归因成立 —— 确认
- `_irl_b4b2_common.py` 的「成员库同步键」INSERT 段已删，docstring 改为写明真实机制（`sync_catalog` → `sync_shared_articles` 按属主目录同步键），并引用本复审 MUT-9 实测。
- 实证：`test_irl_cross_stage.py` **6 passed in 29.20s**（组合 2/3/4 都含成员写决定且断言 200）；pins 的同秒用例本身断言成员第二笔写入 200（`flipped.status_code == 200`）。成员写决定仍 200、两套件全绿——归因与删除均成立。

### (d) 钉 `_now` 的副作用 —— 无发现
- 钉窗**在夹具建立之后**才开始（夹具行保留真实时间戳），`addCleanup` 在用例结束收针，作用域是单测试方法。
- 钉窗内的全部断言都不依赖时间排序/唯一性：同秒条只断言状态码、`context_version` 变化、occurrence 计数、operations 为空；批注条断言版本变化、`note` 值、`created_at` 前后不变、`retrieval_state` 为 None。stale 提交是 409、窗内无成功落库，不存在被钉平的时间敏感断言。
- `db._now` 在 db.py 内还有多处调用点（:1563/:1840/:1970/:2153/:2333 等）会被一并钉住，但本用例窗内没有触及它们的断言；批注条的 `fulltext._now` 只覆盖建批注，PATCH SQL 只有 `UPDATE highlights SET note=?`（:718，已核），本就不写时间列。
- 直接读库的「前置证明」断言使「真的走到了同秒面 / 变化只来自 note」成为构造性事实，而非时钟巧合——这正是上轮建议 1 要求的「显式降级」的更强替代（不存在降级通道）。

### 顺带补记（上轮 §5 的缺口关闭）
上轮留在后台的整目录单进程已自行跑完：**362 passed, 55 subtests passed in 872.58s，零失败**（日志 `E:/rf-irl-tmp/rev-b4b2/alldir.log`）。两处注记：(1) 该跑测的收集发生在 `b1804ef` 检出上（运行中途副本才被主控指到 `1f8f58a`，已导入的模块不受影响），故它证据归属 `b1804ef` 为主；(2) 合计 362 与作者续 3.3 报告的 360 相差 2，两侧都零失败，差异未溯源（双方均无红，不影响任何结论），列为本节唯一未决小项。

### 清理
删除（显式路径）：`E:/rf-irl-tmp/rev-b4b2/mut`、`p1`、`p2`。保留：`alldir.log`（整目录最终证据）、`muts.log`。E 盘余量 17 GiB。变异驱动 `drv_delta.py`/`drv_delta2.py` 仍在 `D:/rf-irl-scratch/t1/B4b2/`。
