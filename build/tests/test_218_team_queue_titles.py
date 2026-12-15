# -*- coding: utf-8 -*-
"""团队任务的工作队列行要带题录几列（``GET /work-queue/{stage}``）。

阅读工作区在题目为空时退回去显示文献键：刚导入完的团队任务，
``GET /work-queue/screen?order=import`` 回的每一行 title/authors/journal/
year/doi/item_type 全是 null（writable/completed/key 有值）；同一个任务的
``GET /articles`` 和按键的单条读取都带题目。原因：队列行的摘要只从读取计划
保留的 holder 见证连接上取（``WorkflowRuntime._compact_articles_on_scope``），
刚导入完没有任何完成记录，selected_paths 为空，摘要整表落空。

钉住四件事：
1. 全新的团队任务（一个人都没投过票）：负责人问、成员问，队列每一行的题录
   六列都有值，且和 ``GET /articles`` 给的逐键相同；
2. 投过票的团队任务（部分键已有完成见证）：没被见证覆盖的键不得退回 null；
3. 个人任务的队列行照旧（个人那一路不经 scope，逐键与 /articles 相同，防回归）；
4. 摘要的取数语句条数不随行数涨（3 篇和 53 篇一样多，各 ≤ 8 条）。

任务全部经真实接口搭出来（沿用打开读取共用的合成任务配方）。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

fixture = tempfile.TemporaryDirectory(prefix="rf_queue_titles_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastapi.testclient import TestClient  # noqa: E402

import _open_reads_common as common  # noqa: E402

COLUMNS = ("title", "authors", "journal", "year", "doi", "item_type")
TEAM_ENTRY_KEYS = {"key", "zotero_key", *COLUMNS, "writable", "reason", "completed"}


def _small_records():
    return tuple((f"FQ{index}", f"Fresh team report number {index}",
                  f"10.9/fq{index}") for index in range(1, 4))


def _large_records():
    return tuple((f"LQ{index:02d}", f"Large team report number {index}",
                  f"10.9/lq{index}") for index in range(1, 54))


class TeamQueueTitlesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from custom_backend import main as main_mod

        cls.client = TestClient(main_mod.app, raise_server_exceptions=False)
        cls.client.__enter__()
        cls.runtime = main_mod.app.state.review_workflow
        builder = common.Builder(cls.client)
        cls.voted = common.TeamTask(builder)          # 有票：部分键有完成见证
        cls.solo = common.PersonalTask(builder)       # 个人任务：防回归
        cls.fresh = cls._fresh_team(builder, "titlesfresh", _small_records())
        cls.small = cls._fresh_team(builder, "titlessmall", _small_records())
        cls.large = cls._fresh_team(builder, "titleslarge", _large_records())

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        fixture.cleanup()

    # -- 搭任务 ------------------------------------------------------------
    @classmethod
    def _fresh_team(cls, builder, label, records):
        """导入完、一个人都没投过票的团队任务（负责人 + 一位成员）。"""
        owner = builder.actor(label + "owner")
        member = builder.actor(label + "member")
        task_id, base, _library = builder.new_task(owner, label)
        builder.import_reports(owner, base, label + ".ris", records)
        builder.open(owner, task_id)
        builder.invite(owner, base, member, owner_business="coder")
        builder.open(member, task_id)
        return {"owner": owner, "member": member, "base": base,
                "task_id": task_id}

    # -- 读 ---------------------------------------------------------------
    def queue(self, who, base, stage="screen", **params):
        response = self.client.get(f"{base}/work-queue/{stage}",
                                   params=params or {"order": "import"},
                                   headers=who.headers)
        self.assertEqual(200, response.status_code, response.text)
        return response.json()["queue"]

    def articles(self, who, base):
        response = self.client.get(base + "/articles", headers=who.headers)
        self.assertEqual(200, response.status_code, response.text)
        return {a["zotero_key"]: a for a in response.json()["articles"]}

    def assert_rows_match_articles(self, task, who):
        rows = self.queue(who, task["base"])
        articles = self.articles(who, task["base"])
        self.assertTrue(rows, "queue must not be empty")
        for row in rows:
            self.assertEqual(TEAM_ENTRY_KEYS, set(row),
                             "entry shape must not change: %r" % row)
            # /articles 会把标题复核没结的键先藏起来（团队队列照旧收它们，
            # 与本题无关的既有口径差）：只对 /articles 也给的键逐列比对。
            source = articles.get(row["key"])
            if source is not None:
                for name in COLUMNS:
                    self.assertEqual(source.get(name), row[name],
                                     "%s of %s" % (name, row["key"]))
        titles = [row["title"] for row in rows]
        self.assertTrue(all(title for title in titles),
                        "every row needs a title: %r" % (titles,))
        return rows

    # -- 1. 全新团队任务：负责人问、成员问都带题目 ------------------------
    def test_fresh_team_owner_rows_carry_the_columns(self):
        self.assert_rows_match_articles(self.fresh, self.fresh["owner"])

    def test_fresh_team_member_rows_carry_the_columns(self):
        self.assert_rows_match_articles(self.fresh, self.fresh["member"])

    # -- 2. 投过票的团队任务：没被见证覆盖的键不退回 null -----------------
    def test_voted_team_rows_carry_the_columns_for_whoever_asks(self):
        for who in (self.voted.owner, self.voted.member):
            rows = self.assert_rows_match_articles(
                {"base": self.voted.base}, who)
            keys = {row["key"] for row in rows}
            self.assertTrue({"K4", "K5"} <= keys, keys)

    # -- 3. 个人任务照旧（防回归） ----------------------------------------
    def test_solo_rows_are_what_they_were(self):
        who = self.solo.owner
        rows = self.queue(who, self.solo.base)
        articles = self.articles(who, self.solo.base)
        self.assertTrue(rows)
        for row in rows:
            source = articles[row["key"]]
            for name in COLUMNS:
                self.assertEqual(source.get(name), row[name],
                                 "%s of %s" % (name, row["key"]))

    # -- 4. 摘要取数语句条数不随行数涨 ------------------------------------
    def test_summary_statement_count_does_not_grow_with_rows(self):
        counted = {label: self._summary_statements(task["owner"], task["base"])
                   for label, task in (("small", self.small),
                                       ("large", self.large))}
        self.assertGreater(counted["small"], 0,
                           "the summaries must be read, not silently skipped")
        self.assertEqual(counted["small"], counted["large"],
                         "53 items must not need more statements than 3")
        self.assertLessEqual(counted["large"], 8, counted)

    def _summary_statements(self, who, base):
        """一次队列请求里，摘要读取（_compact_articles_on_scope）发的语句数。

        只数这条读取自己：scope 的两条连接入口挂上语句登记，登记只在其
        调用窗口内生效。
        """
        from custom_backend import team_screening_runtime

        scope_cls = team_screening_runtime.TeamReadScope
        real_witness = scope_cls.witness_connection
        real_owner = scope_cls._owner_conn_or_none
        real_compact = self.runtime._compact_articles_on_scope
        window = {"on": False, "sql": []}

        def attach(conn):
            if conn is not None:
                conn.set_trace_callback(
                    lambda sql: window["sql"].append(sql) if window["on"] else None)
            return conn

        def witness(scope, path):
            return attach(real_witness(scope, path))

        def owner_conn(scope):
            return attach(real_owner(scope))

        def compact(scope, keys):
            window["on"] = True
            try:
                return real_compact(scope, keys)
            finally:
                window["on"] = False

        with mock.patch.object(scope_cls, "witness_connection", witness), \
                mock.patch.object(scope_cls, "_owner_conn_or_none", owner_conn), \
                mock.patch.object(self.runtime, "_compact_articles_on_scope", compact):
            response = self.client.get(f"{base}/work-queue/screen",
                                       params={"order": "import"},
                                       headers=who.headers)
        self.assertEqual(200, response.status_code, response.text)
        return len(window["sql"])


if __name__ == "__main__":
    unittest.main()
