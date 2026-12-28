# -*- coding: utf-8 -*-
"""2.1.8 团队任务读「封存记录」时少查几次的回归（读取结果必须不变）。

读取计划（custom_backend.team_keyed_inputs）过去对每个「阶段 × 键」各读一次
封存记录，每读一次都先把封存表的结构核对一遍；一万个键的保存要做四万次
核对、四万次按键读。现在两处都少了，结果照旧：

- 结构核对在一段读取里每条连接只做一次（coscreen.team_terminal_facts 的
  layout_checked，开关 SEAL_LAYOUT_CHECK_ONCE）。原生 sqlite3.Connection 既
  不能弱引用也不能挂属性，所以「记住」只挂在一段显式的代码范围上：离开这
  一段就忘，不留任何对连接的引用。调用方在这一段里保持着同一个事务，表的
  结构在这一段里变不了。
- 要查的键达到 32 个时，每个阶段一条语句整段读出来再查表（read_seals_on，
  开关 SEAL_READS_IN_BULK）；键少照旧逐条读。表里这一阶段的行比要查的键
  还多时（比如大任务里只查一页键）也照旧逐条读，不然反而慢。

本文件钉住：
- 整段读和逐条读，对这次查的键逐项相同：命中、未命中、多阶段、链式剪枝、
  pending 的顺序、表没建（not_prepared）、结构坏了、读取失败、连接合同；
  键数在阈值上下各测一遍；整条读取计划（多个成员库、冲突的封存记录）相同；
- 这次查的键上有坏行：两种读法都拒绝，报的是同一个键；没查的键上有坏行：
  两种读法都不看（结果照旧，不因为整段读而变严）；
- 同一个库里另一个任务的行：不拿来回答这个任务，它们里的坏行也不拒绝这次读取；
- 整段读还是逐条读，按「这个阶段要查多少个键」判断；
- 结构核对每条连接每段只做一次；换一条连接重新核对；核对没通过不被记住；
  段结束就忘；不在借用连接上执行 PRAGMA 或任何写语句；不留住连接；
- 开关关闭时回到老路（数次数、比对结果）。
"""

from __future__ import annotations

import gc
import hashlib
import sqlite3
import sys
import tempfile
import threading
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from coscreen import runtime_switches  # noqa: E402
from coscreen import team_terminal_facts as tf  # noqa: E402
from coscreen import team_terminal_registry as tr  # noqa: E402
from coscreen.team_flow_types import TeamOperation  # noqa: E402
from custom_backend import team_keyed_inputs as tki  # noqa: E402
from custom_backend import team_source_lifecycle as tsl  # noqa: E402

INSTANCE = "instance-seals"
OTHER_INSTANCE = "instance-of-another-task"
SEALED_AT = "2026-11-18T09:00:00.000Z"
LATER = "2026-11-18T09:30:00.000Z"
OWNER_LIBRARY = "1a" * 16
LIB = {2: "22" * 16, 9: "90" * 16}
BOTH = ("stage1", "stage2")

#: 成员库身份头（coscreen.team_vote_ledger._META_DDL 的格式 2）。
META_DDL = (
    "CREATE TABLE team_vote_revision_meta (\n"
    "  singleton INTEGER PRIMARY KEY CHECK(singleton=1),\n"
    "  format_version INTEGER NOT NULL CHECK(format_version=2),\n"
    "  library_id TEXT NOT NULL CHECK(length(library_id)=32),\n"
    "  seeded_stage1 INTEGER NOT NULL"
    " CHECK(typeof(seeded_stage1)='integer' AND seeded_stage1>=0),\n"
    "  seeded_stage2 INTEGER NOT NULL"
    " CHECK(typeof(seeded_stage2)='integer' AND seeded_stage2>=0),\n"
    "  advances INTEGER NOT NULL"
    " CHECK(typeof(advances)='integer' AND advances>=0) DEFAULT 0\n"
    ")"
)

ROSTER = (
    {"uid": 1, "username": "owner", "role": "reconciler", "is_owner": True,
     "screening_enabled": False, "required_screener": False,
     "source": "owner-source", "config": "ok"},
    {"uid": 2, "username": "alice", "role": "coder", "is_owner": False,
     "screening_enabled": None, "required_screener": True,
     "source": "import-source", "config": "ok"},
    {"uid": 3, "username": "bob", "role": "coder", "is_owner": False,
     "screening_enabled": None, "required_screener": True,
     "source": "grant-source", "config": "ok"},
)


def seal_payload(*, stage, key, decision, sealed_at=SEALED_AT):
    """一条合法的 v2 观察封存。内容只由参数决定：参数相同就是同一枚 seal。"""
    required = sorted(entry["uid"] for entry in ROSTER if entry["required_screener"])

    def opinion(uid):
        source_row = {"tags": "tag-%d" % uid, "screened_at": "2026-01-02 03:04:05",
                      "updated_at": None if uid % 2 else "2026-01-03 04:05:06"}
        return {
            "uid": uid, "decision": decision, "exclusion_reason": "", "notes": "",
            "library_id": "%032x" % uid, "revision": uid + 10, "source_row": source_row,
            "opinion_sha256": tf.sha256({"decision": decision, "exclusion_reason": "",
                                         "notes": ""}),
            "source_row_sha256": tf.sha256(source_row),
        }

    bindings = [{
        "source_user_id": uid, "registration_id": "registration-%d" % uid,
        "generation": 1, "source_library_id": "%032x" % uid,
    } for uid in sorted(set(required) | {1})]
    return {
        "schema": tf.OBSERVATION_PAYLOAD_SCHEMA,
        "task": {"task_id": "task-seals", "task_instance_id": INSTANCE,
                 "owner_user_id": 1, "owner_username": "owner",
                 "owner_library_id": OWNER_LIBRARY},
        "stage": stage, "item_key": key, "round_id": None,
        "kind": "unanimous", "trigger": "current_observation",
        "final_decision": decision, "roster": [dict(entry) for entry in ROSTER],
        "required_uids": required, "opinions": [opinion(uid) for uid in required],
        "arbitration": None,
        "protocol": {"source_registration_id": "registration-1", "roster_revision": 7},
        "source_request": {"operation": "completion_observe",
                           "request_id": "request-seals-1", "request_sha256": "b" * 64},
        "sealed_at": sealed_at,
        "observation": {"host_operation": "completion_observe", "host_stage": "fulltext",
                        "host_item_keys": [key], "observed_by_user_id": 1,
                        "basis": "current_snapshot"},
        "source_bindings": bindings,
    }


def borrowed(path, *, begin="BEGIN", factory=None):
    """借用形态的连接：Row 工厂、活动事务。用完由调用方关闭（closing 或 release）。"""
    conn = sqlite3.connect(str(path), timeout=10) if factory is None else \
        sqlite3.connect(str(path), timeout=10, factory=factory)
    conn.row_factory = sqlite3.Row
    conn.execute(begin)
    return conn


def release(conn):
    try:
        if conn.in_transaction:
            conn.rollback()
    except sqlite3.Error:
        pass
    conn.close()


def add_seals(path, seals, *, origin="collab"):
    """用产品自己的 append_seal_on 往库里写；每一项是 (stage, key, decision[, sealed_at])。"""
    conn = borrowed(path, begin="BEGIN IMMEDIATE")
    try:
        for seal in seals:
            stage, key, decision, sealed_at = (*seal, SEALED_AT)[:4]
            tf.append_seal_on(conn, seal_payload(stage=stage, key=key, decision=decision,
                                                 sealed_at=sealed_at), origin=origin)
        conn.commit()
    finally:
        release(conn)


def add_seals_of_another_task(path, seals, *, origin="collab"):
    """另一个任务实例写进同一个库的合法封存。

    封存表按「任务实例、阶段、键」唯一，所以同一个库里可以有另一个任务的行，
    连键都可以和这个任务的相同。每一项是 (stage, key, decision)。
    """
    conn = borrowed(path, begin="BEGIN IMMEDIATE")
    try:
        for stage, key, decision in seals:
            payload = seal_payload(stage=stage, key=key, decision=decision)
            payload["task"]["task_instance_id"] = OTHER_INSTANCE
            tf.append_seal_on(conn, payload, origin=origin)
        conn.commit()
    finally:
        release(conn)


def add_corrupt_row(path, *, stage, key, instance=INSTANCE):
    """一行过得了表的 CHECK、读的时候才被判坏的封存记录（内容哈希和正文对不上）。"""
    payload_json = tf.canonical_json(seal_payload(stage=stage, key=key, decision="include"))
    seal_id = hashlib.sha256(f"corrupt:{instance}:{stage}:{key}".encode("utf-8")).hexdigest()
    conn = borrowed(path, begin="BEGIN IMMEDIATE")
    try:
        conn.execute(
            "INSERT INTO main.team_terminal_seals (seal_id, task_instance_id, stage,"
            " item_key, kind, final_decision, content_sha256, payload_sha256,"
            " sealed_at, archived_at, origin, payload_json)"
            " VALUES (?,?,?,?,?,?,?,?,?,NULL,'collab',?)",
            (seal_id, instance, stage, key, "unanimous", "include", "e" * 64,
             hashlib.sha256(payload_json.encode("utf-8")).hexdigest(), SEALED_AT, payload_json))
        conn.commit()
    finally:
        release(conn)


def change_schema(path, *statements):
    """库外的另一个连接改结构（像别的进程那样）。"""
    with closing(sqlite3.connect(str(path))) as conn, conn:
        for statement in statements:
            conn.execute(statement)


def keys(count):
    return tuple(f"K{index}" for index in range(count))


def outcome(work):
    """`work` 的返回值；抛出时是 (异常类型, reason, 文本)。"""
    try:
        return ("ok", work())
    except (tf.TerminalFactsUnavailable, tki.KeyedPlanUnavailableError) as exc:
        return ("error", type(exc).__name__, exc.reason, str(exc))


@contextmanager
def switches(*, bulk, once):
    with mock.patch.object(runtime_switches, "SEAL_READS_IN_BULK", bulk), \
            mock.patch.object(runtime_switches, "SEAL_LAYOUT_CHECK_ONCE", once):
        yield


@contextmanager
def counted(module, name):
    """数一数 `module.name` 真正被执行了多少次。"""
    with mock.patch.object(module, name, wraps=getattr(module, name)) as counter:
        yield counter


#: 四种开关组合；老路是第一种。
MODES = ((False, False), (True, False), (False, True), (True, True))


class FailingConnection(sqlite3.Connection):
    """真连接，只是读封存记录行的语句都失败（像文件坏了一样）；核对结构用的语句照常。"""

    def execute(self, sql, parameters=(), /):
        if sql.startswith("SELECT seal_id") or "FROM main.team_terminal_seals" in sql:
            raise sqlite3.OperationalError("injected storage failure")
        return super().execute(sql, parameters)


class SealLibraryCase(unittest.TestCase):
    """公共基座：临时目录里造库，全部经产品自己的函数写入。"""

    maxDiff = None

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="rf_218_seal_reads_")
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)

    def library(self, name, seals=(), *, prepare=True, origin="collab"):
        """一个库文件：默认装上封存表，再写进 seals。"""
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        sqlite3.connect(str(path)).close()
        if prepare:
            tf.prepare_team_terminal_facts(path)
        add_seals(path, seals, origin=origin)
        return path

    def read_seal(self, conn, key="K0", stage="stage1"):
        return tf.read_seal_on(conn, task_instance_id=INSTANCE, stage=stage, item_key=key)

    def read_collab(self, conn, item_keys, *, stages=BOTH, chained=True):
        return tki._read_collab_seals(conn, task_instance_id=INSTANCE, stages=stages,
                                      item_keys=item_keys, chained=chained)

    def scan(self, conn, targets):
        return tki._scan_holder_seals(conn, task_instance_id=INSTANCE, targets=targets)

    def assert_reason(self, reason, work):
        with self.assertRaises(tf.TerminalFactsUnavailable) as caught:
            work()
        self.assertEqual(caught.exception.reason, reason)

    @contextmanager
    def checks_on(self, conn):
        """数这一条连接上结构核对真正执行的次数（别的连接上的不算）。"""
        real = tf._check_layout
        calls = []

        def counting(target):
            if target is conn:
                calls.append(1)
            return real(target)

        with mock.patch.object(tf, "_check_layout", counting):
            yield calls


class CollabBulkReadTests(SealLibraryCase):
    """collab 库的按键先查：整段读与逐条读逐项相同。"""

    def assert_same_in_every_mode(self, path, *, work, factory=None):
        results = []
        for bulk, once in MODES:
            with self.subTest(bulk=bulk, once=once):
                conn = borrowed(path, factory=factory)
                try:
                    with switches(bulk=bulk, once=once):
                        results.append(outcome(lambda: work(conn)))
                finally:
                    release(conn)
        for other in results[1:]:
            self.assertEqual(other, results[0])
        return results[0]

    def test_hits_and_misses_are_read_the_same_around_the_threshold(self):
        for count in (31, 32, 64):
            seals = [("stage1", f"K{index}", "include") for index in range(0, count, 3)]
            seals += [("stage2", f"K{index}", "include") for index in range(1, count, 5)]
            path = self.library(f"mixed-{count}.db", seals)
            result = self.assert_same_in_every_mode(
                path, work=lambda conn: self.read_collab(conn, keys(count), chained=False))
            self.assertEqual(sorted(result[1][0]), sorted((stage, key) for stage, key, _ in seals))
            self.assertEqual(result[1][3], False)

    def test_chain_pruning_is_the_same(self):
        for count in (31, 32, 40):
            included = {index for index in range(count) if index % 4 == 0}
            excluded = {index for index in range(count) if index % 5 == 2} - included
            upstairs = {index for index in range(count) if index % 7 == 4} - excluded
            seals = [("stage1", f"K{index}", "include") for index in included]
            seals += [("stage1", f"K{index}", "exclude") for index in excluded]
            seals += [("stage2", f"K{index}", "include") for index in upstairs]
            path = self.library(f"chained-{count}.db", seals)
            records, pending, pruned, _ = self.assert_same_in_every_mode(
                path, work=lambda conn: self.read_collab(conn, keys(count)))[1]
            self.assertEqual(pruned, frozenset(f"K{index}" for index in excluded))
            wanted = [(stage, f"K{index}") for stage in BOTH for index in range(count)
                      if stage == "stage1" or index not in excluded]
            self.assertEqual(pending, [target for target in wanted if target not in records])
            self.assertEqual(sorted(records), sorted(target for target in wanted if target in records))
            self.assertNotIn(("stage2", f"K{next(iter(excluded))}"), pending)

    def test_one_stage_only_is_read_the_same(self):
        for count in (31, 32):
            seals = [("stage2", f"K{index}", "include") for index in range(0, count, 3)]
            path = self.library(f"stage2-{count}.db", seals)
            for stage in BOTH:
                self.assert_same_in_every_mode(
                    path, work=lambda conn, stage=stage: self.read_collab(
                        conn, keys(count), stages=(stage,), chained=False))

    def test_a_table_that_is_not_prepared_means_no_seals(self):
        path = self.library("bare.db", prepare=False)
        for count in (31, 32):
            self.assertEqual(
                self.assert_same_in_every_mode(path, work=lambda conn: self.read_collab(conn, keys(count))),
                ("ok", ({}, [(stage, key) for stage in BOTH for key in keys(count)],
                        frozenset(), True)))

    def test_a_damaged_layout_is_refused_the_same_way(self):
        path = self.library("damaged.db", [("stage1", "K1", "include")])
        change_schema(path, "DROP TRIGGER team_terminal_seals_no_delete")
        for count in (31, 32):
            result = self.assert_same_in_every_mode(
                path, work=lambda conn: self.read_collab(conn, keys(count)))
            self.assertEqual(result[:3], ("error", "KeyedPlanUnavailableError",
                                          "collab_seals_unreadable"))

    def test_a_failing_read_is_reported_the_same_way(self):
        path = self.library("failing.db", [("stage1", "K1", "include")])
        for count in (31, 32):
            result = self.assert_same_in_every_mode(
                path, work=lambda conn: self.read_collab(conn, keys(count)),
                factory=FailingConnection)
            self.assertEqual(result[:3], ("error", "KeyedPlanUnavailableError",
                                          "collab_seals_unreadable"))
            self.assertIn("injected storage failure", result[3])

    def test_a_connection_without_a_transaction_is_refused_the_same_way(self):
        path = self.library("idle.db", [("stage1", "K1", "include")])
        for bulk, once in MODES:
            with self.subTest(bulk=bulk, once=once), switches(bulk=bulk, once=once):
                conn = sqlite3.connect(str(path))              # 没开事务
                conn.row_factory = sqlite3.Row
                try:
                    kind, error, reason, text = outcome(lambda: self.read_collab(conn, keys(40)))
                finally:
                    conn.close()
                self.assertEqual((kind, error, reason),
                                 ("error", "TerminalFactsUnavailable", "connection_contract"))
                self.assertIn("requires an active caller transaction", text)

    def test_a_corrupt_row_under_a_requested_key_is_refused_by_both(self):
        for bulk in (False, True):
            for stage in BOTH:
                with self.subTest(bulk=bulk, stage=stage):
                    path = self.library(f"corrupt-{bulk}-{stage}.db",
                                        [("stage1", "K1", "include"), ("stage2", "K2", "include")])
                    add_corrupt_row(path, stage=stage, key="K7")
                    with switches(bulk=bulk, once=bulk), closing(borrowed(path)) as conn:
                        kind, error, reason, text = outcome(lambda: self.read_collab(conn, keys(40)))
                    self.assertEqual((kind, error, reason),
                                     ("error", "KeyedPlanUnavailableError", "collab_seals_unreadable"))
                    self.assertIn(f"collab F1 read failed for stage={stage} key='K7'", text)
                    self.assertIn("content_sha256 does not match the payload", text)

    def test_a_corrupt_row_under_a_key_nobody_asked_for_changes_nothing_in_either_read(self):
        path = self.library("elsewhere.db", [("stage1", "K1", "include")])
        add_corrupt_row(path, stage="stage1", key="NOT-ASKED")
        asked = keys(32)
        results = {}
        for bulk in (False, True):
            with self.subTest(bulk=bulk), switches(bulk=bulk, once=True), \
                    closing(borrowed(path)) as conn:
                results[bulk] = outcome(
                    lambda: self.read_collab(conn, asked, stages=("stage1",), chained=False))
        self.assertEqual(results[True], results[False])
        kind, (records, pending, _, not_prepared) = results[True]
        self.assertEqual(kind, "ok")
        self.assertEqual(sorted(records), [("stage1", "K1")])
        self.assertEqual((pending, not_prepared),
                         ([("stage1", key) for key in asked if key != "K1"], False))
        # The same row is refused as soon as its key is one of those asked for.
        with switches(bulk=True, once=True), closing(borrowed(path)) as conn:
            kind, error, reason, text = outcome(
                lambda: self.read_collab(conn, asked + ("NOT-ASKED",), stages=("stage1",),
                                         chained=False))
        self.assertEqual((kind, error, reason),
                         ("error", "KeyedPlanUnavailableError", "collab_seals_unreadable"))
        self.assertIn("collab F1 read failed for stage=stage1 key='NOT-ASKED'", text)

    def test_rows_of_another_task_in_the_same_library_are_never_answered(self):
        """同一个库里另一个任务的行：不拿来回答，也不因为它们里的坏行拒绝。"""
        mine = [("stage1", "K1", "include"), ("stage1", "K5", "exclude"), ("stage2", "K1", "include")]
        theirs = [("stage1", "K0", "exclude"), ("stage2", "K0", "include"), ("stage1", "K1", "exclude")]
        plain = self.library("one-task.db", mine)
        shared = self.library("two-tasks.db", mine)
        add_seals_of_another_task(shared, theirs)
        add_corrupt_row(shared, stage="stage2", key="K7", instance=OTHER_INSTANCE)
        asked = keys(40)
        for bulk, once in MODES:
            with self.subTest(bulk=bulk, once=once), switches(bulk=bulk, once=once):
                with closing(borrowed(plain)) as conn:
                    expected = self.read_collab(conn, asked, chained=False)
                with closing(borrowed(shared)) as conn:
                    self.assertEqual(self.read_collab(conn, asked, chained=False), expected)
        records, pending, _, not_prepared = expected
        self.assertEqual(sorted(records), sorted((stage, key) for stage, key, _ in mine))
        self.assertEqual((("stage1", "K0") in pending, ("stage2", "K7") in pending, not_prepared),
                         (True, True, False))

    def test_a_table_far_larger_than_the_request_is_read_one_by_one(self):
        seals = [("stage1", f"OTHER{index}", "include") for index in range(200)]
        seals += [("stage1", "K3", "include"), ("stage2", "K4", "include")]
        path = self.library("large.db", seals)
        self.assert_same_in_every_mode(path, work=lambda conn: self.read_collab(conn, keys(40)))
        with switches(bulk=True, once=True), counted(tki, "read_seal_on") as one_by_one, \
                closing(borrowed(path)) as conn:
            records, _, _, _ = self.read_collab(conn, keys(40))
            self.assertEqual(sorted(records), [("stage1", "K3"), ("stage2", "K4")])
            self.assertEqual(one_by_one.call_count, 40)          # stage1 表太大：逐条读

    def test_with_the_bulk_switch_off_every_key_is_read_on_its_own(self):
        path = self.library("off.db", [("stage1", "K1", "include"), ("stage2", "K2", "include")])
        with switches(bulk=False, once=True), counted(tki, "read_seal_on") as one_by_one, \
                closing(borrowed(path)) as conn:
            records, _, _, _ = self.read_collab(conn, keys(40))
            self.assertEqual(len(records), 2)
            self.assertEqual(one_by_one.call_count, 80)

    def test_with_the_bulk_switch_on_no_key_is_read_on_its_own(self):
        seals = [("stage1", f"K{index}", "include") for index in range(32)]
        path = self.library("on.db", seals)                      # 表正好和要查的键一样大
        with switches(bulk=True, once=True), counted(tki, "read_seal_on") as one_by_one, \
                closing(borrowed(path)) as conn:
            records, pending, _, _ = self.read_collab(conn, keys(32))
            self.assertEqual((len(records), len(pending)), (32, 32))
            self.assertEqual(one_by_one.call_count, 0)

    def test_few_keys_are_read_one_by_one(self):
        seals = [("stage1", "K1", "include"), ("stage2", "K0", "include")]
        path = self.library("few.db", seals)
        for count, expected in ((31, 62), (32, 0)):
            with self.subTest(keys=count), switches(bulk=True, once=True), \
                    counted(tki, "read_seal_on") as one_by_one, closing(borrowed(path)) as conn:
                records, pending, _, _ = self.read_collab(conn, keys(count))
                self.assertEqual((sorted(records), len(pending)),
                                 ([("stage1", "K1"), ("stage2", "K0")], 2 * count - 2))
                self.assertEqual(one_by_one.call_count, expected)  # 阈值下逐条读，阈值上整段读

    def test_each_stage_is_judged_on_its_own(self):
        seals = [("stage1", f"K{index}", "include") for index in range(20)]
        seals += [("stage2", f"K{index}", "include") for index in range(20)]
        path = self.library("per-stage.db", seals)                # 每个阶段 20 行，两个阶段加起来 40 行
        with switches(bulk=True, once=True), counted(tki, "read_seal_on") as one_by_one, \
                closing(borrowed(path)) as conn:
            records, _, _, _ = self.read_collab(conn, keys(32), chained=False)
            self.assertEqual(len(records), 40)
            self.assertEqual(one_by_one.call_count, 0)             # 每个 32 键的阶段各自整段读
        with switches(bulk=True, once=True), counted(tki, "read_seal_on") as one_by_one, \
                closing(borrowed(path)) as conn:
            found, _, _ = self.scan(conn, tuple((stage, f"K{index}") for index in range(20)
                                                 for stage in BOTH))
            self.assertEqual(len(found), 40)
            self.assertEqual(one_by_one.call_count, 0)


class HolderScanBulkReadTests(SealLibraryCase):
    """成员库扫描：整段读与逐条读逐项相同。"""

    def targets(self, count):
        return tuple((stage, key) for key in keys(count) for stage in BOTH)

    def assert_same_in_every_mode(self, path, targets, factory=None):
        results = []
        for bulk, once in MODES:
            with self.subTest(bulk=bulk, once=once):
                conn = borrowed(path, factory=factory)
                try:
                    with switches(bulk=bulk, once=once):
                        results.append(outcome(lambda: self.scan(conn, targets)))
                finally:
                    release(conn)
        for other in results[1:]:
            self.assertEqual(other, results[0])
        return results[0]

    def test_member_libraries_are_read_the_same_around_the_threshold(self):
        for count in (31, 32, 64):
            seals = [("stage1", f"K{index}", "include") for index in range(0, count, 3)]
            seals += [("stage2", f"K{index}", "include") for index in range(2, count, 5)]
            for index, library in enumerate((seals, seals[:3], [])):
                path = self.library(f"holder-{count}-{index}.db", library, origin="actor")
                found, failure, not_prepared = self.assert_same_in_every_mode(
                    path, self.targets(count))[1]
                self.assertEqual((sorted(found), failure, not_prepared),
                                 (sorted((stage, key) for stage, key, _ in library), None, False))

    def test_a_holder_without_the_table_is_not_prepared(self):
        path = self.library("holder-bare.db", prepare=False)
        for count in (31, 32):
            self.assertEqual(self.assert_same_in_every_mode(path, self.targets(count)),
                             ("ok", ({}, None, True)))

    def test_a_damaged_holder_layout_is_reported_the_same_way(self):
        path = self.library("holder-damaged.db", [("stage1", "K1", "include")], origin="actor")
        change_schema(path, "DROP TRIGGER team_terminal_seals_no_update")
        for count in (31, 32):
            self.assertEqual(self.assert_same_in_every_mode(path, self.targets(count)),
                             ("ok", ({}, "holder_seals_unreadable:schema_mismatch", False)))

    def test_a_failing_holder_read_is_reported_the_same_way(self):
        path = self.library("holder-failing.db", [("stage1", "K1", "include")], origin="actor")
        for count in (31, 32):
            self.assertEqual(
                self.assert_same_in_every_mode(path, self.targets(count), FailingConnection),
                ("ok", ({}, "holder_seals_unreadable:unreadable", False)))

    def test_a_corrupt_row_under_a_requested_target_is_refused_by_both(self):
        for bulk in (False, True):
            with self.subTest(bulk=bulk):
                path = self.library(f"holder-corrupt-{bulk}.db",
                                    [("stage1", "K1", "include"), ("stage2", "K2", "include")],
                                    origin="actor")
                add_corrupt_row(path, stage="stage2", key="K7")
                with switches(bulk=bulk, once=bulk), closing(borrowed(path)) as conn:
                    result = self.scan(conn, self.targets(32))
                self.assertEqual(result, ({}, "holder_seals_unreadable:corrupt", False))

    def test_a_corrupt_row_under_a_target_nobody_asked_for_changes_nothing_in_either_read(self):
        path = self.library("holder-elsewhere.db", [("stage1", "K1", "include")], origin="actor")
        add_corrupt_row(path, stage="stage1", key="NOT-ASKED")
        with closing(borrowed(path)) as probe:
            expected = {("stage1", "K1"): self.read_seal(probe, "K1")}
        results = {}
        for bulk in (False, True):
            with self.subTest(bulk=bulk), switches(bulk=bulk, once=bulk), \
                    closing(borrowed(path)) as conn:
                results[bulk] = self.scan(conn, self.targets(32))
        self.assertEqual(results, {False: (expected, None, False), True: (expected, None, False)})
        # The same row is refused as soon as its key is one of those asked for.
        with switches(bulk=True, once=True), closing(borrowed(path)) as conn:
            self.assertEqual(self.scan(conn, self.targets(32) + (("stage1", "NOT-ASKED"),)),
                             ({}, "holder_seals_unreadable:corrupt", False))

    def test_a_table_far_larger_than_the_request_is_read_one_by_one(self):
        seals = [("stage1", f"OTHER{index}", "include") for index in range(200)]
        seals += [("stage1", "K3", "include")]
        path = self.library("holder-large.db", seals, origin="actor")
        self.assert_same_in_every_mode(path, self.targets(40))
        with switches(bulk=True, once=True), counted(tki, "read_seal_on") as one_by_one, \
                closing(borrowed(path)) as conn:
            found, _, _ = self.scan(conn, self.targets(40))
            self.assertEqual(sorted(found), [("stage1", "K3")])
            self.assertEqual(one_by_one.call_count, 40)

    def test_rows_of_another_task_in_a_member_library_are_never_answered(self):
        """成员库里另一个任务的行：不拿来回答，也不因为它们里的坏行拒绝。"""
        mine = [("stage1", "K1", "include"), ("stage2", "K5", "include")]
        theirs = [("stage1", "K0", "include"), ("stage1", "K1", "exclude"), ("stage2", "K1", "include")]
        plain = self.library("holder-one-task.db", mine, origin="actor")
        shared = self.library("holder-two-tasks.db", mine, origin="actor")
        add_seals_of_another_task(shared, theirs, origin="actor")
        add_corrupt_row(shared, stage="stage2", key="K7", instance=OTHER_INSTANCE)
        with closing(borrowed(plain)) as probe:
            expected = {("stage1", "K1"): self.read_seal(probe, "K1"),
                        ("stage2", "K5"): self.read_seal(probe, "K5", "stage2")}
        self.assertEqual(self.assert_same_in_every_mode(shared, self.targets(40)),
                         ("ok", (expected, None, False)))

    def test_each_stage_is_compared_with_its_own_keys(self):
        """整段读还是逐条读，按「这个阶段要查多少个键」判断，两个阶段各算各的。"""
        seals = [("stage1", "K0", "include")]
        seals += [("stage2", f"OTHER{index}", "include") for index in range(20)]
        path = self.library("holder-own-keys.db", seals, origin="actor")    # 初筛一行，复筛二十行
        targets = (tuple(("stage1", key) for key in keys(32))
                   + tuple(("stage2", key) for key in keys(8)))
        with switches(bulk=True, once=True), counted(tki, "read_seal_on") as one_by_one, \
                closing(borrowed(path)) as conn:
            found, failure, not_prepared = self.scan(conn, targets)
        self.assertEqual((sorted(found), failure, not_prepared), ([("stage1", "K0")], None, False))
        self.assertEqual(one_by_one.call_count, 8)     # 复筛的二十行比要查的八个键多：逐条读

    def test_targets_keep_their_order_across_stages(self):
        seals = [("stage1", "K1", "include"), ("stage2", "K0", "include")]
        path = self.library("holder-order.db", seals, origin="actor")
        targets = (("stage2", "K0"), ("stage1", "K1"), ("stage1", "K0"), ("stage2", "K1")) * 9
        with closing(borrowed(path)) as probe:
            expected = {("stage1", "K1"): self.read_seal(probe, "K1"),
                        ("stage2", "K0"): self.read_seal(probe, "K0", "stage2")}
        self.assertEqual(self.assert_same_in_every_mode(path, targets),
                         ("ok", (expected, None, False)))

    def test_with_the_bulk_switch_off_every_target_is_read_on_its_own(self):
        path = self.library("holder-off.db", [("stage1", "K1", "include")], origin="actor")
        with switches(bulk=False, once=True), counted(tki, "read_seal_on") as one_by_one, \
                closing(borrowed(path)) as conn:
            self.scan(conn, self.targets(32))
            self.assertEqual(one_by_one.call_count, 64)

    def test_few_targets_are_read_one_by_one(self):
        seals = [("stage1", "K1", "include"), ("stage2", "K0", "include")]
        path = self.library("holder-few.db", seals, origin="actor")
        targets = (("stage2", "K0"), ("stage1", "K1"), ("stage1", "K0"), ("stage2", "K1")) * 8
        for count, expected in ((len(targets) - 1, len(targets) - 1), (len(targets), 0)):
            with self.subTest(targets=count), switches(bulk=True, once=True), \
                    counted(tki, "read_seal_on") as one_by_one, closing(borrowed(path)) as conn:
                found, failure, not_prepared = self.scan(conn, targets[:count])
                self.assertEqual((sorted(found), failure, not_prepared),
                                 ([("stage1", "K1"), ("stage2", "K0")], None, False))
                self.assertEqual(one_by_one.call_count, expected)  # 阈值下逐条读，阈值上整段读


class LayoutCheckedOnceTests(SealLibraryCase):
    """结构核对每条连接每段只做一次。"""

    def test_one_read_pass_checks_the_layout_once_and_another_connection_checks_again(self):
        seals = [("stage1", "K1", "exclude"), ("stage1", "K2", "include"),
                 ("stage2", "K2", "include")]
        path = self.library("once.db", seals)
        for bulk in (False, True):
            with self.subTest(bulk=bulk), switches(bulk=bulk, once=True), \
                    counted(tf, "_check_layout") as check:
                first, second = borrowed(path), borrowed(path)
                try:
                    expected = self.read_collab(first, keys(40))
                    self.assertEqual(check.call_count, 1)
                    self.assertEqual(self.read_collab(second, keys(40)), expected)
                    self.assertEqual(check.call_count, 2)             # 换了连接：重新核对
                    targets = tuple((stage, key) for key in keys(40) for stage in BOTH)
                    self.scan(first, targets)
                    self.assertEqual(check.call_count, 3)
                finally:
                    release(first)
                    release(second)
                self.assertEqual(expected[2], frozenset({"K1"}))

    def test_with_the_switch_off_every_read_checks_the_layout(self):
        path = self.library("every-time.db", [("stage1", "K1", "include")])
        with switches(bulk=False, once=False), counted(tf, "_check_layout") as check, \
                closing(borrowed(path)) as conn:
            self.read_collab(conn, keys(5))
            self.assertEqual(check.call_count, 10)
        with switches(bulk=True, once=False), counted(tf, "_check_layout") as check, \
                closing(borrowed(path)) as conn:
            self.read_collab(conn, keys(32))
            self.assertEqual(check.call_count, 2)                 # 每个阶段整段读之前各核对一次
        with switches(bulk=False, once=False), counted(tf, "_check_layout") as check, \
                closing(borrowed(path)) as conn:
            self.scan(conn, tuple((stage, "K1") for stage in BOTH) * 20)
            self.assertEqual(check.call_count, 40)

    def test_the_check_is_forgotten_when_the_block_ends(self):
        path = self.library("forgotten.db", [("stage1", "K1", "include")])
        with counted(tf, "_check_layout") as check, closing(borrowed(path)) as conn:
            with tf.layout_checked(conn):
                self.read_seal(conn, "K1")
                self.read_seal(conn, "K1")
                self.assertEqual(check.call_count, 1)
            with self.assertRaises(RuntimeError):
                with tf.layout_checked(conn):
                    self.read_seal(conn, "K1")
                    self.assertEqual(check.call_count, 2)
                    raise RuntimeError("leaves the block early")
            self.read_seal(conn, "K1")
            self.assertEqual(check.call_count, 3)                 # 段外照旧每次核对
            with tf.layout_checked(conn), tf.layout_checked(conn):
                self.read_seal(conn, "K1")
                self.read_seal(conn, "K1")
            self.assertEqual(check.call_count, 4)                 # 套着的两段只核对一次
            self.assertEqual(tf._open_layout_scopes(), [])

    def test_a_table_that_is_missing_is_not_remembered_as_missing(self):
        path = self.library("unremembered-missing.db", prepare=False)
        with closing(borrowed(path)) as conn, self.checks_on(conn) as check:
            with tf.layout_checked(conn):
                self.assert_reason("not_prepared", lambda: self.read_seal(conn))
                self.assert_reason("not_prepared", lambda: self.read_seal(conn))
                self.assertEqual(len(check), 2)                   # 没通过：每次都重新核对
                conn.rollback()                                     # 同一段里，库外把表装上
                tf.prepare_team_terminal_facts(path)
                conn.execute("BEGIN")
                self.assertIsNone(self.read_seal(conn))
                self.assertEqual(len(check), 3)
                self.assertIsNone(self.read_seal(conn))
                self.assertEqual(len(check), 3)                   # 通过了才记住
            self.assertIsNone(self.read_seal(conn))
            self.assertEqual(len(check), 4)                       # 段外照旧核对

    def test_a_damaged_layout_is_not_remembered_as_damaged(self):
        path = self.library("unremembered-damaged.db", [("stage1", "K1", "include")])
        change_schema(path, "DROP TRIGGER team_terminal_seals_no_delete")
        with closing(borrowed(path)) as conn, self.checks_on(conn) as check:
            with tf.layout_checked(conn):
                self.assert_reason("schema_mismatch", lambda: self.read_seal(conn, "K1"))
                self.assert_reason("schema_mismatch", lambda: self.read_seal(conn, "K1"))
                self.assertEqual(len(check), 2)
                conn.rollback()                                     # 同一段里，库外把触发器补回
                change_schema(path, tf.TRIGGER_NO_DELETE_DDL)
                conn.execute("BEGIN")
                self.assertIsNotNone(self.read_seal(conn, "K1"))
                self.assertEqual(len(check), 3)
                self.assertIsNotNone(self.read_seal(conn, "K1"))
                self.assertEqual(len(check), 3)

    def test_a_damaged_layout_is_noticed_again_once_the_block_is_over(self):
        """一段里的前提是事务不结束；事务结束后结构变了，要等下一段才核对出来。"""
        path = self.library("noticed.db", [("stage1", "K1", "include")])
        with closing(borrowed(path)) as conn, self.checks_on(conn) as check:
            with tf.layout_checked(conn):
                self.assertIsNotNone(self.read_seal(conn, "K1"))
                self.assertEqual(len(check), 1)
                conn.rollback()                                     # 事务结束，库外改了结构
                change_schema(path, "DROP TRIGGER team_terminal_seals_no_delete")
                conn.execute("BEGIN")
                self.assertIsNotNone(self.read_seal(conn, "K1"))   # 仍在这一段里：不再核对
                self.assertEqual(len(check), 1)
            conn.rollback()
            change_schema(path, tf.TRIGGER_NO_DELETE_DDL)          # 库外改回来
            conn.execute("BEGIN")
            self.read_seal(conn, "K1")
            self.assertEqual(len(check), 2)                       # 新的一段：重新核对

    def test_a_layout_damaged_between_two_blocks_is_refused(self):
        path = self.library("between.db", [("stage1", "K1", "include")])
        with closing(borrowed(path)) as conn, self.checks_on(conn) as check:
            with tf.layout_checked(conn):
                self.read_seal(conn, "K1")
            conn.rollback()                                         # 两个读取计划之间，库外改了结构
            change_schema(path, "DROP TRIGGER team_terminal_seals_no_delete")
            conn.execute("BEGIN")
            with switches(bulk=False, once=True), self.assertRaises(
                    tki.KeyedPlanUnavailableError) as caught:
                tki._read_collab_seals(conn, task_instance_id=INSTANCE, stages=BOTH,
                                       item_keys=keys(3), chained=True)
            self.assertEqual(caught.exception.reason, "collab_seals_unreadable")
            self.assertEqual(len(check), 2)

    def test_another_connection_is_not_trusted_inside_the_block(self):
        path = self.library("trusted.db", [("stage1", "K1", "include")])
        bare = self.library("other-bare.db", prepare=False)
        damaged = self.library("other-damaged.db", [("stage1", "K1", "include")])
        change_schema(damaged, "DROP TRIGGER team_terminal_seals_no_update")
        with counted(tf, "_check_layout") as check, closing(borrowed(path)) as conn, \
                closing(borrowed(bare)) as other, closing(borrowed(damaged)) as hurt:
            with tf.layout_checked(conn):
                self.assertIsNotNone(self.read_seal(conn, "K1"))
                self.assert_reason("not_prepared", lambda: self.read_seal(other))
                self.assert_reason("schema_mismatch", lambda: self.read_seal(hurt))
                self.assertEqual(check.call_count, 3)
                self.assert_reason("not_prepared", lambda: self.read_seal(other))
                self.assert_reason("schema_mismatch", lambda: self.read_seal(hurt))
                self.assertEqual(check.call_count, 5)             # 别的连接：每次都核对
                self.read_seal(conn, "K1")
                self.assertEqual(check.call_count, 5)             # 这一条连接只核对一次

    def test_trust_is_not_shared_between_threads(self):
        path = self.library("threads.db", [("stage1", "K1", "include")])
        with closing(borrowed(path)) as probe:
            expected = self.read_seal(probe, "K1")
        conn = sqlite3.connect(str(path), timeout=10, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN")
        self.addCleanup(release, conn)
        seen = []
        with counted(tf, "_check_layout") as check:
            with tf.layout_checked(conn):
                self.read_seal(conn, "K1")
                thread = threading.Thread(
                    target=lambda: seen.append(outcome(lambda: self.read_seal(conn, "K1"))))
                thread.start()
                thread.join()
                self.assertEqual(check.call_count, 2)             # 另一个线程没有这一段
                self.read_seal(conn, "K1")
                self.assertEqual(check.call_count, 2)
        self.assertEqual(seen, [("ok", expected)])

    def test_nothing_about_the_connection_is_kept_after_the_block(self):
        def live_connections():
            gc.collect()
            return sum(isinstance(obj, sqlite3.Connection) for obj in gc.get_objects())

        path = self.library("kept.db", [("stage1", "K1", "include")])
        for bulk in (False, True):
            with self.subTest(bulk=bulk):
                baseline = live_connections()
                with switches(bulk=bulk, once=True):
                    conn = borrowed(path)
                    self.scan(conn, tuple((stage, key) for key in keys(40) for stage in BOTH))
                    self.read_collab(conn, keys(40))
                    release(conn)
                    del conn
                self.assertEqual(live_connections(), baseline)

    def test_borrowed_connections_see_only_selects(self):
        path = self.library("statements.db", [("stage1", "K1", "include")])
        for bulk, once in MODES:
            with self.subTest(bulk=bulk, once=once):
                statements = []
                with switches(bulk=bulk, once=once), closing(borrowed(path)) as conn:
                    conn.set_trace_callback(statements.append)
                    self.read_collab(conn, keys(40))
                    self.scan(conn, tuple((stage, key) for key in keys(40) for stage in BOTH))
                    conn.set_trace_callback(None)
                self.assertEqual({sql.lstrip().split()[0].upper() for sql in statements},
                                 {"SELECT"})                           # BEGIN 在挂上回调之前就已执行

    def test_reads_outside_any_block_still_check_every_time(self):
        path = self.library("outside.db", [("stage1", "K1", "include")])
        with counted(tf, "_check_layout") as check, closing(borrowed(path)) as conn:
            self.read_seal(conn, "K1")
            self.read_seal(conn, "K1")
            self.assertEqual(check.call_count, 2)
            seals_of = tf.read_seals_on(conn, task_instance_id=INSTANCE, stage="stage1",
                                        item_keys=keys(32))
            self.assertEqual(check.call_count, 3)
            self.read_seal(conn, "K1")
            self.assertEqual(check.call_count, 4)
            self.assertEqual(seals_of.get("K1"), self.read_seal(conn, "K1"))
            self.assertEqual(check.call_count, 5)


class ReadSealsOnTests(SealLibraryCase):
    """整段读取函数本身的行为。"""

    def read_stage(self, conn, stage, item_keys):
        return tf.read_seals_on(conn, task_instance_id=INSTANCE, stage=stage, item_keys=item_keys)

    def test_it_answers_by_lookup(self):
        seals = [("stage1", "K1", "include"), ("stage2", "K1", "exclude"), ("stage1", "X9", "include")]
        path = self.library("lookup.db", seals)
        with closing(borrowed(path)) as conn:
            seals_of = self.read_stage(conn, "stage1", keys(3))
            self.assertEqual(seals_of.get("K1"), self.read_seal(conn, "K1"))
            self.assertIsNone(seals_of.get("K0"))
            self.assertEqual(self.read_stage(conn, "stage2", keys(3)).get("K1"),
                             self.read_seal(conn, "K1", "stage2"))

    def test_nothing_is_fetched_when_the_table_is_larger_than_the_request(self):
        seals = [("stage1", f"OTHER{index}", "include") for index in range(5)]
        seals += [("stage1", "K1", "include")]
        path = self.library("larger.db", seals)
        with closing(borrowed(path)) as conn:
            self.assertIsNone(self.read_stage(conn, "stage1", keys(5)))     # 6 行 > 5 个键
            seals_of = self.read_stage(conn, "stage1", keys(6))              # 6 行，6 个键：整段读
            self.assertEqual(seals_of.get("K1"), self.read_seal(conn, "K1"))
            self.assertEqual(seals_of.get("OTHER4")["payload"]["item_key"], "OTHER4")

    def test_an_empty_stage_is_an_empty_answer(self):
        path = self.library("empty.db", [("stage1", "K1", "include")])
        with closing(borrowed(path)) as conn:
            seals_of = self.read_stage(conn, "stage2", keys(40))
            self.assertIsNone(seals_of.get("K1"))

    def test_a_corrupt_row_is_raised_for_the_key_that_was_asked_for(self):
        path = self.library("bulk-corrupt.db", [("stage1", "K1", "include")])
        add_corrupt_row(path, stage="stage1", key="K2")
        add_corrupt_row(path, stage="stage1", key="NOT-ASKED")
        with closing(borrowed(path)) as conn:
            seals_of = self.read_stage(conn, "stage1", keys(40))          # 读的时候不核对任何一行
            self.assertIsNotNone(seals_of.get("K1"))
            self.assert_reason("corrupt", lambda: seals_of.get("K2"))
            self.assert_reason("corrupt", lambda: seals_of.get("NOT-ASKED"))
            self.assert_reason("corrupt", lambda: self.read_seal(conn, "K2"))
            self.assert_reason("corrupt", lambda: self.read_seal(conn, "NOT-ASKED"))
            with closing(borrowed(path)) as outside:
                self.assertEqual(self.read_seal(outside, "K1")["seal_id"],
                                 seals_of.get("K1")["seal_id"])

    def test_it_raises_what_reading_one_key_raises(self):
        bare = self.library("api-bare.db", prepare=False)
        damaged = self.library("api-damaged.db", [("stage1", "K1", "include")])
        change_schema(damaged, "DROP TRIGGER team_terminal_seals_no_delete")
        idle = sqlite3.connect(str(damaged))                  # 没开事务
        idle.row_factory = sqlite3.Row
        self.addCleanup(idle.close)
        opened = [borrowed(bare), borrowed(damaged)]
        for conn in opened:
            self.addCleanup(release, conn)
        cases = {"table missing": opened[0], "layout damaged": opened[1],
                 "no transaction": idle, "not a connection": object()}
        for name, conn in cases.items():
            with self.subTest(case=name):
                one = outcome(lambda: self.read_seal(conn))
                many = outcome(lambda: self.read_stage(conn, "stage1", keys(40)))
                self.assertEqual(one[:3], many[:3])
                self.assertEqual(many[0], "error")

    def test_bad_arguments_are_refused_like_reading_one_key_refuses_them(self):
        path = self.library("api-bare.db", prepare=False)
        good = {"task_instance_id": INSTANCE, "stage": "stage1"}
        with closing(borrowed(path)) as conn:
            for override in ({"task_instance_id": ""}, {"stage": "stage3"}):
                with self.subTest(override=override):
                    arguments = {**good, **override}
                    with self.assertRaises(ValueError):
                        tf.read_seal_on(conn, task_instance_id=arguments["task_instance_id"],
                                        stage=arguments["stage"], item_key="K1")
                    with self.assertRaises(ValueError):
                        tf.read_seals_on(conn, **arguments, item_keys=keys(40))
            with self.assertRaises(ValueError):
                tf.read_seal_on(conn, **good, item_key="")
            with self.assertRaises(ValueError):
                tf.read_seals_on(conn, **good, item_keys=("",))

    def test_it_never_runs_a_pragma(self):
        path = self.library("api-statements.db", [("stage1", "K1", "include")])
        statements = []
        with closing(borrowed(path)) as conn:
            conn.set_trace_callback(statements.append)
            self.read_stage(conn, "stage1", keys(40))
            conn.set_trace_callback(None)
        self.assertEqual([sql.lstrip().split()[0].upper() for sql in statements],
                         ["SELECT"] * 5)                   # 核对 3 条，数行数 1 条，整段读 1 条


class ReadPlanTests(SealLibraryCase):
    """整条读取计划：collab 库加多个成员库，四种开关下得到的计划相同。"""

    def collab(self, task_dir):
        path = task_dir / "collab.db"
        sqlite3.connect(str(path)).close()
        tr.prepare_team_terminal_registry(path)
        tf.prepare_team_terminal_facts(path)
        writer = borrowed(path, begin="BEGIN IMMEDIATE")
        try:
            tr.register_protocol_on(writer, task_id="task-seals", task_instance_id=INSTANCE,
                                    owner_user_id=1, owner_library_id=OWNER_LIBRARY,
                                    creation_path="trusted_new_task")
            writer.commit()
        finally:
            release(writer)
        return path

    def member(self, task_dir, uid, *, with_f1=True):
        path = task_dir / f"members/u{uid}/library.db"
        path.parent.mkdir(parents=True)
        with closing(sqlite3.connect(str(path))) as conn, conn:
            conn.execute(META_DDL)
            conn.execute("INSERT INTO team_vote_revision_meta (singleton, format_version,"
                         " library_id, seeded_stage1, seeded_stage2, advances)"
                         " VALUES (1, 2, ?, 0, 0, 0)", (LIB[uid],))
        if with_f1:
            tf.prepare_team_terminal_facts(path)
        return path

    def register(self, collab, *, uid, task_dir, member):
        token = tsl.make_source_identity(task_dir=task_dir, source_path=member,
                                         source_user_id=uid, source_library_id=LIB[uid])
        writer = borrowed(collab, begin="BEGIN IMMEDIATE")
        try:
            tr.register_source_on(writer, task_instance_id=INSTANCE, source_user_id=uid,
                                  source_library_id=LIB[uid], source_path_identity=token,
                                  registration_id=f"reg-u{uid}")
            writer.commit()
        finally:
            release(writer)

    def plan(self, collab, *, task_dir, stage, item_keys):
        ctx = SimpleNamespace(info=SimpleNamespace(task_id="task-seals", dir=task_dir))
        conn = borrowed(collab)
        try:
            return tki.build_keyed_read_plan(
                ctx, collab_conn=conn, operation=TeamOperation(name="work_items_read", stage=stage),
                item_keys=item_keys)
        finally:
            release(conn)

    def build_task(self, count, name):
        """collab 见证一部分键；alice（成员）见证后半并和 collab 在 K0 上冲突；bob 没装封存表。"""
        task_dir = self.folder / name
        task_dir.mkdir()
        collab = self.collab(task_dir)
        excluded = {count // 4, count // 4 + 1, count // 4 + 2}
        seals = [("stage1", f"K{index}", "include") for index in range(count // 4)]
        seals += [("stage1", f"K{index}", "exclude") for index in sorted(excluded)]
        seals += [("stage2", f"K{index}", "include") for index in range(1, count // 4, 2)]
        add_seals(collab, seals)
        alice = self.member(task_dir, 2)
        add_seals(alice, [("stage1", f"K{index}", "include") for index in range(count // 2, count)]
                  + [("stage1", "K0", "include", LATER)], origin="actor")
        bob = self.member(task_dir, 9, with_f1=False)
        self.register(collab, uid=2, task_dir=task_dir, member=alice)
        self.register(collab, uid=9, task_dir=task_dir, member=bob)
        return collab, task_dir, alice, excluded

    def test_the_whole_plan_is_the_same_with_the_switches_off_and_on(self):
        for count in (31, 32, 40):
            with self.subTest(keys=count):
                collab, task_dir, alice, excluded = self.build_task(count, f"task-{count}")
                plans = []
                for bulk, once in MODES:
                    with switches(bulk=bulk, once=once):
                        plans.append(self.plan(collab, task_dir=task_dir, stage="fulltext",
                                               item_keys=keys(count)))
                for other in plans[1:]:
                    self.assertEqual(other, plans[0])
                plan = plans[0]
                self.assertEqual(sorted(plan.issues), [("stage1", "K0")])     # 两库不是同一枚 seal
                self.assertEqual(plan.issues[("stage1", "K0")].reason, "conflicting_seals")
                self.assertNotIn(("stage1", "K0"), plan.witnesses)
                self.assertIsNone(plan.witnesses[("stage1", "K1")].source_path)      # collab 见证
                self.assertEqual(plan.witnesses[("stage1", f"K{count - 1}")].source_path, alice.resolve())
                for index in excluded:                                   # stage1 判 exclude：stage2 不查
                    self.assertNotIn(("stage2", f"K{index}"), plan.witnesses)
                    self.assertNotIn(("stage2", f"K{index}"), plan.issues)
                self.assertEqual({uid for uid, _ in plan.live_dependencies}, {2, 9})  # 两个成员都是已核的 active 来源
                last = ("stage2", f"K{count - 1}")                    # 没见证的键挂在各成员的读依赖上
                self.assertTrue(all(last[1] in plan.live_dependencies[(uid, "stage2")]
                                    for uid in (2, 9)))

    def test_bulk_is_used_for_a_whole_domain_and_not_below_the_threshold(self):
        with switches(bulk=True, once=True), counted(tki, "read_seal_on") as one_by_one:
            collab, task_dir, _, _ = self.build_task(40, "bulk-40")
            self.plan(collab, task_dir=task_dir, stage="fulltext", item_keys=keys(40))
            self.assertEqual(one_by_one.call_count, 0)
        with switches(bulk=False, once=True), counted(tki, "read_seal_on") as one_by_one:
            collab, task_dir, _, _ = self.build_task(40, "one-by-one-40")
            self.plan(collab, task_dir=task_dir, stage="fulltext", item_keys=keys(40))
            self.assertEqual(one_by_one.call_count, 155)              # collab 77 + alice 77 + bob 1
        with switches(bulk=True, once=True), counted(tki, "read_seal_on") as one_by_one:
            collab, task_dir, _, _ = self.build_task(31, "small-31")
            self.plan(collab, task_dir=task_dir, stage="fulltext", item_keys=keys(31))
            self.assertEqual(one_by_one.call_count, 59)               # collab 只有 31 个键：逐条读 59 次；
                                                                     # 两个成员库各有 59 个目标：整段读


if __name__ == "__main__":
    unittest.main()
