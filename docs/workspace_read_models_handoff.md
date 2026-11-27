# 工作区查询后端交接

## 接口

| 接口 | 范围 | 主要字段 |
|---|---|---|
| `POST /api/tasks/{task_id}/work-queue/{stage}/filter` | 当前用户可以查看的初筛或复筛队列 | `items,total_scope,total_matched,facets,facet_basis,next_cursor,policy_version,anchor_state,order_basis` |
| `POST /api/tasks/{task_id}/fulltext-worklist/query` | 同一用户的复筛队列及授权范围内已标记未取得全文的报告 | 分页字段、`fulltext_summary`、行级 `can_screen,can_edit_retrieval,can_open_pdf` |
| `GET /api/tasks/{task_id}/workspace-overview` | 当前账号在该任务中可见的进度与下一步 | `task,items,team_progress,as_of` |

筛选和全文待办查询接受 `query.positive`、`query.negative`、`filters`、`source_id`、`page_size`，以及可选的 `cursor` 或 `anchor_key`。分面按来源范围统计。可用 `facet_query` 查找分面值，每组最多返回 100 个选项，匹配覆盖整个授权范围。空集和游标过期是不同状态。游标失效返回 409，客户端应重新读取同一查询的首屏。

### 合成请求与响应摘录

`POST /api/tasks/synthetic-team/work-queue/screen/filter`

```json
{"query":{"positive":["sealed"]},"page_size":60}
```

```json
{"total_scope":2,"total_matched":1,"facet_basis":"scope","items":[{"key":"PKGL-SEALED","status":["pending"],"completed":true,"writable":false,"reason":"stage_completed_read_only"}]}
```

条目的 `status` 来自当前用户。 `completed` 是阶段完成事实。因此团队已完成的文献可以同时没有当前用户的决定，界面应按这两个字段显示并保留只读状态。

`POST /api/tasks/synthetic-team/fulltext-worklist/query`，请求体为 `{}`

```json
{"items":[{"key":"PKGL-OPEN","retrieval_state":"not_retrieved","attachment_state":"missing","can_screen":false,"can_edit_retrieval":false,"can_open_pdf":false}],"fulltext_summary":{"total":2,"needs_attention":2}}
```

全文取得与附件是独立状态。上传和再次查找仍由现有动作接口决定权限。任务概览使用同一全文工作域的聚合函数，区分待办计数和个人复筛计数。

## 验证与前端接入

- 合成 HTTP 回归覆盖本人意见边界、非成员拒绝、来源暂停、失效游标、读取前后数据库哈希、队列外未取得全文的报告，以及概览全文计数与待办计数一致。
- 合成规模测试每页 60 条，元数据每批 400 条。2,000 和 10,000 条的服务端耗时依次为团队初筛 0.713 和 3.072 秒，单人初筛 0.230 和 1.032 秒，单人全文待办 0.239 和 1.137 秒。团队合成库以个人尚未判定的条目为主。
- 组合筛选可读题名、摘要、作者、年份、出版物、文献类型、DOI 和来源，以及本人可见的决定状态与排除理由。扫描并确认已有导入记录中的语言与题录关键词映射后再开放这两项。机器学习顺序继续沿用现有客户端叠加顺序。
- 团队编码和裁决精确待办数暂按不可用返回。权限明确时提供对应的现有入口。测试使用 Windows 合成数据库，真实任务库、macOS 和新接口的浏览器集成有待验证。
- 阅读列表与筛选条件的本地前端可独立验收。接新接口时保持当前工作区入口和决策流程。涉及移除入口、替换关键页面结构或改变操作流程时，按任务书先确认方案。
