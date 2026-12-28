# -*- coding: utf-8 -*-
"""任务库整理接在产品里的四处（custom_backend.library_compaction 模块说明的下半段）。

走真实的库和产品自己的函数；接口用测试客户端（真实 HTTP）。测试套件里「打开任务时
整理任务库」默认是关的（conftest），这个文件逐条打开（switch_on）。

打开任务（进度接口每个请求调一次 note_task_used）：
- 第一次读排一个 auto 作业，之后马上再读不重复排；隔了间隔再读算又打开一次；
- 开关关着什么都不做；这个任务已经有作业在排队或在做、或者正有导入在动这间库，
  也不排（导入做完的时候它自己会排）；
- 压缩成功留下的原件：完成以后第一次打开只记一笔（kept → opened），再打开才删；
  删之前核对现在的库，不好就留着（记账不动，下次再试）；库根本打不开也留着；
  原件已经不在了就把那一笔记账撤掉；
- 很老的库没有记账那张表：作业照常 done，原件留着不自动删；
- 清不掉的那几条不再反复看：压缩成功后记下整理到哪一刻、清不掉的还剩几条，之后
  只认新进来的记录；条数和记的对不上（删过、先暂存后激活的带着内容进来）才整个
  再看一遍；手动整理永远看全部；做到一半停下的不记；
- 库文件不在：不会顺手建一个空库出来；
- 记账没写完之前作业算「正在做」（请它让路的人这时还会等）；
- 任何一步出错都只记日志，读进度照常回答。

导入和整理不同时动一间库（begin_import / end_import）：
- 正在做的作业：导入等它做完；等不完抛 409，扣住的那份放开；
- 排队里的作业：导入期间不出队，导入做完放开；不挡别的任务的作业；
- 同一个任务两次导入各扣各的；
- 导入没出错就排一个 auto 作业；出错了不排；排不成也不抛；
- 同步导入（/import）和后台导入（in_background）都走这道闸门：整理做完导入才开始
  写库，导入做完再排一个作业。

删除任务：
- 正在做的作业在块与块之间停下来再删；怎么都劝不停的回 409（任务原样保留）；
- 删除因为别的原因被拒时，整理不被请开，照常做完；
- 排队里的作业当场停下；被请开过的排队作业之后也不会启动。

和后台导入错开（main.py 把 import_jobs.unfinished_for 交给管理员）。

任务库里「顺手记一笔」的读写（coscreen.meta_notes）：不建库、不抛错、库被别人占着
最多等一小会儿。

运行：``pytest build/tests/test_218_library_compaction_wiring.py -q``。
"""
from __future__ import annotations

import os
import sqlite3
import tempfile
import threading
import time
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest import mock

fixture = tempfile.TemporaryDirectory(prefix="rf_compaction_wiring_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

import sys  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from test_218_library_compaction_jobs import (  # noqa: E402
    blank_count, file_hash, filled_count, make_empty_library, make_library, switch_on,
    wait_done)

import custom_backend.main as main_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import import_jobs as jobs_mod  # noqa: E402
from custom_backend import library_compaction  # noqa: E402
from custom_backend import review_imports_api  # noqa: E402
from custom_backend.import_jobs import ImportJobs  # noqa: E402
from custom_backend.library_compaction import LibraryCompactionJobs  # noqa: E402
from coscreen import meta_notes  # noqa: E402
from coscreen import runtime_switches  # noqa: E402
from coscreen import source_record_backup  # noqa: E402
from coscreen import source_record_compaction  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from coscreen.source_record_backup import (  # noqa: E402
    BACKUP_KEPT, BACKUP_OPENED, backup_path, kept_note)
from coscreen.tasks import slugify_screener  # noqa: E402


def tearDownModule():
    fixture.cleanup()


OWNER = {"username": "Wiring Owner", "user_id": 1}
SLUG = slugify_screener(OWNER["username"])
UNFINISHED = ("queued", "running")


class Info:
    """管理员要的任务信息只有两样：目录和任务号。"""

    def __init__(self, task_dir: Path) -> None:
        self.dir = Path(task_dir)
        self.task_id = self.dir.name


def ris(tag: str, count: int) -> bytes:
    """``count`` 条互不相像的题录（各有的题名和 DOI）。"""
    rows = []
    for index in range(count):
        rows.append(f"TY  - JOUR\nTI  - Wiring import {tag} study {index}\n"
                    f"AU  - Author {tag}\nPY  - 202{index % 8 + 1}\n"
                    f"DO  - 10.9999/wiring.{tag}.{index}\nER  - \n\n")
    return "".join(rows).encode("utf-8")


def wait_until(predicate, timeout: float, message: str) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError(message)


def slow_compaction(seconds: float, *, obeys_the_gate: bool = True, marks: dict | None = None):
    """把压缩本体换成「先慢这么久，再照常压缩」。

    听劝的（默认）每隔一小会儿叫一次让路的钩子，删除任务能在中途请它停；不听劝的
    谁也叫不停。``marks["compaction_end"]`` 记下它跑完的时刻。
    """
    real = source_record_compaction.compact_source_records

    def slow(db_path, **kwargs):
        if obeys_the_gate:
            gate = kwargs.get("record_gate")
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                if gate is not None:
                    gate("x")
                time.sleep(0.02)
        else:
            time.sleep(seconds)
        result = real(db_path, **kwargs)
        if marks is not None:
            marks["compaction_end"] = time.monotonic()
        return result

    return slow


def no_worker(_self) -> None:
    """让管理员不启动后台线程：排上的作业一直停在排队里。"""


def add_stored_record(db: Path, created_at: str, *, state: str = "active") -> str:
    """直接往库里放一条还带着内容、却没有文献行的记录（现建不出来的那一类，
    永远清不掉）。``created_at`` 随便给，用来造「比上次整理早 / 晚」。"""
    record_id = uuid.uuid4().hex
    with closing(sqlite3.connect(db)) as conn:
        source_id = conn.execute("SELECT source_id FROM workflow_source_records LIMIT 1").fetchone()[0]
        conn.execute(
            "INSERT INTO workflow_source_records(id,source_id,digest,row_index,filename,"
            "original_json,article_json,incoming_key,staged_key,canonical_key,"
            "target_record_id,outcome,state,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (record_id, source_id, uuid.uuid4().hex, 999001, "later.ris", "{}", "{}",
             record_id, record_id, None, None, "new", state, created_at))
        conn.commit()
    return record_id


class MetaNoteTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="rf_compaction_wiring_notes_")
        self.addCleanup(self._tmp.cleanup)
        self.task_dir = Path(self._tmp.name) / "task"
        self.db = self.task_dir / "owner.db"

    def test_a_missing_library_is_left_alone(self):
        self.assertEqual(meta_notes.read_notes(self.db, "a", "b"), {"a": None, "b": None})
        self.assertFalse(meta_notes.write_notes(self.db, {"a": "1"}))
        self.assertFalse(self.task_dir.exists(), "没有库就不去建库、也不建目录")

    def test_a_library_that_is_not_there_yet_is_not_created(self):
        # 上一条的目录也不在，建不出文件可以是因为目录不在；目录在、库不在时
        # 才钉得住「记一笔也不建库」本身。
        self.task_dir.mkdir(parents=True)
        self.assertFalse(meta_notes.write_notes(self.db, {"a": "1"}))
        self.assertEqual([path.name for path in self.task_dir.iterdir()], [],
                         "目录里没有多出任何文件")

    def test_the_note_writer_does_not_create_the_library_even_when_the_file_vanishes_first(self):
        # 查「文件在不在」和真正打开之间，文件刚好没了（比如任务正被删除）：打开的
        # 方式本身也不许建库。上一条钉的是先查那一步，这一条钉的是打开那一步。
        self.task_dir.mkdir(parents=True)
        with mock.patch.object(Path, "is_file", return_value=True):
            self.assertFalse(meta_notes.write_notes(self.db, {"a": "1"}))
        self.assertEqual([path.name for path in self.task_dir.iterdir()], [],
                         "目录里没有多出任何文件")

    def test_write_read_and_delete(self):
        make_empty_library(self.db)
        self.assertTrue(meta_notes.write_notes(self.db, {"a": "1", "b": 2}))
        self.assertEqual(meta_notes.read_notes(self.db, "a", "b", "c"),
                         {"a": "1", "b": "2", "c": None})
        self.assertTrue(meta_notes.write_notes(self.db, {"a": None}))
        self.assertEqual(meta_notes.read_notes(self.db, "a", "b"), {"a": None, "b": "2"})

    def test_a_library_without_the_table_refuses_the_note(self):
        make_empty_library(self.db)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("DROP TABLE meta")
            conn.commit()
        self.assertFalse(meta_notes.write_notes(self.db, {"a": "1"}))
        self.assertIsNone(meta_notes.read_notes(self.db, "a")["a"])

    def test_a_file_that_is_not_a_library_does_not_raise(self):
        self.db.parent.mkdir(parents=True)
        self.db.write_bytes(b"this is not a database at all" * 200)
        self.assertIsNone(meta_notes.read_notes(self.db, "a")["a"])
        self.assertFalse(meta_notes.write_notes(self.db, {"a": "1"}))

    def test_a_library_someone_is_writing_to_is_not_waited_for_long(self):
        make_empty_library(self.db)
        with closing(sqlite3.connect(self.db, isolation_level=None)) as holder:
            holder.execute("BEGIN IMMEDIATE")
            started = time.monotonic()
            self.assertFalse(meta_notes.write_notes(self.db, {"a": "1"}), "等不到就没记上")
            waited = time.monotonic() - started
            self.assertGreaterEqual(waited, 1.0)
            self.assertLess(waited, 15.0, "等一小会儿就走，不是 15 秒")
            self.assertIsNone(meta_notes.read_notes(self.db, "a")["a"])
            holder.execute("ROLLBACK")
        self.assertTrue(meta_notes.write_notes(self.db, {"a": "1"}), "人家写完了就记得上")


class SuiteDefaultTests(unittest.TestCase):
    def test_the_test_suite_starts_with_the_switch_off(self):
        # conftest 在导入后端之前把它设成关：整理作业会在测试建的库上真的动手。
        self.assertEqual(os.environ.get("REVIEWFLOW_COMPACT_LIBRARY_ON_OPEN"), "off")
        self.assertFalse(runtime_switches._switch("COMPACT_LIBRARY_ON_OPEN"))


class WiringBase(unittest.TestCase):
    """每条测试各用各的临时目录和管理员；库就是属主那一间。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="rf_compaction_wiring_case_")
        self.addCleanup(self._tmp.cleanup)
        self.task_dir = Path(self._tmp.name) / "task"
        self.info = Info(self.task_dir)
        self.db = self.task_dir / f"{SLUG}.db"
        self.jobs = LibraryCompactionJobs(compact_chunk_size=7)
        switch_on(self)
        # 收尾的次序：先让排队里的作业停下，再等后台线程撒手，最后才删目录。
        self.addCleanup(self.jobs.wait_until_idle, 60)
        self.addCleanup(self.jobs.forget_task, self.task_dir)

    def open_task(self) -> None:
        self.jobs.note_task_used(self.info, OWNER)

    def schedule_manual(self, db=None) -> dict:
        record = self.jobs.schedule(self.task_dir, db_path=db or self.db,
                                    task_id=self.info.task_id, trigger="manual")
        self.assertIsNotNone(record)
        return record

    def compacted_once(self) -> None:
        """手动压缩一次：原件留下，任务库里记着 kept。"""
        make_library(self.db)
        self.schedule_manual()
        self.assertEqual(wait_done(self.jobs, self.task_dir)["state"], "done")
        self.assertTrue(backup_path(self.db).is_file())
        self.assertEqual(kept_note(self.db), BACKUP_KEPT)


class OpenTests(WiringBase):
    def test_the_first_read_schedules_one_auto_job_and_reads_right_after_do_not(self):
        db = make_library(self.db)
        self.open_task()
        self.assertEqual([job["trigger"] for job in self.jobs.history_of(self.task_dir)],
                         ["auto"])
        self.assertEqual(wait_done(self.jobs, self.task_dir)["state"], "done")
        self.assertGreater(blank_count(db), 0, "库真的压缩了")
        for _ in range(5):
            self.open_task()
        self.assertEqual(len(self.jobs.history_of(self.task_dir)), 1,
                         "马上又读的几次不算又打开一次")

    def test_a_read_after_the_gap_is_another_open(self):
        make_library(self.db)
        with mock.patch.object(library_compaction, "OPEN_GAP_SECONDS", 0.0):
            self.open_task()
            self.assertEqual(wait_done(self.jobs, self.task_dir)["state"], "done")
            self.open_task()
            status = wait_done(self.jobs, self.task_dir)
        self.assertEqual([job["trigger"] for job in self.jobs.history_of(self.task_dir)],
                         ["auto", "auto"])
        self.assertEqual(status["state"], "nothing_to_do", "刚压缩完：这次没什么可做")

    def test_with_the_switch_off_nothing_happens(self):
        db = make_library(self.db)
        before = file_hash(db)
        with mock.patch.object(runtime_switches, "COMPACT_LIBRARY_ON_OPEN", False):
            self.open_task()
        self.assertEqual(self.jobs.history_of(self.task_dir), [])
        self.assertEqual(file_hash(db), before, "库一个字节没动")
        self.assertEqual(self.jobs._last_used, {}, "也不算打开过")

    def test_nothing_is_scheduled_while_an_import_is_under_way(self):
        make_library(self.db)
        self.jobs.hold(self.info.task_id)
        self.open_task()
        self.assertEqual(self.jobs.history_of(self.task_dir), [], "导入在做：不排")
        self.jobs.release(self.info.task_id)
        self.open_task()
        self.assertEqual(self.jobs.history_of(self.task_dir), [],
                         "这一次已经算过打开了，不重复查")
        self.jobs.end_import(self.info, OWNER, True)
        self.assertEqual(wait_done(self.jobs, self.task_dir)["state"], "done",
                         "导入做完的时候它自己排的那个")

    def test_nothing_is_scheduled_while_a_background_import_runs(self):
        make_library(self.db)
        busy = {"on": True}
        self.jobs = LibraryCompactionJobs(compact_chunk_size=7,
                                          busy_check=lambda task_dir: busy["on"])
        self.open_task()
        self.assertEqual(self.jobs.history_of(self.task_dir), [])
        busy["on"] = False
        self.jobs.end_import(self.info, OWNER, True)
        self.assertEqual(wait_done(self.jobs, self.task_dir)["state"], "done")

    def test_nothing_is_scheduled_while_the_task_already_has_a_job(self):
        make_library(self.db)
        with mock.patch.object(LibraryCompactionJobs, "_ensure_thread", no_worker):
            self.schedule_manual()
            self.assertEqual(self.jobs.status(self.task_dir)["state"], "queued")
            self.open_task()
            self.assertEqual(len(self.jobs.history_of(self.task_dir)), 1,
                             "已经有作业在排队：不再排一个")

    def test_a_broken_task_does_not_break_the_read(self):
        # 目录都不存在：排队、检查都照常走完，什么都不建。
        self.open_task()
        self.assertEqual(wait_done(self.jobs, self.task_dir)["state"], "nothing_to_do")
        self.assertFalse(self.task_dir.exists(), "没有去建任务的目录")
        with mock.patch.object(library_compaction, "owner_db_path",
                               side_effect=OSError("no disk")), \
                mock.patch.object(library_compaction, "OPEN_GAP_SECONDS", 0.0):
            self.open_task()  # 不抛
        self.assertEqual(len(self.jobs.history_of(self.task_dir)), 1)


class BackupNoteTests(WiringBase):
    def test_the_backup_lives_through_the_first_open_and_goes_on_the_second(self):
        self.compacted_once()
        with mock.patch.object(library_compaction, "OPEN_GAP_SECONDS", 0.0):
            self.open_task()
            self.assertEqual(kept_note(self.db), BACKUP_OPENED)
            self.assertTrue(backup_path(self.db).is_file(), "第一次打开：只记一笔")
            wait_done(self.jobs, self.task_dir)
            self.open_task()
        self.assertFalse(backup_path(self.db).exists(), "再打开才删")
        self.assertIsNone(kept_note(self.db), "删了以后记账也撤掉")

    def test_the_backup_stays_while_the_library_is_not_ok(self):
        self.compacted_once()
        with mock.patch.object(library_compaction, "OPEN_GAP_SECONDS", 0.0):
            self.open_task()
            self.assertEqual(kept_note(self.db), BACKUP_OPENED)
            wait_done(self.jobs, self.task_dir)
            with mock.patch.object(source_record_backup, "file_problem",
                                   return_value="quick_check: not ok"):
                self.open_task()
            self.assertTrue(backup_path(self.db).is_file(), "库核对不过：原件留着")
            self.assertEqual(kept_note(self.db), BACKUP_OPENED, "记账不动，下次再试")
            self.assertEqual(len(self.jobs.history_of(self.task_dir)), 2,
                             "库核对不过：不去排作业")
            self.open_task()
        self.assertFalse(backup_path(self.db).exists(), "库好了：这次删")

    def test_a_library_that_cannot_be_opened_keeps_its_backup_and_the_read_still_answers(self):
        self.compacted_once()
        with mock.patch.object(library_compaction, "OPEN_GAP_SECONDS", 0.0):
            self.open_task()
            self.assertEqual(kept_note(self.db), BACKUP_OPENED)
            good = self.db.read_bytes()  # 记着「已经打开过一次」的那一份
            wait_done(self.jobs, self.task_dir)
            self.db.write_bytes(b"this is not a database at all" * 200)
            self.open_task()  # 不抛
            self.assertTrue(backup_path(self.db).is_file())
            self.assertEqual(wait_done(self.jobs, self.task_dir)["state"], "nothing_to_do",
                             "库打不开：排上的作业查不出要处理的，什么都不动")
            self.db.write_bytes(good)
            self.open_task()
        self.assertFalse(backup_path(self.db).exists())

    def test_a_zero_byte_library_with_a_leftover_wal_keeps_its_backup(self):
        self.compacted_once()
        with mock.patch.object(library_compaction, "OPEN_GAP_SECONDS", 0.0):
            self.open_task()
            self.assertEqual(kept_note(self.db), BACKUP_OPENED)
            wait_done(self.jobs, self.task_dir)
            good = self.db.read_bytes()

            def restore():
                # 先等作业收尾，再撤掉现场。
                self.jobs.wait_until_idle(60)
                for sidecar in ("-wal", "-shm"):
                    Path(str(self.db) + sidecar).unlink(True)
                self.db.write_bytes(good)
            self.addCleanup(restore)
            # 主文件被截成 0 字节、旁边的 -wal、-shm 还在（复审里「把唯一的原件
            # 刚好删掉」的那个现场形状）：这样的库核对不过，原件留着、记账不动。
            self.db.write_bytes(b"")
            Path(str(self.db) + "-wal").write_bytes(b"a wal left behind by a killed run")
            Path(str(self.db) + "-shm").write_bytes(b"an shm left behind")
            self.open_task()                        # 不抛
            self.assertEqual(wait_done(self.jobs, self.task_dir)["state"],
                             "nothing_to_do", "0 字节的库查不出要处理的，什么都不动")
            self.assertTrue(backup_path(self.db).is_file(),
                            "0 字节 + 残留日志：原件留着")

    def test_an_unrelated_library_at_the_task_spot_keeps_its_backup(self):
        self.compacted_once()
        with mock.patch.object(library_compaction, "OPEN_GAP_SECONDS", 0.0):
            self.open_task()
            self.assertEqual(kept_note(self.db), BACKUP_OPENED)
            wait_done(self.jobs, self.task_dir)
            good = self.db.read_bytes()
            self.addCleanup(lambda: self.db.write_bytes(good))
            # 结构完整、也记着「打开过」，但没有 workflow_source_records 表的小库
            # （只有一张无关表）：冒充不了这间任务库，删原件的那道判定不放它过。
            decoy = Path(self._tmp.name) / "decoy.db"
            with closing(sqlite3.connect(decoy)) as conn, conn:
                conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
                conn.execute("INSERT INTO meta VALUES (?, ?)",
                             ("source_record_backup", BACKUP_OPENED))
            self.db.write_bytes(decoy.read_bytes())
            self.open_task()
            self.assertEqual(len(self.jobs.history_of(self.task_dir)), 2,
                             "库核对不过：不去排作业")
            self.assertEqual(kept_note(self.db), BACKUP_OPENED, "记账不动，下次再试")
            self.assertTrue(backup_path(self.db).is_file(), "不是任务库：原件留着")

    def test_a_backup_that_is_already_gone_takes_its_note_with_it(self):
        self.compacted_once()
        backup_path(self.db).unlink()
        with mock.patch.object(library_compaction, "OPEN_GAP_SECONDS", 0.0):
            self.open_task()
        self.assertIsNone(kept_note(self.db))

    def test_a_library_without_the_note_table_keeps_its_backup(self):
        make_library(self.db)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("DROP TABLE meta")
            conn.commit()
        self.schedule_manual()
        self.assertEqual(wait_done(self.jobs, self.task_dir)["state"], "done",
                         "记不上不算压缩失败")
        self.assertTrue(backup_path(self.db).is_file())
        self.assertIsNone(kept_note(self.db))
        with mock.patch.object(library_compaction, "OPEN_GAP_SECONDS", 0.0):
            for _ in range(2):
                self.open_task()
                wait_done(self.jobs, self.task_dir)
        self.assertTrue(backup_path(self.db).is_file(),
                        "没有记账的库：原件照留，不自动删")

    def test_a_task_without_a_library_file_gets_no_file_created(self):
        self.task_dir.mkdir()
        self.open_task()
        self.assertEqual(wait_done(self.jobs, self.task_dir)["state"], "nothing_to_do")
        self.assertFalse(self.db.exists(), "没有库就不去建库")
        self.assertIsNone(source_record_backup.kept_note(self.db))
        self.assertFalse(source_record_backup.note(self.db, BACKUP_KEPT))
        source_record_backup.forget_note(self.db)  # 不抛
        self.assertFalse(self.db.exists())

    def test_the_job_still_counts_as_running_until_its_notes_are_written(self):
        make_library(self.db)
        # 压缩成功以后要记两笔（原件留着、整理到哪儿了），记完了才标 done：
        # 停在任意一笔上，请它让路的人都还要等。
        for target, name in ((source_record_backup, "note"), (self.jobs, "_note_the_pass")):
            with self.subTest(note=name):
                entered, release = threading.Event(), threading.Event()
                real = getattr(target, name)

                def parked(*args, _real=real, **kwargs):
                    entered.set()
                    release.wait(30)
                    return _real(*args, **kwargs)

                with mock.patch.object(target, name, parked):
                    self.schedule_manual()
                    self.assertTrue(entered.wait(30), "作业没走到记账这一步")
                    answers = []
                    asking = threading.Thread(
                        target=lambda: answers.append(self.jobs.stand_aside(self.task_dir, 30)),
                        daemon=True)
                    asking.start()
                    time.sleep(0.3)
                    self.assertEqual(answers, [], "记账还在写：请它让路的人还在等")
                    self.assertEqual(self.jobs.status(self.task_dir)["state"], "running")
                    release.set()
                    asking.join(30)
                    self.assertEqual(answers, [True])
                self.assertEqual(self.jobs.status(self.task_dir)["state"], "done")
        self.assertEqual(kept_note(self.db), BACKUP_KEPT)


class NewRecordsTests(WiringBase):
    """压缩成功以后记两笔：整理到哪一刻、清不掉的还剩几条。"""

    def test_only_records_that_came_after_the_pass_count_as_new_work(self):
        self.compacted_once()
        left = filled_count(self.db)
        self.assertGreater(left, 0, "这间库里本来就有清不掉的记录")
        with mock.patch.object(library_compaction, "OPEN_GAP_SECONDS", 0.0):
            self.open_task()
            self.assertEqual(wait_done(self.jobs, self.task_dir)["state"], "nothing_to_do",
                             "清不掉的那几条不再反复看")
            add_stored_record(self.db, "2999-01-01T00:00:00+00:00")
            self.open_task()
            status = wait_done(self.jobs, self.task_dir)
            self.assertEqual((status["state"], status["records_total"]), ("done", left + 1),
                             "新进来一条带着内容的：整个再看一遍")
            self.open_task()
            self.assertEqual(wait_done(self.jobs, self.task_dir)["state"], "nothing_to_do")

    def test_a_record_staged_before_the_pass_and_activated_after_is_looked_at(self):
        make_library(self.db)
        staged = add_stored_record(self.db, "2000-01-01T00:00:00+00:00", state="staged")
        self.schedule_manual()
        self.assertEqual(wait_done(self.jobs, self.task_dir)["state"], "done")
        left = filled_count(self.db)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("UPDATE workflow_source_records SET state='active' WHERE id=?",
                         (staged,))
            conn.commit()
        with mock.patch.object(library_compaction, "OPEN_GAP_SECONDS", 0.0):
            self.open_task()
            status = wait_done(self.jobs, self.task_dir)
        self.assertEqual((status["state"], status["records_total"]), ("done", left + 1),
                         "比上次整理还早、可它带着内容变成了已激活：条数对不上，看得到")

    def test_an_older_record_gone_means_the_whole_library_is_looked_at_again(self):
        self.compacted_once()
        later = add_stored_record(self.db, "2999-01-01T00:00:00+00:00")
        with mock.patch.object(library_compaction, "OPEN_GAP_SECONDS", 0.0):
            self.open_task()
            self.assertEqual(wait_done(self.jobs, self.task_dir)["state"], "done")
            with closing(sqlite3.connect(self.db)) as conn:
                conn.execute("DELETE FROM workflow_source_records WHERE id=?", (later,))
                conn.commit()
            self.open_task()
            self.assertEqual(wait_done(self.jobs, self.task_dir)["state"], "done",
                             "条数和记的对不上：整个再看一遍，把记的数改对")
            self.open_task()
            self.assertEqual(wait_done(self.jobs, self.task_dir)["state"], "nothing_to_do")

    def test_a_new_record_is_seen_even_if_an_older_one_went(self):
        # 条数碰巧和上次留下的相同（少了一条老的、多了一条新的）：光比条数看不出来，
        # 还得看有没有比上次整理更晚进来的记录。
        self.compacted_once()
        left = filled_count(self.db)
        add_stored_record(self.db, "2999-01-01T00:00:00+00:00")
        with closing(sqlite3.connect(self.db)) as conn:
            oldest = conn.execute(
                "SELECT id FROM workflow_source_records WHERE state='active' "
                "AND (article_json<>'' OR original_json<>'') ORDER BY created_at LIMIT 1"
            ).fetchone()[0]
            conn.execute("DELETE FROM workflow_source_records WHERE id=?", (oldest,))
            conn.commit()
        self.assertEqual(filled_count(self.db), left, "条数和上次留下的一样多")
        with mock.patch.object(library_compaction, "OPEN_GAP_SECONDS", 0.0):
            self.open_task()
            status = wait_done(self.jobs, self.task_dir)
        self.assertEqual((status["state"], status["records_total"]), ("done", left))

    def test_a_manual_job_looks_at_the_whole_library(self):
        self.compacted_once()
        left = filled_count(self.db)
        self.schedule_manual()
        status = wait_done(self.jobs, self.task_dir)
        self.assertEqual((status["state"], status["records_total"]), ("done", left),
                         "手动整理不管有没有新记录，全部看一遍")

    def test_a_pass_that_stopped_halfway_leaves_the_notes_alone(self):
        make_library(self.db)
        with mock.patch.object(source_record_compaction, "compact_source_records",
                               slow_compaction(4.0)):
            self.schedule_manual()
            wait_until(lambda: self.jobs.status(self.task_dir)["state"] == "running", 30,
                       "作业没开始")
            self.assertTrue(self.jobs.stand_aside(self.task_dir, 30))
        self.assertEqual(self.jobs.status(self.task_dir)["state"], "interrupted")
        notes = meta_notes.read_notes(self.db, library_compaction._THROUGH_KEY,
                                      library_compaction._RESIDUE_KEY)
        self.assertEqual(notes, {library_compaction._THROUGH_KEY: None,
                                 library_compaction._RESIDUE_KEY: None})
        self.assertIsNone(kept_note(self.db))


class ImportGateTests(WiringBase):
    def test_an_import_waits_for_the_running_job_and_holds_queued_ones(self):
        make_library(self.db)
        with mock.patch.object(source_record_compaction, "compact_source_records",
                               slow_compaction(1.0)):
            self.schedule_manual()
            wait_until(lambda: self.jobs.status(self.task_dir)["state"] == "running", 30,
                       "作业没开始")
            started = time.monotonic()
            self.jobs.begin_import(self.info.task_id, 30)
            self.assertGreaterEqual(time.monotonic() - started, 0.5,
                                    "正在做的作业做完才放导入进去")
            self.assertEqual(self.jobs.status(self.task_dir)["state"], "done")
            self.schedule_manual()
            time.sleep(0.5)
            self.assertEqual(self.jobs.status(self.task_dir)["state"], "queued",
                             "导入期间排队里的作业不出队")
            self.jobs.end_import(self.info, OWNER, False)
            self.assertEqual(wait_done(self.jobs, self.task_dir)["state"], "done")

    def test_an_import_gives_up_with_409_when_the_job_runs_too_long(self):
        make_library(self.db)
        with mock.patch.object(source_record_compaction, "compact_source_records",
                               slow_compaction(2.0)):
            self.schedule_manual()
            wait_until(lambda: self.jobs.status(self.task_dir)["state"] == "running", 30,
                       "作业没开始")
            with self.assertRaises(HTTPException) as caught:
                self.jobs.begin_import(self.info.task_id, 0.2)
            self.assertEqual(caught.exception.status_code, 409)
            self.assertEqual(caught.exception.detail, {
                "error_code": "library_compaction_in_progress",
                "message_key": "library_compaction_in_progress", "params": {}})
            self.assertFalse(self.jobs._held_for_import(self.info.task_id),
                             "等不完：扣住的那份放开")
            self.assertEqual(wait_done(self.jobs, self.task_dir)["state"], "done")

    def test_an_import_does_not_wait_for_a_queued_job(self):
        make_library(self.db)
        with mock.patch.object(LibraryCompactionJobs, "_ensure_thread", no_worker):
            self.schedule_manual()
            started = time.monotonic()
            self.jobs.begin_import(self.info.task_id, 30)
            self.assertLess(time.monotonic() - started, 1.0)
            self.assertEqual(self.jobs.status(self.task_dir)["state"], "queued")
            self.jobs.end_import(self.info, OWNER, False)
            self.jobs.forget_task(self.task_dir)

    def test_a_held_job_does_not_block_another_task(self):
        make_library(self.db)
        other = Info(Path(self._tmp.name) / "other")
        other_db = make_library(other.dir / f"{SLUG}.db")
        with mock.patch.object(LibraryCompactionJobs, "_ensure_thread", no_worker):
            self.schedule_manual()  # 排在队首
            self.jobs.schedule(other.dir, db_path=other_db, task_id=other.task_id,
                               trigger="manual")
        self.jobs.hold(self.info.task_id)  # 第一个任务的导入在做
        self.jobs._ensure_thread()
        self.assertEqual(wait_done(self.jobs, other.dir)["state"], "done",
                         "别的任务的作业照常做")
        self.assertEqual(self.jobs.status(self.task_dir)["state"], "queued",
                         "第一个任务的还扣着")
        self.jobs.release(self.info.task_id)
        self.assertEqual(wait_done(self.jobs, self.task_dir)["state"], "done")

    def test_only_an_import_that_went_well_schedules_a_job(self):
        make_library(self.db)
        self.jobs.begin_import(self.info.task_id, 30)
        self.jobs.end_import(self.info, OWNER, False)
        self.assertEqual(self.jobs.history_of(self.task_dir), [], "导入没成：不排")
        self.assertFalse(self.jobs._held_for_import(self.info.task_id))
        self.jobs.begin_import(self.info.task_id, 30)
        self.jobs.end_import(self.info, OWNER, True)
        self.assertEqual([job["trigger"] for job in self.jobs.history_of(self.task_dir)],
                         ["auto"])
        self.assertEqual(wait_done(self.jobs, self.task_dir)["state"], "done")

    def test_ending_an_import_never_raises_and_lets_the_hold_go(self):
        make_library(self.db)
        self.jobs.begin_import(self.info.task_id, 30)
        with mock.patch.object(library_compaction, "owner_db_path",
                               side_effect=OSError("no disk")):
            self.jobs.end_import(self.info, OWNER, True)  # 不抛
        self.assertFalse(self.jobs._held_for_import(self.info.task_id))
        self.assertEqual(self.jobs.history_of(self.task_dir), [])

    def test_two_imports_of_one_task_hold_it_until_both_are_over(self):
        task_id = self.info.task_id
        self.jobs.begin_import(task_id, 30)
        self.jobs.begin_import(task_id, 30)
        self.jobs.release(task_id)
        self.assertTrue(self.jobs._held_for_import(task_id), "还有一次导入在做")
        self.jobs.release(task_id)
        self.assertFalse(self.jobs._held_for_import(task_id))
        self.jobs.release(task_id)  # 多放一次也不会变成负数
        self.assertFalse(self.jobs._held_for_import(task_id))


class StandAsideWiringTests(WiringBase):
    def test_a_queued_job_stops_at_once_when_asked_to_stand_aside_and_never_starts(self):
        make_library(self.db)
        before = file_hash(self.db)
        with mock.patch.object(LibraryCompactionJobs, "_ensure_thread", no_worker):
            self.schedule_manual()
            started = time.monotonic()
            self.assertTrue(self.jobs.stand_aside(self.task_dir, 30))
            self.assertLess(time.monotonic() - started, 1.0, "还没轮到的作业不用等")
        status = self.jobs.status(self.task_dir)
        self.assertEqual((status["state"], status["error"]["code"]),
                         ("interrupted", "delete_requested"))
        self.jobs._ensure_thread()  # 后台线程现在才启动：那个作业不会再跑
        time.sleep(0.5)
        self.assertEqual(file_hash(self.db), before, "库一个字节没动")
        self.assertFalse(backup_path(self.db).exists(), "原件也没留")
        self.schedule_manual()
        self.assertEqual(wait_done(self.jobs, self.task_dir)["state"], "done",
                         "之后新排的作业照常做")

    def test_a_job_asked_to_stand_aside_is_not_started_even_if_the_worker_picks_it_up(self):
        # 后台线程刚从队里取出它、还没开始的那一瞬间被请开：开跑前那一步也会发现。
        make_library(self.db)
        before = file_hash(self.db)
        with mock.patch.object(LibraryCompactionJobs, "_ensure_thread", no_worker):
            self.schedule_manual()
            record = self.jobs.history_of(self.task_dir)[-1]
            self.assertTrue(self.jobs.stand_aside(self.task_dir, 30))
        self.jobs._run(record)
        status = self.jobs.status(self.task_dir)
        self.assertEqual((status["state"], status["error"]["code"]),
                         ("interrupted", "delete_requested"))
        self.assertEqual(file_hash(self.db), before, "库一个字节没动")
        self.assertFalse(backup_path(self.db).exists(), "原件也没留")


class UnfinishedImportTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="rf_compaction_wiring_jobs_")
        self.addCleanup(self._tmp.cleanup)
        self.task_dir = Path(self._tmp.name) / "task"
        self.jobs = ImportJobs()
        self.addCleanup(self.jobs.wait_until_idle, 60)

    def running_import(self, task_dir) -> threading.Event:
        gate = threading.Event()

        def work(running):
            gate.wait(60)
            return {"staged": 0, "batch_id": "wiring"}

        record = jobs_mod.new_record("wiring", {"user_id": 7}, progress_id=None, batch=False,
                                     hold_for_replacement=False)
        self.jobs.start(Path(task_dir), record, work)
        return gate

    def test_unfinished_for_sees_the_running_import_of_this_folder_only(self):
        gate = self.running_import(self.task_dir)
        try:
            self.assertTrue(self.jobs.unfinished_for(self.task_dir))
            self.assertTrue(self.jobs.unfinished_for(str(self.task_dir)))
            self.assertFalse(self.jobs.unfinished_for(self.task_dir / "another-task"),
                             "别的任务的不算")
        finally:
            gate.set()
        self.assertTrue(self.jobs.wait_until_idle(60))
        self.assertFalse(self.jobs.unfinished_for(self.task_dir), "导入做完了就不算")

    def test_capitalisation_and_slashes_do_not_matter(self):
        gate = self.running_import(self.task_dir)
        try:
            spelled = str(self.task_dir).upper().replace("\\", "/")
            self.assertTrue(self.jobs.unfinished_for(self.task_dir))
            # POSIX paths that differ in case can name distinct tasks.
            same_path = os.path.normcase(spelled) == os.path.normcase(str(self.task_dir))
            self.assertEqual(self.jobs.unfinished_for(spelled), same_path)
        finally:
            gate.set()
        self.assertTrue(self.jobs.wait_until_idle(60))

    def test_an_interrupted_import_is_not_unfinished(self):
        gate = self.running_import(self.task_dir)
        self.jobs.forget_task(self.task_dir)
        try:
            self.assertFalse(self.jobs.unfinished_for(self.task_dir),
                             "任务删了、导入标成中断：不挡作业")
        finally:
            gate.set()
        self.assertTrue(self.jobs.wait_until_idle(60))


class WiringHttpTests(unittest.TestCase):
    """真实 HTTP：进度接口、两种导入、删除任务、和后台导入错开。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.users = {}

    @classmethod
    def tearDownClass(cls):
        main_mod.library_compaction_jobs.wait_until_idle(120)
        main_mod.import_jobs.wait_until_idle(120)
        cls.client.__exit__(None, None, None)

    @classmethod
    def _user(cls, name: str) -> dict:
        if name not in cls.users:
            user = auth_mod.create_user(f"wire-{name}-{uuid.uuid4().hex[:6]}@example.test",
                                        "Wiring-Compaction-2026")
            cls.users[name] = {
                "user": user,
                "headers": {"Authorization": "Bearer "
                            + auth_mod.create_access_token(user["id"], user["username"])},
            }
        return cls.users[name]

    def setUp(self):
        switch_on(self)
        self.jobs = main_mod.library_compaction_jobs
        self.owner = self._user("own-" + uuid.uuid4().hex[:6])
        created = self.client.post("/api/tasks",
                                   json={"name": "wire-" + uuid.uuid4().hex[:8]},
                                   headers=self.owner["headers"])
        self.assertEqual(created.status_code, 201, created.text)
        self.task_id = created.json()["task_id"]
        self.info = tasks_mod.find_task(self.task_id, main_mod.DATA_DIR)
        slug = slugify_screener(self.owner["user"]["username"])
        self.db = self.info.dir / f"{slug}.db"
        self.base = f"/api/tasks/{self.task_id}/library-compaction"
        self.runtime = main_mod.app.state.review_imports

    def progress(self) -> dict:
        response = self.client.get(f"/api/tasks/{self.task_id}/progress",
                                   headers=self.owner["headers"])
        self.assertEqual(response.status_code, 200, response.text[:300])
        return response.json()

    def start_job(self) -> None:
        response = self.client.post(self.base, headers=self.owner["headers"])
        self.assertEqual(response.status_code, 200, response.text)

    def upload(self, items, *, background_way=None):
        batch = len(items) > 1
        route = "/import-batch" if batch else "/import"
        field = "files" if batch else "file"
        data = {"job_id": str(uuid.uuid4())}
        if background_way is not None:
            data["in_background"] = "true" if background_way else "false"
        return self.client.post(f"/api/tasks/{self.task_id}{route}",
                                headers=self.owner["headers"], data=data,
                                files=[(field, (name, content, "text/plain"))
                                       for name, content in items])

    def articles(self) -> list:
        response = self.client.get(f"/api/tasks/{self.task_id}/articles",
                                   headers=self.owner["headers"])
        self.assertEqual(response.status_code, 200, response.text[:300])
        return response.json()["articles"]

    def settled(self, job_id: str) -> dict:
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            response = self.client.get(f"/api/tasks/{self.task_id}/import-jobs/{job_id}",
                                       headers=self.owner["headers"])
            self.assertEqual(response.status_code, 200, response.text)
            state = response.json()
            if state["status"] not in UNFINISHED:
                return state
            time.sleep(0.05)
        self.fail(f"import {job_id} did not settle")

    def watch_the_import_write(self, marks: dict) -> mock.patch:
        """记下导入开始写库的时刻（压缩本体那边记它跑完的时刻）。"""
        real_process = self.runtime.process

        def process(*args, **kwargs):
            marks["import_started"] = time.monotonic()
            return real_process(*args, **kwargs)

        return mock.patch.object(self.runtime, "process", process)

    # -- 打开任务 ---------------------------------------------------------
    def test_reading_the_progress_schedules_one_job_for_the_task(self):
        make_library(self.db)
        for _ in range(3):
            self.progress()
        self.assertEqual([job["trigger"] for job in self.jobs.history_of(self.info.dir)],
                         ["auto"])
        self.assertEqual(wait_done(self.jobs, self.info.dir)["state"], "done")
        self.assertGreater(blank_count(self.db), 0)
        self.progress()
        self.assertEqual(len(self.jobs.history_of(self.info.dir)), 1)

    def test_reading_the_progress_of_a_task_without_records_just_checks(self):
        self.progress()
        self.assertEqual(wait_done(self.jobs, self.info.dir)["state"], "nothing_to_do")

    def test_reading_the_progress_with_the_switch_off_schedules_nothing(self):
        make_library(self.db)
        with mock.patch.object(runtime_switches, "COMPACT_LIBRARY_ON_OPEN", False):
            self.progress()
            refused = self.client.get(self.base, headers=self.owner["headers"])
            self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(self.jobs.history_of(self.info.dir), [])
        self.assertGreater(filled_count(self.db), 0, "库里的内容原样留着")

    def test_reading_the_progress_again_after_the_gap_checks_the_task_again(self):
        make_library(self.db)
        self.progress()
        self.assertEqual(wait_done(self.jobs, self.info.dir)["state"], "done")
        with mock.patch.object(library_compaction, "OPEN_GAP_SECONDS", 0.0):
            self.progress()
        status = wait_done(self.jobs, self.info.dir)
        self.assertEqual([job["trigger"] for job in self.jobs.history_of(self.info.dir)],
                         ["auto", "auto"])
        self.assertEqual(status["state"], "nothing_to_do")

    # -- 导入 -------------------------------------------------------------
    def test_a_sync_import_waits_for_the_running_job_and_a_new_job_follows_it(self):
        make_library(self.db)
        before = len(self.articles())
        marks = {}
        with mock.patch.object(source_record_compaction, "compact_source_records",
                               slow_compaction(1.5, marks=marks)), \
                self.watch_the_import_write(marks):
            self.start_job()
            wait_until(lambda: self.jobs.status(self.info.dir)["state"] == "running", 30,
                       "作业没开始")
            answer = self.upload([("wire.ris", ris("sync", 3))])
            self.assertEqual(answer.status_code, 200, answer.text)
        self.assertGreaterEqual(marks["import_started"], marks["compaction_end"],
                                "整理做完以后导入才开始写库")
        self.assertEqual(len(self.articles()), before + 3)
        self.assertTrue(self.jobs.wait_until_idle(120))
        history = self.jobs.history_of(self.info.dir)
        self.assertEqual([job["trigger"] for job in history], ["manual", "auto"],
                         "导入做完再排一个")
        self.assertEqual(history[-1]["state"], "nothing_to_do",
                         "刚导进来的记录在导入时就清干净了：没什么可做")
        self.assertEqual(filled_count(self.db),
                         history[0]["mismatched"] + history[0]["unbuildable"],
                         "库里只剩清不掉的那几条")

    def test_a_sync_import_is_refused_while_the_job_cannot_be_waited_out(self):
        make_library(self.db)
        before = len(self.articles())
        with mock.patch.object(source_record_compaction, "compact_source_records",
                               slow_compaction(3.0)), \
                mock.patch.object(review_imports_api, "SYNC_COMPACTION_WAIT_SECONDS", 0.3):
            self.start_job()
            wait_until(lambda: self.jobs.status(self.info.dir)["state"] == "running", 30,
                       "作业没开始")
            answer = self.upload([("wire.ris", ris("busy", 3))])
            self.assertEqual(answer.status_code, 409, answer.text)
            self.assertEqual(answer.json()["detail"], {
                "error_code": "library_compaction_in_progress",
                "message_key": "library_compaction_in_progress", "params": {}})
            self.assertFalse(self.jobs._held_for_import(self.task_id),
                             "被拒的导入扣住的那份放开了")
            self.assertEqual(len(self.articles()), before, "被拒的导入什么都不写")
        self.assertTrue(self.jobs.wait_until_idle(120))
        answer = self.upload([("wire.ris", ris("busy", 3))])
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertEqual(len(self.articles()), before + 3, "整理做完以后同一个文件导得进去")

    @unittest.skipUnless(runtime_switches.IMPORT_IN_BACKGROUND, "IMPORT_IN_BACKGROUND is off")
    def test_a_background_import_waits_for_the_running_job_and_a_new_job_follows_it(self):
        make_library(self.db)
        before = len(self.articles())
        marks = {}
        with mock.patch.object(source_record_compaction, "compact_source_records",
                               slow_compaction(1.5, marks=marks)), \
                self.watch_the_import_write(marks):
            self.start_job()
            wait_until(lambda: self.jobs.status(self.info.dir)["state"] == "running", 30,
                       "作业没开始")
            accepted = self.upload([("wire.ris", ris("background", 3))], background_way=True)
            self.assertEqual(accepted.status_code, 202, accepted.text)
            state = self.settled(accepted.json()["job_id"])
            self.assertEqual(state["status"], "done", state)
        self.assertGreaterEqual(marks["import_started"], marks["compaction_end"],
                                "整理做完以后导入才开始写库")
        self.assertEqual(len(self.articles()), before + 3)
        self.assertTrue(self.jobs.wait_until_idle(120))
        self.assertEqual([job["trigger"] for job in self.jobs.history_of(self.info.dir)],
                         ["manual", "auto"])

    def test_a_running_background_import_keeps_a_queued_job_waiting(self):
        make_library(self.db)
        gate = threading.Event()

        def work(running):
            gate.wait(120)
            return {"staged": 0, "batch_id": "wiring"}

        record = jobs_mod.new_record(self.task_id, {"user_id": self.owner["user"]["id"]},
                                     task_name="wiring", progress_id=None, batch=False,
                                     hold_for_replacement=False)
        main_mod.import_jobs.start(self.info.dir, record, work)
        try:
            self.start_job()
            time.sleep(0.5)
            self.assertEqual(self.jobs.status(self.info.dir)["state"], "queued",
                             "后台导入在做：作业不出队")
        finally:
            gate.set()
        self.assertTrue(main_mod.import_jobs.wait_until_idle(120))
        self.assertEqual(wait_done(self.jobs, self.info.dir)["state"], "done")

    # -- 删除任务 ---------------------------------------------------------
    def test_deleting_the_task_is_refused_while_the_job_will_not_stop(self):
        make_library(self.db)
        with mock.patch.object(source_record_compaction, "compact_source_records",
                               slow_compaction(3.0, obeys_the_gate=False)):
            self.start_job()
            wait_until(lambda: self.jobs.status(self.info.dir)["state"] == "running", 30,
                       "作业没开始")
            with mock.patch.object(main_mod.TaskLockMiddleware, "READ_DRAIN_TIMEOUT", 0.3):
                refused = self.client.delete(f"/api/tasks/{self.task_id}",
                                             headers=self.owner["headers"])
            self.assertEqual(refused.status_code, 409, refused.text)
            self.assertIn("任务库正在后台整理", refused.json()["detail"])
            self.assertIsNotNone(tasks_mod.find_task(self.task_id, main_mod.DATA_DIR),
                                 "任务原样保留")
        self.assertTrue(self.jobs.wait_until_idle(120))
        deleted = self.client.delete(f"/api/tasks/{self.task_id}", headers=self.owner["headers"])
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertIsNone(tasks_mod.find_task(self.task_id, main_mod.DATA_DIR))

    def test_a_delete_refused_for_another_reason_does_not_stop_the_tidying_job(self):
        make_library(self.db)
        with mock.patch.object(source_record_compaction, "compact_source_records",
                               slow_compaction(3.0)), \
                mock.patch.object(main_mod.TaskLockMiddleware, "inflight", return_value=2):
            self.start_job()
            wait_until(lambda: self.jobs.status(self.info.dir)["state"] == "running", 30,
                       "作业没开始")
            refused = self.client.delete(f"/api/tasks/{self.task_id}",
                                         headers=self.owner["headers"])
            self.assertEqual(refused.status_code, 409, refused.text)
            self.assertIn("个写请求未完成", refused.json()["detail"], "拒绝的原因是别的写请求")
            self.assertEqual(self.jobs.status(self.info.dir)["state"], "running",
                             "删除被拒了：整理没有被请开，照常做")
        self.assertEqual(wait_done(self.jobs, self.info.dir)["state"], "done")
        self.assertIsNotNone(tasks_mod.find_task(self.task_id, main_mod.DATA_DIR))

    def test_deleting_the_task_stops_a_running_job_and_forgets_it(self):
        make_library(self.db)
        with mock.patch.object(source_record_compaction, "compact_source_records",
                               slow_compaction(4.0)):
            self.start_job()
            wait_until(lambda: self.jobs.status(self.info.dir)["state"] == "running", 30,
                       "作业没开始")
            deleted = self.client.delete(f"/api/tasks/{self.task_id}",
                                         headers=self.owner["headers"])
            self.assertEqual(deleted.status_code, 200, deleted.text)
            status = self.jobs.status(self.info.dir)
        self.assertEqual(status["state"], "interrupted")
        self.assertFalse(self.info.dir.exists())

    def test_deleting_the_task_stops_a_queued_job_at_once(self):
        make_library(self.db)
        self.jobs.hold(self.task_id)  # 当作有一次导入在进行
        try:
            self.start_job()
            time.sleep(0.3)
            self.assertEqual(self.jobs.status(self.info.dir)["state"], "queued")
            deleted = self.client.delete(f"/api/tasks/{self.task_id}",
                                         headers=self.owner["headers"])
            self.assertEqual(deleted.status_code, 200, deleted.text)
            status = self.jobs.status(self.info.dir)
            self.assertEqual((status["state"], status["error"]["code"]),
                             ("interrupted", "delete_requested"))
        finally:
            self.jobs.release(self.task_id)
        self.assertFalse(self.info.dir.exists())


if __name__ == "__main__":
    unittest.main()
