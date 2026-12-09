# -*- coding: utf-8 -*-
"""2.1.8 复筛进度、编码进度和排序状态只在决定表上数。

复筛进度原来两条查询都从全部文献或全部复筛决定出发，并把每一条连回文献行；
全文记为未获取的报告不为空时，同样的两条查询再跑一遍。编码进度为了知道
队列里有哪些文献，把全部复筛决定（或全部初筛决定）连回文献行按导入顺序排好。
排序状态为了两个数字，把全部决定读出来排一遍序。文献越多这些越慢。现在：

- 复筛总数取初筛计入的纳入条数；已判定在复筛决定表上分组数出来，再减去
  「有决定却不计入」的条数。这部分文献分两半记住：文献本身不计入的只随库
  版本变（要连回文献），初筛不是纳入的只随初筛决定表变（只查决定表）；
- 已归档和全文未获取的报告从同一次数出来的结果里各自去掉，不再数第二遍；
- 编码队列数进度时只取键、不排顺序，不读文献行；
- 可用标签数和末尾连续排除数直接在决定表上数，不排序。

本文件钉住（每一步新旧两种数法的结论相同）：

- 复筛：保存、改判、待定、队列之外的复筛决定、复筛之后改动初筛决定、两次
  读取之间条数不变的互相抵消的改动、标成重复、标题复核开关与成员标记、文献
  被移走、复筛决定删除与重写、报告拆分后决定换个文献、首次计数之后才落在
  不计入的文献上的复筛决定；
- 已归档与全文未获取：每一类报告单独、两两、成批，以及归档和未获取同时出现；
- 读过一次之后不再连回文献；初筛决定变了只重看便宜的那一半；
- 记住的库有数量上限；没有文献目录版本的库照旧用老办法；
- 编码队列只取键时与排好序的队列是同一批文献，进度四项逐步相同；
- 标签数与末尾连续排除数与读出全部决定的算法相同（同一秒内的决定按键排序）；
- 真实请求：进度接口、排序状态接口、保存复筛决定的回执，开关打开与关闭时
  回答相同。
"""

from __future__ import annotations

import gc
import itertools
import json
import os
import random
import re
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import coding  # noqa: E402
from coscreen import db as db_mod  # noqa: E402
from coscreen import fulltext  # noqa: E402
from coscreen import review_corrections  # noqa: E402
from coscreen import review_workflow as store  # noqa: E402
from coscreen import runtime_switches  # noqa: E402
from coscreen.al.stop import current_streak  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402
from custom_backend.main import _screener_db, _task_or_404, app  # noqa: E402

PASSWORD = "R218-StageTwo!!"

#: 按老办法数时，连回全部文献或全部复筛决定的查询的开头。
WHOLE_LIBRARY = "SELECT COUNT(*) FROM articles a WHERE is_duplicate_of IS NULL"
LINKING = "SELECT d.zotero_key FROM decisions d LEFT JOIN articles a"
STAGE2_TOTAL = "SELECT COUNT(*) FROM articles a JOIN decisions d"
STAGE2_JOINING = "SELECT s.decision, COUNT(*) FROM stage2_decisions s JOIN articles a"
#: 新数法里贵的两半：连回文献的那一半、只查决定表的那一半。
UNSCREENABLE = "SELECT s.zotero_key FROM stage2_decisions s LEFT JOIN articles a"
NOT_INCLUDED = "SELECT s.zotero_key FROM stage2_decisions s LEFT JOIN decisions d"
QUEUE_ORDERED = "ORDER BY a.import_order"

switch_on = lambda: mock.patch.object(runtime_switches, "PROGRESS_FROM_DECISIONS", True)  # noqa: E731
switch_off = lambda: mock.patch.object(runtime_switches, "PROGRESS_FROM_DECISIONS", False)  # noqa: E731


def library_with(folder: Path, name: str = "owner.db", count: int = 600) -> tuple[Path, list[str]]:
    """A task library with ``count`` records, its article catalogue installed."""
    library = folder / name
    db_mod.init_db(library)
    store.migrate(library)
    keys = [f"K{index:04d}" for index in range(count)]
    with closing(sqlite3.connect(library)) as conn, conn:
        conn.executemany("INSERT INTO articles(zotero_key,title,import_order) VALUES (?,?,?)",
                         [(key, f"Record {key}", index) for index, key in enumerate(keys)])
    db_mod.init_db(library)
    return library, keys


def sql(library: Path, statement: str, rows=()) -> None:
    """A change made outside the product's own functions, as another tool would make it."""
    with closing(sqlite3.connect(library)) as conn, conn:
        if rows:
            conn.executemany(statement, rows)
        else:
            conn.execute(statement)


def decided(library: Path, rows, table: str = "decisions") -> None:
    """Decisions written straight into one of the two decision tables.

    Each row is ``(record, decision)`` or ``(record, decision, time)``.
    """
    values = []
    for row in rows:
        stamp = row[2] if len(row) > 2 else "2026-12-08T09:00:00"
        values.append((row[0], row[1], stamp, stamp))
    sql(library, f"INSERT OR REPLACE INTO {table}(zotero_key,decision,screened_at,updated_at) VALUES (?,?,?,?)", values)


def review(library: Path, review_id: str, members, status: str = "pending") -> None:
    """A title review whose members all come from the current import."""
    sql(library, "INSERT INTO title_duplicate_reviews(review_id,normalized_title,status,members_json,"
                 "created_at,updated_at) VALUES (?,? ,?,'[]','2026-12-08','2026-12-08')", [(review_id, "a title", status)])
    sql(library, "INSERT INTO title_duplicate_members(review_id,zotero_key,imported_in_batch) VALUES (?,?,1)",
        [(review_id, key) for key in members])


def statements_of(work) -> list[str]:
    """The SQL a piece of work runs on the connections it opens, in order."""
    seen = []
    patches = []
    for module in (db_mod, fulltext, coding):
        real_connect = module._connect

        def traced(path, real_connect=real_connect):
            connection = real_connect(path)
            connection.set_trace_callback(seen.append)
            return connection

        patches.append(mock.patch.object(module, "_connect", traced))
    with patches[0], patches[1], patches[2]:
        work()
    return seen


def count(statements: list[str], prefix: str) -> int:
    return sum(statement.startswith(prefix) for statement in statements)


class CachesMixin:
    def forget_libraries(self):
        for cache in (db_mod._INITIALISED, db_mod._PROGRESS, db_mod._STAGE2):
            cache.clear()
            self.addCleanup(cache.clear)


class Stage2ProgressTests(CachesMixin, unittest.TestCase):
    """复筛进度：不经过 HTTP，每改一步，新旧两种数法对照一次。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="rf_218_stage2_")
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)
        self.forget_libraries()
        self.library, self.keys = library_with(self.folder)
        self.included, self.excluded, self.rest = [], [], []
        for index, key in enumerate(self.keys[:200]):
            if index % 3 == 0:
                db_mod.save_decision(self.library, key, "include")
                self.included.append(key)
            else:
                db_mod.save_decision(self.library, key, "exclude")
                self.excluded.append(key)
        self.rest = self.keys[200:]

    def same(self, label: str, excluded=None) -> None:
        with switch_off():
            before = fulltext.get_stage2_progress(self.library, exclude_keys=excluded)
        with switch_on():
            after = fulltext.get_stage2_progress(self.library, exclude_keys=excluded)
        self.assertEqual(after, before, label)
        self.assertGreaterEqual(before["remaining"], 0)

    def old_without(self, archived, unacquired) -> dict:
        """按老办法：先去掉归档和未获取的，再为未获取的篇数数第二遍。"""
        with switch_off():
            exclude = set(archived) | set(unacquired)
            progress = (fulltext.get_stage2_progress(self.library, exclude_keys=exclude) if exclude
                        else fulltext.get_stage2_progress(self.library))
            if unacquired:
                before = (fulltext.get_stage2_progress(self.library, exclude_keys=set(archived)) if archived
                          else fulltext.get_stage2_progress(self.library))
                progress["not_retrieved"] = before["total"] - progress["total"]
            return progress

    def new_without(self, archived, unacquired) -> dict:
        with switch_on():
            return fulltext.stage2_progress_without(self.library, set(archived), set(unacquired))

    def same_without(self, label: str, archived, unacquired) -> None:
        self.assertEqual(self.new_without(archived, unacquired), self.old_without(archived, unacquired), label)

    def test_steps_agree(self):
        inc, exc, rest = self.included, self.excluded, self.rest
        self.same("nothing decided in stage 2")
        # 1. stage-2 decisions, one at a time, through the product's own save function
        for index, key in enumerate(inc[:40]):
            fulltext.save_stage2(self.library, key, "include" if index % 2 else "exclude")
            if index % 10 == 9:
                self.same(f"after {index + 1} stage-2 decisions")
        # 2. changes of mind and "maybe"
        for key in inc[:10]:
            fulltext.save_stage2(self.library, key, "maybe")
        self.same("after 10 changed to maybe")
        for key in inc[10:20]:
            fulltext.save_stage2(self.library, key, "include")
        self.same("after 10 more changed to include")
        # 3. stage-2 decisions outside the queue, written straight into the table
        decided(self.library, [(exc[0], "include"), (rest[0], "exclude"), ("no-such-record", "include")],
                table="stage2_decisions")
        self.same("after three stage-2 decisions outside the queue")
        # 4. stage-1 decisions changed after stage 2 was done
        for key in inc[:5]:
            db_mod.save_decision(self.library, key, "exclude")
        self.same("after five stage-1 includes became exclude")
        db_mod.save_decision(self.library, exc[0], "include")
        self.same("after one stage-1 exclude became include")
        db_mod.save_decision(self.library, rest[1], "include")
        fulltext.save_stage2(self.library, rest[1], "include")
        self.same("after one more record went through both stages")
        sql(self.library, "DELETE FROM decisions WHERE zotero_key=?", [(inc[5],), (inc[6],)])
        self.same("after two stage-1 decisions removed")
        # 5. two stage-1 changes between two reads that leave every count as it was
        db_mod.save_decision(self.library, rest[2], "exclude")
        self.same("after one more stage-1 exclude")
        db_mod.save_decision(self.library, inc[7], "exclude")
        db_mod.save_decision(self.library, rest[2], "include")
        self.same("after one include became exclude and another exclude became include")
        # 6. records marked as duplicates, title reviews opened and closed
        sql(self.library, "UPDATE articles SET is_duplicate_of='other' WHERE zotero_key=?", [(inc[20],), (rest[1],)])
        self.same("after two records with stage-2 decisions marked as duplicates")
        review(self.library, "review-1", [inc[21], inc[22]])
        self.same("after a title review opened")
        sql(self.library, "UPDATE title_duplicate_members SET imported_in_batch=0 WHERE zotero_key=?", [(inc[22],)])
        self.same("after one member marked as not from the current import")
        sql(self.library, "UPDATE title_duplicate_reviews SET status='undecided' WHERE review_id='review-1'")
        self.same("after the review set to undecided")
        sql(self.library, "UPDATE title_duplicate_reviews SET status='not_duplicate' WHERE review_id='review-1'")
        self.same("after the review closed")
        # 7. a record that is gone
        sql(self.library, "DELETE FROM articles WHERE zotero_key=?", [(inc[23],)])
        self.same("after one record with a stage-2 decision left the library")
        # 8. stage-2 decisions removed, then written again (as undo and the binary reset do)
        sql(self.library, "DELETE FROM stage2_decisions WHERE decision='maybe'")
        self.same("after every maybe in stage 2 removed")
        sql(self.library, "DELETE FROM stage2_decisions WHERE zotero_key=? AND decision<>'maybe'", [(inc[24],)])
        fulltext.save_stage2(self.library, inc[24], "exclude")
        self.same("after one stage-2 decision replaced")
        # 9. a report split as the correction flow does: a new record takes over a stage-2 decision
        sql(self.library, "INSERT INTO articles(zotero_key,title,import_order,raw_json) "
                          "VALUES ('split-1','Split record',1,'{\"_split_from\":\"x\"}')")
        sql(self.library, "UPDATE stage2_decisions SET zotero_key='split-1' WHERE zotero_key=?", [(inc[25],)])
        self.same("after a stage-2 decision moved to a split-off record")
        # 10. nothing about the library changed since the first count, and stage-2 decisions
        #     land where they never count
        sql(self.library, "UPDATE articles SET is_duplicate_of='other' WHERE zotero_key=?", [(exc[5],), (inc[41],)])
        review(self.library, "review-2", [inc[42]])
        db_mod._PROGRESS.clear()
        db_mod._STAGE2.clear()
        self.same("counted again from scratch")
        decided(self.library, [(exc[5], "include"), (inc[41], "exclude"), (inc[42], "include"),
                               (exc[6], "maybe"), (rest[3], "include")], table="stage2_decisions")
        self.same("after stage-2 decisions landed on a duplicate, on a record under review and outside the queue")
        # 11. those records come back
        sql(self.library, "UPDATE articles SET is_duplicate_of=NULL WHERE zotero_key=?", [(exc[5],), (inc[41],)])
        db_mod.save_decision(self.library, exc[6], "include")
        sql(self.library, "UPDATE title_duplicate_reviews SET status='not_duplicate' WHERE review_id='review-2'")
        self.same("after those records count again")
        for key in (inc[43], inc[44]):
            fulltext.save_stage2(self.library, key, "include")
        self.same("after two more stage-2 decisions")

    def test_archived_and_not_retrieved_reports(self):
        inc, exc, rest = self.included, self.excluded, self.rest
        for key, decision in ((inc[0], "include"), (inc[1], "exclude"), (inc[2], "maybe"), (inc[4], "include"),
                              (inc[5], "include"), (inc[6], "include"), (inc[7], "include")):
            fulltext.save_stage2(self.library, key, decision)
        sql(self.library, "UPDATE articles SET is_duplicate_of='other' WHERE zotero_key=?", [(inc[4],), (inc[8],)])
        review(self.library, "review-1", [inc[5]])
        sql(self.library, "DELETE FROM articles WHERE zotero_key=?", [(inc[6],)])
        db_mod.save_decision(self.library, inc[7], "exclude")
        decided(self.library, [(exc[0], "include"), (rest[0], "exclude"), ("no-such-record", "include")],
                table="stage2_decisions")
        kinds = {"stage-2 include": inc[0], "stage-2 exclude": inc[1], "stage-2 maybe": inc[2],
                 "included, not yet in stage 2": inc[3], "stage-2 include on a stage-1 exclude": exc[0],
                 "duplicate with a stage-2 decision": inc[4], "under review with a stage-2 decision": inc[5],
                 "record gone": inc[6], "stage-1 changed after stage 2": inc[7],
                 "duplicate without a stage-2 decision": inc[8],
                 "stage-2 decision without a stage-1 decision": rest[0], "never existed": "no-such-record",
                 "nothing to do with it": rest[1]}
        self.same("before any report is left out")
        self.same_without("nothing left out", set(), set())
        self.assertNotIn("not_retrieved", self.new_without(set(), set()))
        for name, key in kinds.items():
            self.same(f"{name} archived", {key})
            self.same_without(f"{name} archived", {key}, set())
            self.same_without(f"{name} not retrieved", set(), {key})
            self.same_without(f"{name} archived and not retrieved", {key}, {key})
        # Reports that never counted do not add to the number left out because they were not retrieved.
        self.assertEqual(self.new_without(set(), {inc[0], inc[3], exc[0]})["not_retrieved"], 2)
        self.assertEqual(self.new_without(set(), {inc[4], "no-such-record"})["not_retrieved"], 0)
        self.assertEqual(self.new_without({inc[0]}, {inc[0], inc[1]})["not_retrieved"], 1)
        six = lambda progress: {name: progress[name] for name in  # noqa: E731
                                ("total", "screened", "remaining", "include", "exclude", "maybe")}
        self.assertEqual(six(self.new_without({inc[0]}, {inc[0], inc[1]})), six(self.new_without(set(), {inc[0], inc[1]})))
        for first, second in itertools.combinations(kinds.values(), 2):
            self.same(f"two archived together: {first} {second}", {first, second})
            self.same_without("one archived, another not retrieved", {first}, {second})
            self.same_without("both archived, both not retrieved", {first, second}, {second, first})
        everything = set(kinds.values())
        self.same_without("everything archived", everything, set())
        self.same_without("everything archived and not retrieved", everything, everything)
        chosen = random.Random(11)
        for _ in range(60):
            archived = {key for key in everything if chosen.random() < 0.4}
            unacquired = {key for key in everything if chosen.random() < 0.4}
            self.same_without("a mixed batch", archived, unacquired)

    def test_once_warm_a_read_no_longer_joins_records(self):
        inc = self.included
        for key in inc[:10]:
            fulltext.save_stage2(self.library, key, "include")
        with switch_on():
            fulltext.get_stage2_progress(self.library)
            heavy = (STAGE2_TOTAL, STAGE2_JOINING, UNSCREENABLE, NOT_INCLUDED, WHOLE_LIBRARY, LINKING)
            again = statements_of(lambda: fulltext.get_stage2_progress(self.library))
            self.assertFalse(any(count(again, prefix) for prefix in heavy), again)
            self.assertLessEqual(len(again), 14, again)
            fulltext.save_stage2(self.library, inc[10], "include")
            after_save = statements_of(lambda: fulltext.get_stage2_progress(self.library))
            self.assertFalse(any(count(after_save, prefix) for prefix in heavy), after_save)
            self.assertLessEqual(len(after_save), len(again) + 4, after_save)
            # A stage-1 decision changed: only the half that reads the decision tables is looked at again.
            db_mod.save_decision(self.library, self.rest[0], "include")
            after_stage1 = statements_of(lambda: fulltext.get_stage2_progress(self.library))
            self.assertEqual(count(after_stage1, NOT_INCLUDED), 1)
            self.assertFalse(any(count(after_stage1, prefix) for prefix in
                                 (STAGE2_TOTAL, STAGE2_JOINING, UNSCREENABLE, WHOLE_LIBRARY, LINKING)), after_stage1)
            # A record changed: the half that joins records is looked at again.
            sql(self.library, "UPDATE articles SET is_duplicate_of='other' WHERE zotero_key=?", [(inc[11],)])
            after_record = statements_of(lambda: fulltext.get_stage2_progress(self.library))
            self.assertEqual(count(after_record, UNSCREENABLE), 1)
            self.assertEqual(count(after_record, NOT_INCLUDED), 1)
            self.assertFalse(count(after_record, STAGE2_TOTAL) or count(after_record, STAGE2_JOINING), after_record)

    def test_only_a_bounded_number_of_libraries_are_remembered(self):
        libraries = [library_with(self.folder, f"library{index}.db", count=20)[0] for index in range(4)]
        for library in libraries:
            for index in range(6):
                db_mod.save_decision(library, f"K{index:04d}", "include")
            fulltext.save_stage2(library, "K0000", "include")
        with switch_on(), mock.patch.object(db_mod, "_PROGRESS_LIMIT", 2):
            for library in libraries:
                fulltext.get_stage2_progress(library)
            self.assertLessEqual(len(db_mod._PROGRESS), 2)
            self.assertLessEqual(len(db_mod._STAGE2), 2)
            self.assertEqual(fulltext.get_stage2_progress(libraries[0]),
                             {"total": 6, "screened": 1, "remaining": 5, "include": 1, "exclude": 0, "maybe": 0})

    def test_a_library_whose_catalogue_version_cannot_be_trusted_is_counted_the_old_way(self):
        plain = self.folder / "plain.db"
        db_mod.init_db(plain)
        with closing(sqlite3.connect(plain)) as conn, conn:
            conn.executemany("INSERT INTO articles(zotero_key,title,import_order) VALUES (?,?,?)",
                             [("P1", "one", 1), ("P2", "two", 2), ("P3", "three", 3)])
        db_mod.save_decision(plain, "P1", "include")
        db_mod.save_decision(plain, "P2", "exclude")
        fulltext.save_stage2(plain, "P1", "include")
        with switch_off():
            before = fulltext.get_stage2_progress(plain)
            before_without = fulltext.get_stage2_progress(plain, exclude_keys={"P1"})
        with switch_on():
            self.assertEqual(fulltext.get_stage2_progress(plain), before)
            self.assertEqual(fulltext.get_stage2_progress(plain, exclude_keys={"P1"}), before_without)
            self.assertIsNone(fulltext.stage2_progress_without(plain, {"P1"}, {"P3"}))

    def test_with_the_switch_off_nothing_is_remembered(self):
        for key in self.included[:5]:
            fulltext.save_stage2(self.library, key, "include")
        with switch_off():
            twice = statements_of(lambda: [fulltext.get_stage2_progress(self.library) for _ in range(2)])
            self.assertEqual(count(twice, STAGE2_TOTAL), 2)
            self.assertEqual(count(twice, STAGE2_JOINING), 2)
        self.assertEqual(db_mod._PROGRESS, {})
        self.assertEqual(db_mod._STAGE2, {})


class CodingProgressTests(CachesMixin, unittest.TestCase):
    """编码进度：队列只取键，四项数字与排好序的队列相同。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="rf_218_coding_")
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)
        self.forget_libraries()
        self.library, self.keys = library_with(self.folder)
        for index, key in enumerate(self.keys[:120]):
            db_mod.save_decision(self.library, key, "include" if index < 60 else "exclude")

    def old(self, excluded=None) -> dict:
        queue = coding.coding_queue(self.library)
        if excluded:
            queue = [key for key in queue if key not in excluded]
        return coding.coding_progress(self.library, owner_db=self.library, queue=queue)

    def new(self, excluded=None) -> dict:
        with switch_on():
            return coding.coding_progress_by_keys(self.library, owner_db=self.library, excluded=excluded)

    def same(self, label: str, excluded=None) -> None:
        before, after = self.old(excluded), self.new(excluded)
        self.assertEqual(after, before, label)
        with switch_on():
            keys = coding.coding_queue_keys(self.library)
        self.assertEqual(keys - set(excluded or ()), set(coding.coding_queue(self.library)) - set(excluded or ()), label)

    def test_progress_agrees_at_every_step(self):
        keys = self.keys
        self.same("no dimensions and no stage-2 decisions")
        design = coding.add_dimension(self.library, "Design", "text", [])
        arm = coding.add_dimension(self.library, "Arm", "choice", ["A", "B"])
        size = coding.add_dimension(self.library, "Sample size", "numeric", [])
        self.same("three dimensions, nothing filled in")
        for key in keys[:20]:
            coding.save_coding_value(self.library, design, key, "cohort")
        coding.save_coding_note(self.library, design, keys[0], "see page 3")
        self.same("one dimension filled in for twenty records")
        for key in keys[:12]:
            coding.save_coding_value(self.library, arm, key, "B")
        for key in keys[:7]:
            coding.save_coding_value(self.library, size, key, "84")
        self.same("all three filled in for seven records")
        self.assertEqual(self.new()["coded"], 7)
        coding.save_coding_value(self.library, arm, keys[1], "")
        self.same("one value cleared")
        self.assertEqual(self.new()["coded"], 6)
        coding.save_coding_value(self.library, size, keys[13], "  ")
        self.same("one value that is only spaces")
        # Stage-2 decisions start: the queue becomes the records included in stage 2.
        for index, key in enumerate(keys[:30]):
            fulltext.save_stage2(self.library, key, "include" if index % 2 == 0 else "exclude")
        self.same("fifteen records included in stage 2")
        self.assertEqual(self.new()["total"], 15)
        for key in keys[30:40]:
            fulltext.save_stage2(self.library, key, "maybe")
        self.same("maybe in stage 2 does not enter the queue")
        spare = coding.add_dimension(self.library, "Spare", "text", [])
        coding.delete_dimension(self.library, spare)
        self.same("an empty dimension removed")
        # A dimension with values removed straight from the tables.
        sql(self.library, "DELETE FROM coding_values WHERE dimension_id=?", [(size,)])
        sql(self.library, "DELETE FROM coding_dimensions WHERE id=?", [(size,)])
        self.same("one dimension with values removed")
        # Every decision in stage 2 is something other than include: the queue falls back to stage 1.
        sql(self.library, "UPDATE stage2_decisions SET decision='exclude'")
        self.same("the queue falls back to the stage-1 includes")
        self.assertEqual(self.new()["total"], 60 - 40)
        fulltext.save_stage2(self.library, keys[59], "include")
        self.same("one include in stage 2 brings its own queue back")
        self.assertEqual(self.new()["total"], 1)
        # A record the queue would name but which is not in the library any more.
        sql(self.library, "DELETE FROM articles WHERE zotero_key=?", [(keys[59],)])
        self.same("the only stage-2 include lost its record")
        sql(self.library, "DELETE FROM stage2_decisions")
        decided(self.library, [(keys[100], "include"), (keys[101], "maybe")], table="stage2_decisions")
        self.same("stage-2 decisions written straight into the table")
        # Archived reports leave the queue.
        self.same("one archived", {keys[0], keys[100]})
        self.same("several archived", {keys[1], keys[2], keys[100], keys[500], "no-such-record"})
        chosen = random.Random(5)
        for _ in range(40):
            self.same("a mixed batch of archived reports",
                      {key for key in keys[::7] if chosen.random() < 0.3})

    def test_counting_by_keys_reads_no_record_rows_in_import_order(self):
        for index, key in enumerate(self.keys[:30]):
            fulltext.save_stage2(self.library, key, "include" if index % 2 == 0 else "exclude")
        coding.add_dimension(self.library, "Design", "text", [])
        with switch_on():
            read = statements_of(lambda: coding.coding_progress_by_keys(self.library, owner_db=self.library))
        self.assertFalse(any(QUEUE_ORDERED in statement or "JOIN articles" in statement for statement in read), read)
        with switch_off():
            queued = statements_of(lambda: coding.coding_progress(self.library, owner_db=self.library))
        self.assertTrue(any(QUEUE_ORDERED in statement for statement in queued), queued)


class DecisionCountsTests(CachesMixin, unittest.TestCase):
    """可用标签数与末尾连续排除数：与读出全部决定的算法相同。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="rf_218_counts_")
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)
        self.forget_libraries()
        self.library, self.keys = library_with(self.folder, count=400)

    def old_labeled(self) -> int:
        return sum(1 for row in db_mod.list_decisions(self.library) if row["decision"] in ("include", "exclude"))

    def old_streak(self) -> int:
        return current_streak([str(row["decision"]) for row in db_mod.list_decisions_chrono(self.library)])

    def same(self, label: str) -> None:
        self.assertEqual(db_mod.count_labeled(self.library), self.old_labeled(), label)
        self.assertEqual(db_mod.count_trailing_excludes(self.library), self.old_streak(), label)

    def test_counts_agree(self):
        self.same("no decisions")
        self.assertEqual(db_mod.count_labeled(self.library), 0)
        self.assertEqual(db_mod.count_trailing_excludes(self.library), 0)
        chosen = random.Random(23)
        values = ["exclude", "exclude", "include", "maybe", "Exclude"]
        for round_no in range(15):
            # Many decisions share a second: the order inside one second is by record key.
            rows = [(chosen.choice(self.keys), chosen.choice(values), f"2026-12-08T10:0{chosen.randint(0, 3)}:0{chosen.randint(0, 5)}")
                    for _ in range(chosen.randint(1, 60))]
            decided(self.library, rows)
            for _ in range(chosen.randint(0, 4)):
                sql(self.library, "DELETE FROM decisions WHERE zotero_key=?", [(chosen.choice(self.keys),)])
            self.same(f"round {round_no + 1}")
        decided(self.library, [(key, "exclude", "2026-12-09T08:00:00") for key in self.keys])
        self.same("every decision is an exclude")
        self.assertEqual(db_mod.count_trailing_excludes(self.library), len(self.keys))
        decided(self.library, [(self.keys[0], "include", "2026-12-10T08:00:00")])
        self.same("the newest decision is an include")
        self.assertEqual(db_mod.count_trailing_excludes(self.library), 0)
        decided(self.library, [(self.keys[1], "exclude", "2026-12-10T08:00:00")])
        self.same("an exclude in the same second, on a record that sorts after it")
        self.assertEqual(db_mod.count_trailing_excludes(self.library), 1)
        decided(self.library, [(self.keys[0], "exclude", "2026-12-10T08:00:00")])
        self.same("the include in that second became an exclude: every decision is an exclude again")
        self.assertEqual(db_mod.count_trailing_excludes(self.library), len(self.keys))
        decided(self.library, [(self.keys[2], "maybe", "2026-12-10T08:00:00")])
        self.same("a maybe ends the run")
        self.assertEqual(db_mod.count_trailing_excludes(self.library), 0)
        decided(self.library, [(self.keys[3], "exclude", "2026-12-10T07:59:00")])
        self.same("an older exclude is not part of the tail")
        self.assertEqual(db_mod.count_trailing_excludes(self.library), 0)

    def test_counting_reads_no_record_rows_and_sorts_nothing(self):
        decided(self.library, [(key, "exclude") for key in self.keys[:100]])
        read = statements_of(lambda: (db_mod.count_labeled(self.library), db_mod.count_trailing_excludes(self.library)))
        self.assertFalse(any("JOIN articles" in statement for statement in read), read)
        self.assertFalse(any(statement.startswith("SELECT zotero_key, decision, exclusion_reason") for statement in read), read)
        self.assertLessEqual(len(read), 4, read)


class RequestTests(unittest.TestCase):
    """真实请求：进度接口、排序状态接口、保存复筛决定的回执。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="rf_218_stage2_api_")
        cls._root = Path(cls._tmp.name).resolve()

        def _cleanup_tmp_dir():
            gc.collect()
            for cache in (db_mod._INITIALISED, db_mod._PROGRESS, db_mod._STAGE2):
                cache.clear()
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
        for patch in (mock.patch.object(main_mod, "DATA_DIR", cls._root),
                      mock.patch.object(app.state.review_workflow, "data_dir", cls._root)):
            patch.start()
            cls.addClassCleanup(patch.stop)
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.addClassCleanup(cls.client.__exit__, None, None, None)
        user = auth_mod.create_user("stage2-owner@example.test", PASSWORD)
        cls.headers = {"Authorization": "Bearer " + auth_mod.create_access_token(user["id"], user["username"])}
        cls.username = user["username"]
        cls.tasks = {}
        for name in ("main", "on", "off"):
            resp = cls.client.post("/api/tasks", json={"name": f"stage two {name}"}, headers=cls.headers)
            assert resp.status_code in (200, 201), resp.text
            task_id = resp.json()["task_id"]
            cls.tasks[name] = task_id
            library = _screener_db(_task_or_404(task_id), cls.username)
            store.migrate(library)
            with closing(sqlite3.connect(library)) as conn, conn:
                for index in range(1, 61):
                    conn.execute("INSERT OR IGNORE INTO articles(zotero_key,title,import_order) VALUES (?,?,?)",
                                 (f"K{index}", f"Record {index}", index))
                conn.execute("UPDATE articles SET is_duplicate_of='K1' WHERE zotero_key='K60'")
                # The table of retrieval records, as the product installs it.
                for statement in review_corrections._REPORT_STATE_SCHEMA.split(";"):
                    if statement.strip():
                        conn.execute(statement)
            db_mod.init_db(library)

    def _library(self, name: str) -> Path:
        return _screener_db(_task_or_404(self.tasks[name]), self.username)

    def _both_ways(self, path: str) -> None:
        with switch_off():
            before = self.client.get(path, headers=self.headers)
        with switch_on():
            after = self.client.get(path, headers=self.headers)
        self.assertEqual(after.status_code, 200, after.text)
        self.assertEqual(after.json(), before.json(), path)

    def test_progress_and_ranking_status_do_not_depend_on_the_switch(self):
        task_id, library = self.tasks["main"], self._library("main")
        progress, status = f"/api/tasks/{task_id}/progress", f"/api/tasks/{task_id}/al/status"
        self._both_ways(progress)
        self._both_ways(status)
        decided(library, [(f"K{index}", "include" if index <= 10 else "exclude" if index <= 25 else "maybe")
                          for index in range(1, 31)])
        self._both_ways(progress)
        self._both_ways(status)
        design = coding.add_dimension(library, "Design", "text", [])
        arm = coding.add_dimension(library, "Arm", "choice", ["A", "B"])
        for index in range(1, 8):
            coding.save_coding_value(library, design, f"K{index}", "cohort")
        for index in range(1, 4):
            coding.save_coding_value(library, arm, f"K{index}", "A")
        self._both_ways(progress)
        for index in range(1, 9):
            fulltext.save_stage2(library, f"K{index}", "include" if index % 2 else "exclude")
        self._both_ways(progress)
        sql(library, "INSERT INTO review_report_retrieval(report_id,status,updated_at) VALUES ('K2','not_retrieved','2026-12-08'),"
                     "('K4','not_retrieved','2026-12-08'),('K6','retrieved','2026-12-08'),('K40','not_retrieved','2026-12-08')")
        self._both_ways(progress)
        self.assertEqual(self.client.get(progress, headers=self.headers).json()["stage2"]["not_retrieved"], 2)
        review(library, "review-1", ["K9", "K10"])
        self._both_ways(progress)
        self._both_ways(status)
        sql(library, "UPDATE articles SET is_duplicate_of='other' WHERE zotero_key='K11'")
        db_mod.save_decision(library, "K3", "exclude")
        self._both_ways(progress)
        self._both_ways(status)

    def test_progress_does_not_build_an_ordered_coding_queue(self):
        """进度只需要知道队列里有哪些文献，不需要它们的顺序：开关打开时不排编码队列。"""
        path = f"/api/tasks/{self.tasks['main']}/progress"
        with mock.patch.object(coding, "coding_queue", wraps=coding.coding_queue) as ordered:
            with switch_on():
                self.assertEqual(self.client.get(path, headers=self.headers).status_code, 200)
            self.assertEqual(ordered.call_count, 0)
            with switch_off():
                self.assertEqual(self.client.get(path, headers=self.headers).status_code, 200)
            self.assertEqual(ordered.call_count, 1)

    def _answers(self, task_id: str) -> list[str]:
        base = f"/api/tasks/{task_id}"
        requests = [("post", "/stage2/decisions", {"zotero_key": "K1", "decision": "include"}),
                    ("get", "/progress", None),
                    ("post", "/stage2/decisions", {"zotero_key": "K2", "decision": "exclude"}),
                    ("post", "/stage2/decisions", {"zotero_key": "K3", "decision": "include"}),
                    ("get", "/progress", None),
                    ("post", "/stage2/decisions", {"zotero_key": "K1", "decision": "exclude"}),
                    ("get", "/progress", None)]
        out = []
        for method, route, body in requests:
            resp = self.client.request(method.upper(), base + route, json=body, headers=self.headers)
            self.assertEqual(resp.status_code, 200, resp.text)
            text = json.dumps(resp.json(), sort_keys=True, ensure_ascii=False)
            out.append(re.sub(r"T\d{2}:\d{2}:\d{2}", "T<TIME>", text).replace(task_id, "TASK"))
        return out

    def test_stage2_receipts_do_not_depend_on_the_switch(self):
        for name in ("on", "off"):
            decided(self._library(name), [(f"K{index}", "include") for index in range(1, 11)])
        with switch_off():
            off = self._answers(self.tasks["off"])
        with switch_on():
            on = self._answers(self.tasks["on"])
        self.assertEqual(on, off)
        self.assertEqual(len(on), 7)
        self.assertIn('"total": 10', on[-1])
        self.assertIn('"screened": 3', on[-1])


if __name__ == "__main__":
    unittest.main()
