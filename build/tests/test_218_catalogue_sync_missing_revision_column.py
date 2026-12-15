# -*- coding: utf-8 -*-
"""团队任务的负责人库还是旧表样（workflow_state 没有 catalog_revision 列）时，
成员的目录同步入口不得报错：文献列表、工作队列、保存一条决定都照常回答，
成员库里同步到负责人的文献目录，负责人库除了照常读写外不被改坏。

修订号读不到（没有那张表、缺这一列、文件读不出来）就当不知道：设置读取按
_default_settings 的 0 兜底，目录同步带着「不知道」照旧整份同步，团队写入的
修订号核对也按同一个 0 约定与成员库的同步标记对上。

运行：``pytest build/tests/test_218_catalogue_sync_missing_revision_column.py
-q``（REVIEWFLOW_MODE=server 由本模块自设）。
"""
from __future__ import annotations

import gc
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_catalogrev_old_owner_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from _irl_b4b2_common import Base  # noqa: E402


def tearDownModule():
    _FIXTURE.cleanup()


#: 旧表样：现行 workflow_state 去掉 catalog_revision 这一列，其余列名照原样。
_OLD_SHAPE_STATE_DDL = (
    "CREATE TABLE workflow_state(singleton INTEGER PRIMARY KEY CHECK(singleton=1),"
    " version INTEGER NOT NULL DEFAULT 1,team_latched INTEGER NOT NULL DEFAULT 0,"
    " stages_json TEXT NOT NULL,evidence_json TEXT NOT NULL DEFAULT '[]')")


def _rebuild_owner_state_old_shape(owner_db: Path) -> None:
    """把负责人库的 workflow_state 重建为没有修订号列的旧表样（其余原样）。"""
    with closing(sqlite3.connect(str(owner_db))) as conn, conn:
        row = conn.execute(
            "SELECT version, team_latched, stages_json, evidence_json"
            " FROM workflow_state WHERE singleton=1").fetchone()
        assert row is not None, "owner workflow_state singleton row missing"
        conn.execute("DROP TABLE workflow_state")
        conn.execute(_OLD_SHAPE_STATE_DDL)
        conn.execute(
            "INSERT INTO workflow_state(singleton, version, team_latched,"
            " stages_json, evidence_json) VALUES(1,?,?,?,?)", row)


class OldOwnerLibraryWithoutRevisionColumn(Base):
    """缺列旧库上的三个成员入口 + 两个库的落点核对。"""

    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(
            mock.patch.dict(os.environ, {"REVIEWFLOW_MODE": "server"}))
        super().setUpClass()
        fixture = cls()
        cls.team = fixture.team_task("catalogue-old-owner",
                                     reports=("C1", "C2", "C3"),
                                     member_name="catrevm")
        cls.base = cls.team["base"]
        cls.member_headers = cls.team["member_headers"]
        _rebuild_owner_state_old_shape(cls.team["owner_db"])

    @classmethod
    def tearDownClass(cls):
        gc.collect()
        super().tearDownClass()

    def _member_articles(self) -> set:
        response = self.client.get(self.base + "/articles",
                                   headers=self.member_headers)
        self.assertEqual(response.status_code, 200, response.text)
        return {a["zotero_key"] for a in response.json()["articles"]}

    def test_article_list_syncs_owner_catalogue(self):
        self.assertEqual(self._member_articles(), {"C1", "C2", "C3"})

    def test_work_queue_answers_for_member(self):
        response = self.client.get(self.base + "/work-queue/screen",
                                   headers=self.member_headers)
        self.assertEqual(response.status_code, 200, response.text)
        keys = {entry.get("zotero_key") or entry.get("key")
                for entry in response.json()["queue"]}
        self.assertEqual(keys, {"C1", "C2", "C3"})

    def test_member_decision_save_survives_old_owner_library(self):
        self.assertEqual(self._member_articles(), {"C1", "C2", "C3"})
        response = self.client.post(
            self.base + "/decisions",
            json={"zotero_key": "C1", "decision": "include", "reason": "",
                  "notes": "", "tags": None},
            headers=self.member_headers)
        self.assertEqual(response.status_code, 200, response.text)
        rows = self.db_rows(self.team["member_db"],
                            "SELECT decision FROM decisions WHERE zotero_key='C1'")
        self.assertEqual(rows and rows[0]["decision"], "include", rows)
        # 成员库的同步标记按「不知道」的 0 约定记下负责人身份
        identity = self.team["owner_db"].name
        marker = self.db_rows(self.team["member_db"],
                              "SELECT revision FROM workflow_catalog_sync"
                              " WHERE owner_identity=?", (identity,))
        self.assertEqual(marker and marker[0]["revision"], 0, marker)

    def test_owner_library_intact_after_member_entries(self):
        self.assertEqual(self._member_articles(), {"C1", "C2", "C3"})
        owner_db = self.team["owner_db"]
        keys = {row["zotero_key"] for row in self.db_rows(
            owner_db, "SELECT zotero_key FROM articles")}
        self.assertEqual(keys, {"C1", "C2", "C3"})
        state = self.db_rows(owner_db, "SELECT version, team_latched,"
                             " stages_json, evidence_json FROM workflow_state"
                             " WHERE singleton=1")
        self.assertEqual(len(state), 1, state)
        self.assertEqual(state[0]["team_latched"], 1, state)


if __name__ == "__main__":
    unittest.main()
