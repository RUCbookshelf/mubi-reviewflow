# 场景 06 · 一报告两研究

起始状态：一篇报告挂在两项研究上（多对多）。

## 这一串请求在做什么

- `01-login-irl_owner.json`
- `02-create-task.json`
- `03-import-batch-a-ris.json`
- `04-set-source-type-batch-a-ris.json`
- `05-import-batch-b-ris.json`
- `06-candidates.json`
- `07-login-irl_owner.json`
- `08-create-task.json`
- `09-import-search-a-ris.json`
- `10-set-source-type-search-a-ris.json`
- `11-import-search-b-ris.json`
- `12-set-source-type-search-b-ris.json`
- `13-decide-screen-w1.json`
- `14-decide-stage2-w1.json`
- `15-decide-screen-w2.json`
- `16-decide-stage2-w2.json`
- `17-occurrences.json`
- `18-prisma-metrics.json`
- `19-login-irl_owner.json`
- `20-create-task.json`
- `21-import-restore-ris.json`
- `22-set-source-type-restore-ris.json`
- `23-decide-screen-rs1.json`
- `24-preview-withdraw.json`
- `25-commit-withdraw.json`
- `26-operations.json`
- `27-preview-restore.json`
- `28-commit-restore.json`
- `29-login-irl_owner.json`
- `30-create-task.json`
- `31-import-merged-1-ris.json`
- `32-import-merged-2-ris.json`
- `33-set-source-type-merged-1-ris.json`
- `34-set-source-type-merged-2-ris.json`
- `35-login-irl_owner.json`
- `36-create-task.json`
- `37-import-group-search-ris.json`
- `38-set-source-type-group-search-ris.json`
- `39-decide-screen-t1.json`
- `40-decide-stage2-t1.json`
- `41-preview-retrieval-t1.json`
- `42-commit-retrieval-t1.json`
- `43-decide-screen-t2.json`
- `44-decide-stage2-t2.json`
- `45-preview-retrieval-t2.json`
- `46-commit-retrieval-t2.json`
- `47-preview-study-links.json`
- `48-commit-study-links.json`
- `49-prisma-metrics.json`
- `50-studies.json`
- `51-login-irl_owner.json`
- `52-create-task.json`
- `53-import-group-search-ris.json`
- `54-set-source-type-group-search-ris.json`
- `55-decide-screen-u1.json`
- `56-decide-stage2-u1.json`
- `57-preview-retrieval-u1.json`
- `58-commit-retrieval-u1.json`
- `59-decide-screen-u2.json`
- `60-decide-stage2-u2.json`
- `61-preview-retrieval-u2.json`
- `62-commit-retrieval-u2.json`
- `63-preview-study-links.json`
- `64-commit-study-links.json`
- `65-preview-study-links.json`
- `66-commit-study-links.json`
- `67-preview-study-links.json`
- `68-commit-study-links.json`
- `69-studies.json`

## 重点看哪几个字段

见各步 `response.body` 中的关键字段（脚本已在清单里列出实测状态）

## 实测状态（脚本运行时读取）

- `expected`: `["study-20ac947f5e61", "study-83d66c01f6f1"]`
- `studies_with_report`: `["study-20ac947f5e61", "study-83d66c01f6f1"]`
- `study_count`: `3`

参考口令 / 下一步：在研究页看同一报告出现在两项研究里。

接口：`/analysis/studies、/prisma-metrics(included_studies.all)`

> 本目录的 JSON 已脱敏：`token` / `password` 类键替换为 `<redacted>`，临时目录绝对路径替换为 `<tmp>`。
