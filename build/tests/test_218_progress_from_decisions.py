# -*- coding: utf-8 -*-
"""2.1.8 初筛进度只在决定表上数（coscreen/db.py 的 get_progress、review_corrections.py 的
get_progress_excluding）。

初筛进度原来两条查询都从「全部文献」出发：一条数可以筛的文献有多少，另一条
把每条文献连到它的决定上数已判定多少——文献越多越慢。现在：

- 「可以筛的文献有多少」（总数）和「有决定却不计入的那几条」（重复文献、
  标题复核未结的、文献已不在的）只随文献目录和未结的标题复核变化，所以每个
  库记住上一次数出来的结果，变了才重数；
- 「已判定多少」每次在决定表上分组数出来，再减去上面那几条——量只和已判定
  的条数有关；
- 上次之后新进来的决定行逐条看一眼，不经产品写进来的决定也不会算错。

本文件钉住：

- 17 步逐步对照：新建决定、改判、待定、标成重复、打开和关闭标题复核、改动
  复核成员的「本次导入」标记、删除决定——每一步新旧两种数法的六个数字相同；
- 不经产品写进来的决定（落在重复文献上、没有文献的决定、改值、删除）也数得对；
- 「有决定却不计入」的文献超过一千条时照样数得对；
- 已归档的报告：每一类文献（已判定、未判定、重复、复核中、文献已不在……）
  单独归档、两两归档、成批归档，新旧结论相同；
- 一个库每个版本只整库数一遍，之后的读取不再扫全库；
- 文献目录版本靠不住的库（抬目录版本的触发器没有都装在文献表上，或者名字在、
  却不再抬版本）照旧用老办法；触发器被删掉又装回来之间改过的文献，靠库的结构
  版本发现；
- 文献目录被弄坏之后不拿记住的总数顶替，报不报错、报什么错都和开关关闭时一样：
  读不出一行的当场回到老办法；只坏了后面某一页、读一行看不出来的，记住的总数
  还在时限内时照常给出，过了时限回到老办法；
- 记住的库有数量上限；开关关闭时走老办法；
- 一边保存一边读进度不会读出错数或报错；
- 真实请求：保存的回执和进度接口，开关打开与关闭时回答相同。
"""

from __future__ import annotations

import gc
import json
import os
import re
import sqlite3
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import db as db_mod  # noqa: E402
from coscreen import review_corrections  # noqa: E402
from coscreen import review_workflow as store  # noqa: E402
from coscreen import runtime_switches  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402
from custom_backend.main import _screener_db, _task_or_404, app  # noqa: E402

PASSWORD = "R218-Progress!!"

#: 按老办法数时两条整库查询的开头。
WHOLE_LIBRARY = "SELECT COUNT(*) FROM articles a WHERE is_duplicate_of IS NULL"
LINKING = "SELECT d.zotero_key FROM decisions d LEFT JOIN articles a"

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


def decided(library: Path, rows) -> None:
    """Decisions written straight into the decisions table."""
    sql(library, "INSERT OR REPLACE INTO decisions(zotero_key,decision,screened_at,updated_at) "
                 "VALUES (?,?,'2026-12-08','2026-12-08')", rows)


def review(library: Path, review_id: str, members, status: str = "pending") -> None:
    """A title review whose members all come from the current import."""
    sql(library, "INSERT INTO title_duplicate_reviews(review_id,normalized_title,status,members_json,"
                 "created_at,updated_at) VALUES (?,? ,?,'[]','2026-12-08','2026-12-08')", [(review_id, "a title", status)])
    sql(library, "INSERT INTO title_duplicate_members(review_id,zotero_key,imported_in_batch) VALUES (?,?,1)",
        [(review_id, key) for key in members])


def both_ways(library: Path, excluded=None) -> tuple[dict, dict]:
    """(按老办法数, 在决定表上数)。"""
    with switch_off():
        before = review_corrections.get_progress_excluding(library, excluded)
    with switch_on():
        after = review_corrections.get_progress_excluding(library, excluded)
    return before, after


def statements_of(work) -> list[str]:
    """The SQL a piece of work runs on the connections it opens, in order."""
    seen = []
    real_connect = db_mod._connect

    def traced(path):
        connection = real_connect(path)
        connection.set_trace_callback(seen.append)
        return connection

    with mock.patch.object(db_mod, "_connect", traced):
        work()
    return seen


def count(statements: list[str], prefix: str) -> int:
    return sum(statement.startswith(prefix) for statement in statements)


def progress_readers(library: Path) -> tuple:
    """The three readings that reuse the remembered total, as callables."""
    from coscreen import fulltext

    return (lambda: db_mod.get_progress(library),
            lambda: review_corrections.get_progress_excluding(library, {"K0000", "K0001"}),
            lambda: fulltext.get_stage2_progress(library))


def progress_reads(library: Path) -> tuple[dict, dict, dict]:
    return tuple(read() for read in progress_readers(library))


def outcome(read):
    """What one reading gives: its value, or the error it raises (as text, to compare)."""
    try:
        return read()
    except sqlite3.Error as error:
        return f"raises {type(error).__name__}: {error}"


def _seen_only_by_a_full_read(library: Path) -> bool:
    """Reading one record of the catalogue still works; reading every record fails."""
    try:
        with closing(sqlite3.connect(library)) as conn:
            conn.execute(db_mod._ARTICLE_READABLE_ON).fetchall()
    except sqlite3.Error:
        return False
    try:
        with closing(sqlite3.connect(library)) as conn:
            conn.execute(db_mod._TOTAL_ON).fetchall()
    except sqlite3.DatabaseError:
        return True
    return False


def _unreadable_at_its_first_record(library: Path) -> bool:
    """The library's version can still be read, but not the first record of the catalogue."""
    try:
        with closing(sqlite3.connect(library)) as conn:
            if db_mod._catalogue_revision_on(conn) is None:
                return False
            conn.execute(db_mod._ARTICLE_READABLE_ON).fetchall()
    except sqlite3.DatabaseError:
        return True
    return False


def unreadable_table(statement: str):
    """For damage_a_page: the catalogue and the settings still read, but the table that
    ``statement`` reads does not."""
    def noticed(library: Path) -> bool:
        try:
            with closing(sqlite3.connect(library)) as conn:
                if db_mod._catalogue_revision_on(conn) is None:
                    return False
                conn.execute(db_mod._ARTICLE_READABLE_ON).fetchall()
                conn.execute("SELECT * FROM workflow_state").fetchall()
        except sqlite3.Error:
            return False
        try:
            with closing(sqlite3.connect(library)) as conn:
                conn.execute(statement).fetchall()
        except sqlite3.DatabaseError:
            return True
        return False
    return noticed


def damage_a_page(library: Path, noticed, what: str, candidates=None) -> int:
    """Overwrite one page of the library file with garbage.

    The pages in ``candidates`` (page numbers, tried in order; default: every page after
    the first) are tried until one is found whose damage is of the wanted kind, which
    ``noticed(library)`` says. A page whose damage is of another kind is put back byte
    for byte. Returns the page number.
    """
    with closing(sqlite3.connect(library)) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        page_size = int(conn.execute("PRAGMA page_size").fetchone()[0])
    if candidates is None:
        candidates = range(2, page_count(library) + 1)
    with open(library, "r+b") as handle:
        for page in candidates:
            handle.seek((page - 1) * page_size)
            original = handle.read(page_size)
            handle.seek((page - 1) * page_size)
            handle.write(b"\x00\xff" * (page_size // 2))
            handle.flush()
            if noticed(library):
                return page
            handle.seek((page - 1) * page_size)
            handle.write(original)
            handle.flush()
    raise AssertionError(f"no page of {library.name} found where {what}")


def page_count(library: Path) -> int:
    with closing(sqlite3.connect(library)) as conn:
        return int(conn.execute("PRAGMA page_count").fetchone()[0])


def damage_a_later_page(library: Path) -> int:
    """Overwrite one page of the article table that its first record is not on: reading
    a single record does not notice it, reading every record does."""
    pages = page_count(library)
    return damage_a_page(library, _seen_only_by_a_full_read,
                         "the article table is damaged after its first records",
                         range(pages, pages // 2, -1))


def damage_the_first_records_page(library: Path) -> int:
    """Overwrite one page of the article table that its first record is on: reading a
    single record fails."""
    return damage_a_page(library, _unreadable_at_its_first_record, "the article table is damaged at its first record")


#: 抬文献目录版本的三个触发器（coscreen.review_workflow._SCHEMA）。
TRIGGER_NAMES = ("workflow_catalog_insert", "workflow_catalog_update", "workflow_catalog_delete")


def catalogue_triggers(library: Path) -> list[str]:
    """The statements that created the three triggers bumping the catalogue version."""
    with closing(sqlite3.connect(library)) as conn:
        return [row[0] for row in conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name='articles'"
            " AND name LIKE 'workflow_catalog_%' ORDER BY name")]


def replace_catalogue_triggers(library: Path, statements) -> None:
    """Drop the three triggers and run ``statements`` in their place."""
    for name in TRIGGER_NAMES:
        sql(library, f"DROP TRIGGER {name}")
    for statement in statements:
        sql(library, statement)


class ProgressFromDecisionsTests(unittest.TestCase):
    """不经过 HTTP：每改一步，新旧两种数法对照一次。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="rf_218_progress_")
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)
        for cache in (db_mod._INITIALISED, db_mod._PROGRESS):
            cache.clear()
            self.addCleanup(cache.clear)
        self.library, self.keys = library_with(self.folder)
        self.decided = self.keys[:200]
        for index, key in enumerate(self.decided):
            db_mod.save_decision(self.library, key, "include" if index % 3 == 0 else "exclude")

    def same(self, label: str, excluded=None) -> None:
        before, after = both_ways(self.library, excluded)
        self.assertEqual(after, before, label)
        self.assertGreaterEqual(before["remaining"], 0)

    def test_seventeen_steps_agree(self):
        self.same("as loaded")
        pending = [key for key in self.keys if key not in self.decided]
        already = list(self.decided)
        # 1. new decisions, one at a time, through the product's own save function
        for index, key in enumerate(pending[:100]):
            db_mod.save_decision(self.library, key, "include" if index % 4 == 0 else "exclude")
            if index % 25 == 24:
                self.same(f"after {index + 1} new decisions")
        # 2. changes of mind and a "maybe"
        for index, key in enumerate(already[:50]):
            db_mod.save_decision(self.library, key, "exclude" if index % 2 else "include")
        self.same("after 50 changed decisions")
        for key in pending[100:110]:
            db_mod.save_decision(self.library, key, "maybe")
        self.same("after 10 maybe decisions")
        # 3. records marked as duplicates (decided and undecided ones)
        marked = already[50:60] + pending[110:120]
        sql(self.library, "UPDATE articles SET is_duplicate_of='other' WHERE zotero_key=?", [(key,) for key in marked])
        self.same("after 20 records marked as duplicates")
        for key in pending[120:140]:
            db_mod.save_decision(self.library, key, "include")
        self.same("after 20 more decisions")
        for key in already[60:70]:
            db_mod.save_decision(self.library, key, "exclude")
        self.same("after 10 more changed decisions")
        # 4. an open title review over decided and undecided records
        members = already[70:80] + pending[140:150]
        review(self.library, "review-1", members)
        self.same("after a title review opened")
        sql(self.library, "UPDATE title_duplicate_members SET imported_in_batch=0 WHERE zotero_key=?",
            [(key,) for key in members[:5]])
        self.same("after five members marked as not from the current import")
        sql(self.library, "UPDATE title_duplicate_reviews SET status='undecided' WHERE review_id='review-1'")
        self.same("after the review set to undecided")
        for key in pending[150:160]:
            db_mod.save_decision(self.library, key, "include")
        self.same("after 10 more decisions while the review is open")
        sql(self.library, "UPDATE title_duplicate_reviews SET status='not_duplicate' WHERE review_id='review-1'")
        self.same("after the review closed as not duplicates")
        sql(self.library, "UPDATE articles SET is_duplicate_of=NULL WHERE zotero_key=?", [(key,) for key in marked[:5]])
        self.same("after five records no longer duplicates")
        # 5. decisions removed
        sql(self.library, "DELETE FROM decisions WHERE zotero_key=?", [(key,) for key in already[:20] + pending[160:165]])
        self.same("after 25 decisions removed")
        # 6. a review closed as duplicates: the keeper is counted again, the others stay out
        sql(self.library, "UPDATE articles SET is_duplicate_of=? WHERE zotero_key=?",
            [(members[0], key) for key in members[5:8]])
        sql(self.library, "UPDATE title_duplicate_reviews SET status='duplicate', keeper_key=? WHERE review_id='review-1'",
            [(members[0],)])
        self.same("after the review closed as duplicates")

    def test_decisions_written_past_the_product_are_counted_the_same_way(self):
        self.same("as loaded")
        rest = self.keys[200:]
        sql(self.library, "UPDATE articles SET is_duplicate_of='other' WHERE zotero_key=?", [(rest[0],), (rest[1],)])
        review(self.library, "review-1", [rest[2]])
        self.same("after the catalogue and the reviews changed")
        # written straight into the decisions table: on a duplicate, on a record with no article,
        # on a record under review, and on an ordinary record.
        rows = [(rest[0], "include"), ("missing-record", "include"), (rest[2], "exclude"), (rest[3], "exclude")]
        decided(self.library, rows)
        self.same("after four decisions written straight into the table")
        decided(self.library, [("missing-record-2", "maybe")])
        self.same("after one more written straight into the table")
        sql(self.library, "DELETE FROM decisions WHERE zotero_key='missing-record'")
        self.same("after one of them removed")
        sql(self.library, "UPDATE decisions SET decision='maybe' WHERE zotero_key=?", [(rest[0],)])
        self.same("after one of them changed its value")
        sql(self.library, "DELETE FROM decisions WHERE zotero_key=?", [(rest[2],)])
        self.same("after the decision under review removed")
        for key in (rest[4], rest[5]):
            db_mod.save_decision(self.library, key, "include")
        self.same("after two saves by the product")
        # The catalogue changes once more: everything is counted again from the library as it is now.
        sql(self.library, "UPDATE articles SET is_duplicate_of='other' WHERE zotero_key=?", [(rest[6],)])
        self.same("after the catalogue changed once more")
        db_mod._PROGRESS.clear()
        self.same("counted again from scratch")
        # Nothing about the library changed since: a decision that lands on a record which
        # never counted and had no decision before is still left out.
        review(self.library, "review-2", [rest[7]])
        db_mod._PROGRESS.clear()
        self.same("after one more review opened")
        decided(self.library, [(rest[1], "include"), (rest[7], "exclude"), ("missing-record-3", "maybe")])
        self.same("after decisions landed on a duplicate, on a record under review and on no record")
        for key in (rest[8], rest[9]):
            db_mod.save_decision(self.library, key, "exclude")
        self.same("after two more saves by the product")

    def test_more_than_a_thousand_decisions_on_records_that_do_not_count(self):
        library, keys = library_with(self.folder, "wide.db", count=1500)
        decided(library, [(key, "include" if index % 2 else "exclude") for index, key in enumerate(keys)])
        sql(library, "UPDATE articles SET is_duplicate_of='other' WHERE zotero_key IN (SELECT zotero_key FROM decisions)")

        def same(label):
            with switch_off():
                before = db_mod.get_progress(library)
            with switch_on():
                after = db_mod.get_progress(library)
            self.assertEqual(after, before, label)
            return before

        before = same("every decided record is a duplicate")
        self.assertEqual(before, {"total": 0, "screened": 0, "remaining": 0, "include": 0, "exclude": 0, "maybe": 0})
        sql(library, "UPDATE articles SET is_duplicate_of=NULL WHERE rowid % 3 <> 0")
        before = same("after two thirds of them count again")
        self.assertEqual((before["total"], before["screened"]), (1000, 1000))
        decided(library, [(key, "maybe") for key in keys[1400:1450]])
        same("after fifty more decisions on duplicates")
        db_mod._PROGRESS.clear()
        same("counted again from scratch")

    def test_archived_reports_over_every_kind_of_record(self):
        keys = self.keys
        sql(self.library, "UPDATE articles SET is_duplicate_of='other' WHERE zotero_key=?", [(key,) for key in keys[210:212]])
        review(self.library, "review-1", keys[220:223])
        review(self.library, "review-2", keys[224:225])
        sql(self.library, "UPDATE title_duplicate_members SET imported_in_batch=0 WHERE zotero_key=?", [(keys[224],)])
        sql(self.library, "DELETE FROM articles WHERE zotero_key=?", [(keys[240],)])
        kinds = {"include": keys[201], "exclude": keys[202], "maybe": keys[200], "undecided": keys[203],
                 "duplicate with a decision": keys[210], "duplicate": keys[211],
                 "in an open review with a decision": keys[220], "in an open review": keys[221],
                 "in an open review, undecided": keys[222], "in a review but from an earlier import": keys[224],
                 "record gone": keys[240], "record never existed": "no-such-record",
                 "decided earlier": self.decided[0], "decided earlier too": self.decided[1]}
        decided(self.library, [(keys[200], "maybe"), (keys[201], "include"), (keys[202], "exclude"),
                               (keys[210], "include"), (keys[220], "exclude"), (keys[224], "maybe"),
                               (keys[240], "maybe"), ("no-such-record", "include")])
        counts = ("maybe", "include", "exclude")

        def check(label):
            base, new_base = both_ways(self.library)
            self.assertEqual(new_base, base, label)
            for name, key in kinds.items():
                self.same(f"{label}: {name}", {key})
            self.not_moved = [name for name, key in kinds.items() if both_ways(self.library, {key})[0] == base]
            return base

        base = check("as loaded")
        # Archiving a report takes its records out of the total and of the decided counts
        # together; reports on records that never counted change nothing.
        for name in ("include", "exclude", "maybe"):
            gone = both_ways(self.library, {kinds[name]})[0]
            self.assertEqual((base["total"] - gone["total"], base[name] - gone[name], base["screened"] - gone["screened"]),
                             (1, 1, 1), name)
            self.assertEqual(gone["remaining"], base["remaining"])
        self.assertEqual(both_ways(self.library, {kinds["undecided"]})[0]["total"], base["total"] - 1)
        self.assertEqual(self.not_moved, ["duplicate with a decision", "duplicate", "in an open review with a decision",
                                          "in an open review", "in an open review, undecided", "record gone",
                                          "record never existed"])
        names = list(kinds)
        chosen = [(names[first], names[second]) for first in range(len(names)) for second in range(first + 1, len(names))]
        chosen += [tuple(names[index] for index in range(start, start + 5)) for start in range(len(names) - 4)]
        for group in chosen:
            self.same(f"{' + '.join(group)} archived together", {kinds[name] for name in group})
        self.same("a hundred earlier decisions archived together", set(self.decided[:100]))
        self.same("a hundred earlier decisions and one of each kind archived together",
                  set(self.decided[:100]) | set(kinds.values()))
        # More decisions written straight into the table after the first count: on a duplicate,
        # under review, and on ordinary records.
        decided(self.library, [(keys[211], "exclude"), (keys[222], "maybe"), (keys[240], "include"),
                               ("no-such-record", "exclude"), (keys[203], "include"), (keys[300], "exclude")])
        check("after six more decisions written straight into the table")
        sql(self.library, "UPDATE articles SET is_duplicate_of='other' WHERE zotero_key=?", [(keys[224],)])
        db_mod._PROGRESS.clear()
        check("counted again from scratch")

    def test_the_whole_library_is_counted_once_per_version(self):
        with switch_on():
            first = statements_of(lambda: db_mod.get_progress(self.library))
            self.assertEqual(count(first, WHOLE_LIBRARY), 1)        # the first read counts the whole library
            self.assertEqual(count(first, LINKING), 1)
            again = statements_of(lambda: db_mod.get_progress(self.library))
            self.assertFalse(count(again, WHOLE_LIBRARY) or count(again, LINKING), again)
            self.assertLessEqual(len(again), 8, again)
            db_mod.save_decision(self.library, self.keys[300], "include")
            after_save = statements_of(lambda: db_mod.get_progress(self.library))
            self.assertFalse(count(after_save, WHOLE_LIBRARY) or count(after_save, LINKING), after_save)
            self.assertLessEqual(len(after_save), len(again) + 3, after_save)
            sql(self.library, "UPDATE articles SET is_duplicate_of='other' WHERE zotero_key=?", [(self.keys[301],)])
            after_change = statements_of(lambda: db_mod.get_progress(self.library))
            self.assertEqual(count(after_change, WHOLE_LIBRARY), 1)
            review(self.library, "review-1", [self.keys[302]])
            after_review = statements_of(lambda: db_mod.get_progress(self.library))
            self.assertEqual(count(after_review, WHOLE_LIBRARY), 1)   # the review is part of the library's version
            sql(self.library, "UPDATE title_duplicate_reviews SET status='not_duplicate' WHERE review_id='review-1'")
            after_review_closed = statements_of(lambda: db_mod.get_progress(self.library))
            self.assertEqual(count(after_review_closed, WHOLE_LIBRARY), 1)
            with mock.patch.object(db_mod, "_recount_progress_on", wraps=db_mod._recount_progress_on) as recount:
                for _ in range(5):
                    db_mod.get_progress(self.library)
                self.assertEqual(recount.call_count, 0)
                sql(self.library, "UPDATE articles SET is_duplicate_of=NULL WHERE zotero_key=?", [(self.keys[301],)])
                db_mod.get_progress(self.library)
                self.assertEqual(recount.call_count, 1)

    def test_a_library_whose_catalogue_version_cannot_be_trusted_is_counted_the_old_way(self):
        self.same("as loaded")
        sql(self.library, "DROP TRIGGER workflow_catalog_update")
        with closing(db_mod._connect(self.library)) as conn:
            self.assertIsNone(db_mod._counted_on(conn, self.library))
        self.same("after a catalogue trigger was dropped")

        plain = self.folder / "plain.db"
        db_mod.init_db(plain)
        with closing(sqlite3.connect(plain)) as conn, conn:
            conn.execute("INSERT INTO articles(zotero_key,title,import_order) VALUES ('P1','t',1)")
        db_mod.save_decision(plain, "P1", "include")
        with closing(db_mod._connect(plain)) as conn:
            self.assertIsNone(db_mod._counted_on(conn, plain))
        with switch_on():
            self.assertEqual(db_mod.get_progress(plain), {"total": 1, "screened": 1, "remaining": 0,
                                                          "include": 1, "exclude": 0, "maybe": 0})

    def test_a_broken_article_table_is_reported_after_the_total_was_remembered(self):
        """记住的总数来自文献目录：目录被弄坏后，读进度照老办法一样报错，不拿记住的总数顶替。"""
        from coscreen import fulltext

        def reads():
            return (db_mod.get_progress(self.library),
                    review_corrections.get_progress_excluding(self.library, set(self.decided[:5])),
                    fulltext.get_stage2_progress(self.library))

        with switch_on():
            warm = reads()                                   # 三个读法各读一遍：总数已经记住
            sql(self.library, "ALTER TABLE articles RENAME TO articles_saved")
            sql(self.library, "CREATE TABLE articles(zotero_key TEXT)")
            try:
                for state in (switch_off(), switch_on()):
                    with state, self.assertRaises(sqlite3.OperationalError):
                        reads()
            finally:
                sql(self.library, "DROP TABLE articles")
                sql(self.library, "ALTER TABLE articles_saved RENAME TO articles")
            self.assertEqual(reads(), warm)                  # 表修好了：照常

    def test_a_catalogue_rebuilt_behind_the_product_is_counted_again(self):
        """文献表被人改名、另建一张列相同的空表：抬目录版本的触发器跟着改名的表走了，
        目录版本不会动，按版本记住的总数就对不上这样的目录。照老办法数。"""
        self.same("as loaded")
        with closing(sqlite3.connect(self.library)) as conn:
            definition = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='articles'").fetchone()[0]
        sql(self.library, "ALTER TABLE articles RENAME TO articles_saved")
        sql(self.library, definition)
        try:
            with closing(db_mod._connect(self.library)) as conn:
                self.assertIsNone(db_mod._catalogue_revision_on(conn))
                self.assertIsNone(db_mod._counted_on(conn, self.library))
            self.assertEqual(both_ways(self.library)[0]["total"], 0)
            sql(self.library, "INSERT INTO articles(zotero_key,title,import_order) VALUES ('X1','x',1)")
            self.same("after a record was added to the rebuilt table")
        finally:
            sql(self.library, "DROP TABLE articles")
            sql(self.library, "ALTER TABLE articles_saved RENAME TO articles")
        self.same("catalogue put back")

    def test_a_change_made_while_the_catalogue_triggers_were_missing_is_counted_once_they_are_back(self):
        """触发器被删掉的那段时间里文献被人直接加进去，之后触发器又装了回来：目录版本
        没有动，看不出目录变过；库的结构版本动了，照样重数。"""
        self.same("as loaded")
        with closing(sqlite3.connect(self.library)) as conn:
            triggers = [row[0] for row in conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name='articles'"
                " AND name LIKE 'workflow_catalog_%' ORDER BY name")]
        self.assertEqual(len(triggers), 3, triggers)
        for name in ("workflow_catalog_insert", "workflow_catalog_update", "workflow_catalog_delete"):
            sql(self.library, f"DROP TRIGGER {name}")
        sql(self.library, "INSERT INTO articles(zotero_key,title,import_order) VALUES ('X1','x',1)")
        try:
            for definition in triggers:
                sql(self.library, definition)
            with switch_on():
                self.assertEqual(db_mod.get_progress(self.library)["total"], 601)   # 看得到那条新文献
            self.same("triggers back after a change made while they were missing")
        finally:
            sql(self.library, "DELETE FROM articles WHERE zotero_key='X1'")
        self.same("record removed")

    def test_a_library_whose_catalogue_triggers_no_longer_bump_the_version_is_counted_the_old_way(self):
        """触发器名字还在、也还挂在文献表上，却不再抬目录版本（被换成了空触发器）：
        版本号看不出文献变没变，照老办法数。"""
        self.same("as loaded")
        original = catalogue_triggers(self.library)
        self.assertEqual(len(original), 3, original)
        silent = [f"CREATE TRIGGER {name} AFTER {event} ON articles BEGIN SELECT 1; END"
                  for name, event in zip(TRIGGER_NAMES, ("INSERT", "UPDATE", "DELETE"))]
        try:
            replace_catalogue_triggers(self.library, silent)
            with closing(db_mod._connect(self.library)) as conn:
                self.assertIsNone(db_mod._catalogue_revision_on(conn))
            sql(self.library, "INSERT INTO articles(zotero_key,title,import_order) VALUES ('X1','x',1)")
            with switch_on():
                self.assertEqual(db_mod.get_progress(self.library)["total"], 601)   # 看得到那条新文献
            self.same("after a record was added under triggers that no longer bump the version")
        finally:
            sql(self.library, "DELETE FROM articles WHERE zotero_key='X1'")
            replace_catalogue_triggers(self.library, original)
        self.same("triggers put back")

    def test_damage_in_a_later_page_of_the_catalogue_is_reported_once_the_remembered_total_has_expired(self):
        """只读一行看不出目录后面的页坏了。这样的目录，记住的总数还在时限内时照常给出
        （读一行的代价换来的边界）；过了时限就按老办法来：哪个读法报错、哪个照常，和
        开关关闭时一样，不一直拿记住的总数顶替。"""
        with switch_on():
            warm = progress_reads(self.library)                   # 三个读法各读一遍：总数已经记住
            self.assertEqual(warm[0]["total"], 600)
        damage_a_later_page(self.library)
        with switch_off():
            old = [outcome(read) for read in progress_readers(self.library)]   # 老办法
        self.assertTrue(str(old[0]).startswith("raises"), old[0])
        with switch_on(), mock.patch.object(db_mod, "_PROGRESS_REMEMBERED_FOR_SECONDS", 3600.0):
            self.assertEqual(progress_reads(self.library), warm)  # 还在时限内：照常给出
        with switch_on(), mock.patch.object(db_mod, "_PROGRESS_REMEMBERED_FOR_SECONDS", -1.0):
            self.assertEqual([outcome(read) for read in progress_readers(self.library)], old)

    def test_damage_on_the_page_of_the_first_record_is_reported_at_once(self):
        """坏在第一行所在的页上：读一行就读不了。记住的总数还在时限内，也不用它：哪个
        读法报错、哪个照常，和开关关闭时一样。"""
        with switch_on():
            progress_reads(self.library)                           # 总数已经记住
        damage_the_first_records_page(self.library)
        with switch_off():
            old = [outcome(read) for read in progress_readers(self.library)]
        self.assertTrue(str(old[0]).startswith("raises"), old[0])
        with switch_on(), mock.patch.object(db_mod, "_PROGRESS_REMEMBERED_FOR_SECONDS", 3600.0):
            self.assertEqual([outcome(read) for read in progress_readers(self.library)], old)

    def test_only_a_bounded_number_of_libraries_are_remembered(self):
        libraries = [library_with(self.folder, f"library{index}.db", count=20)[0] for index in range(4)]
        for library in libraries:
            db_mod.save_decision(library, "K0000", "include")
        db_mod._PROGRESS.clear()
        with switch_on(), mock.patch.object(db_mod, "_PROGRESS_LIMIT", 2), \
                mock.patch.object(db_mod, "_recount_progress_on", wraps=db_mod._recount_progress_on) as recount:
            self.assertEqual([db_mod.get_progress(library)["total"] for library in libraries], [20, 20, 20, 20])
            self.assertEqual(recount.call_count, 4)
            self.assertEqual(len(db_mod._PROGRESS), 2)
            # The two libraries remembered first are forgotten: counting them again gives the same answer.
            self.assertEqual(db_mod.get_progress(libraries[0])["screened"], 1)
            self.assertEqual(recount.call_count, 5)
            db_mod.get_progress(libraries[0])
            self.assertEqual(recount.call_count, 5)

    def test_with_the_switch_off_the_whole_library_is_counted_every_time(self):
        with switch_off():
            twice = statements_of(lambda: [db_mod.get_progress(self.library) for _ in range(2)])
            self.assertEqual(count(twice, WHOLE_LIBRARY), 2)
            self.assertEqual(count(twice, LINKING), 0)
            self.assertEqual(db_mod._PROGRESS, {})
            with mock.patch.object(db_mod, "_counted_on", wraps=db_mod._counted_on) as counted:
                db_mod.get_progress(self.library)
                review_corrections.get_progress_excluding(self.library, set(self.decided[:5]))
                self.assertEqual(counted.call_count, 0)

    def test_reading_progress_while_decisions_are_saved_never_gives_a_wrong_or_broken_answer(self):
        answers = []
        errors = []
        stop = threading.Event()

        def reader():
            try:
                while not stop.is_set():
                    answers.append(db_mod.get_progress(self.library))
            except Exception as error:          # noqa: BLE001 - any failure is what this test looks for
                errors.append(error)

        with switch_on():
            threads = [threading.Thread(target=reader) for _ in range(4)]
            for thread in threads:
                thread.start()
            try:
                for key in self.keys[200:260]:
                    db_mod.save_decision(self.library, key, "include")
                    db_mod.save_decision(self.library, self.keys[0], "exclude" if key[-1] in "02468" else "include")
            finally:
                stop.set()
                for thread in threads:
                    thread.join(timeout=30)
        self.assertEqual(errors, [])
        self.assertTrue(answers)
        # Saves only add decisions or change their value: the number of decided records never goes down.
        self.assertEqual(answers, sorted(answers, key=lambda answer: answer["screened"]))
        self.assertEqual(answers[0]["total"], 600)
        self.same("after the saves")


class ProgressRequestTests(unittest.TestCase):
    """真实请求：保存的回执和进度接口，开关打开与关闭时回答相同。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="rf_218_progress_api_")
        cls._root = Path(cls._tmp.name).resolve()

        def _cleanup_tmp_dir():
            gc.collect()
            db_mod._INITIALISED.clear()
            db_mod._PROGRESS.clear()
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
        patch = mock.patch.object(main_mod, "DATA_DIR", cls._root)
        patch.start()
        cls.addClassCleanup(patch.stop)
        rt_patch = mock.patch.object(app.state.review_workflow, "data_dir", cls._root)
        rt_patch.start()
        cls.addClassCleanup(rt_patch.stop)
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.addClassCleanup(cls.client.__exit__, None, None, None)
        user = auth_mod.create_user("progress-owner@example.test", PASSWORD)
        cls.headers = {"Authorization": "Bearer " + auth_mod.create_access_token(user["id"], user["username"])}
        cls.username = user["username"]
        cls.tasks = {}
        for name in ("on", "off", "warm"):
            resp = cls.client.post("/api/tasks", json={"name": f"progress {name}"}, headers=cls.headers)
            assert resp.status_code in (200, 201), resp.text
            task_id = resp.json()["task_id"]
            cls.tasks[name] = task_id
            library = _screener_db(_task_or_404(task_id), cls.username)
            store.migrate(library)
            with closing(db_mod._connect(library)) as conn, conn:
                for index in range(1, 61):
                    conn.execute("INSERT OR IGNORE INTO articles(zotero_key,title,import_order) VALUES (?,?,?)",
                                 (f"K{index}", f"Record {index}", index))
                conn.execute("UPDATE articles SET is_duplicate_of='K1' WHERE zotero_key='K60'")
            db_mod.init_db(library)

    def _save(self, task_id: str, key: str, decision: str):
        resp = self.client.post(f"/api/tasks/{task_id}/decisions", json={"zotero_key": key, "decision": decision},
                                headers=self.headers)
        self.assertEqual(resp.status_code, 200, resp.text)
        return resp.json()

    def _progress(self, task_id: str) -> dict:
        resp = self.client.get(f"/api/tasks/{task_id}/progress", headers=self.headers)
        self.assertEqual(resp.status_code, 200, resp.text)
        return resp.json()

    def _answers(self, task_id: str) -> list[str]:
        out = []
        for key, decision in (("K1", "include"), ("K2", "exclude"), ("K3", "include"), ("K1", "exclude")):
            out.append(json.dumps(self._save(task_id, key, decision), sort_keys=True, ensure_ascii=False))
            out.append(json.dumps(self._progress(task_id), sort_keys=True, ensure_ascii=False))
        out.append(json.dumps(self._save(task_id, "K4", "include"), sort_keys=True, ensure_ascii=False))
        out.append(json.dumps(self._progress(task_id), sort_keys=True, ensure_ascii=False))
        return [re.sub(r"T\d{2}:\d{2}:\d{2}", "T<TIME>", body).replace(task_id, "TASK") for body in out]

    def test_receipts_and_progress_do_not_depend_on_the_switch(self):
        off = self._answers(self.tasks["off"])
        on = self._answers(self.tasks["on"])
        self.assertEqual(on, off)
        self.assertEqual(len(on), 10)
        self.assertIn('"total": 59', on[-1])
        self.assertIn('"screened": 5', on[-1])       # four of this test and the receipt test's one

    def test_once_warm_a_request_no_longer_counts_the_whole_library(self):
        task_id = self.tasks["warm"]
        library = _screener_db(_task_or_404(task_id), self.username)
        # The first requests of a new task also bring its tables up to date, which changes the library's version.
        self._save(task_id, "K5", "include")
        self._progress(task_id)
        db_mod._PROGRESS.clear()
        with switch_on(), \
                mock.patch.object(db_mod, "_recount_progress_on", wraps=db_mod._recount_progress_on) as recount:
            self._progress(task_id)
            self.assertEqual(recount.call_count, 1)               # the first read counts the whole library
            self.assertIn(db_mod._library_key(library), db_mod._PROGRESS)
            # From now on the old count must not run: its two whole-library statements are made to fail.
            with mock.patch.object(db_mod, "_TOTAL_ON", "SELECT 1 FROM no_such_table_for_the_old_count"), \
                    mock.patch.object(db_mod, "_COUNTED_ON", "SELECT 1 FROM no_such_table_for_the_old_count"):
                self._save(task_id, "K6", "include")
                self._progress(task_id)
                self.assertEqual(recount.call_count, 1)               # later ones do not
                self._save(task_id, "K5", "exclude")
                self._progress(task_id)
                self.assertEqual(recount.call_count, 1)
                self.assertEqual(self._progress(task_id)["stage1"]["screened"], 2)

    def test_a_save_receipt_reads_the_archived_reports_once(self):
        # The receipt of a personal save used to read them twice in a row.
        for name in ("on", "off"):          # the same save on both tasks keeps them comparable below
            with mock.patch.object(main_mod, "_archived_report_keys_for_view",
                                   wraps=main_mod._archived_report_keys_for_view) as archived:
                self._save(self.tasks[name], "K7", "include")
            self.assertEqual(archived.call_count, 1)


if __name__ == "__main__":
    unittest.main()
