# 集成收尾 · INT-B 独立复审（复审者 g-flash，常驻复审实例）

结论（第一行）：**PASS-with-notes**

复审对象：分支 `feature/irl-int-b-seed`，起点 `984a1c1`，作者提交 `8df8ba3` → `6baebbb` → **`4aa226f`**（215 个新增文件；改动面 / LF / 脱敏静态扫描主控已做，不重复）。
复审副本 `E:/rf-irl-wt/rev-intb`（detached @`4aa226f`，收尾 `git status --porcelain` 为空）。变异在 `E:/rf-irl-tmp/rev-intb/mut/work` 代码副本上做、改后还原；造数数据、样例重生成、pytest 临时目录都在 `E:/rf-irl-tmp/rev-intb/` 下，报告写完前已清理（见末节）。作者工作树 `E:/rf-irl-wt/int-b`、`E:/rf-irl-wt/int` 零触碰；8613 未触碰；密码与令牌未落任何持久文件（种子输出日志由探针即用即删，本报告与所有工具输出均无密码/令牌值）。

---

## 1. 亲自从零跑造数 + 独立语义断言 —— 全部成立

按仓库文档（脚本 docstring「用法」+ samples 总索引「重新生成」）原样执行：
`python -X utf8 -I -B build/scripts/irl_handoff_seed.py --data-dir E:/rf-irl-tmp/rev-intb/seedrun/data --samples ... --manifest --yes`（cwd=复审副本根，显式剥掉环境里的 `COBOOKSHELF_DATA_DIR`/`REVIEWFLOW_MODE`）。Exit 0；`data/tasks/` 建出 13 个任务目录（场景 01–11 的 11 个 + 场景 11 的未核对对照任务 + 任务 2 演示任务），清单 `irl_handoff_manifest.json` 写在 `--data-dir` 上一级，四个 `irl_*` 账号可登录。

**我自己写的探针**（`D:/rf-irl-scratch/int/INT-B/review_probe.py`，46 条断言，**0 失败**）——断言全部独立于脚本自报的 `observed`：直接读各任务目录的 SQLite（`irl_owner.db` / `collaboration.db`，只读打开）+ 用 TestClient 走真实 HTTP（登录用标准输出里的密码，读进内存、日志即删）。逐场景核对表：

| # | 场景 | 我的语义断言（≥2 条） | 结果 |
|---|---|---|---|
| 1 | 等待身份复核 | `workflow_import_batches` 恰 2 批；`workflow_import_candidates` 恰 1 条 `kind=identity_conflict` 待核；候选端点 HTTP 200 | ✓ |
| 2 | 已筛后撤回 | `decisions` 恰 2 条且全 include；`workflow_import_occurrences` 2 条均未撤 | ✓ |
| 3 | 撤回后恢复 | `review_correction_operations` 恰 withdraw+restore 两条；归档表空（恢复=解除归档）且报告回到 `articles` | ✓ |
| 4 | 历史误并待拆 | 2 条记录同 DOI（`articles` 去重 DOI 数=1）；2 条 occurrence 未撤 | ✓ |
| 5 | 两报告一研究 | `review_reports` 2 行挂同一 `study_id`；`review_studies` 恰 1 | ✓ |
| 6 | 一报告两研究 | 恰 1 篇报告出现在 ≥2 项研究；研究总数 3 | ✓ |
| 7 | 全文未取得 | `review_report_retrieval` N1=retrieved / N2=not_retrieved；N1 有 include 决定 | ✓ |
| 8 | 成员只读/冲突 | `collaboration_business_role` 4 行、`collaboration_role_grants` 3 行；**HTTP：只读成员写决定 403、coder 成员写 200**（顺带独立证实作者偏离 2 的只读语义） | ✓ |
| 9 | 受阻清理 | 导入文件记录在案且撤回操作在案；**HTTP：下载已清原件 410 `original_removed`；purge 预览 `can_commit=false` 且 issues 含 `purge_blocked`** | ✓ |
| 10 | 字段来源与撤回 | DB：两记录同 DOI、url 一空一 `example.test/field-b`、`workflow_field_provenance` 16 行（2 记录 × 8 字段，含 url）；**HTTP 全链：恢复种子的撤回（B 行回 `staged`，未过筛行回激活前态，符合 D1-29）→ 重放生成的样例预览（can_commit）→ details 端点字段行恰一条 `FA1/url` `recompute` → 提交回执 `field_changes[0]={field:url, action:recompute, before:B值, after:""}`、四计数 1/0/0/0、`reports_archived=0`（另一库仍有效）→ 终态与交付态一致** | ✓ |
| 11 | 计数基准与同快照导出 | DB：`workflow_source_records` 恰 6、冻结快照恰 1 且 `frozen`、预置理由行恰 1（`handoff-wr-1`）；**HTTP：识别 6（db 5 + other 1）/ 去重 2 / 纳入 2（与验收矩阵第 50 行基准一致）；带快照稿件预览 200；未核对对照任务稿件预览 200 且其流程图导出带 `x-reviewflow-review-status: incomplete` 草稿标记头** | ✓ |

场景 10 / 11 的两条重点复核（派单点名）：**均成立**——场景 10 预览逐字段列出重算/保留（details 字段行恰一条 recompute），提交后只有无有效来源的字段被重算（回执恰一条 `url → ""`，其余字段未动）；场景 11 数字与验收矩阵基准一致（6/2/…/2），未核对的对照任务导出带草稿标记。

## 2. 密码与令牌 —— 通过

- 我的扫描（对脚本 + 测试 + 213 个样例全量）：JWT 三段式形态 **0** 命中；随机密码值形态 `Irl-[A-Za-z0-9]{10,}` **0** 命中；样例里 `"password": "<值>"` **0** 命中；样例里临时目录绝对路径（`rf-irl-tmp` 等）**0** 命中。
- `Bearer ` 字面量命中 3 处，均为**运行时头构造**（`"Authorization": "Bearer " + token`）与测试的脱敏断言本身——无令牌值落文件。
- 密码只出现在标准输出；我的探针从种子输出日志解析进内存后**立即删除日志**，任何报告/日志/工具输出均不含密码或令牌。

## 3. 安全护栏 —— 三条全部实测拒绝且不写入

| 尝试 | 结果 |
|---|---|
| `--data-dir E:/rf-irl-wt/rev-intb/build/data/probe-intb-refuse --yes` | 打印「拒绝运行：…位于受限目录内」退出；目标目录**未创建**（`build/data` 条目数前后不变） |
| `--data-dir E:/mubi-reviewflow/build/data/probe-intb-refuse --yes` | 同上拒绝；主检出内**未创建任何东西**（`build/data/` 仍只有原有 `users.db`） |
| 合法目录但**缺 `--yes`** | 「已停止：…请加 --yes 确认」退出；目标目录条目数 0 |

## 4. 样例是真的 —— 全量重生成比对 212/212 等价

按任务书允许的「重新运行 `--samples` 后逐文件比对」执行（覆盖率即 100%，远超 40%；任务 2 / 任务 3 各自全量 15 / 13 个文件全在比对中，三条任务线与任务 1 后补阶段（场景 10、11）全覆盖）：
- 文件集合：仓库 213 个（199 步 JSON + 13 个子目录 README + 1 个总索引）；重新生成 212 个（无总索引——总索引是仓库交付物，不是生成产物），**差集恰为总索引**，其余一一对应。
- 内容：规范化（时间戳 / 十六进制 / 数字串→占位，列表按集合比较，ZIP 二进制比长度与头）后 **210/210 步 JSON+README 完全一致**；仅 `20-task2-reproduction` 的两个 ZIP 正文不同——长度相同（4012 字符）、PK 头相同，差异是 ZIP 内嵌时间戳，属「允许时间戳不同」。
- 另做了**真实重放**：场景 9（下载 410、purge 预览阻断）、场景 10（预览→details→提交全链）、场景 11（带快照稿件预览、对照任务稿件预览、草稿标记流程图）的样例请求在本次运行的数据目录上原样重放，响应与样例记录一致（状态码、错误码、字段层结果）。
- README「看哪几个字段」抽查（08 / 10 / 11 三个目录 + 总索引）：与实际响应字段对得上（如 10 的 README 提到 `field_changes` / `fields_needs_review`，实际 steps 里都有；08 的 409 `stale_preview`、角色步骤与 README 叙述一致）。

## 5. 可复现性测试判别力 —— 19 passed；五个变异 4 红 1 绿（M4 全绿为已登记缺口）

`build/tests/test_irl_handoff_seed.py`（全新临时目录）：**19 passed in 58.81s**。

| # | 变异 | 改了什么 | 结果 |
|---|---|---|---|
| M1 | 任务书：场景起始状态没造出来 | 场景 7 的 N2 改成标 `retrieved` | **红**（`test_scenario_7_fulltext_not_retrieved`）|
| M2 | 任务书：样例漏进令牌 | `_REDACT_KEYS` 去掉 `token` | **红**（`test_samples_parse_and_are_desensitised`，JWT/令牌形态命中）|
| M3 | 任务书：清单带出密码 | 清单 `accounts[]` 加 `"password": passwords[username]` | **红**（`test_manifest_has_no_password_or_token_fields`）|
| M4 | 任务书：样例请求路径写错 | Recorder 把每步 `path` 写成 `path + "/typo"` | **绿（缺口，如实登记）**——没有任何用例校验「样例里记录的路径是真实 API 路径」。缓解：路径错了前端照抄必 404、属自暴露错误，且每步响应状态码都被记录可肉眼对出；建议补一条「录制时校验响应状态 < 500 且路径以 `/api/` 开头」的最小钉子 |
| M5 | 自选：服务器模式漏设环境变量 | 删掉脚本导入应用前的 `os.environ["REVIEWFLOW_MODE"] = "server"` | **红**（整个种子子进程失败 → setUpClass 抛错，**19 errors**；团队场景在桌面模式下走不通，脚本与测试都显著暴露，不存在静默降级）|

（M4 说明：变异打在 Recorder 上影响**全部**样例；未做「只错一步」的更细变体，时间所限。）

## 6. 应用启动实测 —— 通过

- 用 `build/tests/report_evidence_instance.py`（仓库既有隔离实例启动器）+ 造数产出的数据目录，`REVIEWFLOW_MODE=server`、端口 18794（非 8613）：实例起来；`/api/tasks` 未认证返回 **401**（鉴权生效），根路径返回前端页面。
- 用标准输出里的密码登录 `irl_owner`：成功；任务列表返回 **12 个任务，场景 01–11 全部出现**（场景 11 含未核对对照任务），任务名带场景编号。
- `irl_readonly` 登录成功，任务列表**只看到 1 个**（其参与的团队任务）——可见性隔离顺带得到验证。
- 另验证登录端点对短密码返回 422（参数校验在）。测完两个隔离实例（18793/18794）已停止，进程已确认退出。

## 7. 两个小点的结论（主控问）

- **(a) 用法示例里的 `--data-dir E:/rf-irl-tmp/intb/seed-data`（脚本 docstring 第 7 行）**：确属本机专属路径（`E:/rf-irl-tmp/intb` 是作者自己的临时区）。应改为通用写法，如 `--data-dir <独立临时目录>/seed-data` 或 `./handoff-seed-data`。**建议级**（不影响功能：真正的护栏与 `--yes` 都不依赖该示例）。
- **(b) 三处「绕过产品路径造数」的定性**：
  1. `irl_readonly` = 「有 reconciler 授权但关掉筛选参与权」——邀请、业务角色、参与权开关**全部走产品 HTTP**（`/collaboration/invite`、business-role、`PUT /collaboration/members/{uid}/screening`），只读语义是产品约束（coder 目标返回 400 `invalid_target`）。**不算绕过**；我的探针（只读成员写决定 403）独立证实语义正确。
  2. 预置一行 `workflow_reasons`（`handoff-wr-1`）——是**直接写库**，但写的是**参考数据**（协议排除理由文本，产品只有读接口 `GET /reason-library`），业务结论（BA2 的 excluded_protocol）仍由真实命令写入，脚本注释与作者报告偏离 4 都写明了。**可接受**；建议在场景 11 的 samples README 里补一句（当前只在脚本注释与报告里）。
  3. `set_stages_paused` 直接改 `workflow_state.stages_json`——与既有测试夹具（`test_irl_cross_stage.py`）同款，改的是**阶段环境状态**（独立阶段全暂停是团队研究图命令的前置口径），不是伪造业务结论。**可接受**。

## 8. 给交接文档三节素材的订正意见

- 「权限与数据」：无订正；素材（invalidate 数组按命令而异、409 后须重取 `context_version`、成员/属主投影分开）都能在样例（08 的 split/links 回执、20-commit-stale-preview）与代码里找到出处。
- 「刷新范围」：无订正；场景 3/11 的回执 `invalidate` 与 `metric_changes` 抽查成立。
- 「unknown、零、空值」：无订正；`metric_changes: null`（issue `metric_changes_unavailable`）与 `[]` 的区分、`0 + certain:true` 与 `null` 的区分在样例与既有测试里均有出处（抽查 ≥3 条/类）。
- 一处**建议补强**：场景 11 样例未单独造「未知 `snapshot_id` 404」与全格式导出（作者未验证范围 1 已如实自报，`test_irl_cross_stage_outputs.py` 已覆盖）——维持作者口径即可。

## 9. 建议（Should）

1. **场景 10 交付态与清单 `start_state` 不一致**：样例链在起始任务上把撤回**提交**了（无恢复步），交付态 B 行已 `withdrawn`，而清单 `start_state` 与任务书原文写「留 B 库那条可撤回」。建议：录制样例后补一次 restore（或把 start_state 文案改为「已演示撤回，可先恢复再重演」）。前端影响小（样例链完整、restore 也是产品动作），故为建议级。
2. (a) 的用法示例路径改通用写法。
3. 场景 11 的 samples README 补一句「协议排除理由行 `handoff-wr-1` 为预置参考数据」。
4. M4 缺口的最小钉子（见 §5）。
5. 「三份团队造数夹具同源」类的历史建议（B4b-2 复审建议 3）继续有效，不重复展开。

## 10. 未验证范围

1. 变异只打在种子脚本上，未对测试文件本身做变异（任务书五条变异均针对脚本行为）。
2. 样例比对采用「重新生成 + 规范化逐文件比对 + 三场景真重放」的组合；未对 199 步逐一人工重放（任务书允许该替代）。
3. 任务 2 / 任务 3 的非主链分支（损坏快照、权限失败、旧策略修订等）未单独造数——作者未验证范围 2 已如实自报，对应套件已覆盖。
4. INT-A 落定后任务 2 样例需重跑 `--samples` 一次（作者偏离 1，主控已知）。
5. 真浏览器（`*.browser.cjs`）未跑——纯后端交付。
6. 作者报告的「十一个场景核对表」逐格数字与我的探针断言在语义上一致；我未逐格比对作者 `observed` 的每个键值（我的断言是独立读库/读接口的平行验证）。

## 11. 清理

删除（显式路径，均在 `E:/rf-irl-tmp/rev-intb/` 下）：`seedrun/`（含数据目录、样例、out.log——密码日志已由探针提前删除）、`seedrun2/`（同）、`mut/`（含 work 代码副本）、`noyes/`、`mrun-*`、`instance.log`、`instance2.log`。两个隔离实例（18793/18794）已停止并确认退出。清理前 E 盘余量约 15 GiB，全程 > 5.5 GiB 停线。保留：`D:/rf-irl-scratch/int/INT-B/` 的本报告、`review_probe.py`、`review_sampdiff.py`、`review_mut.py`（可复放）。复审副本 `git status --porcelain` 为空。
