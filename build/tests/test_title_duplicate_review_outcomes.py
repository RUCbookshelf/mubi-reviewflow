"""Task-level title-duplicate review: undo eligibility, merge outcomes, saved work.

Three behaviours that the review queue relies on:
- "Undo last review" is offered only when the saved step can still be undone,
  i.e. the same precondition the undo itself applies.
- Partial merges are readable per member, both in the review list payload and
  in the CSV export, which keeps its original columns.
- Merging records leaves every saved decision, coding value and note on the
  record it was saved for; undoing the merge leaves them untouched as well.

The workspace behaviours (undo shortcut, action explanations, pending summary)
run in a real browser through ``test_title_duplicate_review_shortcut_browser.cjs``.
"""
from __future__ import annotations

import csv
import io
import os
import pathlib
import re
import shutil
import sqlite3
import subprocess
import unittest
import uuid
from unittest import mock

import pytest

from coscreen import db as db_mod
from coscreen.models import Article

REPO = pathlib.Path(__file__).resolve().parents[2]
YEAR_LABELS = {"2019": "A1", "2020": "A2", "2021": "B1", "2022": "B2", "2023": "C1"}
ORIGINAL_EXPORT_COLUMNS = [
    "review_id", "status", "decision_by", "updated_at", "normalized_title",
    "keeper_key", "zotero_key", "imported_in_batch", "source_file", "title",
    "authors", "year", "journal", "volume", "issue", "pages", "doi",
    "original_record_json",
]


def ris_fixture() -> bytes:
    rows = [("Writing feedback in school", "Alpha, T", 2019, "10.5555/same.1"),
            ("Writing feedback in school", "Alpha, T", 2020, "10.5555/same.2"),
            ("Writing feedback in school", "Bravo, C", 2021, "10.5555/same.3"),
            ("Writing feedback in school", "Bravo, C", 2022, "10.5555/same.4"),
            ("Writing feedback in school", "Chen, F", 2023, "10.5555/same.5"),
            ("Peer assessment in primary classrooms", "Delta, G", 2018, "10.5555/loose.1"),
            ("Reading comprehension and teacher questioning", "Echo, H", 2017, "10.5555/loose.2")]
    records = []
    for index, (title, author, year, doi) in enumerate(rows, 1):
        records += ["TY  - JOUR", f"ID  - item-{index}", f"TI  - {title}",
                    f"AU  - {author}", f"PY  - {year}", f"DO  - {doi}", "ER  - ", ""]
    return "\n".join(records).encode("utf-8")


def labelled_keys(group: dict) -> dict:
    return {YEAR_LABELS[str(member["year"])]: member["zotero_key"] for member in group["members"]}


def merged_members(rows: list[dict]) -> dict:
    return {row["zotero_key"]: row["merged_into_key"] for row in rows
            if row["member_role"] == "merged"}


def same_title_task(client, auth: dict) -> tuple[str, dict]:
    task = client.post("/api/tasks", json={"name": "Same-title " + uuid.uuid4().hex[:8]},
                       headers=auth).json()["task_id"]
    response = client.post(f"/api/tasks/{task}/import", data={"source_id": "auto"},
                           files={"file": ("same-title.ris", ris_fixture(), "text/plain")},
                           headers=auth)
    assert response.status_code == 200, response.text[:300]
    return task, labelled_keys(_group(client, auth, task))


def _group(client, auth: dict, task: str) -> dict:
    payload = client.get(f"/api/tasks/{task}/title-duplicate-reviews",
                         params={"limit": 25, "offset": 0, "view": "all"}, headers=auth).json()
    return payload["groups"][0]


def test_undo_availability_shares_the_precondition_of_the_undo_itself(tmp_path):
    path = tmp_path / "task.db"
    db_mod.init_db(path)
    keys = list("ABCD")
    db_mod.upsert_articles(
        path, [Article(zotero_key=key, title="Same title") for key in keys], [],
        title_review_groups=[{"normalized_title": "same title", "members": [
            {"zotero_key": key, "imported_in_batch": True} for key in keys]}])
    review_id = db_mod.list_title_duplicate_reviews(path)[0][0]["review_id"]
    assert not db_mod.title_duplicate_undo_available(path, "alice")
    assert db_mod.decide_title_duplicate_review(path, review_id, "merge_selected", "A", "alice",
                                                member_keys=["A", "B"])
    assert db_mod.title_duplicate_undo_available(path, "alice")
    assert not db_mod.title_duplicate_undo_available(path, "bob")

    db_mod.save_decision(path, "A", "include")
    assert not db_mod.title_duplicate_undo_available(path, "alice"), (
        "a later screening decision on a merged-group member makes the step unundoable")


def test_blocked_latest_step_is_not_skipped_for_an_earlier_one(tmp_path):
    path = tmp_path / "task.db"
    db_mod.init_db(path)
    keys = list("ABCD")
    db_mod.upsert_articles(
        path, [Article(zotero_key=key, title="Same title") for key in keys], [],
        title_review_groups=[{"normalized_title": "same title", "members": [
            {"zotero_key": key, "imported_in_batch": True} for key in keys]}])
    review_id = db_mod.list_title_duplicate_reviews(path)[0][0]["review_id"]
    db_mod.decide_title_duplicate_review(path, review_id, "merge_selected", "A", "alice",
                                         member_keys=["A", "B"])
    db_mod.decide_title_duplicate_review(path, review_id, "merge_selected", "C", "alice",
                                         member_keys=["C", "D"])
    db_mod.save_decision(path, "A", "include")
    assert not db_mod.title_duplicate_undo_available(path, "alice")
    with pytest.raises(ValueError):
        db_mod.undo_title_duplicate_review(path, "alice")
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM title_duplicate_undo WHERE undone=0").fetchone()[0] == 2


def test_undo_reasons_are_registered_translations():
    """Every reason offered for a disabled undo is a registered English key, so
    it shows in the interface language instead of falling back to English."""
    frontend = REPO / "custom_frontend"
    workspace = (frontend / "unified_import_workspace.js").read_text(encoding="utf-8")
    statement = re.search(r"const undoReason=(.*?);undo\.title=", workspace, re.S).group(1)
    locale_text = "\n".join(p.read_text(encoding="utf-8") for p in frontend.glob("*locale*.js"))
    reasons = re.findall(r"'([^']+)'", statement)
    assert len(reasons) == 5, reasons
    for reason in reasons:
        assert f'"{reason}"' in locale_text, reason


def test_task_level_undo_clears_the_busy_mark_of_the_reopened_batch():
    """The batch is reopened while the undo is still busy, so the loader skips
    its own closing render; the undo clears the busy mark with its final one."""
    workspace = (REPO / "custom_frontend" / "unified_import_workspace.js").read_text(encoding="utf-8")
    undo = workspace[workspace.index("I.undo=async()=>"):workspace.index("I.undoEligibility=")]
    assert "host.removeAttribute('aria-busy')" in undo


class TitleDuplicateReviewOutcomes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient
        from custom_backend import auth as auth_mod
        from custom_backend import main as main_mod

        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        user = auth_mod.create_user("sametitle" + uuid.uuid4().hex[:8], "Same-Title-Review-2026")
        cls.username = user["username"]
        cls.auth = {"Authorization": "Bearer " + auth_mod.create_access_token(
            user["id"], user["username"])}

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def _decide(self, task, review_id, decision, keeper="", member_keys=()):
        response = self.client.post(f"/api/tasks/{task}/title-duplicate-reviews/{review_id}",
                                    json={"decision": decision, "keeper_key": keeper,
                                          "member_keys": list(member_keys)}, headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text[:300])
        return response.json()

    def _export(self, task) -> list[dict]:
        response = self.client.get(f"/api/tasks/{task}/title-duplicate-reviews/export",
                                   headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text[:200])
        text = response.content.decode("utf-8-sig")
        return list(csv.DictReader(io.StringIO(text)))

    def _partial_merges(self):
        task, keys = same_title_task(self.client, self.auth)
        review_id = _group(self.client, self.auth, task)["review_id"]
        self._decide(task, review_id, "merge_selected", keys["A1"], [keys["A1"], keys["A2"]])
        self._decide(task, review_id, "merge_selected", keys["B1"], [keys["B1"], keys["B2"]])
        self._decide(task, review_id, "not_duplicate")
        return task, review_id, keys

    def test_export_keeps_its_columns_and_adds_member_level_outcomes(self):
        task, review_id, keys = self._partial_merges()
        rows = self._export(task)
        self.assertEqual(list(rows[0].keys())[:len(ORIGINAL_EXPORT_COLUMNS)],
                         ORIGINAL_EXPORT_COLUMNS)
        self.assertEqual(len(rows), 5)
        self.assertEqual(merged_members(rows), {keys["A2"]: keys["A1"], keys["B2"]: keys["B1"]})
        roles = {row["zotero_key"]: row["member_role"] for row in rows}
        self.assertEqual(roles, {keys["A1"]: "keeper", keys["A2"]: "merged",
                                keys["B1"]: "keeper", keys["B2"]: "merged",
                                keys["C1"]: "standalone"})

    def test_export_follows_undo_and_reopen(self):
        task, review_id, keys = self._partial_merges()
        response = self.client.post(f"/api/tasks/{task}/title-duplicate-undo", headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text[:200])
        roles = {row["zotero_key"]: row["member_role"] for row in self._export(task)}
        self.assertEqual(roles, {keys["A1"]: "keeper", keys["A2"]: "merged",
                                keys["B1"]: "keeper", keys["B2"]: "merged",
                                keys["C1"]: "unreviewed"})
        self._decide(task, review_id, "not_duplicate")
        self._decide(task, review_id, "reopen")
        roles = {row["zotero_key"]: row["member_role"] for row in self._export(task)}
        self.assertEqual(set(roles.values()), {"unreviewed"})
        self.assertTrue(all(row["merged_into_key"] == "" for row in self._export(task)))

    def test_whole_group_decision_still_names_the_retained_record(self):
        task, keys = same_title_task(self.client, self.auth)
        review_id = _group(self.client, self.auth, task)["review_id"]
        self._decide(task, review_id, "duplicate", keys["C1"])
        rows = self._export(task)
        self.assertEqual({row["zotero_key"]: row["keeper_key"] for row in rows},
                         dict.fromkeys(keys.values(), keys["C1"]))
        self.assertEqual({row["zotero_key"]: row["member_role"] for row in rows},
                         {keys["C1"]: "keeper", **{keys[name]: "merged"
                                                   for name in ("A1", "A2", "B1", "B2")}})

    def test_undo_is_not_offered_once_a_member_record_changed(self):
        task, keys = same_title_task(self.client, self.auth)
        review_id = _group(self.client, self.auth, task)["review_id"]
        self._decide(task, review_id, "merge_selected", keys["A1"], [keys["A1"], keys["A2"]])
        self._decide(task, review_id, "not_duplicate")
        self.assertTrue(self._list(task)["undo_available"])
        response = self.client.post(f"/api/tasks/{task}/decisions", headers=self.auth,
                                    json={"zotero_key": keys["A1"], "decision": "include",
                                          "notes": "screened after the merge"})
        self.assertEqual(response.status_code, 200, response.text[:300])
        self.assertFalse(self._list(task)["undo_available"], (
            "the queue must not offer an undo that the server would reject"))
        response = self.client.post(f"/api/tasks/{task}/title-duplicate-undo", headers=self.auth)
        self.assertEqual(response.status_code, 409)
        self.assertFalse(self._list(task)["undo_available"])

    def _list(self, task) -> dict:
        return self.client.get(f"/api/tasks/{task}/title-duplicate-reviews",
                               params={"limit": 25, "offset": 0, "view": "all"},
                               headers=self.auth).json()

    def _work_tables(self, task) -> dict:
        from coscreen import tasks as tasks_mod
        from custom_backend import main as main_mod
        info = tasks_mod.find_task(task, main_mod.DATA_DIR)
        path = main_mod._screener_db(info, self.username)
        with sqlite3.connect(path) as conn:
            names = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            wanted = [name for name in names if name in (
                "decisions", "coding_values", "coding_notes", "stage2_decisions")
                or any(part in name for part in ("annotation", "highlight", "note", "tag"))]
            return {name: [tuple(row) for row in sorted(conn.execute(
                f"SELECT * FROM {name}"), key=repr)] for name in wanted}

    def _values(self, task, key) -> dict:
        response = self.client.get(f"/api/tasks/{task}/coding/values/{key}", headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text[:200])
        return response.json().get("values", {})

    def test_merge_leaves_saved_work_on_the_record_it_was_saved_for(self):
        task, keys = same_title_task(self.client, self.auth)
        review_id = _group(self.client, self.auth, task)["review_id"]
        self._decide(task, review_id, "not_duplicate")
        for name, decision in (("A1", "include"), ("A2", "exclude"), ("B1", "include"), ("B2", "include")):
            payload = {"zotero_key": keys[name], "decision": decision,
                       "notes": f"note on {name}"}
            if decision == "exclude":
                payload["reason"] = "Outside scope"
            response = self.client.post(f"/api/tasks/{task}/decisions", json=payload, headers=self.auth)
            self.assertEqual(response.status_code, 200, response.text[:300])
        dimension = self.client.post(f"/api/tasks/{task}/coding/dimensions", headers=self.auth,
                                     json={"name": "Design", "dtype": "choice",
                                           "options": ["RCT", "Cohort"]})
        self.assertEqual(dimension.status_code, 201, dimension.text[:200])
        dim_id = dimension.json().get("id") or dimension.json()["dimension"]["id"]
        for name, value in (("B1", "RCT"), ("B2", "Cohort")):
            response = self.client.post(f"/api/tasks/{task}/coding/values", headers=self.auth,
                                        json={"dim_id": dim_id, "zotero_key": keys[name], "value": value})
            self.assertEqual(response.status_code, 200, response.text[:300])
        before = self._work_tables(task)
        self.assertTrue(before["decisions"] and before["coding_values"])

        self._decide(task, review_id, "reopen")
        self._decide(task, review_id, "merge_selected", keys["A1"], [keys["A1"], keys["A2"]])
        self._decide(task, review_id, "merge_selected", keys["B1"], [keys["B1"], keys["B2"]])
        self.assertEqual(self._work_tables(task), before, "a merge moves no saved work")
        self.assertEqual(self._values(task, keys["B1"]), {str(dim_id): "RCT"})
        self.assertEqual(self._values(task, keys["B2"]), {str(dim_id): "Cohort"})
        decisions = {row["zotero_key"]: (row["decision"], row.get("notes", ""))
                     for row in self.client.get(f"/api/tasks/{task}/decisions", headers=self.auth).json()["decisions"]}
        self.assertEqual(decisions[keys["A1"]], ("include", "note on A1"))
        self.assertEqual(decisions[keys["A2"]], ("exclude", "note on A2"))

        response = self.client.post(f"/api/tasks/{task}/title-duplicate-undo", headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text[:200])
        self.assertEqual(self._work_tables(task), before, "undoing the merge changes no saved work")
        self.assertEqual(self._values(task, keys["B2"]), {str(dim_id): "Cohort"})
        self.assertEqual({row["zotero_key"]: row["member_role"] for row in self._export(task)},
                         {keys["A1"]: "keeper", keys["A2"]: "merged", keys["B1"]: "unreviewed",
                          keys["B2"]: "unreviewed", keys["C1"]: "unreviewed"})

    # ---- merging one pair: saved work stays complete, the rest keeps waiting ----

    #: note texts saved on A2 only; none of them may leave the author's own views
    PRIVATE_NOTES = ("private note on A2", "private coding note on A2",
                     "private highlight note on A2", "private page note on A2")

    def _seed_work(self, task, review_id, keys) -> dict:
        """Saved work on every same-title record, saved while the review was finished
        (records of an open same-title group accept no new full-text notes): a screening
        decision (reason and notes), coding values, a coding note and highlight notes.
        A stale client still submits retired tags, which the server ignores.
        The review is reopened afterwards. Returns the coding dimension ids by name."""
        from coscreen import coding as coding_mod
        from coscreen import tasks as tasks_mod
        from custom_backend import main as main_mod

        self._decide(task, review_id, "not_duplicate")
        for label, decision, reason, notes, tags in (
                ("A1", "include", "", "note on A1", "a1"),
                ("A2", "include", "", "private note on A2", "flag,a2"),
                ("B1", "include", "", "note on B1", ""),
                ("B2", "exclude", "Outside scope", "note on B2", ""),
                ("C1", "include", "", "note on C1", "")):
            payload = {"zotero_key": keys[label], "decision": decision, "notes": notes, "tags": tags}
            if reason:
                payload["reason"] = reason
            response = self.client.post(f"/api/tasks/{task}/decisions", json=payload, headers=self.auth)
            self.assertEqual(response.status_code, 200, response.text[:300])
        dimensions = {}
        for name, dtype, options in (("Design", "choice", ["RCT", "Cohort"]), ("Setting", "text", None)):
            payload = {"name": name, "dtype": dtype}
            if options:
                payload["options"] = options
            response = self.client.post(f"/api/tasks/{task}/coding/dimensions", headers=self.auth, json=payload)
            self.assertEqual(response.status_code, 201, response.text[:200])
            dimensions[name] = response.json().get("id") or response.json()["dimension"]["id"]
        for label, name, value in (("A1", "Design", "RCT"), ("A2", "Design", "Cohort"),
                                   ("A2", "Setting", "Clinic"), ("B1", "Design", "RCT"),
                                   ("C1", "Setting", "School")):
            response = self.client.post(f"/api/tasks/{task}/coding/values", headers=self.auth,
                                        json={"dim_id": dimensions[name], "zotero_key": keys[label], "value": value})
            self.assertEqual(response.status_code, 200, response.text[:300])
        info = tasks_mod.find_task(task, main_mod.DATA_DIR)
        own_db = main_mod._screener_db(info, self.username)
        coding_mod.save_coding_note(own_db, dimensions["Design"], keys["A2"], "private coding note on A2")
        coding_mod.save_coding_note(own_db, dimensions["Design"], keys["A1"], "coding note on A1")
        response = self.client.post(f"/api/tasks/{task}/highlights", headers=self.auth, json={
            "zotero_key": keys["A2"],
            "events": [{"kind": "highlight", "page": 3, "text": "highlighted sentence on A2", "color": "amber",
                        "note": "private highlight note on A2", "rects": []},
                       {"kind": "highlight", "page": 5, "text": "second sentence on A2", "color": "terra",
                        "note": "private page note on A2", "rects": []}]})
        self.assertEqual(response.status_code, 200, response.text[:300])
        self._decide(task, review_id, "reopen")
        return dimensions

    def _record_work(self, task, key) -> dict:
        """What the author's own reads return for one record, field by field."""
        decisions = self.client.get(f"/api/tasks/{task}/decisions", headers=self.auth).json()["decisions"]
        coding = self.client.get(f"/api/tasks/{task}/coding/values/{key}", headers=self.auth).json()
        highlights = self.client.get(f"/api/tasks/{task}/highlights/{key}", headers=self.auth).json()["highlights"]
        return {"decision": next((row for row in decisions if row["zotero_key"] == key), None),
                "coding": (coding["values"], coding["notes"]),
                "highlights": [{field: row[field] for field in ("id", "page", "text", "color", "note", "created_at")}
                               for row in highlights]}

    def _work(self, task, keys) -> dict:
        return {label: self._record_work(task, key) for label, key in keys.items()}

    def _marks(self, task, keys) -> dict:
        """The duplicate mark of every record, read from the author's screening database."""
        from coscreen import tasks as tasks_mod
        from custom_backend import main as main_mod

        info = tasks_mod.find_task(task, main_mod.DATA_DIR)
        marks = {article.zotero_key: article.is_duplicate_of for article in db_mod.list_articles(
            main_mod._screener_db(info, self.username), include_duplicates=True)}
        return {label: marks.get(key) for label, key in keys.items()}

    def _keepers(self, task, keys) -> dict:
        members = _group(self.client, self.auth, task)["members"]
        return {label: next(member for member in members if member["zotero_key"] == key).get("review_keeper")
                for label, key in keys.items()}

    def _roles(self, task, keys) -> dict:
        return {row["zotero_key"]: row["member_role"] for row in self._export(task)}

    def _assert_work_unchanged(self, task, keys, before_work, before_tables, when):
        self.assertEqual(self._work_tables(task), before_tables, f"{when}: saved rows change")
        self.assertEqual(self._work(task, keys), before_work, f"{when}: saved values are no longer complete")

    def test_pair_merge_keeps_each_records_saved_work_complete_and_the_rest_waiting(self):
        task, keys = same_title_task(self.client, self.auth)
        review_id = _group(self.client, self.auth, task)["review_id"]
        dimensions = self._seed_work(task, review_id, keys)
        before_work = self._work(task, keys)
        before_tables = self._work_tables(task)
        design, setting = str(dimensions["Design"]), str(dimensions["Setting"])
        decision = before_work["A2"]["decision"]
        self.assertEqual((decision["decision"], decision["notes"]),
                         ("include", "private note on A2"))
        self.assertNotIn("tags", decision)
        excluded = before_work["B2"]["decision"]
        self.assertEqual((excluded["decision"], excluded.get("exclusion_reason", excluded.get("reason")),
                          excluded["notes"]), ("exclude", "Outside scope", "note on B2"))
        coding_a2 = ({design: "Cohort", setting: "Clinic"}, {design: "private coding note on A2"})
        self.assertEqual(before_work["A2"]["coding"], coding_a2)
        self.assertEqual([(row["page"], row["note"]) for row in before_work["A2"]["highlights"]],
                         [(3, "private highlight note on A2"), (5, "private page note on A2")])

        self._decide(task, review_id, "merge_selected", keys["A1"], [keys["A1"], keys["A2"]])

        # The pair: A2 is merged into A1 and keeps every value it had; A1 gains nothing from it.
        self.assertEqual(self._marks(task, keys), {"A1": None, "A2": keys["A1"], "B1": None, "B2": None, "C1": None})
        self.assertEqual(self._keepers(task, keys),
                         {"A1": keys["A1"], "A2": keys["A1"], "B1": None, "B2": None, "C1": None})
        self.assertIn(_group(self.client, self.auth, task)["status"], ("pending", "undecided"),
                      "merging one pair does not finish the review; the rest still waits")
        self.assertEqual(self._roles(task, keys), {keys["A1"]: "keeper", keys["A2"]: "merged", keys["B1"]: "unreviewed",
                                                   keys["B2"]: "unreviewed", keys["C1"]: "unreviewed"})
        self.assertEqual(merged_members(self._export(task)), {keys["A2"]: keys["A1"]})
        self._assert_work_unchanged(task, keys, before_work, before_tables, "after the pair merge")
        after = self._work(task, keys)
        self.assertEqual(after["A2"]["decision"], before_work["A2"]["decision"])
        self.assertEqual(after["A2"]["coding"], coding_a2)
        self.assertEqual(after["A1"]["decision"]["notes"], "note on A1")
        self.assertEqual(after["A1"]["coding"], ({design: "RCT"}, {design: "coding note on A1"}))
        self.assertEqual(after["A1"]["highlights"], [])

        # The other three records wait for their own handling and keep their own values.
        for label in ("B1", "B2", "C1"):
            self.assertIsNone(self._marks(task, keys)[label])
            self.assertIsNone(self._keepers(task, keys)[label])
            self.assertEqual(after[label], before_work[label])

        # They can still be handled one by one afterwards.
        self._decide(task, review_id, "merge_selected", keys["B1"], [keys["B1"], keys["B2"]])
        self.assertEqual(self._roles(task, keys), {keys["A1"]: "keeper", keys["A2"]: "merged", keys["B1"]: "keeper",
                                                   keys["B2"]: "merged", keys["C1"]: "unreviewed"})
        self._decide(task, review_id, "not_duplicate")
        self.assertEqual(_group(self.client, self.auth, task)["status"], "not_duplicate")
        self.assertEqual(self._roles(task, keys)[keys["C1"]], "standalone")
        self._assert_work_unchanged(task, keys, before_work, before_tables, "after the other records were handled")
        response = self.client.post(f"/api/tasks/{task}/title-duplicate-undo", headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text[:200])
        self.assertEqual(self._roles(task, keys), {keys["A1"]: "keeper", keys["A2"]: "merged", keys["B1"]: "keeper",
                                                   keys["B2"]: "merged", keys["C1"]: "unreviewed"})
        self._assert_work_unchanged(task, keys, before_work, before_tables, "after the undo")

    def test_undoing_the_pair_merge_brings_the_merged_record_back_with_its_values(self):
        task, keys = same_title_task(self.client, self.auth)
        review_id = _group(self.client, self.auth, task)["review_id"]
        dimensions = self._seed_work(task, review_id, keys)
        before_work = self._work(task, keys)
        before_tables = self._work_tables(task)

        self._decide(task, review_id, "merge_selected", keys["A1"], [keys["A1"], keys["A2"]])
        self.assertEqual(self._marks(task, keys)["A2"], keys["A1"])
        self.assertTrue(self._list(task)["undo_available"])
        self._assert_work_unchanged(task, keys, before_work, before_tables, "while A2 is merged")

        response = self.client.post(f"/api/tasks/{task}/title-duplicate-undo", headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text[:200])

        # A2 is its own record again: no mark, no keeper, back in the unreviewed group.
        self.assertEqual(self._marks(task, keys), dict.fromkeys(keys))
        self.assertEqual(self._keepers(task, keys), dict.fromkeys(keys))
        self.assertEqual(_group(self.client, self.auth, task)["status"], "pending")
        rows = self._export(task)
        self.assertEqual({row["zotero_key"]: row["member_role"] for row in rows},
                         dict.fromkeys(keys.values(), "unreviewed"))
        self.assertEqual(merged_members(rows), {})
        self.assertTrue(all(row["merged_into_key"] == "" for row in rows))
        # ... and its values are the ones it had before the merge.
        self._assert_work_unchanged(task, keys, before_work, before_tables, "after the undo")
        back = self._work(task, keys)["A2"]
        design, setting = str(dimensions["Design"]), str(dimensions["Setting"])
        self.assertEqual(back["decision"], before_work["A2"]["decision"])
        self.assertEqual(back["decision"]["notes"], "private note on A2")
        self.assertEqual(back["coding"], ({design: "Cohort", setting: "Clinic"}, {design: "private coding note on A2"}))
        self.assertEqual([(row["page"], row["note"]) for row in back["highlights"]],
                         [(3, "private highlight note on A2"), (5, "private page note on A2")])

    def test_private_notes_of_a_merged_record_reach_no_shared_view(self):
        from custom_backend import auth as auth_mod

        task, keys = same_title_task(self.client, self.auth)
        review_id = _group(self.client, self.auth, task)["review_id"]
        self._seed_work(task, review_id, keys)
        self._decide(task, review_id, "merge_selected", keys["A1"], [keys["A1"], keys["A2"]])

        def no_private_text(response, where):
            for note in self.PRIVATE_NOTES:
                self.assertNotIn(note, response.text, f"{where} carries a private note")

        # Task-level payloads and exports describe the records, never the notes saved on them.
        for path in ("/title-duplicate-reviews?limit=25&offset=0&view=all", "/title-duplicate-reviews/export",
                     "/team-progress", "/import-batches?limit=5&offset=0", "/import-review-summary"):
            no_private_text(self.client.get(f"/api/tasks/{task}{path}", headers=self.auth), path)

        def account(name):
            user = auth_mod.create_user(name, "Same-Title-Review-2026")
            token = auth_mod.create_access_token(user["id"], user["username"])
            return user["username"], {"Authorization": "Bearer " + token}

        stranger_name, stranger = account("sametitle" + uuid.uuid4().hex[:8])
        member_name, member = account("sametitle" + uuid.uuid4().hex[:8])
        # A team member may open the task but only ever sees their own workspace
        # (invites exist in the server mode only).
        own = f"/api/tasks/{task}"
        reads = ("/decisions", f"/coding/values/{keys['A2']}", f"/highlights/{keys['A2']}",
                 "/title-duplicate-reviews?limit=25&offset=0&view=all", "/title-duplicate-reviews/export",
                 "/team-progress", "/export/decisions", "/export/highlights")
        with mock.patch.dict(os.environ, {"REVIEWFLOW_MODE": "server"}):
            invite = self.client.post(own + "/collaboration/invite", headers=self.auth,
                                      json={"username": member_name, "role": "coder"})
            self.assertEqual(invite.status_code, 201, invite.text[:300])
            for name, headers in ((stranger_name, stranger), (member_name, member)):
                for path in reads:
                    no_private_text(self.client.get(own + path, headers=headers), f"{path} as another account")
                    # Naming the author as the screener must not open the author's workspace.
                    response = self.client.get(f"{own}{path}{'&' if '?' in path else '?'}screener={self.username}",
                                               headers=headers)
                    no_private_text(response, f"{path}?screener=<author> as another account")
            for path in (f"/coding/values/{keys['A2']}", "/title-duplicate-reviews?limit=25&offset=0&view=all",
                         "/title-duplicate-reviews/export"):
                response = self.client.get(
                    f"{own}{path}{'&' if '?' in path else '?'}screener={self.username}", headers=member)
                self.assertIn(response.status_code, (403, 404),
                              f"naming the author as screener must be refused: {path}")
            # The member's own workspace of this task is empty; the author's values did not move into it.
            self.assertEqual(self.client.get(own + "/decisions", headers=member).json()["decisions"], [])
            coding = self.client.get(own + f"/coding/values/{keys['A2']}", headers=member).json()
            self.assertEqual((coding["values"], coding["notes"]), ({}, {}))
            highlights = self.client.get(own + f"/highlights/{keys['A2']}", headers=member)
            self.assertEqual(highlights.json()["highlights"], [])


def _node_exe():
    return shutil.which("node")


@unittest.skipIf(os.environ.get("CI") == "true", "真实浏览器钉需本地图形会话")
class WorkspaceBrowserNailTests(unittest.TestCase):
    """真浏览器钉子（未配置 playwright 时如实 skip，不冒充通过）。"""

    @unittest.skipUnless(os.environ.get("REVIEWFLOW_PLAYWRIGHT") and os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
                         "playwright runtime not configured")
    def test_shortcut_and_explanations_in_browser(self):
        exe = _node_exe()
        if exe is None:
            self.skipTest("node 不可用")
        proc = subprocess.run(
            [exe, "--test", "--test-reporter=tap", str(REPO / "build" / "tests" / "test_title_duplicate_review_shortcut_browser.cjs")],
            cwd=REPO, capture_output=True, text=True, encoding="utf-8", timeout=600,
            env=dict(os.environ))
        self.assertEqual(proc.returncode, 0, proc.stdout[-3000:] + proc.stderr[-3000:])
        self.assertIn("# pass 2", proc.stdout, proc.stdout[-3000:])
        self.assertIn("# fail 0", proc.stdout, proc.stdout[-3000:])
