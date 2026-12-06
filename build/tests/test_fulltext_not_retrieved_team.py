"""Team tasks: a full-text report recorded as not retrieved leaves every member's work.

Personal progress, the team progress rows, the work queue and the save receipts
leave the report out together; a member's vote or undo on it is refused with the
same reason the queue and the item detail show; the list of all reports keeps it
with its own status. Changing the record back to retrieved restores the work.

The team is the synthetic one of ``test_216_team_progress_queue_scope.py``
(owner who screens, an early coder and a coder who joins after the seals).
"""
from __future__ import annotations

import importlib.util
import sqlite3
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

NOT_RETRIEVED = "fulltext_not_retrieved"
_MODULE = "synthetic_team_not_retrieved_fixture"


def _fixture():
    path = Path(__file__).with_name("test_216_team_progress_queue_scope.py")
    spec = importlib.util.spec_from_file_location(_MODULE, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _build(module):
    """A fresh team; account names get a unique suffix so runs do not collide."""
    from custom_backend import auth

    cls = module.TeamProgressQueueScopeTests
    create_user = auth.create_user
    suffix = uuid.uuid4().hex[:6]
    with patch.object(auth, "create_user",
                      side_effect=lambda name, password: create_user(name + suffix, password)):
        cls.setUpClass()
    cls("test_a_late_member_sees_the_workable_stage2_total")._invite("tpqc", "coder")
    return cls


def _record(cls, key: str, status: str) -> None:
    """Write the retrieval record of one report into the owner's library."""
    with closing(sqlite3.connect(str(cls.user_db["tpqowner"]), timeout=15)) as conn, conn:
        exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                              "AND name='review_report_retrieval'").fetchone()
        if not exists:
            conn.execute("CREATE TABLE review_report_retrieval(report_id TEXT PRIMARY KEY, "
                         "status TEXT NOT NULL, attempt_date TEXT, evidence TEXT NOT NULL DEFAULT '', "
                         "updated_at TEXT NOT NULL, operation_id TEXT NOT NULL DEFAULT '', "
                         "actor_id TEXT NOT NULL DEFAULT '')")
        conn.execute("INSERT OR REPLACE INTO review_report_retrieval(report_id,status,updated_at) "
                     "VALUES(?,?,?)", (key, status, "2026-12-07T00:00:00+00:00"))


class TeamNotRetrievedTests(unittest.TestCase):
    def setUp(self):
        self.module = _fixture()
        self.addCleanup(self.fixture_cleanup)
        self.fixture = _build(self.module)

    def fixture_cleanup(self):
        try:
            self.module.TeamProgressQueueScopeTests.tearDownClass()
        finally:
            import sys
            sys.modules.pop(_MODULE, None)

    # -- helpers -------------------------------------------------------------
    def _get(self, route: str, name: str = "tpqc") -> dict:
        response = self.fixture.client.get(f"/api/tasks/{self.fixture.task_id}{route}",
                                           headers=self.fixture._auth(name))
        self.assertEqual(200, response.status_code, response.text)
        return response.json()

    def _vote(self, name: str, key: str, decision: str = "include"):
        response = self.fixture.client.post(
            f"/api/tasks/{self.fixture.task_id}/stage2/decisions",
            json={"zotero_key": key, "decision": decision, "reason": "", "notes": "",
                  "tags": None},
            headers=self.fixture._auth(name))
        return response

    def _team_rows(self) -> dict:
        with self.fixture._server_mode():
            response = self.fixture.client.get(
                f"/api/tasks/{self.fixture.task_id}/team-progress",
                headers=self.fixture._auth("tpqowner"))
        self.assertEqual(200, response.status_code, response.text)
        return {row["username"]: row for row in response.json()["members"]}

    # -- tests ---------------------------------------------------------------
    def test_progress_queue_and_receipts_leave_the_report_out(self):
        fixture = self.fixture
        open_keys, sealed = self.module.OPEN, self.module.SEALED
        _record(fixture, open_keys[0], "not_retrieved")
        _record(fixture, open_keys[1], "not_retrieved")
        total, done = len(open_keys) + len(sealed) - 2, len(sealed)
        block = self._get("/progress")["stage2"]
        self.assertEqual({"total": total, "screened": done, "remaining": total - done,
                          "include": 0, "exclude": 0, "maybe": 0, "not_retrieved": 2}, block)
        rows = self._team_rows()
        for name in ("tpqowner", "tpqb", "tpqc"):
            row = rows[fixture.users[name]["username"]]["stage2"]
            self.assertEqual((done, total), (row["completed"], row["total"]), name)
        queue = self._get("/work-queue/fulltext")
        self.assertEqual(open_keys[2:] + sealed, [item["key"] for item in queue["queue"]])
        self.assertEqual({item["key"] for item in queue["queue"] if item["writable"]},
                         set(open_keys[2:]))
        self.assertEqual(total - done, queue["pending"])
        self.assertEqual(open_keys[:2], [item["key"] for item in queue["not_retrieved"]])
        entry = queue["not_retrieved"][0]
        self.assertEqual(("not_retrieved", False, NOT_RETRIEVED),
                         (entry["retrieval_state"], entry["writable"], entry["reason"]))
        self.assertFalse(queue["can_edit_retrieval"])
        self.assertNotIn("not_retrieved", self._get("/work-queue/screen"))
        overview = self.fixture.client.get(
            f"/api/tasks/{fixture.task_id}/workspace-overview", headers=fixture._auth("tpqowner"))
        self.assertEqual(200, overview.status_code, overview.text)
        shown = {row["username"]: row for row in overview.json()["team_progress"]["members"]}
        self.assertEqual((done, total), (shown[fixture.users["tpqc"]["username"]]["stage2"]["completed"],
                                         shown[fixture.users["tpqc"]["username"]]["stage2"]["total"]))
        receipt = self._vote("tpqc", open_keys[2]).json()["progress"]
        self.assertEqual((total, done + 1, 2), (receipt["total"], receipt["screened"],
                                                receipt["not_retrieved"]))

    def test_vote_and_undo_are_refused_with_the_reason_the_queue_shows(self):
        fixture = self.fixture
        target, other = self.module.OPEN[0], self.module.OPEN[1]
        _record(fixture, target, "not_retrieved")
        item = self._get(f"/work-items/fulltext/{target}")
        self.assertEqual((False, NOT_RETRIEVED), (item["writable"], item["reason"]))
        listed = self._get("/work-queue/fulltext")["not_retrieved"]
        self.assertEqual([(target, NOT_RETRIEVED, False)],
                         [(row["key"], row["reason"], row["writable"]) for row in listed])
        for decision in ("include", "exclude"):
            response = self._vote("tpqc", target, decision)
            self.assertEqual(409, response.status_code, response.text)
            self.assertEqual(NOT_RETRIEVED, response.json()["detail"]["code"], response.text)
        listed = self.fixture.client.post(
            f"/api/tasks/{fixture.task_id}/work-queue/fulltext/filter", json={},
            headers=fixture._auth("tpqc"))
        self.assertEqual(200, listed.status_code, listed.text)
        row = next(item for item in listed.json()["items"] if item["key"] == target)
        self.assertEqual((["not_retrieved"], NOT_RETRIEVED, False, "not_retrieved"),
                         (row["status"], row["reason"], row["writable"], row["retrieval_state"]))
        worklist = self.fixture.client.post(
            f"/api/tasks/{fixture.task_id}/fulltext-worklist/query", json={},
            headers=fixture._auth("tpqc"))
        self.assertEqual(200, worklist.status_code, worklist.text)
        row = next(item for item in worklist.json()["items"] if item["key"] == target)
        self.assertEqual((False, "not_retrieved"), (row["can_screen"], row["retrieval_state"]))
        # a vote recorded before the report was marked cannot be undone either
        self.assertEqual(200, self._vote("tpqc", other).status_code)
        _record(fixture, other, "not_retrieved")
        latest = self._get("/undo/fulltext")["latest"]
        undone = self.fixture.client.post(
            f"/api/tasks/{fixture.task_id}/undo/fulltext", json={"entry_id": latest["entry_id"]},
            headers=fixture._auth("tpqc"))
        self.assertEqual(409, undone.status_code, undone.text)
        self.assertEqual(NOT_RETRIEVED, undone.json()["detail"]["code"])

    def test_record_changed_back_to_retrieved_restores_the_work(self):
        fixture = self.fixture
        open_keys, sealed = self.module.OPEN, self.module.SEALED
        target = open_keys[0]
        _record(fixture, target, "not_retrieved")
        full = len(open_keys) + len(sealed)
        self.assertEqual((full - 1, 1), (self._get("/progress")["stage2"]["total"],
                                         self._get("/progress")["stage2"]["not_retrieved"]))
        self.assertEqual(409, self._vote("tpqc", target).status_code)
        _record(fixture, target, "retrieved")
        block = self._get("/progress")["stage2"]
        self.assertEqual((full, full - len(sealed)), (block["total"], block["remaining"]))
        self.assertNotIn("not_retrieved", block)
        self.assertEqual(target, self._get("/work-queue/fulltext")["queue"][0]["key"])
        self.assertNotIn("not_retrieved", self._get("/work-queue/fulltext"))
        self.assertEqual(200, self._vote("tpqc", target).status_code)


if __name__ == "__main__":
    unittest.main()
