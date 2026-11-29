# -*- coding: utf-8 -*-
"""IRL-1 B3b-2｜S02：团队报告状态命令的权限门。

验收 S02 的「两名筛选员对同一报告给出不同全文决定 → 仲裁后团队终局正确；
普通研究组成员看不到他人未公开决定与私有笔记」由既有的
``test_216_team_arbitration_session.py`` / ``test_216_team_read_routes.py``
（未改动、回归仍绿）承载；本文件补 B3b-2 新增的两个报告状态命令在团队任务上的
**权限门**：

  * 无裁决权限的成员 → 403（结构化 ``team.role.denied``）；
  * 有裁决权但独立阶段未全暂停 → 409 ``stage_locked``；
  * 全暂停 → 200 可提交。

单人/只读/归档路径见 ``test_irl_report_state.py``。
运行：``pytest build/tests/test_irl_team_decisions.py -q``。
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

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_irl1_b3b2_team_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402
from coscreen import db as db_mod  # noqa: E402
from coscreen import review_imports as store_mod  # noqa: E402
from coscreen import review_workflow as workflow  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402


def tearDownModule():
    _FIXTURE.cleanup()


class TeamDecisionPermissionsTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.users = {}
        for name in ("s02owner", "s02member"):
            user = auth_mod.create_user(name + "-" + uuid.uuid4().hex[:5],
                                        "S02-Team-2026-xyz")
            cls.users[name] = {
                "user_id": user["id"], "username": user["username"],
                "token": auth_mod.create_access_token(user["id"], user["username"])}
        cls._build_team()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()

    @classmethod
    def _auth(cls, name):
        return {"Authorization": "Bearer " + cls.users[name]["token"]}

    @classmethod
    def _build_team(cls):
        collab = importlib.import_module("coscreen.task_collaboration")
        cdb = importlib.import_module("coscreen.db")
        tasks = importlib.import_module("coscreen.tasks")
        owner = cls.users["s02owner"]
        cls.task_id = cls.client.post(
            "/api/tasks", json={"name": "s02-team-" + uuid.uuid4().hex[:6]},
            headers=cls._auth("s02owner")).json()["task_id"]
        cls.info = tasks.find_task(cls.task_id, main_mod.DATA_DIR)
        task_dir = cls.info.dir
        cls.collab_path = collab.shared_store_path(task_dir)
        if not cls.collab_path.is_file():
            collab.initialize_task_store(
                task_dir, task_id=cls.task_id, owner_user_id=owner["user_id"],
                owner_username=owner["username"])
        collab.set_business_role(cls.collab_path, actor_user_id=owner["user_id"],
                                 user_id=owner["user_id"], business_role="reconciler",
                                 task_id=cls.task_id)
        slug = tasks.slugify_screener
        cls.user_db = {name: task_dir / f"{slug(u['username'])}.db"
                       for name, u in cls.users.items()}
        member_uid = cls.users["s02member"]["user_id"]
        collab.grant_role(cls.collab_path, actor_user_id=owner["user_id"],
                          user_id=member_uid, role="coder", task_id=cls.task_id)
        collab.set_business_role(cls.collab_path, actor_user_id=owner["user_id"],
                                 user_id=member_uid, business_role="coder",
                                 task_id=cls.task_id)
        for name, path in cls.user_db.items():
            cdb.init_db(path)
            workflow.migrate(path)
            store_mod.migrate(path)
            with closing(sqlite3.connect(str(path))) as conn, conn:
                conn.execute(
                    "INSERT INTO articles(zotero_key,title,is_duplicate_of,import_order)"
                    " VALUES('R1','Report 1',NULL,0),('R2','Report 2',NULL,1)")
                if name == "s02owner":
                    conn.execute("UPDATE workflow_state SET team_latched=1 "
                                 "WHERE singleton=1")

    def _set_stages_paused(self, paused: bool):
        mode = "paused" if paused else "all"
        stages = {stage: {"mode": mode, "source_ids": []}
                  for stage in ("screen", "fulltext", "coding")}
        with closing(sqlite3.connect(str(self.user_db["s02owner"]))) as conn, conn:
            conn.execute("UPDATE workflow_state SET stages_json=? WHERE singleton=1",
                         (json.dumps(stages),))

    def _command(self, kind="set_retrieval"):
        if kind == "set_retrieval":
            return {"kind": kind, "scope": {"report_id": "R1"},
                    "options": {"status": "retrieved"}}
        return {"kind": kind, "scope": {"report_id": "R1"},
                "options": {"status": "awaiting_classification"}}

    def _preview(self, name, command):
        return self.client.post(
            f"/api/tasks/{self.task_id}/review-corrections/preview",
            headers=self._auth(name), json=command)

    def test_member_without_adjudication_is_forbidden(self):
        self._set_stages_paused(True)
        for kind in ("set_retrieval", "set_report_disposition"):
            response = self._preview("s02member", self._command(kind))
            self.assertEqual(response.status_code, 403, response.text)
            self.assertEqual(response.json()["detail"]["error_code"],
                             "team.role.denied", response.text)
            self.assertEqual(response.json()["detail"]["params"]["required_role"],
                             "reconciler")

    def test_owner_stage_not_paused_is_stage_locked(self):
        self._set_stages_paused(False)
        for kind in ("set_retrieval", "set_report_disposition"):
            response = self._preview("s02owner", self._command(kind))
            self.assertEqual(response.status_code, 409, response.text)
            self.assertEqual(response.json()["detail"]["code"], "stage_locked")

    def test_owner_with_all_paused_can_preview(self):
        self._set_stages_paused(True)
        for kind in ("set_retrieval", "set_report_disposition"):
            response = self._preview("s02owner", self._command(kind))
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(response.json()["can_commit"], response.text)


if __name__ == "__main__":
    unittest.main()
