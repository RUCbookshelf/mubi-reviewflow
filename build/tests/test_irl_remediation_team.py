# -*- coding: utf-8 -*-
"""IRL-1 T1-D｜团队面整改回归（F-D 团队故障注入、F-E 多成员归档过滤）。

真实建队（移植 test_irl_corrections_team 的真实配方：真实成员库/真实协作库/
真实 HTTP，零 mock），server 模式（成员分支经属主库归档键过滤）。

  F-D  归档键读取失败 → 成员 /articles 与队列 503 storage_unavailable
  F-E  属主撤回最后来源并归档 → 每个成员的 /articles 不再出现、restore 后恢复

运行：``pytest build/tests/test_irl_remediation_team.py -q``。
"""
from __future__ import annotations

import gc
import importlib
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

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_irl1_t1d_team_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name
os.environ["REVIEWFLOW_MODE"] = "server"

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402
from coscreen import review_corrections as corrections  # noqa: E402

ITEM = "IRL1T1D-TEAM-1"
ITEM2 = "IRL1T1D-TEAM-2"
_UPSERT_LIBRARY = (
    "INSERT INTO team_vote_revision_meta (singleton, format_version,"
    " library_id, seeded_stage1, seeded_stage2, advances)"
    " VALUES (1, 2, ?, 0, 0, 0) ON CONFLICT(singleton) DO UPDATE SET"
    " library_id=excluded.library_id")
_INSERT_ARTICLE = (
    "INSERT INTO articles (zotero_key, title, is_duplicate_of, import_order)"
    " VALUES (?, ?, NULL, ?)")
_LATCH = "UPDATE workflow_state SET team_latched=1 WHERE singleton=1"


def _close(conn):
    try:
        conn.close()
    except Exception:
        pass


def ris(title: str, source_key: str) -> bytes:
    lines = ["TY  - JOUR", f"TI  - {title}", "AU  - Tanner, Mei", "PY  - 2024",
             "JO  - Team Journal", f"ID  - {source_key}"]
    return ("\n".join(lines) + "\nER  - \n").encode("utf-8")


class TeamRemediationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.users = {}
        for name in ("t1downer", "t1dmember", "t1dcoder"):
            user = auth_mod.create_user(name, "Irl1-T1D-Team-2026")
            cls.users[name] = {
                "user_id": user["id"], "username": user["username"],
                "token": auth_mod.create_access_token(user["id"], user["username"])}
        cls._team_task()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()

    @classmethod
    def _auth(cls, name):
        return {"Authorization": "Bearer " + cls.users[name]["token"]}

    @classmethod
    def _team_task(cls):
        collab = importlib.import_module("coscreen.task_collaboration")
        cdb = importlib.import_module("coscreen.db")
        wf = importlib.import_module("coscreen.review_workflow")
        tasks = importlib.import_module("coscreen.tasks")
        tf = importlib.import_module("coscreen.team_terminal_facts")
        tr = importlib.import_module("coscreen.team_terminal_registry")
        receipts = importlib.import_module("coscreen.team_flow_receipts")
        tsl = importlib.import_module("custom_backend.team_source_lifecycle")
        coding_evidence = importlib.import_module("coscreen.coding_evidence")

        owner = cls.users["t1downer"]
        owner_uid = owner["user_id"]
        cls.task_id = cls.client.post(
            "/api/tasks", json={"name": "t1d-team-" + uuid.uuid4().hex[:8]},
            headers=cls._auth("t1downer")).json()["task_id"]
        cls.info = tasks.find_task(cls.task_id, main_mod.DATA_DIR)
        task_dir = cls.info.dir
        cls.collab_path = collab.shared_store_path(task_dir)
        if not cls.collab_path.is_file():
            collab.initialize_task_store(
                task_dir, task_id=cls.task_id, owner_user_id=owner_uid,
                owner_username=owner["username"])
        collab.set_business_role(
            cls.collab_path, actor_user_id=owner_uid, user_id=owner_uid,
            business_role="reconciler", task_id=cls.task_id)
        slug = tasks.slugify_screener
        cls.user_db = {name: task_dir / f"{slug(u['username'])}.db"
                       for name, u in cls.users.items()}
        for name, role in (("t1dmember", "coder"), ("t1dcoder", "reconciler")):
            uid = cls.users[name]["user_id"]
            collab.grant_role(cls.collab_path, actor_user_id=owner_uid,
                              user_id=uid, role="coder", task_id=cls.task_id)
            collab.set_business_role(
                cls.collab_path, actor_user_id=owner_uid, user_id=uid,
                business_role=role, task_id=cls.task_id)
        articles = [(k, f"IRL1T1D {k}", i) for i, k in enumerate((ITEM, ITEM2))]
        for name, path in cls.user_db.items():
            cdb.init_db(path)
            wf.migrate(path)
            tf.prepare_team_terminal_facts(path)
            receipts.prepare_team_flow_receipts(path)
            conn = sqlite3.connect(str(path), timeout=15)
            try:
                conn.execute("PRAGMA foreign_keys=ON")
                conn.execute(_UPSERT_LIBRARY, ("%032x" % cls.users[name]["user_id"],))
                conn.executemany(_INSERT_ARTICLE, articles)
                if name == "t1downer":
                    conn.execute(_LATCH)
                conn.commit()
            finally:
                _close(conn)
            coding_evidence.ensure_fields(path)
        tr.prepare_team_terminal_registry(cls.collab_path)
        with closing(sqlite3.connect(str(cls.collab_path))) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT task_instance_id FROM main.team_task_protocol "
                               "LIMIT 1").fetchone()
        cls.instance_id = row["task_instance_id"]
        tf.prepare_team_terminal_facts(cls.collab_path)
        for name in ("t1dmember", "t1dcoder"):
            uid = cls.users[name]["user_id"]
            library = "%032x" % uid
            token = tsl.make_source_identity(
                task_dir=task_dir, source_path=cls.user_db[name],
                source_user_id=uid, source_library_id=library)
            writer = sqlite3.connect(str(cls.collab_path), timeout=15)
            writer.row_factory = sqlite3.Row
            try:
                writer.execute("BEGIN IMMEDIATE")
                tr.register_source_on(
                    writer, task_instance_id=cls.instance_id,
                    source_user_id=uid, source_library_id=library,
                    source_path_identity=token,
                    registration_id="reg-t1d-" + name)
                writer.commit()
            finally:
                _close(writer)
        # 属主导入两篇**新**报告（来源键与预置文章不同，避免身份冲突），
        # 供 F-E 的真实归档场景使用。
        for key, title in (("T1D-A", "IRL1T1D archivable report A"),
                           ("T1D-B", "IRL1T1D archivable report B")):
            uploaded = cls.client.post(
                f"/api/tasks/{cls.task_id}/import", headers=cls._auth("t1downer"),
                files={"file": (title.replace(" ", "-") + ".ris", ris(title, key),
                                "text/plain")})
            assert uploaded.status_code == 200, uploaded.text

    # helpers -----------------------------------------------------------
    def _member_keys(self, name: str) -> list[str]:
        response = self.client.get(f"/api/tasks/{self.task_id}/articles",
                                   headers=self._auth(name))
        self.assertEqual(response.status_code, 200, response.text)
        return [a["zotero_key"] for a in response.json()["articles"]]

    def _files(self) -> list[dict]:
        base = f"/api/tasks/{self.task_id}"
        batches = self.client.get(base + "/import-batches",
                                  headers=self._auth("t1downer")).json()["batches"]
        out = []
        for batch in batches:
            body = self.client.get(f"{base}/import-batches/{batch['id']}",
                                   headers=self._auth("t1downer")).json()
            out.extend({'batch_id': batch['id'], **item} for item in body["files"])
        return out

    def _withdraw_last_source(self, file_id: str):
        base = f"/api/tasks/{self.task_id}"
        preview = self.client.post(
            base + "/review-corrections/preview", headers=self._auth("t1downer"),
            json={"kind": "withdraw", "scope": {"file_ids": [file_id]},
                  "options": {"count_disposition": "import_error_outside_scope"}}).json()
        self.assertTrue(preview["can_commit"], preview)
        receipt = self.client.post(
            base + "/review-corrections/commit",
            headers={**self._auth("t1downer"), "Idempotency-Key": "t1d-" + uuid.uuid4().hex[:8]},
            json={"preview_id": preview["preview_id"],
                  "context_version": preview["context_version"]})
        self.assertEqual(receipt.status_code, 200, receipt.text)
        return receipt.json()["operation_id"]

    # F-E：属主归档后每个成员的 /articles 都不再出现；restore 后恢复。
    def test_members_do_not_see_archived_report(self):
        # 只挑真实导入的、已在文献表里的那份（预置文章是身份冲突测试数据）。
        owner_keys = [a["zotero_key"] for a in self.client.get(
            f"/api/tasks/{self.task_id}/articles",
            headers=self._auth("t1downer")).json()["articles"]]
        created = [k for k in owner_keys if k.startswith("T1D-")]
        self.assertTrue(created, owner_keys)
        target_file = next(f for f in self._files()
                           if f["disposition_counts"]["active"] == 1)
        # 该文件对应的报告键（逐 occurrence 的 report_id），而非假定文件名顺序。
        occurrence_url = (f"/api/tasks/{self.task_id}/import-batches/"
                          f"{target_file['batch_id']}/occurrences?limit=10")
        items = self.client.get(occurrence_url, headers=self._auth("t1downer")).json()["items"]
        target_key = next(i["report_id"] for i in items if i["report_id"])
        self.assertTrue(target_key.startswith("T1D-"), target_key)
        occupied = set(self._member_keys("t1dmember"))
        self.assertIn(target_key, occupied, "归档前成员应能看到该报告")
        operation_id = self._withdraw_last_source(target_file["file_id"])
        # 属主视图少一篇；成员视图同样不得再出现该报告
        owner_after = {a["zotero_key"] for a in self.client.get(
            f"/api/tasks/{self.task_id}/articles",
            headers=self._auth("t1downer")).json()["articles"]}
        self.assertNotIn(target_key, owner_after, owner_after)
        archived_key = target_key
        for name in ("t1dmember", "t1dcoder"):
            self.assertNotIn(archived_key, self._member_keys(name),
                             "%s 不得看到归档报告" % name)
        # restore 后成员可见性恢复
        base = f"/api/tasks/{self.task_id}"
        preview = self.client.post(
            base + "/review-corrections/preview", headers=self._auth("t1downer"),
            json={"kind": "restore", "scope": {"operation_id": operation_id},
                  "options": {}}).json()
        self.assertTrue(preview["can_commit"], preview)
        restored = self.client.post(
            base + "/review-corrections/commit",
            headers={**self._auth("t1downer"), "Idempotency-Key": "t1d-restore"},
            json={"preview_id": preview["preview_id"],
                  "context_version": preview["context_version"]})
        self.assertEqual(restored.status_code, 200, restored.text)
        for name in ("t1dmember", "t1dcoder"):
            self.assertIn(archived_key, self._member_keys(name), name)

    # F-D（团队）：归档键读取失败 → 成员 /articles 503，而不是放出归档报告。
    def test_member_archive_read_failure_returns_503(self):
        def boom(*_args, **_kwargs):
            raise corrections.ArchiveUnavailable("injected team failure")
        with mock.patch.object(corrections, "archived_report_keys_for", boom):
            response = self.client.get(f"/api/tasks/{self.task_id}/articles",
                                       headers=self._auth("t1dmember"))
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(response.json()["detail"]["error_code"], "storage_unavailable")


def tearDownModule():
    _FIXTURE.cleanup()
