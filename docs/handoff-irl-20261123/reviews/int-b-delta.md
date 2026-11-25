# INT-B 收尾 R1 · 差额复审（复审者 g-flash）

DELTA VERDICT: PASS-with-notes

对象：`feature/irl-int-b-seed` @ **`9ea2e87`**（`304dd16` → `f024d61` fix → `9ea2e87` docs 重录样例）。副本 `E:/rf-irl-wt/rev-intb`（detached @`9ea2e87`，收尾 `git status --porcelain` 为空）。工具复用上轮保留的 `review_probe.py`（适配为 `review_probe2.py`）、`review_sampdiff.py`、变异驱动新写 `delta_mut.py`，均在 `D:/rf-irl-scratch/int/INT-B/`。密码日志即用即删机制沿用；本报告与所有输出不含密码/令牌值。

---

## 0. 一句话定性

四条建议全部实质关闭；两遍造数（起始任务 + 「-演示」任务）经 61 条独立断言验证对全部 11 个场景成立；样例路径真实性钉子两层都真实生效（M4 复放红、三个变体全红）；`_PATH_PARAM_SEGMENT` 确认为死代码（记一条）；作者报告里「12-bundle-contents.json 记录的 manifest.json 原文含 review 块」一句在**样例层面不成立**（ZIP 以有损文本录制、manifest 为压缩流），但**产品事实成立**（我重放包下载解包验证 `review` 块四字段俱全）——降为报告表述订正。

## 1. 建议 1–4 逐条关闭情况

### ① 场景 10 起始状态 + 样例链（做法 (b)：两遍造数）—— 关闭
- 独立探针 `review_probe2.py` **61 条断言 0 失败**（读库只读打开 + TestClient 真实 HTTP；密码从种子输出解析进内存）。
- **起始任务「B 行可撤回」自证**：读库 `workflow_import_occurrences` = `[('active',1), ('staged',1)]`（无 withdrawn）；起始任务 `review_correction_operations` 为空（撤回演示无痕迹）；我自己向起始任务发**撤 B 行预览（不提交）**：`can_commit=true`，details 字段行恰一条 `recompute`。
- **样例链完整**（演示任务上录制，`10-field-provenance/` 16 步）：`10-preview-withdraw` → `12-preview-details` → `13-commit-withdraw`（回执 `field_changes[0]={field:url, action:recompute, before:…field-b, after:""}`、四计数 1/0/0/0、`reports_archived=0`）→ `14-preview-restore` → `15-commit-restore`（回执 `field_changes[0].action="restore"`、`after` 回原 url、`counts.fields_restored=1`）。逐文件断言通过。
- **对全部 11 个场景成立**：逐场景断言「起始任务恰 1 个（无『演示』字样）、同名带『演示』的演示任务存在」（场景 11 为 2 起始 + 4 演示：baseline/draft + task2/task3 演示，符合设计）；再加典型反污染断言：场景 2 起始无 withdrawn、场景 3 起始恰 1 次 withdraw **无 restore 痕迹**（恢复只在演示链）、场景 5 起始仅含搭建起始态的命令（edit_study_links/set_retrieval×2，无撤回/恢复类）、场景 8 起始无更正操作且**只读 403 / coder 可写**改在演示任务上验证、场景 10 起始无操作。
- 总索引 README 的「演示任务与起始状态任务是两个独立的任务」声明与事实一致（含场景 10/3 的举例）。
- 一处措辞残留见 §4 建议 1（清单 `start_state` 文案）。

### ② docstring 用法示例通用化 —— 关闭
`--data-dir <独立的临时目录>/seed-data`、`--samples <输出目录>/samples`，无本机专属路径。

### ③ 场景 11 README 的 `handoff-wr-1` 说明 —— 关闭
`11-prisma-baseline-snapshot/README.md` 第 81 行起有完整说明，且由 `SCENARIO_EXTRA_NOTES` 生成——重录后的样例里仍在（我重新生成的目录同样含该段）。

### ④ 样例路径真实性钉子 —— 关闭（含一层死代码）
- **M4 复放（`path + "/typo"`）红**：录制层当场 `RuntimeError: 样例步骤不是真实 API 操作`，种子失败 → **21 errors**。
- 三个变体全红：只错一步（仅第 2 步 `/oops`）→ 红；方法记错（第 1 步 POST 记成 GET）→ 红；路径多出一段（`/x/y`）→ 红。全部在录制层被拦（逐段比较：段数不同即 False，`{}` 只匹配非空值，其余段逐字相等——**不会**靠更短/更长模板放行；查询串不在校验范围，见 §4 建议 4）。
- 第二层测试 `test_every_sample_step_is_a_real_api_operation`：断言路由表非空、含 `/api/tasks/{}/import`、样例步数 > 100，再对每个生成文件做同套比对。
- **`_PATH_PARAM_SEGMENT` 是死代码**：全文件仅第 134 行定义、无任何引用（逐段匹配不依赖它）。建议删除或注明保留原因。

## 2. 样例重录与比对 —— 通过（一处报告表述订正）

- 在 `9ea2e87` 上重新运行 `--samples`（独立临时数据目录）成功；`review_sampdiff.py` 规范化逐文件比对：仓库 215 个文件 vs 重生成 214 个，**差集恰为手写的总索引 README**，其余 **214/214 等价**（规范化后完全一致；唯二差异是任务 2 的两个 ZIP 正文——长度相同、PK 头相同，差异为 ZIP 内嵌时间戳，属允许差异）。
- 任务 2 复算预览（`10-reproduction-preview.json`）响应体含 `review_status:"current"` / `review_reason:null` / `review_marked_at:null` / `input_pending_review:false` ✓。
- **订正（建议 4 相关）**：作者报告称「12-bundle-contents.json 里记录的 manifest.json 原文也含 review 块」——**样例层面不可验证也不可见**：该步记录的是 ZIP 原字节的**有损文本**（response.text 丢字节），`manifest.json` 在压缩流里，样例文件中搜不到任何 review 字段。产品事实我另行验证：在演示任务上重放包下载拿真字节解包，`manifest.json` 顶层 `review` 块 = `{review_status:"current", review_reason:null, review_marked_at:null, input_pending_review:false}` ✓。即「产品把 review 块放进包清单」成立，「样例记录了该原文」不成立（原任务书要求「记录包内文件清单与 README/specification/manifest 原文」——当前实现记录的是有损 ZIP 字节流，README.md 恰好未压缩可见，其余成员文件不可见）。
- 总索引 README：步数/文件数与实际一致（201 步 + 13 子目录 README；总索引自身不计入——「合计 214 个文件」的措辞未把索引自己算进去，差 1，纯计数口径 nit）；场景 10 行更新为 16 步并写明 restore 计数与 `action="restore"` ✓。
- 脱敏扫描（214 文件 + 脚本 + 测试）：JWT 形态 / `Bearer `（样例内）/ 带值 `password` / `rf-irl-tmp` 绝对路径 **全部 0 命中** ✓。

## 3. 可复现性测试 —— 21 passed；变异 5 红 1 绿（绿者有解释）

- 基线（副本 pristine、全新临时目录）：**21 passed in 76.85s** ✓。

| # | 变异 | 结果 |
|---|---|---|
| D-M4 | M4 复放：全部 path+`/typo` | **红**（21 errors，录制层 RuntimeError 拦截）✓ |
| D-M4b | 只错一步（第 2 步 `/oops`） | **红** ✓ |
| D-M4c | 方法记错（第 1 步 POST→GET） | **红** ✓ |
| D-M4d | 路径多出一段（`/x/y`） | **红** ✓ |
| D-A | Recorder 传空路由表 `routes=[]` | **红**（第一步即 RuntimeError；且测试层另断言路由表非空）✓ |
| D-B | 去掉录制时的 `assert_operation` | **绿（预期行为，非缺口）**：录制层只是「快速失败」；样例由脚本对真实调用录制，去掉录制层校验后产物仍是真实路径，第二层（测试侧逐文件比对路由表）独立钉住。两层是纵深防御，不是单点 |

## 4. 建议（Should）

1. **清单场景 10 的 `start_state` 文案滞后**：写「留 B 库那条可撤回」是对的（新交付态确实可撤回——已实测），但 `note`/样例 README 的叙述应同步说明「演示任务上另有一份完整撤回→恢复链」；另场景 10 的样例 README 里 `restore_counts` 等看点写的是演示任务的结果，前端别在起始任务上找这些字段（README 已写「起始状态任务/演示任务分开」，风险低，措辞再对齐一遍即可）。
2. **`_PATH_PARAM_SEGMENT` 死代码**：删除或注明「保留作为参数值形态的文档」。
3. **任务 2 包清单原文的录制方式**：ZIP 二进制经 `response.text` 有损记录，`manifest.json` 原文（含 review 块）在样例中不可见。建议后续把包下载步改为记录「文件清单 + 文本成员原文」（或把 manifest.json 以文本形式单记一步），否则前端拿样例对照不到 review 块；作者报告 §2 的对应句子也应订正为「包内 manifest 含 review 块（已在真字节上验证），样例因二进制有损记录不可见」。
4. **查询串不校验**：`path_matches_template` 只比路径段，query 不参与真实性校验（样例的 query 也是录出来的真实值，风险很低；如要彻底，可在 `is_real_operation` 里同时校验已知查询参数名）。
5. 总索引「合计 214 个文件」未把总索引自身计入（盘面 215）。计数口径 nit。

## 5. 作者留给主控的两条 —— 我的意见

- **(a) 演示任务与起始任务同目录（带「-演示」）**：**可接受，不需要改**。理由：任务名带场景编号 + 「-演示」后缀，列表里一眼可辨；演示任务让前端能对照「做完之后长什么样」，与起始任务互补；协作成员互不影响（各任务各一份协作库）。唯一小风险是前端误在演示任务上做验收（其状态是做完后的终态）——如要再保险，可让脚本建完演示任务后置 `archived`（前端默认列表隐藏、需要时仍可打开）；是否加由主控裁定，我倾向不加、维持现状。
- **(b) 测试 40s → ~100s**：**合理**。两遍造数是本轮修正的核心机制（交付态与演示态分离），单文件 100 秒在全量验证（小时级）里占比可忽略；若未来全量吃紧，可按作者建议把样例录制拆成独立标记的用例，现阶段不值得为此加复杂度。

## 6. 未验证范围

1. 未对 199+2 步样例做逐步人工重放——用「重新生成 + 规范化全量比对 + 场景 9/10/11 关键链重放」替代（任务书允许）。
2. 变异只打在种子脚本（6 个）；未对测试文件本身变异。
3. `test_irl_joint_reproduction.py`（5 passed, 1 skipped，作者报告）未复跑——不属本轮改动面。
4. 任务 2 包内 `specification.json` / `run_analysis.R` 原文的样例可见性未逐个核（与 §4 建议 3 同一根因：ZIP 压缩成员不可见）。
5. 真浏览器未跑（纯后端）。

## 7. 清理

删除（显式路径，均在 `E:/rf-irl-tmp/rev-intb/` 下）：`seedrun/`（含 out.log 密码日志——本轮日志保留到收尾统一删除，即此步）、`mut/`（含 work 代码副本）、`mrun-*`、`pyt/`。隔离实例未启动（本轮用 TestClient 进程内）。清理前后 E 盘余量约 16/16 GiB。保留：`D:/rf-irl-scratch/int/INT-B/` 的 `DELTA-REVIEW.md`、`review_probe2.py`、`review_sampdiff.py`、`delta_mut.py`。复审副本 `git status --porcelain` 为空、HEAD 仍 `9ea2e87`。
