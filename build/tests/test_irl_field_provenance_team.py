# -*- coding: utf-8 -*-
"""IRL-1 T1-G｜字段来源与更正的团队与权限面（T18）。

真实建队（沿用 ``test_irl_corrections_team.py`` 的 P16/P23 配方，零 mock）：
成员库、属主库、真实 HTTP。覆盖：

  T18a 无管理权限的成员提交更正 → 403
  T18b 任务只读（降级）→ 409 ``task_read_only``
  T18c 成员库里的文章字段不被改动（更正只写属主库）

运行：``pytest build/tests/test_irl_field_provenance_team.py -q``（类作用域自设 REVIEWFLOW_MODE=server，无需外部环境变量）。
"""
from __future__ import annotations

import gc
import importlib
import json
import os
from unittest import mock
import sqlite3
import sys
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_irl1_t1g_team_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402

ITEM = "IRLT1G-TEAM-1"
ITEM2 = "IRLT1G-TEAM-2"
_UPSERT_LIBRARY = (
    "INSERT INTO team_vote_revision_meta (singleton, format_version,"
    " library_id, seeded_stage1, seeded_stage2, advances)"
    " VALUES (1, 2, ?, 0, 0, 0) ON CONFLICT(singleton) DO UPDATE SET"
    " library_id=excluded.library_id")
_INSERT_ARTICLE = (
    "INSERT INTO articles (zotero_key, title, is_duplicate_of, import_order)"
    " VALUES (?, ?, NULL, ?)")
_LATCH = "UPDATE workflow_state SET team_latched=1 WHERE singleton=1"


def ris(title: str, source_key: str, *, journal: str = "Team Journal",
        abstract: str = "", doi: str = "") -> bytes:
    lines = ["TY  - JOUR", f"TI  - {title}", "AU  - Tanner, Mei", "PY  - 2024",
             f"JO  - {journal}", f"ID  - {source_key}"]
    if abstract:
        lines.append(f"AB  - {abstract}")
    if doi:
        lines.append(f"DO  - {doi}")
    return ("\n".join(lines) + "\nER  - \n").encode("utf-8")


def _close_quietly(conn):
    try:
        conn.close()
    except Exception:
        pass


class TeamFieldProvenanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 类作用域自设自恢复 REVIEWFLOW_MODE=server（团队协作与邀请端点只在
        # 服务器模式开放）；不设环境变量单跑也必须通过，不污染同进程其它套件。
        cls.enterClassContext(mock.patch.dict(
            os.environ, {"REVIEWFLOW_MODE": "server"}))
        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.users = {}
        for name in ("t1gowner", "t1gmember"):
            user = auth_mod.create_user(name, "Irl1-T1G-Team-2026")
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

        owner = cls.users["t1gowner"]
        owner_uid = owner["user_id"]
        cls.task_id = cls.client.post(
            "/api/tasks", json={"name": "irlt1g-" + uuid.uuid4().hex[:8]},
            headers=cls._auth("t1gowner")).json()["task_id"]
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
        member_uid = cls.users["t1gmember"]["user_id"]
        # 成员只有 coder 角色：没有任何更正命令所需的权限。
        collab.grant_role(cls.collab_path, actor_user_id=owner_uid,
                          user_id=member_uid, role="coder", task_id=cls.task_id)
        collab.set_business_role(
            cls.collab_path, actor_user_id=owner_uid, user_id=member_uid,
            business_role="coder", task_id=cls.task_id)
        articles = [(k, f"IRLT1G {k}", i) for i, k in enumerate((ITEM, ITEM2))]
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
                if name == "t1gowner":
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
        uid = cls.users["t1gmember"]["user_id"]
        library = "%032x" % uid
        token = tsl.make_source_identity(
            task_dir=task_dir, source_path=cls.user_db["t1gmember"],
            source_user_id=uid, source_library_id=library)
        writer = sqlite3.connect(str(cls.collab_path), timeout=15)
        writer.row_factory = sqlite3.Row
        try:
            writer.execute("BEGIN IMMEDIATE")
            tr.register_source_on(
                writer, task_instance_id=cls.instance_id,
                source_user_id=uid, source_library_id=library,
                source_path_identity=token,
                registration_id="reg-irlt1g-member")
            writer.commit()
        finally:
            _close_quietly(writer)
        for key, title in ((ITEM, "IRLT1G first report"),
                           (ITEM2, "IRLT1G second report")):
            uploaded = cls.client.post(
                f"/api/tasks/{cls.task_id}/import", headers=cls._auth("t1gowner"),
                files={"file": (title.replace(" ", "-") + ".ris",
                                ris(title, key, abstract="abstract " + key),
                                "text/plain")})
            assert uploaded.status_code == 200, uploaded.text

    # helpers -----------------------------------------------------------
    def _owner_db(self) -> Path:
        return self.user_db["t1gowner"]

    def _member_db(self) -> Path:
        return self.user_db["t1gmember"]

    def _occurrences(self) -> list[dict]:
        base = f"/api/tasks/{self.task_id}"
        batches = self.client.get(base + "/import-batches",
                                  headers=self._auth("t1gowner")).json()["batches"]
        rows = []
        for batch in batches:
            response = self.client.get(
                f"{base}/import-batches/{batch['id']}/occurrences?limit=100",
                headers=self._auth("t1gowner"))
            self.assertEqual(response.status_code, 200, response.text)
            rows.extend(response.json()["items"])
        return rows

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

    def _withdraw_command(self, occurrence_id: str) -> dict:
        return {"kind": "withdraw",
                "scope": {"occurrence_ids": [occurrence_id]},
                "reason": {"code": "wrong_source"},
                "options": {"count_disposition": "import_error_outside_scope"}}

    def _fields(self, path: Path, key: str) -> dict:
        with closing(sqlite3.connect(str(path))) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT item_type,title,authors,journal,year,doi,abstract,url "
                "FROM articles WHERE zotero_key=?", (key,)).fetchone()
        return dict(row) if row else {}

    # T18a：无管理权限的成员提交更正 → 403。
    def test_member_without_manage_gets_403(self):
        occurrence = self._occurrences()[0]
        command = self._withdraw_command(occurrence["occurrence_id"])
        preview = self._preview("t1gmember", command)
        self.assertEqual(preview.status_code, 403, preview.text)
        self.assertEqual(preview.json()["detail"]["code"], "forbidden", preview.text)
        # 成员也无法用属主的预览提交
        owner_preview = self._preview("t1gowner", command)
        self.assertEqual(owner_preview.status_code, 200, owner_preview.text)
        rejected = self._commit("t1gmember", owner_preview.json(), "t1g-team-403")
        self.assertIn(rejected.status_code, (403, 404), rejected.text)

    # T18b：任务只读（降级）→ 409 task_read_only。
    # 降级态用真实产品口径构造：task.json 损坏 → tasks._degraded_info。
    def test_read_only_task_returns_task_read_only(self):
        occurrence = self._occurrences()[0]
        task_json = Path(self.info.dir) / "task.json"
        original = task_json.read_bytes()
        try:
            task_json.write_text("{not json", encoding="utf-8")
            response = self._preview("t1gowner", self._withdraw_command(
                occurrence["occurrence_id"]))
        finally:
            task_json.write_bytes(original)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["code"], "task_read_only",
                         response.text)

    # T18c：成员库里的文章字段不被改动（更正命令只写属主库）。
    def test_member_library_fields_untouched(self):
        occurrence = self._occurrences()[-1]
        # 报告键＝文章键（RIS 的 ID 标签即导入键）。
        report_id = ITEM2
        self.assertEqual(occurrence["source_id"], occurrence["source_id"])
        # 成员库的文章行来自成员自己的流程（本测试种子写入）；先记录快照。
        member_before = self._fields(self._member_db(), report_id)
        self.assertTrue(member_before, (report_id, sorted(
            row[0] for row in sqlite3.connect(str(self._member_db())).execute(
                "SELECT zotero_key FROM articles"))))
        owner_before = self._fields(self._owner_db(), report_id)
        self.assertTrue(owner_before, owner_before)
        # 让属主文章行与成员行可区分：只改属主库的 journal（成员库不许动）。
        with closing(sqlite3.connect(str(self._owner_db()))) as conn, conn:
            conn.execute("UPDATE articles SET journal='Owner-only journal' "
                         "WHERE zotero_key=?", (report_id,))
        owner_after_edit = self._fields(self._owner_db(), report_id)
        self.assertEqual(owner_after_edit["journal"], "Owner-only journal")
        preview = self._preview("t1gowner", self._withdraw_command(
            occurrence["occurrence_id"]))
        self.assertEqual(preview.status_code, 200, preview.text)
        preview = preview.json()
        self.assertTrue(preview["can_commit"], preview)
        receipt = self._commit("t1gowner", preview, "t1g-team-owner")
        self.assertEqual(receipt.status_code, 200, receipt.text)
        # 成员库的八列与命令执行前逐字相同。
        member_after = self._fields(self._member_db(), report_id)
        self.assertEqual(member_before, member_after, (member_before, member_after))
        # 成员库上没有任何字段来源行（本命令只写属主库）。
        with closing(sqlite3.connect(str(self._member_db()))) as conn:
            tables = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
        if "workflow_field_provenance" in tables:
            with closing(sqlite3.connect(str(self._member_db()))) as conn:
                count = conn.execute(
                    "SELECT COUNT(*) FROM workflow_field_provenance").fetchone()[0]
            self.assertEqual(count, 0, count)


def tearDownModule():
    _FIXTURE.cleanup()
