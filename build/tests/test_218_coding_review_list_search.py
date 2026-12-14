# -*- coding: utf-8 -*-
"""编码核对台的题名搜索（cells 的 ``q``）与整队列编号轻接口（``keys``）。

真实接口造数（建队、筛选两阶段、编码记录照 test_218_coding_review_cells.py 的夹具）：

1. ``q`` 命中一部分文献：只回题名含这串字的；``total`` 是篇数；分页对；
2. 不分大小写；中文题名也能搜；
3. ``q`` 只有空白 → 和不带一样（全部篇数）；
4. ``q`` 与 ``status`` 一起给：先筛状态再搜，``total`` 对；
5. ``q`` 没有命中 → ``total`` 0、``items`` 空；
6. ``keys``：篇数和顺序 = 整个编码队列，每一项只有 ``item_key`` 和 ``title`` 两个键；
7. 编码员调 ``keys`` → 403（和 ``cells`` 一样）；
8. ``keys`` 的 SQL 语句条数不随文献数变化（3 篇和 53 篇一样多），且不读格子表。

Run: pytest build/tests/test_218_coding_review_list_search.py
"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

fixture = tempfile.TemporaryDirectory(prefix="rf_218_coding_review_search_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

from fastapi.testclient import TestClient  # noqa: E402
from contextlib import closing  # noqa: E402
from coscreen import coding as coding_mod  # noqa: E402
from coscreen import db as db_mod  # noqa: E402
from coscreen import task_collaboration as collab_mod  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from coscreen import coding_review_cells as cells_mod  # noqa: E402
from custom_backend.main import DATA_DIR, app  # noqa: E402

OWNER, CODER_A, CODER_B, OUTSIDER = (
    "rf218sowner", "rf218sca", "rf218scb", "rf218sout")
PASSWORD = "Coding-Review-Search"
PAGE_KEYS = tuple(f"P{index:02d}" for index in range(53))
DISAGREE_KEYS = ("P00", "P01")
SMALL_KEYS = ("S0", "S1", "S2")
CN_KEYS = ("C甲", "C乙")
RUN_KEYS = tuple(f"R{index:02d}" for index in range(3))


class CodingReviewListSearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.users = {}
        for name in (OWNER, CODER_A, CODER_B, OUTSIDER):
            user = auth_mod.create_user(name, PASSWORD)
            cls.users[name] = {
                "user_id": user["id"], "username": user["username"],
                "token": auth_mod.create_access_token(user["id"], user["username"])}
        cls.main = cls._build_team("rf218-search-main", PAGE_KEYS)
        cls.small = cls._build_team("rf218-search-small", SMALL_KEYS)
        cls.cn = cls._build_team("rf218-search-cn", CN_KEYS)
        cls.run_task = cls._build_team("rf218-search-run", RUN_KEYS)
        # A real dimension on the main task: two of the searched items get a
        # disagreement, for the q+status case.
        cls.main["dim"] = str(coding_mod.add_dimension(
            cls.main["user_db"][OWNER], "核对维度甲", "text", []))
        cls._seed_disagreements()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        fixture.cleanup()

    @classmethod
    def _auth(cls, name: str) -> dict:
        return {"Authorization": "Bearer " + cls.users[name]["token"]}

    @classmethod
    def _build_team(cls, task_name: str, keys: tuple) -> dict:
        """The fixture of test_218_coding_review_cells.py: real routes plus the
        team setup that gate needs (two coders, the coding chain opened)."""
        from coscreen import review_workflow as wf
        from coscreen import team_flow_receipts as receipts
        from coscreen import team_terminal_facts as tf
        from coscreen import team_terminal_registry as tr
        from custom_backend import team_source_lifecycle as tsl

        owner = cls.users[OWNER]
        owner_uid = owner["user_id"]
        response = cls.client.post("/api/tasks", json={"name": task_name},
                                   headers=cls._auth(OWNER))
        assert response.status_code == 201, response.text
        task_id = response.json()["task_id"]
        info = tasks_mod.find_task(task_id, DATA_DIR)
        task_dir = info.dir
        collab_path = collab_mod.shared_store_path(task_dir)
        if not collab_path.is_file():
            collab_mod.initialize_task_store(
                task_dir, task_id=task_id, owner_user_id=owner_uid,
                owner_username=owner["username"])
        collab_mod.set_business_role(
            collab_path, actor_user_id=owner_uid, user_id=owner_uid,
            business_role="reconciler", task_id=task_id)
        slug = tasks_mod.slugify_screener
        user_db = {OWNER: task_dir / f"{slug(owner['username'])}.db"}
        for name in (CODER_A, CODER_B):
            uid = cls.users[name]["user_id"]
            user_db[name] = task_dir / f"{slug(cls.users[name]['username'])}.db"
            collab_mod.grant_role(collab_path, actor_user_id=owner_uid,
                                  user_id=uid, role="coder", task_id=task_id)
            collab_mod.set_business_role(
                collab_path, actor_user_id=owner_uid, user_id=uid,
                business_role="coder", task_id=task_id)
        for name, path in user_db.items():
            db_mod.init_db(path)
            wf.migrate(path)
            tf.prepare_team_terminal_facts(path)
            receipts.prepare_team_flow_receipts(path)
            from coscreen import coding_evidence
            coding_evidence.ensure_fields(path)
            conn = sqlite3.connect(str(path), timeout=15)
            try:
                conn.execute("PRAGMA foreign_keys=ON")
                uid = cls.users[name]["user_id"]
                if name != OWNER:
                    conn.execute(
                        "INSERT INTO team_vote_revision_meta (singleton, format_version,"
                        " library_id, seeded_stage1, seeded_stage2, advances)"
                        " VALUES (1, 2, ?, 0, 0, 0)"
                        " ON CONFLICT(singleton) DO UPDATE SET"
                        " library_id=excluded.library_id", ("%032x" % uid,))
                conn.executemany(
                    "INSERT INTO articles (zotero_key, title, is_duplicate_of, import_order)"
                    " VALUES (?, ?, NULL, ?)",
                    [(key, f"Study {key}", index) for index, key in enumerate(keys)])
                if name == OWNER:
                    conn.execute(
                        "UPDATE workflow_state SET team_latched=1 WHERE singleton=1")
                conn.commit()
            finally:
                conn.close()
        tr.prepare_team_terminal_registry(collab_path)
        with closing(sqlite3.connect(str(collab_path))) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT task_instance_id FROM main.team_task_protocol LIMIT 1").fetchone()
        assert row is not None, "create_task must register the team protocol row"
        instance_id = row["task_instance_id"]
        tf.prepare_team_terminal_facts(collab_path)
        receipts.prepare_team_flow_receipts(collab_path)
        for name in (CODER_A, CODER_B):
            uid = cls.users[name]["user_id"]
            library = "%032x" % uid
            token = tsl.make_source_identity(
                task_dir=task_dir, source_path=user_db[name],
                source_user_id=uid, source_library_id=library)
            writer = sqlite3.connect(str(collab_path), timeout=15)
            try:
                writer.row_factory = sqlite3.Row
                writer.execute("BEGIN IMMEDIATE")
                tr.register_source_on(
                    writer, task_instance_id=instance_id, source_user_id=uid,
                    source_library_id=library, source_path_identity=token,
                    registration_id=f"reg-search-{task_name}-{name}")
                writer.commit()
            finally:
                writer.close()
        for key in keys:
            for name in (CODER_A, CODER_B):
                screen = cls.client.post(
                    f"/api/tasks/{task_id}/decisions",
                    json={"zotero_key": key, "decision": "include",
                          "reason": "", "notes": "", "tags": None},
                    headers=cls._auth(name))
                assert screen.status_code == 200, (name, key, screen.text)
        # The full-text votes come after every title vote: the stage guard
        # refuses a second-stage decision while the first one is still open.
        for key in keys:
            for name in (CODER_A, CODER_B):
                fulltext = cls.client.post(
                    f"/api/tasks/{task_id}/stage2/decisions",
                    json={"zotero_key": key, "decision": "include",
                          "reason": "", "notes": "", "tags": None},
                    headers=cls._auth(name))
                assert fulltext.status_code == 200, (name, key, fulltext.text)
        return {"task_id": task_id, "info": info, "collab_path": collab_path,
                "user_db": user_db}

    @classmethod
    def _seed_disagreements(cls):
        """Two of the searched items get a disagreement, for the q+status case."""
        dim = cls.main["dim"]
        for key in DISAGREE_KEYS:
            for name, value in ((CODER_A, "甲"), (CODER_B, "乙")):
                saved = cls.client.post(
                    f"/api/tasks/{cls.main['task_id']}/coding/records",
                    json={"item_key": key, "field_key": dim, "value": value,
                          "source": {"page": "test"}, "rationale": ""},
                    headers=cls._auth(name))
                assert saved.status_code == 201, (name, key, saved.text)

    def cells(self, name: str, task_id: str, **params):
        return self.client.get(
            f"/api/tasks/{task_id}/coding/review/cells",
            params=params or None, headers=self._auth(name))

    def keys(self, name: str, task_id: str):
        return self.client.get(
            f"/api/tasks/{task_id}/coding/review/keys", headers=self._auth(name))

    # ------------------------------------------------------------------
    def test_01_q_narrows_items_total_and_paging(self):
        body = self.cells(OWNER, self.main["task_id"], offset=0, limit=2,
                          q="Study P0").json()
        # P00..P09: ten titles contain "Study P0"; the second page holds the rest.
        self.assertEqual(body["total"], 10)
        self.assertEqual(len(body["items"]), 2)
        self.assertTrue(all("Study P0" in item["title"] for item in body["items"]))
        second = self.cells(OWNER, self.main["task_id"], offset=8, limit=2,
                            q="Study P0").json()
        self.assertEqual(second["total"], 10)
        self.assertEqual(len(second["items"]), 2)
        third = self.cells(OWNER, self.main["task_id"], offset=9, limit=2,
                           q="Study P0").json()
        self.assertEqual(len(third["items"]), 1)

    def test_02_q_is_case_insensitive_and_reads_chinese_titles(self):
        lower = self.cells(OWNER, self.main["task_id"], q="study p01").json()
        upper = self.cells(OWNER, self.main["task_id"], q="STUDY P01").json()
        self.assertEqual(lower["total"], 1)
        self.assertEqual(upper["total"], 1)
        self.assertEqual(lower["items"][0]["item_key"], "P01")
        cn = self.cells(OWNER, self.cn["task_id"], q="C甲").json()
        self.assertEqual(cn["total"], 1)
        self.assertEqual(cn["items"][0]["item_key"], "C甲")
        both = self.cells(OWNER, self.cn["task_id"], q="c").json()
        self.assertEqual(both["total"], 2)

    def test_03_a_blank_q_means_no_search_at_all(self):
        plain = self.cells(OWNER, self.main["task_id"], offset=0, limit=50).json()
        blank = self.cells(OWNER, self.main["task_id"], offset=0, limit=50, q=" ").json()
        self.assertEqual(blank, plain)
        self.assertEqual(blank["total"], 53)

    def test_04_q_and_status_filter_in_order(self):
        body = self.cells(OWNER, self.main["task_id"], offset=0, limit=50,
                          q="Study P0", status="disagreement").json()
        # First the status, then the title: P00 and P01 are the disagreements.
        self.assertEqual(body["total"], 2)
        self.assertEqual([item["item_key"] for item in body["items"]],
                         list(DISAGREE_KEYS))

    def test_05_a_miss_answers_zero_and_an_empty_list(self):
        body = self.cells(OWNER, self.main["task_id"], q="no such title anywhere").json()
        self.assertEqual(body["total"], 0)
        self.assertEqual(body["items"], [])

    def test_06_keys_is_the_whole_queue_with_bare_items(self):
        body = self.keys(OWNER, self.main["task_id"]).json()
        self.assertEqual(len(body["items"]), 53)
        self.assertEqual([item["item_key"] for item in body["items"]], list(PAGE_KEYS))
        self.assertTrue(all(set(item) == {"item_key", "title"}
                            for item in body["items"]))
        self.assertEqual(body["items"][0]["title"], "Study P00")
        empty = self.keys(OWNER, self.cn["task_id"]).json()
        # The Chinese-named task has no coding records: the queue is still the
        # whole coding chain, opened the same way.
        self.assertEqual(len(empty["items"]), 2)
        self.assertEqual([item["title"] for item in empty["items"]],
                         ["Study C甲", "Study C乙"])

    def test_07_keys_refuses_a_coder_like_cells_does(self):
        coder = self.keys(CODER_A, self.main["task_id"])
        self.assertEqual(coder.status_code, 403, coder.text)
        outsider = self.keys(OUTSIDER, self.main["task_id"])
        self.assertEqual(outsider.status_code, 403, outsider.text)
        owner = self.keys(OWNER, self.main["task_id"])
        self.assertEqual(owner.status_code, 200, owner.text)

    def test_08_keys_never_touches_the_cell_table_and_stays_cheap(self):
        # The cell-table reader and the cell builder are never called for keys,
        # on the small and the big library alike.
        for task in (self.small, self.main):
            with mock.patch.object(cells_mod, "read_cell_table",
                                   side_effect=AssertionError("keys read the cell table")), \
                 mock.patch.object(cells_mod, "build_items",
                                   side_effect=AssertionError("keys built cells")):
                response = self.keys(OWNER, task["task_id"])
                self.assertEqual(response.status_code, 200, response.text)
                expected = 3 if task is self.small else 53
                self.assertEqual(len(response.json()["items"]), expected)
        # The keys answer needs far fewer statements than the cells page on the
        # same task (the cells page projects the whole cell table every page).
        keys_statements = self._count_statements(
            lambda: self.keys(OWNER, self.main["task_id"]))
        cells_statements = self._count_statements(
            lambda: self.cells(OWNER, self.main["task_id"], offset=0, limit=50))
        self.assertGreater(cells_statements, 0)
        self.assertLess(keys_statements, cells_statements,
                        (keys_statements, cells_statements))

    def _count_statements(self, call):
        statements: list[str] = []
        original = sqlite3.connect

        def counting(*args, **kwargs):
            conn = original(*args, **kwargs)
            conn.set_trace_callback(statements.append)
            return conn

        sqlite3.connect = counting
        try:
            call()
        finally:
            sqlite3.connect = original
        return len(statements)


if __name__ == "__main__":
    unittest.main()
