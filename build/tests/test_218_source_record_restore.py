"""退回压缩之前的两条维护路：把清空的副本填回去，和拿原件整份替换回去。

走真实库（``test_source_record_copies.build_library`` 的真实导入流水线建一间任务，另备
一批只导入不激活的暂存记录），先真跑一遍压缩作业把已激活记录的两列清空，然后：

- 填回：每一列的文本和压缩前**逐字节**相同（含压缩时没清的、暂存的）；全库逐表逐行
  回到压缩前；入口读回和压缩前逐字段相同；两列各填回多少和压缩时各清空多少对得上；
- 幂等：再跑一次一条不填、库里没有任何变化；
- 中断：只填第一块就停，其余还空着；接着跑到底，和一口气填完的全库相同；
- 填不回去的三种原因各一条（压缩之后删文献行 / 改坏 raw_json / 让现建抛错）：归进
  对应的原因、这条两列原样不动、别的照常填回；
- 暂存的记录就算两列空着也不填（工具只管已激活的）；
- 原件替换：正常替换 → 原库位置上是原件的内容、留底在且是替换前那份、原件一个字节
  没动；库被占着（另一连接拿着写锁）→ 不动、原因写明；旁边残留 ``-wal`` → 不动；
  原件验不过（不是库文件的文件）→ 不动；已有留底 → 不动、原因写明；拷完验不过 →
  留底挪回来、库里还是替换前那份。
"""

from __future__ import annotations

import hashlib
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
    build_library, differences, stored_columns)

from coscreen import review_imports as store  # noqa: E402
from coscreen import review_workflow as workflow  # noqa: E402
from coscreen import runtime_switches  # noqa: E402
from coscreen import source_record_restore as restore_module  # noqa: E402
from coscreen.source_record_compaction import compact_source_records  # noqa: E402
from coscreen.source_record_restore import fill_back_copies, put_back_original  # noqa: E402

#: 每块几条（开发时调小，好让一间小任务库也分成好几块）。
CHUNK = 7

#: 只导入、不激活的一批：暂存记录的两列必须照旧留着。
STAGED_DIGEST = "digest-staged"

#: 替换时当前库留底的位置（固定后缀，和模块里同一个约定）。
KEPT_SUFFIX = ".before-put-back"


def extra_staged_batch(db: Path) -> None:
    """再备一批只导入、不激活的记录（库里有几条暂存的）。"""
    staged = _parsed("staged.ris", STAGED_DIGEST,
                     [_article(6000), _article(6001), _article(6002)])
    _in_transaction(db, lambda conn: store.prepare(
        conn, [staged], batch_id="staged", history_id="h-staged", owner_id="owner-1",
        import_type="single", protected=False, title_groups=_no_title_groups,
        progress_callback=None))


def dump_all(db: Path) -> dict:
    """每张表的所有行：``{表名: [行元组, ...]}``（次序无关，行内字节原样）。"""
    with closing(workflow.connect(db, read_only=True)) as conn:
        tables = [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
            "ORDER BY name")]
        return {table: sorted((tuple(row) for row in conn.execute('SELECT * FROM "%s"' % table)),
                              key=repr) for table in tables}


def plain_dump(db: Path) -> dict:
    """每张表的所有行（裸连接读：不经连接池，读完连接就真的关掉）。

    替换工具对旁边残留的 ``-wal``、``-shm`` 很敏感（连接池留下的连接会让它们
    一直在），替换之前的全库对照用这个。
    """
    with closing(sqlite3.connect(str(db))) as conn:
        tables = [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
            "ORDER BY name")]
        return {table: sorted((tuple(row) for row in conn.execute('SELECT * FROM "%s"' % table)),
                              key=repr) for table in tables}


def record_columns(db: Path, record_id: str) -> tuple:
    """一条记录两列的原文（``article_json``, ``original_json``）。"""
    with closing(workflow.connect(db, read_only=True)) as conn:
        row = conn.execute("SELECT article_json, original_json FROM workflow_source_records "
                           "WHERE id=?", (record_id,)).fetchone()
    return (row[0], row[1])


def blank_columns(db: Path, record_id: str) -> None:
    """把一条记录的两列改成空串（造「至少一列空着」的场景用）。"""
    with closing(workflow.connect(db)) as conn, conn:
        conn.execute("UPDATE workflow_source_records SET article_json='', original_json='' "
                     "WHERE id=?", (record_id,))


def pending_ids(db: Path) -> list:
    """还有空列的已激活记录按编号排序（填回取数的次序）。"""
    with closing(workflow.connect(db, read_only=True)) as conn:
        return [row[0] for row in conn.execute(
            "SELECT id FROM workflow_source_records WHERE state='active' "
            "AND (article_json='' OR original_json='') ORDER BY id")]


def file_hash(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def assert_json(test: unittest.TestCase, payload) -> None:
    """结果能直接存成 JSON（存回去再读出来，一字不差）。"""
    test.assertEqual(json.loads(json.dumps(payload)), payload)


class SourceRecordRestore(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.golden = Path(cls._tmp.name) / "task.db"
        # 老格式的库（升级前导入、还没压缩过）：搭数据这一步开关关着，两列副本留着内容。
        with mock.patch.object(runtime_switches, "ACTIVATED_COPIES_NOT_STORED", False):
            cls.roles = build_library(cls.golden, fillers=8)
            extra_staged_batch(cls.golden)
        with closing(workflow.connect(cls.golden, read_only=True)) as conn:
            cls.stored = stored_columns(conn)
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

    def original_of(self, path: Path) -> Path:
        """这间库的一份「原件」（压缩之前的样子；位置约定只是调用方的事）。"""
        original = path.with_name(path.name + ".pre-compaction")
        shutil.copyfile(self.golden, original)
        self.addCleanup(original.unlink, True)
        return original

    def kept_of(self, path: Path) -> Path:
        return path.with_name(path.name + KEPT_SUFFIX)

    def expected_examined(self) -> int:
        """压缩之后还有空列的已激活记录条数（填回要看多少条）。"""
        return len(self.active_ids) - len(self.keepers) + 1

    def compact(self, path: Path) -> None:
        """真跑一遍压缩作业：核对得上的两列清空，对不上的原样留着。"""
        compact_source_records(path, chunk_size=CHUNK)

    def test_filling_back_reproduces_every_column_byte_for_byte(self):
        path = self.writable()
        self.compact(path)
        result = fill_back_copies(path, chunk_size=CHUNK)
        # 结果的数：看了多少条、两列各填回多少（和压缩时各清空的对得上）、填不回去 0。
        self.assertEqual(self.expected_examined(), result["records_examined"], result)
        self.assertEqual(self.expected_examined(), result["filled_article_json"], result)
        self.assertEqual(self.expected_examined() - 1, result["filled_original_json"], result)
        self.assertEqual(0, result["unbuildable"], result)
        self.assertEqual({}, result["unbuildable_by_reason"])
        self.assertFalse(result["stopped_early"])
        self.assertGreaterEqual(result["elapsed_seconds"], 0.0)
        assert_json(self, result)
        # 每一列的文本和压缩前逐字节相同（含压缩时没清的记录、暂存的记录）。
        for rid, texts in self.stored.items():
            self.assertEqual((texts["article_json"], texts["original_json"]),
                             record_columns(path, rid), rid)
        # 全库逐表逐行回到压缩前（meta 的来源记录格式标记除外：压缩真清了列
        # 就会按规矩写下标记、只升不降，填回两列不擦它；标记被降级/删除、
        # 或者 meta 冒出别的行，这里照样红）。
        golden_dump, path_dump = dump_all(self.golden), dump_all(path)
        self.assertEqual(sorted(golden_dump), sorted(path_dump), "tables differ")
        for table in golden_dump:
            golden_rows, path_rows = golden_dump[table], path_dump[table]
            if table == "meta":
                golden_rows = [row for row in golden_rows
                               if row[0] != "source_record_min_reader"]
                path_rows = [row for row in path_rows
                             if row[0] != "source_record_min_reader"]
            self.assertEqual(golden_rows, path_rows, table)
        # 入口读回和压缩前逐字段相同。
        with closing(workflow.connect(path, read_only=True)) as conn:
            self.assertEqual([], differences(store.record_copies(conn), self.stored))

    def test_filling_back_again_changes_nothing(self):
        path = self.writable()
        self.compact(path)
        fill_back_copies(path, chunk_size=CHUNK)
        after = dump_all(path)
        result = fill_back_copies(path, chunk_size=CHUNK)
        # 已经填好的两列都有内容，不在取数范围里：重跑一条不填、库里没有任何变化。
        self.assertEqual(0, result["records_examined"], result)
        self.assertEqual((0, 0), (result["filled_article_json"], result["filled_original_json"]))
        self.assertEqual(0, result["chunks"])
        self.assertFalse(result["stopped_early"])
        self.assertEqual(after, dump_all(path))

    def test_stop_after_one_chunk_then_finish_matches_a_single_pass(self):
        one_pass = self.writable()
        self.compact(one_pass)
        fill_back_copies(one_pass, chunk_size=CHUNK)
        resumed = self.writable()
        self.compact(resumed)
        order = pending_ids(resumed)        # 跑之前先记下取数次序
        stopped = fill_back_copies(resumed, chunk_size=CHUNK, max_chunks=1)
        # 只填第一块就停：第一块的两列都回来了，其余的还空着。
        self.assertEqual(1, stopped["chunks"])
        self.assertTrue(stopped["stopped_early"])
        self.assertEqual(CHUNK, stopped["records_examined"])
        self.assertEqual(len(order) - CHUNK, len(pending_ids(resumed)))
        for rid in order[:CHUNK]:
            self.assertEqual((self.stored[rid]["article_json"], self.stored[rid]["original_json"]),
                             record_columns(resumed, rid), rid)
        for rid in order[CHUNK:]:
            self.assertNotEqual((self.stored[rid]["article_json"], self.stored[rid]["original_json"]),
                                record_columns(resumed, rid), rid)
        finished = fill_back_copies(resumed, chunk_size=CHUNK)
        # 接着跑到底：和一口气填完的全库相同，剩下的条数也对得上。
        self.assertEqual(len(order) - CHUNK, finished["records_examined"], finished)
        self.assertFalse(finished["stopped_early"])
        self.assertEqual(dump_all(one_pass), dump_all(resumed))

    def test_a_missing_article_row_is_recorded_as_unbuildable(self):
        path = self.writable()
        self.compact(path)
        with closing(workflow.connect(self.golden, read_only=True)) as conn:
            filler = _record_id(conn, "digest-first", 7)
        # 压缩之后文献行没了（别人删的）：填回时这条建不出来。
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("DELETE FROM workflow_article_sources WHERE zotero_key="
                         "(SELECT staged_key FROM workflow_source_records WHERE id=?)", (filler,))
            conn.execute("DELETE FROM articles WHERE zotero_key="
                         "(SELECT staged_key FROM workflow_source_records WHERE id=?)", (filler,))
        result = fill_back_copies(path, chunk_size=CHUNK)
        self.assertEqual({"no_article_row": 1}, result["unbuildable_by_reason"], result)
        self.assertEqual(1, result["unbuildable"])
        self.assertEqual([filler], result["unbuildable_ids"]["no_article_row"])
        # 这条两列原样空着，别的照常填回，看的条数含这条。
        self.assertEqual(("", ""), record_columns(path, filler))
        self.assertEqual(self.expected_examined(), result["records_examined"], result)
        self.assertEqual(self.expected_examined() - 1, result["filled_article_json"], result)
        self.assertEqual(self.expected_examined() - 2, result["filled_original_json"], result)

    def test_unreadable_raw_json_is_recorded_as_unbuildable(self):
        path = self.writable()
        self.compact(path)
        with closing(workflow.connect(self.golden, read_only=True)) as conn:
            filler = _record_id(conn, "digest-first", 7)
        with closing(workflow.connect(path)) as conn, conn:
            conn.execute("UPDATE articles SET raw_json='{' WHERE zotero_key="
                         "(SELECT staged_key FROM workflow_source_records WHERE id=?)", (filler,))
        result = fill_back_copies(path, chunk_size=CHUNK)
        self.assertEqual({"unreadable_raw_json": 1}, result["unbuildable_by_reason"], result)
        self.assertEqual([filler], result["unbuildable_ids"]["unreadable_raw_json"])
        self.assertEqual(("", ""), record_columns(path, filler))
        self.assertEqual(self.expected_examined() - 1, result["filled_article_json"], result)

    def test_a_failing_rebuild_is_its_own_reason(self):
        path = self.writable()
        self.compact(path)
        target = sorted(set(self.active_ids) - self.keepers)[0]
        real_rebuilt = store.rebuilt_copies

        def failing_rebuilt(record, article):
            if record["id"] == target:
                raise RuntimeError("rebuild exploded")
            return real_rebuilt(record, article)

        with mock.patch.object(store, "rebuilt_copies", failing_rebuilt):
            result = fill_back_copies(path, chunk_size=CHUNK)
        self.assertEqual({"rebuild_error": 1}, result["unbuildable_by_reason"], result)
        self.assertEqual([target], result["unbuildable_ids"]["rebuild_error"])
        self.assertEqual(("", ""), record_columns(path, target))
        self.assertEqual(self.expected_examined() - 1, result["filled_article_json"], result)

    def test_a_staged_record_is_never_filled_even_with_blank_columns(self):
        path = self.writable()
        self.compact(path)
        staged = self.staged_ids[0]
        # 合成的守卫场景：暂存记录的两列就算空着，也不归这个工具填（只管已激活的）。
        blank_columns(path, staged)
        result = fill_back_copies(path, chunk_size=CHUNK)
        # 没填它、没把它数进任何一栏（看的条数只含已激活的那些）。
        self.assertEqual(("", ""), record_columns(path, staged), staged)
        self.assertEqual(self.expected_examined(), result["records_examined"], result)
        self.assertNotIn(staged,
                         [rid for ids in result["unbuildable_ids"].values() for rid in ids])

    def test_put_back_original_replaces_the_library_and_keeps_a_copy(self):
        path = self.writable()
        original = self.original_of(path)
        # 原件留好之后，当前库又往前走了（用裸连接写：写完连接关掉，-wal、-shm
        # 一起收走，替换工具看到的才是一间「退干净」的库）。
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("UPDATE articles SET title='Changed after the original was kept' "
                         "WHERE rowid=(SELECT MIN(rowid) FROM articles)")
        current = plain_dump(path)
        original_hash = file_hash(original)
        result = put_back_original(path, original)
        self.assertTrue(result["done"], result)
        assert_json(self, result)
        # 留底在，是替换前那份；原库位置上是原件的内容；原件自己一个字节没动。
        kept = self.kept_of(path)
        self.assertTrue(kept.is_file())
        self.assertEqual(str(kept), result["kept_copy"])
        self.assertEqual(current, plain_dump(kept))
        self.assertEqual(dump_all(original), dump_all(path))
        self.assertEqual(original.stat().st_size, result["bytes"])
        self.assertEqual(original_hash, file_hash(original))
        self.addCleanup(kept.unlink, True)

    def test_a_library_in_use_is_left_alone(self):
        path = self.writable()
        original = self.original_of(path)
        with closing(workflow.connect(path)) as conn, conn:
            conn.execute("UPDATE articles SET title='Changed after the original was kept' "
                         "WHERE rowid=(SELECT MIN(rowid) FROM articles)")
        before_hash = file_hash(path)
        original_hash = file_hash(original)
        writer = sqlite3.connect(path, timeout=15)
        try:
            writer.execute("BEGIN IMMEDIATE")   # 另一个连接拿着写锁不放
            result = put_back_original(path, original)
        finally:
            writer.rollback()
            writer.close()
        # 不动：原因写明，库里、原件、留底位置都还是原样。
        self.assertFalse(result["done"], result)
        self.assertEqual("library_in_use", result["reason"])
        self.assertIsNone(result["kept_copy"])
        self.assertFalse(self.kept_of(path).exists())
        self.assertEqual(before_hash, file_hash(path))
        self.assertEqual(original_hash, file_hash(original))

    def test_a_leftover_wal_blocks_the_replacement(self):
        path = self.writable()
        original = self.original_of(path)
        before_hash = file_hash(path)
        wal = Path(str(path) + "-wal")
        wal.write_bytes(b"")
        result = put_back_original(path, original)
        # 挪走原库之前先确认 -wal、-shm 不存在：存在就不做（原因同 library_in_use）。
        self.assertFalse(result["done"], result)
        self.assertEqual("library_in_use", result["reason"])
        self.assertIn("wal", result["detail"])
        self.assertTrue(wal.is_file())
        self.assertFalse(self.kept_of(path).exists())
        self.assertEqual(before_hash, file_hash(path))

    def test_an_unverifiable_original_is_refused(self):
        path = self.writable()
        before_hash = file_hash(path)
        garbage = path.with_name("not-a-library.db")
        garbage.write_bytes(b"this is not a database file")
        self.addCleanup(garbage.unlink, True)
        result = put_back_original(path, garbage)
        # 验不过：什么都不动。
        self.assertFalse(result["done"], result)
        self.assertEqual("original_unverified", result["reason"])
        self.assertFalse(self.kept_of(path).exists())
        self.assertEqual(before_hash, file_hash(path))

    def test_an_empty_or_unrelated_original_is_refused(self):
        path = self.writable()
        before_hash = file_hash(path)
        original = self.original_of(path)
        # 0 字节的文件冒充原件：quick_check 对空文件也回 ok（0 页乘页大小也是 0），
        # 但它不是这间任务库：拒绝放回、说清楚原因，库里一个字节不动。
        original.write_bytes(b"")
        result = put_back_original(path, original)
        self.assertFalse(result["done"], result)
        self.assertEqual("original_unverified", result["reason"])
        self.assertFalse(self.kept_of(path).exists())
        self.assertEqual(before_hash, file_hash(path))
        # 结构完整、只有一张无关表的小库同样冒充不了：也拒绝。
        with closing(sqlite3.connect(original)) as conn, conn:
            conn.execute("CREATE TABLE junk (x)")
        result = put_back_original(path, original)
        self.assertFalse(result["done"], result)
        self.assertEqual("original_unverified", result["reason"])
        self.assertFalse(self.kept_of(path).exists())
        self.assertEqual(before_hash, file_hash(path))

    def test_an_existing_kept_copy_blocks_the_replacement(self):
        path = self.writable()
        original = self.original_of(path)
        before_hash = file_hash(path)
        kept = self.kept_of(path)
        kept.write_bytes(b"someone's earlier kept copy")
        self.addCleanup(kept.unlink, True)
        result = put_back_original(path, original)
        # 已有的留底不覆盖：让人先处理，什么都不动。
        self.assertFalse(result["done"], result)
        self.assertEqual("previous_copy_left", result["reason"])
        self.assertEqual(b"someone's earlier kept copy", kept.read_bytes())
        self.assertEqual(before_hash, file_hash(path))

    def test_a_failed_copy_check_rolls_back_to_the_kept_copy(self):
        path = self.writable()
        original = self.original_of(path)
        # 用裸连接写（理由同上）：写完连接关掉，-wal、-shm 一起收走。
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("UPDATE articles SET title='Changed after the original was kept' "
                         "WHERE rowid=(SELECT MIN(rowid) FROM articles)")
        current = plain_dump(path)
        original_hash = file_hash(original)

        def corrupted_copy(source, target, **_kwargs):
            Path(target).write_bytes(b"corrupted bytes")

        with mock.patch.object(restore_module.shutil, "copyfile", corrupted_copy):
            result = put_back_original(path, original)
        # 拷完验不过：留底挪回来，库里还是替换前那份，留底位置空出来。
        self.assertFalse(result["done"], result)
        self.assertEqual("copy_unverified", result["reason"])
        self.assertEqual(current, plain_dump(path))
        self.assertFalse(self.kept_of(path).exists())
        self.assertEqual(original_hash, file_hash(original))


if __name__ == "__main__":
    unittest.main()
