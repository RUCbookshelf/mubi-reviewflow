# -*- coding: utf-8 -*-
"""Route tests for the four analysis routes of the shared RoB family.

``custom_backend/rob_shared_api.py`` registers chart, sensitivity, one saved
run and its export. None of them had a test that went through HTTP. Every test
here calls the real app in server mode with real accounts, a real synthetic
team task and the real owner library. Assessments and consensus records are
created through their own routes. Nothing in the authorization, validation or
pooling path is replaced; the three patches that exist only time one event
(the task catalog changing while an analysis runs, a locked or missing
workflow state) and are scoped to the route under test.

Every refusal is pinned with its status and its ``message_key``, because the
page shows the dictionary sentence of that key.
"""
from __future__ import annotations

import gc
import os
import sqlite3
import sys
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import analysis_review_pending  # noqa: E402
from coscreen import analysis_storage  # noqa: E402
from coscreen import db as db_mod  # noqa: E402
from coscreen import review_analysis  # noqa: E402
from coscreen import review_workflow  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402
from custom_backend.main import _screener_db, _task_or_404, app  # noqa: E402

PASSWORD = "Shared-Routes!!"
VARIANT = "individually_randomized_parallel_group_assignment_effect"
STRATUM = ("A vs B", "Pain", "Week 12")
OTHER_STRATUM = ("A vs C", "Pain", "Week 12")
DOMAINS = ("randomization process", "deviations from intended interventions",
           "missing outcome data", "measurement of outcome",
           "selection of reported result")
SHARED_TYPE = "rob_v2_exclusion_sensitivity"
BASE = "/api/tasks/{task}/analysis/risk-of-bias/v2/shared"
CONSENSUS = {"kind": "consensus", "consensus_set_id": "CS-1"}
MEDIA = {
    "csv": "text/csv; charset=utf-8",
    "tex": "application/x-tex; charset=utf-8",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}
#: One low, two high: excluding "high" from the first three leaves one study.
OVERALL = {"S1": "low", "S2": "high", "S3": "high", "S5": "low", "S6": "low"}
#: What every result states about its direction; the pooler needs one answer.
DIRECTION = {"effect_direction": "first_vs_second"}


def _ref(result_id: int, version_id: int) -> dict:
    """One exact result version.

    ``effect_version_id`` is one counter for the whole library, not a per-result
    revision: the first version of the second result is 2. Tests read the real
    numbers from the library instead of assuming 1.
    """
    return {"result_id": result_id, "effect_version_id": version_id}


def _assessment(study_id: str, report_id: str, link: dict, overall: str = "low",
                not_recorded: str | None = None) -> dict:
    domains = {key: {"judgement": "low", "rationale": "r"} for key in DOMAINS}
    if not_recorded:
        domains[not_recorded] = {"status": "not_recorded"}
    return {
        "framework": "RoB 2", "tool_version": "2019-08-22", "variant": VARIANT,
        "study_id": study_id, "comparison": STRATUM[0], "outcome": STRATUM[1],
        "timepoint": STRATUM[2],
        "source": {"report_id": report_id, "locator": "p3"},
        "result_links": [{"result_id": link["result_id"],
                          "effect_version_id": str(link["effect_version_id"])}],
        "domains": domains,
        "overall": {"judgement": overall, "rationale": "ok"},
    }


def _selection(refs: list[dict], selector: dict = CONSENSUS, unit: str = "study") -> dict:
    return {"result_refs": [dict(ref) for ref in refs],
            "framework": "RoB 2", "tool_version": "2019-08-22", "variant": VARIANT,
            "selector": selector, "statistical_unit": unit}


def _sensitivity(refs: list[dict], selector: dict = CONSENSUS, **extra) -> dict:
    """The sensitivity body: the chart selection without its statistical unit.

    The route hands the body to a keyword-only function, so one unknown key
    (the chart's ``statistical_unit`` among them) is refused outright.
    """
    selection = _selection(refs, selector)
    del selection["statistical_unit"]
    return {**selection,
            "judgement_target": "overall", "exclude_judgements": ["low"],
            "model": "random", "ci_method": "normal", **extra}


def _reviewer(user: dict) -> dict:
    return {"kind": "reviewer", "reviewer_id": user["username"]}


def _asking_file() -> str:
    """File of the first caller that is neither this test nor the mock machinery."""
    frame = sys._getframe(1)
    while frame is not None:
        name = frame.f_code.co_filename.rsplit(os.sep, 1)[-1]
        if name not in ("mock.py", "test_218_rob_shared_routes.py"):
            return name
        frame = frame.f_back
    return ""


class SharedRobRoutesTests(unittest.TestCase):
    """One isolated data root; ``test_NN_`` keeps the later changes in order."""

    #: The run saved by the sensitivity test; every test gets a fresh instance.
    saved_run = None

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="rf_shared_rob_routes_")
        cls._root = Path(cls._tmp.name).resolve()

        def _cleanup_tmp_dir():
            gc.collect()
            cls._tmp.cleanup()

        cls.addClassCleanup(_cleanup_tmp_dir)
        cls._saved_data_env = os.environ.get("COBOOKSHELF_DATA_DIR")
        os.environ["COBOOKSHELF_DATA_DIR"] = str(cls._root)

        def _restore_data_env():
            if cls._saved_data_env is None:
                os.environ.pop("COBOOKSHELF_DATA_DIR", None)
            else:
                os.environ["COBOOKSHELF_DATA_DIR"] = cls._saved_data_env

        cls.addClassCleanup(_restore_data_env)
        cls._saved_mode = os.environ.get("REVIEWFLOW_MODE")
        os.environ["REVIEWFLOW_MODE"] = "server"

        def _restore_mode():
            if cls._saved_mode is None:
                os.environ.pop("REVIEWFLOW_MODE", None)
            else:
                os.environ["REVIEWFLOW_MODE"] = cls._saved_mode

        cls.addClassCleanup(_restore_mode)
        for patch in (mock.patch.object(main_mod, "DATA_DIR", cls._root),
                      mock.patch.object(app.state.review_workflow, "data_dir", cls._root)):
            patch.start()
            cls.addClassCleanup(patch.stop)
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.addClassCleanup(cls.client.__exit__, None, None, None)

        def _mkuser(name: str) -> dict:
            user = auth_mod.create_user(name, PASSWORD)
            return {**user, "headers": {"Authorization": "Bearer " + auth_mod.create_access_token(
                user["id"], user["username"])}}

        cls.owner = _mkuser("routes-owner@example.test")
        cls.coder_a = _mkuser("routes-coder-a@example.test")
        cls.coder_b = _mkuser("routes-coder-b@example.test")
        cls.reconciler = _mkuser("routes-reconciler@example.test")
        cls.outsider = _mkuser("routes-outsider@example.test")
        task = cls.client.post("/api/tasks", json={"name": "routes team"},
                               headers=cls.owner["headers"]).json()["task_id"]
        cls._task = task
        cls.shared = BASE.format(task=task)
        for member, role in ((cls.coder_a, "coder"), (cls.coder_b, "coder"),
                             (cls.reconciler, "reconciler")):
            invited = cls.client.post(
                f"/api/tasks/{task}/collaboration/invite",
                json={"username": member["username"], "role": role},
                headers=cls.owner["headers"])
            assert invited.status_code == 201, (member["username"], invited.text)
        cls.owner_db = _screener_db(_task_or_404(task), cls.owner["username"])
        cls._seed_library()
        cls._seed_assessments()

    # -- fixture ------------------------------------------------------------
    @classmethod
    def _seed_library(cls):
        db = cls.owner_db
        # Every result but S6 states its direction the same way. S6 was saved as
        # running opposite to the comparison, which the pooler always refuses.
        effects = {  # study: (estimate, SE, input data)
            "S1": (1.0, 0.2, DIRECTION),
            "S2": (2.0, 0.3, DIRECTION), "S3": (-0.5, 0.25, DIRECTION), "S4": (0.7, 0.2, DIRECTION),
            "S5": (1.2, 0.3, DIRECTION),
            "S6": (0.9, 0.2, {"effect_direction": "second_vs_first"}),
        }
        with closing(db_mod._connect(db)) as conn, conn:
            for index in range(1, 8):
                conn.execute("INSERT OR IGNORE INTO articles(zotero_key,title) VALUES (?,?)",
                             (f"Z{index}", f"Report {index}"))
        for study_id, (estimate, se, input_data) in effects.items():
            review_analysis.save_study(db, study_id, f"Study {study_id[1:]}", [f"Z{study_id[1:]}"])
            review_analysis.save_effect(db, study_id, *STRATUM, "MD", estimate, se,
                                        f"Z{study_id[1:]}", input_data)
        review_analysis.save_study(db, "S7", "Study 7", ["Z7"])
        review_analysis.save_effect(db, "S7", *OTHER_STRATUM, "MD", 0.3, 0.2, "Z7", DIRECTION)
        cls.result_of, cls.version_of = {}, {}
        with closing(db_mod._connect(db)) as conn:
            for study_id, result_id, version_id in conn.execute(
                    "SELECT study_id,result_id,effect_version_id FROM review_effect_versions "
                    "WHERE revision=1"):
                cls.result_of[study_id] = result_id
                cls.version_of[study_id] = version_id

    @classmethod
    def _seed_assessments(cls):
        cls.independent = {}
        for study_id in OVERALL:
            link = _ref(cls.result_of[study_id], cls.version_of[study_id])
            for coder in (cls.coder_a, cls.coder_b):
                cls.independent[study_id, coder["username"]] = cls._create(
                    coder, _assessment(study_id, f"Z{study_id[1:]}", link, OVERALL[study_id]))
        # Only the second coder assessed S4, and left one domain unrecorded.
        cls.independent["S4", cls.coder_b["username"]] = cls._create(
            cls.coder_b, _assessment("S4", "Z4", _ref(cls.result_of["S4"], cls.version_of["S4"]),
                                     not_recorded=DOMAINS[2]))
        # A repeated submission: the same coder now holds two records for S1.
        cls._create(cls.coder_a, _assessment(
            "S1", "Z1", _ref(cls.result_of["S1"], cls.version_of["S1"])))
        cls.consensus = {}
        for study_id in OVERALL:
            sources = [cls.independent[study_id, coder["username"]]["record_id"]
                       for coder in (cls.coder_a, cls.coder_b)]
            body = _assessment(study_id, f"Z{study_id[1:]}",
                               _ref(cls.result_of[study_id], cls.version_of[study_id]), OVERALL[study_id])
            body.update(record_kind="consensus", consensus_set_id=CONSENSUS["consensus_set_id"],
                        consensus_rationale="Compared side by side and agreed.")
            created = cls.client.post(f"{cls.shared}/consensus",
                                      json={"assessment": body, "source_record_ids": sources},
                                      headers=cls.reconciler["headers"])
            assert created.status_code == 201, created.text
            cls.consensus[study_id] = created.json()

    @classmethod
    def _create(cls, coder: dict, body: dict) -> dict:
        created = cls.client.post(cls.shared, json=body, headers=coder["headers"])
        assert created.status_code == 201, created.text
        return created.json()

    # -- helpers ------------------------------------------------------------
    def _post(self, path: str, user: dict, body: dict):
        return self.client.post(f"{self.shared}{path}", json=body, headers=user["headers"])

    def _get(self, path: str, user: dict):
        return self.client.get(f"{self.shared}{path}", headers=user["headers"])

    def _detail(self, resp):
        body = resp.json()
        return body.get("detail") if isinstance(body, dict) else body

    def _assert_refusal(self, resp, status: int, key: str):
        self.assertEqual(resp.status_code, status, resp.text)
        self.assertEqual(self._detail(resp)["message_key"], key, resp.text)

    def _refs(self, *studies: str) -> list[dict]:
        """The first saved version of each study's result."""
        return [_ref(self.result_of[study], self.version_of[study]) for study in studies]

    def _newest_version(self, study: str) -> int:
        """The newest saved version of ``study``; a second one is saved if needed.

        The consensus records all name version 1, so a later version of the same
        result no longer matches them.
        """
        with closing(db_mod._connect(self.owner_db)) as conn:
            versions = conn.execute(
                "SELECT effect_version_id FROM review_effect_versions WHERE result_id=? "
                "ORDER BY revision", (self.result_of[study],)).fetchall()
        if len(versions) == 1:
            review_analysis.save_effect(self.owner_db, study, *STRATUM, "MD", 1.4, 0.3,
                                        f"Z{study[1:]}", DIRECTION)
        with closing(db_mod._connect(self.owner_db)) as conn:
            return conn.execute(
                "SELECT effect_version_id FROM review_effect_versions WHERE result_id=? "
                "ORDER BY revision DESC LIMIT 1", (self.result_of[study],)).fetchone()[0]

    def _runs(self) -> list[str]:
        resp = self._get("/runs", self.reconciler)
        self.assertEqual(resp.status_code, 200, resp.text)
        return [run["run_id"] for run in resp.json()["runs"]]

    def _legacy_row(self):
        """A judgement the reconciler once saved with the old personal tool.

        It is bound to no result version. Saving the same judgement again
        changes nothing, so any test may call this.
        """
        review_analysis.save_rob(self.owner_db, "S1", STRATUM[1], STRATUM[2], "RoB 2",
                                 self.reconciler["username"],
                                 {key: {"judgement": "low", "rationale": "old"} for key in DOMAINS},
                                 "low", "Z1", comparison=STRATUM[0], overall_rationale="old tool")

    def _choose_role(self, user: dict, role: str):
        resp = self.client.put(
            f"/api/tasks/{self._task}/collaboration/business-role/{user['id']}",
            json={"business_role": role}, headers=self.owner["headers"])
        self.assertEqual(resp.status_code, 200, resp.text)

    # -- chart --------------------------------------------------------------
    def test_01_chart_for_reconciler_carries_rows_distributions_pending_and_robvis(self):
        resp = self._post("/chart", self.reconciler, _selection(self._refs("S1", "S2", "S3", "S5")))
        self.assertEqual(resp.status_code, 200, resp.text)
        chart = resp.json()
        self.assertEqual(set(chart), {"schema_version", "mapping", "selection", "rows",
                                      "distributions", "pending_reconciliation", "robvis_interchange"})
        self.assertEqual(chart["schema_version"], "reviewflow.rob-chart/1")
        self.assertEqual([row["study_id"] for row in chart["rows"]], ["S1", "S2", "S3", "S5"])
        self.assertEqual([row["overall"]["judgement"] for row in chart["rows"]],
                         ["low", "high", "high", "low"])
        for row in chart["rows"]:
            self.assertEqual((row["consensus_set_id"], row["reviewer_id"]), ("CS-1", None))
            self.assertEqual(row["assessment_status"], "recorded")
            self.assertEqual(tuple(row["domains"]), DOMAINS)
        self.assertEqual(chart["selection"]["statistical_unit"], "study")
        self.assertEqual(chart["distributions"]["statistical_unit"], "study")
        self.assertEqual(chart["distributions"]["overall"]["counts"], {"low": 2, "high": 2})
        self.assertEqual(chart["distributions"]["n_unassessed_results"], 0)
        self.assertEqual(chart["pending_reconciliation"], [])
        robvis = chart["robvis_interchange"]["risk_of_bias"]
        self.assertEqual(robvis["tool"], "ROB2")
        self.assertTrue(robvis["direct_import_possible"])
        self.assertEqual(robvis["limitations"], [])
        self.assertEqual([row["Study"] for row in robvis["rows"]], ["S1", "S2", "S3", "S5"])
        self.assertEqual([row["Overall"] for row in robvis["rows"]],
                         ["Low", "High", "High", "Low"])
        self.assertEqual(chart["robvis_interchange"]["format"], "reviewflow.robvis-interchange/1")

    def test_02_chart_permissions(self):
        body = _selection(self._refs("S1", "S2"))
        self._assert_refusal(self._post("/chart", self.coder_a, body), 403,
                             "analysis.rob.rob_access_denied")
        self.assertEqual(self._post("/chart", self.outsider, body).status_code, 403)
        self.assertEqual(self._post("/chart", self.reconciler, body).status_code, 200)
        # The owner reads whatever business role the owner holds.
        self.assertEqual(self._post("/chart", self.owner, body).status_code, 200)
        self._choose_role(self.owner, "coder")
        owner = self._post("/chart", self.owner, body)
        self.assertEqual(owner.status_code, 200, owner.text)
        self.assertEqual(len(owner.json()["rows"]), 2)

    def test_03_chart_rejects_mixed_strata_and_missing_versions(self):
        self._assert_refusal(
            self._post("/chart", self.reconciler,
                       _selection(self._refs("S1", "S7"))), 400, "analysis.rob.mixed_result_strata")
        body = _selection(self._refs("S1"))
        body["result_refs"][0]["effect_version_id"] = 99
        self._assert_refusal(self._post("/chart", self.reconciler, body), 400,
                             "analysis.rob.effect_version_unavailable")

    def test_04_same_study_twice_by_study_is_refused_and_by_record_is_charted(self):
        selector = _reviewer(self.coder_a)
        resp = self._post("/chart", self.reconciler, _selection(self._refs("S1"), selector))
        self._assert_refusal(resp, 400, "analysis.rob.ambiguous_study_unit")
        self.assertEqual(self._detail(resp)["params"]["study_ids"], ["S1"])
        resp = self._post("/chart", self.reconciler,
                          _selection(self._refs("S1"), selector, unit="assessment_record"))
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertEqual([row["study_id"] for row in resp.json()["rows"]], ["S1", "S1"])
        self.assertFalse(resp.json()["robvis_interchange"]["risk_of_bias"]["direct_import_possible"])

    def test_05_chart_lists_what_cannot_be_charted(self):
        # A judgement made in the old personal tool is bound to no result version.
        self._legacy_row()
        chart = self._post("/chart", self.reconciler, _selection(self._refs("S1"), _reviewer(self.reconciler)))
        self.assertEqual(chart.status_code, 200, chart.text)
        self.assertEqual(chart.json()["rows"][0]["assessment_status"], "not_recorded")
        self.assertEqual([(item["reason"], item["study_id"])
                          for item in chart.json()["pending_reconciliation"]],
                         [("legacy_result_unbound", "S1")])
        # The consensus of S5 names version 1; asking for a later version does not match it.
        version = self._newest_version("S5")
        chart = self._post("/chart", self.reconciler,
                           {**_selection(self._refs("S5")),
                            "result_refs": [_ref(self.result_of["S5"], version)]})
        self.assertEqual(chart.status_code, 200, chart.text)
        self.assertEqual([(item["reason"], item["study_id"])
                          for item in chart.json()["pending_reconciliation"]],
                         [("result_version_mismatch", "S5")])
        self.assertEqual(chart.json()["distributions"]["n_unassessed_results"], 1)
        # Naming version 1 still charts the consensus.
        self.assertEqual(len(self._post("/chart", self.reconciler,
                                        _selection(self._refs("S5"))).json()["rows"]), 1)

    # -- sensitivity --------------------------------------------------------
    def test_06_sensitivity_saves_a_run_and_returns_its_number(self):
        resp = self._post("/sensitivity", self.reconciler,
                          _sensitivity(self._refs("S1", "S2", "S3", "S5")))
        self.assertEqual(resp.status_code, 200, resp.text)
        saved = resp.json()
        self.assertEqual(set(saved), {"run_id", "specification", "input_snapshot", "result"})
        self.assertEqual(str(uuid.UUID(saved["run_id"])), saved["run_id"])
        self.assertEqual(saved["specification"]["analysis_type"], SHARED_TYPE)
        result = saved["result"]
        self.assertEqual(result["all_studies"]["n_studies"], 4)
        # S1 and S5 were judged "low"; they leave, S2 and S3 stay.
        self.assertEqual(result["exclusion_sensitivity"]["n_studies"], 2)
        self.assertEqual(result["exclusion_sensitivity"]["excluded_study_ids"], ["S1", "S5"])
        self.assertEqual(result["exclusion_sensitivity"]["included_study_ids"], ["S2", "S3"])
        self.assertEqual(result["reconciliation"]["status"], "complete")
        # Pooling reasons exist only on the pooling-failure refusal.
        self.assertNotIn("reasons", saved)
        self.assertNotIn("reasons", result)
        self.assertIn(saved["run_id"], self._runs())
        SharedRobRoutesTests.saved_run = saved["run_id"]

    def test_07_sensitivity_is_for_reconciler_and_owner_only(self):
        body = _sensitivity(self._refs("S1", "S2", "S3"))
        self._assert_refusal(self._post("/sensitivity", self.coder_b, body), 403,
                             "analysis.rob.rob_access_denied")
        self.assertEqual(self._post("/sensitivity", self.outsider, body).status_code, 403)
        before = len(self._runs())
        # The owner reads everything whatever business role the owner holds.
        owner = self._post("/sensitivity", self.owner, body)
        self.assertEqual(owner.status_code, 200, owner.text)
        self.assertEqual(len(self._runs()), before + 1)

    def test_08_sensitivity_fails_closed_with_its_policy_codes(self):
        policy = {"missing_assessment": "error", "ambiguous_assessment": "error",
                  "pending_reconciliation": "error", "not_recorded_target": "error"}
        # S4 has no assessment by the first coder; S2 has, so only S4 is missing.
        resp = self._post("/sensitivity", self.reconciler,
                          _sensitivity(self._refs("S2", "S4"), _reviewer(self.coder_a)))
        self._assert_refusal(resp, 400, "analysis.rob.assessment_missing")
        self.assertEqual(self._detail(resp)["params"]["policy"], policy)
        self.assertEqual(self._detail(resp)["params"]["missing_result_refs"],
                         self._refs("S4"))
        self.assertEqual(self._detail(resp)["params"]["ambiguous"], [])
        # The first coder holds two records for S1.
        resp = self._post("/sensitivity", self.reconciler,
                          _sensitivity(self._refs("S1", "S2"), _reviewer(self.coder_a)))
        self._assert_refusal(resp, 400, "analysis.rob.assessment_ambiguous")
        ambiguous = self._detail(resp)["params"]["ambiguous"]
        self.assertEqual(len(ambiguous), 1)
        self.assertEqual(len(ambiguous[0]["record_ids"]), 2)
        # The consensus of S5 names version 1, not a later version of the result.
        # S2 comes along: one result alone is too few to analyse at all.
        resp = self._post("/sensitivity", self.reconciler,
                          {**_sensitivity(self._refs("S5", "S2")),
                           "result_refs": [_ref(self.result_of["S5"], self._newest_version("S5")),
                                           *self._refs("S2")]})
        self._assert_refusal(resp, 400, "analysis.rob.pending_reconciliation")
        pending = self._detail(resp)["params"]["pending"]
        self.assertEqual([(item["reason"], item["study_id"]) for item in pending],
                         [("result_version_mismatch", "S5")])
        # The second coder left one domain of S4 unrecorded.
        resp = self._post("/sensitivity", self.reconciler,
                          _sensitivity(self._refs("S3", "S4"), _reviewer(self.coder_b),
                                       judgement_target=DOMAINS[2], exclude_judgements=["low"]))
        self._assert_refusal(resp, 400, "analysis.rob.judgement_not_recorded")
        self.assertEqual(self._detail(resp)["params"]["judgement_target"], DOMAINS[2])
        self.assertEqual(self._detail(resp)["params"]["policy"], "error")
        # A judgement from the old personal tool stops that person's view outright.
        self._legacy_row()
        resp = self._post("/sensitivity", self.reconciler,
                          _sensitivity(self._refs("S1", "S2"), _reviewer(self.reconciler)))
        self._assert_refusal(resp, 400, "analysis.rob.pending_reconciliation")
        self.assertEqual([item["reason"] for item in self._detail(resp)["params"]["pending"]],
                         ["legacy_result_unbound"])

    def test_09_sensitivity_refuses_when_too_few_studies_remain(self):
        resp = self._post("/sensitivity", self.reconciler,
                          _sensitivity(self._refs("S1", "S2", "S3"), exclude_judgements=["high"]))
        self._assert_refusal(resp, 400, "analysis.rob.too_few_studies_after_exclusion")
        self.assertEqual(self._detail(resp)["params"]["included_study_ids"], ["S1"])

    def test_10_sensitivity_reports_a_pooling_failure(self):
        # S6 was saved as running opposite to the comparison; the pooler refuses it.
        # Nothing is excluded here, so the run gets as far as pooling.
        resp = self._post("/sensitivity", self.reconciler,
                          _sensitivity(self._refs("S1", "S6"), exclude_judgements=["high"]))
        self._assert_refusal(resp, 400, "analysis.rob.synthesis_failed")
        params = self._detail(resp)["params"]
        self.assertEqual(params["model"], "random")
        self.assertEqual(params["ci_method"], "normal")
        self.assertEqual(params["measure"], "MD")
        # The pooler's own verdict travels with the answer, verbatim: which
        # studies conflict and why.
        self.assertEqual(len(params["reasons"]), 1)
        self.assertEqual(params["reasons"][0]["type"], "direction_conflict")
        self.assertEqual(params["reasons"][0]["studies"], ["S6"])
        self.assertTrue(params["reasons"][0]["detail"])

    def test_11_sensitivity_rejects_wrong_request_shapes(self):
        unknown = self._post("/sensitivity", self.reconciler,
                             _sensitivity(self._refs("S1", "S2"), surprise=True))
        self._assert_refusal(unknown, 400, "analysis.rob.invalid_sensitivity_request")
        for change, key in (({"judgement_target": 5}, "analysis.rob.invalid_judgement_target"),
                            ({"result_refs": "everything"}, "analysis.rob.result_selection_required"),
                            ({"selector": {"kind": "team"}}, "analysis.rob.invalid_assessor_selector"),
                            ({"exclude_judgements": "high"}, "analysis.rob.invalid_excluded_judgements"),
                            ({"model": "bayes"}, "analysis.rob.unsupported_synthesis_options")):
            resp = self._post("/sensitivity", self.reconciler,
                              _sensitivity(self._refs("S1", "S2"), **change))
            self._assert_refusal(resp, 400, key)
        # A body that is not an object never reaches the route.
        resp = self.client.post(f"{self.shared}/sensitivity", json=[1, 2],
                                headers=self.reconciler["headers"])
        self.assertEqual(resp.status_code, 422, resp.text)

    def test_12_task_catalog_change_during_analysis_is_409(self):
        real = analysis_review_pending.run_connection

        def catalog_changes_first(*args, **kwargs):
            review_workflow.bump_catalog_revision(self.owner_db)
            return real(*args, **kwargs)

        before = len(self._runs())
        with mock.patch.object(analysis_review_pending, "run_connection",
                               side_effect=catalog_changes_first):
            resp = self._post("/sensitivity", self.reconciler,
                              _sensitivity(self._refs("S1", "S2", "S3")))
        self.assertEqual(resp.status_code, 409, resp.text)
        self.assertEqual(self._detail(resp)["error_code"], "analysis_source_changed")
        self.assertEqual(self._detail(resp)["message_key"], "analysis_source_changed")
        self.assertEqual(self._detail(resp)["message"], "task facts changed during analysis")
        # Nothing was saved for the refused analysis.
        self.assertEqual(len(self._runs()), before)
        # Once the catalog stands still the same request succeeds.
        self.assertEqual(self._post("/sensitivity", self.reconciler,
                                    _sensitivity(self._refs("S1", "S2", "S3"))).status_code, 200)

    def test_13_unreadable_review_state_is_a_retryable_503(self):
        body = _sensitivity(self._refs("S1", "S2", "S3"))
        real = review_workflow.connect

        def locked_for_this_route(db, **kwargs):
            if _asking_file() == "rob_shared_api.py":
                raise sqlite3.OperationalError("database is locked")
            return real(db, **kwargs)

        with mock.patch.object(review_workflow, "connect", side_effect=locked_for_this_route):
            resp = self._post("/sensitivity", self.reconciler, body)
        self.assertEqual(resp.status_code, 503, resp.text)
        self.assertEqual(self._detail(resp)["error_code"], "analysis_review_state_unavailable")
        self.assertEqual(self._detail(resp)["message_key"], "analysis_review_state_unavailable")
        self.assertEqual(self._detail(resp)["message"], "Analysis source state is unavailable")
        # A library without its workflow state row cannot be fenced either.
        with closing(db_mod._connect(self.owner_db)) as conn, conn:
            state = conn.execute("SELECT * FROM workflow_state WHERE singleton=1").fetchone()
            conn.execute("DELETE FROM workflow_state WHERE singleton=1")
        try:
            resp = self._post("/sensitivity", self.reconciler, body)
            self.assertEqual(resp.status_code, 503, resp.text)
            self.assertEqual(self._detail(resp)["error_code"], "analysis_review_state_unavailable")
            self.assertEqual(self._detail(resp)["message_key"], "analysis_review_state_unavailable")
        finally:
            with closing(db_mod._connect(self.owner_db)) as conn, conn:
                conn.execute("INSERT INTO workflow_state VALUES (?,?,?,?,?,?)", state)

    # -- one saved run ------------------------------------------------------
    def test_14_one_run_is_read_only_when_it_is_a_shared_sensitivity_run(self):
        run_id = self.saved_run or self._runs()[0]
        resp = self._get(f"/runs/{run_id}", self.reconciler)
        self.assertEqual(resp.status_code, 200, resp.text)
        run = resp.json()
        self.assertEqual(run["run_id"], run_id)
        self.assertEqual(run["specification"]["analysis_type"], SHARED_TYPE)
        for key in ("created_at", "software_version", "input_snapshot", "result"):
            self.assertIn(key, run)
        self.assertIn("review_status", run)
        self._assert_refusal(self._get(f"/runs/{run_id}", self.coder_a), 403,
                             "analysis.rob.rob_access_denied")
        self.assertEqual(self._get(f"/runs/{run_id}", self.outsider).status_code, 403)
        self.assertEqual(self._get(f"/runs/{run_id}", self.owner).status_code, 200)
        self._assert_refusal(self._get(f"/runs/{uuid.uuid4()}", self.reconciler), 404,
                             "analysis.rob.analysis_run_not_found")
        # Another kind of analysis, saved in the same library, is not served here.
        with closing(db_mod._connect(self.owner_db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            other = analysis_storage.save_analysis_run(
                conn, {"analysis_type": "synthesis", "comparison": STRATUM[0],
                       "outcome": STRATUM[1], "timepoint": STRATUM[2], "model": "random"},
                {}, {}, "test")
        self._assert_refusal(self._get(f"/runs/{other}", self.reconciler), 404,
                             "analysis.rob.analysis_run_not_found")
        self.assertNotIn(other, self._runs())

    # -- export -------------------------------------------------------------
    def test_15_export_serves_four_formats_of_a_shared_run(self):
        run_id = self.saved_run or self._runs()[0]
        for fmt, media in MEDIA.items():
            resp = self._get(f"/runs/{run_id}/export?format={fmt}", self.reconciler)
            self.assertEqual(resp.status_code, 200, (fmt, resp.text[:300]))
            self.assertEqual(resp.headers["content-type"].split(";")[0], media.split(";")[0], fmt)
            self.assertEqual(resp.headers["content-disposition"],
                             f"attachment; filename=reviewflow_run_{run_id}.{fmt}")
            self.assertTrue(resp.content, fmt)
        csv = self._get(f"/runs/{run_id}/export?format=csv", self.reconciler)
        self.assertEqual(csv.content[:3], b"\xef\xbb\xbf")
        self.assertIn(b"rob_v2_exclusion_sensitivity", csv.content)
        tex = self._get(f"/runs/{run_id}/export?format=tex", self.reconciler)
        self.assertIn(b"\\begin{document}", tex.content)
        docx = self._get(f"/runs/{run_id}/export?format=docx", self.reconciler)
        pptx = self._get(f"/runs/{run_id}/export?format=pptx", self.reconciler)
        self.assertEqual(docx.content[:2], b"PK")
        self.assertEqual(pptx.content[:2], b"PK")

    def test_16_export_rejects_other_formats_and_coders(self):
        run_id = self.saved_run or self._runs()[0]
        for fmt in ("pdf", "json", "CSV", ""):
            resp = self.client.get(f"{self.shared}/runs/{run_id}/export",
                                   headers=self.reconciler["headers"], params={"format": fmt})
            self._assert_refusal(resp, 400, "analysis.rob.invalid_export_format")
        missing = self.client.get(f"{self.shared}/runs/{run_id}/export",
                                  headers=self.reconciler["headers"])
        self.assertEqual(missing.status_code, 422, missing.text)
        self._assert_refusal(
            self._get(f"/runs/{run_id}/export?format=csv", self.coder_b), 403,
            "analysis.rob.rob_access_denied")
        self.assertEqual(
            self._get(f"/runs/{run_id}/export?format=csv", self.outsider).status_code, 403)
        self._assert_refusal(
            self._get(f"/runs/{uuid.uuid4()}/export?format=csv", self.reconciler), 404,
            "analysis.rob.analysis_run_not_found")

    def test_17_chart_should_refuse_a_fractional_result_reference(self):
        """A result number with a fraction is not a reference.

        The chart route used to convert references with ``int()``, so ``1.9``
        silently became result 1. Only a real integer passes now.
        """
        body = _selection(self._refs("S1", "S2"))
        body["result_refs"][0]["result_id"] = self.result_of["S1"] + 0.9
        resp = self._post("/chart", self.reconciler, body)
        self._assert_refusal(resp, 400, "analysis.rob.invalid_result_ref")

    def test_19_chart_should_refuse_a_boolean_result_reference(self):
        """``true`` is not a result number; it used to chart result 1."""
        body = _selection(self._refs("S1", "S2"))
        body["result_refs"][0]["result_id"] = True
        resp = self._post("/chart", self.reconciler, body)
        self._assert_refusal(resp, 400, "analysis.rob.invalid_result_ref")

    def test_20_chart_should_refuse_a_string_result_reference(self):
        """A digit string is not a stored result number either."""
        body = _selection(self._refs("S1", "S2"))
        body["result_refs"][0]["result_id"] = str(self.result_of["S1"])
        resp = self._post("/chart", self.reconciler, body)
        self._assert_refusal(resp, 400, "analysis.rob.invalid_result_ref")

    def test_18_chart_rejects_wrong_request_shapes(self):
        # A missing option is answered by its bare name and nothing else.
        for field in ("framework", "tool_version", "variant", "selector", "statistical_unit"):
            body = _selection(self._refs("S1", "S2"))
            del body[field]
            resp = self._post("/chart", self.reconciler, body)
            self._assert_refusal(resp, 400, "analysis.rob.invalid_chart_request")
            self.assertEqual(self._detail(resp)["params"], {})
            self.assertIn(field, self._detail(resp)["message"])
        resp = self._post("/chart", self.reconciler, {**_selection(self._refs("S1")),
                                                      "result_refs": "everything"})
        self._assert_refusal(resp, 400, "analysis.rob.result_selection_required")
        resp = self._post("/chart", self.reconciler, {**_selection(self._refs("S1")),
                                                      "result_refs": [{}]})
        self._assert_refusal(resp, 400, "analysis.rob.invalid_result_ref")


if __name__ == "__main__":
    unittest.main()
