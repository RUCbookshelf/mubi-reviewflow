"""Arbitration done on the pages takes effect in the team workflow (2.1.7).

The blind-arbitration page and the merge-arbitration page write plain records,
while the workflow gates read per-item attestations that only the backend's
per-item arbitration route produced. These tests drive the real routes of a
real team task (team building transplanted from test_216_team_flow_api_matrix.py):

1. archiving on the page gives a final status in the workflow, puts the item
   into the next-stage queue, locks the votes and writes attestation + seal;
2. votes changed after the page was opened requeue the item at archive;
3. how votes are compared (a later vote by a new member is not a change, a
   changed reason is);
4. finalized items cannot be decided again and are marked in the queue;
5. an archive written before this change is sealed when the page opens;
6. a seal that stopped half-way resumes on the next open;
7. a sealing error never blocks the archive;
8. votes that differ inside the write window are not sealed;
9. a team without the per-item roster skips sealing and still archives;
10. a second arbitrator does not see items finalized by the first;
11. items a member has not screened yet are sealed on a later open;
12. saves of the merge page take effect (server source and CSV upload);
13. a personal task keeps the plain archive;
14. the full-text stage follows the same path;
15. readers keep earlier decisions when a later record holds only some keys;
16. the readiness check reads each member's votes once per stage;
17. an item the other arbitrator finalizes while this archive is between its
    two windows refuses the archive, so no record contradicts the workflow;
18. a vote left by a library outside the roster, or a record the workflow does
    not track, does not stop the other items from taking effect;
19. a failed archive lookup is reported as pending;
20. on the merge page a vote the page could not read counts as a change, a
    vote cast after the page was drawn does not;
21. a vote that lands between the two windows never gives a seal;
22. a second backend instance registered in the same process does not change
    how this app seals.

Run: pytest build/tests/test_2_1_7_page_arbitration_effect.py
"""
from __future__ import annotations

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
from unittest import mock

from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# The same way as the other arbitration tests: the environment is set before
# anything of the product is imported, and every test works on tasks it
# creates itself inside this data directory.
fixture = tempfile.TemporaryDirectory(prefix="rf_217_page_arb_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

_UPSERT_LIBRARY = (
    "INSERT INTO team_vote_revision_meta (singleton, format_version,"
    " library_id, seeded_stage1, seeded_stage2, advances)"
    " VALUES (1, 2, ?, 0, 0, 0) ON CONFLICT(singleton) DO UPDATE SET"
    " library_id=excluded.library_id")
_INSERT_ARTICLE = (
    "INSERT INTO articles (zotero_key, title, is_duplicate_of, import_order)"
    " VALUES (?, ?, NULL, ?)")
_LATCH = "UPDATE workflow_state SET team_latched=1 WHERE singleton=1"
CONFLICT = "PK1"     # members disagree
AGREED_IN = "PK2"    # everyone includes
AGREED_OUT = "PK3"   # everyone excludes
REASON = "人群不符"
THIRD_NOTE = "third member"


def _borrowed_writer(path):
    conn = sqlite3.connect(str(path), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("BEGIN IMMEDIATE")
    return conn


class PageArbitrationEffectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient

        from custom_backend import auth as auth_mod
        from custom_backend import main as main_mod

        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.main_mod = main_mod
        cls.users = {}
        for name in ("p217owner", "p217a", "p217b", "p217c", "p217r2", "p217x",
                     "p217.mail@example.test"):
            user = auth_mod.create_user(name, "P217-Page-Arb-2026")
            cls.users[name] = {
                "user_id": user["id"], "username": user["username"],
                "token": auth_mod.create_access_token(user["id"], user["username"]),
            }

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        fixture.cleanup()

    @classmethod
    def _auth(cls, name):
        return {"Authorization": "Bearer " + cls.users[name]["token"]}

    # ------------------------------------------------------------------
    # team building (the recipe of test_216_team_flow_api_matrix.py)
    # ------------------------------------------------------------------
    task_id: dict = {}
    collab_path: dict = {}
    instance_id: dict = {}
    user_db: dict = {}
    keys: dict = {}

    @classmethod
    def _build_team(cls, label, keys, coders=(), *, arbitrators=(), libraries=(),
                    team=True):
        collab = importlib.import_module("coscreen.task_collaboration")
        cdb = importlib.import_module("coscreen.db")
        wf = importlib.import_module("coscreen.review_workflow")
        tasks = importlib.import_module("coscreen.tasks")
        tf = importlib.import_module("coscreen.team_terminal_facts")
        tr = importlib.import_module("coscreen.team_terminal_registry")
        receipts = importlib.import_module("coscreen.team_flow_receipts")
        tsl = importlib.import_module("custom_backend.team_source_lifecycle")
        coding_evidence = importlib.import_module("coscreen.coding_evidence")
        arbitration = importlib.import_module("coscreen.screening_arbitration")
        session = importlib.import_module("coscreen.arbitration_session")

        owner = cls.users["p217owner"]
        owner_uid = owner["user_id"]
        task_id = cls.client.post(
            "/api/tasks", json={"name": f"p217-{label}-" + uuid.uuid4().hex[:8]},
            headers=cls._auth("p217owner")).json()["task_id"]
        info = tasks.find_task(task_id, cls.main_mod.DATA_DIR)
        task_dir = info.dir
        collab_path = collab.shared_store_path(task_dir)
        if not collab_path.is_file():
            collab.initialize_task_store(
                task_dir, task_id=task_id, owner_user_id=owner_uid,
                owner_username=owner["username"])
        collab.set_business_role(
            collab_path, actor_user_id=owner_uid, user_id=owner_uid,
            business_role="reconciler", task_id=task_id)
        members = tuple(coders) + tuple(arbitrators)
        cls.user_db[label] = {
            "p217owner": task_dir / f"{tasks.slugify_screener(owner['username'])}.db"}
        cls.user_db[label].update({
            name: task_dir / f"{tasks.slugify_screener(cls.users[name]['username'])}.db"
            for name in tuple(libraries) + members})
        for name in coders:
            uid = cls.users[name]["user_id"]
            collab.grant_role(collab_path, actor_user_id=owner_uid,
                              user_id=uid, role="coder", task_id=task_id)
            collab.set_business_role(
                collab_path, actor_user_id=owner_uid, user_id=uid,
                business_role="coder", task_id=task_id)
        for name in arbitrators:
            uid = cls.users[name]["user_id"]
            collab.grant_role(collab_path, actor_user_id=owner_uid,
                              user_id=uid, role="reconciler", task_id=task_id)
            collab.set_business_role(
                collab_path, actor_user_id=owner_uid, user_id=uid,
                business_role="reconciler", task_id=task_id)
        articles = [(key, f"P217 {key}", index) for index, key in enumerate(keys)]
        for name, path in cls.user_db[label].items():
            cdb.init_db(path)
            wf.migrate(path)
            tf.prepare_team_terminal_facts(path)
            receipts.prepare_team_flow_receipts(path)
            coding_evidence.ensure_fields(path)
            conn = sqlite3.connect(str(path), timeout=15)
            try:
                conn.execute("PRAGMA foreign_keys=ON")
                uid = cls.users[name]["user_id"]
                if name != "p217owner":
                    conn.execute(_UPSERT_LIBRARY, ("%032x" % uid,))
                conn.executemany(_INSERT_ARTICLE, articles)
                if name == "p217owner" and team:
                    conn.execute(_LATCH)
                conn.commit()
            finally:
                conn.close()
        tr.prepare_team_terminal_registry(collab_path)
        arbitration.prepare_arbitration_attestation_storage(collab_path)
        session.prepare_team_session_storage(str(collab_path))
        with closing(sqlite3.connect(str(collab_path))) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT task_instance_id FROM main.team_task_protocol"
                " LIMIT 1").fetchone()
        instance_id = str(row["task_instance_id"]) if row is not None else ""
        tf.prepare_team_terminal_facts(collab_path)
        receipts.prepare_team_flow_receipts(collab_path)
        for name in coders:
            uid = cls.users[name]["user_id"]
            library = "%032x" % uid
            token = tsl.make_source_identity(
                task_dir=task_dir, source_path=cls.user_db[label][name],
                source_user_id=uid, source_library_id=library)
            writer = _borrowed_writer(collab_path)
            try:
                tr.register_source_on(
                    writer, task_instance_id=instance_id, source_user_id=uid,
                    source_library_id=library, source_path_identity=token,
                    registration_id=f"reg-p217-{label}-{name}")
                writer.commit()
            finally:
                writer.close()
        cls.task_id[label] = task_id
        cls.collab_path[label] = collab_path
        cls.instance_id[label] = instance_id
        cls.keys[label] = list(keys)

    @classmethod
    def _api(cls, label):
        return f"/api/tasks/{cls.task_id[label]}"

    @classmethod
    def _info(cls, label):
        tasks = importlib.import_module("coscreen.tasks")
        return tasks.find_task(cls.task_id[label], cls.main_mod.DATA_DIR)

    # ------------------------------------------------------------------
    # actions
    # ------------------------------------------------------------------
    def _vote(self, label, name, key, decision, *, stage="screen", reason="", expect=200,
              notes=""):
        route = "decisions" if stage == "screen" else "stage2/decisions"
        resp = self.client.post(
            f"{self._api(label)}/{route}",
            json={"zotero_key": key, "decision": decision, "reason": reason,
                  "notes": notes, "tags": None},
            headers=self._auth(name))
        self.assertEqual(resp.status_code, expect,
                         (name, key, stage, resp.status_code, resp.text[:300]))
        return resp

    def _set_modes(self, label, mode):
        base = self._api(label)
        settings = self.client.get(f"{base}/workflow-settings", headers=self._auth("p217owner")).json()
        for value in settings["stages"].values():
            value["mode"] = mode
        resp = self.client.put(
            f"{base}/workflow-settings", headers=self._auth("p217owner"),
            json={"expected_version": settings["version"], "stages": settings["stages"],
                  "evidence_required_field_ids": []})
        self.assertEqual(resp.status_code, 200, resp.text)

    def _status(self, label, stage="screen"):
        resp = self.client.post(
            f"{self._api(label)}/work-items/{stage}/keyed",
            json={"zotero_keys": self.keys[label]}, headers=self._auth("p217owner"))
        self.assertEqual(resp.status_code, 200, resp.text)
        return {key: item["stage_status"]["status"]
                for key, item in resp.json()["items_by_key"].items()}

    def _queue(self, label, stage):
        resp = self.client.get(f"{self._api(label)}/work-queue/{stage}",
                               headers=self._auth("p217owner"))
        self.assertEqual(resp.status_code, 200, resp.text)
        return sorted(item["key"] for item in resp.json()["queue"])

    SESSION = "/screening-arbitrations/session"

    def _open(self, label, stage="stage1", who="p217owner"):
        resp = self.client.get(f"{self._api(label)}{self.SESSION}", params={"stage": stage},
                               headers=self._auth(who))
        self.assertEqual(resp.status_code, 200, resp.text[:400])
        return resp

    def _decide(self, label, key, decision="include", reason="", stage="stage1",
                who="p217owner", expect=200):
        resp = self.client.post(
            f"{self._api(label)}{self.SESSION}/item",
            json={"stage": stage, "zotero_key": key, "decision": decision, "reason": reason},
            headers=self._auth(who))
        self.assertEqual(resp.status_code, expect,
                         (key, resp.status_code, resp.text[:300]))
        return resp

    def _finish(self, label, stage="stage1", who="p217owner", expect=200):
        resp = self.client.post(f"{self._api(label)}{self.SESSION}/finish",
                                json={"stage": stage}, headers=self._auth(who))
        self.assertEqual(resp.status_code, expect,
                         (resp.status_code, resp.text[:400]))
        return resp

    def _seals(self, label, stage="stage1"):
        from custom_backend import arbitration_session_api as api
        from coscreen import team_terminal_facts as tf

        conn = api._ro_collab(self.collab_path[label])
        try:
            return {
                str(seal["payload"]["item_key"]): str(seal["payload"]["final_decision"])
                for seal in tf.list_seals_on(conn, task_instance_id=self.instance_id[label],
                                             stage=stage)
                if seal["payload"].get("kind") == "adjudicated"}
        finally:
            conn.close()

    def _records(self, label):
        with closing(sqlite3.connect(str(self.collab_path[label]))) as conn:
            rows = conn.execute(
                "SELECT id, records_json FROM screening_arbitrations ORDER BY id").fetchall()
        return [(row[0], json.loads(row[1])) for row in rows]

    def _attestations(self, label):
        with closing(sqlite3.connect(str(self.collab_path[label]))) as conn:
            return conn.execute("SELECT COUNT(*) FROM screening_arbitration_attestations").fetchone()[0]

    def _code(self, resp):
        return resp.json().get("detail", {}).get("error_code")

    @staticmethod
    def _shapes(items):
        return [(item["zotero_key"], item["status"], item.get("finalized")) for item in items]

    @staticmethod
    def _rows(record):
        """``zotero_key -> (arbitration_status, final_decision)`` of a record or its rows."""
        rows = record["records"] if isinstance(record, dict) else record
        return {row["zotero_key"]: (row["arbitration_status"], row.get("final_decision"))
                for row in rows}

    # ---- the conflict team: two members, three items -------------------

    def _conflict_team(self, label, coders=("p217a", "p217b")):
        self._build_team(label, (CONFLICT, AGREED_IN, AGREED_OUT), coders)
        for name in coders:
            self._vote(label, name, CONFLICT, "include" if name == "p217a" else "exclude")
            self._vote(label, name, AGREED_IN, "include")
            self._vote(label, name, AGREED_OUT, "exclude")
        self._set_modes(label, "paused")

    # ------------------------------------------------------------------
    # 1. the archive takes effect
    # ------------------------------------------------------------------

    def test_archive_on_the_page_takes_effect_in_the_workflow(self):
        label = "effect"
        self._conflict_team(label)
        opened = self._open(label)
        self.assertEqual(opened.status_code, 200, opened.text)
        self.assertEqual([item["zotero_key"] for item in opened.json()["items"]], [CONFLICT])
        self.assertEqual(opened.json()["items"][0]["status"], "pending")
        self.assertNotIn("finalized", opened.json()["items"][0])

        decided = self._decide(label, CONFLICT, "include")
        # The decide response keeps its shape; the queue item is not expanded there.
        self.assertEqual(decided.json()["item"], {"zotero_key": CONFLICT, "status": "decided"})
        finished = self._finish(label)
        payload = finished.json()
        self.assertEqual(payload["status"], "completed")
        self.assertEqual(payload["workflow"]["sealed"], [CONFLICT])
        self.assertEqual(payload["workflow"]["pending"], {})
        self.assertIsNone(payload["workflow"]["error"])
        self.assertIsNone(payload["workflow"]["unavailable"])
        item = payload["items"][0]
        self.assertEqual((item["zotero_key"], item["status"], item.get("finalized")),
                         (CONFLICT, "decided", True))

        self.assertEqual(self._status(label), {CONFLICT: "final_include",
                                              AGREED_IN: "final_include",
                                              AGREED_OUT: "final_exclude"})
        self.assertEqual(self._queue(label, "fulltext"), sorted([CONFLICT, AGREED_IN]))
        self.assertEqual(self._seals(label), {CONFLICT: "include"})
        self.assertEqual(self._attestations(label), 1)

        records = self._records(label)
        self.assertEqual(len(records), 2, "the sealing record and the complete record")
        latest_id, latest = records[-1]
        self.assertEqual(self._rows(latest),
                         {CONFLICT: ("adjudicated", "include"),
                          AGREED_IN: ("agreed", "include"),
                          AGREED_OUT: ("agreed", "exclude")})
        self.assertEqual(payload["record"]["id"], latest_id)
        self.assertTrue(any(column.startswith("decision_") for column in latest[0]))

        # Votes of a finalized item are history: a member cannot change them any more.
        self._set_modes(label, "all")
        self._vote(label, "p217b", CONFLICT, "include", expect=409)

    # ------------------------------------------------------------------
    # 2. votes changed after the page was opened
    # ------------------------------------------------------------------

    def _three_member_conflict(self, label):
        self._build_team(label, (CONFLICT,), ("p217a", "p217b", "p217c"))
        self._vote(label, "p217a", CONFLICT, "include")
        self._vote(label, "p217b", CONFLICT, "exclude")
        # A note of their own: two members whose decision packages are identical
        # cannot be merged (the merge page rejects them as duplicate imports).
        self._vote(label, "p217c", CONFLICT, "exclude", notes=THIRD_NOTE)
        self._set_modes(label, "paused")

    def test_vote_change_after_open_requeues_the_item_at_archive(self):
        label = "votechange"
        self._three_member_conflict(label)
        self._open(label)
        self._decide(label, CONFLICT, "include")
        self._set_modes(label, "all")
        self._vote(label, "p217c", CONFLICT, "include", notes=THIRD_NOTE)   # still a conflict
        self._set_modes(label, "paused")

        refused = self._finish(label, expect=409)
        self.assertEqual(self._code(refused), "arbitration_votes_changed")
        self.assertEqual(self._seals(label), {})
        self.assertEqual(self._records(label), [])

        reopened = self._open(label).json()
        self.assertEqual(reopened["status"], "open")
        self.assertEqual(self._shapes(reopened["items"]), [(CONFLICT, "pending", None)])
        self._decide(label, CONFLICT, "include")
        self.assertEqual(self._finish(label).json()["workflow"]["sealed"], [CONFLICT])

    def test_opening_again_requeues_a_decided_item_whose_votes_changed(self):
        label = "openrequeue"
        self._three_member_conflict(label)
        self._open(label)
        self._decide(label, CONFLICT, "include")
        self._set_modes(label, "all")
        self._vote(label, "p217c", CONFLICT, "include", notes=THIRD_NOTE)   # still a conflict
        self._set_modes(label, "paused")

        reopened = self._open(label).json()
        self.assertEqual(reopened["status"], "open")
        self.assertEqual(self._shapes(reopened["items"]), [(CONFLICT, "pending", None)])
        self._decide(label, CONFLICT, "exclude", reason=REASON)
        self.assertEqual(self._finish(label).json()["workflow"]["sealed"], [CONFLICT])

    # ------------------------------------------------------------------
    # 3. how votes are compared
    # ------------------------------------------------------------------

    def test_unit_votes_changed_only_looks_at_members_who_voted_before(self):
        from coscreen.arbitration_session import votes_changed

        before = [{"name": "a", "decision": "include", "reason": ""},
                  {"name": "b", "decision": "exclude", "reason": "off topic"}]
        self.assertFalse(votes_changed(before, before))
        # A member who votes later is not a change.
        self.assertFalse(votes_changed(before, before + [{"name": "c", "decision": "include", "reason": ""}]))
        # Order does not matter.
        self.assertFalse(votes_changed(before, list(reversed(before))))
        # A changed decision, a changed reason and a removed vote are changes.
        self.assertTrue(votes_changed(before, [{"name": "a", "decision": "exclude", "reason": ""},
                                               {"name": "b", "decision": "exclude", "reason": "off topic"}]))
        self.assertTrue(votes_changed(before, [{"name": "a", "decision": "include", "reason": ""},
                                               {"name": "b", "decision": "exclude", "reason": "other"}]))
        self.assertTrue(votes_changed(before, [{"name": "a", "decision": "include", "reason": ""}]))
        self.assertFalse(votes_changed([], before))
        self.assertFalse(votes_changed(None, None))

    def test_vote_of_a_member_who_joined_later_is_not_a_change(self):
        label = "latevote"
        self._build_team(label, (CONFLICT,), ("p217a", "p217b", "p217c"))
        self._vote(label, "p217a", CONFLICT, "include")
        self._vote(label, "p217b", CONFLICT, "exclude")
        self._set_modes(label, "paused")
        self._open(label)
        self._decide(label, CONFLICT, "include")
        finished = self._finish(label).json()
        # The third member has not screened the item: the workflow is not ready for it.
        self.assertEqual(finished["workflow"]["sealed"], [])
        self.assertEqual(finished["workflow"]["pending"], {CONFLICT: "pending_screening"})
        self.assertEqual(finished["status"], "completed")
        self.assertEqual(self._seals(label), {})
        self.assertEqual(self._status(label)[CONFLICT], "awaiting_members")

        self._set_modes(label, "all")
        self._vote(label, "p217c", CONFLICT, "include", notes=THIRD_NOTE)   # still a conflict
        self._set_modes(label, "paused")
        reopened = self._open(label).json()
        self.assertEqual(reopened["status"], "completed", "the old archive stays archived")
        self.assertEqual(reopened["workflow"]["pending"], {})
        self.assertEqual(reopened["workflow"]["sealed"], [CONFLICT])
        self.assertEqual(reopened["items"][0].get("finalized"), True)
        self.assertEqual(self._seals(label), {CONFLICT: "include"})
        self.assertEqual(self._status(label)[CONFLICT], "final_include")

    def test_changed_exclusion_reason_requeues_the_item(self):
        label = "reasonchange"
        self._build_team(label, (CONFLICT,), ("p217a", "p217b"))
        self._vote(label, "p217a", CONFLICT, "exclude", reason=REASON)
        self._vote(label, "p217b", CONFLICT, "include")
        self._set_modes(label, "paused")
        self._open(label)
        self._decide(label, CONFLICT, "include")
        self._set_modes(label, "all")
        self._vote(label, "p217a", CONFLICT, "exclude", reason="主题不符")
        self._set_modes(label, "paused")
        refused = self._finish(label, expect=409)
        self.assertEqual(self._code(refused), "arbitration_votes_changed")
        self.assertEqual(self._seals(label), {})

    # ------------------------------------------------------------------
    # 4. finalized items
    # ------------------------------------------------------------------

    def test_finalized_items_cannot_be_decided_again_and_leak_nothing(self):
        label = "finalized"
        self._conflict_team(label)
        self._open(label)
        self._decide(label, CONFLICT, "include")
        self._finish(label)

        refused = self._decide(label, CONFLICT, "exclude", reason=REASON, expect=409)
        self.assertEqual(self._code(refused), "arbitration_item_finalized")

        reopened = self._open(label).json()
        self.assertEqual(self._shapes(reopened["items"]), [(CONFLICT, "decided", True)])
        # The decided item carries the arbitrator's own conclusion and the time of it.
        # Everything else that is new carries keys and reason codes only.
        own = {item["zotero_key"]: item.get("decision") for item in reopened["items"]}
        self.assertEqual(own, {CONFLICT: "include"})
        without_own = [{key: value for key, value in item.items()
                        if key not in ("decision", "decided_at")}
                       for item in reopened["items"]]
        text = json.dumps({"workflow": reopened["workflow"],
                           "items": without_own}, ensure_ascii=False)
        for name in ("p217owner", "p217a", "p217b"):
            self.assertNotIn(name, text)
        for forbidden in ("decision_", "include", "exclude", REASON, "example.test"):
            self.assertNotIn(forbidden, text)

    # ------------------------------------------------------------------
    # 5. an archive written before this change
    # ------------------------------------------------------------------

    def _plain_archive(self, label):
        """Archive without sealing, the way pages did before this change."""
        from coscreen import arbitration_session as session_mod

        self._open(label)
        self._decide(label, CONFLICT, "include")
        store = self.collab_path[label]
        with closing(sqlite3.connect(str(store))) as conn:
            conn.row_factory = sqlite3.Row
            arbitrator = conn.execute("SELECT arbitrator_id FROM arbitration_session").fetchone()[0]
        payload = session_mod.finish(
            store, task_id=self.task_id[label], stage="stage1",
            db_files=self._info(label).db_files, arbitrator_id=arbitrator)
        self.assertEqual(payload["status"], "completed")
        self.assertEqual(self._seals(label), {})
        self.assertEqual(len(self._records(label)), 1)

    def test_old_archive_is_sealed_when_the_page_opens(self):
        label = "oldarchive"
        self._conflict_team(label)
        self._plain_archive(label)
        self.assertEqual(self._status(label)[CONFLICT], "awaiting_arbitration")

        reopened = self._open(label)
        self.assertEqual(reopened.status_code, 200, reopened.text)
        payload = reopened.json()
        self.assertEqual(payload["status"], "completed")
        self.assertEqual(payload["items"][0].get("finalized"), True)
        self.assertEqual(payload["workflow"]["sealed"], [CONFLICT])
        self.assertEqual(payload["workflow"]["pending"], {})
        self.assertEqual(self._seals(label), {CONFLICT: "include"})
        self.assertEqual(self._attestations(label), 1)
        records = self._records(label)
        self.assertEqual(len(records), 2, "the sealing adds its own record only")
        self.assertEqual(self._rows(records[0][1])[CONFLICT], ("adjudicated", "include"))
        # The most recent arbitration record is still the complete archive.
        latest = self.client.get(f"{self._api(label)}/screening-arbitrations/latest?stage=stage1",
                                 headers=self._auth("p217owner"))
        self.assertEqual(latest.status_code, 200, latest.text)
        self.assertEqual(latest.json()["id"], records[0][0])
        self.assertEqual(self._status(label)[CONFLICT], "final_include")

        # Opening again changes nothing.
        again = self._open(label).json()
        self.assertEqual(again["workflow"]["pending"], {})
        self.assertEqual(again["workflow"]["sealed"], [], "already effective: nothing to seal")
        self.assertEqual(self._attestations(label), 1)
        self.assertEqual(len(self._records(label)), 2)

    def test_old_archive_with_changed_votes_requeues_the_item(self):
        label = "oldvotes"
        self._three_member_conflict(label)
        self._plain_archive(label)
        self._set_modes(label, "all")
        self._vote(label, "p217c", CONFLICT, "include", notes=THIRD_NOTE)   # still a conflict
        self._set_modes(label, "paused")

        reopened = self._open(label).json()
        self.assertEqual(reopened["status"], "open", "the archive opens again")
        self.assertEqual(self._shapes(reopened["items"]), [(CONFLICT, "pending", None)])
        self.assertEqual(self._seals(label), {})
        self._decide(label, CONFLICT, "include")
        self.assertEqual(self._finish(label).json()["workflow"]["sealed"], [CONFLICT])

    # ------------------------------------------------------------------
    # 6. a seal that stopped half-way
    # ------------------------------------------------------------------

    def test_seal_that_stopped_half_way_resumes_on_the_next_open(self):
        label = "halfway"
        self._conflict_team(label)
        self._open(label)
        self._decide(label, CONFLICT, "include")
        from custom_backend import arbitration_session_api as api
        with mock.patch.object(api, "run_team_arbitration_finish",
                               side_effect=RuntimeError("commit window failed")):
            finished = self._finish(label).json()
        self.assertEqual(finished["status"], "completed", "the archive is not blocked")
        self.assertTrue(finished["workflow"]["error"])
        self.assertEqual(finished["workflow"]["sealed"], [])
        self.assertEqual(self._seals(label), {})
        self.assertEqual(self._status(label)[CONFLICT], "awaiting_arbitration")

        reopened = self._open(label).json()
        self.assertEqual(reopened["status"], "completed")
        self.assertEqual(reopened["workflow"]["error"], None)
        self.assertEqual(reopened["workflow"]["sealed"], [CONFLICT])
        self.assertEqual(self._seals(label), {CONFLICT: "include"})
        self.assertEqual(self._attestations(label), 1, "one attestation, not two")

    # ------------------------------------------------------------------
    # 7. a sealing error never blocks the archive
    # ------------------------------------------------------------------

    def test_sealing_error_does_not_block_the_archive(self):
        label = "sealerror"
        self._conflict_team(label)
        self._open(label)
        self._decide(label, CONFLICT, "include")
        from custom_backend import arbitration_session_api as api
        with mock.patch.object(api, "run_team_arbitration_seal",
                               side_effect=sqlite3.OperationalError("database is locked")):
            finished = self._finish(label).json()
        self.assertEqual(finished["status"], "completed")
        self.assertTrue(finished["workflow"]["error"])
        self.assertEqual(finished["workflow"]["pending"], {CONFLICT: "not_sealed"})
        self.assertEqual(len(self._records(label)), 1)
        self.assertEqual(self._status(label)[CONFLICT], "awaiting_arbitration")

        reopened = self._open(label).json()
        self.assertEqual(reopened["workflow"]["sealed"], [CONFLICT])
        self.assertEqual(self._seals(label), {CONFLICT: "include"})

    def test_unknown_seal_outcome_is_reported_and_retried(self):
        label = "unknown"
        self._conflict_team(label)
        self._open(label)
        self._decide(label, CONFLICT, "include")
        from custom_backend import arbitration_session_api as api
        with mock.patch.object(api, "run_team_arbitration_finish",
                               return_value={"outcome": "unknown", "result": None}):
            finished = self._finish(label).json()
        self.assertEqual(finished["status"], "completed")
        self.assertEqual(finished["workflow"]["error"], "team_flow_unknown_outcome")
        reopened = self._open(label).json()
        self.assertEqual(reopened["workflow"]["sealed"], [CONFLICT])
        self.assertEqual(self._attestations(label), 1)

    # ------------------------------------------------------------------
    # 8. votes differ inside the write window
    # ------------------------------------------------------------------

    def test_votes_that_differ_inside_the_write_window_are_not_sealed(self):
        label = "window"
        self._conflict_team(label)
        from custom_backend import arbitration_session_api as api
        from coscreen import tasks as tasks_mod

        user = self.users["p217owner"]
        names = [tasks_mod.slugify_screener(self.users[name]["username"])
                 for name in ("p217a", "p217b")]
        result = api.run_team_arbitration_seal(
            self.main_mod.app.state.review_workflow, self._info(label),
            {"user_id": user["user_id"], "username": user["username"]},
            stage="stage1", decisions={CONFLICT: ("include", "")},
            page_votes={CONFLICT: [{"name": names[0], "decision": "exclude", "reason": ""},
                                   {"name": names[1], "decision": "exclude", "reason": ""}]},
            request_id=str(uuid.uuid4()), request_sha256="0" * 64)
        self.assertEqual(result, {"sealed": [], "pending": {CONFLICT: "votes_changed"}})
        self.assertEqual(self._seals(label), {})
        self.assertEqual(self._attestations(label), 0)

    # ------------------------------------------------------------------
    # 9. a team without the per-item roster
    # ------------------------------------------------------------------

    def test_team_without_the_per_item_roster_skips_sealing(self):
        label = "noroster"
        self._build_team(label, (CONFLICT,), ("p217a",), libraries=("p217x",))
        self._vote(label, "p217a", CONFLICT, "include")
        from coscreen import db as db_mod
        db_mod.save_decision(self.user_db[label]["p217x"], CONFLICT, "exclude",
                             exclusion_reason="", notes="")
        self._set_modes(label, "paused")

        opened = self._open(label)
        self.assertEqual(opened.status_code, 200, opened.text)
        self.assertEqual([item["zotero_key"] for item in opened.json()["items"]], [CONFLICT])
        self._decide(label, CONFLICT, "include")
        finished = self._finish(label).json()
        self.assertEqual(finished["status"], "completed")
        self.assertEqual(finished["workflow"]["unavailable"], "team_arbitration_roster_unavailable")
        self.assertEqual(finished["workflow"]["sealed"], [])
        # The page still says that the archived decision is not in effect.
        self.assertEqual(finished["workflow"]["pending"], {CONFLICT: "unavailable"})
        self.assertEqual(len(self._records(label)), 1)
        self.assertEqual(self._seals(label), {})
        reopened = self._open(label).json()
        self.assertEqual(reopened["status"], "completed")
        self.assertEqual(reopened["workflow"]["pending"], {CONFLICT: "unavailable"})
        self.assertEqual(reopened["workflow"]["unavailable"], "team_arbitration_roster_unavailable")

    def test_archived_item_that_is_no_conflict_any_more_is_not_reported_as_pending(self):
        label = "nomoreconflict"
        self._build_team(label, (CONFLICT,), ("p217a", "p217b", "p217c"))
        self._vote(label, "p217a", CONFLICT, "include")
        self._vote(label, "p217b", CONFLICT, "exclude")
        self._set_modes(label, "paused")
        self._open(label)
        self._decide(label, CONFLICT, "include")
        finished = self._finish(label).json()
        self.assertEqual(finished["workflow"]["pending"], {CONFLICT: "pending_screening"})

        # The second member changes the vote and agrees with the first one: the
        # third member has not voted yet, but there is nothing left to arbitrate.
        self._set_modes(label, "all")
        self._vote(label, "p217b", CONFLICT, "include", notes="changed my mind")
        self._set_modes(label, "paused")
        reopened = self._open(label).json()
        self.assertEqual(reopened["status"], "completed", "the archive stays archived")
        self.assertEqual(reopened["workflow"]["pending"], {}, "nothing is left for the arbitrator")
        self.assertEqual(reopened["workflow"]["sealed"], [])
        self.assertEqual(self._seals(label), {})

    # ------------------------------------------------------------------
    # 10. two arbitrators
    # ------------------------------------------------------------------

    def test_second_arbitrator_does_not_see_items_finalized_by_the_first(self):
        label = "second"
        self._build_team(label, (CONFLICT,), ("p217a", "p217b"), arbitrators=("p217r2",))
        self._vote(label, "p217a", CONFLICT, "include")
        self._vote(label, "p217b", CONFLICT, "exclude")
        self._set_modes(label, "paused")

        # Both have the item open; the second arbitrator decides the other way.
        self._open(label, who="p217r2")
        self._decide(label, CONFLICT, "exclude", reason=REASON, who="p217r2")
        self._open(label)
        self._decide(label, CONFLICT, "include")
        self.assertEqual(self._finish(label).json()["workflow"]["sealed"], [CONFLICT])

        refused = self._finish(label, who="p217r2", expect=409)
        self.assertEqual(self._code(refused), "arbitration_item_finalized")

        reopened = self._open(label, who="p217r2").json()
        self.assertEqual(self._shapes(reopened["items"]), [],
                         "the item leaves the queue of the second arbitrator")
        self.assertEqual(reopened["summary"]["remaining"], 0)
        archived = self._finish(label, who="p217r2").json()
        self.assertEqual(archived["status"], "completed")
        self.assertEqual(self._rows(archived["record"])[CONFLICT], ("adjudicated", "include"))
        self.assertEqual(self._seals(label), {CONFLICT: "include"})
        self.assertEqual(self._attestations(label), 1)

        self._build_team("secondlate", (CONFLICT,), ("p217a", "p217b"), arbitrators=("p217r2",))
        self._vote("secondlate", "p217a", CONFLICT, "include")
        self._vote("secondlate", "p217b", CONFLICT, "exclude")
        self._set_modes("secondlate", "paused")
        self._open("secondlate")
        self._decide("secondlate", CONFLICT, "include")
        self._finish("secondlate")
        late = self._open("secondlate", who="p217r2").json()
        self.assertEqual(self._shapes(late["items"]), [])

    # ------------------------------------------------------------------
    # 11. the merge page
    # ------------------------------------------------------------------

    def _server_save(self, label, resolutions, votes_seen=None):
        body = {"stage": "stage1", "resolutions": resolutions, "server_source": True}
        if votes_seen is not None:
            body["votes_seen"] = votes_seen
        return self.client.post(f"{self._api(label)}/screening-arbitrations/server-save",
                                json=body, headers=self._auth("p217owner"))

    def test_merge_page_server_save_takes_effect(self):
        label = "mergesave"
        self._conflict_team(label)
        saved = self._server_save(label, [{"zotero_key": CONFLICT, "decision": "include", "rationale": ""}],
                                  {CONFLICT: {"p217a": "include", "p217b": "exclude"}})
        self.assertEqual(saved.status_code, 201, saved.text)
        self.assertEqual(saved.json()["workflow"]["sealed"], [CONFLICT])
        self.assertEqual(self._seals(label), {CONFLICT: "include"})
        self.assertEqual(self._status(label)[CONFLICT], "final_include")

        # Votes the page showed differ from the current ones: saved, not sealed.
        label = "mergestale"
        self._conflict_team(label)
        saved = self._server_save(label, [{"zotero_key": CONFLICT, "decision": "include", "rationale": ""}],
                                  {CONFLICT: {"p217a": "exclude", "p217b": "exclude"}})
        self.assertEqual(saved.status_code, 201, saved.text)
        self.assertEqual(saved.json()["workflow"]["sealed"], [])
        self.assertEqual(saved.json()["workflow"]["pending"], {CONFLICT: "votes_changed"})
        self.assertEqual(len(self._records(label)), 1)
        self.assertEqual(self._seals(label), {})

    def test_merge_page_ignores_votes_seen_of_the_wrong_shape(self):
        label = "mergeshape"
        self._conflict_team(label)
        resolutions = [{"zotero_key": CONFLICT, "decision": "include", "rationale": ""}]
        for value in ([], "p217a", 7):
            with self.subTest(votes_seen=value):
                saved = self._server_save(label, resolutions, value)
                self.assertEqual(saved.status_code, 201, saved.text)
                self.assertEqual(saved.json()["workflow"]["sealed"], [CONFLICT])
        self.assertEqual(self._seals(label), {CONFLICT: "include"})

    def test_merge_page_compares_the_reason_of_a_reported_vote(self):
        label = "mergereason"
        self._conflict_team(label)
        resolutions = [{"zotero_key": CONFLICT, "decision": "include", "rationale": ""}]
        same = {CONFLICT: {"p217a": {"decision": "include", "reason": ""},
                           "p217b": {"decision": "exclude", "reason": ""}}}
        saved = self._server_save(label, resolutions, same)
        self.assertEqual(saved.status_code, 201, saved.text)
        self.assertEqual(saved.json()["workflow"]["sealed"], [CONFLICT])

        # The page saw another reason for the second member's vote.
        label = "mergereason2"
        self._conflict_team(label)
        other = {CONFLICT: {"p217a": {"decision": "include", "reason": ""},
                            "p217b": {"decision": "exclude", "reason": REASON}}}
        saved = self._server_save(label, resolutions, other)
        self.assertEqual(saved.status_code, 201, saved.text)
        self.assertEqual(saved.json()["workflow"]["sealed"], [])
        self.assertEqual(saved.json()["workflow"]["pending"], {CONFLICT: "votes_changed"})
        self.assertEqual(self._seals(label), {})

    def test_merge_page_csv_upload_takes_effect(self):
        label = "mergecsv"
        self._conflict_team(label)
        from coscreen.export import export_decisions

        files = []
        for name in ("p217a", "p217b"):
            path = Path(self.main_mod.DATA_DIR) / f"p217-{label}-{name}.csv"
            export_decisions(self.user_db[label][name], path)
            files.append(("files", (f"{name}.csv", path.read_bytes(), "text/csv")))
        saved = self.client.post(
            f"{self._api(label)}/screening-arbitrations", files=files,
            data={"stage": "stage1", "resolutions": json.dumps(
                [{"zotero_key": CONFLICT, "decision": "include", "rationale": ""}])},
            headers=self._auth("p217owner"))
        self.assertEqual(saved.status_code, 201, saved.text)
        self.assertEqual(saved.json()["workflow"]["sealed"], [CONFLICT])
        self.assertEqual(self._seals(label), {CONFLICT: "include"})

    def test_merge_page_csv_upload_with_votes_that_changed_only_saves(self):
        label = "csvstale"
        self._conflict_team(label)
        from coscreen.export import export_decisions

        files = []
        for name in ("p217a", "p217b"):
            path = Path(self.main_mod.DATA_DIR) / f"p217-{label}-{name}.csv"
            export_decisions(self.user_db[label][name], path)
            files.append(("files", (f"{name}.csv", path.read_bytes(), "text/csv")))
        # After the export a member changes the reason: still a conflict, but not
        # the votes the uploaded tables show.
        self._set_modes(label, "all")
        self._vote(label, "p217b", CONFLICT, "exclude", reason=REASON)
        self._set_modes(label, "paused")
        saved = self.client.post(
            f"{self._api(label)}/screening-arbitrations", files=files,
            data={"stage": "stage1", "resolutions": json.dumps(
                [{"zotero_key": CONFLICT, "decision": "include", "rationale": ""}])},
            headers=self._auth("p217owner"))
        self.assertEqual(saved.status_code, 201, saved.text)
        self.assertEqual(saved.json()["workflow"]["sealed"], [])
        self.assertEqual(saved.json()["workflow"]["pending"], {CONFLICT: "votes_changed"})
        self.assertEqual(len(self._records(label)), 1)
        self.assertEqual(self._seals(label), {})

    # ---- 20. votes the merge page could not read -----------------------

    def test_merge_page_treats_an_unreadable_reported_vote_as_a_change(self):
        label = "mergeunreadable"
        self._three_member_conflict(label)
        resolutions = [{"zotero_key": CONFLICT, "decision": "include", "rationale": ""}]
        shown = {"p217a": "include", "p217b": "exclude", "p217c": "exclude"}
        # After the page was drawn the second member votes the other way: still
        # a conflict, but not the votes the arbitrator saw.
        self._set_modes(label, "all")
        self._vote(label, "p217b", CONFLICT, "include", notes="changed my mind")
        self._set_modes(label, "paused")

        # The page could not read the vote of the second member.
        for unreadable in ({"reason": ""}, {"decision": None}, {"decision": ""},
                           None, 7):
            with self.subTest(vote=unreadable):
                saved = self._server_save(
                    label, resolutions, {CONFLICT: dict(shown, p217b=unreadable)})
                self.assertEqual(saved.status_code, 201, saved.text)
                self.assertEqual(saved.json()["workflow"]["sealed"], [])
                self.assertEqual(saved.json()["workflow"]["pending"],
                                 {CONFLICT: "votes_changed"})
        self.assertEqual(self._seals(label), {})
        self.assertEqual(self._attestations(label), 0)
        self.assertEqual(self._status(label)[CONFLICT], "awaiting_arbitration")

        # Saved again with the votes the page shows now: the decision takes effect.
        saved = self._server_save(
            label, resolutions, {CONFLICT: dict(shown, p217b="include")})
        self.assertEqual(saved.status_code, 201, saved.text)
        self.assertEqual(saved.json()["workflow"]["sealed"], [CONFLICT])
        self.assertEqual(self._seals(label), {CONFLICT: "include"})

    def test_merge_page_vote_cast_after_the_page_was_drawn_is_not_a_change(self):
        label = "mergelate"
        self._build_team(label, (CONFLICT,), ("p217a", "p217b", "p217c"))
        self._vote(label, "p217a", CONFLICT, "include")
        self._vote(label, "p217b", CONFLICT, "exclude")
        self._set_modes(label, "paused")
        # The page shows the votes of two members; the third member votes before
        # the arbitrator saves.
        self._set_modes(label, "all")
        self._vote(label, "p217c", CONFLICT, "exclude", notes=THIRD_NOTE)
        self._set_modes(label, "paused")
        shown = {"p217a": "include", "p217b": "exclude", "p217c": ""}

        saved = self._server_save(
            label, [{"zotero_key": CONFLICT, "decision": "include", "rationale": ""}],
            {CONFLICT: shown})
        self.assertEqual(saved.status_code, 201, saved.text)
        self.assertEqual(saved.json()["workflow"]["sealed"], [CONFLICT])
        self.assertEqual(self._seals(label), {CONFLICT: "include"})
        self.assertEqual(self._status(label)[CONFLICT], "final_include")

    # ------------------------------------------------------------------
    # 13. a personal task
    # ------------------------------------------------------------------

    def test_personal_task_keeps_the_plain_archive(self):
        label = "personal"
        from coscreen import db as db_mod

        self._build_team(label, (CONFLICT, AGREED_IN), libraries=("p217x", "p217a"), team=False)
        db_mod.save_decision(self.user_db[label]["p217x"], CONFLICT, "include",
                             exclusion_reason="", notes="")
        db_mod.save_decision(self.user_db[label]["p217a"], CONFLICT, "exclude",
                             exclusion_reason="", notes="")
        db_mod.save_decision(self.user_db[label]["p217x"], AGREED_IN, "include",
                             exclusion_reason="", notes="")
        db_mod.save_decision(self.user_db[label]["p217a"], AGREED_IN, "include",
                             exclusion_reason="", notes="")
        self._open(label)
        self._decide(label, CONFLICT, "include")
        finished = self._finish(label).json()
        self.assertEqual(finished["status"], "completed")
        self.assertNotIn("workflow", finished)
        self.assertNotIn("finalized", finished["items"][0])
        self.assertEqual(len(self._records(label)), 1)
        self.assertEqual(self._attestations(label), 0)

    # ------------------------------------------------------------------
    # 14. the full-text stage
    # ------------------------------------------------------------------

    def test_fulltext_stage_archive_takes_effect(self):
        label = "fulltext"
        self._build_team(label, (CONFLICT, AGREED_IN), ("p217a", "p217b"))
        for name in ("p217a", "p217b"):   # stage 1 agrees, so both items reach stage 2
            self._vote(label, name, CONFLICT, "include")
            self._vote(label, name, AGREED_IN, "include")
        self._vote(label, "p217a", CONFLICT, "include", stage="fulltext")
        self._vote(label, "p217b", CONFLICT, "exclude", stage="fulltext")
        for name in ("p217a", "p217b"):
            self._vote(label, name, AGREED_IN, "include", stage="fulltext")
        self._set_modes(label, "paused")
        self.assertEqual(self._status(label, "fulltext")[CONFLICT], "awaiting_arbitration")

        opened = self._open(label, stage="stage2")
        self.assertEqual(opened.status_code, 200, opened.text)
        self.assertEqual([item["zotero_key"] for item in opened.json()["items"]], [CONFLICT])
        self._decide(label, CONFLICT, "include", stage="stage2")
        finished = self._finish(label, stage="stage2").json()
        self.assertEqual(finished["workflow"]["sealed"], [CONFLICT])
        self.assertEqual(self._seals(label, "stage2"), {CONFLICT: "include"})
        self.assertEqual(self._status(label, "fulltext")[CONFLICT], "final_include")

    # ------------------------------------------------------------------
    # 15. readers
    # ------------------------------------------------------------------

    def _two_conflicts(self, label, coders=("p217a", "p217b")):
        self._build_team(label, ("PK1", "PK2", "PK3"), coders)
        for name in coders:
            self._vote(label, name, "PK1", "include" if name == coders[0] else "exclude")
            self._vote(label, name, "PK2", "include" if name == coders[0] else "exclude")
            self._vote(label, name, "PK3", "include")

    def test_readers_keep_earlier_decisions_when_a_later_record_is_partial(self):
        label = "readers"
        self._two_conflicts(label)
        from coscreen import screening_arbitration as arbitration
        from custom_backend import prisma_task_metrics as ptm

        info = self._info(label)
        store = self.collab_path[label]
        merged = arbitration.merge_decision_packages(
            arbitration.load_screener_decision_packages(info.db_files, stage="stage1"))
        owner = self.users["p217owner"]
        first = arbitration.append_decision_arbitration(
            store, stage="stage1", merged=merged, arbitrator_id=owner["user_id"],
            resolutions=[{"zotero_key": "PK1", "decision": "include", "rationale": ""},
                         {"zotero_key": "PK2", "decision": "exclude", "rationale": REASON}])
        second = arbitration.append_decision_arbitration(
            store, stage="stage1", merged=merged, arbitrator_id=owner["user_id"],
            resolutions=[{"zotero_key": "PK1", "decision": "exclude", "rationale": REASON}])
        self.assertGreater(second["id"], first["id"])
        self.assertEqual(self._rows(second)["PK2"][0], "unresolved")

        from custom_backend import task_package_api
        effective = task_package_api._effective_decisions(info, "stage1")
        self.assertEqual(effective, {"PK1": "exclude", "PK2": "exclude", "PK3": "include"})

        runtime = self.main_mod.app.state.review_workflow
        with runtime.lock(self.task_id[label]):
            ctx = runtime.context(self.task_id[label],
                                  {"user_id": owner["user_id"], "username": owner["username"]})
            result, unresolved = ptm.outcomes(ctx, "stage1", "team")
        self.assertEqual({key: value["decision"] for key, value in result.items()},
                         {"PK1": "exclude", "PK2": "exclude", "PK3": "include"})
        self.assertEqual(unresolved, 0)

    def test_reader_matches_user_names_to_library_names(self):
        label = "mailname"
        self._two_conflicts(label, ("p217.mail@example.test", "p217b"))
        from coscreen import screening_arbitration as arbitration
        from custom_backend import prisma_task_metrics as ptm

        info = self._info(label)
        merged = arbitration.merge_decision_packages(
            arbitration.load_screener_decision_packages(info.db_files, stage="stage1"))
        owner = self.users["p217owner"]
        arbitration.append_decision_arbitration(
            self.collab_path[label], stage="stage1", merged=merged,
            arbitrator_id=owner["user_id"],
            resolutions=[{"zotero_key": "PK1", "decision": "include", "rationale": ""},
                         {"zotero_key": "PK2", "decision": "exclude", "rationale": REASON}])
        from custom_backend import task_package_api
        self.assertEqual(task_package_api._effective_decisions(info, "stage1"),
                         {"PK1": "include", "PK2": "exclude", "PK3": "include"})
        runtime = self.main_mod.app.state.review_workflow
        with runtime.lock(self.task_id[label]):
            ctx = runtime.context(self.task_id[label],
                                  {"user_id": owner["user_id"], "username": owner["username"]})
            result, unresolved = ptm.outcomes(ctx, "stage1", "team")
        self.assertEqual({key: value["decision"] for key, value in result.items()},
                         {"PK1": "include", "PK2": "exclude", "PK3": "include"})
        self.assertEqual(unresolved, 0)

    # ------------------------------------------------------------------
    # 16. the readiness check reads each member's votes once per stage
    # ------------------------------------------------------------------

    def test_readiness_check_reads_each_members_votes_once_per_stage(self):
        label = "ready"
        self._conflict_team(label)
        from coscreen import team_vote_ledger as ledger
        from coscreen import tasks as tasks_mod
        from custom_backend import arbitration_session_api as api

        required = {self.users[name]["user_id"]: name for name in ("p217a", "p217b")}
        real = ledger.vote_snapshot_keys_on
        for stage, calls in (("stage1", 2), ("stage2", 4)):
            counted = []
            with mock.patch.object(ledger, "vote_snapshot_keys_on",
                                   side_effect=lambda *a, **k: (counted.append(1), real(*a, **k))[1]):
                # Read-only member connections (mode=ro + BEGIN + Row, the
                # borrowed-connection contract); opened inline here.
                connections = {}
                for uid, name in required.items():
                    path = self._info(label).dir / (
                        tasks_mod.slugify_screener(name) + ".db")
                    conn = sqlite3.connect(
                        path.resolve().as_uri() + "?mode=ro", uri=True,
                        timeout=15)
                    conn.row_factory = sqlite3.Row
                    conn.execute("BEGIN")
                    connections[uid] = conn

                def close_members():
                    for conn in connections.values():
                        try:
                            conn.close()
                        except Exception:
                            pass

                collab = api._ro_collab(self.collab_path[label])
                try:
                    snapshot = api._enumerate_ready_snapshot(
                        connections, required, collab, stage=stage,
                        task_instance_id=self.instance_id[label])
                finally:
                    collab.close()
                    close_members()
            self.assertEqual(len(counted), calls, stage)
            if stage == "stage1":
                self.assertEqual(sorted(snapshot["ready"]), [CONFLICT])
                self.assertEqual(snapshot["blocked"],
                                 {AGREED_IN: "no_conflict", AGREED_OUT: "no_conflict"})
            else:   # nobody has voted at stage 2 yet: nothing to read, nothing ready
                self.assertEqual(snapshot["ready"], {})
                self.assertEqual(snapshot["blocked"], {})
                continue
            opinions = snapshot["ready"][CONFLICT]["opinions"]
            self.assertEqual({uid: entry["decision"] for uid, entry in opinions.items()},
                             {str(self.users["p217a"]["user_id"]): "include",
                              str(self.users["p217b"]["user_id"]): "exclude"})
            self.assertTrue(all(entry["library_id"] and entry["revision"] >= 1
                                for entry in snapshot["ready"][CONFLICT]["attestation"].values()))

    # ------------------------------------------------------------------
    # 17. the item is finalized while this archive is between its two windows
    # ------------------------------------------------------------------

    def _other_arbitrator_seals_first(self, label, decision):
        """Let the other arbitrator seal the item right before this archive commits."""
        from custom_backend import arbitration_session_api as api

        real_finish = api.run_team_arbitration_finish
        other = self.users["p217r2"]
        state = {}

        def finish_after_the_other(runtime, info, user, **kwargs):
            if not state.get("done"):
                # The flag goes first: the other arbitrator's seal reaches this
                # same function once and must then take the real one.
                state["done"] = True
                state["result"] = api.seal_page_decisions(
                    runtime, self._info(label),
                    {"user_id": other["user_id"], "username": other["username"]},
                    stage="stage1", store=self.collab_path[label],
                    decided={CONFLICT: (decision, REASON if decision == "exclude" else "")},
                    sealed={})
            return real_finish(runtime, info, user, **kwargs)

        return state, mock.patch.object(api, "run_team_arbitration_finish",
                                        side_effect=finish_after_the_other)

    def _record_writers(self, label):
        with closing(sqlite3.connect(str(self.collab_path[label]))) as conn:
            return [str(row[0]) for row in conn.execute(
                "SELECT arbitrator_id FROM screening_arbitrations ORDER BY id")]

    def test_item_the_other_arbitrator_finalized_in_between_refuses_the_archive(self):
        label = "between"
        self._build_team(label, (CONFLICT,), ("p217a", "p217b"), arbitrators=("p217r2",))
        self._vote(label, "p217a", CONFLICT, "include")
        self._vote(label, "p217b", CONFLICT, "exclude")
        self._set_modes(label, "paused")
        self._open(label)
        self._decide(label, CONFLICT, "include")

        state, patch = self._other_arbitrator_seals_first(label, "exclude")
        with patch:
            refused = self._finish(label, expect=409)
        self.assertEqual(state["result"]["sealed"], [CONFLICT])
        self.assertEqual(self._code(refused), "arbitration_item_finalized")
        self.assertNotIn(str(self.users["p217owner"]["user_id"]), self._record_writers(label),
                         "no record of this archive claims a decision the workflow does not have")
        self.assertEqual(self._seals(label), {CONFLICT: "exclude"})
        self.assertEqual(self._status(label)[CONFLICT], "final_exclude")

        # Reloaded, the item has left the queue; the archive goes through without it.
        reopened = self._open(label).json()
        self.assertEqual(self._shapes(reopened["items"]), [])
        archived = self._finish(label).json()
        self.assertEqual(archived["status"], "completed")
        self.assertEqual(self._rows(archived["record"])[CONFLICT], ("adjudicated", "exclude"))
        from custom_backend import task_package_api
        self.assertEqual(
            task_package_api._effective_decisions(self._info(label), "stage1").get(CONFLICT),
            "exclude", "readers and workflow agree")

    def test_item_the_other_arbitrator_finalized_the_same_way_in_between(self):
        label = "betweensame"
        self._build_team(label, (CONFLICT,), ("p217a", "p217b"), arbitrators=("p217r2",))
        self._vote(label, "p217a", CONFLICT, "include")
        self._vote(label, "p217b", CONFLICT, "exclude")
        self._set_modes(label, "paused")
        self._open(label)
        self._decide(label, CONFLICT, "include")

        state, patch = self._other_arbitrator_seals_first(label, "include")
        with patch:
            finished = self._finish(label).json()
        self.assertEqual(state["result"]["sealed"], [CONFLICT])
        self.assertEqual(finished["status"], "completed")
        self.assertEqual(finished["workflow"],
                         {"sealed": [CONFLICT], "pending": {}, "pending_groups": [],
                          "error": None, "unavailable": None})
        self.assertEqual(self._attestations(label), 1, "one sealing, not two")
        self.assertEqual(self._status(label)[CONFLICT], "final_include")

    # ---- 21. a vote lands between the two windows -----------------------

    def test_vote_changed_between_the_two_windows_is_never_sealed(self):
        label = "betweenwindows"
        self._three_member_conflict(label)
        self._open(label)
        self._decide(label, CONFLICT, "include")
        from custom_backend import arbitration_session_api as api
        real_finish = api.run_team_arbitration_finish
        landed = []

        def vote_lands_between_the_windows(*args, **kwargs):
            if not landed:
                # The first window has closed and the second is not open yet.
                landed.append(True)
                self._set_modes(label, "all")
                self._vote(label, "p217b", CONFLICT, "exclude", reason=REASON)
                self._set_modes(label, "paused")
            return real_finish(*args, **kwargs)

        with mock.patch.object(api, "run_team_arbitration_finish",
                               side_effect=vote_lands_between_the_windows):
            finished = self._finish(label).json()
        self.assertTrue(landed)
        self.assertEqual(finished["status"], "completed", "the archive is not blocked")
        self.assertEqual(finished["workflow"]["sealed"], [])
        self.assertEqual(finished["workflow"]["pending"], {CONFLICT: "not_sealed"})
        self.assertEqual(finished["workflow"]["error"], "arbitration_refresh_required")
        self.assertEqual(self._shapes(finished["items"]), [(CONFLICT, "decided", None)])
        self.assertEqual(self._seals(label), {})
        self.assertEqual(self._attestations(label), 0)
        self.assertEqual(len(self._records(label)), 1, "the archive only")

        # The archived votes are not the current ones: the item comes back.
        reopened = self._open(label).json()
        self.assertEqual(reopened["status"], "open")
        self.assertEqual(self._shapes(reopened["items"]), [(CONFLICT, "pending", None)])
        self._decide(label, CONFLICT, "include")
        self.assertEqual(self._finish(label).json()["workflow"]["sealed"], [CONFLICT])
        self.assertEqual(self._seals(label), {CONFLICT: "include"})
        self.assertEqual(self._attestations(label), 1)
        self.assertEqual(self._status(label)[CONFLICT], "final_include")

    # ------------------------------------------------------------------
    # 18. votes and records the workflow does not count
    # ------------------------------------------------------------------

    def test_vote_left_by_a_library_outside_the_roster_does_not_block_sealing(self):
        label = "outsider"
        self._build_team(label, (CONFLICT,), ("p217a", "p217b"), libraries=("p217x",))
        self._vote(label, "p217a", CONFLICT, "include")
        self._vote(label, "p217b", CONFLICT, "exclude")
        # Somebody who is not on the roster voted before the pause; the page
        # shows the conflict, the workflow counts the two members only.
        from coscreen import db as db_mod
        db_mod.save_decision(self.user_db[label]["p217x"], CONFLICT, "exclude",
                             exclusion_reason="", notes="left before the pause")
        self._set_modes(label, "paused")
        self.assertEqual(self._shapes(self._open(label).json()["items"]),
                         [(CONFLICT, "pending", None)])
        self._decide(label, CONFLICT, "include")
        finished = self._finish(label).json()
        self.assertEqual(finished["workflow"],
                         {"sealed": [CONFLICT], "pending": {}, "pending_groups": [],
                          "error": None, "unavailable": None})
        self.assertEqual(self._seals(label), {CONFLICT: "include"})
        self.assertEqual(self._status(label)[CONFLICT], "final_include")
        self.assertEqual(self._open(label).json()["workflow"]["pending"], {})

    def test_records_outside_the_workflow_do_not_block_the_other_ones(self):
        label = "outside"
        self._conflict_team(label)
        # A reference that is in the members' libraries only (left there by an
        # import that is gone): the page lists it, the workflow does not know it.
        from coscreen import db as db_mod
        for name, decision in (("p217a", "include"), ("p217b", "exclude")):
            path = self.user_db[label][name]
            with closing(sqlite3.connect(str(path), timeout=15)) as conn:
                conn.execute("PRAGMA foreign_keys=ON")
                conn.executemany(_INSERT_ARTICLE, [("GHOST", "left in the libraries", 99)])
                conn.commit()
            db_mod.save_decision(path, "GHOST", decision, exclusion_reason="", notes=name)
        opened = self._open(label).json()
        self.assertEqual(sorted(item["zotero_key"] for item in opened["items"]),
                         ["GHOST", CONFLICT])
        self._decide(label, "GHOST", "include")
        self._decide(label, CONFLICT, "include")
        finished = self._finish(label).json()
        self.assertEqual(finished["workflow"],
                         {"sealed": [CONFLICT], "pending": {}, "pending_groups": [],
                          "error": None, "unavailable": None})
        self.assertEqual(self._seals(label), {CONFLICT: "include"})
        self.assertEqual(self._status(label)[CONFLICT], "final_include")
        self.assertEqual({item["zotero_key"]: item.get("finalized") for item in finished["items"]},
                         {"GHOST": None, CONFLICT: True})

    # ------------------------------------------------------------------
    # 19. a failed archive lookup is reported as pending
    # ------------------------------------------------------------------

    def test_archive_lookup_failure_is_reported_as_pending(self):
        label = "lookupfail"
        self._conflict_team(label)
        self._plain_archive(label)
        from custom_backend import arbitration_session_api as api
        with mock.patch.object(api, "decision_arbitration_rows",
                               side_effect=sqlite3.ProgrammingError("no such table")):
            reopened = self._open(label)
        self.assertEqual(reopened.status_code, 200, reopened.text[:300])
        self.assertEqual(reopened.json()["workflow"],
                         {"sealed": [], "pending": {CONFLICT: "not_sealed"},
                          "pending_groups": [{"reason": "not_sealed", "code": None,
                                              "keys": [CONFLICT]}],
                          "error": "seal_failed", "unavailable": None})
        self.assertEqual(self._seals(label), {})
        self.assertEqual(self._open(label).json()["workflow"]["pending"], {},
                         "the next opening seals it")

    # ------------------------------------------------------------------
    # 22. another backend instance in the same process
    # ------------------------------------------------------------------

    def test_another_backend_instance_registered_later_is_not_consulted(self):
        """A test may load the backend a second time; each app keeps its own helpers."""
        label = "twoapps"
        self._conflict_team(label)
        from fastapi import FastAPI

        from custom_backend import arbitration_session_api as api

        def not_this_app(info):
            raise AssertionError("the other instance was asked about this task")

        # The path resolver it registers is module-level; leave it as it was.
        with mock.patch.dict(api._STORE_PATH_RESOLVER):
            api.register_team_arbitration_routes(
                FastAPI(), lambda: None, lambda task_id: None, lambda info: None,
                not_this_app, lambda message, status=503: HTTPException(status, message),
                "unavailable")
        saved = self._server_save(
            label, [{"zotero_key": CONFLICT, "decision": "include", "rationale": ""}],
            {CONFLICT: {"p217a": "include", "p217b": "exclude"}})
        self.assertEqual(saved.status_code, 201, saved.text)
        self.assertEqual(saved.json()["workflow"]["sealed"], [CONFLICT])
        self.assertEqual(self._seals(label), {CONFLICT: "include"})
        self.assertEqual(self._status(label)[CONFLICT], "final_include")
        self.assertEqual(self._open(label).json()["workflow"]["pending"], {})


if __name__ == "__main__":
    unittest.main()
