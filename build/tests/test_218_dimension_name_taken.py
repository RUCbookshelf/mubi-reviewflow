"""维度重名的拒绝：接口带着消息代码和那个已经被占用的名称回答，页面据此按界面语言提示。

添加维度和给维度改名都会遇到重名。原来只回一句中文原话，英文等界面里显示的也是
中文；现在接口给出消息代码和名称，页面上是当前界面语言的那句话。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# 与既有服务端夹具同法：先设环境再导入 main。
fixture = tempfile.TemporaryDirectory(prefix="rf_218_dimension_name_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import app  # noqa: E402


class DimensionNameTakenTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        try:
            user = auth_mod.create_user("dimname@example.test", "Dim-Name-Test-2026")
        except auth_mod.AuthError:
            user = auth_mod.get_user("dimname@example.test")
        cls.auth = {"Authorization": "Bearer " +
                    auth_mod.create_access_token(user["id"], user["username"])}

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def _task(self) -> str:
        response = self.client.post("/api/tasks", json={"name": self._testMethodName},
                                    headers=self.auth)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["task_id"]

    def _add(self, task_id: str, name: str):
        return self.client.post(f"/api/tasks/{task_id}/coding/dimensions",
                                json={"name": name, "dtype": "text"}, headers=self.auth)

    def _assert_name_taken(self, response, name: str) -> None:
        self.assertEqual(response.status_code, 400, response.text)
        detail = response.json()["detail"]
        self.assertEqual(detail["message_key"], "coding.dimension_name_taken")
        self.assertEqual(detail["error_code"], "coding_dimension_name_taken")
        self.assertEqual(detail["params"], {"name": name})
        self.assertEqual(detail["message"], f"维度名称已存在：{name}（请改用其他名称）")

    def test_adding_a_dimension_with_a_taken_name_says_which_name(self) -> None:
        task_id = self._task()
        self.assertEqual(self._add(task_id, "人口").status_code, 201)
        self._assert_name_taken(self._add(task_id, "人口"), "人口")

    def test_renaming_a_dimension_to_a_taken_name_says_which_name(self) -> None:
        task_id = self._task()
        first = self._add(task_id, "人口")
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual(self._add(task_id, "干预").status_code, 201)
        response = self.client.put(f"/api/tasks/{task_id}/coding/dimensions/{first.json()['id']}",
                                   json={"name": "干预"}, headers=self.auth)
        self._assert_name_taken(response, "干预")
        # 名字没被改掉
        names = [item["name"] for item in self.client.get(
            f"/api/tasks/{task_id}/coding/dimensions", headers=self.auth).json()["dimensions"]]
        self.assertEqual(sorted(names), ["人口", "干预"])

    def test_other_refusals_of_a_dimension_are_answered_as_before(self) -> None:
        task_id = self._task()
        response = self.client.put(f"/api/tasks/{task_id}/coding/dimensions/9999",
                                   json={"name": "人口"}, headers=self.auth)
        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(response.json()["detail"], "维度不存在: id=9999")


if __name__ == "__main__":
    unittest.main()
