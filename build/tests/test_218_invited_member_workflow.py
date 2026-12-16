"""Prepare a new member through an actual team invitation, before their first visit."""
from __future__ import annotations

import os
import runpy
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4


class InviteWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient
        from coscreen import runtime_switches, review_workflow
        from custom_backend import auth, main

        cls.switches = runtime_switches
        cls.workflow = review_workflow
        cls.client = TestClient(main.app)
        cls.client.__enter__()
        cls.addClassCleanup(cls.client.__exit__, None, None, None)
        cls.runtime = main.app.state.review_workflow
        cls.users = {}
        for name in ("wfhost", "wffirst", "wfreader"):
            user = auth.create_user(name, "Local-Invite-Check-45")
            cls.users[name] = {"user_id": user["id"], "username": user["username"]}
        owner = cls.users["wfhost"]
        cls.auth = {"Authorization": "Bearer " + auth.create_access_token(
            owner["user_id"], owner["username"])}

    def setUp(self):
        task = self.client.post("/api/tasks", json={"name": "invite-" + uuid4().hex[:8]},
                                headers=self.auth)
        self.assertEqual(task.status_code, 201, task.text)
        self.task_id = task.json()["task_id"]
        self.info = self.runtime.task_lookup(self.task_id)
        self.base = f"/api/tasks/{self.task_id}"
        self.db = self.info.dir / "wfreader.db"
        first = self.invite("wffirst", "coder")
        self.assertNotIn("membership_committed", first)
        self.assertFalse((self.info.dir / "wffirst.db").exists())

    def invite(self, name, role="reconciler"):
        reply = self.client.post(self.base + "/collaboration/invite",
                                 json={"username": name, "role": role}, headers=self.auth)
        self.assertEqual(reply.status_code, 201, reply.text)
        return reply.json()

    def test_invitation_completes_the_new_workflow_before_the_member_arrives(self):
        from coscreen import binary_reset, coding_evidence

        self.assertFalse(self.db.exists())
        reply = self.invite("wfreader")
        self.assertTrue(reply["membership_committed"])
        self.assertTrue(reply["account_created"])
        self.assertTrue(reply["library_prepared"])
        self.assertIsNone(reply["prepare_error"])
        expected = {self.workflow.SCHEMA_VERSION, binary_reset.RESET_VERSION,
                    coding_evidence.MIGRATION_VERSION}
        self.assertTrue(expected <= (self.workflow.migration_state(self.db) or set()))
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute(
                "SELECT stage1_reset, stage2_reset, backup_name FROM workflow_binary_reset"
            ).fetchall(), [(0, 0, None)])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM workflow_state").fetchone()[0], 1)
        self.assertEqual(list(self.db.parent.glob(self.db.name + ".*.bak")), [])

    def test_a_new_copy_does_not_need_a_backup_before_its_first_visit(self):
        from coscreen import binary_reset, coding_evidence

        self.invite("wfreader", "coder")
        with tempfile.TemporaryDirectory() as name:
            # A new file identity has no fresh-database exemption, as after a restart.
            path = Path(name) / "member.db"
            with closing(sqlite3.connect(self.db)) as source, closing(sqlite3.connect(path)) as target:
                source.backup(target)
            self.assertFalse(self.workflow.is_fresh_database(path))
            self.workflow.migrate(path)
            binary_reset.migrate(path, task_id=self.task_id, actor_id=self.users["wfreader"]["user_id"])
            coding_evidence.ensure_fields(path)
            self.assertEqual(list(path.parent.glob("*.bak")), [])

    def test_existing_libraries_are_left_to_the_normal_upgrade_path(self):
        from coscreen import db

        db.init_db(self.db)
        before = self.workflow.migration_state(self.db)
        self.assertFalse(before)
        reply = self.invite("wfreader")
        self.assertFalse(reply["account_created"])
        self.assertTrue(reply["library_prepared"])
        self.assertEqual(self.workflow.migration_state(self.db), before)

    def test_disabled_keeps_lazy_setup_and_the_same_read_answer(self):
        def read():
            reply = self.client.get(self.base + "/workflow-settings", headers=self.auth)
            self.assertEqual(reply.status_code, 200, reply.text)
            return reply.content

        with patch.object(self.switches, "INVITED_MEMBER_WORKFLOW", False, create=True):
            reply = self.invite("wfreader")
            self.assertTrue(reply["library_prepared"])
            self.assertTrue(reply["account_created"])
            self.assertFalse(self.workflow.migration_state(self.db))
            baseline = read()
        self.assertEqual(read(), baseline)
        self.assertFalse(self.workflow.migration_state(self.db))
        self.runtime.context(self.task_id, self.users["wfreader"])
        self.assertTrue(self.workflow.migration_state(self.db))

    def test_switch_is_independent_and_follows_the_master(self):
        name = "INVITED_MEMBER_WORKFLOW"
        for master, individual, expected in [("", "", True), ("off", "on", False), ("", "off", False)]:
            with self.subTest(master=master, individual=individual), patch.dict(
                    os.environ, {"REVIEWFLOW_FAST_PATHS": master, "REVIEWFLOW_" + name: individual}):
                self.assertEqual(runpy.run_path(self.switches.__file__)[name], expected)
