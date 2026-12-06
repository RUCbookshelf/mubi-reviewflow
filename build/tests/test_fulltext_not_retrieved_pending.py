"""Full-text reports recorded as not retrieved leave the full-text work.

They are not in the decidable queue, "next" does not reach them and they are
not counted as pending; full-text decisions are refused while the record
stands. The list of all reports still shows them with their own status, a
decision recorded earlier is kept as history and named as not counted, and
changing the record back to retrieved brings the report back into the work.
"""
from __future__ import annotations

import unittest
import uuid
from pathlib import Path

NOT_RETRIEVED = "fulltext_not_retrieved"


def ris(key: str) -> bytes:
    lines = ["TY  - JOUR", f"TI  - Synthetic report {key}", "AU  - Tanner, Mei", "PY  - 2024",
             "JO  - Journal of Synthetic Reports", f"ID  - {key}", f"DO  - 10.1000/{key}"]
    return ("\n".join(lines) + "\nER  - \n").encode("utf-8")


class NotRetrievedPendingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient
        from coscreen import db as db_mod
        from coscreen import tasks as tasks_mod
        from custom_backend import auth as auth_mod
        from custom_backend import main as backend_main
        from custom_backend.main import app

        cls.db_mod, cls.tasks_mod, cls.backend_main = db_mod, tasks_mod, backend_main
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.client.__enter__()
        user = auth_mod.create_user("ft-pending-" + uuid.uuid4().hex[:6], "Fulltext-Pending-2026")
        cls.headers = {"Authorization": "Bearer "
                       + auth_mod.create_access_token(user["id"], user["username"])}
        cls.username = user["username"]

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    # -- fixtures -----------------------------------------------------------
    def _task(self, reports: tuple[str, ...]) -> tuple[str, str]:
        response = self.client.post("/api/tasks", headers=self.headers,
                                    json={"name": "ft-pending-" + uuid.uuid4().hex[:6]})
        self.assertEqual(201, response.status_code, response.text)
        task_id = response.json()["task_id"]
        base = f"/api/tasks/{task_id}"
        info = self.tasks_mod.find_task(task_id, self.backend_main.DATA_DIR)
        slug = self.tasks_mod.slugify_screener(self.username)
        self.db_mod.init_db(Path(info.dir) / (slug + ".db"))
        self._import(base, "search.ris", reports)
        return task_id, base

    def _import(self, base: str, name: str, reports: tuple[str, ...]) -> str:
        payload = b"".join(ris(key) for key in reports)
        response = self.client.post(base + "/import", headers=self.headers,
                                    files={"file": (name, payload, "text/plain")})
        self.assertEqual(200, response.status_code, response.text)
        settings = self.client.get(base + "/workflow-settings", headers=self.headers).json()
        source = next(item for item in settings["sources"] if item["name"] == name)
        response = self.client.put(base + "/sources/" + source["id"], headers=self.headers,
                                   json={"name": name, "active": True,
                                         "source_type": "database",
                                         "expected_version": settings["version"]})
        self.assertEqual(200, response.status_code, response.text)
        return source["id"]

    def _post(self, route: str, body: dict):
        return self.client.post(route, headers=self.headers, json=body)

    def _decide(self, base: str, key: str, decision: str, stage: str = "screen",
                reason: str = ""):
        version = self.client.get(base + "/workflow-settings", headers=self.headers).json()["version"]
        route = "/decisions" if stage == "screen" else "/stage2/decisions"
        response = self._post(base + route, {"zotero_key": key, "decision": decision,
                                             "reason": reason, "notes": "", "tags": None,
                                             "expected_policy_version": version})
        self.assertEqual(200, response.status_code, response.text)
        return response.json()

    def _set_retrieval(self, base: str, key: str, status: str) -> None:
        command = {"kind": "set_retrieval", "scope": {"report_id": key},
                   "options": {"status": status, "attempt_date": None,
                               "evidence": "" if status in ("sought", "awaiting_classification")
                               else "synthetic"}}
        preview = self._post(base + "/review-corrections/preview", command)
        self.assertEqual(200, preview.status_code, preview.text)
        body = preview.json()
        self.assertTrue(body["can_commit"], body)
        commit = self.client.post(
            base + "/review-corrections/commit",
            headers={**self.headers, "Idempotency-Key": "retrieval-" + uuid.uuid4().hex},
            json={"preview_id": body["preview_id"], "context_version": body["context_version"]})
        self.assertEqual(200, commit.status_code, commit.text)

    def _get(self, route: str) -> dict:
        response = self.client.get(route, headers=self.headers)
        self.assertEqual(200, response.status_code, response.text)
        return response.json()

    def _stage2(self, base: str) -> dict:
        return self._get(base + "/progress")["stage2"]

    def _thirteen_reports(self) -> tuple[str, str]:
        """13 reports sought; N13 is not retrieved and carries the exclusion the
        earlier rule forced users to record before it was marked."""
        keys = tuple(f"N{index}" for index in range(1, 14))
        _, base = self._task(keys)
        for key in keys:
            self._decide(base, key, "include")
            self._set_retrieval(base, key, "retrieved")
        self._decide(base, "N13", "exclude", "stage2", reason="full text not available")
        self._set_retrieval(base, "N13", "not_retrieved")
        for index, key in enumerate(keys[:12]):
            self._decide(base, key, "include" if index < 6 else "exclude", "stage2")
        return keys, base

    # -- the pending count and the queue ------------------------------------
    def test_not_retrieved_report_leaves_the_queue_and_the_pending_count(self):
        keys, base = self._thirteen_reports()
        self.assertEqual({"total": 12, "screened": 12, "remaining": 0, "include": 6,
                          "exclude": 6, "maybe": 0, "not_retrieved": 1}, self._stage2(base))
        queue = self._get(base + "/work-queue/fulltext")
        self.assertEqual(list(keys[:12]), [item["zotero_key"] for item in queue["queue"]])
        self.assertEqual(0, queue["pending"])
        self.assertEqual(["N13"], [item["zotero_key"] for item in queue["not_retrieved"]])
        entry = queue["not_retrieved"][0]
        self.assertEqual(("not_retrieved", False, NOT_RETRIEVED, "exclude", False),
                         (entry["retrieval_state"], entry["writable"], entry["reason"],
                          entry["decision"], entry["decision_counted"]))
        self.assertTrue(queue["can_edit_retrieval"])
        self.assertEqual("Synthetic report N13", entry["title"])
        legacy = self._get(base + "/stage2/queue")
        self.assertEqual(list(keys[:12]), [item["zotero_key"] for item in legacy["queue"]])
        self.assertEqual((12, 1), (legacy["total"], legacy["not_retrieved"]))

    def test_save_receipts_count_the_same_way(self):
        keys = tuple(f"R{index}" for index in range(1, 4))
        _, base = self._task(keys)
        for key in keys:
            self._decide(base, key, "include")
        self._set_retrieval(base, "R3", "not_retrieved")
        first = self._decide(base, "R1", "include", "stage2")
        self.assertEqual({"total": 2, "screened": 1, "remaining": 1, "include": 1,
                          "exclude": 0, "maybe": 0, "not_retrieved": 1}, first["progress"])
        self.assertNotIn("archive_state_unknown", first)
        second = self._decide(base, "R2", "exclude", "stage2", reason="wrong population")
        self.assertEqual((2, 2, 0, 1), (second["progress"]["total"], second["progress"]["screened"],
                                      second["progress"]["remaining"], second["progress"]["not_retrieved"]))

    # -- the list of all reports keeps them with their own status -----------
    def test_list_of_all_reports_shows_them_as_not_retrieved(self):
        keys, base = self._thirteen_reports()
        result = self._post(base + "/work-queue/fulltext/filter", {})
        self.assertEqual(200, result.status_code, result.text)
        body = result.json()
        self.assertEqual(13, body["total_scope"])
        row = next(item for item in body["items"] if item["key"] == "N13")
        self.assertEqual(["not_retrieved"], row["status"])
        self.assertEqual((NOT_RETRIEVED, False, False, "not_retrieved"),
                         (row["reason"], row["writable"], row["completed"], row["retrieval_state"]))
        self.assertTrue(row["can_edit_retrieval"])
        pending = {item["value"]: item["count"] for item in body["facets"]["status"]["values"]}
        self.assertEqual((0, 1), (pending.get("pending", 0), pending["not_retrieved"]))
        only = self._post(base + "/work-queue/fulltext/filter",
                          {"filters": {"status": ["not_retrieved"]}}).json()
        self.assertEqual(["N13"], [item["key"] for item in only["items"]])
        worklist = self._post(base + "/fulltext-worklist/query", {})
        self.assertEqual(200, worklist.status_code, worklist.text)
        item = next(row for row in worklist.json()["items"] if row["key"] == "N13")
        self.assertEqual((False, True, "not_retrieved"),
                         (item["can_screen"], item["can_edit_retrieval"], item["retrieval_state"]))
        # the pending filter of the list does not offer them
        decided = self._post(base + "/work-queue/fulltext/filter",
                             {"filters": {"status": ["pending"]}}).json()
        self.assertEqual([], [item for item in decided["items"] if item["key"] == "N13"])

    def test_earlier_decision_is_kept_as_history_and_named_as_not_counted(self):
        _, base = self._thirteen_reports()
        history = self._get(base + "/stage2/decisions")
        self.assertEqual(13, history["total"])
        self.assertEqual(["N13"], history["not_counted"])
        kept = next(row for row in history["decisions"] if row["zotero_key"] == "N13")
        self.assertEqual("exclude", kept["decision"])

    # -- decision entries follow one rule ------------------------------------
    def test_decisions_on_a_not_retrieved_report_are_refused(self):
        _, base = self._task(("T1", "T2"))
        for key in ("T1", "T2"):
            self._decide(base, key, "include")
        self._set_retrieval(base, "T1", "not_retrieved")
        item = self._get(base + "/work-items/fulltext/T1")
        self.assertEqual((False, NOT_RETRIEVED), (item["writable"], item["reason"]))
        version = self._get(base + "/workflow-settings")["version"]
        for decision in ("include", "exclude"):
            response = self._post(base + "/stage2/decisions",
                                  {"zotero_key": "T1", "decision": decision, "reason": "",
                                   "notes": "", "tags": None, "expected_policy_version": version})
            self.assertEqual(409, response.status_code, response.text)
            self.assertEqual(NOT_RETRIEVED, response.json()["detail"]["code"])
        preview = self._post(base + "/batch-decision-preview", {"stage": "fulltext", "keys": ["T1"]})
        self.assertEqual(409, preview.status_code, preview.text)
        skipped = self._post(base + "/work-queue/fulltext/skip", {"zotero_key": "T1"})
        self.assertEqual(409, skipped.status_code, skipped.text)
        self.assertEqual(NOT_RETRIEVED, skipped.json()["detail"]["code"])
        # a decision recorded before the report was marked cannot be undone either
        self._decide(base, "T2", "exclude", "stage2", reason="wrong population")
        self._set_retrieval(base, "T2", "not_retrieved")
        latest = self._get(base + "/undo/fulltext")["latest"]
        undone = self._post(base + "/undo/fulltext", {"entry_id": latest["entry_id"]})
        self.assertEqual(409, undone.status_code, undone.text)
        self.assertEqual(NOT_RETRIEVED, undone.json()["detail"]["code"])
        self.assertEqual({"total": 0, "screened": 0, "remaining": 0, "include": 0,
                          "exclude": 0, "maybe": 0, "not_retrieved": 2}, self._stage2(base))

    # -- every other retrieval state stays in the work -----------------------
    def test_unrecorded_sought_and_awaiting_reports_stay_pending(self):
        _, base = self._task(("T1", "T2", "T3", "T4"))
        for key in ("T1", "T2", "T3", "T4"):
            self._decide(base, key, "include")
        self._set_retrieval(base, "T2", "sought")
        self._set_retrieval(base, "T3", "awaiting_classification")
        self._set_retrieval(base, "T4", "retrieved")
        block = self._stage2(base)
        self.assertEqual((4, 0, 4), (block["total"], block["screened"], block["remaining"]))
        self.assertNotIn("not_retrieved", block)
        queue = self._get(base + "/work-queue/fulltext")
        self.assertEqual(["T1", "T2", "T3", "T4"], [item["zotero_key"] for item in queue["queue"]])
        self.assertNotIn("not_retrieved", queue)
        # the existing compatibility: a decision on such a report counts as assessed
        self._decide(base, "T2", "include", "stage2")
        self.assertEqual((4, 1, 3), tuple(self._stage2(base)[name]
                                         for name in ("total", "screened", "remaining")))

    # -- the record decides; changing it back restores the work ---------------
    def test_record_changed_back_to_retrieved_brings_the_report_back(self):
        _, base = self._task(("T1", "T2", "T3"))
        for key in ("T1", "T2", "T3"):
            self._decide(base, key, "include")
            self._set_retrieval(base, key, "retrieved")
        self._decide(base, "T2", "exclude", "stage2", reason="wrong population")
        self._decide(base, "T3", "exclude", "stage2", reason="out of scope")
        self._set_retrieval(base, "T1", "not_retrieved")
        self._set_retrieval(base, "T3", "not_retrieved")
        block = self._stage2(base)
        self.assertEqual((1, 1, 0, 2), tuple(block[name] for name in
                                             ("total", "screened", "remaining", "not_retrieved")))
        self._set_retrieval(base, "T1", "retrieved")
        block = self._stage2(base)
        self.assertEqual((2, 1, 1, 1), tuple(block[name] for name in
                                             ("total", "screened", "remaining", "not_retrieved")))
        self.assertEqual(["T1", "T2"], [item["zotero_key"] for item in
                                        self._get(base + "/work-queue/fulltext")["queue"]])
        # the earlier decision on T3 counts again once its report is retrieved;
        # T1 is back in the work without a decision of its own
        self._set_retrieval(base, "T3", "retrieved")
        block = self._stage2(base)
        self.assertEqual((3, 2, 1, 2), (block["total"], block["screened"], block["remaining"],
                                       block["exclude"]))
        self.assertNotIn("not_retrieved", block)
        self.assertNotIn("not_counted", self._get(base + "/stage2/decisions"))

    def test_frozen_snapshot_keeps_its_values(self):
        _, base = self._task(("K1", "K2", "K3"))
        for key in ("K1", "K2", "K3"):
            self._decide(base, key, "include")
        self._set_retrieval(base, "K1", "retrieved")
        self._set_retrieval(base, "K2", "not_retrieved")
        self._set_retrieval(base, "K3", "retrieved")
        for key in ("K1", "K3"):
            self._decide(base, key, "include", "stage2")
        from coscreen import review_analysis
        info = self.tasks_mod.find_task(base.rsplit("/", 1)[1], self.backend_main.DATA_DIR)
        review_analysis.save_study(
            Path(info.dir) / (self.tasks_mod.slugify_screener(self.username) + ".db"),
            "S1", "Synthetic study", ["K1", "K3"])
        version = self._get(base + "/review-corrections/capabilities")["context_version"]
        frozen = self.client.post(base + "/prisma-metrics/snapshots",
                                  headers={**self.headers,
                                           "Idempotency-Key": "freeze-" + uuid.uuid4().hex},
                                  json={"context_version": version, "mode": "reviewer",
                                        "manual_cells": []})
        self.assertEqual(200, frozen.status_code, frozen.text)
        snapshot_id = frozen.json()["snapshot_id"]

        def sought_split(payload: dict) -> tuple:
            fields = payload["fields"]
            return (fields["reports_sought_db"], fields["reports_not_retrieved_db"],
                    fields["reports_assessed_db"])

        self.assertEqual((3, 1, 2), sought_split(self._get(base + "/prisma-metrics")))
        self._set_retrieval(base, "K2", "retrieved")
        self.assertEqual((3, 0, 2), sought_split(self._get(base + "/prisma-metrics")))
        self.assertEqual((3, 1, 2), sought_split(self._get(
            base + "/prisma-metrics?snapshot_id=" + snapshot_id)))
        self.assertEqual(3, self._stage2(base)["total"])

    # -- the user's source scope applies to the list too ---------------------
    def test_source_scope_applies_to_the_list_of_not_retrieved_reports(self):
        _, base = self._task(("T1",))
        trial = self._import(base, "trial.ris", ("T1", "T2"))
        search = next(item["id"] for item in
                      self._get(base + "/workflow-settings")["sources"] if item["name"] == "search.ris")
        for key in ("T1", "T1", "T2"):
            self._decide(base, key, "include")
            self._set_retrieval(base, key, "retrieved")
        self._set_retrieval(base, "T2", "not_retrieved")
        self._decide(base, "T1", "include", "stage2")
        self._decide(base, "T1", "include", "stage2")
        both = self._get(base + "/work-queue/fulltext")
        self.assertEqual(["T2"], [item["zotero_key"] for item in both["not_retrieved"]])
        self.assertEqual(1, self._stage2(base)["not_retrieved"])
        trial_queue = self._get(base + "/work-queue/fulltext?source_id=" + trial)
        self.assertEqual(["T2"], [item["zotero_key"] for item in trial_queue["not_retrieved"]])
        search_queue = self._get(base + "/work-queue/fulltext?source_id=" + search)
        self.assertNotIn("not_retrieved", search_queue)
        self.assertEqual(["T1"], [item["zotero_key"] for item in search_queue["queue"]])

    def test_task_without_such_reports_keeps_the_payload_shape(self):
        _, base = self._task(("T1",))
        self._decide(base, "T1", "include")
        self._set_retrieval(base, "T1", "retrieved")
        self.assertNotIn("not_retrieved", self._stage2(base))
        self.assertNotIn("not_retrieved", self._get(base + "/work-queue/fulltext"))
        self.assertNotIn("not_counted", self._get(base + "/stage2/decisions"))
        self.assertNotIn("not_retrieved", self._get(base + "/stage2/queue"))


if __name__ == "__main__":
    unittest.main()
