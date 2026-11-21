# 「暂时跳过」功能设计 — 2026-11-18（待用户审核）

## 0. 需求与已确认裁定

| # | 裁定点 | 结论（用户已确认/按推荐定稿） |
|---|---|---|
| 1 | 范围 | 两处都改：正式筛选（初筛/复筛）新增跳过按键；筛选训练的"暂不确定"改为"暂时跳过" |
| 2 | 行为 | 跳过不写任何决策记录，文献保持待筛选状态 |
| 3 | 队列机制 | 覆盖层（overlay）：未跳过文献按主序在前，跳过文献按跳过先后沉底（多篇跳过时：先跳过的排 N+1、后跳过的依次 N+2、N+3；同一篇重复跳过则更新其序号、越跳越后） |
| 4 | 排序隔离 | 跳过层与机器学习/随机/导入/聚类排序完全隔离：主序机制的数据与逻辑零改动，合成仅发生在读取时 |
| 5 | 刷新重置 | 随机序刷新/ML 重排只作用于未跳组内部；跳过状态是文献级属性，不随队列重置清除 |
| 6 | 完成门 | 全部文献做出纳入/排除决策，筛选才结束；跳过未清零时完成被挡并引导清零。**实施查证补充（2026-11-18 深夜）**：后端现状无"pending>0 阻断动作"的硬门——完成本就是逐文献事实状态（阶段模式由负责人手工切换，合并仲裁显式容忍空决策库）；主控裁定维持此产品形态，后端职责=计数正确（pending 天然含跳过）+skipped_pending 数据下发（已实现），"被挡并引导"由前端 F3 消费计数实现 |
| 7 | 机器学习语义 | ML 训练数据只来源于纳入/排除标签（决策表）；跳过零参与训练；跳过事件独立留痕，当前算法不消费，供远期研究 |
| 8 | 撤销决策回待筛 | 旧跳过记录重新生效（文献仍沉底）【定稿：用户 2026-11-18 深夜授权当晚实施后端，按推荐定稿；记录保留、合成规则天然生效，无需清理代码】 |
| 9 | 训练金标准 | 金标准"暂不确定"**同步退役**（用户裁定 2026-11-18：既然已改跳过语义，标注侧无保留理由）；标注界面与 API 只接受纳入/排除；存量"暂不确定"金标准行视为标注未完成（复用既有未完成拦截门，负责人重标后恢复）；历史已提交结果快照原样保留；边界案例=纯粹判定不一致【已定稿】 |
| 10 | 键盘快捷键 | 正式筛选（初筛/复筛）：**1=纳入（不变）、2=暂时跳过（新占空缺键位）、3=排除（不变）**（用户修订裁定 2026-11-18：考虑鼠标操作用户，排除键旁即排除理由选择区，排除保持 3 不迁移）。现状=index.html:9288-9300 绑定 1=include/3=exclude（2 空缺）；"下拉聚焦时仅 3 放行"的既有规则因此原样保留，2（跳过）不写决策无理由、误触可恢复，同样放行【细则推荐：1 需修饰键确认，2/3 放行】。训练界面现状无数字键绑定，维持不加（如需另行裁定）【已定稿】 |
| 11 | 理由键盘滑选（用户设计 2026-11-18） | 按住 Shift 用 ↑/↓ 在排除理由列表滑动（下拉框文字实时显示当前项），滑到合适理由后 Shift 不放按 **Enter 即选中该理由并完成排除**，自动进下一篇。Esc 恢复滑动前的值取消滑选；占位项/"存为常用"动作项 Shift+Enter 无效；滑到"自定义"项 Shift+Enter 聚焦输入框（打字后 Enter 提交排除）；起点=已选理由项或第一项，到头不循环。实现=离散事件判定（Shift+↑/↓/Enter 各自独立检测 shiftKey，不追踪持续按住，中途松手无影响）；`e.code`+IME isComposing 守卫，Win/macOS 行为一致（Shift+方向键/Enter 两平台均无浏览器保留冲突）【已定稿】 |

## 1. 后端改动清单

### 1.1 正式筛选（coscreen/review_workflow.py + custom_backend/review_workflow_api.py）

| 项 | 内容 |
|---|---|
| 新表 | `workflow_skip_order(actor_id, task_id, stage∈{screen,fulltext}, zotero_key, skip_seq)`，主键四列；建表并入 ensure/migrate；与 workflow_random_order 互不引用 |
| 新函数 | `skip_queue_item(db, actor_id, task_id, stage, zotero_key)`：校验该文献当前无决策（有决策→结构化错误）；skip_seq=当前 max+1（重复跳过=序号更新，越跳越后）；不写决策表 |
| 新端点 | `POST /api/tasks/{task_id}/work-queue/{stage}/skip`（body: zotero_key）：权限同现有决策保存；返回 {pending, skipped_pending} |
| 队列合成 | queue() 内、现有主序（random_order 调用/queue_order 钩子/import）产出 keys 之后：读跳过表做稳定分区（未跳在前按主序，跳过在后按 skip_seq）；响应加 skipped_pending；**主序代码路径零改动** |
| 完成门 | 阶段推进/完成入口的 pending 检查实施前补定位核证；跳过文献天然计入 pending；错误结构带 pending 与 skipped 计数供前端引导 |
| 撤销交互 | reopen 撤销决策→回 pending，旧跳过记录自动重新生效（无需额外代码，合成规则天然如此） |

### 1.2 筛选训练（coscreen/pilot_screening.py + custom_backend/pilot_screening_api.py）

| 项 | 内容 |
|---|---|
| 新表 | `pilot_skips(attempt_id, zotero_key, skip_seq)`，主键两列，ON DELETE CASCADE 随尝试删除 |
| 新函数 | `skip_item(conn, set_id, *, user_id, zotero_key)`：校验 attempt in_progress、文献在集合、当前无作答（已答→错误）；skip_seq=max+1 |
| 作答收窄 | save_item 合法枚举改为 include/exclude；maybe→新错误码 `maybe_retired`；DECISIONS 三值常量保留（金标准 CHECK 约束与存量数据兼容） |
| 存量处理 | in_progress 尝试中已存在的 maybe 作答：提交时视为未答（submit_attempt 的 answers 构建排除 maybe 行→missing 判定自然包含，要求重答）；已提交历史结果快照不动 |
| 金标准收窄 | 标注 API（GoldIn）decision 枚举收窄为 include/exclude；存量 pilot_gold 的 maybe 行在 gold_complete 判定中视为**未完成标注**（集合被现有"金标准未完成"拦截，负责人重标覆盖后恢复可用）；evaluate 的 borderline 收窄为纯"判定不一致"，maybe 分支仅作历史输入防御；maybe_gold_count 等统计随存量清零退役 |
| 队列呈现 | 训练作答界面的条目顺序按（未跳在前按 position，跳过在后按 skip_seq）分区（端点实施前定位） |
| 完成门 | 已有（missing→attempt_not_answered，带 missing 数），零改动天然兼容 |

### 1.3 数据与迁移

- 两张新表：CREATE IF NOT EXISTS，无存量迁移。
- 决策表、workflow_random_order、pilot_gold、pilot_items、历史结果快照：零改动。
- ML 训练管线：零改动（其数据源=决策表，跳过不写决策表=自动满足裁定 #7）。

## 2. 前端规格（custom_frontend 只读，由前端通道实施）

| # | 组件 | 改动 |
|---|---|---|
| F1 | 正式筛选决策区（初筛 btnInc/btnExc、复筛 ftInc/ftExc 旁） | 新增"暂时跳过"按钮（btnSkip/ftSkip）：点击→POST skip→自动推进下一篇→队列按沉底刷新；writable/paused 门与决策按钮一致 |
| F2 | 筛选训练作答区 | "暂不确定"按钮改为"暂时跳过"：点击→POST 训练 skip 端点（不写作答）→推进下一条→沉底刷新；位置指示器（x/total）不变 |
| F3 | 完成门引导 | 阶段完成/训练提交被 pending 挡时：结构化错误渲染"还有 {0} 篇未筛选（其中 {1} 篇为跳过）"+「跳到下一篇」按钮 |
| F4 | 旧 maybe 拦截 | W.canSave 的 maybe 拦截保留；错误码 maybe_retired 映射新词条 |
| F5 | 词条（×10 语） | 新增：workflow.skip（暂时跳过）、workflow.skip_pending（完成门引导）、pilot.decision_skip、pilot.maybe_retired、pilot.gold_incomplete_maybe（存量"暂不确定"金标准需重标提示）、**pilot.item_already_answered（复审 N4 补）、workflow.skip_decision_exists（正式筛选侧 409）**文案；改写：pilot.decision_maybe"暂不确定"→"暂时跳过"、pilot.invalid_decision、边界案例提示文案（"任一方暂不确定"表述更新为"判定不一致"语义）；**旧 answer:"maybe" 的展示按"需重答"渲染（复审③建议）** |
| F6 | 版本令牌 | 涉及 index.html 与相关 *_locale.js 的 ?v= 提升（词典改动必 bump，MM5-01 门） |
| F7 | 队列刷新语义 | 跳过后重取队列：未跳文献保持既有顺序（用户可感知"前面的没动"），跳过文献出现在尾部 |
| F8 | 键盘快捷键（index.html:9288-9300） | exclude 绑定 '3' **不变**；新增 '2'→跳过动作（与按钮同路径）；"下拉聚焦时仅 3 放行"的既有规则保留，2（跳过）加入放行集（1 需修饰键确认，2/3 放行）；按钮提示文案中的快捷键数字同步（含训练侧按钮如显示快捷键字样） |
| F9 | 理由键盘滑选（#excReason/#ftReason + document keydown） | Shift+ArrowUp/ArrowDown（e.code+shiftKey）移动对应阶段理由下拉的选中项（实时改 select 选中并可见）；Shift+Enter=以当前项为理由走 screenDecide/fullDecide('exclude') 并自动下一篇（占位/动作项无效+提示；自定义项聚焦 #excCustomReason/#ftCustomReason，输入框 Enter 提交排除）；Esc 恢复滑选前值；isComposing 期间不触发；初筛/复筛两处一致；理由区显示键盘提示文案（词条新增"Shift+方向键选理由，Shift+Enter 确认排除"×10 语） |

## 3. 验收口径（真实 UI 验收逐项）

1. 正式筛选：跳过 3 篇（任意顺序）→队列尾=3 篇按跳过先后；随机序刷新后跳过仍沉底、未跳文献重新随机；导入序/聚类模式下同样沉底。
2. 跳过的文献做出纳入/排除→出队；撤销决策→回待筛且仍沉底。
3. 完成门：pending>0 时阶段完成被挡并显示计数与跳转；清零后可完成。
4. 训练：跳过条目不算已答；全部作答（无跳过残留）才能提交；金标准含存量"暂不确定"行的集合被"标注未完成"拦截、重标后恢复；边界案例仅由判定不一致产生。
5. 训练者路径不再能作答"暂不确定"（旧按钮消失/旧请求得 maybe_retired）。
6. ML：训练数据查询不变、跳过表无消费方（代码级验证）。
7. 十语切换正确；?v= 已提升。
8. 快捷键：初筛/复筛页 1=纳入、2=跳过、3=排除各自触发对应动作；理由下拉聚焦时 1 需修饰键、2/3 放行；按钮提示与实际键位一致。
9. 理由滑选：Shift+↑/↓ 移动理由下拉选中项且下拉文字实时跟随；Shift+Enter 以当前理由完成排除并自动下一篇；Esc 恢复原值；占位/动作项不误提交；自定义链路（滑到自定义→Enter→输入→Enter 提交）通畅；IME 打字中快捷键不误触；Win/macOS 行为一致。

## 4. 实施排期建议

- 后端工单：与在途 wave-2（P05/P07/P11/addendum）文件互斥（review_workflow.py、pilot_screening.py、review_workflow_api.py、pilot_screening_api.py 均无在途作者），可在三包收尾后作为独立包派发（作者 GLM、复审 OC-DS、C12 全流程）。
- 前端：进前端通道队列（名单消费 + UI①② + 跳过 = 四份规格）。
- 本文档为需求侧设计定稿；实施合同（逐符号清单）由包作者按 C12 另出。
