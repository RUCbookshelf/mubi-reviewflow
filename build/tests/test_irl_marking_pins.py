# -*- coding: utf-8 -*-
"""IRL-1 B4b-2｜两处标记钉子（B3b-2 delta 复审缺口，纯测试）。

钉 1  撤回/替换/恢复/历史拆出四个更正命令的回执：成员库有命中运行时，
      ``counts.analysis_runs`` 不得低于**跨库命中合计**（实现是
      ``max(hit, len(affected))``——只数属主库就会低报）。团队夹具在属主
      库与成员库各预置一个命中运行 → 撤回 → 回执
      ``counts.analysis_runs == 2``、``review_marking.marked[<成员库文件
      名>] == 1``，两个库的运行确实被标 ``requires_review``。
钉 2  新命令（``set_retrieval`` / ``set_report_disposition``）的
      ``review_required``：``hit > 0`` 但**没有**不可用库时也必须为 true
      （且 ``issues`` 为空——true 只能来自跨库命中）。

团队场景：``REVIEWFLOW_MODE=server`` 用**类作用域**的 ``mock.patch.dict``
设置（``setUpClass`` 进、类清理时退出），不在模块级赋值——模块级 env 会
污染同进程后续套件（复审 R1 的 M-3）。
运行：``pytest build/tests/test_irl_marking_pins.py -q``。
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_b4b2_pins_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend import main as main_mod  # noqa: E402

from _irl_b4b2_common import Base  # noqa: E402

STAMP = "2026-11-25T00:00:00"


def tearDownModule():
    _FIXTURE.cleanup()


class MarkingPinTests(Base):
    """B3b-2 回执标记的两处钉子（团队任务、真实跨库扫描）。"""

    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(
            mock.patch.dict(os.environ, {"REVIEWFLOW_MODE": "server"}))
        super().setUpClass()

    def _team_with_hit_runs(self, name: str, report: str = "R1"):
        """团队任务 + 属主库与成员库各一个命中该报告的分析运行。"""
        team = self.team_task(name, reports=(report,))
        from coscreen import review_imports as store_mod
        for db in (team["owner_db"], team["member_db"]):
            # 迁移链（含迁移 17 的依赖表）按既有套件口径经 review_imports
            store_mod.migrate(db)
        run_spec = ("INSERT INTO analysis_runs(run_id,created_at,"
                    "specification_json,input_snapshot_json,result_json,"
                    "software_version) VALUES(?,?, '{}', '{}', '{}', 'x')")
        dep_sql = ("INSERT INTO analysis_run_report_dependencies("
                   "run_id,report_id,study_id,evidence_version) "
                   "VALUES(?,?,'',1)")
        for db, run_id in ((team["owner_db"], "run-owner"),
                           (team["member_db"], "run-member")):
            with closing(sqlite3.connect(str(db))) as conn, conn:
                conn.execute(run_spec, (run_id, STAMP))
                conn.execute(dep_sql, (run_id, report))
        return team

    def set_stages_paused(self, owner_db, paused: bool = True) -> None:
        mode = "paused" if paused else "all"
        stages = {stage: {"mode": mode, "source_ids": []}
                  for stage in ("screen", "fulltext", "coding")}
        with closing(sqlite3.connect(str(owner_db))) as conn, conn:
            conn.execute("UPDATE workflow_state SET stages_json=? WHERE singleton=1",
                         (json.dumps(stages),))

    def _occurrence_of(self, base: str, title: str) -> str:
        rows = [row for row in self.all_occurrences(base)
                if row.get("title") == title]
        self.assertEqual(len(rows), 1, rows)
        return rows[0]["occurrence_id"]

    def test_pin1_withdraw_receipt_counts_cross_library_hits(self):
        team = self._team_with_hit_runs("mp1-withdraw")
        base = team["base"]
        occ = self._occurrence_of(base, "Team synthetic R1")
        body = self.preview(base, {
            "kind": "withdraw", "scope": {"occurrence_ids": [occ]},
            "options": {"count_disposition": "correction_after_screening",
                        "report_resolutions": [
                            {"report_id": "R1", "action": "retain_active",
                             "basis": "合成数据：钉子"}]}})
        preview = body.json()
        self.assertTrue(preview["can_commit"], preview)
        receipt = self.commit(base, preview, "mp1-withdraw")
        self.assertEqual(receipt.status_code, 200, receipt.text)
        receipt = receipt.json()
        # 钉 1：属主库 1 + 成员库 1 → 回执 analysis_runs == 2（只数属主库
        # 会低报成 0/1）
        self.assertEqual(receipt["counts"]["analysis_runs"], 2, receipt)
        self.assertFalse(receipt["counts"].get("analysis_runs_incomplete"),
                         receipt)
        marked = receipt["review_marking"]["marked"]
        member_file = team["member_db"].name
        owner_file = team["owner_db"].name
        self.assertEqual(marked.get(member_file), 1, marked)
        self.assertEqual(marked.get(owner_file), 1, marked)
        self.assertEqual(receipt["review_marking"]["unavailable"], [])
        self.assertTrue(receipt["review_required"], receipt)
        # 两个库的运行确实被标 requires_review
        for db, run_id in ((team["owner_db"], "run-owner"),
                           (team["member_db"], "run-member")):
            rows = self.db_rows(
                db, "SELECT status FROM analysis_run_review_status "
                    "WHERE run_id=?", (run_id,))
            self.assertEqual(rows[0]["status"], "requires_review", (db, rows))

    def test_pin2_new_commands_review_required_on_hit_without_unavailable(self):
        team = self._team_with_hit_runs("mp2-commands")
        base = team["base"]
        member_file = team["member_db"].name
        # 团队任务的 B3b 报告状态命令：裁决权 + 独立阶段全暂停
        self.set_stages_paused(team["owner_db"], paused=True)
        receipt = None
        receipt_first_marked = None
        owner_file = team["owner_db"].name
        for kind, command, key in (
                ("set_retrieval",
                 {"kind": "set_retrieval", "scope": {"report_id": "R1"},
                  "options": {"status": "retrieved", "attempt_date": None,
                              "evidence": "synthetic"}},
                 "mp2-retrieval"),
                ("set_report_disposition",
                 {"kind": "set_report_disposition",
                  "scope": {"report_id": "R1"},
                  "options": {"status": "included_report"}},
                 "mp2-disposition")):
            body = self.preview(base, command)
            self.assertEqual(body.status_code, 200, body.text)
            preview = body.json()
            self.assertTrue(preview["can_commit"], preview)
            receipt = self.commit(base, preview, key)
            self.assertEqual(receipt.status_code, 200, receipt.text)
            receipt = receipt.json()
            if receipt_first_marked is None:
                receipt_first_marked = dict(receipt["review_marking"]["marked"])
            # 钉 2：hit=2 且没有不可用库 → review_required 必须 true，
            # 且 issues 为空（true 只能来自跨库命中这一条路径）。
            # marked 是「本次新标记数」：检索命令首标两库各 1；处置命令
            # 重放标记时可为 0，但 hit 与 review_required 不得随之归零。
            self.assertTrue(receipt["review_required"], receipt)
            self.assertEqual(receipt["issues"], [], receipt)
            self.assertEqual(receipt["counts"]["analysis_runs"], 2, receipt)
            self.assertEqual(receipt["review_marking"]["unavailable"], [], receipt)
            self.assertIn(member_file, receipt["review_marking"]["marked"], receipt)
        # 检索命令（先提交的那个）：两库各新标 1
        self.assertEqual(receipt_first_marked, {owner_file: 1, member_file: 1})


if __name__ == "__main__":
    unittest.main()
