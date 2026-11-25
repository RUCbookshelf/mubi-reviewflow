# 场景 06 · 一报告两研究

起始状态：一篇报告挂在两项研究上（多对多）。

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

## 实测状态（脚本运行时读取）

- `expected`: `["study-35dbb6a44377", "study-370221c8f99f"]`
- `studies_with_report`: `["study-35dbb6a44377", "study-370221c8f99f"]`
- `study_count`: `3`

参考口令 / 下一步：在研究页看同一报告出现在两项研究里。

接口：`/analysis/studies、/prisma-metrics(included_studies.all)`

> 本目录的 JSON 已脱敏：`token` / `password` 类键替换为 `<redacted>`，临时目录绝对路径替换为 `<tmp>`。
