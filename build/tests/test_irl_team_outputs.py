# -*- coding: utf-8 -*-
"""B4b-1 整改 R1：团队任务的 mode / 读门 / 快照模式（server 模式）。

主控 FIX-R1 §1 的三条：
  * team 快照被稿件 / 证据地图 / 图形三处消费（数字等于 team cells）；
  * 同一快照换 mode 请求 → 404（两个方向）；
  * 无权读团队数字的成员 → 403，且先于「快照不存在」的 404。

本套件**自设自恢复** ``REVIEWFLOW_MODE=server``（类作用域 patch）；
不设环境变量单跑也必须通过（S5，R2）。
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import test_irl_cross_stage_outputs as base_mod  # noqa: E402

from coscreen import db as db_mod  # noqa: E402
from coscreen import review_workflow as workflow  # noqa: E402
from coscreen import task_collaboration as collab  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from coscreen.models import Article  # noqa: E402


class TeamR1Helpers(base_mod.Helpers):
    """真实团队任务（与 test_irl_prisma_reconcile.TeamModeTests 同一配方）。

    S5（R2）：类作用域自设 ``REVIEWFLOW_MODE=server``，用例结束自动恢复——不依赖
    运行方设环境变量，也不改变任何断言。
    """

    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(mock.patch.dict(
            os.environ, {"REVIEWFLOW_MODE": "server"}))
        super().setUpClass()

    def team_task(self, name: str, *, reports=("T1", "T2")):
        import importlib
        tf = importlib.import_module("coscreen.team_terminal_facts")
        tr = importlib.import_module("coscreen.team_terminal_registry")
        receipts = importlib.import_module("coscreen.team_flow_receipts")
        coding_evidence = importlib.import_module("coscreen.coding_evidence")

        response = self.client.post(
            "/api/tasks", headers=self.headers,
            json={"name": name + "-" + uuid.uuid4().hex[:6]})
        self.assertEqual(response.status_code, 201, response.text)
        task_id = response.json()["task_id"]
        info = tasks_mod.find_task(task_id, base_mod.main_mod.DATA_DIR)
        task_dir = Path(info.dir)
        collab_path = collab.shared_store_path(task_dir)
        if not collab_path.is_file():
            collab.initialize_task_store(
                task_dir, task_id=task_id, owner_user_id=self.user["user_id"],
                owner_username=self.user["username"])
        collab.set_business_role(
            collab_path, actor_user_id=self.user["user_id"],
            user_id=self.user["user_id"], business_role="reconciler",
            task_id=task_id)
        db = task_dir / (tasks_mod.slugify_screener(self.user["username"]) + ".db")
        db_mod.init_db(db)
        workflow.migrate(db)
        tf.prepare_team_terminal_facts(db)
        receipts.prepare_team_flow_receipts(db)
        with closing(sqlite3.connect(str(db), timeout=15)) as conn:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute(
                "INSERT INTO team_vote_revision_meta (singleton, format_version,"
                " library_id, seeded_stage1, seeded_stage2, advances)"
                " VALUES (1, 2, ?, 0, 0, 0) ON CONFLICT(singleton) DO UPDATE SET"
                " library_id=excluded.library_id",
                ("%032x" % self.user["user_id"],))
            conn.execute("UPDATE workflow_state SET team_latched=1 WHERE singleton=1")
            conn.commit()
        coding_evidence.ensure_fields(db)
        tr.prepare_team_terminal_registry(collab_path)
        with closing(sqlite3.connect(str(collab_path))) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT task_instance_id FROM main.team_task_protocol"
                               " LIMIT 1").fetchone()
        self.assertIsNotNone(row)
        tf.prepare_team_terminal_facts(collab_path)
        base = f"/api/tasks/{task_id}"
        stages = {stage: {"mode": "paused", "source_ids": []}
                  for stage in ("screen", "fulltext", "coding")}
        with closing(sqlite3.connect(str(db))) as conn, conn:
            conn.execute("UPDATE workflow_state SET stages_json=? WHERE singleton=1",
                         (json.dumps(stages),))
        self.import_ris(base, "team.ris",
                        [(key, "Team synthetic " + key, "10.6/" + key.lower())
                         for key in reports])
        self.set_source_type(base, "team.ris", "database")
        db_mod.upsert_articles(db, [Article(zotero_key=key, title="Team " + key)
                                    for key in reports], [])
        return task_id, base, db

    def set_stage_modes(self, base: str, mode: str) -> None:
        current = self.client.get(base + "/workflow-settings",
                                  headers=self.headers).json()
        stages = {name: {"mode": mode, "source_ids": []} for name in current["stages"]}
        response = self.client.put(
            base + "/workflow-settings", headers=self.headers,
            json={"expected_version": current["version"], "stages": stages,
                  "evidence_required_field_ids": []})
        self.assertEqual(response.status_code, 200, response.text)

    def ready_team(self, name: str):
        """团队任务补到「能冻结 team 快照」：两名一致投票者 + 检索 + 研究图。

        团队结论需要至少两名一致投票者（P22 口径）：邀请一名 coder，两个人
        都通过真实的保存接口投一样的初筛/全文决定。直接往库文件里写决定不行：
        团队一侧对不上票账本，会把这个库当成读不出来，结论就定不下来。
        暂停着的阶段不能投票，所以先放开阶段，投完再暂停（冻结快照要暂停）。
        """
        from coscreen import review_analysis as analysis

        task_id, base, db = self.team_task(name)
        member = self.user_member()
        self.set_stage_modes(base, "all")
        screening = self.client.put(
            f"{base}/collaboration/members/{self.user['user_id']}/screening",
            headers=self.headers, json={"screening_enabled": True})
        self.assertEqual(screening.status_code, 200, screening.text)
        invite = self.client.post(
            f"{base}/collaboration/invite", headers=self.headers,
            json={"username": member["username"], "role": "coder"})
        self.assertEqual(invite.status_code, 201, invite.text)
        business = self.client.put(
            f"{base}/collaboration/business-role/{member['user_id']}",
            headers=self.headers, json={"business_role": "coder"})
        self.assertEqual(business.status_code, 200, business.text)
        # 成员先打开任务（刷新任务列表、看团队面板）：库里才有这个任务的文献，之后的投票才有地方落。
        listed = self.client.get("/api/tasks", headers=self.member_headers,
                                 params={"include_archived": "true"})
        self.assertEqual(listed.status_code, 200, listed.text[:300])
        progress = self.client.get(base + "/team-progress", headers=self.member_headers)
        self.assertEqual(progress.status_code, 200, progress.text[:300])
        for route in ("decisions", "stage2/decisions"):
            if route == "stage2/decisions":
                for key in ("T1", "T2"):
                    self.set_retrieval(base, key, "retrieved", "retr-" + key + name)
            for headers in (self.headers, self.member_headers):
                for key in ("T1", "T2"):
                    voted = self.client.post(
                        f"{base}/{route}", headers=headers,
                        json={"zotero_key": key, "decision": "include",
                              "reason": "", "notes": "", "tags": None})
                    self.assertEqual(voted.status_code, 200, voted.text[:300])
        self.set_stage_modes(base, "paused")
        analysis.save_study(db, "S1", "Team study", ["T1", "T2"])
        return task_id, base, db

    def freeze_team(self, base: str, key: str):
        payload = {"context_version": self.context_version(base),
                   "mode": "team", "manual_cells": []}
        return self.client.post(
            base + "/prisma-metrics/snapshots",
            headers={**self.headers, "Idempotency-Key": key}, json=payload)


class TeamExportTests(TeamR1Helpers):
    """第 1 条：团队任务的 mode 参数、读门顺序、快照模式匹配。"""

    def test_team_snapshot_consumed_by_all_exports(self):
        task_id, base, db = self.ready_team("r1-team-export")
        frozen = self.freeze_team(base, "r1-team-freeze")
        self.assertEqual(frozen.status_code, 200, frozen.text)
        snapshot_id = frozen.json()["snapshot_id"]
        team_cells = self.cells(frozen.json())
        team_reports = set(frozen.json()["report_ids"] or [])

        figure = self.client.get(base + "/figures/prisma-flow", headers=self.headers,
                                 params={"format": "svg", "mode": "team",
                                         "snapshot_id": snapshot_id})
        self.assertEqual(figure.status_code, 200, figure.text)
        self.assertEqual(figure.headers.get("X-ReviewFlow-Snapshot-Id"), snapshot_id)
        expected = team_cells["included_reports.all"]["value"]
        self.assertIn(("n = %d" % expected).encode("utf-8"), figure.content)

        preview = self.manuscript_preview(base, mode="team", snapshot_id=snapshot_id)
        self.assertEqual(preview["snapshot_id"], snapshot_id)
        self.assertEqual(set(preview["included_report_ids"]), team_reports)
        download = self.client.post(
            base + "/analysis/manuscript/generate", headers=self.headers,
            json={"format": "markdown", "sections": ["all"],
                  "include_figures": True, "reference_style": "ama",
                  "snapshot_id": snapshot_id, "mode": "team"})
        self.assertEqual(download.status_code, 200, download.text)
        self.assertEqual(download.headers.get("X-ReviewFlow-Snapshot-Id"),
                         snapshot_id)

        evidence = self.client.get(base + "/evidence-map", headers=self.headers,
                                  params={"x": "year", "y": "journal",
                                          "mode": "team",
                                          "snapshot_id": snapshot_id})
        self.assertEqual(evidence.status_code, 200, evidence.text)
        self.assertEqual(evidence.json()["snapshot_id"], snapshot_id)

    def test_mode_mismatch_is_404_both_ways(self):
        task_id, base, db = self.ready_team("r1-team-mismatch")
        frozen = self.freeze_team(base, "r1-team-mismatch-freeze")
        self.assertEqual(frozen.status_code, 200, frozen.text)
        team_snapshot = frozen.json()["snapshot_id"]

        wrong = self.client.get(base + "/figures/prisma-flow", headers=self.headers,
                                params={"format": "svg", "mode": "reviewer",
                                        "snapshot_id": team_snapshot})
        self.assertEqual(wrong.status_code, 404, wrong.text)
        wrong_preview = self.client.get(
            base + "/analysis/manuscript/preview", headers=self.headers,
            params={"mode": "reviewer", "snapshot_id": team_snapshot})
        self.assertEqual(wrong_preview.status_code, 404, wrong_preview.text)
        wrong_evidence = self.client.get(
            base + "/evidence-map", headers=self.headers,
            params={"x": "year", "y": "journal", "mode": "reviewer",
                    "snapshot_id": team_snapshot})
        self.assertEqual(wrong_evidence.status_code, 404, wrong_evidence.text)

        # 个人任务的 reviewer 快照用 mode=team 请求 → 404
        task_id2, base2, db2 = self.included_fixture("r1-personal-mismatch")
        personal = self.freeze(base2, "r1-personal-freeze")
        self.assertEqual(personal.status_code, 200, personal.text)
        reviewer_snapshot = personal.json()["snapshot_id"]
        wrong2 = self.client.get(base2 + "/figures/prisma-flow",
                                 headers=self.headers,
                                 params={"format": "svg", "mode": "team",
                                         "snapshot_id": reviewer_snapshot})
        self.assertEqual(wrong2.status_code, 404, wrong2.text)

    def test_team_read_gate_precedes_404(self):
        """无权读团队数字的成员：mode=team → 403，先于「快照不存在」的 404。"""
        task_id, base, db = self.ready_team("r1-team-gate")
        member = self.member_headers
        denied_missing = self.client.get(
            base + "/figures/prisma-flow", headers=member,
            params={"format": "svg", "mode": "team",
                    "snapshot_id": "ps-does-not-exist"})
        self.assertEqual(denied_missing.status_code, 403, denied_missing.text)
        denied_preview = self.client.get(
            base + "/analysis/manuscript/preview", headers=member,
            params={"mode": "team", "snapshot_id": "ps-does-not-exist"})
        self.assertEqual(denied_preview.status_code, 403, denied_preview.text)
        denied_evidence = self.client.get(
            base + "/evidence-map", headers=member,
            params={"x": "year", "y": "journal", "mode": "team",
                    "snapshot_id": "ps-does-not-exist"})
        self.assertEqual(denied_evidence.status_code, 403, denied_evidence.text)
        # 同一成员在 reviewer 模式仍可读（既有行为不变）
        ok = self.client.get(base + "/figures/prisma-flow", headers=member,
                             params={"format": "svg"})
        self.assertEqual(ok.status_code, 200, ok.text)


if __name__ == "__main__":
    unittest.main()
