# -*- coding: utf-8 -*-
"""冻结列表接口分页 + 每行摘要数（真实接口，服务器模式）。

钉住五件事：

1. ``GET /coding/freezes`` 支持 ``offset``（≥0，默认 0）和 ``limit``（1 到
   100，默认 50）；越界由参数检查回 422；
2. 回话从 ``{"freezes": [...]}`` 变成 ``{"freezes": [...], "total": N}``，
   ``total`` 是这个筛选下翻页前的总版数，不是本页行数；
3. 每行在原有七个字段之后追加 ``n_records``（快照里多少条记录）、
   ``n_items``（不同文献键数）、``n_fields``（不同字段键数）和
   ``frozen_by_display``（冻结人的账号名）；原有字段一个不少、顺序不变，
   回话里没有整包 ``records``；
4. ``name`` 筛选照旧按名字相等，``total`` 是筛选后的数；排序照旧按名字、
   再按第几版；
5. 某一版的快照被库外改坏（不是 JSON）→ 400 而不是 500；编码员调用 →
   403；一版都没有（表还没建）→ ``{"freezes": [], "total": 0}``。

数据全部用产品的真实接口造：两位编码员把文献的初筛、复筛投成纳入开编码
链，经真实接口写编码员记录/核对结果/冻结；只有一个用例（快照改坏）直接
改自己合成任务的共享库。
"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# 与既有服务端夹具同法：先设环境再导入 main。
fixture = tempfile.TemporaryDirectory(prefix="rf_218_freeze_list_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import coding as coding_mod  # noqa: E402
from coscreen import db as db_mod  # noqa: E402
from coscreen import task_collaboration as collab_mod  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import DATA_DIR, app  # noqa: E402

OWNER, CODER_A, CODER_B = "rf218owner", "rf218codea", "rf218codeb"
PASSWORD = "Coding-Freeze-List-218"

#: KA/KB/KC 供摘要数用例（3 篇文献 5 格），KP 供翻页用例的单格。
KEYS = ("KA", "KB", "KC", "KP")

#: 列表行应有的键序：原有七列在前，四个新列追加在行尾。
EXPECTED_KEYS = [
    "id", "name", "version", "previous_freeze_id", "frozen_by", "created_at",
    "content_sha256", "n_records", "n_items", "n_fields", "frozen_by_display",
]


class CodingFreezeListTests(unittest.TestCase):
    """真实建队（业务角色单选 + 真实 source 登记 + 编码链开闸），零 mock。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.users = {}
        for name in (OWNER, CODER_A, CODER_B):
            user = auth_mod.create_user(name, PASSWORD)
            cls.users[name] = {
                "user_id": user["id"], "username": user["username"],
                "token": auth_mod.create_access_token(user["id"], user["username"])}
        cls._build_team()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        fixture.cleanup()

    @classmethod
    def _auth(cls, name: str) -> dict:
        return {"Authorization": "Bearer " + cls.users[name]["token"]}

    # ------------------------------------------------------------------
    @classmethod
    def _build_team(cls):
        from coscreen import review_workflow as wf
        from coscreen import team_flow_receipts as receipts
        from coscreen import team_terminal_facts as tf
        from coscreen import team_terminal_registry as tr
        from custom_backend import team_source_lifecycle as tsl

        owner = cls.users[OWNER]
        owner_uid = owner["user_id"]
        response = cls.client.post("/api/tasks", json={"name": "rf218-freeze-list"},
                                   headers=cls._auth(OWNER))
        assert response.status_code == 201, response.text
        cls.task_id = response.json()["task_id"]
        cls.info = tasks_mod.find_task(cls.task_id, DATA_DIR)
        task_dir = cls.info.dir
        cls.collab_path = collab_mod.shared_store_path(task_dir)
        if not cls.collab_path.is_file():
            collab_mod.initialize_task_store(
                task_dir, task_id=cls.task_id, owner_user_id=owner_uid,
                owner_username=owner["username"])
        collab_mod.set_business_role(
            cls.collab_path, actor_user_id=owner_uid, user_id=owner_uid,
            business_role="reconciler", task_id=cls.task_id)
        slug = tasks_mod.slugify_screener
        cls.user_db = {OWNER: task_dir / f"{slug(owner['username'])}.db"}
        for name in (CODER_A, CODER_B):
            uid = cls.users[name]["user_id"]
            cls.user_db[name] = task_dir / f"{slug(cls.users[name]['username'])}.db"
            collab_mod.grant_role(cls.collab_path, actor_user_id=owner_uid,
                                  user_id=uid, role="coder", task_id=cls.task_id)
            collab_mod.set_business_role(
                cls.collab_path, actor_user_id=owner_uid, user_id=uid,
                business_role="coder", task_id=cls.task_id)
        for name, path in cls.user_db.items():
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
                    [(key, f"Study {key}", index) for index, key in enumerate(KEYS)])
                if name == OWNER:
                    conn.execute(
                        "UPDATE workflow_state SET team_latched=1 WHERE singleton=1")
                conn.commit()
            finally:
                conn.close()
        tr.prepare_team_terminal_registry(cls.collab_path)
        with closing(sqlite3.connect(str(cls.collab_path))) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT task_instance_id FROM main.team_task_protocol LIMIT 1").fetchone()
        assert row is not None, "create_task must register the team protocol row"
        cls.instance_id = row["task_instance_id"]
        tf.prepare_team_terminal_facts(cls.collab_path)
        receipts.prepare_team_flow_receipts(cls.collab_path)
        for name in (CODER_A, CODER_B):
            uid = cls.users[name]["user_id"]
            library = "%032x" % uid
            token = tsl.make_source_identity(
                task_dir=task_dir, source_path=cls.user_db[name],
                source_user_id=uid, source_library_id=library)
            writer = sqlite3.connect(str(cls.collab_path), timeout=15)
            try:
                writer.row_factory = sqlite3.Row
                writer.execute("BEGIN IMMEDIATE")
                tr.register_source_on(
                    writer, task_instance_id=cls.instance_id, source_user_id=uid,
                    source_library_id=library, source_path_identity=token,
                    registration_id=f"reg-218-{name}")
                writer.commit()
            finally:
                writer.close()
        cls._open_coding_chain()
        # 负责人的两个字段（摘要数用例需要 2 个字段键）。
        cls.field_keys = []
        for label in ("218 摘要维度一", "218 摘要维度二"):
            dim = coding_mod.add_dimension(cls.user_db[OWNER], label, "text", [])
            cls.field_keys.append(str(dim))

    @classmethod
    def _open_coding_chain(cls):
        """两位编码员把每个键的筛选两阶段都投完（include），编码链开闸。"""
        for key in KEYS:
            for name in (CODER_A, CODER_B):
                screen = cls.client.post(
                    f"/api/tasks/{cls.task_id}/decisions",
                    json={"zotero_key": key, "decision": "include",
                          "reason": "", "notes": "", "tags": None},
                    headers=cls._auth(name))
                assert screen.status_code == 200, (name, key, screen.text)
            for name in (CODER_A, CODER_B):
                fulltext = cls.client.post(
                    f"/api/tasks/{cls.task_id}/stage2/decisions",
                    json={"zotero_key": key, "decision": "include",
                          "reason": "", "notes": "", "tags": None},
                    headers=cls._auth(name))
                assert fulltext.status_code == 200, (name, key, fulltext.text)

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def rater(self, name: str, key: str, field_key: str, value: str):
        return self.client.post(
            f"/api/tasks/{self.task_id}/coding/records",
            json={"item_key": key, "field_key": field_key, "value": value,
                  "source": {"page": "test"}, "rationale": ""},
            headers=self._auth(name))

    def consensus(self, key: str, value: str, field_key: str,
                  rater_record_ids: list[int]):
        return self.client.post(
            f"/api/tasks/{self.task_id}/coding/consensus",
            json={"item_key": key, "field_key": field_key, "value": value,
                  "source": {"page": "test"}, "rationale": "agreed",
                  "rater_record_ids": rater_record_ids},
            headers=self._auth(OWNER))

    def freeze(self, name: str, consensus_ids: list[int]):
        return self.client.post(
            f"/api/tasks/{self.task_id}/coding/freezes",
            json={"name": name, "consensus_ids": consensus_ids},
            headers=self._auth(OWNER))

    def list_freezes(self, query: str = "", name: str = OWNER):
        return self.client.get(
            f"/api/tasks/{self.task_id}/coding/freezes{query}",
            headers=self._auth(name))

    def cell_consensus_id(self, key: str, field_key: str, value: str) -> int:
        """一格一篇：编码员记一条，核对员定一条，回核对记录的编号。"""
        rater_record = self.rater(CODER_A, key, field_key, value)
        self.assertEqual(rater_record.status_code, 201, rater_record.text)
        saved = self.consensus(key, value, field_key, [rater_record.json()["id"]])
        self.assertEqual(saved.status_code, 201, saved.text)
        return saved.json()["id"]

    # ------------------------------------------------------------------
    # 翻页：先冻的 3 版（同名两版、另一个名字一版）
    # ------------------------------------------------------------------
    def test_a_pagination_limit_offset_and_total(self):
        consensus_id = self.cell_consensus_id("KP", self.field_keys[0], "paged")
        self.assertEqual(self.freeze("alpha", [consensus_id]).status_code, 201)
        self.assertEqual(self.freeze("alpha", [consensus_id]).status_code, 201)
        self.assertEqual(self.freeze("beta", [consensus_id]).status_code, 201)
        page = self.list_freezes("?limit=2")
        self.assertEqual(page.status_code, 200, page.text)
        self.assertEqual(page.json()["total"], 3, "total counts before paging")
        self.assertEqual(
            [(row["name"], row["version"]) for row in page.json()["freezes"]],
            [("alpha", 1), ("alpha", 2)],
            "ordered by name, then version")
        offset_page = self.list_freezes("?offset=2")
        self.assertEqual(offset_page.status_code, 200, offset_page.text)
        self.assertEqual(offset_page.json()["total"], 3)
        self.assertEqual(
            [(row["name"], row["version"]) for row in offset_page.json()["freezes"]],
            [("beta", 1)])
        for row in page.json()["freezes"] + offset_page.json()["freezes"]:
            self.assertEqual(row["n_records"], 1)
            self.assertEqual(row["n_items"], 1)
            self.assertEqual(row["n_fields"], 1)
            self.assertEqual(row["frozen_by"], str(self.users[OWNER]["user_id"]))
            self.assertEqual(row["frozen_by_display"], self.users[OWNER]["username"])
            if row["version"] == 1:
                self.assertIsNone(row["previous_freeze_id"])
        # 第二版的 previous_freeze_id 指向第一版（同名即新一版）。
        versions = self.list_freezes("?name=alpha").json()["freezes"]
        self.assertEqual(versions[1]["previous_freeze_id"], versions[0]["id"])

    # ------------------------------------------------------------------
    # 摘要三个数：5 格分布在 3 篇文献、2 个字段上
    # ------------------------------------------------------------------
    def test_b_summary_counts_and_freezer_display_name(self):
        cells = [
            ("KA", self.field_keys[0], "s1"),
            ("KA", self.field_keys[1], "s2"),
            ("KB", self.field_keys[0], "s3"),
            ("KB", self.field_keys[1], "s4"),
            ("KC", self.field_keys[0], "s5"),
        ]
        consensus_ids = [self.cell_consensus_id(key, field, value)
                         for key, field, value in cells]
        saved = self.freeze("delta", consensus_ids)
        self.assertEqual(saved.status_code, 201, saved.text)
        page = self.list_freezes("?name=delta")
        self.assertEqual(page.status_code, 200, page.text)
        self.assertEqual(page.json()["total"], 1)
        rows = page.json()["freezes"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["n_records"], 5, "one number per consensus record")
        self.assertEqual(rows[0]["n_items"], 3, "count distinct item keys")
        self.assertEqual(rows[0]["n_fields"], 2, "count distinct field keys")
        self.assertEqual(rows[0]["frozen_by"], str(self.users[OWNER]["user_id"]))
        self.assertEqual(rows[0]["frozen_by_display"], self.users[OWNER]["username"])

    # ------------------------------------------------------------------
    # 不带参数：照旧回全部，行尾多四个新列，没有整包 records
    # ------------------------------------------------------------------
    def test_c_all_rows_keep_shape_and_carry_no_records(self):
        page = self.list_freezes()
        self.assertEqual(page.status_code, 200, page.text)
        body = page.json()
        self.assertEqual(body["total"], 4)
        self.assertEqual(len(body["freezes"]), 4)
        self.assertNotIn("records_json", page.text)
        for row in body["freezes"]:
            self.assertEqual(list(row.keys()), EXPECTED_KEYS)
        names = [(row["name"], row["version"]) for row in body["freezes"]]
        self.assertEqual(names, sorted(names), "ordered by name, then version")

    # ------------------------------------------------------------------
    # name 筛选：只回同名的，total 是同名的版数
    # ------------------------------------------------------------------
    def test_d_name_filter_counts_only_matching_versions(self):
        page = self.list_freezes("?name=alpha")
        self.assertEqual(page.status_code, 200, page.text)
        body = page.json()
        self.assertEqual(body["total"], 2)
        self.assertEqual([row["name"] for row in body["freezes"]], ["alpha", "alpha"])
        self.assertEqual([row["version"] for row in body["freezes"]], [1, 2])
        # 筛选后的 total 与本页行数不同：一页一行也能看到完整的 total。
        window = self.list_freezes("?name=alpha&limit=1&offset=1")
        self.assertEqual(window.status_code, 200, window.text)
        self.assertEqual(window.json()["total"], 2)
        self.assertEqual(
            [(row["name"], row["version"]) for row in window.json()["freezes"]],
            [("alpha", 2)])
        missing = self.list_freezes("?name=no-such-freeze")
        self.assertEqual(missing.status_code, 200, missing.text)
        self.assertEqual(missing.json(), {"freezes": [], "total": 0})

    # ------------------------------------------------------------------
    # 一版都没有（表还没建）
    # ------------------------------------------------------------------
    def test_e_task_without_freezes_answers_empty_page(self):
        owner = self.users[OWNER]
        response = self.client.post("/api/tasks", json={"name": "rf218-no-freeze"},
                                    headers=self._auth(OWNER))
        self.assertEqual(response.status_code, 201, response.text)
        task_id = response.json()["task_id"]
        info = tasks_mod.find_task(task_id, DATA_DIR)
        collab_path = collab_mod.shared_store_path(info.dir)
        if not collab_path.is_file():
            collab_mod.initialize_task_store(
                info.dir, task_id=task_id,
                owner_user_id=owner["user_id"],
                owner_username=owner["username"])
        collab_mod.set_business_role(
            collab_path, actor_user_id=owner["user_id"], user_id=owner["user_id"],
            business_role="reconciler", task_id=task_id)
        page = self.client.get(f"/api/tasks/{task_id}/coding/freezes",
                               headers=self._auth(OWNER))
        self.assertEqual(page.status_code, 200, page.text)
        self.assertEqual(page.json(), {"freezes": [], "total": 0})

    # ------------------------------------------------------------------
    # 编码员没有 consensus:read
    # ------------------------------------------------------------------
    def test_g_coder_is_forbidden(self):
        denied = self.list_freezes(name=CODER_A)
        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertIn("Task access denied.", denied.text)

    # ------------------------------------------------------------------
    # 参数越界回 422
    # ------------------------------------------------------------------
    def test_h_out_of_range_limit_and_offset_answer_422(self):
        for query in ("?limit=101", "?limit=0", "?offset=-1"):
            rejected = self.list_freezes(query)
            self.assertEqual(rejected.status_code, 422, (query, rejected.text))

    # ------------------------------------------------------------------
    # 库外改坏某一版的快照 → 400，不是 500
    # ------------------------------------------------------------------
    def test_z_corrupted_snapshot_answers_400(self):
        with closing(sqlite3.connect(str(self.collab_path), timeout=15)) as conn:
            conn.execute("DROP TRIGGER IF EXISTS coding_freezes_no_update")
            conn.execute("UPDATE coding_freezes SET records_json=? WHERE name=?",
                         ("this is not json", "delta"))
            conn.commit()
        page = self.list_freezes()
        self.assertEqual(page.status_code, 400, page.text)
        filtered = self.list_freezes("?name=delta")
        self.assertEqual(filtered.status_code, 400, filtered.text)


if __name__ == "__main__":
    unittest.main()
