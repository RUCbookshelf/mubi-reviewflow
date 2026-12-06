# -*- coding: utf-8 -*-
"""Random screening sequences keep the PRISMA task numbers consistent.

A reference model follows each record through the flow (stage-1 decision,
retrieval record, full-text decision, study grouping).  After every step of a
random sequence the task metrics are compared with it: every number, the
pending counts, whether the task can be frozen, and — once it can — whether
its numbers pass the PRISMA form's own rules.

The product refuses a new "not sure" decision at both stages, so such a step
is a refused step: nothing may change.  A "not sure" full-text decision can
only exist in a library kept from before the decision was retired; one test
writes such a row directly and checks that it still keeps the task open.

A report recorded as not retrieved is settled by that record: it needs no
full-text decision of its own, and a decision left on it by the earlier rule
is not counted.  So on every freezable task "reports sought − reports not
retrieved = reports assessed" (rule R4) holds, and no other rule may fail
either.  A sought report without any retrieval record is not settled: the
"not retrieved" cell stays unknown instead of claiming a zero, and the task
cannot be frozen, with or without a full-text decision on that report.

A failure prints the seed, the step and the operations so far.
``REVIEWFLOW_PRISMA_FLOW_SEEDS`` sets how many seeds run (default 4, two
sequences each); a longer soak is split over processes with
``REVIEWFLOW_PRISMA_FLOW_FIRST_SEED``.
"""
from __future__ import annotations

import os
import random
import unittest
import uuid
from collections import Counter
from pathlib import Path

from coscreen.stats.prisma_form import IdentifiedRow, PrismaFormData, ReasonRow, validate

SEEDS = int(os.environ.get("REVIEWFLOW_PRISMA_FLOW_SEEDS", "4"))
#: First seed; a long soak is split over several processes by giving each its own range.
FIRST_SEED = int(os.environ.get("REVIEWFLOW_PRISMA_FLOW_FIRST_SEED", "0"))
STEPS = 18
RECORDS = tuple(f"K{index}" for index in range(1, 9))
FIRST_DECISIONS = ("include", "include", "exclude", "maybe")
FULL_TEXT_DECISIONS = ("include", "include", "exclude", "maybe")
RETRIEVAL = ("retrieved", "retrieved", "not_retrieved", "sought", "awaiting_classification")
REASONS = ("wrong population", "wrong design", "", "not retrievable")


def ris(key: str) -> str:
    # a DOI per record: records that differ only by title are held back as a
    # possible duplicate group, and then no screening decision is accepted
    lines = ["TY  - JOUR", f"TI  - Synthetic report {key}", "AU  - Tanner, Mei", "PY  - 2024",
             "JO  - Journal of Synthetic Reports", f"ID  - {key}", f"DO  - 10.1000/{key}"]
    return "\n".join(lines) + "\nER  - \n"


def tally(pairs) -> list[dict]:
    counts = Counter(reason for reason, _ in pairs if reason)
    return [{"reason": reason, "n": counts[reason]} for reason in sorted(counts)]


class FlowModel:
    """The records of one task and where each one is in the screening flow."""

    def __init__(self, keys):
        self.keys = list(keys)
        self.first = {}            # record -> stage-1 decision
        self.first_reason = {}
        self.second = {}           # report -> full-text decision
        self.second_reason = {}
        self.retrieval = {}        # report -> retrieval status
        self.studies = {}          # report -> set of study ids

    @property
    def sought(self) -> set:
        return {key for key, decision in self.first.items() if decision in ("include", "maybe")}

    def expected(self) -> dict:
        sought = self.sought
        not_retrieved = {key for key in sought if self.retrieval.get(key) == "not_retrieved"}
        # A report recorded as not retrieved is settled by that record: a full-text
        # decision left on it is not counted, whichever decision it was.
        second = {key: decision for key, decision in self.second.items()
                  if key in sought and key not in not_retrieved}
        included = {key for key, decision in second.items() if decision == "include"}
        first_exclusions = [(self.first_reason.get(key, ""), key) for key, decision in self.first.items()
                            if decision == "exclude"]
        full_text_exclusions = [(self.second_reason.get(key, ""), key) for key, decision in second.items()
                                if decision == "exclude"]
        complete = (len(self.first) == len(self.keys)
                    and all(key in second or key in not_retrieved for key in sought)
                    and "maybe" not in second.values())
        grouped = all(self.studies.get(key) for key in included)
        # "Not retrieved" is only a number once a retrieval record exists: with no
        # record at all the product leaves it empty instead of claiming a zero.
        recorded = {key for key in sought if key in self.retrieval}
        retrieval_known = bool(sought) and len(recorded) == len(sought)
        return {
            "fields": {
                "records_screened": len(self.first),
                "records_excluded_screening": len(first_exclusions),
                "screening_exclusion_reasons": tally(first_exclusions),
                "reports_sought_db": len(sought),
                "reports_not_retrieved_db": (len(not_retrieved & recorded)
                                             if recorded else None),
                "reports_assessed_db": len(second),
                "exclusion_reasons_db": tally(full_text_exclusions),
                "reports_of_included_studies": len(included) if complete else None,
                "studies_included": (len({study for key in included for study in self.studies[key]})
                                     if complete and grouped else None),
                "identified_rows_db": [{"source_type": "database", "name": "search.ris",
                                        "n": len(self.keys)}],
            },
            "pending": {"unscreened": len(self.keys) - len(self.first),
                        "team_unresolved": 0,
                        "fulltext_unresolved": sum(d == "maybe" for d in second.values()),
                        "staged_records": 0, "title_review_pending_records": 0},
            "complete": complete,
            "freezable": complete and retrieval_known and grouped,
            "not_retrieved": bool(not_retrieved),
            "not_retrieved_decided": any(key in self.second for key in not_retrieved),
            "blank_reason": any(not reason for reason, _ in first_exclusions + full_text_exclusions),
        }


def form_from(fields: dict) -> PrismaFormData:
    """The database column of the form, filled the way the wizard imports metrics."""
    count = lambda name: int(fields.get(name) or 0)  # noqa: E731
    rows = lambda name: [ReasonRow(row["reason"], int(row["n"])) for row in fields[name]]  # noqa: E731
    return PrismaFormData(
        sources_scope=fields["sources_scope"],
        identified_rows_db=[IdentifiedRow(row["source_type"], row["name"], int(row["n"]))
                            for row in fields["identified_rows_db"]],
        duplicates_removed=count("duplicates_removed"),
        records_screened=count("records_screened"),
        records_excluded_screening=count("records_excluded_screening"),
        screening_exclusion_reasons=rows("screening_exclusion_reasons"),
        reports_sought_db=count("reports_sought_db"),
        reports_not_retrieved_db=count("reports_not_retrieved_db"),
        reports_assessed_db=count("reports_assessed_db"),
        exclusion_reasons_db=rows("exclusion_reasons_db"),
        reports_of_included_studies=count("reports_of_included_studies"),
        studies_included=count("studies_included"))


def draw(rng: random.Random) -> tuple:
    """One random step: (kind, record, ...arguments)."""
    key, study = rng.choice(RECORDS), f"S{rng.randint(1, 4)}"
    kind = rng.choice(["first", "first", "retrieval", "second", "second", "study"])
    if kind == "first":
        return kind, key, rng.choice(FIRST_DECISIONS), rng.choice(REASONS)
    if kind == "second":
        return kind, key, rng.choice(FULL_TEXT_DECISIONS), rng.choice(REASONS)
    if kind == "retrieval":
        return kind, key, rng.choice(RETRIEVAL)
    return kind, key, study


def apply_step(model: FlowModel, step: tuple, act) -> None:
    """Record *step* in the model once ``act`` carried it out (it returns False
    when the product refused it)."""
    kind, key = step[:2]
    if kind == "first" and act(kind, key, *step[2:]):
        model.first[key], model.first_reason[key] = step[2], step[3]
    elif kind == "second" and act(kind, key, *step[2:]):
        model.second[key], model.second_reason[key] = step[2], step[3]
    elif kind == "retrieval" and act(kind, key, *step[2:]):
        model.retrieval[key] = step[2]
    elif kind == "study" and act(kind, key, *step[2:]):
        # saving a study lists all of its reports: the other reports leave it
        for studies in model.studies.values():
            studies.discard(step[2])
        model.studies.setdefault(key, set()).add(step[2])


def finish(model: FlowModel, act, unrecorded=None) -> None:
    """Bring the flow to the state the current rule needs before freezing.
    ``unrecorded`` is called once screening is done and names the sought
    reports that are left without a retrieval record."""
    for key in model.keys:
        if key not in model.first or model.first[key] == "maybe":
            if act("first", key, "include", ""):
                model.first[key], model.first_reason[key] = "include", ""
        elif model.first[key] == "exclude" and not model.first_reason[key]:
            if act("first", key, "exclude", "out of scope"):
                model.first_reason[key] = "out of scope"
    without = set(unrecorded(model)) if unrecorded else set()
    for key in sorted(model.sought):
        if (key not in model.retrieval and key not in without
                and act("retrieval", key, "retrieved")):
            model.retrieval[key] = "retrieved"
        if model.retrieval.get(key) == "not_retrieved":
            continue        # settled by its record: no full-text decision needed
        if key not in model.second or model.second[key] == "maybe":
            if act("second", key, "include", ""):
                model.second[key], model.second_reason[key] = "include", ""
        elif model.second[key] == "exclude" and not model.second_reason[key]:
            if act("second", key, "exclude", "wrong population"):
                model.second_reason[key] = "wrong population"
        if model.second.get(key) == "include" and not model.studies.get(key):
            if act("study", key, "S-" + key):
                model.studies.setdefault(key, set()).add("S-" + key)


def defer(model: FlowModel, act) -> None:
    """Bring the flow to "screening done, full text still open": records
    without a stage-1 decision are excluded; when no report is left awaiting a
    full-text decision, one excluded report is let through again."""
    for key in model.keys:
        if key not in model.first and act("first", key, "exclude", "out of scope"):
            model.first[key], model.first_reason[key] = "exclude", "out of scope"
    if model.sought <= set(model.second):
        for key in model.keys:
            if (model.first.get(key) == "exclude" and key not in model.second
                    and act("first", key, "include", "")):
                model.first[key], model.first_reason[key] = "include", ""
                break


class PrismaFlowPropertyTests(unittest.TestCase):
    seen = Counter()   # outcomes reached by the sequences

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
        user = auth_mod.create_user("flow-model-" + uuid.uuid4().hex[:6], "Flow-Model-2026")
        cls.username = user["username"]
        cls.headers = {"Authorization": "Bearer "
                       + auth_mod.create_access_token(user["id"], user["username"])}

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    # -- carrying one step out through the product ----------------------------
    def _task(self) -> tuple[str, Path]:
        response = self.client.post("/api/tasks", headers=self.headers,
                                    json={"name": "flow-model-" + uuid.uuid4().hex[:6]})
        self.assertEqual(201, response.status_code, response.text)
        task_id = response.json()["task_id"]
        base = f"/api/tasks/{task_id}"
        info = self.tasks_mod.find_task(task_id, self.backend_main.DATA_DIR)
        library = Path(info.dir) / (self.tasks_mod.slugify_screener(self.username) + ".db")
        # the screener library has to exist before the import, or the records
        # land outside the screening queue and no decision is accepted
        self.db_mod.init_db(library)
        payload = "".join(ris(key) for key in RECORDS).encode("utf-8")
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
        return base, library

    def _decide(self, base: str, key: str, stage: str, decision: str, reason: str) -> bool:
        version = self.client.get(base + "/workflow-settings", headers=self.headers).json()["version"]
        body = {"zotero_key": key, "decision": decision, "reason": reason, "notes": "",
                "tags": None, "expected_policy_version": version}
        route = "/decisions" if stage == "first" else "/stage2/decisions"
        response = self.client.post(base + route, headers=self.headers, json=body)
        return response.status_code == 200

    def _set_retrieval(self, base: str, key: str, status: str) -> bool:
        command = {"kind": "set_retrieval", "scope": {"report_id": key},
                   "options": {"status": status, "attempt_date": None, "evidence": "synthetic"}}
        preview = self.client.post(base + "/review-corrections/preview", headers=self.headers,
                                   json=command)
        if preview.status_code != 200 or not preview.json().get("can_commit"):
            return False
        body = preview.json()
        commit = self.client.post(
            base + "/review-corrections/commit",
            headers={**self.headers, "Idempotency-Key": "flow-" + uuid.uuid4().hex},
            json={"preview_id": body["preview_id"], "context_version": body["context_version"]})
        return commit.status_code == 200

    def _server_act(self, base: str, library: Path):
        def act(kind, key, *args):
            if kind == "first":
                return self._decide(base, key, "first", *args)
            if kind == "second":
                return self._decide(base, key, "second", *args)
            if kind == "retrieval":
                return self._set_retrieval(base, key, *args)
            self.analysis.save_study(library, args[0], f"Study {args[0]}", [key])
            return True
        return act

    # -- comparisons -----------------------------------------------------------
    def _metrics(self, base: str) -> dict:
        response = self.client.get(base + "/prisma-metrics", headers=self.headers)
        self.assertEqual(200, response.status_code, response.text)
        return response.json()

    def _check(self, note: dict, model: FlowModel, payload: dict) -> None:
        expected = model.expected()
        fields = payload["fields"]
        actual = {name: fields.get(name) for name in expected["fields"]}
        actual["identified_rows_db"] = [{key: value for key, value in row.items() if key != "source_id"}
                                        for row in fields["identified_rows_db"]]
        # the product lists reasons in the order it met them; the order carries no meaning
        for name in ("screening_exclusion_reasons", "exclusion_reasons_db"):
            actual[name] = sorted(actual[name], key=lambda row: row["reason"])
        self.assertEqual(expected["fields"], actual, note)
        self.assertEqual(expected["pending"], payload["pending"], note)
        self.assertEqual(expected["complete"], payload["complete"], note)
        # the chain closes on the numbers alone, whatever the model says
        screened, excluded, sought, assessed = (fields["records_screened"],
                                                fields["records_excluded_screening"],
                                                fields["reports_sought_db"], fields["reports_assessed_db"])
        self.assertEqual(screened, excluded + sought, note)
        self.assertGreaterEqual(sought, assessed, note)
        if payload["complete"]:
            # every sought report is assessed or recorded as not retrieved
            not_retrieved = fields["reports_not_retrieved_db"] or 0
            self.assertEqual(sought - not_retrieved, assessed, note)

    def _freeze(self, base: str):
        version = self.client.get(base + "/review-corrections/capabilities",
                                  headers=self.headers).json()["context_version"]
        return self.client.post(base + "/prisma-metrics/snapshots",
                                headers={**self.headers, "Idempotency-Key": "flow-freeze-" + uuid.uuid4().hex},
                                json={"context_version": version, "mode": "reviewer",
                                      "manual_cells": []})

    def _run_sequence(self, seed: int, complete: bool) -> None:
        rng = random.Random(seed)
        base, library = self._task()
        model, history = FlowModel(RECORDS), []
        act = self._server_act(base, library)
        for step in range(STEPS):
            history.append(draw(rng))
            apply_step(model, history[-1], act)
            self._check({"seed": seed, "step": step, "history": history}, model,
                        self._metrics(base))
        if complete:
            finish(model, act)
        else:
            # Directed ending: random walks rarely screen every record and still
            # leave the full-text stage open, a state that must not freeze.
            defer(model, act)
        payload = self._metrics(base)
        note = {"seed": seed, "completed": complete, "history": history}
        self._check(note, model, payload)
        expected = model.expected()
        self.seen["full_text_open"] += bool(model.sought - set(model.second))
        self.seen["not_retrieved"] += expected["not_retrieved"]
        self.seen["not_retrieved_decided"] += expected["not_retrieved_decided"]
        self.seen["blank_reason"] += expected["blank_reason"]
        frozen = self._freeze(base)
        if not expected["freezable"]:
            self.seen["blocked"] += 1
            self.assertEqual(409, frozen.status_code, note)
            self.assertEqual("snapshot_requires_review", frozen.json()["detail"]["code"], note)
            return
        self.seen["frozen"] += 1
        self.assertEqual(200, frozen.status_code, {**note, "pending": payload["pending"]})
        failed = {issue.rule for issue in validate(form_from(payload["fields"])).errors}
        self.assertLessEqual(failed, {"R4", "R5", "R8", "R13"}, {**note, "errors": sorted(failed)})
        if not expected["blank_reason"]:
            self.assertEqual(set(), failed, note)

    # -- the properties -------------------------------------------------------
    def test_random_sequences_stay_consistent(self):
        self.seen = Counter()
        for seed in range(FIRST_SEED, FIRST_SEED + SEEDS):
            with self.subTest(seed=seed, completed=False):
                self._run_sequence(seed, complete=False)
            with self.subTest(seed=seed, completed=True):
                self._run_sequence(1000 + seed, complete=True)
        # The sequences are worth something only if they reach both outcomes.
        self.assertGreater(self.seen["frozen"], 0, self.seen)
        self.assertGreater(self.seen["blocked"], 0, self.seen)
        self.assertGreater(self.seen["not_retrieved"], 0, self.seen)
        self.assertGreaterEqual(self.seen["full_text_open"], SEEDS // 2, self.seen)

    def test_old_not_sure_full_text_decision_still_blocks_freezing(self):
        """A new "not sure" decision is refused nowadays, so the state only
        exists in a library kept from before the decision was retired."""
        from coscreen.fulltext import save_stage2

        base, library = self._task()
        model = FlowModel(RECORDS)
        finish(model, self._server_act(base, library))
        self.assertTrue(model.expected()["freezable"])
        key = sorted(model.sought)[0]
        save_stage2(library, key, "maybe", "", "")
        model.second[key], model.second_reason[key] = "maybe", ""
        payload = self._metrics(base)
        self._check({"step": "old not-sure decision"}, model, payload)
        self.assertFalse(payload["complete"])
        self.assertEqual(1, payload["pending"]["fulltext_unresolved"])
        frozen = self._freeze(base)
        self.assertEqual(409, frozen.status_code, frozen.text)
        self.assertEqual("snapshot_requires_review", frozen.json()["detail"]["code"])

    def test_not_retrieved_report_is_settled_by_its_retrieval_record(self):
        """The earlier rule asked for an exclusion on such a report before the
        task could be frozen.  Once the report is recorded as not retrieved,
        that decision is not counted and no other one is needed."""
        base, library = self._task()
        model = FlowModel(RECORDS)
        finish(model, self._server_act(base, library))
        key = sorted(model.sought)[0]
        self.assertTrue(self._decide(base, key, "second", "exclude", "not retrievable"))
        model.second[key], model.second_reason[key] = "exclude", "not retrievable"
        self.assertTrue(self._set_retrieval(base, key, "not_retrieved"))
        model.retrieval[key] = "not_retrieved"
        payload = self._metrics(base)
        note = {"step": "not retrieved after an exclusion was recorded"}
        self._check(note, model, payload)
        expected = model.expected()
        self.assertTrue(expected["not_retrieved_decided"], note)
        self.assertTrue(expected["freezable"], note)
        self.assertTrue(payload["complete"], payload["pending"])
        self.assertEqual([], [row for row in payload["fields"]["exclusion_reasons_db"]
                              if row["reason"] == "not retrievable"], note)
        frozen = self._freeze(base)
        self.assertEqual(200, frozen.status_code, frozen.text)
        self.assertEqual(set(), {issue.rule for issue in validate(form_from(payload["fields"])).errors})

    def test_sought_report_without_a_retrieval_record_still_blocks_freezing(self):
        """Not retrieved is only known once a retrieval record exists.  A sought
        report without one keeps the task from freezing even with a full-text
        decision on it: the cell is uncertain while other reports are recorded,
        and unknown when nothing was recorded at all."""
        cases = (("one report", lambda model: sorted(model.sought)[:1], 0),
                 ("every report", lambda model: model.sought, None))
        for name, unrecorded, cell in cases:
            with self.subTest(unrecorded=name):
                base, library = self._task()
                model = FlowModel(RECORDS)
                finish(model, self._server_act(base, library), unrecorded)
                expected = model.expected()
                payload = self._metrics(base)
                note = {"step": "no retrieval record for " + name}
                self._check(note, model, payload)
                self.assertTrue(expected["complete"], note)
                self.assertFalse(expected["freezable"], note)
                self.assertIs(cell, payload["fields"]["reports_not_retrieved_db"], note)
                self.assertFalse(payload["reports_not_retrieved_certain"], note)
                frozen = self._freeze(base)
                self.assertEqual(409, frozen.status_code, frozen.text)
                self.assertEqual("snapshot_requires_review", frozen.json()["detail"]["code"])


if __name__ == "__main__":
    unittest.main()
