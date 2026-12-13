# -*- coding: utf-8 -*-
"""团队任务里，对一篇已经定下来的文献再投票：拒绝时说的是哪一句。

错误码不变（stage_completed_read_only，409，item_keys 点名被拒的那一篇）。那一句话按事实选：

- 这个人这一步还有没定下来的文献 → 「这篇文献的判定已经定下来了，不能再修改。」
  （message_key = team.reference_settled_read_only）；
- 这一步确实全部定完了 → 还是原来那句「该阶段已完成并封存，判定为只读，不能再修改。」
  （message_key = team.stage_completed_read_only）。

「还剩几篇」数的是这个人这一步队列里还没完成的篇数，和页面「范围」那一行、只读卡片上那一句是同一个
事实；只在拒绝的路上多这一次读（写窗关了以后才数得出整个队列），保存成功的路上一笔也不多。

这里的服务器模式用例搭在两个人都筛的团队任务上，全部走真实接口，请求顺序和请求体照页面来。
"""
from __future__ import annotations

import gc
import os
import sqlite3
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

fixture = tempfile.TemporaryDirectory(prefix="rf_settled_refusal_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import runtime_switches  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import app  # noqa: E402
from custom_backend.review_workflow_api import WorkflowRuntime  # noqa: E402
from custom_backend.team_write_checks import TeamWriteBlocked  # noqa: E402

PASSWORD = "Settled-Refusal-2026"
REPORT_KEY = "team.reference_settled_read_only"
STAGE_KEY = "team.stage_completed_read_only"

_TITLES = (
    "Telerehabilitation after knee replacement improves mobility",
    "Does coffee consumption protect against liver fibrosis?",
    "A pragmatic trial of text-message reminders for hypertension",
    "Yoga for chronic low back pain in office workers",
)


def ris(count: int) -> bytes:
    """几篇题目明显不同的文献。"""
    lines = []
    for index in range(1, count + 1):
        lines += ["TY  - JOUR", f"ID  - RF{index:02d}", f"TI  - {_TITLES[(index - 1) % len(_TITLES)]}",
                  "AU  - Refusal, Author", f"PY  - 202{index % 10}", "ER  - ", ""]
    return ("\n".join(lines)).encode("utf-8")


def needs_two_voters(method):
    """默认那一档（两个人意见一致才算定下来）才有这个场景；开关关着时走原来的做法。"""
    return unittest.skipUnless(
        runtime_switches.COMPLETION_RECORDS_FINDABLE and runtime_switches.UNANIMOUS_NEEDS_TWO,
        "开关关着：一个人的一致也算定下来")(method)


class Actor:
    def __init__(self, user):
        self.user_id = user["id"]
        self.username = user["username"]
        self.token = auth_mod.create_access_token(user["id"], user["username"])


class SettledRefusalTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.owner, cls.member = (
            Actor(auth_mod.create_user(name, PASSWORD))
            for name in ("refusalowner", "refusalmember"))

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()
        fixture.cleanup()

    # -- 页面上的动作，一个方法一个 ------------------------------------------
    def call(self, who, method, path, *, json_body=None, files=None, params=None):
        headers = {"Authorization": "Bearer " + who.token}
        if method.upper() != "GET":
            headers["X-Request-ID"] = str(uuid.uuid4())
        return self.client.request(method, path, json=json_body, files=files,
                                   params=params, headers=headers)

    def team_of_two(self, label, records=4) -> str:
        """负责人加一位筛选员，两个人都筛。"""
        name = f"refusal-{label}-{uuid.uuid4().hex[:6]}"
        made = self.call(self.owner, "POST", "/api/tasks", json_body={"name": name})
        self.assertEqual(made.status_code, 201, made.text)
        task_id = made.json()["task_id"]
        imported = self.call(self.owner, "POST", f"/api/tasks/{task_id}/import",
                             files={"file": (name + ".ris", ris(records), "text/plain")})
        self.assertEqual(imported.status_code, 200, imported.text)
        opened = self.call(self.owner, "GET", f"/api/tasks/{task_id}/team-progress")
        self.assertEqual(opened.status_code, 200, opened.text)
        invited = self.call(self.owner, "POST", f"/api/tasks/{task_id}/collaboration/invite",
                            json_body={"username": self.member.username, "role": "coder"})
        self.assertEqual(invited.status_code, 201, invited.text)
        for who in (self.owner, self.member):
            role = self.call(self.owner, "PUT",
                             f"/api/tasks/{task_id}/collaboration/business-role/{who.user_id}",
                             json_body={"business_role": "coder"})
            self.assertEqual(role.status_code, 200, role.text)
        opened = self.call(self.member, "GET", f"/api/tasks/{task_id}/team-progress")
        self.assertEqual(opened.status_code, 200, opened.text)
        return task_id

    def queue(self, who, task_id, stage="screen") -> dict:
        """打开筛选页，读这一阶段的队列：{文献键: 队列条目}（按导入顺序）。"""
        self.call(who, "GET", f"/api/tasks/{task_id}/workflow-settings")
        response = self.call(who, "GET", f"/api/tasks/{task_id}/work-queue/{stage}", params={"order": "import"})
        self.assertEqual(response.status_code, 200, (who.username, stage, response.text[:300]))
        body = response.json()
        return {"policy_version": body["policy_version"],
                "pending": body["pending"],
                "items": {item["key"]: item for item in body["queue"]}}

    def vote(self, who, task_id, key, decision="include"):
        policy = self.queue(who, task_id)["policy_version"]
        return self.call(who, "POST", f"/api/tasks/{task_id}/decisions",
                         json_body={"zotero_key": key, "decision": decision,
                                    "reason": "Not relevant" if decision == "exclude" else "",
                                    "expected_policy_version": policy})

    def settle(self, task_id, keys):
        """负责人先投，这位成员投最后一票：两个人意见一致，文献定下来。"""
        for key in keys:
            for who in (self.owner, self.member):
                response = self.vote(who, task_id, key)
                self.assertEqual(response.status_code, 200, (who.username, key, response.text[:300]))

    def assert_refused(self, task_id, who, key, message_key) -> dict:
        response = self.vote(who, task_id, key)
        self.assertEqual(response.status_code, 409, (who.username, key, response.text[:300]))
        detail = response.json()["detail"]
        self.assertEqual(detail["code"], "stage_completed_read_only", detail)
        self.assertEqual(detail["message_key"], message_key, detail)
        self.assertEqual(detail["stage"], "screen", detail)
        self.assertEqual(detail["item_keys"], [key], detail)
        return detail

    # -- 两种事实，两句话 -------------------------------------------------------
    @needs_two_voters
    def test_this_step_still_has_reports_to_settle_the_refusal_speaks_of_the_report(self):
        task_id = self.team_of_two("left")
        keys = list(self.queue(self.member, task_id)["items"])
        self.settle(task_id, keys[:1])
        # 这一步还剩三篇没定下来（页面自己的队列也是这么看的）。
        self.assertEqual(self.queue(self.member, task_id)["pending"], len(keys) - 1)
        for who in (self.member, self.owner):
            detail = self.assert_refused(task_id, who, keys[0], REPORT_KEY)
            self.assertEqual(detail.get("params", {}), {}, detail)
        # 被拒的决定不留下来：两个人的决定都还是一篇。
        for who in (self.member, self.owner):
            saved = self.call(who, "GET", f"/api/tasks/{task_id}/decisions")
            self.assertEqual([row["zotero_key"] for row in saved.json()["decisions"]], keys[:1],
                             (who.username, saved.text[:300]))

    @needs_two_voters
    def test_this_step_is_all_settled_the_refusal_keeps_the_sentence_of_the_stage(self):
        task_id = self.team_of_two("all")
        keys = list(self.queue(self.member, task_id)["items"])
        self.settle(task_id, keys)
        self.assertEqual(self.queue(self.member, task_id)["pending"], 0)
        self.assert_refused(task_id, self.member, keys[0], STAGE_KEY)
        self.assert_refused(task_id, self.owner, keys[-1], STAGE_KEY)

    @needs_two_voters
    def test_the_count_is_read_on_the_refused_way_only(self):
        task_id = self.team_of_two("count")
        keys = list(self.queue(self.member, task_id)["items"])
        counts = []
        real = WorkflowRuntime.queue

        def spy(runtime, task, user, stage, *args, **kwargs):
            if kwargs.get("view") == "counts":
                counts.append((task, stage))
            return real(runtime, task, user, stage, *args, **kwargs)

        with mock.patch.object(WorkflowRuntime, "queue", spy):
            self.settle(task_id, keys[:1])            # two votes that go through: the count is not read once
            self.assertEqual(counts, [], "a save that goes through does not read the count")
            self.assert_refused(task_id, self.member, keys[0], REPORT_KEY)
        self.assertEqual(counts, [(task_id, "screen")], "the refusal read the count once, for this member and this step")

    @needs_two_voters
    def test_a_refusal_of_another_kind_is_not_reworded(self):
        task_id = self.team_of_two("paused")
        keys = list(self.queue(self.member, task_id)["items"])
        current = self.call(self.owner, "GET", f"/api/tasks/{task_id}/workflow-settings").json()
        stages = {name: {"mode": "paused", "source_ids": []} for name in current["stages"]}
        paused = self.call(self.owner, "PUT", f"/api/tasks/{task_id}/workflow-settings",
                           json_body={"expected_version": current["version"], "stages": stages,
                                      "evidence_required_field_ids": []})
        self.assertEqual(paused.status_code, 200, paused.text)
        response = self.vote(self.member, task_id, keys[0])
        self.assertEqual(response.status_code, 409, response.text[:300])
        detail = response.json()["detail"]
        self.assertEqual(detail["code"], "stage_paused", detail)
        self.assertNotIn("message_key", detail, detail)


class ChooserTests(unittest.TestCase):
    """选句子那一步自己：只管 stage_completed_read_only；读不出来时还是原来那一句。"""

    def setUp(self):
        self.runtime = WorkflowRuntime.__new__(WorkflowRuntime)

    def blocked(self, code="stage_completed_read_only", message_key=STAGE_KEY, stage="screen"):
        return TeamWriteBlocked(code, message_key=message_key, stage=stage, item_keys=["K1"])

    def test_reports_left_say_the_report_and_nothing_left_says_the_stage(self):
        for pending, key in ((7, REPORT_KEY), (1, REPORT_KEY), (0, STAGE_KEY), (None, STAGE_KEY)):
            self.runtime.queue = mock.Mock(return_value={"pending": pending})
            self.assertEqual(self.runtime._settled_read_only_key("task", {"user_id": 5}, self.blocked()), key,
                             ("pending", pending))
        self.runtime.queue.assert_called_with("task", {"user_id": 5}, "screen", view="counts")

    def test_a_count_that_cannot_be_read_keeps_the_sentence_of_the_stage(self):
        for problem in (sqlite3.Error("locked"), OSError("gone"), RuntimeError("team storage unreadable")):
            self.runtime.queue = mock.Mock(side_effect=problem)
            self.assertEqual(self.runtime._settled_read_only_key("task", {}, self.blocked()), STAGE_KEY)
        self.runtime.queue = mock.Mock(return_value={})
        self.assertEqual(self.runtime._settled_read_only_key("task", {}, self.blocked()), STAGE_KEY)

    def test_other_refusals_are_handed_back_as_they_are_and_nothing_is_read(self):
        self.runtime.queue = mock.Mock()
        for blocked in (TeamWriteBlocked("stage_paused", stage="screen"),
                        TeamWriteBlocked("article_outside_scope", stage="screen", item_keys=["K1"]),
                        TeamWriteBlocked("stage_completed_read_only", message_key="something.else", stage="screen"),
                        TeamWriteBlocked("stage_completed_read_only", message_key=STAGE_KEY, stage="coding")):
            self.assertEqual(self.runtime._settled_read_only_key("task", {}, blocked), blocked.message_key)
        self.runtime.queue.assert_not_called()


if __name__ == "__main__":
    unittest.main()
