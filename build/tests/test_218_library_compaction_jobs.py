# -*- coding: utf-8 -*-
"""任务库整理（压缩作业）的管理员：排一个后台作业、记状态和进度、两个接口。

走真实的库（``test_source_record_copies.build_library`` 的真实导入流水线建任务）和
产品自己的函数；接口用测试客户端（真实 HTTP）：

- 一条龙：留原件 → 一块一块清（进度「已处理」从 0 走到「要处理的条数」）→
  核对 → ``done``；两列清空、入口读回和压缩之前逐字段相同、原件在；
- 没有要处理的记录 → ``nothing_to_do``，不留原件、库一个字节不动；
- ``auto`` 超过条数阈值 → ``needs_manual``（库不变）；同样的库 ``manual`` 照做完；
- 原件留不成（剩余空间入口换成不够的数）→ ``failed``、库字节不变；
- 核对不过（把核对一步换成总回假的替身——真库上 ``quick_check`` 造不出损坏）→
  ``failed``、原因 ``integrity_check``、原件还在；
- 库被占着：第一次锁、第二次成 → ``done``；连着 6 次锁 → ``failed``、
  原因 ``library_busy``；
- 整理碎片：``auto`` + 库文件超过常量 → 跳过、文件大小不变、两列照样清空；
  ``auto`` + 没超过 → 整理、文件变小；``manual`` + 超过 → 照样整理；
- 做到一半 ``stand_aside`` → ``interrupted``、做完的块留着；再排一次 → ``done``、
  和一口气做完的库逐表逐行相同；
- 同一任务连着触发两次 → 第二次 409 ``library_compaction_in_progress``；
- 开关关着（单独关、总开关的算法各验一遍）→ 两个接口都 409
  ``library_compaction_disabled``、排不了队；
- 权限：非属主 ``POST`` → 403；能看见任务的人 ``GET`` 读到进度；看不见的人 403；
  不存在的任务 404；
- 「有导入在做」→ 作业不出队；判断回假以后出队；
- 进度回调：每块一次、数是累计的；回调抛错不影响作业；不传 ``progress`` 与传的
  结果逐项相同；进度和接口的回答里没有文献内容；
- 两句句子在词典里、十种语言 + 阿拉伯语都全（照 server_message_keys.test.cjs）。

运行：``pytest build/tests/test_218_library_compaction_jobs.py -q``。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_slimjob_jobs_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from test_source_record_copies import build_library, differences, stored_columns  # noqa: E402
from test_218_source_record_compaction import dump_all  # noqa: E402

from coscreen import meta_notes  # noqa: E402
from coscreen import review_imports as store  # noqa: E402
from coscreen import review_workflow as workflow  # noqa: E402
from coscreen import runtime_switches  # noqa: E402
from coscreen import source_record_compaction  # noqa: E402
from coscreen.source_record_backup import backup_path, kept_note  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import library_compaction  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend.library_compaction import LibraryCompactionJobs  # noqa: E402


def tearDownModule():
    _FIXTURE.cleanup()


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dir_files(task_dir: Path) -> dict:
    return {entry.name: entry.stat().st_size for entry in task_dir.iterdir()
            if entry.is_file()}


def blank_count(db: Path) -> int:
    with closing(workflow.connect(db, read_only=True)) as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM workflow_source_records "
            "WHERE state='active' AND article_json='' AND original_json=''").fetchone()[0]


def filled_count(db: Path) -> int:
    with closing(workflow.connect(db, read_only=True)) as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM workflow_source_records "
            "WHERE state='active' AND (article_json<>'' OR original_json<>'')").fetchone()[0]


def make_library(db: Path) -> Path:
    """真实流水线建一间「有活干」的任务库（导三批、裁决过、约 50 条记录）。"""
    db.parent.mkdir(parents=True, exist_ok=True)
    build_library(db, fillers=8)
    return db


def make_empty_library(db: Path) -> Path:
    db.parent.mkdir(parents=True, exist_ok=True)
    from coscreen import db as db_mod
    from coscreen import review_imports as imports_mod
    db_mod.init_db(str(db))
    imports_mod.migrate(db)
    return db


def copy_of(db: Path, name: str) -> Path:
    target = db.parent.parent / name / db.name
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(db, target)
    return target


def wait_done(jobs: LibraryCompactionJobs, task_dir, timeout: float = 60.0) -> dict:
    jobs.wait_until_idle(timeout)
    status = jobs.status(task_dir)
    assert status["state"] not in ("queued", "running"), status
    return status


def switch_on(test_case) -> None:
    """测试套件里这个开关默认是关的（conftest）；这个文件专门测整理作业，逐条打开。"""
    patcher = mock.patch.object(runtime_switches, "COMPACT_LIBRARY_ON_OPEN", True)
    patcher.start()
    test_case.addCleanup(patcher.stop)


class JobBase(unittest.TestCase):
    """每条测试各用各的临时目录和管理员（互不串台）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.task_dir = Path(self._tmp.name) / "task"
        self.jobs = LibraryCompactionJobs(compact_chunk_size=7)
        switch_on(self)

    def fresh_manager(self, **kwargs) -> LibraryCompactionJobs:
        return LibraryCompactionJobs(compact_chunk_size=7, **kwargs)


class PipelineTests(JobBase):
    def test_full_pipeline_marks_backs_up_clears_and_verifies(self):
        db = make_library(self.task_dir / "owner.db")
        pre_size = db.stat().st_size
        with closing(workflow.connect(db, read_only=True)) as conn:
            stored = stored_columns(conn)
        total = filled_count(db)
        record = self.jobs.schedule(self.task_dir, db_path=db, task_id="t1",
                                    trigger="manual")
        self.assertEqual(record["state"], "queued")
        self.assertEqual(record["records_done"], 0)
        status = wait_done(self.jobs, self.task_dir)
        self.assertEqual(status["state"], "done")
        self.assertIsNone(status["error"])
        self.assertEqual(status["trigger"], "manual")
        self.assertEqual(status["records_total"], total)
        self.assertEqual(status["records_done"], total)
        self.assertGreater(status["cleared_article_json"], 0)
        self.assertGreater(status["cleared_original_json"], 0)
        self.assertTrue(status["backup_kept"])
        self.assertEqual(status["vacuum"]["done"], True)
        # 两列清空（对不上留原样的记录除外）；入口读回和压缩之前逐字段相同。
        self.assertGreater(blank_count(db), 0)
        self.assertEqual(blank_count(db), status["cleared_original_json"])
        with closing(workflow.connect(db, read_only=True)) as conn:
            self.assertEqual([], differences(store.record_copies(conn), stored))
        # 原件在、大小和压缩之前的库相同；库被整理过（变小）。
        kept = backup_path(db)
        self.assertTrue(kept.is_file())
        self.assertEqual(kept.stat().st_size, pre_size)
        self.assertLess(db.stat().st_size, pre_size)
        # meta 的格式标记也写上了。
        with closing(workflow.connect(db, read_only=True)) as conn:
            self.assertEqual(3, conn.execute(
                "SELECT CAST(value AS INTEGER) FROM meta "
                "WHERE key='source_record_min_reader'").fetchone()[0])

    def test_nothing_to_do_touches_nothing(self):
        db = make_empty_library(self.task_dir / "owner.db")
        before_hash = file_hash(db)
        before_names = sorted(name for name in dir_files(self.task_dir)
                              if not name.endswith(("-wal", "-shm")))
        record = self.jobs.schedule(self.task_dir, db_path=db, task_id="t1",
                                    trigger="manual")
        self.assertEqual(record["state"], "queued")
        status = wait_done(self.jobs, self.task_dir)
        self.assertEqual(status["state"], "nothing_to_do")
        self.assertIsNone(status["phase"])
        self.assertEqual(status["records_total"], 0)
        self.assertFalse(status["backup_kept"])
        # 库一个字节没变；任务目录里没有多出文件（没有原件、没有碎片整理；
        # 只读打开 WAL 库时 sqlite 会建临时的 -wal/-shm，不算多出的文件）。
        self.assertEqual(file_hash(db), before_hash)
        after_names = sorted(name for name in dir_files(self.task_dir)
                             if not name.endswith(("-wal", "-shm")))
        self.assertEqual(after_names, before_names)
        self.assertFalse(backup_path(db).exists())

    def test_auto_over_record_limit_needs_manual_but_manual_goes(self):
        db = make_library(self.task_dir / "owner.db")
        before_hash = file_hash(db)
        record = self.jobs.schedule(self.task_dir, db_path=db, task_id="t1",
                                    trigger="auto", auto_limit=2)
        self.assertEqual(record["state"], "queued")
        status = wait_done(self.jobs, self.task_dir)
        self.assertEqual(status["state"], "needs_manual")
        self.assertGreater(status["records_total"], 2)
        self.assertFalse(status["backup_kept"])
        self.assertEqual(file_hash(db), before_hash)
        self.assertFalse(backup_path(db).exists())
        self.assertEqual(filled_count(db), status["records_total"])
        # 同样的库 manual → 照做完。
        record = self.jobs.schedule(self.task_dir, db_path=db, task_id="t1",
                                    trigger="manual")
        self.assertIsNotNone(record)
        status = wait_done(self.jobs, self.task_dir)
        self.assertEqual(status["state"], "done")
        self.assertEqual(blank_count(db), status["cleared_original_json"])


class BackupFailureTests(JobBase):
    def test_backup_failure_fails_the_job_without_touching_the_library(self):
        db = make_library(self.task_dir / "owner.db")
        before_hash = file_hash(db)
        before_names = sorted(name for name in dir_files(self.task_dir)
                              if not name.endswith(("-wal", "-shm")))
        jobs = self.fresh_manager(backup_free=lambda: 1)
        record = jobs.schedule(self.task_dir, db_path=db, task_id="t1", trigger="manual")
        self.assertIsNotNone(record)
        status = wait_done(jobs, self.task_dir)
        self.assertEqual(status["state"], "failed")
        self.assertEqual(status["error"]["code"], "insufficient_disk_space")
        self.assertFalse(status["backup_kept"])
        self.assertEqual(status["records_done"], 0, "没有压缩")
        self.assertEqual(blank_count(db), 0)
        self.assertEqual(file_hash(db), before_hash)
        after_names = sorted(name for name in dir_files(self.task_dir)
                             if not name.endswith(("-wal", "-shm")))
        self.assertEqual(after_names, before_names, "没有多出文件（原件也没留）")


class CompactionSpaceShortTests(JobBase):
    def test_backup_space_enough_but_compaction_space_short_fails_without_notes(self):
        db = make_library(self.task_dir / "owner.db")
        before_hash = file_hash(db)
        # 留原件那一步的剩余空间够（backup_free 给个大的），压缩那一步不够
        # （压缩本体的剩余空间入口换成 1）：压缩什么都没做成，作业不许记成完成。
        jobs = self.fresh_manager(backup_free=lambda: 1 << 40)

        def short_free(_db_path):
            return 1

        with mock.patch.object(source_record_compaction, "_free_bytes", short_free):
            record = jobs.schedule(self.task_dir, db_path=db, task_id="t1",
                                   trigger="manual")
            self.assertIsNotNone(record)
            status = wait_done(jobs, self.task_dir)
        self.assertEqual(status["state"], "failed")
        self.assertEqual(status["error"]["code"], "insufficient_disk_space", "原因照抄")
        self.assertEqual(status["records_done"], 0)
        self.assertTrue(status["backup_kept"], "原件是留成了的")
        self.assertTrue(backup_path(db).is_file())
        # 不写「整理到哪一刻」、不写残留；「原件留着」那一笔也没写（还没压缩成功）。
        self.assertEqual(meta_notes.read_notes(db, library_compaction._THROUGH_KEY,
                                               library_compaction._RESIDUE_KEY),
                         {library_compaction._THROUGH_KEY: None,
                          library_compaction._RESIDUE_KEY: None})
        self.assertIsNone(kept_note(db))
        self.assertEqual(file_hash(db), before_hash, "库一个字节没动")
        # 空间回来了：再排一次会真的整理（不会从此「没事可做」）。
        record = jobs.schedule(self.task_dir, db_path=db, task_id="t1", trigger="manual")
        self.assertIsNotNone(record)
        status = wait_done(jobs, self.task_dir)
        self.assertEqual(status["state"], "done")
        self.assertGreater(blank_count(db), 0, "真的清了")


class HashPathTests(JobBase):
    def test_a_hash_in_the_task_dir_does_not_hide_the_work(self):
        # 任务库路径里有 #：裸拼的只读 URI 按「片段」截断，打开的是别的路径，
        # 检查数出 0 条、整理静默停摆。按 URI 规矩编码之后必须照常整理。
        task_dir = Path(self._tmp.name) / "data #1" / "task"
        db = make_library(task_dir / "owner.db")
        before_hash = file_hash(db)
        record = self.jobs.schedule(task_dir, db_path=db, task_id="t-hash",
                                    trigger="manual")
        self.assertIsNotNone(record)
        status = wait_done(self.jobs, task_dir)
        self.assertEqual(status["state"], "done")
        self.assertGreater(status["records_total"], 0)
        self.assertEqual(status["records_done"], status["records_total"])
        self.assertGreater(blank_count(db), 0, "真的清了")
        self.assertNotEqual(file_hash(db), before_hash)
        # 「整理到哪一刻」「残留」也照记（只读的查、记账的写，三处都要过 URI 这关）。
        notes = meta_notes.read_notes(db, library_compaction._THROUGH_KEY,
                                      library_compaction._RESIDUE_KEY)
        self.assertIsNotNone(notes[library_compaction._RESIDUE_KEY],
                             "整理到哪一刻、清不掉的残留都记上了")


class IntegrityTests(JobBase):
    def test_failed_quick_check_fails_with_the_backup_kept(self):
        db = make_library(self.task_dir / "owner.db")
        record = self.jobs.schedule(self.task_dir, db_path=db, task_id="t1",
                                    trigger="manual")
        self.assertIsNotNone(record)
        with mock.patch.object(LibraryCompactionJobs, "_quick_check",
                               lambda self, db_path: "freelist corruption"):
            status = wait_done(self.jobs, self.task_dir)
        self.assertEqual(status["state"], "failed")
        self.assertEqual(status["error"]["code"], "integrity_check")
        self.assertEqual(status["error"]["detail"], "freelist corruption")
        self.assertTrue(status["backup_kept"])
        self.assertTrue(backup_path(db).exists(), "原件留着")


class LockedTests(JobBase):
    def _flaky(self, locked_calls: int):
        real = source_record_compaction.compact_source_records
        calls = []

        def fake(db_path, **kwargs):
            calls.append(1)
            if len(calls) <= locked_calls:
                raise sqlite3.OperationalError("database is locked")
            return real(db_path, **kwargs)

        return fake, calls

    def test_one_locked_attempt_then_done(self):
        db = make_library(self.task_dir / "owner.db")
        fake, calls = self._flaky(locked_calls=1)
        with mock.patch.object(source_record_compaction, "compact_source_records", fake), \
                mock.patch.object(library_compaction, "_BUSY_WAIT_SECONDS", 0.01):
            self.jobs.schedule(self.task_dir, db_path=db, task_id="t1", trigger="manual")
            status = wait_done(self.jobs, self.task_dir)
        self.assertEqual(status["state"], "done")
        self.assertEqual(len(calls), 2, "第一次锁了，第二次接着做")
        self.assertEqual(status["records_done"], status["records_total"])

    def test_six_locked_attempts_fail_with_library_busy(self):
        db = make_library(self.task_dir / "owner.db")
        fake, calls = self._flaky(locked_calls=10 ** 6)
        with mock.patch.object(source_record_compaction, "compact_source_records", fake), \
                mock.patch.object(library_compaction, "_BUSY_WAIT_SECONDS", 0.01):
            self.jobs.schedule(self.task_dir, db_path=db, task_id="t1", trigger="manual")
            status = wait_done(self.jobs, self.task_dir)
        self.assertEqual(status["state"], "failed")
        self.assertEqual(status["error"]["code"], "library_busy")
        self.assertEqual(len(calls), 6, "连着 6 次都锁着才放弃")


class VacuumGateTests(JobBase):
    def test_auto_over_file_size_skips_vacuum_but_still_clears(self):
        db = make_library(self.task_dir / "owner.db")
        pre_size = db.stat().st_size
        with mock.patch.object(library_compaction, "AUTO_VACUUM_BYTES", 1):
            self.jobs.schedule(self.task_dir, db_path=db, task_id="t1", trigger="auto")
            status = wait_done(self.jobs, self.task_dir)
        self.assertEqual(status["state"], "done")
        self.assertEqual(status["vacuum"]["done"], False)
        self.assertEqual(status["vacuum"]["note"], "skipped_by_caller")
        self.assertEqual(db.stat().st_size, pre_size, "没整理碎片：文件大小不变")
        self.assertGreater(blank_count(db), 0, "两列照样清空")
        self.assertEqual(blank_count(db), status["cleared_original_json"])

    def test_auto_under_file_size_vacuums_and_shrinks(self):
        db = make_library(self.task_dir / "owner.db")
        pre_size = db.stat().st_size
        with mock.patch.object(library_compaction, "AUTO_VACUUM_BYTES", 10 ** 12):
            self.jobs.schedule(self.task_dir, db_path=db, task_id="t1", trigger="auto")
            status = wait_done(self.jobs, self.task_dir)
        self.assertEqual(status["state"], "done")
        self.assertEqual(status["vacuum"]["done"], True)
        self.assertLess(db.stat().st_size, pre_size, "整理了碎片：文件变小")

    def test_manual_over_file_size_still_vacuums(self):
        db = make_library(self.task_dir / "owner.db")
        with mock.patch.object(library_compaction, "AUTO_VACUUM_BYTES", 1):
            self.jobs.schedule(self.task_dir, db_path=db, task_id="t1", trigger="manual")
            status = wait_done(self.jobs, self.task_dir)
        self.assertEqual(status["state"], "done")
        self.assertEqual(status["vacuum"]["done"], True, "手动触发照样整理")
        self.assertEqual(status["vacuum"]["note"], None)


class StandAsideTests(JobBase):
    def test_stand_aside_interrupts_between_chunks_and_rerun_finishes(self):
        db = make_library(self.task_dir / "owner.db")
        total = filled_count(db)
        # Keep the actual compactor at the second committed chunk while the
        # caller requests interruption. A fast worker can outrun a polling loop.
        compact = source_record_compaction.compact_source_records
        reached, resume = threading.Event(), threading.Event()

        def with_checkpoint(db_path, *, progress, **kwargs):
            def checkpoint(counts):
                progress(counts)
                if counts["records_done"] == 14:
                    reached.set()
                    resume.wait(timeout=30)

            return compact(db_path, progress=checkpoint, **kwargs)

        with mock.patch.object(source_record_compaction, "compact_source_records", with_checkpoint):
            record = self.jobs.schedule(self.task_dir, db_path=db, task_id="t1",
                                        trigger="manual")
            self.assertIsNotNone(record)
            try:
                self.assertTrue(reached.wait(timeout=30), "未到达第二块提交点")
                self.assertEqual(self.jobs.status(self.task_dir)["records_done"], 14)
                self.assertFalse(self.jobs.stand_aside(self.task_dir, timeout=0))
            finally:
                resume.set()
        self.assertTrue(self.jobs.stand_aside(self.task_dir, timeout=30),
                        "作业在块与块之间停了")
        status = self.jobs.status(self.task_dir)
        self.assertEqual(status["state"], "interrupted")
        self.assertGreater(status["records_done"], 0, "做完的块留着")
        self.assertLess(status["records_done"], total, "没做完就停了")
        self.assertGreater(blank_count(db), 0)
        # 同一个库再排一次：做完，最终结果和一口气做完的逐表逐行相同。
        one_pass = copy_of(db, "one-pass")
        source_record_compaction.compact_source_records(one_pass, chunk_size=7)
        done = self.jobs.schedule(self.task_dir, db_path=db, task_id="t1",
                                  trigger="manual")
        self.assertIsNotNone(done)
        status = wait_done(self.jobs, self.task_dir)
        self.assertEqual(status["state"], "done")
        # 管理员比压缩本体多做的事只有记账：原件留着（什么时候删）、整理到哪一刻、
        # 清不掉的还剩几条。库里其余的内容和一口气做完的逐表逐行相同。
        self.assertEqual(kept_note(db), "kept")
        with closing(sqlite3.connect(db)) as conn:
            conn.execute("DELETE FROM meta WHERE key IN (?,?,?)",
                         (library_compaction._THROUGH_KEY, library_compaction._RESIDUE_KEY,
                          "source_record_backup"))
            conn.commit()
        self.assertEqual(dump_all(one_pass), dump_all(db))

    def test_forget_task_marks_a_running_job_interrupted(self):
        db = make_library(self.task_dir / "owner.db")

        def slow(db_path, *, record_gate=None, **kwargs):
            # 假压缩：隔一小会儿叫一次让路的钩子。有人请它让路时钩子抛停。
            for _ in range(80):
                if record_gate is not None:
                    record_gate("x")
                time.sleep(0.05)
            return {"records_examined": 0}

        record = self.jobs.schedule(self.task_dir, db_path=db, task_id="t1",
                                    trigger="manual")
        self.assertIsNotNone(record)
        with mock.patch.object(source_record_compaction, "compact_source_records", slow):
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if self.jobs.status(self.task_dir)["state"] == "running":
                    break
                time.sleep(0.005)
            self.jobs.forget_task(self.task_dir)
            self.assertTrue(self.jobs.stand_aside(self.task_dir, timeout=30))
        status = self.jobs.status(self.task_dir)
        self.assertEqual(status["state"], "interrupted",
                         "正在做的由块与块之间的检查发现并停下")

    def test_forget_task_marks_a_queued_job_interrupted_without_running_it(self):
        db = make_library(self.task_dir / "owner.db")
        ran = []

        def spying(db_path, **kwargs):
            ran.append(1)
            return source_record_compaction.compact_source_records(db_path, **kwargs)

        # 后台线程不启动：作业永远停在排队里，删除那一下直接把它标停。
        with mock.patch.object(LibraryCompactionJobs, "_ensure_thread",
                               lambda self: None), \
                mock.patch.object(source_record_compaction, "compact_source_records",
                                  spying):
            record = self.jobs.schedule(self.task_dir, db_path=db, task_id="t1",
                                        trigger="manual")
            self.assertIsNotNone(record)
            self.assertEqual(self.jobs.status(self.task_dir)["state"], "queued")
            self.jobs.forget_task(self.task_dir)
            self.assertEqual(self.jobs.status(self.task_dir)["state"], "interrupted")
            self.assertEqual(self.jobs.status(self.task_dir)["error"]["code"],
                             "task_deleted")
            time.sleep(0.2)
        self.assertEqual(ran, [], "排队的作业被标停了：压缩本体一次都没跑")


class DoubleTriggerTests(JobBase):
    def test_second_schedule_for_the_same_task_is_refused(self):
        db = make_library(self.task_dir / "owner.db")
        first = self.jobs.schedule(self.task_dir, db_path=db, task_id="t1",
                                   trigger="manual")
        self.assertIsNotNone(first)
        second = self.jobs.schedule(self.task_dir, db_path=db, task_id="t1",
                                    trigger="manual")
        self.assertIsNone(second, "同一个任务同时最多一个作业")
        self.assertEqual(len(self.jobs.history_of(self.task_dir)), 1, "作业表里只有一个")
        wait_done(self.jobs, self.task_dir)


class SwitchTests(JobBase):
    def test_switch_off_schedule_does_nothing(self):
        db = make_library(self.task_dir / "owner.db")
        before_hash = file_hash(db)
        with mock.patch.object(runtime_switches, "COMPACT_LIBRARY_ON_OPEN", False):
            self.assertIsNone(self.jobs.schedule(self.task_dir, db_path=db,
                                                 task_id="t1", trigger="manual"))
            self.assertFalse(self.jobs.busy(self.task_dir))
        self.assertEqual(file_hash(db), before_hash)

    def test_master_switch_also_disables_the_switch(self):
        with mock.patch.dict(os.environ, {"REVIEWFLOW_FAST_PATHS": "off"}):
            self.assertFalse(runtime_switches._switch("COMPACT_LIBRARY_ON_OPEN"),
                             "总开关关掉时这个开关也关")


class BusyCheckTests(JobBase):
    def test_busy_import_holds_the_job_back_until_it_clears(self):
        db = make_library(self.task_dir / "owner.db")
        hold = {"busy": True}
        jobs = LibraryCompactionJobs(compact_chunk_size=7,
                                     busy_check=lambda task_dir: hold["busy"])
        record = jobs.schedule(self.task_dir, db_path=db, task_id="t1", trigger="manual")
        self.assertIsNotNone(record)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and jobs.status(
                self.task_dir)["state"] == "queued":
            time.sleep(0.02)
        self.assertEqual(jobs.status(self.task_dir)["state"], "queued",
                         "有导入在做：作业先不出队")
        hold["busy"] = False
        status = wait_done(jobs, self.task_dir)
        self.assertEqual(status["state"], "done")


class ProgressCallbackTests(JobBase):
    @staticmethod
    def _stable(result: dict) -> dict:
        """结果里去掉每次运行都不同的两个数（耗时、当时的磁盘剩余）。"""
        stable = dict(result)
        stable.pop("elapsed_seconds", None)
        stable.pop("free_bytes", None)
        if isinstance(stable.get("vacuum"), dict):
            stable["vacuum"] = {k: v for k, v in stable["vacuum"].items()
                                if k != "free_bytes"}
        return stable

    def test_progress_called_once_per_chunk_with_cumulative_counts(self):
        db = make_library(self.task_dir / "owner.db")
        total = filled_count(db)
        calls = []
        record = self.jobs.schedule(self.task_dir, db_path=db, task_id="t1",
                                    trigger="manual")
        self.assertIsNotNone(record)
        real = source_record_compaction.compact_source_records

        def collecting(db_path, **kwargs):
            progress = kwargs.get("progress")

            def wrapped(counts):
                calls.append(dict(counts))
                progress(counts)

            return real(db_path, progress=wrapped,
                        **{k: v for k, v in kwargs.items() if k != "progress"})

        with mock.patch.object(source_record_compaction, "compact_source_records",
                               collecting):
            status = wait_done(self.jobs, self.task_dir)
        self.assertEqual(status["state"], "done")
        self.assertGreater(len(calls), 1, "每块之后调一次")
        for earlier, later in zip(calls, calls[1:]):
            self.assertLess(earlier["records_done"], later["records_done"], "累计数")
        self.assertEqual(calls[-1]["records_done"], total)
        for counts in calls:
            self.assertEqual(sorted(counts), sorted(("records_done",
                                                     "cleared_article_json",
                                                     "cleared_original_json")))

    def test_raising_callback_does_not_affect_the_job(self):
        db = make_library(self.task_dir / "owner.db")
        db2 = copy_of(db, "callback")
        result_plain = self._stable(
            source_record_compaction.compact_source_records(db))
        explosions = {"n": 0}

        def exploding(counts):
            explosions["n"] += 1
            raise RuntimeError("callback exploded")

        result_with = self._stable(source_record_compaction.compact_source_records(
            db2, progress=exploding))
        self.assertEqual(result_with, result_plain, "回调炸了作业照常做完")
        self.assertGreater(explosions["n"], 0, "夹具前提：回调真的被调过")

    def test_without_progress_the_result_matches_the_plain_call(self):
        db = make_library(self.task_dir / "owner.db")
        db2 = copy_of(db, "no-progress")
        result_plain = self._stable(
            source_record_compaction.compact_source_records(db))
        seen = []
        result_with = self._stable(source_record_compaction.compact_source_records(
            db2, progress=seen.append))
        self.assertEqual(result_with, result_plain)
        self.assertEqual(len(seen), result_with["chunks"], "每块一次")


class NoContentTests(JobBase):
    def test_progress_and_status_carry_no_library_content(self):
        db = make_library(self.task_dir / "owner.db")
        fragments = ("Synthetic report", "10.9999", "Doe", "Journal of Synthetic")
        seen = []
        record = self.jobs.schedule(self.task_dir, db_path=db, task_id="t1",
                                    trigger="manual")
        self.assertIsNotNone(record)
        real = source_record_compaction.compact_source_records

        def wrapped(db_path, **kwargs):
            progress = kwargs.get("progress")

            def spying(counts):
                seen.append(dict(counts))
                progress(counts)

            return real(db_path, progress=spying,
                        **{k: v for k, v in kwargs.items() if k != "progress"})

        with mock.patch.object(source_record_compaction, "compact_source_records",
                               wrapped):
            status = wait_done(self.jobs, self.task_dir)
        self.assertEqual(status["state"], "done")
        for blob in (json.dumps(status), json.dumps(seen), json.dumps(record)):
            for fragment in fragments:
                self.assertNotIn(fragment, blob)


class DictionaryTests(unittest.TestCase):
    def test_two_sentences_registered_in_all_languages(self):
        root = Path(__file__).resolve().parents[2]
        done = subprocess.run(
            ["node", "--test", str(root / "build" / "tests" / "server_message_keys.test.cjs")],
            capture_output=True, text=True, timeout=300)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


class HttpTests(unittest.TestCase):
    """真实 HTTP：权限、409、进度一致性。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.users = {}

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        import gc
        gc.collect()

    @classmethod
    def _user(cls, name: str) -> dict:
        if name not in cls.users:
            user = auth_mod.create_user(f"lc-{name}-{uuid.uuid4().hex[:6]}",
                                        "Slimjob-Compaction-2026")
            cls.users[name] = {
                "user": user,
                "headers": {"Authorization": "Bearer "
                            + auth_mod.create_access_token(user["id"], user["username"])},
                "slug": tasks_mod.slugify_screener(user["username"]),
            }
        return cls.users[name]

    def setUp(self):
        switch_on(self)
        self.jobs = main_mod.library_compaction_jobs
        self.owner = self._user("own-" + uuid.uuid4().hex[:6])
        created = self.client.post("/api/tasks",
                                   json={"name": "lc-" + uuid.uuid4().hex[:8]},
                                   headers=self.owner["headers"])
        self.assertEqual(created.status_code, 201, created.text)
        self.task_id = created.json()["task_id"]
        self.info = tasks_mod.find_task(self.task_id, main_mod.DATA_DIR)
        self.base = f"/api/tasks/{self.task_id}/library-compaction"

    def test_get_on_a_task_without_jobs_answers_idle(self):
        body = self.client.get(self.base, headers=self.owner["headers"])
        self.assertEqual(body.status_code, 200, body.text)
        self.assertEqual(body.json(), {"state": "idle"})

    def test_unknown_task_is_404(self):
        for method in ("get", "post"):
            response = getattr(self.client, method)(
                "/api/tasks/no-such-task/library-compaction",
                headers=self.owner["headers"])
            self.assertEqual(response.status_code, 404, response.text)

    def test_post_twice_is_409_in_progress_and_only_one_job(self):
        make_library(self.info.dir / f"{self.owner['slug']}.db")
        real = source_record_compaction.compact_source_records

        def slow(db_path, **kwargs):
            time.sleep(1.0)
            return real(db_path, **kwargs)

        first = self.client.post(self.base, headers=self.owner["headers"])
        self.assertEqual(first.status_code, 200, first.text)
        self.assertIn(first.json()["state"], ("queued", "running"))
        with mock.patch.object(source_record_compaction, "compact_source_records", slow):
            second = self.client.post(self.base, headers=self.owner["headers"])
            self.assertEqual(second.status_code, 409, second.text)
            detail = second.json()["detail"]
            self.assertEqual(detail["error_code"], "library_compaction_in_progress")
            self.assertEqual(detail["message_key"], "library_compaction_in_progress")
            self.assertEqual(len(self.jobs.history_of(self.info.dir)), 1,
                             "作业表里只有一个")
        self.assertTrue(self.jobs.wait_until_idle(120))
        self.assertEqual(self.jobs.status(self.info.dir)["state"], "done")

    def test_permissions_owner_posts_member_reads_stranger_403(self):
        make_library(self.info.dir / f"{self.owner['slug']}.db")
        member = self._user("mem-" + uuid.uuid4().hex[:6])
        stranger = self._user("str-" + uuid.uuid4().hex[:6])
        invited = self.client.post(
            f"/api/tasks/{self.task_id}/collaboration/invite",
            json={"username": member["user"]["username"], "role": "coder"},
            headers=self.owner["headers"])
        self.assertEqual(invited.status_code, 201, invited.text)
        # 非属主 POST → 403；看不见的人 GET/POST → 403；能看见的人 GET 读到进度。
        post = self.client.post(self.base, headers=member["headers"])
        self.assertEqual(post.status_code, 403, post.text)
        stranger_get = self.client.get(self.base, headers=stranger["headers"])
        self.assertEqual(stranger_get.status_code, 403, stranger_get.text)
        stranger_post = self.client.post(self.base, headers=stranger["headers"])
        self.assertEqual(stranger_post.status_code, 403, stranger_post.text)
        member_get = self.client.get(self.base, headers=member["headers"])
        self.assertEqual(member_get.status_code, 200, member_get.text)
        self.assertEqual(member_get.json()["state"], "idle")
        started = self.client.post(self.base, headers=self.owner["headers"])
        self.assertEqual(started.status_code, 200, started.text)
        self.assertTrue(self.jobs.wait_until_idle(120))
        member_get = self.client.get(self.base, headers=member["headers"])
        self.assertEqual(member_get.status_code, 200, member_get.text)
        self.assertEqual(member_get.json()["state"], "done")

    def test_switch_off_both_endpoints_answer_409_disabled(self):
        db = make_library(self.info.dir / f"{self.owner['slug']}.db")
        before_hash = file_hash(db)
        with mock.patch.object(runtime_switches, "COMPACT_LIBRARY_ON_OPEN", False):
            post = self.client.post(self.base, headers=self.owner["headers"])
            self.assertEqual(post.status_code, 409, post.text)
            detail = post.json()["detail"]
            self.assertEqual(detail["error_code"], "library_compaction_disabled")
            self.assertEqual(detail["message_key"], "library_compaction_disabled")
            got = self.client.get(self.base, headers=self.owner["headers"])
            self.assertEqual(got.status_code, 409, got.text)
            self.assertEqual(got.json()["detail"]["error_code"],
                             "library_compaction_disabled")
        self.assertFalse(self.jobs.busy(self.info.dir))
        self.assertEqual(file_hash(db), before_hash)
        self.assertEqual(len(self.jobs.history_of(self.info.dir)), 0, "排不了队")


if __name__ == "__main__":
    unittest.main()
