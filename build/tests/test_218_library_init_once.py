# -*- coding: utf-8 -*-
"""2.1.8 建库自检每个库只做一次的回归（coscreen/db.py 的 init_db）。

筛选员库的每一个请求都先调 init_db：建表、装票版本账本、把超长的文献键改名。
这三件事只有库变了才有可做的，却每次都从头查一遍，查的量随文献数增长。现在
三件事都做成之后记下库的版本（结构版本、文献目录版本、账本身份），版本没变
就不再做。本文件钉住：

- 没变的库不再做；存决定、读进度这些日常操作不会让它重做；
- 表被删、别处新进了超长键的文献、换了文件、账本被删、文件没了，都会重做，
  重做之后照常能存能读；
- 装账本、改键任何一步失败都不算做完，下一次照旧重试；
- 认不出「变没变」的库（没有文献目录、目录触发器不全）每次照旧做；
- 记住的库有数量上限，忘掉的库再用到时重做一遍；
- 开关关闭时每次都做；
- 请求里有现成连接时，这次检查不再开新连接；真实请求暖机之后不再重复这段
  起步工作，库在两次请求之间被弄坏时下一次请求会把它修好。

账本的完整核对同样只在这个版本上做一次（coscreen.db 的 _ledger_state）：

- 存决定只改账本的行、不改库的版本：之后每个连接都不再逐行核对账本；
- 文献目录变了：下一个连接重新完整核对；
- 换进来一个没有账本的库（哪怕结构版本恰好相同）：照样认出来并重装；
- 账本被外部弄坏时，可信的读取方（library_id）仍然自己核对、仍然拒绝。
"""

from __future__ import annotations

import gc
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import db as db_mod  # noqa: E402
from coscreen import request_connections  # noqa: E402
from coscreen import review_workflow  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402
from custom_backend.main import _screener_db, _task_or_404, app  # noqa: E402

PASSWORD = "R218-Init-Once!!"


def task_library(folder: Path, name: str = "owner.db", articles: tuple = ()) -> Path:
    """A screening library the way the product ends up with one: tables, then the article catalogue."""
    library = folder / name
    db_mod.init_db(library)
    review_workflow.migrate(library)
    for key in articles:
        insert_article(library, key)
    db_mod.init_db(library)
    return library


def insert_article(library: Path, key: str, title: str = "Record") -> None:
    """A writer outside the product's own entry points (as another process would be)."""
    with closing(sqlite3.connect(library)) as conn, conn:
        conn.execute("INSERT INTO articles(zotero_key,title,import_order) VALUES (?,?,1)", (key, title))


def column(library: Path, sql: str) -> list:
    with closing(sqlite3.connect(library)) as conn:
        return [row[0] for row in conn.execute(sql).fetchall()]


def table_exists(library: Path, table: str) -> bool:
    return bool(column(library, f"SELECT 1 FROM sqlite_master WHERE type='table' AND name='{table}'"))


def ledger_id(library: Path) -> str | None:
    rows = column(library, "SELECT library_id FROM team_vote_revision_meta WHERE singleton=1")
    return rows[0] if rows else None


def remember_calls(work) -> tuple[int, int]:
    """Run `work`; report how often init_db reached its ledger step and its key-migration step."""
    with mock.patch.object(db_mod, "migrate_overlong_keys", wraps=db_mod.migrate_overlong_keys) as migrate, \
            mock.patch.object(db_mod.team_vote_ledger, "install_in_db",
                              wraps=db_mod.team_vote_ledger.install_in_db) as install:
        work()
    return migrate.call_count, install.call_count


class LibraryInitOnceTests(unittest.TestCase):
    """不经过 HTTP：init_db 什么时候做、什么时候不做。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="rf_218_init_once_")
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)
        db_mod._INITIALISED.clear()
        self.addCleanup(db_mod._INITIALISED.clear)
        # 这些用例说的是「启动检查每个库只做一次」开着时的样子；总开关关着跑整套时也要照常验。
        switched_on = mock.patch.object(db_mod.runtime_switches, "LIBRARY_CHECK_ONCE", True)
        switched_on.start()
        self.addCleanup(switched_on.stop)

    def test_a_library_is_checked_every_time_until_it_can_be_recognised(self):
        library = self.folder / "owner.db"
        self.assertEqual(remember_calls(lambda: db_mod.init_db(library)), (1, 1))   # 新库：两步都做
        self.assertEqual(db_mod._INITIALISED, {})        # 还没有文献目录，认不出「变没变」
        review_workflow.migrate(library)                 # 文献目录在第一次用到时装上
        self.assertEqual(remember_calls(lambda: db_mod.init_db(library)), (1, 1))
        self.assertEqual(remember_calls(lambda: db_mod.init_db(library)), (0, 0))
        self.assertEqual(remember_calls(lambda: db_mod.init_db(library)), (0, 0))

    def test_an_unchanged_library_is_left_alone(self):
        library = task_library(self.folder, articles=("K1",))
        db_mod.save_decision(library, "K1", "include")          # 存决定不改动文献目录
        db_mod.save_decision(library, "K1", "exclude", notes="changed my mind")
        self.assertEqual(remember_calls(lambda: db_mod.init_db(library)), (0, 0))
        self.assertEqual(db_mod.get_decision(library, "K1")["decision"], "exclude")

    def test_a_dropped_table_is_rebuilt(self):
        for table in ("meta", "review_qual_categories"):   # one from each schema script init_db runs
            with self.subTest(table=table):
                library = task_library(self.folder, f"{table}.db")
                self.assertEqual(remember_calls(lambda: db_mod.init_db(library)), (0, 0))
                with closing(sqlite3.connect(library)) as conn, conn:
                    conn.execute(f"DROP TABLE {table}")
                self.assertEqual(remember_calls(lambda: db_mod.init_db(library)), (1, 1))
                self.assertTrue(table_exists(library, table))
                self.assertEqual(remember_calls(lambda: db_mod.init_db(library)), (0, 0))

    def test_an_article_added_elsewhere_with_a_too_long_key_is_renamed(self):
        library = task_library(self.folder)
        too_long = "L" * (db_mod.KEY_MAX_LEN + 5)
        insert_article(library, too_long)
        self.assertEqual(remember_calls(lambda: db_mod.init_db(library)), (1, 1))
        keys = column(library, "SELECT zotero_key FROM articles")
        self.assertEqual(len(keys), 1)
        self.assertLessEqual(len(keys[0]), db_mod.KEY_MAX_LEN)
        self.assertEqual(column(library, "SELECT zotero_key FROM workflow_article_sources"), keys)
        self.assertEqual(remember_calls(lambda: db_mod.init_db(library)), (0, 0))

    def test_a_replaced_file_is_initialised(self):
        library = task_library(self.folder, articles=("K1",))
        first_id = ledger_id(library)
        # 另一个库换进来：还没装文献目录，带一条超长键的文献。
        other = self.folder / "other.db"
        db_mod.init_db(other)
        insert_article(other, "O" * (db_mod.KEY_MAX_LEN + 5))
        os.replace(other, library)
        self.assertEqual(remember_calls(lambda: db_mod.init_db(library)), (1, 1))
        self.assertTrue(table_exists(library, "decisions"))
        keys = column(library, "SELECT zotero_key FROM articles")
        self.assertEqual(len(keys), 1)
        self.assertLessEqual(len(keys[0]), db_mod.KEY_MAX_LEN)
        self.assertIsNotNone(ledger_id(library))
        self.assertNotEqual(ledger_id(library), first_id)

        review_workflow.migrate(library)                # 文献目录装上之后才认得出这个库
        self.assertEqual(remember_calls(lambda: db_mod.init_db(library)), (1, 1))
        self.assertEqual(remember_calls(lambda: db_mod.init_db(library)), (0, 0))

    def test_another_library_with_the_same_versions_swapped_in_is_noticed(self):
        library = task_library(self.folder, articles=("K1",))
        twin = task_library(self.folder, "twin.db", articles=("T1",))
        own, other = db_mod._library_version(library), db_mod._library_version(twin)
        self.assertEqual(own[:2], other[:2])           # 同样的发展过程：结构版本、目录版本都相同
        self.assertNotEqual(own[2], other[2])          # 只有账本身份不同
        os.replace(twin, library)
        self.assertEqual(remember_calls(lambda: db_mod.init_db(library)), (1, 1))
        self.assertEqual(ledger_id(library), other[2])
        self.assertEqual(remember_calls(lambda: db_mod.init_db(library)), (0, 0))

    def test_a_library_whose_ledger_is_gone_gets_a_new_one(self):
        library = task_library(self.folder, articles=("K1",))
        first_id = ledger_id(library)
        backup = self.folder / "backup.db"
        with closing(sqlite3.connect(library)) as source, closing(sqlite3.connect(backup)) as target:
            source.backup(target)
        with closing(sqlite3.connect(backup)) as conn, conn:
            for name in column(backup, "SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE '%_tvr_%'"):
                conn.execute(f"DROP TRIGGER {name}")
            conn.execute("DROP TABLE team_vote_revision_meta")
            conn.execute("DROP TABLE team_vote_revisions")
        os.replace(backup, library)
        self.assertEqual(remember_calls(lambda: db_mod.init_db(library)), (1, 1))
        self.assertIsNotNone(ledger_id(library))
        self.assertNotEqual(ledger_id(library), first_id)
        self.assertEqual(remember_calls(lambda: db_mod.init_db(library)), (0, 0))
        db_mod.save_decision(library, "K1", "exclude")

    def test_a_deleted_file_is_rebuilt(self):
        library = task_library(self.folder, articles=("K1",))
        for name in os.listdir(self.folder):
            os.unlink(self.folder / name)
        self.assertEqual(remember_calls(lambda: db_mod.init_db(library)), (1, 1))
        self.assertTrue(table_exists(library, "articles"))
        self.assertIsNotNone(ledger_id(library))
        with closing(db_mod._connect(library)) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM articles").fetchone()[0], 0)

    def test_a_failed_step_is_tried_again_next_time(self):
        library = task_library(self.folder)
        broken = {"ledger": mock.patch.object(db_mod.team_vote_ledger, "install_in_db",
                                              side_effect=sqlite3.OperationalError("injected")),
                  "keys": mock.patch.object(db_mod, "migrate_overlong_keys",
                                            side_effect=ValueError("injected"))}
        for step, patcher in broken.items():
            with self.subTest(step=step):
                db_mod._INITIALISED.clear()
                with patcher:
                    db_mod.init_db(library)            # 降级：不上抛
                self.assertEqual(db_mod._INITIALISED, {})   # 没做完的不算做完
                self.assertEqual(remember_calls(lambda: db_mod.init_db(library)), (1, 1))
                self.assertEqual(remember_calls(lambda: db_mod.init_db(library)), (0, 0))

    def test_libraries_that_cannot_be_recognised_are_checked_every_time(self):
        plain = self.folder / "plain.db"
        db_mod.init_db(plain)                           # 没有文献目录
        for _ in range(2):
            self.assertEqual(remember_calls(lambda: db_mod.init_db(plain)), (1, 1))

        no_triggers = task_library(self.folder, "no-triggers.db")   # 文献增删改不留版本痕迹
        with closing(sqlite3.connect(no_triggers)) as conn, conn:
            for name in db_mod._CATALOG_TRIGGERS:
                conn.execute(f"DROP TRIGGER {name}")
        for _ in range(2):
            self.assertEqual(remember_calls(lambda: db_mod.init_db(no_triggers)), (1, 1))

    def test_only_a_bounded_number_of_libraries_is_remembered(self):
        with mock.patch.object(db_mod, "_INITIALISED_LIMIT", 2):
            libraries = [task_library(self.folder, f"library{index}.db") for index in range(4)]
            self.assertLessEqual(len(db_mod._INITIALISED), 2)
            # 忘掉的库再用到时重做一遍；先记住的先忘。
            self.assertEqual(remember_calls(lambda: db_mod.init_db(libraries[0])), (1, 1))
            self.assertEqual(remember_calls(lambda: db_mod.init_db(libraries[3])), (0, 0))
            self.assertLessEqual(len(db_mod._INITIALISED), 2)
        for library in libraries:
            insert_article(library, "K1")
            db_mod.save_decision(library, "K1", "include")

    def test_switch_off_checks_every_time(self):
        library = task_library(self.folder)
        with mock.patch.object(db_mod.runtime_switches, "LIBRARY_CHECK_ONCE", False):
            for _ in range(2):
                self.assertEqual(remember_calls(lambda: db_mod.init_db(library)), (1, 1))

    def test_the_ledger_is_verified_in_full_once_per_library_version(self):
        library = task_library(self.folder, articles=("K1",))
        verified = mock.patch.object(db_mod.team_vote_ledger, "ledger_state",
                                     wraps=db_mod.team_vote_ledger.ledger_state)
        with verified as verify:
            for note in ("first", "second", "third"):      # saving changes ledger rows, not the library version
                db_mod.save_decision(library, "K1", "include", notes=note)
                with closing(db_mod._connect(library)) as conn:
                    self.assertEqual(db_mod.get_decision(library, "K1")["notes"], note)
            self.assertEqual(verify.call_count, 0)
            insert_article(library, "K2")                  # the article catalogue changed
            with closing(db_mod._connect(library)) as conn:
                pass
            self.assertGreater(verify.call_count, 0)       # verified in full again
            db_mod.init_db(library)                        # done again, and the new version remembered
            settled = verify.call_count
            for _ in range(2):
                with closing(db_mod._connect(library)) as conn:
                    pass
            self.assertEqual(verify.call_count, settled)

    def test_with_the_switch_off_every_connection_verifies_the_ledger(self):
        library = task_library(self.folder, articles=("K1",))
        verified = mock.patch.object(db_mod.team_vote_ledger, "ledger_state",
                                     wraps=db_mod.team_vote_ledger.ledger_state)
        with mock.patch.object(db_mod.runtime_switches, "LIBRARY_CHECK_ONCE", False), verified as verify:
            for _ in range(3):
                with closing(db_mod._connect(library)) as conn:
                    pass
            self.assertEqual(verify.call_count, 3)

    def test_a_library_swapped_in_without_a_ledger_is_still_recognised_on_connect(self):
        library = task_library(self.folder, articles=("K1",))
        first_id = ledger_id(library)
        backup = self.folder / "backup.db"
        with closing(sqlite3.connect(library)) as source, closing(sqlite3.connect(backup)) as target:
            source.backup(target)
        with closing(sqlite3.connect(library)) as source:
            cookie = source.execute("PRAGMA schema_version").fetchone()[0]
        with closing(sqlite3.connect(backup)) as conn, conn:
            for name in column(backup, "SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE '%_tvr_%'"):
                conn.execute(f"DROP TRIGGER {name}")
            conn.execute("DROP TABLE team_vote_revision_meta")
            conn.execute("DROP TABLE team_vote_revisions")
            conn.execute(f"PRAGMA schema_version = {int(cookie)}")   # the same structure version as before
        os.replace(backup, library)
        with closing(db_mod._connect(library)) as conn:      # connect alone: init_db is not called
            self.assertEqual(db_mod.team_vote_ledger.ledger_state(conn), "installed")
        self.assertIsNotNone(ledger_id(library))
        self.assertNotEqual(ledger_id(library), first_id)
        db_mod.save_decision(library, "K1", "exclude")

    def test_trusted_reads_still_verify_the_ledger_themselves(self):
        library = task_library(self.folder, articles=("K1",))
        db_mod.save_decision(library, "K1", "include")
        with closing(sqlite3.connect(library)) as conn, conn:
            conn.execute("UPDATE team_vote_revisions SET revision=revision+5 WHERE stage='stage1'")
        with closing(db_mod._connect(library)) as conn:      # ordinary use goes on
            self.assertIsNotNone(conn.execute("SELECT decision FROM decisions WHERE zotero_key='K1'").fetchone())
        with closing(db_mod._connect(library)) as conn:
            with self.assertRaises(db_mod.team_vote_ledger.VoteLedgerUnavailable):
                db_mod.team_vote_ledger.library_id(conn)     # a trusted read checks the rows and refuses

    def test_inside_a_request_the_check_borrows_the_request_connection(self):
        library = task_library(self.folder)
        real_connect = sqlite3.connect
        opened = []

        def counting(database, *args, **kwargs):
            opened.append(str(database))
            return real_connect(database, *args, **kwargs)

        with mock.patch.object(request_connections, "ENABLED", True), \
                mock.patch.object(sqlite3, "connect", counting), \
                request_connections.shared_connections():
            db_mod._connect(library).close()        # this request's connection, handed back idle
            opened.clear()
            try:
                db_mod.init_db(library)
                self.assertEqual(opened, [])
            finally:
                request_connections.release()
        self.assertFalse(any(name.endswith(("-wal", "-shm")) for name in os.listdir(self.folder)))


class LibraryInitInRequestTests(unittest.TestCase):
    """真实请求：暖机之后不再重复起步工作；库被弄坏时下一次请求修好。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="rf_218_init_once_api_")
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
        user = auth_mod.create_user("init-once-owner@example.test", PASSWORD)
        cls.headers = {"Authorization": "Bearer " + auth_mod.create_access_token(user["id"], user["username"])}
        cls.username = user["username"]
        resp = cls.client.post("/api/tasks", json={"name": "init once"}, headers=cls.headers)
        assert resp.status_code in (200, 201), resp.text
        cls.task_id = resp.json()["task_id"]
        cls.library = _screener_db(_task_or_404(cls.task_id), cls.username)
        with closing(db_mod._connect(cls.library)) as conn, conn:
            for index in range(1, 6):
                conn.execute("INSERT OR IGNORE INTO articles(zotero_key,title,import_order) VALUES (?,?,?)",
                             (f"K{index}", f"Record {index}", index))

    def setUp(self):
        # 同上：这里说的也是开关开着时的样子。
        switched_on = mock.patch.object(db_mod.runtime_switches, "LIBRARY_CHECK_ONCE", True)
        switched_on.start()
        self.addCleanup(switched_on.stop)

    def _save(self, key):
        return self.client.post(f"/api/tasks/{self.task_id}/decisions",
                                json={"zotero_key": key, "decision": "include"}, headers=self.headers)

    def test_warm_requests_stop_repeating_the_start_up_work(self):
        for key in ("K1", "K2"):                    # the first request also installs the article catalogue
            self.assertEqual(self._save(key).status_code, 200)
        self.assertEqual(remember_calls(lambda: self._save("K3")), (0, 0))
        with mock.patch.object(db_mod.runtime_switches, "LIBRARY_CHECK_ONCE", False):
            ledger, keys = remember_calls(lambda: self._save("K4"))
        self.assertGreater(ledger, 0)               # 开关关闭：每个请求照旧每次都做
        self.assertEqual(ledger, keys)
        self.assertEqual(remember_calls(lambda: self._save("K5")), (0, 0))

    def test_a_table_removed_between_requests_is_back_on_the_next_one(self):
        for key in ("K1", "K2"):                    # warm: by now the library is remembered
            self.assertEqual(self._save(key).status_code, 200)
        self.assertIn(db_mod._library_key(self.library), db_mod._INITIALISED)
        with closing(sqlite3.connect(self.library)) as conn, conn:
            conn.execute("DROP TABLE meta")            # only init_db rebuilds this one
        self.assertFalse(table_exists(self.library, "meta"))
        ledger, keys = remember_calls(lambda: self._save("K2"))
        self.assertGreater(ledger, 0)
        self.assertEqual(ledger, keys)
        self.assertTrue(table_exists(self.library, "meta"))
        progress = self.client.get(f"/api/tasks/{self.task_id}/progress", headers=self.headers)
        self.assertEqual(progress.status_code, 200, progress.text)
        self.assertEqual(remember_calls(lambda: self._save("K3")), (0, 0))


if __name__ == "__main__":
    unittest.main()
