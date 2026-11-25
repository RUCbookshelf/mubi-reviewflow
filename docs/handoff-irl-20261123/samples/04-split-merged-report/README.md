# 场景 04 · 历史误并待拆

起始状态（交付态）：旧任务形态：两篇本应独立的报告被并成一份（两条来源行），可拆分。

本目录的记录来自**另建的演示任务**（任务名带「演示」）；上面描述的是 `--data-dir` 里的起始状态任务，两者互不影响。

## 这一串请求在做什么

- `01-login-irl_owner.json`
- `02-create-task.json`
- `03-import-merged-1-ris.json`
- `04-import-merged-2-ris.json`
- `05-set-source-type-merged-1-ris.json`
- `06-set-source-type-merged-2-ris.json`

## 重点看哪几个字段

见各步 `response.body` 中的关键字段（脚本已在清单里列出实测状态）

## 演示任务上的实测状态

- `confirmed_duplicate_count`: `1`
- `occurrence_count`: `2`
- `report_count`: `1`
- `report_key`: `"MG1"`

参考口令 / 下一步：在报告详情里选「拆分报告」，把第二条来源行拆成独立报告。

接口：`/review-corrections/preview(split_report)、/commit`


## 起始状态任务（`--data-dir` 里交付给前端的那一份）

- 任务 id: `场景04历史误并待拆split-144b`
- 任务名: `场景04 历史误并待拆`
- 脚本实测：`{"confirmed_duplicate_count": 1, "occurrence_count": 2, "report_count": 1, "report_key": "MG1"}`
> 本目录的 JSON 已脱敏：口令类键整体移除、令牌类键替换为 `<redacted>`，临时目录绝对路径替换为 `<tmp>`。
