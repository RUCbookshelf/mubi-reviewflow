# -*- coding: utf-8 -*-
"""列表里勾了多篇一起判定：一次请求提交（POST /decisions/batch、POST /stage2/decisions/batch）。

全部走真实接口。任务由 ``_open_reads_common`` 的搭法搭出来（新建任务、导入、邀请成员、打开任务、
打开轨迹记录都走接口）；直接读写 SQLite 只用来取证、让一个预览令牌过期、把两个任务里的预览令牌
换成同一个。这里钉住：

- **和逐条发一样**：个人任务、团队任务（两位成员和负责人）× 初筛、复筛，批量 5 条之后，任务目录里
  每个库的每张表（决定、依据、撤销日志、回执、轨迹事件，团队任务还有协作库里的记录）和「同样的
  5 条逐条调单条接口」相同——除了时刻和服务器现生成的编号；
- **一条被拒不影响别的条**：预览过期、预览之后这一条被改过、带的策略版本不对、maybe 被拒；被拒的
  那条回的状态码和错误回答的字节，和它单独调单条接口时一样，什么都不写。策略版本在预览之后真的
  变了、筛选训练没达标时整批都被拒，每条的回答也和单条一样；
- **重发**：同一批发两遍，第二遍每条回和第一遍一样，各表不变；没带预览令牌的条目照单条接口的样子
  直接保存；
- **请求本身不合法就整个拒**：51 条、重复键、某一条的请求编号不是 UUID → 400；形状不对 → 422；没登录 → 401；
  不是这个任务的人、任务不存在、团队任务里冒充别人 → 和单条接口一样；什么都不写；
- **抽函数没有改动单条接口**：两个单条接口一连串调用的状态码、回答的字节、HTTP 头，和抽函数之前
  相同（金样 ``test_218_decision_batch_single_golden.json``，是在抽函数之前的源码上录的；录的时候设
  ``RF_DECISION_BATCH_RECORD=<文件>`` 只跑那一个用例），新开关开、关各比一遍；
- **开关只管页面**：关掉时两个批量接口照常能调，/api/runtime 报 decision_batch_submit: false。
"""
from __future__ import annotations

import gc
import importlib
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import unittest
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from unittest import mock

fixture = tempfile.TemporaryDirectory(prefix="rf_decision_batch_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastapi.testclient import TestClient  # noqa: E402

import _open_reads_common as common  # noqa: E402

GOLDEN = Path(__file__).with_name("test_218_decision_batch_single_golden.json")
STAGES = ("screen", "fulltext")
ROUTE = {"screen": "/decisions", "fulltext": "/stage2/decisions"}
TABLE = {"screen": "decisions", "fulltext": "stage2_decisions"}
#: 每个任务里的报告。
REPORTS = tuple((f"R{number:02d}", f"Report number {number:02d} on a topic of its own",
                 f"10.9/r{number:02d}") for number in range(1, 21))
KEYS = [report[0] for report in REPORTS]
REQUEST_IDS = [f"{0x5eed0000 + number:08x}-0000-4000-8000-{number:012d}" for number in range(1, 65)]
MAX_ITEMS = 50

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
#: 新建任务的编号（``openreads-<名字>-<随机>-<随机>``）；32 位十六进制是团队库里各不相同的库编号。
_TASK = re.compile(r"openreads-[a-z0-9]+-[0-9a-f]+-[0-9a-f]+")
_HEX32 = re.compile(r"(?<![0-9a-f])[0-9a-f]{32}(?![0-9a-f])")
#: 服务器现生成的编号和由它们、由时刻算出来的哈希：回执号、封存号、导入记录号（``occ-…``）、
#: 任务实例号（``…-inst-…``）。
_HEX64 = re.compile(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])")
_OCCURRENCE = re.compile(r"occ-[0-9a-f]{24}")
_INSTANCE = re.compile(r"-inst-[0-9a-f]{12}")
_TIME = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?")
_EPOCH = re.compile(r"(?<![\w.])1[6-9]\d{8}(?:\d{3})?(?:\.\d+)?(?![\w.])")
_SCRATCH = re.compile(r"rf_decision_batch_[A-Za-z0-9_]+")
#: 安全响应头里页面内联脚本的哈希：跟着页面文件走，和这两个接口无关。
_SCRIPT = re.compile(r"sha256-[A-Za-z0-9+/]{43}=")
_TIME_COLUMN = re.compile(r"(_at$|time|_ts$|expires|timestamp|created|updated|date)", re.IGNORECASE)


def scrub(text: str, tag: str | None = None) -> str:
    """去掉每次运行、每个任务各不相同的东西：任务和回执的编号、服务器现生成的编号和哈希、时刻、
    临时目录的名字、页面内联脚本的哈希。"""
    for pattern in (_TASK, _UUID, _OCCURRENCE, _INSTANCE, _HEX64, _HEX32, _TIME, _EPOCH, _SCRATCH, _SCRIPT):
        text = pattern.sub(lambda match: "<" + str(len(match.group(0))) + ">", text)
    if tag is not None:
        text = text.replace(tag, "<task>")
    return text


def item(key, decision="include", *, token=None, version=None, request_id=None, **extra):
    """批量接口里的一条：请求编号，加上和单条接口一样的请求体。"""
    body = {"zotero_key": key, "decision": decision,
            "reason": "Not relevant" if decision == "exclude" else "", "notes": "", "tags": None}
    if token:
        body.update(preview_token=token, expected_policy_version=version)
    body.update(extra)
    return {"request_id": request_id or str(uuid.uuid4()), "body": body}


class World:
    """一批固定的账号（每个测试各有一个新的数据目录，编号每次都一样）和它们在这一张表里新建的任务。"""

    def __init__(self, builder, users):
        self.builder, self.users = builder, users
        self.tasks = []

    def task(self, tag, *, team):
        task = Task(self.builder, self.users, tag, team=team)
        self.tasks.append(task)
        return task


class Task:
    """新建的合成任务：一位负责人；团队任务另有两位成员。轨迹记录在任何人判定之前打开。"""

    def __init__(self, builder, users, tag, *, team):
        self.builder, self.users, self.tag, self.team = builder, users, tag, team
        self.owner = users["owner"]
        self.task_id, self.base, self.library = builder.new_task(self.owner, "batch" + tag)
        builder.import_reports(self.owner, self.base, tag + ".ris", REPORTS)
        self.members = []
        if team:
            builder.open(self.owner, self.task_id)
            for role in ("member1", "member2"):
                builder.invite(self.owner, self.base, users[role], owner_business="coder")
                builder.open(users[role], self.task_id)
                self.members.append(users[role])
        #: 判定的人：个人任务是负责人，团队任务是第一位成员。
        self.actor = self.members[0] if team else self.owner
        self.dir = Path(self._tasks().find_task(self.task_id, self._main().DATA_DIR).dir)
        for who in (self.owner, *self.members):
            self.record(who)

    @staticmethod
    def _tasks():
        return importlib.import_module("coscreen.tasks")

    @staticmethod
    def _main():
        return importlib.import_module("custom_backend.main")

    def call(self, who, method, path, *, json_body=None, extra=None, params=None):
        return self.builder.call(who, method, path, json_body=json_body, extra=extra, params=params)

    def record(self, who):
        current = self.call(who, "GET", f"/api/tasks/{self.task_id}/trace/settings")
        assert current.status_code == 200, current.text
        response = self.call(who, "PUT", f"/api/tasks/{self.task_id}/trace/settings", json_body={
            "status": "recording", "stages": ["screen", "fulltext"],
            "expected_version": current.json()["version"]})
        assert response.status_code == 200, response.text

    def decide(self, who, key, decision, stage="screen"):
        response = self.builder.decide(who, self.base, key, decision, stage=stage)
        assert response.status_code == 200, (who.username, stage, key, response.text)
        return response

    def preview(self, who, keys, stage):
        """``who`` 对 ``keys`` 的一次预览：{键: 预览的那一项} 和策略版本。"""
        response = self.call(who, "POST", self.base + "/batch-decision-preview",
                             json_body={"stage": stage, "keys": keys, "source_id": None})
        assert response.status_code == 200, response.text
        body = response.json()
        return {entry["zotero_key"]: entry for entry in body["items"]}, body["policy_version"]

    def library_of(self, who):
        return self.dir / f"{self._tasks().slugify_screener(who.username)}.db"

    def read(self, path, statement, args=()):
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            return conn.execute(statement, args).fetchall()

    def read_if_table(self, path, table, statement, args=()):
        """读一张可能还没建出来的表（团队任务的判定不写在个人库里，这张表就不一定有）：没有这张表时是 None。"""
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                return None
            return conn.execute(statement, args).fetchall()

    def count_if_table(self, path, table, where, args=()):
        """一张可能还没建出来的表里有几行；没有这张表就是 0。"""
        rows = self.read_if_table(path, table, f'SELECT COUNT(*) FROM "{table}" WHERE {where}', args)
        return rows[0][0] if rows else 0

    def edit(self, path, statement, args=()):
        """直接改一个库（只用来让令牌过期、把两个任务的令牌换成同一个）。"""
        with closing(sqlite3.connect(path, timeout=15)) as conn:
            conn.execute(statement, args)
            conn.commit()

    def single(self, who, stage, entry, *, params=None):
        return self.call(who, "POST", self.base + ROUTE[stage], json_body=entry["body"],
                         extra={"X-Request-ID": entry["request_id"]}, params=params)

    def batch(self, who, stage, items, *, params=None):
        return self.call(who, "POST", self.base + ROUTE[stage] + "/batch", json_body={"items": items},
                         params=params)

    @contextmanager
    def paused(self, stage):
        settings = self.builder.settings(self.owner, self.base)
        mode = settings["stages"][stage]["mode"]
        self.builder.save_stages(self.owner, self.base, lambda stages: stages[stage].update(mode="paused"))
        try:
            yield
        finally:
            self.builder.save_stages(self.owner, self.base, lambda stages: stages[stage].update(mode=mode))

    def protocol(self):
        """负责人写下方案；返回一条可以引用的排除标准的引用。"""
        response = self.call(self.owner, "POST", self.base + "/protocol", json_body={
            "title": "Protocol for the batch", "pico": [{"key": "population", "value": "adults"}],
            "exclusion_criteria": ["Not about adults"]})
        assert response.status_code == 200, response.text
        protocol = response.json()["protocol"]
        return {"version_id": protocol["version_id"],
                "clause_id": protocol["criteria_clauses"]["exclusion"][0]["id"]}

    def canonical(self, text: str) -> str:
        """这个任务自己的编号和名字换成记号，再去掉每次运行都会变的东西。"""
        return scrub(text, self.tag)

    def dump(self, *, keep_times=False):
        """任务目录里每个库的每张表：{(库文件, 表): [每一行的文字，排好序]}。"""
        out = {}
        for path in sorted(self.dir.glob("*.db")):
            with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
                tables = [row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                    "ORDER BY name").fetchall()]
                for table in tables:
                    try:
                        cursor = conn.execute(f'SELECT * FROM "{table}"')
                    except sqlite3.DatabaseError:
                        continue
                    names = [column[0] for column in cursor.description]
                    rows = []
                    for row in cursor.fetchall():
                        cells = []
                        for name, value in zip(names, row):
                            if not keep_times and _TIME_COLUMN.search(name) and value is not None:
                                cells.append("<time>")
                            elif isinstance(value, bytes):
                                cells.append(value.hex())
                            else:
                                cells.append(self.canonical(json.dumps(value, ensure_ascii=False, default=str)))
                        rows.append("[" + ",".join(cells) + "]")
                    out[(path.name, table)] = sorted(rows)
        return out


def single_scenarios(builder, make):
    """两个单条接口的一连串调用，个人任务一遍、团队任务一遍。``make(team)`` 新建一个任务。
    返回 [{name, status, body, headers}]：每次调用的状态码、回答的字节（去掉每次运行都会变的东西）、
    排好序的 HTTP 头。"""
    out = []

    def note(task, name, response):
        out.append({"name": f"{'team' if task.team else 'own'} {name}", "status": response.status_code,
                    "body": scrub(response.text),
                    "headers": sorted((key, scrub(value)) for key, value in response.headers.items())})

    def run(task, who, name, stage, body, *, request_id=None, params=None):
        extra = {"X-Request-ID": request_id} if request_id else {}
        response = task.call(who, "POST", task.base + ROUTE[stage], json_body=body, extra=extra, params=params)
        note(task, f"{stage}: {name}", response)

    for team in (False, True):
        task = make(team)
        who = task.actor
        # 初筛那一串用前 8 篇；复筛那一串用第 9–16 篇，它们先由应筛的人在初筛纳入。
        for key in KEYS[8:16]:
            for other in ((task.owner, task.members[1]) if team else ()):
                task.decide(other, key, "include")
            task.decide(who, key, "include")
        for stage in STAGES:
            one, two, three, four, five, six, seven, eight = (KEYS[8:16] if stage == "fulltext" else KEYS[:8])
            run(task, who, "include, no request id", stage, {"zotero_key": one, "decision": "include"})
            run(task, who, "exclude with a request id", stage,
                {"zotero_key": two, "decision": "exclude", "reason": "Not relevant", "notes": "", "tags": None},
                request_id=REQUEST_IDS[0])
            run(task, who, "the same request id and body again", stage,
                {"zotero_key": two, "decision": "exclude", "reason": "Not relevant", "notes": "", "tags": None},
                request_id=REQUEST_IDS[0])
            run(task, who, "the same request id, another body", stage,
                {"zotero_key": two, "decision": "exclude", "reason": "Another reason", "notes": "", "tags": None},
                request_id=REQUEST_IDS[0])
            run(task, who, "maybe", stage, {"zotero_key": three, "decision": "maybe"})
            run(task, who, "unreviewed report, no request id", stage,
                {"zotero_key": three, "decision": "include", "require_unreviewed": True})
            run(task, who, "unreviewed report", stage,
                {"zotero_key": three, "decision": "include", "require_unreviewed": True}, request_id=REQUEST_IDS[1])
            run(task, who, "unreviewed report that has a decision", stage,
                {"zotero_key": three, "decision": "exclude", "reason": "Not relevant", "require_unreviewed": True},
                request_id=REQUEST_IDS[2])
            preview, version = task.preview(who, [four, five, six, seven, eight], stage)
            run(task, who, "preview token", stage,
                {"zotero_key": four, "decision": "exclude", "reason": "Not relevant",
                 "preview_token": preview[four]["preview_token"], "expected_policy_version": version},
                request_id=REQUEST_IDS[3])
            run(task, who, "preview token replayed", stage,
                {"zotero_key": four, "decision": "exclude", "reason": "Not relevant",
                 "preview_token": preview[four]["preview_token"], "expected_policy_version": version},
                request_id=REQUEST_IDS[3])
            run(task, who, "preview token used again with another request id", stage,
                {"zotero_key": four, "decision": "include",
                 "preview_token": preview[four]["preview_token"], "expected_policy_version": version},
                request_id=REQUEST_IDS[4])
            task.decide(who, five, "exclude", stage)
            run(task, who, "preview token of a report that changed after the preview", stage,
                {"zotero_key": five, "decision": "include",
                 "preview_token": preview[five]["preview_token"], "expected_policy_version": version},
                request_id=REQUEST_IDS[5])
            task.edit(task.library_of(who), "UPDATE batch_decision_previews SET expires=0 WHERE token=?",
                      (preview[six]["preview_token"],))
            run(task, who, "expired preview token", stage,
                {"zotero_key": six, "decision": "include",
                 "preview_token": preview[six]["preview_token"], "expected_policy_version": version},
                request_id=REQUEST_IDS[6])
            run(task, who, "preview token with another policy version", stage,
                {"zotero_key": seven, "decision": "include",
                 "preview_token": preview[seven]["preview_token"], "expected_policy_version": version + 1},
                request_id=REQUEST_IDS[7])
            with task.paused(stage):
                run(task, who, "stage paused", stage, {"zotero_key": eight, "decision": "include"})
            if stage == "screen":
                reference = task.protocol()
            run(task, who, "a criterion from the protocol", stage,
                {"zotero_key": eight, "decision": "exclude", "reason": "Not relevant", "criterion": reference},
                request_id=REQUEST_IDS[8])
            other_workspace = task.owner.username if team else task.users["stranger"].username
            run(task, who, "naming another workspace", stage, {"zotero_key": eight, "decision": "include"},
                params={"screener": other_workspace})
            run(task, who, "naming another workspace with a preview token", stage,
                {"zotero_key": eight, "decision": "include",
                 "preview_token": preview[seven]["preview_token"], "expected_policy_version": version},
                request_id=REQUEST_IDS[9], params={"screener": other_workspace})
            run(task, who, "report that is not in the task", stage, {"zotero_key": "NOPE", "decision": "include"})
            run(task, who, "request id that is too long", stage, {"zotero_key": eight, "decision": "include"},
                request_id="x" * 129)
            run(task, task.users["stranger"], "someone outside the task", stage,
                {"zotero_key": eight, "decision": "include"})
            note(task, f"{stage}: not logged in", builder.client.post(
                task.base + ROUTE[stage], json={"zotero_key": eight, "decision": "include"}))
    return out


def prepared(world, tag, *, team, stage, count=5):
    """一个新建的任务；复筛时前 ``count`` 篇报告已经进了判定的人的复筛队列。"""
    task = world.task(tag, team=team)
    task.stage = stage
    if stage == "fulltext":
        for key in KEYS[:count]:
            for other in ((task.owner, task.members[1]) if team else ()):
                task.decide(other, key, "include")
            task.decide(task.actor, key, "include")
    return task


def five(task, keys, *, tokens=True, decisions=None, first=0, notes=None):
    """``keys`` 的几条：带不带预览令牌，决定默认都是排除。请求编号从 ``REQUEST_IDS[first]`` 起。"""
    preview, version = task.preview(task.actor, keys, task.stage) if tokens else ({}, None)
    items = []
    for offset, key in enumerate(keys):
        extra = {"notes": notes[key]} if notes and key in notes else {}
        items.append(item(key, (decisions or {}).get(key, "exclude"),
                          token=preview[key]["preview_token"] if tokens else None,
                          version=version, request_id=REQUEST_IDS[first + offset], **extra))
    return items


def share_tokens(a, b, keys):
    """把任务 ``b`` 里这几篇的预览令牌换成任务 ``a`` 里的。从这以后 ``b`` 发的也是 ``a.items``：
    两个任务收到的是同一份请求体，令牌、由它算出的摘要、撤销的编号都能逐字节比。"""
    for key in keys:
        token = a.read(a.library_of(a.actor),
                       "SELECT token FROM batch_decision_previews WHERE stage=? AND zotero_key=? "
                       "ORDER BY expires DESC, rowid DESC LIMIT 1", (a.stage, key))[0][0]
        b.edit(b.library_of(b.actor),
               "UPDATE batch_decision_previews SET token=? WHERE stage=? AND zotero_key=?",
               (token, b.stage, key))
    b.items = a.items


def saved_part(result):
    return {key: value for key, value in result.items() if key not in ("zotero_key", "request_id")}


def error_bytes(result):
    """被拒的那一条带回去的回答，排成字节：和单条接口被拒时回答的字节比。"""
    return json.dumps(result["error"], ensure_ascii=False, separators=(",", ":"))


class DecisionBatchTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        from custom_backend import main as main_mod

        cls.client = TestClient(main_mod.app, raise_server_exceptions=False)
        cls.client.__enter__()
        cls.main_mod = main_mod
        cls.builder = common.Builder(cls.client)
        # 四个固定的账号只建一次：后面的编号每次运行都一样。
        auth = importlib.import_module("custom_backend.auth")
        cls.users = {role: common.Actor(auth.create_user("batch" + role, common.PASSWORD))
                     for role in ("owner", "member1", "member2", "stranger")}

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()
        shutil.rmtree(cls.main_mod.DATA_DIR / ".trash", ignore_errors=True)
        fixture.cleanup()

    def setUp(self):
        self.world = World(self.builder, self.users)

    def two_tasks(self, tag, *, team, stage, count=5):
        """两个一模一样的任务，前 ``count`` 篇报告已经准备好。"""
        return (prepared(self.world, tag + "a", team=team, stage=stage, count=count),
                prepared(self.world, tag + "b", team=team, stage=stage, count=count))

    def assert_same_tables(self, a, b, label):
        left, right = a.dump(), b.dump()
        if left == right:
            return
        lines = []
        for key in sorted(set(left) | set(right)):
            if left.get(key) != right.get(key):
                only_left = [row for row in left.get(key, []) if row not in right.get(key, [])]
                only_right = [row for row in right.get(key, []) if row not in left.get(key, [])]
                lines.append(f"{key}: only in the batch task {only_left[:2]}; "
                             f"only in the single task {only_right[:2]}")
        self.fail(label + ":\n" + "\n".join(lines[:12]))

    def assert_refused_the_same_way(self, a, b, results, singles, label):
        """批量里每一条被拒的，和它在任务 ``b`` 里单独调单条接口时比：状态码相同，回答的字节相同
        （去掉两个任务各自的编号和名字）。"""
        self.assertEqual(len(results), len(singles))
        for result, response in zip(results, singles):
            self.assertFalse(result["saved"], result)
            self.assertGreaterEqual(response.status_code, 400, response.text)
            self.assertEqual(result["status"], response.status_code, (label, result, response.text))
            self.assertEqual(a.canonical(error_bytes(result)), b.canonical(response.text),
                             f"{label}: a rejected item must carry the answer of the single route")
            self.assertNotIn("undo_entry_id", result)

    def check_five(self, team, stage):
        a, b = self.two_tasks("five", team=team, stage=stage)
        keys = KEYS[:5]
        references = {}
        for task in (a, b):
            reference = references[task.tag] = task.protocol()
            preview, version = task.preview(task.actor, keys, stage)
            task.items = [item(key, "exclude", token=preview[key]["preview_token"], version=version,
                               request_id=REQUEST_IDS[offset],
                               **({"criterion": reference} if offset == 2 else {}))
                          for offset, key in enumerate(keys)]
        share_tokens(a, b, keys)
        # 第三条带着排除标准的引用，引用里是各自任务的方案版本号：任务 b 发的是它自己方案的。
        b.items = [dict(entry, body={**entry["body"], "criterion": references[b.tag]})
                   if "criterion" in entry["body"] else entry for entry in b.items]
        answer = a.batch(a.actor, stage, a.items)
        self.assertEqual(answer.status_code, 200, answer.text)
        singles = [b.single(b.actor, stage, entry) for entry in b.items]
        for response in singles:
            self.assertEqual(response.status_code, 200, response.text)
        results = answer.json()["results"]
        self.assertEqual([result["saved"] for result in results], [True] * 5)
        self.assertEqual([result["zotero_key"] for result in results], keys)
        self.assertEqual([result["request_id"] for result in results],
                         [entry["request_id"] for entry in a.items])
        for result, response in zip(results, singles):
            self.assertIsInstance(result["undo_entry_id"], int)
            self.assertEqual(saved_part(result),
                             {key: value for key, value in response.json().items() if key != "progress"}, result)
        # 进度整批只算一次：和最后一条存完之后单条接口回答里的进度相同。
        self.assertEqual(answer.json()["progress"], singles[-1].json()["progress"])
        self.assertNotIn("archive_state_unknown", answer.json())
        self.assert_same_tables(a, b, f"team={team} stage={stage}: five in one request must write what five write")
        if not team:
            # 个人任务的回执表逐字节比：请求编号、由请求体算出的摘要、撤销编号（令牌在上面换成了同一个）。
            # 第三条的请求体里有各自任务的方案版本号，摘要本来就不同：它只比请求编号、阶段和撤销编号。
            library_a, library_b = a.library_of(a.actor), b.library_of(b.actor)
            others = ("SELECT request_id,stage,digest,undo_entry_id FROM screening_submission_receipts "
                      "WHERE request_id<>? ORDER BY request_id")
            self.assertEqual(a.read(library_a, others, (REQUEST_IDS[2],)),
                             b.read(library_b, others, (REQUEST_IDS[2],)))
            third = "SELECT request_id,stage,undo_entry_id FROM screening_submission_receipts WHERE request_id=?"
            self.assertEqual(a.read(library_a, third, (REQUEST_IDS[2],)),
                             b.read(library_b, third, (REQUEST_IDS[2],)))

        # 点名的那几张表确实有东西（不然上面比的是空表）。团队任务的回执不写在个人库里：
        # 有的表按任务目录里所有的库合起来数。
        tables = a.dump()
        library = a.library_of(a.actor).name
        self.assertEqual(len(tables[(library, TABLE[stage])]), 5, tables[(library, TABLE[stage])])

        def rows_in(table):
            return sum(len(rows) for (_, name), rows in tables.items() if name == table)

        self.assertGreaterEqual(rows_in("workspace_undo"), 5)
        if not team:
            self.assertEqual(rows_in("screening_submission_receipts"), 5)
        criteria = "decision_criteria" if stage == "screen" else "stage2_decision_criteria"
        self.assertEqual(rows_in(criteria), 1)
        self.assertGreaterEqual(rows_in("trace_events"), 5)

    def test_five_in_one_request_write_what_five_single_requests_write(self):
        for team in (False, True):
            for stage in STAGES:
                with self.subTest(team=team, stage=stage):
                    self.check_five(team, stage)

    def test_with_the_request_header_of_the_page_each_item_is_its_own_request_in_the_research_trace(self):
        """页面给每个请求都带 X-Request-ID 请求头。一批里的每一条在研究轨迹里是它自己的一次请求：轨迹的
        请求编号是这一条的请求编号（和单条接口一样），不是整个批量请求的那一个；不然从第二条起会被
        当成「同一个编号、内容不同」拒掉。"""
        for team in (False, True):
            with self.subTest(team=team):
                task = prepared(self.world, "traceheader", team=team, stage="screen")
                items = five(task, KEYS[:5])
                header = str(uuid.uuid4())
                answer = task.call(task.actor, "POST", task.base + ROUTE["screen"] + "/batch",
                                   json_body={"items": items}, extra={"X-Request-ID": header})
                self.assertEqual(answer.status_code, 200, answer.text)
                self.assertEqual([result["saved"] for result in answer.json()["results"]], [True] * 5,
                                 answer.text)
                ids = [entry["request_id"] for entry in items]
                recorded = [row[0] for path in sorted(task.dir.glob("*.db"))
                            for row in (task.read_if_table(path, "trace_write_operations",
                                                           "SELECT request_id FROM trace_write_operations") or ())]
                self.assertNotIn(header, recorded)
                if not team:
                    # 个人任务：轨迹的操作表里正好是这五条，各用自己的请求编号。
                    self.assertEqual(sorted(value for value in recorded if value in ids), sorted(ids), recorded)
                    # 编号写成了大写：轨迹里记的是规范形式（小写），和单条接口记的一样；回答里照发来的原样带回去。
                    upper = five(task, KEYS[5:6], first=40)
                    upper[0]["request_id"] = upper[0]["request_id"].upper()
                    answer = task.batch(task.actor, "screen", upper)
                    self.assertEqual(answer.status_code, 200, answer.text)
                    self.assertEqual(answer.json()["results"][0]["request_id"], upper[0]["request_id"])
                    recorded = [row[0] for path in sorted(task.dir.glob("*.db"))
                                for row in (task.read_if_table(path, "trace_write_operations",
                                                               "SELECT request_id FROM trace_write_operations") or ())]
                    self.assertEqual([value for value in recorded if value.upper() == upper[0]["request_id"]],
                                     [upper[0]["request_id"].lower()], recorded)

    def check_rejected(self, team, stage, cause):
        a, b = self.two_tasks("rej" + cause, team=team, stage=stage)
        keys = KEYS[:5]
        for task in (a, b):
            task.items = five(task, keys, decisions={keys[2]: "maybe"} if cause == "maybe" else None)
            if cause == "expired":
                task.edit(task.library_of(task.actor),
                          "UPDATE batch_decision_previews SET expires=0 WHERE token=?",
                          (task.items[2]["body"]["preview_token"],))
            elif cause == "changed":
                task.decide(task.actor, keys[2], "include", stage)
            elif cause == "version":
                task.items[2]["body"]["expected_policy_version"] += 1
            else:
                self.assertEqual(cause, "maybe")
        share_tokens(a, b, keys)
        answer = a.batch(a.actor, stage, a.items)
        self.assertEqual(answer.status_code, 200, answer.text)
        singles = [b.single(b.actor, stage, entry) for entry in b.items]
        results = answer.json()["results"]
        self.assertEqual([result["saved"] for result in results], [True, True, False, True, True], results)
        for offset, (result, response) in enumerate(zip(results, singles)):
            if offset != 2:
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(saved_part(result),
                                 {key: value for key, value in response.json().items() if key != "progress"},
                                 result)
        self.assert_refused_the_same_way(a, b, [results[2]], [singles[2]],
                                         f"team={team} stage={stage} {cause}")
        self.assert_same_tables(a, b, f"team={team} stage={stage} {cause}")
        # 被拒的那一条什么都不写（团队任务的判定不写在个人库里，那里还没建出来的表也算没有）。
        library, other = a.library_of(a.actor), b.library_of(b.actor)
        self.assertEqual(a.count_if_table(library, "screening_submission_receipts", "request_id=?",
                                          (REQUEST_IDS[2],)), 0)
        if cause != "changed":
            self.assertEqual(a.count_if_table(library, TABLE[stage], "zotero_key=?", (keys[2],)), 0)
        self.assertEqual(a.count_if_table(library, "workspace_undo", "zotero_key=?", (keys[2],)),
                         b.count_if_table(other, "workspace_undo", "zotero_key=?", (keys[2],)))

    def test_a_rejected_item_does_not_stop_the_others_and_writes_nothing(self):
        for team in (False, True):
            for stage in STAGES:
                for cause in ("expired", "changed", "version", "maybe"):
                    with self.subTest(team=team, stage=stage, cause=cause):
                        self.check_rejected(team, stage, cause)

    def test_a_changed_policy_and_unfinished_training_reject_the_items_like_single_requests(self):
        for team in (False, True):
            for stage in STAGES:
                with self.subTest(team=team, stage=stage, cause="policy changed after the preview"):
                    a, b = self.two_tasks("policy", team=team, stage=stage)
                    for task in (a, b):
                        task.items = five(task, KEYS[:5])
                        task.builder.save_stages(task.owner, task.base, lambda stages: None)
                    share_tokens(a, b, KEYS[:5])
                    answer = a.batch(a.actor, stage, a.items)
                    self.assertEqual(answer.status_code, 200, answer.text)
                    singles = [b.single(b.actor, stage, entry) for entry in b.items]
                    self.assert_refused_the_same_way(a, b, answer.json()["results"], singles,
                                                     f"team={team} stage={stage} policy changed")
                    self.assert_same_tables(a, b, "policy changed")
        with self.subTest(team=True, stage="screen", cause="training not finished"):
            a, b = self.two_tasks("pilot", team=True, stage="screen")
            pilot = importlib.import_module("coscreen.pilot_screening")
            for task in (a, b):
                response = task.call(task.owner, "PUT", task.base + "/pilot/settings",
                                     json_body={"pilot_enabled": True, "enforce_pass": True})
                self.assertEqual(response.status_code, 200, response.text)
                created = task.call(task.owner, "POST", task.base + "/pilot/sets", json_body={
                    "sampling": "curated", "curated_keys": KEYS[:10], "size": 10,
                    "thresholds": dict(pilot.DEFAULT_THRESHOLDS), "note": "batch"})
                self.assertEqual(created.status_code, 201, created.text)
                set_id = created.json()["set"]["id"]
                for offset, key in enumerate(KEYS[:10]):
                    gold = task.call(task.owner, "POST", f"{task.base}/pilot/sets/{set_id}/gold", json_body={
                        "zotero_key": key, "decision": "include" if offset % 2 else "exclude", "reason": "gold"})
                    self.assertEqual(gold.status_code, 200, gold.text)
                published = task.call(task.owner, "POST", f"{task.base}/pilot/sets/{set_id}/publish")
                self.assertEqual(published.status_code, 200, published.text)
                task.items = five(task, KEYS[:2])
            share_tokens(a, b, KEYS[:2])
            answer = a.batch(a.actor, "screen", a.items)
            self.assertEqual(answer.status_code, 200, answer.text)
            singles = [b.single(b.actor, "screen", entry) for entry in b.items]
            self.assert_refused_the_same_way(a, b, answer.json()["results"], singles, "training not finished")
            self.assertEqual([result["status"] for result in answer.json()["results"]], [403, 403])
            self.assert_same_tables(a, b, "training not finished")

    def test_the_same_batch_twice_gives_the_same_results_and_writes_nothing_more(self):
        for team in (False, True):
            with self.subTest(team=team):
                a, b = self.two_tasks("twice", team=team, stage="screen")
                a.items = five(a, KEYS[:5], first=10)
                b.items = five(b, KEYS[:5], first=10)
                share_tokens(a, b, KEYS[:5])
                first = a.batch(a.actor, "screen", a.items)
                self.assertEqual(first.status_code, 200, first.text)
                before = a.dump(keep_times=True)
                again = a.batch(a.actor, "screen", a.items)
                self.assertEqual(again.status_code, 200, again.text)
                self.assertEqual(again.json(), first.json())
                self.assertEqual(a.dump(keep_times=True), before)
                for entry in b.items:
                    self.assertEqual(b.single(b.actor, "screen", entry).status_code, 200)
                self.assert_same_tables(a, b, "replay")

    def test_items_without_a_preview_token_are_saved_the_way_a_single_request_saves_them(self):
        for team in (False, True):
            with self.subTest(team=team):
                a, b = self.two_tasks("plain", team=team, stage="screen")
                a.items = five(a, KEYS[:3], tokens=False, first=20, notes={KEYS[1]: "kept note"})
                b.items = five(b, KEYS[:3], tokens=False, first=20, notes={KEYS[1]: "kept note"})
                self.assertEqual(a.items, b.items)
                answer = a.batch(a.actor, "screen", a.items)
                self.assertEqual(answer.status_code, 200, answer.text)
                self.assertEqual([saved_part(result) for result in answer.json()["results"]], [{"saved": True}] * 3)
                for entry in b.items:
                    response = b.single(b.actor, "screen", entry)
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual({key: value for key, value in response.json().items() if key != "progress"},
                                     {"saved": True})
                self.assert_same_tables(a, b, "no preview token")

    def test_a_request_that_is_not_allowed_is_refused_as_a_whole(self):
        for team in (False, True):
            with self.subTest(team=team):
                task = prepared(self.world, "bad", team=team, stage="screen")
                base, who = task.base, task.actor
                good = item(KEYS[0], "include", request_id=REQUEST_IDS[0])
                with_token = five(task, [KEYS[1]], first=30)[0]
                # 点名别人的筛选库（个人任务里是另一位账号的，团队任务里是负责人的）：带不带预览令牌，
                # 批量接口都回单条接口那一句（每条路由都在 require_user 里回 403），什么都不写。
                other_workspace = task.users["stranger"].username if not team else task.owner.username
                named = task.batch(who, "screen", [good], params={"screener": other_workspace})
                named_single = task.single(who, "screen", good, params={"screener": other_workspace})
                previewed = task.batch(who, "screen", [with_token], params={"screener": other_workspace})
                previewed_single = task.single(who, "screen", with_token, params={"screener": other_workspace})
                for whole, one in ((named, named_single), (previewed, previewed_single)):
                    self.assertEqual((whole.status_code, whole.text), (one.status_code, one.text),
                                     (whole.text, one.text))
                self.assertEqual(named.status_code, 403, named.text)
                before = task.dump(keep_times=True)

                too_many = [item(KEYS[number % len(KEYS)], "include", request_id=REQUEST_IDS[number])
                            for number in range(MAX_ITEMS + 1)]
                response = task.batch(who, "screen", too_many)
                self.assertEqual(response.status_code, 400, response.text)
                self.assertEqual(json.loads(response.text), {"detail": "一次最多提交 50 条判定。"})
                response = task.batch(who, "screen", [good, item(KEYS[0], "exclude", request_id=REQUEST_IDS[1])])
                self.assertEqual(response.status_code, 400, response.text)
                self.assertEqual(json.loads(response.text), {"detail": "无效或重复的文献键。"})
                for label, shape in (("no items", {}), ("no items in the list", {"items": []}),
                                     ("an item without a body", {"items": [{"request_id": REQUEST_IDS[2]}]}),
                                     ("an empty request id", {"items": [{"request_id": "", "body": good["body"]}]}),
                                     ("another decision", {"items": [{"request_id": REQUEST_IDS[2], "body": {
                                         "zotero_key": KEYS[0], "decision": "perhaps"}}]}),
                                     ("items that are not a list", {"items": good})):
                    with self.subTest(shape=label):
                        response = task.call(who, "POST", base + "/decisions/batch", json_body=shape)
                        self.assertEqual(response.status_code, 422, (label, response.text[:300]))
                stranger = task.users["stranger"]
                single = task.single(stranger, "screen", good)
                whole = task.batch(stranger, "screen", [good])
                self.assertEqual((whole.status_code, whole.text), (single.status_code, single.text))
                missing_id = "00000000-0000-4000-8000-000000000000"
                missing = task.call(who, "POST", f"/api/tasks/{missing_id}/decisions/batch",
                                    json_body={"items": [good]})
                single_missing = task.call(who, "POST", f"/api/tasks/{missing_id}/decisions",
                                           json_body=good["body"], extra={"X-Request-ID": good["request_id"]})
                self.assertEqual((missing.status_code, missing.text),
                                 (single_missing.status_code, single_missing.text))
                anonymous = task.builder.client.post(base + "/decisions/batch", json={"items": [good]})
                single_anonymous = task.builder.client.post(base + "/decisions", json=good["body"])
                self.assertEqual(anonymous.status_code, 401, anonymous.text)
                self.assertEqual((anonymous.status_code, anonymous.text),
                                 (single_anonymous.status_code, single_anonymous.text))
                # 某一条的请求编号不是 UUID：单条接口带着同样的编号回 400，批量接口回同一句，整批都不收。
                odd = item(KEYS[1], "include", request_id="not-a-uuid")
                single_odd = task.single(who, "screen", odd)
                whole_odd = task.batch(who, "screen", [good, odd])
                self.assertEqual(single_odd.status_code, 400, single_odd.text)
                self.assertEqual((whole_odd.status_code, whole_odd.text), (single_odd.status_code, single_odd.text),
                                 (single_odd.text, whole_odd.text))
                self.assertEqual(task.dump(keep_times=True), before, "a refused request must write nothing")

    def test_a_member_who_may_not_screen_is_refused_as_a_whole(self):
        # 团队任务里的仲裁员，负责人把他的筛选参与关掉了：是任务的人（登录校验放行），但没有资格筛选。
        # 单条接口回一句 403；批量接口在动手之前就把整批拒了，回话和单条接口相同——
        # 不是每一条各回一句，什么都不写。
        task = prepared(self.world, "noscreen", team=True, stage="screen")
        reconciler, base = task.members[1], task.base
        chosen = task.call(task.owner, "PUT", base + f"/collaboration/business-role/{reconciler.user_id}",
                           json_body={"business_role": "reconciler"})
        self.assertEqual(chosen.status_code, 200, chosen.text)
        switched = task.call(task.owner, "PUT",
                             base + f"/collaboration/members/{reconciler.user_id}/screening",
                             json_body={"screening_enabled": False})
        self.assertEqual(switched.status_code, 200, switched.text)
        good = item(KEYS[0], "include", request_id=REQUEST_IDS[0])
        before = task.dump(keep_times=True)
        single = task.single(reconciler, "screen", good)
        whole = task.batch(reconciler, "screen",
                           [good, item(KEYS[1], "include", request_id=REQUEST_IDS[1])])
        self.assertEqual(single.status_code, 403, single.text)
        self.assertEqual((whole.status_code, whole.text), (single.status_code, single.text),
                         (single.text, whole.text))
        self.assertEqual(task.dump(keep_times=True), before, "a refused batch must write nothing")

    def test_an_odd_request_id_is_answered_first_like_the_single_route(self):
        # 某一条的请求编号不是 UUID，同时任务不存在、或者这个人没有资格筛选：单条接口的请求头在
        # require_user 里、查任务之前就核对，回的是 400。批量接口按同样的先后回答同一句，什么都不写。
        odd = item(KEYS[0], "include", request_id="not-a-uuid")
        missing_id = "00000000-0000-4000-8000-000000000000"
        missing = self.world.builder.client.post(f"/api/tasks/{missing_id}/decisions/batch",
                                                 json={"items": [odd]})
        single_missing = self.world.builder.client.post(f"/api/tasks/{missing_id}/decisions",
                                                        json=odd["body"],
                                                        headers={"X-Request-ID": odd["request_id"]})
        self.assertEqual(single_missing.status_code, 401, single_missing.text)
        self.assertEqual((missing.status_code, missing.text),
                         (single_missing.status_code, single_missing.text), missing.text)
        task = prepared(self.world, "oddorder", team=True, stage="screen")
        base, who = task.base, task.actor
        missing = task.call(who, "POST", f"/api/tasks/{missing_id}/decisions/batch", json_body={"items": [odd]})
        single_missing = task.call(who, "POST", f"/api/tasks/{missing_id}/decisions", json_body=odd["body"],
                                   extra={"X-Request-ID": odd["request_id"]})
        self.assertEqual(single_missing.status_code, 400, single_missing.text)
        self.assertEqual((missing.status_code, missing.text),
                         (single_missing.status_code, single_missing.text), missing.text)
        stage2_missing = task.call(who, "POST", f"/api/tasks/{missing_id}/stage2/decisions/batch",
                                   json_body={"items": [odd]})
        self.assertEqual((stage2_missing.status_code, stage2_missing.text),
                         (single_missing.status_code, single_missing.text), stage2_missing.text)
        # 团队任务里的仲裁员，负责人把他的筛选参与关掉了：是任务的人，但没有资格筛选。
        reconciler = task.members[1]
        chosen = task.call(task.owner, "PUT", base + f"/collaboration/business-role/{reconciler.user_id}",
                           json_body={"business_role": "reconciler"})
        self.assertEqual(chosen.status_code, 200, chosen.text)
        switched = task.call(task.owner, "PUT",
                             base + f"/collaboration/members/{reconciler.user_id}/screening",
                             json_body={"screening_enabled": False})
        self.assertEqual(switched.status_code, 200, switched.text)
        before = task.dump(keep_times=True)
        single = task.single(reconciler, "screen", odd)
        whole = task.batch(reconciler, "screen",
                           [item(KEYS[0], "include", request_id=REQUEST_IDS[0]), odd])
        self.assertEqual(single.status_code, 400, single.text)
        self.assertEqual((whole.status_code, whole.text), (single.status_code, single.text), whole.text)
        self.assertEqual(task.dump(keep_times=True), before, "a refused batch must write nothing")

    def test_the_switch_only_governs_the_page(self):
        switches = importlib.import_module("coscreen.runtime_switches")
        names = ("REVIEWFLOW_FAST_PATHS", "REVIEWFLOW_DECISION_BATCH_SUBMIT")
        saved = {name: os.environ.get(name) for name in names}
        try:
            for name in names:
                os.environ.pop(name, None)
            importlib.reload(switches)
            self.assertTrue(switches.DECISION_BATCH_SUBMIT)
            os.environ["REVIEWFLOW_DECISION_BATCH_SUBMIT"] = "off"
            importlib.reload(switches)
            self.assertFalse(switches.DECISION_BATCH_SUBMIT)
            os.environ["REVIEWFLOW_DECISION_BATCH_SUBMIT"] = "on"
            os.environ["REVIEWFLOW_FAST_PATHS"] = "off"
            importlib.reload(switches)
            self.assertFalse(switches.DECISION_BATCH_SUBMIT, "the master switch comes first")
        finally:
            for name, value in saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
            importlib.reload(switches)
        with mock.patch.object(switches, "DECISION_BATCH_SUBMIT", False):
            self.assertIs(self.main_mod.runtime()["decision_batch_submit"], False)
            task = prepared(self.world, "switch", team=False, stage="screen")
            answer = task.batch(task.actor, "screen", five(task, KEYS[:2], first=20))
            self.assertEqual([result["saved"] for result in answer.json()["results"]], [True, True], answer.text)
        with mock.patch.object(switches, "DECISION_BATCH_SUBMIT", True):
            self.assertIs(self.main_mod.runtime()["decision_batch_submit"], True)

    def test_the_single_routes_answer_what_they_answered_before_the_shared_function(self):
        switches = importlib.import_module("coscreen.runtime_switches")
        recorded_both = []
        for enabled in (True, False):
            # ``create`` 让这一个用例也能在还没有这个开关的源码上跑：那就是在录金样。
            with self.subTest(switch=enabled), \
                    mock.patch.object(switches, "DECISION_BATCH_SUBMIT", enabled, create=True):
                world = World(self.builder, self.users)
                recorded_both.append(single_scenarios(self.builder, lambda team: world.task("old", team=team)))
        # 这个开关只管页面：开、关两遍单条接口的回答一模一样。
        self.assertEqual(recorded_both[0], recorded_both[1])
        recorded = recorded_both[0]
        target = os.environ.get("RF_DECISION_BATCH_RECORD")
        if target:
            Path(target).write_text(json.dumps(recorded, ensure_ascii=False, indent=1) + "\n",
                                    encoding="utf-8", newline="\n")
            return
        expected = json.loads(GOLDEN.read_text(encoding="utf-8"))
        self.assertEqual([row["name"] for row in recorded], [row["name"] for row in expected])
        for now, before in zip(recorded, expected):
            # 响应头录下来是元组，金样读回来是列表：比列表。
            self.assertEqual((now["status"], now["body"], [list(header) for header in now["headers"]]),
                             (before["status"], before["body"], before["headers"]),
                             f"{before['name']}: the single route answers differently now")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
