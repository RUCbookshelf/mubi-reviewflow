# 2.1.6 前端交接总入口 — 2026-11-21（用户发令）

**取码**：分支 `maintenance/2.1.6-20261114`（origin 已推至 `77332f7`）。后端待办已清零，本目录即前端实施唯一规格源；`custom_frontend/` 此前三笔提交的少量直修（盲裁决卡理由库+键盘）已上线，其余前端工作全部按下列规格实施。

## 规格索引（八件，按建议实施序）

| # | 文件 | 内容 | 状态 |
|---|---|---|---|
| 1 | `UI_FIXES_HANDOFF_20261118.md` | 问题①裁决员进度行（初筛裁决/复筛裁决替换筛选进度）+问题②升级重置横幅；含后端合同（team-progress 的 arbitration 键） | 待实施 |
| 2 | `SKIP_FEATURE_DESIGN_20261118.md` | 「暂时跳过」全链（F1-F9）：键位 1 纳入/2 跳过/3 排除、完成门、词条；后端已全部落地 | 待实施 |
| 3 | `BLIND_ARB_READER_SPEC_20261118.md` | 盲裁决卡**全页化**（A1-A6+实施细化定稿节：直接跳页/模态退役/S.page='arbitration'/骨架复用 scrCard 系/随迁清单/验收七条）；含 2026-11-20 增补节（已直修上线的能力清单与盲性边界） | 待实施（定稿可直接开工） |
| 4 | `FRONTEND_DICT_CLEANUP_SPEC_20261120.md` | 词典冲突清理（121 条机械统一+五术语已裁+槽位+降噪+令牌）；工具=`_replay_dictionary` | 待实施 |
| 5 | `TRAINING_REVIEW_SPEC_20261121.md` | 训练复盘（训练结果与反馈模块）：**后端已就绪**，读"As-Built 后端契约"节直接对接（端点/载荷/tier/样例路径）；产品内阅读为主、导出为次 | 待实施 |
| 6 | `FONT_SIZE_SETTING_SPEC_20261118.md` | 字号设置（后端零改动） | 待实施 |
| 7 | `history_read_only_frontend_spec.md` | 历史只读视图 | 待实施 |
| 8 | `team_member_roster_recon.md` | 筛选员名单残留边界+只读侦察（权威提案见 `docs/maintenance/TEAM_SCREENING_FLOW_PROPOSAL_20261114.md`；既有裁定：不擅自全局过滤） | 按需 |

## 硬纪律（违反必被守卫逮红）

1. **改词典三件套**：内容 + `?v=` 令牌 bump + 令牌-内容钉对（`test_r6_undo_collab_fixes.py::test_locale_cache_token_matches_content` 对 interface_locale.js 钉 sha；batch6 等暂无钉但令牌必 bump）；
2. **词条消费**：后端结构化错误信封一律含 `error_code`/`message_key`/`message`（中文兜底）——按 errorCode 映射 UI，勿匹配英文原文（2.1.5 B3 先例）；
3. **SQL/测试闸门**：`build/tests/test_scan_dynamic_sql.py`（白名单+钉集须同步）、`test_216_team_entry_static_gate.py`（团队入口/异常/准备静态闸）等在跑全仓测试时按套件声明的 env（`REVIEWFLOW_MODE=server`）与供给件逐文件执行；合跑多套件会串扰假红；
4. **盲裁决边界**（用户裁定）：卡上不显示筛选员排除理由；仲裁理由仅排除必填；
5. `custom_frontend/` 验收口径：规格内验收条目+词典钉子测试+十语抽查；样式守卫见 `test_r7_frontsec_fixes.py`。

## 已知非阻塞项（与本交接无关）

- `test_report_evidence.py` 5 条存量基线红（环境族，已记账）；
- 后端 R9 已裁定（导入团队包后成员手动重邀）。

## 入口档案

- 全程台账：主控工作区 `out/maintenance216/dag_exec_20261116/ROUTING_20261117.md`（本地）；
- 晨报：`out/maintenance216/MORNING_REPORT_20261121.md`（本地）。
