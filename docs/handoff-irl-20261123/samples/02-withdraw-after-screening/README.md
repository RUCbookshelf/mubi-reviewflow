# 场景 02 · 已筛后撤回

起始状态：两个批次，已有初筛 / 复筛决定；第二批可撤回。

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

## 重点看哪几个字段

见各步 `response.body` 中的关键字段（脚本已在清单里列出实测状态）

## 实测状态（脚本运行时读取）

- `assessed`: `2`
- `screened_total`: `2`
- `withdrawable_batch`: `"70e6aa914cb247d9ad7e2e3f341bd7ba"`
- `withdrawable_occurrences`: `1`

参考口令 / 下一步：在筛选页打开撤回入口，撤回第二批的来源行，确认计数去向。

接口：`/decisions、/stage2/decisions、/review-corrections/preview、/commit`

> 本目录的 JSON 已脱敏：`token` / `password` 类键替换为 `<redacted>`，临时目录绝对路径替换为 `<tmp>`。
