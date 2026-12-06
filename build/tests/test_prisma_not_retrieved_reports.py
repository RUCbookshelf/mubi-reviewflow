"""A report recorded as not retrieved is settled by that record.

It counts in the not-retrieved cell and needs no full-text decision of its
own: the task can be frozen, and importing its numbers into the PRISMA form
keeps "reports sought − reports not retrieved = reports assessed".
"""
from __future__ import annotations

import unittest
import uuid
from pathlib import Path

from coscreen.stats.prisma_form import IdentifiedRow, PrismaFormData, ReasonRow, validate


def ris(key: str) -> bytes:
    lines = ["TY  - JOUR", f"TI  - Synthetic report {key}", "AU  - Tanner, Mei", "PY  - 2024",
             "JO  - Journal of Synthetic Reports", f"ID  - {key}", f"DO  - 10.1000/{key}"]
    return ("\n".join(lines) + "\nER  - \n").encode("utf-8")


def form_from(fields: dict) -> PrismaFormData:
    """The database column of the form, filled the way the wizard imports metrics."""
    count = lambda name: int(fields.get(name) or 0)  # noqa: E731
    reasons = lambda name: [ReasonRow(row["reason"], int(row["n"]))  # noqa: E731
                            for row in fields[name]]
    return PrismaFormData(
        sources_scope=fields["sources_scope"],
        identified_rows_db=[IdentifiedRow(row["source_type"], row["name"], int(row["n"]))
                            for row in fields["identified_rows_db"]],
        duplicates_removed=count("duplicates_removed"),
        records_screened=count("records_screened"),
        records_excluded_screening=count("records_excluded_screening"),
        screening_exclusion_reasons=reasons("screening_exclusion_reasons"),
        reports_sought_db=count("reports_sought_db"),
        reports_not_retrieved_db=count("reports_not_retrieved_db"),
        reports_assessed_db=count("reports_assessed_db"),
        exclusion_reasons_db=reasons("exclusion_reasons_db"),
        reports_of_included_studies=count("reports_of_included_studies"),
        studies_included=count("studies_included"))


class NotRetrievedReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient
        from coscreen import db as db_mod
        from coscreen import review_analysis
        from coscreen import tasks as tasks_mod
        from custom_backend import auth as auth_mod
        from custom_backend import main as backend_main
        from custom_backend.main import app

        cls.db_mod, cls.analysis, cls.tasks_mod, cls.backend_main = (
            db_mod, review_analysis, tasks_mod, backend_main)
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.client.__enter__()
        user = auth_mod.create_user("not-retrieved-" + uuid.uuid4().hex[:6],
                                    "Not-Retrieved-2026")
        cls.username = user["username"]
        cls.headers = {"Authorization": "Bearer "
                       + auth_mod.create_access_token(user["id"], user["username"])}

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    # -- fixtures -----------------------------------------------------------
    def _task(self, reports: tuple[str, ...]) -> tuple[str, str, Path]:
        response = self.client.post("/api/tasks", headers=self.headers,
                                    json={"name": "not-retrieved-" + uuid.uuid4().hex[:6]})
        self.assertEqual(201, response.status_code, response.text)
        task_id = response.json()["task_id"]
        base = f"/api/tasks/{task_id}"
        info = self.tasks_mod.find_task(task_id, self.backend_main.DATA_DIR)
        slug = self.tasks_mod.slugify_screener(self.username)
        library = Path(info.dir) / (slug + ".db")
        self.db_mod.init_db(library)
        payload = b"".join(ris(key) for key in reports)
        response = self.client.post(base + "/import", headers=self.headers,
                                    files={"file": ("search.ris", payload, "text/plain")})
        self.assertEqual(200, response.status_code, response.text)
        settings = self.client.get(base + "/workflow-settings", headers=self.headers).json()
        source = next(item for item in settings["sources"] if item["name"] == "search.ris")
        response = self.client.put(base + "/sources/" + source["id"], headers=self.headers,
                                   json={"name": "search.ris", "active": True,
                                         "source_type": "database",
                                         "expected_version": settings["version"]})
        self.assertEqual(200, response.status_code, response.text)
        return task_id, base, library

    def _decide(self, base: str, key: str, decision: str, stage: str = "screen",
                reason: str = "") -> None:
        version = self.client.get(base + "/workflow-settings", headers=self.headers).json()["version"]
        route = "/decisions" if stage == "screen" else "/stage2/decisions"
        response = self.client.post(base + route, headers=self.headers,
                                    json={"zotero_key": key, "decision": decision,
                                          "reason": reason, "notes": "", "tags": None,
                                          "expected_policy_version": version})
        self.assertEqual(200, response.status_code, response.text)

    def _set_retrieval(self, base: str, key: str, status: str) -> None:
        command = {"kind": "set_retrieval", "scope": {"report_id": key},
                   "options": {"status": status, "attempt_date": None, "evidence": "synthetic"}}
        preview = self.client.post(base + "/review-corrections/preview", headers=self.headers,
                                   json=command)
        self.assertEqual(200, preview.status_code, preview.text)
        body = preview.json()
        self.assertTrue(body["can_commit"], body)
        commit = self.client.post(
            base + "/review-corrections/commit",
            headers={**self.headers, "Idempotency-Key": "retrieval-" + uuid.uuid4().hex},
            json={"preview_id": body["preview_id"], "context_version": body["context_version"]})
        self.assertEqual(200, commit.status_code, commit.text)

    def _metrics(self, base: str) -> dict:
        response = self.client.get(base + "/prisma-metrics", headers=self.headers)
        self.assertEqual(200, response.status_code, response.text)
        return response.json()

    def _freeze(self, base: str):
        version = self.client.get(base + "/review-corrections/capabilities",
                                  headers=self.headers).json()["context_version"]
        return self.client.post(base + "/prisma-metrics/snapshots",
                                headers={**self.headers,
                                         "Idempotency-Key": "freeze-" + uuid.uuid4().hex},
                                json={"context_version": version, "mode": "reviewer",
                                      "manual_cells": []})

    def _ready_task(self, middle: str | None = "retrieved") -> tuple[str, str, Path]:
        """Three database reports pass screening; K1 and K3 are assessed and
        grouped.  ``middle`` is the retrieval record of K2 (none when None)."""
        task_id, base, library = self._task(("K1", "K2", "K3"))
        for key in ("K1", "K2", "K3"):
            self._decide(base, key, "include")
            self._set_retrieval(base, key, middle if key == "K2" and middle else "retrieved")
        for key in ("K1", "K3"):
            self._decide(base, key, "include", "stage2")
        self.analysis.save_study(library, "S1", "Synthetic study", ["K1", "K3"])
        return task_id, base, library

    # -- a not-retrieved report is settled by its record --------------------
    def test_not_retrieved_report_needs_no_full_text_decision_to_freeze(self):
        _, base, _ = self._ready_task("not_retrieved")
        payload = self._metrics(base)
        self.assertTrue(payload["complete"], payload["pending"])
        self.assertEqual(0, payload["pending"]["fulltext_unresolved"])
        fields = payload["fields"]
        self.assertEqual((3, 1, 2), (fields["reports_sought_db"],
                                     fields["reports_not_retrieved_db"],
                                     fields["reports_assessed_db"]))
        self.assertEqual(2, fields["reports_of_included_studies"])
        frozen = self._freeze(base)
        self.assertEqual(200, frozen.status_code, frozen.text)

    def test_numbers_keep_the_sought_chain_of_the_form_closed(self):
        _, base, _ = self._ready_task("not_retrieved")
        result = validate(form_from(self._metrics(base)["fields"]))
        self.assertEqual([], [issue.rule for issue in result.errors],
                         [issue.text for issue in result.errors])

    def test_full_text_decision_left_on_a_not_retrieved_report_is_not_counted(self):
        # The earlier rule made users record an exclusion for such a report
        # before the task could be frozen. A decision recorded that way, before
        # the report was marked, no longer counts; while the record stands a
        # new full-text decision is refused.
        _, base, _ = self._ready_task("sought")
        self._decide(base, "K2", "exclude", "stage2", reason="not retrievable")
        self._set_retrieval(base, "K2", "not_retrieved")
        refused = self.client.post(base + "/stage2/decisions", headers=self.headers,
                                   json={"zotero_key": "K2", "decision": "include",
                                         "reason": "", "notes": "", "tags": None})
        self.assertEqual(409, refused.status_code, refused.text)
        payload = self._metrics(base)
        self.assertTrue(payload["complete"], payload["pending"])
        fields = payload["fields"]
        self.assertEqual((3, 1, 2), (fields["reports_sought_db"],
                                     fields["reports_not_retrieved_db"],
                                     fields["reports_assessed_db"]))
        self.assertEqual([], [row for row in fields["exclusion_reasons_db"]
                              if row["reason"] == "not retrievable"])
        self.assertEqual([], [issue.rule for issue in validate(form_from(fields)).errors])

    # -- everything else still needs its decision ---------------------------
    def test_report_without_any_retrieval_record_still_blocks_freezing(self):
        _, base, _ = self._ready_task(None)
        payload = self._metrics(base)
        self.assertFalse(payload["complete"], payload["pending"])
        frozen = self._freeze(base)
        self.assertEqual(409, frozen.status_code, frozen.text)
        self.assertEqual("snapshot_requires_review", frozen.json()["detail"]["code"])

    def test_retrieved_report_without_a_full_text_decision_still_blocks_freezing(self):
        _, base, _ = self._ready_task("retrieved")
        payload = self._metrics(base)
        self.assertFalse(payload["complete"], payload["pending"])
        frozen = self._freeze(base)
        self.assertEqual(409, frozen.status_code, frozen.text)
        self.assertEqual("snapshot_requires_review", frozen.json()["detail"]["code"])

    def test_record_changed_back_to_retrieved_reopens_the_report(self):
        _, base, _ = self._ready_task("not_retrieved")
        self.assertEqual(200, self._freeze(base).status_code)
        self._set_retrieval(base, "K2", "retrieved")
        payload = self._metrics(base)
        self.assertFalse(payload["complete"], payload["pending"])
        self.assertEqual(409, self._freeze(base).status_code)
        self._decide(base, "K2", "include", "stage2")
        payload = self._metrics(base)
        self.assertTrue(payload["complete"], payload["pending"])
        self.assertEqual(3, payload["fields"]["reports_assessed_db"])


if __name__ == "__main__":
    unittest.main()
