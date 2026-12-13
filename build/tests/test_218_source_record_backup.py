"""压缩之前留的原件：看磁盘够不够、拷、自己验一遍、已有的不重拷、删除。

走真实库（``test_source_record_copies.build_library`` 的真实导入流水线建一间任务，每个
测试各用各的可写副本）：

- 空间够：留了一份；正式名在、临时名不在；原件里每张表每一行和原库相同（两张库各
  导一遍逐表逐行比）；原库一个字节没变（比哈希）；结果能直接存成 JSON；
- 原库带着没合并的 ``-wal``（写几笔不合并，连接开着）：这些内容在原件里，
  ``-wal`` 本身没被合并掉；
- 空间不够：没留、临时名和正式名都不在、``done=False``、原因写明、原库没变、不抛错；
  ``required_space`` 在 ``-wal`` 比原库大时取大的；
- 验证不过（``verify_hook`` 抛错）：钩子被调到了、临时文件删掉、正式名不在、
  ``done=False``、原因写明、不抛错、原库没变；
- 拷贝本身失败（临时名上放了个目录，SQLite 打不开）：原因单独写明、不抛错、没留原件；
- 已经有一份验证过的：原库后来又变了，再调一次也不重新拷（原件的修改时间不变）、
  ``already_there=True``；
- ``backup_info`` 有 / 没有两种；
- ``remove_backup``：删掉后 ``backup_info`` 是 ``None``；没有时回 ``False``；
  临时名的文件、原库和别的文件一个不碰。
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

from test_source_record_copies import build_library  # noqa: E402

from coscreen import review_workflow as workflow  # noqa: E402
from coscreen import runtime_switches  # noqa: E402
from coscreen import source_record_backup  # noqa: E402
from coscreen.source_record_backup import (  # noqa: E402
    backup_info, backup_path, make_backup, remove_backup, required_space)


def temp_path(db: Path) -> Path:
    """拷贝用的临时名（固定格式：正式名再加 ``.tmp``）。"""
    return Path(str(backup_path(db)) + ".tmp")


def dump_all(db: Path) -> dict:
    """每张表的所有行：``{表名: [行元组, ...]}``（次序无关，行内字节原样）。"""
    with closing(workflow.connect(db, read_only=True)) as conn:
        tables = [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
            "ORDER BY name")]
        return {table: sorted((tuple(row) for row in conn.execute('SELECT * FROM "%s"' % table)),
                              key=repr) for table in tables}


def file_hash(path: Path) -> str:
    """一个文件的字节哈希（比「一个字节没变」用）。"""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dir_snapshot(db: Path) -> dict:
    """库所在目录里每个文件的字节数（按文件名）。"""
    return {entry.name: entry.stat().st_size for entry in db.parent.iterdir() if entry.is_file()}


def assert_json(test: unittest.TestCase, payload) -> None:
    """结果能直接存成 JSON（存回去再读出来，一字不差）。"""
    test.assertEqual(json.loads(json.dumps(payload)), payload)


class SourceRecordBackup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.golden = Path(cls._tmp.name) / "task.db"
        # 搭库时把「激活那一刻不再留两份副本」的运行时开关临时关掉：搭法
        # （build_library）按「激活的记录照旧存两份」的老口径写成，补空那一步要读
        # 一条记录存着的工作副本，开关开着时那条记录激活后副本已是空串，搭法自己
        # 就过不去。本测试留的原件是整间库文件，和两列存不存副本无关。
        patcher = mock.patch.object(runtime_switches, "ACTIVATED_COPIES_NOT_STORED", False)
        patcher.start()
        try:
            build_library(cls.golden, fillers=8)
        finally:
            patcher.stop()

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def writable(self) -> Path:
        """金样库的一份可写副本（每个测试各用各的）。"""
        path = Path(self._tmp.name) / ("copy-%s.db" % self.id().rsplit(".", 1)[-1])
        shutil.copyfile(self.golden, path)
        self.addCleanup(path.unlink, True)
        return path

    def test_a_backup_copies_every_table_and_row_and_leaves_the_library_untouched(self):
        path = self.writable()
        before = dump_all(path)
        before_hash = file_hash(path)
        result = make_backup(path)
        self.assertTrue(result["done"], result)
        self.assertFalse(result["already_there"])
        self.assertIsNone(result["reason"])
        self.assertIsNone(result["detail"])
        self.assertEqual(path.stat().st_size, result["required_bytes"])
        self.assertGreaterEqual(result["free_bytes"], result["required_bytes"])
        self.assertGreaterEqual(result["elapsed_seconds"], 0.0)
        assert_json(self, result)
        # 正式名在、临时名不在。
        original = backup_path(path)
        self.assertTrue(original.is_file())
        self.assertFalse(temp_path(path).exists())
        # 原件里每张表、每一行和原库相同（两张库各导一遍逐表逐行比）。
        self.assertEqual(before, dump_all(original))
        # 原库一个字节没变。
        self.assertEqual(before_hash, file_hash(path))
        self.assertEqual(before, dump_all(path))
        # 结果里的大小和时间就是原件那份文件的。
        self.assertEqual(original.stat().st_size, result["bytes"])
        self.assertEqual(backup_info(path)["modified"], result["modified"])

    def test_unmerged_wal_content_is_in_the_backup(self):
        path = self.writable()
        # 写几笔、不合并（连接一直开着）：最后一段已提交的内容只躺在 -wal 里。
        writer = sqlite3.connect(path, timeout=15)
        try:
            writer.execute("UPDATE articles SET title='Written only into the wal' "
                           "WHERE rowid=(SELECT MIN(rowid) FROM articles)")
            writer.commit()
            wal = Path(str(path) + "-wal")
            self.assertTrue(wal.is_file(), "the library should still carry an unmerged wal")
            result = make_backup(path)
            self.assertTrue(result["done"], result)
            # 原件和「当时原库里的内容」（含 -wal 里那段）逐表逐行相同。
            self.assertEqual(dump_all(path), dump_all(backup_path(path)))
            with closing(sqlite3.connect(backup_path(path))) as reader:
                self.assertIn("Written only into the wal",
                              [row[0] for row in reader.execute("SELECT title FROM articles")])
            # 只读备份不会顺手把原库的 -wal 合并掉。
            self.assertTrue(wal.is_file())
        finally:
            writer.close()

    def test_not_enough_disk_space_makes_no_backup(self):
        path = self.writable()
        self.assertEqual(path.stat().st_size, required_space(path))
        # -wal 比原库大时取大的（required_space 只看大小，放一个假文件量口径）。
        wal = Path(str(path) + "-wal")
        wal.write_bytes(b"x" * (path.stat().st_size + 1024))
        self.addCleanup(wal.unlink, True)
        self.assertEqual(wal.stat().st_size, required_space(path))
        before = dump_all(path)
        before_hash = file_hash(path)
        result = make_backup(path, free=lambda: 1)
        # 不做、不报错：两个名字都不在，原库一个字节没变。
        self.assertFalse(result["done"])
        self.assertEqual("insufficient_disk_space", result["reason"])
        self.assertFalse(result["already_there"])
        self.assertEqual(wal.stat().st_size, result["required_bytes"])
        self.assertEqual(1, result["free_bytes"])
        self.assertFalse(backup_path(path).exists())
        self.assertFalse(temp_path(path).exists())
        self.assertEqual(before_hash, file_hash(path))
        self.assertEqual(before, dump_all(path))
        assert_json(self, result)

    def test_a_failed_verification_leaves_nothing_behind(self):
        path = self.writable()
        before = dump_all(path)
        before_hash = file_hash(path)
        called = []

        def explode():
            called.append(True)
            raise RuntimeError("the verification hook says no")

        result = make_backup(path, verify_hook=explode)
        # 不抛错：原因写明，钩子被调到了（快查和页数都过了之后才轮到它）。
        self.assertFalse(result["done"])
        self.assertEqual("backup_unverified", result["reason"])
        self.assertIn("verify_hook", result["detail"])
        self.assertEqual([True], called)
        # 临时文件删掉了、正式名不在、原库一个字节没变。
        self.assertFalse(temp_path(path).exists())
        self.assertFalse(backup_path(path).exists())
        self.assertEqual(before_hash, file_hash(path))
        self.assertEqual(before, dump_all(path))
        assert_json(self, result)

    def test_a_failed_copy_reports_failure_and_keeps_the_library(self):
        path = self.writable()
        before = dump_all(path)
        before_hash = file_hash(path)
        # 在临时名上放一个目录：SQLite 没法把它当库文件打开，拷贝这一步必失败。
        tmp = temp_path(path)
        tmp.mkdir()
        self.addCleanup(tmp.rmdir)
        result = make_backup(path)
        self.assertFalse(result["done"])
        self.assertEqual("backup_failed", result["reason"])
        self.assertIsNotNone(result["detail"])
        self.assertFalse(backup_path(path).exists())
        self.assertTrue(tmp.is_dir(), "the planted directory must not be touched")
        self.assertEqual(before_hash, file_hash(path))
        self.assertEqual(before, dump_all(path))
        assert_json(self, result)

    def test_an_existing_backup_is_returned_without_copying_again(self):
        path = self.writable()
        first = make_backup(path)
        original = backup_path(path)
        self.assertTrue(first["done"])
        modified = original.stat().st_mtime
        # 原库后来又变了：这时重拷拷到的就不是原件了，所以再调一次必须原样返回。
        with closing(workflow.connect(path)) as conn, conn:
            conn.execute("UPDATE articles SET abstract='changed after the backup' "
                         "WHERE rowid=(SELECT MIN(rowid) FROM articles)")
        second = make_backup(path)
        self.assertTrue(second["done"])
        self.assertTrue(second["already_there"])
        self.assertIsNone(second["reason"])
        # 修改时间不变、大小不变：没有重新拷。
        self.assertEqual(modified, original.stat().st_mtime)
        self.assertEqual(first["bytes"], second["bytes"])
        self.assertEqual(first["modified"], second["modified"])
        assert_json(self, second)

    def test_backup_info_answers_whether_a_verified_backup_exists(self):
        path = self.writable()
        self.assertIsNone(backup_info(path))
        result = make_backup(path)
        info = backup_info(path)
        self.assertIsNotNone(info)
        self.assertEqual(backup_path(path).stat().st_size, info["bytes"])
        self.assertEqual(result["modified"], info["modified"])
        assert_json(self, info)
        # 时间是能看懂的 UTC 字符串（要记进作业记录里）。
        self.assertRegex(info["modified"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

    def test_an_empty_or_unrelated_file_at_the_backup_spot_is_not_a_backup(self):
        path = self.writable()
        before = dump_all(path)
        # 0 字节的文件（外因截断、网盘占位、手工残留）冒充原件：quick_check 对空文件
        # 也回 ok，但它不是这间任务库——不当「已经有了」，重新拷一份真的。
        backup_path(path).write_bytes(b"")
        self.assertIsNone(backup_info(path))
        result = make_backup(path)
        self.assertTrue(result["done"], result)
        self.assertFalse(result["already_there"])
        self.assertGreater(result["bytes"], 0)
        self.assertEqual(before, dump_all(backup_path(path)))
        # 结构完整、只有一张无关表的小库同样冒充不了：也重新拷一份真的。
        remove_backup(path)
        with closing(sqlite3.connect(backup_path(path))) as conn, conn:
            conn.execute("CREATE TABLE junk (x)")
        self.assertIsNone(backup_info(path))
        result = make_backup(path)
        self.assertTrue(result["done"], result)
        self.assertFalse(result["already_there"])
        self.assertEqual(before, dump_all(backup_path(path)))
        self.assertEqual(path.stat().st_size, result["bytes"], "拷的是整间库")

    def test_the_shared_task_library_judgment_rejects_empty_and_sidecar_leftovers(self):
        path = self.writable()
        # 判定是一个函数：留原件（看有没有）、验拷贝、放回原件、删原件之前，
        # 四处共用这一个（起点上还没有它，这里先钉住它存在且可用）。
        judge = getattr(source_record_backup, "file_problem", None)
        self.assertIsNotNone(judge, "the shared task-library judgment is missing")
        self.assertIsNone(judge(path), "一间好库要过得去")
        # 0 字节：quick_check 对空文件也回 ok，判定不放它过。
        hollow = Path(self._tmp.name) / "hollow.db"
        hollow.write_bytes(b"")
        self.addCleanup(hollow.unlink, True)
        self.assertIsNotNone(judge(hollow), "0 字节不算好库")
        # 0 字节 + 残留日志（-wal、-shm 都在，复审里删原件那条的现场形状）：
        # 同样不放它过。
        Path(str(hollow) + "-wal").write_bytes(b"a wal left behind by a killed run")
        Path(str(hollow) + "-shm").write_bytes(b"an shm left behind")
        self.addCleanup(Path(str(hollow) + "-wal").unlink, True)
        self.addCleanup(Path(str(hollow) + "-shm").unlink, True)
        self.assertIsNotNone(judge(hollow), "0 字节 + 残留日志不算好库")

    def test_a_source_that_is_not_a_task_library_makes_no_backup(self):
        # 原库自己就不是一间任务库（只有一张无关表的小库）：拷出来的也过不了
        # 「任务库」判定——不盖正式名、当没留，不许当成「验证过的原件」。
        junk = Path(self._tmp.name) / "junk-source.db"
        with closing(sqlite3.connect(junk)) as conn, conn:
            conn.execute("CREATE TABLE junk (x)")
        self.addCleanup(junk.unlink, True)
        result = make_backup(junk)
        self.assertFalse(result["done"], result)
        self.assertEqual("backup_unverified", result["reason"])
        self.assertFalse(backup_path(junk).exists())
        self.assertFalse(temp_path(junk).exists())

    def test_removing_the_backup_takes_only_that_file(self):
        path = self.writable()
        make_backup(path)
        # 目录里另有别的文件（临时名上的一个旧文件）：一个都不碰。
        bystander = temp_path(path)
        bystander.write_bytes(b"leftover from a killed run")
        keep = {name: size for name, size in dir_snapshot(path).items()
                if name != backup_path(path).name}
        before_hash = file_hash(path)
        self.assertTrue(remove_backup(path))
        self.assertIsNone(backup_info(path))
        self.assertFalse(backup_path(path).exists())
        self.assertTrue(bystander.is_file(), "the leftover temp file must not be touched")
        self.assertEqual(keep, dir_snapshot(path), "no other file may change")
        self.assertEqual(before_hash, file_hash(path), "the library must not be touched")
        # 不在时回 False。
        self.assertFalse(remove_backup(path))
        bystander.unlink()


if __name__ == "__main__":
    unittest.main()
