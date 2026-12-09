# -*- coding: utf-8 -*-
"""2.1.8 团队保存前的归属检查只看被保存的那几条文献（team_write_checks._require_canonical）。

过去每次团队保存都把任务里全部文献的键读一遍（一万条 32 毫秒、五万条 207
毫秒），只为确认被保存的这一条在任务的文献域里。现在按键取它自己的规范记录，
读多少只和这次保存的键有关。本文件钉住：

- 开关 ``CANONICAL_CHECK_FROM_ARTICLE`` 打开和关闭时，放行、拒绝（拒绝的键、
  阶段、版本、代码）逐项相同：规范条目、重复文献、标题待裁的文献、库里没有的
  键、已经删掉的条目、一批里混着好坏键、空的键域；
- 打开时不再读整个键域：一次检查只有几条按主键取的小语句，数目不随文献总数变；
- 按键这条路读不了（旧库缺标题复核的表、连接坏了）时回到原来的做法，结果和
  报错都与原来一样；
- 关闭时每次都读整个键域。
"""

from __future__ import annotations

import importlib
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_218_team_vote_reads as vote_reads  # noqa: E402
from test_218_team_vote_reads import (  # noqa: E402
    CANONICAL, NOT_CANONICAL, build_owner_library, damage)

from coscreen import runtime_switches  # noqa: E402
from custom_backend import team_screening_runtime as tsr  # noqa: E402
from custom_backend import team_write_checks  # noqa: E402

WHOLE_DOMAIN_SQL = "FROM articles WHERE is_duplicate_of IS NULL ORDER BY"


def switch(value):
    return mock.patch.object(runtime_switches, "CANONICAL_CHECK_FROM_ARTICLE", value)


class IterableCursor(vote_reads.WatchedCursor):
    """The fixture's cursor proxy cannot be iterated; the whole-domain read iterates its cursor."""

    def __iter__(self):
        while True:
            row = self.fetchone()
            if row is None:
                return
            yield row


class CanonicalCheckTests(vote_reads.CanonicalKeysBase):
    """夹具与「规范记录」那一份相同：属主库 450 篇规范条目、一篇重复、两篇标题待裁。"""

    def setUp(self):
        patcher = mock.patch.object(vote_reads, "WatchedCursor", IterableCursor)
        patcher.start()
        self.addCleanup(patcher.stop)

    def inputs(self, owner_conn, tag, *, owner_path=None):
        return SimpleNamespace(scope=self.scope(owner_conn, tag, owner_path=owner_path))

    def outcome(self, inputs, keys, stage="screen", settings=None):
        try:
            team_write_checks._require_canonical(inputs, keys, stage, settings)
        except team_write_checks.TeamWriteBlocked as blocked:
            return ("blocked", blocked.code, blocked.stage, sorted(blocked.item_keys), blocked.version)
        return ("allowed",)

    def key_sets(self):
        return [
            ("one canonical key", ("C000",), ()),
            ("the last canonical key", ("C449",), ()),
            ("a duplicate", ("DUP",), ("DUP",)),
            ("a title pending record", ("PEND1",), ("PEND1",)),
            ("the other title pending record", ("PEND2",), ("PEND2",)),
            ("a key the library does not have", ("UNK",), ("UNK",)),
            ("good and bad together", ("C000", "DUP", "PEND2", "C003", "UNK"),
             ("DUP", "PEND2", "UNK")),
            ("several good keys", ("C010", "C011", "C012"), ()),
            ("no key at all", (), ()),
            ("the same key twice", ("C000", "C000"), ()),
        ]

    def whole_domain_reads(self):
        return mock.patch.object(tsr.TeamReadScope, "canonical_keys", autospec=True,
                                 side_effect=tsr.TeamReadScope.canonical_keys)

    def test_the_same_keys_are_allowed_and_refused_as_before(self):
        conn = self.connection(self.owner_db)
        inputs = self.inputs(conn, "same")
        for name, keys, refused in self.key_sets():
            with self.subTest(name):
                with switch(False):
                    before = self.outcome(inputs, keys, "fulltext", {"version": 7})
                with switch(True):
                    after = self.outcome(inputs, keys, "fulltext", {"version": 7})
                self.assertEqual(after, before)
                self.assertEqual(after, ("blocked", "article_not_eligible", "fulltext",
                                         sorted(refused), 7) if refused else ("allowed",))

    def test_a_deleted_record_is_refused_as_before(self):
        """另一个属主库里 C001 被删掉了：两条路都拒绝它，拒绝的只有它。"""
        conn = self.connection(self.spare_db)
        inputs = self.inputs(conn, "spare", owner_path=self.spare_db)
        for keys in (("C001",), ("C001", "C002", "UNK")):
            with self.subTest(keys=keys):
                with switch(False):
                    before = self.outcome(inputs, keys, "screen", {"version": 3})
                with switch(True):
                    after = self.outcome(inputs, keys, "screen", {"version": 3})
                self.assertEqual(after, before)
                self.assertEqual(after, ("blocked", "article_not_eligible", "screen",
                                         sorted(key for key in keys if key != "C002"), 3))

    def test_the_whole_domain_is_not_read_when_the_switch_is_on(self):
        conn = self.connection(self.owner_db)
        inputs = self.inputs(conn, "reads")
        for name, keys, _ in self.key_sets():
            with self.subTest(name):
                with switch(True), self.whole_domain_reads() as whole:
                    self.outcome(inputs, keys)
                    self.assertEqual(whole.call_count, 0, "不再读整个键域")
                with switch(False), self.whole_domain_reads() as whole:
                    self.outcome(inputs, keys)
                    self.assertEqual(whole.call_count, 1, "关掉时照原来的做法读一遍")

    def test_what_is_read_does_not_grow_with_the_library(self):
        conn = self.connection(self.owner_db)
        inputs = self.inputs(conn, "size")
        for name, keys in (("one key", ("C000",)), ("a page of keys", CANONICAL[:200]),
                           ("a page and one key", CANONICAL[:201])):
            with self.subTest(name):
                start = len(conn.calls)
                with switch(True):
                    self.assertEqual(self.outcome(inputs, keys), ("allowed",))
                statements = [sql for sql, _ in conn.calls[start:]]
                self.assertEqual(len(statements), 4 + (len(keys) + 199) // 200)
                for sql in statements:
                    self.assertNotIn(WHOLE_DOMAIN_SQL, sql)

    def test_a_library_without_the_title_tables_falls_back(self):
        """旧库没有标题复核的表：按键的路读不了，回到原来的做法，结论与原来相同。"""
        old = damage(build_owner_library(self.base / "old.db"),
                     [("DROP TABLE title_duplicate_members", ()),
                      ("DROP TABLE title_duplicate_reviews", ())])
        conn = self.connection(old)
        inputs = self.inputs(conn, "old", owner_path=old)
        for name, keys in (("a record that would be pending", ("PEND1",)), ("a duplicate", ("DUP",)),
                          ("a canonical record", ("C000",)), ("good and bad", ("C000", "DUP"))):
            with self.subTest(name):
                with switch(False):
                    before = self.outcome(inputs, keys)
                with switch(True), self.whole_domain_reads() as whole:
                    after = self.outcome(inputs, keys)
                self.assertEqual(after, before)
                self.assertEqual(whole.call_count, 1, "读不了：整个键域读了一遍")

    def test_a_keyed_read_that_fails_falls_back(self):
        conn = self.connection(self.owner_db)
        inputs = self.inputs(conn, "fail")
        broken = tsr.TeamFlowUnavailableError("owner_db_unreadable", detail="cannot read")
        with switch(True), mock.patch.object(tsr.TeamReadScope, "keyed_canonical_keys",
                                             side_effect=broken), self.whole_domain_reads() as whole:
            self.assertEqual(self.outcome(inputs, ("C000",)), ("allowed",))
            self.assertEqual(self.outcome(inputs, ("DUP",)),
                             ("blocked", "article_not_eligible", "screen", ["DUP"], None))
        self.assertEqual(whole.call_count, 2)

    def test_a_database_that_cannot_be_read_reports_as_before(self):
        conn = self.connection(self.owner_db)
        inputs = self.inputs(conn, "closed")
        unreadable = tsr.TeamFlowUnavailableError("owner_db_unreadable", detail="gone")
        for enabled in (False, True):
            with self.subTest(switch=enabled), switch(enabled), \
                    mock.patch.object(tsr.TeamReadScope, "canonical_keys", side_effect=unreadable), \
                    mock.patch.object(tsr.TeamReadScope, "keyed_canonical_keys", side_effect=unreadable):
                with self.assertRaises(tsr.TeamFlowUnavailableError) as raised:
                    team_write_checks._require_canonical(inputs, ("C000",), "screen", None)
                self.assertIs(raised.exception, unreadable)

    def test_every_switch_off_reads_the_whole_domain(self):
        conn = self.connection(self.owner_db)
        inputs = self.inputs(conn, "master")
        before = runtime_switches.CANONICAL_CHECK_FROM_ARTICLE
        saved = os.environ.get("REVIEWFLOW_FAST_PATHS")
        os.environ["REVIEWFLOW_FAST_PATHS"] = "off"
        try:
            importlib.reload(runtime_switches)
            self.assertFalse(runtime_switches.CANONICAL_CHECK_FROM_ARTICLE)
            with self.whole_domain_reads() as whole:
                self.assertEqual(self.outcome(inputs, ("C000",)), ("allowed",))
            self.assertEqual(whole.call_count, 1)
        finally:
            if saved is None:
                os.environ.pop("REVIEWFLOW_FAST_PATHS", None)
            else:
                os.environ["REVIEWFLOW_FAST_PATHS"] = saved
            importlib.reload(runtime_switches)
        self.assertEqual(runtime_switches.CANONICAL_CHECK_FROM_ARTICLE, before)


if __name__ == "__main__":
    unittest.main()
