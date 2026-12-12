# -*- coding: utf-8 -*-
"""编码核对台批量写核对结果（真实接口，服务器模式）。

钉住八件事：

1. 一批 3 格一次写完：``written`` 与格子一一对应、每格有 ``consensus_id``，
   共享库里的核对结果引用了正确的编码员记录、理由按格生效，回执响应头在；
2. 整批不写：批内某一格引用的编码员记录不再是最新版 → 409
   ``coding_consensus_inputs_stale`` 带上出错的那一格，共享库零写入；
3. 值不合字段定义、同一批里重复格、最终理由空白 → 400 带出错的那一格，零写入；
4. 501 格 / 空列表 / 多带不认识的键 → 422；
5. 权限：编码员 403、未登录 401、核对员角色被撤销后 403 且零写入、
   非团队任务 400 ``coding_review_team_only``；
6. 理由：格子自己的理由优先于整批 ``reason``；都没给 → 400；
7. 整批只开一个写窗口，``item_keys`` 是去重后的文献键；
8. 请求编号：同编号同内容重试回原结果不重复写；同编号不同内容被拒；
   编号不是 UUID → 400。

数据全部用产品的真实接口造：两位编码员各在编码页保存（values-batch）、
经真实接口写编码员记录，再打批量接口。各用例用不同题录键，互不串数。
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# 与既有服务端夹具同法：先设环境再导入 main。
fixture = tempfile.TemporaryDirectory(prefix="rf_218_coding_consensus_batch_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import coding as coding_mod  # noqa: E402
from coscreen import db as db_mod  # noqa: E402
from coscreen import task_collaboration as collab_mod  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import DATA_DIR, app  # noqa: E402

OWNER, CODER_A, CODER_B, RECON = (
    "rf218bowner", "rf218bcodea", "rf218bcodeb", "rf218brecon")
PASSWORD = "Coding-Batch-218"

#: K1 供编码页保存（真实 values-batch）；其余键各归一个用例，互不串数。
KEY_SAVE = "K1"
KEYS = ("K1", "BA", "BB", "BC", "BD", "BE", "BF", "BG", "BH", "BI", "BJ", "BK",
        "BL", "BM")

TEAM_ONLY_ZH = "编码核对只在团队任务里提供。"
VALUE_SENTENCE = "Value does not match the canonical coding field."
RATIONALE_SENTENCE = "A review rationale is required for every cell."


class CodingConsensusBatchTests(unittest.TestCase):
    """真实建队（业务角色单选 + 真实 source 登记 + 编码链开闸），零 mock 写路径。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.users = {}
        for name in (OWNER, CODER_A, CODER_B, RECON):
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

    @classmethod
    def _headers(cls, name: str, request_id: str | None = None) -> dict:
        headers = cls._auth(name)
        if request_id is not None:
            headers["X-Request-ID"] = request_id
        return headers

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
        response = cls.client.post("/api/tasks", json={"name": "rf218b-consensus-batch"},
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
        # 一位非属主的核对员：授权（grant + 单选）照编码员的同两行搭法，
        # 供「撤销核对员角色」用例用；撤销走同一个模块的 revoke_role。
        uid = cls.users[RECON]["user_id"]
        cls.user_db[RECON] = task_dir / f"{slug(cls.users[RECON]['username'])}.db"
        collab_mod.grant_role(cls.collab_path, actor_user_id=owner_uid,
                              user_id=uid, role="reconciler", task_id=cls.task_id)
        collab_mod.set_business_role(
            cls.collab_path, actor_user_id=owner_uid, user_id=uid,
            business_role="reconciler", task_id=cls.task_id)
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
                    registration_id=f"reg-218b-{name}")
                writer.commit()
            finally:
                writer.close()
        cls._open_coding_chain()

    @classmethod
    def _open_coding_chain(cls):
        """两位编码员把每个键的筛选两阶段都投完（include），编码链开闸后各存一篇。"""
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
        cls.dim_id = None
        cls.choice_id = None
        for name in (OWNER, CODER_A, CODER_B):
            dim = coding_mod.add_dimension(cls.user_db[name], "218 核对维度", "text", [])
            choice = coding_mod.add_dimension(
                cls.user_db[name], "218 核对选项维度", "choice", ["甲", "乙"])
            if name == OWNER:
                cls.dim_id = dim
                cls.choice_id = choice
        for name in (CODER_A, CODER_B):
            saved = cls.client.post(
                f"/api/tasks/{cls.task_id}/coding/values-batch",
                json={"zotero_key": KEY_SAVE, "values": {str(cls.dim_id): "yes"},
                      "notes": None, "evidence": None, "draft": False},
                headers=cls._auth(name))
            assert saved.status_code == 200, (name, saved.text)

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def rater(self, name: str, key: str, value: str,
              field_key: str | None = None) -> int:
        """Coder saves one coding record through the real endpoint; returns its id."""
        response = self.client.post(
            f"/api/tasks/{self.task_id}/coding/records",
            json={"item_key": key, "field_key": field_key or str(self.dim_id),
                  "value": value, "source": {"page": "test"}, "rationale": ""},
            headers=self._headers(name))
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["id"]

    def batch(self, cells: list[dict], reason: str | None = None,
              request_id: str | None = None, name: str = OWNER):
        payload = {"cells": cells}
        if reason is not None:
            payload["reason"] = reason
        return self.client.post(
            f"/api/tasks/{self.task_id}/coding/consensus/batch",
            json=payload, headers=self._headers(name, request_id))

    def collab_count(self, table: str, key: str | None = None) -> int:
        with closing(sqlite3.connect(str(self.collab_path))) as conn:
            if key is None:
                return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            return conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE item_key=?", (key,)).fetchone()[0]

    def consensus_rows(self, key: str) -> list[sqlite3.Row]:
        with closing(sqlite3.connect(str(self.collab_path))) as conn:
            conn.row_factory = sqlite3.Row
            return conn.execute(
                "SELECT id, item_key, field_key, reconciler_id, value_json, rationale"
                " FROM coding_consensus_records WHERE item_key=? ORDER BY id",
                (key,)).fetchall()

    def consensus_sources(self, consensus_id: int) -> list[int]:
        with closing(sqlite3.connect(str(self.collab_path))) as conn:
            return [row[0] for row in conn.execute(
                "SELECT rater_record_id FROM coding_consensus_sources"
                " WHERE consensus_id=? ORDER BY rater_record_id", (consensus_id,))]

    # ------------------------------------------------------------------
    # 一批 3 格一次写完
    # ------------------------------------------------------------------
    def test_a_batch_writes_all_cells_and_cites_the_coder_records(self):
        field_key = str(self.dim_id)
        ids = {key: sorted((
            self.rater(CODER_A, key, "A1"), self.rater(CODER_B, key, "B1")))
            for key in ("BA", "BB", "BC")}
        response = self.batch([
            {"item_key": "BA", "field_key": field_key, "value": "A1",
             "rater_record_ids": ids["BA"]},
            {"item_key": "BB", "field_key": field_key, "value": "A1",
             "rater_record_ids": ids["BB"], "rationale": "分歧已复核"},
            {"item_key": "BC", "field_key": field_key, "value": "B1",
             "rater_record_ids": ids["BC"]},
        ], reason="编码员取值一致，直接采纳")
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertEqual(body["written"], 3)
        self.assertEqual([cell["item_key"] for cell in body["cells"]],
                         ["BA", "BB", "BC"])
        self.assertTrue(all(isinstance(cell["consensus_id"], int)
                            for cell in body["cells"]))
        # 回执响应头在。
        self.assertTrue(response.headers.get("X-Request-Id"))
        self.assertTrue(response.headers.get("X-Receipt-Id"))
        self.assertEqual(response.headers.get("X-Idempotent-Replay"), "false")
        # 共享库 3 条，理由按格生效，引用的编码员记录对。
        rows = []
        for key in ("BA", "BB", "BC"):
            key_rows = self.consensus_rows(key)
            self.assertEqual(len(key_rows), 1, key)
            rows.extend(key_rows)
        self.assertEqual([cell["consensus_id"] for cell in body["cells"]],
                         [row["id"] for row in rows])
        self.assertEqual(rows[0]["rationale"], "编码员取值一致，直接采纳")
        self.assertEqual(rows[1]["rationale"], "分歧已复核")
        self.assertEqual(rows[2]["rationale"], "编码员取值一致，直接采纳")
        self.assertEqual(json.loads(rows[2]["value_json"]), "B1")
        for row in rows:
            self.assertEqual(row["field_key"], field_key)
            self.assertEqual(self.consensus_sources(row["id"]),
                             ids[row["item_key"]])

    # ------------------------------------------------------------------
    # 整批不写：第 3 格引用过期 → 409 带那一格，零写入
    # ------------------------------------------------------------------
    def test_b_stale_cell_rolls_back_the_whole_batch(self):
        field_key = str(self.dim_id)
        ids = {}
        for key in ("BD", "BE", "BF"):
            ids[key] = sorted((
                self.rater(CODER_A, key, "A1"), self.rater(CODER_B, key, "B1")))
        # 写批之前，编码员 A 把第 3 格改值再存一版：批里引用的 v1 不再是最新。
        self.rater(CODER_A, "BF", "A2")
        response = self.batch([
            {"item_key": "BD", "field_key": field_key, "value": "A1",
             "rater_record_ids": ids["BD"]},
            {"item_key": "BE", "field_key": field_key, "value": "A1",
             "rater_record_ids": ids["BE"]},
            {"item_key": "BF", "field_key": field_key, "value": "A1",
             "rater_record_ids": ids["BF"]},
        ], reason="编码员取值一致，直接采纳")
        self.assertEqual(response.status_code, 409, response.text)
        detail = response.json()["detail"]
        self.assertEqual(detail["error_code"], "coding_consensus_inputs_stale")
        self.assertEqual(detail["message_key"], "coding.consensus_inputs_stale")
        self.assertEqual(detail["params"], {"item_key": "BF", "field_key": field_key})
        self.assertEqual(detail["cell"],
                         {"index": 2, "item_key": "BF", "field_key": field_key})
        for key in ("BD", "BE", "BF"):
            self.assertEqual(self.collab_count("coding_consensus_records", key), 0,
                             f"a stale batch must not write anything ({key})")

    # ------------------------------------------------------------------
    # 值不合字段定义 → 400 带那一格，零写入
    # ------------------------------------------------------------------
    def test_c_value_outside_field_options_is_refused(self):
        field_key = str(self.choice_id)
        response = self.batch([
            {"item_key": "BG", "field_key": field_key, "value": "丙",
             "rationale": "复核后定"},
        ])
        self.assertEqual(response.status_code, 400, response.text)
        detail = response.json()["detail"]
        self.assertEqual(detail["error"], VALUE_SENTENCE)
        self.assertEqual(detail["cell"],
                         {"index": 0, "item_key": "BG", "field_key": field_key})
        self.assertEqual(self.collab_count("coding_consensus_records", "BG"), 0)

    # ------------------------------------------------------------------
    # 同一批里同一格出现两次 → 400 带第二处，零写入
    # ------------------------------------------------------------------
    def test_d_duplicate_cell_is_refused(self):
        field_key = str(self.dim_id)
        cell = {"item_key": "BH", "field_key": field_key, "value": "A1",
                "rationale": "复核后定"}
        response = self.batch([cell, dict(cell)])
        self.assertEqual(response.status_code, 400, response.text)
        detail = response.json()["detail"]
        self.assertEqual(detail["cell"],
                         {"index": 1, "item_key": "BH", "field_key": field_key})
        self.assertEqual(self.collab_count("coding_consensus_records", "BH"), 0)

    # ------------------------------------------------------------------
    # 501 格 / 空列表 / 多带不认识的键 → 422
    # ------------------------------------------------------------------
    def test_e_body_limits_refuse_oversized_empty_and_unknown_keys(self):
        field_key = str(self.dim_id)
        cell = {"item_key": "BA", "field_key": field_key, "value": "A1",
                "rationale": "复核后定"}
        too_many = self.batch([dict(cell) for _ in range(501)])
        self.assertEqual(too_many.status_code, 422, too_many.text)
        empty = self.batch([])
        self.assertEqual(empty.status_code, 422, empty.text)
        unknown = self.client.post(
            f"/api/tasks/{self.task_id}/coding/consensus/batch",
            json={"cells": [cell], "note": "extra"},
            headers=self._auth(OWNER))
        self.assertEqual(unknown.status_code, 422, unknown.text)
        missing_reason = self.client.post(
            f"/api/tasks/{self.task_id}/coding/consensus/batch",
            json={"cells": [dict(cell, rationale=None)]},
            headers=self._auth(OWNER))
        self.assertEqual(missing_reason.status_code, 422, missing_reason.text)

    # ------------------------------------------------------------------
    # 权限
    # ------------------------------------------------------------------
    def test_f1_coder_cannot_write_batch(self):
        cell = {"item_key": "BI", "field_key": str(self.dim_id), "value": "A1",
                "rationale": "复核后定"}
        denied = self.batch([cell], name=CODER_A)
        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertIn("Task access denied.", denied.text)
        self.assertEqual(self.collab_count("coding_consensus_records", "BI"), 0)

    def test_f2_unauthenticated_gets_401(self):
        cell = {"item_key": "BI", "field_key": str(self.dim_id), "value": "A1",
                "rationale": "复核后定"}
        response = self.client.post(
            f"/api/tasks/{self.task_id}/coding/consensus/batch",
            json={"cells": [cell]})
        self.assertEqual(response.status_code, 401, response.text)
        self.assertEqual(self.collab_count("coding_consensus_records", "BI"), 0)

    def test_f3_revoked_reconciler_is_refused_and_writes_nothing(self):
        field_key = str(self.dim_id)
        ids = sorted((self.rater(CODER_A, "BI", "A1"), self.rater(CODER_B, "BI", "B1")))
        cell = {"item_key": "BI", "field_key": field_key, "value": "A1",
                "rater_record_ids": ids, "rationale": "复核后定"}
        allowed = self.batch([cell], name=RECON)
        self.assertEqual(allowed.status_code, 201, allowed.text)
        self.assertEqual(self.collab_count("coding_consensus_records", "BI"), 1)
        collab_mod.revoke_role(
            self.collab_path, actor_user_id=self.users[OWNER]["user_id"],
            user_id=self.users[RECON]["user_id"], role="reconciler",
            task_id=self.task_id)
        denied = self.batch([cell], name=RECON)
        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertIn("Task access denied.", denied.text)
        self.assertEqual(self.collab_count("coding_consensus_records", "BI"), 1,
                         "a revoked reconciler must not write")

    def test_f4_personal_task_is_refused_as_team_only(self):
        created = self.client.post("/api/tasks",
                                   json={"name": "rf218b-personal"},
                                   headers=self._auth(OWNER))
        self.assertEqual(created.status_code, 201, created.text)
        personal_id = created.json()["task_id"]
        cell = {"item_key": "BA", "field_key": str(self.dim_id), "value": "A1",
                "rationale": "复核后定"}
        response = self.client.post(
            f"/api/tasks/{personal_id}/coding/consensus/batch",
            json={"cells": [cell], "reason": "编码员取值一致，直接采纳"},
            headers=self._auth(OWNER))
        self.assertEqual(response.status_code, 400, response.text)
        detail = response.json()["detail"]
        self.assertEqual(detail["error_code"], "coding_review_team_only")
        self.assertEqual(detail["message_key"], "coding.review_team_only")
        self.assertEqual(detail["message"], TEAM_ONLY_ZH)

    # ------------------------------------------------------------------
    # 理由：格子自己的理由优先；都没给 → 400
    # ------------------------------------------------------------------
    def test_g_rationale_falls_back_to_reason_and_blank_is_refused(self):
        field_key = str(self.dim_id)
        ids_bj = sorted((self.rater(CODER_A, "BJ", "A1"), self.rater(CODER_B, "BJ", "B1")))
        ids_bk = sorted((self.rater(CODER_A, "BK", "A1"), self.rater(CODER_B, "BK", "B1")))
        response = self.batch([
            {"item_key": "BJ", "field_key": field_key, "value": "A1",
             "rater_record_ids": ids_bj, "rationale": "分歧已复核"},
            {"item_key": "BK", "field_key": field_key, "value": "A1",
             "rater_record_ids": ids_bk},
        ], reason="整批理由")
        self.assertEqual(response.status_code, 201, response.text)
        rows = {row["item_key"]: row for row in
                self.consensus_rows("BJ") + self.consensus_rows("BK")}
        self.assertEqual(rows["BJ"]["rationale"], "分歧已复核")
        self.assertEqual(rows["BK"]["rationale"], "整批理由")
        # 格子和整批都没给理由 → 400 带那一格，零写入。
        ids_bl = sorted((self.rater(CODER_A, "BL", "A1"), self.rater(CODER_B, "BL", "B1")))
        blank = self.batch([
            {"item_key": "BL", "field_key": field_key, "value": "A1",
             "rater_record_ids": ids_bl},
        ])
        self.assertEqual(blank.status_code, 400, blank.text)
        detail = blank.json()["detail"]
        self.assertEqual(detail["error"], RATIONALE_SENTENCE)
        self.assertEqual(detail["cell"],
                         {"index": 0, "item_key": "BL", "field_key": field_key})
        self.assertEqual(self.collab_count("coding_consensus_records", "BL"), 0)

    # ------------------------------------------------------------------
    # 整批只开一个写窗口，item_keys 是去重后的文献键
    # ------------------------------------------------------------------
    def test_h_whole_batch_shares_one_write_window(self):
        field_key = str(self.dim_id)
        ids = {key: sorted((
            self.rater(CODER_A, key, "A1"), self.rater(CODER_B, key, "B1")))
            for key in ("BA", "BB", "BC")}
        runtime = app.state.review_workflow
        with mock.patch.object(runtime, "mutate", wraps=runtime.mutate) as spy:
            response = self.batch([
                {"item_key": key, "field_key": field_key, "value": "A1",
                 "rater_record_ids": ids[key]} for key in ("BA", "BB", "BC")],
                reason="编码员取值一致，直接采纳")
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(spy.call_count, 1, "one batch must open one write window")
        self.assertEqual(spy.call_args.kwargs["item_keys"], ("BA", "BB", "BC"))
        self.assertEqual(response.json()["written"], 3)

    # ------------------------------------------------------------------
    # 请求编号：重试回原结果；同编号不同内容被拒；编号不是 UUID → 400
    # ------------------------------------------------------------------
    def test_i_request_number_replays_refuses_and_rejects_bad_ids(self):
        field_key = str(self.dim_id)
        ids = sorted((self.rater(CODER_A, "BM", "A1"), self.rater(CODER_B, "BM", "B1")))
        cell = {"item_key": "BM", "field_key": field_key, "value": "A1",
                "rater_record_ids": ids}
        request_id = str(uuid.uuid4())
        first = self.batch([cell], reason="编码员取值一致，直接采纳",
                           request_id=request_id)
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual(self.collab_count("coding_consensus_records", "BM"), 1)
        replay = self.batch([cell], reason="编码员取值一致，直接采纳",
                            request_id=request_id)
        self.assertEqual(replay.status_code, 201, replay.text)
        self.assertEqual(replay.json(), first.json())
        self.assertEqual(replay.headers.get("X-Idempotent-Replay"), "true")
        self.assertEqual(self.collab_count("coding_consensus_records", "BM"), 1,
                         "same request number must not add a record")
        clash = self.batch([dict(cell, value="B1")], reason="编码员取值一致，直接采纳",
                           request_id=request_id)
        self.assertEqual(clash.status_code, 409, clash.text)
        self.assertEqual(clash.json()["detail"]["code"], "request_receipt_conflict")
        self.assertEqual(self.collab_count("coding_consensus_records", "BM"), 1)
        denied = self.batch([cell], reason="编码员取值一致，直接采纳",
                            request_id="not-a-request-id")
        self.assertEqual(denied.status_code, 400, denied.text)
        self.assertIn("X-Request-ID must be a UUID.", denied.text)
        self.assertEqual(self.collab_count("coding_consensus_records", "BM"), 1)


if __name__ == "__main__":
    unittest.main()
