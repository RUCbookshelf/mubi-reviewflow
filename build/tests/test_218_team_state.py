# -*- coding: utf-8 -*-
"""2.1.8 团队任务的全队工作域算一次记住，写过了再重算（custom_backend.team_progress）。

团队任务的进度（进度接口、团队进度表、保存的回执）要把全队每个条目到了哪一步
算一遍：读属主库、协作库和每个成员的库，量随条目数和成员数增长。它只在有人
写了任务数据之后才会变，所以现在把算出来的结果记住：

- 哪个任务写过了，看这个任务的写入流水（custom_backend.task_writes）：写请求
  开始、结束时中间件各记一笔，后台任务用 ``writing`` 声明一段；
- 流水没走就直接再用记住的结果；走的都是「保存了一个条目的决定」，就只把这些
  条目重算一遍；别的写入之后整个重算；
- 任务级的几样输入（设置、来源、文献目录版本、标题复核、名册、已归档的报告、
  全文未获取的报告）每次都对一遍，不经过流水的改动也能发现；记住的结果放久了
  也整个重算；
- 归档和未获取这两份是必须读到的东西：读不了就照整个重算时一样报错（进度接口
  503），不拿记住的结果顶替；
- 文献目录也一样：读不了，或者抬目录版本的触发器没有都装在文献表上（名字在、
  却不再抬版本的空触发器也算），就不拿记住的结果，每次整个重算。触发器被删掉
  又装回来之间文献被人改过，目录版本看不出来，靠库的结构版本发现；
- 记住的结果最长用 10 分钟：属主库只坏了后面某一页时，核对里读一行看不出来，
  最迟到时由整个重算报错（和个人进度是同一个时限）。

本文件分三层钉住：
- 写入流水本身：一笔写请求怎么记、保存了条目怎么记、说不清改了什么怎么记；
- 真实的团队任务上，开关打开时的结果与开关关闭时（每次整个重算）相同：一串
  保存、撤销、邀请成员、改设置、改来源范围、记全文未获取之后，进度接口、
  团队进度表、保存回执都相同；没有写入时不重算；一次保存只读被保存的那一个
  条目；两个人同时保存也相同；重放的保存请求、打开裁决页各算什么；
- 什么时候整个重算（把算和更新换成可数的替身，逐种情况看走哪条路）：别的
  写入、说不清的写入、还有写入在进行、任务级的输入被直接改动、流水的记录
  已经不在、更新失败、放得太久。
"""
from __future__ import annotations

import dataclasses
import importlib
import json
import os
import sqlite3
import sys
import threading
import unittest
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from coscreen import runtime_switches  # noqa: E402
from custom_backend import task_writes  # noqa: E402
from custom_backend import team_progress  # noqa: E402
import test_218_progress_from_decisions as personal_progress  # noqa: E402

_UPSERT_LIBRARY = (
    "INSERT INTO team_vote_revision_meta (singleton, format_version,"
    " library_id, seeded_stage1, seeded_stage2, advances)"
    " VALUES (1, 2, ?, 0, 0, 0) ON CONFLICT(singleton) DO UPDATE SET"
    " library_id=excluded.library_id")
_INSERT_ARTICLE = (
    "INSERT INTO articles (zotero_key, title, is_duplicate_of, import_order)"
    " VALUES (?, ?, NULL, ?)")
_LATCH = "UPDATE workflow_state SET team_latched=1 WHERE singleton=1"
#: 属主库里抬文献目录版本的三个触发器（coscreen.review_workflow._SCHEMA）。
CATALOG_TRIGGERS = ("workflow_catalog_insert", "workflow_catalog_update",
                    "workflow_catalog_delete")
KEYS = [f"TSQ{index:02d}" for index in range(1, 28)]
MANY = [f"TSX{index:04d}" for index in range(600)]   # 比流水留下的记录数还多
PASSWORD = "Tsq-Remember-2026"


def _body_of(resp):
    """接口的回答；不是 JSON 的（没被接住的 500）给原文。"""
    try:
        return resp.json()
    except ValueError:
        return resp.text


def _answered(send):
    """发一个请求的原样结果：(状态码, 回答)；没被接住的异常给 ("raised", 异常类型, 原文)。
    测试客户端把这种异常直接抛出来（真实服务器上是 500）。"""
    try:
        resp = send()
    except Exception as error:  # noqa: BLE001 - 要比较的正是抛没抛、抛的什么
        return "raised", type(error).__name__, str(error)
    return resp.status_code, _body_of(resp)


def _borrowed_writer(path):
    conn = sqlite3.connect(str(path), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("BEGIN IMMEDIATE")
    return conn


def _finished(task_id, change=None, *, unknown=False):
    """流水里记一笔已经结束的写入（不经 HTTP）。"""
    span = task_writes.begin()
    token = task_writes.hold(span)
    task_writes.bind(span, task_id)
    if change is not None:
        task_writes.note_saved(*change)
    elif unknown:
        task_writes.note_unknown()
    task_writes.release(token)
    task_writes.end(span)


_ACCOUNTS: dict[str, dict] = {}


def _account(name):
    """账号建一次，后面的测试类复用（同一个测试进程里用户名不能重复建）。"""
    if name not in _ACCOUNTS:
        auth_mod = importlib.import_module("custom_backend.auth")
        user = auth_mod.create_user(name, PASSWORD)
        _ACCOUNTS[name] = {"user_id": user["id"], "username": user["username"],
                           "token": auth_mod.create_access_token(user["id"], user["username"])}
    return _ACCOUNTS[name]


class WriteLogTests(unittest.TestCase):
    """写入流水本身（custom_backend.task_writes）。"""

    def setUp(self):
        task_writes._TASKS.clear()
        task_writes._OUTSIDE = 0
        self.addCleanup(task_writes._TASKS.clear)

    def state(self, task="t"):
        return task_writes.state_of(task)

    def test_a_write_request_is_one_line_in_the_task_log(self):
        span = task_writes.begin()
        self.assertEqual(self.state().active, frozenset())
        token = task_writes.hold(span)
        task_writes.bind(span, "t")
        self.assertEqual(len(self.state().active), 1)
        self.assertEqual(self.state().done, 0)          # 还在写：流水没走
        task_writes.release(token)
        task_writes.end(span)
        state = self.state()
        self.assertEqual((state.done, state.active, state.outside), (1, frozenset(), 0))
        self.assertEqual([(item.index, item.change, item.applied) for item in state.finished],
                         [(1, None, False)])

    def test_a_request_that_never_reaches_a_task_leaves_no_trace(self):
        for _ in range(3):                              # 没登录、没权限、任务不存在：都是这种
            span = task_writes.begin()
            task_writes.end(span)
        self.assertEqual(self.state(), task_writes.WriteState(0, 0, frozenset(), (), 1, 0))

    def test_a_saved_decision_is_remembered_with_its_stage_and_record(self):
        span = task_writes.begin()
        token = task_writes.hold(span)
        task_writes.note_saved("screen", "K1")          # 还没绑到任务上：不算
        task_writes.bind(span, "t")
        task_writes.note_saved("screen", "K1")
        task_writes.release(token)
        task_writes.end(span)
        self.assertEqual([item.change for item in self.state().finished], [("screen", "K1")])

    def test_two_saved_decisions_in_one_request_cannot_be_told_apart(self):
        span = task_writes.begin()
        token = task_writes.hold(span)
        task_writes.bind(span, "t")
        task_writes.note_saved("screen", "K1")
        task_writes.note_saved("fulltext", "K2")
        task_writes.release(token)
        task_writes.end(span)
        change = self.state().finished[0].change
        self.assertIsNotNone(change)
        self.assertFalse(change[0])                     # 说不清改了哪些：整个重算

    def test_a_write_nobody_can_describe_is_remembered_as_unknown(self):
        span = task_writes.begin()
        token = task_writes.hold(span)
        task_writes.bind(span, "t")
        task_writes.note_unknown()
        task_writes.note_saved("screen", "K1")
        task_writes.release(token)
        task_writes.end(span)
        change = self.state().finished[0].change
        self.assertFalse(change[0])

    def test_a_replayed_receipt_did_not_write_anything(self):
        span = task_writes.begin()
        token = task_writes.hold(span)
        task_writes.bind(span, "t")
        task_writes.note_untouched()
        task_writes.release(token)
        task_writes.end(span)
        self.assertEqual(self.state(), task_writes.WriteState(
            0, 0, frozenset(), (), 1, task_writes._TASKS["t"].identity))

    def test_a_request_that_saved_and_then_said_it_wrote_nothing_still_counts(self):
        span = task_writes.begin()
        token = task_writes.hold(span)
        task_writes.bind(span, "t")
        task_writes.note_saved("screen", "K1")
        task_writes.note_untouched()
        task_writes.release(token)
        task_writes.end(span)
        self.assertEqual([(item.index, item.change) for item in self.state("t").finished],
                         [(1, ("screen", "K1"))])

    def test_a_write_that_only_touched_a_member_library_is_remembered_as_such(self):
        with task_writes.writing("t"):
            task_writes.note_member_library()
        self.assertEqual([(item.index, item.change, item.member_library) for item in self.state().finished],
                         [(1, None, True)])
        with task_writes.writing("t"):                     # 别的写入照旧：没这个标记
            pass
        self.assertEqual([item.member_library for item in self.state().finished], [True, False])

    def test_a_read_only_request_that_fails_is_not_a_write(self):
        span = task_writes.begin()
        token = task_writes.hold(span)
        task_writes.bind(span, "t")
        task_writes.note_untouched()        # 一进来就记下；后面抛错了，没机会再记
        task_writes.release(token)
        task_writes.end(span)
        self.assertEqual((self.state().done, self.state().finished), (0, ()))

    def test_a_request_that_said_it_wrote_nothing_and_then_wrote_still_counts(self):
        for noted in (task_writes.note_unknown, lambda: task_writes.note_saved("screen", "K1")):
            span = task_writes.begin()
            token = task_writes.hold(span)
            task_writes.bind(span, "t")
            task_writes.note_untouched()
            noted()
            task_writes.release(token)
            task_writes.end(span)
        self.assertEqual(self.state().done, 2)
        # 「说不清改了什么」的那一次照常记下：和别的不是保存单个条目的写入一样，change 是 None。
        self.assertEqual([item.change for item in self.state().finished],
                         [None, ("screen", "K1")])
        span = task_writes.begin()
        task_writes.outside(span)
        task_writes.end(span)
        span = task_writes.begin()
        task_writes.end(span)                           # 走到处理代码之前就被挡下的不算
        self.assertEqual(self.state("a").outside, 1)
        self.assertEqual(self.state("b").outside, 1)

    def test_a_declared_background_write_counts_for_its_task(self):
        seen = []
        with task_writes.writing("t") as span:
            seen.append((task_writes.current() is span, len(self.state().active), self.state().done))
            task_writes.note_saved("screen", "K3")
        self.assertEqual(seen, [(True, 1, 0)])
        self.assertIsNone(task_writes.current())
        self.assertEqual([(item.index, item.change) for item in self.state().finished],
                         [(1, ("screen", "K3"))])
        with task_writes.writing():                     # 说不清是哪个任务
            pass
        self.assertEqual(self.state("t").outside, 1)
        self.assertEqual(self.state("t").done, 1)

    def test_a_declared_background_write_ends_even_when_the_work_fails(self):
        with self.assertRaises(RuntimeError):
            with task_writes.writing("t"):
                raise RuntimeError("the work failed")
        state = self.state()
        self.assertEqual((state.done, state.active), (1, frozenset()))   # 写没写完说不清：照记一笔

    def test_a_save_already_counted_in_is_not_counted_again_when_it_ends(self):
        with task_writes.writing("t") as span:
            task_writes.note_saved("screen", "K4")
            task_writes.mark_applied(span)
        self.assertEqual([(item.change, item.applied) for item in self.state().finished],
                         [(("screen", "K4"), True)])

    def test_the_log_keeps_only_the_last_few_hundred_writes(self):
        for _ in range(task_writes.KEPT + 5):
            span = task_writes.begin()
            token = task_writes.hold(span)
            task_writes.bind(span, "t")
            task_writes.release(token)
            task_writes.end(span)
        state = self.state()
        self.assertEqual(state.done, task_writes.KEPT + 5)
        self.assertEqual(len(state.finished), task_writes.KEPT)
        self.assertEqual((state.finished[0].index, state.kept_from), (6, 6))

    def test_logs_of_tasks_that_are_not_being_written_are_forgotten_when_there_are_too_many(self):
        for index in range(task_writes._TASKS_LIMIT + 1):
            span = task_writes.begin()
            token = task_writes.hold(span)
            task_writes.bind(span, f"t{index}")
            task_writes.release(token)
            task_writes.end(span)
        self.assertEqual(len(task_writes._TASKS), task_writes._TASKS_LIMIT)

    def test_a_task_whose_log_is_dropped_starts_counting_from_zero(self):
        _finished("t", ("screen", "K1"))
        first = self.state()
        task_writes._TASKS.pop("t")                     # 任务太多时被忘掉的那个
        _finished("t", ("screen", "K2"))
        again = self.state()
        self.assertEqual((again.done, again.log == first.log), (1, False))   # 新的一份，另一个编号

    def test_one_thread_does_not_see_another_thread_s_write(self):
        seen = []
        with task_writes.writing("t"):
            thread = threading.Thread(target=lambda: seen.append(task_writes.current()))
            thread.start()
            thread.join()
        self.assertEqual(seen, [None])


class SealedOnlyTests(unittest.TestCase):
    """一次保存附带封存记录时，哪些算「只动了被保存的这一条」。"""

    @staticmethod
    def _seal(key):
        return {"kind": "unanimous", "trigger": "last_vote", "stage": "stage1",
                "item_key": key, "seal_id": f"seal-{key}"}

    def test_seals_about_the_saved_record_only(self):
        from custom_backend import main as main_mod

        only = main_mod._sealed_only
        self.assertTrue(only(None, "K1"))              # 这一票不是最后一票：没有封存
        self.assertTrue(only([], "K1"))
        self.assertTrue(only([self._seal("K1")], "K1"))
        self.assertFalse(only([self._seal("K1"), self._seal("K2")], "K1"))   # 别的条目也被封存了
        self.assertFalse(only([self._seal("K2")], "K1"))
        self.assertFalse(only(["not-a-record"], "K1"))


class _TeamTask(unittest.TestCase):
    """真实的团队任务：属主（可筛选）加一名筛选成员，服务器模式。"""

    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient

        from custom_backend import auth as auth_mod
        from custom_backend import main as main_mod

        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.addClassCleanup(cls.client.__exit__, None, None, None)
        cls.main_mod = main_mod
        cls.runtime = main_mod.app.state.review_workflow
        cls.users = {name: dict(_account(name)) for name in ("tsqowner", "tsqb", "tsqc")}
        saved = os.environ.get("REVIEWFLOW_MODE")
        os.environ["REVIEWFLOW_MODE"] = "server"
        cls.addClassCleanup(cls._restore_mode, saved)
        cls._build_team()

    @staticmethod
    def _restore_mode(saved):
        if saved is None:
            os.environ.pop("REVIEWFLOW_MODE", None)
        else:
            os.environ["REVIEWFLOW_MODE"] = saved

    @classmethod
    def _auth(cls, name):
        return {"Authorization": "Bearer " + cls.users[name]["token"]}

    @classmethod
    def _build_team(cls):
        collab = importlib.import_module("coscreen.task_collaboration")
        cdb = importlib.import_module("coscreen.db")
        wf = importlib.import_module("coscreen.review_workflow")
        tasks = importlib.import_module("coscreen.tasks")
        tf = importlib.import_module("coscreen.team_terminal_facts")
        tr = importlib.import_module("coscreen.team_terminal_registry")
        receipts = importlib.import_module("coscreen.team_flow_receipts")
        tsl = importlib.import_module("custom_backend.team_source_lifecycle")
        coding_evidence = importlib.import_module("coscreen.coding_evidence")

        owner = cls.users["tsqowner"]
        owner_uid = owner["user_id"]
        cls.task_id = cls.client.post(
            "/api/tasks", json={"name": "tsq-" + uuid.uuid4().hex[:8]},
            headers=cls._auth("tsqowner")).json()["task_id"]
        task_dir = tasks.find_task(cls.task_id, cls.main_mod.DATA_DIR).dir
        collab_path = collab.shared_store_path(task_dir)
        if not collab_path.is_file():
            collab.initialize_task_store(
                task_dir, task_id=cls.task_id, owner_user_id=owner_uid,
                owner_username=owner["username"])
        collab.set_business_role(collab_path, actor_user_id=owner_uid,
                                 user_id=owner_uid, business_role="reconciler",
                                 task_id=cls.task_id)
        slug = tasks.slugify_screener
        cls.user_db = {"tsqowner": task_dir / f"{slug(owner['username'])}.db",
                       "tsqb": task_dir / f"{slug(cls.users['tsqb']['username'])}.db"}
        uid = cls.users["tsqb"]["user_id"]
        collab.grant_role(collab_path, actor_user_id=owner_uid, user_id=uid,
                          role="coder", task_id=cls.task_id)
        collab.set_business_role(collab_path, actor_user_id=owner_uid,
                                 user_id=uid, business_role="coder", task_id=cls.task_id)
        articles = [(key, f"TSQ {key}", index) for index, key in enumerate(KEYS)]
        for name, path in cls.user_db.items():
            cdb.init_db(path)
            wf.migrate(path)
            tf.prepare_team_terminal_facts(path)
            receipts.prepare_team_flow_receipts(path)
            coding_evidence.ensure_fields(path)
            conn = sqlite3.connect(str(path), timeout=15)
            try:
                conn.execute("PRAGMA foreign_keys=ON")
                if name != "tsqowner":
                    conn.execute(_UPSERT_LIBRARY, ("%032x" % cls.users[name]["user_id"],))
                conn.executemany(_INSERT_ARTICLE, articles)
                if name == "tsqowner":
                    conn.execute(_LATCH)
                conn.commit()
            finally:
                conn.close()
        tr.prepare_team_terminal_registry(collab_path)
        importlib.import_module(
            "coscreen.screening_arbitration"
        ).prepare_arbitration_attestation_storage(collab_path)
        importlib.import_module(
            "coscreen.arbitration_session"
        ).prepare_team_session_storage(str(collab_path))
        with closing(sqlite3.connect(str(collab_path))) as conn:
            row = conn.execute(
                "SELECT task_instance_id FROM main.team_task_protocol LIMIT 1").fetchone()
        assert row is not None, "team protocol row missing"
        instance_id = row[0]
        tf.prepare_team_terminal_facts(collab_path)
        receipts.prepare_team_flow_receipts(collab_path)
        uid = cls.users["tsqb"]["user_id"]
        token = tsl.make_source_identity(
            task_dir=task_dir, source_path=cls.user_db["tsqb"],
            source_user_id=uid, source_library_id="%032x" % uid)
        writer = _borrowed_writer(collab_path)
        try:
            tr.register_source_on(
                writer, task_instance_id=instance_id, source_user_id=uid,
                source_library_id="%032x" % uid, source_path_identity=token,
                registration_id="reg-tsq-b")
            writer.commit()
        finally:
            writer.close()
        cls.collab_path = collab_path
        toggle = cls.client.put(
            f"/api/tasks/{cls.task_id}/collaboration/members/{owner_uid}/screening",
            json={"screening_enabled": True}, headers=cls._auth("tsqowner"))
        assert toggle.status_code == 200, toggle.text

    def setUp(self):
        team_progress._DOMAINS.clear()
        self.addCleanup(team_progress._DOMAINS.clear)

    # -- helpers (shared by the tests over real data) ------------------------
    def _vote(self, name, key, stage="screen", decision="include", expect=200):
        route = "decisions" if stage == "screen" else "stage2/decisions"
        resp = self.client.post(
            f"/api/tasks/{self.task_id}/{route}",
            json={"zotero_key": key, "decision": decision, "reason": "", "notes": "", "tags": None},
            headers=self._auth(name))
        if expect is not None:
            self.assertEqual(resp.status_code, expect, (name, key, stage, resp.text[:300]))
        return resp

    def _domains(self, remembered=True):
        with mock.patch.object(runtime_switches, "TEAM_STATE_REMEMBERED", remembered):
            return team_progress.queue_stage_domains(self.runtime, self.task_id, self.users["tsqb"])

    def _progress(self, name, remembered=True):
        with mock.patch.object(runtime_switches, "TEAM_STATE_REMEMBERED", remembered):
            resp = self.client.get(f"/api/tasks/{self.task_id}/progress", headers=self._auth(name))
        self.assertEqual(resp.status_code, 200, resp.text)
        return resp.json()

    def _team_rows(self, remembered=True):
        with mock.patch.object(runtime_switches, "TEAM_STATE_REMEMBERED", remembered):
            resp = self.client.get(f"/api/tasks/{self.task_id}/team-progress",
                                   headers=self._auth("tsqowner"))
        self.assertEqual(resp.status_code, 200, resp.text)
        return resp.json()["members"]

    def _team_table(self, remembered=True):
        """团队进度表接口的原样回答。不断言状态码。"""
        with mock.patch.object(runtime_switches, "TEAM_STATE_REMEMBERED", remembered):
            return _answered(lambda: self.client.get(
                f"/api/tasks/{self.task_id}/team-progress", headers=self._auth("tsqowner")))

    def _reads(self, name, remembered=True):
        """一个成员读进度接口和三个阶段的工作队列接口：{读法: 原样回答}。不断言状态码。"""
        routes = {"progress": "progress", **{stage: f"work-queue/{stage}" for stage in
                                             ("screen", "fulltext", "coding")}}
        with mock.patch.object(runtime_switches, "TEAM_STATE_REMEMBERED", remembered):
            return {read: _answered(lambda route=route: self.client.get(
                f"/api/tasks/{self.task_id}/{route}", headers=self._auth(name)))
                    for read, route in routes.items()}

    def _save(self, name, key, remembered=True):
        """一次保存的原样回执。不断言状态码。"""
        with mock.patch.object(runtime_switches, "TEAM_STATE_REMEMBERED", remembered):
            return _answered(lambda: self._vote(name, key, expect=None))

    def _receipt_of_a_save(self, key, remembered=True):
        """保存一条（撤销由调用方安排），取回执里前后两次可以比较的部分：
        (状态码, 进度块, 「归档状态未知」的标记)。"""
        receipt = self._save("tsqb", key, remembered)
        body = receipt[1] if isinstance(receipt[1], dict) else {}
        return receipt[0], body.get("progress"), body.get("archive_state_unknown")

    def assert_same(self, label):
        self.assertIsNotNone(self._domains(), label)       # 按键通道可用：确实是团队工作域
        self.assertEqual(self._domains(), self._domains(remembered=False), label)
        for name in ("tsqowner", "tsqb"):
            self.assertEqual(self._progress(name), self._progress(name, remembered=False),
                             f"{label} / progress of {name}")
        self.assertEqual(self._team_rows(), self._team_rows(remembered=False), f"{label} / team rows")

    def _save_settings(self, change):
        """属主保存一次工作流设置；``change(stages)`` 改阶段设置，不改就原样再存一次。"""
        settings = self._settings()
        stages = {name: {"mode": value["mode"], "source_ids": value["source_ids"]}
                  for name, value in settings["stages"].items()}
        change(stages)
        saved = self.client.put(
            f"/api/tasks/{self.task_id}/workflow-settings",
            json={"expected_version": settings["version"], "stages": stages,
                  "evidence_required_field_ids": settings["evidence_required_field_ids"]},
            headers=self._auth("tsqowner"))
        self.assertEqual(saved.status_code, 200, saved.text)

    def _settings(self):
        resp = self.client.get(f"/api/tasks/{self.task_id}/workflow-settings",
                               headers=self._auth("tsqowner"))
        self.assertEqual(resp.status_code, 200, resp.text)
        return resp.json()

    @contextmanager
    def _stage_modes(self, **modes):
        """暂时把某些阶段设成给定的模式，用完改回原来的。"""
        before = {name: value["mode"] for name, value in self._settings()["stages"].items()}
        self._save_settings(lambda stages: [stages[name].update(mode=mode)
                                            for name, mode in modes.items()])
        try:
            yield
        finally:
            self._save_settings(lambda stages: [stages[name].update(mode=mode)
                                                for name, mode in before.items()])


class RememberedTeamStateTests(_TeamTask):
    """真实团队任务上的记住结果：与每次整个重算相同，并且只在需要时重算。

    这些测试共用同一个任务（按方法名顺序执行），每个测试把自己改过的设置改回去。
    """

    def _undo(self, name, stage):
        latest = self.client.get(f"/api/tasks/{self.task_id}/undo/{stage}",
                                 headers=self._auth(name)).json()["latest"]
        undone = self.client.post(f"/api/tasks/{self.task_id}/undo/{stage}",
                                  json={"entry_id": latest["entry_id"]}, headers=self._auth(name))
        self.assertEqual(undone.status_code, 200, undone.text)

    def _invite(self, name):
        invited = self.client.post(
            f"/api/tasks/{self.task_id}/collaboration/invite",
            json={"username": self.users[name]["username"], "role": "coder"},
            headers=self._auth("tsqowner"))
        self.assertEqual(invited.status_code, 201, invited.text)
        role = self.client.put(
            f"/api/tasks/{self.task_id}/collaboration/business-role/{self.users[name]['user_id']}",
            json={"business_role": "coder"}, headers=self._auth("tsqowner"))
        self.assertEqual(role.status_code, 200, role.text)

    @contextmanager
    def _broken_table(self, rename_away, make_broken, drop_broken, rename_back):
        """属主库的一张表换成同名但缺列的坏结构（存储级读失败，不是替身）；用完换回来。"""

        def run(*statements):
            with closing(sqlite3.connect(str(self.user_db["tsqowner"]), timeout=15)) as conn, conn:
                for statement in statements:
                    conn.execute(statement)

        run(rename_away, make_broken)
        try:
            yield
        finally:
            run(drop_broken, rename_back)

    def _archive_table(self):
        """属主库建起归档表，列与产品里的定义相同（产品里由更正功能的迁移建；
        这里手搭的库没走到那一步）。"""
        with closing(sqlite3.connect(str(self.user_db["tsqowner"]), timeout=15)) as conn, conn:
            conn.execute("CREATE TABLE IF NOT EXISTS review_correction_report_archive("
                         " report_id TEXT PRIMARY KEY, operation_id TEXT NOT NULL,"
                         " basis TEXT NOT NULL DEFAULT '', archived_at TEXT NOT NULL)")

    def test_a_broken_archive_table_is_reported_not_covered_by_the_remembered_answer(self):
        self._archive_table()
        with mock.patch.object(runtime_switches, "TEAM_STATE_REMEMBERED", True):
            self.assertIn("TSQ22", self._domains()["screen"]["keys"])      # 全队工作域已经记住
            before = self._progress("tsqb")

            def broken():
                """属主库的归档表换成同名但缺列的坏结构（存储级读失败，不是替身）。"""
                return self._broken_table(
                    "ALTER TABLE review_correction_report_archive RENAME TO tsq_saved_archive",
                    "CREATE TABLE review_correction_report_archive("
                    " operation_id TEXT NOT NULL, basis TEXT NOT NULL DEFAULT '', archived_at TEXT NOT NULL)",
                    "DROP TABLE review_correction_report_archive",
                    "ALTER TABLE tsq_saved_archive RENAME TO review_correction_report_archive")

            with broken():
                for name in ("tsqowner", "tsqb"):
                    resp = self.client.get(f"/api/tasks/{self.task_id}/progress",
                                           headers=self._auth(name))
                    self.assertEqual(resp.status_code, 503, (name, resp.text[:200]))
                    self.assertEqual(resp.json()["detail"]["error_code"], "storage_unavailable", name)
                    self.assertNotIn("TSQ22", resp.text, name)
                resp = self.client.get(f"/api/tasks/{self.task_id}/team-progress",
                                       headers=self._auth("tsqowner"))
                self.assertEqual(resp.status_code, 503, resp.text[:200])
                # 三个阶段的工作队列也要读归档表：一样报错，开关打开与关闭相同
                for name in ("tsqowner", "tsqb"):
                    reads = self._reads(name)
                    self.assertTrue(all(status != 200 for status, _ in reads.values()), reads)
                    self.assertEqual(reads, self._reads(name, remembered=False), name)
                # 保存是成功的：读不了归档表时回执里带上 archive_state_unknown
                saved = self._receipt_of_a_save("TSQ26")
                self.assertEqual((saved[0], saved[2]), (200, True), saved)
            self._undo("tsqb", "screen")                                 # 撤销要等表修好
            with broken():
                self.assertEqual(self._receipt_of_a_save("TSQ26", remembered=False), saved)
            self._undo("tsqb", "screen")
            self.assertEqual(self._progress("tsqb"), before)              # 表修好了：照常

    def test_progress_reports_a_broken_retrieval_table_instead_of_the_remembered_answer(self):
        """进度接口读不了检索记录时照整个重算时一样报错。团队进度表（/team-progress）
        读不了检索记录时同样报错，开关打开与关闭相同；工作区总览的团队读数读的也是它。"""
        owner_db = self.user_db["tsqowner"]
        with mock.patch.object(runtime_switches, "TEAM_STATE_REMEMBERED", True):
            # 保证这张表在，但库里没有「全文未获取」的报告：记住的结果里未获取是空的，
            # 坏表只能靠「读不了」本身发现，不能靠对不上号触发重算。
            self._record_retrieval(owner_db, "TSQ22", "retrieved")
            try:
                before = self._progress("tsqb")                           # 结果已经记住
                self.assertNotIn("not_retrieved", before["stage2"])

                def broken():
                    """属主库的全文获取表换成同名但缺列的坏结构（存储级读失败，不是替身）。"""
                    return self._broken_table(
                        "ALTER TABLE review_report_retrieval RENAME TO tsq_saved_retrieval",
                        "CREATE TABLE review_report_retrieval(report_id TEXT)",
                        "DROP TABLE review_report_retrieval",
                        "ALTER TABLE tsq_saved_retrieval RENAME TO review_report_retrieval")

                with broken():
                    for name in ("tsqowner", "tsqb"):
                        resp = self.client.get(f"/api/tasks/{self.task_id}/progress",
                                               headers=self._auth(name))
                        self.assertEqual(resp.status_code, 503, (name, resp.text[:200]))
                        self.assertEqual(resp.json()["detail"]["error_code"], "storage_unavailable",
                                         name)
                    for remembered in (True, False):
                        status, table = self._team_table(remembered=remembered)
                        self.assertEqual(status, 503, table)               # 团队进度表同样报错
                        self.assertEqual(table["detail"]["error_code"], "storage_unavailable")
                    resp = self.client.get(f"/api/tasks/{self.task_id}/workspace-overview",
                                           headers=self._auth("tsqowner"))
                    self.assertEqual(resp.status_code, 503, resp.text[:200])  # 工作区总览读的也是它
                    for name in ("tsqowner", "tsqb"):
                        reads = self._reads(name)
                        self.assertEqual(reads["fulltext"][0], 503, reads["fulltext"])   # 复筛要读它
                        self.assertEqual(reads, self._reads(name, remembered=False), name)
                    saved = self._receipt_of_a_save("TSQ26")              # 保存回执照常
                    self.assertEqual((saved[0], saved[2]), (200, None), saved)
                self._undo("tsqb", "screen")                             # 撤销等表修好再做
                with broken():
                    self.assertEqual(self._receipt_of_a_save("TSQ26", remembered=False), saved)
                self._undo("tsqb", "screen")
                self.assertEqual(self._progress("tsqb"), before)          # 表修好了：照常
            finally:
                with closing(sqlite3.connect(str(owner_db), timeout=15)) as conn, conn:
                    conn.execute("DELETE FROM review_report_retrieval WHERE report_id=?", ("TSQ22",))

    def _catalogue_definition(self):
        """属主库文献表此刻的建表语句（照它另建一张列相同的表）。"""
        with closing(sqlite3.connect(str(self.user_db["tsqowner"]), timeout=15)) as conn:
            return conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='articles'").fetchone()[0]

    def _catalogue_triggers(self):
        """属主库此刻抬目录版本的三个触发器的建触发器语句（照它们原样装回去）。"""
        with closing(sqlite3.connect(str(self.user_db["tsqowner"]), timeout=15)) as conn:
            statements = [row[0] for row in conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name='articles'"
                " AND name IN (?,?,?) ORDER BY name", CATALOG_TRIGGERS)]
        self.assertEqual(len(statements), len(CATALOG_TRIGGERS), statements)
        return statements

    @contextmanager
    def _owner_library_changed(self, statements, restore):
        """属主库被人绕过产品改动（存储上真实的改动，不是替身）；用完改回去。"""

        def run(lines):
            with closing(sqlite3.connect(str(self.user_db["tsqowner"]), timeout=15)) as conn:
                conn.executescript(";\n".join(lines) + ";")

        run(statements)
        try:
            yield
        finally:
            run(restore)

    def _counts(self):
        """数整个重算跑了多少次。"""
        return mock.patch.object(team_progress, "_count_domains",
                                wraps=team_progress._count_domains)

    @contextmanager
    def _owner_file_damaged(self, noticed=None, what="the article table is damaged at its first record"):
        """属主库的文件坏了一页：默认是文献目录第一行所在的那页；给了 ``noticed`` 就挑它认的
        那一页。库的结构不动。用完按字节改回去。"""
        library = self.user_db["tsqowner"]
        with closing(sqlite3.connect(str(library), timeout=15)) as conn:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        original = library.read_bytes()
        try:
            if noticed is None:
                personal_progress.damage_the_first_records_page(library)
            else:
                personal_progress.damage_a_page(library, noticed, what)
            yield
        finally:
            with closing(sqlite3.connect(str(library), timeout=15)) as conn:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            library.write_bytes(original)

    def test_damage_at_the_start_of_the_catalogue_is_reported_not_covered_by_the_remembered_answer(self):
        """属主库的文件坏在文献目录第一行所在的页上：读不了就是读不了。记住的结果还在
        时限内也不用：开关打开与关闭回答相同，不拿记住的结果顶替。"""
        with mock.patch.object(runtime_switches, "TEAM_STATE_REMEMBERED", True):
            self.assertIn("TSQ22", self._domains()["screen"]["keys"])      # 全队工作域已经记住
            before = self._progress("tsqb")
            with self._owner_file_damaged():
                self.assertIsNone(self._domains())                         # 属主库读不了：按键通道不可用
                self.assertEqual(self._team_table(), self._team_table(remembered=False))
                for name in ("tsqowner", "tsqb"):
                    reads = self._reads(name)
                    self.assertNotIn("TSQ22", str(reads), name)
                    self.assertEqual(reads, self._reads(name, remembered=False), name)
            self.assertEqual(self._progress("tsqb"), before)              # 文件改回去：照常

    def test_damage_in_the_archive_table_is_reported_not_covered_by_the_remembered_answer(self):
        """归档表所在的那一页坏了（库的结构没动）：用记住的结果之前照样要读它，读不了就
        照整个重算时一样报错。开关打开与关闭回答相同。"""
        self._archive_table()
        with mock.patch.object(runtime_switches, "TEAM_STATE_REMEMBERED", True):
            self.assertIn("TSQ22", self._domains()["screen"]["keys"])      # 全队工作域已经记住
            before = self._progress("tsqb")
            unreadable = personal_progress.unreadable_table(
                "SELECT report_id FROM review_correction_report_archive")   # 产品读归档键的那条
            with self._owner_file_damaged(unreadable, "the archive table is unreadable"):
                table = self._team_table()
                self.assertEqual(table[0], 503, table)
                self.assertEqual(table, self._team_table(remembered=False))
                for name in ("tsqowner", "tsqb"):
                    reads = self._reads(name)
                    self.assertEqual(reads["progress"][0], 503, reads["progress"])
                    self.assertEqual(reads, self._reads(name, remembered=False), name)
            self.assertEqual(self._progress("tsqb"), before)              # 文件改回去：照常

    def test_damage_in_the_retrieval_table_is_reported_by_progress_not_covered_by_the_remembered_answer(self):
        """全文获取表所在的那一页坏了（库的结构没动）：进度接口用记住的结果之前照样要读它，
        读不了就照整个重算时一样报错；团队进度表照旧只记日志、照常回答。开关打开与关闭
        回答相同。"""
        owner_db = self.user_db["tsqowner"]
        with mock.patch.object(runtime_switches, "TEAM_STATE_REMEMBERED", True):
            self._record_retrieval(owner_db, "TSQ22", "retrieved")        # 表在，但没有未获取的报告
            try:
                self.assertIn("TSQ22", self._domains()["screen"]["keys"])
                before = self._progress("tsqb")
                unreadable = personal_progress.unreadable_table(
                    "SELECT report_id FROM review_report_retrieval WHERE status='not_retrieved'")
                with self._owner_file_damaged(unreadable, "the retrieval table is unreadable"):
                    self.assertEqual(self._team_table(), self._team_table(remembered=False))
                    for name in ("tsqowner", "tsqb"):
                        reads = self._reads(name)
                        self.assertEqual(reads["progress"][0], 503, reads["progress"])
                        self.assertEqual(reads, self._reads(name, remembered=False), name)
                self.assertEqual(self._progress("tsqb"), before)          # 文件改回去：照常
            finally:
                with closing(sqlite3.connect(str(owner_db), timeout=15)) as conn, conn:
                    conn.execute("DELETE FROM review_report_retrieval WHERE report_id=?", ("TSQ22",))

    def test_a_catalogue_that_cannot_be_read_is_reported_not_covered_by_the_remembered_answer(self):
        """属主库的文献目录被换成同名但缺列的表：读不了就是读不了。进度接口、团队进度表、
        三个工作队列、保存，开关打开与关闭回答相同（属主的进度读数报错），不拿记住的
        结果顶替。"""
        with mock.patch.object(runtime_switches, "TEAM_STATE_REMEMBERED", True):
            self.assertIn("TSQ22", self._domains()["screen"]["keys"])      # 全队工作域已经记住
            before = self._progress("tsqb")
            unreadable = self._broken_table(
                "ALTER TABLE articles RENAME TO tsq_saved_articles",
                "CREATE TABLE articles(zotero_key TEXT)",
                "DROP TABLE articles",
                "ALTER TABLE tsq_saved_articles RENAME TO articles")
            with unreadable:
                self.assertIsNone(self._domains())                         # 属主库读不了：按键通道不可用
                table = self._team_table()
                self.assertEqual(table[0], "raised", table)                # 团队进度表报错
                self.assertEqual(table, self._team_table(remembered=False))
                for name in ("tsqowner", "tsqb"):
                    reads = self._reads(name)
                    self.assertNotIn("TSQ22", str(reads), name)
                    self.assertEqual(reads, self._reads(name, remembered=False), name)
                owner = self._reads("tsqowner")
                self.assertEqual(owner["progress"][0], "raised", owner["progress"])
                receipt = self._save("tsqb", "TSQ23")
                refused = self._save("tsqb", "TSQ23", remembered=False)
                self.assertEqual(receipt, refused, "save receipt")        # 保存也读不了目录
                self.assertNotEqual(receipt[0], 200, receipt)
            self.assertEqual(self._progress("tsqb"), before)              # 表修好了：照常

    def test_a_catalogue_rebuilt_behind_the_product_is_counted_again(self):
        """文献表被人改名、另建一张列相同的空表：抬目录版本的触发器跟着改名的表走了，
        目录版本不会动，按版本记住的工作域就对不上真实的文献。这样的库每次都整个重算，
        开关打开与关闭读到的一样。"""
        rebuilt = self._broken_table("ALTER TABLE articles RENAME TO tsq_saved_articles",
                                     self._catalogue_definition(), "DROP TABLE articles",
                                     "ALTER TABLE tsq_saved_articles RENAME TO articles")
        with self._counts() as counted, \
                mock.patch.object(runtime_switches, "TEAM_STATE_REMEMBERED", True):
            before = self._domains()
            self.assertIn("TSQ22", before["screen"]["keys"])
            with rebuilt:
                empty = self._domains()
                self.assertEqual([empty[stage]["keys"] for stage in ("screen", "fulltext", "coding")],
                                 [[], [], []])
                self.assertEqual(counted.call_count, 2)                  # 版本靠不住：整个重算
                self._domains()
                self.assertEqual(counted.call_count, 3)                  # 再读一次：又整个重算
                for name in ("tsqowner", "tsqb"):
                    self.assertEqual(self._reads(name), self._reads(name, remembered=False), name)
            self.assertEqual(self._domains(), before)                    # 表改回去：照常

    #: 绕过产品往属主库加一条文献（目录触发器在不在都这么写）。
    _ADD_RECORD = ("INSERT INTO articles (zotero_key, title, is_duplicate_of, import_order)"
                   " VALUES ('TSQ29', 'TSQ 29', NULL, 28)")

    def test_records_added_behind_the_product_are_seen_while_the_catalogue_triggers_are_missing(self):
        """目录触发器被删掉的库：文献被人直接加进去，目录版本不会动。这样的库每次都整个
        重算，开关打开与关闭都读到此刻真实的文献。"""
        triggers = self._catalogue_triggers()
        missing = self._owner_library_changed(
            [f"DROP TRIGGER {name}" for name in CATALOG_TRIGGERS] + [self._ADD_RECORD],
            ["DELETE FROM articles WHERE zotero_key='TSQ29'", *triggers])
        with self._counts() as counted, \
                mock.patch.object(runtime_switches, "TEAM_STATE_REMEMBERED", True):
            before = self._domains()
            self.assertIn("TSQ22", before["screen"]["keys"])             # 全队工作域已经记住
            warmed = counted.call_count
            with missing:
                seen = self._domains()
                self.assertIn("TSQ29", seen["screen"]["keys"])
                self.assertEqual(counted.call_count, warmed + 1)
                self._domains()
                self.assertEqual(counted.call_count, warmed + 2)         # 触发器不在：每次都整个重算
                self.assertEqual(seen, self._domains(remembered=False))
                for name in ("tsqowner", "tsqb"):
                    self.assertEqual(self._reads(name), self._reads(name, remembered=False), name)
            self.assertEqual(self._domains(), before)                    # 改回去：照常

    def test_records_added_under_triggers_that_no_longer_bump_the_version_are_seen_at_the_next_read(self):
        """触发器名字还在、也还挂在文献表上，却不再抬目录版本（被换成了空触发器）：
        版本号看不出文献变没变。这样的库每次都整个重算，开关打开与关闭读到的一样。"""
        triggers = self._catalogue_triggers()
        silent = self._owner_library_changed(
            [f"DROP TRIGGER {name}" for name in CATALOG_TRIGGERS]
            + [f"CREATE TRIGGER {name} AFTER {event} ON articles BEGIN SELECT 1; END"
               for name, event in zip(CATALOG_TRIGGERS, ("INSERT", "UPDATE", "DELETE"))]
            + [self._ADD_RECORD],
            ["DELETE FROM articles WHERE zotero_key='TSQ29'",
             *[f"DROP TRIGGER {name}" for name in CATALOG_TRIGGERS], *triggers])
        with self._counts() as counted, \
                mock.patch.object(runtime_switches, "TEAM_STATE_REMEMBERED", True):
            before = self._domains()
            self.assertIn("TSQ22", before["screen"]["keys"])
            warmed = counted.call_count
            with silent:
                seen = self._domains()
                self.assertIn("TSQ29", seen["screen"]["keys"])
                self._domains()
                self.assertEqual(counted.call_count, warmed + 2)         # 版本号靠不住：每次都整个重算
                self.assertEqual(seen, self._domains(remembered=False))
            self.assertEqual(self._domains(), before)                    # 改回去：照常

    def test_records_added_while_the_triggers_were_missing_are_seen_once_the_triggers_are_back(self):
        """触发器被删掉的那段时间里文献被人直接加进去，之后触发器又装了回来：目录版本没有
        动，看不出目录变过；库的结构版本动了，下一次读取照样整个重算。"""
        triggers = self._catalogue_triggers()
        changed = self._owner_library_changed(
            [f"DROP TRIGGER {name}" for name in CATALOG_TRIGGERS]
            + [self._ADD_RECORD, *triggers],
            ["DELETE FROM articles WHERE zotero_key='TSQ29'"])
        with self._counts() as counted, \
                mock.patch.object(runtime_switches, "TEAM_STATE_REMEMBERED", True):
            before = self._domains()
            self.assertIn("TSQ22", before["screen"]["keys"])
            warmed = counted.call_count
            with changed:
                seen = self._domains()
                self.assertIn("TSQ29", seen["screen"]["keys"])            # 下一次读取就看到
                self.assertEqual(counted.call_count, warmed + 1)
                self._domains()
                self.assertEqual(counted.call_count, warmed + 1)         # 触发器装回来了：又能记住
                self.assertEqual(seen, self._domains(remembered=False))
            self.assertEqual(self._domains(), before)                    # 改回去：照常

    def test_a_write_outside_every_task_makes_every_task_count_again(self):
        full = mock.patch.object(team_progress, "_count_domains", wraps=team_progress._count_domains)
        with full as counted:
            self._domains()
            self.assertEqual(counted.call_count, 1)
            created = self.client.post("/api/tasks", json={"name": "tsq-other-" + uuid.uuid4().hex[:6]},
                                       headers=self._auth("tsqowner"))
            self.assertEqual(created.status_code, 201, created.text)
            self._domains()
            self.assertEqual(counted.call_count, 2)

    def test_a_change_of_the_task_level_inputs_is_noticed_without_any_request(self):
        collab = importlib.import_module("coscreen.task_collaboration")
        owner_uid = self.users["tsqowner"]["user_id"]
        full = mock.patch.object(team_progress, "_count_domains", wraps=team_progress._count_domains)
        with mock.patch.object(runtime_switches, "TEAM_STATE_REMEMBERED", True), full as counted:
            self._domains()
            self._vote("tsqb", "TSQ08")
            self._domains()
            self.assertEqual(counted.call_count, 1)          # 一次保存：只更新那一条
            with closing(sqlite3.connect(self.user_db["tsqowner"])) as conn, conn:
                conn.execute("UPDATE workflow_state SET version = version + 1 WHERE singleton=1")
            self._domains()
            self.assertEqual(counted.call_count, 2)          # 设置被人直接改了
            toggle = collab.set_member_screening
            toggle(self.collab_path, actor_user_id=owner_uid, user_id=owner_uid,
                   enabled=False, task_id=self.task_id)
            try:
                self._domains()
                self.assertEqual(counted.call_count, 3)      # 名册被人直接改了
            finally:
                toggle(self.collab_path, actor_user_id=owner_uid, user_id=owner_uid,
                       enabled=True, task_id=self.task_id)
            self._domains()
            self.assertEqual(counted.call_count, 4)
            stamp = "2026-12-09T00:00:00+00:00"
            with closing(sqlite3.connect(self.user_db["tsqowner"])) as conn, conn:   # 未结的同名核验
                conn.execute(
                    "INSERT INTO title_duplicate_reviews (review_id, normalized_title, status,"
                    " members_json, created_at, updated_at) VALUES (?,?,?,?,?,?)",
                    ("tsq-review", "norm tsq", "pending",
                     json.dumps([{"zotero_key": "TSQ08", "imported_in_batch": True}]), stamp, stamp))
                conn.execute(
                    "INSERT INTO title_duplicate_members (review_id, zotero_key, imported_in_batch)"
                    " VALUES (?,?,1)", ("tsq-review", "TSQ08"))
            domains = self._domains()
            self.assertEqual(counted.call_count, 5)      # 标题复核被人直接改了
            self.assertNotIn("TSQ08", domains["screen"]["keys"])
            with closing(sqlite3.connect(self.user_db["tsqowner"])) as conn, conn:
                conn.execute(_INSERT_ARTICLE, ("TSQ28", "TSQ 28", 27))
            domains = self._domains()
            self.assertEqual(counted.call_count, 6)      # 文献目录被人直接改了
            self.assertIn("TSQ28", domains["screen"]["keys"])

    def test_a_request_refused_before_it_reaches_the_task_is_not_a_write(self):
        full = mock.patch.object(team_progress, "_count_domains", wraps=team_progress._count_domains)
        body = {"zotero_key": "TSQ07", "decision": "include"}
        with full as counted:
            self._domains()
            anonymous = self.client.post(f"/api/tasks/{self.task_id}/decisions", json=body)
            self.assertEqual(anonymous.status_code, 401, anonymous.text)
            missing = self.client.post(f"/api/tasks/no-such-task/decisions", json=body,
                                       headers=self._auth("tsqb"))
            self.assertEqual(missing.status_code, 404, missing.text)
            self._domains()
            self.assertEqual(counted.call_count, 1)

    def test_a_replayed_save_request_is_not_a_new_write(self):
        self._domains()
        before = task_writes.state_of(self.task_id).done
        headers = {**self._auth("tsqb"), "X-Request-ID": str(uuid.uuid4())}
        body = {"zotero_key": "TSQ07", "decision": "include", "reason": "", "notes": "", "tags": None}
        route = f"/api/tasks/{self.task_id}/decisions"
        first = self.client.post(route, json=body, headers=headers)
        again = self.client.post(route, json=body, headers=headers)     # 同一个请求编号再发一遍
        self.assertEqual((first.status_code, again.status_code), (200, 200), again.text)
        self.assertTrue(again.headers.get("X-Idempotent-Replay"))
        self.assertEqual(task_writes.state_of(self.task_id).done, before + 1)
        self.assert_same("after a save request was replayed")

    def test_a_save_that_sealed_more_than_its_own_record_counts_everything_again(self):
        full = mock.patch.object(team_progress, "_count_domains", wraps=team_progress._count_domains)
        with full as counted, mock.patch.object(self.main_mod, "_sealed_only", return_value=False):
            self._domains()
            self._vote("tsqb", "TSQ27")
            self._domains()
        self.assertEqual(counted.call_count, 3)      # 保存回执里那次和之后那次都整个重算

    def test_every_number_matches_a_full_recount_after_each_kind_of_write(self):
        self.assert_same("before anyone has voted")
        receipt = self._vote("tsqb", "TSQ09").json()
        self.assert_same("after the first vote")
        self.assertEqual(receipt["progress"], self._progress("tsqb", remembered=False)["stage1"])
        self._vote("tsqowner", "TSQ01")
        self._vote("tsqb", "TSQ01")                       # 两人都纳入：初筛已定，进入复筛
        self.assert_same("after the record was settled in stage 1")
        self.assertEqual(self._domains()["fulltext"]["keys"], ["TSQ01"])
        self._vote("tsqowner", "TSQ01", "fulltext")
        self._vote("tsqb", "TSQ01", "fulltext")           # 复筛也定了：进入编码
        self.assert_same("after the record was settled in stage 2")
        self.assertEqual(self._domains()["fulltext"]["completed"], {"TSQ01"})
        self.assertEqual(self._domains()["coding"]["keys"], ["TSQ01"])
        self._vote("tsqowner", "TSQ02", decision="exclude")
        self._vote("tsqb", "TSQ02", decision="exclude")
        self.assert_same("after a record was excluded")
        self._vote("tsqb", "TSQ03", decision="include")
        self._vote("tsqowner", "TSQ03", decision="exclude")   # 两人不一致：等裁决
        self.assert_same("after two members disagreed")
        self._vote("tsqb", "TSQ04", "fulltext", expect=409)   # 初筛没定：复筛不让存
        self.assert_same("after a refused save")
        self._undo("tsqb", "screen")
        self.assert_same("after an undo")
        self._invite("tsqc")
        self.assert_same("after a member joined")
        settled = self._domains()
        self.assertEqual((settled["fulltext"]["keys"], settled["fulltext"]["completed"],
                          settled["coding"]["keys"]), (["TSQ01"], {"TSQ01"}, ["TSQ01"]))
        self._vote("tsqc", "TSQ05")
        self.assert_same("after the new member voted")
        with self._stage_modes(coding="paused"):
            self.assert_same("after the owner changed a stage setting")
            self.assertEqual(self._domains()["coding"]["keys"], ["TSQ01"])   # 暂停不改变哪些文献可做
        self.assert_same("after the owner put the stage setting back")
        self.assertEqual(self._domains()["coding"]["keys"], ["TSQ01"])

    def _settle(self, key, stage="screen", decision="include"):
        """三个人投同一票，成员乙最后投（完成记录落在最后投票人的库里）。"""
        for name in ("tsqowner", "tsqc", "tsqb"):
            self._vote(name, key, stage, decision)

    @staticmethod
    def _record_retrieval(owner_db, key, status):
        """把一条文献的全文获取情况直接写进属主库（产品里由更正命令写，这里省去命令流程）。"""
        with closing(sqlite3.connect(str(owner_db), timeout=15)) as conn, conn:
            exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                  "AND name='review_report_retrieval'").fetchone()
            if not exists:
                conn.execute("CREATE TABLE review_report_retrieval(report_id TEXT PRIMARY KEY, "
                             "status TEXT NOT NULL, attempt_date TEXT, evidence TEXT NOT NULL DEFAULT '', "
                             "updated_at TEXT NOT NULL, operation_id TEXT NOT NULL DEFAULT '', "
                             "actor_id TEXT NOT NULL DEFAULT '')")
            conn.execute("INSERT OR REPLACE INTO review_report_retrieval(report_id,status,updated_at) "
                         "VALUES(?,?,?)", (key, status, "2026-12-09T00:00:00+00:00"))

    def test_the_request_for_an_event_ticket_is_not_a_write(self):
        full = mock.patch.object(team_progress, "_count_domains", wraps=team_progress._count_domains)
        with full as counted:
            self._domains()
            self.assertEqual(counted.call_count, 1)
            ticket = self.client.post("/api/events/ticket", headers=self._auth("tsqb"))
            self.assertEqual(ticket.status_code, 200, ticket.text)
            self._domains()
            self.assertEqual(counted.call_count, 1)      # 打开页面就会发的请求：不算写入
            login = self.client.post("/api/auth/login",
                                     json={"username": "tsqb", "password": PASSWORD})
            self.assertEqual(login.status_code, 200, login.text)
            self._domains()
            self.assertEqual(counted.call_count, 2)      # 别的不在任务路径上的写请求算

    def test_the_report_recorded_as_not_retrieved_leaves_the_fulltext_work(self):
        owner_db = self.user_db["tsqowner"]
        self._domains()
        self._vote("tsqowner", "TSQ20")
        self._vote("tsqc", "TSQ20")
        self._record_retrieval(owner_db, "TSQ20", "not_retrieved")   # 不经过写请求
        self._vote("tsqb", "TSQ20")                                  # 初筛定了：只更新这一条
        domains = self._domains()
        self.assertEqual((domains["fulltext"]["keys"], domains["fulltext"]["not_retrieved"]),
                         (["TSQ01"], ["TSQ20"]))
        self.assert_same("after a settled report was recorded as not retrieved")
        # 复筛完成与「全文未获取」同时成立时，与整个重算同一口径：留在未获取里，不算已完成
        self._settle("TSQ21")
        real_unacquired = team_progress.not_retrieved_keys

        def only_this_report(owner_db, keys=None):
            # 与真函数同一个约定：不给键就给库里全部未获取的，给了键就只给这些键里的。
            unacquired = real_unacquired(owner_db, keys) | {"TSQ21"}
            return unacquired if keys is None else unacquired & set(keys)

        with mock.patch.object(team_progress, "not_retrieved_keys", only_this_report):
            self._settle("TSQ21", "fulltext")
            self.assert_same("after a report was completed while recorded as not retrieved")
            domains = self._domains()
            self.assertEqual(("TSQ21" in domains["fulltext"]["completed"],
                              domains["fulltext"]["not_retrieved"]),
                             (False, ["TSQ20", "TSQ21"]))
        self._save_settings(lambda stages: None)     # 回到库里的真实记录：别的写入让整个重算一遍
        self.assertIn("TSQ21", self._domains()["fulltext"]["completed"])

    def test_the_source_selected_for_a_stage_decides_what_counts_as_work_in_it(self):
        store = importlib.import_module("coscreen.review_workflow")
        owner_db = self.user_db["tsqowner"]
        with closing(sqlite3.connect(str(owner_db))) as conn, conn:
            conn.execute("INSERT INTO workflow_sources VALUES(?,?,?,?,datetime('now'))",
                         ("tsq-journal", "Journal TSQ", "journal tsq", 1))
        store.associate_sources(owner_db, ["TSQ24"], ["tsq-journal"])   # 不经过写请求
        self.assert_same("after a report was linked to a new source")
        self._save_settings(lambda stages: stages["coding"].update(
            mode="selected", source_ids=["tsq-journal"]))
        self._settle("TSQ24")
        self._settle("TSQ24", "fulltext")
        self._settle("TSQ25")
        self._settle("TSQ25", "fulltext")
        self.assert_same("after two reports were settled, one in the selected source and one not")
        domains = self._domains()
        self.assertEqual(domains["coding"]["keys"], ["TSQ24"])
        self.assertTrue({"TSQ24", "TSQ25"} <= set(domains["fulltext"]["completed"]))
        self._save_settings(lambda stages: stages["fulltext"].update(
            mode="selected", source_ids=["tsq-journal"]))
        self._settle("TSQ26")
        self.assert_same("after a report outside the selected source was settled in stage 1")
        self.assertNotIn("TSQ26", self._domains()["fulltext"]["keys"])
        with closing(sqlite3.connect(str(owner_db))) as conn, conn:
            conn.execute("UPDATE workflow_sources SET active=0 WHERE id=?", ("tsq-journal",))
        self.assert_same("after the selected source was switched off behind the requests")
        self.assertEqual((self._domains()["coding"]["keys"], self._domains()["fulltext"]["keys"]),
                         ([], []))
        with closing(sqlite3.connect(str(owner_db))) as conn, conn:
            conn.execute("UPDATE workflow_sources SET active=1 WHERE id=?", ("tsq-journal",))
        self._save_settings(lambda stages: [stages[name].update(mode="all", source_ids=[])
                                            for name in ("coding", "fulltext")])
        self.assert_same("after the owner let every source into both stages again")

    def test_opening_the_arbitration_page_declares_its_write(self):
        from custom_backend import arbitration_session_api

        seen = []

        def sealing(*args, **kwargs):
            span = task_writes.current()
            seen.append(None if span is None else span.task_id)
            return {"sealed": [], "pending": {}, "error": None, "unavailable": None}

        full = mock.patch.object(team_progress, "_count_domains", wraps=team_progress._count_domains)
        with self._stage_modes(screen="paused", fulltext="paused", coding="paused"), full as counted:
            self._domains()
            self.assertEqual(counted.call_count, 1)
            with mock.patch.object(arbitration_session_api, "seal_archived_items", sealing):
                opened = self.client.get(
                    f"/api/tasks/{self.task_id}/screening-arbitrations/session",
                    params={"stage": "stage1"}, headers=self._auth("tsqowner"))
            self.assertEqual(opened.status_code, 200, opened.text)
            self.assertEqual(seen, [self.task_id])        # 补签的那一段声明在这个任务上
            state = task_writes.state_of(self.task_id)
            self.assertEqual(state.done, team_progress._DOMAINS[self.task_id].done + 1)
            self.assertFalse(state.finished[-1].change)  # 补签改了哪些条目说不清
            self._domains()
            self.assertEqual(counted.call_count, 2)      # 所以下一次读取整个重算

    def test_opening_the_article_list_declares_its_catalogue_sync(self):
        from custom_backend import shared_corpus

        seen = []

        def syncing(*args, **kwargs):
            span = task_writes.current()
            seen.append(None if span is None else span.task_id)
            return 1                                     # 真同步了：往成员的库里写了属主的目录

        full = mock.patch.object(team_progress, "_count_domains", wraps=team_progress._count_domains)
        with full as counted, mock.patch.object(shared_corpus, "sync_shared_articles", syncing):
            self._domains()
            self.assertEqual(counted.call_count, 1)
            opened = self.client.get(f"/api/tasks/{self.task_id}/articles", headers=self._auth("tsqb"))
            self.assertEqual(opened.status_code, 200, opened.text)
            self.assertEqual(seen, [self.task_id])       # 同步成员库的那一段声明在这个任务上
            self._domains()
            self.assertEqual(counted.call_count, 2)      # 所以下一次读取整个重算

    def test_a_skipped_catalogue_sync_is_not_counted_as_a_write(self):
        from custom_backend import shared_corpus

        def skipping(*args, **kwargs):
            return None                                  # 同步自己说跳过了（属主的目录没变）

        full = mock.patch.object(team_progress, "_count_domains", wraps=team_progress._count_domains)
        with full as counted, mock.patch.object(shared_corpus, "sync_shared_articles", skipping):
            self._domains()
            self.assertEqual(counted.call_count, 1)
            opened = self.client.get(f"/api/tasks/{self.task_id}/articles", headers=self._auth("tsqb"))
            self.assertEqual(opened.status_code, 200, opened.text)
            self._domains()
            self.assertEqual(counted.call_count, 1)      # 什么也没写：下一次读取照用记住的结果

    def test_opening_the_trace_settings_declares_its_default_write(self):
        from custom_backend import research_trace_api

        seen = []
        reading_state = research_trace_api._read_state

        def reading(*args, **kwargs):
            if kwargs.get("initialize_default"):          # 只有会写入默认设置的那一次
                span = task_writes.current()
                seen.append(None if span is None else span.task_id)
            return reading_state(*args, **kwargs)

        full = mock.patch.object(team_progress, "_count_domains", wraps=team_progress._count_domains)
        with full as counted, mock.patch.object(research_trace_api, "_read_state", reading):
            self._domains()
            self.assertEqual(counted.call_count, 1)
            opened = self.client.get(f"/api/tasks/{self.task_id}/trace/settings",
                                     headers=self._auth("tsqowner"))
            self.assertEqual(opened.status_code, 200, opened.text)
            self.assertTrue(seen, "这一页读了转写设置")
            self.assertEqual(set(seen), {self.task_id})  # 写入默认设置的那一段声明在这个任务上
            self._domains()
            self.assertEqual(counted.call_count, 2)      # 所以下一次读取整个重算

    def test_the_saved_record_is_the_only_one_read_again(self):
        keyed_reads = importlib.import_module("custom_backend.team_keyed_reads")
        reads = []
        real_scope = keyed_reads.protected_keyed_read_scope
        real_update = team_progress._updated_domains

        def scope(*args, **kwargs):
            reads.append(tuple(kwargs.get("item_keys") or ()))
            return real_scope(*args, **kwargs)

        updates = []

        def updating(*args):
            updates.append(args[6])
            with mock.patch.object(keyed_reads, "protected_keyed_read_scope", scope):
                return real_update(*args)

        with mock.patch.object(team_progress, "_updated_domains", updating):
            self._domains()
            self._vote("tsqb", "TSQ07")
            self._domains()
        self.assertEqual(updates, [[("screen", "TSQ07")]])   # 保存之后只更新这一条，读一次
        self.assertEqual(reads, [("TSQ07",)])
        self.assertEqual(self._domains(), self._domains(remembered=False))

    def test_the_whole_state_is_counted_once_and_a_save_touches_one_record(self):
        full = mock.patch.object(team_progress, "_count_domains", wraps=team_progress._count_domains)
        update = mock.patch.object(team_progress, "_updated_domains", wraps=team_progress._updated_domains)
        with (mock.patch.object(runtime_switches, "TEAM_STATE_REMEMBERED", True),
              full as counted, update as updated):
            self._domains()
            self.assertEqual(counted.call_count, 1)
            for name, key in (("tsqb", "TSQ06"), ("tsqowner", "TSQ10"),
                              ("tsqb", "TSQ11"), ("tsqowner", "TSQ12")):
                self._vote(name, key)
                self._domains()                                # 每次保存之后读一次
            self.assertEqual(counted.call_count, 1)            # 保存不触发整个重算
            self.assertEqual([call.args[6] for call in updated.call_args_list],
                             [[("screen", "TSQ06")], [("screen", "TSQ10")],
                              [("screen", "TSQ11")], [("screen", "TSQ12")]])   # 每次只有被保存的那一条
            self.assertEqual(self._domains(), self._domains(remembered=False))
            self.assertEqual(counted.call_count, 2)
            self._save_settings(lambda stages: None)
            self._domains()
            self.assertEqual(counted.call_count, 3)            # 别的写入：整个重算一次
            self.assertEqual(updated.call_count, 4)

    def test_two_members_saving_at_the_same_time_still_match_a_full_recount(self):
        from fastapi.testclient import TestClient

        self._domains()
        failures = []

        def save_many(name, keys):
            client = TestClient(self.main_mod.app)
            try:
                for key in keys:
                    resp = client.post(f"/api/tasks/{self.task_id}/decisions",
                                       json={"zotero_key": key, "decision": "include",
                                             "reason": "", "notes": "", "tags": None},
                                       headers=self._auth(name))
                    if resp.status_code != 200:
                        failures.append((name, key, resp.status_code, resp.text[:200]))
            except Exception as exc:  # noqa: BLE001 - reported below
                failures.append((name, type(exc).__name__, str(exc)))

        def read_while_they_save():
            client = TestClient(self.main_mod.app)
            try:
                for _ in range(6):
                    resp = client.get(f"/api/tasks/{self.task_id}/progress",
                                      headers=self._auth("tsqowner"))
                    if resp.status_code != 200:
                        failures.append(("reader", resp.status_code, resp.text[:200]))
            except Exception as exc:  # noqa: BLE001 - reported below
                failures.append(("reader", type(exc).__name__, str(exc)))

        threads = [threading.Thread(target=save_many, args=("tsqb", ["TSQ13", "TSQ14", "TSQ15"])),
                   threading.Thread(target=save_many, args=("tsqowner", ["TSQ16", "TSQ17", "TSQ18"])),
                   threading.Thread(target=read_while_they_save)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(120)
        self.assertEqual(failures, [])
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assert_same("after two members saved at the same time")

    def test_with_the_switch_off_everything_is_counted_every_time(self):
        full = mock.patch.object(team_progress, "_count_domains", wraps=team_progress._count_domains)
        with full as counted, mock.patch.object(runtime_switches, "TEAM_STATE_REMEMBERED", False):
            self._domains(remembered=False)
            self._vote("tsqb", "TSQ19")
            self._domains(remembered=False)
            self._progress("tsqb", remembered=False)
            self.assertEqual(counted.call_count, 4)        # 每次读都整个重算，保存回执里那次也一样
        self.assertEqual(team_progress._DOMAINS, {})

    def test_an_archive_made_behind_the_product_is_seen_at_the_next_read(self):
        owner_db = self.user_db["tsqowner"]
        self._archive_table()
        full = mock.patch.object(team_progress, "_count_domains", wraps=team_progress._count_domains)
        with full as counted, mock.patch.object(runtime_switches, "TEAM_STATE_REMEMBERED", True):
            before = self._domains()
            self.assertIn("TSQ22", before["screen"]["keys"])
            with closing(sqlite3.connect(str(owner_db), timeout=15)) as conn, conn:
                conn.execute("INSERT INTO review_correction_report_archive"
                             "(report_id,operation_id,basis,archived_at) VALUES(?,?,?,?)",
                             ("TSQ22", "tsq-archived-outside-the-product", "",
                              "2026-12-10T00:00:00+00:00"))
            try:
                domains = self._domains()
                self.assertEqual(counted.call_count, 2)                  # 改了就重算，不用等
                self.assertNotIn("TSQ22", domains["screen"]["keys"])
                self._domains()
                self.assertEqual(counted.call_count, 2)                  # 没再改：记住的结果里有它
                seen = counted.call_count
                with closing(sqlite3.connect(str(owner_db), timeout=15)) as conn, conn:
                    conn.execute("UPDATE review_correction_report_archive SET report_id=?"
                                 " WHERE report_id=?", ("TSQ21", "TSQ22"))     # 换一条：条数没变
                swapped = self._domains()
                self.assertEqual(counted.call_count, seen + 1)            # 换的是哪一条也看得见
                self.assertIn("TSQ22", swapped["screen"]["keys"])
                self.assertNotIn("TSQ21", swapped["screen"]["keys"])
                self.assertEqual(swapped, self._domains(remembered=False))
            finally:
                with closing(sqlite3.connect(str(owner_db), timeout=15)) as conn, conn:
                    conn.execute("DELETE FROM review_correction_report_archive WHERE report_id IN (?,?)",
                                 ("TSQ22", "TSQ21"))
            self.assertEqual(self._domains(), before)

    def test_recorded_as_not_retrieved_behind_the_product_is_seen_at_the_next_read(self):
        """TSQ01 筛进了复筛之后才轮到这条（整套按方法名顺序跑时前面的用例已经做到；
        单独跑它时这里自己把 TSQ01 筛进复筛）。"""
        owner_db = self.user_db["tsqowner"]
        full = mock.patch.object(team_progress, "_count_domains", wraps=team_progress._count_domains)
        with full as counted, mock.patch.object(runtime_switches, "TEAM_STATE_REMEMBERED", True):
            before = self._domains()
            if "TSQ01" not in before["fulltext"]["keys"]:
                self._vote("tsqowner", "TSQ01")
                self._vote("tsqb", "TSQ01")                           # 两人都纳入：初筛已定
                before = self._domains()
            self.assertIn("TSQ01", before["fulltext"]["keys"])
            base = counted.call_count
            self._record_retrieval(owner_db, "TSQ01", "not_retrieved")    # 不经过写请求
            try:
                domains = self._domains()
                self.assertEqual(counted.call_count, base + 1)           # 改了就重算，不用等
                self.assertNotIn("TSQ01", domains["fulltext"]["keys"])
                self.assertIn("TSQ01", domains["fulltext"]["not_retrieved"])
                self._domains()
                self.assertEqual(counted.call_count, base + 1)           # 没再改：记住的结果里有它
                self.assertEqual(domains, self._domains(remembered=False))
                seen = counted.call_count
                self._record_retrieval(owner_db, "TSQ01", "retrieved")
                self._record_retrieval(owner_db, "TSQ20", "not_retrieved")   # 换一条：条数没变
                swapped = self._domains()
                self.assertEqual(counted.call_count, seen + 1)             # 换的是哪一条也看得见
                self.assertIn("TSQ01", swapped["fulltext"]["keys"])
                self.assertNotIn("TSQ01", swapped["fulltext"]["not_retrieved"])
                self.assertEqual(swapped, self._domains(remembered=False))
                self.assertEqual(self._progress("tsqb"), self._progress("tsqb", remembered=False))
            finally:
                with closing(sqlite3.connect(str(owner_db), timeout=15)) as conn, conn:
                    conn.execute("DELETE FROM review_report_retrieval WHERE report_id IN (?,?)",
                                 ("TSQ01", "TSQ20"))
            self.assertEqual(self._domains(), before)

    def test_an_unavailable_channel_is_not_remembered(self):
        broken = mock.patch.object(team_progress, "_count_domains", side_effect=OSError("locked"))
        with broken, mock.patch.object(runtime_switches, "TEAM_STATE_REMEMBERED", True):
            self.assertIsNone(self._domains())
        self.assertEqual(team_progress._DOMAINS, {})


class RememberDecisionTests(_TeamTask):
    """什么时候用记住的结果、什么时候只更新、什么时候整个重算。

    把「整个算一遍」「只更新几条」「对任务级的输入」换成可数的替身：替身算出
    的结果与真实的算法无关，这里只看每一步走的是哪条路、结果对不对得上。
    """

    def setUp(self):
        super().setUp()
        self.world = {"settled": frozenset(), "prints": 1}
        self.calls = {"full": 0, "updates": []}

        def count(runtime, info, task_id, user, ctx, state=None):
            self.calls["full"] += 1
            return team_progress._Domains(
                domain=tuple(KEYS + MANY), screen=frozenset(KEYS), fulltext=self.world["settled"],
                coding=frozenset(), completed=frozenset(), not_retrieved=frozenset(), allowed={},
                done=state.done if state is not None else 0,
                outside=state.outside if state is not None else 0,
                log=state.log if state is not None else 0,
                fingerprint=(self.world["prints"],),
                built=team_progress._now())

        def update(runtime, info, task_id, user, ctx, remembered, changes):
            self.calls["updates"].append(list(changes))
            return dataclasses.replace(
                remembered, fulltext=remembered.fulltext | {key for _stage, key in changes})

        for target, name, replacement in ((team_progress, "_count_domains", count),
                                          (team_progress, "_updated_domains", update),
                                          (team_progress, "_task_fingerprint",
                                           lambda info, task_id, ctx, archived, unacquired:
                                           (self.world["prints"],)),
                                          (runtime_switches, "TEAM_STATE_REMEMBERED", True)):
            patcher = mock.patch.object(target, name, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.full = lambda: self.calls["full"]

    def read(self):
        return team_progress.queue_stage_domains(self.runtime, self.task_id, self.users["tsqb"])

    def saved(self, key):
        """一次已经结束的保存：改了条目 ``key``，所以它进了复筛的工作域。"""
        self.world["settled"] = self.world["settled"] | {key}
        _finished(self.task_id, ("screen", key))

    def unknown_write(self):
        _finished(self.task_id, unknown=True)

    def assert_settled(self, answer, keys):
        self.assertEqual(answer["fulltext"]["keys"], keys)

    def test_without_a_write_the_remembered_answer_is_given_as_is(self):
        self.assert_settled(self.read(), [])
        self.world["settled"] = frozenset(KEYS)          # 没有写入就不该变；变了也不管
        self.assert_settled(self.read(), [])
        self.assertEqual((self.full(), self.calls["updates"]), (1, []))

    def test_saves_finished_since_the_last_read_are_applied_together(self):
        self.read()
        for key in KEYS[:3]:
            self.saved(key)
        self.assert_settled(self.read(), KEYS[:3])
        self.assertEqual((self.full(), self.calls["updates"]), (1, [[("screen", KEYS[0]),
                                                                     ("screen", KEYS[1]),
                                                                     ("screen", KEYS[2])]]))

    def test_one_read_after_each_save_updates_only_that_record(self):
        self.read()
        for index, key in enumerate(KEYS[:3]):
            self.saved(key)
            self.assert_settled(self.read(), KEYS[:index + 1])
        self.assertEqual((self.full(), self.calls["updates"]),
                         (1, [[("screen", KEYS[0])], [("screen", KEYS[1])], [("screen", KEYS[2])]]))

    def test_a_write_nobody_can_describe_counts_everything_again(self):
        self.read()
        self.saved(KEYS[0])
        self.unknown_write()
        self.world["settled"] = self.world["settled"] | {KEYS[1]}
        self.assert_settled(self.read(), KEYS[:2])
        self.assertEqual((self.full(), self.calls["updates"]), (2, []))
        self.saved(KEYS[2])
        self.assert_settled(self.read(), KEYS[:3])
        self.assertEqual((self.full(), self.calls["updates"]), (2, [[("screen", KEYS[2])]]))

    def test_an_unreadable_archive_or_retrieval_record_is_not_covered_by_the_remembered_answer(self):
        from fastapi import HTTPException

        self.read()                                                      # 先记住一份
        unreadable = HTTPException(status_code=503, detail={"error_code": "storage_unavailable"})
        with mock.patch.object(team_progress, "_archived_keys", side_effect=unreadable):
            self.assertIsNone(self.read())
        with mock.patch.object(team_progress, "_unacquired_keys",
                               side_effect=RuntimeError("retrieval records unreadable")):
            self.assertIsNone(self.read())
        self.assertEqual(self.full(), 1)        # 没拿记住的结果顶替，也没有改走整个重算

    def test_another_write_still_running_counts_everything_again(self):
        self.read()
        other = task_writes.begin()
        token = task_writes.hold(other)
        task_writes.bind(other, self.task_id)
        task_writes.note_saved("screen", KEYS[0])
        task_writes.release(token)
        self.world["settled"] = frozenset(KEYS[:1])
        try:
            self.assert_settled(self.read(), KEYS[:1])
            self.assertEqual((self.full(), self.calls["updates"]), (2, []))
        finally:
            task_writes.end(other)
        self.world["settled"] = frozenset(KEYS[:2])
        self.saved(KEYS[1])
        self.assert_settled(self.read(), KEYS[:2])
        self.assertEqual((self.full(), self.calls["updates"]),
                         (2, [[("screen", KEYS[0]), ("screen", KEYS[1])]]))

    def test_a_save_made_in_the_current_request_is_counted_once(self):
        self.read()
        with task_writes.writing(self.task_id) as span:
            task_writes.note_saved("screen", KEYS[0])
            self.world["settled"] = frozenset(KEYS[:1])
            self.assert_settled(self.read(), KEYS[:1])
            self.assertTrue(span.applied)
            self.assert_settled(self.read(), KEYS[:1])
            self.assertEqual((self.full(), self.calls["updates"]), (1, [[("screen", KEYS[0])]]))
        self.assert_settled(self.read(), KEYS[:1])
        self.assertEqual((self.full(), self.calls["updates"]), (1, [[("screen", KEYS[0])]]))

    def test_a_replayed_receipt_does_not_count_as_a_write(self):
        self.read()
        with task_writes.writing(self.task_id):
            task_writes.note_untouched()
            self.assert_settled(self.read(), [])
        self.assert_settled(self.read(), [])
        self.assertEqual((self.full(), self.calls["updates"]), (1, []))

    def test_a_request_that_has_not_saved_a_record_yet_counts_everything_again(self):
        self.read()
        with task_writes.writing(self.task_id):
            self.assert_settled(self.read(), [])
        self.assertEqual(self.full(), 2)
        with task_writes.writing(self.task_id):
            task_writes.note_unknown()
            self.assert_settled(self.read(), [])
        self.assertEqual((self.full(), self.calls["updates"]), (3, []))

    def test_a_changed_task_level_input_counts_everything_again_without_any_write(self):
        self.read()
        self.world["prints"] = 2
        self.assert_settled(self.read(), [])
        self.assertEqual((self.full(), self.calls["updates"]), (2, []))

    def test_a_write_outside_every_task_path_counts_everything_again(self):
        self.read()
        with task_writes.writing():
            pass
        self.assert_settled(self.read(), [])
        self.assertEqual((self.full(), self.calls["updates"]), (2, []))

    def test_when_the_records_of_saves_are_no_longer_all_there_everything_is_counted_again(self):
        kept = task_writes.KEPT
        self.read()
        for key in MANY[:kept]:                           # 上次读取之后的记录都还在
            self.saved(key)
        self.assert_settled(self.read(), MANY[:kept])
        self.assertEqual((self.full(), self.calls["updates"]),
                         (1, [[("screen", key) for key in MANY[:kept]]]))
        for key in MANY[kept:kept + 5]:                   # 再存几条，接着只更新这几条
            self.saved(key)
        self.assert_settled(self.read(), MANY[:kept + 5])
        self.assertEqual((self.full(), self.calls["updates"][1:]),
                         (1, [[("screen", key) for key in MANY[kept:kept + 5]]]))
        self.read()                                       # 重新读一遍之后，留下的是完整的流水
        for key in MANY[kept + 5:2 * kept + 10]:          # 比流水留得下的还多：最早的记录被挤掉
            self.saved(key)
        self.assert_settled(self.read(), MANY[:2 * kept + 10])
        self.assertEqual((self.full(), len(self.calls["updates"])), (2, 2))

    def test_when_the_update_fails_everything_is_counted_again(self):
        self.read()
        self.saved(KEYS[0])
        with mock.patch.object(team_progress, "_updated_domains",
                               side_effect=KeyError("a broken record")):
            self.assert_settled(self.read(), KEYS[:1])
        self.assertEqual(self.full(), 2)
        self.saved(KEYS[1])
        self.assert_settled(self.read(), KEYS[:2])
        self.assertEqual((self.full(), self.calls["updates"]), (2, [[("screen", KEYS[1])]]))

    def test_a_task_whose_write_log_was_dropped_counts_everything_again(self):
        self.read()
        self.unknown_write()
        self.read()                                     # 记住的结果已经含这次说不清的写入
        task_writes._TASKS.pop(self.task_id, None)      # 任务太多时流水被忘掉，重新从第一笔记
        self.world["settled"] = frozenset(KEYS[:1])
        self.saved(KEYS[0])
        self.assert_settled(self.read(), KEYS[:1])
        self.assertEqual((self.full(), self.calls["updates"]), (3, []))

    def test_the_oldest_remembered_task_is_forgotten_when_there_are_too_many(self):
        limit = team_progress._DOMAINS_LIMIT
        blank = team_progress._Domains(domain=(), screen=frozenset(), fulltext=frozenset(),
                                       coding=frozenset(), completed=frozenset(),
                                       not_retrieved=frozenset(), allowed={})
        for index in range(limit):
            team_progress._DOMAINS[f"old-{index:03d}"] = blank
        self.read()
        self.assertEqual(len(team_progress._DOMAINS), limit)
        self.assertIn(self.task_id, team_progress._DOMAINS)
        self.assertNotIn("old-000", team_progress._DOMAINS)
        self.saved(KEYS[0])
        self.read()                                     # 更新只是换掉自己那一格
        self.assertEqual(len(team_progress._DOMAINS), limit)
        self.assertIn("old-001", team_progress._DOMAINS)

    def test_a_full_count_inside_the_current_request_covers_its_save(self):
        self.read()
        other = task_writes.begin()
        task_writes.bind(other, self.task_id)           # 还有别人在写
        with task_writes.writing(self.task_id) as span:
            task_writes.note_saved("screen", KEYS[0])
            self.world["settled"] = frozenset(KEYS[:1])
            self.assert_settled(self.read(), KEYS[:1])
            self.assertTrue(span.applied)               # 那一遍整个重算已经含这次保存
            token = task_writes.hold(other)
            task_writes.note_untouched()                # 别人那一次其实什么也没写
            task_writes.release(token)
            task_writes.end(other)
            self.assert_settled(self.read(), KEYS[:1])
        self.assertEqual((self.full(), self.calls["updates"]), (2, []))

    def test_a_remembered_result_is_counted_again_after_a_while(self):
        clock = {"now": 1000.0}
        limit = personal_progress.db_mod._PROGRESS_REMEMBERED_FOR_SECONDS
        with mock.patch.object(team_progress, "_now", lambda: clock["now"]):
            self.read()
            self.saved(KEYS[0])
            clock["now"] += limit                    # exactly at the limit: still used
            self.assert_settled(self.read(), KEYS[:1])
            self.assertEqual(self.full(), 1)
            clock["now"] += 1                         # past it: a change nobody logged must be seen
            self.world["settled"] = frozenset(KEYS[:2])
            self.assert_settled(self.read(), KEYS[:2])
            self.assertEqual((self.full(), len(self.calls["updates"])), (2, 1))


if __name__ == "__main__":
    unittest.main()
