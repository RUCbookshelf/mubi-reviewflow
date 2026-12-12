# -*- coding: utf-8 -*-
"""决定列表给每条决定配标题：只从文献表读文献键和标题两列。

原来 ``GET /decisions`` 和 ``GET /stage2/decisions`` 为了取标题，把全部文献（连原始 JSON）
读出来逐条解析成对象，十万条时要好几秒。现在直接查这两列，回答不变。

这里钉住：
- 两个接口的回答，和「把全部文献读出来取标题」原来的算法给出的逐项相同；
- 后来才被标成重复的文献，它上面的决定照旧带着标题（直接查时不能把重复的文献漏掉）；
- 没有标题的文献带着空标题；
- 不再调用读全部文献的那个函数（它一被调用就报错）。

任务由 ``_open_reads_common`` 走真实接口搭出来。
"""
from __future__ import annotations

import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

fixture = tempfile.TemporaryDirectory(prefix="rf_decision_titles_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastapi.testclient import TestClient  # noqa: E402

import _open_reads_common as common  # noqa: E402

ROUTES = {"screen": "/decisions", "fulltext": "/stage2/decisions"}


class DecisionTitlesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from custom_backend import main as main_mod

        cls.client = TestClient(main_mod.app, raise_server_exceptions=False)
        cls.client.__enter__()
        cls.main_mod = main_mod
        cls.personal = common.PersonalTask(common.Builder(cls.client), label="titles")

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        fixture.cleanup()

    def answer(self, stage):
        response = self.client.get(self.personal.base + ROUTES[stage], headers=self.personal.owner.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def titles(self, stage="screen"):
        return {row["zotero_key"]: row["title"] for row in self.answer(stage)["decisions"]}

    def payload(self, stage):
        """回答去掉两个计数牌那一项再比（决定列表现在多带 version 和
        catalog_revision，旧算法给不出它们）。"""
        data = self.answer(stage)
        data.pop("version", None)
        data.pop("catalog_revision", None)
        return data

    def the_old_way(self, stage):
        """原来的算法：把全部文献读出来取标题。"""
        db = importlib.import_module("coscreen.db")
        library = self.personal.library
        rows = (self.main_mod._decision_references(library, db.list_decisions(library), "decisions")
                if stage == "screen" else
                self.main_mod._decision_references(library, self.main_mod.list_stage2_decisions(library), "stage2_decisions"))
        titles = {article.zotero_key: article.title
                  for article in db.list_articles(library, include_duplicates=True)}
        return {"decisions": [{**row, "title": titles.get(row["zotero_key"], "")} for row in rows],
                "total": len(rows)}

    def test_every_decision_carries_the_title_of_its_report(self):
        titles = self.titles()
        self.assertEqual(titles["S1"], "Aspirin after knee replacement improves mobility in adults")
        self.assertEqual(titles["L1"], "")             # 没有标题的报告
        self.assertEqual(self.titles("fulltext"), {"S3": "Text-message reminders for hypertension control"})

    def test_the_answers_are_what_reading_every_report_gives(self):
        for stage in ROUTES:
            self.assertEqual(self.payload(stage), self.the_old_way(stage), stage)

    def test_a_report_marked_as_duplicate_later_keeps_its_title(self):
        self.assertIn("B1", self.titles())
        common.edit(self.personal.library, ("UPDATE articles SET is_duplicate_of='S1' WHERE zotero_key='B1'",))
        self.addCleanup(common.edit, self.personal.library,
                        ("UPDATE articles SET is_duplicate_of=NULL WHERE zotero_key='B1'",))
        self.assertEqual(self.titles()["B1"], "Peer support for first-episode psychosis: a cohort analysis")
        for stage in ROUTES:
            self.assertEqual(self.payload(stage), self.the_old_way(stage), stage)

    def test_no_report_is_read_whole_to_find_a_title(self):
        db = importlib.import_module("coscreen.db")
        with mock.patch.object(db, "list_articles", side_effect=AssertionError("every report was read")):
            for stage in ROUTES:
                self.assertTrue(self.answer(stage)["total"] >= 0)


if __name__ == "__main__":
    unittest.main()
