# OpenAPI 增量（基线 `3083689` → 交付版本）

比较工具把 `$ref` 解开后再比（请求体与响应模型里的改动也计入）。

base 389 head 422 | added 33 removed 0 changed 16
## 新增
| GET | /api/tasks/{task_id}/analysis/runs/{run_id}/reproduction |
| GET | /api/tasks/{task_id}/analysis/runs/{run_id}/reproduction/bundle |
| GET | /api/tasks/{task_id}/figures/prisma-flow |
| GET | /api/tasks/{task_id}/import-batches/{batch_id}/occurrences |
| GET | /api/tasks/{task_id}/review-corrections/capabilities |
| GET | /api/tasks/{task_id}/review-corrections/operations |
| GET | /api/tasks/{task_id}/review-corrections/operations/{operation_id} |
| GET | /api/tasks/{task_id}/review-corrections/preview/{preview_id}/details |
| GET | /api/tasks/{task_id}/search-strategy/quality/appendix-quality |
| GET | /api/tasks/{task_id}/search-strategy/quality/benchmark-sets |
| GET | /api/tasks/{task_id}/search-strategy/quality/benchmark-sets/{set_id} |
| GET | /api/tasks/{task_id}/search-strategy/quality/capabilities |
| GET | /api/tasks/{task_id}/search-strategy/quality/press-reviews |
| GET | /api/tasks/{task_id}/search-strategy/quality/press-reviews/{review_id} |
| GET | /api/tasks/{task_id}/search-strategy/quality/runs |
| GET | /api/tasks/{task_id}/search-strategy/quality/runs/{quality_run_id} |
| GET | /api/tasks/{task_id}/search-strategy/quality/runs/{quality_run_id}/export |
| GET | /api/tasks/{task_id}/search-strategy/quality/runs/{quality_run_id}/items |
| GET | /api/tasks/{task_id}/search-strategy/quality/terms/{run_id} |
| POST | /api/tasks/{task_id}/prisma-metrics/snapshots |
| POST | /api/tasks/{task_id}/review-corrections/commit |
| POST | /api/tasks/{task_id}/review-corrections/operations/{operation_id}/retry-cleanup |
| POST | /api/tasks/{task_id}/review-corrections/preview |
| POST | /api/tasks/{task_id}/review-corrections/recovery-occurrences |
| POST | /api/tasks/{task_id}/review-corrections/runs/{run_id}/review |
| POST | /api/tasks/{task_id}/search-strategy/quality/benchmark-sets |
| POST | /api/tasks/{task_id}/search-strategy/quality/lint |
| POST | /api/tasks/{task_id}/search-strategy/quality/press-reviews |
| POST | /api/tasks/{task_id}/search-strategy/quality/runs |
| POST | /api/tasks/{task_id}/search-strategy/quality/terms |
| PUT | /api/tasks/{task_id}/search-strategy/quality/benchmark-sets/{set_id} |
| PUT | /api/tasks/{task_id}/search-strategy/quality/press-reviews/{review_id} |
| PUT | /api/tasks/{task_id}/search-strategy/quality/runs/{quality_run_id}/items/{benchmark_item_id} |
## 删除
## 声明有改动
| GET | /api/tasks/{task_id}/analysis/manuscript/preview | 参数 |
| GET | /api/tasks/{task_id}/analysis/report | 参数 |
| GET | /api/tasks/{task_id}/analysis/studies | 参数 |
| GET | /api/tasks/{task_id}/analysis/synthesis | 参数 |
| GET | /api/tasks/{task_id}/evidence-map | 参数 |
| GET | /api/tasks/{task_id}/prisma-metrics | 参数 |
| GET | /api/tasks/{task_id}/prisma-metrics/records | 参数 |
| GET | /api/tasks/{task_id}/report-evidence | 参数 |
| POST | /api/tasks/{task_id}/analysis/effects/{result_id}/select | 请求体 |
| POST | /api/tasks/{task_id}/analysis/manuscript/generate | 请求体 |
| POST | /api/tasks/{task_id}/analysis/studies | 请求体 |
| POST | /api/tasks/{task_id}/import | 请求体 |
| POST | /api/tasks/{task_id}/import-batch | 请求体 |
| POST | /api/tasks/{task_id}/import-batches/{batch_id}/candidates/{review_id} | 请求体 |
| POST | /api/tasks/{task_id}/report-evidence/relations | 请求体 |
| POST | /api/tasks/{task_id}/tables/characteristics | 请求体 |
## component 模型：新增 ['BenchmarkSetIn', 'BenchmarkSetUpdateIn', 'Body_quality_runs_create_api_tasks__task_id__search_strategy_quality_runs_post', 'CommandBody', 'CommitBody', 'EffectSelectIn', 'LintIn', 'PressCheckIn', 'PressReviewIn', 'PressUpdateIn', 'RecoveryBody', 'RunItemUpdateIn', 'RunReviewBody', 'SnapshotBody', 'StudyLinkIn', 'TermsIn']
## component 模型：删除 []
## component 模型：改动 ['Body_import_articles_api_tasks__task_id__import_post', 'Body_import_articles_batch_api_tasks__task_id__import_batch_post', 'CandidateBody', 'CharacteristicsIn', 'ManuscriptIn', 'RelationIn', 'StudyIn']
