# -*- coding: utf-8 -*-
"""库文件换过以后，团队任务不再停死：负责人确认之后，按现在的文件重新登记。

团队任务的公共柜（协作库）里有一张来源清单，记着「谁的库是哪个文件、文件里的编号是多少」。
有人（尤其是负责人）的库文件被换成**另一间库**，编号对不上，整个团队任务就停住：成员投票
409 ``source_identity_unresolved``、名单管理 409、队列里每一行只读；三个老的修复入口都修不了。

这里的服务器模式用例走真实接口，按独立复审那份探针的操作顺序来，断言：

- 被拦住时和以前一样（三个老入口的行为没变），团队面板那次请求报出「谁的库对不上」；
- 只有负责人能走这个出口：先看清点（只读），再确认；成员、无关账号都是 403；
- 确认之后：公共柜里这个人只有一条有效登记（新编号），旧的那条退场、留着证据和回执；
  投票 200、名单管理 200、队列可以判；原来已经定下来的文献仍然算定下来；
- 重复点是安全的；受邀成员的库、开关关着时成员的库都走得通，开关关着时负责人的库回
  「现在不需要」；
- 现在的文件里有矛盾的记录：拒绝、回清点结果、什么都不改；文件不在了或读不出来：拒绝，
  带现成的那类恢复提示。

直接读 SQLite 只用来从合成任务里取证（完成记录、来源清单、回执）；换库文件就是把一份文件
内容放到那个位置上，产品怎么写全靠接口。
"""
from __future__ import annotations

import gc
import json
import os
import sqlite3
import sys
import tempfile
import unittest
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

fixture = tempfile.TemporaryDirectory(prefix="rf_source_reregister_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import runtime_switches  # noqa: E402
from coscreen import task_collaboration, tasks as tasks_mod  # noqa: E402
from coscreen import team_terminal_facts as facts  # noqa: E402
from coscreen import team_terminal_registry as registry  # noqa: E402
from coscreen.team_flow_types import TeamOperation  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import team_keyed_inputs  # noqa: E402
from custom_backend import team_source_lifecycle as lifecycle  # noqa: E402
from custom_backend import team_source_reregister as reregister  # noqa: E402
from custom_backend.main import app, DATA_DIR  # noqa: E402

PASSWORD = "Source-Reregister-2026"
#: 「完成记录找得到」的开关；关着（总开关关着时也是）负责人的库不核对、不登记。
NEW_WAY = runtime_switches.COMPLETION_RECORDS_FINDABLE
EXIT = "/collaboration/repair/source-reregister"
OPERATION = "team_management:source_reregister"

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
_JOURNALS = ("Journal of Rehabilitation", "Liver International", "Hypertension Reports",
             "Musculoskeletal Care", "Paediatric Pulmonology", "Endocrine Practice",
             "Psychiatric Services", "Orthopaedic Journal")


def ris(count: int) -> bytes:
    lines = []
    for index in range(1, count + 1):
        lines += ["TY  - JOUR", f"ID  - SR{index:02d}",
                  f"TI  - {_TITLES[(index - 1) % len(_TITLES)]}",
                  "AU  - Reregister, Author", f"PY  - 202{index % 10}",
                  f"JO  - {_JOURNALS[(index - 1) % len(_JOURNALS)]}", "ER  - ", ""]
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


def read_only(path: Path):
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True))


class Actor:
    def __init__(self, user):
        self.user_id = user["id"]
        self.username = user["username"]
        self.token = auth_mod.create_access_token(user["id"], user["username"])


class SourceReregisterTests(unittest.TestCase):
    """走真实接口：库文件换过以后，负责人确认，团队流程恢复。"""

    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.owner, cls.b, cls.stranger = (
            Actor(auth_mod.create_user(name, PASSWORD))
            for name in ("reregowner", "reregb", "reregstranger"))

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
        name = f"reregister-{label}-{uuid.uuid4().hex[:6]}"
        response = self.call(self.owner, "POST", "/api/tasks",
                             json_body={"name": name, "description": "source re-registration"})
        self.assertEqual(response.status_code, 201, response.text)
        task_id = response.json()["task_id"]
        imported = self.call(self.owner, "POST", f"/api/tasks/{task_id}/import",
                             files={"file": (name + ".ris", ris(records), "text/plain")})
        self.assertEqual(imported.status_code, 200, imported.text)
        return task_id

    def open(self, who, task_id):
        """打开任务：先刷新任务列表，再看团队面板。"""
        listed = self.call(who, "GET", "/api/tasks", params={"include_archived": "true"})
        self.assertEqual(listed.status_code, 200, listed.text)
        return self.call(who, "GET", f"/api/tasks/{task_id}/team-progress")

    def panel(self, who, task_id) -> dict:
        response = self.open(who, task_id)
        self.assertEqual(response.status_code, 200, response.text[:300])
        return response.json()

    def set_business_role(self, task_id, member, role):
        return self.call(self.owner, "PUT",
                         f"/api/tasks/{task_id}/collaboration/business-role/{member.user_id}",
                         json_body={"business_role": role})

    def invite(self, task_id, member):
        response = self.call(self.owner, "POST", f"/api/tasks/{task_id}/collaboration/invite",
                             json_body={"username": member.username, "role": "coder"})
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(self.set_business_role(task_id, self.owner, "coder").status_code, 200)
        self.assertEqual(self.set_business_role(task_id, member, "coder").status_code, 200)
        self.assertEqual(self.open(member, task_id).status_code, 200)

    def queue(self, who, task_id) -> dict:
        """筛选页的队列：{文献键: 队列条目}（按导入顺序）。"""
        response = self.call(who, "GET", f"/api/tasks/{task_id}/work-queue/screen",
                             params={"order": "import"})
        self.assertEqual(response.status_code, 200, (who.username, response.text[:300]))
        body = response.json()
        return {"policy_version": body["policy_version"],
                "items": {item["key"]: item for item in body["queue"]}}

    def vote(self, who, task_id, key):
        policy = self.queue(who, task_id)["policy_version"]
        return self.call(who, "POST", f"/api/tasks/{task_id}/decisions",
                         json_body={"zotero_key": key, "decision": "include",
                                    "reason": "", "expected_policy_version": policy})

    def settle(self, task_id, keys, voters):
        """按顺序每人对每条文献投票；排在最后的人投最后一票。"""
        for key in keys:
            for who in voters:
                response = self.vote(who, task_id, key)
                self.assertEqual(response.status_code, 200,
                                 (who.username, key, response.text[:300]))

    @staticmethod
    def ordered(last, people):
        return tuple(who for who in people if who is not last) + (last,)

    def first_keys(self, task_id, count):
        return list(self.queue(self.owner, task_id)["items"])[:count]

    # -- 这个出口的两步 ------------------------------------------------------
    def stocktake(self, who, task_id, member):
        return self.call(who, "GET", f"/api/tasks/{task_id}{EXIT}",
                         params={"user_id": member.user_id})

    def confirm(self, who, task_id, member):
        return self.call(who, "POST", f"/api/tasks/{task_id}{EXIT}",
                         json_body={"user_id": member.user_id})

    @staticmethod
    def code_of(response):
        body = response.json()
        detail = body.get("detail", body) if isinstance(body, dict) else None
        if not isinstance(detail, dict):
            return None
        return detail.get("error_code") or detail.get("code")

    # -- 搭好的队形、换文件 --------------------------------------------------
    def team_of_two(self, label) -> str:
        """负责人加一位筛选员，两个人都筛。"""
        task_id = self.new_task(label)
        self.assertEqual(self.open(self.owner, task_id).status_code, 200)
        self.invite(task_id, self.b)
        return task_id

    def library_of(self, task_id, member) -> Path:
        folder = tasks_mod.find_task(task_id, DATA_DIR).dir
        return folder / f"{tasks_mod.slugify_screener(member.username)}.db"

    def replace_library(self, task_id, victim, content: bytes) -> bytes:
        """把 ``victim`` 的库文件换成另一份内容；回原来那份的内容。"""
        path = self.library_of(task_id, victim)
        original = library_snapshot(path)
        install_library(path, content)
        return original

    # -- 取证（只读） ---------------------------------------------------------
    def task_dir(self, task_id) -> Path:
        return tasks_mod.find_task(task_id, DATA_DIR).dir

    def collab(self, task_id) -> Path:
        return task_collaboration.shared_store_path(self.task_dir(task_id))

    def registrations(self, task_id, member) -> list[dict]:
        """来源清单上这个人的每一行（按代次）。"""
        with read_only(self.collab(task_id)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN")
            instance = registry.read_protocol_for_task_on(
                conn, task_id=task_id)["task_instance_id"]
            return [{key: record[key] for key in (
                        "registration_id", "generation", "status", "source_library_id",
                        "retired_reason", "archive_watermark")}
                    for record in registry.list_sources_on(conn, task_instance_id=instance)
                    if int(record["source_user_id"]) == member.user_id]

    def receipts(self, task_id, operation) -> list[dict]:
        with read_only(self.collab(task_id)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN")
            rows = conn.execute(
                "SELECT payload_json FROM team_flow_receipts WHERE operation = ?",
                (operation,)).fetchall()
        return [json.loads(row["payload_json"]) for row in rows]

    def seals_in(self, path: Path, task_id) -> list[dict]:
        """这间库里这个任务的全部完成记录（文件、表不存在当作没有）。"""
        if not path.is_file():
            return []
        with read_only(self.collab(task_id)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN")
            protocol = registry.read_protocol_for_task_on(conn, task_id=task_id)
        if protocol is None:
            return []
        try:
            with read_only(path) as conn:
                conn.row_factory = sqlite3.Row
                conn.execute("BEGIN")
                return facts.list_seals_on(
                    conn, task_instance_id=protocol["task_instance_id"])
        except Exception:  # noqa: BLE001 - 这间库里没有装完成记录的表：当作没有
            return []

    def witnesses(self, task_id, keys) -> dict:
        """读取计划认下的完成凭据：{(阶段, 文献): (记录编号, 存在哪间库)}。只读。"""
        ctx = SimpleNamespace(info=SimpleNamespace(task_id=task_id, dir=self.task_dir(task_id)))
        with read_only(self.collab(task_id)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN")
            plan = team_keyed_inputs.build_keyed_read_plan(
                ctx, collab_conn=conn,
                operation=TeamOperation(name="work_items_read", stage="fulltext"),
                item_keys=tuple(keys))
        # 公共柜里的凭据没有「在哪间库」这一说（读出来是空），记成公共柜自己的文件名。
        common = self.collab(task_id).name
        return {target: (witness.seal_id,
                         Path(witness.source_path).name if witness.source_path else common)
                for target, witness in plan.witnesses.items()}

    # -- 断言用的尺子 ---------------------------------------------------------
    def assert_blocked(self, task_id, fresh_key, *, roster_refused=True):
        """被拦住时的样子，和改动之前一样：三个老入口也修不了。

        ``roster_refused``：名单管理这时候是不是也被拒。库刚换过、名单管理正要给几条文献
        补记录时会被拒；要补的记录后来已经在公共柜里了，名单管理就能过（投票照旧被拦）。
        """
        for who in (self.owner, self.b):
            response = self.vote(who, task_id, fresh_key)
            self.assertEqual(response.status_code, 409, (who.username, response.text[:300]))
            self.assertEqual(self.code_of(response), "source_identity_unresolved")
            items = self.queue(who, task_id)["items"]
            self.assertFalse(items[fresh_key]["writable"], (who.username, items[fresh_key]))
            self.assertEqual(items[fresh_key]["reason"], "source_identity_unresolved")
        if roster_refused:
            roster = self.set_business_role(task_id, self.b, "coder")
            self.assertEqual(roster.status_code, 409, roster.text[:300])
            self.assertEqual(self.code_of(roster), "team_seal_payload_invalid", roster.text[:300])
        repair = self.call(self.owner, "POST", f"/api/tasks/{task_id}/collaboration/repair")
        self.assertEqual(repair.status_code, 409, repair.text[:200])
        self.assertIn("未损坏", repair.json()["detail"])
        rebind = self.call(self.owner, "POST", f"/api/tasks/{task_id}/collaboration/rebind",
                           json_body={"confirm": True})
        self.assertEqual(rebind.status_code, 409, rebind.text[:200])
        self.assertIn("已登记协作属主", rebind.json()["detail"])
        conflict = self.call(self.owner, "POST",
                             f"/api/tasks/{task_id}/collaboration/repair/seal-conflict",
                             json_body={"confirm": "repair-seal-conflict", "stage": "stage1",
                                        "item_key": fresh_key, "authoritative_seal_id": "f" * 64})
        self.assertEqual(conflict.status_code, 400, conflict.text[:200])

    def assert_resumed(self, task_id, fresh_key, later_key, settled):
        """出口走通以后：投票 200、名单管理 200、队列可以判、原来定下来的还算定下来。"""
        for who in (self.owner, self.b):
            response = self.vote(who, task_id, fresh_key)
            self.assertEqual(response.status_code, 200, (who.username, response.text[:300]))
        roster = self.set_business_role(task_id, self.b, "coder")
        self.assertEqual(roster.status_code, 200, roster.text[:300])
        for who in (self.owner, self.b):
            items = self.queue(who, task_id)["items"]
            self.assertTrue(items[later_key]["writable"], (who.username, items[later_key]))
            self.assertIsNone(items[later_key]["reason"], (who.username, items[later_key]))
            for key in settled:
                self.assertTrue(items[key]["completed"], (who.username, key, items[key]))
                self.assertEqual(items[key]["reason"], "stage_completed_read_only",
                                 (who.username, key, items[key]))

    def assert_only_owner(self, task_id, member):
        """成员、无关账号：两步都是 403，什么都不改。"""
        before = self.registrations(task_id, member)
        for who in (self.b, self.stranger):
            for step in (self.stocktake, self.confirm):
                response = step(who, task_id, member)
                self.assertEqual(response.status_code, 403, (who.username, response.text[:300]))
        self.assertEqual(self.registrations(task_id, member), before)

    # -- 场景 -----------------------------------------------------------------
    @unittest.skipUnless(NEW_WAY, "完成记录找得到这个开关关着：负责人的库不登记、不核对")
    def test_the_owner_confirms_the_replaced_owner_library_and_the_team_flow_resumes(self):
        task_id = self.team_of_two("owner")
        keys = self.first_keys(task_id, 8)
        people = (self.b, self.owner)
        by_owner, by_member, fresh, later = keys[:3], keys[3:4], keys[4], keys[5]
        self.settle(task_id, by_owner, self.ordered(self.owner, people))
        self.settle(task_id, by_member, self.ordered(self.b, people))
        settled = by_owner + by_member
        owner_db, member_db = (self.library_of(task_id, self.owner),
                               self.library_of(task_id, self.b))
        # 完成记录：前三条只在负责人自己的库里（他投的最后一票），第四条在成员的库里。
        self.assertEqual([s["payload"]["item_key"] for s in self.seals_in(owner_db, task_id)],
                         sorted(by_owner))
        self.assertEqual([s["payload"]["item_key"] for s in self.seals_in(member_db, task_id)],
                         sorted(by_member))
        # 完成凭据：前三条在负责人自己的库里，第四条在成员的库里。
        before = self.witnesses(task_id, settled)
        self.assertEqual({key: where for (_stage, key), (_seal, where) in before.items()},
                         {**{key: owner_db.name for key in by_owner}, by_member[0]: member_db.name})
        registered = self.registrations(task_id, self.owner)
        self.assertEqual([(r["status"], r["generation"]) for r in registered], [("active", 1)])

        # 负责人的库文件被换成成员那间（一间合法的库，编号不同）。
        self.replace_library(task_id, self.owner, library_snapshot(member_db))
        self.assert_blocked(task_id, fresh)

        # 团队面板那次请求报出「谁的库对不上」；成员看得到同一句，但出口只给负责人。
        for who in (self.owner, self.b):
            mismatches = self.panel(who, task_id)["source_mismatches"]
            self.assertEqual(len(mismatches), 1, mismatches)
            self.assertEqual(mismatches[0]["user_id"], self.owner.user_id)
            self.assertEqual(mismatches[0]["username"], self.owner.username)
            self.assertEqual(mismatches[0]["issue"], "library_mismatch")
            self.assertEqual(mismatches[0]["registered_library_id"],
                             registered[0]["source_library_id"])
            self.assertEqual(mismatches[0]["current_library_id"],
                             self.registrations(task_id, self.b)[0]["source_library_id"])
        self.assert_only_owner(task_id, self.owner)

        # 第一步：看清点（只读）。
        stock = self.stocktake(self.owner, task_id, self.owner)
        self.assertEqual(stock.status_code, 200, stock.text[:400])
        view = stock.json()
        self.assertEqual(view["status"], "ready", view)
        self.assertEqual((view["user_id"], view["username"]),
                         (self.owner.user_id, self.owner.username))
        self.assertEqual(view["registered_library_id"], registered[0]["source_library_id"])
        self.assertEqual(view["current_library_id"],
                         self.registrations(task_id, self.b)[0]["source_library_id"])
        self.assertTrue(view["file_readable"])
        self.assertEqual(view["clashing_item_keys"], [])
        self.assertEqual(self.registrations(task_id, self.owner), registered,
                         "看清点不改任何东西")

        # 第二步：确认。
        done = self.confirm(self.owner, task_id, self.owner)
        self.assertEqual(done.status_code, 200, done.text[:600])
        body = done.json()
        self.assertTrue(body["changed"])
        self.assertFalse(body["idempotent"])
        self.assertEqual(body["status"], "consistent")
        # 返回里说「现在的状态」的那一段，和看清点对得上：现在的文件读得出来、编号就是登记的那个。
        source = body["source"]
        self.assertEqual((source["status"], source["file_readable"]), ("consistent", True), source)
        self.assertEqual(source["current_library_id"], view["current_library_id"], source)
        self.assertEqual(source["clashing_item_keys"], [], source)
        result = body["receipt"]["result"]
        self.assertEqual(result["operation"], OPERATION)
        self.assertEqual(result["target_user_id"], self.owner.user_id)
        self.assertEqual(result["target_username"], self.owner.username)
        self.assertEqual(result["reason"], "library_file_replaced")
        self.assertEqual(result["previous_library_id"], registered[0]["source_library_id"])
        self.assertEqual(result["current_library_id"], view["current_library_id"])
        self.assertEqual(body["receipt"]["actor_user_id"], self.owner.user_id)
        self.assertRegex(body["receipt"]["recorded_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
        evidence = body["receipt"]["internal_evidence"]["archive_evidence"]
        self.assertEqual(evidence["registration_id"], registered[0]["registration_id"])
        self.assertEqual((evidence["seal_count"], evidence["seals"], evidence["receipt_ids"]),
                         (0, [], []))
        self.assertFalse(evidence["verified_per_copy"])
        self.assertFalse(evidence["forced"])

        # 公共柜里：这个人只有一条有效登记（新编号），旧的那条退场、证据指得回来。
        rows = self.registrations(task_id, self.owner)
        self.assertEqual([(r["status"], r["generation"]) for r in rows],
                         [("retired", 1), ("active", 2)])
        old, new = rows
        self.assertEqual(old["registration_id"], registered[0]["registration_id"])
        self.assertTrue(old["retired_reason"].startswith("library_file_replaced:"), old)
        self.assertEqual(old["archive_watermark"], facts.sha256(evidence))
        self.assertEqual(new["source_library_id"], view["current_library_id"])
        self.assertNotEqual(new["registration_id"], old["registration_id"])
        self.assertEqual((source["registered_library_id"], source["registered_generation"],
                          source["registered_registration_id"]),
                         (new["source_library_id"], 2, new["registration_id"]), source)
        stored = self.receipts(task_id, OPERATION)
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["result"]["previous_library_id"],
                         registered[0]["source_library_id"])
        self.assertEqual(self.receipts(task_id, OPERATION)[0]["actor_user_id"],
                         self.owner.user_id)

        # 凭据找得到（名单还没动过）：成员库里那份记录还是原来那一个编号（现在的文件是成员库的
        # 副本，同一份记录两处都有，先在负责人这处找到）；只在被换掉那份文件里的三份跟着文件没了。
        just_after = self.witnesses(task_id, settled)
        self.assertEqual(just_after[("stage1", by_member[0])][0], before[("stage1", by_member[0])][0])
        self.assertEqual({("stage1", key) for key in by_owner} & set(just_after), set())
        self.assertEqual(
            [s["seal_id"] for s in self.seals_in(member_db, task_id)],
            [before[("stage1", by_member[0])][0]])

        # 团队流程恢复：投票、名单管理、队列；原来定下来的四条还算定下来。
        self.assert_resumed(task_id, fresh, later, settled)
        # 名单动过这一次以后，公共柜里给那三条补了记录；成员库里那份还是原来那一个编号。
        resumed = self.witnesses(task_id, settled)
        self.assertEqual(resumed[("stage1", by_member[0])][0], before[("stage1", by_member[0])][0])
        self.assertEqual(set(resumed), {("stage1", key) for key in settled})
        self.assertEqual({where for (_stage, key), (_seal, where) in resumed.items() if key in by_owner},
                         {self.collab(task_id).name})

        # 重复点是安全的：再点一次回当前状态，不再退场一次、不再写回执。
        again = self.confirm(self.owner, task_id, self.owner)
        self.assertEqual(again.status_code, 200, again.text[:400])
        self.assertFalse(again.json()["changed"])
        self.assertTrue(again.json()["idempotent"])
        self.assertEqual(again.json()["status"], "consistent")
        self.assertEqual(again.json()["source"], source)
        self.assertIsNone(again.json()["receipt"])
        self.assertEqual(self.registrations(task_id, self.owner), rows)
        self.assertEqual(len(self.receipts(task_id, OPERATION)), 1)
        self.assertEqual(self.panel(self.owner, task_id)["source_mismatches"], [])

    @unittest.skipUnless(NEW_WAY, "完成记录找得到这个开关关着：负责人的库不登记、不核对")
    def test_the_owner_confirms_the_replaced_library_of_an_invited_member(self):
        task_id = self.team_of_two("member")
        keys = self.first_keys(task_id, 6)
        people = (self.b, self.owner)
        self.settle(task_id, keys[:2], self.ordered(self.owner, people))
        self.settle(task_id, keys[2:4], self.ordered(self.b, people))
        owner_db, member_db = (self.library_of(task_id, self.owner),
                               self.library_of(task_id, self.b))
        member_registered = self.registrations(task_id, self.b)[0]
        self.replace_library(task_id, self.b, library_snapshot(owner_db))
        self.assert_blocked(task_id, keys[4])
        mismatches = self.panel(self.owner, task_id)["source_mismatches"]
        self.assertEqual([(m["user_id"], m["issue"]) for m in mismatches],
                         [(self.b.user_id, "library_mismatch")])
        self.assertEqual(self.panel(self.b, task_id)["source_mismatches"], mismatches)
        self.assert_only_owner(task_id, self.b)

        stock = self.stocktake(self.owner, task_id, self.b).json()
        self.assertEqual(stock["status"], "ready", stock)
        self.assertEqual(stock["username"], self.b.username)
        self.assertEqual(stock["registered_library_id"], member_registered["source_library_id"])
        self.assertEqual(stock["current_library_id"],
                         self.registrations(task_id, self.owner)[0]["source_library_id"])
        done = self.confirm(self.owner, task_id, self.b)
        self.assertEqual(done.status_code, 200, done.text[:600])
        self.assertTrue(done.json()["changed"])
        rows = self.registrations(task_id, self.b)
        self.assertEqual([(r["status"], r["generation"]) for r in rows],
                         [("retired", 1), ("active", 2)])
        self.assertEqual(rows[1]["source_library_id"], stock["current_library_id"])
        self.assertEqual(self.receipts(task_id, OPERATION)[0]["result"]["target_user_id"],
                         self.b.user_id)
        self.assert_resumed(task_id, keys[4], keys[5], keys[:4])

    def test_with_the_switch_off_only_a_members_library_can_be_re_registered(self):
        with mock.patch.object(runtime_switches, "COMPLETION_RECORDS_FINDABLE", False):
            task_id = self.team_of_two("switch-off")
            keys = self.first_keys(task_id, 6)
            self.settle(task_id, keys[:2], (self.b, self.owner))
            # 负责人的库不核对：换成别的文件也不停，出口回「现在不需要」。
            owner_db, member_db = (self.library_of(task_id, self.owner),
                                   self.library_of(task_id, self.b))
            original = library_snapshot(owner_db)
            self.replace_library(task_id, self.owner, library_snapshot(member_db))
            self.assertEqual(self.vote(self.owner, task_id, keys[2]).status_code, 200)
            self.assertEqual(self.panel(self.owner, task_id)["source_mismatches"], [])
            view = self.stocktake(self.owner, task_id, self.owner)
            self.assertEqual(view.status_code, 200, view.text[:300])
            self.assertEqual(view.json()["status"], "not_registered")
            refused = self.confirm(self.owner, task_id, self.owner)
            self.assertEqual(refused.status_code, 409, refused.text[:300])
            self.assertEqual(self.code_of(refused), "source_reregister_not_needed")
            self.assertEqual(self.registrations(task_id, self.owner), [])
            install_library(owner_db, original)
            # 受邀成员的库一直核对：成员的情况在开关关着时也要能走通。
            self.replace_library(task_id, self.b, library_snapshot(owner_db))
            self.assertEqual(self.vote(self.b, task_id, keys[3]).status_code, 409)
            stock = self.stocktake(self.owner, task_id, self.b).json()
            self.assertEqual(stock["status"], "ready", stock)
            done = self.confirm(self.owner, task_id, self.b)
            self.assertEqual(done.status_code, 200, done.text[:600])
            self.assertTrue(done.json()["changed"])
            self.assert_resumed(task_id, keys[3], keys[4], keys[:2])

    @unittest.skipUnless(NEW_WAY, "完成记录找得到这个开关关着：不写完成记录")
    def test_a_file_with_clashing_records_put_back_later_is_refused_and_nothing_changes(self):
        task_id = self.team_of_two("clash")
        keys = self.first_keys(task_id, 6)
        by_owner = keys[:3]
        self.settle(task_id, by_owner, (self.b, self.owner))
        owner_db, member_db = (self.library_of(task_id, self.owner),
                               self.library_of(task_id, self.b))
        original = library_snapshot(owner_db)
        replaced = library_snapshot(member_db)
        # 负责人的库被换掉、确认重新登记、名单动过一次：公共柜里给这几条文献补了记录。
        self.replace_library(task_id, self.owner, replaced)
        stock = self.stocktake(self.owner, task_id, self.owner).json()
        self.assertEqual((stock["status"], stock["clashing_item_keys"]), ("ready", []))
        self.assertEqual(self.confirm(self.owner, task_id, self.owner).status_code, 200)
        self.assertEqual(self.set_business_role(task_id, self.b, "coder").status_code, 200)
        collab = {record["payload"]["item_key"]
                  for record in self.seals_in(self.collab(task_id), task_id)}
        self.assertEqual(collab, set(by_owner))

        # 负责人后来找回原来那份文件、放了回去：它里面那几份记录和公共柜里的对不上。
        install_library(owner_db, original)
        registered = self.registrations(task_id, self.owner)
        receipts = len(self.receipts(task_id, OPERATION))
        stock = self.stocktake(self.owner, task_id, self.owner)
        self.assertEqual(stock.status_code, 200, stock.text[:400])
        view = stock.json()
        self.assertEqual((view["status"], view["clashing_item_keys"]),
                         ("blocked", sorted(by_owner)), view)
        refused = self.confirm(self.owner, task_id, self.owner)
        self.assertEqual(refused.status_code, 409, refused.text[:400])
        detail = refused.json()["detail"]
        self.assertEqual(detail["error_code"], "source_reregister_clash")
        self.assertEqual(detail["item_keys"], sorted(by_owner))
        self.assertFalse(detail["retryable"])
        # 什么都不改：公共柜里的登记、回执、库文件都和拒绝之前一样。
        self.assertEqual(self.registrations(task_id, self.owner), registered)
        self.assertEqual(len(self.receipts(task_id, OPERATION)), receipts)
        self.assertEqual(library_snapshot(owner_db), original)
        self.assert_blocked(task_id, keys[3], roster_refused=False)

        # 这份文件换走、现在登记的那间回来了：对得上，团队照常。
        install_library(owner_db, replaced)
        self.assertEqual(self.stocktake(self.owner, task_id, self.owner).json()["status"],
                         "consistent")
        self.assert_resumed(task_id, keys[3], keys[4], by_owner)

    @unittest.skipUnless(NEW_WAY, "完成记录找得到这个开关关着：负责人的库不登记、不核对")
    def test_a_missing_or_unreadable_replacement_is_refused_with_the_existing_hint(self):
        task_id = self.team_of_two("missing")
        keys = self.first_keys(task_id, 4)
        self.settle(task_id, keys[:2], (self.b, self.owner))
        member_db = self.library_of(task_id, self.b)
        original = library_snapshot(member_db)
        registered = self.registrations(task_id, self.b)

        member_db.unlink()
        view = self.stocktake(self.owner, task_id, self.b).json()
        self.assertEqual((view["status"], view["file_readable"]), ("file_missing", False))
        refused = self.confirm(self.owner, task_id, self.b)
        self.assertEqual(refused.status_code, 409, refused.text[:400])
        detail = refused.json()["detail"]
        self.assertEqual(detail["error_code"], "source_file_missing")
        self.assertEqual(detail["recovery"],
                         lifecycle.retirement_recovery_payload("member_library_missing"))
        self.assertFalse(member_db.exists())
        self.assertEqual(self.registrations(task_id, self.b), registered)

        member_db.write_bytes(b"this is not a library file" * 100)
        view = self.stocktake(self.owner, task_id, self.b).json()
        self.assertEqual((view["status"], view["file_readable"]), ("file_unreadable", False))
        refused = self.confirm(self.owner, task_id, self.b)
        self.assertEqual(refused.status_code, 409, refused.text[:400])
        detail = refused.json()["detail"]
        self.assertEqual(detail["error_code"], "source_file_unreadable")
        self.assertEqual(detail["recovery"],
                         lifecycle.retirement_recovery_payload("retirement_source_unverifiable"))
        self.assertEqual(self.registrations(task_id, self.b), registered)
        self.assertEqual(self.receipts(task_id, OPERATION), [])

        # 原来的文件放回去就对得上了：什么都不用做，团队照常。
        install_library(member_db, original)
        view = self.stocktake(self.owner, task_id, self.b).json()
        self.assertEqual(view["status"], "consistent")
        # 「对上了」的时候也说清楚：文件读得出来，编号就是登记的那个。
        self.assertEqual((view["file_readable"], view["current_library_id"]),
                         (True, registered[0]["source_library_id"]), view)
        again = self.confirm(self.owner, task_id, self.b)
        self.assertEqual(again.status_code, 200, again.text[:300])
        self.assertFalse(again.json()["changed"])
        self.assertEqual(again.json()["source"], view)
        self.assertEqual(self.registrations(task_id, self.b), registered)
        self.assertEqual(self.vote(self.b, task_id, keys[2]).status_code, 200)

    @unittest.skipUnless(NEW_WAY, "完成记录找得到这个开关关着：负责人的库不登记、不核对")
    def test_a_file_that_changes_again_after_the_stocktake_is_not_registered(self):
        task_id = self.team_of_two("changed-again")
        keys = self.first_keys(task_id, 4)
        self.settle(task_id, keys[:2], (self.b, self.owner))
        owner_db, member_db = (self.library_of(task_id, self.owner),
                               self.library_of(task_id, self.b))
        # 第三间合法的库：负责人在另一个任务里的库。
        other_task = self.new_task("changed-again-other")
        self.queue(self.owner, other_task)
        third = library_snapshot(self.library_of(other_task, self.owner))
        self.replace_library(task_id, self.owner, library_snapshot(member_db))
        registered = self.registrations(task_id, self.owner)
        real_stocktake = reregister._stocktake
        swapped = []

        def stocktake_then_swap(runtime, info, target_user_id):
            view = real_stocktake(runtime, info, target_user_id)
            if view["status"] == "ready" and not swapped:
                # 看清点之后、确认之前，文件又被换了一次。
                swapped.append(view["current_library_id"])
                install_library(owner_db, third)
            return view

        with mock.patch.object(reregister, "_stocktake", side_effect=stocktake_then_swap):
            refused = self.confirm(self.owner, task_id, self.owner)
        self.assertEqual(refused.status_code, 409, refused.text[:400])
        self.assertEqual(self.code_of(refused), "source_reregister_changed")
        self.assertEqual(len(swapped), 1)
        # 什么都不改：登记、回执都和拒绝之前一样。
        self.assertEqual(self.registrations(task_id, self.owner), registered)
        self.assertEqual(self.receipts(task_id, OPERATION), [])
        self.assertEqual(library_snapshot(owner_db), third)
        # 再看一次清点，看到的是现在这份文件；确认以后登记的是它的真实编号。
        view = self.stocktake(self.owner, task_id, self.owner).json()
        self.assertEqual(view["status"], "ready", view)
        self.assertNotEqual(view["current_library_id"], swapped[0])
        done = self.confirm(self.owner, task_id, self.owner)
        self.assertEqual(done.status_code, 200, done.text[:600])
        self.assertEqual(self.registrations(task_id, self.owner)[-1]["source_library_id"],
                         view["current_library_id"])
        # 团队流程恢复。换进来的是一间全新的库：负责人自己原来的票没了，原来定下来的那两条
        # 文献回到他的待筛（按现在的票算），别的成员不用重投。
        for who in (self.owner, self.b):
            self.assertEqual(self.vote(who, task_id, keys[2]).status_code, 200,
                             (who.username, keys[2]))
        self.assertEqual(self.set_business_role(task_id, self.b, "coder").status_code, 200)
        items = self.queue(self.owner, task_id)["items"]
        for key in (keys[2], keys[3]):
            self.assertTrue(items[key]["writable"] or items[key]["completed"], (key, items[key]))
        self.assertFalse(items[keys[0]]["completed"], items[keys[0]])
        self.assertTrue(items[keys[0]]["writable"], items[keys[0]])
        self.assertEqual(self.vote(self.owner, task_id, keys[0]).status_code, 200)

    @unittest.skipUnless(NEW_WAY, "完成记录找得到这个开关关着：不写完成记录")
    def test_a_clash_check_that_cannot_be_done_refuses_both_steps_and_changes_nothing(self):
        """查不出「有没有矛盾的记录」：两步都拒绝（可重试），什么都不改。

        这份文件其实和公共柜里的记录对不上（队形和上一条一样）。检查的三个地方各让它
        做不成一次：这间库的记录读不出来、读取计划建不起来、读取计划回来说有一间库没能
        看到。任何一处做不成都不能当成「没有矛盾」放过去——放过去的后果是把一间有矛盾的
        库登记进去，之后全员「记录打架」，产品里没有恢复入口。
        """
        task_id = self.team_of_two("clash-unchecked")
        keys = self.first_keys(task_id, 6)
        by_owner = keys[:3]
        self.settle(task_id, by_owner, (self.b, self.owner))
        owner_db, member_db = (self.library_of(task_id, self.owner),
                               self.library_of(task_id, self.b))
        original = library_snapshot(owner_db)
        self.replace_library(task_id, self.owner, library_snapshot(member_db))
        self.assertEqual(self.confirm(self.owner, task_id, self.owner).status_code, 200)
        self.assertEqual(self.set_business_role(task_id, self.b, "coder").status_code, 200)
        install_library(owner_db, original)
        registered = self.registrations(task_id, self.owner)
        receipts = len(self.receipts(task_id, OPERATION))
        collab_seals = self.seals_in(self.collab(task_id), task_id)

        def unchecked_plan(*_args, **options):
            """一份「有一间库没能看到」的读取计划：哪条文献都没有凭据，原因写明。"""
            return SimpleNamespace(
                witnesses={},
                issues={(stage, key): team_keyed_inputs._key_issue(  # noqa: SLF001 - 测试里拼一个
                    stage, key, "holder_unreadable", "actor", True)
                    for key in options["item_keys"] for stage in ("stage1", "stage2")})

        broken = {
            "library records unreadable": mock.patch.object(
                reregister, "list_seals_on",
                side_effect=sqlite3.OperationalError("database is locked")),
            "read plan cannot be built": mock.patch.object(
                team_keyed_inputs, "build_keyed_read_plan",
                side_effect=team_keyed_inputs.KeyedPlanUnavailableError("registry_unavailable")),
            "a library could not be looked at": mock.patch.object(
                team_keyed_inputs, "build_keyed_read_plan", side_effect=unchecked_plan),
        }
        for label, patcher in broken.items():
            with self.subTest(label), patcher:
                for step in (self.stocktake, self.confirm):
                    response = step(self.owner, task_id, self.owner)
                    self.assertEqual(response.status_code, 503, (label, response.text[:400]))
                    detail = response.json()["detail"]
                    self.assertEqual(detail["error_code"], "source_clash_check_unavailable",
                                     (label, detail))
                    self.assertEqual(detail["message_key"],
                                     "team.repair.source_clash_check_unavailable", (label, detail))
                    self.assertEqual(detail["message"], reregister.SAY_CLASH_CHECK, (label, detail))
                    self.assertTrue(detail["retryable"], (label, detail))
            # 什么都不改：登记、回执、公共柜里的记录、这个人的库文件都和拒绝之前一样。
            self.assertEqual(self.registrations(task_id, self.owner), registered, label)
            self.assertEqual(len(self.receipts(task_id, OPERATION)), receipts, label)
            self.assertEqual(self.seals_in(self.collab(task_id), task_id), collab_seals, label)
            self.assertEqual(library_snapshot(owner_db), original, label)

        # 检查恢复以后看得出真相：这份文件确实和公共柜里的对不上，照旧拒绝，团队还是停着。
        view = self.stocktake(self.owner, task_id, self.owner).json()
        self.assertEqual((view["status"], view["clashing_item_keys"]),
                         ("blocked", sorted(by_owner)), view)
        refused = self.confirm(self.owner, task_id, self.owner)
        self.assertEqual((refused.status_code, self.code_of(refused)),
                         (409, "source_reregister_clash"), refused.text[:300])
        self.assertEqual(self.registrations(task_id, self.owner), registered)
        self.assert_blocked(task_id, keys[3], roster_refused=False)

    @unittest.skipUnless(NEW_WAY, "完成记录找得到这个开关关着：不写完成记录")
    def test_the_strict_clash_check_judges_like_the_existing_one(self):
        """严格版和名单管理用的那个判断，查得出来的时候结论一样；差别只在查不出来的时候。"""
        task_id = self.team_of_two("clash-parity")
        keys = self.first_keys(task_id, 6)
        by_owner = keys[:3]
        self.settle(task_id, by_owner, (self.b, self.owner))
        owner_db, member_db = (self.library_of(task_id, self.owner),
                               self.library_of(task_id, self.b))
        original, replaced = library_snapshot(owner_db), library_snapshot(member_db)
        # 第三间合法的库：负责人在另一个任务里的库，这个任务里一份记录都没有。
        other_task = self.new_task("clash-parity-other")
        self.queue(self.owner, other_task)
        third = library_snapshot(self.library_of(other_task, self.owner))
        info = tasks_mod.find_task(task_id, DATA_DIR)
        collab = self.collab(task_id)
        with read_only(collab) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN")
            instance = registry.read_protocol_for_task_on(conn, task_id=task_id)["task_instance_id"]

        def both(content: bytes):
            install_library(owner_db, content)
            strict = reregister._clashing_keys_or_refuse(  # noqa: SLF001 - 两个判断并排比
                info, collab, instance=instance, path=owner_db)
            existing = lifecycle._clashing_keys_outside_the_window(  # noqa: SLF001
                info, collab, instance=instance, path=owner_db)
            return strict, existing

        # 没有记录的库；换进来的成员那间（和公共柜里的记录是同一份）；都算没有矛盾。
        self.assertEqual(both(third), ([], []))
        self.assertEqual(both(replaced), ([], []))
        self.assertEqual(self.confirm(self.owner, task_id, self.owner).status_code, 200)
        self.assertEqual(self.set_business_role(task_id, self.b, "coder").status_code, 200)
        # 负责人原来的那份文件放回来：里面的记录和公共柜里的对不上，两个判断都看得出。
        self.assertEqual(both(original), (sorted(by_owner), sorted(by_owner)))

    @unittest.skipUnless(NEW_WAY, "完成记录找得到这个开关关着：负责人的库不登记、不核对")
    def test_a_failed_final_stocktake_after_the_commit_still_reports_the_success(self):
        """提交以后那次收尾清点读不出来：确认已经办成，不能报成失败。"""
        task_id = self.team_of_two("final-unreadable")
        keys = self.first_keys(task_id, 4)
        self.settle(task_id, keys[:1], (self.b, self.owner))
        owner_db, member_db = (self.library_of(task_id, self.owner),
                               self.library_of(task_id, self.b))
        self.replace_library(task_id, self.owner, library_snapshot(member_db))
        stock = self.stocktake(self.owner, task_id, self.owner).json()
        self.assertEqual(stock["status"], "ready", stock)
        real_stocktake = reregister._stocktake
        calls = []

        def stocktake_then_fail(runtime, info, target_user_id):
            # 确认这一步里提交以前的那次清点照常；提交以后那一次读不出来。
            calls.append(1)
            if len(calls) == 1:
                return real_stocktake(runtime, info, target_user_id)
            raise sqlite3.OperationalError("database is locked")

        with mock.patch.object(reregister, "_stocktake", side_effect=stocktake_then_fail):
            done = self.confirm(self.owner, task_id, self.owner)
        self.assertEqual(done.status_code, 200, done.text[:600])
        self.assertEqual(len(calls), 2)
        body = done.json()
        self.assertEqual((body["changed"], body["idempotent"], body["status"]),
                         (True, False, "consistent"), body)
        rows = self.registrations(task_id, self.owner)
        self.assertEqual([(r["status"], r["generation"]) for r in rows],
                         [("retired", 1), ("active", 2)])
        new = rows[1]
        self.assertEqual(body["receipt"]["result"]["current_library_id"], stock["current_library_id"])
        self.assertEqual(body["receipt"]["result"]["registration_id"], new["registration_id"])
        # 返回里说「现在的状态」的那一段，和真正登记进去的一致。
        source = body["source"]
        self.assertEqual((source["registered_library_id"], source["registered_generation"],
                          source["registered_registration_id"]),
                         (new["source_library_id"], 2, new["registration_id"]), source)
        self.assertEqual((source["current_library_id"], source["file_readable"]),
                         (new["source_library_id"], True), source)
        self.assertEqual(len(self.receipts(task_id, OPERATION)), 1)
        # 读得出来以后：确实对上了；再点一次回当前状态，不重复退场。
        view = self.stocktake(self.owner, task_id, self.owner).json()
        self.assertEqual((view["status"], view["registered_registration_id"]),
                         ("consistent", new["registration_id"]), view)
        again = self.confirm(self.owner, task_id, self.owner)
        self.assertEqual((again.status_code, again.json()["changed"]), (200, False), again.text[:300])
        self.assertEqual(self.registrations(task_id, self.owner), rows)
        self.assertEqual(len(self.receipts(task_id, OPERATION)), 1)
        self.assertEqual(self.set_business_role(task_id, self.b, "coder").status_code, 200)
        for who in (self.owner, self.b):
            self.assertEqual(self.vote(who, task_id, keys[1]).status_code, 200, who.username)

    def test_desktop_mode_and_personal_tasks_answer_as_the_other_team_entries_do(self):
        task_id = self.team_of_two("modes")
        keys = self.first_keys(task_id, 3)
        self.settle(task_id, keys[:1], (self.b, self.owner))
        self.replace_library(task_id, self.b, library_snapshot(self.library_of(task_id, self.owner)))
        with self._mode("desktop"):
            # 桌面版：团队面板和这个出口都不开放，一切不变。
            for step in (self.stocktake, self.confirm):
                response = step(self.owner, task_id, self.b)
                self.assertEqual(response.status_code, 404, response.text[:200])
            panel = self.call(self.owner, "GET", f"/api/tasks/{task_id}/team-progress")
            self.assertEqual(panel.status_code, 404, panel.text[:200])
        self.assertEqual(len(self.registrations(task_id, self.b)), 1)
        # 不是团队任务：照别的协作接口的规矩——负责人闸门照过，然后回「现在不需要」。
        personal = self.new_task("personal")
        self.assertEqual(self.open(self.owner, personal).status_code, 200)
        self.assertEqual(self.panel(self.owner, personal)["source_mismatches"], [])
        for step in (self.stocktake, self.confirm):
            response = step(self.owner, personal, self.owner)
            self.assertEqual(response.status_code, 409, response.text[:300])
            self.assertEqual(self.code_of(response), "source_reregister_not_needed")
        stranger = self.stocktake(self.stranger, personal, self.owner)
        self.assertIn(stranger.status_code, (403, 404), stranger.text[:200])

    @unittest.skipUnless(NEW_WAY, "完成记录找得到这个开关关着：团队面板不报库对不上")
    def test_only_the_team_panel_request_looks_for_mismatched_libraries(self):
        task_id = self.team_of_two("panel-only")
        keys = self.first_keys(task_id, 4)
        self.settle(task_id, keys[:2], (self.b, self.owner))
        self.replace_library(task_id, self.owner, library_snapshot(self.library_of(task_id, self.b)))
        with mock.patch.object(reregister, "list_library_mismatches",
                               wraps=reregister.list_library_mismatches) as spy:
            self.panel(self.owner, task_id)
            self.assertEqual(spy.call_count, 1, "团队面板那次请求算一次")
            self.assertEqual(self.vote(self.b, task_id, keys[2]).status_code, 409)
            self.queue(self.owner, task_id)
            self.call(self.owner, "GET", f"/api/tasks/{task_id}/workflow-settings")
            self.call(self.b, "GET", f"/api/tasks/{task_id}/progress")
            self.assertEqual(spy.call_count, 1, "保存、取队列、取进度这些路径不算")


if __name__ == "__main__":
    unittest.main()
