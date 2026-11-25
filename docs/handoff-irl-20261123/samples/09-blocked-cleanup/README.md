# 场景 09 · 受阻及待处理清理

起始状态（交付态）：一个批次的原件已缺失（模拟旧版修剪）；一处清理被引用挡住；清理队列有待处理项。

本目录的记录来自**另建的演示任务**（任务名带「演示」）；上面描述的是 `--data-dir` 里的起始状态任务，两者互不影响。

## 这一串请求在做什么

- `01-login-irl_owner.json`
- `02-create-task.json`
- `03-import-cleanup-a-ris.json`
- `04-import-cleanup-b-ris.json`
- `05-set-source-type-cleanup-a-ris.json`
- `06-set-source-type-cleanup-b-ris.json`
- `07-decide-screen-cl1.json`
- `08-preview-withdraw.json`
- `09-commit-withdraw.json`
- `10-occurrences.json`
- `11-preview-purge-withdrawn.json`
- `12-operations.json`
- `13-download-removed-original.json`

## 重点看哪几个字段

见各步 `response.body` 中的关键字段（脚本已在清单里列出实测状态）

## 演示任务上的实测状态

- `download_code`: `"original_removed"`
- `download_status`: `410`
- `operation_count`: `1`
- `purge_can_commit`: `false`
- `purge_issues`: `["purge_blocked"]`
- `withdraw_operation_id`: `"op-c498e36b2ce24a65b057"`

参考口令 / 下一步：打开导入历史看 410；在清理页看受阻原因与待处理项。

接口：`/import-history/{batch}/files/{i}、/preview(purge_withdrawn)、/review-corrections/operations`


## 起始状态任务（`--data-dir` 里交付给前端的那一份）

- 任务 id: `场景09受阻及待处理清理cleanup-ac82`
- 任务名: `场景09 受阻及待处理清理`
- 脚本实测：`{"download_code": "original_removed", "download_status": 410, "operation_count": 1, "purge_can_commit": false, "purge_issues": ["purge_blocked"], "withdraw_operation_id": "op-03082d77d60e42f985e2"}`
> 本目录的 JSON 已脱敏：口令类键整体移除、令牌类键替换为 `<redacted>`，临时目录绝对路径替换为 `<tmp>`。
