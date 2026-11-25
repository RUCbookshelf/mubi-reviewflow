# 场景 03 · 撤回后恢复

起始状态：一个批次已撤回，报告已归档（带历史）；该操作可恢复。

## 这一串请求在做什么

- `01-login-irl_owner.json`
- `02-create-task.json`
- `03-import-restore-ris.json`
- `04-set-source-type-restore-ris.json`
- `05-decide-screen-rs1.json`
- `06-preview-withdraw.json`
- `07-commit-withdraw.json`
- `08-operations.json`
- `09-preview-restore.json`
- `10-commit-restore.json`

## 重点看哪几个字段

见各步 `response.body` 中的关键字段（脚本已在清单里列出实测状态）

## 实测状态（脚本运行时读取）

- `operation_count`: `1`
- `report_back_in_articles`: `true`
- `reports_archived`: `1`
- `restore_occurrences`: `1`
- `withdraw_operation_id`: `"op-d2fa8fdd859346a4be50"`

参考口令 / 下一步：在更正历史里找到这次撤回，点恢复，数字回到撤回前。

接口：`/review-corrections/operations、/preview(restore)、/commit`

> 本目录的 JSON 已脱敏：`token` / `password` 类键替换为 `<redacted>`，临时目录绝对路径替换为 `<tmp>`。
