# 场景 07 · 全文实际未取得

起始状态（交付态）：有拟获取的报告被标为未获取；PRISMA 的「未获取」如实为 1。

本目录的记录来自**另建的演示任务**（任务名带「演示」）；上面描述的是 `--data-dir` 里的起始状态任务，两者互不影响。

## 这一串请求在做什么

- `01-login-irl_owner.json`
- `02-create-task.json`
- `03-import-not-retrieved-ris.json`
- `04-set-source-type-not-retrieved-ris.json`
- `05-decide-screen-n1.json`
- `06-decide-screen-n2.json`
- `07-preview-retrieved.json`
- `08-commit-retrieved.json`
- `09-preview-not-retrieved.json`
- `10-commit-not-retrieved.json`
- `11-decide-stage2-n1.json`
- `12-preview-disposition.json`
- `13-commit-disposition.json`
- `14-prisma-metrics.json`
- `15-report-evidence.json`

## 重点看哪几个字段

见各步 `response.body` 中的关键字段（脚本已在清单里列出实测状态）

## 演示任务上的实测状态

- `catalogue_retrieval`: `{"N1": "retrieved", "N2": "not_retrieved"}`
- `certain`: `true`
- `reports_not_retrieved`: `1`

参考口令 / 下一步：在全文页看未获取标记与流程图「未获取」格。

接口：`/review-corrections/preview(set_retrieval)、/prisma-metrics`


## 起始状态任务（`--data-dir` 里交付给前端的那一份）

- 任务 id: `场景07全文实际未取得not-retrieved-cb70`
- 任务名: `场景07 全文实际未取得`
- 脚本实测：`{"catalogue_retrieval": {"N1": "retrieved", "N2": "not_retrieved"}, "certain": true, "reports_not_retrieved": 1}`
> 本目录的 JSON 已脱敏：口令类键整体移除、令牌类键替换为 `<redacted>`，临时目录绝对路径替换为 `<tmp>`。
