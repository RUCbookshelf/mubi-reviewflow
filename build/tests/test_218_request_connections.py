# -*- coding: utf-8 -*-
"""2.1.8 筛选类请求共用数据库连接的回归（coscreen/request_connections.py 与三个开连接的入口）。

保存一个决定过去打开 42 个数据库连接。现在筛选类路由的请求内，调用方关闭
的连接留给同一请求的下一位调用方，响应开始返回时整组关闭。本文件钉住：

- 请求段之外三个入口的行为一字不变（普通连接、用完即关）；
- 同一请求、同一打开方式拿到同一个连接；打开方式不同、或上一位还没交还，
  拿到的是另一个连接；
- 交还的连接与新建的一样干净：未结束的事务回滚；改过连接设置、行工厂、
  附加了数据库、建了临时表、登记了函数的连接真正关闭，不往下传；
- 连续关闭两次无害；响应开始后不再留连接；仍在调用方手里的连接等它交还
  时才关；
- 中间件只对路由表内的请求建立请求组，表外路由与开关关闭时什么都不留；
- 真实请求：开关打开时打开的连接数明显少于关闭时，两种情况下各接口的
  回答相同；响应返回后任务库文件即可改名（Windows 下被打开的文件改不了名）。
"""

from __future__ import annotations

import asyncio
import contextvars
import gc
import json
import os
import re
import sqlite3
import sys
import tempfile
import threading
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
from coscreen import task_collaboration  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402
from custom_backend.main import SharedConnectionsMiddleware, _screener_db, _task_or_404, app  # noqa: E402

PASSWORD = "R218-Shared-Conn!!"


def closed(connection) -> bool:
    """A connection that can no longer run a statement."""
    try:
        connection.execute("SELECT 1")
    except sqlite3.ProgrammingError:
        return True
    return False


def make_libraries(folder: Path) -> tuple[Path, Path]:
    library = folder / "owner.db"
    db_mod.init_db(library)
    task_dir = folder / "task"
    task_dir.mkdir()
    task_collaboration.initialize_task_store(task_dir, task_id="task-1", owner_user_id=1, owner_username="owner")
    return library, task_dir / task_collaboration.DB_FILENAME


class SharedConnectionScopeTests(unittest.TestCase):
    """不经过 HTTP：三个入口在一个请求段里怎么交接连接。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="rf_218_shared_")
        self.addCleanup(self._tmp.cleanup)
        self.library, self.collaboration = make_libraries(Path(self._tmp.name))
        patch = mock.patch.object(request_connections, "ENABLED", True)
        patch.start()
        self.addCleanup(patch.stop)

    def openers(self):
        """Three factories, by the way they open the file."""
        return (
            ("screener library, read and write", lambda: db_mod._connect(self.library)),
            ("workflow library, read only", lambda: review_workflow.connect(self.library, read_only=True)),
            ("workflow library, read and write", lambda: review_workflow.connect(self.library)),
            ("collaboration library, read only", lambda: task_collaboration._connect(self.collaboration, read_only=True)),
            ("collaboration library, read and write", lambda: task_collaboration._connect(self.collaboration)),
        )

    def test_outside_a_request_nothing_is_kept(self):
        for name, opener in self.openers():
            with self.subTest(name):
                self.assertIsNone(request_connections.take("screener-library", self.library))
                self.assertEqual(request_connections.connect_options(), {})
                with closing(opener()) as first:
                    self.assertNotIsInstance(first, request_connections.KeptConnection)
                self.assertTrue(closed(first))

    def test_switch_off_keeps_nothing(self):
        with mock.patch.object(request_connections, "ENABLED", False):
            with request_connections.shared_connections():
                for name, opener in self.openers():
                    with self.subTest(name), closing(opener()) as first:
                        self.assertNotIsInstance(first, request_connections.KeptConnection)
                    self.assertTrue(closed(first))

    def test_a_connection_whose_settings_cannot_be_read_is_left_to_its_caller(self):
        """A damaged file: the caller's own first read reports it, and the caller closes the connection."""
        broken = self.library.with_name("broken.db")
        broken.write_bytes(b"this is not a sqlite database at all........")
        real_connect = sqlite3.connect
        made = []

        def remembering(database, *args, **kwargs):
            connection = real_connect(database, *args, **kwargs)
            made.append(connection)
            return connection

        openers = (("screener library", lambda: db_mod._connect(broken)),
                   ("workflow library", lambda: review_workflow.connect(broken)),
                   ("collaboration library", lambda: task_collaboration._connect(broken)))
        with mock.patch.object(sqlite3, "connect", remembering), request_connections.shared_connections():
            for name, opener in openers:
                with self.subTest(name):
                    made.clear()
                    with self.assertRaises(sqlite3.DatabaseError):
                        with closing(opener()) as conn:
                            conn.execute("SELECT 1 FROM sqlite_master")   # the caller's first read
                    self.assertEqual(len(made), 1)
                    self.assertTrue(closed(made[0]))

    def test_the_next_caller_gets_the_same_connection(self):
        with request_connections.shared_connections():
            for name, opener in self.openers():
                with self.subTest(name):
                    first = opener()
                    first.close()
                    self.assertFalse(closed(first))
                    second = opener()
                    self.assertIs(second, first)
                    second.close()
            self.assertFalse(closed(first))
        self.assertTrue(closed(first))

    def test_workflow_alias_reuses_the_resolved_library(self):
        # Emulate an 8.3 alias without requiring short names on this volume.
        alias = self.library.with_name("alias.db")
        for read_only in (True, False):
            with self.subTest(read_only=read_only), request_connections.shared_connections():
                with closing(review_workflow.connect(self.library, read_only=read_only)) as first:
                    self.assertFalse(closed(first))
                with mock.patch.object(Path, "resolve", return_value=self.library.resolve()):
                    with closing(review_workflow.connect(alias, read_only=read_only)) as second:
                        self.assertIs(second, first)
            self.assertTrue(closed(first))

    def test_opened_differently_or_still_held_means_another_connection(self):
        with request_connections.shared_connections():
            held = db_mod._connect(self.library)
            nested = db_mod._connect(self.library)
            self.assertIsNot(nested, held)
            read_only = review_workflow.connect(self.library, read_only=True)
            self.assertIsNot(read_only, held)
            held.close()
            after_hand_back = db_mod._connect(self.library)
            self.assertIs(after_hand_back, held)          # the first one was handed back
            self.assertIsNot(after_hand_back, nested)     # the second one was not
            for connection in (nested, read_only, after_hand_back):
                self.assertEqual(connection.execute("SELECT 1").fetchone()[0], 1)
                connection.close()

    def test_unfinished_work_is_rolled_back_when_handed_back(self):
        with closing(db_mod._connect(self.library)) as conn:
            conn.execute("CREATE TABLE probe(x INTEGER)")
        with request_connections.shared_connections():
            first = db_mod._connect(self.library)
            first.execute("INSERT INTO probe VALUES (1)")
            self.assertTrue(first.in_transaction)
            first.close()
            second = db_mod._connect(self.library)
            self.assertFalse(second.in_transaction)
            self.assertEqual(second.execute("SELECT COUNT(*) FROM probe").fetchone()[0], 0)
            second.close()
        # the same numbers a real close leaves behind
        plain = db_mod._connect(self.library)
        plain.execute("INSERT INTO probe VALUES (1)")
        plain.close()
        with closing(db_mod._connect(self.library)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM probe").fetchone()[0], 0)

    def test_a_connection_its_caller_changed_is_not_passed_on(self):
        changes = (
            ("foreign keys switched off", lambda c: c.execute("PRAGMA foreign_keys=OFF"),
             lambda c: c.execute("PRAGMA foreign_keys").fetchone()[0] != 1),
            ("made read only", lambda c: c.execute("PRAGMA query_only=ON"),
             lambda c: c.execute("PRAGMA query_only").fetchone()[0] != 0),
            ("another busy timeout", lambda c: c.execute("PRAGMA busy_timeout=1"),
             lambda c: c.execute("PRAGMA busy_timeout").fetchone()[0] == 1),
            ("row factory", lambda c: setattr(c, "row_factory", sqlite3.Row),
             lambda c: c.row_factory is not None),
            ("attached database", lambda c: c.execute("ATTACH DATABASE ':memory:' AS extra"),
             lambda c: not {row[1] for row in c.execute("PRAGMA database_list")} <= {"main", "temp"}),
            ("temporary table", lambda c: c.execute("CREATE TEMP TABLE scratch(x)"),
             lambda c: c.execute("SELECT 1 FROM sqlite_temp_master").fetchone() is not None),
            ("registered function", lambda c: c.create_function("probe_now", 0, lambda: 1),
             None),
        )
        for name, change, leftover in changes:
            with self.subTest(name), request_connections.shared_connections():
                first = db_mod._connect(self.library)
                change(first)
                first.close()
                second = db_mod._connect(self.library)
                self.assertIsNot(second, first)
                if leftover is None:
                    with self.assertRaises(sqlite3.OperationalError):
                        second.execute("SELECT probe_now()")
                else:
                    self.assertFalse(leftover(second))
                second.close()
            self.assertTrue(closed(first))       # left with the request set, not with the file

    def test_the_library_file_on_disk_is_complete_when_the_request_ends(self):
        with closing(db_mod._connect(self.library)) as conn:
            conn.execute("CREATE TABLE probe(x INTEGER)")
        with request_connections.shared_connections():
            writer = db_mod._connect(self.library)
            reader = review_workflow.connect(self.library, read_only=True)
            writer.execute("INSERT INTO probe VALUES (1)")
            writer.commit()
            writer.close()
            self.assertEqual([row[0] for row in reader.execute("SELECT x FROM probe")], [1])
            reader.close()                 # handed back after the writer: closed before it
        side_files = [name for name in os.listdir(self.library.parent)
                      if name.startswith(self.library.name) and name != self.library.name]
        self.assertEqual(side_files, [])  # nothing left in a write-ahead log
        copy = self.library.with_name("copy.db")
        copy.write_bytes(self.library.read_bytes())
        with closing(sqlite3.connect(copy)) as conn:      # the file alone, as a backup or task package takes it
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM probe").fetchone()[0], 1)

    def test_closing_twice_is_harmless(self):
        with request_connections.shared_connections():
            first = db_mod._connect(self.library)
            first.close()
            first.close()
            second = db_mod._connect(self.library)
            self.assertIs(second, first)
            self.assertEqual(second.execute("SELECT 1").fetchone()[0], 1)
            second.close()

    def test_a_connection_being_handed_back_is_not_closed_under_its_feet(self):
        """The request may end while another thread is still handing a connection back."""
        entered, proceed, outcome = threading.Event(), threading.Event(), []
        restore = request_connections._as_new

        def slow_restore(connection):
            entered.set()
            proceed.wait(10)
            return restore(connection)

        with mock.patch.object(request_connections, "_as_new", slow_restore), request_connections.shared_connections():
            held = db_mod._connect(self.library)
            handing = threading.Thread(target=lambda: outcome.append(self._quietly(held.close)))
            handing.start()
            self.assertTrue(entered.wait(10))
            request_connections.release()               # the response starts now
            self.assertFalse(closed(held))               # nobody closes it while it is being handed back
            proceed.set()
            handing.join(10)
            request_connections.release()               # a second time changes nothing
        self.assertEqual(outcome, [None])
        self.assertTrue(closed(held))

    @staticmethod
    def _quietly(work):
        try:
            work()
        except Exception as exc:                        # noqa: BLE001 - reported by the caller
            return exc
        return None

    def test_handing_back_and_ending_the_request_many_times_over_never_clash(self):
        errors = []
        for _ in range(300):
            with request_connections.shared_connections():
                request = request_connections._REQUEST.get()
                held = db_mod._connect(self.library)
                handing = threading.Thread(target=lambda: errors.append(self._quietly(held.close)))
                handing.start()
                request.close()
                handing.join(10)
            self.assertTrue(closed(held))
        self.assertEqual(errors, [None] * 300)

    def test_nothing_is_kept_once_the_response_has_started(self):
        with request_connections.shared_connections():
            held = db_mod._connect(self.library)
            idle = db_mod._connect(self.library)        # a second one: the first is still held
            self.assertIsNot(idle, held)
            idle.close()
            request_connections.release()
            self.assertTrue(closed(idle))
            later = db_mod._connect(self.library)
            self.assertNotIsInstance(later, request_connections.KeptConnection)
            later.close()
            self.assertTrue(closed(later))
            self.assertFalse(closed(held))
            held.close()
        self.assertTrue(closed(held))

    def test_leaving_the_scope_closes_what_a_caller_still_holds(self):
        held = None
        with request_connections.shared_connections():
            held = db_mod._connect(self.library)
            idle = db_mod._connect(self.library)        # a second one: the first is still held
            self.assertIsNot(idle, held)
            idle.close()
        self.assertTrue(closed(idle))
        self.assertFalse(closed(held))          # it stays with its caller until the caller closes it
        self.assertEqual(held.execute("SELECT 1").fetchone()[0], 1)
        held.close()
        self.assertTrue(closed(held))

    def test_a_connection_made_in_another_thread_is_reused(self):
        opened = []

        def in_a_worker():
            connection = db_mod._connect(self.library)
            opened.append(connection)
            connection.close()

        with request_connections.shared_connections():
            # the server's worker threads run with a copy of the request's context
            worker = threading.Thread(target=contextvars.copy_context().run, args=(in_a_worker,))
            worker.start()
            worker.join()
            on_the_main_thread = db_mod._connect(self.library)
            self.assertIs(on_the_main_thread, opened[0])
            self.assertEqual(on_the_main_thread.execute("SELECT 1").fetchone()[0], 1)
            on_the_main_thread.close()
        self.assertTrue(closed(opened[0]))


class SharedConnectionMiddlewareTests(unittest.TestCase):
    """中间件只为路由表里的请求建立请求组。"""

    def setUp(self):
        patch = mock.patch.object(request_connections, "ENABLED", True)
        patch.start()
        self.addCleanup(patch.stop)

    @staticmethod
    def run_route(method, path, inner):
        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            pass

        asyncio.run(SharedConnectionsMiddleware(inner)({"type": "http", "method": method, "path": path}, receive, send))

    def test_listed_routes_share_and_stop_sharing_at_the_response_start(self):
        seen = []

        async def inner(scope, receive, send):
            seen.append(("inside the endpoint", request_connections._REQUEST.get() is not None,
                         request_connections.connect_options() != {}))
            await send({"type": "http.response.start", "status": 200, "headers": []})
            seen.append(("streaming the body", request_connections._REQUEST.get() is not None,
                         request_connections.connect_options() != {}))
            await send({"type": "http.response.body", "body": b""})

        for method, path in (("POST", "/api/tasks/t1/decisions"),
                             ("POST", "/api/tasks/t1/decisions/batch"),
                             ("POST", "/api/tasks/t1/stage2/decisions/batch"),
                             ("GET", "/api/tasks/t1/stage2/decisions"),
                             ("GET", "/api/tasks/t1/progress"),
                             ("GET", "/api/tasks/t1/work-items/screen/k1"),
                             ("POST", "/api/tasks/t1/work-queue/screen/skip"),
                             ("POST", "/api/tasks/t1/work-queue/fulltext/filter"),
                             ("PUT", "/api/tasks/t1/workflow-settings"),
                             ("GET", "/api/tasks/t1/al/status")):
            with self.subTest(method=method, path=path):
                seen.clear()
                self.run_route(method, path, inner)
                self.assertEqual(seen, [("inside the endpoint", True, True),
                                        ("streaming the body", False, False)])
                self.assertIsNone(request_connections._REQUEST.get())

    def test_other_routes_are_left_alone(self):
        seen = []

        async def inner(scope, receive, send):
            seen.append((request_connections._REQUEST.get() is not None, request_connections.connect_options() != {}))
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        for method, path in (("DELETE", "/api/tasks/t1"),
                             ("POST", "/api/tasks/t1/import"),
                             ("GET", "/api/tasks"),
                             ("GET", "/api/tasks/t1"),
                             ("POST", "/api/tasks/t1/decisions/undo"),
                             ("GET", "/api/tasks/t1/work-items/screen")):
            with self.subTest(method=method, path=path):
                seen.clear()
                self.run_route(method, path, inner)
                self.assertEqual(seen, [(False, False)])

    def test_an_exception_still_ends_the_request_set(self):
        async def failing(scope, receive, send):
            self.assertIsNotNone(request_connections._REQUEST.get())
            raise RuntimeError("endpoint failed")

        with self.assertRaises(RuntimeError):
            self.run_route("POST", "/api/tasks/t1/decisions", failing)
        self.assertIsNone(request_connections._REQUEST.get())

    def test_switch_off_leaves_listed_routes_alone_too(self):
        async def inner(scope, receive, send):
            self.assertIsNone(request_connections._REQUEST.get())
            self.assertEqual(request_connections.connect_options(), {})
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        with mock.patch.object(request_connections, "ENABLED", False):
            self.run_route("POST", "/api/tasks/t1/decisions", inner)


class SharedConnectionRequestTests(unittest.TestCase):
    """真实请求：连接数、回答一致、响应返回后文件不被占用。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="rf_218_shared_api_")
        cls._root = Path(cls._tmp.name).resolve()

        def _cleanup_tmp_dir():
            gc.collect()
            cls._tmp.cleanup()

        cls.addClassCleanup(_cleanup_tmp_dir)
        for name in ("COBOOKSHELF_DATA_DIR", "REVIEWFLOW_MODE"):
            saved = os.environ.get(name)
            if name == "COBOOKSHELF_DATA_DIR":
                os.environ[name] = str(cls._root)
            else:
                os.environ[name] = "server"

            def _restore(name=name, saved=saved):
                if saved is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = saved

            cls.addClassCleanup(_restore)
        cls._patch = mock.patch.object(main_mod, "DATA_DIR", cls._root)
        cls._patch.start()
        cls.addClassCleanup(cls._patch.stop)
        cls._rt_patch = mock.patch.object(app.state.review_workflow, "data_dir", cls._root)
        cls._rt_patch.start()
        cls.addClassCleanup(cls._rt_patch.stop)
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.addClassCleanup(cls.client.__exit__, None, None, None)
        user = auth_mod.create_user("shared-owner@example.test", PASSWORD)
        cls.headers = {"Authorization": "Bearer " + auth_mod.create_access_token(user["id"], user["username"])}
        cls.username = user["username"]
        cls.shared, cls.plain = cls._new_task("shared connections"), cls._new_task("separate connections")
        for task_id in (cls.shared, cls.plain):
            info = _task_or_404(task_id)
            db = _screener_db(info, cls.username)
            with closing(db_mod._connect(db)) as conn, conn:
                for index in range(1, 6):
                    conn.execute("INSERT OR IGNORE INTO articles(zotero_key,title,import_order) VALUES (?,?,?)",
                                 (f"K{index}", f"Record {index}", index))

    @classmethod
    def _new_task(cls, name):
        resp = cls.client.post("/api/tasks", json={"name": name}, headers=cls.headers)
        assert resp.status_code in (200, 201), resp.text
        return resp.json()["task_id"]

    @staticmethod
    def _requests(client, task_id, headers):
        """What the screening page asks for around three saves."""
        base = f"/api/tasks/{task_id}"
        out = [client.post(f"{base}/decisions", json={"zotero_key": "K1", "decision": "include"}, headers=headers),
               client.get(f"{base}/progress", headers=headers),
               client.get(f"{base}/work-items/screen/K2", headers=headers),
               client.post(f"{base}/decisions", json={"zotero_key": "K2", "decision": "exclude", "reason": "off topic"}, headers=headers),
               client.post(f"{base}/work-queue/screen/skip", json={"zotero_key": "K3"}, headers=headers),
               client.get(f"{base}/work-queue/screen?order=import", headers=headers),
               client.get(f"{base}/decisions", headers=headers),
               client.post(f"{base}/stage2/decisions", json={"zotero_key": "K1", "decision": "include"}, headers=headers),
               client.get(f"{base}/stage2/decisions", headers=headers),
               client.get(f"{base}/workflow-settings", headers=headers),
               client.get(f"{base}/al/status", headers=headers)]
        return out

    def _answers(self, task_id):
        answers = []
        for resp in self._requests(self.client, task_id, self.headers):
            body = json.dumps(resp.json(), sort_keys=True, ensure_ascii=False).replace(task_id, "TASK")
            answers.append((resp.status_code, re.sub(r"T\d{2}:\d{2}:\d{2}", "T<TIME>", body)))   # save times differ by the clock
        return answers

    def test_answers_do_not_depend_on_sharing(self):
        with mock.patch.object(request_connections, "ENABLED", False):
            separate = self._answers(self.plain)
        with mock.patch.object(request_connections, "ENABLED", True):
            shared = self._answers(self.shared)
        self.assertEqual([code for code, _ in separate], [200] * len(separate))
        self.assertEqual(shared, separate)

    def _count_opens(self, task_id, filename):
        real_connect = sqlite3.connect
        opened = []

        def counting(database, *args, **kwargs):
            if os.path.basename(str(database).split("?")[0]) == filename:
                opened.append(str(database))
            return real_connect(database, *args, **kwargs)

        with mock.patch.object(sqlite3, "connect", counting):
            self._requests(self.client, task_id, self.headers)
        return len(opened)

    def test_sharing_opens_far_fewer_connections(self):
        filename = os.path.basename(str(_screener_db(_task_or_404(self.plain), self.username)))
        with mock.patch.object(request_connections, "ENABLED", False):
            separate = self._count_opens(self.plain, filename)
        with mock.patch.object(request_connections, "ENABLED", True):
            shared = self._count_opens(self.shared, filename)
        self.assertGreater(separate, 60)
        self.assertLess(shared, separate // 3)

    def test_the_library_file_is_free_once_the_response_has_been_sent(self):
        db = _screener_db(_task_or_404(self.shared), self.username)
        resp = self.client.post(f"/api/tasks/{self.shared}/decisions",
                                json={"zotero_key": "K4", "decision": "include"}, headers=self.headers)
        self.assertEqual(resp.status_code, 200, resp.text)
        moved = db.with_name(db.name + ".moved")
        os.replace(db, moved)          # fails while any connection still holds the file
        os.replace(moved, db)
        for name in os.listdir(db.parent):
            self.assertFalse(name.endswith(("-wal", "-shm")), name)


if __name__ == "__main__":
    unittest.main()
