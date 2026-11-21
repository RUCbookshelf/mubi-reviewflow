# 裁决后轨迹/历史只读——前端规格（只读定位；实施待 S2/S4 接线）

- 日期 2026-11-15。作者：g-flash。依据：`docs/maintenance/TEAM_FLOW_REPAIR_CONTRACT_20261114.md` §8（2026-11-15 用户新增裁定："一旦裁决后就不允许在轨迹、历史里面更改"）。
- 本文件为**唯一新规格**，只写规格不改码：custom_frontend 全程只读，未改产品/API/tests/词典/缓存 token；未运行产品/API/tests/SQL；未触碰真实 data/、8613、旧证据与 git。GitNexus 索引未覆盖 custom_frontend（与 coscreen 同不在索引，设计 §4 同口径），按 §8 前端改动清单要求改用定点源码定位（文件/函数名为锚，行号为当前快照、会漂移）。
- 本规格**不冒 UI 已落实**：全部条目为实施规格，实施与真实验证待 S2 后续路由接线（合同 §8 同句）。

## 1. 定位（实际前端组件与处理函数）

| 组件/函数 | 位置 | 现行为（与本规格相关的部分） |
|---|---|---|
| 轨迹页事件菜单 `eventMenu(event)` | `custom_frontend/research_trace.js:111-145` | 每条记录的 "…" 菜单。经 `authoritativeEvent(event)`（:82，GET `taskApi()+'/trace/events/'+event_id`）取得**服务端权威 `actions` 块**后渲染：`View change`（:134，恒有）；`can_open`→"Open article to correct"（:135-140，经 `window.WorkspaceUndo.reopenCurrent` 打开工作区修正＝历史入口的编辑接缝）；`can_undo && undo_entry_id!=null`→"Undo this save"（:141，经 `window.WorkspaceUndo.undoEntry`＝历史入口的撤销接缝）。`actions` 既有字段含 `writable`/`reason`（后端 review_workflow_api.py:408-410；`reason` 已结构化区分权限/资格/暂停/下游变化等原因）。 |
| 变更详情抽屉 `detail(event)` | `custom_frontend/research_trace.js:159` | 详情内复用 `eventMenu(event)`（:159 末段），同一组 action 接缝自动覆盖详情视图。 |
| 轨迹页刷新 `load()` | `custom_frontend/research_trace.js:83` | 既有整页刷新（ticket 防串页）；错误显示 `error(e)`（:78，`window.WorkflowControls?.errorText(e)`）。 |
| 撤销按钮/快捷键 `sync()`/`undo()` | `custom_frontend/workspace_undo.js:32-43`/`:72-112` | 三阶段（screen/fulltext/coding）撤销按钮（:10-21）与 Ctrl+Z（:125-133）共用 `undo()`；禁用条件现算（:37-40）；POST `/undo/{stage}`（:87，带 `expected_policy_version`）；**409 既有通道**：`toast(T('撤销失败：')+T(error.message),'warn'); WorkflowControls.error(error); await refresh(stage);`（:107-108）。 |
| `window.WorkspaceUndo` 导出面 | `custom_frontend/workspace_undo.js:113-120` | `undoEntry(stage,entryId)`、`reopenCurrent(stage,key,access,field)`——即轨迹菜单的两个历史写回入口。 |
| 个人轨迹清除 `clearHistory()` | `custom_frontend/research_trace.js:160-172` | DELETE `/trace/history`，属**删除类入口，受本规格同规则约束**：清除范围批量触及受保护（已裁决条目×阶段）内容须**整次拒绝、零业务写入**（§8 批量条款）；无内容归属证据不得视其为"天然不涉及条目"。未裁决/无关记录的清理按既有规则继续（判定与拒绝在后端，前端呈现同一提示词条）。 |
| 导出材料 `exportsView()` | `custom_frontend/research_trace.js:213-253` | **保留**（§8"保留历史读取、导出和现有访问权限"）。 |
| 词典注册机制 | `custom_frontend/interface_locale.js`（十列数组；team.* 键用 `Object.assign([...十列…],{aliases:[…]})` 先例：:6097-6102） | 新键按同一机制注册；列序 zh-CN/en/fr/ru/es/ja/pt/de/sr/ko（导出语言表 research_trace.js:218 同序佐证）。 |

## 2. 统一禁用＋只读提示（复用现有动作机制，状态响应待 S2/S4 接线）

裁决生效后，凡事件所属 `subject_id×stage` 已受裁决保护（判定权在后端，前端不自行判库）：

1. **轨迹事件菜单/详情（research_trace.js `eventMenu`/`populate`）**：服务端 `actions` 块**既有**结构化原因字段 `reason`（及 `writable`；review_workflow_api.py:408-410，既有取值含 `task_read_only`/`stage_paused`/`article_not_eligible`/`missing_evidence_file`/`saved_state_changed` 等）。**仅当 `reason` 明确为裁决专用取值**（S2/S4 在既有 `reason` 字符串域内新增固定值 `history_read_only_after_arbitration`）时，菜单除 `View change` 外不渲染两个写回项，改为渲染一条**禁用态提示项**（`disabled` menuitem，非可点击），文案＝`T('team.history.read_only_after_arbitration')`。`can_open`/`can_undo` 的 false/缺失可能源自权限、资格、阶段暂停或其它既有原因，**不得据此猜"已裁决"**——既有原因照旧走各自既有提示。复用既有 `reason` 字符串域＝不新增协议字段；该取值及其后端判定接线属 S2/S4，落地前前端对该提示无任何展示路径（零猜测）。
2. **工作区撤销按钮/快捷键（workspace_undo.js `sync()`/`undo()`）**：`sync()`（:32-43）禁用条件**增加 entry 级裁决锁一项**——后端在 `GET /undo/{stage}` 的状态响应中为 `latest` 对应 entry 提供 item×stage 的裁决锁状态（使用 `reason=history_read_only_after_arbitration` 及只读状态；具体嵌套落点须在 S2/S4 对照该响应实际 schema 定稿，不能把本规格要求误称为现有字段已落地）；`sync()` 据此对**该 entry 关联条目×阶段**禁用按钮与 Ctrl+Z（:125-133 同源 `undo()`），粒度为条目×阶段，非整 stage、不影响其它条目（§8 明令禁止整任务粗暴禁用）。竞争兜底：页面打开后裁决才生效时点击仍可能命中——既有 409 分支（:107-108）呈现新词条提示＋既有 `refresh(stage)`；409 是兜底而非唯一只读手段。
3. **历史"打开修正"（`reopenCurrent`→`WorkflowControls.reopen`）**：同上——由后端拒绝，经既有 `WorkflowControls.error` 通道呈现同一提示文案；轨迹页随后 `load()` 刷新只读状态（:83 既有机制）。
4. 作用域严格为**该条目×该阶段**：其他条目、同条目其他阶段、未裁决内容的合法撤销/编辑照旧（§8"不按整任务粗暴禁用其他条目"）；属主/管理员/仲裁员无旁路（由后端判定，前端无角色旁路逻辑）。

## 3. 服务端拒绝后刷新（既有机制，零新协议）

- undo：`undo()` catch 内 `error.status===409` 分支已存在 `WorkflowControls.error(error); await refresh(stage);`（workspace_undo.js:108）——接线后同一分支附加/替换为提示新词条，并保持 refresh。
- 轨迹菜单路径：`eventMenu` 的 action 失败经 `error(e)`（research_trace.js:133/78）呈现；冲突后调用既有 `load()` 刷新事件列表与 `actions` 块（菜单下次打开按 `reason` 取值渲染：裁决取值→禁用提示项）。
- `authoritativeEvent`（:82）在菜单每次打开时重取服务端权威状态，减少陈旧显示；请求返回后仍可能发生裁决，提交时后端保护窗口及 409 刷新才是竞争场景的最终保证。

## 4. 词典键（只在本规格写定；不改 interface_locale.js/缓存 token）

- 键名（alias 机制，按 team.* 先例）：`team.history.read_only_after_arbitration`
- 中文（第 0 列）：`已裁决，历史记录仅供查看`
- 英文（第 1 列）：`Adjudicated. History is read-only.`
- 注册形态（十列全量，无占位）：
  `Object.assign(["已裁决，历史记录仅供查看", "Adjudicated. History is read-only.", "Tranché. L'historique est en lecture seule.", "Вынесено решение. История доступна только для просмотра.", "Decidido. El historial es de solo lectura.", "裁定済み。履歴は閲覧のみです。", "Decidido. O histórico é somente leitura.", "Entschieden. Der Verlauf ist schreibgeschützt.", "Одлучено. Историја је само за преглед.", "판정 완료. 기록은 읽기 전용입니다."], {aliases: ['team.history.read_only_after_arbitration']})`
  （列序 zh-CN/en/fr/ru/es/ja/pt/de/sr/ko。）禁用态提示项与拒绝 toast 均经 `T('team.history.read_only_after_arbitration')` 取词；不解析后端错误原文匹配（避免双键歧义），后端拒绝文案是否另行双键注册由后端规格定，不在本规格。

## 5. server/desktop 同规则

两模式共用同一 `taskApi()` 端点与上述组件（research_trace.js:86 仅数据存放说明文案不同）。裁决只读判定在后端任务上下文内，server 与 desktop 行为一致：同一禁用面、同一提示词条、同一拒绝后刷新路径；desktop 无旁路、无本地跳过逻辑。

## 6. 保留面与非目标

- **保留**：`View change` 详情查看、导出材料/预览/下载（exportsView 全部）、既有访问权限与 generic latest/CSV/CLI 历史用途（后端清单句）。
- **不豁免**：清除个人轨迹（`clearHistory`，DELETE `/trace/history`）属删除入口——清除范围批量触及受保护（已裁决条目×阶段）内容须**整次拒绝、零业务写入**（§8 批量条款，与 §1 同口径）；未裁决/无关记录的清理按既有规则继续。
- **非目标（§8 明令，本规格不设计）**：不新增后端协议字段；不提供重开/强制解锁/整任务冻结；"证明过期"不构成历史编辑解锁许可；批量/直接/回放请求同规则属后端清单，本规格不重复设计。

## 7. 实施状态

本文件仅为规格。所有接缝（菜单禁用项、拒绝分支提示与刷新、词典行注册、八列翻译交接）**待 S2/S4 接线实施并真实验证**；本规格不构成 UI 已落实或已验证的声明。
