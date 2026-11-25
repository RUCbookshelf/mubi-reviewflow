# 场景 01 · 等待身份复核

起始状态（交付态）：已导入两批题录：第二条与已有报告同 DOI 但类型不同（学位论文对期刊），处于 identity 待核，带身份候选。

本目录的记录来自**另建的演示任务**（任务名带「演示」）；上面描述的是 `--data-dir` 里的起始状态任务，两者互不影响。

## 这一串请求在做什么

- `01-login-irl_owner.json`
- `02-create-task.json`
- `03-import-batch-a-ris.json`
- `04-set-source-type-batch-a-ris.json`
- `05-import-batch-b-ris.json`
- `06-candidates.json`

## 重点看哪几个字段

见各步 `response.body` 中的关键字段（脚本已在清单里列出实测状态）

## 演示任务上的实测状态

- `awaiting_identity_review_count`: `1`
- `batch_b_id`: `"d897c074e46e47868e6d3a10536f1fa5"`
- `candidate_kinds`: `["identity_conflict"]`
- `identity_candidate_count`: `1`

参考口令 / 下一步：在导入页打开第二批，对候选选「不同报告，分别保留」或「同一报告」，再激活。

接口：`/import、/import-batches/{id}/candidates、/import-batches/{id}/activate`


## 起始状态任务（`--data-dir` 里交付给前端的那一份）

- 任务 id: `场景01等待身份复核identity-328f`
- 任务名: `场景01 等待身份复核`
- 脚本实测：`{"awaiting_identity_review_count": 1, "batch_b_id": "c64291330c9f47e583ade19169d6b8de", "candidate_kinds": ["identity_conflict"], "identity_candidate_count": 1}`
> 本目录的 JSON 已脱敏：口令类键整体移除、令牌类键替换为 `<redacted>`，临时目录绝对路径替换为 `<tmp>`。
