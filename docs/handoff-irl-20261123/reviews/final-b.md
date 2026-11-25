# 集成收尾 · 终审乙（INT-B 造数脚本、样例、可复现性、交接文档样例/造数/权限与数据部分）

VERDICT: PASS-with-notes

对象：集成分支 `feature/import-report-lifecycle-20261123` @ `8aa5e60`（只读副本 `E:/rf-irl-wt/rev-finb`，detached、终态 `git status --porcelain` 空）。复审工具与驱动（保留在 `D:/rf-irl-scratch/int/FINAL-B/`）：`finb_b.py`（起始状态 46 项断言 + 护栏 + §1.3 服务器实测）、`finb_s10.py`（场景 10 撤回/恢复 16 项断言）、`finb_c2.py`（样例重生成比对 + 活体重放）、`finb_bundle.py`（任务 2 包活体下载解包）、`finb_mut.py`（4 变异）。全程密码只在进程内存（管道解析、输出掩码），任何文件、报告、日志不含密码/令牌。

## 一、逐项结论（任务书 §3 五项）

### 1. 一键造数真的可用 —— 成立

- **护栏（3/3 红）**：`--data-dir` 落在副本 `build/data/` 内 → 拒绝（"位于受限目录内"）；落主检出 `E:/mubi-reviewflow` 内 → 拒绝；不带 `--yes` → 拒绝并提示。均不产生写入。
- **起始状态造数**：全新数据目录 `E:/rf-irl-tmp/finb/seedA` 一次成功；四个账号密码只在标准输出出现一次（`no_password_in_files`：对数据目录全文件字节扫描 0 命中）；**46/46 断言通过**，要点：
  - 11 个场景编号任务齐全、无「-演示」任务（场景 11 按设计是 baseline+draft 两个起始任务，合计 12 个任务目录——见「不实陈述清单」第 1 条）；
  - 每场景 ≥2 条语义断言全部成立：S1 暂存身份待核 1 行+身份候选表；S2 两批已初筛/复筛、第二批可撤回、更正操作表为空；S3 恰 1 条 withdraw 操作、无 restore 痕迹、报告已归档；S4 单报告 2 来源行、确认重复 1；S5 一研究两报告；S6 一报告两研究（U1 挂 2 研 + U2 挂 1 研，与样例一致）；S7 `not_retrieved` 已记录；S8 团队任务 4 库 + collaboration.db + `team_latched=1`；S9 已撤回+归档+`import_files.archive_state='removed'`；S10 字段来源行 ≥8（实测 16）且 B 行仍可撤回、无操作痕迹；S11 冻结快照在库。
- **§1.3/§1.4 启动步骤照做**：按文档命令在端口 18755 起 `build_app()+uvicorn` 服务器（非 launcher.py）→ `/api/health` `{"status":"ok"}`；`irl_owner` 用标准输出里的密码经 `POST /api/auth/login` 200；任务列表场景 01–11 全在；未登录 `/api/tasks` → 401；`review-corrections/capabilities` 200。
- **场景 10 独立重做（16/16 通过）**：在起始任务上撤 B 库（staged）来源行——预览带四个 `fields_*` 计数、字段行 `effect=recompute` 且 label 为「前值 → 后值」；提交回执 `field_changes=[{report_id: FA1, field: url, before: …field-b, after: "", action: recompute}]`、`fields_recomputed=1`；**只有唯一由被撤来源提供的字段被重算**（url 重算后取空值，与幸存来源的值一致；其余字段不动）；随后恢复预览 `effect=restore`、提交 `fields_restored=1`、同幂等键重放返回同一回执。
- 一处观察（非缺陷）：把造数重复跑进**同一个已用过的数据目录**会在账号注册步失败（"用户名与已有账号的筛选员数据路径冲突"）——失败安全、不静默覆盖，但报错发生在写了一半之后；可考虑开工前检测非空目录并提前拒绝（建议级）。

### 2. 样例是真的 —— 成立（一处已知有损记录按轮次 3 修复）

- **重新运行 `--samples`**（独立数据目录 seedB / samplesC）：样例文件清单与仓库交接包一致（214 个生成文件逐一对应；仓库多出的只有手写的总索引 `README.md`，属预期）。
- **规范化逐文件比对**：213/214 等价（任务 id 后缀、UUID、时间戳、study-id 哈希、ZIP 内嵌时间戳按允许差异掩码）；唯二不参与正文比对的：手写总索引、`20-task2-reproduction/11-reproduction-bundle.json`（二进制 ZIP 经 `response.text` 有损记录，字节级必然不同——轮次 3 已按差额复审建议把**包内文本成员原文**改记到 `12-bundle-contents.json`）。
- **活体重放**（真实 uvicorn 服务器 + 标准输出密码登录）：94 步发送、30 步逐字段匹配。失配的 64 步经逐条归因**全部**是子资源路径里携带**录制那一次运行**的批次/来源/运行/占位 id（如 `/import-batches/<旧 id>/candidates` → 新环境 404）——这是「按录样逐字重放」方法的固有限度，样例本身按 README 的用法（在起始任务上照步骤亲手走、从响应取新 id）没有问题；样例真实性的主证是上面的重生成等值比对。任务 2 覆盖 6/14 步、任务 3 覆盖 5/12 步（≥1/3 达标）。
- **任务 2 包**：`12-bundle-contents.json` 记录了 `bundle_files[]`（名称/字节/sha256）与 `text_members`（README/manifest/run_analysis.R/specification **原文**），manifest 原文含 `review` 块（轮次 3 修复落实，复审确认）；样例 `10-reproduction-preview.json` 带 `review_status/review_reason/review_marked_at/input_pending_review`。包的**活体**下载解包核验见下节「补测」。
- **卫生**：对重新生成的全部样例做 JWT 形态 / `Bearer ` / 密码字符串 / 绝对路径扫描：0 命中。
- **观察（非缺陷，已记录）**：`/analysis/studies` 与 prisma-metrics `sources[]` 的列表顺序跨运行不稳定（06-*/19-studies.json 两次重生成各不同）——文档未承诺顺序，前端按 id/label 定位即可。

### 3. 可复现性测试有判别力 —— 基本成立（2/4 变异红，2 个测试缺口）

- 基线：`test_irl_handoff_seed.py` **22 passed**（副本 pristine、全新临时目录）。
- 变异（改 `build/scripts/irl_handoff_seed.py` 字节 → 跑目标用例 → 还原；日志 `D:/rf-irl-scratch/int/FINAL-B/mutations_finb.log`）：

| # | 变异 | 结果 |
|---|---|---|
| m1 | 场景 5 的起始状态不造（builder 跳过） | **红**（2 errors：场景 5 断言 + 清单）✓ |
| m2 | `--manifest` 清单里带出密码（加 `passwords` 键） | **绿** —— 见缺口 G-1 |
| m3 | 每个样例步骤的请求路径多写 `/oops` | **红**（2 errors，录制层/RuntimeError 拦截）✓ |
| m4 | 录样时不再脱敏令牌（真 JWT 落进样例） | **绿** —— 见缺口 G-2 |

- **G-1（建议）**：`test_manifest_has_no_password_or_token_fields` 的键名黑名单只有单数 `("password","token","access_token")`，复数 `passwords` 键漏网。建议键名匹配改为 `key.lower().startswith(("password","token","secret"))` 或加 `passwords/new_password`。
- **G-2（应修，测试缺口）**：`test_samples_parse_and_are_desensitised` 只断言样例里没有 `'"password"'` 等字符串，**没有 JWT 形态 / `Bearer ` 断言**——把脱敏分支关掉后真 JWT 会无声落进样例，测试仍全绿。文档明确承诺「样例里的令牌一律是 `"<redacted>"`」，这条承诺目前只靠脱敏实现本身守着、没有测试钉。建议在该测试里加 `assertNotRegex(text, r"eyJ[A-Za-z0-9_-]{8,}\.eyJ")` 与 `assertNotIn("Bearer ey", text)`（清单测试里已有同款正则，照搬即可）。
- 另：差额复审已证明的「样例步骤必须是真实 API 操作」两层钉（路径逐段比对）在 m3 中再次成立。

### 4. 交接文档事实核对（样例 / 造数 / 权限与数据）—— 逐条见「不实陈述清单」

- 文档引用的样例路径 13 处全部存在 ✓；§1.3 登录步骤照做可登录、任务可见 ✓；§1.4 的账号/密码/护栏描述与实测一致 ✓。
- §2.4「前端要刷新哪些数据」与代码 `_KIND_INVALIDATE`（`coscreen/review_corrections.py:147`）逐域一致：撤回/替换=全部 10 域（含 `ml_queue`）、恢复/拆出/清理=除 `ml_queue`、只清原件=`imports`、三个研究图命令=5 域、设检索/处置各自的附加域 ✓。
- §2.5「unknown / 零 / 空」表各行都有真实样例：`cells[].value null`（02/12、05/15 prisma-metrics）、`study_ids`（02/12）、任务 3 `pending_distinct`（21/06、21/07）、`not_retrieved` 为明确记录（05/07）、`retrieval_state` 缺省 null（07/15 report-evidence catalogue）✓。
- 附录 A：`new_codes.py` 在（基线 3083689 → 最终实现 0a71692）上重跑输出「新增 134 个码，消失 0 个」——与文档「合计新增 134（任务 1 87、任务 2 5、任务 3 42）」的总数一致 ✓（`new-codes.txt` 为同源工具产物；分任务条目随文件呈列，未逐条重排比对）。
- 跨线：任务 2（6/14）与任务 3（5/12）样例活体重放达标；任务 3 的「他人复核」样例**只有自查**——文档 §2.3 已如实登记「没有单独造数的情形：他人复核…」，两账号的同行复核由 `build/tests/test_irl3_press.py` 覆盖（复审确认该测试存在并覆盖 peer 路径）✓。

### 5. 补测（写报告时进行）：任务 2 包的活体下载

`finb_bundle.py`：全新数据目录造数 → 服务器起在独立端口 → 登录 → 按样例 09 重建运行 → `GET …/reproduction/bundle` 下载真字节（200，application/zip，41781 字节）→ 解包断言：ZIP 魔数 ✓、`manifest.json` 顶层 `review` 四字段 ✓（实测 `{"review_status":"current","review_reason":null,"review_marked_at":null,"input_pending_review":false}`）、`specification.json` 可解析 ✓、包内文本（manifest+specification+README）不含任务级标识 ✓。README 的 `Input pending review` 一节**未在活体上出现**——重放的运行是 `current`（该节只在待复核运行的包里出现，§2.2 的描述与实现一致）；待复核包的 README 断言由联验测试覆盖（终审甲范围），此处如实记为间接验证。

## 二、交接文档不实 / 过时陈述清单（终审乙范围）

1. **§1.4「十一个场景各一个起始状态任务」→ 实际 12 个任务目录**（场景 11 按设计有 baseline + draft 两个起始任务）。§2.1.5 场景 11 行与实际一致（「另有未核对的对照任务」），但 §1.4 的「各一个」不准确。建议改为「十一个场景各一个起始状态任务（场景 11 另含一个未核对的对照任务，共 12 个）」。
2. **§2.1.5 场景 10 样例看点的措辞**（与差额复审建议 1 同源，仍未收口）：看点里「恢复的预览与回执」描述的是**演示任务**上的链；起始任务里只保证「B 行仍可撤回」。建议在场景 10 行加半句「（撤回→恢复全链见演示任务；起始任务停在可撤回那一刻）」。
3. **`samples/README.md` 计数口径**（差额复审 nit，仍未改）：「合计 214 个文件」未把手写总索引自身计入（目录树实为 215 个文件）。建议写明「214 个生成文件 + 本索引」。

（终审乙范围内未发现其它不实、夸大或过时陈述；§2.1.3/§2.1.1/§3 的详查按分工属终审甲。）

## 三、必须修 / 应修 / 建议

**必须修：无。**

**应修**
- A-1（=G-2）：给 `test_samples_parse_and_are_desensitised` 补 JWT 形态与 `Bearer ` 断言，把「样例无令牌」从实现约定变成有判别力的测试承诺（复现：按上表 m4 改 `irl_handoff_seed.py:241` 的脱敏分支 → 该测试应红而现绿）。

**建议**
- B-1（=G-1）：清单密码键名黑名单补复数与变体（`passwords`/`new_password`/`secret`）。
- B-2：造数脚本对「非空/已用过的数据目录」在写入前拒绝（现会在账号注册步失败，安全但晚）。
- B-3：`_PATH_PARAM_SEGMENT` 死代码（差额复审遗留）与本轮未发现的其它清理项一并收口。
- B-4：样例总索引与场景 10 行的措辞收口（见不实清单 2、3）。
- B-5（观察）：`/analysis/studies`、prisma `sources[]` 列表顺序跨运行不稳定，前端勿依赖顺序。

## 四、未验证范围（终审乙）

1. 样例活体重放中 64 步子资源路径未能在新环境命中（逐运行 id 的固有限度）——「照步骤从响应取新 id」的完整链式重放未实现；真实性主证是重生成等值比对。
2. `test_irl_joint_reproduction.py`（联验）属终审甲的 §2 范围，本轮未跑。
3. 附录 A 的 134 个码只核对了总数与「消失 0」，未逐码比对 `new-codes.txt` 的每一行。
4. §0.3 复审清单、§2 开头的接口差异表、错误码逐个抛出点核对属终审甲分工，未做。
5. 样例 README 的每句「实测状态」未逐句复核（抽了场景 10/05/20 的关键句）。

## 五、清理

删除（显式路径）：`E:/rf-irl-tmp/finb/` 整目录（seedA/seedB/seedC、samplesB/samplesC、变异副本 mut、pytest 临时目录 t、运行日志 c2_out/s10_out/bundle_out）。保留：`D:/rf-irl-scratch/int/FINAL-B/`（5 个驱动脚本 + `mutations_finb.log`）。全程未把密码/令牌写入任何文件；本报告不含密码/令牌。E 盘全程 > 5.5 GiB。
