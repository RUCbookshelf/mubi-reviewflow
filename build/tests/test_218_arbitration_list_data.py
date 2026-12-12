"""Data the arbitration page's list needs (2.1.8).

Real routes of real team tasks (built the way test_2_1_7_page_arbitration_effect.py
builds them), with the switch ARBITRATION_PAGE_LIST_DATA on unless a test says
otherwise:

1. items carry authors, item type and the arbitrator's own conclusion and time;
2. decide first, show later: nothing of the screeners is in an undecided item;
3. a save answers with the one item and the summary when the page asks for it,
   and with the whole session when it does not (pages cached in browsers);
4. "not yet in effect" is grouped by reason and every group lists its items;
5. the pause check says which stages are not paused and who can pause them;
6. team progress counts the decisions that are not in effect yet and keeps
   every other number;
7. with the switch off the answers are what they were: the same request is made
   under both settings and compared;
8. an archive made while the switch was off gets the list data at its next
   opening and stays the same archive: the list is not rebuilt (an item that is
   no longer a conflict stays, with its decision and the total), several requests
   may open it at once, and when the libraries cannot be read at that moment the
   data is filled in at a later opening;
9. between two polls of the team progress the parsed archive rows of an arbitrator
   are remembered (the content of the newest archive record is part of the
   remember key); a record archived in between, or one that cannot be read at a
   poll, is handled;
10. the repair entry refuses an unknown stage as a bad request;
11. a record edited by hand behind the no-update trigger changes the count at
    the next poll;
12. the team progress drops archived items that are no longer conflicts, so its
    count and the page footer's count agree.

Set RF_ARBITRATION_CAPTURE_DIR to write the raw answers of test_00 to files, so
that two versions of the server can be compared byte for byte.

Run: pytest build/tests/test_218_arbitration_list_data.py
"""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import uuid
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# The environment is set before anything of the product is imported; every test
# works on tasks it creates itself inside this data directory.
fixture = tempfile.TemporaryDirectory(prefix="rf_218_arb_list_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

_UPSERT_LIBRARY = (
    "INSERT INTO team_vote_revision_meta (singleton, format_version,"
    " library_id, seeded_stage1, seeded_stage2, advances)"
    " VALUES (1, 2, ?, 0, 0, 0) ON CONFLICT(singleton) DO UPDATE SET"
    " library_id=excluded.library_id")
_INSERT_ARTICLE = (
    "INSERT INTO articles (zotero_key, title, authors, item_type, abstract,"
    " is_duplicate_of, import_order) VALUES (?, ?, ?, ?, ?, NULL, ?)")
_LATCH = "UPDATE workflow_state SET team_latched=1 WHERE singleton=1"
MEMBERS = ("a218owner", "a218a", "a218b", "a218c", "a218r2", "a218x")
OWNER, A, B, C, R2, X = MEMBERS
CONFLICTS = [f"C{i:02d}" for i in range(1, 13)]
FIXED_TIME = "2026-12-01T00:00:00.000Z"
PAUSE_TEXT = ("独立筛选尚未全部暂停，无法加载全员决策。"
              "请先暂停所有筛选阶段，或等待独立筛选完成后再进入合并仲裁。")
ITEM_FIELDS_BEFORE = {"zotero_key", "title", "journal", "year", "doi", "abstract", "status"}
NEW_ITEM_FIELDS = {"authors", "item_type", "decision", "decided_at", "reason"}
CAPTURE_DIR = os.environ.get("RF_ARBITRATION_CAPTURE_DIR")


def authors_of(key: str) -> str:
    return f"Zhang San {key};Li Si {key}"


def kind_of(key: str) -> str:
    return "journalArticle" if int(key[1:]) % 2 else "bookSection"


def a_decides(key: str) -> str:
    return "include" if int(key[1:]) % 2 else "exclude"


def marks_of(key: str) -> list[str]:
    """Strings that only the screeners' own votes, notes and tags contain."""
    return [f"{mark}-{name}-{key}" for mark in ("REASON", "NOTE", "TAG") for name in (A, B)]


def dumps(payload) -> bytes:
    """The bytes the server sends for this payload."""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def without_new_item_fields(payload: dict) -> dict:
    """The payload as the server sent it before the new data, field by field."""
    copied = json.loads(json.dumps(payload))
    for item in copied.get("items") or []:
        for field in NEW_ITEM_FIELDS:
            item.pop(field, None)
    (copied.get("workflow") or {}).pop("pending_groups", None)
    return copied


class ArbitrationListDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient

        from custom_backend import auth as auth_mod
        from custom_backend import main as main_mod

        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.main_mod = main_mod
        cls.users = {}
        for name in MEMBERS:
            user = auth_mod.create_user(name, "A218-Arb-List-2026")
            cls.users[name] = {
                "user_id": user["id"], "username": user["username"],
                "token": auth_mod.create_access_token(user["id"], user["username"]),
            }
        cls.session_mod = importlib.import_module("coscreen.arbitration_session")
        cls.switches = importlib.import_module("coscreen.runtime_switches")

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        fixture.cleanup()

    @classmethod
    def _auth(cls, name):
        return {"Authorization": "Bearer " + cls.users[name]["token"]}

    task_id: dict = {}
    collab_path: dict = {}
    instance_id: dict = {}
    user_db: dict = {}
    keys: dict = {}
    built: set = set()

    # ------------------------------------------------------------------
    # team building (the recipe of test_2_1_7_page_arbitration_effect.py)
    # ------------------------------------------------------------------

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

        owner = cls.users[OWNER]
        owner_uid = owner["user_id"]
        task_id = cls.client.post(
            "/api/tasks", json={"name": f"a218-{label}-" + uuid.uuid4().hex[:8]},
            headers=cls._auth(OWNER)).json()["task_id"]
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
            OWNER: task_dir / f"{tasks.slugify_screener(owner['username'])}.db"}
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
        articles = [(key, f"A218 {key}", authors_of(key), kind_of(key),
                     f"Abstract of {key}. " + "Finding after finding. " * 40, index)
                    for index, key in enumerate(keys)]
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
                if name != OWNER:
                    conn.execute(_UPSERT_LIBRARY, ("%032x" % uid,))
                conn.executemany(_INSERT_ARTICLE, articles)
                if name == OWNER and team:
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
            conn = sqlite3.connect(str(collab_path), timeout=15)
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN IMMEDIATE")
            try:
                tr.register_source_on(
                    conn, task_instance_id=instance_id, source_user_id=uid,
                    source_library_id=library, source_path_identity=token,
                    registration_id=f"reg-a218-{label}-{name}")
                conn.commit()
            finally:
                conn.close()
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

    def _record(self, name, response):
        if CAPTURE_DIR:
            with open(os.path.join(CAPTURE_DIR, f"{name}.json"), "wb") as handle:
                handle.write(response.content)

    # ------------------------------------------------------------------
    # actions
    # ------------------------------------------------------------------

    def _vote(self, label, name, key, decision, *, reason="", notes="", tags=None,
              stage="screen", expect=200):
        route = "decisions" if stage == "screen" else "stage2/decisions"
        resp = self.client.post(
            f"{self._api(label)}/{route}",
            json={"zotero_key": key, "decision": decision, "reason": reason,
                  "notes": notes, "tags": tags},
            headers=self._auth(name))
        self.assertEqual(resp.status_code, expect, (name, key, resp.text[:300]))
        return resp

    def _set_modes(self, label, modes):
        base = self._api(label)
        settings = self.client.get(f"{base}/workflow-settings",
                                   headers=self._auth(OWNER)).json()
        for stage, mode in modes.items():
            settings["stages"][stage]["mode"] = mode
        resp = self.client.put(
            f"{base}/workflow-settings", headers=self._auth(OWNER),
            json={"expected_version": settings["version"], "stages": settings["stages"],
                  "evidence_required_field_ids": []})
        self.assertEqual(resp.status_code, 200, resp.text)

    SESSION = "/screening-arbitrations/session"

    def _open(self, label, stage="stage1", who=OWNER, expect=200, name=None):
        resp = self.client.get(f"{self._api(label)}{self.SESSION}", params={"stage": stage},
                               headers=self._auth(who))
        self.assertEqual(resp.status_code, expect, resp.text[:400])
        if name:
            self._record(name, resp)
        return resp

    def _decide(self, label, key, decision="include", reason="", *, stage="stage1",
                who=OWNER, item_only=None, expect=200, name=None):
        body = {"stage": stage, "zotero_key": key, "decision": decision, "reason": reason}
        if item_only is not None:
            body["item_only"] = item_only
        resp = self.client.post(f"{self._api(label)}{self.SESSION}/item", json=body,
                                headers=self._auth(who))
        self.assertEqual(resp.status_code, expect, (key, resp.status_code, resp.text[:300]))
        if name:
            self._record(name, resp)
        return resp

    def _reveal(self, label, key, *, who=OWNER, expect=200, name=None):
        resp = self.client.get(
            f"{self._api(label)}{self.SESSION}/reveal",
            params={"stage": "stage1", "zotero_key": key}, headers=self._auth(who))
        self.assertEqual(resp.status_code, expect, (key, resp.text[:300]))
        if name:
            self._record(name, resp)
        return resp

    def _finish(self, label, *, who=OWNER, expect=200, name=None):
        resp = self.client.post(f"{self._api(label)}{self.SESSION}/finish",
                                json={"stage": "stage1"}, headers=self._auth(who))
        self.assertEqual(resp.status_code, expect, (resp.status_code, resp.text[:400]))
        if name:
            self._record(name, resp)
        return resp

    def _progress(self, label):
        resp = self.client.get(f"{self._api(label)}/team-progress", headers=self._auth(OWNER))
        self.assertEqual(resp.status_code, 200, resp.text[:300])
        return {member["username"]: member for member in resp.json()["members"]}

    @contextmanager
    def _switch(self, on: bool):
        with mock.patch.object(self.switches, "ARBITRATION_PAGE_LIST_DATA", on):
            yield

    @contextmanager
    def _frozen_clock(self):
        with mock.patch.object(self.session_mod, "_now", return_value=FIXED_TIME):
            yield

    # ------------------------------------------------------------------
    # teams
    # ------------------------------------------------------------------

    def _conflict_team(self, label, keys=CONFLICTS, coders=(A, B), paused=True, **extra):
        """Every key is a conflict: one member includes, the other excludes."""
        if label in self.built:
            return
        self.built.add(label)
        self._build_team(label, keys, coders, **extra)
        for key in keys:
            for name in coders[:2]:
                decision = a_decides(key) if name == A else (
                    "exclude" if a_decides(key) == "include" else "include")
                self._vote(label, name, key, decision,
                           reason="" if decision == "include" else f"REASON-{name}-{key}",
                           notes=f"NOTE-{name}-{key}", tags=f"TAG-{name}-{key}")
        if paused:
            self._set_modes(label, {"screen": "paused", "fulltext": "paused",
                                    "coding": "paused"})

    def _three_member_team(self, label, keys, missing, arbitrators=()):
        """Two members disagree on every key; the third has not screened the missing ones."""
        if label in self.built:
            return
        self.built.add(label)
        self._build_team(label, keys, (A, B, C), arbitrators=tuple(arbitrators))
        for key in keys:
            self._vote(label, A, key, a_decides(key), notes=f"NOTE-{A}-{key}")
            self._vote(label, B, key, "exclude" if a_decides(key) == "include" else "include",
                       reason="" if a_decides(key) == "include" else f"REASON-{B}-{key}")
            if key not in missing:
                self._vote(label, C, key, "include", notes="third member")
        self._set_modes(label, {"screen": "paused", "fulltext": "paused",
                                "coding": "paused"})

    def _personal_task(self, label, keys):
        """A personal task: two libraries disagree on every key, nobody else has voted."""
        if label in self.built:
            return
        self.built.add(label)
        self._build_team(label, keys, libraries=(X, A), team=False)
        from coscreen import db as db_mod
        for name, decision in ((X, "include"), (A, "exclude")):
            for key in keys:
                db_mod.save_decision(self.user_db[label][name], key, decision,
                                     exclusion_reason="", notes="")

    # ------------------------------------------------------------------
    # 0. the answers of a plain session, for comparing two server versions
    # ------------------------------------------------------------------

    def test_00_plain_session_answers_can_be_recorded(self):
        """Only what was true before this change is asserted here."""
        label = "plain"
        self._conflict_team(label, CONFLICTS[:4])
        with self._frozen_clock():
            opened = self._open(label, name="01-open")
            self.assertEqual([item["zotero_key"] for item in opened.json()["items"]],
                             CONFLICTS[:4])
            self._decide(label, "C01", "include", name="02-decide-c01")
            again = self._open(label, name="03-open-again")
            self.assertEqual({item["zotero_key"]: item["status"] for item in again.json()["items"]},
                             {"C01": "decided", "C02": "pending", "C03": "pending",
                              "C04": "pending"})
            self._reveal(label, "C01", name="04-reveal-c01")
            self._reveal(label, "C02", expect=409, name="05-reveal-c02")
            self._decide(label, "C02", "exclude", reason="off topic", name="06-decide-c02")
            self._decide(label, "C03", "include", name="07-decide-c03")
            self._decide(label, "C04", "exclude", reason="off topic", name="08-decide-c04")
            self._finish(label, name="09-finish")
            self.assertEqual(self._finish(label, name="10-finish-again").status_code, 200)
            self._open(label, name="11-open-completed")
            progress = self.client.get(f"{self._api(label)}/team-progress",
                                       headers=self._auth(OWNER))
            self.assertEqual(progress.status_code, 200, progress.text[:300])
            self._record("12-team-progress", progress)

    # ------------------------------------------------------------------
    # 1. authors, type and the arbitrator's own conclusion
    # ------------------------------------------------------------------

    def test_01_items_carry_authors_type_and_the_arbitrators_own_conclusion(self):
        label = "fields"
        self._conflict_team(label, CONFLICTS[:6])
        opened = self._open(label).json()
        self.assertEqual(len(opened["items"]), 6)
        for item in opened["items"]:
            self.assertEqual(item["authors"], authors_of(item["zotero_key"]))
            self.assertEqual(item["item_type"], kind_of(item["zotero_key"]))
            # Not decided yet: no conclusion and no time of it.
            self.assertNotIn("decision", item)
            self.assertNotIn("decided_at", item)
        # The first screener includes C01 and excludes C02: the arbitrator decides
        # the other way round, so a conclusion taken from a screener would show.
        self._decide(label, "C01", "exclude", reason="OWNER-REASON-C01")
        self._decide(label, "C02", "include")
        reopened = self._open(label).json()
        items = {item["zotero_key"]: item for item in reopened["items"]}
        self.assertEqual((items["C01"]["status"], items["C01"]["decision"]), ("decided", "exclude"))
        self.assertEqual((items["C02"]["status"], items["C02"]["decision"]), ("decided", "include"))
        for key in ("C01", "C02"):
            self.assertTrue(items[key]["decided_at"].endswith("Z"), items[key])
            datetime.fromisoformat(items[key]["decided_at"].replace("Z", "+00:00"))
        for key in ("C03", "C04", "C05", "C06"):
            self.assertEqual(items[key]["status"], "pending")
            self.assertNotIn("decision", items[key])
            self.assertNotIn("decided_at", items[key])
            self.assertNotIn("reason", items[key])
        # The arbitrator's own reason travels with their own conclusion, so the page
        # can filter by it; it is empty when they gave none. Nothing of the screeners'
        # reasons is in the list.
        self.assertEqual(items["C01"]["reason"], "OWNER-REASON-C01")
        self.assertEqual(items["C02"]["reason"], "")
        self.assertEqual(json.dumps(reopened).count("OWNER-REASON-C01"), 1)
        # A one-item save answer carries the same fields for that item.
        saved = self._decide(label, "C03", "include", item_only=True).json()
        self.assertEqual(saved["item"]["decision"], "include")
        self.assertEqual(saved["item"]["authors"], authors_of("C03"))
        self.assertEqual(saved["item"]["item_type"], kind_of("C03"))
        self.assertEqual(saved["item"], {**self._open(label).json()["items"][2]})

    # ------------------------------------------------------------------
    # 2. decide first, show later
    # ------------------------------------------------------------------

    def _assert_no_screener_content(self, text: str, revealed: str | None = None) -> None:
        """No screener's name, exclusion reason, note or tag is in the text.

        The one item whose reveal the answer carries (``revealed``) may name the
        screeners and show the exclusion reason they gave for it; notes and tags
        are never shown.
        """
        if revealed is None:
            for name in (A, B, C):
                self.assertNotIn(name, text)
        for key in CONFLICTS:
            for mark in marks_of(key):
                if key == revealed and mark.startswith("REASON-"):
                    continue
                self.assertNotIn(mark, text)
        for extra in ("third member", "decision_", "participation"):
            self.assertNotIn(extra, text)

    def test_02_undecided_items_carry_nothing_of_the_screeners(self):
        label = "blind"
        self._conflict_team(label)
        before = self._open(label).json()
        self._assert_no_screener_content(json.dumps(before, ensure_ascii=False))
        # Nobody has decided: no conclusion of any kind is in the answer.
        self.assertNotIn('"include"', json.dumps(before))
        self.assertNotIn('"exclude"', json.dumps(before))

        # Deciding C05 shows the votes of C05 and of nobody else.
        first = self._decide(label, "C05", "include", item_only=True).text
        self.assertIn(f"REASON-{B}-C05", first)
        self._assert_no_screener_content(first, "C05")

        # The list itself still has nothing, decided items included.
        middle = self._open(label).text
        self._assert_no_screener_content(middle)
        self.assertNotIn(f"REASON-{B}-C05", middle)
        self.assertNotIn(f"NOTE-{A}-C05", middle)
        self.assertNotIn(f"TAG-{A}-C05", middle)

        # An undecided item has no reveal; a decided one has its own only.
        refused = self._reveal(label, "C06", expect=409).text
        self._assert_no_screener_content(refused)
        full = self._decide(label, "C06", "exclude", reason="OWNER-REASON-C06").text
        self.assertIn(f"REASON-{A}-C06", full)
        self._assert_no_screener_content(full, "C06")
        self.assertNotIn("OWNER-REASON-C05", full)
        self.assertEqual(self._reveal(label, "C06").json()["reason"], "OWNER-REASON-C06")
        self._assert_no_screener_content(self._reveal(label, "C05").text, "C05")
        # The list carries that own reason for that item alone, and no screener's.
        listed = {item["zotero_key"]: item for item in self._open(label).json()["items"]}
        self.assertEqual([key for key, item in listed.items() if item.get("reason")], ["C06"])
        self.assertEqual(listed["C06"]["reason"], "OWNER-REASON-C06")
        self._assert_no_screener_content(json.dumps(listed, ensure_ascii=False))

        # The same after the session is archived: only conclusions, no votes.
        for key in CONFLICTS:
            self._decide(label, key, "include", item_only=True)
        self._finish(label)
        archived = self._open(label).text
        self._assert_no_screener_content(archived)
        # Every item was decided again just now, without a reason: the archived list
        # carries the reason of the arbitrator's latest decision, so it carries none.
        archived_items = {item["zotero_key"]: item for item in json.loads(archived)["items"]}
        self.assertEqual([key for key, item in archived_items.items() if item.get("reason")], [])
        self.assertNotIn("OWNER-REASON", archived)

    # ------------------------------------------------------------------
    # 3. one-item save answers
    # ------------------------------------------------------------------

    def test_03_saving_answers_with_the_item_and_the_summary_when_asked(self):
        label = "items"
        self._conflict_team(label)
        opened = self._open(label).json()
        self.assertEqual((opened["summary"]["decided"], opened["summary"]["remaining"]), (0, 12))

        one = self._decide(label, "C01", "include", item_only=True)
        body = one.json()
        self.assertNotIn("items", body)
        self.assertEqual(set(body), {"stage", "status", "created_at", "updated_at",
                                     "completed_at", "snapshot_id", "summary", "item", "reveal"})
        self.assertEqual(body["item"]["zotero_key"], "C01")
        self.assertEqual(body["item"]["status"], "decided")
        self.assertEqual(body["item"]["decision"], "include")
        self.assertEqual(body["reveal"]["zotero_key"], "C01")
        self.assertEqual((body["summary"]["decided"], body["summary"]["remaining"]), (1, 11))
        self.assertEqual(body["summary"]["total"], 12)
        self.assertEqual(body["status"], "open")
        # The item is the one the list would show for it.
        self.assertEqual(body["item"], self._open(label).json()["items"][0])

        # Without the field, or with it off, the page gets the whole session.
        sizes = None
        for value in (None, False):
            with self.subTest(item_only=value):
                key = "C02" if value is None else "C03"
                whole = self._decide(label, key, "include", item_only=value)
                self.assertEqual(len(whole.json()["items"]), 12)
                self.assertEqual(whole.json()["item"], {"zotero_key": key, "status": "decided"})
                self.assertEqual((whole.json()["summary"]["decided"],
                                  whole.json()["summary"]["remaining"]),
                                 (2 if value is None else 3, 10 if value is None else 9))
                if value is not None:
                    sizes = (len(one.content), len(whole.content))
        print(f"\nanswer sizes in bytes: one item {sizes[0]}, whole session {sizes[1]}")
        self.assertLess(sizes[0] * 3, sizes[1])

    # ------------------------------------------------------------------
    # 4. "not yet in effect" by reason
    # ------------------------------------------------------------------

    def _assert_groups_match(self, workflow: dict) -> None:
        groups = workflow["pending_groups"]
        listed = sorted(key for group in groups for key in group["keys"])
        self.assertEqual(listed, sorted(workflow["pending"]))
        self.assertEqual(len(listed), len(workflow["pending"]), "an item is in one group only")
        for group in groups:
            self.assertEqual(set(group), {"reason", "code", "keys"})
            self.assertEqual(group["keys"], sorted(group["keys"]))
            self.assertTrue(group["keys"])
            for key in group["keys"]:
                self.assertEqual(workflow["pending"][key], group["reason"])
        self.assertEqual([group["reason"] for group in groups],
                         sorted(group["reason"] for group in groups))

    def test_04_not_yet_effective_is_grouped_by_reason(self):
        # A member who has not screened two items: the archive is complete, those
        # two wait for that member.
        self._three_member_team("third", ["T01", "T02", "T03"], missing={"T02", "T03"})
        self._open("third")
        for key in ("T01", "T02", "T03"):
            self._decide("third", key, "include")
        finished = self._finish("third").json()
        self.assertEqual(finished["workflow"]["pending"], {"T02": "pending_screening",
                                                           "T03": "pending_screening"})
        self.assertEqual(finished["workflow"]["pending_groups"],
                         [{"reason": "pending_screening", "code": None,
                           "keys": ["T02", "T03"]}])
        self._assert_groups_match(finished["workflow"])
        self._assert_groups_match(self._open("third").json()["workflow"])

        # Not enough screening members on the roster: nothing can take effect.
        self.built.add("noroster")
        self._build_team("noroster", ["N01"], (A,), libraries=(X,))
        self._vote("noroster", A, "N01", "include", notes=f"NOTE-{A}-N01")
        from coscreen import db as db_mod
        db_mod.save_decision(self.user_db["noroster"][X], "N01", "exclude",
                             exclusion_reason="", notes="")
        self._set_modes("noroster", {"screen": "paused", "fulltext": "paused",
                                     "coding": "paused"})
        self._open("noroster")
        self._decide("noroster", "N01", "include")
        roster = self._finish("noroster").json()["workflow"]
        self.assertEqual(roster["unavailable"], "team_arbitration_roster_unavailable")
        self.assertEqual(roster["pending_groups"],
                         [{"reason": "unavailable", "code": "team_arbitration_roster_unavailable",
                           "keys": ["N01"]}])
        self._assert_groups_match(roster)

        # A sealing error: the archived decision is not in effect, reopening retries.
        self._conflict_team("sealerr", ["S01", "S02"])
        self._open("sealerr")
        self._decide("sealerr", "S01", "include")
        self._decide("sealerr", "S02", "include")
        from custom_backend import arbitration_session_api as api
        with mock.patch.object(api, "run_team_arbitration_seal",
                               side_effect=sqlite3.OperationalError("database is locked")):
            errored = self._finish("sealerr").json()["workflow"]
        self.assertEqual(errored["pending_groups"],
                         [{"reason": "not_sealed", "code": None, "keys": ["S01", "S02"]}])
        self._assert_groups_match(errored)

        # Nothing waits: no group.
        self._conflict_team("clean", ["K01"])
        self._open("clean")
        self._decide("clean", "K01", "include")
        done = self._finish("clean").json()["workflow"]
        self.assertEqual(done["pending"], {})
        self.assertEqual(done["pending_groups"], [])
        self._assert_groups_match(done)
        self.assertEqual(self._open("clean").json()["workflow"]["pending_groups"], [])

    def test_05_several_reasons_in_one_report_and_the_unregistered_workflow(self):
        label = "reasons"
        self._conflict_team(label)
        self._open(label)
        from custom_backend import arbitration_session_api as api
        tasks = importlib.import_module("coscreen.tasks")
        runtime = self.main_mod.app.state.review_workflow
        info = self._info(label)
        user = {"user_id": self.users[OWNER]["user_id"],
                "username": self.users[OWNER]["username"]}
        decided = {key: ("include", "") for key in CONFLICTS[:6]}
        with mock.patch.object(api, "run_team_arbitration_seal", return_value={
                "sealed": [], "pending": {CONFLICTS[0]: "pending_screening",
                                          CONFLICTS[1]: "votes_changed",
                                          CONFLICTS[2]: "not_ready",
                                          CONFLICTS[3]: "already_final",
                                          CONFLICTS[4]: "not_in_workflow",
                                          CONFLICTS[5]: "no_conflict"}}):
            report = api.seal_page_decisions(
                runtime, info, user, stage="stage1", store=self.collab_path[label],
                decided=decided, sealed={})
        # The reasons the arbitrator need not act on are not listed.
        self.assertEqual(report["pending"], {CONFLICTS[0]: "pending_screening",
                                             CONFLICTS[1]: "votes_changed",
                                             CONFLICTS[2]: "not_ready"})
        self.assertEqual(report["pending_groups"], [
            {"reason": "not_ready", "code": None, "keys": [CONFLICTS[2]]},
            {"reason": "pending_screening", "code": None, "keys": [CONFLICTS[0]]},
            {"reason": "votes_changed", "code": None, "keys": [CONFLICTS[1]]}])
        self._assert_groups_match(report)

        # The task is not registered in the workflow: that is the reason given.
        with mock.patch.object(api, "_instance_id_ro", return_value=""):
            unregistered = api.seal_page_decisions(
                runtime, info, user, stage="stage1", store=self.collab_path[label],
                decided={CONFLICTS[7]: ("include", "")}, sealed={})
        self.assertEqual(unregistered["unavailable"], "task_not_registered")
        self.assertEqual(unregistered["pending_groups"],
                         [{"reason": "unavailable", "code": "task_not_registered",
                           "keys": [CONFLICTS[7]]}])
        self._assert_groups_match(unregistered)

    # ------------------------------------------------------------------
    # 6. the pause check
    # ------------------------------------------------------------------

    def _pause_refusal(self, label, who=OWNER):
        resp = self.client.get(f"{self._api(label)}{self.SESSION}", params={"stage": "stage1"},
                               headers=self._auth(who))
        self.assertEqual(resp.status_code, 409, resp.text[:400])
        return resp.json()["detail"]

    def test_06_pause_check_says_what_is_missing_and_who_can_pause(self):
        label = "pause"
        self._conflict_team(label, ["P01", "P02"], paused=False, arbitrators=(R2,))
        base = self._api(label)

        # Three stages are open: all three are named.
        detail = self._pause_refusal(label)
        self.assertEqual(set(detail), {"error_code", "params", "details", "message"})
        self.assertEqual(detail["error_code"], "arbitration_screening_not_paused")
        self.assertEqual(detail["message"], PAUSE_TEXT)
        self.assertEqual(detail["details"], PAUSE_TEXT)
        self.assertEqual(detail["params"], {"stages": ["screen", "fulltext", "coding"],
                                            "who_can_pause": "owner", "can_pause": True})
        # Nothing about the members' votes travels with it.
        for forbidden in ("P01", "include", "exclude", f"REASON-{B}-P02", A, B):
            self.assertNotIn(forbidden, json.dumps(detail))
        # Every way into the merge answers the same.
        others = [
            self.client.post(f"{base}{self.SESSION}/item",
                             json={"stage": "stage1", "zotero_key": "P01", "decision": "include"},
                             headers=self._auth(OWNER)),
            self.client.get(f"{base}{self.SESSION}/reveal",
                            params={"stage": "stage1", "zotero_key": "P01"},
                            headers=self._auth(OWNER)),
            self.client.post(f"{base}{self.SESSION}/finish", json={"stage": "stage1"},
                             headers=self._auth(OWNER)),
            self.client.get(f"{base}/screening-arbitrations/server-merge",
                            params={"stage": "stage1"}, headers=self._auth(OWNER)),
        ]
        for resp in others:
            self.assertEqual(resp.status_code, 409, resp.text[:300])
            self.assertEqual(resp.json()["detail"], detail)
        # Only the owner can pause; another arbitrator is told so.
        self.assertEqual(self._pause_refusal(label, who=R2)["params"],
                         {"stages": ["screen", "fulltext", "coding"],
                          "who_can_pause": "owner", "can_pause": False})

        # Two stages are open.
        self._set_modes(label, {"screen": "paused", "fulltext": "all", "coding": "all"})
        self.assertEqual(self._pause_refusal(label)["params"]["stages"], ["fulltext", "coding"])
        # One stage is open.
        self._set_modes(label, {"screen": "paused", "fulltext": "paused", "coding": "all"})
        one = self._pause_refusal(label)["params"]
        self.assertEqual((one["stages"], one["who_can_pause"], one["can_pause"]),
                         (["coding"], "owner", True))
        # All paused: the session opens.
        self._set_modes(label, {"screen": "paused", "fulltext": "paused", "coding": "paused"})
        self.assertEqual(self._open(label).status_code, 200)

    # ------------------------------------------------------------------
    # 7. team progress
    # ------------------------------------------------------------------

    def test_07_team_progress_counts_decisions_not_in_effect_yet(self):
        label = "pmix"
        self._three_member_team(label, ["R01", "R02", "R03", "R04"], missing={"R03", "R04"},
                                arbitrators=(R2,))
        before = self._progress(label)[OWNER]["arbitration"]["stage1"]
        self.assertEqual(before, {"completed": 0, "total": 0, "status": None,
                                  "updated_at": None, "not_in_effect": 0})

        # Decided, not archived: none of the four is in effect, and none is counted —
        # the footer of the arbitration page counts archived decisions only.
        self._open(label)
        for key in ("R01", "R02", "R03", "R04"):
            self._decide(label, key, "include")
        decided = self._progress(label)[OWNER]["arbitration"]["stage1"]
        self.assertEqual((decided["completed"], decided["total"], decided["not_in_effect"]),
                         (4, 4, 0))

        # Archived: two take effect, two wait for the third member — the same two
        # the footer of the page lists as not in effect.
        finished = self._finish(label).json()
        self.assertEqual(finished["workflow"]["sealed"], ["R01", "R02"])
        archived = self._progress(label)[OWNER]["arbitration"]["stage1"]
        self.assertEqual((archived["completed"], archived["total"], archived["not_in_effect"],
                          archived["status"]), (4, 4, 2, "completed"))
        self.assertEqual(archived["not_in_effect"], len(finished["workflow"]["pending"]))
        self.assertEqual(archived["not_in_effect"],
                         len(self._open(label).json()["workflow"]["pending"]))

        # The archive of the team whose sealing failed (test_04): the footer and the
        # team progress agree until the next opening seals the items.
        failed = self._progress("sealerr")[OWNER]["arbitration"]["stage1"]
        self.assertEqual((failed["not_in_effect"], failed["completed"]), (2, 2))
        self.assertEqual(len(self._open("sealerr").json()["workflow"]["pending"]), 0)
        self.assertEqual(self._progress("sealerr")[OWNER]["arbitration"]["stage1"]["not_in_effect"], 0)

        # Every other number is the same as with the switch off.
        with self._switch(False):
            off = self._progress(label)
        on = self._progress(label)
        self.assertEqual(off[OWNER]["arbitration"]["stage1"],
                         {key: value for key, value in on[OWNER]["arbitration"]["stage1"].items()
                          if key != "not_in_effect"})
        self.assertNotIn("not_in_effect", off[OWNER]["arbitration"]["stage1"])
        for name in off:
            stripped = json.loads(json.dumps(on[name]))
            for stage in stripped["arbitration"].values():
                stage.pop("not_in_effect")
            self.assertEqual(stripped, off[name], name)
        self.assertEqual(on[C]["arbitration"]["stage1"]["not_in_effect"], 0)

        # The third member votes: the other two take effect at the next opening.
        self._set_modes(label, {"screen": "all", "fulltext": "paused", "coding": "paused"})
        for key in ("R03", "R04"):
            self._vote(label, C, key, "include", notes="third member")
        self._set_modes(label, {"screen": "paused", "fulltext": "paused", "coding": "paused"})
        self.assertEqual(self._open(label).json()["workflow"]["sealed"], ["R03", "R04"])
        final = self._progress(label)[OWNER]["arbitration"]["stage1"]
        self.assertEqual((final["completed"], final["not_in_effect"]), (4, 0))

        # The other arbitrator has not decided anything: zero, on a session that
        # does not exist yet.
        self.assertEqual(on[R2]["arbitration"]["stage1"],
                         {"completed": 0, "total": 0, "status": None, "updated_at": None,
                          "not_in_effect": 0})
        self.assertNotIn("not_in_effect", off[R2]["arbitration"]["stage1"])

    def test_08_personal_tasks_have_no_such_count(self):
        label = "personal"
        if label not in self.built:
            self.built.add(label)
            self._build_team(label, ["Q01"], libraries=(X, A), team=False)
            from coscreen import db as db_mod
            for name, decision in ((X, "include"), (A, "exclude")):
                db_mod.save_decision(self.user_db[label][name], "Q01", decision,
                                     exclusion_reason="", notes="")
        self._open(label)
        self._decide(label, "Q01", "include")
        stage = self._progress(label)[OWNER]["arbitration"]["stage1"]
        self.assertEqual(stage, {"completed": 1, "total": 1, "status": "open",
                                 "updated_at": stage["updated_at"]})

    # ------------------------------------------------------------------
    # 9. the switch off: the answers are what they were
    # ------------------------------------------------------------------

    def test_09_with_the_switch_off_the_answers_are_what_they_were(self):
        label = "switch"
        self._conflict_team(label, CONFLICTS[:4])
        with self._frozen_clock():
            # The list: the same answer without the four fields of an item.
            on = self._open(label).content
            with self._switch(False):
                off = self._open(label).content
            self.assertEqual(dumps(without_new_item_fields(json.loads(on))), off)
            self.assertEqual(dumps(json.loads(on)), on)
            for item in json.loads(off)["items"]:
                self.assertEqual(set(item), ITEM_FIELDS_BEFORE)
            self.assertEqual(set(json.loads(on)["items"][0]), ITEM_FIELDS_BEFORE | {"authors", "item_type"})

            # A save without the field: the whole session, as before.
            self._decide(label, "C01", "include")
            on = self._decide(label, "C01", "include").content
            with self._switch(False):
                off = self._decide(label, "C01", "include").content
            self.assertEqual(dumps(without_new_item_fields(json.loads(on))), off)
            self.assertEqual(set(json.loads(off)["items"][0]), ITEM_FIELDS_BEFORE)

            # A save that asks for the item only still gets the whole session.
            with self._switch(False):
                self._decide(label, "C02", "include")
                old_page = self._decide(label, "C02", "include", item_only=True).json()
            self.assertEqual(len(old_page["items"]), 4)
            self.assertEqual(old_page["item"], {"zotero_key": "C02", "status": "decided"})

            # The reveal carries nothing new: the same bytes under both settings.
            on = self._reveal(label, "C01").content
            with self._switch(False):
                reveal_off = self._reveal(label, "C01").content
            self.assertEqual(on, reveal_off)
            on = self._open(label).json()["workflow"]
            with self._switch(False):
                off = self._open(label).json()["workflow"]
            self.assertEqual({key: value for key, value in on.items() if key != "pending_groups"}, off)
            self.assertNotIn("pending_groups", off)
            for key in ("C03", "C04"):
                self._decide(label, key, "include")
            self._finish(label)
            on = self._open(label).content
            with self._switch(False):
                off = self._open(label).content
            self.assertEqual(dumps(without_new_item_fields(json.loads(on))), off)

            # Team progress: the same rows without the count.
            on = self._progress(label)
            with self._switch(False):
                off = self._progress(label)
            self.assertEqual(off[OWNER]["arbitration"]["stage1"],
                             {"completed": 4, "total": 4, "status": "completed",
                              "updated_at": FIXED_TIME})
            for name in off:
                stripped = json.loads(json.dumps(on[name]))
                for stage in stripped["arbitration"].values():
                    self.assertEqual(stage.pop("not_in_effect"), 0)
                self.assertEqual(stripped, off[name], name)

        # The pause check: one sentence, exactly the one from before.
        self._conflict_team("swpause", ["W01"], paused=False)
        on = self._pause_refusal("swpause")
        with self._switch(False):
            off = self.client.get(
                f"{self._api('swpause')}{self.SESSION}", params={"stage": "stage1"},
                headers=self._auth(OWNER))
        self.assertEqual(off.status_code, 409, off.text[:300])
        self.assertEqual(off.content, dumps({"detail": PAUSE_TEXT}))
        self.assertEqual(on["message"], PAUSE_TEXT)

    # ------------------------------------------------------------------
    # 10. an archive from before the list data
    # ------------------------------------------------------------------

    def _stored_archive(self, label):
        """The archive as it is stored: records, decision rows and session rows."""
        with closing(sqlite3.connect(str(self.collab_path[label]))) as conn:
            records = conn.execute("SELECT COUNT(*) FROM screening_arbitrations").fetchone()[0]
            decisions = conn.execute(
                "SELECT zotero_key, decision, reason, decided_at, revealed, votes_json"
                " FROM arbitration_decision ORDER BY zotero_key").fetchall()
            sessions = conn.execute(
                "SELECT status, summary_json, snapshot_id, created_at, updated_at, completed_at"
                " FROM arbitration_session ORDER BY stage, arbitrator_id").fetchall()
        return records, decisions, sessions

    def _stored_metadata(self, label):
        with closing(sqlite3.connect(str(self.collab_path[label]))) as conn:
            return dict(conn.execute(
                "SELECT zotero_key, metadata_json FROM arbitration_decision").fetchall())

    def _archived_with_the_switch_off(self, label, decision="include"):
        """Opens the session, decides every key and archives it with the switch off.

        Returns the last answer, the one the page gets after archiving.
        """
        with self._switch(False):
            self._open(label)
            for key in self.keys[label]:
                self._decide(label, key, decision)
            self._finish(label)
            return self._open(label).json()

    def _assert_archive_untouched(self, label, before, reopened, stored, decisions):
        """``reopened`` is the archive ``before`` plus the list data; nothing stored changed."""
        self.assertEqual(reopened["status"], "completed")
        self.assertEqual({key: value for key, value in reopened.items()
                          if key not in ("items", "workflow")},
                         {key: value for key, value in before.items()
                          if key not in ("items", "workflow")})
        self.assertEqual([item["zotero_key"] for item in reopened["items"]],
                         [item["zotero_key"] for item in before["items"]])
        for item, old in zip(reopened["items"], before["items"]):
            self.assertEqual({key: value for key, value in item.items()
                              if key not in NEW_ITEM_FIELDS}, old)
            self.assertEqual(item["decision"], decisions[item["zotero_key"]])
            self.assertTrue(item["decided_at"])
        self.assertEqual(self._stored_archive(label), stored)

    def _assert_no_more_reading_of_the_libraries(self, label, items):
        """From now on the archive opens the short way again, as it did before."""
        with mock.patch.object(self.session_mod, "_load_article_metadata",
                               side_effect=AssertionError("the archive was opened in full again")):
            again = self._open(label).json()
        self.assertEqual(again["items"], items)

    def test_10_an_archive_from_before_the_list_data_gets_it_at_the_next_opening(self):
        """A session archived while the switch was off holds no authors and types yet."""
        label, keys = "oldarchive", ["O01", "O02", "O03"]
        self._conflict_team(label, keys)
        before = self._archived_with_the_switch_off(label)
        self.assertNotIn("authors", before["items"][0])
        stored = self._stored_archive(label)

        # The archive is still an archive: the same record, the same decisions and
        # times, the same session row; only the list data was added.
        reopened = self._open(label).json()
        self._assert_archive_untouched(label, before, reopened, stored,
                                       {key: "include" for key in keys})
        # The sealing report is the same; with the switch on it has its (empty) groups.
        self.assertEqual({key: value for key, value in reopened["workflow"].items()
                          if key != "pending_groups"}, before["workflow"])
        self.assertEqual(reopened["workflow"]["pending_groups"], [])
        for item in reopened["items"]:
            self.assertEqual(item["authors"], authors_of(item["zotero_key"]))
            self.assertEqual(item["item_type"], kind_of(item["zotero_key"]))
        self._assert_no_more_reading_of_the_libraries(label, reopened["items"])

    # ------------------------------------------------------------------
    # 11. an archive whose queue would come out differently today
    # ------------------------------------------------------------------

    def test_11_personal_archive_keeps_an_item_that_is_no_longer_a_conflict(self):
        """The case found in review: a personal task archived while the switch was
        off; one of its items stops being a conflict; the first opening with the
        switch on."""
        label, keys = "pershrink", ["P01", "P02", "P03"]
        decided = {"P01": "exclude", "P02": "include", "P03": "include"}
        self._personal_task(label, keys)
        with self._switch(False):
            self._open(label)
            self._decide(label, "P01", "exclude", reason="OWNER-REASON-P01")
            self._decide(label, "P02", "include")
            self._decide(label, "P03", "include")
            self._finish(label)
            before = self._open(label).json()
        self.assertEqual((before["summary"]["total"], before["summary"]["decided"]), (3, 3))

        # After the archive the first library votes the same as the second on P01.
        from coscreen import db as db_mod
        db_mod.save_decision(self.user_db[label][X], "P01", "exclude",
                             exclusion_reason="", notes="")
        with self._switch(False):
            control = self._open(label).json()
        self.assertEqual([item["zotero_key"] for item in control["items"]], keys)
        stored = self._stored_archive(label)

        # Turning the switch on changes nothing but the columns: P01 is still in
        # the list, with the arbitrator's decision on it, and the total is still 3.
        reopened = self._open(label).json()
        self._assert_archive_untouched(label, before, reopened, stored, decided)
        self.assertEqual([item["status"] for item in reopened["items"]], ["decided"] * 3)
        for item in reopened["items"]:
            self.assertEqual(item["authors"], authors_of(item["zotero_key"]))
            self.assertEqual(item["item_type"], kind_of(item["zotero_key"]))
        # The arbitrator's own reason comes with the columns, for the one item they
        # gave a reason for.
        reopened_items = {item["zotero_key"]: item for item in reopened["items"]}
        self.assertEqual([key for key, item in reopened_items.items() if item.get("reason")],
                         ["P01"])
        self.assertEqual(reopened_items["P01"]["reason"], "OWNER-REASON-P01")
        self.assertEqual(json.dumps(reopened).count("OWNER-REASON-P01"), 1)
        self._assert_no_more_reading_of_the_libraries(label, reopened["items"])

    def test_12_team_archive_keeps_an_item_that_is_no_longer_a_conflict(self):
        """The same for a team task whose archive has not taken effect yet: it waits
        for a member who has not screened; one item stops being a conflict."""
        label, keys = "teamshrink", ["U01", "U02", "U03"]
        decided = {key: "include" for key in keys}
        self._three_member_team(label, keys, missing=set(keys))
        with self._switch(False):
            self._open(label)
            for key in keys:
                self._decide(label, key, "include")
            self._finish(label)
            before = self._open(label).json()
        self.assertEqual(before["workflow"]["pending"],
                         {key: "pending_screening" for key in keys})

        # After the archive the second member votes the same as the first on U02.
        self._set_modes(label, {"screen": "all", "fulltext": "paused", "coding": "paused"})
        self._vote(label, B, "U02", a_decides("U02"), reason=f"REASON-{B}-U02")
        self._set_modes(label, {"screen": "paused", "fulltext": "paused", "coding": "paused"})
        with self._switch(False):
            control = self._open(label).json()
        self.assertEqual([item["zotero_key"] for item in control["items"]], keys)
        self.assertNotIn("U02", control["workflow"]["pending"])
        stored = self._stored_archive(label)

        reopened = self._open(label).json()
        self._assert_archive_untouched(label, before, reopened, stored, decided)
        self.assertEqual({key: value for key, value in reopened["workflow"].items()
                          if key != "pending_groups"}, control["workflow"])
        self.assertEqual(reopened["workflow"]["pending_groups"],
                         [{"reason": "pending_screening", "code": None,
                           "keys": sorted(control["workflow"]["pending"])}])
        self.assertEqual([item["status"] for item in reopened["items"]], ["decided"] * 3)
        for item in reopened["items"]:
            self.assertEqual(item["authors"], authors_of(item["zotero_key"]))
            self.assertEqual(item["item_type"], kind_of(item["zotero_key"]))
        self._assert_no_more_reading_of_the_libraries(label, reopened["items"])

    def test_13_two_requests_open_the_same_old_archive_at_once(self):
        """Several requests open the same archive for the first time with the switch
        on, all at the same moment."""
        label, keys = "together", ["G01", "G02", "G03", "G04"]
        decided = {key: "exclude" for key in keys}
        self._conflict_team(label, keys)
        with self._switch(False):
            self._open(label)
            for key in keys:
                self._decide(label, key, "exclude", reason=f"OWNER-REASON-{key}")
            self._finish(label)
            before = self._open(label).json()
        stored = self._stored_archive(label)

        # Every request takes the same time over the libraries, so all of them are
        # inside the step that fills the columns in before the first one has written.
        real_read = self.session_mod._load_article_metadata
        reads = []

        def slow_read(*args, **kwargs):
            reads.append(threading.get_ident())
            time.sleep(0.3)
            return real_read(*args, **kwargs)

        together = threading.Barrier(len(keys))
        answers = {}

        def opener(tag):
            try:
                together.wait(timeout=30)
                answers[tag] = self._open(label)
            except Exception as exc:  # noqa: BLE001 - asserted below
                answers[tag] = exc

        with mock.patch.object(self.session_mod, "_load_article_metadata", side_effect=slow_read):
            threads = [threading.Thread(target=opener, args=(index,)) for index in range(len(keys))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(120)
        self.assertEqual(len(answers), len(keys))
        for tag, answer in answers.items():
            self.assertNotIsInstance(answer, BaseException, (tag, repr(answer)))

        bodies = [answer.json() for answer in answers.values()]
        for body in bodies:
            self._assert_archive_untouched(label, before, body, stored, decided)
        for body in bodies[1:]:
            self.assertEqual(body, bodies[0])
        for item in bodies[0]["items"]:
            self.assertEqual(item["authors"], authors_of(item["zotero_key"]))
        # Each request read the libraries at most once, and the rows are complete.
        self.assertTrue(0 < len(reads) <= len(keys), reads)
        metadata = self._stored_metadata(label)
        self.assertEqual(sorted(metadata), keys)
        for key, raw in metadata.items():
            self.assertEqual(json.loads(raw)["authors"], authors_of(key))
        self._assert_no_more_reading_of_the_libraries(label, bodies[0]["items"])

    # ------------------------------------------------------------------
    # 12. the libraries cannot be read at that opening
    # ------------------------------------------------------------------

    def test_14_an_archive_opened_while_the_libraries_are_unreadable_is_filled_in_later(self):
        """Filling in the columns has more than one chance: a library that cannot be
        read at that moment is read at a later opening."""
        label, keys = "unreadable", ["L01", "L02", "L03"]
        decided = {key: "include" for key in keys}
        self._conflict_team(label, keys)
        before = self._archived_with_the_switch_off(label)
        stored, metadata = self._stored_archive(label), self._stored_metadata(label)
        libraries = {str(path) for path in self.user_db[label].values()}
        owner_library = {str(self.user_db[label][OWNER])}
        real_connect = self.session_mod._read_only_connection

        def unreadable(paths):
            def connect(path):
                if str(path) in paths:
                    raise sqlite3.OperationalError("database is locked")
                return real_connect(path)
            return connect

        # No library can be read: the archive is answered as it is, and nothing of
        # what was found — nothing — is recorded as final.
        with mock.patch.object(self.session_mod, "_read_only_connection",
                               side_effect=unreadable(libraries)):
            first = self._open(label).json()
        self._assert_archive_untouched(label, before, first, stored, decided)
        self.assertEqual([item["authors"] for item in first["items"]], [""] * len(keys))
        self.assertEqual(self._stored_metadata(label), metadata)

        # One library cannot be read: the same, although the others have every article.
        with mock.patch.object(self.session_mod, "_read_only_connection",
                               side_effect=unreadable(owner_library)):
            second = self._open(label).json()
        self.assertEqual(second["items"], first["items"])
        self.assertEqual(self._stored_metadata(label), metadata)

        # The libraries can be read again: the next opening fills the columns in.
        third = self._open(label).json()
        self._assert_archive_untouched(label, before, third, stored, decided)
        for item in third["items"]:
            self.assertEqual(item["authors"], authors_of(item["zotero_key"]))
            self.assertEqual(item["item_type"], kind_of(item["zotero_key"]))
        for raw in self._stored_metadata(label).values():
            self.assertEqual(json.loads(raw)[self.session_mod.LIST_DATA_KEY],
                             self.session_mod.LIST_DATA_VERSION)
        self._assert_no_more_reading_of_the_libraries(label, third["items"])

    def test_15_an_item_missing_from_the_libraries_is_recorded_as_blank(self):
        """The libraries can be read and an article is simply not in them: its two
        columns stay blank for good, and the libraries are not read again for it."""
        label, keys = "absent", ["M01", "M02"]
        decided = {key: "include" for key in keys}
        self._personal_task(label, keys)
        before = self._archived_with_the_switch_off(label)
        stored = self._stored_archive(label)
        for path in self.user_db[label].values():
            with closing(sqlite3.connect(str(path), timeout=15)) as conn:
                conn.execute("DELETE FROM articles WHERE zotero_key=?", ("M02",))
                conn.commit()

        reopened = self._open(label).json()
        self._assert_archive_untouched(label, before, reopened, stored, decided)
        self.assertEqual([(item["authors"], item["item_type"]) for item in reopened["items"]],
                         [(authors_of("M01"), kind_of("M01")), ("", "")])
        metadata = self._stored_metadata(label)
        self.assertEqual([json.loads(metadata[key])[self.session_mod.LIST_DATA_KEY] for key in keys],
                         [self.session_mod.LIST_DATA_VERSION] * len(keys))
        self._assert_no_more_reading_of_the_libraries(label, reopened["items"])

    # ------------------------------------------------------------------
    # 13. the count between two polls
    # ------------------------------------------------------------------

    def test_16_the_count_is_remembered_between_two_polls_and_follows_a_new_record(self):
        """The page polls the team progress every 15 s. The parsed archive rows of an
        arbitrator are remembered from one poll to the next; a record archived in
        between is parsed; a record that cannot be read at one poll is not remembered
        as "nothing archived"."""
        label, keys = "remembered", ["N01", "N02", "N03"]
        self.built.add(label)
        self._build_team(label, keys, (A, B, C))
        for key in ("N01", "N02"):
            self._vote(label, A, key, "include")
            self._vote(label, B, key, "exclude", reason=f"REASON-{B}-{key}")
        self._vote(label, C, "N03", "include", notes="third member")
        self._set_modes(label, {"screen": "paused", "fulltext": "paused", "coding": "paused"})
        self._open(label)
        self._decide(label, "N01", "include")
        self._decide(label, "N02", "include")
        self._finish(label)
        store = str(self.collab_path[label])
        actor = str(self.users[OWNER]["user_id"])

        def counted():
            return self._progress(label)[OWNER]["arbitration"]["stage1"]["not_in_effect"]

        def records():
            """The remember key of the owner's stage1 archive: the number of
            records, the newest one's id and the newest one's content."""
            with closing(sqlite3.connect(store)) as conn:
                count, newest = conn.execute(
                    "SELECT COUNT(*), COALESCE(MAX(id), 0) FROM screening_arbitrations"
                    " WHERE stage='stage1' AND arbitrator_id=?", (actor,)).fetchone()
                payload = conn.execute(
                    "SELECT records_json FROM screening_arbitrations"
                    " WHERE stage='stage1' AND arbitrator_id=?"
                    " ORDER BY id DESC LIMIT 1", (actor,)).fetchone()
            digest = "" if payload is None else hashlib.sha256(
                (payload[0] or "").encode("utf-8")).hexdigest()
            return (int(count), int(newest), digest)

        def remembered():
            return sorted(key[3:] for key in self.session_mod._ARCHIVED_ROWS if key[0] == store)

        # Two decisions are archived and neither is in effect yet.
        self.assertEqual(counted(), 2)
        # The next poll does not parse the archive again: it uses what was remembered.
        with mock.patch.object(self.session_mod, "decision_arbitration_rows",
                               side_effect=AssertionError("the archive was parsed again")):
            self.assertEqual(counted(), 2)
        self.assertEqual(remembered(), [records()])
        first = records()

        # A new conflict is decided and archived: another record, parsed again.
        self._set_modes(label, {"screen": "all", "fulltext": "paused", "coding": "paused"})
        self._vote(label, A, "N03", "exclude", reason=f"REASON-{A}-N03")
        self._set_modes(label, {"screen": "paused", "fulltext": "paused", "coding": "paused"})
        self.assertEqual(self._open(label).json()["status"], "open")
        self._decide(label, "N03", "include")
        self._finish(label)
        self.assertGreater(records(), first)
        self.assertEqual(counted(), 3)
        # (The result under the old count and id may still be remembered; it is not used.)
        self.assertIn(records(), remembered())

        # A record that cannot be read at one poll is not remembered as final.
        self.session_mod._ARCHIVED_ROWS.clear()
        with mock.patch.object(self.session_mod, "decision_arbitration_rows", return_value={}):
            self.assertEqual(counted(), 0)
        self.assertEqual(remembered(), [])
        self.assertEqual(counted(), 3)

        # With the remembering switched off, every poll parses the archive again.
        self.session_mod._ARCHIVED_ROWS.clear()
        with mock.patch.object(self.switches, "ARBITRATION_ARCHIVE_ROWS_REMEMBERED", False):
            self.assertEqual(counted(), 3)
        self.assertEqual(remembered(), [])

    # ------------------------------------------------------------------
    # 15. a record edited by hand behind the protection
    # ------------------------------------------------------------------

    def test_18_a_hand_edited_archive_record_changes_the_count_at_once(self):
        """Somebody bypasses the no-update trigger and edits an existing record's
        content: the number of records and the newest id stay the same, but the
        next poll of the team progress still counts anew."""
        label, keys = "handedit", ["H01", "H02"]
        self._conflict_team(label, keys)
        self._open(label)
        for key in keys:
            self._decide(label, key, "include")
        # Both screeners have screened, so the archive would take effect at
        # once; the sealing is forced to fail so the two items stay archived
        # and not yet in effect (the shape this test is about).
        from custom_backend import arbitration_session_api as api
        with mock.patch.object(api, "run_team_arbitration_seal",
                               side_effect=sqlite3.OperationalError(
                                   "database is locked")):
            self._finish(label)
        store = str(self.collab_path[label])
        actor = str(self.users[OWNER]["user_id"])

        def counted():
            return self._progress(label)[OWNER]["arbitration"]["stage1"]["not_in_effect"]

        # Two decisions are archived and neither is in effect yet; the next poll
        # uses what was remembered.
        self.assertEqual(counted(), 2)
        with mock.patch.object(self.session_mod, "decision_arbitration_rows",
                               side_effect=AssertionError("the archive was parsed again")):
            self.assertEqual(counted(), 2)

        # The same two records and the same newest id, one content changed:
        # H01 is no longer "adjudicated" in the newest record.
        with closing(sqlite3.connect(store)) as conn:
            record_id, payload = conn.execute(
                "SELECT id, records_json FROM screening_arbitrations"
                " WHERE stage='stage1' AND arbitrator_id=? ORDER BY id DESC LIMIT 1",
                (actor,)).fetchone()
            records = json.loads(payload)
            for saved in records:
                if saved.get("zotero_key") == "H01":
                    saved["arbitration_status"] = "unresolved"
            conn.execute("DROP TRIGGER screening_arbitrations_no_update")
            conn.execute("UPDATE screening_arbitrations SET records_json=? WHERE id=?",
                         (json.dumps(records, ensure_ascii=False), record_id))
            conn.commit()
        self.assertEqual(counted(), 1)

    # ------------------------------------------------------------------
    # 16. the team progress and the footer agree on settled conflicts
    # ------------------------------------------------------------------

    def test_19_team_progress_drops_items_that_are_no_longer_conflicts(self):
        """A member later votes the same as the first member on an archived item:
        the item is no longer a conflict and needs no arbitration, so the footer
        drops it — and the team progress counts it no more."""
        label, keys = "shrink2", ["V01", "V02", "V03"]
        self._three_member_team(label, keys, missing=set(keys))
        self._open(label)
        for key in keys:
            self._decide(label, key, "include")
        self._finish(label)
        stage = self._progress(label)[OWNER]["arbitration"]["stage1"]
        self.assertEqual((stage["completed"], stage["not_in_effect"]), (3, 3))

        # B votes the same as A on V02: no longer a conflict, the footer drops it.
        self._set_modes(label, {"screen": "all", "fulltext": "paused", "coding": "paused"})
        self._vote(label, B, "V02", a_decides("V02"), reason=f"REASON-{B}-V02")
        self._set_modes(label, {"screen": "paused", "fulltext": "paused", "coding": "paused"})

        footer = self._open(label).json()["workflow"]["pending"]
        stage = self._progress(label)[OWNER]["arbitration"]["stage1"]
        self.assertEqual(sorted(footer), ["V01", "V03"])
        self.assertEqual((stage["completed"], stage["not_in_effect"]), (3, 2))
        # The next poll of the same votes: the same count.
        stage = self._progress(label)[OWNER]["arbitration"]["stage1"]
        self.assertEqual(stage["not_in_effect"], 2)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
