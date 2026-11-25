# 场景 02 · 已筛后撤回

起始状态（交付态）：两个批次，已有初筛 / 复筛决定；第二批可撤回。

本目录的记录来自**另建的演示任务**（任务名带「演示」）；上面描述的是 `--data-dir` 里的起始状态任务，两者互不影响。

## 这一串请求在做什么

- `01-login-irl_owner.json`
- `02-create-task.json`
- `03-import-search-a-ris.json`
- `04-set-source-type-search-a-ris.json`
- `05-import-search-b-ris.json`
- `06-set-source-type-search-b-ris.json`
- `07-decide-screen-w1.json`
- `08-decide-stage2-w1.json`
- `09-decide-screen-w2.json`
- `10-decide-stage2-w2.json`
- `11-occurrences.json`
- `12-prisma-metrics.json`

## 重点看哪几个字段

见各步 `response.body` 中的关键字段（脚本已在清单里列出实测状态）

## 演示任务上的实测状态

- `assessed`: `2`
- `screened_total`: `2`
- `withdrawable_batch`: `"4293df4a84144218842816c6f618eb9c"`
- `withdrawable_occurrences`: `1`

参考口令 / 下一步：在筛选页打开撤回入口，撤回第二批的来源行，确认计数去向。

接口：`/decisions、/stage2/decisions、/review-corrections/preview、/commit`


## 起始状态任务（`--data-dir` 里交付给前端的那一份）

- 任务 id: `场景02已筛后撤回withdraw-034b`
- 任务名: `场景02 已筛后撤回`
- 脚本实测：`{"assessed": 2, "screened_total": 2, "withdrawable_batch": "35efcc1ec9084625b96552f80f5d8ad6", "withdrawable_occurrences": 1}`
> 本目录的 JSON 已脱敏：口令类键整体移除、令牌类键替换为 `<redacted>`，临时目录绝对路径替换为 `<tmp>`。
