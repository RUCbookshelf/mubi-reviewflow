# 场景 08 · 成员只读 / 冲突

起始状态（交付态）：团队任务：四个账号角色齐备；一个预览已被成员写入作废（演示冲突）。

本目录的记录来自**另建的演示任务**（任务名带「演示」）；上面描述的是 `--data-dir` 里的起始状态任务，两者互不影响。

## 这一串请求在做什么

- `01-login-irl_owner.json`
- `02-create-task.json`
- `03-invite-irl_adjudicator.json`
- `04-invite-irl_member.json`
- `05-invite-irl_readonly.json`
- `06-business-role-irl_owner.json`
- `07-business-role-irl_adjudicator.json`
- `08-business-role-irl_member.json`
- `09-business-role-irl_readonly.json`
- `10-screening-adjudicator-on.json`
- `11-screening-readonly-off.json`
- `12-import-team-a-ris.json`
- `13-import-team-b-ris.json`
- `14-set-source-type-team-a-ris.json`
- `15-set-source-type-team-b-ris.json`
- `16-login-irl_member.json`
- `17-member-decide-ta1.json`
- `18-preview-team-links.json`
- `19-member-flip-ta1.json`
- `20-commit-stale-preview.json`
- `21-collaboration-business-role.json`

## 重点看哪几个字段

见各步 `response.body` 中的关键字段（脚本已在清单里列出实测状态）

## 演示任务上的实测状态

- `business_roles`: `["coder", "reconciler"]`
- `member_decision`: `"exclude"`
- `participant_count`: `4`
- `stale_commit_code`: `"stale_preview"`
- `stale_commit_status`: `409`

参考口令 / 下一步：用 irl_member 登录对同一题录写决定；再用 irl_owner 提交旧预览应 409。

接口：`/collaboration/invite、/decisions、/review-corrections/preview、/commit`


## 起始状态任务（`--data-dir` 里交付给前端的那一份）

- 任务 id: `场景08成员只读冲突team-7370`
- 任务名: `场景08 成员只读 / 冲突`
- 脚本实测：`{"business_roles": ["coder", "reconciler"], "member_decision": "exclude", "participant_count": 4, "stale_commit_code": "stale_preview", "stale_commit_status": 409}`
> 本目录的 JSON 已脱敏：口令类键整体移除、令牌类键替换为 `<redacted>`，临时目录绝对路径替换为 `<tmp>`。
