"""Re-opening a completed (frozen) arbitration session is not a write.

Every open of a team arbitration session used to declare a write span for the
backfill seal (``seal_archived_items``) even when the open changed nothing, so
the remembered whole-team work domains (``custom_backend.team_progress``)
were invalidated and fully recomputed on the next read while holding the
per-task runtime lock - the slow path behind the occasional 30 s second
arbitrator open. An open of a *frozen completed session* that seals nothing
touches nothing (the frozen path does not rewrite the session row, which is
what team progress displays), so the fix marks that span untouched; the
switch ``ARBITRATION_FROZEN_OPEN_UNTOUCHED`` (default on) guards it,
``REVIEWFLOW_ARBITRATION_FROZEN_OPEN_UNTOUCHED=off`` (or
``REVIEWFLOW_FAST_PATHS=off``) restores the old counted-open behavior. For an open
session, only a real change to the queue or summary refreshes the row
when ARBITRATION_OPEN_UNCHANGED is enabled.

These tests pin, over the real routes (TestClient, real roster + P18
protocol registration, zero mocks), in one shared team task whose state
moves forward from test to test:
- unchanged in-progress opens preserve both rows and the write ledger,
  unless the switch is off;
- a real seal (decide all + finish) counts as a write and completes the
  session;
- a frozen reopen no longer advances the write ledger;
- with the switch off the frozen reopen counts as a write again (old path);
- the frozen reopen answer and the team-progress answer are byte-identical
  whether the read recomputes (switch off) or is served remembered (switch
  on).

Fixture recipe shared with ``test_216_team_arbitration_session.py`` (same
P16/P18 team registration and four-key conflict seed).
"""
from __future__ import annotations

import importlib
import json
import os
import sqlite3
import sys
import unittest
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

KEY_A = "OSPD1"
KEY_B = "OSPD2"
KEY_C = "OSPD3"
KEY_D = "OSPD4"
_UPSERT_LIBRARY = (
    "INSERT INTO team_vote_revision_meta (singleton, format_version,"
    " library_id, seeded_stage1, seeded_stage2, advances)"
    " VALUES (1, 2, ?, 0, 0, 0) ON CONFLICT(singleton) DO UPDATE SET"
    " library_id=excluded.library_id")
_INSERT_ARTICLE = (
    "INSERT INTO articles (zotero_key, title, is_duplicate_of, import_order)"
    " VALUES (?, ?, NULL, ?)")
_LATCH = "UPDATE workflow_state SET team_latched=1 WHERE singleton=1"
PASSWORD = "Ospd-Open-Speed-2026"


def _borrowed_writer(path):
    conn = sqlite3.connect(str(path), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("BEGIN IMMEDIATE")
    return conn


def _close_quietly(conn):
    try:
        conn.close()
    except Exception:
        pass


def set_stage_modes(owner_db, mode):
    """Set every workflow stage mode on the owner library (the blind window)."""
    with closing(sqlite3.connect(str(owner_db))) as conn, conn:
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


class ArbitrationSessionOpenSpeedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient
        from custom_backend import auth as auth_mod
        from custom_backend import main as main_mod

        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.main_mod = main_mod
        saved_mode = os.environ.get("REVIEWFLOW_MODE")
        os.environ["REVIEWFLOW_MODE"] = "server"
        cls.addClassCleanup(cls._restore_mode, saved_mode)
        cls.users = {}
        for name in ("ospdowner", "ospdscreenerA", "ospdscreenerB"):
            user = auth_mod.create_user(name, PASSWORD)
            cls.users[name] = {
                "user_id": user["id"], "username": user["username"],
                "token": auth_mod.create_access_token(user["id"], user["username"])}
        cls._team_task()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    @staticmethod
    def _restore_mode(saved):
        if saved is None:
            os.environ.pop("REVIEWFLOW_MODE", None)
        else:
            os.environ["REVIEWFLOW_MODE"] = saved

    @classmethod
    def _auth(cls, name):
        return {"Authorization": "Bearer " + cls.users[name]["token"]}

    @classmethod
    def _team_task(cls):
        """Real team (P16/P18 recipe) + four-key stage1 conflict seed."""
        collab = importlib.import_module("coscreen.task_collaboration")
        cdb = importlib.import_module("coscreen.db")
        wf = importlib.import_module("coscreen.review_workflow")
        tasks = importlib.import_module("coscreen.tasks")
        tf = importlib.import_module("coscreen.team_terminal_facts")
        tr = importlib.import_module("coscreen.team_terminal_registry")
        receipts = importlib.import_module("coscreen.team_flow_receipts")
        tsl = importlib.import_module("custom_backend.team_source_lifecycle")
        screening_arbitration = importlib.import_module(
            "coscreen.screening_arbitration")

        owner = cls.users["ospdowner"]
        owner_uid = owner["user_id"]
        cls.task_id = cls.client.post(
            "/api/tasks", json={"name": "ospd-open-speed-" + uuid.uuid4().hex[:8]},
            headers=cls._auth("ospdowner")).json()["task_id"]
        cls.info = tasks.find_task(cls.task_id, cls.main_mod.DATA_DIR)
        task_dir = cls.info.dir
        cls.collab_path = collab.shared_store_path(task_dir)
        if not cls.collab_path.is_file():
            collab.initialize_task_store(
                task_dir, task_id=cls.task_id, owner_user_id=owner_uid,
                owner_username=owner["username"])
        collab.set_business_role(
            cls.collab_path, actor_user_id=owner_uid, user_id=owner_uid,
            business_role="reconciler", task_id=cls.task_id)
        slug = tasks.slugify_screener
        cls.user_db = {name: task_dir / f"{slug(u['username'])}.db"
                       for name, u in cls.users.items()}
        for name in ("ospdscreenerA", "ospdscreenerB"):
            uid = cls.users[name]["user_id"]
            collab.grant_role(cls.collab_path, actor_user_id=owner_uid,
                              user_id=uid, role="coder", task_id=cls.task_id)
            collab.set_business_role(
                cls.collab_path, actor_user_id=owner_uid, user_id=uid,
                business_role="coder", task_id=cls.task_id)
        articles = [(k, f"OSPD {k}", i)
                    for i, k in enumerate((KEY_A, KEY_B, KEY_C, KEY_D))]
        for name, path in cls.user_db.items():
            cdb.init_db(path)
            wf.migrate(path)
            tf.prepare_team_terminal_facts(path)
            receipts.prepare_team_flow_receipts(path)
            conn = sqlite3.connect(str(path), timeout=15)
            try:
                conn.execute("PRAGMA foreign_keys=ON")
                uid = cls.users[name]["user_id"]
                if name != "ospdowner":
                    conn.execute(_UPSERT_LIBRARY, ("%032x" % uid,))
                conn.executemany(_INSERT_ARTICLE, articles)
                if name == "ospdowner":
                    conn.execute(_LATCH)
                conn.commit()
            finally:
                conn.close()
        tr.prepare_team_terminal_registry(cls.collab_path)
        with closing(sqlite3.connect(str(cls.collab_path))) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT task_instance_id FROM main.team_task_protocol"
                " LIMIT 1").fetchone()
        assert row is not None, (
            "create_task must have registered the team protocol row (P18)")
        cls.instance_id = row["task_instance_id"]
        tf.prepare_team_terminal_facts(cls.collab_path)
        receipts.prepare_team_flow_receipts(cls.collab_path)
        screening_arbitration.prepare_arbitration_attestation_storage(
            cls.collab_path)
        importlib.import_module(
            "coscreen.arbitration_session").prepare_team_session_storage(
                str(cls.collab_path))
        for name in ("ospdscreenerA", "ospdscreenerB"):
            uid = cls.users[name]["user_id"]
            library = "%032x" % uid
            token = tsl.make_source_identity(
                task_dir=task_dir, source_path=cls.user_db[name],
                source_user_id=uid, source_library_id=library)
            writer = _borrowed_writer(cls.collab_path)
            try:
                tr.register_source_on(
                    writer, task_instance_id=cls.instance_id, source_user_id=uid,
                    source_library_id=library, source_path_identity=token,
                    registration_id=f"reg-ospd-{name}")
                writer.commit()
            finally:
                _close_quietly(writer)
        # stage1 conflict seed: A include / B exclude (all four keys conflict).
        for key in (KEY_A, KEY_B, KEY_C, KEY_D):
            cls._vote("ospdscreenerA", key, "include")
            cls._vote("ospdscreenerB", key, "exclude")

    @classmethod
    def _vote(cls, name, key, decision, reason="", stage="decisions"):
        route = "decisions" if stage == "decisions" else "stage2/decisions"
        resp = cls.client.post(
            f"/api/tasks/{cls.task_id}/{route}",
            json={"zotero_key": key, "decision": decision,
                  "reason": reason, "notes": "", "tags": None},
            headers=cls._auth(name))
        assert resp.status_code == 200, resp.text

    # ------------------------------------------------------------------
    @contextmanager
    def _paused(self):
        set_stage_modes(self.user_db["ospdowner"], "paused")
        try:
            yield
        finally:
            set_stage_modes(self.user_db["ospdowner"], "all")

    def _session_url(self):
        return f"/api/tasks/{self.task_id}/screening-arbitrations/session"

    def _open(self, stage="stage1", name="ospdowner"):
        return self.client.get(self._session_url(), params={"stage": stage},
                               headers=self._auth(name))

    def _open_ok(self, stage="stage1", name="ospdowner"):
        resp = self._open(stage, name)
        self.assertEqual(resp.status_code, 200, resp.text)
        return resp.json()

    def _decide(self, key, decision="include", reason="",
                stage="stage1", name="ospdowner"):
        resp = self.client.post(
            self._session_url() + "/item",
            json={"stage": stage, "zotero_key": key,
                  "decision": decision, "reason": reason},
            headers=self._auth(name))
        assert resp.status_code == 200, resp.text
        return resp

    def _finish(self, stage="stage1", name="ospdowner"):
        return self.client.post(self._session_url() + "/finish",
                                json={"stage": stage},
                                headers=self._auth(name))

    def _done(self):
        from custom_backend import task_writes

        return task_writes.state_of(self.task_id).done

    def _progress_bytes(self):
        resp = self.client.get(f"/api/tasks/{self.task_id}/team-progress",
                               headers=self._auth("ospdowner"))
        self.assertEqual(resp.status_code, 200, resp.text)
        return resp.content

    # ------------------------------------------------------------------
    def test_a_in_progress_idle_open_still_counts_as_a_write(self):
        """The legacy path still refreshes the session even if nothing changed."""
        from coscreen import runtime_switches

        with self._paused():
            body = self._open_ok()
        report = body["workflow"]
        self.assertEqual(report["sealed"], [])
        self.assertEqual(report["pending"], {})
        self.assertIsNone(report["error"])
        self.assertIsNone(report["unavailable"])
        self.assertEqual(body["status"], "open")
        before = self._done()
        with self._paused(), mock.patch.object(
                runtime_switches, "ARBITRATION_OPEN_UNCHANGED", False, create=True):
            self._open_ok()
        self.assertEqual(self._done(), before + 1)

    def test_aa_reopening_the_same_queue_changes_neither_rows_nor_ledger(self):
        with self._paused(), closing(sqlite3.connect(self.collab_path)) as conn:
            self._open_ok()
            with conn:
                conn.execute("UPDATE arbitration_session SET updated_at='2001-01-01T00:00:00Z'")
            before = self._done()
            stamp = conn.execute("PRAGMA data_version").fetchone()
            first = self._open()
            self.assertEqual(first.status_code, 200, first.text)
            self.assertEqual(first.json()["updated_at"], "2001-01-01T00:00:00Z")
            self.assertEqual(self._open().content, first.content)
            self.assertEqual(conn.execute("PRAGMA data_version").fetchone(), stamp)
            self.assertEqual(self._done(), before)
            self.assertNotIn("unchanged", first.json())

    def test_ab_replacing_different_queue_data_counts_as_a_write(self):
        with self._paused(), closing(sqlite3.connect(self.collab_path)) as conn:
            self._open_ok()
            def snapshot():
                return conn.execute(
                    "SELECT summary_json, zotero_key, metadata_json, votes_json "
                    "FROM arbitration_session JOIN arbitration_decision "
                    "USING (task_id, stage, arbitrator_id) ORDER BY zotero_key"
                ).fetchall()

            for name, change in (
                ("summary", lambda: conn.execute("UPDATE arbitration_session SET summary_json='{}'")),
                ("metadata", lambda: conn.execute(
                    "UPDATE arbitration_decision SET metadata_json='{}' WHERE zotero_key='OSPD1'")),
                ("votes", lambda: conn.execute(
                    "UPDATE arbitration_decision SET votes_json='[]' WHERE zotero_key='OSPD2'")),
                ("replaced", lambda: conn.execute(
                    "UPDATE arbitration_decision SET zotero_key='obsolete' WHERE zotero_key='OSPD3'")),
                ("missing", lambda: conn.execute(
                    "DELETE FROM arbitration_decision WHERE zotero_key='OSPD4'")),
            ):
                with self.subTest(change=name):
                    expected = snapshot()
                    with conn:
                        self.assertEqual(change().rowcount, 1)
                    before = self._done()
                    self._open_ok()
                    self.assertEqual(snapshot(), expected)
                    self.assertEqual(self._done(), before + 1)
                    self._open_ok()
                    self.assertEqual(self._done(), before + 1)

    def test_ac_personal_session_returns_the_same_bytes_without_writing(self):
        from coscreen import db, review_workflow, runtime_switches, task_collaboration, tasks

        auth = self._auth("ospdowner")
        task = self.client.post("/api/tasks", json={"name": "personal-" + uuid.uuid4().hex[:8]},
                                headers=auth).json()["task_id"]
        info = tasks.find_task(task, self.main_mod.DATA_DIR)
        for name, choice in (("ospdowner", "include"), ("reader", "exclude")):
            path = info.dir / (name + ".db")
            db.init_db(path)
            review_workflow.migrate(path)
            with closing(sqlite3.connect(path)) as conn, conn:
                conn.execute(_INSERT_ARTICLE, (KEY_A, "Conflict", 0))
            db.save_decision(path, KEY_A, choice, exclusion_reason="Scope" if choice == "exclude" else "",
                             notes="")
            set_stage_modes(path, "paused")

        def read():
            response = self.client.get(f"/api/tasks/{task}/screening-arbitrations/session", headers=auth)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertNotIn("workflow", response.json())
            self.assertEqual(response.json()["summary"]["total"], 1)
            return response.content

        with mock.patch.object(runtime_switches, "ARBITRATION_OPEN_UNCHANGED", False, create=True):
            expected = read()
        with closing(sqlite3.connect(task_collaboration.shared_store_path(info.dir))) as conn:
            stamp = conn.execute("PRAGMA data_version").fetchone()
            self.assertEqual(read(), expected)
            self.assertEqual(read(), expected)
            self.assertEqual(conn.execute("PRAGMA data_version").fetchone(), stamp)

    def test_ad_unchanged_open_switch_follows_the_master(self):
        import runpy
        from coscreen import runtime_switches

        name = "ARBITRATION_OPEN_UNCHANGED"
        for master, individual, expected in [("", "", True), ("off", "on", False), ("", "off", False)]:
            with self.subTest(master=master, individual=individual), mock.patch.dict(
                    os.environ, {"REVIEWFLOW_FAST_PATHS": master, "REVIEWFLOW_" + name: individual}):
                self.assertEqual(runpy.run_path(runtime_switches.__file__)[name], expected)

    def test_b_session_finish_seals_and_counts_as_a_write(self):
        """A real seal (decide all + finish) advances the ledger as before."""
        with self._paused():
            self._open_ok()
            for key, decision, reason in ((KEY_A, "include", ""),
                                          (KEY_B, "exclude", "Not relevant"),
                                          (KEY_C, "include", ""),
                                          (KEY_D, "exclude", "Outside scope")):
                self.assertEqual(
                    self._decide(key, decision, reason=reason).status_code, 200)
            before = self._done()
            finished = self._finish()
        self.assertEqual(finished.status_code, 200, finished.text)
        self.assertEqual(sorted(finished.json()["workflow"]["sealed"]),
                         sorted((KEY_A, KEY_B, KEY_C, KEY_D)))
        self.assertGreater(self._done(), before)

    def test_c_frozen_reopen_does_not_advance_the_write_ledger(self):
        """Frozen completed session, nothing to seal: the open is a read."""
        with self._paused():
            frozen = self._open_ok()
        self.assertEqual(frozen["status"], "completed")
        before = self._done()
        with self._paused():
            self._open_ok()
        self.assertEqual(self._done(), before)

    def test_d_switch_off_counts_the_frozen_reopen_as_before(self):
        from coscreen import runtime_switches

        before = self._done()
        with mock.patch.object(runtime_switches,
                               "ARBITRATION_FROZEN_OPEN_UNTOUCHED", False):
            with self._paused():
                frozen = self._open_ok()
        self.assertEqual(frozen["status"], "completed")
        self.assertEqual(self._done(), before + 1)

    def test_e_frozen_reopen_answer_is_byte_identical_across_the_switch(self):
        from coscreen import runtime_switches

        with self._paused():
            self._open_ok()      # settle the frozen path after test_d's open
            on = self._open()
        self.assertEqual(on.status_code, 200, on.text)
        with mock.patch.object(runtime_switches,
                               "ARBITRATION_FROZEN_OPEN_UNTOUCHED", False):
            with self._paused():
                off = self._open()
        self.assertEqual(off.status_code, 200, off.text)
        self.assertEqual(on.content, off.content)

    def test_f_team_progress_answer_is_byte_identical_across_the_switch(self):
        from coscreen import runtime_switches

        baseline = self._progress_bytes()      # computed and remembered
        # Switch off: the frozen reopen counts as a write, the next progress
        # read recomputes - and must answer exactly what was remembered.
        with mock.patch.object(runtime_switches,
                               "ARBITRATION_FROZEN_OPEN_UNTOUCHED", False):
            with self._paused():
                self._open_ok()
        self.assertEqual(self._progress_bytes(), baseline)
        # Switch on: the frozen reopen is not a write, the remembered answer
        # is served without a recompute - same bytes either way.
        with self._paused():
            self._open_ok()
        self.assertEqual(self._progress_bytes(), baseline)

    def test_g_frozen_reopen_keeps_team_progress_on_the_remembered_path(self):
        """After a frozen reopen the next progress read must not recompute."""
        from custom_backend import team_progress

        baseline = self._progress_bytes()
        calls = []
        original = team_progress._count_domains

        def counted(*args, **kwargs):
            calls.append(True)
            return original(*args, **kwargs)

        with self._paused():
            self._open_ok()      # frozen reopen, switch on: not a write
        with mock.patch.object(team_progress, "_count_domains", counted):
            self.assertEqual(self._progress_bytes(), baseline)
        self.assertEqual(calls, [])   # served remembered: no recompute happened


if __name__ == "__main__":
    unittest.main()
