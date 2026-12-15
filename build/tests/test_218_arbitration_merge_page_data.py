"""Backend data the merge arbitration page needs (2.1.8).

Real routes of real team tasks (built the way test_218_arbitration_list_data.py
builds them), with the switch ARBITRATION_MERGE_PAGE_DATA on unless a test says
otherwise:

1. rows whose arbitration is already in effect are marked in the merge table of
   both the server load and the upload merge (`finalized`, and
   `finalized_decision` with the effective conclusion), with the same keys as
   the per-item session answer marks; rows not in effect say so and carry no
   conclusion; an upload without a task (the old shape) carries neither key;
2. two identical decision packages are refused in all five places the refusal
   can surface with a structured 400 (`error_code`, `message_key`, `params`
   carrying the two labels, the sentence itself unchanged); with the switch
   off every refusal is the one-sentence body it was;
3. GET .../screening-arbitrations/readiness answers, read-only, what the
   arbitration needs: the workflow registered, at least two required screeners,
   every stage paused, conflicts waiting; a stranger is refused, a personal
   task and desktop mode answer the way the family does, and with the switch
   off the endpoint answers unavailable (404);
4. arbitrations already in effect do not count as waiting: the readiness
   answer carries the conflicts as three numbers (`count` still waiting,
   `vote_conflicts` in total, `in_effect` settled), says `no_conflicts` when
   nothing waits anymore, and a seal outside the conflict keys never drags
   the count under zero;
5. with the switch off the merge answers are what they were: the same request
   under both settings differs by the new keys and nothing else (byte for
   byte).

Run: pytest build/tests/test_218_arbitration_merge_page_data.py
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

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# The environment is set before anything of the product is imported; every test
# works on tasks it creates itself inside this data directory.
fixture = tempfile.TemporaryDirectory(prefix="rf_218_arb_merge_")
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
MEMBERS = ("a218mowner", "a218ma", "a218mb", "a218mr2", "a218mx")
OWNER, A, B, R2, X = MEMBERS
KEYS = [f"M{i:02d}" for i in range(1, 7)]
SESSION = "/screening-arbitrations/session"
READY = "/screening-arbitrations/readiness"
PACKAGE_TEXT = "的决策包内容相同；请检查是否重复导入"
CAPTURE_DIR = os.environ.get("RF_ARBITRATION_CAPTURE_DIR")


def dumps(payload) -> bytes:
    """The bytes the server sends for this payload."""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def without_finalized(payload: dict) -> dict:
    """The merge payload as it was before the marking, field by field."""
    copied = json.loads(json.dumps(payload))
    for row in copied.get("merged") or []:
        row.pop("finalized", None)
        row.pop("finalized_decision", None)
    return copied


def identical_csv(keys) -> bytes:
    """A decision CSV two reviewers may share (the same file twice)."""
    lines = ["zotero_key,decision,exclusion_reason,notes,tags,screened_at"]
    for key in keys:
        lines.append(f"{key},include,,note {key},tag-a,{key}")
    return ("\n".join(lines) + "\n").encode("utf-8")


def package_csv(prefix, keys) -> bytes:
    """A decision CSV of one reviewer: mixed conclusions, own notes and tags."""
    lines = ["zotero_key,decision,exclusion_reason,notes,tags,screened_at"]
    for index, key in enumerate(keys):
        decision = "include" if index % 2 == 0 else "exclude"
        reason = "" if decision == "include" else f"why-{prefix}-{key}"
        lines.append(f"{key},{decision},{reason},note-{prefix}-{key},{prefix},{key}")
    return ("\n".join(lines) + "\n").encode("utf-8")


class ArbitrationMergePageDataTests(unittest.TestCase):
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
            user = auth_mod.create_user(name, "A218-Merge-Page-2026")
            cls.users[name] = {
                "user_id": user["id"], "username": user["username"],
                "token": auth_mod.create_access_token(user["id"], user["username"]),
            }
        cls.switches = importlib.import_module("coscreen.runtime_switches")
        cls.session_api = importlib.import_module("custom_backend.arbitration_session_api")
        cls.db = importlib.import_module("coscreen.db")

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
    # team building (the recipe of test_218_arbitration_list_data.py)
    # ------------------------------------------------------------------

    @classmethod
    def _build_team(cls, label, keys, coders=(A, B), *, arbitrators=(),
                    libraries=(), team=True):
        collab = importlib.import_module("coscreen.task_collaboration")
        cdb = importlib.import_module("coscreen.db")
        wf = importlib.import_module("coscreen.review_workflow")
        tasks = importlib.import_module("coscreen.tasks")
        tf = importlib.import_module("coscreen.team_terminal_facts")
        tr = importlib.import_module("coscreen.team_terminal_registry")
        receipts = importlib.import_module("coscreen.team_flow_receipts")
        coding_evidence = importlib.import_module("coscreen.coding_evidence")
        arbitration = importlib.import_module("coscreen.screening_arbitration")
        session = importlib.import_module("coscreen.arbitration_session")

        owner = cls.users[OWNER]
        owner_uid = owner["user_id"]
        task_id = cls.client.post(
            "/api/tasks", json={"name": f"a218m-{label}-" + uuid.uuid4().hex[:8]},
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
        cls.user_db[label] = {
            OWNER: task_dir / f"{tasks.slugify_screener(owner['username'])}.db"}
        cls.user_db[label].update({
            name: task_dir / f"{tasks.slugify_screener(cls.users[name]['username'])}.db"
            for name in tuple(libraries) + tuple(coders) + tuple(arbitrators)})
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
        articles = [(key, f"A218M {key}", f"Zhong San {key}", "journalArticle",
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
            token = importlib.import_module(
                "custom_backend.team_source_lifecycle").make_source_identity(
                task_dir=task_dir, source_path=cls.user_db[label][name],
                source_user_id=uid, source_library_id=library)
            conn = sqlite3.connect(str(collab_path), timeout=15)
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN IMMEDIATE")
            try:
                tr.register_source_on(
                    conn, task_instance_id=instance_id, source_user_id=uid,
                    source_library_id=library, source_path_identity=token,
                    registration_id=f"reg-a218m-{label}-{name}")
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

    # ------------------------------------------------------------------
    # actions
    # ------------------------------------------------------------------

    def _vote(self, label, name, key, decision, *, reason=""):
        route = "decisions"
        resp = self.client.post(
            f"{self._api(label)}/{route}",
            json={"zotero_key": key, "decision": decision, "reason": reason,
                  "notes": f"note-{name}-{key}", "tags": f"tag-{name}"},
            headers=self._auth(name))
        self.assertEqual(resp.status_code, 200, (name, key, resp.text[:300]))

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

    def _switch(self, on: bool):
        return mock.patch.object(self.switches, "ARBITRATION_MERGE_PAGE_DATA", on)

    def _conflict_team(self, label, keys=KEYS, paused=True, coders=(A, B),
                       arbitrators=()):
        """Every key is a conflict: one member includes, the other excludes."""
        if label in self.built:
            return
        self.built.add(label)
        self._build_team(label, keys, coders, arbitrators=arbitrators)
        for key in keys:
            for name in coders[:2]:
                decision = "include" if name == A else "exclude"
                reason = "" if decision == "include" else f"why-{key}"
                self._vote(label, name, key, decision, reason=reason)
        if paused:
            self._set_modes(label, {"screen": "paused", "fulltext": "paused",
                                    "coding": "paused"})

    def _agree_team(self, label, keys=KEYS):
        """Two members, same conclusion on every key: nothing left to arbitrate."""
        if label in self.built:
            return
        self.built.add(label)
        self._build_team(label, keys)
        for key in keys:
            self._vote(label, A, key, "include")
            self._vote(label, B, key, "include")
        self._set_modes(label, {"screen": "paused", "fulltext": "paused",
                                "coding": "paused"})

    def _identical_team(self, label, keys=("I1", "I2")):
        """Two screeners whose packages are exactly alike (same six columns)."""
        if label in self.built:
            return
        self.built.add(label)
        self._build_team(label, list(keys))
        first = self.user_db[label][A]
        for key in keys:
            self.db.save_decision(first, key, "include", "", f"note {key}", "tag-a")
        conn = sqlite3.connect(str(first), timeout=15)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT zotero_key, decision, exclusion_reason, notes, tags, screened_at"
            " FROM decisions ORDER BY zotero_key").fetchall()
        conn.close()
        second = self.user_db[label][B]
        for row in rows:
            self.db.save_decision(second, str(row["zotero_key"]), str(row["decision"]),
                                  str(row["exclusion_reason"]), str(row["notes"]),
                                  str(row["tags"]))
            with closing(sqlite3.connect(str(second), timeout=15)) as conn:
                conn.execute("UPDATE decisions SET screened_at=? WHERE zotero_key=?",
                             (str(row["screened_at"]), str(row["zotero_key"])))
                conn.commit()
        self._set_modes(label, {"screen": "paused", "fulltext": "paused",
                                "coding": "paused"})

    def _personal_task(self, label, keys=KEYS[:3]):
        """A personal task: two libraries disagree, nobody holds a team role."""
        if label in self.built:
            return
        self.built.add(label)
        self._build_team(label, keys, coders=(), libraries=(X, A), team=False)
        for name, decision in ((X, "include"), (A, "exclude")):
            for key in keys:
                self.db.save_decision(self.user_db[label][name], key, decision, "", "", "")

    def _merge(self, label, *, who=OWNER, expect=200, stage="stage1", name=None):
        resp = self.client.get(f"{self._api(label)}/screening-arbitrations/server-merge",
                               params={"stage": stage}, headers=self._auth(who))
        self.assertEqual(resp.status_code, expect, resp.text[:400])
        if name:
            self._record(name, resp)
        return resp

    def _upload_merge(self, *, files=None, expect=200, task_label=None, stage=None):
        if files is None:
            files = [("alice.csv", package_csv("alice", KEYS)),
                     ("bob.csv", package_csv("bob", KEYS))]
        form = [("files", (name, content, "text/csv")) for name, content in files]
        params = {}
        if task_label:
            params["task_id"] = self.task_id[task_label]
        if stage:
            params["stage"] = stage
        resp = self.client.post("/api/merge/decisions", files=form,
                                params=params, headers=self._auth(OWNER))
        self.assertEqual(resp.status_code, expect, resp.text[:400])
        return resp

    def _server_save(self, label, resolutions, *, expect=201, stage="stage1"):
        resp = self.client.post(
            f"{self._api(label)}/screening-arbitrations/server-save",
            json={"stage": stage, "resolutions": resolutions, "server_source": True},
            headers=self._auth(OWNER))
        self.assertEqual(resp.status_code, expect, resp.text[:400])
        return resp

    def _record(self, name, response):
        if CAPTURE_DIR:
            with open(os.path.join(CAPTURE_DIR, f"{name}.json"), "wb") as handle:
                handle.write(response.content)

    # ------------------------------------------------------------------
    # 1. rows whose arbitration is in effect are marked in the merge table
    # ------------------------------------------------------------------

    def test_01_rows_in_effect_are_marked_in_both_merge_answers(self):
        label = "mark"
        self._conflict_team(label)
        # The owner settles one row through the merge page's own save.
        self._server_save(label, [{"zotero_key": KEYS[0], "decision": "include"}])
        with self._switch(True):
            rows = self._merge(label).json()["merged"]
            by_key = {row["zotero_key"]: row for row in rows}
            self.assertTrue(by_key[KEYS[0]]["finalized"])
            self.assertEqual(by_key[KEYS[0]]["finalized_decision"], "include")
            for key in self.keys[label][1:]:
                self.assertFalse(by_key[key]["finalized"])
                self.assertNotIn("finalized_decision", by_key[key])
            # The upload merge marks the same rows when the page says the task.
            uploaded = self._upload_merge(task_label=label, stage="stage1").json()
            marked = {row["zotero_key"]: row for row in uploaded["merged"]}
            self.assertTrue(marked[KEYS[0]]["finalized"])
            self.assertEqual(marked[KEYS[0]]["finalized_decision"], "include")
            self.assertFalse(marked[KEYS[1]]["finalized"])
            # The old upload shape (no task in the request) marks nothing.
            for row in self._upload_merge().json()["merged"]:
                self.assertNotIn("finalized", row)
                self.assertNotIn("finalized_decision", row)

    def test_02_merge_marks_the_same_keys_as_the_session_answer(self):
        label = "samekeys"
        self._conflict_team(label)
        base = self._api(label)
        opened = self.client.get(f"{base}{SESSION}", params={"stage": "stage1"},
                                 headers=self._auth(OWNER))
        self.assertEqual(opened.status_code, 200, opened.text[:400])
        for key in self.keys[label]:
            resp = self.client.post(f"{base}{SESSION}/item", json={
                "stage": "stage1", "zotero_key": key,
                "decision": "include", "reason": ""}, headers=self._auth(OWNER))
            self.assertEqual(resp.status_code, 200, (key, resp.text[:300]))
        finished = self.client.post(f"{base}{SESSION}/finish",
                                    json={"stage": "stage1"}, headers=self._auth(OWNER))
        self.assertEqual(finished.status_code, 200, finished.text[:400])
        session_keys = {item["zotero_key"] for item in finished.json().get("items") or []
                        if item.get("finalized")}
        rows = self._merge(label).json()["merged"]
        merge_keys = {row["zotero_key"] for row in rows if row.get("finalized")}
        self.assertEqual(session_keys, merge_keys)
        self.assertEqual(merge_keys, set(self.keys[label]))
        for row in rows:
            self.assertEqual(row["finalized_decision"], "include")

    def test_03_with_the_switch_off_the_answers_are_what_they_were(self):
        label = "swmerge"
        self._conflict_team(label)
        self._server_save(label, [{"zotero_key": KEYS[0], "decision": "include"}])
        with self._switch(True):
            on_merge = self._merge(label)
            on_upload = self._upload_merge(task_label=label, stage="stage1")
            plain = self._upload_merge()
        with self._switch(False):
            off_merge = self._merge(label)
            off_upload = self._upload_merge(task_label=label, stage="stage1")
        self.assertEqual(dumps(without_finalized(on_merge.json())), off_merge.content)
        self.assertEqual(dumps(without_finalized(on_upload.json())), off_upload.content)
        # The upload without a task is the old shape with the switch on already.
        self.assertEqual(plain.content, off_upload.content)

    # ------------------------------------------------------------------
    # 2. two identical decision packages
    # ------------------------------------------------------------------

    def _assert_structured_refusal(self, resp, labels):
        detail = resp.json()["detail"]
        self.assertEqual(detail["error_code"], "arbitration_packages_identical")
        self.assertEqual(detail["message_key"], "team.arbitration_packages_identical")
        self.assertEqual(sorted(detail["params"]["labels"]), sorted(labels))
        self.assertIn(PACKAGE_TEXT, detail["message"])
        self.assertIn(PACKAGE_TEXT, detail["details"])

    def test_04_identical_packages_are_refused_structured_in_five_places(self):
        label = "same"
        self._identical_team(label)
        labels = ["a218ma", "a218mb"]
        base = self._api(label)
        same = identical_csv(KEYS[:3])
        # The five places the refusal surfaces: the upload merge, the CSV
        # upload save, the server save, the server load, the session opening.
        with self._switch(True):
            refused = self._upload_merge(
                files=[("alice.csv", same), ("bob.csv", same)], expect=400)
            self._assert_structured_refusal(refused, ["alice", "bob"])
            upload = self.client.post(
                f"{base}/screening-arbitrations",
                data={"stage": "stage1", "resolutions": "[]"},
                files=[("files", ("one.csv", same, "text/csv")),
                       ("files", ("two.csv", same, "text/csv"))],
                headers=self._auth(OWNER))
            self.assertEqual(upload.status_code, 400, upload.text[:400])
            self._assert_structured_refusal(upload, ["one", "two"])
            self._assert_structured_refusal(self._merge(label, expect=400), labels)
            save = self.client.post(
                f"{base}/screening-arbitrations/server-save",
                json={"stage": "stage1", "resolutions": [], "server_source": True},
                headers=self._auth(OWNER))
            self.assertEqual(save.status_code, 400, save.text[:400])
            self._assert_structured_refusal(save, labels)
            opened = self.client.get(f"{base}{SESSION}", params={"stage": "stage1"},
                                     headers=self._auth(OWNER))
            self.assertEqual(opened.status_code, 400, opened.text[:400])
            self._assert_structured_refusal(opened, labels)
        # With the switch off every refusal is the plain sentence again.
        with self._switch(False):
            plain = [self._upload_merge(
                files=[("alice.csv", same), ("bob.csv", same)], expect=400),
                self._merge(label, expect=400),
                self.client.get(f"{base}{SESSION}", params={"stage": "stage1"},
                                headers=self._auth(OWNER))]
            for resp in plain:
                self.assertEqual(resp.status_code, 400)
                self.assertEqual(set(resp.json()), {"detail"})
                self.assertIn(PACKAGE_TEXT, resp.json()["detail"])

    # ------------------------------------------------------------------
    # 3. what the arbitration needs (read-only check)
    # ------------------------------------------------------------------

    def test_05_readiness_reports_what_is_there(self):
        label = "ready"
        self._conflict_team(label, KEYS[:4], arbitrators=(R2,))
        with self._switch(True):
            resp = self.client.get(f"{self._api(label)}{READY}", headers=self._auth(OWNER))
            self.assertEqual(resp.status_code, 200, resp.text[:300])
            data = resp.json()
        self.assertEqual(data["stage"], "stage1")
        self.assertTrue(data["ready"])
        self.assertEqual(data["missing"], [])
        self.assertTrue(data["registered"])
        self.assertTrue(data["required_screeners"]["ok"])
        self.assertEqual(data["required_screeners"]["count"], 2)
        self.assertTrue(data["screening"]["paused"])
        self.assertEqual(data["screening"]["not_paused_stages"], [])
        self.assertEqual(data["screening"]["who_can_pause"], "owner")
        self.assertTrue(data["screening"]["can_pause"])
        self.assertEqual(data["conflicts"]["count"], 4)
        # A second arbitrator sees the same, but cannot pause the stages.
        other = self.client.get(f"{self._api(label)}{READY}", headers=self._auth(R2))
        self.assertEqual(other.status_code, 200, other.text[:300])
        self.assertTrue(other.json()["ready"])
        self.assertFalse(other.json()["screening"]["can_pause"])
        # A stranger is refused.
        stranger = self.client.get(f"{self._api(label)}{READY}", headers=self._auth(X))
        self.assertEqual(stranger.status_code, 403, stranger.text[:300])

    def test_06_readiness_says_what_is_missing(self):
        with self._switch(True):
            # The workflow is not registered (checked the same way the seal does).
            label = "noreg"
            self._conflict_team(label, KEYS[:2])
            with mock.patch.object(self.session_api, "_instance_id_ro", return_value=""):
                data = self.client.get(f"{self._api(label)}{READY}",
                                       headers=self._auth(OWNER)).json()
            self.assertFalse(data["registered"])
            self.assertIn("task_not_registered", data["missing"])
            self.assertFalse(data["ready"])

            # One required screener is not enough: nothing can even be merged,
            # so the conflicts count reads zero next to the roster complaint.
            thin = "thin"
            self._conflict_team(thin, KEYS[:2], coders=(A,))
            data = self.client.get(f"{self._api(thin)}{READY}",
                                   headers=self._auth(OWNER)).json()
            self.assertFalse(data["required_screeners"]["ok"])
            self.assertEqual(data["required_screeners"]["count"], 1)
            self.assertIn("team_arbitration_roster_unavailable", data["missing"])
            self.assertEqual(data["conflicts"]["count"], 0)
            self.assertIn("no_conflicts", data["missing"])
            self.assertFalse(data["ready"])

            # Two stages are still running.
            running = "running"
            self._conflict_team(running, KEYS[:2], paused=False)
            self._set_modes(running, {"screen": "paused", "fulltext": "all",
                                      "coding": "all"})
            data = self.client.get(f"{self._api(running)}{READY}",
                                   headers=self._auth(OWNER)).json()
            self.assertFalse(data["screening"]["paused"])
            self.assertEqual(data["screening"]["not_paused_stages"],
                             ["fulltext", "coding"])
            self.assertTrue(data["screening"]["can_pause"])
            self.assertIn("arbitration_screening_not_paused", data["missing"])

            # Nothing left to arbitrate: both members agree everywhere.
            agree = "agree"
            self._agree_team(agree)
            data = self.client.get(f"{self._api(agree)}{READY}",
                                   headers=self._auth(OWNER)).json()
            self.assertEqual(data["conflicts"]["count"], 0)
            self.assertIn("no_conflicts", data["missing"])
            self.assertTrue(data["registered"])
            self.assertTrue(data["required_screeners"]["ok"])

    def test_07_the_readiness_check_writes_nothing(self):
        label = "ro"
        self._conflict_team(label, KEYS[:3])
        info = self._info(label)

        def snapshot():
            # The libraries themselves; SQLite's -wal/-shm sidecars move on
            # every read connection and are not part of the stored data.
            return {str(path): path.read_bytes()
                    for path in sorted(info.dir.rglob("*"))
                    if path.is_file() and path.suffix == ".db"}

        before = snapshot()
        with self._switch(True):
            resp = self.client.get(f"{self._api(label)}{READY}", headers=self._auth(OWNER))
        self.assertEqual(resp.status_code, 200, resp.text[:300])
        self.assertEqual(snapshot(), before)

    def test_08_personal_desktop_and_switch_off(self):
        label = "personal"
        self._personal_task(label)
        with self._switch(True):
            resp = self.client.get(f"{self._api(label)}{READY}", headers=self._auth(OWNER))
            self.assertEqual(resp.status_code, 200, resp.text[:300])
            data = resp.json()
            self.assertEqual(data["registered"], bool(self.instance_id[label]))
            self.assertEqual(data["required_screeners"]["count"], 0)
            if data["registered"]:
                self.assertIn("team_arbitration_roster_unavailable", data["missing"])
            else:
                self.assertIn("task_not_registered", data["missing"])
            self.assertFalse(data["ready"])
            self.assertEqual(data["conflicts"]["count"], len(self.keys[label]))
            # Desktop mode answers the way the family does: the door stays shut.
            with mock.patch.object(self.main_mod, "_server_mode", return_value=False):
                desktop = self.client.get(f"{self._api(label)}{READY}",
                                          headers=self._auth(OWNER))
            self.assertEqual(desktop.status_code, 404, desktop.text[:300])
        with self._switch(False):
            off = self.client.get(f"{self._api(label)}{READY}", headers=self._auth(OWNER))
            self.assertEqual(off.status_code, 404, off.text[:300])
            self.assertEqual(off.json()["detail"]["error_code"],
                             "arbitration_readiness_off")

    # ------------------------------------------------------------------
    # 4. arbitrations already in effect do not count as waiting
    # ------------------------------------------------------------------

    def test_09_readiness_does_not_count_arbitrations_in_effect(self):
        label = "allsealed"
        self._conflict_team(label, KEYS[:4], arbitrators=(R2,))
        self._server_save(label, [{"zotero_key": key, "decision": "include"}
                                  for key in self.keys[label]])
        with self._switch(True):
            data = self.client.get(f"{self._api(label)}{READY}",
                                   headers=self._auth(OWNER)).json()
        # Every conflict is settled and in effect: nothing is waiting, and the
        # answer says so in the same words as a team without any conflicts.
        self.assertFalse(data["ready"])
        self.assertIn("no_conflicts", data["missing"])
        self.assertEqual(data["conflicts"],
                         {"count": 0, "vote_conflicts": 4, "in_effect": 4})
        # The arbitrator reads the same numbers.
        other = self.client.get(f"{self._api(label)}{READY}", headers=self._auth(R2))
        self.assertEqual(other.status_code, 200, other.text[:300])
        self.assertEqual(other.json()["conflicts"],
                         {"count": 0, "vote_conflicts": 4, "in_effect": 4})

    def test_10_readiness_counts_only_the_conflicts_still_waiting(self):
        label = "halfway"
        self._conflict_team(label, KEYS[:4], arbitrators=(R2,))
        self._server_save(label, [{"zotero_key": KEYS[0], "decision": "include"},
                                  {"zotero_key": KEYS[1], "decision": "exclude",
                                   "rationale": "why-m02"}])
        with self._switch(True):
            data = self.client.get(f"{self._api(label)}{READY}",
                                   headers=self._auth(OWNER)).json()
        # Two of the four conflicts are settled: only the other two wait.
        self.assertEqual(data["conflicts"],
                         {"count": 2, "vote_conflicts": 4, "in_effect": 2})
        self.assertNotIn("no_conflicts", data["missing"])
        self.assertTrue(data["ready"])

    def test_11_readiness_with_nothing_arbitrated_is_as_it_was(self):
        label = "fresh"
        self._conflict_team(label, KEYS[:3])
        with self._switch(True):
            data = self.client.get(f"{self._api(label)}{READY}",
                                   headers=self._auth(OWNER)).json()
        self.assertEqual(data["conflicts"],
                         {"count": 3, "vote_conflicts": 3, "in_effect": 0})
        self.assertNotIn("no_conflicts", data["missing"])
        self.assertTrue(data["ready"])

    def test_12_a_seal_outside_the_conflicts_does_not_overcount(self):
        label = "drift"
        self._conflict_team(label, KEYS[:4], arbitrators=(R2,))
        self._server_save(label, [{"zotero_key": key, "decision": "include"}
                                  for key in self.keys[label]])
        # A seal whose item stopped being a conflict (or never was one) must
        # not make the waiting count go under: the effective count follows the
        # conflict keys, it is not the size of the seal table. Here one extra
        # adjudicated seal for a key no library holds is injected with the same
        # writer the product uses.
        from coscreen.team_terminal_facts import append_seal_on
        conn = sqlite3.connect(str(self.collab_path[label]), timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                "SELECT payload_json FROM team_terminal_seals"
                " WHERE stage='stage1' LIMIT 1").fetchone()
            payload = json.loads(row["payload_json"])
            original_key = payload["item_key"]
            payload["item_key"] = "ZZ"
            # The seal payload has to stay valid for the new key: the proof is
            # keyed by the item, and sealed_at must equal attested_at.
            payload["arbitration"]["input_proof"] = {
                "ZZ": payload["arbitration"]["input_proof"][original_key]}
            payload["sealed_at"] = payload["arbitration"]["attested_at"]
            conn.execute("BEGIN IMMEDIATE")
            append_seal_on(conn, payload, origin="collab")
            conn.commit()
        finally:
            conn.close()
        with self._switch(True):
            data = self.client.get(f"{self._api(label)}{READY}",
                                   headers=self._auth(OWNER)).json()
        self.assertEqual(data["conflicts"],
                         {"count": 0, "vote_conflicts": 4, "in_effect": 4})
        self.assertIn("no_conflicts", data["missing"])

    # ------------------------------------------------------------------
    def test_13_zero_seals_still_mark_every_row_not_finalized(self):
        """Nothing is in effect for the whole team: rows still say finalized: false."""
        label = "zeroseal"
        self._conflict_team(label)          # votes on every key, nothing adjudicated
        with self._switch(True):
            rows = self._merge(label).json()["merged"]
            self.assertEqual({row["zotero_key"] for row in rows},
                             set(self.keys[label]))
            for row in rows:
                self.assertFalse(row["finalized"])
                self.assertNotIn("finalized_decision", row)
            # The upload merge marks the same rows when the page says the task.
            for row in self._upload_merge(
                    task_label=label, stage="stage1").json()["merged"]:
                self.assertFalse(row["finalized"])
                self.assertNotIn("finalized_decision", row)
        # The old upload shape (no task) and the switch off carry neither key.
        for row in self._upload_merge().json()["merged"]:
            self.assertNotIn("finalized", row)
            self.assertNotIn("finalized_decision", row)
        with self._switch(False):
            for row in self._merge(label).json()["merged"]:
                self.assertNotIn("finalized", row)
                self.assertNotIn("finalized_decision", row)
