# -*- coding: utf-8 -*-
"""编码接口从宿主拿到的东西之三：某位成员自己的库在哪（真实应用，不需要起服务）。

核对员「取最新编码」时要读每位编码员自己的库。路径由宿主算（和筛选、编码页用的是同一个
函数），而且**只问路径、不建库**：问一个从没打开过这个任务的成员，任务目录里不能多出文件。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

fixture = tempfile.TemporaryDirectory(prefix="rf_218_coding_member_store_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import DATA_DIR, _coding_member_store  # noqa: E402


class CodingMemberStoreTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        user = auth_mod.create_user("rf218storeowner", "Coding-Store-218")
        import custom_backend.main as main_mod
        from fastapi.testclient import TestClient

        client = TestClient(main_mod.app)
        response = client.post("/api/tasks", json={"name": "rf218-coding-stores"},
                               headers={"Authorization": "Bearer " + auth_mod.create_access_token(
                                   user["id"], user["username"])})
        assert response.status_code == 201, response.text
        cls.task_id = response.json()["task_id"]

    def test_the_path_of_a_library_is_answered_without_creating_it(self):
        info = tasks_mod.find_task(self.task_id, DATA_DIR)
        before = sorted(item.name for item in info.dir.iterdir())
        path = _coding_member_store(info, "someone-who-never-opened-it")
        self.assertTrue(path.endswith(".db"), path)
        self.assertEqual(sorted(item.name for item in info.dir.iterdir()), before,
                         "asking for the path must not add anything to the task folder")
        self.assertFalse(Path(path).exists(), "asking for the path must not create the library")

    def test_two_members_get_two_libraries(self):
        info = tasks_mod.find_task(self.task_id, DATA_DIR)
        first = _coding_member_store(info, "member-one")
        second = _coding_member_store(info, "member-two")
        self.assertNotEqual(first, second)
        self.assertEqual(Path(first).parent, info.dir)


if __name__ == "__main__":
    unittest.main()
