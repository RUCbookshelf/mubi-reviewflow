# -*- coding: utf-8 -*-
"""2.1.8 筛选类请求里查过一次的东西不再查第二遍（coscreen/request_memory.py）。

保存一个决定，过去把路径解析 46 次、读 task.json 10 遍、打开协作库查属主
9 次，而这三件事在一次请求里不会变。现在它们在一次请求里各做一次。本文件
钉住：

- 不在筛选类请求里时，每个函数都是原来的做法（每问一次查一次）；
- 路径：存在的路径一次请求只解析一次，不存在的每次都解析；``is_within``
  的回答与原来的做法逐项相同（存在的、不存在的、往上跳的、同前缀的兄弟
  目录、相对路径、指向别处的链接）；
- task.json：文件没换过就不重新打开；换过、删掉、原地改过都读新的；给出去
  的是副本；文件不存在、损坏、不是字典、读不了的时候与原来的做法一致；
- 属主：读过一次不再开库，给出去的是副本；读失败不记；本进程往这个库里
  写东西（打开写入、``_write``、``initialize_task_store``）之后重读；
- 中间件只为路由表里的请求记，两个开关各自独立，请求结束（包括出错）后不记；
- 真实请求：开关打开和关闭时各接口的回答相同，打开时解析、读文件、开协作库
  的次数明显少。
"""

from __future__ import annotations

import asyncio
import gc
import json
import os
import pathlib
import re
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

try:
    import _winapi                    # only on Windows: junctions need no privilege
except ImportError:                   # pragma: no cover
    _winapi = None

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import db as db_mod  # noqa: E402
from coscreen import request_connections  # noqa: E402
from coscreen import request_memory  # noqa: E402
from coscreen import task_collaboration  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402
from custom_backend import security  # noqa: E402
from custom_backend.main import SharedConnectionsMiddleware, _screener_db, _task_or_404, app  # noqa: E402

PASSWORD = "R218-Remember-It!!"
TASK_JSON = "task.json"


def is_within_as_before(child: Path, root: Path) -> bool:
    """改动之前的做法，照抄。"""
    try:
        child.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def read_task_json_as_before(task_dir: Path) -> dict | None:
    """改动之前的做法，照抄。"""
    path = task_dir / TASK_JSON
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def new_store(folder: Path, task_id: str = "task-1", owner: int = 1) -> Path:
    task_collaboration.initialize_task_store(
        folder, task_id=task_id, owner_user_id=owner, owner_username=f"owner{owner}")
    return folder / task_collaboration.DB_FILENAME


class Tree:
    """一处临时目录：根目录里有子目录和文件，根目录外还有一处。"""

    def __init__(self, base: Path) -> None:
        self.root = base / "root"
        self.inside = self.root / "inside"
        self.sibling = self.root / "insidex"
        self.outside = base / "outside"
        for folder in (self.inside, self.sibling, self.outside):
            folder.mkdir(parents=True)
        self.file = self.inside / "file.txt"
        self.file.write_text("in", encoding="utf-8")
        (self.sibling / "file.txt").write_text("sibling", encoding="utf-8")
        (self.outside / "file.txt").write_text("out", encoding="utf-8")
        self.missing = self.inside / "not yet" / "file.txt"


class ResolvedPathTests(unittest.TestCase):
    """路径的真实位置：一次请求里存在的路径只解析一次。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="rf_218_mem_p_")
        self.addCleanup(self._tmp.cleanup)
        self.tree = Tree(Path(self._tmp.name).resolve())

    def resolved_calls(self):
        """补丁：``Path.resolve`` 照常工作，另外记下调用次数。"""
        real = pathlib.Path.resolve
        return mock.patch.object(pathlib.Path, "resolve", autospec=True, side_effect=real)

    def test_outside_a_request_every_path_is_resolved_again(self):
        with self.resolved_calls() as resolving:
            first = request_memory.resolved(self.tree.inside)
            second = request_memory.resolved(self.tree.inside)
        self.assertEqual((first, second), (self.tree.inside, self.tree.inside))
        self.assertEqual(resolving.call_count, 2)

    def test_an_existing_path_is_resolved_once_per_request(self):
        with request_memory.remembering(), self.resolved_calls() as resolving:
            first = request_memory.resolved(self.tree.inside)
            second = request_memory.resolved(self.tree.inside)
            other = request_memory.resolved(self.tree.file)
        self.assertEqual(first, self.tree.inside)
        self.assertIs(first, second)
        self.assertEqual(other, self.tree.file)
        self.assertEqual(resolving.call_count, 2)

    def test_nothing_is_remembered_after_the_request(self):
        with request_memory.remembering():
            request_memory.resolved(self.tree.inside)
        with self.resolved_calls() as resolving:
            request_memory.resolved(self.tree.inside)
        self.assertEqual(resolving.call_count, 1)

    def test_a_missing_path_is_resolved_every_time_until_it_exists(self):
        with request_memory.remembering(), self.resolved_calls() as resolving:
            before = request_memory.resolved(self.tree.missing)
            again = request_memory.resolved(self.tree.missing)
            self.assertEqual(resolving.call_count, 4)       # two questions, each resolved as before
            self.assertEqual(before, self.tree.missing)
            self.assertEqual(again, self.tree.missing)
        with request_memory.remembering(), self.resolved_calls() as resolving:
            self.tree.missing.parent.mkdir()
            self.tree.missing.write_text("new", encoding="utf-8")
            made = request_memory.resolved(self.tree.missing)
            request_memory.resolved(self.tree.missing)
        self.assertEqual(made, self.tree.missing)
        self.assertEqual(resolving.call_count, 1)

    def cases(self):
        tree, root = self.tree, self.tree.root
        here = os.path.relpath(tree.inside, start=tree.inside)        # "."
        up = os.path.relpath(tree.outside, start=tree.inside)         # ..\\..\\outside
        back = os.path.relpath(tree.inside, start=tree.outside)       # ..\\..\\root\\inside
        return [
            ("the root itself", root, root),
            ("a folder inside", tree.inside, root),
            ("a file inside", tree.file, root),
            ("a folder with the same prefix", tree.sibling, tree.inside),
            ("a file beside", tree.sibling / "file.txt", tree.inside),
            ("a folder outside", tree.outside, root),
            ("a file outside", tree.outside / "file.txt", root),
            ("climbing out with ..", root / ".." / "outside", root),
            ("climbing out and back in", root / "inside" / ".." / "inside" / "file.txt", root),
            ("a missing path inside", tree.missing, root),
            ("a missing path outside", tree.outside / "missing", root),
            ("beyond the top", root / ".." / ".." / "somewhere", root),
            ("relative: here", Path(here), root),
            ("relative: going up", Path(up), root),
            ("relative: coming back", Path(back), root),
            ("a file as the root", tree.file / "file.txt", tree.file),
            ("the root inside itself", root / "inside", root / "inside"),
            ("the same name in another case", root / "INSIDE", root),
        ]

    def test_is_within_answers_as_before(self):
        with request_memory.remembering():
            for name, child, root in self.cases():
                for again in range(2):
                    with self.subTest(name, again=again):
                        self.assertEqual(security.is_within(child, root), is_within_as_before(child, root))
        for name, child, root in self.cases():
            self.assertEqual(security.is_within(child, root), is_within_as_before(child, root), name)

    def test_the_answer_of_is_within_is_the_same_inside_and_outside(self):
        inside = {}
        with request_memory.remembering():
            for name, child, root in self.cases():
                inside[name] = security.is_within(child, root)
                security.is_within(child, root)
        outside = {name: security.is_within(child, root) for name, child, root in self.cases()}
        self.assertEqual(inside, outside)
        self.assertIn(True, inside.values())
        self.assertIn(False, inside.values())

    def test_is_within_resolves_an_existing_path_once_per_request(self):
        with request_memory.remembering(), self.resolved_calls() as resolving:
            for again in range(3):
                self.assertTrue(security.is_within(self.tree.inside, self.tree.root))
        self.assertEqual(resolving.call_count, 2)       # the folder and the root, once each

    def test_a_link_made_after_the_lookup_is_followed(self):
        """目录里多出一个指向外面的链接：之前查过它（那时它还不存在），之后要按新的算。"""
        target, link = self.tree.outside, self.tree.root / "link"
        with request_memory.remembering():
            self.assertTrue(security.is_within(link, self.tree.root))       # not there yet
            try:
                os.symlink(target, link, target_is_directory=True)
            except (OSError, NotImplementedError):
                junction = getattr(_winapi, "CreateJunction", None)
                if junction is None:
                    self.skipTest("links cannot be made here")
                junction(str(target), str(link))
            try:
                self.assertFalse(security.is_within(link, self.tree.root))      # now it leads outside
                self.assertEqual(request_memory.resolved(link), target.resolve())
                self.assertEqual(security.is_within(link, self.tree.root),
                                 is_within_as_before(link, self.tree.root))
                self.assertFalse(security.is_within(link / "file.txt", self.tree.root))
            finally:
                self.remove_link(link)

    @staticmethod
    def remove_link(link):
        if os.path.lexists(link):
            try:
                os.unlink(link)
            except OSError:
                os.rmdir(link)              # a junction is removed like a directory

    def test_nested_scopes_do_not_share(self):
        with request_memory.remembering():
            outer = request_memory._CURRENT.get()
            with request_memory.remembering():
                self.assertIsNot(request_memory._CURRENT.get(), outer)
            self.assertIs(request_memory._CURRENT.get(), outer)
        self.assertIsNone(request_memory._CURRENT.get())


class TaskFileTests(unittest.TestCase):
    """task.json：没换过就不重新打开，换过就读新的。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="rf_218_mem_j_")
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name).resolve()
        self.task_dir = self.base / tasks_mod.TASKS_DIRNAME / "task-1"
        self.task_dir.mkdir(parents=True)
        self.path = self.task_dir / TASK_JSON
        self.write({"display_name": "first"})

    def write(self, payload: dict) -> None:
        tasks_mod._write_task_json(self.task_dir, payload)

    def reads(self):
        """用列表 ``opened`` 记下读过的文件，补丁把 ``Path.read_text`` 换成会记的那个。"""
        real = pathlib.Path.read_text
        opened = []

        def counting(self, *args, **kwargs):
            opened.append(self)
            return real(self, *args, **kwargs)

        return opened, mock.patch.object(pathlib.Path, "read_text", counting)

    def test_outside_a_request_the_file_is_read_every_time(self):
        opened, counting = self.reads()
        with counting:
            first = tasks_mod._read_task_json(self.task_dir)
            second = tasks_mod._read_task_json(self.task_dir)
        self.assertEqual(first, {"display_name": "first"})
        self.assertEqual(second, first)
        self.assertIsNot(first, second)
        self.assertEqual(opened, [self.path, self.path])

    def test_the_file_is_read_once_per_request_and_copies_are_given(self):
        opened, counting = self.reads()
        with request_memory.remembering(), counting:
            first = tasks_mod._read_task_json(self.task_dir)
            second = tasks_mod._read_task_json(self.task_dir)
            self.assertEqual(first, {"display_name": "first"})
            self.assertEqual(second, first)
            self.assertIsNot(first, second)
            first["display_name"] = "changed by the caller"     # what the first call was given
            first["added"] = [1, 2]
            second["added"] = [3, 4]                            # what the second call was given
            again = tasks_mod._read_task_json(self.task_dir)
        self.assertEqual(again, {"display_name": "first"})
        self.assertIsNot(again, second)
        self.assertEqual(opened, [self.path])
        with request_memory.remembering():
            self.assertEqual(tasks_mod._read_task_json(self.task_dir), {"display_name": "first"})

    def test_nested_values_are_copies_too(self):
        self.write({"display_name": "n", "screeners": ["a", "b"]})
        with request_memory.remembering():
            first = tasks_mod._read_task_json(self.task_dir)
            first["screeners"].append("c")
            self.assertEqual(tasks_mod._read_task_json(self.task_dir)["screeners"], ["a", "b"])

    def test_a_replaced_file_is_read_again(self):
        opened, counting = self.reads()
        with request_memory.remembering(), counting:
            self.assertEqual(tasks_mod._read_task_json(self.task_dir), {"display_name": "first"})
            self.write({"display_name": "second"})
            self.assertEqual(tasks_mod._read_task_json(self.task_dir), {"display_name": "second"})
        self.assertEqual(opened, [self.path, self.path])

    def test_a_file_rewritten_in_place_with_the_same_length_is_read_again(self):
        """原地改写不换文件编号：靠修改时间分辨。"""
        other = '{"display_name": "other"}'
        with request_memory.remembering():
            self.assertEqual(tasks_mod._read_task_json(self.task_dir), {"display_name": "first"})
            self.path.write_text(other, encoding="utf-8")
            status = self.path.stat()
            os.utime(self.path, ns=(status.st_atime_ns, status.st_mtime_ns + 1_000_000_000))
            self.assertEqual(tasks_mod._read_task_json(self.task_dir), {"display_name": "other"})

    def test_a_deleted_file_reads_as_missing_and_a_new_one_is_read(self):
        with request_memory.remembering():
            self.assertIsNotNone(tasks_mod._read_task_json(self.task_dir))
            os.remove(self.path)
            self.assertIsNone(tasks_mod._read_task_json(self.task_dir))
            self.assertIsNone(tasks_mod._read_task_json(self.task_dir))
            self.write({"display_name": "back"})
            self.assertEqual(tasks_mod._read_task_json(self.task_dir), {"display_name": "back"})

    def test_missing_broken_and_not_a_dictionary_read_as_before(self):
        os.remove(self.path)
        broken = [("missing", None), ("a folder", "FOLDER"), ("not JSON", "{not json"),
                  ("a list", "[1, 2]"), ("empty", ""), ("a number", "42")]
        for name, content in broken:
            with self.subTest(name):
                if content == "FOLDER":
                    self.path.mkdir()
                elif content is not None:
                    self.path.write_text(content, encoding="utf-8")
                self.assertEqual(tasks_mod._read_task_json(self.task_dir),
                                 read_task_json_as_before(self.task_dir))
                with request_memory.remembering():
                    first = tasks_mod._read_task_json(self.task_dir)
                    self.assertEqual(first, read_task_json_as_before(self.task_dir))
                    self.assertEqual(tasks_mod._read_task_json(self.task_dir), first)
                if content == "FOLDER":
                    self.path.rmdir()
                else:
                    self.path.unlink(missing_ok=True)

    def test_an_error_that_is_file_raises_is_raised(self):
        denied = PermissionError(13, "denied")
        with mock.patch.object(os, "stat", side_effect=denied):
            with self.assertRaises(PermissionError):
                read_task_json_as_before(self.task_dir)
        with mock.patch.object(os, "stat", side_effect=denied):
            with request_memory.remembering():
                with self.assertRaises(PermissionError):
                    tasks_mod._read_task_json(self.task_dir)

    def test_find_task_reads_the_file_once_per_request(self):
        opened, counting = self.reads()
        with request_memory.remembering(), counting:
            info = tasks_mod.find_task("task-1", self.base)
            again = tasks_mod.find_task("task-1", self.base)
            self.assertEqual(info, again)
            self.assertIsNot(info, again)
            self.write({"display_name": "second"})
            self.assertEqual(tasks_mod.find_task("task-1", self.base).display_name, "second")
        self.assertEqual(opened, [self.path, self.path])


class OwnerTests(unittest.TestCase):
    """任务的属主：读过一次不再开库；本进程往这个库里写东西之后重读。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="rf_218_mem_o_")
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name).resolve()
        self.folder = self.base / "task-1"
        self.folder.mkdir()
        self.store = new_store(self.folder)

    def opens(self):
        return mock.patch.object(task_collaboration, "_connect", wraps=task_collaboration._connect)

    def owner(self):
        return task_collaboration.get_owner(self.store, task_id="task-1")

    def test_outside_a_request_the_store_is_opened_every_time(self):
        with self.opens() as connecting:
            first, second = self.owner(), self.owner()
        self.assertEqual(first, {"task_id": "task-1", "owner_user_id": 1, "owner_username": "owner1",
                                 "created_at": first["created_at"]})
        self.assertEqual(second, first)
        self.assertIsNot(first, second)
        self.assertEqual(connecting.call_count, 2)

    def test_the_owner_is_read_once_per_request_and_copies_are_given(self):
        with request_memory.remembering(), self.opens() as connecting:
            first = self.owner()
            first["owner_user_id"] = 99
            second = self.owner()
            self.owner()
        self.assertEqual(second, {"task_id": "task-1", "owner_user_id": 1, "owner_username": "owner1",
                                  "created_at": second["created_at"]})
        self.assertEqual(connecting.call_count, 1)

    def test_a_legacy_answer_is_remembered_until_the_owner_is_registered(self):
        empty = self.base / "task-2"
        empty.mkdir()
        store = empty / task_collaboration.DB_FILENAME
        with request_memory.remembering(), self.opens() as connecting:
            self.assertIsNone(task_collaboration.get_owner(store, task_id="task-2"))
            self.assertIsNone(task_collaboration.get_owner(store, task_id="task-2"))
            self.assertEqual(connecting.call_count, 1)        # the second question did not even try to open
            new_store(empty, task_id="task-2", owner=7)
            self.assertEqual(task_collaboration.get_owner(store, task_id="task-2")["owner_user_id"], 7)
            self.assertEqual(task_collaboration.get_owner(store, task_id="task-2")["owner_user_id"], 7)
        self.assertEqual(connecting.call_count, 3)            # opening to write, then one read

    def test_the_owner_is_read_through_a_read_only_connection(self):
        """读属主只以只读方式打开协作库：读的路由不占写锁，也不会把库建出来。"""
        opened = []
        real = sqlite3.connect

        def connecting(database, *args, **kwargs):
            opened.append(str(database))
            return real(database, *args, **kwargs)

        with mock.patch.object(sqlite3, "connect", connecting):
            self.assertEqual(self.owner()["owner_user_id"], 1)
        self.assertEqual(len(opened), 1)
        self.assertTrue(opened[0].endswith("?mode=ro"), opened[0])

    def test_a_failed_read_is_not_remembered(self):
        self.store.write_bytes(b"this is not a sqlite database at all........")
        good = new_store(self.base / "elsewhere", owner=5)
        with request_memory.remembering():
            with self.assertRaises(task_collaboration.CollaborationStoreCorruptError):
                self.owner()
            os.replace(good, self.store)
            self.assertEqual(self.owner()["owner_user_id"], 5)

    def test_another_task_of_the_same_store_is_another_fact(self):
        with request_memory.remembering(), self.opens() as connecting:
            self.assertIsNotNone(self.owner())
            self.assertIsNone(task_collaboration.get_owner(self.store, task_id="task-9"))
            self.assertIsNotNone(self.owner())
        self.assertEqual(connecting.call_count, 2)

    def test_another_store_is_another_fact(self):
        other = new_store(self.base / "task-3", task_id="task-3", owner=3)
        with request_memory.remembering(), self.opens() as connecting:
            self.assertEqual(self.owner()["owner_user_id"], 1)
            self.assertEqual(task_collaboration.get_owner(other, task_id="task-3")["owner_user_id"], 3)
            self.assertEqual(self.owner()["owner_user_id"], 1)
            if os.name == "nt":                  # 同一个文件换一种大小写也是同一件事
                self.assertEqual(task_collaboration.get_owner(str(self.store).upper(), task_id="task-1")
                                 ["owner_user_id"], 1)
        self.assertEqual(connecting.call_count, 2)

    def test_the_same_task_in_another_store_is_another_fact(self):
        """A task folder that was copied keeps its task number; the owner is read from each store's own rows."""
        copy = self.base / "task-1-copy"
        shutil.copytree(self.folder, copy)
        other = copy / task_collaboration.DB_FILENAME
        with closing(task_collaboration._connect(other)) as conn, conn:
            conn.execute("UPDATE collaboration_task SET owner_user_id=9")
        with request_memory.remembering(), self.opens() as connecting:
            self.assertEqual(self.owner()["owner_user_id"], 1)
            self.assertEqual(task_collaboration.get_owner(other, task_id="task-1")["owner_user_id"], 9)
            self.assertEqual(self.owner()["owner_user_id"], 1)
        self.assertEqual(connecting.call_count, 2)

    def test_writing_through_the_write_helper_invalidates(self):
        with request_memory.remembering():
            self.assertEqual(self.owner()["owner_user_id"], 1)
            with task_collaboration._write(self.store) as conn:
                conn.execute("UPDATE collaboration_task SET owner_user_id=2, owner_username='owner2'")
            self.assertEqual(self.owner(), {"task_id": "task-1", "owner_user_id": 2, "owner_username": "owner2",
                                            "created_at": self.owner()["created_at"]})

    def test_a_failed_write_still_invalidates(self):
        with request_memory.remembering():
            self.owner()
            with self.assertRaises(RuntimeError):
                with task_collaboration._write(self.store) as conn:
                    conn.execute("UPDATE collaboration_task SET owner_user_id=2")
                    raise RuntimeError("write failed")
            self.assertEqual(self.owner()["owner_user_id"], 1)

    def test_opening_the_store_for_writing_invalidates(self):
        with request_memory.remembering():
            self.owner()
            with closing(task_collaboration._connect(self.store)) as conn, conn:
                conn.execute("UPDATE collaboration_task SET owner_user_id=4")
            self.assertEqual(self.owner()["owner_user_id"], 4)

    def test_an_owner_read_inside_the_write_is_read_again_after_it(self):
        """The store was opened before the owner was read: the end of the write is what makes the read stale."""
        with request_memory.remembering():
            with task_collaboration._write(self.store) as conn:
                self.assertEqual(self.owner()["owner_user_id"], 1)
                conn.execute("UPDATE collaboration_task SET owner_user_id=3")
            self.assertEqual(self.owner()["owner_user_id"], 3)

    def test_registering_the_owner_invalidates_even_when_it_fails(self):
        with request_memory.remembering():
            self.owner()
            with self.assertRaises(ValueError):
                task_collaboration.initialize_task_store(
                    self.folder, task_id="task-1", owner_user_id=8, owner_username="someone else")
            self.assertEqual(self.owner()["owner_user_id"], 1)
            with closing(task_collaboration._connect(self.store)) as conn, conn:
                conn.execute("UPDATE collaboration_task SET owner_user_id=6")
            self.assertEqual(self.owner()["owner_user_id"], 6)

    def test_a_read_in_the_worker_thread_of_the_same_request_sees_the_same_memory(self):
        """Sync endpoints run in a worker thread; the thread gets a copy of the request's context."""
        seen = []

        def read():
            seen.append(request_memory.is_remembering())
            self.owner()

        with request_memory.remembering(), self.opens() as connecting:
            self.owner()
            asyncio.run(asyncio.to_thread(read))
            self.owner()
        self.assertEqual(seen, [True])
        self.assertEqual(connecting.call_count, 1)


class RequestMemoryMiddlewareTests(unittest.TestCase):
    """中间件只为路由表里的请求记；两个开关各自独立。"""

    def setUp(self):
        # 这里说的是两个开关都开着时中间件的样子；总开关关着跑整套时也要照常验。
        for module, name in ((request_memory, "ENABLED"), (request_connections, "ENABLED")):
            switched_on = mock.patch.object(module, name, True)
            switched_on.start()
            self.addCleanup(switched_on.stop)

    @staticmethod
    def run_route(method, path, inner):
        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            pass

        asyncio.run(SharedConnectionsMiddleware(inner)({"type": "http", "method": method, "path": path}, receive, send))

    def test_listed_routes_remember_until_the_request_ends(self):
        seen = []

        async def inner(scope, receive, send):
            seen.append(("inside the endpoint", request_memory.is_remembering()))
            await send({"type": "http.response.start", "status": 200, "headers": []})
            seen.append(("streaming the body", request_memory.is_remembering()))
            await send({"type": "http.response.body", "body": b""})

        for method, path in (("POST", "/api/tasks/t1/decisions"),
                             ("POST", "/api/tasks/t1/decisions/batch"),
                             ("POST", "/api/tasks/t1/stage2/decisions/batch"),
                             ("GET", "/api/tasks/t1/progress"),
                             ("GET", "/api/tasks/t1/work-items/screen/k1"),
                             ("PUT", "/api/tasks/t1/workflow-settings"),
                             ("GET", "/api/tasks/t1/al/status")):
            with self.subTest(method=method, path=path):
                seen.clear()
                self.run_route(method, path, inner)
                self.assertEqual(seen, [("inside the endpoint", True), ("streaming the body", True)])
                self.assertFalse(request_memory.is_remembering())

    def test_other_routes_are_left_alone(self):
        seen = []

        async def inner(scope, receive, send):
            seen.append(request_memory.is_remembering())
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        for method, path in (("DELETE", "/api/tasks/t1"),
                             ("POST", "/api/tasks/t1/import"),
                             ("GET", "/api/tasks"),
                             ("GET", "/api/tasks/t1/work-items/screen")):
            with self.subTest(method=method, path=path):
                seen.clear()
                self.run_route(method, path, inner)
                self.assertEqual(seen, [False])

    def test_an_exception_still_ends_the_memory(self):
        async def failing(scope, receive, send):
            self.assertTrue(request_memory.is_remembering())
            raise RuntimeError("endpoint failed")

        with self.assertRaises(RuntimeError):
            self.run_route("POST", "/api/tasks/t1/decisions", failing)
        self.assertFalse(request_memory.is_remembering())

    def test_the_two_switches_are_independent(self):
        seen = []

        async def inner(scope, receive, send):
            seen.append((request_memory.is_remembering(), request_connections._REQUEST.get() is not None))
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        for shared in (False, True):
            for remembered in (False, True):
                with self.subTest(shared=shared, remembered=remembered), \
                        mock.patch.object(request_connections, "ENABLED", shared), \
                        mock.patch.object(request_memory, "ENABLED", remembered):
                    seen.clear()
                    self.run_route("POST", "/api/tasks/t1/decisions", inner)
                    self.assertEqual(seen, [(remembered, shared)])
        self.assertFalse(request_memory.is_remembering())
        self.assertIsNone(request_connections._REQUEST.get())

    def test_with_the_switch_off_nothing_is_remembered_inside_a_listed_route(self):
        async def inner(scope, receive, send):
            seen.append(request_memory.is_remembering())
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        seen = []
        with mock.patch.object(request_memory, "ENABLED", False):
            self.run_route("GET", "/api/tasks/t1/progress", inner)
        self.assertEqual(seen, [False])


class RequestMemoryRequestTests(unittest.TestCase):
    """真实请求：回答一致，解析、读文件、开协作库的次数明显少。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="rf_218_mem_api_")
        cls._root = Path(cls._tmp.name).resolve()

        def _cleanup_tmp_dir():
            gc.collect()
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
        cls._patch = mock.patch.object(main_mod, "DATA_DIR", cls._root)
        cls._patch.start()
        cls.addClassCleanup(cls._patch.stop)
        cls._rt_patch = mock.patch.object(app.state.review_workflow, "data_dir", cls._root)
        cls._rt_patch.start()
        cls.addClassCleanup(cls._rt_patch.stop)
        # 「查得少」的阈值是按共用连接也开着时定的；总开关关着跑整套时这里照样把它打开。
        cls._shared_patch = mock.patch.object(request_connections, "ENABLED", True)
        cls._shared_patch.start()
        cls.addClassCleanup(cls._shared_patch.stop)
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.addClassCleanup(cls.client.__exit__, None, None, None)
        user = auth_mod.create_user("remember-owner@example.test", PASSWORD)
        cls.headers = {"Authorization": "Bearer " + auth_mod.create_access_token(user["id"], user["username"])}
        cls.username = user["username"]
        cls.remembered, cls.plain = cls._seeded_tasks()

    @classmethod
    def _seeded_tasks(cls, suffix=""):
        pair = cls._new_task("remembered" + suffix), cls._new_task("looked up every time" + suffix)
        for task_id in pair:
            info = _task_or_404(task_id)
            db = _screener_db(info, cls.username)
            with closing(db_mod._connect(db)) as conn, conn:
                for index in range(1, 9):
                    conn.execute("INSERT OR IGNORE INTO articles(zotero_key,title,import_order) VALUES (?,?,?)",
                                 (f"K{index}", f"Record {index}", index))
        return pair

    @classmethod
    def _new_task(cls, name):
        resp = cls.client.post("/api/tasks", json={"name": name}, headers=cls.headers)
        assert resp.status_code in (200, 201), resp.text
        return resp.json()["task_id"]

    @staticmethod
    def _requests(client, task_id, headers, first="K1"):
        """What the screening page asks for around three saves."""
        base = f"/api/tasks/{task_id}"
        return [client.post(f"{base}/decisions", json={"zotero_key": first, "decision": "include"}, headers=headers),
                client.get(f"{base}/progress", headers=headers),
                client.get(f"{base}/work-items/screen/{first}", headers=headers),
                client.post(f"{base}/decisions", json={"zotero_key": "K2", "decision": "exclude", "reason": "off topic"},
                            headers=headers),
                client.post(f"{base}/work-queue/screen/skip", json={"zotero_key": "K3"}, headers=headers),
                client.get(f"{base}/work-queue/screen?order=import", headers=headers),
                client.get(f"{base}/decisions", headers=headers),
                client.post(f"{base}/stage2/decisions", json={"zotero_key": first, "decision": "include"}, headers=headers),
                client.get(f"{base}/stage2/decisions", headers=headers),
                client.get(f"{base}/workflow-settings", headers=headers),
                client.get(f"{base}/al/status", headers=headers),
                client.get(f"{base}/workspace-overview", headers=headers),
                client.get(f"{base}/articles", headers=headers)]

    def _answers(self, task_id):
        answers = []
        for resp in self._requests(self.client, task_id, self.headers):
            body = json.dumps(resp.json(), sort_keys=True, ensure_ascii=False)
            body = body.replace(task_id, "TASK").replace(_task_or_404(task_id).display_name, "TASK NAME")
            answers.append((resp.status_code, re.sub(r"T\d{2}:\d{2}:\d{2}(?:\.\d+)?", "T<TIME>", body)))   # clocks differ
        return answers

    def test_answers_do_not_depend_on_remembering(self):
        with mock.patch.object(request_memory, "ENABLED", False):
            separate = self._answers(self.plain)
        with mock.patch.object(request_memory, "ENABLED", True):
            remembered = self._answers(self.remembered)
        self.assertTrue(all(code == 200 for code, _ in separate), separate)
        self.assertEqual(remembered, separate)

    def _counted(self, task_id):
        """Resolve, task.json read, collaboration-store open and owner-read counts of one round of requests."""
        resolve, read_text, connect, read_owner = (pathlib.Path.resolve, pathlib.Path.read_text,
                                                   task_collaboration._connect, task_collaboration._read_owner)
        counts = {"resolved": 0, "task.json read": 0, "collaboration store opened": 0, "owner read": 0}

        def resolving(self, *args, **kwargs):
            counts["resolved"] += 1
            return resolve(self, *args, **kwargs)

        def reading(self, *args, **kwargs):
            if self.name == TASK_JSON:
                counts["task.json read"] += 1
            return read_text(self, *args, **kwargs)

        def connecting(*args, **kwargs):
            counts["collaboration store opened"] += 1
            return connect(*args, **kwargs)

        def reading_owner(*args, **kwargs):
            counts["owner read"] += 1
            return read_owner(*args, **kwargs)

        with mock.patch.object(pathlib.Path, "resolve", resolving), \
                mock.patch.object(pathlib.Path, "read_text", reading), \
                mock.patch.object(task_collaboration, "_connect", connecting), \
                mock.patch.object(task_collaboration, "_read_owner", reading_owner):
            for resp in self._requests(self.client, task_id, self.headers, first="K5"):
                self.assertEqual(resp.status_code, 200, resp.text)
        return counts

    def test_a_request_looks_things_up_far_less_often(self):
        # Keep the K5 write out of the response comparison. A K5 decision
        # tied with K2 in the same second changes the trailing exclusion count.
        remembered, plain = self._seeded_tasks(" counts")
        with mock.patch.object(request_memory, "ENABLED", False):
            every_time = self._counted(plain)
        with mock.patch.object(request_memory, "ENABLED", True):
            once = self._counted(remembered)
        self.assertGreater(every_time["resolved"], 150)
        self.assertGreater(every_time["task.json read"], 50)
        self.assertGreater(every_time["collaboration store opened"], 50)
        self.assertGreater(every_time["owner read"], 40)
        # 这些请求里剩下的解析多在各自打开连接的地方，不在这次改动的范围内。
        self.assertLess(once["resolved"], every_time["resolved"] * 3 // 5)
        self.assertLess(once["task.json read"], every_time["task.json read"] // 3)
        self.assertLess(once["collaboration store opened"], every_time["collaboration store opened"] * 4 // 5)
        self.assertLessEqual(once["owner read"], 26, once)    # at most twice a request

    def test_inside_a_request_the_tasks_root_is_resolved_by_the_containment_check_alone(self):
        """The task lookup hands the tasks root over unresolved; resolving it there is what makes it once a request."""
        real = pathlib.Path.resolve
        plain = []

        def resolving(self, *args, **kwargs):
            if not kwargs.get("strict"):
                plain.append(self)
            return real(self, *args, **kwargs)

        root = tasks_mod.tasks_root(main_mod.DATA_DIR)
        with mock.patch.object(pathlib.Path, "resolve", resolving), request_memory.remembering():
            _task_or_404(self.remembered)
            _task_or_404(self.remembered)
        self.assertNotIn(root, plain)

    def test_a_file_replaced_during_a_request_is_read_again(self):
        """The task description is looked at every time; a rename in the middle is noticed at once."""
        task_id = self._new_task("renamed during a request")
        info = _task_or_404(task_id)
        with request_memory.remembering():
            before = _task_or_404(task_id)
            tasks_mod.rename_task(task_id, "renamed meanwhile", main_mod.DATA_DIR)
            self.assertEqual(_task_or_404(task_id).display_name, "renamed meanwhile")
            self.assertEqual(before.display_name, info.display_name)
        self.assertEqual(_task_or_404(task_id).display_name, "renamed meanwhile")

    def test_a_task_deleted_during_a_request_is_not_found_afterwards(self):
        doomed = self._new_task("deleted during a request")
        self.assertIsNotNone(_task_or_404(doomed))
        with request_memory.remembering():
            self.assertIsNotNone(_task_or_404(doomed))
            tasks_mod.delete_task(doomed, main_mod.DATA_DIR)
            with self.assertRaises(main_mod.HTTPException) as refused:
                _task_or_404(doomed)
        self.assertEqual(refused.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
