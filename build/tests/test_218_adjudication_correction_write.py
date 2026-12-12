"""Correcting an adjudication that is already in effect (the write step, real routes).

Real HTTP via TestClient; real team building. The adjudications are made
effective through the session routes the page itself uses
(``/screening-arbitrations/session``: open, decide, finish), so a correction
starts from exactly what a page session leaves behind. Pinned here:

- stage1 and stage2 adjudications: corrected decision takes effect, the
  correction record is appended, the original record steps down and is kept
  in full as evidence, the archive's newest row carries the correction;
- who may correct: arbitrators only (not the owner unless an arbitrator), the
  one who made it effective, any current arbitrator once that one is gone;
- blank reason, invalid decision, stale version, not in effect;
- correcting a correction back: every step leaves a trace;
- a write that fails part-way leaves nothing behind (every table compared
  before and after);
- judge before show: nothing of undecided items in any answer;
- the three settled-rule tiers and the switch;
- later-stage data stays as it was, statistics stop counting the item, the
  inventory says which data was recorded before the correction.
"""
from __future__ import annotations

import hashlib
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

sys.path.insert(0, str(Path(__file__).resolve().parent))  # noqa: E402 - sibling storage fixtures
import test_s2_terminal_facts as storage_tests  # noqa: E402

_SWITCH_OFF = (
    os.environ.get("REVIEWFLOW_FAST_PATHS", "").strip().lower() == "off"
    or os.environ.get("REVIEWFLOW_ADJUDICATION_CORRECTION", "").strip().lower()
    == "off")

OWNER = "cwowner"
CODERS = ("cwa", "cwb")
ARBITRATORS = ("cwza", "cwzb")
OUTSIDER = "cwout"

# A page session makes every decided item of the stage effective at once (the
# finish is refused while conflicts of that stage remain), so each sealing
# arbitrator has a session of their own, and items that must be in effect by
# different arbitrators live in different tasks.
A1 = "CWA1"   # stage1 sealed EXCLUDE by za -> corrected to include, later back
A2 = "CWA2"   # stage1 sealed INCLUDE by za, agreed at full text, has data
D1 = "CWA3"   # stage1 sealed INCLUDE by za, waiting at full text
B1 = "CWB1"   # stage1 sealed INCLUDE by za; stage2 sealed EXCLUDE by zb -> corrected
T1 = "CWT1"   # one key per settled-rule tier
T2 = "CWT2"
T3 = "CWT3"
X1 = "CWX8"   # sealed by za; a copy of the same record is put into a member library
X2 = "CWX9"   # sealed by za; a different adjudicated record is put into a member library
KEYS_PLAIN = (A1, A2, D1, B1, T1, T2, T3, X1, X2)
C1 = "CWC1"   # a conflict nobody adjudicated
C2 = "CWC2"   # decided by zb, never finished
C3 = "CWC3"   # a conflict nobody touched
KEYS_PENDING = (C1, C2, C3)
W1 = "CWB1A"  # owner-is-arbitrator team: sealed by zb
W2 = "CWB2A"  # owner-is-arbitrator team: sealed by the owner

_UPSERT_LIBRARY = (
    "INSERT INTO team_vote_revision_meta (singleton, format_version,"
    " library_id, seeded_stage1, seeded_stage2, advances)"
    " VALUES (1, 2, ?, 0, 0, 0) ON CONFLICT(singleton) DO UPDATE SET"
    " library_id=excluded.library_id")
_INSERT_ARTICLE = (
    "INSERT INTO articles (zotero_key, title, is_duplicate_of, import_order)"
    " VALUES (?, ?, NULL, ?)")
_LATCH = "UPDATE workflow_state SET team_latched=1 WHERE singleton=1"
SESSION = "/screening-arbitrations/session"
_INV = "/api/tasks/{task}/team-arbitration/correction-inventory"
_COR = "/api/tasks/{task}/team-arbitration/correction"
_CORRECTION_OPERATION = "team_arbitration:correction"


def _hash_database(path):
    """Digest of every table in one database file (row by row, sorted)."""
    digest = hashlib.sha256()
    with closing(sqlite3.connect(str(path))) as conn:
        tables = [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        for table in tables:
            digest.update(table.encode("utf-8"))
            rows = conn.execute(f"SELECT * FROM {table}").fetchall()  # noqa: S608
            for line in sorted(repr(tuple(row)) for row in rows):
                digest.update(line.encode("utf-8"))
    return digest.hexdigest()


class CorrectionWriteBase(unittest.TestCase):
    """Real teams whose adjudications were made effective by page sessions."""

    task_id: dict = {}
    collab_path: dict = {}
    instance_id: dict = {}
    user_db: dict = {}
    keys: dict = {}

    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient

        from custom_backend import auth as auth_mod
        from custom_backend import main as main_mod

        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.main_mod = main_mod
        cls.users = {}
        for name in (OWNER, *CODERS, *ARBITRATORS, OUTSIDER):
            user = auth_mod.create_user(name, "Correct-An-Adjudication-2026")
            cls.users[name] = {
                "user_id": user["id"], "username": user["username"],
                "token": auth_mod.create_access_token(
                    user["id"], user["username"])}
        cls.collab = importlib.import_module("coscreen.task_collaboration")
        cls.cdb = importlib.import_module("coscreen.db")
        cls.wf = importlib.import_module("coscreen.review_workflow")
        cls.tasks = importlib.import_module("coscreen.tasks")
        cls.tf = importlib.import_module("coscreen.team_terminal_facts")
        cls.tr = importlib.import_module("coscreen.team_terminal_registry")
        cls.receipts = importlib.import_module("coscreen.team_flow_receipts")
        cls.tsl = importlib.import_module("custom_backend.team_source_lifecycle")

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    # ------------------------------------------------------------------
    # team building (the recipe of the page-arbitration tests)
    # ------------------------------------------------------------------
    @classmethod
    def _auth(cls, name):
        return {"Authorization": "Bearer " + cls.users[name]["token"]}

    @classmethod
    def _build_team(cls, label, keys, *, owner_business, arbitrators):
        cdb, wf, tasks, tf, tr, receipts = (
            cls.cdb, cls.wf, cls.tasks, cls.tf, cls.tr, cls.receipts)
        coding_evidence = importlib.import_module("coscreen.coding_evidence")
        arbitration = importlib.import_module("coscreen.screening_arbitration")
        session = importlib.import_module("coscreen.arbitration_session")
        collab = cls.collab
        owner = cls.users[OWNER]
        owner_uid = owner["user_id"]
        task_id = cls.client.post(
            "/api/tasks", json={"name": f"cw-{label}-" + uuid.uuid4().hex[:8]},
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
            business_role=owner_business, task_id=task_id)
        slug = tasks.slugify_screener
        user_db = {OWNER: task_dir / f"{slug(owner['username'])}.db"}
        user_db.update({name: task_dir / f"{slug(cls.users[name]['username'])}.db"
                        for name in (*CODERS, *arbitrators)})
        for name in CODERS:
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
        articles = [(key, f"CW {key}", index) for index, key in enumerate(keys)]
        for name, path in user_db.items():
            cdb.init_db(path)
            wf.migrate(path)
            tf.prepare_team_terminal_facts(path)
            receipts.prepare_team_flow_receipts(path)
            coding_evidence.ensure_fields(path)
            conn = sqlite3.connect(str(path), timeout=15)
            try:
                conn.execute("PRAGMA foreign_keys=ON")
                conn.execute(_UPSERT_LIBRARY, ("%032x" % cls.users[name]["user_id"],))
                conn.executemany(_INSERT_ARTICLE, articles)
                if name == OWNER:
                    conn.execute(_LATCH)
                conn.commit()
            finally:
                conn.close()
        tr.prepare_team_terminal_registry(collab_path)
        arbitration.prepare_arbitration_attestation_storage(collab_path)
        session.prepare_team_session_storage(str(collab_path))
        with closing(sqlite3.connect(str(collab_path))) as conn:
            row = conn.execute(
                "SELECT task_instance_id FROM main.team_task_protocol"
                " LIMIT 1").fetchone()
        assert row is not None, "protocol row must exist after create_task"
        instance_id = str(row[0])
        tf.prepare_team_terminal_facts(collab_path)
        receipts.prepare_team_flow_receipts(collab_path)
        # create_task registered the owner's library before the file existed;
        # register the coders, then let the owner-only repair re-register the
        # owner's current file.
        for name in CODERS:
            uid = cls.users[name]["user_id"]
            library = "%032x" % uid
            token = cls.tsl.make_source_identity(
                task_dir=task_dir, source_path=user_db[name],
                source_user_id=uid, source_library_id=library)
            writer = sqlite3.connect(str(collab_path), timeout=15)
            writer.row_factory = sqlite3.Row
            try:
                writer.execute("BEGIN IMMEDIATE")
                tr.register_source_on(
                    writer, task_instance_id=instance_id,
                    source_user_id=uid, source_library_id=library,
                    source_path_identity=token,
                    registration_id=f"reg-cw-{label}-{name}")
                writer.commit()
            finally:
                writer.close()
        repair = cls.client.post(
            f"/api/tasks/{task_id}/collaboration/repair/source-reregister",
            json={"user_id": owner_uid}, headers=cls._auth(OWNER))
        assert repair.status_code == 200, repair.text
        cls.task_id[label] = task_id
        cls.collab_path[label] = collab_path
        cls.instance_id[label] = instance_id
        cls.user_db[label] = user_db
        cls.keys[label] = list(keys)

    @classmethod
    def _vote(cls, label, name, key, decision, *, stage="stage1", reason="",
              notes=""):
        route = "decisions" if stage == "stage1" else "stage2/decisions"
        resp = cls.client.post(
            f"/api/tasks/{cls.task_id[label]}/{route}",
            json={"zotero_key": key, "decision": decision, "reason": reason,
                  "notes": notes, "tags": None},
            headers=cls._auth(name))
        assert resp.status_code == 200, (name, key, stage, resp.text[:400])

    @classmethod
    def _modes(cls, label, mode):
        """Every stage to one mode (``paused`` while adjudicating, ``all``
        when members vote)."""
        base = f"/api/tasks/{cls.task_id[label]}"
        settings = cls.client.get(
            f"{base}/workflow-settings", headers=cls._auth(OWNER)).json()
        for value in settings["stages"].values():
            value["mode"] = mode
        resp = cls.client.put(
            f"{base}/workflow-settings", headers=cls._auth(OWNER),
            json={"expected_version": settings["version"],
                  "stages": settings["stages"], "evidence_required_field_ids": []})
        assert resp.status_code == 200, resp.text

    @classmethod
    def _seal_all(cls, label, who, decisions, *, stage="stage1"):
        """Decisions made effective together by the page's own session.

        ``decisions`` is ``[(key, decision, reason), ...]``: one session, every
        item decided, then finished.  The finish is what writes the completion
        records, so all the items of one sealing share the arbitrator.
        """
        base = f"/api/tasks/{cls.task_id[label]}"
        opened = cls.client.get(f"{base}{SESSION}", params={"stage": stage},
                                headers=cls._auth(who))
        assert opened.status_code == 200, opened.text[:400]
        listed = [item["zotero_key"] for item in opened.json()["items"]]
        for key, _decision, _reason in decisions:
            assert key in listed, (stage, key, opened.text[:400])
        for key, decision, reason in decisions:
            decided = cls.client.post(
                f"{base}{SESSION}/item",
                json={"stage": stage, "zotero_key": key, "decision": decision,
                      "reason": reason},
                headers=cls._auth(who))
            assert decided.status_code == 200, decided.text[:400]
        finished = cls.client.post(
            f"{base}{SESSION}/finish", json={"stage": stage},
            headers=cls._auth(who))
        assert finished.status_code == 200, finished.text[:600]
        sealed = finished.json()["workflow"]["sealed"]
        assert sorted(sealed) == sorted(key for key, _d, _r in decisions), (
            sealed, finished.text[:600])

    @classmethod
    def _seal(cls, label, key, who, decision, reason, *, stage="stage1"):
        """One adjudication made effective by the page's own session."""
        cls._seal_all(label, who, [(key, decision, reason)], stage=stage)

    # ------------------------------------------------------------------
    # actions and readers
    # ------------------------------------------------------------------
    def _inventory(self, label, stage, key, name, expect=200):
        resp = self.client.get(
            _INV.format(task=self.task_id[label]),
            params={"stage": stage, "zotero_key": key},
            headers=self._auth(name))
        self.assertEqual(resp.status_code, expect, resp.text[:600])
        return resp

    def _correct(self, label, stage, key, name, decision, reason, version,
                 expect=200, request_id=None):
        headers = self._auth(name)
        if request_id is not None:
            headers["X-Request-Id"] = request_id
        resp = self.client.post(
            _COR.format(task=self.task_id[label]),
            json={"stage": stage, "zotero_key": key, "decision": decision,
                  "reason": reason, "version": version},
            headers=headers)
        self.assertEqual(resp.status_code, expect, resp.text[:800])
        return resp

    def _keyed(self, label, stage, key, name=OWNER):
        resp = self.client.post(
            f"/api/tasks/{self.task_id[label]}/work-items/{stage}/keyed",
            json={"zotero_keys": [key]}, headers=self._auth(name))
        self.assertEqual(resp.status_code, 200, resp.text[:400])
        return resp.json()["items_by_key"][key]

    def _queue(self, label, stage, name):
        resp = self.client.get(
            f"/api/tasks/{self.task_id[label]}/work-queue/{stage}",
            headers=self._auth(name))
        self.assertEqual(resp.status_code, 200, resp.text[:400])
        return sorted(item["key"] for item in resp.json()["queue"])

    def _snapshot(self, label):
        files = {"collaboration.db": _hash_database(self.collab_path[label])}
        for name, path in self.user_db[label].items():
            files[path.name] = _hash_database(path)
        return files

    @staticmethod
    def _libraries_of(snapshot):
        return {name: value for name, value in snapshot.items()
                if name != "collaboration.db"}

    def _seal_record(self, label, stage, key):
        """The completion record stored in the public cabinet."""
        conn = sqlite3.connect(
            f"{self.collab_path[label].resolve().as_uri()}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN")
        try:
            return self.tf.read_seal_on(
                conn, task_instance_id=self.instance_id[label], stage=stage,
                item_key=key)
        finally:
            conn.close()

    def _seal_ids(self, label, stage):
        conn = sqlite3.connect(
            f"{self.collab_path[label].resolve().as_uri()}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN")
        try:
            return [seal["seal_id"] for seal in self.tf.list_seals_on(
                conn, task_instance_id=self.instance_id[label], stage=stage)]
        finally:
            conn.close()

    def _corrections(self, label):
        with closing(sqlite3.connect(str(self.collab_path[label]))) as conn:
            rows = conn.execute(
                "SELECT payload_json FROM team_flow_receipts WHERE operation=?"
                " ORDER BY rowid", (_CORRECTION_OPERATION,)).fetchall()
        return [json.loads(row[0]) for row in rows]

    def _records(self, label, stage):
        with closing(sqlite3.connect(str(self.collab_path[label]))) as conn:
            rows = conn.execute(
                "SELECT id, records_json FROM screening_arbitrations"
                " WHERE stage=? ORDER BY id", (stage,)).fetchall()
        return [(row[0], json.loads(row[1])) for row in rows]

    def _attestations(self, label):
        with closing(sqlite3.connect(str(self.collab_path[label]))) as conn:
            return conn.execute(
                "SELECT COUNT(*) FROM screening_arbitration_attestations"
            ).fetchone()[0]

    def _library_seal(self, label, name, stage, key):
        """The completion record one member library holds for an article."""
        conn = sqlite3.connect(str(self.user_db[label][name]), timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN")
        try:
            return self.tf.read_seal_on(
                conn, task_instance_id=self.instance_id[label], stage=stage,
                item_key=key)
        finally:
            conn.close()

    def _put_into_library(self, label, name, payload):
        """Put one completion record into a member library (old data only)."""
        conn = sqlite3.connect(str(self.user_db[label][name]), timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN IMMEDIATE")
        try:
            record = self.tf.append_seal_on(conn, payload, origin="collab")
            conn.commit()
            return record
        finally:
            conn.close()

    def _metrics_or_none(self, label):
        """The team flow numbers the statistics page reads, or None when they
        cannot be read just now (the test says so instead of hiding why)."""
        resp = self.client.get(
            f"/api/tasks/{self.task_id[label]}/prisma-metrics",
            params={"mode": "team"}, headers=self._auth(OWNER))
        if resp.status_code != 200:
            return None
        return resp.json()["fields"]

    def _seed_downstream(self, label, key):
        """Later-stage rows for one article across the members' libraries."""
        stamp = "2026-12-01T00:00:00.000Z"
        plans = {
            "cwza": [
                ("INSERT INTO fulltexts (zotero_key, filename, path, sha256,"
                 " n_pages, added_at) VALUES (?, 'a.pdf', 'a.pdf', 'sha', 3, ?)",
                 (key, stamp)),
                ("INSERT INTO highlights (zotero_key, page, text, color, note,"
                 " created_at) VALUES (?, 1, 'h1', 'jade', '', ?)", (key, stamp)),
                ("INSERT INTO review_effects (study_id, comparison, outcome,"
                 " timepoint, measure, estimate, se, source_key, input_json,"
                 " entry_method, selected, source_locator) VALUES (?, 'C', 'O',"
                 " 'T', 'MD', 1.0, 0.5, ?, '{}', 'manual', 1, '')", (key, key)),
            ],
            "cwb": [
                ("INSERT INTO coding_values (dimension_id, zotero_key, value,"
                 " updated_at) VALUES (1, ?, 'v', ?)", (key, stamp)),
                ("INSERT INTO coding_notes (dimension_id, zotero_key, text,"
                 " created_at, updated_at) VALUES (1, ?, 'n', ?, ?)",
                 (key, stamp, stamp)),
                ("INSERT INTO review_rob (study_id, comparison, outcome,"
                 " timepoint, framework, reviewer, domains_json, overall,"
                 " overall_rationale, source_key, source_locator, updated_at)"
                 " VALUES (?, 'C', 'O', 'T', 'RoB2', 'r', '[]', 'low', '', ?,"
                 " '', ?)", (key, key, stamp)),
            ],
            OWNER: [
                ("INSERT INTO appraisal_records (article_key, tool_id,"
                 " responses_json, overall_json, note, updated_at) VALUES"
                 " (?, 'tool', '{}', '{}', '', ?)", (key, stamp)),
            ],
        }
        for name, statements in plans.items():
            conn = sqlite3.connect(str(self.user_db[label][name]), timeout=15)
            try:
                for sql, args in statements:
                    conn.execute(sql, args)
                conn.commit()
            finally:
                conn.close()


class CorrectionWriteTests(CorrectionWriteBase):
    """The switch-on suite (skipped entirely in a switch-off run)."""

    @classmethod
    def setUpClass(cls):
        if _SWITCH_OFF:
            raise unittest.SkipTest("switch-off run")
        super().setUpClass()
        cls._build_team("plain", KEYS_PLAIN, owner_business="coder",
                        arbitrators=ARBITRATORS)
        for key in KEYS_PLAIN:   # a conflict on every article
            # The owner's note keeps their package unlike the coder's who
            # votes the same way: two identical packages are refused as one
            # file counted twice.
            cls._vote("plain", OWNER, key, "include", notes="screened twice")
            cls._vote("plain", "cwa", key, "include")
            cls._vote("plain", "cwb", key, "exclude", reason=f"SECRET-{key}")
        cls._modes("plain", "paused")
        cls._seal_all("plain", "cwza", [
            (A1, "exclude", "WRONG-A1"),
            (A2, "include", "RIGHT-AT-FIRST-A2"),
            (D1, "include", "KEEP-D1"),
            (B1, "include", "KEEP-B1"),
            (T1, "exclude", "TIER-T1"), (T2, "exclude", "TIER-T2"),
            (T3, "exclude", "TIER-T3"),
            (X1, "exclude", "COPY-X1"), (X2, "exclude", "OTHER-X2")])
        cls._modes("plain", "all")
        for name in (OWNER, *CODERS):   # agreed at the full-text stage
            cls._vote("plain", name, A2, "include", stage="stage2")
        for name in (OWNER, *CODERS):   # the full-text stage disagrees on B1
            cls._vote("plain", name, B1,
                      "exclude" if name == "cwb" else "include", stage="stage2")
        cls._vote("plain", "cwa", D1, "include", stage="stage2")  # others wait
        cls._modes("plain", "paused")
        cls._seal("plain", B1, "cwzb", "exclude", "WRONG-B1-FULLTEXT",
                  stage="stage2")
        # Decided on the page by zb, never finished: not in effect.
        cls._build_team("pending", KEYS_PENDING, owner_business="coder",
                        arbitrators=ARBITRATORS)
        for key in KEYS_PENDING:
            cls._vote("pending", OWNER, key, "include", notes="screened twice")
            cls._vote("pending", "cwa", key, "include")
            cls._vote("pending", "cwb", key, "exclude", reason=f"SECRET-{key}")
        cls._modes("pending", "paused")
        base = f"/api/tasks/{cls.task_id['pending']}"
        opened = cls.client.get(f"{base}{SESSION}", params={"stage": "stage1"},
                                headers=cls._auth("cwzb"))
        assert opened.status_code == 200, opened.text[:400]
        decided = cls.client.post(
            f"{base}{SESSION}/item",
            json={"stage": "stage1", "zotero_key": C2, "decision": "exclude",
                  "reason": "UNFINISHED-C2"},
            headers=cls._auth("cwzb"))
        assert decided.status_code == 200, decided.text[:400]
        # The owner as an arbitrator: one adjudication of another arbitrator's,
        # one of the owner's own.
        cls._build_team("owner", (W1,), owner_business="reconciler",
                        arbitrators=ARBITRATORS)
        cls._build_team("owner2", (W2,), owner_business="reconciler",
                        arbitrators=ARBITRATORS)
        for label, key in (("owner", W1), ("owner2", W2)):
            cls._vote(label, "cwa", key, "include")
            cls._vote(label, "cwb", key, "exclude", reason=f"SECRET-{key}")
            cls._modes(label, "paused")
        cls._seal("owner", W1, "cwzb", "include", "BY-ZB")
        cls._seal("owner2", W2, OWNER, "exclude", "BY-OWNER")

    # ------------------------------------------------------------------
    def test_10_stage1_adjudication_is_corrected_and_takes_effect(self):
        label = "plain"
        before = self._snapshot(label)
        old = self._seal_record(label, "stage1", A1)
        self.assertEqual(old["payload"]["final_decision"], "exclude")
        self.assertNotIn(A1, self._queue(label, "fulltext", "cwa"))
        attestations = self._attestations(label)
        seen = self._inventory(label, "stage1", A1, "cwza").json()
        self.assertFalse(seen["corrected"])
        self.assertEqual(seen["corrections"], [])

        resp = self._correct(label, "stage1", A1, "cwza", "include",
                             "  看错了，应当纳入  ", seen["version"])
        body = resp.json()
        correction = body["correction"]
        za = self.users["cwza"]
        self.assertEqual((correction["from_decision"], correction["decision"],
                          correction["reason"]),
                         ("exclude", "include", "看错了，应当纳入"))
        self.assertEqual(correction["corrected_by_user_id"], za["user_id"])
        self.assertEqual(correction["corrected_by"], za["username"])
        self.assertEqual(correction["previous"]["seal_id"], old["seal_id"])
        self.assertEqual(correction["previous"]["decision"], "exclude")
        self.assertEqual(correction["previous"]["rationale"], "WRONG-A1")
        self.assertEqual(correction["inventory_version"], seen["version"])
        self.assertTrue(correction["correction_id"])
        self.assertEqual(correction["in_effect"]["seal_id"],
                         body["in_effect"]["seal_id"])
        self.assertFalse(body["idempotent"])

        # In effect now: the new decision, by the correcting arbitrator.
        self.assertEqual(body["in_effect"]["decision"], "include")
        self.assertEqual(body["in_effect"]["arbitrator_user_id"], za["user_id"])
        self.assertEqual(body["in_effect"]["arbitrator"], za["username"])

        # The completion record: the new one holds the slot, on the same
        # ballot and input proof as the one it replaces; the old one is gone
        # from the table.
        new = self._seal_record(label, "stage1", A1)
        self.assertEqual(new["seal_id"], correction["in_effect"]["seal_id"])
        self.assertEqual(new["payload"]["final_decision"], "include")
        arbitration = new["payload"]["arbitration"]
        self.assertEqual(arbitration["arbitrator_user_id"], za["user_id"])
        self.assertEqual(arbitration["rationale"], "看错了，应当纳入")
        self.assertEqual(arbitration["record_id"],
                         correction["in_effect"]["record_id"])
        self.assertEqual(new["payload"]["opinions"], old["payload"]["opinions"])
        self.assertEqual(arbitration["input_proof"],
                         old["payload"]["arbitration"]["input_proof"])
        self.assertNotIn(old["seal_id"], self._seal_ids(label, "stage1"))

        # The correction record (the receipt) keeps the old record in full,
        # marked as corrected and pointing at the record that took its place.
        stored = self._corrections(label)
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["operation"], _CORRECTION_OPERATION)
        self.assertEqual(stored[0]["actor_user_id"], za["user_id"])
        kept = stored[0]["result"]["correction"]
        self.assertEqual({name: correction[name] for name in kept}, kept)
        evidence = stored[0]["internal_evidence"]["voided_seals"]
        self.assertEqual(len(evidence), 1)
        self.assertEqual(evidence[0]["seal_id"], old["seal_id"])
        self.assertEqual(evidence[0]["status"], "corrected")
        self.assertEqual(evidence[0]["replaced_by"], new["seal_id"])
        self.assertEqual(evidence[0]["payload"], old["payload"])
        self.assertEqual(evidence[0]["holders"], ["collab"])
        self.assertEqual(evidence[0]["reason"], "看错了，应当纳入")

        # The archive: its newest row carries the correction and supersedes
        # the old one; the old row and its attestation are still there.
        rows = self._records(label, "stage1")
        newest = {row["zotero_key"]: (row["arbitration_status"],
                                      row["final_decision"])
                  for row in rows[-1][1]}
        self.assertEqual(newest[A1], ("adjudicated", "include"))
        old_record_id = old["payload"]["arbitration"]["record_id"]
        self.assertIn(old_record_id, [record_id for record_id, _ in rows])
        old_rows = {row["zotero_key"]: row for row in next(
            records for record_id, records in rows
            if record_id == old_record_id)}
        self.assertEqual(old_rows[A1]["final_decision"], "exclude")
        self.assertEqual(self._attestations(label), attestations + 1)

        # Nothing in the members' libraries changed.
        after = self._snapshot(label)
        self.assertEqual(self._libraries_of(after),
                         self._libraries_of(before))

        # The page reads it back the same way.
        seen = self._inventory(label, "stage1", A1, "cwza").json()
        self.assertEqual(seen["adjudication"]["decision"], "include")
        self.assertEqual(seen["adjudication"]["reason"], "看错了，应当纳入")
        self.assertEqual(seen["adjudication"]["arbitrator"], za["username"])
        self.assertEqual(seen["adjudication"]["seal_id"], new["seal_id"])
        self.assertTrue(seen["corrected"])
        self.assertEqual(len(seen["corrections"]), 1)
        self.assertEqual(seen["corrections"][0]["correction_id"],
                         correction["correction_id"])
        self.assertTrue(seen["can_correct"]["allowed"])

        # The article goes on to the full-text stage under the new decision.
        self.assertEqual(
            self._keyed(label, "screen", A1)["stage_status"]["status"],
            "final_include")
        self.assertIn(A1, self._queue(label, "fulltext", "cwa"))
        self.assertEqual(body["flow"]["screen"]["status"], "final_include")
        self.assertEqual(body["flow"]["fulltext"]["status"], "awaiting_members",
                         body["flow"])

    # ------------------------------------------------------------------
    def test_11_exclude_keeps_later_data_and_drops_it_from_the_numbers(self):
        label = "plain"
        self._seed_downstream(label, A2)

        seen = self._inventory(label, "stage1", A2, "cwza").json()
        self.assertEqual(seen["adjudication"]["decision"], "include")
        counts = {row["table"]: row["total"] for row in seen["downstream"]}
        self.assertEqual(counts["stage2_decisions"], 3)
        self.assertEqual(counts["fulltexts"], 1)
        self.assertEqual(counts["coding_values"], 1)
        self.assertEqual(counts["review_effects"], 1)
        self.assertTrue(all(row["before_correction"] == {}
                            for row in seen["downstream"]))
        numbers = self._metrics_or_none(label)

        before = self._snapshot(label)
        body = self._correct(label, "stage1", A2, "cwza", "exclude",
                             "复核后确认不符合纳入标准",
                             seen["version"]).json()
        self.assertEqual(body["correction"]["decision"], "exclude")
        self.assertEqual(body["flow"]["screen"]["status"], "final_exclude")
        # No longer an included study at screening: the full-text stage does
        # not carry it on as waiting or included.
        self.assertNotIn((body["flow"]["fulltext"] or {}).get("status"),
                         ("final_include", "awaiting_members",
                          "awaiting_arbitration"), body["flow"])
        self.assertEqual(body["flow"]["fulltext"],
                         {"status": None, "blocked": "upstream_not_included"})

        # Later-stage data: one row less nowhere, nothing changed.
        after = self._snapshot(label)
        self.assertEqual(self._libraries_of(after),
                         self._libraries_of(before))

        # The inventory says which data was recorded before the correction.
        seen = self._inventory(label, "stage1", A2, "cwza").json()
        self.assertTrue(seen["corrected"])
        self.assertEqual(seen["adjudication"]["decision"], "exclude")
        self.assertEqual({row["table"]: row["total"]
                          for row in seen["downstream"]}, counts)
        for row in seen["downstream"]:
            self.assertEqual(row["before_correction"], row["libraries"], row)
        self.assertNotIn(A2, self._queue(label, "fulltext", "cwa"))

        # The statistics stop counting it as included at screening.
        now = self._metrics_or_none(label)
        self.assertIsNotNone(numbers, "team statistics unreadable before")
        self.assertIsNotNone(now, "team statistics unreadable after")
        self.assertEqual(now["reports_sought_db"],
                         numbers["reports_sought_db"] - 1)
        self.assertEqual(now["records_excluded_screening"],
                         numbers["records_excluded_screening"] + 1)

        # An article still waiting at the full-text stage leaves that queue;
        # the vote a member already cast there stays.
        self.assertIn(D1, self._queue(label, "fulltext", "cwa"))
        waiting = self._inventory(label, "stage1", D1, "cwza").json()
        self.assertEqual(
            {row["table"]: row["total"] for row in waiting["downstream"]},
            {"stage2_decisions": 1, "fulltexts": 0, "highlights": 0,
             "coding_values": 0, "coding_notes": 0, "appraisal_records": 0,
             "review_reports": 0, "review_effects": 0, "review_rob": 0})
        before = self._libraries_of(self._snapshot(label))
        body = self._correct(label, "stage1", D1, "cwza", "exclude",
                             "重复记录，应排除", waiting["version"]).json()
        self.assertNotIn(D1, self._queue(label, "fulltext", "cwa"))
        self.assertEqual(body["flow"]["screen"]["status"], "final_exclude")
        self.assertEqual(self._libraries_of(self._snapshot(label)), before)
        seen = self._inventory(label, "stage1", D1, "cwza").json()
        rows = {row["table"]: row for row in seen["downstream"]}
        self.assertEqual(rows["stage2_decisions"]["total"], 1)
        self.assertEqual(rows["stage2_decisions"]["before_correction"],
                         rows["stage2_decisions"]["libraries"])

    # ------------------------------------------------------------------
    def test_12_fulltext_adjudication_is_corrected(self):
        label = "plain"
        old = self._seal_record(label, "stage2", B1)
        self.assertEqual(old["payload"]["final_decision"], "exclude")
        self.assertEqual(
            self._keyed(label, "fulltext", B1)["stage_status"]["status"],
            "final_exclude")
        seen = self._inventory(label, "stage2", B1, "cwzb").json()
        self.assertTrue(seen["can_correct"]["allowed"])

        body = self._correct(label, "stage2", B1, "cwzb", "include",
                             "全文其实符合标准", seen["version"]).json()
        self.assertEqual(body["correction"]["from_decision"], "exclude")
        self.assertEqual(body["correction"]["decision"], "include")
        new = self._seal_record(label, "stage2", B1)
        self.assertEqual(new["seal_id"],
                         body["correction"]["in_effect"]["seal_id"])
        self.assertEqual(new["payload"]["final_decision"], "include")
        self.assertEqual(old["seal_id"], self._corrections(label)[-1]
                         ["internal_evidence"]["voided_seals"][0]["seal_id"])
        # Into the final set of included studies; coding is open to it again.
        self.assertEqual(body["flow"]["fulltext"]["status"], "final_include")
        self.assertEqual(
            self._keyed(label, "fulltext", B1)["stage_status"]["status"],
            "final_include")
        coding = self._keyed(label, "coding", B1)
        self.assertFalse(str(coding["reason"] or "").startswith("upstream_"),
                         coding)
        # The stage1 adjudication of the same article is untouched.
        self.assertEqual(
            self._seal_record(label, "stage1", B1)["payload"]["final_decision"],
            "include")

    # ------------------------------------------------------------------
    def test_13_who_may_correct(self):
        label = "owner"
        collab_path = self.collab_path[label]
        owner_uid = self.users[OWNER]["user_id"]
        zb = self.users["cwzb"]["username"]
        owner_name = self.users[OWNER]["username"]
        seen = self._inventory(label, "stage1", W1, OWNER).json()
        refused = self._correct(label, "stage1", W1, OWNER, "exclude", "x",
                                seen["version"], expect=403).json()["detail"]
        # The owner is an arbitrator here, but zb made this one effective.
        self.assertEqual(refused["error_code"],
                         "adjudication_correction_sealed_by_reconciler")
        self.assertEqual(refused["message_key"],
                         "team.adjudication_correction_sealed_by_reconciler")
        self.assertEqual(refused["params"], {"arbitrator": zb})
        for name in ("cwa", "cwb", "cwza"):
            detail = self._correct(label, "stage1", W1, name, "exclude", "x",
                                   seen["version"], expect=403).json()["detail"]
            expected = ("team_arbitration_not_reconciler"
                        if name != "cwza"
                        else "adjudication_correction_sealed_by_reconciler")
            self.assertEqual(detail["error_code"], expected, name)
        # The owner's own adjudication: the owner may, another arbitrator may not.
        own = self._inventory("owner2", "stage1", W2, OWNER).json()
        self.assertTrue(own["can_correct"]["allowed"])
        detail = self._correct("owner2", "stage1", W2, "cwza", "include", "x",
                               own["version"], expect=403).json()["detail"]
        self.assertEqual(detail["error_code"],
                         "adjudication_correction_sealed_by_reconciler")
        self.assertEqual(detail["params"], {"arbitrator": owner_name})
        self._correct("owner2", "stage1", W2, OWNER, "include",
                      "负责人自己更正自己生效的", own["version"])
        # The one who made it effective corrects it.
        self._correct(label, "stage1", W1, "cwzb", "exclude", "本人更正",
                      seen["version"])

        # The owner is not an arbitrator in the other task.
        plain = "plain"
        outsider = self.client.post(
            _COR.format(task=self.task_id[plain]),
            json={"stage": "stage1", "zotero_key": A1, "decision": "exclude",
                  "reason": "x", "version": "sha256:x"},
            headers=self._auth(OUTSIDER))
        self.assertEqual(outsider.status_code, 403, outsider.text)
        anonymous = self.client.post(
            _COR.format(task=self.task_id[plain]),
            json={"stage": "stage1", "zotero_key": A1, "decision": "exclude",
                  "reason": "x", "version": "sha256:x"})
        self.assertEqual(anonymous.status_code, 401, anonymous.text)
        version = self._inventory(plain, "stage1", A1, "cwza").json()["version"]
        before = self._snapshot(plain)
        for name in (OWNER, *CODERS):
            detail = self._correct(plain, "stage1", A1, name, "exclude", "x",
                                   version, expect=403).json()["detail"]
            self.assertEqual(detail["error_code"],
                             "team_arbitration_not_reconciler", name)
            self.assertEqual(detail["message_key"],
                             "team.arbitration_not_reconciler")
        detail = self._correct(plain, "stage1", A1, "cwzb", "exclude", "x",
                               version, expect=403).json()["detail"]
        self.assertEqual(detail["error_code"],
                         "adjudication_correction_sealed_by_reconciler")
        self.assertEqual(detail["params"],
                         {"arbitrator": self.users["cwza"]["username"]})
        self.assertEqual(self._snapshot(plain), before)

        # Once the one who made it effective is no longer an arbitrator, any
        # current arbitrator may correct it; that one may not.
        self.collab.set_business_role(
            collab_path, actor_user_id=owner_uid,
            user_id=self.users["cwzb"]["user_id"], business_role="coder",
            task_id=self.task_id[label])
        seen = self._inventory(label, "stage1", W1, OWNER).json()
        self.assertTrue(seen["can_correct"]["allowed"])
        self.assertIsNone(seen["can_correct"]["reason"])
        self._correct(label, "stage1", W1, OWNER, "include", "那位已不是裁决员",
                      seen["version"])
        self._correct(label, "stage1", W1, "cwzb", "exclude", "x",
                      seen["version"], expect=403)

    # ------------------------------------------------------------------
    def test_14_bad_requests_are_refused_and_change_nothing(self):
        label = "plain"
        seen = self._inventory(label, "stage1", A1, "cwza").json()
        version = seen["version"]
        for reason in ("", "   ", None):
            detail = self._correct(label, "stage1", A1, "cwza", "exclude",
                                   reason, version, expect=400).json()["detail"]
            self.assertEqual(detail["error_code"],
                             "adjudication_correction_reason_required")
            self.assertEqual(detail["message_key"],
                             "team.adjudication_correction_reason_required")
        for decision in ("maybe", "", "Include me"):
            detail = self._correct(label, "stage1", A1, "cwza", decision,
                                   "有理由", version, expect=400).json()["detail"]
            self.assertEqual(detail["error_code"],
                             "adjudication_correction_decision_invalid")
        detail = self._correct(label, "stage1", A1, "cwza", "INCLUDE", "有理由",
                               version, expect=400).json()["detail"]
        self.assertEqual(detail["error_code"],
                         "adjudication_correction_same_decision")
        # The version is recomputed: data that appeared after the inventory, a
        # missing version and a wrong one are all refused the same way.
        stamp = "2026-12-02T00:00:00.000Z"
        conn = sqlite3.connect(str(self.user_db[label]["cwa"]), timeout=15)
        try:
            conn.execute(
                "INSERT INTO coding_notes (dimension_id, zotero_key, text,"
                " created_at, updated_at) VALUES (1, ?, 'later', ?, ?)",
                (A1, stamp, stamp))
            conn.commit()
        finally:
            conn.close()
        self.assertNotEqual(
            self._inventory(label, "stage1", A1, "cwza").json()["version"],
            version)
        before = self._snapshot(label)
        for stale in (version, "", "sha256:" + "0" * 64):
            detail = self._correct(label, "stage1", A1, "cwza", "exclude",
                                   "有理由", stale, expect=409).json()["detail"]
            self.assertEqual(detail["error_code"],
                             "adjudication_correction_version_stale")
            self.assertEqual(detail["message_key"],
                             "team.adjudication_correction_version_stale")
        self.assertEqual(self._snapshot(label), before)

    # ------------------------------------------------------------------
    def test_15_only_adjudications_in_effect_are_corrected(self):
        label = "pending"
        before = {name: self._snapshot(name) for name in ("plain", "pending")}
        for stage, key in (("stage1", C1), ("stage1", C2), ("stage2", C1),
                           ("stage1", "NOSUCH")):
            resp = self._correct(label, stage, key, "cwza", "exclude", "有理由",
                                 "sha256:" + "9" * 64, expect=409)
            detail = resp.json()["detail"]
            self.assertEqual(
                detail["error_code"],
                "adjudication_not_in_effect_use_readjudication", resp.text)
            # Nothing of an item that was not adjudicated (or not finished)
            # is in the answer.
            for hidden in ("SECRET-", "UNFINISHED-C2", "include", "exclude"):
                self.assertNotIn(hidden, resp.text)
            for name in (OWNER, *CODERS, *ARBITRATORS):
                self.assertNotIn(self.users[name]["username"], resp.text)
        for name, snapshot in before.items():
            self.assertEqual(self._snapshot(name), snapshot, name)

    # ------------------------------------------------------------------
    def test_16_a_correction_can_be_corrected_back(self):
        label = "plain"
        stored = self._corrections(label)
        first = stored[0]["result"]["correction"]
        seen = self._inventory(label, "stage1", A1, "cwza").json()
        self.assertEqual(seen["adjudication"]["decision"], "include")
        # The id of a correction is the id of its receipt; the inventory
        # lists the corrections with their ids.
        first_id = seen["corrections"][0]["correction_id"]
        resp = self._correct(label, "stage1", A1, "cwza", "exclude",
                             "再核对原文，确认应当排除", seen["version"])
        # Judge before show: only this article is in the answer.
        for hidden in ("SECRET-", "UNFINISHED-C2", A2, B1, D1, T1, T2, T3,
                       X1, X2):
            self.assertNotIn(hidden, resp.text)
        second = resp.json()["correction"]
        self.assertEqual(second["from_decision"], "include")
        self.assertEqual(second["decision"], "exclude")
        # Each step points at the record it replaced.
        self.assertEqual(second["previous"]["seal_id"],
                         first["in_effect"]["seal_id"])
        self.assertEqual(second["previous"]["decision"], "include")
        self.assertNotEqual(second["correction_id"], first_id)
        stored = self._corrections(label)
        self.assertEqual(len(stored), 5, [item["result"]["correction"]["item_key"]
                                          for item in stored])
        self.assertEqual(
            [item["result"]["correction"]["in_effect"]["seal_id"]
             for item in (stored[0], stored[-1])],
            [first["in_effect"]["seal_id"], second["in_effect"]["seal_id"]])
        self.assertEqual(stored[-1]["result"]["correction"]["previous"]["seal_id"],
                         first["in_effect"]["seal_id"])
        evidence = stored[-1]["internal_evidence"]["voided_seals"][0]
        self.assertEqual(evidence["seal_id"], first["in_effect"]["seal_id"])
        self.assertEqual(evidence["payload"]["final_decision"], "include")
        self.assertEqual(evidence["status"], "corrected")
        # Only the newest record is in the table; both older ones are kept.
        seal_ids = self._seal_ids(label, "stage1")
        self.assertEqual(seal_ids.count(second["in_effect"]["seal_id"]), 1)
        for gone in (stored[0]["internal_evidence"]["voided_seals"][0]["seal_id"],
                     evidence["seal_id"]):
            self.assertNotIn(gone, seal_ids)
        self.assertEqual(resp.json()["flow"]["screen"]["status"], "final_exclude")
        self.assertNotIn(A1, self._queue(label, "fulltext", "cwa"))
        # The note a member recorded while it was included is still there and
        # is marked as recorded before the correction.
        seen = self._inventory(label, "stage1", A1, "cwza").json()
        self.assertEqual(len(seen["corrections"]), 2)
        self.assertEqual(seen["adjudication"]["decision"], "exclude")
        rows = {row["table"]: row for row in seen["downstream"]}
        self.assertEqual(rows["coding_notes"]["total"], 1)
        self.assertEqual(rows["coding_notes"]["before_correction"],
                         rows["coding_notes"]["libraries"])

    # ------------------------------------------------------------------
    def test_17_a_write_that_fails_part_way_leaves_nothing(self):
        from unittest import mock

        label = "plain"
        receipts = importlib.import_module("coscreen.team_flow_receipts")
        facts = importlib.import_module("coscreen.team_terminal_facts")
        arbitration = importlib.import_module("coscreen.screening_arbitration")

        def refuse(*_args, **_kwargs):
            raise RuntimeError("disk said no")

        # A member library holds a copy of the same record: a correction that
        # fails part-way must leave that copy as it is, too.
        copy_of = self._seal_record(label, "stage1", B1)
        self._put_into_library(label, "cwb", copy_of["payload"])
        self.assertEqual(
            self._library_seal(label, "cwb", "stage1", B1)["seal_id"],
            copy_of["seal_id"])

        for stage in ("stage2", "stage1"):
            who = "cwzb" if stage == "stage2" else "cwza"   # who sealed it
            seen = self._inventory(label, stage, B1, who).json()
            target = ("include" if seen["adjudication"]["decision"] == "exclude"
                      else "exclude")
            before = self._snapshot(label)
            count = len(self._corrections(label))
            for module, name in (
                    (arbitration, "append_decision_arbitration_attested"),
                    (facts, "correct_seal_on"),
                    (receipts, "append_receipt_on")):
                with mock.patch.object(module, name, side_effect=refuse):
                    resp = self._correct(label, stage, B1, who, target,
                                         "写不进去的那一次", seen["version"],
                                         expect=503)
                self.assertNotIn("correction_id", resp.text)
                self.assertEqual(self._snapshot(label), before, (stage, name))
            self.assertEqual(self._seal_record(label, stage, B1)["seal_id"],
                             seen["adjudication"]["seal_id"])
            self.assertEqual(len(self._corrections(label)), count)
            # With nothing in the way the same request goes through.
            body = self._correct(label, stage, B1, who, target,
                                 "写进去了的那一次", seen["version"]).json()
            self.assertEqual(body["correction"]["previous"]["seal_id"],
                             seen["adjudication"]["seal_id"])
            # The copy in the member library gives way only in this one.
            if stage == "stage1":
                self.assertEqual(
                    self._library_seal(label, "cwb", "stage1", B1)["seal_id"],
                    body["correction"]["in_effect"]["seal_id"])

        # The same request (same request id, same content) sent again is
        # answered with the same record and writes nothing more.  The request
        # id has to be a UUID, as for every write of the family.
        seen = self._inventory(label, "stage1", A2, "cwza").json()
        replay = "6f1c2d3e-4a5b-4c6d-8e7f-90a1b2c3d4e5"
        first = self._correct(label, "stage1", A2, "cwza", "include", "重放检验",
                              seen["version"], request_id=replay).json()
        self.assertFalse(first["idempotent"])
        before = self._snapshot(label)
        again = self._correct(label, "stage1", A2, "cwza", "include", "重放检验",
                              seen["version"], request_id=replay).json()
        self.assertTrue(again["idempotent"])
        self.assertEqual(again["correction"]["correction_id"],
                         first["correction"]["correction_id"])
        self.assertEqual(self._snapshot(label), before)

    # ------------------------------------------------------------------
    def test_18_every_settled_rule_tier(self):
        label = "plain"
        base = f"/api/tasks/{self.task_id[label]}"
        for rule, key in zip(("any_screener", "two_in_agreement",
                              "adjudicated_only"), (T1, T2, T3)):
            resp = self.client.put(
                f"{base}/collaboration/settled-rule",
                json={"settled_rule": rule}, headers=self._auth(OWNER))
            self.assertEqual(resp.status_code, 200, resp.text[:400])
            self.assertEqual(resp.json()["settled_rule"], rule)
            # An adjudication made effective under the default rule is
            # corrected under this rule.
            old = self._seal_record(label, "stage1", key)
            self.assertEqual(old["payload"]["final_decision"], "exclude")
            seen = self._inventory(label, "stage1", key, "cwza").json()
            body = self._correct(label, "stage1", key, "cwza", "include",
                                 "这一档下也要能更正", seen["version"]).json()
            new = self._seal_record(label, "stage1", key)
            # The new record counts under every tier; the old one is out.
            for tier in ("any_screener", "two_in_agreement", "adjudicated_only"):
                self.assertTrue(self.tsl.seal_settles(new, tier), tier)
            self.assertNotIn(old["seal_id"], self._seal_ids(label, "stage1"))
            self.assertEqual(
                self._keyed(label, "screen", key)["stage_status"]["status"],
                "final_include")
            self.assertEqual(body["flow"]["screen"]["status"], "final_include")
            self.assertEqual(
                self._inventory(label, "stage1", key, "cwza").json()
                ["adjudication"]["decision"], "include")
        resp = self.client.put(
            f"{base}/collaboration/settled-rule",
            json={"settled_rule": "two_in_agreement"}, headers=self._auth(OWNER))
        self.assertEqual(resp.status_code, 200, resp.text)

    # ------------------------------------------------------------------
    def test_19_the_switch_off_answers_unavailable(self):
        from unittest import mock

        from coscreen import runtime_switches as switches

        label = "plain"
        seen = self._inventory(label, "stage1", T3, "cwza").json()
        before = self._snapshot(label)
        with mock.patch.object(switches, "ADJUDICATION_CORRECTION", False):
            resp = self._correct(label, "stage1", T3, "cwza", "exclude", "有关",
                                 seen["version"], expect=503)
        detail = resp.json()["detail"]
        self.assertEqual(detail["error_code"],
                         "adjudication_correction_unavailable", resp.text)
        self.assertEqual(detail["message_key"],
                         "team.adjudication_correction_unavailable")
        self.assertEqual(self._snapshot(label), before)

    # ------------------------------------------------------------------
    def test_1y_the_same_record_in_a_member_library_is_replaced_too(self):
        label = "plain"
        old = self._seal_record(label, "stage1", X1)
        self.assertIsNone(self._library_seal(label, "cwa", "stage1", X1))
        self._put_into_library(label, "cwa", old["payload"])
        seen = self._inventory(label, "stage1", X1, "cwza").json()
        self.assertEqual(seen["adjudication"]["seal_id"], old["seal_id"])

        body = self._correct(label, "stage1", X1, "cwza", "include",
                             "成员库里的副本也要换", seen["version"]).json()
        new = body["correction"]["in_effect"]["seal_id"]
        self.assertEqual(self._seal_record(label, "stage1", X1)["seal_id"], new)
        # The member library holds the very record the cabinet holds.
        copy = self._library_seal(label, "cwa", "stage1", X1)
        self.assertEqual(copy["seal_id"], new)
        self.assertEqual(copy["payload"],
                         self._seal_record(label, "stage1", X1)["payload"])
        evidence = self._corrections(label)[-1]["internal_evidence"]["voided_seals"]
        self.assertEqual([item["holders"] for item in evidence],
                         [["collab"], [self.user_db[label]["cwa"].name]])
        for item in evidence:
            self.assertEqual(item["seal_id"], old["seal_id"])
            self.assertEqual(item["replaced_by"], new)
            self.assertEqual(item["status"], "corrected")

    # ------------------------------------------------------------------
    def test_1z_another_record_in_the_way_refuses_the_whole_correction(self):
        label = "plain"
        old = self._seal_record(label, "stage1", X2)
        foreign = storage_tests.make_payload(
            kind="adjudicated", final_decision="include",
            task_id=self.task_id[label],
            task_instance_id=self.instance_id[label], item_key=X2,
            sealed_at="2026-12-03T00:00:00.000Z")
        self._put_into_library(label, "cwa", foreign)
        seen = self._inventory(label, "stage1", X2, "cwza").json()
        self.assertEqual(seen["adjudication"]["seal_id"], old["seal_id"])
        before = self._snapshot(label)
        detail = self._correct(label, "stage1", X2, "cwza", "include", "被挡着",
                               seen["version"], expect=409).json()["detail"]
        self.assertEqual(detail["error_code"], "adjudication_correction_blocked")
        self.assertEqual(detail["message_key"],
                         "team.adjudication_correction_blocked")
        self.assertEqual(detail["params"],
                         {"libraries": [self.user_db[label]["cwa"].name]})
        # Nothing was corrected anywhere: the cabinet and the member library
        # both hold what they held.
        self.assertEqual(self._snapshot(label), before)
        self.assertEqual(self._seal_record(label, "stage1", X2)["seal_id"],
                         old["seal_id"])
        self.assertEqual(self._library_seal(label, "cwa", "stage1", X2)["payload"]
                         ["final_decision"], "include")


class CorrectSealStorageTests(unittest.TestCase):
    """``correct_seal_on`` alone, on a real file (no server, no routes)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "facts.db"
        sqlite3.connect(str(self.path)).close()
        self.facts = importlib.import_module("coscreen.team_terminal_facts")
        self.facts.prepare_team_terminal_facts(self.path)
        self.conn = sqlite3.connect(str(self.path), isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("BEGIN IMMEDIATE")
        self.addCleanup(self.conn.close)

    def _stored(self):
        return self.facts.read_seal_on(
            self.conn, task_instance_id="instance-1", stage="stage1",
            item_key="K1")

    def test_20_the_adjudicated_record_gives_way_and_comes_back_in_full(self):
        storage = storage_tests
        old = self.facts.append_seal_on(
            self.conn, storage.make_payload(kind="adjudicated",
                                            final_decision="exclude"),
            origin="collab")
        returned = self.facts.correct_seal_on(
            self.conn, old["seal_id"],
            storage.make_payload(kind="adjudicated", final_decision="include",
                                 sealed_at=storage.STAMP2),
            origin="collab")
        # The caller gets the whole old record to keep as evidence.
        self.assertEqual(returned, old)
        stored = self._stored()
        self.assertEqual(stored["payload"]["final_decision"], "include")
        self.assertNotEqual(stored["seal_id"], old["seal_id"])
        self.assertEqual(
            self.facts.list_seals_on(self.conn,
                                     task_instance_id="instance-1"),
            [stored])
        # Correcting it back works the same way, and the table still holds
        # one record for the article.
        again = self.facts.correct_seal_on(
            self.conn, stored["seal_id"],
            storage.make_payload(kind="adjudicated", final_decision="exclude",
                                 sealed_at="2026-11-16T10:00:02.000Z"),
            origin="collab")
        self.assertEqual(again, stored)
        self.assertEqual(self._stored()["payload"]["final_decision"], "exclude")
        self.assertEqual(len(self.facts.list_seals_on(
            self.conn, task_instance_id="instance-1")), 1)
        # The append-only protection is as it was: plain UPDATE and DELETE
        # are still refused.
        current = self._stored()
        for statement in (
                "UPDATE team_terminal_seals SET final_decision='include'"
                " WHERE seal_id=?",
                "DELETE FROM team_terminal_seals WHERE seal_id=?"):
            with self.assertRaises(sqlite3.IntegrityError):
                self.conn.execute(statement, (current["seal_id"],))
        self.assertEqual(self._stored(), current)

    def test_21_it_refuses_what_is_not_a_correction_and_changes_nothing(self):
        storage = storage_tests
        # The stored non-adjudicated record says "exclude", so that correcting it to
        # "include" can only be refused because of its kind. Every guard below is named by
        # its own sentence: taking one guard away shows, instead of being covered by the next.
        agreement = self.facts.append_seal_on(
            self.conn, storage.make_payload(final_decision="exclude"), origin="actor")
        adjudicated = self.facts.append_seal_on(
            self.conn,
            storage.make_payload(kind="adjudicated", item_key="K2",
                                 final_decision="exclude"),
            origin="collab")
        cases = [
            ("an agreement record", agreement["seal_id"],
             storage.make_payload(kind="adjudicated", final_decision="include"),
             "only an adjudicated record can be corrected"),
            ("the same decision", adjudicated["seal_id"],
             storage.make_payload(kind="adjudicated", item_key="K2",
                                  final_decision="exclude",
                                  sealed_at=storage.STAMP2),
             "a correction must change the decision"),
            ("an agreement as the new record", adjudicated["seal_id"],
             storage.make_payload(item_key="K2", final_decision="include",
                                  sealed_at=storage.STAMP2),
             "origin 'collab' only accepts"),
            # A record kind the collab origin does accept: only the kind guard refuses it.
            ("a roster-change record as the new record", adjudicated["seal_id"],
             storage.make_payload(kind="unanimous", trigger="roster_change",
                                  item_key="K2", sealed_at=storage.STAMP2),
             "a correction must be an adjudicated record"),
            ("another article", adjudicated["seal_id"],
             storage.make_payload(kind="adjudicated", item_key="K3",
                                  final_decision="include"),
             "the new record must be for the same reference and stage"),
            ("no such record", "f" * 64,
             storage.make_payload(kind="adjudicated", item_key="K2",
                                  final_decision="include"),
             "no terminal seal is stored under seal_id"),
        ]
        for label, seal_id, payload, sentence in cases:
            with self.assertRaises(self.facts.TerminalFactsPayloadInvalid,
                                   msg=label) as raised:
                self.facts.correct_seal_on(self.conn, seal_id, payload,
                                           origin="collab")
            self.assertIn(sentence, str(raised.exception), label)
        self.assertEqual(self._stored(), agreement)
        self.assertEqual(self.facts.read_seal_on(
            self.conn, task_instance_id="instance-1", stage="stage1",
            item_key="K2"), adjudicated)
        self.assertEqual(len(self.facts.list_seals_on(
            self.conn, task_instance_id="instance-1")), 2)


class CorrectionSwitchOffTests(CorrectionWriteBase):
    """Runs only where the switch is really off (the service started so)."""

    @classmethod
    def setUpClass(cls):
        if not _SWITCH_OFF:
            raise unittest.SkipTest("the switch is on in this run")
        super().setUpClass()
        cls._build_team("off", ("CWO1",), owner_business="reconciler",
                        arbitrators=())
        cls._vote("off", "cwa", "CWO1", "include")
        cls._vote("off", "cwb", "CWO1", "exclude")
        cls._modes("off", "paused")
        cls._seal("off", "CWO1", OWNER, "exclude", "WRONG")

    def test_switch_off_the_correction_is_unavailable_and_writes_nothing(self):
        before = self._snapshot("off")
        resp = self._correct("off", "stage1", "CWO1", OWNER, "include", "有关",
                             "sha256:" + "1" * 64, expect=503)
        detail = resp.json()["detail"]
        self.assertEqual(detail["error_code"],
                         "adjudication_correction_unavailable", resp.text)
        self.assertEqual(detail["message_key"],
                         "team.adjudication_correction_unavailable")
        self.assertEqual(self._snapshot("off"), before)
        self.assertEqual(
            self._seal_record("off", "stage1", "CWO1")["payload"]["final_decision"],
            "exclude")
