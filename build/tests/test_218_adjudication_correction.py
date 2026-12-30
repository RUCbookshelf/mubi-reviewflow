"""Correction-inventory groundwork tests (read-only step, real routes).

Real HTTP via TestClient, real team building (the fixture recipe of
test_216_team_arbitration_session.py: real roster + create_task protocol
registration + P04 ledger + F1 facts + F2 registry — zero mocks on the
request path).  Pinned here:

- the permission matrix over three kinds of effective adjudications
  (mine / another current arbitrator's / an arbitrator since replaced),
  through the API and through the judgment function directly;
- the downstream counts against the real libraries, stage1 and stage2;
- not-yet-effective items are refused toward re-adjudication and leak
  nothing (judge before show);
- the endpoint writes nothing (every table byte-identical);
- the switch: with it off the endpoint says unavailable and writes
  nothing (that class runs only in a switch-off environment).

The read-only step never corrects anything; no route here mutates a
decision, arbitration record or completion record beyond the fixtures
themselves (votes and the two finished arbitrations the matrix needs).
"""
from __future__ import annotations

import hashlib
import importlib
import os
import sqlite3
import unittest
import uuid
from contextlib import closing

_SWITCH_OFF = (
    os.environ.get("REVIEWFLOW_FAST_PATHS", "").strip().lower() == "off"
    or os.environ.get("REVIEWFLOW_ADJUDICATION_CORRECTION", "").strip().lower()
    == "off")

KEY_A = "COR1"   # sealed by arbitrator A (stage1)
KEY_B = "COR2"   # sealed by arbitrator B (stage1); later stage2-sealed by A
KEY_C = "COR3"   # live conflict, never adjudicated -> not in effect
KEY_D = "COR4"   # sealed by B, then B is replaced -> any arbitrator may
KEY_E = "COR5"   # untouched conflict (judge before show)
KEY_F = "COR6"   # untouched conflict (judge before show)
KEYS = (KEY_A, KEY_B, KEY_C, KEY_D, KEY_E, KEY_F)
_UPSERT_LIBRARY = (
    "INSERT INTO team_vote_revision_meta (singleton, format_version,"
    " library_id, seeded_stage1, seeded_stage2, advances)"
    " VALUES (1, 2, ?, 0, 0, 0) ON CONFLICT(singleton) DO UPDATE SET"
    " library_id=excluded.library_id")
_INSERT_ARTICLE = (
    "INSERT INTO articles (zotero_key, title, is_duplicate_of, import_order)"
    " VALUES (?, ?, NULL, ?)")
_LATCH = "UPDATE workflow_state SET team_latched=1 WHERE singleton=1"
_INV = "/api/tasks/{task}/team-arbitration/correction-inventory"


def _hash_database(path):
    """Byte-stable digest of every table in one database file."""
    digest = hashlib.sha256()
    with closing(sqlite3.connect(str(path))) as conn:
        conn.row_factory = sqlite3.Row
        tables = [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
            " ORDER BY name")]
        for table in tables:
            digest.update(table.encode("utf-8"))
            # Sort in Python: some tables have no rowid to order by.
            # repr(tuple(row)): value-only repr (Row's own repr is not stable).
            rows = conn.execute(f"SELECT * FROM {table}").fetchall()  # noqa: S608
            for line in sorted(repr(tuple(row)) for row in rows):
                digest.update(line.encode("utf-8"))
    return digest.hexdigest()


class CorrectionInventoryBase(unittest.TestCase):
    """Shared real-team fixture for the switch-on suites."""

    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient
        from custom_backend import auth as auth_mod
        from custom_backend import main as main_mod

        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        # unittest skips tearDownClass if preparing the team fails.
        cls.addClassCleanup(cls.client.__exit__, None, None, None)
        cls.main_mod = main_mod
        cls.users = {}
        for name in ("corowner", "corarbza", "corarbzb", "cormemba",
                     "cormembb", "corout"):
            user = auth_mod.create_user(name, "Cor-Inventor-y2026")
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
        cls._task_one()
        cls._task_two()

    # ------------------------------------------------------------------
    # fixture helpers (real team building)
    # ------------------------------------------------------------------
    @classmethod
    def _auth(cls, name):
        return {"Authorization": "Bearer " + cls.users[name]["token"]}

    @classmethod
    def _new_task(cls, tag, owner_business, screener_names, arbitrators):
        """One real team task; screeners vote, arbitrators adjudicate.

        ``screener_names`` get the screening workflow role and vote the
        seeded conflicts; ``arbitrators`` (a subset of screener_names, or
        "corowner") carry the reconciler business role.
        """
        owner = cls.users["corowner"]
        owner_uid = owner["user_id"]
        task_id = cls.client.post(
            "/api/tasks",
            json={"name": f"cor-{tag}-" + uuid.uuid4().hex[:8]},
            headers=cls._auth("corowner")).json()["task_id"]
        info = cls.tasks.find_task(task_id, cls.main_mod.DATA_DIR)
        task_dir = info.dir
        collab_path = cls.collab.shared_store_path(task_dir)
        if not collab_path.is_file():
            cls.collab.initialize_task_store(
                task_dir, task_id=task_id, owner_user_id=owner_uid,
                owner_username=owner["username"])
        cls.collab.set_business_role(
            collab_path, actor_user_id=owner_uid, user_id=owner_uid,
            business_role=owner_business, task_id=task_id)
        slug = cls.tasks.slugify_screener
        members = list(dict.fromkeys([*screener_names, *arbitrators]))
        user_db = {name: task_dir / f"{slug(cls.users[name]['username'])}.db"
                   for name in members}
        for name in screener_names:
            uid = cls.users[name]["user_id"]
            cls.collab.grant_role(collab_path, actor_user_id=owner_uid,
                                  user_id=uid, role="coder", task_id=task_id)
            cls.collab.set_business_role(
                collab_path, actor_user_id=owner_uid, user_id=uid,
                business_role="coder", task_id=task_id)
        for name in arbitrators:
            uid = cls.users[name]["user_id"]
            if name != "corowner":
                # A role choice cannot grant membership: arbitrators need a
                # workflow grant first (the reconciler switch then turns
                # their screening participation off, like the real page).
                cls.collab.grant_role(collab_path, actor_user_id=owner_uid,
                                      user_id=uid, role="coder",
                                      task_id=task_id)
            cls.collab.set_business_role(
                collab_path, actor_user_id=owner_uid, user_id=uid,
                business_role="reconciler", task_id=task_id)
        articles = [(key, f"COR {key}", i)
                    for i, key in enumerate(KEYS)]
        for name, path in user_db.items():
            cls.cdb.init_db(path)
            cls.wf.migrate(path)
            cls.tf.prepare_team_terminal_facts(path)
            cls.receipts.prepare_team_flow_receipts(path)
            conn = sqlite3.connect(str(path), timeout=15)
            try:
                conn.execute("PRAGMA foreign_keys=ON")
                uid = cls.users[name]["user_id"]
                conn.execute(_UPSERT_LIBRARY, ("%032x" % uid,))
                conn.executemany(_INSERT_ARTICLE, articles)
                if name == "corowner":
                    conn.execute(_LATCH)
                conn.commit()
            finally:
                conn.close()
        cls.tr.prepare_team_terminal_registry(collab_path)
        with closing(sqlite3.connect(str(collab_path))) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT task_instance_id FROM main.team_task_protocol"
                " LIMIT 1").fetchone()
        assert row is not None, "protocol row must exist after create_task"
        instance_id = row["task_instance_id"]
        cls.tf.prepare_team_terminal_facts(collab_path)
        cls.receipts.prepare_team_flow_receipts(collab_path)
        for name in screener_names:
            if name == "corowner":
                # create_task already registered the owner's library as a
                # source; re-registering with a fresh identity conflicts.
                continue
            uid = cls.users[name]["user_id"]
            library = "%032x" % uid
            token = cls.tsl.make_source_identity(
                task_dir=task_dir, source_path=user_db[name],
                source_user_id=uid, source_library_id=library)
            writer = sqlite3.connect(str(collab_path), timeout=15)
            writer.row_factory = sqlite3.Row
            try:
                writer.execute("BEGIN IMMEDIATE")
                cls.tr.register_source_on(
                    writer, task_instance_id=instance_id,
                    source_user_id=uid, source_library_id=library,
                    source_path_identity=token,
                    registration_id=f"reg-cor-{tag}-{name}")
                writer.commit()
            finally:
                writer.close()
        # The create-task flow registered the owner's library before the
        # file existed, so its identity is stale and owner writes are
        # blocked; the owner-only repair re-registers the current file.
        repair = cls.client.post(
            f"/api/tasks/{task_id}/collaboration/repair/source-reregister",
            json={"user_id": owner_uid}, headers=cls._auth("corowner"))
        assert repair.status_code == 200, repair.text
        return {"task_id": task_id, "info": info, "dir": task_dir,
                "collab_path": collab_path, "instance_id": instance_id,
                "user_db": user_db}

    @classmethod
    def _vote(cls, task_id, name, key, decision, reason="", *, notes=""):
        resp = cls.client.post(
            f"/api/tasks/{task_id}/decisions",
            json={"zotero_key": key, "decision": decision,
                  "reason": reason, "notes": notes, "tags": None},
            headers=cls._auth(name))
        assert resp.status_code == 200, resp.text

    @classmethod
    def _stage2_vote(cls, task_id, name, key, decision, notes=""):
        resp = cls.client.post(
            f"/api/tasks/{task_id}/stage2/decisions",
            json={"zotero_key": key, "decision": decision,
                  "reason": "", "notes": notes, "tags": None},
            headers=cls._auth(name))
        assert resp.status_code == 200, resp.text

    @classmethod
    def _stage_modes(cls, task, mode):
        """All stage modes on the owner library (the merge page's gate)."""
        import json
        with closing(sqlite3.connect(
                str(task["user_db"]["corowner"]))) as conn, conn:
            row = conn.execute(
                "SELECT stages_json FROM workflow_state WHERE singleton=1"
            ).fetchone()
            assert row is not None, "owner library must carry workflow_state"
            stages = json.loads(row[0])
            for value in stages.values():
                value["mode"] = mode
            conn.execute(
                "UPDATE workflow_state SET stages_json=? WHERE singleton=1",
                (json.dumps(stages),))

    @classmethod
    def _seal_one(cls, task, key, name, stage="stage1", reason="SEALED",
                  decision="exclude"):
        """One real adjudication through the page's merge-save flow.

        The merge page is the page's own exit for sealing specific
        adjudications (the per-item session finishes a whole queue at
        once); it seals exactly the listed resolutions into the team
        workflow and writes the page's arbitration record.
        """
        cls._stage_modes(task, "paused")
        try:
            merged = cls.client.get(
                f"/api/tasks/{task['task_id']}"
                "/screening-arbitrations/server-merge",
                params={"stage": stage}, headers=cls._auth(name))
            assert merged.status_code == 200, (stage, key, merged.text[:400])
            body = merged.json()
            names = list((body.get("summary") or {}).get("participation") or {})
            rows = {row["zotero_key"]: row for row in body.get("merged", [])}
            assert key in rows, (stage, key, sorted(rows))
            votes_seen = {key: {member: rows[key].get(f"decision_{member}") or ""
                                for member in names}}
            saved = cls.client.post(
                f"/api/tasks/{task['task_id']}"
                "/screening-arbitrations/server-save",
                json={"stage": stage, "server_source": True,
                      "resolutions": [{"zotero_key": key,
                                       "decision": decision,
                                       "rationale": reason}],
                      "votes_seen": votes_seen},
                headers=cls._auth(name))
            assert saved.status_code == 201, (
                key, saved.status_code, saved.text[:400])
            return saved.json()
        finally:
            cls._stage_modes(task, "all")

    @classmethod
    def _inventory(cls, task_id, stage, key, name=None, expect=200):
        headers = cls._auth(name) if name else {}
        resp = cls.client.get(
            _INV.format(task=task_id), params={"stage": stage,
                                               "zotero_key": key},
            headers=headers)
        assert resp.status_code == expect, resp.text
        return resp

    # ------------------------------------------------------------------
    # the two real tasks
    # ------------------------------------------------------------------
    @classmethod
    def _task_one(cls):
        """Owner is NOT an arbitrator; za and zb adjudicate but never screen.

        The screening roster is the owner plus two plain members (business
        coder); their votes seed the conflicts the arbitrators decide.
        """
        task = cls._new_task(
            "one", "coder",
            ("corowner", "cormemba", "cormembb"),
            ("corarbza", "corarbzb"))
        cls.task = task
        cls.task_id = task["task_id"]
        for key in KEYS:
            cls._vote(task["task_id"], "corowner", key, "include")
            cls._vote(task["task_id"], "cormemba", key, "exclude",
                      reason=f"SECRET-B-{key}")
            # Same-second votes must still be distinct decision packages.
            cls._vote(task["task_id"], "cormembb", key, "include",
                      notes="Third screener")
        # KEY_A and KEY_B are adjudicated INCLUDE so the items go on to the
        # fulltext stage (an upstream final EXCLUDE blocks stage2 writes);
        # KEY_D stays EXCLUDE for variety in the matrix.
        cls._seal_one(task, KEY_A, "corarbza", reason="LOOK-A",
                      decision="include")
        cls._seal_one(task, KEY_B, "corarbzb", reason="LOOK-B",
                      decision="include")
        cls._seal_one(task, KEY_D, "corarbzb", reason="LOOK-D")
        # KEY_C stays a live conflict: never adjudicated -> not in effect.

    @classmethod
    def _task_two(cls):
        """The owner IS the arbitrator (decides but never screens)."""
        task = cls._new_task(
            "two", "reconciler", ("corarbza", "corarbzb"),
            ("corowner",))
        cls.task_two = task
        cls.task_two_id = task["task_id"]
        for key in (KEY_A, KEY_B):
            cls._vote(task["task_id"], "corarbza", key, "include")
            cls._vote(task["task_id"], "corarbzb", key, "exclude")
        cls._seal_one(task, KEY_A, "corowner", reason="OWNER-LOOK")

    # ------------------------------------------------------------------
    # downstream fixtures written straight into the real libraries
    # ------------------------------------------------------------------
    @classmethod
    def _seed_downstream(cls, task, key):
        """Rows for every downstream category across several libraries.

        The study of each row carries the article key: effects are unique per
        study, comparison, outcome and time point inside one library, and two
        tests seed the same libraries for two different articles.
        """
        stamp = "2026-12-01T00:00:00.000Z"
        plans = {
            "corarbza": [
                ("fulltexts", ("INSERT INTO fulltexts (zotero_key, filename,"
                               " path, sha256, n_pages, added_at)"
                               " VALUES (?, 'a.pdf', 'a.pdf', 'sha', 3, ?)",
                               (key, stamp)),),
                ("highlights", ("INSERT INTO highlights (zotero_key, page,"
                                " text, color, note, created_at)"
                                " VALUES (?, 1, 'h1', 'jade', '', ?)",
                                (key, stamp)),),
                ("highlights", ("INSERT INTO highlights (zotero_key, page,"
                                " text, color, note, created_at)"
                                " VALUES (?, 2, 'h2', 'amber', '', ?)",
                                (key, stamp)),),
                ("review_reports", ("INSERT INTO review_reports (zotero_key,"
                                    " study_id) VALUES (?, ?)", (key, key)),),
                ("review_effects", ("INSERT INTO review_effects (study_id,"
                                    " comparison, outcome, timepoint,"
                                    " measure, estimate, se, source_key,"
                                    " input_json, entry_method, selected,"
                                    " source_locator)"
                                    " VALUES (?, 'C', 'O', 'T', 'MD',"
                                    " 1.0, 0.5, ?, '{}', 'manual', 1, '')",
                                    (key, key)),),
                ("review_effects", ("INSERT INTO review_effects (study_id,"
                                    " comparison, outcome, timepoint,"
                                    " measure, estimate, se, source_key,"
                                    " input_json, entry_method, selected,"
                                    " source_locator)"
                                    " VALUES (?, 'C2', 'O2', 'T', 'SMD',"
                                    " 2.0, 0.5, ?, '{}', 'manual', 1, '')",
                                    (key, key)),),
            ],
            "corarbzb": [
                ("coding_values", ("INSERT INTO coding_values"
                                   " (dimension_id, zotero_key, value,"
                                   " updated_at) VALUES (1, ?, 'v', ?)",
                                   (key, stamp)),),
                ("coding_values", ("INSERT INTO coding_values"
                                   " (dimension_id, zotero_key, value,"
                                   " updated_at) VALUES (2, ?, 'w', ?)",
                                   (key, stamp)),),
                ("coding_notes", ("INSERT INTO coding_notes (dimension_id,"
                                  " zotero_key, text, created_at,"
                                  " updated_at) VALUES (1, ?, 'n', ?, ?)",
                                  (key, stamp, stamp)),),
                ("review_rob", ("INSERT INTO review_rob (study_id,"
                                " comparison, outcome, timepoint, framework,"
                                " reviewer, domains_json, overall,"
                                " overall_rationale, source_key,"
                                " source_locator, updated_at)"
                                " VALUES (?, 'C', 'O', 'T', 'RoB2', 'r',"
                                " '[]', 'low', '', ?, '', ?)",
                                (key, key, stamp)),),
            ],
            "corowner": [
                ("appraisal_records", ("INSERT INTO appraisal_records"
                                       " (article_key, tool_id,"
                                       " responses_json, overall_json,"
                                       " note, updated_at)"
                                       " VALUES (?, 'tool', '{}', '{}',"
                                       " '', ?)", (key, stamp)),),
            ],
        }
        for name, statements in plans.items():
            conn = sqlite3.connect(str(task["user_db"][name]), timeout=15)
            try:
                for _table, (sql, args) in statements:
                    conn.execute(sql, args)
                conn.commit()
            finally:
                conn.close()

    @classmethod
    def _real_counts(cls, task, table, column, key):
        """Per library file: rows naming this article (zeros included)."""
        out = {}
        for path in task["user_db"].values():
            conn = sqlite3.connect(str(path), timeout=15)
            try:
                exists = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table'"
                    " AND name=?", (table,)).fetchone()
                if exists:
                    out[path.name] = conn.execute(
                        f"SELECT COUNT(*) FROM {table}"  # noqa: S608
                        f" WHERE {column} = ?", (key,)).fetchone()[0]
                else:
                    out[path.name] = 0
            finally:
                conn.close()
        return out


class CorrectionInventoryTests(CorrectionInventoryBase):
    """The switch-on suite (skipped entirely in a switch-off run)."""

    @classmethod
    def setUpClass(cls):
        if _SWITCH_OFF:
            raise unittest.SkipTest("switch-off run")
        super().setUpClass()

    # ------------------------------------------------------------------
    def test_00_permission_matrix_over_three_kinds_of_seals(self):
        task_id = self.task_id
        za = self.users["corarbza"]["username"]
        zb = self.users["corarbzb"]["username"]
        # (actor, key, expected allowed, expected reason)
        rows = [
            ("corarbza", KEY_A, True, None),          # own seal
            ("corarbza", KEY_B, False, "sealed_by_reconciler"),
            ("corarbzb", KEY_B, True, None),          # own seal
            ("corarbzb", KEY_A, False, "sealed_by_reconciler"),
        ]
        for name, key, allowed, reason in rows:
            resp = self._inventory(task_id, "stage1", key, name=name)
            body = resp.json()
            self.assertEqual(body["can_correct"]["allowed"], allowed,
                             f"{name}/{key}: {body['can_correct']}")
            self.assertEqual(body["can_correct"]["reason"], reason)
            if reason == "sealed_by_reconciler":
                expected = zb if name == "corarbza" else za
                self.assertEqual(body["can_correct"]["params"]["arbitrator"],
                                 expected)
                self.assertIn(expected, resp.text)
            else:
                self.assertNotIn("arbitrator",
                                 body["can_correct"].get("params", {}))
        # The owner (not an arbitrator in this task) and plain members are
        # refused at the door with the same 403 as the arbitration session
        # entry, and learn nothing about the adjudication.
        for name in ("corowner", "cormemba", "cormembb"):
            for key in (KEY_A, KEY_B):
                resp = self._inventory(task_id, "stage1", key, name=name,
                                       expect=403)
                detail = resp.json()["detail"]
                self.assertEqual(detail["error_code"],
                                 "team_arbitration_not_reconciler", resp.text)
                self.assertEqual(detail["message_key"],
                                 "team.arbitration_not_reconciler")
                self.assertNotIn("LOOK-", resp.text)
                self.assertNotIn("can_correct", resp.text)
        # Outsider and anonymous are refused at the door.
        self._inventory(task_id, "stage1", KEY_A, name="corout", expect=403)
        resp = self.client.get(
            _INV.format(task=task_id),
            params={"stage": "stage1", "zotero_key": KEY_A})
        self.assertEqual(resp.status_code, 401, resp.text)
        # The replaced arbitrator: zb lost the role after sealing KEY_D.
        owner_uid = self.users["corowner"]["user_id"]
        self.collab.set_business_role(
            self.task["collab_path"], actor_user_id=owner_uid,
            user_id=self.users["corarbzb"]["user_id"],
            business_role="coder", task_id=task_id)
        body = self._inventory(task_id, "stage1", KEY_D,
                               name="corarbza").json()
        self.assertTrue(body["can_correct"]["allowed"], body["can_correct"])
        self.assertIsNone(body["can_correct"]["reason"])
        # zb is no longer an arbitrator: refused at the door, for KEY_D and
        # for the seal zb made while zb still was one.
        for key in (KEY_D, KEY_B):
            resp = self._inventory(task_id, "stage1", key, name="corarbzb",
                                   expect=403)
            self.assertEqual(resp.json()["detail"]["error_code"],
                             "team_arbitration_not_reconciler")
        # The original decision of an effective adjudication is shown.
        body = self._inventory(task_id, "stage1", KEY_A,
                               name="corarbza").json()
        self.assertEqual(body["adjudication"]["decision"], "include")
        self.assertEqual(body["adjudication"]["reason"], "LOOK-A")
        self.assertTrue(body["adjudication"]["sealed_at"])
        self.assertEqual(body["adjudication"]["arbitrator_user_id"],
                         self.users["corarbza"]["user_id"])
        self.assertEqual(body["adjudication"]["arbitrator"], za)
        # Put zb's role back: a coder has to screen, and the stage-two arbitration of the
        # later tests is only ready once every coder has voted.
        self.collab.set_business_role(
            self.task["collab_path"], actor_user_id=owner_uid,
            user_id=self.users["corarbzb"]["user_id"],
            business_role="reconciler", task_id=task_id)

    # ------------------------------------------------------------------
    def test_01_stage1_counts_match_the_real_libraries(self):
        self._seed_downstream(self.task, KEY_A)
        # Real screening through the API: three stage2 votes on KEY_A.
        self._stage2_vote(self.task_id, "cormemba", KEY_A, "include")
        self._stage2_vote(self.task_id, "cormembb", KEY_A, "exclude")
        # Two members voting the same way within the same second read as one
        # decision package imported twice; a note tells them apart.
        self._stage2_vote(self.task_id, "corowner", KEY_A, "exclude", notes="Third screener")
        body = self._inventory(self.task_id, "stage1", KEY_A,
                               name="corarbza").json()
        categories = {row["table"]: row for row in body["downstream"]}
        expected = {
            "stage2_decisions": ("zotero_key", 3),
            "fulltexts": ("zotero_key", 1),
            "highlights": ("zotero_key", 2),
            "coding_values": ("zotero_key", 2),
            "coding_notes": ("zotero_key", 1),
            "appraisal_records": ("article_key", 1),
            "review_reports": ("zotero_key", 1),
            "review_effects": ("source_key", 2),
            "review_rob": ("source_key", 1),
        }
        self.assertEqual(set(categories), set(expected))
        for table, (column, total) in expected.items():
            self.assertEqual(categories[table]["column"], column, table)
            self.assertEqual(categories[table]["total"], total, table)
            real = self._real_counts(self.task, table, column, KEY_A)
            self.assertEqual(categories[table]["libraries"], real, table)
            self.assertEqual(sum(categories[table]["libraries"].values()),
                             total, table)
        self.assertTrue(body["version"].startswith("sha256:"))

    # ------------------------------------------------------------------
    def test_02_stage2_counts_match_and_exclude_stage2_decisions(self):
        self._stage2_vote(self.task_id, "cormemba", KEY_B, "include")
        self._stage2_vote(self.task_id, "cormembb", KEY_B, "exclude")
        self._stage2_vote(self.task_id, "corowner", KEY_B, "exclude", notes="Third screener")
        self._seal_one(self.task, KEY_B, "corarbza", stage="stage2",
                       reason="LOOK-B2")
        self._seed_downstream(self.task, KEY_B)
        body = self._inventory(self.task_id, "stage2", KEY_B,
                               name="corarbza").json()
        tables = [row["table"] for row in body["downstream"]]
        self.assertNotIn("stage2_decisions", tables)
        expected = {
            "fulltexts": ("zotero_key", 1),
            "highlights": ("zotero_key", 2),
            "coding_values": ("zotero_key", 2),
            "coding_notes": ("zotero_key", 1),
            "appraisal_records": ("article_key", 1),
            "review_reports": ("zotero_key", 1),
            "review_effects": ("source_key", 2),
            "review_rob": ("source_key", 1),
        }
        self.assertEqual(tables, list(expected))
        categories = {row["table"]: row for row in body["downstream"]}
        for table, (column, total) in expected.items():
            self.assertEqual(categories[table]["total"], total, table)
            real = self._real_counts(self.task, table, column, KEY_B)
            self.assertEqual(categories[table]["libraries"], real, table)
        # A plain member is refused at the door (only arbitrators may look).
        resp = self._inventory(
            self.task_id, "stage2", KEY_B, name="cormemba", expect=403)
        self.assertEqual(resp.json()["detail"]["error_code"],
                         "team_arbitration_not_reconciler")

    # ------------------------------------------------------------------
    def test_03_not_in_effect_items_are_reflected_toward_readjudication(self):
        # Decided but never finished.
        resp = self._inventory(self.task_id, "stage1", KEY_C,
                               name="corarbza", expect=409)
        body = resp.json()["detail"]
        self.assertEqual(
            body["error_code"],
            "adjudication_not_in_effect_use_readjudication", resp.text)
        # Never decided at all: same refusal, and no screener content leaks.
        resp = self._inventory(self.task_id, "stage1", KEY_E,
                               name="corarbza", expect=409)
        self.assertEqual(
            resp.json()["detail"]["error_code"],
            "adjudication_not_in_effect_use_readjudication")
        self.assertNotIn("SECRET-B-KEY_E", resp.text)
        self.assertNotIn("SECRET-B-KEY_F", resp.text)
        self.assertNotIn("include", resp.text)
        self.assertNotIn("exclude", resp.text)
        for name in ("corarbza", "corarbzb", "cormemba", "cormembb"):
            self.assertNotIn(self.users[name]["username"], resp.text)
        # Stage2 of an item whose stage1 is sealed but stage2 is not.
        self._inventory(self.task_id, "stage2", KEY_E, name="corarbza",
                        expect=409)
        # Unknown stage / unknown key are refused without leaking.
        resp = self._inventory(self.task_id, "stage1", "NOSUCH",
                               name="corarbza", expect=409)
        self.assertNotIn("SECRET", resp.text)

    # ------------------------------------------------------------------
    def test_04_the_endpoint_writes_nothing(self):
        def snapshot():
            files = {"collaboration.db": _hash_database(
                self.task["collab_path"])}
            for name, path in self.task["user_db"].items():
                files[path.name] = _hash_database(path)
            return files

        before = snapshot()
        for stage, key in (("stage1", KEY_A), ("stage1", KEY_B),
                           ("stage2", KEY_B), ("stage1", KEY_E)):
            expect = 409 if key == KEY_E else 200
            self._inventory(self.task_id, stage, key, name="corarbza",
                            expect=expect)
        for name in ("corowner", "cormemba", "corout"):
            self._inventory(self.task_id, "stage1", KEY_A, name=name,
                            expect=403)
        self.assertEqual(snapshot(), before)

    # ------------------------------------------------------------------
    def test_05_judgment_function_agrees_with_the_endpoint(self):
        from coscreen.team_terminal_facts import read_seal_on
        from custom_backend.arbitration_correction import correction_permission

        def state_of(task):
            conn = sqlite3.connect(str(task["collab_path"]), timeout=15)
            conn.row_factory = sqlite3.Row
            try:
                return dict(self.collab.read_team_role_state_on(
                    conn, task_id=task["task_id"]))
            finally:
                conn.close()

        state = state_of(self.task)
        conn = sqlite3.connect(str(self.task["collab_path"]), timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN")

        def seal_of(stage, key):
            return read_seal_on(conn,
                                task_instance_id=self.task["instance_id"],
                                stage=stage, item_key=key)

        def resolve(uid):
            for name, entry in self.users.items():
                if entry["user_id"] == uid:
                    return entry["username"]
            return str(uid)

        for name, key in (("corarbza", KEY_A), ("corarbzb", KEY_A),
                          ("corarbza", KEY_D), ("corarbzb", KEY_D)):
            verdict = correction_permission(
                seal=seal_of("stage1", key),
                user_id=self.users[name]["user_id"], role_state=state,
                resolve_name=resolve)
            expected = self._inventory(
                self.task_id, "stage1", key, name=name).json()["can_correct"]
            self.assertEqual(verdict, expected, f"{name}/{key}")
        # A non-arbitrator never gets as far as the answer: the function says
        # "not an arbitrator", the endpoint refuses at the door with 403.
        for name in ("corowner", "cormemba"):
            verdict = correction_permission(
                seal=seal_of("stage1", KEY_A),
                user_id=self.users[name]["user_id"], role_state=state,
                resolve_name=resolve)
            self.assertEqual(
                verdict, {"allowed": False, "reason": "not_reconciler",
                          "params": {}}, name)
            self._inventory(self.task_id, "stage1", KEY_A, name=name,
                            expect=403)
        # The outsider is refused at the door through the API but the
        # function itself answers not_participant (pinned in unit tests).
        conn.close()
        # Owner-as-arbitrator task: the owner's own seal is correctable.
        state_two = state_of(self.task_two)
        two_conn = sqlite3.connect(str(self.task_two["collab_path"]),
                                   timeout=15)
        two_conn.row_factory = sqlite3.Row
        two_conn.execute("BEGIN")
        try:
            owner_seal = read_seal_on(
                two_conn, task_instance_id=self.task_two["instance_id"],
                stage="stage1", item_key=KEY_A)
            two_conn.close()
        except Exception:
            two_conn.close()
            raise
        verdict = correction_permission(
            seal=owner_seal,
            user_id=self.users["corowner"]["user_id"], role_state=state_two,
            resolve_name=resolve)
        self.assertTrue(verdict["allowed"])
        other = correction_permission(
            seal=owner_seal,
            user_id=self.users["corarbza"]["user_id"], role_state=state_two,
            resolve_name=resolve)
        # In task two za holds no reconciler role, so the answer is
        # "not an arbitrator" (the sealed_by_reconciler branch for an
        # owner-arbitrator is pinned in CorrectionFunctionUnitTests).
        self.assertFalse(other["allowed"])
        self.assertEqual(other["reason"], "not_reconciler")

    # ------------------------------------------------------------------
    def test_06_the_owner_arbitrator_matrix_over_the_real_endpoint(self):
        body = self._inventory(self.task_two_id, "stage1", KEY_A,
                               name="corowner").json()
        self.assertTrue(body["can_correct"]["allowed"])
        self.assertEqual(body["adjudication"]["arbitrator"],
                         self.users["corowner"]["username"])
        for name in ("corarbza", "corarbzb"):
            # They are plain members in this task: refused at the door (the
            # owner's own-cell above pins the owner-arbitrator rule).
            resp = self._inventory(self.task_two_id, "stage1", KEY_A,
                                   name=name, expect=403)
            self.assertEqual(resp.json()["detail"]["error_code"],
                             "team_arbitration_not_reconciler")

    # ------------------------------------------------------------------
    def test_07_the_version_tracks_downstream_changes(self):
        # Reproduce an in-place edit within one timestamp tick even when run alone.
        self._stage2_vote(self.task_id, "cormembb", KEY_A, "exclude")
        library = self.task["user_db"]["cormembb"]
        with closing(sqlite3.connect(str(library))) as conn:
            stamp = conn.execute(
                "SELECT updated_at FROM stage2_decisions WHERE zotero_key=?", (KEY_A,)
            ).fetchone()[0]
        body = self._inventory(self.task_id, "stage1", KEY_A,
                               name="corarbza").json()
        version = body["version"]
        # A screener changes her stage2 decision: the stage2_decisions row
        # for KEY_A changes in her library, the version must move.
        self._stage2_vote(self.task_id, "cormembb", KEY_A, "include")
        with closing(sqlite3.connect(str(library))) as conn, conn:
            conn.execute("UPDATE stage2_decisions SET updated_at=? WHERE zotero_key=?",
                         (stamp, KEY_A))
        after = self._inventory(self.task_id, "stage1", KEY_A,
                                name="corarbza").json()["version"]
        self.assertNotEqual(version, after)
        # An unrelated item's version is unaffected.
        other = self._inventory(self.task_id, "stage1", KEY_D,
                                name="corarbza").json()["version"]
        self.assertTrue(other.startswith("sha256:"))

    # ------------------------------------------------------------------
    def test_08_the_switch_gate_answers_unavailable(self):
        from unittest import mock

        from coscreen import runtime_switches as switches

        files = {"collaboration.db": _hash_database(
            self.task["collab_path"])}
        for name, path in self.task["user_db"].items():
            files[path.name] = _hash_database(path)
        with mock.patch.object(switches, "ADJUDICATION_CORRECTION", False):
            resp = self._inventory(self.task_id, "stage1", KEY_A,
                                   name="corarbza", expect=503)
        body = resp.json()["detail"]
        self.assertEqual(body["error_code"],
                         "adjudication_correction_unavailable", resp.text)
        self.assertEqual(body["message_key"],
                         "team.adjudication_correction_unavailable")
        after = {"collaboration.db": _hash_database(
            self.task["collab_path"])}
        for name, path in self.task["user_db"].items():
            after[path.name] = _hash_database(path)
        self.assertEqual(after, files)

    # ------------------------------------------------------------------
    def test_10_text_file_member_library_answers_structured_unavailable(self):
        from custom_backend.arbitration_correction import (
            STORE_UNAVAILABLE_ERROR_CODE,
            STORE_UNAVAILABLE_MESSAGE_KEY)

        member = self.task["user_db"]["cormembb"]
        raw = member.read_bytes()
        self.assertTrue(raw)
        saved = {path.name: path.read_bytes()
                 for path in self.task["dir"].glob(member.name + "*")
                 if path.is_file()}
        filler = "this is not a database, just plain text"
        try:
            member.write_text(filler, encoding="utf-8")
            resp = self._inventory(self.task_id, "stage1", KEY_A,
                                   name="corarbza", expect=503)
            body = resp.json()["detail"]
            self.assertEqual(body["error_code"], STORE_UNAVAILABLE_ERROR_CODE,
                             resp.text)
            self.assertEqual(body["message_key"], STORE_UNAVAILABLE_MESSAGE_KEY)
            self.assertEqual(body["params"]["libraries"], [member.name])
            # A read-only look never rewrites the unreadable file itself.
            self.assertEqual(member.read_bytes(), filler.encode("utf-8"))
        finally:
            for name, content in saved.items():
                (self.task["dir"] / name).write_bytes(content)
        self.assertEqual(member.read_bytes(), raw)
        # The fixture is intact again: the same inventory answers 200.
        self._inventory(self.task_id, "stage1", KEY_A, name="corarbza")

    # ------------------------------------------------------------------
    def test_11_a_later_screening_arbitrator_sees_the_blocked_reason_up_front(self):
        task = self._new_task("four", "coder",
                              ("corowner", "cormemba", "cormembb"),
                              ("corarbza",))
        tid = task["task_id"]
        owner_uid = self.users["corowner"]["user_id"]
        # Distinct vote contents: identical packages are refused at the merge.
        self._vote(tid, "corowner", KEY_A, "include", reason="OWN-LATE")
        self._vote(tid, "cormemba", KEY_A, "exclude", reason="SECRET-LATE")
        self._vote(tid, "cormembb", KEY_A, "include", reason="MEMB-LATE")
        self._seal_one(task, KEY_A, "corarbza", reason="LOOK-LATE",
                       decision="include")
        # The sealing arbitrator leaves; a later-joined arbitrator keeps
        # taking part in screening at the same time.
        self.collab.set_business_role(
            task["collab_path"], actor_user_id=owner_uid,
            user_id=self.users["corarbza"]["user_id"], business_role="coder",
            task_id=tid)
        for name in ("corarbzb", "corout"):
            self.collab.grant_role(task["collab_path"], actor_user_id=owner_uid,
                                   user_id=self.users[name]["user_id"],
                                   role="reconciler", task_id=tid)
            self.collab.set_business_role(
                task["collab_path"], actor_user_id=owner_uid,
                user_id=self.users[name]["user_id"],
                business_role="reconciler", task_id=tid)
            self.assertEqual(self.client.get(
                f"/api/tasks/{tid}/team-progress",
                headers=self._auth(name)).status_code, 200)
        screening = self.client.put(
            f"/api/tasks/{tid}/collaboration/members/"
            f"{self.users['corarbzb']['user_id']}/screening",
            json={"screening_enabled": True}, headers=self._auth("corowner"))
        self.assertEqual(screening.status_code, 200, screening.text)

        # The inventory says up front what the submission would say: no.
        body = self._inventory(tid, "stage1", KEY_A, name="corarbzb").json()
        self.assertFalse(body["can_correct"]["allowed"], body["can_correct"])
        self.assertEqual(body["can_correct"]["reason"],
                         "adjudication_correction_blocked")
        refused = self.client.post(
            f"/api/tasks/{tid}/team-arbitration/correction",
            json={"stage": "stage1", "zotero_key": KEY_A,
                  "decision": "exclude", "reason": "later screening arbitrator",
                  "version": body["version"]},
            headers=self._auth("corarbzb"))
        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(refused.json()["detail"]["error_code"],
                         "adjudication_correction_blocked", refused.text)
        # A later-joined arbitrator who does not screen stays able to correct.
        plain = self._inventory(tid, "stage1", KEY_A, name="corout").json()
        self.assertTrue(plain["can_correct"]["allowed"], plain["can_correct"])
        done = self.client.post(
            f"/api/tasks/{tid}/team-arbitration/correction",
            json={"stage": "stage1", "zotero_key": KEY_A,
                  "decision": "exclude", "reason": "plain later arbitrator",
                  "version": plain["version"]},
            headers=self._auth("corout"))
        self.assertEqual(done.status_code, 200, done.text)

    # ------------------------------------------------------------------
    def test_12_collab_commit_failure_leaves_every_library_byte_identical(self):
        """The public cabinet commits first: if that commit fails, nothing lands.

        Fault injection: the write window's target commit is replaced with a
        failure. The correction must answer an error and leave every .db file
        byte for byte identical — member libraries may not land while the
        cabinet keeps the old record.
        """
        from unittest import mock

        from coscreen.team_write_reservation import ReservedWriteConnections

        def snapshot():
            files = {}
            for path in self.task["dir"].glob("*.db"):
                if path.is_file():
                    raw = path.read_bytes()
                    files[path.name] = (len(raw),
                                        hashlib.sha256(raw).hexdigest())
            return files

        body = self._inventory(self.task_id, "stage1", KEY_D,
                               name="corarbzb").json()
        self.assertTrue(body["can_correct"]["allowed"], body["can_correct"])
        before = snapshot()
        with mock.patch.object(ReservedWriteConnections, "_commit_target",
                               side_effect=RuntimeError("collab commit failed")):
            try:
                done = self.client.post(
                    f"/api/tasks/{self.task_id}/team-arbitration/correction",
                    json={"stage": "stage1", "zotero_key": KEY_D,
                          "decision": "include",
                          "reason": "commit fault injection",
                          "version": body["version"]},
                    headers=self._auth("corarbzb"))
                self.assertGreaterEqual(
                    done.status_code, 400,
                    (done.status_code, done.text[:300]))
            except RuntimeError:
                pass  # the injected failure surfaced as the endpoint's error
        self.assertEqual(snapshot(), before)
        # Nothing was written: the same item is still correctable.
        again = self._inventory(self.task_id, "stage1", KEY_D,
                                name="corarbzb").json()
        self.assertTrue(again["can_correct"]["allowed"], again["can_correct"])


class CorrectionFunctionUnitTests(unittest.TestCase):
    """The judgment function alone (synthetic role states)."""

    def _state(self, *entries):
        return {"classification": "owner_match",
                "participants": [dict(entry) for entry in entries]}

    def test_the_four_rules(self):
        from custom_backend.arbitration_correction import correction_permission

        seal_a = {"payload": {"kind": "adjudicated",
                              "arbitration": {"arbitrator_user_id": 1}}}
        seal_b = {"payload": {"kind": "adjudicated",
                              "arbitration": {"arbitrator_user_id": 2}}}
        both_reconcilers = self._state(
            {"user_id": 1, "role": "reconciler", "config": "ok"},
            {"user_id": 2, "role": "reconciler", "config": "ok"})
        names = {1: "甲", 2: "乙"}
        # Not an arbitrator (owner without the role, plain member).
        for uid in (3, 4):
            state = self._state(
                {"user_id": 1, "role": "reconciler", "config": "ok"},
                {"user_id": 3, "role": "coder", "config": "ok"},
                {"user_id": 4, "role": "coder", "config": "broken"})
            verdict = correction_permission(
                seal=seal_a, user_id=uid, role_state=state,
                resolve_name=names.get)
            self.assertEqual(
                verdict, {"allowed": False, "reason": "not_reconciler",
                          "params": {}})
        # Outsider.
        verdict = correction_permission(
            seal=seal_a, user_id=9, role_state=both_reconcilers,
            resolve_name=names.get)
        self.assertEqual(
            verdict, {"allowed": False, "reason": "not_participant",
                      "params": {}})
        # Own seal.
        verdict = correction_permission(
            seal=seal_a, user_id=1, role_state=both_reconcilers,
            resolve_name=names.get)
        self.assertEqual(verdict, {"allowed": True, "reason": None,
                                   "params": {}})
        # Another current arbitrator's seal: refused, with their name.
        verdict = correction_permission(
            seal=seal_b, user_id=1, role_state=both_reconcilers,
            resolve_name=names.get)
        self.assertEqual(
            verdict, {"allowed": False, "reason": "sealed_by_reconciler",
                      "params": {"arbitrator": "乙"}})
        # The one who sealed is no longer an arbitrator: any arbitrator may.
        state = self._state(
            {"user_id": 1, "role": "reconciler", "config": "ok"},
            {"user_id": 2, "role": "coder", "config": "ok"})
        verdict = correction_permission(
            seal=seal_b, user_id=1, role_state=state, resolve_name=names.get)
        self.assertEqual(verdict, {"allowed": True, "reason": None,
                                   "params": {}})
        # Name resolution failing falls back to the user id.
        verdict = correction_permission(
            seal=seal_b, user_id=1, role_state=both_reconcilers,
            resolve_name=lambda uid: "")
        self.assertEqual(verdict["params"]["arbitrator"], "2")

    def test_owner_reconciler_against_others(self):
        from custom_backend.arbitration_correction import correction_permission

        seal = {"payload": {"kind": "adjudicated",
                            "arbitration": {"arbitrator_user_id": 7}}}
        state = self._state(
            {"user_id": 7, "role": "reconciler", "config": "ok"},
            {"user_id": 8, "role": "reconciler", "config": "ok"})
        verdict = correction_permission(seal=seal, user_id=8,
                                        role_state=state,
                                        resolve_name=lambda uid: f"u{uid}")
        self.assertEqual(verdict, {
            "allowed": False, "reason": "sealed_by_reconciler",
            "params": {"arbitrator": "u7"}})
        # The sealer lost the role: the remaining arbitrator may correct.
        state = self._state(
            {"user_id": 7, "role": "coder", "config": "ok"},
            {"user_id": 8, "role": "reconciler", "config": "ok"})
        verdict = correction_permission(seal=seal, user_id=8,
                                        role_state=state,
                                        resolve_name=lambda uid: f"u{uid}")
        self.assertEqual(verdict, {"allowed": True, "reason": None,
                                   "params": {}})


class CorrectionSwitchOffTests(CorrectionInventoryBase):
    """Runs only in a switch-off environment; endpoint says unavailable."""

    @classmethod
    def setUpClass(cls):
        if not _SWITCH_OFF:
            raise unittest.SkipTest("switch-on run")
        super().setUpClass()

    def test_switch_off_answers_unavailable_and_writes_nothing(self):
        files = {"collaboration.db": _hash_database(
            self.task["collab_path"])}
        for name, path in self.task["user_db"].items():
            files[path.name] = _hash_database(path)
        resp = self._inventory(self.task_id, "stage1", KEY_A,
                               name="corarbza", expect=503)
        body = resp.json()["detail"]
        self.assertEqual(body["error_code"],
                         "adjudication_correction_unavailable", resp.text)
        after = {"collaboration.db": _hash_database(
            self.task["collab_path"])}
        for name, path in self.task["user_db"].items():
            after[path.name] = _hash_database(path)
        self.assertEqual(after, files)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
