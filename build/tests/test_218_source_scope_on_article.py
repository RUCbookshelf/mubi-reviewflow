# -*- coding: utf-8 -*-
"""2.1.8 保存前的来源范围检查只看这条文献自己的来源（review_workflow_api.py）。

每次保存之前要判断「这条文献的来源在不在本阶段的来源范围内」。过去的做法是
先把每个来源在全库里数一遍（有多少文献、多少原始记录），把没有文献的来源从
清单里去掉，再看这条文献的来源在不在剩下的清单里——数的量随文献总数增长。
现在只看这条文献自己的来源：它不是重复文献，它本身就是它的每个来源「有
文献」的那条见证；只有它没有任何来源记录、用到「未分配来源」时，才替后者
另找一条见证。本文件钉住：

- 在两万六千多种来源、文献、设置、阶段策略的组合上，新旧两种算法结论相同；
- 重复文献不能替一个来源当见证；
- 连来源表都没有的库，结论也相同；
- 团队保存窗口里的来源检查（team_write_checks._require_policy）同样只看这条文献
  自己的来源：开关开关结论相同，打开时不再数全库、不读全部文献的来源；
- ``WorkflowRuntime._in_source_scope`` 遇到团队写入窗口时仍按原来的方式（通过
  窗口自带的连接）判断；
- 真实请求：开关打开和关闭时，哪些文献能存、哪些被拒、拒绝的理由都相同；
  开关打开时一次保存不再去数全库。
"""

from __future__ import annotations

import gc
import itertools
import json
import os
import re
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import db as db_mod  # noqa: E402
from coscreen import review_imports  # noqa: E402
from coscreen import review_workflow as store  # noqa: E402
from coscreen import runtime_switches  # noqa: E402
from coscreen.team_flow_types import TeamOperation  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402
from custom_backend import review_workflow_api  # noqa: E402
from custom_backend import team_write_checks  # noqa: E402
from custom_backend.main import _screener_db, _task_or_404, app  # noqa: E402
from custom_backend.review_workflow_api import WorkflowRuntime  # noqa: E402

PASSWORD = "R218-Scope-Own!!"
U = store.UNASSIGNED
IDS = (U, "S1", "S2", "S3")
STAGES = ("screen", "fulltext", "coding")
KEYS = ("K1", "K2", "K3", "K4")


def add_articles(library: Path, keys) -> None:
    with closing(sqlite3.connect(library)) as conn, conn:
        conn.executemany("INSERT INTO articles(zotero_key,title,import_order) VALUES (?,?,?)",
                         [(key, f"Record {key}", index) for index, key in enumerate(keys)])


def policies_for(stage: str, policy: dict) -> dict[str, dict]:
    """Stage policies where only the given stage is set; the others admit every source."""
    return {name: (policy if name == stage else {"mode": "all", "source_ids": []}) for name in STAGES}


def source_library(folder: Path, name: str = "owner.db", keys=("A0", "A1", "A2", "A3")) -> Path:
    """A task library with the source tables and four sources: the reserved one, S1, S2, S3."""
    library = folder / name
    db_mod.init_db(library)
    store.migrate(library)
    review_imports.migrate(library)
    with closing(sqlite3.connect(library)) as conn, conn:
        for index, source_id in enumerate(("S1", "S2", "S3")):
            conn.execute("INSERT INTO workflow_sources(id,name,normalized_name,active,created_at) VALUES (?,?,?,1,?)",
                         (source_id, f"Source {source_id}", f"source {source_id}", f"2026-01-0{index + 1}T00:00:00"))
    add_articles(library, keys)
    return library


def arrange(conn: sqlite3.Connection, *, active: dict[str, bool], links: dict[str, set[str]],
            records: dict[str, int], policy: dict, referenced_elsewhere=()) -> None:
    """Put the sources, the links, the original records and the stage policy into the given state."""
    for source_id, is_active in active.items():
        conn.execute("UPDATE workflow_sources SET active=? WHERE id=?", (int(is_active), source_id))
    conn.execute("DELETE FROM workflow_article_sources")
    conn.executemany("INSERT INTO workflow_article_sources VALUES (?,?)",
                     [(key, sid) for key, source_ids in links.items() for sid in sorted(source_ids)])
    conn.execute("DELETE FROM workflow_source_records")
    conn.executemany(
        "INSERT INTO workflow_source_records(id,source_id,digest,row_index,filename,original_json,"
        "article_json,incoming_key,staged_key,outcome,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        [(f"{source_id}-{index}", source_id, f"d{index}", index, "records.ris", "{}", "{}",
          f"in{index}", f"st{index}", "new", "2026-01-01T00:00:00")
         for source_id, count in records.items() for index in range(count)])
    stages = {name: {"mode": "all", "source_ids": []} for name in STAGES}
    stages["screen"] = policy
    stages["fulltext"] = {"mode": "selected", "source_ids": list(referenced_elsewhere)}
    conn.execute("UPDATE workflow_state SET stages_json=?", (json.dumps(stages),))
    conn.commit()


def links_of(library: Path, key: str) -> set[str]:
    with closing(store.connect(library, read_only=True)) as conn:
        return links_on(conn, key)


def links_on(conn: sqlite3.Connection, key: str) -> set[str]:
    if not store.has_table(conn, "workflow_article_sources"):
        return set()
    return {row[0] for row in conn.execute("SELECT source_id FROM workflow_article_sources WHERE zotero_key=?", (key,))}


def counted_before(library: Path, stage: str, key: str) -> bool:
    """The earlier algorithm: count every source over the whole library, then look the article up."""
    settings, sources = store.settings_and_sources(library)
    allowed = set(WorkflowRuntime._allowed_source_ids(settings["stages"][stage], sources))
    return bool((links_of(library, key) or {U}) & allowed)


def counted_before_on(conn: sqlite3.Connection, stage: str, key: str) -> bool:
    """The same algorithm, on a connection that stays open (the store functions allowed_sources uses)."""
    settings, sources = store._settings_on_conn(conn), store._sources_on_conn(conn)
    allowed = set(WorkflowRuntime._allowed_source_ids(settings["stages"][stage], sources))
    return bool((links_on(conn, key) or {U}) & allowed)


def checked_on_article(library: Path, stage: str, key: str) -> bool:
    policy = store.settings(library)["stages"][stage]
    with closing(store.connect(library, read_only=True)) as conn:
        return WorkflowRuntime._article_in_source_scope_on(conn, policy, links_of(library, key))


def checked_on_article_on(conn: sqlite3.Connection, stage: str, key: str) -> bool:
    policy = store._settings_on_conn(conn)["stages"][stage]
    return WorkflowRuntime._article_in_source_scope_on(conn, policy, links_on(conn, key))


class SourceScopeOnArticleTests(unittest.TestCase):
    """不经过 HTTP：新旧两种算法在各种组合上结论相同。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="rf_218_scope_")
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)
        db_mod._INITIALISED.clear()
        self.addCleanup(db_mod._INITIALISED.clear)

    def test_both_algorithms_agree_on_every_combination(self):
        library = source_library(self.folder)
        link_sets = [set(combo) for size in range(len(IDS) + 1) for combo in itertools.combinations(IDS, size)]
        selected = [list(combo) for size in range(len(IDS) + 1) for combo in itertools.combinations(IDS, size)]
        compared = in_scope = 0
        with closing(sqlite3.connect(library)) as writer, closing(store.connect(library, read_only=True)) as reader:
            writer.execute("PRAGMA synchronous=OFF")          # a fixture, not a library anyone keeps
            for active in itertools.product((False, True), repeat=len(IDS)):
                for records in ({}, {"S2": 1}, {U: 1}):
                    for elsewhere in ((), ("S1", "S3")):
                        for policy in [{"mode": "all", "source_ids": []}] + [
                                {"mode": "selected", "source_ids": chosen} for chosen in selected]:
                            for own_links in link_sets:
                                # A0 is the article under test; A1 backs S1; A2 backs S2; A3 backs nothing.
                                links = {"A1": {"S1"}, "A2": {"S2"}, "A3": set()}
                                if own_links:
                                    links["A0"] = own_links
                                arrange(writer, active=dict(zip(IDS, active)), links=links, records=records,
                                        policy=policy, referenced_elsewhere=elsewhere)
                                before = counted_before_on(reader, "screen", "A0")
                                self.assertEqual(checked_on_article_on(reader, "screen", "A0"), before,
                                                 f"active={active} links={own_links} records={records} "
                                                 f"elsewhere={elsewhere} policy={policy}")
                                compared += 1
                                in_scope += before
        self.assertEqual(compared, 16 * 3 * 2 * 17 * 16)
        self.assertGreater(in_scope, 0)
        self.assertLess(in_scope, compared)

    def test_duplicate_articles_do_not_stand_in_for_a_source(self):
        library = source_library(self.folder)
        policy = {"mode": "all", "source_ids": []}

        def both_agree(expected: bool) -> None:
            self.assertEqual(counted_before(library, "screen", "A0"), expected)
            self.assertEqual(checked_on_article(library, "screen", "A0"), expected)

        with closing(sqlite3.connect(library)) as conn:
            conn.execute("PRAGMA synchronous=OFF")
            arrange(conn, active={U: True, "S1": True}, links={"A0": {U}}, records={}, policy=policy)
            both_agree(True)                                   # the article is its own witness
            conn.execute("DELETE FROM workflow_article_sources WHERE zotero_key='A0'")
            conn.execute("INSERT INTO workflow_article_sources VALUES ('A1',?)", (U,))
            conn.execute("UPDATE articles SET is_duplicate_of='A0' WHERE zotero_key='A1'")
            conn.commit()
            both_agree(False)                                  # a duplicate row is no witness
            conn.execute("UPDATE articles SET is_duplicate_of=NULL WHERE zotero_key='A1'")
            conn.execute("INSERT INTO workflow_source_records(id,source_id,digest,row_index,filename,original_json,"
                         "article_json,incoming_key,staged_key,outcome,created_at) VALUES "
                         "('r1',?,'d',0,'r.ris','{}','{}','i','s','new','2026-01-01T00:00:00')", (U,))
            conn.execute("UPDATE workflow_sources SET active=0 WHERE id=?", (U,))
            conn.commit()
            both_agree(False)                                  # switched off: out of scope
            conn.execute("UPDATE workflow_sources SET active=1 WHERE id=?", (U,))
            conn.commit()
            both_agree(True)                                   # a witness elsewhere in the library

    def test_a_library_without_source_tables_decides_the_same_way(self):
        library = self.folder / "plain.db"
        db_mod.init_db(library)
        add_articles(library, ("A0",))
        self.assertEqual(checked_on_article(library, "screen", "A0"), counted_before(library, "screen", "A0"))
        self.assertTrue(checked_on_article(library, "screen", "A0"))

        # 来源表被删、阶段设置还在：只剩默认的「未分配来源」一项，再按阶段设置比。
        tampered = source_library(self.folder, "tampered.db", keys=("A0",))
        with closing(sqlite3.connect(tampered)) as conn, conn:
            conn.execute("DROP TABLE workflow_sources")
        for policy in ({"mode": "all", "source_ids": []}, {"mode": "selected", "source_ids": ["S1"]},
                       {"mode": "selected", "source_ids": [U, "S1"]}):
            with self.subTest(policy=policy):
                with closing(sqlite3.connect(tampered)) as conn, conn:
                    conn.execute("UPDATE workflow_state SET stages_json=?", (json.dumps(policies_for("screen", policy)),))
                before = counted_before(tampered, "screen", "A0")
                self.assertEqual(before, policy["mode"] == "all" or U in policy["source_ids"])
                self.assertEqual(checked_on_article(tampered, "screen", "A0"), before)

    def test_with_a_team_write_window_the_decision_goes_through_the_window(self):
        runtime = WorkflowRuntime(None, None, self.folder, None)
        ctx = mock.Mock()
        allowed = mock.patch.object(runtime, "allowed_sources", return_value=["S1", U])
        window = mock.patch.object(review_workflow_api, "_team_inputs", return_value=object())
        by_path = mock.patch.object(store, "connect", side_effect=AssertionError("opened a connection by path"))
        with mock.patch.object(runtime_switches, "SOURCE_SCOPE_FROM_ARTICLE", True), allowed as decide, window, by_path:
            policy = {"mode": "all", "source_ids": []}
            self.assertTrue(runtime._in_source_scope(ctx, "screen", policy, {"S1"}))
            self.assertFalse(runtime._in_source_scope(ctx, "screen", policy, {"S2"}))
            self.assertTrue(runtime._in_source_scope(ctx, "screen", policy, set()))
        decide.assert_called_with(ctx, "screen")
        self.assertEqual(decide.call_count, 3)


class TeamWriteScopeTests(unittest.TestCase):
    """团队保存窗口里的来源范围检查（team_write_checks._require_policy）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="rf_218_scope_team_")
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)
        db_mod._INITIALISED.clear()
        self.addCleanup(db_mod._INITIALISED.clear)

    def refused(self, library: Path, reader, switched: bool) -> bool:
        """开关取 `switched` 时，团队保存窗口的来源检查拒不拒 A0。"""
        operation = TeamOperation(name="member_vote", stage="screen")
        inputs = SimpleNamespace(ctx=SimpleNamespace(owner_db=library), owner_conn=reader)
        with mock.patch.object(runtime_switches, "SOURCE_SCOPE_FROM_ARTICLE", switched):
            try:
                team_write_checks._require_policy(
                    inputs, operation, ("A0",), store._settings_on_conn(reader))
            except team_write_checks.TeamWriteBlocked as exc:
                self.assertEqual((exc.code, exc.item_keys, exc.stage),
                                 ("article_outside_scope", ("A0",), "screen"))
                return True
        return False

    def test_the_team_write_check_decides_the_same_way(self):
        library = source_library(self.folder)
        link_sets = [set(combo) for size in range(len(IDS) + 1) for combo in itertools.combinations(IDS, size)]
        selected = [list(combo) for size in range(len(IDS) + 1) for combo in itertools.combinations(IDS, size)]
        compared = refused = 0
        with closing(sqlite3.connect(library)) as writer, closing(store.connect(library, read_only=True)) as reader:
            writer.execute("PRAGMA synchronous=OFF")          # a fixture, not a library anyone keeps
            for active in itertools.product((False, True), repeat=len(IDS)):
                for records in ({}, {"S2": 1}, {U: 1}):
                    for elsewhere in ((), ("S1", "S3")):
                        for policy in [{"mode": "all", "source_ids": []}] + [
                                {"mode": "selected", "source_ids": chosen} for chosen in selected]:
                            for own_links in link_sets:
                                links = {"A1": {"S1"}, "A2": {"S2"}, "A3": set()}
                                if own_links:
                                    links["A0"] = own_links
                                arrange(writer, active=dict(zip(IDS, active)), links=links, records=records,
                                        policy=policy, referenced_elsewhere=elsewhere)
                                reader.rollback()              # 下一步读到的是刚写进去的样子
                                reader.execute("BEGIN")
                                before = not counted_before_on(reader, "screen", "A0")
                                answers = [self.refused(library, reader, switched) for switched in (False, True)]
                                self.assertEqual(answers, [before, before],
                                                 f"active={active} links={own_links} records={records} "
                                                 f"elsewhere={elsewhere} policy={policy}")
                                compared += 1
                                refused += before
        self.assertEqual(compared, 16 * 3 * 2 * 17 * 16)
        self.assertGreater(refused, 0)
        self.assertLess(refused, compared)

    def test_with_the_switch_on_the_team_write_check_reads_by_key(self):
        library = source_library(self.folder)
        with closing(sqlite3.connect(library)) as writer:
            writer.execute("PRAGMA synchronous=OFF")
            arrange(writer, active={U: True, "S1": True}, links={"A0": {"S1"}, "A1": {"S1"}},
                    records={}, policy={"mode": "all", "source_ids": []})
        with closing(store.connect(library, read_only=True)) as reader:
            reader.execute("BEGIN")
            whole_library = mock.patch.object(
                store, "_sources_on_conn", side_effect=AssertionError("counted the library"))
            all_links = mock.patch.object(
                store, "_source_links_on_conn", side_effect=AssertionError("read every link"))
            with whole_library, all_links:
                self.assertFalse(self.refused(library, reader, True))     # 打开：只按这条文献的键去读
            self.assertFalse(self.refused(library, reader, False))        # 关闭：结论相同
        with closing(sqlite3.connect(library)) as conn, conn:
            conn.execute("UPDATE workflow_sources SET active=0 WHERE id='S1'")
        with closing(store.connect(library, read_only=True)) as reader:
            reader.execute("BEGIN")
            with whole_library, all_links:
                self.assertTrue(self.refused(library, reader, True))
            self.assertTrue(self.refused(library, reader, False))


class SourceScopeRequestTests(unittest.TestCase):
    """真实请求：开关打开与关闭时，能存哪些、拒哪些、为什么拒，都相同。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="rf_218_scope_api_")
        cls._root = Path(cls._tmp.name).resolve()

        def _cleanup_tmp_dir():
            gc.collect()
            db_mod._INITIALISED.clear()
            cls._tmp.cleanup()

        cls.addClassCleanup(_cleanup_tmp_dir)
        for name in ("COBOOKSHELF_DATA_DIR", "REVIEWFLOW_MODE"):
            saved = os.environ.get(name)
            os.environ[name] = str(cls._root) if name == "COBOOKSHELF_DATA_DIR" else "server"

            def _restore(name=name, saved=saved):
                if saved is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = saved

            cls.addClassCleanup(_restore)
        patch = mock.patch.object(main_mod, "DATA_DIR", cls._root)
        patch.start()
        cls.addClassCleanup(patch.stop)
        rt_patch = mock.patch.object(app.state.review_workflow, "data_dir", cls._root)
        rt_patch.start()
        cls.addClassCleanup(rt_patch.stop)
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.addClassCleanup(cls.client.__exit__, None, None, None)
        user = auth_mod.create_user("scope-owner@example.test", PASSWORD)
        cls.headers = {"Authorization": "Bearer " + auth_mod.create_access_token(user["id"], user["username"])}
        cls.username = user["username"]
        cls.tasks = {}
        for switch in ("on", "off"):
            resp = cls.client.post("/api/tasks", json={"name": f"source scope {switch}"}, headers=cls.headers)
            assert resp.status_code in (200, 201), resp.text
            task_id = resp.json()["task_id"]
            cls.tasks[switch] = task_id
            cls._arrange(_screener_db(_task_or_404(task_id), cls.username), task_id)

    @staticmethod
    def _arrange(library: Path, task_id: str) -> None:
        """S1 is in the stage, S2 is switched off, the reserved source has one original record."""
        store.migrate(library)
        review_imports.migrate(library)
        add_articles(library, KEYS)
        with closing(sqlite3.connect(library)) as conn, conn:
            for source_id in ("S1", "S2"):
                conn.execute("INSERT INTO workflow_sources(id,name,normalized_name,active,created_at) VALUES (?,?,?,1,?)",
                             (source_id, f"Source {source_id}", f"{source_id}-{task_id}", "2026-01-01T00:00:00"))
            conn.execute("UPDATE workflow_sources SET active=0 WHERE id='S2'")
            conn.execute("DELETE FROM workflow_article_sources")
            conn.executemany("INSERT INTO workflow_article_sources VALUES (?,?)",
                             [("K1", "S1"), ("K2", U), ("K4", "S2")])        # K3 has no source record at all
            conn.execute(
                "INSERT INTO workflow_source_records(id,source_id,digest,row_index,filename,original_json,"
                "article_json,incoming_key,staged_key,outcome,created_at) VALUES ('r1',?,'d',0,'r.ris','{}','{}',"
                "'i','s','new','2026-01-01T00:00:00')", (U,))
            stages = {name: {"mode": "all", "source_ids": []} for name in STAGES}
            stages["screen"] = {"mode": "selected", "source_ids": ["S1", U]}
            conn.execute("UPDATE workflow_state SET stages_json=?", (json.dumps(stages),))

    def _save(self, task_id: str, key: str):
        return self.client.post(f"/api/tasks/{task_id}/decisions",
                                json={"zotero_key": key, "decision": "include"}, headers=self.headers)

    def _answers(self, task_id: str) -> list[tuple[int, str]]:
        out = []
        for key in KEYS:
            resp = self._save(task_id, key)
            body = json.dumps(resp.json(), sort_keys=True, ensure_ascii=False).replace(task_id, "TASK")
            out.append((resp.status_code, re.sub(r"T\d{2}:\d{2}:\d{2}", "T<TIME>", body)))
        return out

    def test_saves_are_accepted_and_refused_the_same_way(self):
        with mock.patch.object(runtime_switches, "SOURCE_SCOPE_FROM_ARTICLE", False):
            off = self._answers(self.tasks["off"])
        with mock.patch.object(runtime_switches, "SOURCE_SCOPE_FROM_ARTICLE", True):
            on = self._answers(self.tasks["on"])
        self.assertEqual([code for code, _ in on], [200, 200, 200, 409])
        self.assertEqual(on, off)
        self.assertIn("article_outside_scope", on[3][1])

    def test_with_the_switch_on_a_save_never_counts_the_library(self):
        task_id = self.tasks["on"]
        counted = mock.patch.object(app.state.review_workflow, "allowed_sources",
                                    side_effect=AssertionError("counted the library"))
        with mock.patch.object(runtime_switches, "SOURCE_SCOPE_FROM_ARTICLE", True), counted as decide:
            self.assertEqual(self._save(task_id, "K1").status_code, 200)
            self.assertEqual(self._save(task_id, "K3").status_code, 200)
            refused = self._save(task_id, "K4")
        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertIn("article_outside_scope", refused.text)
        decide.assert_not_called()

    def test_with_the_switch_off_a_save_counts_the_library_as_before(self):
        task_id = self.tasks["off"]
        counted = mock.patch.object(app.state.review_workflow, "allowed_sources",
                                    wraps=app.state.review_workflow.allowed_sources)
        with mock.patch.object(runtime_switches, "SOURCE_SCOPE_FROM_ARTICLE", False), counted as decide:
            self.assertEqual(self._save(task_id, "K1").status_code, 200)
            refused = self._save(task_id, "K4")
        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertGreaterEqual(decide.call_count, 2)


if __name__ == "__main__":
    unittest.main()
