# -*- coding: utf-8 -*-
"""The personal analysis routes answer refusals with their dictionary keys.

The shared RoB routes already answer ``analysis_source_changed`` (409) and
``analysis_review_state_unavailable`` (503) with a ``message_key`` next to
``error_code`` so the page can show the translated sentence. The personal
analysis routes used to speak English only. Every test here pins one refusal
answer exactly: the status, the error code, the dictionary key and the
verbatim English message.

- 409 ``analysis_source_changed``: the task catalog changes while an analysis
  persists, exercised on the synthesis, dependent GLS, multilevel REML and
  personal RoB v2 sensitivity routes. The single patch only times one event
  (the catalog bump just before the persistence transaction opens); the same
  request with a standing-still catalog must still succeed.
- 503 ``analysis_review_state_unavailable``: the owner library cannot be
  read at all (a lock on it), so the source revision cannot be fetched; the
  patch only raises for calls coming from ``main.py``.

Run: ``pytest build/tests/test_218_analysis_answer_keys.py -q`` (server mode).
"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

fixture = tempfile.TemporaryDirectory(prefix="rf_analysis_answer_keys_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import analysis_review_pending  # noqa: E402
from coscreen import db as db_mod  # noqa: E402
from coscreen import review_analysis  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from coscreen import review_imports as store_mod  # noqa: E402
from coscreen import review_workflow  # noqa: E402
from coscreen.analysis_storage import set_effect_design  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import main as backend_main  # noqa: E402
from custom_backend.main import app  # noqa: E402

SPEC = {"comparison": "C", "outcome": "O", "timepoint": "T",
        "measure": "MD", "model": "random", "ci_method": "normal"}
VARIANT = "individually_randomized_parallel_group_assignment_effect"
#: The whole 409 envelope of every analysis route that fences task facts.
CHANGED = {"error_code": "analysis_source_changed",
           "message_key": "analysis_source_changed",
           "message": "task facts changed during analysis"}
#: The whole 503 envelope of ``_analysis_source_revision`` and its callers.
UNAVAILABLE = {"error_code": "analysis_review_state_unavailable",
               "message_key": "analysis_review_state_unavailable",
               "message": "Analysis source state is unavailable"}


def tearDownModule():
    fixture.cleanup()


def _account(tag: str) -> dict:
    user = auth_mod.create_user(f"anskeys{tag}@e.dev", "Answer-Keys-2026")
    token = auth_mod.create_access_token(user["id"], user["username"])
    return {"username": user["username"],
            "headers": {"Authorization": "Bearer " + token}}


def _asking_file() -> str:
    """File of the first caller that is neither this test nor the mock machinery."""
    frame = sys._getframe(1)
    while frame is not None:
        name = frame.f_code.co_filename.rsplit(os.sep, 1)[-1]
        if name not in ("mock.py", "test_218_analysis_answer_keys.py"):
            return name
        frame = frame.f_back
    return ""


class AnalysisAnswerKeysTests(unittest.TestCase):
    """Real app, one isolated data root, one owner account."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.client.__enter__()
        cls.owner = _account("owner")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client.__exit__(None, None, None)

    # -- fixtures -----------------------------------------------------------
    def _new_task(self, name: str) -> str:
        response = self.client.post("/api/tasks", json={"name": name},
                                    headers=self.owner["headers"])
        self.assertEqual(201, response.status_code, response.text)
        return response.json()["task_id"]

    def _seed(self, task_id: str, outcomes=("O",)):
        """Three studies with one selected effect per requested outcome."""
        info = tasks_mod.find_task(task_id, backend_main.DATA_DIR)
        path = backend_main._screener_db(info, self.owner["username"])
        store_mod.migrate(path)
        with closing(db_mod._connect(path)) as conn, conn:
            for i in (1, 2, 3):
                conn.execute("INSERT OR IGNORE INTO review_studies(id,label) VALUES (?,?)",
                             (f"s{i}", f"Study {i}"))
                conn.execute("INSERT OR IGNORE INTO articles(zotero_key,title) VALUES (?,?)",
                             (f"k{i}", f"Report {i}"))
                conn.execute("INSERT OR IGNORE INTO review_reports(zotero_key,study_id) "
                             "VALUES (?,?)", (f"k{i}", f"s{i}"))
        for outcome in outcomes:
            for i in (1, 2, 3):
                review_analysis.save_effect(
                    path, f"s{i}", "C", outcome, "T", "MD", 1.0 + 0.5 * i, 0.2, f"k{i}",
                    {"effect_direction": "first_vs_second"}, entry_method="manual")
        return path

    def _refs(self, path):
        with closing(db_mod._connect(path)) as conn:
            return [{"result_id": row[0], "effect_version_id": row[1]}
                    for row in conn.execute(
                        "SELECT result_id,effect_version_id FROM review_effect_versions "
                        "ORDER BY result_id")]

    def _dependent_bodies(self, path):
        """Request bodies that fit and save on the two dependent-runs routes."""
        refs = self._refs(path)
        designs = {}
        with closing(db_mod._connect(path)) as conn:
            studies = {row[0]: row[1] for row in conn.execute(
                "SELECT result_id,study_id FROM review_effect_versions ORDER BY result_id")}
        for result_id, study_id in studies.items():
            designs[str(result_id)] = 1
            with closing(db_mod._connect(path)) as conn, conn:
                set_effect_design(conn, result_id, study_id, study_id,
                                  "shared sample within study")
        multilevel = {"construct_confirmed": True, "measure": "MD", "effect_refs": refs,
                      "moderators": [], "inference": {}}
        gls = {"construct_confirmed": True, "measure": "MD", "recode_directions": False,
               "effect_refs": refs, "expected_design_revisions": designs,
               "working_covariance": {"kind": "independent"},
               "design_effect_ids": [str(result_id) for result_id in studies],
               "design_columns": ["intercept"],
               "design_matrix": [[1.0] for _ in studies]}
        return gls, multilevel

    def _catalog_changes_during_persistence(self, path):
        """Patch that bumps the task catalog once per persistence attempt."""
        original = analysis_review_pending.run_connection

        def bump_then_persist(*args, **kwargs):
            review_workflow.bump_catalog_revision(path)
            return original(*args, **kwargs)

        return mock.patch.object(analysis_review_pending, "run_connection",
                                 side_effect=bump_then_persist)

    # -- 409: task facts changed while the analysis persisted ---------------
    def test_synthesis_run_answers_409_with_its_dictionary_key(self):
        task = self._new_task("anskeys-synthesis")
        path = self._seed(task)
        base = f"/api/tasks/{task}/analysis/runs"
        with self._catalog_changes_during_persistence(path):
            stale = self.client.post(base, json=SPEC, headers=self.owner["headers"])
        self.assertEqual(409, stale.status_code, stale.text)
        self.assertEqual(CHANGED, stale.json()["detail"])
        self.assertEqual(200, self.client.post(base, json=SPEC,
                                               headers=self.owner["headers"]).status_code)

    def test_dependent_gls_run_answers_409_with_its_dictionary_key(self):
        task = self._new_task("anskeys-dependent-gls")
        path = self._seed(task, outcomes=("O1", "O2"))
        gls, _ = self._dependent_bodies(path)
        base = f"/api/tasks/{task}/analysis/dependent-gls/runs"
        with self._catalog_changes_during_persistence(path):
            stale = self.client.post(base, json=gls, headers=self.owner["headers"])
        self.assertEqual(409, stale.status_code, stale.text)
        self.assertEqual(CHANGED, stale.json()["detail"])
        self.assertEqual(200, self.client.post(base, json=gls,
                                               headers=self.owner["headers"]).status_code)

    def test_multilevel_run_answers_409_with_its_dictionary_key(self):
        task = self._new_task("anskeys-multilevel")
        path = self._seed(task, outcomes=("O1", "O2"))
        _, multilevel = self._dependent_bodies(path)
        base = f"/api/tasks/{task}/analysis/multilevel-reml/runs"
        with self._catalog_changes_during_persistence(path):
            stale = self.client.post(base, json=multilevel, headers=self.owner["headers"])
        self.assertEqual(409, stale.status_code, stale.text)
        self.assertEqual(CHANGED, stale.json()["detail"])
        self.assertEqual(200, self.client.post(base, json=multilevel,
                                               headers=self.owner["headers"]).status_code)

    def test_personal_rob_v2_sensitivity_answers_409_with_its_dictionary_key(self):
        # The fence closes before assessments are read, so the seeded effects
        # alone carry this request; the onward assessment errors are covered
        # by the shared-route suites.
        task = self._new_task("anskeys-rob-v2")
        path = self._seed(task)
        body = {"result_refs": self._refs(path), "framework": "RoB 2",
                "tool_version": "2019-08-22", "variant": VARIANT,
                "selector": {"kind": "reviewer", "reviewer_id": self.owner["username"]},
                "judgement_target": "overall", "exclude_judgements": ["low"],
                "model": "random", "ci_method": "normal"}
        base = f"/api/tasks/{task}/analysis/risk-of-bias/v2/sensitivity"
        with self._catalog_changes_during_persistence(path):
            stale = self.client.post(base, json=body, headers=self.owner["headers"])
        self.assertEqual(409, stale.status_code, stale.text)
        self.assertEqual(CHANGED, stale.json()["detail"])

    # -- 503: the source revision cannot be read at all ---------------------
    def test_unreadable_review_state_answers_503_with_its_dictionary_key(self):
        # A locked owner library makes the shared helper give up before any
        # validation runs; minimal bodies still reach it on every route.
        task = self._new_task("anskeys-unavailable")
        self._seed(task)
        base = f"/api/tasks/{task}/analysis"
        rob = {"selector": {"kind": "reviewer", "reviewer_id": self.owner["username"]}}
        real = review_workflow.connect

        def locked_for_main(db, **kwargs):
            if _asking_file() == "main.py":
                raise sqlite3.OperationalError("database is locked")
            return real(db, **kwargs)

        for route, body in (("/runs", SPEC),
                            ("/dependent-gls/runs", {}),
                            ("/multilevel-reml/runs", {}),
                            ("/risk-of-bias/v2/sensitivity", rob)):
            with mock.patch.object(review_workflow, "connect", side_effect=locked_for_main):
                answer = self.client.post(base + route, json=body,
                                          headers=self.owner["headers"])
            self.assertEqual(503, answer.status_code, (route, answer.text))
            self.assertEqual(UNAVAILABLE, answer.json()["detail"], route)
        # With the library reachable again the same synthesis is served.
        self.assertEqual(200, self.client.post(base + "/runs", json=SPEC,
                                               headers=self.owner["headers"]).status_code)
