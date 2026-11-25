# 场景 10 · 字段来源与撤回

起始状态（交付态）：同一份报告从两个库导入（两条来源行），两库在期刊名 / 摘要 / 网址上取值不同；**起始状态任务上 B 库那条仍可撤回**（未提交、未恢复）。撤回 → 提交 → 恢复的完整链在演示任务与样例里，`fields_restored` 等回执字段不要在起始任务上找。**人工修订的识别靠值比对，界面上暂时没有编辑入口**。

本目录的记录来自**另建的演示任务**（任务名带「演示」）；上面描述的是 `--data-dir` 里的起始状态任务，两者互不影响。

## 这一串请求在做什么

- `01-login-irl_owner.json`
- `02-create-task.json`
- `03-import-library-a-ris.json`
- `04-import-library-b-ris.json`
- `05-set-source-type-library-a-ris.json`
- `06-set-source-type-library-b-ris.json`
- `07-batch-detail.json`
- `08-accept-metadata-url.json`
- `09-decide-screen-fa1.json`
- `10-preview-withdraw-library-b.json`
- `11-capabilities.json`
- `12-preview-details.json`
- `13-commit-withdraw.json`
- `14-preview-restore.json`
- `15-commit-restore.json`

## 重点看哪几个字段

见各步 `response.body` 中的关键字段（脚本已在清单里列出实测状态）

## 演示任务上的实测状态

- `b_row_withdrawable`: `true`
- `b_row_withdrawable_again`: `true`
- `capabilities_fields_needs_review`: `[]`
- `detail_items`: `[{"seq": 1, "object_kind": "report", "object_id": "FA1", "effect": "keep", "label": ""}, {"seq": 2, "object_kind": "occurrence", "object_id": "occ-ea61926fb3f843433a29fd54", "effect": "withdraw", "label": "not_identified"}, {"seq": 3, "object_kind": "field", "object_id": "FA1/url", "effect": "recompute", "label": "https://example.test/field-b → "}]`
- `details_total`: `3`
- `field_rows`: `[{"object_kind": "field", "object_id": "FA1/url", "effect": "recompute", "label": "https://example.test/field-b → "}]`
- `fields_kept_manual`: `0`
- `fields_kept_no_source`: `0`
- `fields_needs_review`: `0`
- `fields_recomputed`: `1`
- `preview_can_commit`: `true`
- `preview_issues`: `[]`
- `receipt_field_changes`: `[{"report_id": "FA1", "field": "url", "before": "https://example.test/field-b", "after": "", "action": "recompute"}]`
- `receipt_fields`: `{"recomputed": 1, "kept_manual": 0, "needs_review": 0, "kept_no_source": 0}`
- `report_key`: `"FA1"`
- `report_live_after_restore`: `true`
- `restore_counts`: `{"fields_restored": 1, "fields_restore_conflicts": 0}`
- `restore_field_rows`: `[{"object_kind": "field", "object_id": "FA1/url", "effect": "restore", "label": " → https://example.test/field-b"}]`
- `restore_occurrences`: `1`
- `restore_receipt_field_changes`: `[{"report_id": "FA1", "field": "url", "before": "", "after": "https://example.test/field-b", "action": "restore"}]`
- `restore_receipt_fields_restored`: `null`

参考口令 / 下一步：在更正预览里撤回 B 库来源行，看逐字段的「重算 / 保留」行与四个计数。

接口：`/review-corrections/preview(withdraw)、/commit、/capabilities(fields_needs_review)`


## 起始状态任务（`--data-dir` 里交付给前端的那一份）

- 任务 id: `场景10字段来源与撤回field-provenance-697f`
- 任务名: `场景10 字段来源与撤回`
- 脚本实测：`{"b_row_withdrawable": true, "capabilities_fields_needs_review": [], "details_total": 3, "field_rows": [{"effect": "recompute", "label": "https://example.test/field-b → ", "object_id": "FA1/url", "object_kind": "field"}], "fields_kept_manual": 0, "fields_kept_no_source": 0, "fields_needs_review": 0, "fields_recomputed": 1, "preview_can_commit": true, "preview_issues": [], "report_key": "FA1"}`

**起始状态任务没有「已撤回」这一步**：`--data-dir` 里的场景 10 任务停在「B 库那条来源行可以撤回」（预览可提交）。完整的「撤回 → 提交 → 恢复」链录在**演示任务**上（本目录的 JSON），`fields_restored` / `field_changes` / `fields_restore_conflicts` 这些回执字段只出现在演示任务与样例里，**不要在起始状态任务上找**。

**人工修订没有界面入口**：后端没有编辑题录字段的接口，本脚本也不直接改库。样例里「字段被重算」来自撤掉 B 库来源行（该字段的值只由它提供），不是人工编辑；人工修订的识别依据是值比对。
> 本目录的 JSON 已脱敏：口令类键整体移除、令牌类键替换为 `<redacted>`，临时目录绝对路径替换为 `<tmp>`。
