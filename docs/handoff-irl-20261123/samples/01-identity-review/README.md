# 场景 01 · 等待身份复核

起始状态：已导入两批题录：第二条与已有报告同 DOI 但类型不同（学位论文对期刊），处于 identity 待核，带身份候选。

## 这一串请求在做什么

- `01-login-irl_owner.json`
- `02-create-task.json`
- `03-import-batch-a-ris.json`
- `04-set-source-type-batch-a-ris.json`
- `05-import-batch-b-ris.json`
- `06-candidates.json`

## 重点看哪几个字段

见各步 `response.body` 中的关键字段（脚本已在清单里列出实测状态）

## 实测状态（脚本运行时读取）

- `awaiting_identity_review_count`: `1`
- `batch_b_id`: `"b0f08b0b34ca4b1aaf518baa529c5ab3"`
- `candidate_kinds`: `["identity_conflict"]`
- `identity_candidate_count`: `1`

参考口令 / 下一步：在导入页打开第二批，对候选选「不同报告，分别保留」或「同一报告」，再激活。

接口：`/import、/import-batches/{id}/candidates、/import-batches/{id}/activate`

> 本目录的 JSON 已脱敏：`token` / `password` 类键替换为 `<redacted>`，临时目录绝对路径替换为 `<tmp>`。
