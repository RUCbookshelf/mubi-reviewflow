"""服务器任务列表里的「待找回」卡片：没有负责人记录的旧任务，只对参加过它的人显示。

创建于团队功能上线之前的任务没有属主记录。服务器上它原来谁也看不到，重新登记
负责人的入口也就点不到。现在参加过它的人（任务名单里有他，或任务目录里有他的个人
库）在列表里看到一行带 ``owner_record: "owner_missing"`` 的任务；其余人照旧看不到，
任务本身（单个任务的请求）照旧打不开，登记了负责人才恢复成普通任务。
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
import uuid
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

fixture = tempfile.TemporaryDirectory(prefix="rf_recoverable_tasks_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

import sys  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import app, DATA_DIR  # noqa: E402
from coscreen import task_collaboration, tasks as tasks_mod  # noqa: E402


class RecoverableTaskListingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.users = []
        for index in range(3):
            user = auth_mod.create_user(f"recov{index}@example.test", "Recoverable-2026")
            cls.users.append({"user_id": user["id"], "username": user["username"],
                              "token": auth_mod.create_access_token(user["id"], user["username"])})

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        fixture.cleanup()

    def auth(self, index=0):
        return {"Authorization": "Bearer " + self.users[index]["token"]}

    @contextmanager
    def _mode(self, value):
        old = os.environ.get("REVIEWFLOW_MODE")
        os.environ["REVIEWFLOW_MODE"] = value
        try:
            yield
        finally:
            os.environ["REVIEWFLOW_MODE"] = old

    def _task(self, actor=0) -> str:
        response = self.client.post("/api/tasks", json={"name": "recover-" + uuid.uuid4().hex[:8]},
                                    headers=self.auth(actor))
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["task_id"]

    def _old_task(self, actor=0) -> str:
        """一个创建于团队功能上线之前的任务：没有协作库，也就没有负责人记录。"""
        task_id = self._task(actor)
        task_collaboration.shared_store_path(tasks_mod.find_task(task_id, DATA_DIR).dir).unlink()
        return task_id

    def _listed(self, actor=0, include_archived=False) -> dict:
        response = self.client.get("/api/tasks" + ("?include_archived=true" if include_archived else ""),
                                   headers=self.auth(actor))
        self.assertEqual(response.status_code, 200, response.text)
        return {row["task_id"]: row for row in response.json()["tasks"]}

    def test_the_creator_is_offered_the_old_task_to_recover(self) -> None:
        task_id = self._old_task()
        row = self._listed(0)[task_id]
        self.assertEqual(row["owner_record"], "owner_missing")
        self.assertEqual(row["name"], tasks_mod.find_task(task_id, DATA_DIR).display_name)
        self.assertIn(self.users[0]["username"], row["screeners"])
        self.assertFalse(row["degraded"])

    def test_an_account_that_never_took_part_does_not_see_it(self) -> None:
        task_id = self._old_task()
        self.assertNotIn(task_id, self._listed(2))
        self.assertNotIn(task_id, self._listed(2, include_archived=True))

    def test_an_invited_member_is_offered_it_by_the_roster_or_by_a_personal_library(self) -> None:
        by_roster, by_library = self._old_task(), self._old_task()
        tasks_mod.register_screener(by_roster, self.users[1]["username"], DATA_DIR)
        library = (tasks_mod.find_task(by_library, DATA_DIR).dir
                   / f"{tasks_mod.slugify_screener(self.users[1]['username'])}.db")
        library.write_bytes(b"")
        listed = self._listed(1)
        self.assertEqual(listed[by_roster]["owner_record"], "owner_missing")
        self.assertEqual(listed[by_library]["owner_record"], "owner_missing")
        self.assertNotIn(by_roster, self._listed(2))
        self.assertNotIn(by_library, self._listed(2))

    def test_tasks_with_an_owner_on_record_carry_no_card_mark(self) -> None:
        task_id = self._task()
        row = self._listed(0)[task_id]
        self.assertNotIn("owner_record", row)
        self.assertNotIn(task_id, self._listed(2))      # 别人的任务照旧看不到

    def test_the_old_task_itself_stays_closed_until_an_owner_is_registered(self) -> None:
        task_id = self._old_task()
        self.assertEqual(self._listed(0)[task_id]["owner_record"], "owner_missing")
        for route in ("articles", "team-progress", "work-queue/screen"):
            response = self.client.get(f"/api/tasks/{task_id}/{route}", headers=self.auth(0))
            self.assertEqual(response.status_code, 409, (route, response.text[:200]))
            self.assertEqual(response.json()["detail"]["error_code"], "collaboration_owner_unset",
                             route)

    def test_registering_an_owner_turns_the_card_into_an_ordinary_task(self) -> None:
        task_id = self._old_task()
        self.assertEqual(self._listed(0)[task_id]["owner_record"], "owner_missing")
        response = self.client.post(f"/api/tasks/{task_id}/collaboration/rebind",
                                    json={"confirm": True}, headers=self.auth(0))
        self.assertEqual(response.status_code, 200, response.text)
        row = self._listed(0)[task_id]
        self.assertNotIn("owner_record", row)
        response = self.client.get(f"/api/tasks/{task_id}/articles", headers=self.auth(0))
        self.assertEqual(response.status_code, 200, response.text[:200])

    def test_an_old_task_whose_store_belongs_to_another_task_is_not_offered(self) -> None:
        """任务目录里的协作库是别的任务的（手工拷贝、恢复来的）：不发卡片——发了也登记不成；
        直接调登记接口得到一句说清楚的话，不是一句英文内部错误。"""
        task_id, other = self._old_task(), self._task()
        folder = tasks_mod.find_task(task_id, DATA_DIR).dir
        shutil.copyfile(
            task_collaboration.shared_store_path(tasks_mod.find_task(other, DATA_DIR).dir),
            task_collaboration.shared_store_path(folder))
        self.assertNotIn(task_id, self._listed(0))
        self.assertNotIn(task_id, self._listed(0, include_archived=True))
        response = self.client.post(f"/api/tasks/{task_id}/collaboration/rebind",
                                    json={"confirm": True}, headers=self.auth(0))
        self.assertEqual(response.status_code, 409, response.text)
        self.assertIn("登记在别的任务名下", response.json()["detail"])
        self.assertNotIn("bound", response.json()["detail"])

    def test_a_task_file_with_an_unusable_task_number_does_not_break_the_list(self) -> None:
        """任务文件里的任务号被手工改坏了（带斜杠的、空的）：任务列表照旧给出来，不因为一处坏字段整份报错。"""
        task_id = self._old_task()
        description = tasks_mod.find_task(task_id, DATA_DIR).dir / "task.json"
        kept = json.loads(description.read_text(encoding="utf-8"))
        for bad in ("bad/id", ""):
            description.write_text(json.dumps({**kept, "task_id": bad}, ensure_ascii=False), encoding="utf-8")
            response = self.client.get("/api/tasks?include_archived=true", headers=self.auth(0))
            self.assertEqual(response.status_code, 200, response.text)

    def test_when_someone_else_registers_first_the_late_one_is_told_so(self) -> None:
        """两个人同时点：后到的那个登记时库里已经有属主行，得到和「已登记」同一句话。"""
        task_id = self._old_task()
        initialize = task_collaboration.initialize_task_store

        def someone_else_got_there_first(task_dir, *, task_id, owner_user_id, owner_username):
            # 另一个人（第二个账号）先登记成了；后到的这一位再登记就撞上已有的属主行
            initialize(task_dir, task_id=task_id, owner_user_id=self.users[1]["user_id"],
                       owner_username=self.users[1]["username"])
            raise ValueError("task collaboration store is already bound to another owner or task")

        with mock.patch.object(task_collaboration, "initialize_task_store", someone_else_got_there_first):
            response = self.client.post(f"/api/tasks/{task_id}/collaboration/rebind",
                                        json={"confirm": True}, headers=self.auth(0))
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"],
                         "任务已登记协作属主，无需重新登记；如需变更属主请联系当前属主操作。")

    def test_an_archived_old_task_is_offered_only_among_the_archived_ones(self) -> None:
        task_id = self._task()
        response = self.client.put(f"/api/tasks/{task_id}", json={"archived": True},
                                   headers=self.auth(0))
        self.assertEqual(response.status_code, 200, response.text)
        task_collaboration.shared_store_path(tasks_mod.find_task(task_id, DATA_DIR).dir).unlink()
        self.assertNotIn(task_id, self._listed(0))
        row = self._listed(0, include_archived=True)[task_id]
        self.assertEqual((row["archived"], row["owner_record"]), (True, "owner_missing"))

    def test_on_the_desktop_the_old_task_is_an_ordinary_task(self) -> None:
        task_id = self._task()
        store = task_collaboration.shared_store_path(tasks_mod.find_task(task_id, DATA_DIR).dir)
        with self._mode("desktop"):
            store.unlink()
            row = self._listed(0)[task_id]
            self.assertNotIn("owner_record", row)
            response = self.client.get(f"/api/tasks/{task_id}/articles", headers=self.auth(0))
            self.assertEqual(response.status_code, 200, response.text[:200])


if __name__ == "__main__":
    unittest.main()
