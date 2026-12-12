# -*- coding: utf-8 -*-
"""带着编码冻结导出任务包再导入，冻结与编码记录都还在（真实接口）。

一条完整的来回：建团队、开编码链，两位编码员各写两格编码员记录，核对员
写两条核对结果，冻结一版；然后把任务导出成任务包，导入成一个新任务。
钉住四件事：

1. 新任务里冻结列表（``GET …/coding/freezes``，回话
   ``{"freezes": […], "total": …}``）有那一版，四个数（``id``、``name``、
   ``version``、``content_sha256``）和原来相同；
2. 冻结详情（``GET …/coding/freezes/{编号}``）读得出来，快照里的记录条数
   和原来相同且逐条一致；
3. 共享库里的编码员记录和核对结果条数和原来相同（直接数共享库的表）；
4. 在新任务里用导进来的核对结果再冻结一版 → 成功，同名即第 2 版——
   导进来的数据接着能用（方案的判断：「不加新表，所以导出导入不用改」）。

数据全部用产品的真实接口造（投票开链、编码页保存、编码员记录、核对结果、
冻结）；导出与导入走真实的任务包接口，导入照团队包的既有做法由同一账号
完成。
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
fixture = tempfile.TemporaryDirectory(prefix="rf_freeze_package_roundtrip_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import coding as coding_mod  # noqa: E402
from coscreen import db as db_mod  # noqa: E402
from coscreen import task_collaboration as collab_mod  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import DATA_DIR, app  # noqa: E402

OWNER, CODER_A, CODER_B = "pkdowner", "pkdcoda", "pkdcodb"
PASSWORD = "Frozen-Package-2026"

#: K1 供编码页保存开链；PB、PC 各承载两位编码员的一格与一条核对结果。
KEYS = ("K1", "PB", "PC")
CONSENSUS_KEYS = ("PB", "PC")
FREEZE_NAME = "定稿第一版"
FREEZE_FIELDS = ("id", "name", "version", "content_sha256")


class CodingFreezePackageRoundtripTests(unittest.TestCase):
    """真实建队 + 真实导出导入，零 mock。"""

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
        cls._build_team_and_freeze()
        cls._export_package()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        fixture.cleanup()

    @classmethod
    def _auth(cls, name: str) -> dict:
        return {"Authorization": "Bearer " + cls.users[name]["token"]}

    # ------------------------------------------------------------------
    @classmethod
    def _build_team_and_freeze(cls):
        from coscreen import review_workflow as wf
        from coscreen import team_flow_receipts as receipts
        from coscreen import team_terminal_facts as tf
        from coscreen import team_terminal_registry as tr
        from custom_backend import team_source_lifecycle as tsl

        owner = cls.users[OWNER]
        owner_uid = owner["user_id"]
        response = cls.client.post("/api/tasks", json={"name": "freeze-roundtrip"},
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
                    [(key, f"Study {key}", index)
                     for index, key in enumerate(KEYS)])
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
                    registration_id=f"reg-freeze-pack-{name}")
                writer.commit()
            finally:
                writer.close()
        cls._open_coding_chain()
        cls._write_review_and_freeze()

    @classmethod
    def _open_coding_chain(cls):
        """两位编码员把每个键的两阶段都投完（include），再各存编码页的 K1。"""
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
            dim = coding_mod.add_dimension(cls.user_db[name], "核对维度", "text", [])
            if name == OWNER:
                cls.dim_id = dim
        for name in (CODER_A, CODER_B):
            saved = cls.client.post(
                f"/api/tasks/{cls.task_id}/coding/values-batch",
                json={"zotero_key": "K1", "values": {str(cls.dim_id): "yes"},
                      "notes": None, "evidence": None, "draft": False},
                headers=cls._auth(name))
            assert saved.status_code == 200, (name, saved.text)

    @classmethod
    def _write_review_and_freeze(cls):
        """两位编码员各写两格，核对员各写一条核对结果，冻结一版两格。"""
        consensus_ids = []
        for key in CONSENSUS_KEYS:
            record_ids = []
            for name in (CODER_A, CODER_B):
                saved = cls.client.post(
                    f"/api/tasks/{cls.task_id}/coding/records",
                    json={"item_key": key, "field_key": str(cls.dim_id),
                          "value": name, "source": {"page": "test"},
                          "rationale": ""},
                    headers=cls._auth(name))
                assert saved.status_code == 201, saved.text
                record_ids.append(saved.json()["id"])
            consensus = cls.client.post(
                f"/api/tasks/{cls.task_id}/coding/consensus",
                json={"item_key": key, "field_key": str(cls.dim_id),
                      "value": CODER_A, "source": {"page": "test"},
                      "rationale": "agreed", "rater_record_ids": record_ids},
                headers=cls._auth(OWNER))
            assert consensus.status_code == 201, consensus.text
            consensus_ids.append(consensus.json()["id"])
        frozen = cls.client.post(
            f"/api/tasks/{cls.task_id}/coding/freezes",
            json={"name": FREEZE_NAME, "consensus_ids": consensus_ids},
            headers=cls._auth(OWNER))
        assert frozen.status_code == 201, frozen.text
        cls.freeze = {key: frozen.json()[key] for key in FREEZE_FIELDS}
        detail = cls.client.get(
            f"/api/tasks/{cls.task_id}/coding/freezes/{cls.freeze['id']}",
            headers=cls._auth(OWNER))
        assert detail.status_code == 200, detail.text
        cls.source_detail = detail.json()
        assert len(cls.source_detail["records"]) == len(CONSENSUS_KEYS)
        cls.source_counts = {table: cls.collab_count(cls.task_id, table)
                             for table in ("coding_rater_records",
                                           "coding_consensus_records")}

    # ------------------------------------------------------------------
    @classmethod
    def _export_package(cls):
        exported = cls.client.post(
            f"/api/tasks/{cls.task_id}/package/export",
            json={"include_pdfs": False}, headers=cls._auth(OWNER))
        assert exported.status_code == 200, exported.text
        cls.package = exported.content

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    @classmethod
    def collab_path_of(cls, task_id: str):
        info = tasks_mod.find_task(task_id, DATA_DIR)
        return collab_mod.shared_store_path(info.dir)

    @classmethod
    def collab_count(cls, task_id: str, table: str) -> int:
        with closing(sqlite3.connect(str(cls.collab_path_of(task_id)))) as conn:
            return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

    # ------------------------------------------------------------------
    def test_roundtrip_preserves_freeze_records_and_consensus(self):
        imported = self.client.post(
            "/api/tasks/import-package",
            files={"package": ("package.zip", self.package, "application/zip")},
            headers=self._auth(OWNER))
        self.assertEqual(200, imported.status_code, imported.text)
        new_id = imported.json()["task_id"]
        self.assertNotEqual(self.task_id, new_id)

        # 冻结列表：那一版还在，四个数与原来相同。
        listed = self.client.get(f"/api/tasks/{new_id}/coding/freezes",
                                 headers=self._auth(OWNER))
        self.assertEqual(200, listed.status_code, listed.text)
        body = listed.json()
        self.assertEqual(1, body["total"], body)
        row = body["freezes"][0]
        for key in FREEZE_FIELDS:
            self.assertEqual(self.freeze[key], row[key], key)

        # 冻结详情：读得出来，快照记录条数与内容与原来相同。
        detail = self.client.get(
            f"/api/tasks/{new_id}/coding/freezes/{self.freeze['id']}",
            headers=self._auth(OWNER))
        self.assertEqual(200, detail.status_code, detail.text)
        restored = detail.json()
        self.assertEqual(self.source_detail["records"], restored["records"])
        for key in FREEZE_FIELDS:
            self.assertEqual(self.freeze[key], restored[key], key)

        # 编码员记录、核对结果条数与原来相同（直接数共享库的表）。
        for table, count in self.source_counts.items():
            self.assertEqual(count, self.collab_count(new_id, table),
                             f"{table} must survive the roundtrip")

        # 导进来的数据接着能用：同一核对结果在新任务里再冻结一版，同名即第 2 版。
        again = self.client.post(
            f"/api/tasks/{new_id}/coding/freezes",
            json={"name": FREEZE_NAME,
                  "consensus_ids": [record["id"]
                                    for record in restored["records"]]},
            headers=self._auth(OWNER))
        self.assertEqual(201, again.status_code, again.text)
        self.assertEqual(2, again.json()["version"], again.text)
        relisted = self.client.get(f"/api/tasks/{new_id}/coding/freezes",
                                   headers=self._auth(OWNER))
        self.assertEqual(200, relisted.status_code, relisted.text)
        self.assertEqual(2, relisted.json()["total"], relisted.text)


if __name__ == "__main__":
    unittest.main()
