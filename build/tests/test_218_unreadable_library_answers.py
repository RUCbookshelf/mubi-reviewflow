# -*- coding: utf-8 -*-
"""团队任务里有人的库文件读不出来（被换成普通文字、被清空、不在了）时，不再整个报服务器错误。

能读的照常给，读不出来的那个人给一行零进度并带上标记（``library_state``）；负责人问团队进度时
他自己的库读不出来，照实说「文件坏了，恢复原来的库文件」；工作区总览同样不被拖垮；成员自己
打开自己的库时分得清「被占用，等一下就好」和「文件坏了，等下去也没用」。

这里的服务器模式用例走真实接口。直接读 SQLite 只用来从合成任务里取证（整份库文件的内容）；
换库文件就是把一份内容放到那个位置上，产品怎么写全靠接口。
"""
from __future__ import annotations

import gc
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from unittest import mock

fixture = tempfile.TemporaryDirectory(prefix="rf_unreadable_library_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import runtime_switches, tasks as tasks_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import app, DATA_DIR  # noqa: E402
from custom_backend.team_http_errors import (  # noqa: E402
    SCREENER_LIBRARY_UNAVAILABLE_MESSAGE,
    SCREENER_LIBRARY_UNREADABLE_MESSAGE,
)

PASSWORD = "Unreadable-Library-2026"
TREE = Path(__file__).resolve().parents[2]
PLAIN_TEXT = b"this is not a library file\n" * 100
UNREADABLE = {"error_code": "screening_library_unreadable", "message": SCREENER_LIBRARY_UNREADABLE_MESSAGE}
#: 「可能正被占用」那句 503 的统一形状（所有回这句的地方同形，句子逐字不变）。
BUSY = {"error_code": "screening_library_busy",
        "message": SCREENER_LIBRARY_UNAVAILABLE_MESSAGE,
        "message_key": "screening_library_busy", "retryable": True}

_TITLES = (
    "Telerehabilitation after knee replacement improves mobility",
    "Does coffee consumption protect against liver fibrosis?",
    "A pragmatic trial of text-message reminders for hypertension",
    "Yoga for chronic low back pain in office workers",
    "Urban green space and childhood asthma exacerbations",
    "Metformin in non-diabetic adults with fatty liver disease",
    "Peer support for first-episode psychosis: a cohort analysis",
    "Surgical versus conservative care for rotator cuff tears",
)


def ris(count: int) -> bytes:
    lines = []
    for index in range(1, count + 1):
        lines += ["TY  - JOUR", f"ID  - K{index}",
                  f"TI  - {_TITLES[(index - 1) % len(_TITLES)]}",
                  "AU  - Unreadable, Author", f"PY  - 202{index % 10}",
                  "JO  - Journal of Open Reads", f"DO  - 10.1/k{index}", "ER  - ", ""]
    return ("\n".join(lines)).encode("utf-8")


def library_snapshot(path: Path) -> bytes:
    """这间库文件现在的完整内容（先把写日志并进主文件）。"""
    wal = path.with_name(path.name + "-wal")
    if wal.exists():
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True,
                                     timeout=5.0)) as conn:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return path.read_bytes()


def install_library(path: Path, content: bytes) -> None:
    """把一份库文件内容放进这个位置；旧文件的写日志一并清掉（换文件就是这个意思）。"""
    for suffix in ("-wal", "-shm"):
        side = path.with_name(path.name + suffix)
        if side.exists():
            side.unlink()
    path.write_bytes(content)


def without_table(content: bytes, table: str) -> bytes:
    """一份少了 ``table`` 这张表的库文件（外部工具动过的副本）：文件还是一间库，读到那张表才出错。"""
    with tempfile.TemporaryDirectory(prefix="rf_unreadable_copy_") as scratch:
        copy = Path(scratch) / "copy.db"
        copy.write_bytes(content)
        with closing(sqlite3.connect(copy)) as conn:
            conn.execute("PRAGMA journal_mode=DELETE")
            conn.execute(f"DROP TABLE {table}")
            conn.commit()
        return copy.read_bytes()


class Actor:
    def __init__(self, user):
        self.user_id = user["id"]
        self.username = user["username"]
        self.token = auth_mod.create_access_token(user["id"], user["username"])


@contextmanager
def switched_off():
    """「读不出来的库也照常回答」这个开关关着（总开关关着时也是这样）。"""
    with mock.patch.object(runtime_switches, "UNREADABLE_LIBRARIES_ANSWERED", False):
        yield


class UnreadableLibraryTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        # 服务器出错时照实回 500，不把异常抛进测试：有一处要断言 500。
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.client.__enter__()
        cls.owner, cls.b, cls.c, cls.stranger = (
            Actor(auth_mod.create_user(name, PASSWORD))
            for name in ("unreadowner", "unreadb", "unreadc", "unreadstranger"))

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()
        fixture.cleanup()

    @contextmanager
    def _mode(self, value):
        saved = os.environ.get("REVIEWFLOW_MODE")
        os.environ["REVIEWFLOW_MODE"] = value
        try:
            yield
        finally:
            os.environ["REVIEWFLOW_MODE"] = saved

    # -- 页面上的动作，一个方法一个 ------------------------------------------
    def call(self, who, method, path, *, json_body=None, files=None, params=None):
        headers = {}
        if who is not None:
            headers["Authorization"] = "Bearer " + who.token
        if method.upper() != "GET":
            headers["X-Request-ID"] = str(uuid.uuid4())
        return self.client.request(method, path, json=json_body, files=files,
                                   params=params, headers=headers)

    def new_task(self, label, records=8) -> str:
        name = f"unreadable-{label}-{uuid.uuid4().hex[:6]}"
        response = self.call(self.owner, "POST", "/api/tasks",
                             json_body={"name": name, "description": "unreadable libraries"})
        self.assertEqual(response.status_code, 201, response.text)
        task_id = response.json()["task_id"]
        imported = self.call(self.owner, "POST", f"/api/tasks/{task_id}/import",
                             files={"file": (name + ".ris", ris(records), "text/plain")})
        self.assertEqual(imported.status_code, 200, imported.text)
        return task_id

    def progress(self, who, task_id):
        return self.call(who, "GET", f"/api/tasks/{task_id}/team-progress")

    def open(self, who, task_id):
        """打开任务：先刷新任务列表，再看团队面板。"""
        listed = self.call(who, "GET", "/api/tasks", params={"include_archived": "true"})
        self.assertEqual(listed.status_code, 200, listed.text)
        return self.progress(who, task_id)

    def set_business_role(self, task_id, member, role):
        return self.call(self.owner, "PUT",
                         f"/api/tasks/{task_id}/collaboration/business-role/{member.user_id}",
                         json_body={"business_role": role})

    def invite(self, task_id, member):
        response = self.call(self.owner, "POST", f"/api/tasks/{task_id}/collaboration/invite",
                             json_body={"username": member.username, "role": "coder"})
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(self.set_business_role(task_id, member, "coder").status_code, 200)
        self.assertEqual(self.open(member, task_id).status_code, 200)

    def settings(self, who, task_id) -> dict:
        response = self.call(who, "GET", f"/api/tasks/{task_id}/workflow-settings")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def vote(self, who, task_id, key, stage="screen"):
        policy = self.settings(who, task_id)["version"]
        route = "decisions" if stage == "screen" else "stage2/decisions"
        return self.call(who, "POST", f"/api/tasks/{task_id}/{route}",
                         json_body={"zotero_key": key, "decision": "include",
                                    "reason": "", "notes": "", "tags": None,
                                    "expected_policy_version": policy})

    def team_of_three(self, label) -> str:
        """负责人和两位筛选员，三个人筛过的文献不一样多。"""
        task_id = self.new_task(label)
        self.assertEqual(self.open(self.owner, task_id).status_code, 200)
        self.assertEqual(self.set_business_role(task_id, self.owner, "coder").status_code, 200)
        self.invite(task_id, self.b)
        self.invite(task_id, self.c)
        # K1：负责人和 b 投；K2：三个人都投——全员一致才算定下来、才进得了全文；
        # K3、K4、K6：只有 c 投；K5：只有 b 投。三个人初筛的数目是 2、3、4，各不相同。
        for key in ("K1", "K2"):
            for who in (self.owner, self.b):
                voted = self.vote(who, task_id, key)
                self.assertEqual(voted.status_code, 200, voted.text)
        voted = self.vote(self.c, task_id, "K2")
        self.assertEqual(voted.status_code, 200, voted.text)
        for key in ("K3", "K4", "K6"):
            voted = self.vote(self.c, task_id, key)
            self.assertEqual(voted.status_code, 200, voted.text)
        voted = self.vote(self.b, task_id, "K5")
        self.assertEqual(voted.status_code, 200, voted.text)
        for who in (self.owner, self.b):
            voted = self.vote(who, task_id, "K2", stage="fulltext")
            self.assertEqual(voted.status_code, 200, voted.text)
        return task_id

    # -- 换文件、取证 ---------------------------------------------------------
    def library_of(self, task_id, member) -> Path:
        folder = tasks_mod.find_task(task_id, DATA_DIR).dir
        return folder / f"{tasks_mod.slugify_screener(member.username)}.db"

    def replace_library(self, task_id, victim, content: bytes) -> bytes:
        """把 ``victim`` 的库文件换成另一份内容；回原来那份的内容。"""
        path = self.library_of(task_id, victim)
        original = library_snapshot(path)
        install_library(path, content)
        return original

    # -- 断言用的尺子 ---------------------------------------------------------
    @staticmethod
    def row_of(body: dict, member) -> dict:
        return next(row for row in body["members"] if row["username"] == member.username)

    @staticmethod
    def without_state(row: dict) -> dict:
        return {key: value for key, value in row.items() if key != "library_state"}

    def assert_zero_progress(self, row: dict, state: str, healthy: dict):
        """一行零进度，带着标记；这一行的其余东西（身份、角色、裁决那一块）和健康时一样。"""
        self.assertEqual(row["library_state"], state, row)
        self.assertEqual({key: row[key] for key in ("stage1", "stage2", "coding")},
                         {"stage1": {"completed": 0, "total": 0, "updated_at": None},
                          "stage2": {"completed": 0, "total": 0, "updated_at": None},
                          "coding": {"completed": 0, "total": 0, "updated_at": None}}, row)
        rest = lambda item: {key: value for key, value in item.items()  # noqa: E731
                             if key not in ("library_state", "stage1", "stage2", "coding")}
        self.assertEqual(rest(row), rest(healthy), row)

    def assert_mismatch(self, body: dict, member, issue: str):
        found = [entry for entry in body["source_mismatches"] if entry["user_id"] == member.user_id]
        self.assertEqual(len(found), 1, body["source_mismatches"])
        self.assertEqual((found[0]["username"], found[0]["issue"]), (member.username, issue), found[0])

    def assert_rest_as_healthy(self, body: dict, healthy: dict):
        """工作区总览除了团队进度以外的部分。和健康时不同的只有变成「暂时数不出来」
        的那几项：计数、状态、原因换掉，数得出来时才带的范围和版本号跟着没有；
        其余每一项、每一处都和健康时一样——不猜一个数，也不报错。"""
        counted = ("count", "count_state", "reason_code", "scope", "policy_version")
        self.assertEqual({key: value for key, value in body.items() if key not in ("team_progress", "items")},
                         {key: value for key, value in healthy.items() if key not in ("team_progress", "items")})
        self.assertEqual([item["id"] for item in body["items"]], [item["id"] for item in healthy["items"]])
        changed = 0
        for item, was in zip(body["items"], healthy["items"]):
            if item == was:
                continue
            changed += 1
            self.assertEqual({key: value for key, value in item.items() if key not in counted},
                             {key: value for key, value in was.items() if key not in counted}, item)
            self.assertFalse(set(item) - set(was), item)
            self.assertEqual(was["count_state"], "known", item)
            self.assertEqual((item["count"], item["count_state"]),
                             (None, "unavailable"), item)
            self.assertIn(item["reason_code"],
                          ("overview.count_unavailable", "overview.fulltext_unavailable"), item)
        self.assertGreater(changed, 0, body["items"])

    def overview(self, who, task_id):
        """工作区总览（去掉回答的时刻，比较时用）。"""
        response = self.call(who, "GET", f"/api/tasks/{task_id}/workspace-overview")
        self.assertEqual(response.status_code, 200, response.text[:300])
        body = response.json()
        body.pop("as_of", None)
        return body

    def own_reads(self, task_id, member, *, slow_articles=True):
        """成员自己打开自己的库的几条读取：{名字: 回答}。``slow_articles``：文献列表也读
        （库被占着时它要等上几十秒才回，只有不赶时间的用例读它）。"""
        reads = {
            "queue": ("GET", f"/api/tasks/{task_id}/work-queue/screen", None),
            "counts": ("GET", f"/api/tasks/{task_id}/work-queue/screen?view=counts", None),
            "settings": ("GET", f"/api/tasks/{task_id}/workflow-settings", None),
            "progress": ("GET", f"/api/tasks/{task_id}/progress", None),
        }
        if slow_articles:
            reads["articles"] = ("GET", f"/api/tasks/{task_id}/articles", None)
        return {name: self.call(member, method, path)
                for name, (method, path, _) in reads.items()}

    # -- 1. 团队进度 ----------------------------------------------------------
    def test_a_member_library_that_cannot_be_read_no_longer_fails_team_progress(self):
        task_id = self.team_of_three("progress")
        healthy = {who: self.progress(who, task_id).content for who in (self.owner, self.b, self.c)}
        healthy_rows = {who: self.row_of(json.loads(content), who)
                        for who, content in healthy.items()}
        # 健康的时候没有标记。
        for row in healthy_rows.values():
            self.assertNotIn("library_state", row, row)
        # 三个人筛过的数目不一样多，别人才对得上号。
        self.assertEqual(len({json.dumps(row["stage1"], sort_keys=True)
                              for row in healthy_rows.values()}), 3, healthy_rows)
        path = self.library_of(task_id, self.b)
        original = library_snapshot(path)
        # 普通文字、0 字节：来源清单上报得出来；缺了决定表的副本：文件里的编号还对得上，
        # 来源清单上报不出来，只靠进度这一行的标记。
        cases = ((PLAIN_TEXT, "library_unverifiable"),
                 (b"", "library_unverifiable"),
                 (without_table(original, "decisions"), None))
        try:
            for content, issue in cases:
                install_library(path, content)
                for who in (self.owner, self.b, self.c):
                    with self.subTest(content=content[:12], asked_by=who.username):
                        before = json.loads(healthy[who])
                        response = self.progress(who, task_id)
                        self.assertEqual(response.status_code, 200, response.text[:300])
                        body = response.json()
                        # 这个人：零进度 + 标记；别人：和健康时逐字段相同。
                        self.assert_zero_progress(self.row_of(body, self.b), "file_unreadable",
                                                  self.row_of(before, self.b))
                        for other in (self.owner, self.c):
                            self.assertEqual(self.row_of(body, other), self.row_of(before, other),
                                             other.username)
                        # 「暂未生效」那个数照常给。
                        for other in (self.owner, self.c):
                            self.assertEqual(self.row_of(body, other)["arbitration"],
                                             self.row_of(before, other)["arbitration"])
                        # 团队面板那句现成的提示靠这一条。
                        if issue is None:
                            self.assertEqual([m for m in body["source_mismatches"]
                                              if m["user_id"] == self.b.user_id], [])
                        else:
                            self.assert_mismatch(body, self.b, issue)
                        # 回答的其余部分和健康时一样。
                        self.assertEqual({key: value for key, value in body.items()
                                          if key not in ("members", "source_mismatches")},
                                         {key: value for key, value in before.items()
                                          if key not in ("members", "source_mismatches")})
                        self.assertEqual([m for m in body["source_mismatches"]
                                          if m["user_id"] != self.b.user_id],
                                         [m for m in before["source_mismatches"]
                                          if m["user_id"] != self.b.user_id])

            # 文件恢复以后，回答和从来没坏过时逐字节相同。
            install_library(path, original)
            for who in (self.owner, self.b, self.c):
                self.assertEqual(self.progress(who, task_id).content, healthy[who], who.username)
        finally:
            install_library(path, original)

    def test_readable_members_keep_their_own_counts(self):
        """能读的成员的读数按人钉死：健康时、别人的库读不出来时都一字不差。

        team_of_three 里三个人初筛投过的数目是 2、3、4；总数是 8 篇目录；
        复筛的总数是 1（这一条也钉住了读数走的是队列资格口径）。
        读不出来的那位是零进度行，别的两个人的每一段读数都不许动。"""
        task_id = self.team_of_three("counts")
        healthy = self.progress(self.owner, task_id).json()

        def counted(body):
            return {row["username"]: (row["stage1"]["completed"], row["stage1"]["total"],
                                      row["stage2"]["completed"], row["stage2"]["total"])
                    for row in body["members"]}
        self.assertEqual(counted(healthy), {
            self.owner.username: (2, 8, 1, 1),
            self.b.username: (3, 8, 1, 1),
            self.c.username: (4, 8, 0, 1)}, counted(healthy))
        original = self.replace_library(task_id, self.b, PLAIN_TEXT)
        try:
            broken = self.progress(self.owner, task_id).json()
            self.assert_zero_progress(self.row_of(broken, self.b), "file_unreadable",
                                      self.row_of(healthy, self.b))
            still = {name: counts for name, counts in counted(broken).items()
                     if name != self.b.username}
            self.assertEqual(still, {name: counts for name, counts in counted(healthy).items()
                                     if name != self.b.username}, still)
        finally:
            install_library(self.library_of(task_id, self.b), original)

    def test_a_missing_library_keeps_its_zero_row_and_says_which_case_it_is(self):
        task_id = self.team_of_three("missing")
        healthy = self.progress(self.owner, task_id).content
        path = self.library_of(task_id, self.c)
        original = library_snapshot(path)
        install_library(path, b"placeholder")
        path.unlink()
        try:
            answered = self.progress(self.owner, task_id)
            self.assertEqual(answered.status_code, 200, answered.text[:300])
            body = answered.json()
            self.assert_zero_progress(self.row_of(body, self.c), "file_missing",
                                      self.row_of(json.loads(healthy), self.c))
            self.assert_mismatch(body, self.c, "not_regular_file")
            with switched_off():
                before = self.progress(self.owner, task_id)
            self.assertEqual(before.status_code, 200, before.text[:300])
            # 开关关着时这一行没有标记；其余和开着时相同。
            self.assertEqual(self.without_state(self.row_of(body, self.c)),
                             self.row_of(before.json(), self.c))
            self.assertEqual({**body, "members": [self.without_state(row) for row in body["members"]]},
                             before.json())
        finally:
            install_library(path, original)
        self.assertEqual(self.progress(self.owner, task_id).content, healthy)

    def test_the_owner_s_own_unreadable_library_is_said_plainly_and_left_alone(self):
        task_id = self.team_of_three("owner")
        healthy = self.progress(self.owner, task_id).content
        original = self.replace_library(task_id, self.owner, b"placeholder")
        try:
            for content in (PLAIN_TEXT, b""):
                with self.subTest(content=content[:12]):
                    install_library(self.library_of(task_id, self.owner), content)
                    answered = self.progress(self.owner, task_id)
                    self.assertEqual(answered.status_code, 503, answered.text[:300])
                    self.assertEqual(answered.json()["detail"], UNREADABLE, answered.text[:300])
                    # 这次读取没有往坏文件里写一个字节（原来会被补成一间空库）。
                    self.assertEqual(self.library_of(task_id, self.owner).read_bytes(), content)
                    # 成员来问：也不是 500。
                    for who in (self.b, self.c):
                        self.assertEqual(self.progress(who, task_id).status_code, 503, who.username)
            install_library(self.library_of(task_id, self.owner), original)
            self.assertEqual(self.progress(self.owner, task_id).content, healthy)
        finally:
            install_library(self.library_of(task_id, self.owner), original)

    def test_switched_off_team_progress_fails_as_it_did(self):
        task_id = self.team_of_three("off")
        original = self.replace_library(task_id, self.b, PLAIN_TEXT)
        try:
            with switched_off():
                for who in (self.owner, self.b):
                    answered = self.progress(who, task_id)
                    self.assertEqual(answered.status_code, 500, (who.username, answered.text[:200]))
                    self.assertEqual(answered.json(), {"detail": "服务暂时无法完成请求，请稍后重试。"})
        finally:
            install_library(self.library_of(task_id, self.b), original)

    def test_the_master_switch_closes_this_switch_too(self):
        script = ("import sys; sys.path.insert(0, sys.argv[1]); "
                  "from coscreen import runtime_switches as s; "
                  "print(s.UNREADABLE_LIBRARIES_ANSWERED, s.TEAM_STATE_REMEMBERED)")
        env = {**os.environ, "REVIEWFLOW_FAST_PATHS": "off", "PYTHONUTF8": "1"}
        done = subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", script, str(TREE)],
                              capture_output=True, text=True, env=env, cwd=str(TREE))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.split(), ["False", "False"], done.stdout)

    def test_desktop_mode_answers_as_before_and_personal_tasks_tell_a_damaged_library(self):
        # 桌面模式：团队进度接口不开放，和原来一样。
        task_id = self.team_of_three("desktop")
        with self._mode("desktop"):
            answered = self.progress(self.owner, task_id)
        self.assertEqual(answered.status_code, 404, answered.text[:200])

        # 不是团队任务：库是好的时候没有标记，开关开和关回答相同。
        personal = self.new_task("personal")
        self.assertEqual(self.open(self.owner, personal).status_code, 200)
        healthy = self.progress(self.owner, personal).content
        self.assertNotIn(b"library_state", healthy)
        with switched_off():
            self.assertEqual(self.progress(self.owner, personal).content, healthy)
        original = self.replace_library(personal, self.owner, PLAIN_TEXT)
        try:
            # 库文件是普通文字（坏了）：开关关着回原来那句「工作库没准备好」；开关开着照实说
            # 「文件坏了，恢复原来的库文件」——和个人任务的库是 0 字节时同一个道理（整改时定的：
            # 库坏了对谁都照实说）。两句都不是服务器错误。
            with switched_off():
                before = self.progress(self.owner, personal)
            self.assertEqual(before.status_code, 503, before.text[:200])
            self.assertEqual(before.json()["detail"]["error_code"], "team_owner_storage_unprepared")
            told = self.progress(self.owner, personal)
            self.assertEqual(told.status_code, 503, told.text[:200])
            self.assertEqual(told.json()["detail"]["error_code"], "screening_library_unreadable")
        finally:
            install_library(self.library_of(personal, self.owner), original)
        self.assertEqual(self.progress(self.owner, personal).content, healthy)

    # -- 2. 工作区总览 --------------------------------------------------------
    def test_workspace_overview_still_answers_and_marks_the_task(self):
        broken, other = self.team_of_three("overview-a"), self.team_of_three("overview-b")
        healthy = {(task, who): self.overview(who, task)
                   for task in (broken, other) for who in (self.owner, self.b)}
        for (task, who), body in healthy.items():
            self.assertEqual(body["team_progress"]["count_state"], "known", (task, who))
            for row in body["team_progress"]["members"]:
                self.assertNotIn("library_state", row, row)
        original = self.replace_library(broken, self.b, PLAIN_TEXT)
        try:
            # 坏了的那个任务：负责人看，200，这个人被标出来，别的东西照常。
            seen = self.overview(self.owner, broken)
            self.assertEqual(seen["team_progress"]["count_state"], "known", seen["team_progress"])
            self.assert_zero_progress(self.row_of(seen["team_progress"], self.b), "file_unreadable",
                                      self.row_of(healthy[(broken, self.owner)]["team_progress"], self.b))
            for other_member in (self.owner, self.c):
                self.assertEqual(self.row_of(seen["team_progress"], other_member),
                                 self.row_of(healthy[(broken, self.owner)]["team_progress"], other_member))
            self.assert_rest_as_healthy(seen, healthy[(broken, self.owner)])
            # 这个人自己看：也是 200，自己那一行被标出来。
            own = self.overview(self.b, broken)
            self.assert_zero_progress(self.row_of(own["team_progress"], self.b), "file_unreadable",
                                      self.row_of(healthy[(broken, self.b)]["team_progress"], self.b))
            # 另一个任务不受影响。
            for who in (self.owner, self.b):
                self.assertEqual(self.overview(who, other), healthy[(other, who)], who.username)
            # 0 字节同样。
            install_library(self.library_of(broken, self.b), b"")
            emptied = self.overview(self.owner, broken)
            self.assertEqual(emptied, seen)
        finally:
            install_library(self.library_of(broken, self.b), original)
        for task in (broken, other):
            for who in (self.owner, self.b):
                self.assertEqual(self.overview(who, task), healthy[(task, who)], (task, who))

    # -- 3. 成员自己的提示 ----------------------------------------------------
    def assert_refused(self, response, detail):
        self.assertEqual(response.status_code, 503, response.text[:300])
        self.assertEqual(response.json()["detail"], detail, response.text[:300])

    def test_the_member_s_own_reads_say_the_file_is_damaged(self):
        task_id = self.team_of_three("own")
        original = self.replace_library(task_id, self.b, b"placeholder")
        path = self.library_of(task_id, self.b)
        try:
            # 普通文字：503，新的原因代码，新的那句话。
            install_library(path, PLAIN_TEXT)
            for name, response in self.own_reads(task_id, self.b).items():
                with self.subTest(read=name):
                    self.assert_refused(response, UNREADABLE)
            self.assertEqual(path.read_bytes(), PLAIN_TEXT)
            # 0 字节：归到「文件坏了」；这次读取没有把它补成一间空库。
            install_library(path, b"")
            for name, response in self.own_reads(task_id, self.b).items():
                with self.subTest(read=name):
                    self.assert_refused(response, UNREADABLE)
            self.assertEqual(path.read_bytes(), b"")
        finally:
            install_library(path, original)

    def test_a_library_that_is_merely_busy_keeps_the_usual_answer(self):
        task_id = self.team_of_three("busy")
        path = self.library_of(task_id, self.b)
        original = library_snapshot(path)
        healthy = self.call(self.b, "GET", f"/api/tasks/{task_id}/work-queue/screen?view=counts").content
        # 另一个连接握着这间库的独占锁：库没坏，只是这会儿读不了。
        holder = sqlite3.connect(path, timeout=30.0, isolation_level=None)
        try:
            holder.execute("PRAGMA locking_mode=EXCLUSIVE")
            holder.execute("BEGIN EXCLUSIVE")
            holder.execute("SELECT COUNT(*) FROM decisions").fetchone()
            # 等锁要好几秒才回，所以只读回得快的这几条；文献列表也读的话要多等几十秒。
            for name, response in self.own_reads(task_id, self.b, slow_articles=False).items():
                with self.subTest(read=name):
                    self.assert_refused(response, BUSY)
        finally:
            holder.execute("ROLLBACK")
            holder.close()
        self.assertEqual(library_snapshot(path), original, "被占着的时候库文件没被改动")
        # 锁放开了就恢复。
        self.assertEqual(self.call(self.b, "GET", f"/api/tasks/{task_id}/work-queue/screen?view=counts").content,
                         healthy)

    def test_busy_503s_carry_the_unified_shape_everywhere(self):
        """「可能正被占用」那句 503：不同文件出口的 detail 形状一致（错误码 +
        那句原话 + 词典键 + 可重试），句子逐字不变。"""
        task_id = self.team_of_three("busy-shape")
        path = self.library_of(task_id, self.b)
        original = library_snapshot(path)
        healthy = self.call(self.b, "GET", f"/api/tasks/{task_id}/work-queue/screen?view=counts").content
        holder = sqlite3.connect(path, timeout=30.0, isolation_level=None)
        try:
            holder.execute("PRAGMA locking_mode=EXCLUSIVE")
            holder.execute("BEGIN EXCLUSIVE")
            holder.execute("SELECT COUNT(*) FROM decisions").fetchone()
            # 两处不同文件的出口：工作流热路径（队列计数）与表格接口（SoF 导出）。
            queued = self.call(self.b, "GET", f"/api/tasks/{task_id}/work-queue/screen?view=counts")
            self.assert_refused(queued, BUSY)
            exported = self.call(self.b, "POST", f"/api/tasks/{task_id}/tables/sof", json_body={})
            self.assert_refused(exported, BUSY)
            self.assertEqual(queued.json()["detail"], exported.json()["detail"])
            # 仲裁适配器（另一个文件）走的是同一个出口。
            from coscreen.screening_arbitration import ScreenerLibraryUnavailableError
            from custom_backend.arbitration_session_api import _team_http_for
            adapted = _team_http_for(ScreenerLibraryUnavailableError("busy"), "unused", None)
            self.assertEqual(adapted.status_code, 503)
            self.assertEqual(adapted.detail, queued.json()["detail"])
        finally:
            holder.execute("ROLLBACK")
            holder.close()
        self.assertEqual(library_snapshot(path), original, "被占着的时候库文件没被改动")
        self.assertEqual(self.call(self.b, "GET", f"/api/tasks/{task_id}/work-queue/screen?view=counts").content,
                         healthy)

    # -- 4. 文献列表：负责人自己的库是 0 字节 --------------------------------
    def test_articles_refuse_plainly_when_the_owner_s_library_file_is_empty(self):
        task_id = self.team_of_three("articles-empty")
        path = self.library_of(task_id, self.owner)
        healthy_member = self.call(self.b, "GET", f"/api/tasks/{task_id}/articles").content
        original = library_snapshot(path)
        self.addCleanup(install_library, path, original)
        install_library(path, b"")
        # 负责人自己问：第一部分已经照实拒绝；成员、裁决员来问：同样的话，不再 500。
        for who in (self.owner, self.b, self.c):
            with self.subTest(asked_by=who.username):
                self.assert_refused(self.call(who, "GET", f"/api/tasks/{task_id}/articles"), UNREADABLE)
        # 这次读取没有把 0 字节的坏文件补成空库。
        self.assertEqual(path.read_bytes(), b"")
        # 开关关着：回到起点的行为——别人来问是服务器错误。
        with switched_off():
            for who in (self.b, self.c):
                answered = self.call(who, "GET", f"/api/tasks/{task_id}/articles")
                self.assertEqual(answered.status_code, 500, (who.username, answered.text[:200]))
                self.assertEqual(answered.json(), {"detail": "服务暂时无法完成请求，请稍后重试。"})
        self.assertEqual(path.read_bytes(), b"")
        # 文件恢复以后和从来没坏过一样。
        install_library(path, original)
        self.assertEqual(self.call(self.b, "GET", f"/api/tasks/{task_id}/articles").content, healthy_member)

    # -- 5. 研究特征表（SoF）：库读不出来照实拒绝 ----------------------------
    def test_the_sof_export_names_unreadable_libraries(self):
        task_id = self.team_of_three("sof")
        owner_path = self.library_of(task_id, self.owner)
        member_path = self.library_of(task_id, self.b)
        owner_original = library_snapshot(owner_path)
        member_original = library_snapshot(member_path)
        self.addCleanup(install_library, owner_path, owner_original)
        self.addCleanup(install_library, member_path, member_original)
        healthy = self.call(self.owner, "POST", f"/api/tasks/{task_id}/tables/sof", json_body={}).content
        # 负责人的库是普通文字：谁来问都是 503（不再 500），文件不变。
        install_library(owner_path, PLAIN_TEXT)
        for who in (self.owner, self.b, self.c):
            answered = self.call(who, "POST", f"/api/tasks/{task_id}/tables/sof", json_body={})
            self.assert_refused(answered, UNREADABLE)
        self.assertEqual(owner_path.read_bytes(), PLAIN_TEXT)
        # 负责人的库是 0 字节：同样照实拒绝；不把它补成空库，也不当成「一条记录都没有」。
        install_library(owner_path, b"")
        for who in (self.owner, self.b):
            answered = self.call(who, "POST", f"/api/tasks/{task_id}/tables/sof", json_body={})
            self.assert_refused(answered, UNREADABLE)
        self.assertEqual(owner_path.read_bytes(), b"")
        # 成员自己的库 0 字节：自己问自己的导出同样拒绝、文件不变。
        install_library(owner_path, owner_original)
        install_library(member_path, b"")
        self.assert_refused(self.call(self.b, "POST", f"/api/tasks/{task_id}/tables/sof", json_body={}),
                            UNREADABLE)
        self.assertEqual(member_path.read_bytes(), b"")
        install_library(member_path, member_original)
        # 开关关着：回到起点的行为——普通文字 500；0 字节 200，而且那次导出把坏文件
        # 补成了一间空库（起点就是这样把读不出来的库当成「没有记录」的，见报告）。
        with switched_off():
            install_library(owner_path, PLAIN_TEXT)
            for who in (self.owner, self.b):
                answered = self.call(who, "POST", f"/api/tasks/{task_id}/tables/sof", json_body={})
                self.assertEqual(answered.status_code, 500, (who.username, answered.text[:200]))
                self.assertEqual(answered.json(), {"detail": "服务暂时无法完成请求，请稍后重试。"})
            install_library(owner_path, b"")
            emptied = self.call(self.owner, "POST", f"/api/tasks/{task_id}/tables/sof", json_body={})
            self.assertEqual(emptied.status_code, 200, emptied.text[:200])
            self.assertGreater(owner_path.stat().st_size, 0, "起点的导出把 0 字节库补成了空库")
        # 文件恢复以后和从来没坏过一样。
        install_library(owner_path, owner_original)
        self.assertEqual(self.call(self.owner, "POST", f"/api/tasks/{task_id}/tables/sof",
                                   json_body={}).content, healthy)

    def test_a_missing_library_keeps_its_own_answer(self):
        task_id = self.team_of_three("own-missing")
        path = self.library_of(task_id, self.b)
        original = library_snapshot(path)
        install_library(path, b"placeholder")
        path.unlink()
        try:
            for name, response in self.own_reads(task_id, self.b).items():
                with self.subTest(read=name):
                    self.assert_refused(response, {"error_code": "screening_library_missing",
                                                   "message": "资料库缺失。请恢复原库后重试。"})
        finally:
            install_library(path, original)

    def test_desktop_mode_keeps_the_usual_answer_for_the_member_s_own_reads(self):
        task_id = self.team_of_three("own-desktop")
        original = self.replace_library(task_id, self.b, PLAIN_TEXT)
        try:
            with self._mode("desktop"):
                # 桌面模式：还是原来那句「可能正被占用，稍后重试」，503（形状已是统一的）。
                for name, response in self.own_reads(task_id, self.b).items():
                    with self.subTest(read=name):
                        self.assert_refused(response, BUSY)
                self.assertEqual(self.library_of(task_id, self.b).read_bytes(), PLAIN_TEXT)
        finally:
            install_library(self.library_of(task_id, self.b), original)


if __name__ == "__main__":
    unittest.main()
