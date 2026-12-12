# -*- coding: utf-8 -*-
"""Route tests for the read-only routes of the shared RoB family.

Each route lives in ``custom_backend/rob_shared_api.py`` and is exercised
through the real FastAPI app in server mode: real accounts, a real synthetic
team task, real collaboration roles and the real owner library. Nothing in the
authorization or storage path is replaced; the only patches wrap calls to count
them or make one read fail.

What is pinned here:

- who may call each route (coder, reconciler, task owner, outsider, a member
  whose role is unresolved, an old task without a registered owner);
- the catalog lists only studies that have a saved result, groups every saved
  result version by comparison, outcome and time point, and marks the newest
  revision of each result as current;
- a coder gets the number of assessors but never their names;
- one request does not open the owner library once per row;
- an unreadable state is a retryable 503, never an empty or partial catalog.
- the run list carries only the shared RoB sensitivity analyses and pages
  through them without gaps or repeats.
"""
from __future__ import annotations

import gc
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import analysis_storage  # noqa: E402
from coscreen import db as db_mod  # noqa: E402
from coscreen import review_analysis  # noqa: E402
from coscreen import review_corrections  # noqa: E402
from coscreen import task_collaboration as collaboration_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402
from custom_backend import rob_shared_api  # noqa: E402
from custom_backend.main import _screener_db, _task_or_404, app  # noqa: E402

PASSWORD = "Catalog-Roles!!"
VARIANT = "individually_randomized_parallel_group_assignment_effect"
STRATUM = ("A vs B", "Pain", "Week 12")
OTHER_STRATUM = ("A vs C", "Pain", "Week 12")
DOMAINS = ("randomization process", "deviations from intended interventions",
           "missing outcome data", "measurement of outcome",
           "selection of reported result")
SHARED_TYPE = "rob_v2_exclusion_sensitivity"
CATALOG = "/analysis/risk-of-bias/v2/shared/catalog"
RUNS = "/analysis/risk-of-bias/v2/shared/runs"


def _assessment(study_id: str, stratum: tuple, report_id: str, link: dict,
                overall: str = "low") -> dict:
    return {
        "framework": "RoB 2", "tool_version": "2019-08-22", "variant": VARIANT,
        "study_id": study_id, "comparison": stratum[0], "outcome": stratum[1],
        "timepoint": stratum[2],
        "source": {"report_id": report_id, "locator": "p3"},
        "result_links": [{"result_id": link["result_id"],
                          "effect_version_id": str(link["effect_version_id"])}],
        "domains": {key: {"judgement": "low", "rationale": "r"} for key in DOMAINS},
        "overall": {"judgement": overall, "rationale": "ok"},
    }


def _specification(result_ids: list[int], **extra) -> dict:
    return {
        "analysis_type": SHARED_TYPE, "algorithm_version": "legacy_inverse_variance_v1",
        "result_refs": [{"result_id": result_id, "effect_version_id": 1}
                        for result_id in result_ids],
        "framework": "RoB 2", "tool_version": "2019-08-22", "variant": VARIANT,
        "selector": {"kind": "consensus", "consensus_set_id": "CS-1"},
        "judgement_target": "overall", "exclude_judgements": ["high"],
        "model": "random", "ci_method": "normal", **extra,
    }


def _strings(value) -> set:
    """Every string anywhere in a JSON answer."""
    if isinstance(value, str):
        return {value}
    if isinstance(value, dict):
        return set().union(*(_strings(item) for item in value.values())) if value else set()
    if isinstance(value, list):
        return set().union(*(_strings(item) for item in value)) if value else set()
    return set()


def _user_ids(value, path=()) -> dict:
    """Every ``user_id`` slot in a JSON answer, keyed by where it sits."""
    if isinstance(value, dict):
        found = {}
        for key, item in value.items():
            if key == "user_id":
                found[path + (key,)] = item
            else:
                found.update(_user_ids(item, path + (key,)))
        return found
    if isinstance(value, list):
        found = {}
        for index, item in enumerate(value):
            found.update(_user_ids(item, path + (index,)))
        return found
    return {}


def _save_run(owner_db: Path, specification: dict) -> str:
    with closing(db_mod._connect(owner_db)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        return analysis_storage.save_analysis_run(conn, specification, {}, {}, "test")


def _unreadable_library(effect: Exception):
    """Make only the shared RoB routes' own library read fail.

    The host resolves the owner library before the route body runs; replacing
    the database module everywhere would fail that resolver instead and test
    the host's error rather than the route's.
    """
    return mock.patch.object(rob_shared_api, "db", SimpleNamespace(
        _connect=mock.Mock(side_effect=effect)))


class SharedRobCatalogTests(unittest.TestCase):
    """One isolated data root; ``test_NN_`` keeps the role changes in order."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="rf_shared_rob_catalog_")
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
        assert Path(main_mod.DATA_DIR).resolve() == cls._root.resolve()

        def _mkuser(name: str) -> dict:
            user = auth_mod.create_user(name, PASSWORD)
            return {**user, "headers": {"Authorization": "Bearer " + auth_mod.create_access_token(
                user["id"], user["username"])}}

        cls.owner = _mkuser("catalog-owner@example.test")
        cls.coder_a = _mkuser("catalog-coder-a@example.test")
        cls.coder_b = _mkuser("catalog-coder-b@example.test")
        cls.reconciler = _mkuser("catalog-reconciler@example.test")
        cls.outsider = _mkuser("catalog-outsider@example.test")
        cls.unresolved = _mkuser("catalog-unresolved@example.test")
        cls.team = cls.client.post("/api/tasks", json={"name": "catalog team"},
                                   headers=cls.owner["headers"]).json()["task_id"]
        cls.personal = cls.client.post("/api/tasks", json={"name": "catalog personal"},
                                       headers=cls.owner["headers"]).json()["task_id"]
        cls.legacy = cls.client.post("/api/tasks", json={"name": "catalog legacy"},
                                     headers=cls.owner["headers"]).json()["task_id"]
        # An old task: its directory has a collaboration store with no owner row.
        with closing(sqlite3.connect(str(
                _task_or_404(cls.legacy).dir / collaboration_mod.DB_FILENAME))) as conn:
            conn.execute("DELETE FROM collaboration_task")
            conn.commit()
        for member, role in ((cls.coder_a, "coder"), (cls.coder_b, "coder"),
                             (cls.reconciler, "reconciler"), (cls.unresolved, "coder")):
            invited = cls.client.post(
                f"/api/tasks/{cls.team}/collaboration/invite",
                json={"username": member["username"], "role": role},
                headers=cls.owner["headers"])
            assert invited.status_code == 201, (member["username"], invited.text)
        # Two grants and no choice: this member holds no single effective role.
        granted = cls.client.post(
            f"/api/tasks/{cls.team}/collaboration/invite",
            json={"username": cls.unresolved["username"], "role": "reconciler"},
            headers=cls.owner["headers"])
        assert granted.status_code == 201, granted.text
        cls.owner_db = _screener_db(_task_or_404(cls.team), cls.owner["username"])
        cls._seed_library()
        cls.shared_runs = cls._seed_runs()

    @classmethod
    def _seed_library(cls):
        db = cls.owner_db
        reports = (("Z1", "Report One"), ("Z2", "Report Two"), ("Z2B", "Report Two B"),
                   ("Z3", "Report Three"), ("Z4", "Report Four"), ("Z5", "Report Five"))
        with closing(db_mod._connect(db)) as conn, conn:
            for key, title in reports:
                conn.execute("INSERT OR IGNORE INTO articles(zotero_key,title) VALUES (?,?)",
                             (key, title))
        for study_id, label, keys in (("S1", "Study One", ["Z1"]),
                                      ("S2", "Study Two", ["Z2", "Z2B"]),
                                      ("S3", "Study Three", ["Z3"]),
                                      ("S4", "Study Four", ["Z4"]),
                                      ("S5", "Study Five", ["Z5"])):
            review_analysis.save_study(db, study_id, label, keys)
        review_analysis.save_effect(db, "S1", *STRATUM, "SMD", 0.5, 0.1, "Z1")
        # Saving the same result again stores a second, newer version.
        review_analysis.save_effect(db, "S2", *STRATUM, "MD", 2.0, 0.3, "Z2")
        review_analysis.save_effect(db, "S2", *STRATUM, "MD", 2.5, 0.3, "Z2")
        review_analysis.save_effect(db, "S3", *STRATUM, "SMD", -0.2, 0.15, "Z3")
        review_analysis.save_effect(db, "S4", *OTHER_STRATUM, "SMD", 0.1, 0.2, "Z4")
        with closing(db_mod._connect(db)) as conn:
            cls.result_of = dict(conn.execute("SELECT study_id,result_id FROM review_effects"))

    # -- helpers -----------------------------------------------------------
    def _get(self, path: str, user: dict | None = None, **params):
        headers = user["headers"] if user else {}
        return self.client.get(f"/api/tasks/{self.team}{path}", headers=headers, params=params)

    def _detail(self, resp):
        body = resp.json()
        return body.get("detail") if isinstance(body, dict) else body

    def _catalog(self, user: dict) -> dict:
        resp = self._get(CATALOG, user)
        assert resp.status_code == 200, resp.text
        return resp.json()

    def _choose_role(self, user: dict, role: str):
        resp = self.client.put(
            f"/api/tasks/{self.team}/collaboration/business-role/{user['id']}",
            json={"business_role": role}, headers=self.owner["headers"])
        assert resp.status_code == 200, resp.text

    # -- 01 coder ----------------------------------------------------------
    def test_01_coder_sees_every_choice_but_no_assessor_name(self):
        body = self._catalog(self.coder_a)
        self.assertEqual(body["me"], {
            "user_id": self.coder_a["id"], "username": self.coder_a["username"],
            "is_owner": False, "can_submit": True, "can_reconcile": False})
        self.assertEqual(body["required_assessors"], 2)
        self.assertEqual(body["assessor_count"], 2)
        self.assertEqual(body["assessors"], [])
        # No string in a coder's answer names anybody else, and the caller is
        # the only person the answer carries an account number for.
        hidden = {self.coder_b["username"], self.reconciler["username"],
                  self.owner["username"], self.unresolved["username"]}
        self.assertEqual(hidden & set(_strings(body)), set())
        self.assertEqual(_user_ids(body), {("me", "user_id"): self.coder_a["id"]})
        self.assertEqual({stratum["comparison"] for stratum in body["strata"]},
                         {STRATUM[0], OTHER_STRATUM[0]})
        self.assertEqual(sorted(study["study_id"] for study in body["studies"]),
                         ["S1", "S2", "S3", "S4"])
        self.assertEqual(self.client.get(
            f"/api/tasks/{self.team}{CATALOG}",
            headers=self.coder_b["headers"]).json()["assessors"], [])

    # -- 02 reconciler and owner -------------------------------------------
    def test_02_reconciler_sees_the_assessor_names(self):
        body = self._catalog(self.reconciler)
        self.assertEqual(body["me"], {
            "user_id": self.reconciler["id"], "username": self.reconciler["username"],
            "is_owner": False, "can_submit": False, "can_reconcile": True})
        self.assertEqual(body["assessor_count"], 2)
        self.assertEqual(body["assessors"], [
            {"user_id": self.coder_a["id"], "username": self.coder_a["username"]},
            {"user_id": self.coder_b["id"], "username": self.coder_b["username"]}])

    def test_03_owner_flags_follow_the_owner_role(self):
        # No business role chosen yet: the owner reads everything, writes nothing.
        body = self._catalog(self.owner)
        self.assertEqual(body["me"], {
            "user_id": self.owner["id"], "username": self.owner["username"],
            "is_owner": True, "can_submit": False, "can_reconcile": True})
        self.assertEqual(body["assessor_count"], 2)
        self.assertEqual([row["username"] for row in body["assessors"]],
                         [self.coder_a["username"], self.coder_b["username"]])
        self._choose_role(self.owner, "coder")
        body = self._catalog(self.owner)
        self.assertEqual((body["me"]["can_submit"], body["me"]["can_reconcile"]),
                         (True, True))
        # An owner who assesses is an assessor like any other.
        self.assertEqual(body["assessor_count"], 3)
        self.assertIn({"user_id": self.owner["id"], "username": self.owner["username"]},
                      body["assessors"])
        self.assertEqual(self._catalog(self.coder_a)["assessor_count"], 3)
        self._choose_role(self.owner, "reconciler")
        body = self._catalog(self.owner)
        self.assertEqual((body["me"]["can_submit"], body["me"]["can_reconcile"]),
                         (False, True))
        self.assertEqual(body["assessor_count"], 2)

    # -- 04 shape -----------------------------------------------------------
    def test_04_strata_carry_every_version_and_mark_the_current_one(self):
        body = self._catalog(self.reconciler)
        strata = body["strata"]
        self.assertEqual([(s["comparison"], s["outcome"], s["timepoint"]) for s in strata],
                         [STRATUM, OTHER_STRATUM])
        main, other = strata
        self.assertEqual([item["study_id"] for item in main["results"]], ["S1", "S2", "S2", "S3"])
        self.assertEqual([item["result_id"] for item in other["results"]],
                         [self.result_of["S4"]])
        for stratum in strata:
            for item in stratum["results"]:
                self.assertEqual(set(item), {"result_id", "study_id", "effect_version_id",
                                             "revision", "measure", "selected", "is_current"})
                self.assertTrue(item["selected"])
        self.assertEqual([item["measure"] for item in main["results"]], ["SMD", "MD", "MD", "SMD"])
        old, new = main["results"][1], main["results"][2]
        self.assertEqual((old["result_id"], new["result_id"]), (self.result_of["S2"],) * 2)
        self.assertEqual((old["revision"], new["revision"]), (1, 2))
        self.assertLess(old["effect_version_id"], new["effect_version_id"])
        self.assertEqual((old["is_current"], new["is_current"]), (False, True))
        # Exactly one current version per result, and it is the highest revision.
        current = {}
        for stratum in strata:
            for item in stratum["results"]:
                if item["is_current"]:
                    current.setdefault(item["result_id"], []).append(item)
        self.assertEqual(sorted(current), sorted(self.result_of.values()))
        for result_id, items in current.items():
            self.assertEqual(len(items), 1)
            with closing(db_mod._connect(self.owner_db)) as conn:
                top = conn.execute(
                    "SELECT effect_version_id,revision FROM review_effect_versions "
                    "WHERE result_id=? ORDER BY revision DESC LIMIT 1", (result_id,)).fetchone()
            self.assertEqual((items[0]["effect_version_id"], items[0]["revision"]), tuple(top))
        # The version called current holds the value the stored result now has.
        with closing(db_mod._connect(self.owner_db)) as conn:
            estimate = conn.execute(
                "SELECT estimate FROM review_effect_versions WHERE effect_version_id=?",
                (new["effect_version_id"],)).fetchone()[0]
        self.assertEqual(estimate, 2.5)

    def test_05_only_studies_with_results_are_listed_with_live_reports(self):
        body = self._catalog(self.reconciler)
        studies = body["studies"]
        self.assertEqual([study["study_id"] for study in studies], ["S1", "S2", "S3", "S4"])
        self.assertEqual({study["label"] for study in studies},
                         {"Study One", "Study Two", "Study Three", "Study Four"})
        by_id = {study["study_id"]: study for study in studies}
        self.assertEqual(by_id["S2"]["reports"], [
            {"report_id": "Z2", "title": "Report Two"},
            {"report_id": "Z2B", "title": "Report Two B"}])
        self.assertEqual(by_id["S1"]["reports"], [{"report_id": "Z1", "title": "Report One"}])
        # A report archived by a correction is no longer a source to choose from.
        self._archive("Z2B")
        by_id = {study["study_id"]: study for study in self._catalog(self.reconciler)["studies"]}
        self.assertEqual([report["report_id"] for report in by_id["S2"]["reports"]], ["Z2"])

    def _archive(self, *report_ids: str):
        """Archive reports the way a correction does.

        The archive table belongs to the corrections schema; install that one
        table the way the schema itself spells it.
        """
        statement = next(part for part in review_corrections._SCHEMA.split(";\n")
                         if "CREATE TABLE IF NOT EXISTS review_correction_report_archive("
                         in part) + ";"
        with closing(db_mod._connect(self.owner_db)) as conn, conn:
            conn.executescript(statement)
            conn.executemany(
                "INSERT INTO review_correction_report_archive(report_id,operation_id,archived_at)"
                " VALUES (?,'op-1','2026-12-11')", [(report_id,) for report_id in report_ids])
        self.addCleanup(self._unarchive, *report_ids)

    def _unarchive(self, *report_ids: str):
        with closing(db_mod._connect(self.owner_db)) as conn, conn:
            conn.executemany(
                "DELETE FROM review_correction_report_archive WHERE report_id=?",
                [(report_id,) for report_id in report_ids])

    def test_06_mappings_equal_the_public_mapping_catalog(self):
        body = self._catalog(self.coder_a)
        public = self.client.get("/api/analysis/risk-of-bias/mappings",
                                 headers=self.coder_a["headers"])
        self.assertEqual(public.status_code, 200, public.text)
        self.assertEqual(body["mappings"], public.json()["mappings"])
        self.assertEqual(len(body["mappings"]), 4)
        self.assertEqual(set(body), {"me", "required_assessors", "assessor_count",
                                    "assessors", "mappings", "studies", "strata"})

    def test_07_every_catalog_choice_is_accepted_by_the_assessment_route(self):
        body = self._catalog(self.coder_a)
        studies = {study["study_id"]: study for study in body["studies"]}
        mapping = next(item for item in body["mappings"]
                       if item["framework"] == "RoB 2" and item["variant"] == VARIANT)
        self.assertEqual(tuple(mapping["judgements"]["overall"]),
                         ("low", "some concerns", "high"))
        self.assertEqual(tuple(domain["key"] for domain in mapping["domains"]), DOMAINS)
        for stratum in body["strata"]:
            for item in stratum["results"]:
                if not item["is_current"]:
                    continue
                resp = self.client.post(
                    f"/api/tasks/{self.team}/analysis/risk-of-bias/v2/shared",
                    json=_assessment(item["study_id"], (stratum["comparison"], stratum["outcome"],
                                                        stratum["timepoint"]),
                                     studies[item["study_id"]]["reports"][0]["report_id"], item),
                    headers=self.coder_a["headers"])
                self.assertEqual(resp.status_code, 201, resp.text)
                record = resp.json()
                self.assertEqual(record["result_links"][0]["result_id"], item["result_id"])
                self.assertEqual(record["result_links"][0]["effect_version_id"],
                                 str(item["effect_version_id"]))
        # A version the catalog does not call current can still be linked, and
        # the reconciler then sees it as needing reconciliation.
        stale = next(item for stratum in body["strata"] for item in stratum["results"]
                     if item["study_id"] == "S2" and not item["is_current"])
        resp = self.client.post(
            f"/api/tasks/{self.team}/analysis/risk-of-bias/v2/shared",
            json=_assessment("S2", STRATUM, "Z2", stale),
            headers=self.coder_b["headers"])
        self.assertEqual(resp.status_code, 201, resp.text)

    # -- 08 permissions -----------------------------------------------------
    def test_08_permission_matrix(self):
        expected = {  # attribute name: (status, error code of a structured body)
            "coder_a": (200, None), "coder_b": (200, None), "reconciler": (200, None),
            "owner": (200, None),
            "unresolved": (403, "rob_access_denied"),  # a member with two grants, no single role
        }
        for name, (status, code) in expected.items():
            resp = self._get(CATALOG, getattr(self, name))
            self.assertEqual(resp.status_code, status, (name, resp.text))
            if code:
                detail = self._detail(resp)
                self.assertEqual(detail["error_code"], code, resp.text)
                self.assertEqual(detail["message_key"], "analysis.rob." + code, resp.text)
        # Someone outside the task is stopped by the sign-in gate of every task
        # route, before this route runs: 403 as plain text, and no catalog data.
        outsider = self._get(CATALOG, self.outsider)
        self.assertEqual(outsider.status_code, 403, outsider.text)
        self.assertNotIn("strata", outsider.text)
        anonymous = self.client.get(f"/api/tasks/{self.team}{CATALOG}")
        self.assertEqual(anonymous.status_code, 401, anonymous.text)
        missing = self.client.get(f"/api/tasks/no-such-task-218{CATALOG}",
                                  headers=self.owner["headers"])
        self.assertEqual(missing.status_code, 404, missing.text)
        # A task that never became a team still has a registered owner: the
        # owner alone may call, and sees the owner's own library.
        own = self.client.get(f"/api/tasks/{self.personal}{CATALOG}",
                              headers=self.owner["headers"])
        self.assertEqual(own.status_code, 200, own.text)
        self.assertEqual(own.json()["me"], {
            "user_id": self.owner["id"], "username": self.owner["username"],
            "is_owner": True, "can_submit": True, "can_reconcile": True})
        self.assertEqual((own.json()["studies"], own.json()["strata"]), ([], []))
        self.assertEqual(self.client.get(
            f"/api/tasks/{self.personal}{CATALOG}",
            headers=self.coder_a["headers"]).status_code, 403)
        # An old task has no registered owner: the host's existing answer is kept.
        old = self.client.get(f"/api/tasks/{self.legacy}{CATALOG}",
                              headers=self.owner["headers"])
        self.assertEqual(old.status_code, 409, old.text)
        self.assertEqual(self._detail(old)["error_code"], "collaboration_owner_unset")
        self.assertEqual(self._detail(old)["message_key"], "coding.collaboration_owner_unset")

    def test_09_unreadable_state_is_a_retryable_503_not_an_empty_catalog(self):
        unreadable = {"error_code": "analysis_review_state_unavailable",
                      "message_key": "analysis_review_state_unavailable"}
        with mock.patch.object(review_corrections, "archived_report_keys",
                               side_effect=review_corrections.ArchiveUnavailable("locked")):
            resp = self._get(CATALOG, self.reconciler)
        self.assertEqual(resp.status_code, 503, resp.text)
        self.assertEqual({key: self._detail(resp)[key] for key in unreadable}, unreadable)
        self.assertTrue(self._detail(resp)["retryable"])
        with _unreadable_library(sqlite3.OperationalError("database is locked")):
            resp = self._get(CATALOG, self.coder_a)
        self.assertEqual(resp.status_code, 503, resp.text)
        self.assertEqual({key: self._detail(resp)[key] for key in unreadable}, unreadable)

    def test_10_the_answer_is_never_cached(self):
        self.assertEqual(self._get(CATALOG, self.coder_a).headers["cache-control"], "no-store")
        self.assertEqual(self._get(CATALOG, self.reconciler).headers["cache-control"], "no-store")
        self.assertEqual(self._get(RUNS, self.reconciler).headers["cache-control"], "no-store")

    # -- 11 cost ------------------------------------------------------------
    @staticmethod
    def _outside_test_and_mock(frame):
        """The first frame that is neither this file nor the mock machinery."""
        while frame is not None:
            name = frame.f_code.co_filename.rsplit(os.sep, 1)[-1]
            if name not in ("mock.py", "test_218_rob_shared_catalog.py"):
                return frame
            frame = frame.f_back
        return None

    def _library_opens(self) -> list:
        """Every real open of the owner library during one catalog request.

        Each open is recorded as ``<file opening>:<file that asked>:<function
        that asked>``, so the test can tell the route's own opens from the
        host's.
        """
        real_connect = sqlite3.connect
        opened = []

        def counting_connect(*args, **kwargs):
            if args and os.path.basename(str(args[0]).split("?")[0]) == self.owner_db.name:
                opener = self._outside_test_and_mock(sys._getframe(1))
                caller = self._outside_test_and_mock(opener.f_back)
                opened.append(f"{opener.f_code.co_filename.rsplit(os.sep, 1)[-1]}:"
                              f"{caller.f_code.co_filename.rsplit(os.sep, 1)[-1]}:"
                              f"{caller.f_code.co_name}")
            return real_connect(*args, **kwargs)

        with mock.patch.object(sqlite3, "connect", side_effect=counting_connect):
            self.assertEqual(self._get(CATALOG, self.reconciler).status_code, 200)
        return opened

    def test_11_one_request_does_not_open_the_library_per_row(self):
        self.maxDiff = None
        before = self._library_opens()
        # The route itself asks for the owner library exactly once.
        self.assertEqual([item for item in before if ":rob_shared_api.py:" in item],
                         ["db.py:rob_shared_api.py:shared_catalog"], before)
        # Six more studies, reports and results must not mean more opens.
        with closing(db_mod._connect(self.owner_db)) as conn, conn:
            for index in range(6, 12):
                conn.execute("INSERT OR IGNORE INTO articles(zotero_key,title) VALUES (?,?)",
                             (f"Z{index}", f"Report {index}"))
        for index in range(6, 12):
            review_analysis.save_study(self.owner_db, f"S{index}", f"Study {index}", [f"Z{index}"])
            review_analysis.save_effect(self.owner_db, f"S{index}", *STRATUM, "SMD",
                                        0.1 * index, 0.2, f"Z{index}")
        # Linking reports can change the library layout; the host heals a changed
        # layout on the next open. Let that happen before measuring again.
        self.assertEqual(self._get(CATALOG, self.reconciler).status_code, 200)
        after = self._library_opens()
        self.assertEqual(after, before)
        body = self._catalog(self.reconciler)
        self.assertEqual(len(body["studies"]), 10)
        self.assertEqual(sum(len(stratum["results"]) for stratum in body["strata"]), 11)

    # -- 12 saved-run list --------------------------------------------------
    @classmethod
    def _seed_runs(cls) -> list[str]:
        """Saved analyses of the owner library; returns the shared ones in order."""
        ids = [cls.result_of["S1"], cls.result_of["S3"]]
        # A stored specification that names its type twice: the page query reads the
        # first of the two keys, the list the last one. It is stored first, so it is
        # the oldest row and comes last in the walk.
        with closing(db_mod._connect(cls.owner_db)) as conn, conn:
            conn.execute(
                "INSERT OR IGNORE INTO analysis_runs VALUES (?,?,?,?,?,?)",
                ("written-twice", "2026-12-10T00:00:00+00:00",
                 '{"analysis_type": "rob_v2_exclusion_sensitivity", '
                 '"analysis_type": "synthesis"}', "{}", "{}", "test"))
        shared = [
            _save_run(cls.owner_db, _specification(ids, exclude_judgements=["high"])),
            _save_run(cls.owner_db, {"analysis_type": "synthesis", "comparison": "A vs B",
                                      "outcome": "Pain", "timepoint": "Week 12", "model": "random"}),
            _save_run(cls.owner_db, _specification(ids, judgement_target="missing outcome data",
                                                    exclude_judgements=["some concerns"])),
            _save_run(cls.owner_db, {"analysis_type": "rob_v1_exclusion_sensitivity"}),
            _save_run(cls.owner_db, _specification(ids[:1] + [cls.result_of["S4"]], model="fixed")),
        ]
        # A damaged row that merely mentions the type in its text is not a run.
        with closing(db_mod._connect(cls.owner_db)) as conn, conn:
            conn.execute(
                "INSERT OR IGNORE INTO analysis_runs VALUES (?,?,?,?,?,?)",
                ("broken", "2026-12-11T00:00:00+00:00",
                 '{"analysis_type": "' + SHARED_TYPE + '", ', "{}", "{}", "test"))
        return shared

    def test_12_runs_list_only_shared_sensitivity_analyses_newest_first(self):
        shared = self.shared_runs
        body = self._get(RUNS, self.reconciler).json()
        listed = [run["run_id"] for run in body["runs"]]
        self.assertEqual(listed, [shared[4], shared[2], shared[0]])
        self.assertEqual({run["analysis_type"] for run in body["runs"]}, {SHARED_TYPE})
        self.assertEqual(body["runs"][0]["created_at"] <= body["runs"][1]["created_at"], False)
        first = body["runs"][0]
        self.assertEqual(first["n_studies"], 2)
        self.assertEqual((first["judgement_target"], first["exclude_judgements"], first["model"]),
                         ("overall", ["high"], "fixed"))
        self.assertEqual(first["selector"], {"kind": "consensus", "consensus_set_id": "CS-1"})
        middle = body["runs"][1]
        self.assertEqual(middle["judgement_target"], "missing outcome data")
        self.assertEqual(middle["exclude_judgements"], ["some concerns"])
        self.assertEqual({key for key in first}, {
            "run_id", "created_at", "analysis_type", "framework", "tool_version", "variant",
            "selector", "judgement_target", "exclude_judgements", "model", "ci_method", "n_studies"})
        # The list never carries the frozen inputs or the pooled results.
        self.assertNotIn("input_snapshot", json.dumps(body))
        self.assertNotIn("all_studies", json.dumps(body))

    def test_13_runs_pages_join_without_gaps_or_repeats(self):
        shared = self.shared_runs
        seen, before = [], None
        for _ in range(10):
            page = self._get(RUNS, self.reconciler, limit=2, **({"before": before} if before else {}))
            self.assertEqual(page.status_code, 200, page.text)
            seen += [run["run_id"] for run in page.json()["runs"]]
            before = page.json()["next_before"]
            if before is None:
                break
        self.assertEqual(seen, [shared[4], shared[2], shared[0]])
        first = self._get(RUNS, self.reconciler, limit=1).json()
        self.assertEqual(len(first["runs"]), 1)
        self.assertIsInstance(first["next_before"], int)
        # The cursor skips exactly what was returned, not what was filtered out.
        second = self._get(RUNS, self.reconciler, limit=5, before=first["next_before"]).json()
        self.assertEqual([run["run_id"] for run in second["runs"]], [shared[2], shared[0]])
        self.assertIsNone(second["next_before"])
        beyond = self._get(RUNS, self.reconciler, before=1).json()
        self.assertEqual(beyond, {"runs": [], "next_before": None})

    def test_14_runs_reject_impossible_paging(self):
        for params in ({"limit": 0}, {"limit": 51}, {"before": 0}, {"before": -3},
                       {"limit": "many"}, {"before": "late"}):
            resp = self._get(RUNS, self.reconciler, **params)
            self.assertEqual(resp.status_code, 422, (params, resp.text))

    def test_15_runs_permission_matrix(self):
        for user, status, code in ((self.reconciler, 200, None), (self.owner, 200, None),
                                   (self.coder_a, 403, "rob_access_denied"),
                                   (self.unresolved, 403, "rob_access_denied")):
            resp = self._get(RUNS, user)
            self.assertEqual(resp.status_code, status, (user["username"], resp.text))
            if code:
                self.assertEqual(self._detail(resp)["message_key"], "analysis.rob." + code)
        # The sign-in gate stops a non-participant with a plain-text 403.
        outsider = self._get(RUNS, self.outsider)
        self.assertEqual(outsider.status_code, 403, outsider.text)
        self.assertNotIn("run_id", outsider.text)
        self.assertEqual(self.client.get(f"/api/tasks/{self.team}{RUNS}").status_code, 401)
        own = self.client.get(f"/api/tasks/{self.personal}{RUNS}", headers=self.owner["headers"])
        self.assertEqual(own.status_code, 200, own.text)
        self.assertEqual(own.json(), {"runs": [], "next_before": None})
        old = self.client.get(f"/api/tasks/{self.legacy}{RUNS}", headers=self.owner["headers"])
        self.assertEqual(old.status_code, 409, old.text)
        self.assertEqual(self._detail(old)["error_code"], "collaboration_owner_unset")

    def test_16_runs_unreadable_library_is_a_retryable_503(self):
        with _unreadable_library(sqlite3.OperationalError("database is locked")):
            resp = self._get(RUNS, self.reconciler)
        self.assertEqual(resp.status_code, 503, resp.text)
        self.assertEqual({key: self._detail(resp)[key] for key in
                          ("error_code", "message_key", "retryable")},
                         {"error_code": "analysis_review_state_unavailable",
                          "message_key": "analysis_review_state_unavailable",
                          "retryable": True})

    def test_17_a_specification_that_names_its_type_twice_is_not_a_run(self):
        # SQLite reads the first of two equal keys, Python the last one. The page
        # query lets the row through; the list must still leave it out, page by page.
        with closing(db_mod._connect(self.owner_db)) as conn:
            stored = conn.execute("SELECT COUNT(*) FROM analysis_runs WHERE run_id='written-twice'").fetchone()[0]
        self.assertEqual(stored, 1)
        shared = self.shared_runs
        seen, before = [], None
        for _ in range(10):
            page = self._get(RUNS, self.reconciler, limit=1, **({"before": before} if before else {}))
            self.assertEqual(page.status_code, 200, page.text)
            seen += [run["run_id"] for run in page.json()["runs"]]
            before = page.json()["next_before"]
            if before is None:
                break
        self.assertEqual(seen, [shared[4], shared[2], shared[0]])

    def test_18_a_study_whose_reports_are_all_archived_is_no_choice(self):
        # Other tests of this class have added studies to the shared library
        # before this one runs, so everything is compared with the answer taken
        # just before the report is archived.
        before = self._catalog(self.reconciler)
        keys = ("comparison", "outcome", "timepoint")
        self.assertIn("S3", {study["study_id"] for study in before["studies"]})

        def groups(body: dict) -> dict:
            return {tuple(stratum[key] for key in keys):
                    [(item["result_id"], item["effect_version_id"], item["study_id"])
                     for item in stratum["results"]] for stratum in body["strata"]}

        self.assertIn("S3", {item[2] for rows in groups(before).values() for item in rows})
        self._archive("Z3")
        after = self._catalog(self.reconciler)
        self.assertEqual([study["study_id"] for study in after["studies"]],
                         [study["study_id"] for study in before["studies"] if study["study_id"] != "S3"])
        # Its results leave with it; no group is dropped, reordered or otherwise changed.
        self.assertEqual(groups(after), {name: [item for item in rows if item[2] != "S3"]
                                         for name, rows in groups(before).items()})
        # Nothing else in the answer moved.
        self.assertEqual({key: value for key, value in after.items() if key not in ("studies", "strata")},
                         {key: value for key, value in before.items() if key not in ("studies", "strata")})
        self._unarchive("Z3")
        self.assertEqual(self._catalog(self.reconciler), before)


if __name__ == "__main__":
    unittest.main()
