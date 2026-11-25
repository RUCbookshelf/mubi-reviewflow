# 场景 11 · 共同计数基准与同快照导出

起始状态（交付态）：六行基准（库 A 三行、库 B 两行、其它来源一行），筛选完成可冻结；另有一个只做完初筛、未核对的对照任务。

本目录的记录来自**另建的演示任务**（任务名带「演示」）；上面描述的是 `--data-dir` 里的起始状态任务，两者互不影响。

## 这一串请求在做什么

- `01-login-irl_owner.json`
- `02-create-task.json`
- `03-import-search-a-ris.json`
- `04-import-search-b-ris.json`
- `05-import-other-source-ris.json`
- `06-set-source-type-search-a-ris.json`
- `07-set-source-type-search-b-ris.json`
- `08-set-source-type-other-source-ris.json`
- `09-decide-screen-ba1.json`
- `10-decide-screen-ba2.json`
- `11-decide-screen-ba3.json`
- `12-decide-screen-bo1.json`
- `13-preview-retrieval-ba2.json`
- `14-commit-retrieval-ba2.json`
- `15-preview-retrieval-ba1.json`
- `16-commit-retrieval-ba1.json`
- `17-preview-retrieval-ba3.json`
- `18-commit-retrieval-ba3.json`
- `19-decide-stage2-ba1.json`
- `20-preview-disposition-ba1.json`
- `21-commit-disposition-ba1.json`
- `22-decide-stage2-ba3.json`
- `23-preview-disposition-ba3.json`
- `24-commit-disposition-ba3.json`
- `25-decide-stage2-ba2.json`
- `26-preview-disposition-ba2.json`
- `27-commit-disposition-ba2.json`
- `28-preview-study-links.json`
- `29-commit-study-links.json`
- `30-prisma-metrics.json`
- `31-capabilities.json`
- `32-freeze-snapshot.json`
- `33-figure-prisma-flow.json`
- `34-manuscript-preview.json`
- `35-evidence-map.json`
- `36-manuscript-preview-draft.json`
- `37-create-task.json`
- `38-import-draft-ris.json`
- `39-set-source-type-draft-ris.json`
- `40-decide-screen-dr1.json`
- `41-manuscript-preview-unreviewed.json`
- `42-figure-draft-marker.json`

## 重点看哪几个字段

见各步 `response.body` 中的关键字段（脚本已在清单里列出实测状态）

## 演示任务上的实测状态

- `draft_preview_status`: `200`
- `draft_review_status`: `"incomplete"`
- `draft_task_id`: `"场景11共同计数基准与同快照导出prisma-draft-演示-d98b"`
- `duplicates`: `2`
- `freeze_status`: `200`
- `identified`: `6`
- `included_reports`: `2`
- `reports_assessed`: `3`
- `screened`: `3`
- `snapshot_id`: `"ps-d8201f7a2935447282cc"`
- `study_id`: `"study-2f811d3fdc02"`

参考口令 / 下一步：冻结快照，再用 snapshot_id 调流程图 / 稿件 / 证据地图，数字应一致。

接口：`/prisma-metrics、/prisma-metrics/snapshots、/figures/prisma-flow、/analysis/manuscript/preview、/tables/characteristics、/evidence-map`


## 起始状态任务（`--data-dir` 里交付给前端的那一份）

- 任务 id: `场景11共同计数基准与同快照导出prisma-baseline-dad4`
- 任务名: `场景11 共同计数基准与同快照导出`
- 脚本实测：`{"draft_preview_status": 200, "draft_review_status": "incomplete", "draft_task_id": "场景11共同计数基准与同快照导出prisma-draft-23e7", "duplicates": 2, "freeze_status": 200, "identified": 6, "included_reports": 2, "reports_assessed": 3, "screened": 3, "snapshot_id": "ps-f4e94b2f5dcc4af2b205", "study_id": "study-bd547866a5a3"}`

**协议排除理由行 `handoff-wr-1` 是预置的参考数据**：脚本直接写库（产品对该理由表只有读接口 `GET /reason-library`），业务结论仍由真实命令 `set_report_disposition` 写入。
> 本目录的 JSON 已脱敏：口令类键整体移除、令牌类键替换为 `<redacted>`，临时目录绝对路径替换为 `<tmp>`。
