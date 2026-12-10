# -*- coding: utf-8 -*-
"""工作队列的「只取计数」看法：``GET /work-queue/{stage}?view=counts``。

页面每保存一条，为了刷新「范围：已完成 x / y」会把整条队列重新取一遍；十万条文献时那是
三十几兆的回答。现在可以只取计数：回答和整条队列同样的键，只是没有 ``queue`` 这一项，
也不去拼队列的条目。

这里钉住：
- 只取计数的回答 = 整条队列的回答去掉 ``queue``，逐字节相同（个人任务、团队任务、三个阶段、
  换来源、随机顺序）；
- 不带 ``view``、或 ``view=full``，回答和原来逐字节相同；
- 只取计数时不去拼条目、不去读条目的摘要；
- 复筛阶段「全文未获取」的清单照带；
- 不认识的 ``view`` 被拒绝。

任务由 ``_open_reads_common`` 走真实接口搭出来。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

fixture = tempfile.TemporaryDirectory(prefix="rf_queue_counts_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastapi.testclient import TestClient  # noqa: E402

import _open_reads_common as common  # noqa: E402

STAGES = ("screen", "fulltext", "coding")


class QueueCountsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from custom_backend import main as main_mod

        cls.client = TestClient(main_mod.app, raise_server_exceptions=False)
        cls.client.__enter__()
        cls.runtime = main_mod.app.state.review_workflow
        builder = common.Builder(cls.client)
        cls.personal = common.PersonalTask(builder, label="counts")
        cls.team = common.TeamTask(builder)

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        fixture.cleanup()

    def queue(self, task, who, stage, view=None, **params):
        query = dict(params, view=view) if view is not None else dict(params)
        response = self.client.get(f"{task.base}/work-queue/{stage}", params=query, headers=who.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response

    def full(self, task, who, stage, **params):
        return self.queue(task, who, stage, None, **params)

    def counts(self, task, who, stage, **params):
        return self.queue(task, who, stage, "counts", **params)

    def assert_counts_are_the_queue_without_entries(self, task, who, stage, **params):
        full, counts = self.full(task, who, stage, **params), self.counts(task, who, stage, **params)
        expected = json.loads(full.text)
        self.assertIn("queue", expected)
        del expected["queue"]
        self.assertEqual(list(counts.json()), list(expected), (stage, list(counts.json()), list(expected)))
        self.assertEqual(counts.text, json.dumps(expected, ensure_ascii=False, separators=(",", ":")))
        self.assertLess(len(counts.content), len(full.content))
        return counts.json()

    def test_counts_are_the_full_queue_without_the_entries(self):
        """个人任务三个阶段：同名键同值、键的顺序相同、没有 queue。"""
        seen = {stage: self.assert_counts_are_the_queue_without_entries(self.personal, self.personal.owner, stage)
                for stage in STAGES}
        self.assertEqual(seen["screen"]["total"], 9)
        self.assertEqual(seen["screen"]["skipped_pending"], 1)
        self.assertEqual(seen["fulltext"]["scope_progress"], {"total": 1, "completed": 1, "pending": 0})

    def test_team_counts_are_the_full_queue_without_the_entries(self):
        for who in (self.team.owner, self.team.member):
            for stage in STAGES:
                counts = self.assert_counts_are_the_queue_without_entries(self.team, who, stage)
                self.assertEqual(counts["pending"], self.full(self.team, who, stage).json()["pending"])
        settled = self.counts(self.team, self.team.member, "screen").json()
        self.assertEqual(settled["scope_progress"]["completed"], 3, settled)     # 两个人都投过票的三条

    def test_counts_follow_a_source_filter_and_the_random_order(self):
        owner = self.personal.owner
        one_source = self.assert_counts_are_the_queue_without_entries(
            self.personal, owner, "screen", source_id=self.personal.source_b)
        every_source = self.assert_counts_are_the_queue_without_entries(self.personal, owner, "screen")
        self.assertLess(one_source["scope_progress"]["total"], every_source["scope_progress"]["total"])
        for task in (self.personal, self.team):
            self.assert_counts_are_the_queue_without_entries(task, task.owner, "screen", order="random")

    def test_without_the_view_parameter_the_queue_is_what_it_was(self):
        for task, who in ((self.personal, self.personal.owner), (self.team, self.team.member)):
            for stage in STAGES:
                plain = self.full(task, who, stage)
                explicit = self.queue(task, who, stage, "full")
                self.assertEqual(explicit.content, plain.content, stage)
                self.assertEqual(list(plain.json())[0], "queue", stage)

    def test_an_unknown_view_is_refused(self):
        for view in ("summary", ""):
            response = self.client.get(f"{self.personal.base}/work-queue/screen", params={"view": view},
                                       headers=self.personal.owner.headers)
            self.assertEqual(response.status_code, 422, (view, response.status_code))

    def test_counts_do_not_build_the_entries(self):
        """个人任务：只取计数时不拼条目（拼条目的函数一调用就报错）。"""
        owner, base = self.personal.owner, self.personal.base
        with mock.patch.object(self.runtime, "_queue_entries", side_effect=AssertionError("entries were built")):
            for stage in ("screen", "fulltext"):
                response = self.client.get(f"{base}/work-queue/{stage}", params={"view": "counts"},
                                           headers=owner.headers)
                self.assertEqual(response.status_code, 200, (stage, response.text[:300]))
            refused = self.client.get(f"{base}/work-queue/screen", headers=owner.headers)
        self.assertEqual(refused.status_code, 500, refused.status_code)

    def test_team_counts_do_not_read_the_summaries_of_the_queue(self):
        """团队任务：整条队列要为全部条目读一遍摘要；只取计数时一次也不读。"""
        real = self.runtime._compact_articles_on_scope
        asked = []

        def recording(scope, keys):
            asked.append(list(keys))
            return real(scope, keys)

        with mock.patch.object(self.runtime, "_compact_articles_on_scope", recording):
            counts = self.counts(self.team, self.team.member, "screen").json()
            full = self.full(self.team, self.team.member, "screen").json()
        self.assertEqual(len(asked), 1)
        self.assertTrue({item["key"] for item in full["queue"]} <= set(asked[0]))
        self.assertEqual(counts["total"], len(full["queue"]))

    def test_the_fulltext_counts_carry_the_not_retrieved_list(self):
        counts = self.counts(self.personal, self.personal.owner, "fulltext").json()
        self.assertEqual([item["key"] for item in counts["not_retrieved"]], ["S1"])
        self.assertIn("can_edit_retrieval", counts)
        self.assertNotIn("not_retrieved", self.counts(self.personal, self.personal.owner, "screen").json())

    def test_a_task_with_nothing_to_show_answers_the_same_keys(self):
        builder = common.Builder(self.client)
        owner = builder.actor("emptycounts")
        _task_id, base, _library = builder.new_task(owner, "emptycounts")
        for stage in STAGES:
            counts = self.client.get(f"{base}/work-queue/{stage}", params={"view": "counts"}, headers=owner.headers)
            self.assertEqual(counts.status_code, 200, counts.text)
            self.assertNotIn("queue", counts.json(), stage)
            self.assertEqual(counts.json()["total"], 0)


if __name__ == "__main__":
    unittest.main()
