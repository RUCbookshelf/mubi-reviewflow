# BACKEND_TO_FRONTEND —— 导入更正·多份报告·PRISMA 对账 / 分析代码与 R 复算导出 / 检索质检（后端交付回执）

> 状态：**定稿（2026-11-26）**。三条任务线与两处 PRISMA 缺陷修复都已在集成分支上，通过了各自的独立复审，并在最终实现提交 `0a71692` 上通过了全量验证。两份异构终审的结论是 PASS 与 PASS-with-notes（须修均为 0，见 §0.3）。
> 依据 `07-backend-to-frontend-template.md` 的四节结构。有关联的复审结论与日志用相对路径给出。

## 0. 先读这三条

### 0.1 发布顺序约束：本后端不能脱离新前端单独发布

导入时的身份判定改为「**拿不准就暂存待核，不自动合并**」。被暂存为「身份待核」的题录**不进文献表、不进任何队列**，现有界面里没有任何页面能显示或处理它们（旧版「标题去重」页只列已经进文献表的文章）。因此：

- 新后端 + 旧前端 = 用户导入后会看到「本次导入数」变少，却找不到原因，也无法处理这些题录。
- **必须与新前端一起发布**；前端至少要先接上「身份待核」的查看与三项处置（同一报告 / 不同报告分别保留 / 稍后处理）。

### 0.2 两处 PRISMA 流程图缺陷的来源说明（请前端验收时知悉）

| 项 | 说明 |
|---|---|
| 缺陷 A | 填了纳入研究数后点「核验并生成」，仍提示「纳入研究数 · 未填写」 |
| 缺陷 B | 流程图左侧第三阶段的英文行 `Included` 被自动翻译回中文，显示成「纳入」 |
| 来源 | **用户在 v2.1.5 服务器部署上临时发现、临时授权修复**；不属于本次三项后端任务书的范围，也不是后端执行者擅自改动前端 |
| 改动面 | 仅 `custom_frontend/index.html` 两处逻辑（缺项检查末尾的过滤；流程图容器加 `data-rf-verbatim` + `prLocTpl` 的参数位分类）+ 注释；共 5 个提交，见 §1.2 |
| 不在本次范围 | v2.1.5 服务器版**未更新**（用户裁定不做热修分支）；该修复随集成分支走 |
| 已知限制 | 理由文本按「是否等于预设词表的值」判断是否翻译：用户手输的文本恰好等于某条中文预设理由（如手输「研究设计不符」）会被当作预设翻译；恰好等于英文译名则原样。属按值匹配的固有歧义 |
| 既有红灯 | `test_r10_u6_browser.cjs` 的 F66 在基线上就是红的（与本次修复无关） |
| 随码说明 | `docs/maintenance/USER_REPORTED_PRISMA_FIXES_20261123.md` |

### 0.3 复审方式披露

- 2026-11-24 23:10 之前的独立复审由 **oc-ds 的新实例**完成（与作者同模型、独立上下文，**非异构**）；此后用户新增了 g-flash，复审改为**异构**：oc-ds 写的阶段由 g-flash 审，g-flash 写的阶段由 oc-ds 审。
- 主控（协调者）对每份交付做了独立验证：重跑测试、自造验收矩阵之外的边角夹具、亲手做变异确认测试有判别力。
- 各阶段复审报告在 `reviews/`（相对路径）。清单与最终结论如下；首轮 FAIL 的阶段都是整改后经差额复审才放行的：
  - PRISMA 缺陷修复：`prisma-fix-review.md`、`prisma-fix-review-r2.md`、`prisma-fix-review-r3-hetero.md`——三轮均 PASS-with-notes；末轮指出的唯一测试缺口（导出物没有断言）已由补充修复 `14515ee` 补齐并经主控验证。
  - 任务 1：`t1-b1.md`（首轮 FAIL，发现并入下一轮整改）、`t1-b2.md`（首轮 FAIL → 两轮整改，差额 PASS 记在 `t1-d.md` 末节）、`t1-b3a.md`（首轮 FAIL → 增量整改 → 差额复审 FAIL → 第四轮整改，随 `t1-merge.md` 的主线复审放行）、`t1-b3b1.md` 与 `t1-b3b2.md`（首轮均 PASS-with-notes；差额 PASS-with-notes / PASS）、`t1-b3c.md` + `t1-b3c-delta.md`（首轮 FAIL → 两轮整改 → Delta-2 PASS-with-notes）、`t1-b4p.md`（PASS-with-notes，含差额 PASS）、`t1-d.md`（PASS-with-notes，含 Delta PASS；查出的一条残留转入收尾阶段）、`t1-e.md`（PASS-with-notes，含 Delta PASS）、`t1-f.md`（PASS-with-notes，含 Delta-2 PASS-with-notes）、`t1-merge.md`（PASS-with-notes）、`t1-b4a.md` + `t1-b4a-delta.md`（PASS-with-notes；含 R3 差额 PASS-with-notes）、`t1-b4b1.md`（PASS-with-notes；收尾整改的差额复审无必须修）、`t1-b4b2.md`（首轮 FAIL）+ `t1-b4b2-delta.md`（PASS-with-notes；收尾小整改经主控核对通过）、`t1-g.md`（PASS-with-notes，无「须修」；收尾差额复核通过）。
  - 任务 2：`t2-a.md`、`t2-b.md`（均 FAIL）→ 整改 → `t2-final.md`（终审 PASS-with-notes）。
  - 任务 3：`t3-a.md` 至 `t3-e.md` 五轮首轮均为 FAIL，逐轮整改；`t3-e.md` 内含差额复核 1–3，最终 PASS-with-notes、无必须修（最终提交 `26ddcca`）。
  - 集成阶段：`int-a.md`（PASS，须修 0）、`int-b.md`（PASS-with-notes，须修 0；收尾小整改后的差额复审见 `int-b-delta.md`）、`int-c0.md`（合跑修复，只动测试文件；由全量验证覆盖）、`int-d.md`（预览明细读门与运行复核确认的权限修正；PASS-with-notes，收尾差额复核 PASS）、`int-e.md`（记录清单 CSV 导出不再静默忽略快照编号；PASS-with-notes，须修 0）、`int-c.md`（全量验证，两轮：第一轮在 `c62654a` 上、第二轮在最终提交 `0a71692` 上，均对基线零回归；复审见终审甲）；两份终审：`final-a.md`（**PASS**——须修 0、应修 0、建议 2；并入正确性、联验、全量验证的如实性、交接文档接口与验证部分，其中不实 / 夸大 / 过时陈述 0 条，6 个跨线变异全部变红）与 `final-b.md`（**PASS-with-notes**——须修 0、应修 1、建议 4；造数脚本、样例、可复现性与交接文档的样例 / 权限部分）。
  - 终审乙的应修 A-1（「样例卫生测试缺 JWT 断言」）经主控复核**不成立**：该测试里有 JWT 形态与 `Bearer ` 断言；复审者的变异是把脱敏改成「省略该键」，令牌并不会落进样例，属等价变异——主控用「令牌键不再脱敏」的变异复测，该测试变红。它提出的两条文档措辞订正（起始状态任务共 12 个、场景 10 的恢复链只录在演示任务上）已采纳；建议 B-1（清单测试的键名黑名单只认单数 `password`）属实，作为后续加固项保留，本次未改。

## 1. 交付版本和运行

### 1.1 分配范围

| 任务 | 完成情况 |
|---|---|
| 任务 1 导入更正、同一研究多份报告、PRISMA 对账 | 已完成：**B1** 身份与来路（迁移 10 / 11 / 13：导入发生记录、稳定文件标识、五个导入入口同一套身份判定）；**B2** 更正命令（迁移 14：预览 → 提交 → 回执、幂等键、清理队列；撤回、修正版替换、恢复、历史误并拆出、仅清理原件、永久清理）；**B3a** 研究–报告多对多结构（惰性升级）；**B3b-1** 研究图命令（迁移 12 / 17）；**B3b-2** 报告检索状态与全文处置（迁移 15）；**B3c** 综合输入守卫与效应选择理由；**T1-D / T1-E / T1-F** 撤回与归档语义、导入入口统一、活动视图口径；**B4a** PRISMA 对账与冻结快照（迁移 16）；**B4b-1** 同快照导出、稿件 / Table 1 / 证据地图的纳入集合（迁移 18）；**B4b-2** 共同计数基准与跨阶段组合用例；**T1-G** 字段来源与更正（迁移 19）。每一条线都有独立复审结论（2026-11-24 23:10 之前为同模型独立实例、之后为异构，见 §0.3） |
| 任务 2 分析代码与 R 复算导出 | 已完成：预览与 ZIP 两个只读端点、三档支持级别、14 条经独立 R 对照的「可复现」口径、入库的证据生成工具 |
| 任务 3 检索质检 M1–M4 | 已完成：基准集与回测、候选词、语法校验、PRESS 复核（M5–M7 留待后续，按任务书） |
| 用户临时报告的两处 PRISMA 缺陷 | 已完成（见 §0.2） |

### 1.2 源代码

| 项 | 内容 |
|---|---|
| 基线 | `30836898bbfd30094231e394a8c724e4bc0b73cd`（分支 `codex/reviewflow-product-audit`，全产品审查保持暂停、未改动） |
| 集成分支 | `feature/import-report-lifecycle-20261123`；**最终实现 SHA `0a71692`**（`0a716920176d2d7c8d6df5165a74286ef20f0993`）。它之后的提交只含验证日志与交接文档；全量验证跑在 `0a71692` 上 |
| 缺陷修复 | `fix/irl-prisma-wizard-user-reported` @ `eda15e3`：`0bc59c3` → `616284e` → `14515ee` → `33e92b8` → `eda15e3` |
| 任务 1 | 主线 `feature/irl-1-import-corrections` @ **`4b4ce44`**（`4b4ce4459b5a2bb9ae8b83d39342f1eebd36460d`，并入集成分支的就是它）。并入主线的分支与关键提交：`feature/irl-1b-study-links`（B3a + B3c）、`feature/irl-1c-entry-unification`（入口统一 @ `0cf085c`）、`feature/irl-1d-package-version`（任务包清单版本）、各整改旁支（T1-D @ `f10ea24`、T1-F @ `db2e651` 等）；B4a 在主线内完成四轮（`057ed1e` → `32a6025` → `1497520` → `fc855ac` → `5cd2628`）；`feature/irl-1e-cross-stage`（B4b-2：`3f65095` → `53e20dc` → `73f5efe` → `928860d` → `1f8f58a`）；`feature/irl-1g-field-provenance`（T1-G：`0a21313` → `f824cf3` → `12e4fae` → `435003f` → `6dc2f39` → `70627a4`）；`feature/irl-1j-outputs`（B4b-1：`934a687` → `cc32208` → `0dbfd20` → `2b3ae40` → `514a317` → `3b14bf8`） |
| 集成阶段 | 造数脚本与样例 `feature/irl-int-b-seed`（`4aa226f` → `9ea2e87` → `3f54607`）；测试合跑修复 `feature/irl-int-tests-register-limit`（`020ab35`，只动测试文件）；两处权限修正 `feature/irl-int-details-gate`（`0ec6dc2` → `3e532ae`）。集成分支上的合并提交依次是 `d6b9e4c`、`984a1c1`、`4c4e66e`、`304dd16`、`4ad3056`、`3ef97f0`、`0fc208d`、`c62654a`、`0a71692`（并入记录清单 CSV 导出的修正 `feature/irl-int-records-snapshot`：`15b136d` → `604ca35`） |
| 任务 2 | `feature/irl-2-r-reproduction` @ `d8366de`：`00204bc` → `0bc3e56` → `362e55f` → `ca4ea51` → `b9d8449` → `47091da` → `28bcee7` → `91392b2` → `d2c7a79` → `d8366de` |
| 任务 3 | `feature/irl-3-search-quality`：`3d37a4b` → `b6dfc01` → `8bfceba` → `8f56fe6` → `491b71d` → `0efa6f1` → `44393b2` → `35f9190` → `2ccec7f` → `352135e` → `d7917d2` → **`26ddcca`**（最终提交，已由差额复核 3 确认） |
| 推送状态 | **全部仅在本地，未 push**（用户未令推送） |

### 1.3 开发环境

| 项 | 内容 |
|---|---|
| 操作系统 | Windows 11（10.0.26200，x64） |
| Python | 3.12.13（虚拟环境 `E:/rf216-scratch/validation-venv312`）；未新增任何 Python / npm / R 依赖 |
| 依赖安装 | 与仓库现状相同（`build/requirements-app.txt`、`build/requirements-test.txt`）；本次未执行任何安装 |
| 运行命令 | **桌面 / 本地**：`python build/launcher.py`（仓库既有启动方式；它固定以桌面模式运行）。**服务器模式**（造数产出的数据目录要用它才有团队入口；与 `docs/deployment/UBUNTU_SERVER.md` §4 一致）：①`python -X utf8 build/scripts/irl_handoff_seed.py --data-dir <独立数据目录> --yes`（标准输出里打印四个账号的一次性密码，请从屏幕复制，**不要重定向到文件**）；②`REVIEWFLOW_MODE=server COBOOKSHELF_DATA_DIR=<独立数据目录> python -c "import sys; sys.path.insert(0, 'build'); from launcher import build_app; import uvicorn; uvicorn.run(build_app(), host='127.0.0.1', port=18713, log_level='warning', proxy_headers=False)"`（**不要用 `build/launcher.py` 启服务器**——它见到 `REVIEWFLOW_MODE=server` 会拒绝启动并以 2 退出；端口就是 `port=` 的值，避开 8613）；③就绪判据：`GET http://127.0.0.1:18713/api/health` → `{"status":"ok"}`。API 基址 `http://127.0.0.1:<端口>/api`。**实测**（全量验证时）：`irl_owner` 登录 200；任务列表里场景 01–11 全在；`GET …/review-corrections/capabilities` 200；未登录访问 `/api/tasks` 得 401。注意任务 id 含中文，拼进 URL 要做 percent-encoding |
| 离线/联网 | 全部功能离线可用；不发起任何外部网络请求 |
| R（任务 2） | R 4.6.1（`D:/R-4.6.1`）+ metafor 5.0-1；复算命令：在解压后的下载包目录执行 `Rscript run_analysis.R`。**「可复现本次试算」的结论绑定这一组版本**（脚本 v1 + R 4.6.1 + metafor 5.0-1）；升级任一版本须重跑对照并重新晋升 |
| 不安装 R 包 | 产品不替用户安装；脚本对 metafor 的依赖在 README 与脚本头部如实声明 |

### 1.4 权限与数据

- 全部验证使用**合成数据**与独立测试目录；文档与夹具不含可用令牌、密码或私人研究数据。
- 合成账号与验收任务由一键造数脚本创建：`python -X utf8 build/scripts/irl_handoff_seed.py --data-dir <独立数据目录> --yes`（可选：`--samples <目录>` 逐动作录制请求 / 响应、`--manifest` 输出清单、`--only 1,3,11` 只建指定场景）。脚本在自己的进程里设好数据目录与服务器模式，然后走真实的 HTTP 处理路径（不是直接写库造业务结论）。每次运行建四个账号：`irl_owner`（属主）、`irl_adjudicator`（有裁决权的成员）、`irl_member`（普通成员）、`irl_readonly`（有裁决授权但被关掉筛选参与权的只读成员），以及十一个场景的起始状态任务（任务名带场景编号；场景 11 多一个未核对的对照任务，所以一共是 12 个任务）。**不带 `--samples` 时只建这些起始状态任务**；带 `--samples` 时会另建十一个名称带「-演示」的任务并把动作链走完（演示任务与起始状态任务在同一个数据目录里，靠任务名区分）。所以做界面验收请用不带 `--samples` 的运行；要重新录制样例，请另用一个数据目录。脚本不建「无关用户」——要演示无权限访问，自行注册一个新账号即可。**护栏**：数据目录落在仓库的 `build/data/` 之内或主检出之内会拒绝运行；没有 `--yes` 会先停下要求确认。
- 登录方式：四个账号的密码每次运行随机生成，**只在脚本的标准输出里打印一次**，请从输出里复制；清单、样例和本文档都不保存密码，样例里的令牌一律是 `"<redacted>"`。取令牌：`POST /api/auth/login`；之后每个请求带 `Authorization: Bearer <令牌>`。
- 服务器模式下团队入口才可见：用造数产出的数据目录启动应用时必须设 `REVIEWFLOW_MODE=server`，否则看不到团队入口（脚本自己运行时已设好）。

### 1.5 存储和升级

| 线 | 存储 | 升级 | 备份与恢复 |
|---|---|---|---|
| 任务 1 | 任务目录下属主库与各成员库；`import_history.sqlite3` | `workflow_migrations` 新增号段 **10–19**（基线已占用 1–9）。已落地：**10**（导入发生记录与稳定文件标识）、**11**（身份证据与事件，含后补的 `basis` 列）、**12**（研究别名：合并 / 拆分的历史映射）、**13**（来路状态回填）、**14**（更正命令协议：预览、操作记录、回执、清理队列、报告归档表）、**15**（报告状态：检索状态、全文处置、样本范围三表）、**16**（PRISMA 冻结快照：只增不改的快照表，六个触发器禁止更新 / 删除）、**17**（分析运行对报告 / 研究的依赖、运行的复核状态）、**18**（任务包导出记录表 `workflow_package_exports`：只记录最近一次导出的清单口径与快照集合，不改变导出行为）、**19**（字段来源表补三列：待核标记、复核时刻、写入标记的操作号；T1-G 两轮整改后经差额复审核对）。号段 10–19 至此用满，任务 1 之后再要迁移须另申请号段。另有两处**不占版本号的幂等补列**：`review_correction_operations.review_marking_json`（跨库标记结果）与 `import_history.sqlite3` 的 `import_files.archive_state`（原件是否已被清理）——都是缺列才加、旧库首次打开时自动补 | 每个迁移版本号升级前留可验证备份；二跑幂等（字节不变） |
| 任务 1 · 报告–研究关系表 | 每个筛选员库里的 `review_reports` | **惰性升级**：首次保存研究时才把主键换成 `(study_id, zotero_key)` 并补 `role/locator/basis/effective_version`；没用过研究归组的任务库保持原样。不改动 `coscreen/db.py` | 升级前在持写锁期间取 `{库}.pre-review-reports-composite.bak`（每次取新、校验后原子替换）。回退：停实例 → 关闭 WAL（删除 `-wal`/`-shm`）→ 用 `.bak` 替换主库 → 用旧版本代码启动 |
| 任务 1 · 任务包 | 整包 `manifest.json` | 清单新增 `data_version` / `min_reader` / `schema_versions` / `originals_state`；`schema` 仍为 `reviewflow.task-package/1` | 导入侧：`min_reader` 大于本程序读取器版本（2）→ 409 `package_requires_newer_reader`，**写入前拒绝、零残留**。**旧版本程序不认识 `min_reader`：含新布局库的包不得导入旧版本**（旧代码在该库上 `ON CONFLICT` 报错、`DELETE` 会静默删掉该报告在所有研究里的关联） |
| 任务 2 | 无数据库迁移；只读取已保存的运行 | — | — |
| 任务 3 | 任务目录下策略库 `search_strategies.sqlite3` | 策略库 schema **1 → 3**（2 是开发中间版、从未发布）；首次升级前留可验证 `.bak-v1`；二跑零 DDL；只读打开不升级 | 备份撞名、残缺、并发、旧版本回写等场景均不得锁死写入 |

## 2. 实际接口和前端接入

- OpenAPI：`openapi.json`（从交付源码与运行环境导出）。基线 389 个操作；并入三条任务线后共 **422** 个操作：新增 33、删除 0、声明有改动 **16**（明细见 `openapi-delta.md`；其中 8 个既有端点只是请求体里加了可选字段，逐个列在 §2 开头的表里）。
- 各线相对基线的接口差异（把 `$ref` 解开后，与基线的 `docs/openapi.json` 对比；交付版本的实测）：

| 线 | 新增 | 改动 |
|---|---|---|
| PRISMA 缺陷修复 | 0 | 0（纯前端） |
| 任务 2 | `GET …/analysis/runs/{run_id}/reproduction`、`GET …/analysis/runs/{run_id}/reproduction/bundle` | `GET …/analysis/synthesis`、`GET …/analysis/report`（可选 `run_id`：不传时行为逐行不变；回放响应带 `review_status` / `review_reason` / `review_marked_at`） |
| 任务 3 | 19 个，均在 `/api/tasks/{task_id}/search-strategy/quality/` 下（见 §2.3） | 0 |
| 任务 1 | 12 个（清单见 §2.1.1） | **参数有变化的 6 个**：`GET …/analysis/studies`（`scope`、`include_archived`、`links[]`、`context_version`）、`GET …/analysis/manuscript/preview`（`snapshot_id`、`articles_scope`、`mode`）、`GET …/evidence-map`（`snapshot_id`）、`GET …/prisma-metrics` 与 `GET …/prisma-metrics/records`（`mode`、`snapshot_id`、`review_status`、`issues`、游标分页）、`GET …/report-evidence`（`catalogue`、`include_archived`、归档生命周期字段）；**请求体加了可选字段的 8 个**：`POST …/import` 与 `POST …/import-batch`（`hold_for_replacement`、`search_run_id`）、`POST …/import-batches/{batch_id}/candidates/{review_id}`（`basis`）、`POST …/report-evidence/relations`（`sample_scope`）、`POST …/analysis/studies`（`links`）、`POST …/analysis/effects/{result_id}/select`（`reason`）、`POST …/analysis/manuscript/generate`（`snapshot_id`、`articles_scope`、`mode`）、`POST …/tables/characteristics`（`study_dimension`） |

### 2.1 任务 1 —— 导入更正、报告身份与 PRISMA 对账

#### 2.1.1 端点清单（以 `openapi.json` 为准；相对基线新增 12 个、声明有改动 14 个）

下表 `T` = `/api/tasks/{task_id}`。权限列里的「属主」= 任务属主（代码里的 `can_manage`）；「裁决 + 阶段全停」= 团队任务里拥有裁决写权限的成员，且初筛、全文、编码三个独立阶段都已暂停（没全停 → 409 `stage_locked`）；只读 / 降级任务一律 409 `task_read_only`；其余成员 403 `forbidden`。

| 方法 | 路径 | 用途 | 权限 |
|---|---|---|---|
| `GET` | `T/review-corrections/capabilities` | 能力声明与当前 `context_version`（预览 / 提交用的版本令牌）；待核字段数与清单 | 能看到任务即可 |
| `POST` | `T/review-corrections/preview` | 预览一条更正命令；不写业务数据 | 撤回 / 替换 / 恢复 / 拆分 / 清理类：属主；研究图与报告状态类：属主或「裁决 + 阶段全停」 |
| `GET` | `T/review-corrections/preview/{preview_id}/details` | 预览的逐行明细（游标分页，绑定 `context_version`） | 只有预览的作者本人能读；且须过该预览所属命令的角色门——研究图 / 报告状态类：属主或有裁决权的成员；其余命令：属主。不是作者的人：属主得 404，其他成员得 403 |
| `POST` | `T/review-corrections/commit` | 提交：请求体 `{preview_id, context_version}` + 请求头 `Idempotency-Key` | 同预览 |
| `GET` | `T/review-corrections/operations` | 更正操作历史（游标分页） | 属主看到任务内全部操作；其他成员只看到自己发起的 |
| `GET` | `T/review-corrections/operations/{operation_id}` | 单次操作的回执与逐行效果 | 属主，或这次操作的发起人；其他人 404 |
| `POST` | `T/review-corrections/operations/{operation_id}/retry-cleanup` | 清理步骤失败后重试（请求体为空；清理目标仍被占用 → 409 `purge_blocked`） | 属主 |
| `POST` | `T/review-corrections/recovery-occurrences` | 人工补录一条题录来源行（原件已清理、需要手工恢复时用）：请求体含 `report_id` 与题录字段（`title` / `authors` / `year` / `item_type` / `doi` / `basis`），须带 `Idempotency-Key`。补录的题录不进文献表、不计入识别与筛选；后续只能经拆分命令的 `options.recovery_occurrence_id` 启用 | 属主 |
| `POST` | `T/review-corrections/runs/{run_id}/review` | 人工确认某个分析运行已复核（须带 `Idempotency-Key` 与 `verdict`）。属主确认时：同键重放返回首次回执，并在属主库留一条审计记录 | 属主库里的运行：属主。成员自己库里的私有运行：该成员本人（只写自己库里的复核状态，不写属主库、不记审计操作行；重复确认是空操作，回执里的确认时间不变） |
| `GET` | `T/import-batches/{batch_id}/occurrences` | 批次内来源行明细（游标分页，绑定 `context_version`） | 能看到任务即可 |
| `POST` | `T/prisma-metrics/snapshots` | 冻结对账快照：`{context_version, mode, manual_cells}` + `Idempotency-Key` | 单人任务 = 属主；团队任务 = 「裁决 + 阶段全停」 |
| `GET` | `T/figures/prisma-flow` | 流程图 `format=svg\|png\|pdf`，可选 `mode`、`snapshot_id` | 同稿件预览的读门 |

既有端点的改动见 §2 开头的表。其中请求体新加的字段都是**可选**的，旧客户端不传时行为不变：`hold_for_replacement`（导入修正版时先扣住不激活，等 `replace` 命令来换）、`search_run_id`（目前恒可不填，自动接线未做）、候选决定的 `basis`（依据）、关系的 `sample_scope`、`POST …/analysis/studies` 的 `links`、效应选择的 `reason`、稿件生成的 `snapshot_id` / `articles_scope` / `mode`、纳入表的 `study_dimension`。

**团队任务里的权限（实测）**。下表是团队任务、三个独立阶段全部暂停时，用属主 / 有裁决权的成员（非属主）/ 普通成员三种身份各调一次的实测结果（数字是状态码；「有裁决权的成员」= 业务角色为 reconciler 的非属主成员）：

| 接口 | 属主 | 有裁决权的成员 | 普通成员 |
|---|---|---|---|
| `GET T/review-corrections/capabilities` | 200 | 200 | 200 |
| `POST T/review-corrections/preview`（研究图 / 报告状态类命令） | 200 | 200 | 403 |
| `POST T/review-corrections/preview`（撤回等仅属主的命令） | 过门后按内容 | 403 | 403 |
| `GET T/review-corrections/preview/{id}/details`（自己刚建的预览） | 200 | 200 | 建不了这类预览 |
| `GET T/review-corrections/operations` | 200（全部操作） | 200（只有自己发起的） | 200（只有自己发起的） |
| `POST T/review-corrections/runs/{run_id}/review`（运行在自己库里） | 200 | 200 | 200 |
| `POST T/review-corrections/runs/{run_id}/review`（属主库里的共享运行） | 200 | 403 | 403 |
| `GET T/prisma-metrics?mode=team`、`GET T/figures/prisma-flow?mode=team`、`GET T/analysis/manuscript/preview?mode=team` | 200 | 200 | 403 |
| `POST T/prisma-metrics/snapshots` | 200 | 200 | 403 |
| `GET T/analysis/studies?scope=shared` | 200 | 200 | 403 |

两点说明：①「仅属主的命令」与「重试清理」对非属主一律 403，而且是**先过门再查内容**——非属主不会从 404 / 409 里探到对象是否存在；②请求体或查询参数不完整时的 422 由框架层先于权限判断返回，三种身份一样。

这两行权限（预览明细、运行复核确认）在集成阶段发现过不一致并已修正：此前有裁决权的成员读不了自己预览的明细、成员自己库里的运行被标「待复核」后没有人能确认。独立复审见 `reviews/int-d.md`。

#### 2.1.2 命令族（`preview` 的请求体 `Command`）

每条命令 = `kind` + `scope`（**恰好一个**选择器）+ `options`。选择器只能是 `batch_id` / `file_ids` / `occurrence_ids` / `operation_id` / `report_id` / `study_id` / `new_study_label` 之一，且必须属于该命令允许的集合，否则 422 `invalid_command`（`params.field = "scope"`）；单次最多 1000 项，超出 413 `scope_too_large`。

| `kind` | 作用 | 允许的选择器 | 必填 / 主要的 `options` | 权限 |
|---|---|---|---|---|
| `withdraw` | 撤回一批来源行（按文件 / 批次 / 选定题录） | `batch_id` / `file_ids` / `occurrence_ids` | 计数处置三选一：`import_error_outside_scope`（错批次 / 不属于有效检索）、`eligible_search_removed_before_screening`（有效检索、筛选前移除）、`correction_after_screening`（筛选后更正）；可选对报告的归档 / 保留选择 | 属主 |
| `replace` | 修正版替换：用另一个已导入的批次替换这批来源行 | 同上 | `replacement_batch_id` | 属主 |
| `restore` | 恢复一次撤回 | `operation_id` | —— | 属主 |
| `split_report` | 把历史误并的报告拆开 | `report_id` | 二选一：`occurrence_ids` 或 `recovery_occurrence_id`；`assignments[]` 每项 `{object_kind, object_id, action}`，`action` 取 `keep_original` / `move_to_split` / `review_required`（不写 = 待核） | 属主 |
| `purge_original` | 只清理原件，不动题录 | `file_ids` | `acknowledged: true` | 属主 |
| `purge_withdrawn` | 永久清理已撤回的内容 | `file_ids` / `occurrence_ids` | `acknowledged: true`；可选 `include_unreferenced_attachments` | 属主 |
| `edit_study_links` | 改一份报告挂在哪些研究上（可新建研究） | `study_id` / `new_study_label` | 见下文「研究图命令」 | 属主或「裁决 + 阶段全停」 |
| `merge_studies` | 合并两项研究 | `study_id` | 同上 | 同上 |
| `split_study` | 拆分一项研究 | `study_id` | 同上 | 同上 |
| `set_retrieval` | 报告的全文检索状态 | `report_id` | `status` 取 `sought` / `retrieved` / `not_retrieved` / `awaiting_classification`；`attempt_date` 只接受日期 | 同上 |
| `set_report_disposition` | 报告在全文阶段的处置 | `report_id` | `status` 取 `included_report` / `companion_not_used` / `excluded_protocol` / `awaiting_classification`；伴随报告须给所属研究与主报告；协议排除须给现行协议的主理由 | 同上 |

#### 2.1.3 错误码与建议的前端动作

更正命令族的错误载荷统一是 `detail = {"code": …, "params": {…}}`；存储故障是另一种结构化形状。

| 状态码 | `detail.code` | 何时出现 | 建议的前端动作 |
|---|---|---|---|
| 409 | `task_read_only` | 任务只读或处于降级状态 | 禁用写入口 |
| 403 | `forbidden` | 当前用户无权执行这条命令 | 提示无权限 |
| 403 | （字符串 detail）`Import provenance requires verified task ownership.` | 任务属主的身份无法确认 | 提示稍后重试 |
| 409 | `stage_locked` | 团队任务的独立阶段没有全部暂停，就要改研究图 / 报告状态 / 冻结快照 | 先暂停阶段 |
| 404 | `not_found` | 批次、文件、预览、操作、报告、运行不存在或无权（`params` 指明是哪一个） | 刷新对象 |
| 422 | `invalid_command` | 请求体不合法；`params.field` 指出字段（`scope`、`cursor`、`kind`、`disposition`、`verdict`、`acknowledged`、`Idempotency-Key` 等） | 按字段提示 |
| 413 | `scope_too_large` | 单次范围超过 1000 项（`params.limit` / `params.count`） | 拆小范围 |
| 409 | `stale_cursor` | 翻页期间数据变了（`params.context_version`） | 从第一页重取 |
| 409 | `stale_preview` | 预览之后有人改了相关数据，或提交带的 `context_version` 与预览不符 | 保留用户已选的范围与选项，直接重新预览 |
| 409 | `preview_expired` | 预览已过 `expires_at` | 同上 |
| 409 | `dependencies_changed` | 预览以来依赖已变化（`params.issues`） | 同上 |
| 409 | `field_changed_since_preview` | 提交时发现某个字段已被改掉（`params: {report_id, field}`），整单不写；先于 `stale_preview` 判定 | 同上 |
| 409 | `idempotency_conflict` | 同一个幂等键被用于内容不同的请求 | 换新的幂等键，重新预览 |
| 409 | `purge_blocked` | 有对象不允许清理（`params.targets`） | 先处理列出的对象 |
| 410 | `original_removed` | 原件已被清理（`params: {batch_id, file_id}`） | 显示「原件已不可下载」 |
| 503 | `storage_unavailable`（结构化：`detail.error_code` + `message_key` = `import_review.storage_unavailable` + `retryable: true`） | 库被锁或读不到 | 提示稍后重试；同一个幂等键重试是安全的 |

PRISMA 对账与快照相关的错误有**两种载荷形状，按入口区分**——解析时请同时认 `detail.code` 与 `detail.error_code`：

| 状态码 | 码 | 何时出现 | 载荷形状 |
|---|---|---|---|
| 409 | `stale_preview` | 冻结时 `context_version` 与当前不符 | 指标类端点（`GET …/prisma-metrics`、`…/records`、`POST …/snapshots`）：`{code, params}` |
| 409 | `snapshot_requires_review` | 对账未完成就冻结；`params.blockers` 逐项列出缺什么，**不落快照** | 同上 |
| 404 | `not_found` | 指定的 `snapshot_id` 不存在、不属于所请求的模式，或无权 | 指标类端点（`GET …/prisma-metrics`、`GET …/prisma-metrics/records?cell_id=…`）：`{"code": "not_found", "params": {"snapshot_id": …}}`；稿件预览 / 稿件生成、证据地图、流程图：`{"error_code": "not_found", "message_key": "prisma_metrics.not_found", "params": {"snapshot_id": …}, "details": null, "message": "快照不存在或不属于所请求的导出模式。"}`（**没有 `retryable` 字段**） |
| 409 | `snapshot_expired` | 快照残缺、不可重现（导出类端点带 `params.reason`，如 `report_ids_unknown`） | 同上两种；导出类端点的载荷另带 `"retryable": false` 与 `message` |
| 422 | `invalid_command` | `GET …/prisma-metrics/records` **不带 `cell_id`（CSV 导出）却带了 `snapshot_id`**——CSV 导出不支持指定快照（冻结快照的记录请用带 `cell_id` 的 JSON 分页读）；团队任务里无权读团队数字的成员仍先得 403 | `{"code": "invalid_command", "params": {"field": "snapshot_id", "reason": "csv_export_not_available_for_snapshot"}}` |
| 409 | `package_requires_newer_reader` | 要导入的任务包要求更新的读取器版本；写入前拒绝、零残留 | 见 §1.5 |

#### 2.1.4 版本令牌、幂等与有效期

- **`context_version`**：`GET …/review-corrections/capabilities` 与每份预览响应都带。它覆盖 22 个工作存储（逐张列表见下文「更正命令的边界与语义」）；预览之后向其中任何一个写入，提交都会得 409 `stale_preview`。旧任务 / 未迁移的库没有版本追踪时是 `null`——此时不要带它去提交，按「无法乐观锁」处理。
- **幂等**：`commit`、`runs/{run_id}/review`、`recovery-occurrences`、`prisma-metrics/snapshots` 都要带请求头 `Idempotency-Key`（缺失 422 `invalid_command`）。`retry-cleanup` 不需要幂等键（它只推进清理队列里尚未完成的条目，重复调用是安全的）。同一用户、同一任务、同一键、同样的请求 → 返回同一份回执，可安全重试；同键但请求内容不同 → 409 `idempotency_conflict`。
- **有效期**：预览响应带 `expires_at`；过期后提交得 409 `preview_expired`，重新预览即可。

#### 2.1.5 可直接用于前端验收的合成任务与样例

造数脚本一次建好**十一个起始状态任务**（任务名带场景编号）和四个合成账号（§1.4），并在 `samples/` 里为每个场景留下逐步的「请求 → 响应」（每个子目录一份 `README.md` 说明这串请求在做什么、看哪几个字段）。任务书要求九类，这里给了十一类：

| # | 目录 | 起始状态 | 样例看点 |
|---|---|---|---|
| 1 | `samples/01-identity-review/` | 第二批导入因同 DOI 不同类型被暂存为「身份待核」 | 导入回执的 `awaiting_identity_review_count`、候选接口的 `identity_conflict` |
| 2 | `samples/02-withdraw-after-screening/` | 已做完初筛 / 复筛，有可撤回的批次 | 撤回预览的 `counts` 与 `metric_changes`、提交回执 |
| 3 | `samples/03-restore-after-withdraw/` | 一篇报告已撤回并归档 | 撤回回执的 `operation_id` / `reports_archived`、`/operations` 列表、恢复的 `counts.occurrences` |
| 4 | `samples/04-split-merged-report/` | 两批同 DOI 同载体的题录被并成一份报告 | 报告只有一份、两条来源行、`confirmed_duplicate_count=1` |
| 5 | `samples/05-two-reports-one-study/` | 两篇报告都已纳入 | `edit_study_links` 预览 / 提交、`created_study_ids`、`included_reports.all=2` / `included_studies.all=1` |
| 6 | `samples/06-one-report-two-studies/` | 同一份报告挂在两项研究上 | `/analysis/studies` 的 `links` |
| 7 | `samples/07-fulltext-not-retrieved/` | 一篇报告标记为「未取得全文」 | `set_retrieval(not_retrieved)` 回执、`reports_not_retrieved.db_registry=1` 且 `certain=true` |
| 8 | `samples/08-team-roles-and-conflict/` | 团队任务：属主、裁决成员、普通成员、只读成员 | 成员写决定后，属主用旧预览提交得 **409 `stale_preview`** |
| 9 | `samples/09-blocked-cleanup/` | 已撤回并归档，原件已清理 | `purge_withdrawn` 预览 `can_commit=false` + `purge_blocked`、下载原件得 **410 `original_removed`** |
| 10 | `samples/10-field-provenance/` | 两个来源的字段不同；B 库那条来源行可撤回 | 撤回预览的字段行与四个 `fields_*` 计数、逐行明细、提交回执 `field_changes`、`capabilities.fields_needs_review`；随后**恢复**的预览与回执（`fields_restored`、`field_changes[].action = "restore"`，值回到原值）。**撤回 → 恢复的全链录在演示任务上；起始任务停在「B 库那条仍可撤回」，可以照着样例亲手走一遍** |
| 11 | `samples/11-prisma-baseline-snapshot/` | 六行共同计数基准，已冻结快照；另有未核对的对照任务 | 六行的 PRISMA 数字、冻结回执的 `snapshot_id`、同一 `snapshot_id` 的流程图 / 稿件 / 证据地图、对照任务的草稿标记响应头 |

样例是在另建的「-演示」任务上录的，起始状态任务不会被演示动作改动。所以每个场景都可以照着样例亲手走一遍——例如场景 10 的起始任务里 B 库那条来源行仍可撤回：撤回预览 → 提交 → 恢复。

相对契约与任务书的实际差异见本节末尾的 10 条。

已确定的接口语义（后续阶段不改变）：

- **更正命令的边界与语义（B2 整改后定稿）**：
  - 撤回「还没激活」的行：该行离开待激活（批次与任务级的待激活计数如实减少），普通「激活」与任何旧入口都放不回；只有 `restore` 能恢复。重导同一文件产生的是**新的**暂存行，不是复活旧行。
  - 拆出历史误并：`assignments` 只接受服务端为**该报告**列出的可移动对象（决定、批注、编码值、编码笔记、附件各用自己的行 id）；属于别的报告的对象、不存在的对象、拿报告键当对象 id → 422 `invalid_command`。缺省动作仍是「待核」。
  - 清理原件后：按历史 `import_id` 与按批次 `batch_id` 的两条下载路径都返回 410 `original_removed`。原件状态由显式列 `import_files.archive_state` 表示（`available | missing | cleanup_pending | removed`），不再靠内容长度判断。
  - 归档的报告退出**所有**活动视图：`/articles`、各阶段队列、编码队列。读归档标记出错时这些视图返回可重试的 503，绝不把已归档的报告放出来（旧任务没有归档表时按空集处理，照常 200）。
  - 预览详情分页：范围内的每一行都能翻到；响应新增 `details_total` / `details_truncated`（契约未列的增量字段，便于判断截断）；撤回预览逐条题录给一行详情。
  - `context_version` 的摘要覆盖预览会计数的全部工作存储——现在是 **22 个**（决定、全文决定、批注、全文、编码值、编码笔记、编码维度、研究关联、研究、研究别名、效应、偏倚风险、DTA、定性发现、分析运行、分析运行对报告 / 研究的依赖、运行的复核状态、报告检索状态、报告全文处置、报告样本范围、旧标题组及其成员；摘要对内容敏感，同一秒内原地改写也会让版本变化）——预览后向其中任何一个写入，提交都会得 409 `stale_preview`。对照表在测试里是逐表硬对照（漏一张就红）。旧任务 / 未迁移的库没有版本追踪时给 `null`，不 500、不给空串。
  - 附件清理：目标路径解析后必须在本任务目录内；越界不删、记入 `cleanup_failed` 并写明原因。
  - 同一物理载荷的其他副本：只作信息提示（数量与例项），不阻断「清理原件」。

- 统一写入协议：`POST …/review-corrections/preview`（`Command`，无业务写入）→ `POST …/review-corrections/commit`（`{preview_id, context_version}` + `Idempotency-Key`）。预览绑定 `context_version`；任何相关写入（决定、批注、编码值、研究图、处置、检索状态、分析运行等）都会让旧预览失效 → 提交得 409 `stale_preview`。
- 幂等：同主体、同任务、同命令键、同规范请求 → 返回同一份回执；请求内容变了 → 409 `idempotency_conflict`。
- 导入身份：拿不准（类型/载体/年份/卷页冲突、同 DOI 但类型不符）→ 新记录暂存为「身份待核」+ 身份候选；只有可信证据（同 DOI 且类型与载体相容、同命名空间可靠标识且无出版冲突）才自动合并。人工处置：同一报告 / 不同报告分别保留 / 稍后处理；**确认「不同报告」后，重导、旧路由、AI 建议都不能覆写**。
- **五个导入入口同一套判定**（RIS、CSV、Zotero 本地、ERIC 站内检索、更新检索）：判定只看题录内容（DOI、类型、载体、题名、作者、年份、卷页、同命名空间标识），不看是否带来源键。要点：
  - 类型或载体冲突**优先于**年份差异——题名与作者强匹配而类型/载体不同（如学位论文 vs 期刊、预印本 vs 正式版）→ 暂存待核，**带不带 DOI 都一样**。
  - **弱相似不拦**：只有年份不同、只有作者不同、仅共享期刊级标识、只有一方有 DOI → 两条都激活 + 旧标题去重组提示，不产生「身份待核」。
  - 同一记录原样重导幂等；两个不同的有效 DOI 绝不自动合并；A~B 相似、B~C 相似不会自动把 C 并进去。
  - 同一篇文章带 DOI 从 RIS / CSV / Zotero 导入 → 自动并为同一报告（两条来源）；经 ERIC 或更新检索（受保护路径）→ 确认为同一报告但留在暂存，等用户确认元数据提案后生效（既有口径，未改）。
  - 受保护（已开始研究）任务的导入不自动激活——这是既有行为；摘要字段五入口同形（`staged`、`activated_new_total`、`n_duplicates`、`disposition_counts`、`identity_summary`、`parse_failed_count`）。
  - 同批分类的性能接近线性（5000 条约 5 秒；此前为平方级，5000 条要 4 分钟）。
  - 边界：命令行工具与「更新检索」的库函数路径仍是另一套机制（没有任何 HTTP 产品路径会走到）；`search_run_id` 的自动接线属于后续范围。
- **列表顺序不保证**：`/analysis/studies` 的列表与 PRISMA 对账里的 `sources[]`，在不同运行之间顺序可能不同。前端按 id / label 定位条目，不要依赖下标。
- `n_duplicates` 保持兼容：旧（非保护）路径仍由激活统计派生；受保护（已开始研究）路径由处置计数派生——两条路径对同一事件给出同一语义。
- 研究与报告：一份报告可挂多项研究、一项研究可有多份报告；`GET …/analysis/studies?scope=shared|personal`（缺省 `personal`，旧客户端可见集合不变）；`links[]` 每项含 `study_id, report_id, role, locator, basis, effective_version`；`include_archived=true` 时归档报告带 `lifecycle_state:"archived"` 出现在 `links[]`，`reports[]`（旧字段）恒只含在用报告。
- 综合输入守卫：两份报告之间有**已确认的共享关系**（同一研究 / 同样本 / 部分重叠）却挂在不同研究、各贡献一个选中效应 → 标准独立综合返回 409 `dependent_inputs_undeclared`（`detail.params.pairs` + `guidance`）；私有建议只给警告；没有任何关系时行为不变。守卫读的关系来源固定为属主库。
- **守卫 (a)（B3b-2）**：**同一份报告**为两个不同研究各贡献一个选中效应 → 409 `same_report_cross_study`（`params.pairs` + `guidance`，文案由后端给全文），除非该报告对这两个研究都声明了 `sample_scope.independence == "independent"`；读、写两处同判据。`sample_scope` 是关系上的可选字段（`POST …/report-evidence/relations` 可带；`GET …/report-evidence` 的条目带 `sample_scope`，缺失为 `null`）；关系类型枚举没有增加。
- **研究图命令（B3b-1）**：`edit_study_links`、`merge_studies`、`split_study` 走同一套预览 / 提交 / 回执；写的是属主库的权威共享图。权限：单人任务 = 属主；团队任务需要裁决权限且**独立阶段全部暂停**（否则 403 / 409 `stage_locked`）；只读 / 降级任务 409 `task_read_only`。合并不删源研究的 id（保留历史映射）；**不在报告之间复制数据**；移除一个带分析数据的研究关联时，必须逐个对象给出处置，否则预览 `can_commit:false`。
- **报告状态命令（B3b-2）**：`set_retrieval`（有没有拿到全文：`sought | retrieved | not_retrieved | awaiting_classification`，`attempt_date` 只接受日期）与 `set_report_disposition`（全文阶段处置：`included_report | companion_not_used | excluded_protocol | awaiting_classification`；伴随报告必须给所属研究与主报告；协议排除必须给现行协议的主理由）。权限同研究图命令。**不自动挂研究**；PDF 存在只能作为「已取得」的线索，不会因为下载失败被写成「未获取」；把「纳入」的报告改走会被阻止，须先改处置。`GET …/report-evidence?catalogue=true` 的条目带 `retrieval_state`、`full_text_disposition`（没记录 / 未决 = `null`）。
- **待复核标记（运行级）**：研究图或报告状态变化、以及撤回 / 替换 / 恢复 / 历史拆出，凡影响到已算过的分析运行，就把该运行标成 `requires_review`（写在运行所在的库；成员库里的运行也会被标）；旧运行仍可读、内容不变。`GET …/analysis/runs/{run_id}` 带 `review_status` / `review_reason` / `review_marked_at`；人工确认用 `POST …/review-corrections/runs/{run_id}/review`（带幂等键）：属主确认时同键重放返回首次回执；成员确认自己库里的运行时重复确认是空操作（权限见 §2.1.1）。
- **跨库标记不得静默**：这些命令的回执都带 `review_marking = {marked: {<库文件名>: 本次新标记数}, unavailable: [{library, code}]}`（`library_locked` = 那个库当时写不进，`library_unreadable` = 读不到）、`counts.analysis_runs`（跨库命中合计，不低报）、`counts.analysis_runs_incomplete`（有库没法检查时为 true）；只要有库不可检查或有命中，`review_required` 为 true。预览阶段对没法检查的库给 `warn` 级 issue `library_unavailable`（`params = {library, reason_code}`），**不阻断**。重试同一命令即可补标（标记幂等）。回执与 issue 里只用库文件名，不带服务器路径。
- **PRISMA 对账（B4a；独立复审与三轮整改后的差额复审均已通过，以下为复审实测确认的口径）**：
  - `GET T/prisma-metrics` 保留全部旧字段，追加 `context_version`、`snapshot_id`、`review_status`、`cells[]`（每格 `cell_id, value, origin, certain, issue_codes, basis`；未知 = `null` 不是 0）、`issues`、`study_ids` / `report_ids`。reviewer 与 team 两种模式都给。
  - `review_status ∈ incomplete | requires_review | current`：筛选没走完或有必填格未知 → `incomplete`；有暂定 / 失效层（来源类型未知、来路不全、检索记录不全、人工值缺失）、或从未冻结、或冻结后数据变过 → `requires_review`；全部已知且确定并与最近一次同模式冻结逐格一致 → `current`。**所以首次冻结之前不可能是 `current`**。
  - `GET T/prisma-metrics/records`：不给 `cell_id` 时是 CSV 导出，逐字节不变（**不支持指定快照**：带了 `snapshot_id` 得 422 `invalid_command`，不会被静默忽略）；给 `cell_id` 时 JSON 分页 `{snapshot_id, items, next_cursor}`，游标不透明、绑定版本，数据变了 → 409 `stale_cursor`。
  - `POST T/prisma-metrics/snapshots`（`{context_version, mode, manual_cells}` + `Idempotency-Key`）：版本不一致 → 409 `stale_preview`；未完整对账 → 409 `snapshot_requires_review` 且 `params.blockers` 逐项具体、**不落快照**；成功返回冻结的同一指标对象。`GET T/prisma-metrics?snapshot_id=…` 只读该快照，缺失 / 模式不符 404、残缺 409 `snapshot_expired`，**绝不悄悄换成当前版本**。权限：单人 = 属主；团队需裁决权限且独立阶段全部暂停；只读 / 降级任务 409 `task_read_only`。快照表只追加（数据库触发器拒绝 `UPDATE` / `DELETE`）。
  - 已归档报告不计入任何「当前」格与旧字段；预览的 `metric_changes` 与提交后的格逐项一致；旧字段里来源类型未知的活跃行以前会被静默漏掉，现在有专门的格 `records_identified.unclassified`（识别总数 = 三格之和）。
  - 人工填报的两格（`search_hits_reported` 网页命中数、`records_exported` 导出数）是**可选的**：填报时必须带依据，随快照保存；未填报以 `null` + 问题码 `manual_value_missing` 呈现，冻结不因此拒绝。**`current` 不以人工填报为前提**；首次冻结之前状态必然不是 `current`（「从未冻结」本身就落在 `requires_review`）。网页命中数**不会**被用来填充流程图的识别数。
  - 还有待激活的导入记录时 `review_status = incomplete`、冻结被拒（`staged_records_pending`）；读最近快照失败 → 503。
- **撤回来源行之后的流程图口径（裁定 D1-83；B4a 差额复审已独立复算成立）**：按「错批次 / 不属于有效检索」（`import_error_outside_scope`）撤回的行**离开识别数**，它出现的 `records_removed_before_screening.import_error_outside_scope` 是信息格、不参与减法（验收基准：撤一条错批重复行后 5 识别、1 去重）；按另外两种处置撤回的行留在识别数、离开去重数、计入各自去向格并参与减法——除非它是某个仍保留活动的报告的最后一行来源，或撤回时还停在暂存。三个去向格带 `subtracted_from_identified`。对账结果自带算术自检（不闭合 → `flow_arithmetic_mismatch`，block）。
  - 口径细节（差额复审订正）：算术自检里的「活动报告数」= 识别行覆盖的非重复报告键数、排除已归档（从目录侧派生，与「已筛 + 未筛」等价）；信息格不参与减法，前端据 `subtracted_from_identified` 决定一个去向格是否从识别数里减掉。
  - 两个问题码的呈现：`flow_arithmetic_mismatch`（`block`，`params` 带等式两边的数与四个分量）会阻断冻结；`flow_arithmetic_not_checkable`（`info`，`params` 带原因）不改变冻结行为。前端按严重度区别展示。
  - 预览 `metric_changes` 的三态：列表 = 确有变化；`[]` = 确无变化；`null` + issue `metric_changes_unavailable`（`reason: forbidden`，只在无权读团队数字时出现）。**前端不得把 `null` 当成 0 或「没有变化」。**
  - 冻结快照里只有业务数字、报告 / 研究 id 集合、人工填报的依据与确认人（`created_by` 只存用户 id），**没有会话令牌，也没有服务器路径**。
  - 撤回时给出的 `report_resolutions` 只对「失去最后一行来源」的报告生效；对其它报告给了归档 / 保留选择时，预览给出 `warn` 级 issue `report_resolution_not_applicable`（`params` 带 `report_id` 与 `requested_action`，不阻断提交，提交后该报告不归档）——前端应提示用户这一条选择不会生效。
- **字段级来源与撤回的字段效果（T1-G；独立复审 PASS-with-notes，两轮整改后的收尾差额复核通过，以下为复审实测确认的口径）**：
  - 导入、候选决定、接受元数据、AI 合并撤销、替换、历史拆出之后，后端为每个未撤回来源行 × 八个题录字段记一行「当前值来自哪个来源、值的哈希」。值与任何来源都对不上时不写（原行就是「这个值不是流水线写的」的证据）。
  - 撤回预览（`kind = withdraw`）只对撤回后仍在活动集合里的报告做字段判定：`counts` 追加 `fields_recomputed` / `fields_kept_manual` / `fields_needs_review` / `fields_kept_no_source`；`details` 与 `effects` 里每个被列出的字段一行 `{object_kind: "field", object_id: "<report_id>/<field>", effect: recompute | keep_manual | needs_review | keep_no_source, label: "<前值> → <后值>"}`（`label` 截到 120 字符）。判定：现值与幸存来源相同 → 不变；只由被撤来源提供 → 重算（幸存来源都没有值 → 置空；恰有一个值 → 取它；互相矛盾 → 保留并待核）；对不上任何来源但留下过来源行 → **人工修订，保留、不标待核**；从未留下过来源行 → **来源未知，保留并待核**；人工锁定的字段永不重算。最后一行来源被撤而用户显式保留报告时全部保留，不重算、不待核。
  - 提交在同一事务里执行重算并写来源行；回执追加 `fields: {recomputed, kept_manual, needs_review, kept_no_source}` 与 `field_changes[]`（不超过 200 条，超出带 `field_changes_truncated: true`）；`needs_review > 0` 时 `review_required` 为真。**保险丝**：提交时逐字段核对现值仍等于预览时的前值，否则 409 `field_changed_since_preview`（`params: {report_id, field}`），整单不写——它先于 `stale_preview` 判定。
  - 恢复（`kind = restore`）只把重算过的字段改回撤回前的值；撤回之后又被改过的字段不恢复，列一行 `effect: "requires_review"`、`label: "field_changed_since_withdraw"`；`counts` 追加 `fields_restored` / `fields_restore_conflicts`；撤回时写入的待核标记在恢复时清除。
  - `GET …/review-corrections/capabilities` 追加 `fields_needs_review_count`、`fields_needs_review: [{report_id, field, flagged_by_operation_id}]`（最多 200 条，超出 `fields_needs_review_truncated: true`）。预览与回执里不出现值的哈希与服务器路径。
  - 复审确认的三条边界：①身份**待核**的重复来源不参与「报告是否还有别的来源」的判定——撤回唯一已确认的来源且报告没有研究工作时，按缺省归档；②来源刷新失败时导入整体失败并回滚（符合「不吞异常」的裁定），但响应是没有结构化错误码的 500；③性能守卫（导入 200 条与 600 条的 SQL 语句数之比 < 4）只防「语句条数超线性增长」，行扫描量的回退靠耗时探针发现。
  - 存储：迁移 **19** 给 `workflow_field_provenance` 补三列（`needs_review`、`rechecked_at`、`flagged_by`），升级前备份 `.pre-irl19-fieldprov.bak`；另有一处不占版本号的惰性补列——预览表的 `field_changes_json`（逐字段计划随预览落库，提交时照原样执行，也是保险丝的核对依据；早期实现里的 `field_counts_json` 已不再写入）。接口路径与请求体没有变化（OpenAPI 的 operation 数不变，只有响应键追加）。
  - 恢复预览的 `details` 里字段行的 `effect` 取值有四个：`restore`（可恢复）、`requires_review`（撤回之后又被改过，`label` 为 `field_changed_since_withdraw`）、`keep`（信息项）、`clear_flag`（只清待核标记）。
  - `keep_manual` / `keep_no_source` 行的 `label` 是「现值 → 现值」（前后值相同——这两个字段不被改动）。
  - 预览 `details` 的存储：题录行（occurrence）与非字段行合计最多 1000 行（单次范围上限），字段行另有独立额度 `FIELD_DETAILS_LIMIT = 8000`（报告数上限 1000 × 8 个字段），所以每个被列出的字段行都能经详情分页到达；超出额度时 `details_truncated: true`。
- **同快照导出与纳入集合（B4b-1；独立复审 PASS-with-notes，收尾整改后的差额复审通过、无必须修）**：
  - **指定冻结版本导出**：下表各入口接受 `snapshot_id`，并回显**实际使用**的版本。未指定时走当前派生——仅当当前数字与最近一次冻结逐格一致才回显 id，否则不给（如实表示「当前派生」）。指定的版本不存在、不属于所请求的模式、无权 → 404 `not_found`；快照残缺不可重现 → 409 `snapshot_expired`；快照冻结时纳入报告集合未确定（`report_ids` 为 `null`）→ 409 `snapshot_expired` 且 `params.reason = report_ids_unknown`。**任何路径都不会悄悄换成当前版本**；报告归档后旧快照仍可读、数字不变。

    | 入口 | `snapshot_id` 位置 | 回显位置 |
    |---|---|---|
    | `GET T/figures/prisma-flow?format=svg\|png\|pdf`（**新增**） | query | 响应头 `X-ReviewFlow-Snapshot-Id` |
    | `POST T/analysis/manuscript/generate` | body | 响应头 `X-ReviewFlow-Snapshot-Id` |
    | `GET T/analysis/manuscript/preview` | query | JSON `snapshot_id` |
    | `GET T/evidence-map` | query | JSON `snapshot_id` |
    | `POST T/package/export`、`GET T/package/preflight` | （跟随任务内已冻结的快照；**这两个端点不接受 `snapshot_id` 参数**——`preflight` 传了会被忽略，`export` 的请求体传了得 422） | 响应头 `X-ReviewFlow-Snapshot-Id` / `X-ReviewFlow-Snapshot-Ids`（多模式时）+ 清单 `snapshot_ids` |
    | `GET T/prisma-metrics`、`GET T/prisma-metrics/records?cell_id=…`（B4a；`records` 的 CSV 导出不支持指定快照，带了得 422） | query | JSON `snapshot_id` |

  - **模式**：稿件生成 / 预览、证据地图、流程图都接受 `mode: reviewer | team`（缺省 `reviewer`，与 `GET T/prisma-metrics` 同一套约定）。团队任务要拿团队结论必须传 `mode=team`；team 快照配 `mode=reviewer`、reviewer 快照配 `mode=team` 都是 404。团队模式下读门先于一切 404 / 409：无权读团队数字的成员得 403。另外 `GET T/evidence-map` 的 `x` / `y` 是必填查询参数，只带 `snapshot_id` 会先得 422（到不了快照校验）。
  - **未核对的导出带草稿标记**（验收 P06）：不指定快照且 `review_status` 不是 `current` 时，流程图（SVG / PNG / PDF 同源）底部有一行 `DRAFT — counts not verified (review_status: <状态>). Freeze a PRISMA snapshot before citing this figure.`，响应头 `X-ReviewFlow-Review-Status: <状态>`；稿件的 PRISMA 两节开头带同一句。指定已冻结快照时不带。**读不到对账数字时**（不指定快照、而对账计算因存储故障没有返回结果）：流程图 / 稿件 / 证据地图仍返回 200，但状态标为 `unknown`（响应头 `X-ReviewFlow-Review-Status: unknown`）、带草稿说明，数字处画「—」或占位，**不会带旧数字**；对账模块自己判定的错误（例如读最近快照失败的 503）、归档状态读失败的 503、以及指定快照读取失败的 503 照常返回。
  - **流程图的数字只来自对账格**：独立出口与稿件内联图共用同一实现（`manuscript_builder.prisma_counts_from_cells`）：识别 = 三格之和，已筛选 / 已排除 / 拟获取 / 已评估 / 全文排除 = 数据库来源 + 其它来源，纳入 = `included_reports.all` / `included_studies.all`；去重与去重后两框取数据库来源与其它来源两分支之和（与指标页的合计一致）；任一格为 `null` 画「—」，不画 0；有来源类型未确认的记录时图注写明条数。稿件正文对未知数写 `an unknown number of`，表格留空。B4a 整改 R2 改格时图形自动跟随。
  - **默认输出的行为变更**（用户可见，前端要在界面上说明）：稿件的研究特征与参考文献、证据地图**默认只含纳入集合**（此前是全库非重复题录，会把初筛排除的也算进去）；Table 1 的行集合等于纳入报告集合，已归档报告连同其编码值不再残留。取回旧行为：稿件传 `articles_scope=library`；Table 1 传 `inclusion=matrix`。Table 1 另有可选的研究维度：body 里 `study_dimension=true` 时追加一列 `study_ids`（缺省关闭，列集合与旧版逐字一致）。
  - **纳入集合的口径**：当前模式下沿用编码队列口径（`included_set_caliber = coding_queue_stage2_include_excluding_archived`，响应里带这个字段）。筛选没做完时它与对账格**不等价**（实测：只做完初筛时编码队列给出 4 篇「当下能编码的」、格是 `null`；复筛做一半时是 1 篇；全部做完后收敛到同一集合）。正式导出应使用冻结快照（集合取自快照本身）。
  - **任务包**：清单新增 `snapshot_ids`（按模式分组的冻结快照，`{mode: [snapshot_id, …]}`，没有时是 `{}`）；迁移 **18** 建 `workflow_package_exports` 只记录最近一次导出，记录失败只写日志、不改变导出结果。
  - 关于新增的图形出口：契约写的是「原有入口增加 `snapshot_id`」，但后端此前没有独立的图形出口（流程图只内联在稿件里）；验收 P08 要求「从同一快照导出 SVG / PDF / PNG」且验收层含 API，所以补了这个只读端点。PNG / PDF 走稿件已有的同一转换路径，没有新增依赖。
- 效应选择理由：接口层可选；不传则效应列表里 `selection_reason_required=true`、运行快照 `selection_gaps` 列出缺理由的效应。**前端应把理由做成必填输入**（新界面）。
- **相对契约（`02-api-contract.md`）与任务书（`01-backend-handoff.md`）的实际差异**（主控逐句核对过两份文件；各线复审与两份终审均未再对此提出订正）：
  1. 契约错误表里的 503 **`storage_busy` 没有实现**：数据库锁忙与读不到一律返回 503 `storage_unavailable`（`retryable: true`），恢复动作与契约写的相同（未完成的命令可按原键重试；状态未知先查回执）。
  2. `effects.effect` 的取值超出契约枚举：撤回预览的字段行用 `recompute | keep_manual | needs_review | keep_no_source`，恢复预览的字段行用 `restore | requires_review | keep | clear_flag`。前端按「未知取值原样展示、不当成功」处理即可。
  3. 任务书「确认 `same_study` 时提示明确创建 / 选择研究及关联报告」：关系确认接口的响应里**没有提示字段**；服务端的硬约束是综合输入守卫（同一报告为两个不同研究各贡献一个选中效应 → 结构化 409 并带 `guidance`）。「确认关系时引导用户归组」要在界面上做。
  4. 任务书「明确排除证据可单独引用」：稿件与 Table 1 的自动内容只产出纳入集合；全库口径（含明确排除者）仅经 `articles_scope=library`（稿件）或 `inclusion=matrix`（Table 1）显式取得；单篇被排除报告的处置与理由经 `/export/decisions`、`/report-evidence` 等明细端点查询，**没有逐篇引用参数**（如需在稿件里单独引用某一篇被排除的报告，要先补契约）。
  5. 任务书「支持检索库 / 注册和其他来源分支、以前纳入与更新新增」：后两组数字后端对账不派生（见 §4 第 16 条）。
  6. 任务书「关系撤回依赖同一影响预览」：已确认关系的撤回沿用既有 `POST …/report-evidence/relations/undo`，不经过更正命令的预览（见 §4 第 17 条）。
  7. 任务书「旧 API 客户端通过服务端同一规则校验报告状态」：对**已归档报告**的普通写入（决定、批注、编码值等）本期不拦截，但归档报告不会被任何旧写入口重新放回活动视图（见 §4 第 12 条）。
  8. 契约「`file_id` / 发生记录绑定可空 `search_run_id`」：列已存在，但检索轮次的自动接线未做（恒为 `null`；见 §4 第 11 条）。
  9. 契约 `GET T/import-batches/{batch_id}` 的 `files[]` 与预览详情：响应另加了契约未列的 `details_total` / `details_truncated`（便于判断截断）。
  10. 新增了契约没有的只读端点 `GET T/figures/prisma-flow`（缘由见上方「同快照导出与纳入集合」）。

### 2.2 任务 2 —— 分析代码与 R 复算导出

- `GET /api/tasks/{task_id}/analysis/runs/{run_id}/reproduction?language=r`：只读取**已保存的那一次运行**，返回预览（支持级别、将打包的文件清单、`verification`）。
- `GET …/reproduction/bundle`：下载 ZIP（STORED；成员固定；确定性：同一运行重复下载字节相同）。
- 支持级别：`reproducible_pilot`（可复现本次试算）/ `r_starter`（R 起步脚本）/ `data_only`（仅导出数据与参数）/ `unavailable`。
- `verification` **始终是对象**：`status ∈ verified|not_verified`、`shape`（效应量、模型、区间方法、是否零格校正、SMD 用精确还是近似 J）、`unreproducible_reasons`；无法计算时 `shape=null` + 原因码。
- **响应语义变更（前端须适配）**：①`verification` 不再以 `null` 表示「未晋升」；②包内**不再有任何任务级标识**：`manifest.task` 整个移除，`specification.run` 去掉 `task_ref` / `project_id_replaced` / `project_id_present` / `scope_verified`，只留随机 `run_id` 与内容哈希 `snapshot_hash`（`bundle/1` 版本号未改，属字段语义变更）；③预览里的 `evidence_ref` 只给证据文件名（此前是仓库内相对路径）。
- **回放的是那一次保存的运行**：带 `run_id` 的 `GET …/analysis/report`、`GET …/analysis/synthesis` 与两个复算端点都只读回放**保存时**的结果，不按当前库重算（保存后改了效应值也不影响）。这是「产品内试算与 R 复算对应同一次运行」的保证，有用例钉住。
- 上限：效应行数 2000、包体 8 MiB；恰好等于上限通过，超出返回结构化 413（`limit_effects/total_effects`、`limit_bytes/total_bytes`），不产出半个 ZIP。
- `language=python`：本期不支持（如实返回不支持）——对应模型经同一组输入验证前不开放。
- 权限：只读本人任务；非参与者 403/404；`run_id` 属于别的任务 → 404/403 且不泄露存在性；快照损坏 → 结构化错误。
- **「可复现」的绑定条件**：脚本 v1 + R 4.6.1 + metafor 5.0-1；证据入库（`build/tests/fixtures/irl2/r-evidence/`，17 份 + 索引）；生成工具入库（`build/tests/irl2_make_evidence.py`，路径参数化）。
- **输入待复核标记**：`GET …/reproduction` 的响应，以及 ZIP 里 `manifest.json` 与 `specification.json`，各带一个 `review` 块：`review_status`（`current` / `requires_review` / `unknown`）、`review_reason`（原因码）、`review_marked_at`、`input_pending_review`（`review_status` 不是 `current` 时为 `true`）。README 多一节 `## Input pending review`，写明原因。**支持级别的判定不看复核状态**（待复核的运行照样可以是「可复现本次试算」）；状态读不到时如实写 `unknown`，绝不写成 `current`。回放的是保存的那一次运行，之后改了效应值也不影响。
- 样例：`samples/20-task2-reproduction/`（14 步）——同一 `run_id` 的复算预览（`support_level` / `script` / `files`）、包下载样例（`11-reproduction-bundle.json`、`12-bundle-contents.json`）记录了包内文件清单（成员名、未压缩大小、SHA-256）与四个文本成员的原文（`manifest.json`、`specification.json`、`README.md`、`run_analysis.R`）；ZIP 本身不入库，可按 §1.3 的命令重新下载、不支持的语言 400、不存在的运行 404。**没有单独造数的情形**（如实登记）：原始输入不完整只能按效应复算的「参考脚本 / 仅数据」状态、损坏的运行快照、无权限；这些情形以本节的文字说明、`openapi.json` 与入库证据 `build/tests/fixtures/irl2/r-evidence/` 为准。

### 2.3 任务 3 —— 检索质检 M1–M4

全部在 `/api/tasks/{task_id}/search-strategy/quality/` 下（19 个操作）：

| 方法 | 路径（相对前缀） | 用途 |
|---|---|---|
| GET | `capabilities` | 能力发现：`contract_version`、`actions`（读/写分开）、`dialects`、`store_schema`、`limits` |
| GET / POST | `benchmark-sets` | 基准集列表 / 创建（`purpose: term_development | independent_validation`） |
| GET / PUT | `benchmark-sets/{set_id}` | 详情（带 `store_schema`）/ 新修订（`expected_revision`） |
| POST | `runs` | 回测：固定集合版本、策略修订、目标库、导出完整性说明与上传结果 |
| GET | `runs`、`runs/{quality_run_id}`、`runs/{quality_run_id}/items`、`runs/{quality_run_id}/export` | 运行列表 / 详情 / 逐篇证据（分页）/ 结果导出 |
| PUT | `runs/{quality_run_id}/items/{benchmark_item_id}` | 人工补核（`expected_revision` + 证据），重算计数并产生新修订 |
| POST / GET | `terms`、`terms/{run_id}` | 候选词计算 / 只读回放 |
| POST | `lint` | 查询语法校验 |
| GET / POST | `press-reviews`、`press-reviews/{review_id}` | PRESS 复核的列表 / 开始 / 详情 / 更新 |
| GET | `appendix-quality` | 检索附录的复核段导出 |

接口语义与已知差异：

- 分页游标为不透明串，绑定数据快照；数据变了 → 409 `stale_cursor`。**无兼容期**（接口尚无前端消费者），旧书签游标同样 409。
- 列表与能力位带 `store_schema`（新库 3；未升级的旧库返回 1，此时质检读端点返回空结果且**不触发升级、不写盘**）。
- 回测**不写**活动筛选与 PRISMA 数据。
- 分子口径：回测分子 = 在实跑导出中找回的基准文献数。人工把条目改成「检出」只有两条路：①确认服务端算出的候选，且该候选与条目自身同一性相容（至少一个标识相等且无冲突，或无冲突的弱匹配）；②证据标识规范化后等于条目自身标识、且结果集中确有记录带该标识。带标识冲突（DOI/PMID/类型）的记录永不可确认。
- `pending` 为「各桶之和」（一个条目可能既未知又歧义）；前端展示去重后的待核数请用 **`pending_distinct`**。
- PRESS 回执按字段分权：评审人写检查项/意见/确认，策略作者**只能写回复**；同行回执必须由另一个用户提交。
- legacy（无属主）任务的 409 码与既有 `/search-strategy/*` 一致：`collaboration_owner_unset`。
- 任务整包不包含 `search_strategies.sqlite3`（既有缺口，非本次引入）。
- 策略库升级 1 → 3 时的**升级前备份（只增不改）**：规范名 `search_strategies.sqlite3.bak-v<原版本标记>` 只在该文件不存在时写；已存在（无论来自哪里、是否完好）就原样保留，另写 `…bak-v<标记>-<UTC 时间戳>`（同一微秒撞名再加 `-1`、`-2`…），每个标签保留最近 2 份额外备份（**刚写的那份永不被清理**，即使机器时钟回拨）。库内 meta 记 `schema_backup_path`（回滚用）、`schema_backup_sha256`、`schema_backup_from_version`、`schema_backup_prior_path`、`schema_backup_kind`（`canonical` / `extra`）。**同目录里所有 `.bak-v<标记>-<时间戳>` 都是历史升级前快照**，都可以用来回滚；`schema_backup_prior_path` 只指向规范名那一份，不代表只有它可用。备份写不出来（磁盘满、权限、目录被占、文件系统不支持硬链接且复制失败）→ 503 `storage_unavailable`，可重试，不留半截文件，不前进版本标记。非本程序命名的同前缀文件（手工副本等）不会被清理。
- 候选确认的错误指引 `guidance="fix_entry_identifiers"`、以及 `schema_backup_prior_path` / `schema_backup_kind` 的十语言词典**尚未登记**（前端接入时补词条）。
- 样例：`samples/21-task3-search-quality/`（12 步）——基准集及其条目、一次回测的汇总与逐篇结果、候选词提取、语法校验（含非法方言 400）、PRESS 自查、不存在的基准集 404。**没有单独造数的情形**（如实登记）：他人复核、旧策略修订、候选歧义、导出不全、过期写入、无权限；这些以本节的文字说明、`openapi.json` 与测试用例为准。

### 2.4 前端要刷新哪些数据、何时可以保留当前筛选 / 草稿

- **提交成功后按回执的 `invalidate` 列表刷新**（更正命令族的回执都带；取值是固定的一组域，由命令种类决定）：`imports`（导入批次列表与详情、待激活计数、文献列表 `/articles` 与 `/progress`）、`title_queue`（初筛队列与标题重复待核队列）、`full_text_queue`（复筛队列、全文检索状态与处置）、`coding`（编码队列、编码进度与导出）、`studies`（研究图 `analysis/studies`、目录）、`analysis`（分析运行列表——看每个运行的 `review_status`）、`prisma`（流程图数字与记录清单）、`report_evidence`（报告证据与关系）、`manuscript`（稿件、纳入表）、`ml_queue`（主动学习的排序队列，仅撤回与替换会带）。哪些命令带哪些域：撤回 / 替换带全部；恢复 / 历史拆出 / 永久清理带除 `ml_queue` 外的全部；只清原件只带 `imports`；三个研究图命令带 `studies` / `analysis` / `prisma` / `report_evidence` / `manuscript`；设检索状态另带 `imports` / `full_text_queue` / `coding`；设处置另带 `full_text_queue` / `coding`。
- **预览绑定版本**：预览响应带 `context_version`；提交时若数据已被别人改过 → 409 `stale_preview`（结构化，`params` 里带当前版本）。此时**保留用户已选的范围与选项，直接重新预览**即可，不要让用户从头再选。过期预览（`expires_at`）同理。
- **三种「未知」标记出现时**（都不是错误，但不要当成正常值）：
  - 回执里 `archive_state_unknown: true`：该回执的进度块是按旧口径算的（可能含已归档报告），下一次 `/progress` 以它为准；
  - 回执里 `review_marking.unavailable` 非空、或 `analysis_runs_incomplete: true`：有成员的库当时没法检查或写入，里面的分析运行可能还没被标「待复核」；对同一对象再提交一次同样的命令即可补标（标记是幂等的）；界面应提示哪些库（`library` 是库文件名）与原因（`library_locked` / `library_unreadable`）；
  - 运行读取里 `review_status: "current"` 且 `review_status_unknown: true`：复核状态当时读不到，按「未知」展示，不要显示成「已确认有效」。
- **已归档报告**：不出现在列表、队列、导出里，但按 id 的历史读取仍可用（`lifecycle_state: "archived"`）。后端**不拦截**对已归档报告的普通写入（见 §4），前端拿到 `lifecycle_state: "archived"` 的报告时应禁用其写入口；提交因「对象已变化」被拒时，先刷新对象再重试。
- **本地草稿**：筛选决定 / 编码值的草稿可以保留——更正命令不改写筛选员库里的决定与编码值（只移走来源行、必要时归档报告）。只有当草稿对应的报告被归档或被拆分到另一篇报告时才需要让用户确认归属。

### 2.5 `unknown`、零和空值的区别（接入时逐字段对照）

| 字段 | `null` / 缺省的含义 | 0 / 空数组的含义 | 不要做的事 |
|---|---|---|---|
| PRISMA `cells[].value` | 未知（算不出 / 没记录） | 真实的零 | 把 `null` 显示成 0（各格的定义见 §2.1「PRISMA 对账」） |
| `context_version` | 该任务没有版本追踪（旧任务 / 未迁移的库） | —— | 把它当成一个合法版本去提交 |
| 目录里的 `retrieval_state`、`full_text_disposition` | 没有记录 / 还没决定 | `not_retrieved` 是一个明确的记录 | 把 `null` 显示成「未获取」 |
| 旧 PRISMA 字段 `reports_not_retrieved_db` | 从未记录过检索状态 | 0 是已核实的零（仅当 `certain == true`） | `certain == false` 时显示成确定数字 |
| `study_ids: []` | —— | 这篇报告还没归到任何研究 | 把空数组当成「无权查看」（无权时整个字段给 `null`） |
| 任务 2 `verification.shape` | 这条运行不可复现（看 `unreproducible_reasons`） | —— | 把「仅数据」状态显示成「可复现」 |
| 任务 3 `pending` | —— | 各桶之和，一个条目可能同时落多个桶 | 展示待核数请用 `pending_distinct` |

## 3. 验收回执

### 3.1 怎么验的

| 类别 | 做了什么 | 证据在哪 |
|---|---|---|
| 静态检查 | 统一验证入口的第 2–8 步（三个 Python 校验器、三个 Node 校验器、Node 测试套件）；专项静态闸门：动态 SQL 白名单扫描、OpenAPI 导出一致性、入口覆盖、乱码闸门、PRISMA 向导源码契约、任务 2 静态门 | `logs/full-validation-summary.md`、`logs/suite-results.txt` |
| API + 数据库联验 | 三条任务线的接口测试都走真实的 HTTP 处理路径和真实的 SQLite 文件；团队场景真实建队、多账号；用存储级故障注入（库改名、缺列、独占锁）验证 503 与回执 | 各线复审报告（`reviews/`） |
| R 独立运行 | 任务 2 的对照证据用真实 R（4.6.1 + metafor 5.0-1）重新生成并逐叶比对；终审另用不依赖 metafor 的纯 R 实现独立推导 | `reviews/t2-final.md`、`build/tests/fixtures/irl2/r-evidence/` |
| 浏览器测试 | 只有两处 PRISMA 缺陷修复跑了真浏览器回归（12 项）；三项后端交付没有界面层，未跑浏览器 | 下文「PRISMA 缺陷修复」 |
| 变异 | 每个阶段主控与复审者都自造变异（把实现故意改坏，确认有用例变红）；集成阶段的两处权限小修：主控 4 个、复审者 6 个（5 个变红、1 个经行为对照确认为等价变异） | 各复审报告 |
| 一键造数 | 造数脚本从零运行、逐场景独立断言、样例全量重生成比对、真实启动 | `reviews/int-b.md`、`reviews/int-b-delta.md` |

- **平台**：全部在 Windows 11（10.0.26200，x64）+ Python 3.12.13 上完成；Linux / macOS 未测。
- **GitNexus 影响分析与变更核对**：索引停留在 `f56b066`（早于三条任务线的全部新文件），`impact` 对新文件与新函数查不到目标，对既有符号可用；每个阶段的执行者都先跑 impact，查不到时在报告里给人工调用点清点。提交前的 `detect_changes` 在 linked worktree 上恒返回「No changes detected」（已知限制），实际改动范围用 `git diff --name-only` / `--stat` 逐次核对——每个合并提交都只含预期文件。
- **禁改符号**：任务 1 的 `WorkflowRuntime.context`、`_screener_db`、`sync_shared_articles`、`sync_catalog`、`audit_response`、`ensure_analysis_storage`、`coscreen/db.py`（整文件）与任务 3 的 `_task_visible_to`，在交付版本与基线**逐字相同**（主控用 AST + 源码文本比对）；`custom_frontend/` 只有 `index.html` 一个文件有改动（PRISMA 缺陷修复）。
- **迁移、备份与回滚**：见 §1.5；每条迁移都有「升级前留可验证备份、二跑幂等（字节不变）、旧版本回写不锁死」的用例。
- **包体**：任务包的读取器版本闸门（写入前拒绝、零残留）有用例；复算包有上限（效应行数 2000、包体 8 MiB），超出返回结构化 413、不产出半个 ZIP。
- **异常时整单不写**：更正命令的提交在同一事务里执行（如字段保险丝 409 `field_changed_since_preview` 时整单不写）；导入后刷新来源失败则导入整体失败并回滚。
- **跨账号**：团队任务的属主 / 有裁决权的成员 / 普通成员 / 只读成员权限矩阵见 §2.1.1。
- **过程偏差披露**：第一轮全量验证的执行者曾把造数脚本的标准输出存成一个文件（里面有四个一次性密码）。主控复核时发现并立即删除；对应的临时数据目录当时已被清理（账号不复存在）；入库日志与本交接包里没有任何密码或令牌（装配前对全部复审报告与样例做了密码 / 令牌形态扫描）。此后规程明确：把输出重定向到文件也算落文件。

### 3.2 实际命令

```
# 单个测试文件（逐文件、各自全新的临时目录；任务 2 / 3 的文件同理）
E:/rf216-scratch/validation-venv312/Scripts/python.exe -X utf8 -I -B -m pytest build/tests/<文件>.py -q -p no:cacheprovider
# 全量验证（八步；第 1 步 = 整个 build/tests 目录一次 pytest 调用）
python -X utf8 -I -B build/run_validation.py --log-dir <日志目录>
# 一键造数（不带 --samples 时只建十一个起始状态任务）
python -X utf8 build/scripts/irl_handoff_seed.py --data-dir <独立数据目录> --yes
```

任务 2 带 R 的套件另设 `REVIEWFLOW_RSCRIPT`（指向 `Rscript.exe`）与 `REVIEWFLOW_R_EVIDENCE_DIR`（指向仓库之外的临时目录）。逐文件结果见 `logs/suite-results.txt`；验收矩阵条目与用例的对照表见同目录的 `acceptance-map.txt`（自动扫描，供抽查）。

### 3.3 结果

已可写定的部分：

- **最终全量回归**（集成分支最终提交 `0a71692`，同一入口、同一环境、同一台机器）：第 1 步整目录 pytest 耗时 1:04:38（3878.2 秒），**1 failed / 5762 passed / 12 skipped / 2136 subtests**。唯一的失败是 `test_upload_security_regression.py::…::test_u5p2_delete_rejected_while_inflight_same_process`——基线与集成预演里也是它红（整套负载下的时序抖动），单独重跑通过（单条 1 passed，整文件 50 passed）。第 2–8 步（三个 Python 校验器、三个 Node 校验器、Node 测试套件）全部通过（八步入口按设计在第 1 步遇红即停，其余七步用同一份计划补跑）。**与基线 `3083689` 逐用例对照：新增 791 条，「基线通过而现在失败」0 条，跳过状态变化 0 条，消失 0 条**；与集成预演对照：新增 509 条，回归 0 条，消失 4 条（是提交 `2ccec7f` 的一对一改名，全部通过）。额外闸门 15 个文件、262 条用例全部通过（含任务 2 带 R 的六个套件）。完整输出见 `logs/full-validation-summary.md`、`logs/junit-compare-vs-baseline.md`、`logs/junit-compare-vs-dryrun.md`、`logs/suite-results.txt`。

- 全量回归的对照底账（基线 `3083689`，统一验证入口 `build/run_validation.py`，本机）：第 1 步整目录 pytest 49 分 21 秒，**1 failed / 4973 passed / 10 skipped / 1922 subtests**（唯一失败 `test_upload_security_regression.py::…::test_u5p2_delete_rejected_while_inflight_same_process`，整套负载下的时序抖动，单独跑为绿）；第 2–8 步（三 Python 校验器、三 Node 校验器、node 测试套件）全部通过。集成分支用同一入口、同一环境跑并逐用例对照，结果见下方「最终全量回归」。
- **集成预演**（并入 PRISMA 修复 + 任务 2 + 任务 3@`352135e` 之前的 `35f9190`，集成分支 `dcfcfe9`，同一入口与环境）：第 1 步整目录 pytest **3 failed / 5256 passed / 11 skipped**（64 分钟），三条红都是整套负载下的时序抖动，单独重跑全绿（真浏览器的帮助入口用例等待 9 秒超时，单跑连跑两次绿；上传安全回归的两条时序用例，整文件单跑 50 passed）；第 2–8 步全绿。与基线逐用例对照：**新增用例 286 条**（PRISMA 10、任务 2 的 137、任务 3 的 139），**基线通过而现在失败 0 条**，**消失 0 条**，跳过无翻转；额外闸门与两条线的回归套件 22/22 全绿（含真实 R）。全部并入后的最终数字见下一条「最终全量回归」。
- PRISMA 缺陷修复（最终提交 `eda15e3`）：真浏览器回归 12 项全过（含三种综述模式的放行/拦截、DTA 选填、中文/英文界面、常用理由库、导出物不含标记）；静态与契约测试 35 项通过；旧套件 F07 通过、F66 为基线既有红灯。红侧：缺陷 A、B 的断言在基线上失败；两轮变异（M1–M10、N1/N3/N4h/N6）中除已补齐的两处外全部能让测试变红。
- 任务 2（最终提交 `d8366de`）：真实 R 下十个文件全绿（api 28、bundle 42、static_gates 20、acceptance_matrix 9、r_reproduction 23、r_evidence 15、OpenAPI 15、动态 SQL 25、entrypoint 8、team_entry 5）；入库证据用真实 R 重生成 17 份、逐叶比对 4670 项零差异；14 条「可复现」口径逐条与同形状证据一致。**异构终审（g-flash）独立验证**：自造 12 组数据，用不依赖 metafor 的纯 R 实现重新推导（PM 用估记方程求根、REML 用 profile 得分），与包内脚本、产品保存结果三方比对，最坏偏差 5.8e-13；对下载包逐成员做三层字节扫描（任务名的各种派生形式、账号、令牌、绝对路径）零命中。主控亲手变异：HKSJ 从不放大、判定跳过独立驱动器、README 泄露任务 slug、回放改为按当前库重算——均能让用例变红。
- 任务 3（最终提交 `26ddcca`）：**首轮五轮复审均 FAIL，逐轮整改后收口**——`t3-e.md` 内含差额复核 1–3，最终 PASS-with-notes、无必须修。主控在只读副本上重跑十四个回归套件全绿（能力契约 37 项 + 5 子测试、基准回测 47 项 + 139 子测试，其余十二个文件与上一轮相同）；主控四个变异在 `26ddcca` 上全部变红（上一轮在 `d7917d2` 上其中三个是绿的）；复审者自造三个变异，两个变红、一个经四组行为对照确认为等价变异。已接受的边界（如实登记）：外来文件恰好用了与本程序序号形态完全相同的名字时，备份剪枝无法区分；真实 FAT32 / SMB 与真实时钟回拨硬件未实测（用注入模拟）；19 位的合法 int64 会被判为非法。

## 4. 接入风险与已知差异

按最终状态整理；两份终审没有提出新的接入风险（终审乙的一条观察——列表顺序不保证——已写进 §2.1）。

**会阻塞界面入口的**

1. 身份待核的题录只有新界面能看到和处理（§0.1）——未接新前端前不要单独发布后端。
2. 综合输入守卫命中时，依赖 `selected_effects` 的读端点会返回结构化 409（此前会把同一样本的两份报告当独立研究算出一个结果）。存量任务里「两份同一研究的报告各挂一项研究且已确认关系」的配置会从「能算」变成「提示先归组」——这是有意的更正，前端需要把 `params.guidance` 展示出来。

**需要 UI 适配的差异**

3. 任务 2：`verification` 始终是对象；包内不再有任务级标识（§2.2）。
4. 任务 3：展示待核数用 `pending_distinct`；游标不透明且无兼容期。
5. 任务 1：效应选择理由在新界面应为必填；`scope=shared` 的研究图、`links[]`、`include_archived`、`lifecycle_state`。
6. 任务 1（B4b-1）：**默认输出的口径变了**——稿件研究特征与参考文献、证据地图默认只含纳入集合（此前是全库非重复题录）；Table 1 不再残留已归档报告；稿件内联流程图与新的图形出口改读对账格（混合来源的任务里数字会与以前不同）；未核对的导出带草稿说明。用户可见的行为变更，界面上要说明默认口径，并提供 `articles_scope=library`（稿件）/ `inclusion=matrix`（Table 1）取回旧行为的入口。另：新增 `GET …/figures/prisma-flow` 是契约之外的补齐（原因见 §2.1）。

**外部依赖与版本限制**

7. 「可复现本次试算」绑定脚本 v1 + R 4.6.1 + metafor 5.0-1；只在本机单一 R 环境验证过（Linux/macOS 未测）。
8. 旧版本程序不认识任务包的 `min_reader`（§1.5）。

**已知边界（未解决但不阻塞）**

9. `coscreen/cli.py` 与 `coscreen/living_review.py` 的库函数旁路本次未改（已确认没有任何 HTTP 产品路径走到旁路）。
10. 任务整包不包含策略库 `search_strategies.sqlite3`（既有缺口）。
11. 更新检索（living review）的增量入库走与 Web 导入同一套判定（经真实 HTTP 路径实测）；其库函数旁路（命令行）不在本次改动内；`search_run_id` 的自动接线属后续范围。
11a. **已归档报告的口径**（撤回最后来源并选择「归档」的报告，属主库 `review_correction_report_archive`）：
    - **不计入任何「当前」数字与导出**：`/articles`、三个工作队列、`/coding/queue`、`/progress` 三段、`/stage2/queue`、`/team-progress`、`coding_result` 单人分支的进度、编码导出（矩阵 / 长表 / 笔记 / 计数与 `/export/matrix`）、题录导出 `/export/ris`、高亮导出 `/export/highlights`、主动学习停止建议检查 `/al/stop-certificate/check` 的当前数字、批次详情的 `current_screening_total`、研究轨迹的 `current_progress` 三段（团队成员视角也读属主库的归档键）。写操作的回执里的进度同口径，但**读失败不会 503**：回执照常 200 并带 `archive_state_unknown: true`（读成功时不带）。PRISMA 的格（`GET …/prisma-metrics`）同样不计入已归档报告；稿件与纳入表的口径见 §2.1「同快照导出与纳入集合」。
    - **各导出端点的口径**（实测，全表见 `reviews/t1-f.md` 的 D2-5；以下是 B4a / B4b-1 之后的最终状态）：
      - **当前口径，已排除已归档报告**：`GET …/export/matrix`、`GET …/export/ris`、`GET …/export/highlights`、`GET …/prisma-metrics`、`POST …/tables/characteristics`（Table 1 的行集合 = 纳入报告集合）、`GET …/evidence-map`（默认只含纳入集合）。
      - **历史读，保留已归档内容（有意为之）**：`GET …/export/decisions`、`GET …/export/stage2`、`GET …/import-batches/{id}/export`（批次审计导出含已撤回原文）、`GET …/title-duplicate-reviews/export`、`GET …/ai-suggestions/export`、`GET …/report-evidence/export`、`GET …/appraisal/export`、`GET …/import-review/ai-assist/audit/export`。
      - **快照语义，不改**：`POST …/package/export`（任务包里的库原样带出，含已归档报告）。
      - **不按文献行集合**：`GET …/protocol/export`、`GET …/analysis/grade/export`、`GET …/analysis/runs/{run_id}/export`、偏倚风险共享运行的导出、研究轨迹导出、全文归档包。
    - **历史读，保留归档内容**：按 id 的读取（`lifecycle_state: "archived"`）、`/export/decisions` 与 `/export/stage2`（决定记录是审计痕迹；**行里不带归档标记**——已知边界）、已冻结的快照与任务包。
11b. **503 的载荷形状不统一**（两种形状：字符串 `detail` 与结构化对象；结构化对象里的 `message_key` 又按模块带不同前缀。裁定不做统一，如实列出，前端按 `error_code` 判断、词条按 `message_key` 前缀分别补）：
    | 失败点 | 载荷 | 说明 |
    |---|---|---|
    | 属主信息本身读不到（协作库损坏 / 被锁；属主解析在路由体内更早失败） | `{"detail": "任务属主状态暂时无法确认（协作库锁定或读取失败），请稍后重试。"}`（字符串，`Retry-After: 5`） | 既有全局处理器的行为，前端已有的翻译链适用 |
    | 归档表 / 属主库的归档键读不到（辅助是第一个失败点） | `{"detail": {"error_code": "storage_unavailable", "message_key": "import_review.storage_unavailable", "params": {}, "retryable": true}}` | 新的结构化形状；`/progress`、`/stage2/queue`、`/export/matrix|ris|highlights`、`/al/stop-certificate/check`、`/articles`、`/coding/queue`、`/team-progress`、批次详情在归档表读失败时都是它 |
    | 工作流模块内部的读取（如 `coding_result`） | 字符串 detail（该模块既有信封） | — |
    | 更正命令族的库被锁或读不到（预览 / 提交 / 明细 / 操作历史 / 运行复核确认等） | `{"detail": {"error_code": "storage_unavailable", "message_key": "import_review.storage_unavailable", "params": {}, "retryable": true}}` | 与上一行同一个 `message_key`；个别场景 `params` 里带 `reason` |
    | PRISMA 对账模块的存储故障（如读最近快照失败） | 结构化对象，`message_key` = `prisma_metrics.storage_unavailable` | 前缀不同，需要单独的词条 |
    | 任务 3 策略库被锁、读不到或备份写不出来 | 结构化对象，`message_key` = `search_strategy.storage_unavailable` | 可重试；不留半截文件 |
    另外三条实测边界（完整表见 `reviews/t1-f.md` 的 D2-2）：`/export/decisions`、`/export/stage2` 在归档表读失败时照常 200（历史读，不读归档键）；研究轨迹 `/trace/summary` 在属主可解析、归档表读失败时返回 200，并把 `current_progress` 的三段降级为 `{available: false, …}`，而在属主不可解析时是 503 字符串（不是降级）；`coding_result` 在属主不可解析下返回 200，归档表读失败时才是 503 字符串。四类写回执：属主在**提交之后**才失败 → 200 + `archive_state_unknown: true`（写入已生效）；属主在提交**之前**就失败 → 503 且未写入。
12. **对已归档报告的普通写入本期不拦截**（旧标签页对已归档报告提交决定、批注、编码值等）。现状：这类写入会落库；但归档报告不出现在 `/articles`、任何队列（含编码队列），也不进统计的活动域；下一次更正预览会把它们列为该报告的工作依赖。未拦截的原因是写入口分散（≥5 处）、没有单一的「按报告写入」卡点——不是风险级别问题（相关符号的影响面为 LOW）。**前端建议**：拿到 `lifecycle_state: "archived"` 的报告时禁用其写入口；提交因「对象已变化」被拒时，先刷新对象再重试。
13. `test_r10_u6_browser.cjs` 的 F66 为基线既有红灯。
14. **字段级来源与撤回（验收 C03 的字段层，阶段 T1-G）**（形状与数字已经 T1-G 复审及收尾差额复审核对；接口细节见 §2.1「字段级来源与撤回的字段效果」）。后端**没有**人工编辑题录字段的接口（契约没有定义，本期不新增）：「此后人工修订过一个字段」靠**值比对**识别——现值与该报告任何一个来源行都对不上、但这个字段留下过来源行 → 判为流水线之外的人工修订，**保留、不标待核**；从未留下过来源行 → 判为来源未知，**保留并标待核**。待核的清除方式本期只有一种：之后任何一次导入 / 候选决定 / 接受元数据带来与现值相同的来源值。**没有「人工确认某个字段」的命令**；前端如需编辑入口或确认入口，须先补契约。表里的 `locked` 列已预留（为 1 的字段永不重算），本期没有接口能把它置 1。预览与回执里不出现值的哈希与服务器路径。
15. **撤回来源行之后的流程图口径（裁定 D1-83；B4a 差额复审已独立复算成立）**。一条被撤回的来源行在图里只被计一次：按「错批次 / 不属于有效检索」撤回的行**离开识别数**（验收基准：撤一条错批重复行后 5 识别、1 去重），它出现的 `records_removed_before_screening.import_error_outside_scope` 是信息格、不参与减法；按另外两种处置撤回的行留在识别数、离开去重数、计入各自去向格并参与减法——除非它是某个仍保留活动的报告的最后一行来源（没有被移出筛选）。三个去向格带布尔属性 `subtracted_from_identified`，前端据此算图。对账结果自带算术自检：不闭合时发 `flow_arithmetic_mismatch`（block，不能冻结）。预览的 `metric_changes` 为 `null` 表示「算不出来」（带一条 `metric_changes_unavailable`），为 `[]` 才是「没有变化」。
16. **更新综述的「上一版纳入」「更新新增」两组数字，后端对账不派生**。流程图向导里它们本来就是人工填报项（`prPreviousStudies`、`prPreviousReports`、`prNewStudies` 等，`PR_REQUIRED.updated`）；对账接口的计数格不包含它们，冻结快照也不包含。原因：派生它们需要「上一版综述」的边界，而产品里没有这个模型，来源行绑定检索轮次（`search_run_id`）也还没接线。验收矩阵没有对应条目。前端在更新模式下这两组仍走人工填报，不要拿对账格去填。
17. **已确认关系的撤回不经过更正命令的预览**。证据工作区里已确认的关系（`same_study` / 样本依赖等）沿用既有接口 `POST …/report-evidence/relations/undo`（带 `expected_revision`，陈旧则 409）；重复确认同一关系幂等。与任务书「关系撤回依赖同一影响预览」的差异：没有事前的影响清单。关系变化对综合的影响由综合输入守卫在读取与计算时即时判定（结构化 409 或带待复核标记，见第 2 条），单纯确认或撤销关系不改动其它研究、决定或计数。

**仍待验证的场景**（已按两轮全量验证的实测复核）

1. **真实浏览器与界面**：三项后端交付都没有经过真实浏览器点验（两处 PRISMA 缺陷修复的真浏览器回归 12 项除外）；前端接入后由界面验收覆盖。
2. **团队任务 × 分析运行待复核 × 复算包** 的组合没有单独造测；真实损坏的库（不是注入列不匹配）下 `review_status` 读不到时的 `unknown` 形状，也未单独造测。
3. **PNG / PDF / JSON / CSV 各导出格式的完整内容**：造数样例里没有单独造（测试用例已覆盖）。指定不存在的 `snapshot_id` 时各入口的状态码与载荷已在全量验证时逐入口实测（见 `reviews/int-c.md` §6a-2）；`snapshot_expired` / `snapshot_requires_review` 两种 409 的载荷没有逐入口实测。
4. **任务 2 / 任务 3 样例未覆盖的分支**：复算的「仅数据」状态与损坏快照、权限失败；任务 3 的旧策略修订、候选歧义、导出不全、过期写入、他人复核。
5. **其它操作系统与 R 环境**：全部验证只在 Windows 11 上做；R 复算只在 R 4.6.1 + metafor 5.0-1 这一个环境里验证，Linux / macOS 未测。
6. **任务 3 的升级前备份机制**：真实 FAT32 / SMB / NFS 文件系统、真实时钟回拨硬件未实测（用注入模拟）；多 worker 下的并发落名未测。
7. **字段层的「人工修订」**：后端没有编辑题录字段的接口，这一路径靠值比对识别，只有测试用例覆盖，没有可点的界面入口。
8. **存量真实任务库上的迁移**（任务 1 的 10–19、任务 3 的策略库 1 → 3）：只用合成数据验证过；本次不碰真实数据，未在真实任务库上演练。
9. **持续集成**：集成分支没有推送，GitHub Actions 三平台未跑；全部结论来自本地验证。

## 附录 A　新增的机器可读码（前端补词条用）

三条任务线相对基线新增了一批错误码、问题码与指引取值。前端的既有惯例是：登记过的键显示本地化文案，没登记的回退到英文或服务端原句——所以缺词条不会报错，但会让用户看到英文。接入时按下表补词条；码的完整清单由主控工具从交付源码导出（`tools/new_codes.py`），完整清单在同目录的 `new-codes.txt`（按三条线分列、带每个码出现的源文件）：三条线相对基线合计新增 134 个码（任务 1 87、任务 2 5、任务 3 42），集成阶段没有再新增。

- **任务 1（更正命令族）**：接口错误用 `detail.code`（如 `stale_preview`、`preview_expired`、`task_read_only`、`stage_locked`、`purge_blocked`、`idempotency_conflict`、`invalid_command`、`not_found`、`forbidden`、`dependencies_changed`、`stale_cursor`）；预览与回执里的 `issues[].code`（三十余个，如 `report_archived`、`report_resolution_required`、`count_disposition_required`、`analysis_dependency`、`selection_collision`、`library_unavailable`、`full_text_scope_unknown`、`included_study_pending_confirmation`）；结构化 409 的 `error_code` 与 `params.guidance`（`dependent_inputs_undeclared`、`same_report_cross_study`——指引文案由后端给全文，前端原样显示即可，不要自行改写）；`review_marking.unavailable[].code`（`library_locked`、`library_unreadable`）；任务包的 `package_requires_newer_reader`。
- **任务 2**：`error_code` 两个（`analysis_run_input_unreadable`、`analysis_run_scope_mismatch`，带 `message_key` `analysis.reproduction.*`）；`verification.unreproducible_reasons` 里的原因码（以交付的 OpenAPI 枚举为准）。
- **任务 3**：接口错误码二十余个（如 `stale_cursor`、`expected_revision_required`、`benchmark_set_not_found`、`quality_run_not_found`、`press_review_not_found`、`peer_requires_other_user`、`self_review_requires_author`、`not_review_owner`、`export_unreadable`、`result_set_incomplete`——后两类既有 `_error` 形态也有 `search_quality.<code>` 的 `message_key` 前缀拼接，前端需要为每个码补 `search_quality.<code>` 词条或提供按前缀的回退）；`params.guidance` 两个取值（`fix_entry_identifiers`、`identifier_not_entry_own`）。
- 不在本清单里的既有码不变。
