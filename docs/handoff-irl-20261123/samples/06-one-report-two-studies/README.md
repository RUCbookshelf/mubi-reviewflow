# 场景 06 · 一报告两研究

起始状态（交付态）：一篇报告挂在两项研究上（多对多）。

本目录的记录来自**另建的演示任务**（任务名带「演示」）；上面描述的是 `--data-dir` 里的起始状态任务，两者互不影响。

## 这一串请求在做什么

- `01-login-irl_owner.json`
- `02-create-task.json`
- `03-import-group-search-ris.json`
- `04-set-source-type-group-search-ris.json`
- `05-decide-screen-u1.json`
- `06-decide-stage2-u1.json`
- `07-preview-retrieval-u1.json`
- `08-commit-retrieval-u1.json`
- `09-decide-screen-u2.json`
- `10-decide-stage2-u2.json`
- `11-preview-retrieval-u2.json`
- `12-commit-retrieval-u2.json`
- `13-preview-study-links.json`
- `14-commit-study-links.json`
- `15-preview-study-links.json`
- `16-commit-study-links.json`
- `17-preview-study-links.json`
- `18-commit-study-links.json`
- `19-studies.json`

## 重点看哪几个字段

见各步 `response.body` 中的关键字段（脚本已在清单里列出实测状态）

## 演示任务上的实测状态

- `expected`: `["study-1da74890bc29", "study-64d79d184f58"]`
- `studies_with_report`: `["study-1da74890bc29", "study-64d79d184f58"]`
- `study_count`: `3`

参考口令 / 下一步：在研究页看同一报告出现在两项研究里。

接口：`/analysis/studies、/prisma-metrics(included_studies.all)`


## 起始状态任务（`--data-dir` 里交付给前端的那一份）

- 任务 id: `场景06一报告两研究two-studies-5660`
- 任务名: `场景06 一报告两研究`
- 脚本实测：`{"expected": ["study-189abad2d539", "study-30971dd59373"], "studies_with_report": ["study-189abad2d539", "study-30971dd59373"], "study_count": 3}`
> 本目录的 JSON 已脱敏：口令类键整体移除、令牌类键替换为 `<redacted>`，临时目录绝对路径替换为 `<tmp>`。
