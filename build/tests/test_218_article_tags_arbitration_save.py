"""The arbitrator saves their own article tags from the conflict adjudication page (2.1.8).

Real routes of a real team task (built the way test_218_article_tags_arbitration_reveal.py
builds them), with the ARTICLE_TAGS switch on:

1. the arbitrator has no "take part in screening" and every screening stage is paused:
   saving with ``stage: "arbitration"`` answers 200, the mark lands in the arbitrator's
   own library, and the other member does not see those tags;
2. removing works the same way; a single-choice group still replaces automatically;
3. a screener without arbitration standing answers 403 with the same sentence the
   arbitration session refuses them with;
4. the same arbitrator answering ``screen`` is still refused (403 screening_not_enabled:
   without screening standing the participation guard answers before the stage guard,
   so the guards are not loosened for the arbitrator);
5. a personal task answering ``arbitration`` is a 400, as for an unknown stage value;
6. a report outside the writable domain is a 400 ``team_flow_invalid_item_keys``;
7. the marks saved from the arbitration page leave the research trace as it was: no
   tag event is added, and the trace keeps its three stages;
8. a member whose only standing is "adjudicator" saves their own tags the same way.

Run: pytest build/tests/test_218_article_tags_arbitration_save.py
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

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# The environment is set before anything of the product is imported; every test
# works on tasks it creates itself inside this data directory.
fixture = tempfile.TemporaryDirectory(prefix="rf_218_tag_arb_save_")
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
MEMBERS = ("a218asv", "a218asva", "a218asvb", "a218asvx")
OWNER, A, B, X = MEMBERS
KEYS = [f"D{i:02d}" for i in range(1, 4)]
GROUPS = ("SaveGroupA", "SaveGroupB")
TAGS = ("SaveTagA", "SaveTagB", "SaveTagC")
MARKS = "/article-tags"
SESSION = "/screening-arbitrations/session"
ARBITRATION_REFUSAL = "仅任务属主或仲裁员可以保存仲裁结果。"


def dumps(payload) -> bytes:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


class ArticleTagsArbitrationSaveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient

        from custom_backend import auth as auth_mod
        from custom_backend import main as main_mod

        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.main_mod = main_mod
        tasks = importlib.import_module("coscreen.tasks")
        cls.users = {}
        for name in MEMBERS:
            user = auth_mod.create_user(name, "A218-Tag-Save-2026")
            cls.users[name] = {
                "user_id": user["id"], "username": user["username"],
                "slug": tasks.slugify_screener(user["username"]),
                "token": auth_mod.create_access_token(user["id"], user["username"]),
            }
        cls.switches = importlib.import_module("coscreen.runtime_switches")

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        fixture.cleanup()

    @classmethod
    def _auth(cls, name):
        return {"Authorization": "Bearer " + cls.users[name]["token"]}

    task_id: dict = {}
    slug: dict = {}
    tag_defs: dict = {}
    built: set = set()

    # ------------------------------------------------------------------
    # team building (the recipe of test_218_article_tags_arbitration_reveal.py)
    # ------------------------------------------------------------------

    @classmethod
    def _build_team(cls, label, keys, coders):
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
            "/api/tasks", json={"name": f"a218asv-{label}-" + uuid.uuid4().hex[:8]},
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
        cls.slug[label] = {name: tasks.slugify_screener(cls.users[name]["username"])
                           for name in MEMBERS}
        user_dbs = {OWNER: task_dir / f"{cls.slug[label][OWNER]}.db"}
        user_dbs.update({name: task_dir / f"{cls.slug[label][name]}.db"
                         for name in coders})
        for name in coders:
            uid = cls.users[name]["user_id"]
            collab.grant_role(collab_path, actor_user_id=owner_uid,
                              user_id=uid, role="coder", task_id=task_id)
            collab.set_business_role(
                collab_path, actor_user_id=owner_uid, user_id=uid,
                business_role="coder", task_id=task_id)
        articles = [(key, f"A218 {key}", f"Zhang San {key};Li Si {key}",
                     "journalArticle", f"Abstract of {key}. Finding after finding.", index)
                    for index, key in enumerate(keys)]
        for name, path in user_dbs.items():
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
                if name == OWNER:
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
                task_dir=task_dir, source_path=user_dbs[name],
                source_user_id=uid, source_library_id=library)
            conn = sqlite3.connect(str(collab_path), timeout=15)
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN IMMEDIATE")
            try:
                tr.register_source_on(
                    conn, task_instance_id=instance_id, source_user_id=uid,
                    source_library_id=library, source_path_identity=token,
                    registration_id=f"reg-a218asv-{label}-{name}")
                conn.commit()
            finally:
                conn.close()
        cls.task_id[label] = task_id

    # ------------------------------------------------------------------
    # actions
    # ------------------------------------------------------------------

    def _api(self, label):
        return f"/api/tasks/{self.task_id[label]}"

    def _make_group(self, label, name, tags, *, selection=None, expect=201):
        body = {"name": name, "tags": tags}
        if selection is not None:
            body["selection"] = selection
        resp = self.client.post(
            f"{self._api(label)}{MARKS}/groups",
            json=body, headers=self._auth(OWNER))
        self.assertEqual(resp.status_code, expect, resp.text[:300])
        return resp.json()["group"]

    def _put_marks(self, label, who, key, add, *, stage="arbitration", expect=200):
        resp = self.client.put(
            f"{self._api(label)}{MARKS}/marks/{key}",
            json={"stage": stage, "add": add}, headers=self._auth(who))
        self.assertEqual(resp.status_code, expect, (who, stage, key, resp.text[:300]))
        return resp

    def _remove_marks(self, label, who, key, remove, *, stage="arbitration", expect=200):
        resp = self.client.put(
            f"{self._api(label)}{MARKS}/marks/{key}",
            json={"stage": stage, "remove": remove}, headers=self._auth(who))
        self.assertEqual(resp.status_code, expect, (who, stage, key, resp.text[:300]))
        return resp

    def _vote(self, label, name, key, decision, *, reason=""):
        resp = self.client.post(
            f"{self._api(label)}/decisions",
            json={"zotero_key": key, "decision": decision, "reason": reason,
                  "notes": "", "tags": None},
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

    def _open(self, label, stage="stage1", who=OWNER, expect=200):
        resp = self.client.get(f"{self._api(label)}{SESSION}", params={"stage": stage},
                               headers=self._auth(who))
        self.assertEqual(resp.status_code, expect, resp.text[:400])
        return resp

    def _mark_rows(self, label, name, key):
        """The marks of one library, read straight from the file on disk."""
        path = (self.main_mod.DATA_DIR / "tasks" / self.task_id[label]
                / f"{self.slug[label][name]}.db")
        self.assertTrue(path.is_file(), path)
        with closing(sqlite3.connect(str(path))) as conn:
            tables = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            if "article_tag_marks" not in tables:
                return []
            return [row[0] for row in conn.execute(
                "SELECT tag_id FROM article_tag_marks WHERE zotero_key=? ORDER BY rowid",
                (key,))]

    def _trace_rows(self, label, name, key):
        """The research-trace events of one library for one report."""
        path = (self.main_mod.DATA_DIR / "tasks" / self.task_id[label]
                / f"{self.slug[label][name]}.db")
        if not path.is_file():
            return []
        with closing(sqlite3.connect(str(path))) as conn:
            tables = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            if "trace_events" not in tables:
                return []
            return [(row[0], row[1]) for row in conn.execute(
                "SELECT stage,action FROM trace_events WHERE subject_id=?", (key,))]

    # ------------------------------------------------------------------
    # the team: owner is the arbitrator; A and B are screeners in conflict
    # ------------------------------------------------------------------

    def _tagged_team(self, label, keys=KEYS):
        if label in self.built:
            return
        self.built.add(label)
        self._build_team(label, keys, (A, B))
        defs = {}
        # SaveGroupA is single-choice: a second tag of the same group replaces
        # the first one automatically. SaveGroupB keeps the multiple default.
        body = self._make_group(label, GROUPS[0], [TAGS[0], TAGS[2]], selection="single")
        defs[TAGS[0]] = body["tags"][0]["tag_id"]
        defs[TAGS[2]] = body["tags"][1]["tag_id"]
        body = self._make_group(label, GROUPS[1], [TAGS[1]])
        defs[TAGS[1]] = body["tags"][0]["tag_id"]
        self.tag_defs[label] = defs
        # The screeners disagree on every key; the tags are applied while screening
        # is still open, each screener their own.
        for key in keys:
            self._vote(label, A, key, "include")
            self._vote(label, B, key, "exclude", reason=f"REASON-{B}-{key}")
        self._set_modes(label, {"screen": "paused", "fulltext": "paused",
                                "coding": "paused"})
        # The arbitrator (the owner) opens the session before any test decides.
        self._open(label)

    # ------------------------------------------------------------------
    # tests
    # ------------------------------------------------------------------

    def test_01_the_arbitrator_saves_without_screening_or_resume(self):
        label = "save"
        self._tagged_team(label)
        tag_id = self.tag_defs[label]["SaveTagA"]
        # The owner arbitrates without "take part in screening" while every stage
        # is paused; the save answers 200 and lands in the owner's own library.
        resp = self._put_marks(label, OWNER, "D01", [tag_id])
        body = resp.json()
        self.assertEqual(body["stage"], "arbitration")
        self.assertEqual(body["after"]["tag_ids"], [tag_id])
        self.assertEqual(self._mark_rows(label, OWNER, "D01"), [tag_id])
        # The other member's library does not see those tags.
        self.assertEqual(self._mark_rows(label, A, "D01"), [])
        # Reading back only shows the marks to their owner.
        read = self.client.get(
            f"{self._api(label)}{MARKS}/marks/D01", headers=self._auth(OWNER)).json()
        self.assertEqual([tag["tag_id"] for tag in read["tags"]], [tag_id])
        other = self.client.get(
            f"{self._api(label)}{MARKS}/marks/D01", headers=self._auth(A)).json()
        self.assertEqual(other["tags"], [])

    def test_02_removal_and_the_single_choice_replacement_still_work(self):
        label = "remove"
        self._tagged_team(label)
        tag_a = self.tag_defs[label]["SaveTagA"]
        tag_b = self.tag_defs[label]["SaveTagB"]
        tag_c = self.tag_defs[label]["SaveTagC"]
        # The tags live in different groups: both stay (a multi-choice group keeps
        # every tag it is given).
        self._put_marks(label, OWNER, "D02", [tag_a])
        self._put_marks(label, OWNER, "D02", [tag_b])
        self.assertEqual(self._mark_rows(label, OWNER, "D02"), [tag_a, tag_b])
        self._remove_marks(label, OWNER, "D02", [tag_a])
        self.assertEqual(self._mark_rows(label, OWNER, "D02"), [tag_b])
        # SaveGroupA is single-choice: applying its second tag replaces the first
        # one automatically, under the arbitration stage too.
        self._put_marks(label, OWNER, "D02", [tag_a])
        self.assertEqual(self._mark_rows(label, OWNER, "D02"), [tag_b, tag_a])
        resp = self._put_marks(label, OWNER, "D02", [tag_c])
        self.assertEqual(resp.json()["after"]["tag_ids"], [tag_b, tag_c])
        self.assertEqual(self._mark_rows(label, OWNER, "D02"), [tag_b, tag_c])

    def test_03_a_screener_without_arbitration_standing_is_refused_with_the_same_sentence(self):
        label = "refused"
        self._tagged_team(label)
        tag_id = self.tag_defs[label]["SaveTagA"]
        resp = self.client.put(
            f"{self._api(label)}{MARKS}/marks/D01",
            json={"stage": "arbitration", "add": [tag_id]}, headers=self._auth(A))
        self.assertEqual(resp.status_code, 403, resp.text[:300])
        # The arbitration session refuses the same person with the same
        # structured answer; the tags refusal must match it field by field.
        arb = self.client.post(
            f"{self._api(label)}{SESSION}/item",
            json={"stage": "stage1", "zotero_key": "D01", "decision": "include",
                  "reason": ""}, headers=self._auth(A))
        self.assertEqual(arb.status_code, 403, arb.text[:300])
        self.assertEqual(resp.json()["detail"], arb.json()["detail"])

    def test_04_the_stage_guard_is_untouched_for_the_screener_stages(self):
        label = "stages"
        self._tagged_team(label)
        tag_id = self.tag_defs[label]["SaveTagA"]
        # The same arbitrator answering ``screen``: the arbitrator has no screening
        # standing here, so the participation guard refuses before the stage guard
        # (403, not the stage_paused a screener gets) -- the guards do not loosen
        # for the arbitrator, which is what this request is here to pin down.
        owner_resp = self.client.put(
            f"{self._api(label)}{MARKS}/marks/D01",
            json={"stage": "screen", "add": [tag_id]}, headers=self._auth(OWNER))
        self.assertEqual(owner_resp.status_code, 403, owner_resp.text[:300])
        self.assertEqual(owner_resp.json()["detail"]["error_code"], "screening_not_enabled")
        # A screener (screening enabled, no arbitration standing) answers the
        # stage guard, not the arbitration gate.
        resp = self.client.put(
            f"{self._api(label)}{MARKS}/marks/D01",
            json={"stage": "screen", "add": [tag_id]}, headers=self._auth(A))
        self.assertEqual(resp.status_code, 409, resp.text[:300])
        self.assertEqual(resp.json()["detail"]["code"], "stage_paused")
        resp = self.client.put(
            f"{self._api(label)}{MARKS}/marks/D01",
            json={"stage": "fulltext", "add": [tag_id]}, headers=self._auth(A))
        self.assertEqual(resp.status_code, 409, resp.text[:300])
        self.assertEqual(resp.json()["detail"]["code"], "stage_paused")

    def test_05_a_personal_task_answers_400_for_the_arbitration_stage(self):
        # A personal task (no team): the arbitrator stage value is not known here.
        resp = self.client.post(
            "/api/tasks", json={"name": "a218asv-personal-" + uuid.uuid4().hex[:8]},
            headers=self._auth(OWNER))
        task_id = resp.json()["task_id"]
        resp = self.client.put(
            f"/api/tasks/{task_id}{MARKS}/marks/D01",
            json={"stage": "arbitration", "add": []}, headers=self._auth(OWNER))
        self.assertEqual(resp.status_code, 400, resp.text[:300])
        self.assertEqual(resp.json()["detail"]["error_code"], "article_tags_body_invalid")

    def test_06_a_report_outside_the_writable_domain_is_refused_as_before(self):
        label = "domain"
        self._tagged_team(label)
        tag_id = self.tag_defs[label]["SaveTagA"]
        resp = self.client.put(
            f"{self._api(label)}{MARKS}/marks/ZZ99",
            json={"stage": "arbitration", "add": [tag_id]}, headers=self._auth(OWNER))
        self.assertEqual(resp.status_code, 400, resp.text[:300])
        self.assertEqual(resp.json()["detail"]["code"], "team_flow_invalid_item_keys")

    def test_07_the_arbitration_page_marks_leave_the_research_trace_as_it_was(self):
        # The research trace keeps its three stages (title screening, full text, coding);
        # the arbitration page is outside it, as arbitration decisions are.
        research_trace = importlib.import_module("coscreen.research_trace")
        self.assertEqual(research_trace.STAGES, ("screen", "fulltext", "coding"))
        label = "trace"
        self._tagged_team(label)
        tag_id = self.tag_defs[label]["SaveTagA"]
        before = self._trace_rows(label, OWNER, "D03")
        self._put_marks(label, OWNER, "D03", [tag_id])
        self._remove_marks(label, OWNER, "D03", [tag_id])
        self.assertEqual(self._trace_rows(label, OWNER, "D03"), before)

    def test_08_a_member_who_only_adjudicates_saves_their_own_tags(self):
        # X joins as a member whose only standing is "adjudicator": the same save
        # answers 200 and lands in X's own library; nobody else's library gets it.
        # X answering ``screen`` is still refused by the screening guard.
        label = "member"
        self._tagged_team(label)
        collab = importlib.import_module("coscreen.task_collaboration")
        tasks = importlib.import_module("coscreen.tasks")
        info = tasks.find_task(self.task_id[label], self.main_mod.DATA_DIR)
        store = collab.shared_store_path(info.dir)
        owner_id = self.users[OWNER]["user_id"]
        member_id = self.users[X]["user_id"]
        collab.grant_role(store, actor_user_id=owner_id, user_id=member_id,
                          role="reconciler", task_id=self.task_id[label])
        collab.set_business_role(store, actor_user_id=owner_id, user_id=member_id,
                                 business_role="reconciler", task_id=self.task_id[label])
        self._open(label, who=X)
        tag_id = self.tag_defs[label]["SaveTagA"]
        self._put_marks(label, X, "D03", [tag_id])
        self.assertEqual(self._mark_rows(label, X, "D03"), [tag_id])
        for other in (OWNER, A, B):
            self.assertEqual(self._mark_rows(label, other, "D03"), [])
        resp = self.client.put(
            f"{self._api(label)}{MARKS}/marks/D03",
            json={"stage": "screen", "add": [tag_id]}, headers=self._auth(X))
        self.assertEqual(resp.status_code, 403, resp.text[:300])
        self.assertEqual(resp.json()["detail"]["error_code"], "screening_not_enabled")


if __name__ == "__main__":
    unittest.main()
