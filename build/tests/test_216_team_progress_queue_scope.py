"""Team progress counted on the work-queue eligibility (real team, real HTTP).

A member who joins after reports were sealed can still work on them in the next
stage (the save gate accepts the seal), so personal progress, the team progress
rows and the save receipts must count that work too. Before the fix all three
read the member's own library only (``decisions``/``stage2_decisions`` rows of
the member), which a late member never has for pre-join seals: 0/0 everywhere
while the queue lists the reports as workable.

Also covered: members of a title review that is still pending are not part of
the stage-1 denominator (same rule as ``/progress`` and the article list).
"""
from __future__ import annotations

import importlib
import os
import sqlite3
import unittest
import uuid
from contextlib import closing

_UPSERT_LIBRARY = (
    "INSERT INTO team_vote_revision_meta (singleton, format_version,"
    " library_id, seeded_stage1, seeded_stage2, advances)"
    " VALUES (1, 2, ?, 0, 0, 0) ON CONFLICT(singleton) DO UPDATE SET"
    " library_id=excluded.library_id")
_INSERT_ARTICLE = (
    "INSERT INTO articles (zotero_key, title, is_duplicate_of, import_order)"
    " VALUES (?, ?, NULL, ?)")
_LATCH = "UPDATE workflow_state SET team_latched=1 WHERE singleton=1"

OPEN = [f"TPQO{index}" for index in range(1, 7)]   # stage 1 include, stage 2 open
SEALED = ["TPQS1", "TPQS2"]                        # stage 1 + stage 2 sealed before C joins
EXCLUDED = ["TPQX1", "TPQX2"]                     # stage 1 exclude
LATE = "TPQL1"                                     # stage 1 sealed after C joins
PRIVATE_NOTE = "private-notes-of-early-members"


class _EnvGuard:
    def __init__(self, value, restore):
        self._value, self._restore = value, restore

    def __enter__(self):
        os.environ["REVIEWFLOW_MODE"] = self._value
        return self

    def __exit__(self, *exc_info):
        self._restore()
        return False


def _close_quietly(conn):
    try:
        conn.close()
    except Exception:
        pass


def _borrowed_writer(path):
    conn = sqlite3.connect(str(path), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("BEGIN IMMEDIATE")
    return conn


class TeamProgressQueueScopeTests(unittest.TestCase):
    """Owner (reconciler, screening on) + early coder + late coder + adjudicator."""

    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient
        from custom_backend import auth as auth_mod
        from custom_backend import main as main_mod

        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.main_mod = main_mod
        cls.users = {}
        for name in ("tpqowner", "tpqb", "tpqc", "tpqd"):
            user = auth_mod.create_user(name, "Tpq-Progress-2026")
            cls.users[name] = {
                "user_id": user["id"], "username": user["username"],
                "token": auth_mod.create_access_token(user["id"], user["username"])}
        cls.keys = OPEN + SEALED + EXCLUDED + [LATE]
        cls._build_team()
        # Stage 1 sealed by A + B before C joins (LATE is left open on purpose);
        # stage 2 sealed on SEALED too.
        for key in OPEN + SEALED + EXCLUDED:
            decision = "exclude" if key in EXCLUDED else "include"
            cls._vote_setup("tpqowner", key, "screen", decision)
            cls._vote_setup("tpqb", key, "screen", decision)
        for key in SEALED:
            cls._vote_setup("tpqowner", key, "fulltext", "include")
            cls._vote_setup("tpqb", key, "fulltext", "include")

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    # -- fixture (same recipe as the team-flow API matrix) --------------------
    @classmethod
    def _auth(cls, name):
        return {"Authorization": "Bearer " + cls.users[name]["token"]}

    @classmethod
    def _build_team(cls):
        collab = importlib.import_module("coscreen.task_collaboration")
        cdb = importlib.import_module("coscreen.db")
        wf = importlib.import_module("coscreen.review_workflow")
        tasks = importlib.import_module("coscreen.tasks")
        tf = importlib.import_module("coscreen.team_terminal_facts")
        tr = importlib.import_module("coscreen.team_terminal_registry")
        receipts = importlib.import_module("coscreen.team_flow_receipts")
        tsl = importlib.import_module("custom_backend.team_source_lifecycle")
        coding_evidence = importlib.import_module("coscreen.coding_evidence")

        owner = cls.users["tpqowner"]
        owner_uid = owner["user_id"]
        cls.task_id = cls.client.post(
            "/api/tasks", json={"name": "tpq-" + uuid.uuid4().hex[:8]},
            headers=cls._auth("tpqowner")).json()["task_id"]
        task_dir = tasks.find_task(cls.task_id, cls.main_mod.DATA_DIR).dir
        collab_path = collab.shared_store_path(task_dir)
        if not collab_path.is_file():
            collab.initialize_task_store(
                task_dir, task_id=cls.task_id, owner_user_id=owner_uid,
                owner_username=owner["username"])
        collab.set_business_role(collab_path, actor_user_id=owner_uid,
                                  user_id=owner_uid, business_role="reconciler",
                                  task_id=cls.task_id)
        slug = tasks.slugify_screener
        # C's library exists before the invite so the coordinator registers it.
        cls.user_db = {"tpqowner": task_dir / f"{slug(owner['username'])}.db"}
        cls.user_db.update({
            name: task_dir / f"{slug(cls.users[name]['username'])}.db"
            for name in ("tpqb", "tpqc")})
        uid = cls.users["tpqb"]["user_id"]
        collab.grant_role(collab_path, actor_user_id=owner_uid, user_id=uid,
                          role="coder", task_id=cls.task_id)
        collab.set_business_role(collab_path, actor_user_id=owner_uid,
                                  user_id=uid, business_role="coder",
                                  task_id=cls.task_id)
        articles = [(key, f"TPQ {key}", index) for index, key in enumerate(cls.keys)]
        for name, path in cls.user_db.items():
            cdb.init_db(path)
            wf.migrate(path)
            tf.prepare_team_terminal_facts(path)
            receipts.prepare_team_flow_receipts(path)
            coding_evidence.ensure_fields(path)
            conn = sqlite3.connect(str(path), timeout=15)
            try:
                conn.execute("PRAGMA foreign_keys=ON")
                if name != "tpqowner":
                    conn.execute(_UPSERT_LIBRARY, ("%032x" % cls.users[name]["user_id"],))
                conn.executemany(_INSERT_ARTICLE, articles)
                if name == "tpqowner":
                    conn.execute(_LATCH)
                conn.commit()
            finally:
                conn.close()
        tr.prepare_team_terminal_registry(collab_path)
        importlib.import_module(
            "coscreen.screening_arbitration"
        ).prepare_arbitration_attestation_storage(collab_path)
        importlib.import_module(
            "coscreen.arbitration_session"
        ).prepare_team_session_storage(str(collab_path))
        with closing(sqlite3.connect(str(collab_path))) as conn:
            row = conn.execute(
                "SELECT task_instance_id FROM main.team_task_protocol LIMIT 1").fetchone()
        assert row is not None, "team protocol row missing"
        instance_id = row[0]
        tf.prepare_team_terminal_facts(collab_path)
        receipts.prepare_team_flow_receipts(collab_path)
        for name in ("tpqb", "tpqc"):
            uid = cls.users[name]["user_id"]
            library = "%032x" % uid
            token = tsl.make_source_identity(
                task_dir=task_dir, source_path=cls.user_db[name],
                source_user_id=uid, source_library_id=library)
            writer = _borrowed_writer(collab_path)
            try:
                tr.register_source_on(
                    writer, task_instance_id=instance_id, source_user_id=uid,
                    source_library_id=library, source_path_identity=token,
                    registration_id=f"reg-tpq-{name}")
                writer.commit()
            finally:
                _close_quietly(writer)
        cls.collab_path = collab_path
        with cls._server_mode():
            toggle = cls.client.put(
                f"/api/tasks/{cls.task_id}/collaboration/members/{owner_uid}/screening",
                json={"screening_enabled": True}, headers=cls._auth("tpqowner"))
            assert toggle.status_code == 200, toggle.text

    @staticmethod
    def _server_mode():
        saved = os.environ.get("REVIEWFLOW_MODE")

        def restore():
            if saved is None:
                os.environ.pop("REVIEWFLOW_MODE", None)
            else:
                os.environ["REVIEWFLOW_MODE"] = saved
        return _EnvGuard("server", restore)

    @classmethod
    def _vote_setup(cls, name, key, stage, decision="include"):
        route = "decisions" if stage == "screen" else "stage2/decisions"
        resp = cls.client.post(
            f"/api/tasks/{cls.task_id}/{route}",
            json={"zotero_key": key, "decision": decision, "reason": "",
                  "notes": "", "tags": None},
            headers=cls._auth(name))
        assert resp.status_code == 200, (name, key, stage, resp.status_code, resp.text)

    # -- helpers -------------------------------------------------------------
    def _vote(self, name, key, stage="screen", decision="include", notes="", expect=200):
        route = "decisions" if stage == "screen" else "stage2/decisions"
        resp = self.client.post(
            f"/api/tasks/{self.task_id}/{route}",
            json={"zotero_key": key, "decision": decision, "reason": "",
                  "notes": notes, "tags": None},
            headers=self._auth(name))
        self.assertEqual(resp.status_code, expect, (name, key, stage, resp.text[:300]))
        return resp.json()

    def _progress(self, name):
        resp = self.client.get(f"/api/tasks/{self.task_id}/progress", headers=self._auth(name))
        self.assertEqual(resp.status_code, 200, resp.text)
        return resp.json()

    def _team_progress(self):
        with self._server_mode():
            resp = self.client.get(f"/api/tasks/{self.task_id}/team-progress",
                                   headers=self._auth("tpqowner"))
        self.assertEqual(resp.status_code, 200, resp.text)
        return {row["username"]: row for row in resp.json()["members"]}

    def _member(self, name):
        return self.users[name]["username"]

    def _queue(self, name, stage):
        resp = self.client.get(f"/api/tasks/{self.task_id}/work-queue/{stage}",
                               headers=self._auth(name))
        self.assertEqual(resp.status_code, 200, resp.text)
        return resp.json()

    def _assert_stage2(self, name, screened, total):
        block = self._progress(name)["stage2"]
        self.assertEqual((block["screened"], block["total"], block["remaining"]),
                         (screened, total, total - screened), block)
        row = self._team_progress()[self._member(name)]["stage2"]
        self.assertEqual((row["completed"], row["total"]), (screened, total), row)
        return block, row

    def _invite(self, name, role):
        with self._server_mode():
            invited = self.client.post(
                f"/api/tasks/{self.task_id}/collaboration/invite",
                json={"username": self.users[name]["username"], "role": "coder"},
                headers=self._auth("tpqowner"))
            self.assertEqual(invited.status_code, 201, invited.text)
            role_resp = self.client.put(
                f"/api/tasks/{self.task_id}/collaboration/business-role/"
                f"{self.users[name]['user_id']}",
                json={"business_role": role}, headers=self._auth("tpqowner"))
            self.assertEqual(role_resp.status_code, 200, role_resp.text)
        return invited.json()

    # -- tests ---------------------------------------------------------------
    def test_a_late_member_sees_the_workable_stage2_total(self):
        self._invite("tpqc", "coder")
        queue = self._queue("tpqc", "fulltext")
        self.assertEqual(queue["total"], len(OPEN + SEALED))
        self.assertEqual({item["key"] for item in queue["queue"] if item["writable"]}, set(OPEN))
        # the two pre-join stage-2 seals leave nothing for C to decide
        self._assert_stage2("tpqc", screened=len(SEALED), total=len(OPEN + SEALED))
        self._assert_stage2("tpqb", screened=len(SEALED), total=len(OPEN + SEALED))

    def test_b_receipts_and_rows_follow_each_vote_and_undo(self):
        before = len(SEALED)
        total = len(OPEN + SEALED)
        receipt = self._vote("tpqc", OPEN[0], "fulltext")
        self.assertEqual((receipt["progress"]["screened"], receipt["progress"]["total"],
                          receipt["progress"]["remaining"]), (before + 1, total, total - before - 1))
        self._assert_stage2("tpqc", before + 1, total)
        receipt = self._vote("tpqc", OPEN[1], "fulltext")
        self.assertEqual(receipt["progress"]["screened"], before + 2)
        self._assert_stage2("tpqc", before + 2, total)
        latest = self.client.get(f"/api/tasks/{self.task_id}/undo/fulltext",
                                 headers=self._auth("tpqc")).json()["latest"]
        undone = self.client.post(f"/api/tasks/{self.task_id}/undo/fulltext",
                                  json={"entry_id": latest["entry_id"]},
                                  headers=self._auth("tpqc"))
        self.assertEqual(undone.status_code, 200, undone.text)
        self._assert_stage2("tpqc", before + 1, total)

    def test_c_report_sealed_after_joining_is_counted_once(self):
        for name in ("tpqowner", "tpqb", "tpqc"):
            self._vote(name, LATE)
        total = len(OPEN + SEALED) + 1
        self.assertEqual(self._queue("tpqc", "fulltext")["total"], total)
        self._assert_stage2("tpqc", len(SEALED) + 1, total)

    def test_d_work_role_decides_whether_there_is_stage2_work(self):
        total = len(OPEN + SEALED) + 1
        self._invite("tpqd", "reconciler")  # adjudicator: screening participation off
        self.assertEqual(self._progress("tpqd")["stage2"]["total"], 0)
        self.assertEqual(self._team_progress()[self._member("tpqd")]["stage2"]["total"], 0)
        self.assertEqual(self._progress("tpqowner")["stage2"]["total"], total)
        owner_uid = self.users["tpqowner"]["user_id"]
        with self._server_mode():
            body = {"screening_enabled": False}
            off = self.client.put(
                f"/api/tasks/{self.task_id}/collaboration/members/{owner_uid}/screening",
                json=body, headers=self._auth("tpqowner"))
            self.assertEqual(off.status_code, 200, off.text)
            # management rights stay with the owner while the work is switched off
            manage = self.client.get(f"/api/tasks/{self.task_id}/team-progress",
                                     headers=self._auth("tpqowner")).json()
            self.assertTrue(manage["can_manage"])
        self.assertEqual(self._progress("tpqowner")["stage2"]["total"], 0)
        self.assertEqual(self._team_progress()[self._member("tpqowner")]["stage2"]["total"], 0)
        with self._server_mode():
            on = self.client.put(
                f"/api/tasks/{self.task_id}/collaboration/members/{owner_uid}/screening",
                json={"screening_enabled": True}, headers=self._auth("tpqowner"))
            self.assertEqual(on.status_code, 200, on.text)
        self.assertEqual(self._progress("tpqowner")["stage2"]["total"], total)

    def test_e_progress_payloads_carry_counts_only(self):
        for name in ("tpqowner", "tpqb"):
            self._vote(name, OPEN[2], "fulltext", notes=PRIVATE_NOTE)
        for path in ("/progress", "/team-progress", "/work-queue/fulltext"):
            with self._server_mode():
                resp = self.client.get(f"/api/tasks/{self.task_id}{path}",
                                       headers=self._auth("tpqc"))
            self.assertEqual(resp.status_code, 200, resp.text)
            self.assertNotIn(PRIVATE_NOTE, resp.text)
        self.assertEqual(self._progress("tpqc")["stage2"]["include"], 1)

    def test_f_coding_counts_reports_sealed_before_joining(self):
        queue = self._queue("tpqc", "coding")
        self.assertEqual({item["key"] for item in queue["queue"]}, set(SEALED))
        self.assertEqual(self._progress("tpqc")["coding"]["total"], len(SEALED))
        row = self._team_progress()[self._member("tpqc")]["coding"]
        self.assertEqual((row["completed"], row["total"]), (0, len(SEALED)))
        coding = importlib.import_module("coscreen.coding")
        dim_id = coding.add_dimension(self.user_db["tpqc"], "Setting", "text", [])
        receipt = self.client.post(
            f"/api/tasks/{self.task_id}/coding/values",
            json={"zotero_key": SEALED[0], "dim_id": dim_id, "value": "lab"},
            headers=self._auth("tpqc"))
        self.assertEqual(receipt.status_code, 200, receipt.text)
        self.assertEqual(receipt.json()["progress"]["total"], len(SEALED))
        block = self._progress("tpqc")["coding"]
        self.assertEqual((block["coded"], block["total"]), (1, len(SEALED)))
        row = self._team_progress()[self._member("tpqc")]["coding"]
        self.assertEqual((row["completed"], row["total"]), (1, len(SEALED)))

    def test_g_totals_equal_the_work_queue_domain(self):
        progress = self._progress("tpqc")
        for stage, block in (("fulltext", progress["stage2"]), ("coding", progress["coding"])):
            queue = self._queue("tpqc", stage)
            workable = [item for item in queue["queue"]
                        if item["writable"] or item["completed"]]
            self.assertEqual(block["total"], len(workable), stage)

    def test_h_workspace_overview_rows_match_team_progress(self):
        """The home overview's team member progress counts on the same rule."""
        resp = self.client.get(f"/api/tasks/{self.task_id}/workspace-overview",
                               headers=self._auth("tpqowner"))
        self.assertEqual(resp.status_code, 200, resp.text)
        overview = {row["username"]: row for row in resp.json()["team_progress"]["members"]}
        # the late member's full-text row: the workable reports plus the two the
        # team sealed before joining (library-based rows used to say 0/0)
        late = overview[self._member("tpqc")]["stage2"]
        self.assertEqual((late["completed"], late["total"]),
                         (len(SEALED) + 1, len(OPEN + SEALED) + 1))
        rows = self._team_progress()
        self.assertEqual(set(overview), set(rows))
        for name, row in rows.items():
            for stage in ("stage1", "stage2", "coding"):
                self.assertEqual((overview[name][stage]["completed"], overview[name][stage]["total"]),
                                 (row[stage]["completed"], row[stage]["total"]), (name, stage))
            # the overview rows keep their shape: no arbitration summary is added
            self.assertNotIn("arbitration", overview[name])
        own = self._progress("tpqc")["stage2"]
        self.assertEqual((own["screened"], own["total"]), (late["completed"], late["total"]))
        # the late member reads the same row from their own overview
        resp = self.client.get(f"/api/tasks/{self.task_id}/workspace-overview",
                               headers=self._auth("tpqc"))
        self.assertEqual(resp.status_code, 200, resp.text)
        member_rows = {row["username"]: row for row in resp.json()["team_progress"]["members"]}
        self.assertEqual({stage: member_rows[self._member("tpqc")][stage]
                          for stage in ("stage1", "stage2", "coding")},
                         {stage: overview[self._member("tpqc")][stage]
                          for stage in ("stage1", "stage2", "coding")})


class PendingTitleMembersExcludedFromStageTotals(unittest.TestCase):
    """Library-based rows: members of a pending title review are not screenable."""

    def test_pending_group_members_are_not_in_the_stage1_denominator(self):
        from fastapi.testclient import TestClient
        from custom_backend import auth as auth_mod
        from custom_backend import main as main_mod
        from custom_backend import team_progress
        from coscreen import db as db_mod
        from coscreen import review_workflow as wf
        from coscreen import tasks

        suffix = uuid.uuid4().hex[:6]
        client = TestClient(main_mod.app)
        client.__enter__()
        try:
            users = {}
            for name in ("tpq8owner", "tpq8member"):
                user = auth_mod.create_user(name + suffix, "Tpq-Progress-2026")
                users[name] = {"user_id": user["id"], "username": user["username"],
                               "token": auth_mod.create_access_token(user["id"], user["username"])}
            auth = {"Authorization": "Bearer " + users["tpq8owner"]["token"]}
            task_id = client.post("/api/tasks", json={"name": "tpq8-" + suffix},
                                  headers=auth).json()["task_id"]
            info = tasks.find_task(task_id, main_mod.DATA_DIR)
            slug = tasks.slugify_screener
            owner_db = info.dir / f"{slug(users['tpq8owner']['username'])}.db"
            member_db = info.dir / f"{slug(users['tpq8member']['username'])}.db"
            for path in (owner_db, member_db):
                db_mod.init_db(path)
                wf.migrate(path)
                with closing(sqlite3.connect(str(path))) as conn:
                    conn.executemany(_INSERT_ARTICLE, [
                        ("TPQ8A", "TPQ8 same title", 0), ("TPQ8B", "TPQ8 same title", 1),
                        ("TPQ8C", "TPQ8 distinct title", 2)])
                    conn.commit()
            # the review lives in the owner library only (member copies are catalogs)
            with closing(sqlite3.connect(str(owner_db))) as conn:
                conn.execute(
                    "INSERT INTO title_duplicate_reviews (review_id, normalized_title,"
                    " status, members_json, keeper_key, decision_by, created_at, updated_at)"
                    " VALUES ('rv-tpq8', 'tpq8 same title', 'pending', '[]', '', '',"
                    " '2026-12-05T00:00:00', '2026-12-05T00:00:00')")
                conn.executemany(
                    "INSERT INTO title_duplicate_members (review_id, zotero_key, imported_in_batch)"
                    " VALUES ('rv-tpq8', ?, 1)", [("TPQ8A",), ("TPQ8B",)])
                conn.commit()
            with closing(sqlite3.connect(str(member_db))) as conn:
                conn.execute(
                    "INSERT INTO decisions (zotero_key, decision, exclusion_reason, notes,"
                    " tags, screened_at, updated_at) VALUES ('TPQ8C', 'include', '', '', '',"
                    " '2026-12-05T00:00:00', '2026-12-05T00:00:00')")
                conn.commit()
            names = [users["tpq8owner"]["username"], users["tpq8member"]["username"]]
            rows = {row["username"]: row for row in team_progress.list_team_progress(
                task_id, names, main_mod.DATA_DIR, owner_db=owner_db)}
            self.assertEqual(rows[names[0]]["stage1"], {"completed": 0, "total": 1, "updated_at": None})
            self.assertEqual(rows[names[1]]["stage1"]["total"], 1, rows[names[1]])
            self.assertEqual(rows[names[1]]["stage1"]["completed"], 1, rows[names[1]])
            # the owner's own /progress uses the same rule
            self.assertEqual(db_mod.get_progress(owner_db)["total"], 1)
        finally:
            client.__exit__(None, None, None)


if __name__ == "__main__":
    unittest.main()
