# 场景 03 · 撤回后恢复

起始状态：一个批次已撤回，报告已归档（带历史）；该操作可恢复。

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

## 重点看哪几个字段

见各步 `response.body` 中的关键字段（脚本已在清单里列出实测状态）

## 实测状态（脚本运行时读取）

- `operation_count`: `1`
- `report_back_in_articles`: `true`
- `reports_archived`: `1`
- `restore_occurrences`: `1`
- `withdraw_operation_id`: `"op-c95e20846f174643b210"`

参考口令 / 下一步：在更正历史里找到这次撤回，点恢复，数字回到撤回前。

接口：`/review-corrections/operations、/preview(restore)、/commit`

> 本目录的 JSON 已脱敏：`token` / `password` 类键替换为 `<redacted>`，临时目录绝对路径替换为 `<tmp>`。
