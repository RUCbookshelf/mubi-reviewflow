"""The arbitration reveal carries each screener's own article tags (2.1.8).

Real routes of a real team task (built the way test_218_arbitration_list_data.py
builds them), with the switch ARTICLE_TAGS on unless a test says otherwise:

1. before the arbitrator has concluded on an item, no screener's tag name or
   id, no tag group name and no tags key is anywhere in the answers;
2. after the conclusion on an item, the reveal carries each screener's own
   tags next to their decision and reason; a tag the owner has deactivated
   since still comes back with its mark; a screener who tagged nothing gets
   an empty list; the session list and other, undecided items still carry
   nothing;
3. callers who are not the arbitrator are refused as before, without any tag
   content in the refusal;
4. with the switch off the answers are what they were: the same answer taken
   with the switch on, with the tags keys taken off, is byte for byte the
   switch-off answer, and the merge view of the whole team stays without tags.

Run: pytest build/tests/test_218_article_tags_arbitration_reveal.py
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
fixture = tempfile.TemporaryDirectory(prefix="rf_218_tag_reveal_")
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
MEMBERS = ("a218tr", "a218tsa", "a218tsb", "a218tx")
OWNER, A, B, X = MEMBERS
KEYS = [f"C{i:02d}" for i in range(1, 5)]
FIXED_TIME = "2026-12-01T00:00:00.000Z"
#: Group and tag names that only the screeners' own marks contain.
GROUPS = ("GroupAlpha", "GroupBeta", "GroupShared", "GroupOff")
TAGS = ("AlphaOnlyA", "BetaOnlyB", "SharedOne", "OffApplied")
TAG_OF_GROUP = dict(zip(GROUPS, TAGS))
SESSION = "/screening-arbitrations/session"
MARKS = "/article-tags"


def dumps(payload) -> bytes:
    """The bytes the server sends for this payload."""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def without_tags(reveal: dict) -> dict:
    """The reveal as the server sent it before the tags, field by field."""
    copied = json.loads(json.dumps(reveal))
    for vote in copied.get("screeners") or []:
        if isinstance(vote, dict):
            vote.pop("tags", None)
    return copied


class ArticleTagsArbitrationRevealTests(unittest.TestCase):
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
            user = auth_mod.create_user(name, "A218-Tag-Reveal-2026")
            cls.users[name] = {
                "user_id": user["id"], "username": user["username"],
                "slug": tasks.slugify_screener(user["username"]),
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
    slug: dict = {}
    tag_defs: dict = {}
    built: set = set()

    # ------------------------------------------------------------------
    # team building (the recipe of test_218_arbitration_list_data.py)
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
                    registration_id=f"reg-a218-{label}-{name}")
                conn.commit()
            finally:
                conn.close()
        cls.task_id[label] = task_id

    # ------------------------------------------------------------------
    # actions
    # ------------------------------------------------------------------

    def _api(self, label):
        return f"/api/tasks/{self.task_id[label]}"

    def _make_group(self, label, name, tags, expect=201):
        resp = self.client.post(
            f"{self._api(label)}{MARKS}/groups",
            json={"name": name, "tags": tags}, headers=self._auth(OWNER))
        self.assertEqual(resp.status_code, expect, resp.text[:300])
        return resp.json()["group"]

    def _patch(self, label, path, body, expect=200):
        resp = self.client.patch(f"{self._api(label)}{MARKS}/{path}", json=body,
                                 headers=self._auth(OWNER))
        self.assertEqual(resp.status_code, expect, resp.text[:300])
        return resp

    def _put_marks(self, label, who, key, add, expect=200):
        resp = self.client.put(
            f"{self._api(label)}{MARKS}/marks/{key}",
            json={"stage": "screen", "add": add}, headers=self._auth(who))
        self.assertEqual(resp.status_code, expect, (who, key, resp.text[:300]))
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

    def _decide(self, label, key, decision="include", reason="", *, stage="stage1",
                who=OWNER, item_only=None, expect=200):
        body = {"stage": stage, "zotero_key": key, "decision": decision, "reason": reason}
        if item_only is not None:
            body["item_only"] = item_only
        resp = self.client.post(f"{self._api(label)}{SESSION}/item", json=body,
                                headers=self._auth(who))
        self.assertEqual(resp.status_code, expect, (key, resp.status_code, resp.text[:300]))
        return resp

    def _reveal(self, label, key, *, who=OWNER, expect=200):
        resp = self.client.get(
            f"{self._api(label)}{SESSION}/reveal",
            params={"stage": "stage1", "zotero_key": key}, headers=self._auth(who))
        self.assertEqual(resp.status_code, expect, (key, resp.text[:300]))
        return resp

    # ------------------------------------------------------------------
    # the tagged team: two screeners disagree on every key
    # ------------------------------------------------------------------

    def _tagged_team(self, label, keys=KEYS):
        """Two screeners in conflict on every key, each with their own tags."""
        if label in self.built:
            return
        self.built.add(label)
        self._build_team(label, keys, (A, B))
        defs = {}
        for group, tag in TAG_OF_GROUP.items():
            body = self._make_group(label, group, [tag])
            defs[tag] = {"tag_id": body["tags"][0]["tag_id"],
                         "group_id": body["group_id"],
                         "group_name": body["name"]}
        self.tag_defs[label] = defs
        tag_id = lambda name: defs[name]["tag_id"]
        # Tags are applied while screening is still open, each screener their own.
        self._put_marks(label, A, "C01", [tag_id("AlphaOnlyA"), tag_id("SharedOne"),
                                          tag_id("OffApplied")])
        self._put_marks(label, A, "C02", [tag_id("AlphaOnlyA")])
        self._put_marks(label, B, "C01", [tag_id("BetaOnlyB"), tag_id("SharedOne")])
        # One of the applied tags is deactivated afterwards; the mark stays.
        self._patch(label, f"tags/{tag_id('OffApplied')}", {"active": False})
        for key in keys:
            self._vote(label, A, key, "include")
            self._vote(label, B, key, "exclude", reason=f"REASON-{B}-{key}")
        self._set_modes(label, {"screen": "paused", "fulltext": "paused",
                                "coding": "paused"})
        # The arbitrator opens the session before any of the tests decide.
        self._open(label)

    def _expected_tag(self, label, name, *, active=True):
        defs = self.tag_defs[label][name]
        return {"tag_id": defs["tag_id"], "group_id": defs["group_id"],
                "group_name": defs["group_name"], "name": name,
                "active": active, "group_active": True}

    def _assert_no_tags(self, text):
        for secret in (*TAGS, *GROUPS, '"tags"', "article_tag"):
            self.assertNotIn(secret, text)

    # ------------------------------------------------------------------
    # 1. before the conclusion nothing of the tags is shown
    # ------------------------------------------------------------------

    def test_01_before_the_conclusion_nothing_of_the_tags_is_shown(self):
        label = "blind"
        self._tagged_team(label)
        opened = self._open(label)
        self._assert_no_tags(opened.text)
        self.assertNotIn('"include"', opened.text)
        self.assertNotIn('"exclude"', opened.text)
        self._assert_no_tags(self._reveal(label, "C01", expect=409).text)

    # ------------------------------------------------------------------
    # 2. after the conclusion each screener carries their own tags
    # ------------------------------------------------------------------

    def test_02_after_the_conclusion_each_screener_carries_their_own_tags(self):
        label = "each"
        self._tagged_team(label)
        slug_a, slug_b = self.slug[label][A], self.slug[label][B]
        body = self._decide(label, "C01", "include", "OWNER-REASON-C01").json()
        votes = {vote["name"]: vote for vote in body["reveal"]["screeners"]}
        self.assertEqual(set(votes), {slug_a, slug_b})
        self.assertEqual((votes[slug_a]["decision"], votes[slug_b]["decision"]),
                         ("include", "exclude"))
        # Each screener their own tags, in the order they were applied; the tag
        # the owner has deactivated since still comes back with its mark.
        self.assertEqual(votes[slug_a]["tags"], [
            self._expected_tag(label, "AlphaOnlyA"),
            self._expected_tag(label, "SharedOne"),
            self._expected_tag(label, "OffApplied", active=False)])
        self.assertEqual(votes[slug_b]["tags"], [
            self._expected_tag(label, "BetaOnlyB"),
            self._expected_tag(label, "SharedOne")])
        # The list in the same answer carries the tags of nobody, decided included.
        self.assertTrue(body["items"])
        self.assertNotIn("tags", json.dumps(body["items"]))
        # Reading the reveal again answers the same tags.
        self.assertEqual(body["reveal"], self._reveal(label, "C01").json())
        # A screener who tagged nothing on an item gets an empty list.
        second = self._decide(label, "C02", "include").json()["reveal"]
        votes2 = {vote["name"]: vote for vote in second["screeners"]}
        self.assertEqual(votes2[slug_a]["tags"], [self._expected_tag(label, "AlphaOnlyA")])
        self.assertEqual(votes2[slug_b]["tags"], [])
        # Undecided items still carry nothing; neither does the session list.
        self._assert_no_tags(self._reveal(label, "C03", expect=409).text)
        self._assert_no_tags(self._open(label).text)

    # ------------------------------------------------------------------
    # 3. who may call is what it was
    # ------------------------------------------------------------------

    def test_03_not_the_arbitrator_is_refused_as_before(self):
        label = "refused"
        self._tagged_team(label)
        self._decide(label, "C01", "include")
        for who in (A, X):
            for resp in (self._open(label, who=who, expect=403),
                         self._reveal(label, "C01", who=who, expect=403),
                         self._decide(label, "C02", who=who, expect=403)):
                self._assert_no_tags(resp.text)

    # ------------------------------------------------------------------
    # 4. the switch off answers what it answered before
    # ------------------------------------------------------------------

    def test_04_with_the_switch_off_the_answer_is_what_it_was(self):
        label = "off"
        self._tagged_team(label)
        self._decide(label, "C01", "include")
        self._decide(label, "C02", "include")
        self._decide(label, "C03", "include")
        with mock.patch.object(self.session_mod, "_now", return_value=FIXED_TIME), \
                mock.patch.object(self.switches, "ARTICLE_TAGS", False):
            off_reveal = self._reveal(label, "C01")
            off_decide = self._decide(label, "C04", "include")
        for vote in json.loads(off_reveal.text)["screeners"]:
            self.assertEqual(set(vote), {"name", "decision", "reason"})
        self._assert_no_tags(off_reveal.text)
        self._assert_no_tags(off_decide.text)
        # The same answers with the switch on, tags taken off, are the same bytes.
        with mock.patch.object(self.session_mod, "_now", return_value=FIXED_TIME):
            on_reveal = self._reveal(label, "C01")
            on_decide = self._decide(label, "C04", "include")
        self.assertEqual(dumps(without_tags(on_reveal.json())), off_reveal.content)
        on_decide_payload = on_decide.json()
        on_decide_payload["reveal"] = without_tags(on_decide_payload["reveal"])
        self.assertEqual(dumps(on_decide_payload), off_decide.content)
        # The merge view of the whole team is not touched: no tag of any screener.
        merged = self.client.get(
            f"{self._api(label)}/screening-arbitrations/server-merge",
            headers=self._auth(OWNER))
        self.assertEqual(merged.status_code, 200, merged.text[:300])
        for secret in (*TAGS, *GROUPS):
            self.assertNotIn(secret, merged.text)

    # ------------------------------------------------------------------
    # 5. the marks are read one query per screener library, never per item
    # ------------------------------------------------------------------

    def test_05_reading_the_marks_is_one_query_per_screener_library(self):
        label = "queries"
        self._tagged_team(label)
        self._decide(label, "C01", "include")
        wf = importlib.import_module("coscreen.review_workflow")
        original_connect = wf.connect
        statements: list[str] = []

        def counting_connect(path, *args, **kwargs):
            conn = original_connect(path, *args, **kwargs)
            conn.set_trace_callback(statements.append)
            return conn

        with mock.patch.object(wf, "connect", counting_connect):
            body = self._reveal(label, "C01").json()
        self.assertEqual(len({vote["name"] for vote in body["screeners"]}), 2)
        # Each screener library is asked whether it has the marks table once and
        # then read once; nothing is asked once per tag or per screener vote.
        reads = [sql for sql in statements if "FROM article_tag_marks WHERE" in sql]
        probes = [sql for sql in statements if "name='article_tag_marks'" in sql]
        self.assertEqual(len(reads), 2, reads)
        self.assertLessEqual(len(probes), 2, probes)
