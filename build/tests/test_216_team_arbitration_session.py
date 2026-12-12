"""Team arbitration through the page's blind-session protocol (real routes).

The former team-only session routes (GET/POST ``team-arbitration/session*``)
were removed: the page only ever called ``screening-arbitrations/session``.
These tests now drive the **page protocol** over the same real team fixture
(real HTTP via TestClient, real roster + create_task protocol registration +
P04 ledger + F1 facts + F2 registry with true source tokens — zero mocks on
the request path). The sealing itself runs through the page exit
(``seal_page_decisions`` -> ``run_team_arbitration_seal`` ->
``run_team_arbitration_finish``), so the collab-store artifacts (generic
record, attestation, adjudicated F1 seal, session row, receipt) are checked
exactly as before. Product imports are deferred to setUpClass (loadable
under ``python -I -B``).

Module-level fixture constants are shared with
``test_216_pkg_e_blind_payload.py`` (imported, not subclassed).
"""
from __future__ import annotations

import importlib
import json
import os
import sqlite3
import unittest
import uuid
from contextlib import closing, contextmanager

KEY_A = "KEY1"   # item A: decided first; reveal then finalized checks
KEY_B = "KEY2"   # item B: sealed together with C and D
KEY_C = "KEY3"   # item C: votes-changed requeue carrier; stage2 later
KEY_D = "KEY4"   # item D: sealed together with B and C
_UPSERT_LIBRARY = (
    "INSERT INTO team_vote_revision_meta (singleton, format_version,"
    " library_id, seeded_stage1, seeded_stage2, advances)"
    " VALUES (1, 2, ?, 0, 0, 0) ON CONFLICT(singleton) DO UPDATE SET"
    " library_id=excluded.library_id")
_INSERT_ARTICLE = (
    "INSERT INTO articles (zotero_key, title, is_duplicate_of, import_order)"
    " VALUES (?, ?, NULL, ?)")
_LATCH = "UPDATE workflow_state SET team_latched=1 WHERE singleton=1"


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
    """Set every workflow stage mode on the owner library.

    The page session's double-blind gate reads the owner library's
    ``workflow_state``; member voting refuses writes on paused stages, so
    the pause window must only span the page-session requests (open/decide/
    reveal/finish), exactly like the real page flow.
    """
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


class TeamArbitrationSessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient
        from custom_backend import auth as auth_mod
        from custom_backend import main as main_mod

        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.main_mod = main_mod
        cls.users = {}
        for name in ("p19owner", "p19screenerA", "p19screenerB", "p19screenerC"):
            user = auth_mod.create_user(name, "P19-Team-Arb-2026")
            cls.users[name] = {
                "user_id": user["id"], "username": user["username"],
                "token": auth_mod.create_access_token(user["id"], user["username"])}
        cls._team_task()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    @classmethod
    def _auth(cls, name):
        return {"Authorization": "Bearer " + cls.users[name]["token"]}

    @classmethod
    def _team_task(cls):
        """真实建队（P16/P18 夹具配方）+ 四键 stage1 冲突种子。"""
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

        owner = cls.users["p19owner"]
        owner_uid = owner["user_id"]
        cls.task_id = cls.client.post(
            "/api/tasks", json={"name": "p19-team-arb-" + uuid.uuid4().hex[:8]},
            headers=cls._auth("p19owner")).json()["task_id"]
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
                       for name, u in cls.users.items()
                       if name != "p19screenerC"}
        for name in ("p19screenerA", "p19screenerB"):
            uid = cls.users[name]["user_id"]
            collab.grant_role(cls.collab_path, actor_user_id=owner_uid,
                              user_id=uid, role="coder", task_id=cls.task_id)
            collab.set_business_role(
                cls.collab_path, actor_user_id=owner_uid, user_id=uid,
                business_role="coder", task_id=cls.task_id)
        articles = [(k, f"P19 {k}", i)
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
                if name != "p19owner":
                    conn.execute(_UPSERT_LIBRARY, ("%032x" % uid,))
                conn.executemany(_INSERT_ARTICLE, articles)
                if name == "p19owner":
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
        # 仲裁载体在 collab 库上预备好，finish 前的计数断言才能读到空表。
        screening_arbitration.prepare_arbitration_attestation_storage(
            cls.collab_path)
        importlib.import_module(
            "coscreen.arbitration_session").prepare_team_session_storage(
                str(cls.collab_path))
        for name in ("p19screenerA", "p19screenerB"):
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
                    registration_id=f"reg-p19-{name}")
                writer.commit()
            finally:
                _close_quietly(writer)
        # stage1 冲突种子：A include / B exclude（四键全部冲突）。
        for key in (KEY_A, KEY_B, KEY_C, KEY_D):
            cls._vote("p19screenerA", key, "include")
            cls._vote("p19screenerB", key, "exclude")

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
    # helpers（页面在用的逐条盲裁决会话）
    # ------------------------------------------------------------------
    @contextmanager
    def _paused(self):
        """The page session's double-blind window (all stages paused)."""
        set_stage_modes(self.user_db["p19owner"], "paused")
        try:
            yield
        finally:
            set_stage_modes(self.user_db["p19owner"], "all")

    def _session_url(self, stage_path=""):
        return (f"/api/tasks/{self.task_id}/screening-arbitrations/session"
                + stage_path)

    def _open(self, stage="stage1", name="p19owner"):
        return self.client.get(self._session_url(), params={"stage": stage},
                               headers=self._auth(name))

    def _open_ok(self, stage="stage1", name="p19owner"):
        resp = self._open(stage, name)
        self.assertEqual(resp.status_code, 200, resp.text)
        return resp.json()

    def _decide(self, key, decision="include", reason="",
                stage="stage1", name="p19owner"):
        return self.client.post(
            self._session_url() + "/item",
            json={"stage": stage, "zotero_key": key,
                  "decision": decision, "reason": reason},
            headers=self._auth(name))

    def _finish(self, stage="stage1", name="p19owner"):
        return self.client.post(self._session_url() + "/finish",
                                json={"stage": stage},
                                headers=self._auth(name))

    def _collab_row(self, sql, args=()):
        with closing(sqlite3.connect(str(self.collab_path))) as conn:
            return conn.execute(sql, args).fetchone()

    def _collab_count(self, table):
        return self._collab_row(f"SELECT COUNT(*) FROM {table}")[0]  # noqa: S608

    def _error_code(self, resp):
        detail = resp.json().get("detail")
        if isinstance(detail, dict):
            return detail.get("error_code") or detail.get("code") or ""
        return detail or ""

    # ------------------------------------------------------------------
    # 1. 队列零泄露；先判后示；finish 补签五个工件；已生效条目不可再裁
    # ------------------------------------------------------------------
    def test_a_open_decide_finish_seals_effectively(self):
        with self._paused():
            opened = self._open_ok()
            self.assertEqual(opened["stage"], "stage1")
            dumped = json.dumps(opened)
            self.assertNotIn("screeners", dumped)
            for name in ("p19screenerA", "p19screenerB"):
                self.assertNotIn(name, dumped)
            self.assertNotIn("decision_", dumped)
            self.assertEqual(
                sorted(item["zotero_key"] for item in opened["items"]),
                sorted((KEY_A, KEY_B, KEY_C, KEY_D)))
            for item in opened["items"]:
                self.assertEqual(item["status"], "pending")
                self.assertNotIn("decision", item)

            # 先判后示：未裁决键的 reveal 一律结构化 409，不带任何人票。
            not_ready = self.client.get(
                self._session_url() + "/reveal",
                params={"stage": "stage1", "zotero_key": KEY_A},
                headers=self._auth("p19owner"))
            self.assertEqual(not_ready.status_code, 409, not_ready.text)
            self.assertEqual(self._error_code(not_ready),
                             "arbitration_session_reveal_not_ready")
            self.assertNotIn("screeners", not_ready.json())

            decided = self._decide(KEY_A, "include")
            self.assertEqual(decided.status_code, 200, decided.text)
            reveal = decided.json()["reveal"]
            self.assertEqual(reveal["zotero_key"], KEY_A)
            self.assertEqual(len(reveal["screeners"]), 2)
            by_name = {entry["name"]: entry for entry in reveal["screeners"]}
            self.assertEqual(
                {entry["decision"] for entry in reveal["screeners"]},
                {"include", "exclude"})
            self.assertIn("reason", by_name["p19screenerA"])
            # GET reveal：已裁决键返回本键结论+人票。
            shown = self.client.get(
                self._session_url() + "/reveal",
                params={"stage": "stage1", "zotero_key": KEY_A},
                headers=self._auth("p19owner"))
            self.assertEqual(shown.status_code, 200, shown.text)
            self.assertEqual(len(shown.json()["screeners"]), 2)

            # finish 要求全会话一起：只判一条时明确拒绝（结构化 409）。
            unfinished = self._finish()
            self.assertEqual(unfinished.status_code, 409, unfinished.text)
            self.assertEqual(self._error_code(unfinished),
                             "arbitration_session_incomplete")
            records_before = self._collab_count("screening_arbitrations")
            receipts_before = self._collab_count("team_flow_receipts")
            # 判完剩余三条再 finish：补签把已判条目送进团队流程（五工件）。
            # （r18 两道闸在页面协议同样生效：exclude 必须附理由。）
            for key, decision, reason in ((KEY_B, "exclude", "Not relevant"),
                                          (KEY_C, "include", ""),
                                          (KEY_D, "exclude", "Outside scope")):
                self.assertEqual(
                    self._decide(key, decision, reason=reason).status_code, 200)
            finished = self._finish()
        self.assertEqual(finished.status_code, 200, finished.text)
        body = finished.json()
        self.assertEqual(sorted(body["workflow"]["sealed"]),
                         sorted((KEY_A, KEY_B, KEY_C, KEY_D)))
        self.assertEqual(body["workflow"]["pending"], {})
        self.assertFalse(body.get("already_completed", False))
        record_id = int(body["record"]["id"])
        # 五工件事实核验（同一 collab 库）：generic 记录、attestation、
        # 每键一枚 adjudicated F1 seal（origin collab、trigger arbitration）、
        # 会话行 completed 且钉着 record/attestation、补签回执恰好一枚。
        self.assertIsNotNone(self._collab_row(
            "SELECT id FROM screening_arbitrations WHERE id=?", (record_id,)))
        session = self._collab_row(
            "SELECT status, record_id, attestation_id"
            " FROM team_arbitration_session ORDER BY rowid DESC LIMIT 1")
        self.assertEqual(session[0], "completed")
        self.assertIsNotNone(session[1])
        self.assertIsNotNone(session[2])
        for key in (KEY_A, KEY_B, KEY_C, KEY_D):
            seal = self._collab_row(
                "SELECT kind, origin, payload_json FROM team_terminal_seals"
                " WHERE task_instance_id=? AND stage=? AND item_key=?",
                (self.instance_id, "stage1", key))
            self.assertIsNotNone(seal, key)
            self.assertEqual((seal[0], seal[1]), ("adjudicated", "collab"))
            self.assertEqual(json.loads(seal[2])["trigger"], "arbitration")
        self.assertEqual(self._collab_count("team_flow_receipts"),
                         receipts_before + 1)
        self.assertEqual(self._collab_count("screening_arbitrations"),
                         records_before + 2)

        with self._paused():
            # 已生效条目不可再裁（结构化 409），也不再进队列。
            again = self._decide(KEY_A, "exclude")
            self.assertEqual(again.status_code, 409, again.text)
            self.assertEqual(self._error_code(again),
                             "arbitration_item_finalized")
            reopened = self._open_ok()
        # The page session keeps the items this arbitrator decided, each marked finalized;
        # an item that another arbitrator brought into effect is left out of the queue.
        self.assertEqual(sorted(item["zotero_key"] for item in reopened["items"]),
                         sorted((KEY_A, KEY_B, KEY_C, KEY_D)))
        for item in reopened["items"]:
            self.assertEqual(item["status"], "decided", item)
            self.assertIs(item["finalized"], True, item)

    # ------------------------------------------------------------------
    # 2. 票面变化：finish 拒绝且零落盘；重新裁决后照常生效（stage2）
    # ------------------------------------------------------------------
    def test_b_votes_changed_finish_requeues_without_persisting(self):
        # 上面已把 stage1 全部生效 → fulltext 链开闸；stage2 另起一场。
        for name, decision in (("p19screenerA", "include"),
                               ("p19screenerB", "exclude")):
            self._vote(name, KEY_C, decision, stage="stage2")
        with self._paused():
            opened = self._open_ok(stage="stage2")
            self.assertEqual([item["zotero_key"] for item in opened["items"]],
                             [KEY_C])
            self.assertEqual(self._decide(KEY_C, "include", stage="stage2")
                             .status_code, 200)
        # 裁决之后票面变化（同值重投、理由变了）：finish 拒绝、零落盘。
        self._vote("p19screenerA", KEY_C, "include", reason="changed mind",
                   stage="stage2")
        with self._paused():
            records_before = self._collab_count("screening_arbitrations")
            seals_before = self._collab_count("team_terminal_seals")
            receipts_before = self._collab_count("team_flow_receipts")
            stale = self._finish(stage="stage2")
            # zero persistence: re-read the counts right after the refused
            # finish (the retry below must not blur this check).
            self.assertEqual(self._collab_count("screening_arbitrations"),
                             records_before)
            self.assertEqual(self._collab_count("team_terminal_seals"),
                             seals_before)
            self.assertEqual(self._collab_count("team_flow_receipts"),
                             receipts_before)
            reopened = self._open_ok(stage="stage2")
            item = reopened["items"][0]
            self.assertEqual(item["zotero_key"], KEY_C)
            self.assertEqual(item["status"], "pending")
            self.assertEqual(self._decide(KEY_C, "include", stage="stage2")
                             .status_code, 200)
            finished = self._finish(stage="stage2")
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertEqual(self._error_code(stale), "arbitration_votes_changed")
        self.assertEqual(finished.status_code, 200, finished.text)
        self.assertEqual(finished.json()["workflow"]["sealed"], [KEY_C])
        self.assertEqual(self._collab_count("screening_arbitrations"),
                         records_before + 2)
        self.assertEqual(self._collab_count("team_flow_receipts"),
                         receipts_before + 1)
        seal = self._collab_row(
            "SELECT kind, origin, payload_json FROM team_terminal_seals"
            " WHERE task_instance_id=? AND stage=? AND item_key=?",
            (self.instance_id, "stage2", KEY_C))
        self.assertIsNotNone(seal)
        self.assertEqual((seal[0], seal[1]), ("adjudicated", "collab"))

    # ------------------------------------------------------------------
    # 3. 桌面模式：页面会话维持 server-only
    # ------------------------------------------------------------------
    def test_c_desktop_mode_returns_404(self):
        previous = os.environ.get("REVIEWFLOW_MODE")
        os.environ["REVIEWFLOW_MODE"] = "desktop"
        try:
            with self._paused():
                legacy = self._open()
                self.assertEqual(legacy.status_code, 404, legacy.text)
                decided = self._decide(KEY_A, "include")
                self.assertEqual(decided.status_code, 404, decided.text)
        finally:
            if previous is None:
                os.environ.pop("REVIEWFLOW_MODE", None)
            else:
                os.environ["REVIEWFLOW_MODE"] = previous


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
