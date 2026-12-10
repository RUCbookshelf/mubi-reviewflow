# -*- coding: utf-8 -*-
"""IRL-1 B2｜团队任务的更正命令（C04/C06 团队面）。

真实建队（移植 test_216_team_read_routes 的 P16/P23 配方，零 mock）：真实
成员库、真实 source 登记、真实 HTTP。覆盖：

  C04/C06 test_member_write_after_preview_blocks_commit  成员写入使旧预览失效
  C06     test_member_retry_same_key_one_receipt          断线重试同键同一回执
  C07     test_owner_only_purge                           永久清理只有属主可做
  跨账号  test_member_cannot_commit_owner_preview         两个不同账号交叉验证

运行：``pytest build/tests/test_irl_corrections_team.py -q``。
"""
from __future__ import annotations

import gc
import importlib
import json
import os
import sqlite3
import sys
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_irl1_b2_team_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402

ITEM = "IRLB2-TEAM-1"
ITEM2 = "IRLB2-TEAM-2"
_UPSERT_LIBRARY = (
    "INSERT INTO team_vote_revision_meta (singleton, format_version,"
    " library_id, seeded_stage1, seeded_stage2, advances)"
    " VALUES (1, 2, ?, 0, 0, 0) ON CONFLICT(singleton) DO UPDATE SET"
    " library_id=excluded.library_id")
_INSERT_ARTICLE = (
    "INSERT INTO articles (zotero_key, title, is_duplicate_of, import_order)"
    " VALUES (?, ?, NULL, ?)")
_LATCH = "UPDATE workflow_state SET team_latched=1 WHERE singleton=1"


def _close_quietly(conn):
    try:
        conn.close()
    except Exception:
        pass


def ris(title: str, source_key: str) -> bytes:
    lines = ["TY  - JOUR", f"TI  - {title}", "AU  - Tanner, Mei", "PY  - 2024",
             "JO  - Team Journal", f"ID  - {source_key}"]
    return ("\n".join(lines) + "\nER  - \n").encode("utf-8")


class TeamCorrectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.users = {}
        for name in ("irlb2owner", "irlb2member"):
            user = auth_mod.create_user(name, "Irl1-B2-Team-2026")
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

        owner = cls.users["irlb2owner"]
        owner_uid = owner["user_id"]
        cls.task_id = cls.client.post(
            "/api/tasks", json={"name": "irlb2-" + uuid.uuid4().hex[:8]},
            headers=cls._auth("irlb2owner")).json()["task_id"]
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
        member_uid = cls.users["irlb2member"]["user_id"]
        collab.grant_role(cls.collab_path, actor_user_id=owner_uid,
                          user_id=member_uid, role="coder", task_id=cls.task_id)
        collab.set_business_role(
            cls.collab_path, actor_user_id=owner_uid, user_id=member_uid,
            business_role="coder", task_id=cls.task_id)
        articles = [(k, f"IRLB2 {k}", i) for i, k in enumerate((ITEM, ITEM2))]
        for name, path in cls.user_db.items():
            cdb.init_db(path)
            wf.migrate(path)
            tf.prepare_team_terminal_facts(path)
            receipts.prepare_team_flow_receipts(path)
            conn = sqlite3.connect(str(path), timeout=15)
            try:
                conn.execute("PRAGMA foreign_keys=ON")
                if name != "irlb2owner":
                    # 负责人的库在新建任务时已经按真实身份登记成完成记录的来源，
                    # 身份不能再改写；成员的库照旧用固定身份（下面按它登记）。
                    conn.execute(_UPSERT_LIBRARY, ("%032x" % cls.users[name]["user_id"],))
                conn.executemany(_INSERT_ARTICLE, articles)
                if name == "irlb2owner":
                    conn.execute(_LATCH)
                conn.commit()
            finally:
                conn.close()
            coding_evidence.ensure_fields(path)
        tr.prepare_team_terminal_registry(cls.collab_path)
        with closing(sqlite3.connect(str(cls.collab_path))) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT task_instance_id FROM main.team_task_protocol "
                               "LIMIT 1").fetchone()
        assert row is not None, "create_task must register the team protocol row"
        cls.instance_id = row["task_instance_id"]
        tf.prepare_team_terminal_facts(cls.collab_path)
        for name in ("irlb2member",):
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
                    registration_id="reg-irlb2-" + name)
                writer.commit()
            finally:
                _close_quietly(writer)
        # 属主侧先导入两篇（导入只写属主目录），并把成员库文章同步到属主目录
        # 之外不影响命令面；成员写入走 /decisions。
        for key, title in ((ITEM, "IRLB2 first report"), (ITEM2, "IRLB2 second report")):
            uploaded = cls.client.post(
                f"/api/tasks/{cls.task_id}/import", headers=cls._auth("irlb2owner"),
                files={"file": (title.replace(" ", "-") + ".ris", ris(title, key),
                                "text/plain")})
            assert uploaded.status_code == 200, uploaded.text

    # helpers -----------------------------------------------------------
    def _files(self) -> list[dict]:
        base = f"/api/tasks/{self.task_id}"
        batches = self.client.get(base + "/import-batches",
                                  headers=self._auth("irlb2owner")).json()["batches"]
        out = []
        for batch in batches:
            body = self.client.get(f"{base}/import-batches/{batch['id']}",
                                   headers=self._auth("irlb2owner")).json()
            out.extend({'batch_id': batch['id'], **item} for item in body["files"])
        return out

    def _preview(self, name: str, command: dict):
        return self.client.post(
            f"/api/tasks/{self.task_id}/review-corrections/preview",
            headers=self._auth(name), json=command)

    def _commit(self, name: str, preview: dict, key: str):
        return self.client.post(
            f"/api/tasks/{self.task_id}/review-corrections/commit",
            headers={**self._auth(name), "Idempotency-Key": key},
            json={"preview_id": preview["preview_id"],
                  "context_version": preview["context_version"]})

    def _queue_total(self) -> int:
        response = self.client.get(
            f"/api/tasks/{self.task_id}/work-queue/screen",
            headers=self._auth("irlb2owner"))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["total"]

    def _owner_occurrences(self) -> list[dict]:
        rows = []
        for item in self._files():
            response = self.client.get(
                f"/api/tasks/{self.task_id}/import-batches/{item['batch_id']}/occurrences"
                "?limit=100", headers=self._auth("irlb2owner"))
            self.assertEqual(response.status_code, 200, response.text)
            rows.extend(response.json()["items"])
        return rows

    # C04/C06：成员在预览后写入 → 旧预览提交被拒（stale_preview）。
    def test_member_write_after_preview_blocks_commit(self):
        occurrence = self._owner_occurrences()[0]
        preview = self._preview("irlb2owner", {
            "kind": "withdraw",
            "scope": {"occurrence_ids": [occurrence["occurrence_id"]]},
            "options": {"count_disposition": "import_error_outside_scope"}})
        self.assertEqual(preview.status_code, 200, preview.text)
        preview = preview.json()
        self.assertTrue(preview["can_commit"], preview)
        # 成员写入（真实 HTTP 保存决定）→ owner 库版本/成员库修订抬高
        saved = self.client.post(
            f"/api/tasks/{self.task_id}/decisions",
            json={"zotero_key": ITEM2, "decision": "include", "reason": "",
                  "notes": "", "tags": None},
            headers=self._auth("irlb2member"))
        self.assertEqual(saved.status_code, 200, saved.text)
        rejected = self._commit("irlb2owner", preview, "team-key-1")
        self.assertEqual(rejected.status_code, 409, rejected.text)
        self.assertEqual(rejected.json()["detail"]["code"], "stale_preview")
        # 重新预览后同一命令可提交（成员写入已被看见）
        again = self._preview("irlb2owner", {
            "kind": "withdraw",
            "scope": {"occurrence_ids": [occurrence["occurrence_id"]]},
            "options": {"count_disposition": "import_error_outside_scope"}}).json()
        self.assertTrue(again["can_commit"], again)
        receipt = self._commit("irlb2owner", again, "team-key-2")
        self.assertEqual(receipt.status_code, 200, receipt.text)

    # C06：同幂等键重放返回同一回执（断线重试）。
    def test_member_retry_same_key_one_receipt(self):
        occurrence = self._owner_occurrences()[-1]
        preview = self._preview("irlb2owner", {
            "kind": "withdraw",
            "scope": {"occurrence_ids": [occurrence["occurrence_id"]]},
            "options": {"count_disposition": "import_error_outside_scope"}}).json()
        first = self._commit("irlb2owner", preview, "team-key-replay")
        self.assertEqual(first.status_code, 200, first.text)
        second = self._commit("irlb2owner", preview, "team-key-replay")
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(first.json()["operation_id"], second.json()["operation_id"])
        operations = self.client.get(
            f"/api/tasks/{self.task_id}/review-corrections/operations",
            headers=self._auth("irlb2owner")).json()
        matching = [item for item in operations["items"]
                    if item["operation_id"] == first.json()["operation_id"]]
        self.assertEqual(len(matching), 1, operations)

    # 跨账号：成员不能提交属主的预览，也不能做永久清理。
    def test_member_cannot_commit_owner_preview(self):
        occurrence = self._owner_occurrences()[0]
        preview = self._preview("irlb2owner", {
            "kind": "withdraw",
            "scope": {"occurrence_ids": [occurrence["occurrence_id"]]},
            "options": {"count_disposition": "import_error_outside_scope"}}).json()
        rejected = self._commit("irlb2member", preview, "team-key-cross")
        # 成员身份无法预览/提交（作者范围只允许属主导入管理）：404 不泄露实体
        self.assertIn(rejected.status_code, (403, 404), rejected.text)
        # 属主仍可提交同一预览
        accepted = self._commit("irlb2owner", preview, "team-key-cross")
        self.assertEqual(accepted.status_code, 200, accepted.text)

    # C07：永久清理只有属主可做（成员即便有导入管理角色也被拒）。
    def test_owner_only_purge(self):
        file_item = self._files()[0]
        denied = self._preview("irlb2member", {
            "kind": "purge_original", "scope": {"file_ids": [file_item["file_id"]]},
            "options": {"acknowledged": True}})
        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertEqual(denied.json()["detail"]["code"], "forbidden")


def tearDownModule():
    _FIXTURE.cleanup()
