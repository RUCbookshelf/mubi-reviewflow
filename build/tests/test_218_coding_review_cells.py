# -*- coding: utf-8 -*-
"""编码核对台三个只读接口（真实接口，服务器模式）。

钉住五件事：

1. ``GET /coding/review/access``：负责人（核对员）拿到全真的入口判定、
   ``role`` 是 ``reconciler``；编码员 ``can_open``/``can_write`` 都假、
   ``role`` 是 ``coder``；和任务无关的账号 403；撤销编码员角色后下一次
   判定立刻跟着变（每次重新判，不缓存）；
2. 六种格子状态（真实接口造）：``not_started``、``pending_review``、
   ``consensus``、``stale``（核对后编码员又存一版）、``disagreement``、
   ``revision_mismatch``（负责人改了字段定义）；整篇状态按优先顺序取
   （有分歧的格子压过没人填的格子）；
3. 编码员调一页数据和编号清单都 403，负责人能读；
4. 翻页与 ``status`` 筛选：53 篇第一页 50、第二页 3、``total`` 53；
   ``status=disagreement`` 只回这种状态、``total`` 是这种状态的篇数；
   ``unfilled_by_coder`` 数对；
5. ``latest-consensus``：只回编号（回话里没有值）、``is_stale`` 对；
   语句条数不随文献数线性增长（3 篇和 53 篇的取数语句一样多）。

数据全部用产品的真实接口造：两位编码员投完两阶段筛选、经
``POST /coding/records`` 写编码员记录、负责人经 ``POST /coding/consensus``
写核对结果。所有写入都在新建的合成任务上。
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
fixture = tempfile.TemporaryDirectory(prefix="rf_218_coding_review_cells_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import coding as coding_mod  # noqa: E402
from coscreen import coding_review_cells as cells_mod  # noqa: E402
from coscreen import db as db_mod  # noqa: E402
from coscreen import task_collaboration as collab_mod  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import DATA_DIR, app  # noqa: E402

OWNER, CODER_A, CODER_B, OUTSIDER = (
    "rf218rowner", "rf218rca", "rf218rcb", "rf218rout")
PASSWORD = "Coding-Review-Cells"

#: 主任务 53 篇（翻页用）；前 9 篇各带一个格子场景，其余没人填。
PAGE_KEYS = tuple(f"P{index:02d}" for index in range(53))
DISAGREE_KEYS = ("P00", "P01")
CONSENSUS_KEYS = ("P02", "P03")
STALE_KEY = "P04"
PENDING_KEY = "P05"
REVISION_KEY = "P06"
UNFILLED_KEY = "P07"
PRIORITY_KEY = "P08"
UNTOUCHED_KEY = "P20"
#: 查询条数对照的小任务：3 篇。
SMALL_KEYS = ("S0", "S1", "S2")


class CodingReviewCellsTests(unittest.TestCase):
    """真实建队（负责人=核对员 + 两位编码员），零 mock（语句计数除外）。"""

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
        cls.main = cls._build_team("rf218-cells-main", PAGE_KEYS)
        cls.small = cls._build_team("rf218-cells-small", SMALL_KEYS)
        cls._seed_main_scenarios()
        cls._seed_small_task()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        fixture.cleanup()

    @classmethod
    def _auth(cls, name: str) -> dict:
        return {"Authorization": "Bearer " + cls.users[name]["token"]}

    # ------------------------------------------------------------------
    @classmethod
    def _build_team(cls, task_name: str, keys: tuple) -> dict:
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
                    registration_id=f"reg-cells-{task_name}-{name}")
                writer.commit()
            finally:
                writer.close()
        cls._open_coding_chain(task_id, keys)
        dim1 = coding_mod.add_dimension(user_db[OWNER], "核对维度甲", "text", [])
        dim2 = coding_mod.add_dimension(user_db[OWNER], "核对维度乙", "text", [])
        dim3 = coding_mod.add_dimension(
            user_db[OWNER], "核对维度丙", "choice", ["opt1", "opt2"])
        for name in (CODER_A, CODER_B):
            coder_dim = coding_mod.add_dimension(user_db[name], "核对维度甲", "text", [])
            saved = cls.client.post(
                f"/api/tasks/{task_id}/coding/values-batch",
                json={"zotero_key": keys[0], "values": {str(coder_dim): "yes"},
                      "notes": None, "evidence": None, "draft": False},
                headers=cls._auth(name))
            assert saved.status_code == 200, (name, saved.text)
        return {"task_id": task_id, "info": info, "collab_path": collab_path,
                "user_db": user_db, "dim1": dim1, "dim2": dim2, "dim3": dim3}

    @classmethod
    def _open_coding_chain(cls, task_id: str, keys: tuple):
        """两位编码员把每个键的筛选两阶段都投完（include），编码链开闸。"""
        for key in keys:
            for name in (CODER_A, CODER_B):
                screen = cls.client.post(
                    f"/api/tasks/{task_id}/decisions",
                    json={"zotero_key": key, "decision": "include",
                          "reason": "", "notes": "", "tags": None},
                    headers=cls._auth(name))
                assert screen.status_code == 200, (name, key, screen.text)
            for name in (CODER_A, CODER_B):
                fulltext = cls.client.post(
                    f"/api/tasks/{task_id}/stage2/decisions",
                    json={"zotero_key": key, "decision": "include",
                          "reason": "", "notes": "", "tags": None},
                    headers=cls._auth(name))
                assert fulltext.status_code == 200, (name, key, fulltext.text)

    # ------------------------------------------------------------------
    @classmethod
    def _rater(cls, task: dict, name: str, key: str, field_key: str, value: str):
        saved = cls.client.post(
            f"/api/tasks/{task['task_id']}/coding/records",
            json={"item_key": key, "field_key": field_key, "value": value,
                  "source": {"page": "test"}, "rationale": ""},
            headers=cls._auth(name))
        assert saved.status_code == 201, (name, key, saved.text)
        return saved.json()["id"]

    @classmethod
    def _consensus(cls, task: dict, key: str, field_key: str, value: str,
                   rater_record_ids: list[int]):
        saved = cls.client.post(
            f"/api/tasks/{task['task_id']}/coding/consensus",
            json={"item_key": key, "field_key": field_key, "value": value,
                  "source": {"page": "test"}, "rationale": "agreed",
                  "rater_record_ids": rater_record_ids},
            headers=cls._auth(OWNER))
        assert saved.status_code == 201, (key, saved.text)
        return saved.json()["id"]

    @classmethod
    def _seed_main_scenarios(cls):
        dim1 = str(cls.main["dim1"])
        dim2 = str(cls.main["dim2"])
        dim3 = str(cls.main["dim3"])
        for key in DISAGREE_KEYS:
            cls._rater(cls.main, CODER_A, key, dim1, "甲")
            cls._rater(cls.main, CODER_B, key, dim1, "乙")
        for key in CONSENSUS_KEYS:
            coder_a = cls._rater(cls.main, CODER_A, key, dim1, "丙")
            coder_b = cls._rater(cls.main, CODER_B, key, dim1, "丙")
            cls._consensus(cls.main, key, dim1, "丙", [coder_a, coder_b])
        stale_a = cls._rater(cls.main, CODER_A, STALE_KEY, dim1, "丁")
        stale_b = cls._rater(cls.main, CODER_B, STALE_KEY, dim1, "丁")
        cls._consensus(cls.main, STALE_KEY, dim1, "丁", [stale_a, stale_b])
        # 存储层对完全相同的重复提交幂等去重，重存换一个值才成新版本。
        cls._rater(cls.main, CODER_A, STALE_KEY, dim1, "丁二")
        cls._rater(cls.main, CODER_A, PENDING_KEY, dim1, "戊")
        cls._rater(cls.main, CODER_A, REVISION_KEY, dim3, "opt1")
        cls._rater(cls.main, CODER_A, UNFILLED_KEY, dim1, "己")
        cls._rater(cls.main, CODER_B, UNFILLED_KEY, dim1, "己")
        cls._rater(cls.main, CODER_A, UNFILLED_KEY, dim2, "庚")
        cls._rater(cls.main, CODER_A, UNFILLED_KEY, dim3, "opt1")
        cls._rater(cls.main, CODER_B, UNFILLED_KEY, dim3, "opt1")
        cls._rater(cls.main, CODER_A, PRIORITY_KEY, dim1, "辛")
        cls._rater(cls.main, CODER_B, PRIORITY_KEY, dim1, "壬")
        # 记录写下之后负责人改了字段定义（加一个选项），该格需重核。
        coding_mod.update_dimension(
            cls.main["user_db"][OWNER], cls.main["dim3"],
            options=["opt1", "opt2", "opt3"])

    @classmethod
    def _seed_small_task(cls):
        cls._rater(cls.small, CODER_A, "S0", str(cls.small["dim1"]), "甲")

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def access(self, name: str, task_id: str):
        return self.client.get(
            f"/api/tasks/{task_id}/coding/review/access", headers=self._auth(name))

    def cells(self, name: str, task_id: str, **params):
        return self.client.get(
            f"/api/tasks/{task_id}/coding/review/cells",
            params=params or None, headers=self._auth(name))

    def latest(self, name: str, task_id: str):
        return self.client.get(
            f"/api/tasks/{task_id}/coding/review/latest-consensus",
            headers=self._auth(name))

    def items_by_key(self, name: str, task_id: str) -> dict:
        response = self.cells(name, task_id, offset=0, limit=100)
        self.assertEqual(response.status_code, 200, response.text)
        return {item["item_key"]: item for item in response.json()["items"]}

    # ------------------------------------------------------------------
    # GET /coding/review/access
    # ------------------------------------------------------------------
    def test_a_access_verdicts_and_read_gates(self):
        owner = self.access(OWNER, self.main["task_id"])
        self.assertEqual(owner.status_code, 200, owner.text)
        self.assertEqual(owner.json(), {
            "team": True, "can_open": True, "can_write": True,
            "can_freeze": True, "can_reference_in_analysis": True,
            "is_owner": True, "role": "reconciler"})
        coder = self.access(CODER_A, self.main["task_id"])
        self.assertEqual(coder.status_code, 200, coder.text)
        self.assertEqual(coder.json(), {
            "team": True, "can_open": False, "can_write": False,
            "can_freeze": False, "can_reference_in_analysis": False,
            "is_owner": False, "role": "coder"})
        outsider = self.access(OUTSIDER, self.main["task_id"])
        # 和任务无关的账号被任务可见性门先拦下（403，细节句是它自己的）。
        self.assertEqual(outsider.status_code, 403, outsider.text)
        # 编码员读一页数据和编号清单都 403，负责人能读。
        coder_cells = self.cells(CODER_A, self.main["task_id"])
        self.assertEqual(coder_cells.status_code, 403, coder_cells.text)
        coder_latest = self.latest(CODER_A, self.main["task_id"])
        self.assertEqual(coder_latest.status_code, 403, coder_latest.text)
        owner_cells = self.cells(OWNER, self.main["task_id"])
        self.assertEqual(owner_cells.status_code, 200, owner_cells.text)
        owner_latest = self.latest(OWNER, self.main["task_id"])
        self.assertEqual(owner_latest.status_code, 200, owner_latest.text)

    def test_z_revoked_role_changes_verdict_without_cache(self):
        first = self.access(CODER_A, self.main["task_id"])
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()["role"], "coder")
        collab_mod.revoke_role(
            self.main["collab_path"],
            actor_user_id=self.users[OWNER]["user_id"],
            user_id=self.users[CODER_A]["user_id"],
            role="coder", task_id=self.main["task_id"])
        second = self.access(CODER_A, self.main["task_id"])
        # 撤销后不再是任务参与者，被可见性门拦下（403）；回话跟着变即无缓存。
        self.assertEqual(second.status_code, 403, second.text)

    # ------------------------------------------------------------------
    # GET /coding/review/cells
    # ------------------------------------------------------------------
    def test_b_six_cell_statuses_from_real_records(self):
        by_key = self.items_by_key(OWNER, self.main["task_id"])
        self.assertEqual(by_key[DISAGREE_KEYS[0]]["status"], "disagreement")
        # 整篇按任务书表格顺序取第一命中的状态：这页已核对的格子之上还有
        # 没人填的字段，整篇落在 not_started；格子级状态在 fields 里钉。
        self.assertEqual(by_key[CONSENSUS_KEYS[0]]["status"], "not_started")
        self.assertEqual(by_key[STALE_KEY]["status"], "stale")
        self.assertEqual(by_key[STALE_KEY]["fields"][0]["status"], "stale")
        self.assertEqual(by_key[PENDING_KEY]["status"], "pending_review")
        self.assertEqual(by_key[REVISION_KEY]["status"], "revision_mismatch")
        self.assertEqual(by_key[UNTOUCHED_KEY]["status"], "not_started")
        coder_ids = sorted([str(self.users[CODER_A]["user_id"]),
                            str(self.users[CODER_B]["user_id"])])
        consensus_item = by_key[CONSENSUS_KEYS[0]]
        self.assertEqual(consensus_item["title"], f"Study {CONSENSUS_KEYS[0]}")
        field = consensus_item["fields"][0]
        self.assertEqual(field["status"], "consensus")
        self.assertEqual([rater["rater_id"] for rater in field["raters"]], coder_ids)
        for rater in field["raters"]:
            self.assertEqual(set(rater), {"rater_id", "record_id", "version",
                                          "value", "created_at"})
        self.assertNotIn("source", field)
        consensus = field["consensus"]
        self.assertEqual(set(consensus), {
            "id", "version", "value", "rationale", "reconciler_id",
            "reconciler_name", "rater_record_ids", "created_at"})
        self.assertEqual(consensus["value"], "丙")
        self.assertEqual(consensus["reconciler_id"],
                         str(self.users[OWNER]["user_id"]))
        self.assertEqual(consensus["reconciler_name"],
                         self.users[OWNER]["username"])
        self.assertEqual(consensus["rater_record_ids"],
                         sorted(rater["record_id"] for rater in field["raters"]))
        # 字段定义来自负责人现在的定义（含六个投影键）。
        self.assertEqual(field["field_key"], str(self.main["dim1"]))
        self.assertEqual(set(field), {"field_key", "name", "dtype", "options",
                                      "multi_select", "unit", "status",
                                      "raters", "consensus"})
        self.assertEqual(field["name"], "核对维度甲")

    def test_c_item_status_takes_the_highest_priority_cell(self):
        by_key = self.items_by_key(OWNER, self.main["task_id"])
        item = by_key[PRIORITY_KEY]
        cell_statuses = [field["status"] for field in item["fields"]]
        self.assertIn("disagreement", cell_statuses)
        self.assertIn("not_started", cell_statuses)
        self.assertEqual(item["status"], "disagreement")

    def test_d_unfilled_by_coder_counts_missing_fields(self):
        by_key = self.items_by_key(OWNER, self.main["task_id"])
        unfilled = by_key[UNFILLED_KEY]["unfilled_by_coder"]
        self.assertEqual(unfilled, {
            str(self.users[CODER_A]["user_id"]): 0,
            str(self.users[CODER_B]["user_id"]): 1})

    def test_e_paging_and_status_filter_totals(self):
        first = self.cells(OWNER, self.main["task_id"], offset=0, limit=50)
        body = first.json()
        self.assertEqual(body["total"], 53)
        self.assertEqual(len(body["items"]), 50)
        self.assertEqual(body["offset"], 0)
        self.assertEqual(body["limit"], 50)
        self.assertFalse(body["paused"])
        self.assertGreaterEqual(body["policy_version"], 1)
        second = self.cells(OWNER, self.main["task_id"], offset=50, limit=50)
        second_body = second.json()
        self.assertEqual(second_body["total"], 53)
        self.assertEqual(len(second_body["items"]), 3)
        filtered = self.cells(OWNER, self.main["task_id"],
                              offset=0, limit=50, status="disagreement")
        filtered_body = filtered.json()
        self.assertEqual(filtered_body["total"], 3,
                         "a filtered total counts only this status")
        self.assertEqual({item["item_key"] for item in filtered_body["items"]},
                         set(DISAGREE_KEYS) | {PRIORITY_KEY})
        self.assertTrue(
            all(item["status"] == "disagreement" for item in filtered_body["items"]))
        self.assertEqual(filtered_body["offset"], 0)
        self.assertEqual(filtered_body["limit"], 50)

    def test_f_coders_list_is_sorted_with_display_names(self):
        body = self.cells(OWNER, self.main["task_id"], offset=0, limit=1).json()
        coder_ids = sorted([str(self.users[CODER_A]["user_id"]),
                            str(self.users[CODER_B]["user_id"])])
        self.assertEqual([coder["rater_id"] for coder in body["coders"]], coder_ids)
        names = {coder["rater_id"]: coder["name"] for coder in body["coders"]}
        for name in (CODER_A, CODER_B):
            self.assertEqual(names[str(self.users[name]["user_id"])],
                             self.users[name]["username"])

    def test_g_query_count_is_constant_not_per_cell(self):
        counted = {}
        for label, task in (("small", self.small), ("main", self.main)):
            counted[label] = self._count_cell_statements(task)
        self.assertGreater(counted["main"], 0)
        self.assertEqual(counted["small"], counted["main"],
                         "53 items must not need more statements than 3")
        self.assertLessEqual(counted["main"], 8)

    def _count_cell_statements(self, task: dict) -> int:
        original = cells_mod._open_read
        statements: list[str] = []

        def counting(path):
            conn = original(path)
            conn.set_trace_callback(statements.append)
            return conn

        cells_mod._open_read = counting
        try:
            response = self.cells(OWNER, task["task_id"], offset=0, limit=100)
        finally:
            cells_mod._open_read = original
        self.assertEqual(response.status_code, 200, response.text)
        return len(statements)

    # ------------------------------------------------------------------
    # GET /coding/review/latest-consensus
    # ------------------------------------------------------------------
    def test_h_latest_consensus_ids_only_with_stale_flags(self):
        response = self.latest(OWNER, self.main["task_id"])
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["total_cells"], 3)
        self.assertEqual(len(body["cells"]), 3)
        dim1 = str(self.main["dim1"])
        for cell in body["cells"]:
            self.assertEqual(set(cell), {"item_key", "field_key",
                                         "consensus_id", "is_stale"})
            self.assertEqual(cell["field_key"], dim1)
        self.assertEqual([cell["item_key"] for cell in body["cells"]],
                         sorted(CONSENSUS_KEYS) + [STALE_KEY])
        stale_by_key = {cell["item_key"]: cell["is_stale"] for cell in body["cells"]}
        self.assertFalse(stale_by_key[CONSENSUS_KEYS[0]])
        self.assertFalse(stale_by_key[CONSENSUS_KEYS[1]])
        self.assertTrue(stale_by_key[STALE_KEY],
                        "the consensus citing a superseded record is stale")
        self.assertNotIn("value", response.text)


if __name__ == "__main__":
    unittest.main()
