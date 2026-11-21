# TEAM-01 筛选员名单残留 只读侦察报告（2026-11-14，v2 含身份来源矩阵）

分支 maintenance/2.1.6-20261114 工作树实测行号（main 在途 44 行插入，可能漂移；build/ 未索引）。
本轮累计 ~20 次定向读取/查询（首轮 13 + 矩阵补缺 7），零代码改动。基准：docs/maintenance/TEAM_SCREENING_FLOW_PROPOSAL_20261114.md 已确认 v1。

## 1. 真实删除 API 与调用链（已证）

- UI「移除」= 无独立成员移除 API：`removeTeamMember` index.html:6112-6125 先 GET team-progress 取 grants，再**逐角色** `DELETE /api/tasks/{task_id}/collaboration/roles/{target_user_id}/{role}`；无 grant 成员被 6114-6115 硬阻止。
- 后端唯一删除端点 `collaboration_revoke_role` main.py:2696-2735。成功撤销且无剩余 grant、非属主（`still_engaged` 2713-2722）时：① `unregister_screener`（2725；coscreen/tasks.py:467）② `_quarantine_member_db`（2733；main.py:2667-2693，`{slug}.db`→`.revoked-{ts}` 改名保数据）。
- 参与开关 `PUT .../collaboration/members/{uid}/screening` main.py:2637-2663 只改 `collaboration_member_settings.screening_enabled`（coscreen/task_collaboration.py:144），**不清名单**。

## 2. 名单生成与显示点（已证）

`screener_options`（coscreen/tasks.py:749-776）三源：① task.json `info.screeners`（invite main.py:2562、进入/访问 2242/2489 经 `register_screener` tasks.py:452 追加）② **兜底 glob**：目录内任何 `{slug}.db` 不在登记即以 slug 本名补入（763-768；member@example.test→`memberexample.test`）③ 当前会话 extra。服务点 GET 任务列表 main.py:2151 → 首页任务卡 index.html:6295。侧栏下拉 `renderScreenerSel`（6254-6265）服务端模式只显示当前用户——**残留显示点是任务卡，非下拉**。刷新无缓存问题；残留全在服务端数据源。

## 3. 根因（R1-R5，同 v1）

- **R1 已证**：清理块整体耦合 `if revoked:`（main.py:2706）——revoke 幂等 falsy / 协作库与 task.json 错位时登记+db 双残留。
- **R2 已证**：`_quarantine_member_db` rename 失败静默 pass（2692，Windows 文件锁）+ UI 对无 grant 成员禁重试 → 残留固化。
- **R3 已证**：`register_screener` 在 2242/2489/2562 访问路径触发——被移除者若任何端点仍放行，一次访问即回流登记。
- **R4 已证**：`{slug}.db` 兜底 glob 等效"任何访问过任务的人永久留名"（未合并历史决策行；裁定：不得删历史判断/审计隐藏残留）。
- **R5 待证**：无 grant 但有登记/db 的成员无收敛入口（UI 6115 拒、后端无清理端点）；触发场景待证。
- **M6 预期行为非残留**：`set_member_screening` 关参与权不清名单（成员仍在团队）。

## 4. 身份来源矩阵（主控补充边界；"当前有效"证据均为现行记录，非推断）

每类四元组=创建方 / 消费者 / 持久化·审计 / 当前有效 vs 仅历史证据。

**M1 当前有效 task/team 筛选成员**
创建：invite（main.py:2547→2562 登记）+ `grant_role`（2616；coscreen/task_collaboration.py grant）+ 进入任务自动登记（2242/2489）。消费者：screener_options→任务列表（2151）、team-progress、流程"全员"判定（基准 v1）。持久化：task.json screeners + `collaboration_role_grants` + `collaboration_member_settings`（task_collaboration.py:59-77,143-144，后者含 updated_by/updated_at 审计列）。当前证据=现行 grant ∧ screening_enabled=1；**仅登记≠有效**（被移除可残留，见 M4/R1）。

**M2 task owner**
创建：create_task（owner_username）+ 协作库 `collaboration_task` owner 行（task_collaboration.py:59；get_owner main.py:2715/2912）。消费者：属主管理闸（`_collaboration_owner_store`）、repair/rebind（2401/2444）、负责人只读成员 daily-status（929-932 放行口径）。持久化：协作库 owner 行 + task.json。当前证据=owner 行现行；属主不可被 revoke 剔除（2718-2720 判定内）。

**M3 当前 arbitrator（仲裁员）**
创建：`POST .../screening-arbitrations`（4131）/server-save → `append_decision_arbitration(arbitrator_id=user["user_id"])`（4112/4162）。消费者：仲裁历史、流程推进判定、审计链。持久化：协作库 `screening_arbitrations` 表（coscreen/screening_arbitration.py:75-80：stage1/stage2、merge/result SHA、supersedes_id 追问链）。当前证据=reconciler grant + screening_enabled（仲裁是动作身份，**无常驻"仲裁员名单"表**；历史仲裁行=仅审计，不构成名单来源）。

**M4 已移除协作者**
创建：revoke 后残迹——task.json 登记（R1 跳过时）、`{slug}.db` 未隔离（R2）或 `.revoked-{ts}`（2681，改名保数据）。消费者：glob 兜底（未隔离时）、审计（revoked 文件、member_settings 行含 updated_by）。持久化：`.revoked-{ts}` 明确不删（2668-2673）。当前证据=无任何现行 grant；仅历史=revoked 文件/审计行。**不能以"不在 grants"直接判可抹登记**——须先复核 R1 残留方向。

**M5 本地筛选员目录（desktop 本地账号）**
创建：数据目录内本地 users（desktop 全端点同走 require_user JWT：882；重启/关闭端点 1817/1822 亦然）。消费者：与服务端同链。持久化：本地 users 存储 + task.json + per-screener db。当前证据=本地账号现行 + grant。desktop legacy 任务创建者恒在登记（main.py:2452 注释）。

**M6 无账号 legacy 身份**
创建：桌面时代自由命名（register_screener 任意名 tasks.py:455-462；手工拷贝库兼容 tasks.py:758）；旧多账号→同一筛选员库映射冲突检测（main.py:923-924）证明迁移动作存在。消费者：glob 兜底、损坏库参与证据 `_participant_evidence`（2318-2327，明确不构成正常权限判定）。持久化：task.json screeners + `{slug}.db`。当前证据=须有可登录现行账号∧grant；**不能仅凭"无账号/AUTH 判断"判不活跃**——姓名可撞新账号复活、slug 撞库可写入（923 冲突即实证）。仅历史=无 grant∧无 settings 行。

**M7 导入包作者（merge 决策包）**
创建：`POST /api/merge/decisions`（4005）决策 CSV，标签=文件名自由文本 1-100 字符（screening_arbitration.py:127-129）；import-history 按 screener 参数（main.py:3344/3382）。消费者：merge 仲裁包、审计表。持久化：screening_arbitrations（merge/result SHA）已证；**是否同时落 `{slug}.db`→glob 回流名单待证**（若落，则上传任意文件名即永久进名单，是残留第二入口）。当前证据=仅当同名登记/grant 现行；否则仅审计。

**M8 prior-stage / withdrawn-round 作者**
创建：stage1/stage2 分记（决策包列形状注释 screening_arbitration.py:140-143；arbitrations 表 stage 列 :77）；初筛 Pilot 独立存储（coscreen/pilot_screening.py）；存量重置=升级时重置为未筛+备份留痕（产品裁定，**备份目录布局未核待证**）。消费者：流程推进按本轮 stage 计数（基准 v1"以每位成员本轮有效决定计数"）。持久化：per-screener db stage 行 + 备份文件。当前证据=本轮有效成员；仅历史=他 stage 行/备份。

**M9 历史决定作者**
创建：各筛选员 db 决策行（列形状 zotero_key/decision/exclusion_reason/notes/tags/screened_at，screening_arbitration.py:141-143）。消费者：进度、κ 统计、导出、审计。**roster 不读行级作者**（tasks.py:749 只读登记+文件存在+extra）——泄漏路径是**文件存在性**而非行内容。持久化：`{slug}.db` 审计保留，不可删。当前证据=同 M1/M4 归属。

**M10 AI/自动化身份**
现无独立筛选自动化身份：import AI assist 以触发用户 user_id/username 记账（custom_backend/import_ai_assist_api.py:1055/1206/1214）；决策模型按产品裁定仅导入去重不筛选。当前代码未见 AI 筛选写路径（待证面=无；若未来引入须单列身份）。

## 5. 修复方向（按主控边界：更窄的现行选择器，保留兼容/历史名单）

后端（改前须复跑 impact，未实施）：
1. R1：main.py:2706 清理块与 `revoked` 解耦（falsy 仍走 still_engaged+unregister+quarantine；保守读取失败不回收语义保留）。
2. R2：main.py:2692 隔离失败不再静默，状态入响应/日志供属主重试。
3. **现行成员选择器（核心建议）**：新增派生输出（如任务载荷 `active_screeners`）= `collaboration_role_grants` 现行 ∩ `screening_enabled=1` ∩ 账号现行（M1∧M2 定义，owner 恒含）；供活动 UI 的"本轮应参与"语义消费。`screener_options` 三源**原样保留**做兼容/历史名单——不全局过滤、不删目录、不回算旧数据。
4. 属主"名单收敛"端点：仅对 M4/M6 中已证无 grant∧已隔离目标的残迹执行 unregister+quarantine（复用既有两函数，不删数据）。
前端（交接规格，本团队不改前端）：5. index.html:6115 无 grant 时提示残留并调项 4 端点；6. index.html:6056 revoked 提示按 task_id 匹配（事件载荷需后端补 task_id）。
**M7 待证若坐实**（merge 标签落 db）：merge 上传校验须比对现行成员，或落库前登记隔离策略单列方案，不得夹带进显示修复。

## 6. 权限面（与显示残留分离；本轮只读未终审）

正常权限判定基于协作库 grants；`_participant_evidence`（2318-2327）仅损坏库/修库闸门。已证：revoke 删 grant；JWT 24h 不吊销（index.html:6021）。待证：撤销后逐端点实际 403（`_task_visible_to` main.py:2330 起闸链，属 FLOW-01/资格闸门另一 GLM 范围，建议划归）。显示残留≠权限漏洞。显示层缺陷：SSE revoked 按**任务名**匹配（6056）同名漏提示。

## 7. 与第二项（筛选→仲裁→复筛→编码流转）接口关系

共享：team-progress（grants+screening_enabled）、set_member_screening（main.py:2637）、screening_arbitrations 保存链（4079-4162）。流转资格判定（FLOW-01）由另一智能体审查；本报告仅提供矩阵供其对齐"全员"成员来源。

## 8. Impact（GitNexus）

`collaboration_revoke_role`：id=`Function:custom_backend/main.py:collaboration_revoke_role`，filePath 可信；upstream direct=0（HTTP 路由派发，符合预期），risk=LOW，epistemic=exact。空结果不称零风险：行号工作树实测、Main 44 行在途插入可能漂移；screener_options/_quarantine_member_db 未单独跑 impact（拟改点在调用方，落地前须补跑）。

## 9. 隔离复现方案（未执行）

临时数据目录实例（不碰真实 data/、8613）。①invite→成员访问一次（建 `{slug}.db`）→逐角色 DELETE→断言任务列表 screeners 残留。②变异 A：task.json 有登记∧协作库无 grant（R1 错位）→UI 移除被拒→固化。③变异 B：占用 db 连接再撤销→rename 失败→slug 残留。④变异 C：上传 merge CSV 任意文件名→查是否落 db 回流名单（M7 待证验证）。⑤变异 D：撤销后账号再访问→登记回流（R3/权限面交叉）。

## 10. 结论与待证清单

现象成立：名单=登记表+db 兜底 glob，清理只挂单条 revoke 成功路径且两处静默失败，UI 禁重试→只增不减。已证 R1-R4+矩阵 M1-M10 创建/消费/持久化链；**待证 3 项**：R5 触发场景、M7 merge 标签是否落 `{slug}.db`、M8 备份目录布局；权限面终审建议划归 FLOW-01。下一步待主控裁决：是否授权 M7/M8 两点补证与修复立项。本轮为状态回报，不构成用户流程确认或提交/发布授权。
