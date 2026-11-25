# 场景 10 · 字段来源与撤回

起始状态：同一份报告从两个库导入（两条来源行），两库在期刊名 / 摘要 / 网址上取值不同；留 B 库那条可撤回。**人工修订的识别靠值比对，界面上暂时没有编辑入口**。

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
- `29-login-irl_owner.json`
- `30-create-task.json`
- `31-import-merged-1-ris.json`
- `32-import-merged-2-ris.json`
- `33-set-source-type-merged-1-ris.json`
- `34-set-source-type-merged-2-ris.json`
- `35-login-irl_owner.json`
- `36-create-task.json`
- `37-import-group-search-ris.json`
- `38-set-source-type-group-search-ris.json`
- `39-decide-screen-t1.json`
- `40-decide-stage2-t1.json`
- `41-preview-retrieval-t1.json`
- `42-commit-retrieval-t1.json`
- `43-decide-screen-t2.json`
- `44-decide-stage2-t2.json`
- `45-preview-retrieval-t2.json`
- `46-commit-retrieval-t2.json`
- `47-preview-study-links.json`
- `48-commit-study-links.json`
- `49-prisma-metrics.json`
- `50-studies.json`
- `51-login-irl_owner.json`
- `52-create-task.json`
- `53-import-group-search-ris.json`
- `54-set-source-type-group-search-ris.json`
- `55-decide-screen-u1.json`
- `56-decide-stage2-u1.json`
- `57-preview-retrieval-u1.json`
- `58-commit-retrieval-u1.json`
- `59-decide-screen-u2.json`
- `60-decide-stage2-u2.json`
- `61-preview-retrieval-u2.json`
- `62-commit-retrieval-u2.json`
- `63-preview-study-links.json`
- `64-commit-study-links.json`
- `65-preview-study-links.json`
- `66-commit-study-links.json`
- `67-preview-study-links.json`
- `68-commit-study-links.json`
- `69-studies.json`
- `70-login-irl_owner.json`
- `71-create-task.json`
- `72-import-not-retrieved-ris.json`
- `73-set-source-type-not-retrieved-ris.json`
- `74-decide-screen-n1.json`
- `75-decide-screen-n2.json`
- `76-preview-retrieved.json`
- `77-commit-retrieved.json`
- `78-preview-not-retrieved.json`
- `79-commit-not-retrieved.json`
- `80-decide-stage2-n1.json`
- `81-preview-disposition.json`
- `82-commit-disposition.json`
- `83-prisma-metrics.json`
- `84-report-evidence.json`
- `85-login-irl_owner.json`
- `86-create-task.json`
- `87-invite-irl_adjudicator.json`
- `88-invite-irl_member.json`
- `89-invite-irl_readonly.json`
- `90-business-role-irl_owner.json`
- `91-business-role-irl_adjudicator.json`
- `92-business-role-irl_member.json`
- `93-business-role-irl_readonly.json`
- `94-screening-adjudicator-on.json`
- `95-screening-readonly-off.json`
- `96-import-team-a-ris.json`
- `97-import-team-b-ris.json`
- `98-set-source-type-team-a-ris.json`
- `99-set-source-type-team-b-ris.json`
- `100-login-irl_member.json`
- `101-member-decide-ta1.json`
- `102-preview-team-links.json`
- `103-member-flip-ta1.json`
- `104-commit-stale-preview.json`
- `105-collaboration-business-role.json`
- `106-login-irl_owner.json`
- `107-create-task.json`
- `108-import-cleanup-a-ris.json`
- `109-import-cleanup-b-ris.json`
- `110-set-source-type-cleanup-a-ris.json`
- `111-set-source-type-cleanup-b-ris.json`
- `112-decide-screen-cl1.json`
- `113-preview-withdraw.json`
- `114-commit-withdraw.json`
- `115-occurrences.json`
- `116-preview-purge-withdrawn.json`
- `117-operations.json`
- `118-download-removed-original.json`
- `119-login-irl_owner.json`
- `120-create-task.json`
- `121-import-library-a-ris.json`
- `122-import-library-b-ris.json`
- `123-set-source-type-library-a-ris.json`
- `124-set-source-type-library-b-ris.json`
- `125-batch-detail.json`
- `126-accept-metadata-url.json`
- `127-decide-screen-fa1.json`
- `128-preview-withdraw-library-b.json`
- `129-preview-details.json`
- `130-capabilities.json`
- `131-commit-withdraw.json`

## 重点看哪几个字段

见各步 `response.body` 中的关键字段（脚本已在清单里列出实测状态）

## 实测状态（脚本运行时读取）

- `capabilities_fields_needs_review`: `[]`
- `detail_items`: `[{"seq": 1, "object_kind": "report", "object_id": "FA1", "effect": "keep", "label": ""}, {"seq": 2, "object_kind": "occurrence", "object_id": "occ-2ec78beb30d0a6f03ae6ab9c", "effect": "withdraw", "label": "not_identified"}, {"seq": 3, "object_kind": "field", "object_id": "FA1/url", "effect": "recompute", "label": "https://example.test/field-b → "}]`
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
