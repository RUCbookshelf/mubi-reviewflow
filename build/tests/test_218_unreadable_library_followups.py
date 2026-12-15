# -*- coding: utf-8 -*-
"""坏库保护的再补三处：Table 1 不再把成员自己的坏库补成空库、任务包不在坏库上写、几个入口遇坏库说实话。

全部走真实接口（服务器模式 + TestClient），坏文件是真实字节（0 字节 / 普通文字 /
健康库的截断副本），每个请求前后比**字节数与 sha256**。夹具配方与
``test_218_unreadable_library_review_fixes.py`` 相同；开关仍是
``UNREADABLE_LIBRARIES_ANSWERED``（总开关关掉等价于它关掉）。

- 研究特征表（Table 1）：成员自己的库读不出来时，成员问和负责人问都 503
  ``screening_library_unreadable``，坏文件一个字节不动（装坏库之前属主库已恢复
  健康——上一轮那条测试在这里假绿）。负责人问也一样：谁的坏库都不被当成
  「一条记录都没有」补成空库。
- 任务包（导出 / 导出体检）：要带的每间库（负责人的、每位成员的）有 0 字节、
  不是数据库、quick_check 不过或缺文献目录表的，整包 503 拒绝，``params``
  里 ``libraries`` 说明是谁的库；导出不再把 0 字节的属主库补成 86016 字节
  （审计迁移行），快照也不再把空文件当「新库」初始化。
- 遇坏库说实话：负责人库是普通文字 / 截断时，成员问 ``GET /progress``、
  ``GET /articles``、``GET /export/ris``、``GET /work-queue/screen``、
  ``GET /undo/screen`` 都拿到 503 ``screening_library_unreadable``（带
  ``params.libraries``），不再是「可能正被占用」「暂不可用」那几句通用回答；
  开关关着回到起点的那几句。
"""
from __future__ import annotations

import gc
import hashlib
import os
import sqlite3
import sys
import tempfile
import unittest
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from unittest import mock

fixture = tempfile.TemporaryDirectory(prefix="rf_unread_follow_")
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

PASSWORD = "Unreadable-Followup-2026"
PLAIN_TEXT = b"this is not a library file\n" * 100
TRUNCATED_SIZE = 200
UNREADABLE = {"error_code": "screening_library_unreadable",
              "message": SCREENER_LIBRARY_UNREADABLE_MESSAGE}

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


def truncated(content: bytes) -> bytes:
    """健康库的截断副本：文件还在、一读就「镜像损坏」。"""
    return content[:TRUNCATED_SIZE]


def fingerprint(content: bytes) -> tuple:
    return (len(content), hashlib.sha256(content).hexdigest())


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


class UnreadableFollowupTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        # 服务器出错时照实回 500：要断言「开关关着仍是起点的回答」。
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.client.__enter__()
        cls.owner, cls.b, cls.c = (
            Actor(auth_mod.create_user(name, PASSWORD))
            for name in ("followupowner", "followupb", "followupc"))

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()
        fixture.cleanup()

    # -- 夹具 -----------------------------------------------------------------

    def call(self, who, method, path, *, json_body=None, files=None, params=None):
        headers = {"Authorization": "Bearer " + who.token}
        if method.upper() != "GET":
            headers["X-Request-ID"] = str(uuid.uuid4())
        return self.client.request(method, path, json=json_body, files=files,
                                   params=params, headers=headers)

    def new_task(self, label, records=8) -> str:
        name = f"followup-{label}-{uuid.uuid4().hex[:6]}"
        response = self.call(self.owner, "POST", "/api/tasks",
                             json_body={"name": name, "description": "unreadable followups"})
        self.assertEqual(response.status_code, 201, response.text)
        task_id = response.json()["task_id"]
        imported = self.call(self.owner, "POST", f"/api/tasks/{task_id}/import",
                             files={"file": (name + ".ris", ris(records), "text/plain")})
        self.assertEqual(imported.status_code, 200, imported.text)
        return task_id

    def invite(self, task_id, member):
        response = self.call(self.owner, "POST", f"/api/tasks/{task_id}/collaboration/invite",
                             json_body={"username": member.username, "role": "coder"})
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(self.call(self.owner, "PUT",
                                   f"/api/tasks/{task_id}/collaboration/business-role/{member.user_id}",
                                   json_body={"business_role": "coder"}).status_code, 200)
        opened = self.call(member, "GET", f"/api/tasks/{task_id}/team-progress")
        self.assertEqual(opened.status_code, 200, opened.text[:200])

    def open(self, who, task_id):
        """打开任务：先刷新任务列表，再看团队面板。"""
        listed = self.call(who, "GET", "/api/tasks", params={"include_archived": "true"})
        self.assertEqual(listed.status_code, 200, listed.text)
        return self.call(who, "GET", f"/api/tasks/{task_id}/team-progress")

    def set_business_role(self, task_id, member, role):
        return self.call(self.owner, "PUT",
                         f"/api/tasks/{task_id}/collaboration/business-role/{member.user_id}",
                         json_body={"business_role": role})

    def team_of_three(self, label) -> str:
        """负责人和两位筛选员，三个人筛过的文献不一样多（照 answers 夹具的配方）。"""
        task_id = self.new_task(label)
        self.assertEqual(self.open(self.owner, task_id).status_code, 200)
        self.assertEqual(self.set_business_role(task_id, self.owner, "coder").status_code, 200)
        self.invite(task_id, self.b)
        self.invite(task_id, self.c)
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

    def vote(self, who, task_id, key, stage="screen"):
        policy = self.call(who, "GET", f"/api/tasks/{task_id}/workflow-settings").json()["version"]
        route = "decisions" if stage == "screen" else "stage2/decisions"
        return self.call(who, "POST", f"/api/tasks/{task_id}/{route}",
                         json_body={"zotero_key": key, "decision": "include", "reason": "",
                                    "notes": "", "tags": None,
                                    "expected_policy_version": policy})

    def library_of(self, task_id, member) -> Path:
        folder = tasks_mod.find_task(task_id, DATA_DIR).dir
        return folder / f"{tasks_mod.slugify_screener(member.username)}.db"

    def seed_team(self, label):
        """一间三人团队任务；回（任务 id、属主库路径、成员库路径、各自的健康内容）。"""
        task_id = self.team_of_three(label)
        owner_path = self.library_of(task_id, self.owner)
        member_path = self.library_of(task_id, self.b)
        owner_original = library_snapshot(owner_path)
        member_original = library_snapshot(member_path)
        self.addCleanup(install_library, owner_path, owner_original)
        self.addCleanup(install_library, member_path, member_original)
        return task_id, owner_path, member_path, owner_original, member_original

    def assert_refused(self, response, detail):
        self.assertEqual(response.status_code, 503, response.text[:300])
        self.assertEqual(response.json()["detail"], detail, response.text[:300])

    def assert_refused_with_libraries(self, response, names):
        self.assertEqual(response.status_code, 503, response.text[:300])
        detail = response.json()["detail"]
        self.assertEqual(detail.get("error_code"), "screening_library_unreadable",
                         response.text[:300])
        self.assertEqual(detail.get("params", {}).get("libraries"), names,
                         response.text[:300])

    def assert_file_untouched(self, path: Path, content: bytes, note=""):
        self.assertEqual(fingerprint(path.read_bytes()), fingerprint(content), note)

    # -- 修 1：研究特征表（成员自己的坏库，谁问都不补成空库） ------------------

    def test_characteristics_refuses_a_broken_member_library_for_any_asker(self):
        task_id, owner_path, member_path, owner_original, member_original = (
            self.seed_team("char-m"))
        route = f"/api/tasks/{task_id}/tables/characteristics"
        # 健康时回答 200。
        self.assertEqual(self.call(self.owner, "POST", route, json_body={}).status_code, 200)
        # 成员自己的库坏了（先恢复属主库）：成员问和负责人问都照实拒绝，
        # 坏文件一个字节不动——0 字节不再被补成 307200 字节的空库。
        for content in (b"", PLAIN_TEXT, truncated(member_original)):
            install_library(owner_path, owner_original)
            install_library(member_path, content)
            before = fingerprint(content)
            for who in (self.b, self.owner):
                answered = self.call(who, "POST", route, json_body={})
                self.assert_refused(answered, UNREADABLE)
                self.assert_file_untouched(member_path, content,
                                           f"{who.username} asked, member damaged")
                self.assertEqual(fingerprint(member_path.read_bytes()), before)
            self.assert_file_untouched(owner_path, owner_original, "owner stays healthy")

    # -- 修 2：任务包（不在坏库上做任何写入） ----------------------------------

    def test_package_export_and_preflight_refuse_broken_libraries(self):
        task_id, owner_path, member_path, owner_original, member_original = (
            self.seed_team("pkg"))
        export_route = f"/api/tasks/{task_id}/package/export"
        preflight_route = f"/api/tasks/{task_id}/package/preflight"
        body = {"include_pdfs": False, "include_search": False}
        owner_name = self.owner.username
        member_name = self.b.username
        # 健康时导出 200、体检 200。
        healthy = self.call(self.owner, "POST", export_route, json_body=body)
        self.assertEqual(healthy.status_code, 200, healthy.text[:200])
        self.assertEqual(self.call(self.owner, "GET", preflight_route,
                                   params={"include_pdfs": "false",
                                           "include_search": "false"}).status_code, 200)
        # 负责人自己的库是 0 字节：导出 503 照实拒绝（不再回 200 并把库补成
        # 86016 字节），体检同样报出来；坏文件一个字节不动。
        for content, names in ((b"", [owner_name]), (PLAIN_TEXT, [owner_name]),
                               (truncated(owner_original), [owner_name])):
            install_library(owner_path, content)
            answered = self.call(self.owner, "POST", export_route, json_body=body)
            self.assert_refused_with_libraries(answered, names)
            self.assert_file_untouched(owner_path, content, "owner damaged export")
            pre = self.call(self.owner, "GET", preflight_route,
                            params={"include_pdfs": "false", "include_search": "false"})
            self.assert_refused_with_libraries(pre, names)
            self.assert_file_untouched(owner_path, content, "owner damaged preflight")
        # 成员的库是 0 字节：负责人导出同样整包拒绝，params.libraries 说是成员的库。
        install_library(owner_path, owner_original)
        install_library(member_path, b"")
        answered = self.call(self.owner, "POST", export_route, json_body=body)
        self.assert_refused_with_libraries(answered, [member_name])
        self.assert_file_untouched(member_path, b"", "member empty export")
        self.assert_file_untouched(owner_path, owner_original, "owner stays healthy")
        install_library(member_path, member_original)
        # 开关关着：数据安全的闸不随开关——坏库照样整包拒绝（这个闸不是
        # 「回答怎么说」，是「不许在坏库上写」）。
        with switched_off():
            install_library(owner_path, b"")
            answered = self.call(self.owner, "POST", export_route, json_body=body)
            self.assert_refused_with_libraries(answered, [owner_name])
            self.assert_file_untouched(owner_path, b"")

    # -- 修 2 的底层一道：快照不把空文件当新库初始化 ---------------------------

    def test_sqlite_snapshot_refuses_an_empty_source_file(self):
        from custom_backend.task_package_api import _snapshot_sqlite
        workdir = Path(tempfile.mkdtemp(prefix="rf_snapshot_zero_"))
        self.addCleanup(lambda: __import__("shutil").rmtree(workdir, ignore_errors=True))
        source = workdir / "empty.db"
        source.write_bytes(b"")
        with self.assertRaises(Exception) as caught:
            _snapshot_sqlite(source, workdir, "empty.db",
                             allowed_roots=[workdir.resolve()])
        self.assertIn("package_member_invalid", str(caught.exception), caught.exception)
        snapshots = workdir / "snapshots"
        if snapshots.is_dir():
            self.assertEqual(list(snapshots.iterdir()), [],
                             "空文件不该被 backup 成一间新库")
        self.assert_file_untouched(source, b"", "source stays empty")

    # -- 修 3：几个入口遇坏库说实话 -------------------------------------------

    def test_generic_entries_report_a_damaged_owner_library_honestly(self):
        task_id, owner_path, member_path, owner_original, member_original = (
            self.seed_team("honest"))
        routes = (
            f"/api/tasks/{task_id}/progress",
            f"/api/tasks/{task_id}/articles",
            f"/api/tasks/{task_id}/export/ris",
            f"/api/tasks/{task_id}/work-queue/screen?view=counts",
            f"/api/tasks/{task_id}/undo/screen",
        )
        # 健康时这些入口都 200。
        for route in routes:
            answered = self.call(self.b, "GET", route)
            self.assertEqual(answered.status_code, 200, f"{route}: {answered.text[:200]}")
        # 负责人的库是普通文字 / 截断：成员问拿到实话（503、谁的库说清楚），
        # 不再是「可能正被占用」「暂不可用」；坏文件一个字节不动。
        for content in (PLAIN_TEXT, truncated(owner_original)):
            install_library(owner_path, content)
            for route in routes:
                answered = self.call(self.b, "GET", route)
                try:
                    self.assert_refused_with_libraries(answered, [self.owner.username])
                except AssertionError:
                    raise AssertionError(f"{route}: {answered.text[:200]}") from None
            self.assert_file_untouched(owner_path, content, "owner damaged")
            self.assert_file_untouched(member_path, member_original)
        # 开关关着：回到起点的通用回答（不再是实话；状态码与起点一致即可）。
        with switched_off():
            install_library(owner_path, PLAIN_TEXT)
            for route in routes:
                answered = self.call(self.b, "GET", route)
                self.assertNotEqual(answered.status_code, 200, route)
                detail = None
                try:
                    detail = answered.json().get("detail")
                except ValueError:
                    detail = None
                self.assertNotEqual(detail, UNREADABLE, route)
        install_library(owner_path, owner_original)
        for route in routes:
            self.assertEqual(self.call(self.b, "GET", route).status_code, 200, route)


if __name__ == "__main__":
    unittest.main()
