# -*- coding: utf-8 -*-
"""复审修补的五处：坏库文件不被动、撤销状态与 SoF 导出不再 500、信封随开关、属主库坏了对谁都照实说。

全部走真实接口（服务器模式 + TestClient），坏文件是真实字节（0 字节 / 普通文字 /
健康库的截断副本），每个请求前后比**字节数与 sha256**。开关用
``UNREADABLE_LIBRARIES_ANSWERED``（总开关关掉等价于它关掉）。

- 研究特征表（Table 1）：问的人自己的库与属主库读不出来时 503
  ``screening_library_unreadable``，坏文件一个字节不动（?detail=1 同）；开关关着
  回起点的纯文字 503，0 字节那份照起点被补成空库。
- 撤销状态 ``GET /undo/{stage}``：成员自己的库是普通文字 / 截断 → 503
  ``screening_library_unreadable``（起点是 500）；0 字节仍 200；开关关着仍 500。
- ``GET /analysis/grade/export``：属主库读不出来时成员和负责人都拿 503
  ``screening_library_unreadable``（起点成员拿到 500）。
- 「可能正被占用」503：开关开着统一的新形状；开关关着回到起点的纯文字信封（逐字）。
- 属主库是普通文字 / 截断时，成员问团队进度与工作区总览也拿到
  ``screening_library_unreadable``（起点是「可能正被占用」）；属主库 0 字节时
  进度照实 503、总览照旧 200（readonly_context 不写库，本来就读得出来）。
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

fixture = tempfile.TemporaryDirectory(prefix="rf_unread_fix_")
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

PASSWORD = "Unreadable-Review-Fix-2026"
PLAIN_TEXT = b"this is not a library file\n" * 100
TRUNCATED_SIZE = 200
UNREADABLE = {"error_code": "screening_library_unreadable",
              "message": SCREENER_LIBRARY_UNREADABLE_MESSAGE}
BUSY = {"error_code": "screening_library_busy",
        "message": SCREENER_LIBRARY_UNAVAILABLE_MESSAGE,
        "message_key": "screening_library_busy", "retryable": True}
OLD_BUSY_PLAIN = {"detail": SCREENER_LIBRARY_UNAVAILABLE_MESSAGE}
GENERIC_500 = {"detail": "服务暂时无法完成请求，请稍后重试。"}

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


class UnreadableReviewFixTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        # 服务器出错时照实回 500：有两处要断言「开关关着仍是起点的 500」。
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.client.__enter__()
        cls.owner, cls.b, cls.c, cls.stranger = (
            Actor(auth_mod.create_user(name, PASSWORD))
            for name in ("unreadfixowner", "unreadfixb", "unreadfixc", "unreadfixstranger"))

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()
        fixture.cleanup()

    # -- 夹具 -----------------------------------------------------------------

    def call(self, who, method, path, *, json_body=None, files=None, params=None):
        headers = {}
        if who is not None:
            headers["Authorization"] = "Bearer " + who.token
        if method.upper() != "GET":
            headers["X-Request-ID"] = str(uuid.uuid4())
        return self.client.request(method, path, json=json_body, files=files,
                                   params=params, headers=headers)

    def new_task(self, label, records=8) -> str:
        name = f"unreadfix-{label}-{uuid.uuid4().hex[:6]}"
        response = self.call(self.owner, "POST", "/api/tasks",
                             json_body={"name": name, "description": "unreadable fixes"})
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

    def assert_file_untouched(self, path: Path, content: bytes, note=""):
        self.assertEqual(fingerprint(path.read_bytes()), fingerprint(content), note)

    # -- 修 1：研究特征表 ------------------------------------------------------

    def test_characteristics_refuses_and_never_touches_broken_libraries(self):
        task_id, owner_path, member_path, owner_original, member_original = self.seed_team("char")
        route = f"/api/tasks/{task_id}/tables/characteristics"
        # 健康时回答 200（这条合成任务算得出一张表）。
        self.assertEqual(self.call(self.owner, "POST", route, json_body={}).status_code, 200)
        # 属主库坏了：谁来问都 503 照实拒绝，坏文件一个字节不动（三种坏法）。
        for content in (b"", PLAIN_TEXT, truncated(owner_original)):
            install_library(owner_path, content)
            for who in (self.owner, self.b):
                self.assert_refused(self.call(who, "POST", route, json_body={}), UNREADABLE)
            self.assert_file_untouched(owner_path, content, "owner damaged")
        # 成员自己的库坏了：自己问 503 拒绝、文件不动。负责人问时 Table 1 要汇
        # 总成员的数据，成员的坏库本来就挡住它（既有行为，与起点一致）——这里
        # 钉的同样是「坏文件不被改写」。
        for content in (b"", PLAIN_TEXT, truncated(member_original)):
            install_library(member_path, content)
            answered_b = self.call(self.b, "POST", route, json_body={})
            print("M1-DEBUG b-asks:", answered_b.status_code, answered_b.text[:160],
                  "| file:", member_path.stat().st_size)
            self.assert_refused(answered_b, UNREADABLE)
            answered = self.call(self.owner, "POST", route, json_body={})
            self.assertEqual(answered.status_code, 503, answered.text[:200])
            self.assert_file_untouched(member_path, content, "member damaged")
        install_library(owner_path, owner_original)
        install_library(member_path, member_original)
        # ?detail=1 分支同样不碰文件。
        install_library(owner_path, b"")
        self.assert_refused(self.call(self.owner, "POST", route, json_body={},
                                      params={"detail": 1}), UNREADABLE)
        self.assert_file_untouched(owner_path, b"")
        # 开关关着：回到起点的行为——0 字节 503 且被补成空库（起点就这样改写坏文件）；
        # 普通文字 503「可能正被占用」的纯文字信封、文件不动。
        with switched_off():
            install_library(owner_path, b"")
            answered = self.call(self.owner, "POST", route, json_body={})
            self.assertEqual(answered.status_code, 503, answered.text[:200])
            self.assertEqual(answered.json(), OLD_BUSY_PLAIN)
            self.assertGreater(owner_path.stat().st_size, 0, "起点会把 0 字节库补成空库")
            install_library(owner_path, PLAIN_TEXT)
            answered = self.call(self.owner, "POST", route, json_body={})
            self.assertEqual(answered.status_code, 503, answered.text[:200])
            self.assertEqual(answered.json(), OLD_BUSY_PLAIN)
            self.assert_file_untouched(owner_path, PLAIN_TEXT)
        install_library(owner_path, owner_original)

    # -- 修 2：撤销状态 --------------------------------------------------------

    def test_undo_status_reports_a_damaged_member_library(self):
        task_id, owner_path, member_path, owner_original, member_original = self.seed_team("undo")
        route = f"/api/tasks/{task_id}/undo/screen"
        for content in (PLAIN_TEXT, truncated(member_original)):
            install_library(member_path, content)
            answered = self.call(self.b, "GET", route)
            self.assert_refused(answered, UNREADABLE)
            self.assert_file_untouched(member_path, content, "undo status")
        # 0 字节仍是 200（起点行为：空库 = 没有可撤销条目），文件不动。
        install_library(member_path, b"")
        answered = self.call(self.b, "GET", route)
        self.assertEqual(answered.status_code, 200, answered.text[:200])
        self.assert_file_untouched(member_path, b"")
        # 开关关着：回到起点的 500。
        with switched_off():
            install_library(member_path, PLAIN_TEXT)
            answered = self.call(self.b, "GET", route)
            self.assertEqual(answered.status_code, 500, answered.text[:200])
            self.assertEqual(answered.json(), GENERIC_500)
        install_library(member_path, member_original)

    # -- 修 3：SoF / GRADE 导出 ------------------------------------------------

    def test_grade_export_refuses_a_damaged_owner_library_for_any_asker(self):
        task_id, owner_path, member_path, owner_original, member_original = self.seed_team("grade")
        route = f"/api/tasks/{task_id}/analysis/grade/export?format=sof_table"
        # 健康时（这条合成任务没有 GRADE 评估）回答的是 404「还没有已保存的评估」，
        # 不是 500——说明修复只把「库读不出来」译成照实拒绝，别的不拦。
        self.assertEqual(self.call(self.owner, "GET", route).status_code, 404)
        self.assertEqual(self.call(self.b, "GET", route).status_code, 404)
        for content in (PLAIN_TEXT, truncated(owner_original)):
            install_library(owner_path, content)
            for who in (self.owner, self.b):
                answered = self.call(who, "GET", route)
                self.assert_refused(answered, UNREADABLE)
            self.assert_file_untouched(owner_path, content, "grade export")
        install_library(owner_path, owner_original)
        self.assertEqual(self.call(self.b, "GET", route).status_code, 404)

    # -- 修 4：「可能正被占用」的信封随开关 ------------------------------------

    def test_busy_answer_switches_back_to_the_plain_envelope_when_switched_off(self):
        task_id, owner_path, member_path, owner_original, member_original = self.seed_team("switch")
        path = member_path
        route = f"/api/tasks/{task_id}/work-queue/screen?view=counts"
        healthy = self.call(self.b, "GET", route).content
        holder = sqlite3.connect(path, timeout=30.0, isolation_level=None)
        try:
            holder.execute("PRAGMA locking_mode=EXCLUSIVE")
            holder.execute("BEGIN EXCLUSIVE")
            holder.execute("SELECT COUNT(*) FROM decisions").fetchone()
            # 开关开着：统一的新形状（钉住）。
            self.assert_refused(self.call(self.b, "GET", route), BUSY)
            # 开关关着：起点的那份纯文字信封（逐字相同）。
            with switched_off():
                off = self.call(self.b, "GET", route)
                self.assertEqual(off.status_code, 503, off.text[:200])
                self.assertEqual(off.json(), OLD_BUSY_PLAIN)
            # 总开关关着（它把所有子开关一起关掉）同样是纯文字信封：总开关的
            # 判定不走模块属性，这里用环境变量模拟「总开关关着」的真实路径。
            with mock.patch.dict(os.environ, {"REVIEWFLOW_FAST_PATHS": "off"}), \
                    mock.patch.object(runtime_switches, "UNREADABLE_LIBRARIES_ANSWERED", False):
                off = self.call(self.b, "GET", route)
                self.assertEqual(off.status_code, 503, off.text[:200])
                self.assertEqual(off.json(), OLD_BUSY_PLAIN)
        finally:
            holder.execute("ROLLBACK")
            holder.close()
        self.assertEqual(self.call(self.b, "GET", route).content, healthy, "锁放开后恢复")

    # -- 修 5：属主库坏了对谁都照实说 ------------------------------------------

    def test_a_damaged_owner_library_is_reported_as_damaged_to_every_asker(self):
        task_id, owner_path, member_path, owner_original, member_original = self.seed_team("owner")
        for content in (PLAIN_TEXT, truncated(owner_original)):
            install_library(owner_path, content)
            for who in (self.b, self.owner):
                self.assert_refused(self.call(who, "GET",
                                              f"/api/tasks/{task_id}/team-progress"), UNREADABLE)
                self.assert_refused(self.call(who, "GET",
                                              f"/api/tasks/{task_id}/workspace-overview"), UNREADABLE)
            self.assert_file_untouched(owner_path, content, "owner damaged")
        # 属主库 0 字节：进度照实 503（钉住既有行为）；总览读得出来，照旧 200（不改）。
        install_library(owner_path, b"")
        self.assert_refused(self.call(self.b, "GET",
                                      f"/api/tasks/{task_id}/team-progress"), UNREADABLE)
        overview = self.call(self.b, "GET", f"/api/tasks/{task_id}/workspace-overview")
        self.assertEqual(overview.status_code, 200, overview.text[:200])
        self.assert_file_untouched(owner_path, b"")
        install_library(owner_path, owner_original)
        self.assertEqual(self.call(self.b, "GET",
                                   f"/api/tasks/{task_id}/team-progress").status_code, 200)


if __name__ == "__main__":
    unittest.main()
