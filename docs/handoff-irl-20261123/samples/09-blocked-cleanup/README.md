# 场景 09 · 受阻及待处理清理

起始状态：一个批次的原件已缺失（模拟旧版修剪）；一处清理被引用挡住；清理队列有待处理项。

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

## 实测状态（脚本运行时读取）

- `download_code`: `"original_removed"`
- `download_status`: `410`
- `operation_count`: `1`
- `purge_can_commit`: `false`
- `purge_issues`: `["purge_blocked"]`
- `withdraw_operation_id`: `"op-72facf6e7e7e469194c1"`

参考口令 / 下一步：打开导入历史看 410；在清理页看受阻原因与待处理项。

接口：`/import-history/{batch}/files/{i}、/preview(purge_withdrawn)、/review-corrections/operations`

> 本目录的 JSON 已脱敏：`token` / `password` 类键替换为 `<redacted>`，临时目录绝对路径替换为 `<tmp>`。
