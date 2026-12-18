# -*- coding: utf-8 -*-
"""编码核对台三个写接口认页面请求编号 + 「来源过期」409（真实接口，服务器模式）。

钉住四件事：

1. ``POST /coding/records``、``POST /coding/consensus``、``POST /coding/freezes``
   接受可选的 ``X-Request-ID`` 请求头：同编号同内容重试不重复写，回话与
   第一次相同并带 ``X-Idempotent-Replay: true``（团队写窗口既有回执办法）；
2. 不带请求头时行为与改动前完全一样：服务器自己生成编号，每次都是新的一次；
3. 同编号不同内容被团队写窗口的回执检查拒绝（409），什么都不写；
   编号不是 UUID 时回 400，与单条判定接口同一句话；
4. 共识引用的编码员记录已不是最新版时回 409 ``coding_consensus_inputs_stale``
   （message_key ``coding.consensus_inputs_stale``），零写入，回话里没有
   编码员的编码内容。

数据全部用产品的真实接口造：两个编码员各在编码页保存（values-batch），
再经真实接口写编码员记录/核对结果/冻结。断言直接查共享库计数；各用例
用不同题录键，互不串数。
"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# 与既有服务端夹具同法：先设环境再导入 main。
fixture = tempfile.TemporaryDirectory(prefix="rf_218_coding_review_ids_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import coding as coding_mod  # noqa: E402
from coscreen import db as db_mod  # noqa: E402
from coscreen import task_collaboration as collab_mod  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import DATA_DIR, app  # noqa: E402

# Other suites register users in the same server session during full validation.
_TEAM = uuid.uuid4().hex[:10]
OWNER, CODER_A, CODER_B = (f"req{role}{_TEAM}" for role in ("o", "a", "b"))
PASSWORD = "Coding-Review-218"

#: K1 供编码页保存（真实 values-batch）；其余键各归一个用例，互不串数。
KEY_SAVE = "K1"
KEYS = ("K1", "KA", "KA2", "KB", "KB2", "KC", "KD", "KU", "KU2", "KU3")

STALE_ZH = "编码员的值已更新，请刷新这一格后再保存核对结果。"
NOT_A_UUID = "not-a-request-id"


class CodingReviewRequestIdsTests(unittest.TestCase):
    """真实建队（业务角色单选 + 真实 source 登记 + 编码链开闸），零 mock。"""

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(fixture.cleanup)
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.addClassCleanup(cls.client.__exit__, None, None, None)
        cls.users = {}
        for name in (OWNER, CODER_A, CODER_B):
            user = auth_mod.create_user(name, PASSWORD)
            cls.users[name] = {
                "user_id": user["id"], "username": user["username"],
                "token": auth_mod.create_access_token(user["id"], user["username"])}
        cls._build_team()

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
        response = cls.client.post("/api/tasks", json={"name": "rf218-coding-review"},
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
        for name in (OWNER, CODER_A, CODER_B):
            dim = coding_mod.add_dimension(cls.user_db[name], "218 核对维度", "text", [])
            if name == OWNER:
                cls.dim_id = dim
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
    def rater(self, name: str, key: str, value: str, request_id: str | None = None):
        return self.client.post(
            f"/api/tasks/{self.task_id}/coding/records",
            json={"item_key": key, "field_key": str(self.dim_id), "value": value,
                  "source": {"page": "test"}, "rationale": ""},
            headers=self._headers(name, request_id))

    def consensus(self, key: str, value: str, rater_record_ids: list[int],
                  request_id: str | None = None):
        return self.client.post(
            f"/api/tasks/{self.task_id}/coding/consensus",
            json={"item_key": key, "field_key": str(self.dim_id), "value": value,
                  "source": {"page": "test"}, "rationale": "agreed",
                  "rater_record_ids": rater_record_ids},
            headers=self._headers(OWNER, request_id))

    def freeze(self, name: str, consensus_ids: list[int], request_id: str | None = None):
        return self.client.post(
            f"/api/tasks/{self.task_id}/coding/freezes",
            json={"name": name, "consensus_ids": consensus_ids},
            headers=self._headers(OWNER, request_id))

    def collab_count(self, table: str, key: str | None = None) -> int:
        with closing(sqlite3.connect(str(self.collab_path))) as conn:
            # The tables are created by the first write. Before that there is nothing to
            # count, and asking would only raise "no such table".
            known = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
            if known is None:
                return 0
            if key is None:
                return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            return conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE item_key=?", (key,)).fetchone()[0]

    # ------------------------------------------------------------------
    # POST /coding/records
    # ------------------------------------------------------------------
    def test_a_rater_replay_and_missing_id_keeps_old_behaviour(self):
        request_id = str(uuid.uuid4())
        first = self.rater(CODER_A, "KA", "A1", request_id=request_id)
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual(self.collab_count("coding_rater_records", "KA"), 1)
        replay = self.rater(CODER_A, "KA", "A1", request_id=request_id)
        self.assertEqual(replay.status_code, 201, replay.text)
        self.assertEqual(replay.json(), first.json())
        self.assertEqual(replay.headers.get("X-Idempotent-Replay"), "true")
        self.assertEqual(self.collab_count("coding_rater_records", "KA"), 1,
                         "same request id must not add a record")
        # 不带编号：服务器自己生成编号，两次都是新的一次（旧行为不变）。
        plain_one = self.rater(CODER_A, "KA", "A2")
        plain_two = self.rater(CODER_A, "KA", "A3")
        self.assertEqual(plain_one.status_code, 201, plain_one.text)
        self.assertEqual(plain_two.status_code, 201, plain_two.text)
        self.assertNotEqual(plain_two.headers.get("X-Idempotent-Replay"), "true")
        self.assertEqual(self.collab_count("coding_rater_records", "KA"), 3)

    def test_a2_rater_same_id_other_content_refused(self):
        first = self.rater(CODER_A, "KA2", "B1", request_id=str(uuid.uuid4()))
        self.assertEqual(first.status_code, 201, first.text)
        clash = self.rater(CODER_A, "KA2", "B2",
                           request_id=first.headers.get("X-Request-Id"))
        self.assertEqual(clash.status_code, 409, clash.text)
        self.assertEqual(clash.json()["detail"]["code"], "request_receipt_conflict")
        self.assertEqual(self.collab_count("coding_rater_records", "KA2"), 1,
                         "refused retry must not write")

    def test_a3_rater_non_uuid_request_id_is_400(self):
        denied = self.rater(CODER_A, "KU", "C1", request_id=NOT_A_UUID)
        self.assertEqual(denied.status_code, 400, denied.text)
        self.assertIn("X-Request-ID must be a UUID.", denied.text)
        self.assertEqual(self.collab_count("coding_rater_records", "KU"), 0)

    # ------------------------------------------------------------------
    # POST /coding/consensus
    # ------------------------------------------------------------------
    def test_b_consensus_replay_and_missing_id_keeps_old_behaviour(self):
        coder_a = self.rater(CODER_A, "KB", "A1")
        coder_b = self.rater(CODER_B, "KB", "B1")
        self.assertEqual(coder_a.status_code, 201, coder_a.text)
        self.assertEqual(coder_b.status_code, 201, coder_b.text)
        ids = [coder_a.json()["id"], coder_b.json()["id"]]
        request_id = str(uuid.uuid4())
        first = self.consensus("KB", "A1", ids, request_id=request_id)
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual(self.collab_count("coding_consensus_records", "KB"), 1)
        replay = self.consensus("KB", "A1", ids, request_id=request_id)
        self.assertEqual(replay.status_code, 201, replay.text)
        self.assertEqual(replay.json(), first.json())
        self.assertEqual(replay.headers.get("X-Idempotent-Replay"), "true")
        self.assertEqual(self.collab_count("coding_consensus_records", "KB"), 1)
        plain_one = self.consensus("KB", "A1", ids)
        plain_two = self.consensus("KB", "A1", ids)
        self.assertEqual(plain_one.status_code, 201, plain_one.text)
        self.assertEqual(plain_two.status_code, 201, plain_two.text)
        self.assertEqual(self.collab_count("coding_consensus_records", "KB"), 3,
                         "without a request id every call is a new one")

    def test_b2_consensus_same_id_other_content_refused(self):
        coder_a = self.rater(CODER_A, "KB2", "A1")
        self.assertEqual(coder_a.status_code, 201, coder_a.text)
        first = self.consensus("KB2", "A1", [coder_a.json()["id"]],
                               request_id=str(uuid.uuid4()))
        self.assertEqual(first.status_code, 201, first.text)
        clash = self.consensus("KB2", "A2", [coder_a.json()["id"]],
                               request_id=first.headers.get("X-Request-Id"))
        self.assertEqual(clash.status_code, 409, clash.text)
        self.assertEqual(clash.json()["detail"]["code"], "request_receipt_conflict")
        self.assertEqual(self.collab_count("coding_consensus_records", "KB2"), 1)

    def test_b3_consensus_non_uuid_request_id_is_400(self):
        coder_a = self.rater(CODER_A, "KU2", "C1")
        self.assertEqual(coder_a.status_code, 201, coder_a.text)
        denied = self.consensus("KU2", "C1", [coder_a.json()["id"]],
                                request_id=NOT_A_UUID)
        self.assertEqual(denied.status_code, 400, denied.text)
        self.assertIn("X-Request-ID must be a UUID.", denied.text)
        self.assertEqual(self.collab_count("coding_consensus_records", "KU2"), 0)

    def test_b4_stale_inputs_answer_409_with_dedicated_code(self):
        # 编码员 A 出新版后，引用旧版的核对结果是状态冲突：409 专用码，零写入。
        coder_a_v1 = self.rater(CODER_A, "KD", "A1")
        coder_b = self.rater(CODER_B, "KD", "B1")
        self.assertEqual(coder_a_v1.status_code, 201, coder_a_v1.text)
        self.assertEqual(coder_b.status_code, 201, coder_b.text)
        coder_a_v2 = self.rater(CODER_A, "KD", "A2")
        self.assertEqual(coder_a_v2.status_code, 201, coder_a_v2.text)
        stale_ids = [coder_a_v1.json()["id"], coder_b.json()["id"]]
        denied = self.consensus("KD", "A1", stale_ids)
        self.assertEqual(denied.status_code, 409, denied.text)
        detail = denied.json()["detail"]
        self.assertEqual(detail["error_code"], "coding_consensus_inputs_stale")
        self.assertEqual(detail["message_key"], "coding.consensus_inputs_stale")
        self.assertEqual(detail["params"],
                         {"item_key": "KD", "field_key": str(self.dim_id)})
        self.assertEqual(detail["message"], STALE_ZH)
        # 回话里没有别人的编码内容（来源/取值不外泄）。
        self.assertNotIn("B1", denied.text)
        self.assertNotIn("page", denied.text)
        self.assertEqual(self.collab_count("coding_consensus_records", "KD"), 0,
                         "a stale save must not write anything")
        # 引用两人的最新版照旧写入（对照组）。
        fresh = self.consensus("KD", "A2",
                               [coder_a_v2.json()["id"], coder_b.json()["id"]])
        self.assertEqual(fresh.status_code, 201, fresh.text)
        self.assertEqual(self.collab_count("coding_consensus_records", "KD"), 1)
        # 词典里有这一句：键与后端发的中文句逐字一致。
        dictionary = (Path(__file__).resolve().parents[2]
                      / "custom_frontend" / "server_messages_locale.js").read_text(
                          encoding="utf-8")
        self.assertIn("'coding.consensus_inputs_stale'", dictionary)
        self.assertIn(STALE_ZH, dictionary)

    # ------------------------------------------------------------------
    # POST /coding/freezes
    # ------------------------------------------------------------------
    def test_c_freeze_replay_and_missing_id_keeps_old_behaviour(self):
        coder_a = self.rater(CODER_A, "KC", "A1")
        coder_b = self.rater(CODER_B, "KC", "B1")
        self.assertEqual(coder_a.status_code, 201, coder_a.text)
        self.assertEqual(coder_b.status_code, 201, coder_b.text)
        saved = self.consensus("KC", "A1",
                               [coder_a.json()["id"], coder_b.json()["id"]])
        self.assertEqual(saved.status_code, 201, saved.text)
        consensus_id = saved.json()["id"]
        request_id = str(uuid.uuid4())
        first = self.freeze("第一版", [consensus_id], request_id=request_id)
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual(self.collab_count("coding_freezes"), 1)
        replay = self.freeze("第一版", [consensus_id], request_id=request_id)
        self.assertEqual(replay.status_code, 201, replay.text)
        self.assertEqual(replay.json(), first.json())
        self.assertEqual(replay.headers.get("X-Idempotent-Replay"), "true")
        self.assertEqual(self.collab_count("coding_freezes"), 1,
                         "same request id must not add a version")
        plain_one = self.freeze("第二版", [consensus_id])
        plain_two = self.freeze("第三版", [consensus_id])
        self.assertEqual(plain_one.status_code, 201, plain_one.text)
        self.assertEqual(plain_two.status_code, 201, plain_two.text)
        self.assertEqual(self.collab_count("coding_freezes"), 3,
                         "without a request id every freeze is a new version")

    def test_c2_freeze_non_uuid_request_id_is_400(self):
        coder_a = self.rater(CODER_A, "KU3", "C1")
        self.assertEqual(coder_a.status_code, 201, coder_a.text)
        saved = self.consensus("KU3", "C1", [coder_a.json()["id"]])
        self.assertEqual(saved.status_code, 201, saved.text)
        denied = self.freeze("编号不是 UUID", [saved.json()["id"]],
                             request_id=NOT_A_UUID)
        self.assertEqual(denied.status_code, 400, denied.text)
        self.assertIn("X-Request-ID must be a UUID.", denied.text)
        self.assertEqual(self.collab_count("coding_freezes"), 0)


if __name__ == "__main__":
    unittest.main()
