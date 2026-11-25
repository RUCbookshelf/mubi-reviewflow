# 场景 05 · 两报告一研究

起始状态（交付态）：两篇纳入报告已挂同一研究。

本目录的记录来自**另建的演示任务**（任务名带「演示」）；上面描述的是 `--data-dir` 里的起始状态任务，两者互不影响。

## 这一串请求在做什么

- `01-login-irl_owner.json`
- `02-create-task.json`
- `03-import-group-search-ris.json`
- `04-set-source-type-group-search-ris.json`
- `05-decide-screen-t1.json`
- `06-decide-stage2-t1.json`
- `07-preview-retrieval-t1.json`
- `08-commit-retrieval-t1.json`
- `09-decide-screen-t2.json`
- `10-decide-stage2-t2.json`
- `11-preview-retrieval-t2.json`
- `12-commit-retrieval-t2.json`
- `13-preview-study-links.json`
- `14-commit-study-links.json`
- `15-prisma-metrics.json`
- `16-studies.json`

## 重点看哪几个字段

见各步 `response.body` 中的关键字段（脚本已在清单里列出实测状态）

## 演示任务上的实测状态

- `included_reports_value`: `2`
- `included_studies_value`: `1`
- `study_id`: `"study-236e34669521"`
- `study_links`: `2`

参考口令 / 下一步：在研究页查看归组；可演示合并/拆分研究命令。

接口：`/prisma-metrics、/analysis/studies、/review-corrections/preview(edit_study_links)`


## 起始状态任务（`--data-dir` 里交付给前端的那一份）

- 任务 id: `场景05两报告一研究one-study-f0f1`
- 任务名: `场景05 两报告一研究`
- 脚本实测：`{"included_reports_value": 2, "included_studies_value": 1, "study_id": "study-52710b1cc081", "study_links": 2}`
> 本目录的 JSON 已脱敏：口令类键整体移除、令牌类键替换为 `<redacted>`，临时目录绝对路径替换为 `<tmp>`。
