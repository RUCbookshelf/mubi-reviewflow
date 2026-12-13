"""压缩作业：已激活来源记录的两份副本，一块一块核对后清空，能中断、能重跑。

走真实库（真实的导入流水线、候选裁决、补空、改题录、撤销建一个任务，另备一批
只导入不激活的暂存记录），任务里既有已激活的记录、也有暂存的记录，还有五种
「现建出来和存着的不一样」的记录。压缩之后：

- 核对得上的记录两列是空串；暂存的照旧；文献行后来被改过的（对不上）原样
  留着并数出来；补过空的待审保留者只有工作副本核对得上——一列一列比、
  一列一列清，另一列不动；
- 用入口把每条记录的两份副本读回来，和压缩之前存的「标准答案」逐字段相同；
- 除了这两列，库里别的地方一个字节没变；
- 只跑第一块就停：只有第一块清空了；接着跑到底，和一口气跑完的库逐字段相同；
  压过的库上重跑：零改动；
- 一块里没料到的错：整块回滚、错误往上抛、前面提交的块还在；
- 文献行找不到、raw_json 读不出来、现建抛错：记进「建不出来」，各是哪种
  分得清，不中断作业；
- 磁盘剩余空间不够：开工不做、整理碎片跳过，结果里都写明，不报错；
- 整理碎片做完空闲页是 0。
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_source_record_copies import (  # noqa: E402
    NOT_REBUILDABLE, _article, _in_transaction, _no_title_groups, _parsed, _record_id,
    build_library, differences, parsed as parsed_columns, stored_columns)

from coscreen import review_imports as store  # noqa: E402
from coscreen import review_workflow as workflow  # noqa: E402
from coscreen.source_record_compaction import compact_source_records  # noqa: E402

#: 每块几条（开发时调小，好让一间小任务库也分成好几块）。
CHUNK = 7

#: 只导入、不激活的第四批：暂存记录的两列必须照旧留着。
STAGED_DIGEST = "digest-fourth"


def extra_staged_batch(db: Path) -> None:
    """再备一批只导入、不激活的记录（库里有几条暂存的）。"""
    fourth = _parsed("fourth.ris", STAGED_DIGEST, [_article(5000), _article(5001), _article(5002)])
    _in_transaction(db, lambda conn: store.prepare(
        conn, [fourth], batch_id="b4", history_id="h4", owner_id="owner-1", import_type="single",
        protected=False, title_groups=_no_title_groups, progress_callback=None))


def dump_all(db: Path) -> dict:
    """每张表的所有行：``{表名: [行元组, ...]}``（次序无关，行内字节原样）。"""
    with closing(workflow.connect(db, read_only=True)) as conn:
        tables = [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
            "ORDER BY name")]
        return {table: sorted((tuple(row) for row in conn.execute('SELECT * FROM "%s"' % table)),
                              key=repr) for table in tables}


def all_columns(db: Path) -> dict:
    """每条记录两列的原文：``{记录编号: {'article_json': 原文, 'original_json': 原文}}``。"""
    with closing(workflow.connect(db, read_only=True)) as conn:
        return stored_columns(conn)


def copy_columns(db: Path, record_id: str) -> tuple:
    """一条记录两列的原文（``article_json``, ``original_json``）。"""
    with closing(workflow.connect(db, read_only=True)) as conn:
        row = conn.execute("SELECT article_json, original_json FROM workflow_source_records "
                           "WHERE id=?", (record_id,)).fetchone()
    return (row[0], row[1])


def blank_both(db: Path) -> set:
    """两列都已是空串的记录编号（压缩以后的样子）。"""
    with closing(workflow.connect(db, read_only=True)) as conn:
        return {row[0] for row in conn.execute(
            "SELECT id FROM workflow_source_records WHERE state='active' "
            "AND article_json='' AND original_json=''")}


def ordered_active_ids(db: Path) -> list:
    """作业取数的次序：还有内容的已激活记录按编号排序。"""
    with closing(workflow.connect(db, read_only=True)) as conn:
        return [row[0] for row in conn.execute(
            "SELECT id FROM workflow_source_records WHERE state='active' "
            "AND (article_json<>'' OR original_json<>'') ORDER BY id")]


def assert_kept(test, path: Path, record_id: str) -> None:
    """这条记录两列和金样库里一个字节不差（原样留着）。"""
    test.assertEqual((test.stored[record_id]["article_json"], test.stored[record_id]["original_json"]),
                     copy_columns(path, record_id), record_id)


def assert_only_two_columns_changed(test, db: Path, before: dict, after: dict) -> None:
    """跑前跑后的全库对照：除了两列写成空串和格式标记，别的表、别的列一个字节没变。

    ``meta`` 表的 ``source_record_min_reader`` 行是压缩真清了列之后按规矩写的
    格式标记（只升不降）：比较时把这一行两边都拿掉——标记被降级、被删掉、
    或者 ``meta`` 里冒出别的行，这里照样红。
    """
    test.assertEqual(sorted(before), sorted(after), "tables differ")
    for table in before:
        if table == "workflow_source_records":
            continue
        expect_before, expect_after = before[table], after[table]
        if table == "meta":
            expect_before = [row for row in expect_before
                             if row[0] != "source_record_min_reader"]
            expect_after = [row for row in expect_after
                            if row[0] != "source_record_min_reader"]
        test.assertEqual(expect_before, expect_after, table)
    with closing(workflow.connect(db, read_only=True)) as conn:
        names = [row[1] for row in conn.execute("PRAGMA table_info(workflow_source_records)")]
    working, original = names.index("article_json"), names.index("original_json")
    old_rows = {row[0]: row for row in before["workflow_source_records"]}
    new_rows = {row[0]: row for row in after["workflow_source_records"]}
    test.assertEqual(sorted(old_rows), sorted(new_rows))
    for rid, old_row in old_rows.items():
        for index, (old_value, new_value) in enumerate(zip(old_row, new_rows[rid])):
            if index in (working, original):
                test.assertTrue(new_value in (old_value, ""), (rid, names[index]))
            else:
                test.assertEqual(old_value, new_value, (rid, names[index]))


class SourceRecordCompaction(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.golden = Path(cls._tmp.name) / "task.db"
        cls.roles = build_library(cls.golden, fillers=8)
        extra_staged_batch(cls.golden)
        with closing(workflow.connect(cls.golden, read_only=True)) as conn:
            cls.stored = stored_columns(conn)
            cls.parsed = parsed_columns(cls.stored)
            cls.active_ids = [row[0] for row in conn.execute(
                "SELECT id FROM workflow_source_records WHERE state='active' ORDER BY id")]
        cls.staged_ids = sorted(set(cls.stored) - set(cls.active_ids))
        cls.keepers = {cls.roles[role] for role in NOT_REBUILDABLE}

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def writable(self) -> Path:
        """金样库的一份可写副本（每个测试各用各的）。"""
        path = Path(self._tmp.name) / ("copy-%s.db" % self.id().rsplit(".", 1)[-1])
        shutil.copyfile(self.golden, path)
        self.addCleanup(path.unlink, True)
        return path

    def role(self, name: str) -> str:
        return self.roles[name]

    def read_back_entry(self, path: Path) -> None:
        """用入口把每条记录的两份副本读回来，和压缩前的标准答案逐字段相同。"""
        with closing(workflow.connect(path, read_only=True)) as conn:
            self.assertEqual([], differences(store.record_copies(conn), self.stored))

    def test_one_pass_clears_verified_copies_and_keeps_the_rest(self):
        path = self.writable()
        before = dump_all(path)
        result = compact_source_records(path, chunk_size=CHUNK)
        active = len(self.active_ids)
        # 结果的数：看了多少条、分了几块、各清空多少、对不上多少、整理了碎片、用了多久。
        # 补过空的待审保留者工作副本核对得上：工作副本比「五条保留的」多清一条。
        self.assertTrue(result["done"], result)
        self.assertIsNone(result["reason"])
        self.assertEqual(active, result["records_examined"])
        self.assertEqual(0, result["already_cleared"])
        self.assertEqual(-(-active // CHUNK), result["chunks"], result)
        self.assertFalse(result["stopped_early"])
        self.assertEqual(active - len(self.keepers) + 1, result["cleared_article_json"])
        self.assertEqual(active - len(self.keepers), result["cleared_original_json"])
        self.assertEqual(len(self.keepers), result["mismatched"])
        self.assertEqual(sorted(self.keepers), sorted(result["mismatched_ids"]))
        self.assertEqual(0, result["unbuildable"])
        self.assertEqual({}, result["unbuildable_by_reason"])
        self.assertTrue(result["vacuum"]["done"], result)
        self.assertGreaterEqual(result["elapsed_seconds"], 0.0)
        with closing(workflow.connect(path, read_only=True)) as conn:
            columns = stored_columns(conn)
            self.assertEqual(0, conn.execute("PRAGMA freelist_count").fetchone()[0])
        # 核对得上的已激活记录：两列都是空串。
        cleared = {rid for rid in self.active_ids if rid not in self.keepers}
        self.assertEqual(active - len(self.keepers), len(cleared))
        for rid in cleared:
            self.assertEqual(("", ""), copy_columns(path, rid), rid)
        # 一列一样、另一列不一样：只清一样的那一列（补过空的待审保留者）。
        keeper = self.role("filled_staged_keeper")
        self.assertEqual(("", self.stored[keeper]["original_json"]), copy_columns(path, keeper))
        # 对不上的（文献行后来被改过的）：两列都一个字节没动。
        for rid in self.keepers - {keeper}:
            assert_kept(self, path, rid)
        # 暂存的记录（包括只导入不激活的第四批）：两列照旧。
        for rid in self.staged_ids:
            assert_kept(self, path, rid)
        self.read_back_entry(path)
        # 除了这两列，库里别的地方没变。
        assert_only_two_columns_changed(self, path, before, dump_all(path))

    def test_a_record_whose_article_row_changed_is_kept_and_counted(self):
        path = self.writable()
        # 挑一条文献行只归自己用的补数记录（没有别的记录链到它）。
        with closing(workflow.connect(self.golden, read_only=True)) as conn:
            filler = _record_id(conn, "digest-first", 7)
        with closing(workflow.connect(path)) as conn, conn:
            # 模拟「有人先改了文献行」：激活之后直接改它的文献行题名。
            conn.execute("UPDATE articles SET title='Retitled by someone else' WHERE zotero_key="
                         "(SELECT staged_key FROM workflow_source_records WHERE id=?)", (filler,))
        result = compact_source_records(path, chunk_size=CHUNK)
        self.assertEqual(len(self.keepers) + 1, result["mismatched"], result)
        self.assertIn(filler, result["mismatched_ids"])
        self.assertEqual(len(self.active_ids) - len(self.keepers), result["cleared_article_json"])
        assert_kept(self, path, filler)
        self.read_back_entry(path)

    def test_stop_after_one_chunk_then_finish_matches_a_single_pass(self):
        one_pass = self.writable()
        compact_source_records(one_pass, chunk_size=CHUNK)
        resumed = self.writable()
        order = ordered_active_ids(resumed)     # 跑之前先记下取数次序
        stopped = compact_source_records(resumed, chunk_size=CHUNK, max_chunks=1)
        # 只跑第一块：一块提交了，其余的没动。
        self.assertEqual(1, stopped["chunks"])
        self.assertTrue(stopped["stopped_early"])
        self.assertEqual(CHUNK, stopped["records_examined"])
        first_chunk = set(order[:CHUNK])
        cleared = blank_both(resumed)
        self.assertEqual(first_chunk - self.keepers, cleared)
        self.assertLess(len(cleared), len(self.active_ids))
        finished = compact_source_records(resumed, chunk_size=CHUNK)
        # 接着跑到底：和一口气跑完的库逐字段相同，清空的数也一样。
        self.assertEqual(dump_all(one_pass), dump_all(resumed))
        self.assertEqual(len(self.active_ids) - len(self.keepers) + 1,
                         stopped["cleared_article_json"] + finished["cleared_article_json"])

    def test_rerunning_a_compacted_library_changes_nothing(self):
        path = self.writable()
        compact_source_records(path, chunk_size=CHUNK)
        after_first = all_columns(path)
        result = compact_source_records(path, chunk_size=CHUNK)
        # 已经清空的认得出来、直接跳过（不看大文本）：重跑只看对不上留下的那几条。
        self.assertEqual(len(self.keepers), result["records_examined"])
        self.assertEqual(len(self.active_ids) - len(self.keepers), result["already_cleared"])
        self.assertEqual((0, 0), (result["cleared_article_json"], result["cleared_original_json"]))
        self.assertEqual(len(self.keepers), result["mismatched"])
        self.assertEqual(after_first, all_columns(path))

    def test_unexpected_error_rolls_back_the_whole_chunk(self):
        one_pass = self.writable()
        compact_source_records(one_pass, chunk_size=CHUNK)
        rolled_back = self.writable()
        order = ordered_active_ids(rolled_back)
        # 钩子在同一块里几条已经清空之后才炸（前面两条都核对得上）：整块必须一条不留。
        gate_at = next(index for index in range(CHUNK + 1, len(order))
                       if order[index - 1] not in self.keepers
                       and order[index - 2] not in self.keepers and order[index] not in self.keepers)
        gated = order[gate_at]
        # 出错那条所在的块之前（不含）的块已经提交；块的边界按取数次序算，
        # 不假设出错落在第几块（记录编号每次运行都不同）。
        committed = set(order[:gate_at // CHUNK * CHUNK])

        def explode(record_id):
            if record_id == gated:
                raise RuntimeError("unexpected failure in the middle of a chunk")

        with self.assertRaises(RuntimeError):
            compact_source_records(rolled_back, chunk_size=CHUNK, record_gate=explode)
        # 出错那一块之前的块已经提交：核对得上的清空了；出错的那一块一条都不改，
        # 后面的也原样。
        self.assertEqual(committed - self.keepers, blank_both(rolled_back))
        assert_kept(self, rolled_back, gated)
        for rid in order[gate_at // CHUNK * CHUNK:]:
            assert_kept(self, rolled_back, rid)
        # 错误往上抛之后重跑：照样跑到和一口气做完的库逐字段相同。
        compact_source_records(rolled_back, chunk_size=CHUNK)
        self.assertEqual(dump_all(one_pass), dump_all(rolled_back))

    def test_unreadable_raw_json_is_recorded_as_unbuildable(self):
        path = self.writable()
        # 挑一条文献行只归自己用的补数记录，把它的 raw_json 改坏。
        with closing(workflow.connect(self.golden, read_only=True)) as conn:
            filler = _record_id(conn, "digest-first", 7)
        with closing(workflow.connect(path)) as conn, conn:
            conn.execute("UPDATE articles SET raw_json='{' WHERE zotero_key="
                         "(SELECT staged_key FROM workflow_source_records WHERE id=?)", (filler,))
        result = compact_source_records(path, chunk_size=CHUNK)
        # 这一条没清、也没让作业中断：原因单独记成「raw_json 读不出来」。
        self.assertTrue(result["done"])
        self.assertEqual({"unreadable_raw_json": 1}, result["unbuildable_by_reason"], result)
        self.assertEqual(1, result["unbuildable"])
        self.assertEqual([filler], result["unbuildable_ids"]["unreadable_raw_json"])
        self.assertEqual(len(self.keepers), result["mismatched"])
        self.assertEqual(len(self.active_ids) - len(self.keepers), result["cleared_article_json"])
        assert_kept(self, path, filler)
        self.read_back_entry(path)

    def test_a_missing_article_row_is_recorded_as_unbuildable(self):
        path = self.writable()
        with closing(workflow.connect(self.golden, read_only=True)) as conn:
            filler = _record_id(conn, "digest-first", 7)
        with closing(sqlite3.connect(path)) as conn, conn:
            # 模拟「文献行找不到」：把这条记录自己的文献行删掉（别人没链到它）。
            conn.execute("DELETE FROM workflow_article_sources WHERE zotero_key="
                         "(SELECT staged_key FROM workflow_source_records WHERE id=?)", (filler,))
            conn.execute("DELETE FROM articles WHERE zotero_key="
                         "(SELECT staged_key FROM workflow_source_records WHERE id=?)", (filler,))
        before = dump_all(path)
        result = compact_source_records(path, chunk_size=CHUNK)
        self.assertTrue(result["done"])
        self.assertEqual({"no_article_row": 1}, result["unbuildable_by_reason"], result)
        self.assertEqual([filler], result["unbuildable_ids"]["no_article_row"])
        self.assertEqual(len(self.keepers), result["mismatched"])
        assert_kept(self, path, filler)
        self.read_back_entry(path)
        # 作业本身仍然只动两列：文献行是测试自己删的，不算在作业头上。
        assert_only_two_columns_changed(self, path, before, dump_all(path))

    def test_a_failing_rebuild_is_its_own_reason(self):
        path = self.writable()
        plain = self.role("plain")
        real_rebuilt = store.rebuilt_copies

        def failing_rebuilt(record, article):
            if record["id"] == plain:
                raise RuntimeError("rebuild exploded")
            return real_rebuilt(record, article)

        with mock.patch.object(store, "rebuilt_copies", failing_rebuilt):
            result = compact_source_records(path, chunk_size=CHUNK)
        self.assertEqual({"rebuild_error": 1}, result["unbuildable_by_reason"], result)
        self.assertEqual([plain], result["unbuildable_ids"]["rebuild_error"])
        assert_kept(self, path, plain)
        self.assertEqual(len(self.active_ids) - len(self.keepers), result["cleared_article_json"])

    def test_json_in_other_bytes_is_a_mismatch_and_stays(self):
        path = self.writable()
        plain = self.role("plain")
        with closing(workflow.connect(path)) as conn, conn:
            row = conn.execute("SELECT article_json, original_json FROM "
                               "workflow_source_records WHERE id=?", (plain,)).fetchone()
            # 同一个对象、不是入口写法的字节：缩进重写、ensure_ascii 重写（这条
            # 合成内容全是 ASCII，ensure_ascii 单独用不改变字节，所以两样一起给）
            rewritten_article = json.dumps(json.loads(row[0]), indent=2, ensure_ascii=False)
            rewritten_original = json.dumps(json.loads(row[1]), indent=2, ensure_ascii=True)
            self.assertNotEqual(rewritten_article, row[0], "夹具前提：字节真的变了")
            self.assertNotEqual(rewritten_original, row[1], "夹具前提：字节真的变了")
            conn.execute("UPDATE workflow_source_records SET article_json=? WHERE id=?",
                         (rewritten_article, plain))
            conn.execute("UPDATE workflow_source_records SET original_json=? WHERE id=?",
                         (rewritten_original, plain))
        result = compact_source_records(path, chunk_size=CHUNK)
        # 两列原样留着（字节原封不动）、数进「对不上」；别的记录照常清。
        self.assertIn(plain, result["mismatched_ids"], result)
        self.assertEqual(len(self.keepers) + 1, result["mismatched"], result)
        self.assertEqual((rewritten_article, rewritten_original), copy_columns(path, plain))
        self.assertEqual(len(self.active_ids) - len(self.keepers),
                         result["cleared_article_json"], result)
        self.assertEqual(len(self.active_ids) - len(self.keepers) - 1,
                         result["cleared_original_json"], result)
        # 语义没丢：入口读回和压缩前逐字段相同。
        self.read_back_entry(path)

    def test_not_enough_disk_space_skips_the_job(self):
        path = self.writable()
        before = dump_all(path)
        result = compact_source_records(path, chunk_size=CHUNK, disk_free=lambda: 1)
        # 空间不够（至少要旧库那么大）：不做、不报错，结果里一眼看得出来。
        self.assertFalse(result["done"])
        self.assertEqual("insufficient_disk_space", result["reason"])
        self.assertEqual(path.stat().st_size, result["required_bytes"])
        self.assertEqual(1, result["free_bytes"])
        self.assertEqual(0, result["chunks"])
        self.assertIsNone(result["vacuum"])
        self.assertEqual(before, dump_all(path))

    def test_vacuum_is_skipped_when_space_runs_out_before_it(self):
        path = self.writable()
        sizes = iter([path.stat().st_size * 2, 1])
        result = compact_source_records(path, chunk_size=CHUNK, disk_free=lambda: next(sizes))
        # 块都做完、成果都在；整理碎片之前空间不够：跳过整理，结果里写明。
        self.assertTrue(result["done"])
        self.assertFalse(result["vacuum"]["done"])
        self.assertEqual("insufficient_disk_space", result["vacuum"]["note"])
        self.assertEqual(len(self.active_ids) - len(self.keepers) + 1, result["cleared_article_json"])
        self.assertEqual(len(self.active_ids) - len(self.keepers), len(blank_both(path)))
        self.assertEqual("", copy_columns(path, self.role("plain"))[0])


if __name__ == "__main__":
    unittest.main()
