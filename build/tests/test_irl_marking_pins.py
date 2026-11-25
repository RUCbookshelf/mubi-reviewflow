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
钉 3  M-4 / D-1 防线（B4a 整改 R2 修复面）：**同一秒内**改写已决定键也必须
      抬高 ``context_version``，旧预览提交 409 ``stale_preview``；批注
      ``PATCH /highlights/{id}`` 改 ``note`` 同样要抬版本（修前跨秒也不抬）。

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
from coscreen import db as db_mod  # noqa: E402
from coscreen import fulltext as fulltext_mod  # noqa: E402

from _irl_b4b2_common import Base, ris  # noqa: E402

STAMP = "2026-11-25T00:00:00"
MERGED_TITLE = "Pin same-second merged report"
SHARED_DOI = "10.b4b2/pin-merged"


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


class SameSecondRewritePinTests(Base):
    """M-4 / D-1 防线（B4a 整改 R2 修复）：对已决定键的**改写**也必须抬版本。

    复审者的探针（`rev_probe_exploit.py`）修前实测 4/4 轮「预览 → 成员把同一键
    include 翻成 exclude → 用旧 ``context_version`` 提交」全部 200 接受。
    B4a R2 把 ``_DIGEST_SQL`` 改成对决定值内容敏感的聚合（同秒也生效）。

    本条对齐到秒起点、把两笔成员写入挤进同一秒，断言：
    ① 同秒改写的 ``context_version`` 确实变了；
    ② 旧预览提交 **409 ``stale_preview``**；
    ③ 库里没有任何更正发生（occurrence 数不变、没有 operation）。
    """

    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(
            mock.patch.dict(os.environ, {"REVIEWFLOW_MODE": "server"}))
        super().setUpClass()

    def _split_fixture(self, name: str):
        """历史误并夹具（同 DOI 同载体两行 → 一份报告 + 两条 occurrence）。"""
        team = self.team_task(name, reports=())
        base = team["base"]
        self.upload(base, "merged-1.ris",
                    ris("JOUR", MERGED_TITLE, "M1", doi=SHARED_DOI))
        second = self.upload(base, "merged-2.ris",
                             ris("JOUR", MERGED_TITLE, "M2", doi=SHARED_DOI))
        self.assertEqual(second["identity_summary"]["confirmed_duplicate_count"], 1,
                         second)
        self.set_source_type(base, "merged-1.ris", "database")
        self.set_source_type(base, "merged-2.ris", "database")
        report = sorted(self.article_keys(base))[0]
        occurrences = [row for row in self.all_occurrences(base)
                       if row.get("title") == MERGED_TITLE]
        self.assertEqual(len(occurrences), 2, occurrences)
        file2 = next(item for item in self.files(base)
                     if item["filename"] == "merged-2.ris")
        occ2 = next(row["occurrence_id"] for row in occurrences
                    if row["file_id"] == file2["file_id"])
        return team, base, report, occ2

    def test_same_second_rewrite_invalidates_old_preview(self):
        """同秒改写防线——**不依赖真实时间**（差额复审建议 1）。

        复审在整目录并行负载下三次重放「去掉决定值列」变异都静默退化成跨秒
        用例（仍绿）。这里改成把产品侧写时间列的函数钉住：``db_mod._now`` 是
        ``save_decision`` 取 ``updated_at``/``screened_at`` 的唯一来源
        （``coscreen/db.py::save_decision`` 在校验后、连接前调用它）；
        ``mock.patch.object`` 成固定串后两笔写入的时间列**逐字相同**，等价于
        「同一秒内的第二次写」但不依赖机器速度，也无需「窗口未命中就 fail」
        （那会在负载下随机红）。

        另加一条**直接读库**的断言：两笔写入后 ``updated_at`` 确实逐字相同，
        证明本用例真的走到了同秒面（不是靠时间巧合）。
        """
        team, base, report, occ2 = self._split_fixture("mp3-same-second")
        member = team["member_headers"]
        member_db = team["member_db"]
        # 钉住产品写时间列的函数（同口径：本地时间 ISO8601 秒级）。
        pinned = "2026-11-25T00:00:00"
        clock = mock.patch.object(db_mod, "_now", return_value=pinned)
        clock.start()
        self.addCleanup(clock.stop)
        # 先让成员写出第一条决定（时间列 = pinned）
        first = self.client.post(
            base + "/decisions",
            json={"zotero_key": report, "decision": "include", "reason": "",
                  "notes": "", "tags": None},
            headers=member)
        self.assertEqual(first.status_code, 200, first.text)
        command = {"kind": "split_report", "scope": {"report_id": report},
                   "options": {"occurrence_ids": [occ2]}}
        version_before = self.context_version(base)
        preview = self.preview(base, command).json()
        self.assertTrue(preview["can_commit"], preview)
        stale_version = preview["context_version"]
        # 第二笔写入同一键（include → exclude）：时间列仍是 pinned
        flipped = self.client.post(
            base + "/decisions",
            json={"zotero_key": report, "decision": "exclude",
                  "exclusion_reason": "same-second flip", "notes": "",
                  "tags": None},
            headers=member)
        self.assertEqual(flipped.status_code, 200, flipped.text)
        # 前置证明：两笔写入的时间列逐字相同（同秒面真的被走到，且与负载无关）
        row = self.db_rows(
            member_db,
            "SELECT decision, screened_at, updated_at FROM decisions "
            "WHERE zotero_key=?", (report,))[0]
        self.assertEqual(row["decision"], "exclude", row)
        self.assertEqual(row["updated_at"], pinned, row)
        self.assertEqual(row["screened_at"], pinned, row)
        version_after = self.context_version(base)
        # ① 同秒改写也会被摘要的内容聚合捕获（修前这里相等）
        self.assertNotEqual(version_before, version_after,
                            "同秒改写已决定键后 context_version 必须变")
        # ② 用旧 context_version 提交 → 409 stale_preview
        rejected = self.client.post(
            base + "/review-corrections/commit",
            headers={**self.headers, "Idempotency-Key": "mp3-stale"},
            json={"preview_id": preview["preview_id"],
                  "context_version": stale_version})
        self.assertEqual(rejected.status_code, 409, rejected.text)
        self.assertEqual(rejected.json()["detail"]["code"], "stale_preview")
        # ③ 库里没有任何更正发生
        self.assertEqual(
            len([row for row in self.all_occurrences(base)
                 if row.get("title") == MERGED_TITLE]), 2)
        self.assertEqual(self.client.get(
            base + "/review-corrections/operations",
            headers=self.headers).json()["items"], [])

    def test_highlight_note_patch_invalidates_old_preview(self):
        """M-4 / D-1：``PATCH /highlights/{id}`` 改批注内容 → 版本变、旧预览 409。

        ``highlights`` 的旧摘要只看 ``MAX(created_at)``，而产品的批注编辑只写
        ``note``——修前**跨秒也不抬版本**（永久盲区）。B4a R2 把 id/note/color/
        text 纳入摘要。

        时间无关性（差额复审建议 1 的同款检查）：PATCH 路由的 SQL 只有
        ``UPDATE highlights SET note=?``，**不写任何时间列**，所以本条本来就
        不依赖秒窗口；这里再把建批注时的 ``fulltext._now`` 也钉成固定值，并
        直接读库断言 ``created_at`` 在 PATCH 前后逐字不变——证明摘要的变化只能
        来自 ``note`` 内容，与时钟无关。
        """
        task_id, base, db = self.new_task("mp4-highlight")
        self.upload(base, "hl.ris",
                    ris("JOUR", "Highlight invalidation report", "HL1",
                        doi="10.b4b2/hl1"))
        self.decide(base, "HL1", "include")
        pinned = "2026-11-25T00:00:00"
        clock = mock.patch.object(fulltext_mod, "_now", return_value=pinned)
        clock.start()
        self.addCleanup(clock.stop)
        created = self.client.post(
            base + "/highlights", headers=self.headers,
            json={"zotero_key": "HL1", "events": [
                {"kind": "highlight", "page": 1, "text": "quoted passage",
                 "color": "jade", "note": "first note", "rects": []}]})
        self.assertEqual(created.status_code, 200, created.text)
        highlight_id = created.json()["highlights"][0]["id"]
        command = {"kind": "set_retrieval", "scope": {"report_id": "HL1"},
                   "options": {"status": "retrieved", "attempt_date": None,
                               "evidence": "synthetic"}}
        version_before = self.context_version(base)
        preview = self.preview(base, command).json()
        self.assertTrue(preview["can_commit"], preview)
        stale_version = preview["context_version"]
        before_row = self.db_rows(
            db, "SELECT note, created_at FROM highlights WHERE id=?",
            (highlight_id,))[0]
        self.assertEqual(before_row["created_at"], pinned, before_row)
        patched = self.client.patch(
            base + "/highlights/%d" % highlight_id, headers=self.headers,
            json={"zotero_key": "HL1", "note": "second note",
                  "expected_note": "first note"})
        self.assertEqual(patched.status_code, 200, patched.text)
        after_row = self.db_rows(
            db, "SELECT note, created_at FROM highlights WHERE id=?",
            (highlight_id,))[0]
        # 前置证明：只有 note 变了，created_at 逐字不变（摘要变化与时钟无关）
        self.assertEqual(after_row["note"], "second note", after_row)
        self.assertEqual(after_row["created_at"], before_row["created_at"],
                         (before_row, after_row))
        version_after = self.context_version(base)
        self.assertNotEqual(version_before, version_after,
                            "批注内容改写后 context_version 必须变")
        rejected = self.client.post(
            base + "/review-corrections/commit",
            headers={**self.headers, "Idempotency-Key": "mp4-stale"},
            json={"preview_id": preview["preview_id"],
                  "context_version": stale_version})
        self.assertEqual(rejected.status_code, 409, rejected.text)
        self.assertEqual(rejected.json()["detail"]["code"], "stale_preview")
        # 库里没有任何更正发生（检索状态仍未记录）
        self.assertIsNone(self.catalogue(base)["HL1"]["retrieval_state"])


if __name__ == "__main__":
    unittest.main()
