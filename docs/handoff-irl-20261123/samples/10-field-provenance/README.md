# 场景 10 · 字段来源与撤回

起始状态：同一份报告从两个库导入（两条来源行），两库在期刊名 / 摘要 / 网址上取值不同；留 B 库那条可撤回。**人工修订的识别靠值比对，界面上暂时没有编辑入口**。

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
- `11-preview-details.json`
- `12-capabilities.json`
- `13-commit-withdraw.json`

## 重点看哪几个字段

见各步 `response.body` 中的关键字段（脚本已在清单里列出实测状态）

## 实测状态（脚本运行时读取）

- `capabilities_fields_needs_review`: `[]`
- `detail_items`: `[{"seq": 1, "object_kind": "report", "object_id": "FA1", "effect": "keep", "label": ""}, {"seq": 2, "object_kind": "occurrence", "object_id": "occ-cea8f4a8eb73767c7fdaae46", "effect": "withdraw", "label": "not_identified"}, {"seq": 3, "object_kind": "field", "object_id": "FA1/url", "effect": "recompute", "label": "https://example.test/field-b → "}]`
- `details_total`: `3`
- `field_rows`: `[{"object_kind": "field", "object_id": "FA1/url", "effect": "recompute", "label": "https://example.test/field-b → "}]`
- `fields_kept_manual`: `0`
- `fields_kept_no_source`: `0`
- `fields_needs_review`: `0`
- `fields_recomputed`: `1`
- `preview_can_commit`: `true`
- `receipt_field_changes`: `[{"report_id": "FA1", "field": "url", "before": "https://example.test/field-b", "after": "", "action": "recompute"}]`
- `receipt_fields`: `{"recomputed": 1, "kept_manual": 0, "needs_review": 0, "kept_no_source": 0}`
- `report_key`: `"FA1"`
- `report_still_live`: `true`

参考口令 / 下一步：在更正预览里撤回 B 库来源行，看逐字段的「重算 / 保留」行与四个计数。

接口：`/review-corrections/preview(withdraw)、/commit、/capabilities(fields_needs_review)`

> 本目录的 JSON 已脱敏：`token` / `password` 类键替换为 `<redacted>`，临时目录绝对路径替换为 `<tmp>`。
