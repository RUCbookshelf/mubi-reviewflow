# 界面修复交接规格 — 2026-11-18（问题①裁决员进度 / 问题②重置横幅）

依据：用户 2026-11-18 裁定（①裁决员显示初筛裁决/复筛裁决/数据提取与编码、替换筛选进度；②未开训练仅隐藏训练建议行+按钮、保留重置事实与备份列表，另加会话级"关闭/我已知晓"按钮消除占位）+ GLM 只读根因分析（本目录协调记录）+ 主控口径裁定（仲裁总数=最近会话队列、completed 冻结；双角色按 coder 套；缺会话=0/0；只读统计、绝不写库）。custom_frontend 全程只读，本文件为前端实施唯一规格。

## 问题① 成员与进度 — 裁决员行

### 后端合同（GLM 实施中，冻结后以其实际报告为准）
- `GET /api/tasks/{id}/team-progress` 每成员行新增 `"arbitration": {"stage1": {completed,total,...}, "stage2": {...}}`；缺会话/缺表=零值对象；只含计数与会话状态，绝不含队列条目/votes/筛选员姓名；所有参与者可见；既有键（username/stage1/stage2/coding/user_id/roles/screening_enabled）不变。

### 前端改动（index.html refreshTeam 约 6080-6111）
1. 取 `const roles = member.roles || []`；`const arbOnly = roles.includes('reconciler') && !roles.includes('coder')`（与 6145-6146 双角色=coder 口径一致）。
2. `arbOnly===true`：前两列改 `count(member.arbitration?.stage1, T('初筛裁决'))`、`count(member.arbitration?.stage2, T('复筛裁决'))`；第三列不变 `count(member.coding, T('数据提取与编码'))`。裁决员行不再显示其个人筛选数字（用户裁定替换）。
3. 其他成员（coder/双角色/负责人/无角色）三列维持现状。
4. 新增词条 2 条 ×10 语：「初筛裁决」「复筛裁决」，加在 index.html:4074-4079 同一字典块则无需动 ?v=；若加 interface_locale.js 须提升 index.html:5283 的 ?v= 令牌。
5. renderSignature（6090）无需改；语言切换已有重渲染。
6. 消费点零改动：appraisal_workspace.js / daily_nudge.js（只读旧键）。

## 问题② 升级重置横幅

### 后端合同（GLM 实施中）
- `GET /api/tasks/{id}/binary-reset-summary` 顶层新增 `"training_enabled": bool`（读 pilot 设置只读连接；任何失败=False；缺表=未开训练）。

### 前端改动（workflow_controls.js renderBinaryReset 约 581-618）
1. 条件渲染（方案A，必做；用户 2026-11-18 补充裁定）：`const training = binaryResetSummary?.training_enabled === true;` —— **training=true 时：建议行与"打开筛选训练"跳转按钮必须显示，按钮点击经 `window.PilotScreening?.open()` 进入筛选训练界面**；training=false 时：跳过建议行（597）与训练按钮（599-601），保留状态行（595）与备份 `<ul>`（598）；整卡可见条件（586）不变。
2. 会话级关闭（方案B，用户已批）：模块级 `let binaryResetDismissed = false;`；renderBinaryReset 开头若已 dismiss 则 `host.hidden=true; host.replaceChildren(); return;`（占位消除）；卡片尾部加「我已知晓」按钮（优先复用 index.html:5009「关闭本次提示」词条零新增；若新增则 workflow_locale.js 1 条×10 语并提升其 ?v=）；点击置 flag 并重渲染；`reviewflow:task-context-changed`（约808-813）重置 flag=false；语言切换重渲染（618）保持 flag 判定。
3. 版本令牌：提升 index.html:10274 workflow_controls.js 的 ?v=；如动 workflow_locale.js 同步提升 10251。
4. 不改后端显示条件、不加迁移、不写库。

## 验收口径（真实 UI 验收时逐项）
① 裁决员行=初筛裁决/复筛裁决/数据提取与编码三列且数字来自其本人会话；完成后数字不随筛选员后续决策漂移；双角色与个人任务行不变；十语切换正确。
② 未开训练：无建议行/无训练按钮、有重置事实+备份列表；已开训练：现状+可点开训练；"我已知晓"点击后整卡消失且占位消除、切任务/刷新重现；语言切换正常。
