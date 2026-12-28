# -*- coding: utf-8 -*-
"""团队任务里已经全员一致的文献，名单变了以后还算不算「已完成」；一个人的一致算不算数。

一条文献筛到全员一致时，系统写一张「完成记录」，写进投最后一票那个人的个人库。之后
判断「这条文献这一阶段完成了没有」，系统先看公共柜（协作库），再按一张「来源清单」
逐个开个人库找这张记录。原来负责人的库、以及第二个以后受邀成员的库从不登记进
清单，记录落在里面就找不到：一来新人，这些文献就退回待办，新人能重筛。

这里的服务器模式用例全部走真实接口，请求顺序和请求体照页面来（注册账号除外），
每个场景断言：名单变化之后，已完成的文献对每个人仍是 completed，新人去投是 409。
另外钉住：

- 负责人的库在新建任务时就登记；第二个以后受邀的成员第一次投票时登记；再投不重复登记；
- 名单变化时不给已经有记录的文献写第二张（任何人的队列里不出现 conflicting_seals）；
- 一个人的一致不算团队把文献定下来：不写完成记录；旧数据里的这种记录新人还能筛，
  新人投了之后不出错；
- 已经中过招的任务（同一条文献两份不一样的记录）：对不上的那间库不登记、如实上报，不卡死；
- 开关关掉时走原来的做法。

读取计划那一层单独钉在最后：一个人的一致记录当作「没有这份记录」，逐条读和整段读、
结构核对每种开关组合下结果相同。

直接读 SQLite 只用来从合成任务里取证（完成记录、来源清单、名单管理的回执），从不写。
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

fixture = tempfile.TemporaryDirectory(prefix="rf_settled_records_")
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
from custom_backend.main import app, DATA_DIR  # noqa: E402

PASSWORD = "Settled-Records-2026"
#: 「完成记录找得到」的开关；关着（总开关关着时也是）断言新做法的用例跳过。
NEW_WAY = runtime_switches.COMPLETION_RECORDS_FINDABLE
#: 「一个人的一致不算数」的开关关着时，靠它的用例跳过。
TWO_NEEDED = runtime_switches.UNANIMOUS_NEEDS_TWO

_TITLES = (
    "Telerehabilitation after knee replacement improves mobility",
    "Does coffee consumption protect against liver fibrosis?",
    "A pragmatic trial of text-message reminders for hypertension",
    "Yoga for chronic low back pain in office workers",
    "Urban green space and childhood asthma exacerbations",
    "Metformin in non-diabetic adults with fatty liver disease",
    "Peer support for first-episode psychosis: a cohort analysis",
    "Surgical versus conservative care for rotator cuff tears",
    "Vitamin D supplementation during pregnancy and offspring wheeze",
    "Machine learning triage of chest radiographs in emergency departments",
    "Community health worker visits and infant vaccination coverage",
    "Sleep quality among shift nurses: a cross-sectional survey",
)
_JOURNALS = ("Journal of Rehabilitation", "Liver International", "Hypertension Reports",
             "Musculoskeletal Care", "Paediatric Pulmonology", "Endocrine Practice")


def needs_new_way(method):
    return unittest.skipUnless(NEW_WAY, "完成记录找得到这个开关关着：走原来的做法")(method)


def needs_two_voters(method):
    return unittest.skipUnless(
        NEW_WAY and TWO_NEEDED, "开关关着：一个人的一致也算定下来")(method)


def ris(count: int) -> bytes:
    """几篇题目明显不同的文献（题目太像会被当成题录重复候选扣下，和这里无关）。"""
    lines = []
    for index in range(1, count + 1):
        lines += ["TY  - JOUR", f"ID  - SR{index:02d}",
                  f"TI  - {_TITLES[(index - 1) % len(_TITLES)]}",
                  "AU  - Settled, Author", f"PY  - 202{index % 10}",
                  f"JO  - {_JOURNALS[(index - 1) % len(_JOURNALS)]}", "ER  - ", ""]
    return ("\n".join(lines)).encode("utf-8")


def rows_of(path: Path, table: str) -> list[dict]:
    """只读取证：一张表的全部行。文件或表不存在当作没有。"""
    if not path.is_file():
        return []
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute(f"SELECT * FROM {table}")]  # noqa: S608 - 常量表名
    except sqlite3.Error:
        return []


class Actor:
    def __init__(self, user):
        self.user_id = user["id"]
        self.username = user["username"]
        self.token = auth_mod.create_access_token(user["id"], user["username"])


class SettledRecordsTests(unittest.TestCase):
    """走真实接口：名单变化之后，已完成的文献还算不算已完成。"""

    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.owner, cls.b, cls.c, cls.d = (
            Actor(auth_mod.create_user(name, PASSWORD))
            for name in ("settledowner", "settledb", "settledc", "settledd"))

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

    def new_task(self, label, records=4) -> str:
        name = f"settled-{label}-{uuid.uuid4().hex[:6]}"
        response = self.call(self.owner, "POST", "/api/tasks",
                             json_body={"name": name, "description": "settled records"})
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

    def set_business_role(self, task_id, member, role):
        response = self.call(self.owner, "PUT",
                             f"/api/tasks/{task_id}/collaboration/business-role/{member.user_id}",
                             json_body={"business_role": role})
        self.assertEqual(response.status_code, 200, response.text)
        return response

    def invite(self, task_id, member, *, role="coder", business="coder", owner_business=None):
        """邀请框里的权限角色，然后给这位成员选业务角色。

        负责人的业务角色只在 ``owner_business`` 给了的时候才改（负责人必须选过角色才能筛）；
        以后再邀请别人不改它。
        """
        response = self.call(self.owner, "POST", f"/api/tasks/{task_id}/collaboration/invite",
                             json_body={"username": member.username, "role": role})
        self.assertEqual(response.status_code, 201, response.text)
        if owner_business is not None:
            self.set_business_role(task_id, self.owner, owner_business)
        self.set_business_role(task_id, member, business)
        return response.json()

    def set_screening(self, task_id, member, enabled):
        return self.call(self.owner, "PUT",
                         f"/api/tasks/{task_id}/collaboration/members/{member.user_id}/screening",
                         json_body={"screening_enabled": enabled})

    def remove(self, task_id, member):
        progress = self.call(self.owner, "GET", f"/api/tasks/{task_id}/team-progress")
        self.assertEqual(progress.status_code, 200, progress.text)
        grants = [g for g in progress.json().get("grants", []) if g["user_id"] == member.user_id]
        response = None
        for role in sorted({g["role"] for g in grants}):
            response = self.call(self.owner, "DELETE",
                                 f"/api/tasks/{task_id}/collaboration/roles/{member.user_id}/{role}")
            self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def queue(self, who, task_id, stage) -> dict:
        """打开筛选页，读这一阶段的队列：{文献键: 队列条目}（按导入顺序）。"""
        opened = self.call(who, "GET", f"/api/tasks/{task_id}/workflow-settings")
        self.assertEqual(opened.status_code, 200, opened.text)
        response = self.call(who, "GET", f"/api/tasks/{task_id}/work-queue/{stage}",
                             params={"order": "import"})
        self.assertEqual(response.status_code, 200, (who.username, stage, response.text[:300]))
        body = response.json()
        return {"policy_version": body["policy_version"],
                "items": {item["key"]: item for item in body["queue"]}}

    def vote(self, who, task_id, key, stage="screen", decision="include"):
        policy = self.queue(who, task_id, stage)["policy_version"]
        route = "decisions" if stage == "screen" else "stage2/decisions"
        return self.call(who, "POST", f"/api/tasks/{task_id}/{route}",
                         json_body={"zotero_key": key, "decision": decision,
                                    "reason": "Not relevant" if decision == "exclude" else "",
                                    "expected_policy_version": policy})

    def vote_noted(self, who, task_id, key, stage, decision, note):
        """带一句备注的投票。两个人在同一秒里投出一模一样的票，裁决页会当成同一份决策包
        传了两次、拒绝打开；要三个人意见不一的场景里，给同方向的第二位带上备注。"""
        policy = self.queue(who, task_id, stage)["policy_version"]
        route = "decisions" if stage == "screen" else "stage2/decisions"
        return self.call(who, "POST", f"/api/tasks/{task_id}/{route}",
                         json_body={"zotero_key": key, "decision": decision,
                                    "reason": "", "notes": note,
                                    "expected_policy_version": policy})

    def settle(self, task_id, keys, voters, stage="screen", decisions=None):
        """按顺序每人对每条文献投票；排在最后的人投最后一票。"""
        decisions = decisions or {}
        for key in keys:
            for who in voters:
                response = self.vote(who, task_id, key, stage, decisions.get(key, "include"))
                self.assertEqual(response.status_code, 200,
                                 (who.username, stage, key, response.text[:300]))

    @staticmethod
    def ordered(last, people):
        """投票顺序：``last`` 投最后一票。"""
        return tuple(who for who in people if who is not last) + (last,)

    def first_keys(self, task_id, count):
        return list(self.queue(self.owner, task_id, "screen")["items"])[:count]

    def paused_settings(self, task_id, mode):
        current = self.call(self.owner, "GET", f"/api/tasks/{task_id}/workflow-settings").json()
        stages = {name: {"mode": mode, "source_ids": []} for name in current["stages"]}
        response = self.call(self.owner, "PUT", f"/api/tasks/{task_id}/workflow-settings",
                             json_body={"expected_version": current["version"], "stages": stages,
                                        "evidence_required_field_ids": []})
        self.assertEqual(response.status_code, 200, response.text)

    def adjudicate(self, task_id, judge, stage, keys, decision="include"):
        """裁决页：暂停、读合并后的票、保存结论、恢复。"""
        ledger_stage = "stage1" if stage == "screen" else "stage2"
        self.paused_settings(task_id, "paused")
        merged = self.call(judge, "GET", f"/api/tasks/{task_id}/screening-arbitrations/server-merge",
                           params={"stage": ledger_stage})
        self.assertEqual(merged.status_code, 200, merged.text[:300])
        body = merged.json()
        names = list((body.get("summary") or {}).get("participation") or {})
        rows = {row["zotero_key"]: row for row in body.get("merged", [])}
        votes_seen = {key: {name: rows.get(key, {}).get(f"decision_{name}") or "" for name in names}
                      for key in keys}
        saved = self.call(judge, "POST", f"/api/tasks/{task_id}/screening-arbitrations/server-save",
                          json_body={"stage": ledger_stage, "server_source": True,
                                     "resolutions": [{"zotero_key": key, "decision": decision,
                                                      "rationale": "Settled records test"} for key in keys],
                                     "votes_seen": votes_seen})
        self.assertEqual(saved.status_code, 201, saved.text[:400])
        self.paused_settings(task_id, "all")

    # -- 搭好的几种队形 -------------------------------------------------------
    def team_of_two(self, label, records=4) -> str:
        """负责人加一位筛选员，两个人都筛。"""
        task_id = self.new_task(label, records)
        self.assertEqual(self.open(self.owner, task_id).status_code, 200)
        self.invite(task_id, self.b, owner_business="coder")
        self.assertEqual(self.open(self.b, task_id).status_code, 200)
        return task_id

    def owner_with_an_adjudicator(self, label, coders=()) -> str:
        """负责人是筛选员；另一位是不筛的裁决员；可以再先邀几位筛选员。"""
        task_id = self.new_task(label)
        self.assertEqual(self.open(self.owner, task_id).status_code, 200)
        for coder in coders:
            self.invite(task_id, coder)
            self.assertEqual(self.open(coder, task_id).status_code, 200)
        self.invite(task_id, self.b, role="reconciler", business="reconciler", owner_business="coder")
        return task_id

    # -- 断言用的尺子 ---------------------------------------------------------
    def assert_settled(self, task_id, people, keys, stages=("screen",)):
        """名单变化之后：这些文献对每个人、每个阶段都是已完成、只读；没人看到「记录打架」。"""
        for person in people:
            for stage in ("screen", "fulltext"):
                items = self.queue(person, task_id, stage)["items"]
                for key, item in items.items():
                    self.assertNotEqual(item["reason"], "conflicting_seals",
                                        (person.username, stage, key, item))
                if stage not in stages:
                    continue
                for key in keys:
                    self.assertIn(key, items, (person.username, stage, key))
                    self.assertTrue(items[key]["completed"], (person.username, stage, key, items[key]))
                    self.assertEqual(items[key]["reason"], "stage_completed_read_only",
                                     (person.username, stage, key, items[key]))

    def assert_open(self, task_id, person, keys, stage="screen"):
        items = self.queue(person, task_id, stage)["items"]
        for key in keys:
            self.assertFalse(items[key]["completed"], (person.username, stage, key, items[key]))
            self.assertTrue(items[key]["writable"], (person.username, stage, key, items[key]))

    def assert_refused(self, task_id, person, keys, stage="screen"):
        for key in keys:
            response = self.vote(person, task_id, key, stage)
            self.assertEqual(response.status_code, 409, (person.username, stage, key, response.text[:300]))

    # -- 取证（只读） ---------------------------------------------------------
    def task_dir(self, task_id) -> Path:
        return tasks_mod.find_task(task_id, DATA_DIR).dir

    def collab(self, task_id) -> Path:
        return task_collaboration.shared_store_path(self.task_dir(task_id))

    def seals_everywhere(self, task_id) -> list[dict]:
        """任务目录里每个库（公共柜、各人个人库、被隔离的旧库）里的完成记录。"""
        out = []
        for path in sorted(self.task_dir(task_id).glob("*.db*")):
            if path.name.endswith(("-wal", "-shm", "-journal")):
                continue
            for row in rows_of(path, "team_terminal_seals"):
                payload = json.loads(row["payload_json"])
                out.append({"library": path.name, "seal_id": row["seal_id"], "origin": row["origin"],
                            "stage": payload["stage"], "key": payload["item_key"],
                            "kind": payload["kind"], "final": payload["final_decision"],
                            "required": sorted(payload["required_uids"])})
        return out

    def active_registrations(self, task_id) -> set[int]:
        return {row["source_user_id"] for row in rows_of(self.collab(task_id), "team_source_registry")
                if row["status"] == "active"}

    def registrations_of(self, task_id, user_id) -> list[tuple]:
        return sorted((row["registration_id"], row["generation"], row["status"])
                      for row in rows_of(self.collab(task_id), "team_source_registry")
                      if row["source_user_id"] == user_id)

    def management_receipts(self, task_id) -> list[dict]:
        """名单管理的回执（公共柜里、负责人产生的那几张），按先后。"""
        path = self.collab(task_id)
        if not path.is_file():
            return []
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            saved = [json.loads(row[0]) for row in conn.execute(
                "SELECT payload_json FROM team_flow_receipts WHERE origin='collab' ORDER BY rowid")]
        return [receipt for receipt in saved
                if str(receipt.get("operation", "")).startswith("team_management")]

    def management_results(self, task_id) -> list[dict]:
        return [receipt["result"] for receipt in self.management_receipts(task_id)]

    def votes_of(self, task_id, person, keys, stage="screen") -> dict:
        table = "decisions" if stage == "screen" else "stage2_decisions"
        path = self.task_dir(task_id) / f"{tasks_mod.slugify_screener(person.username)}.db"
        return {row["zotero_key"]: row["decision"] for row in rows_of(path, table)
                if row["zotero_key"] in keys}

    # ------------------------------------------------------------------
    # 1 / 2. 初筛全员一致，邀请第三个人
    # ------------------------------------------------------------------
    def _screening_settled_then_a_third_member(self, last):
        task_id = self.team_of_two("screen-" + last.username)
        keys = self.first_keys(task_id, 3)
        self.settle(task_id, keys, self.ordered(last, (self.owner, self.b)),
                    decisions={keys[2]: "exclude"})
        self.assert_settled(task_id, (self.owner, self.b), keys)
        self.invite(task_id, self.c)
        self.assertEqual(self.open(self.c, task_id).status_code, 200)
        self.assert_settled(task_id, (self.owner, self.b, self.c), keys)
        self.assert_refused(task_id, self.c, keys)      # 纳入的和排除的都不能再筛
        return task_id, keys

    @needs_new_way
    def test_screening_settled_with_the_owner_casting_the_last_vote_stays_settled(self):
        task_id, keys = self._screening_settled_then_a_third_member(self.owner)
        holders = {seal["library"] for seal in self.seals_everywhere(task_id)
                   if (seal["stage"], seal["key"]) == ("stage1", keys[0])}
        self.assertEqual(holders, {f"{tasks_mod.slugify_screener(self.owner.username)}.db"})

    @needs_new_way
    def test_screening_settled_with_the_member_casting_the_last_vote_stays_settled(self):
        self._screening_settled_then_a_third_member(self.b)

    # ------------------------------------------------------------------
    # 3. 复筛全员一致（初筛、复筛的最后一票各由谁投，四种都试），邀请第三个人
    # ------------------------------------------------------------------
    @needs_new_way
    def test_fulltext_settled_stays_settled_whichever_stage_each_person_finished(self):
        for screen_last, fulltext_last in ((self.owner, self.owner), (self.b, self.b),
                                           (self.owner, self.b), (self.b, self.owner)):
            with self.subTest(screen=screen_last.username, fulltext=fulltext_last.username):
                task_id = self.team_of_two("fulltext")
                keys = self.first_keys(task_id, 2)
                self.settle(task_id, keys, self.ordered(screen_last, (self.owner, self.b)))
                self.settle(task_id, keys, self.ordered(fulltext_last, (self.owner, self.b)),
                            stage="fulltext")
                self.assert_settled(task_id, (self.owner, self.b), keys, stages=("screen", "fulltext"))
                self.invite(task_id, self.c)
                self.assertEqual(self.open(self.c, task_id).status_code, 200)
                self.assert_settled(task_id, (self.owner, self.b, self.c), keys,
                                    stages=("screen", "fulltext"))
                self.assert_refused(task_id, self.c, keys[:1], stage="screen")
                self.assert_refused(task_id, self.c, keys[:1], stage="fulltext")

    # ------------------------------------------------------------------
    # 4. 三个人筛完，邀请第四个人（最后一票是后期受邀的成员 / 是首位成员）
    # ------------------------------------------------------------------
    def _three_members_then_a_fourth(self, last):
        task_id = self.team_of_two("three")
        self.invite(task_id, self.c)
        self.assertEqual(self.open(self.c, task_id).status_code, 200)
        keys = self.first_keys(task_id, 2)
        self.settle(task_id, keys, self.ordered(last, (self.owner, self.b, self.c)))
        self.assert_settled(task_id, (self.owner, self.b, self.c), keys)
        self.invite(task_id, self.d)
        self.assertEqual(self.open(self.d, task_id).status_code, 200)
        self.assert_settled(task_id, (self.owner, self.b, self.c, self.d), keys)
        self.assert_refused(task_id, self.d, keys)
        return task_id

    @needs_new_way
    def test_records_the_later_member_finished_stay_settled_for_a_fourth_member(self):
        task_id = self._three_members_then_a_fourth(self.c)
        self.assertIn(self.c.user_id, self.active_registrations(task_id))

    @needs_new_way
    def test_records_the_first_member_finished_stay_settled_for_a_fourth_member(self):
        self._three_members_then_a_fourth(self.b)

    # ------------------------------------------------------------------
    # 5. 负责人独自筛过，邀请一位筛选员
    # ------------------------------------------------------------------
    @needs_two_voters
    def test_records_the_owner_screened_alone_are_to_screen_for_a_new_screener(self):
        task_id = self.owner_with_an_adjudicator("alone")
        keys = self.first_keys(task_id, 3)
        self.settle(task_id, keys, (self.owner,), decisions={keys[2]: "exclude"})
        self.assert_settled(task_id, (self.owner,), keys)
        self.assertEqual(self.seals_everywhere(task_id), [], "一个人的一致不写完成记录")
        # 独自筛的人接着投复筛：也不给初筛补写「观察记录」。
        self.assertEqual(self.vote(self.owner, task_id, keys[0], stage="fulltext").status_code, 200)
        self.assertEqual(self.seals_everywhere(task_id), [], "一个人的一致不写完成记录")
        self.invite(task_id, self.c)
        self.assertEqual(self.open(self.c, task_id).status_code, 200)
        self.assertEqual(self.seals_everywhere(task_id), [], "名单变化也不给一个人筛过的文献补写记录")
        self.assert_open(task_id, self.c, keys)
        self.assertEqual(self.votes_of(task_id, self.owner, keys),
                         {keys[0]: "include", keys[1]: "include", keys[2]: "exclude"},
                         "负责人投过的票还在")
        response = self.vote(self.c, task_id, keys[0])
        self.assertEqual(response.status_code, 200, response.text[:300])
        self.assert_settled(task_id, (self.owner, self.c), (keys[0],))
        self.assert_refused(task_id, self.c, (keys[0],))

    # ------------------------------------------------------------------
    # 6. 旧的「一个人的一致」记录不算数
    # ------------------------------------------------------------------
    @needs_two_voters
    @mock.patch.object(runtime_switches, "SETTLED_RULE_SETTING", False)
    def test_an_old_one_person_record_does_not_count_and_the_newcomer_can_still_vote(self):
        # 「三档设置」那一步起，这个开关开着的时候，两个人投成一致后，投票人自己库里的那张
        # 旧的一人记录自动作废、由两个人的记录顶替（build/tests/test_218_settled_rule.py 里钉）；
        # 这里钉的是开关关着时的老做法。
        task_id = self.owner_with_an_adjudicator("old-one-person")
        keys = self.first_keys(task_id, 3)
        with mock.patch.object(runtime_switches, "UNANIMOUS_NEEDS_TWO", False):
            self.settle(task_id, keys, (self.owner,))       # 规则关着时写出了一个人的记录
        lone = self.seals_everywhere(task_id)
        self.assertEqual(sorted(seal["key"] for seal in lone), sorted(keys))
        self.assertTrue(all(seal["required"] == [self.owner.user_id] for seal in lone), lone)

        self.invite(task_id, self.c)                        # 规则打开之后：这些文献对新人是要筛的
        self.assertEqual(self.open(self.c, task_id).status_code, 200)
        self.assert_open(task_id, self.c, keys)

        # 新人投了之后不出错：两个人一致，记录写进新人的库；负责人的旧记录不参与「打架」。
        self.assertEqual(self.vote(self.c, task_id, keys[0]).status_code, 200)
        self.assert_settled(task_id, (self.owner, self.c), (keys[0],))

        # 投最后一票的人自己的库里已经有那张旧记录：这次投票不失败，也不再写第二张。
        self.assertEqual(self.vote(self.c, task_id, keys[1], decision="exclude").status_code, 200)
        response = self.vote(self.owner, task_id, keys[1], decision="exclude")
        self.assertEqual(response.status_code, 200, response.text[:300])
        self.assert_settled(task_id, (self.owner, self.c), keys[:2])
        owner_library = f"{tasks_mod.slugify_screener(self.owner.username)}.db"
        held = [seal for seal in self.seals_everywhere(task_id)
                if seal["library"] == owner_library and seal["key"] == keys[1]]
        self.assertEqual([(seal["seal_id"], seal["required"]) for seal in held],
                         [(seal["seal_id"], seal["required"]) for seal in lone if seal["key"] == keys[1]])

        # 再来一个人：前两条仍是已完成（第二条由名单变化时的补写记进公共柜），第三条要筛。
        self.invite(task_id, self.d)
        self.assertEqual(self.open(self.d, task_id).status_code, 200)
        self.assert_settled(task_id, (self.owner, self.c, self.d), keys[:2])
        self.assert_refused(task_id, self.d, keys[:2])
        self.assert_open(task_id, self.d, keys[2:])
        self.assert_open(task_id, self.c, keys[2:])

    # ------------------------------------------------------------------
    # 7. 负责人自己的筛选参与关掉再打开，然后邀请第三个人
    # ------------------------------------------------------------------
    @needs_new_way
    def test_switching_the_owners_own_screening_off_and_on_keeps_records_settled(self):
        for last in (self.owner, self.b):
            with self.subTest(last=last.username):
                task_id = self.new_task("owner-switch")
                self.assertEqual(self.open(self.owner, task_id).status_code, 200)
                self.invite(task_id, self.b, owner_business="reconciler")
                self.assertEqual(self.open(self.b, task_id).status_code, 200)
                self.assertEqual(self.set_screening(task_id, self.owner, True).status_code, 200)
                keys = self.first_keys(task_id, 2)
                self.settle(task_id, keys, self.ordered(last, (self.owner, self.b)))
                self.assert_settled(task_id, (self.owner, self.b), keys)
                self.assertEqual(self.set_screening(task_id, self.owner, False).status_code, 200)
                self.assertEqual(self.set_screening(task_id, self.owner, True).status_code, 200)
                self.assert_settled(task_id, (self.owner, self.b), keys)
                self.invite(task_id, self.c)
                self.assertEqual(self.open(self.c, task_id).status_code, 200)
                self.assert_settled(task_id, (self.owner, self.b, self.c), keys)
                self.assert_refused(task_id, self.c, keys[:1])

    # ------------------------------------------------------------------
    # 8. 裁决过的文献（负责人裁决 / 另一位裁决员；初筛 / 复筛），邀请第三个人
    # ------------------------------------------------------------------
    @needs_new_way
    def test_adjudicated_records_stay_settled_for_a_new_member(self):
        for judge, stage in (("owner", "screen"), ("other", "screen"),
                             ("owner", "fulltext"), ("other", "fulltext")):
            with self.subTest(judge=judge, stage=stage):
                task_id = self.team_of_two("adjudicated")
                keys = self.first_keys(task_id, 3)
                if stage == "fulltext":
                    self.settle(task_id, keys, (self.owner, self.b))
                for key in keys[:2]:                       # 两条有分歧，等裁决
                    self.assertEqual(self.vote(self.owner, task_id, key, stage, "include").status_code, 200)
                    self.assertEqual(self.vote(self.b, task_id, key, stage, "exclude").status_code, 200)
                self.settle(task_id, (keys[2],), (self.b, self.owner), stage=stage)   # 一条全员一致
                if judge == "owner":
                    self.set_business_role(task_id, self.owner, "reconciler")
                    self.assertEqual(self.set_screening(task_id, self.owner, True).status_code, 200)
                    judge_who = self.owner
                else:
                    self.invite(task_id, self.d, role="reconciler", business="reconciler")
                    self.assertEqual(self.open(self.d, task_id).status_code, 200)
                    judge_who = self.d
                self.adjudicate(task_id, judge_who, stage, keys[:2])
                stages = ("screen",) if stage == "screen" else ("screen", "fulltext")
                self.assertEqual(sorted(seal["key"] for seal in self.seals_everywhere(task_id)
                                        if seal["kind"] == "adjudicated"), sorted(keys[:2]))
                self.assert_settled(task_id, (self.owner, self.b), keys, stages=stages)
                self.invite(task_id, self.c)
                self.assertEqual(self.open(self.c, task_id).status_code, 200)
                self.assert_settled(task_id, (self.owner, self.b, self.c), keys, stages=stages)
                self.assert_refused(task_id, self.c, (keys[0], keys[2]), stage=stage)

    # ------------------------------------------------------------------
    # 9. 移除一个投了最后一票的后期成员，再邀回来
    # ------------------------------------------------------------------
    @needs_new_way
    def test_removing_the_member_who_cast_the_last_vote_archives_the_record_and_it_stays_settled(self):
        task_id = self.team_of_two("removed")
        self.invite(task_id, self.c)
        self.assertEqual(self.open(self.c, task_id).status_code, 200)
        keys = self.first_keys(task_id, 2)
        self.settle(task_id, keys, self.ordered(self.c, (self.owner, self.b)))
        self.assertIn(self.c.user_id, self.active_registrations(task_id))

        removed = self.remove(task_id, self.c)
        self.assertTrue(removed["membership_committed"], removed)
        receipt = self.management_receipts(task_id)[-1]
        self.assertEqual(receipt["result"]["retirement_audit"]["library_state"], "archived")
        self.assertEqual(receipt["internal_evidence"]["archive_evidence"]["seal_count"], 2)
        self.assert_settled(task_id, (self.owner, self.b), keys)

        self.invite(task_id, self.c)                       # 邀回来
        self.assertEqual(self.open(self.c, task_id).status_code, 200)
        self.assert_settled(task_id, (self.owner, self.b, self.c), keys)
        self.assert_refused(task_id, self.c, keys)
        for stage, key in (("stage1", keys[0]), ("stage1", keys[1])):
            ids = {seal["seal_id"] for seal in self.seals_everywhere(task_id)
                   if (seal["stage"], seal["key"]) == (stage, key)}
            self.assertEqual(len(ids), 1, (stage, key))    # 公共柜里的归档副本和原件是同一张

    # ------------------------------------------------------------------
    # 10. 登记本身
    # ------------------------------------------------------------------
    @needs_new_way
    def test_libraries_are_registered_once_and_at_the_right_moment(self):
        task_id = self.new_task("registered")
        self.assertEqual(self.active_registrations(task_id), {self.owner.user_id},
                         "新建任务后来源清单上就有负责人")
        self.assertEqual(self.open(self.owner, task_id).status_code, 200)
        self.invite(task_id, self.b, owner_business="coder")    # 首位受邀的成员
        self.assertEqual(self.open(self.b, task_id).status_code, 200)
        self.invite(task_id, self.c)                            # 第二个受邀的成员
        self.assertEqual(self.open(self.c, task_id).status_code, 200)
        keys = self.first_keys(task_id, 4)
        self.assertNotIn(self.c.user_id, self.active_registrations(task_id))
        self.assertEqual(self.vote(self.c, task_id, keys[2]).status_code, 200)
        self.assertEqual(self.active_registrations(task_id), {self.owner.user_id, self.c.user_id})
        first = self.registrations_of(task_id, self.c.user_id)
        self.assertEqual(len(first), 1)
        self.assertEqual(self.vote(self.c, task_id, keys[3]).status_code, 200)   # 再投不重复登记
        self.assertEqual(self.registrations_of(task_id, self.c.user_id), first)
        self.assertEqual(self.vote(self.b, task_id, keys[2]).status_code, 200)
        self.assertEqual(self.active_registrations(task_id),
                         {self.owner.user_id, self.b.user_id, self.c.user_id})

    # ------------------------------------------------------------------
    # 11. 名单变化不给已经有记录的文献写第二张
    # ------------------------------------------------------------------
    @needs_new_way
    def test_roster_changes_never_write_a_second_record(self):
        task_id = self.team_of_two("no-second-record", records=5)
        keys = self.first_keys(task_id, 3)
        self.settle(task_id, keys[:2], (self.b, self.owner))     # 负责人投最后一票
        self.settle(task_id, keys[2:], (self.owner, self.b))     # 成员投最后一票
        before = self.seals_everywhere(task_id)
        self.assertEqual(len(before), 3)
        self.invite(task_id, self.c)
        self.assertEqual(self.open(self.c, task_id).status_code, 200)
        self.set_business_role(task_id, self.c, "reconciler")    # 离开应筛名单
        self.set_business_role(task_id, self.c, "coder")         # 回来
        self.invite(task_id, self.d)
        self.assertEqual(self.open(self.d, task_id).status_code, 200)
        self.assertEqual(self.seals_everywhere(task_id), before, "哪里都没有多出第二张")
        self.assert_settled(task_id, (self.owner, self.b, self.c, self.d), keys)
        self.assert_refused(task_id, self.d, keys)

    # ------------------------------------------------------------------
    # 12. 存量任务自愈
    # ------------------------------------------------------------------
    @needs_new_way
    def test_a_task_created_before_the_change_gets_the_owner_registered_by_the_next_roster_operation(self):
        with mock.patch.object(runtime_switches, "COMPLETION_RECORDS_FINDABLE", False):
            task_id = self.team_of_two("old-task")             # 老任务：清单上没有负责人
            keys = self.first_keys(task_id, 2)
            self.settle(task_id, keys, (self.b, self.owner))
        self.assertNotIn(self.owner.user_id, self.active_registrations(task_id))
        self.assert_settled(task_id, (self.owner, self.b), keys)
        self.set_business_role(task_id, self.b, "coder")       # 一次名单管理（角色其实没变）
        self.assertIn(self.owner.user_id, self.active_registrations(task_id))
        self.assert_settled(task_id, (self.owner, self.b), keys)
        self.invite(task_id, self.c)
        self.assertEqual(self.open(self.c, task_id).status_code, 200)
        self.assert_settled(task_id, (self.owner, self.b, self.c), keys)
        self.assert_refused(task_id, self.c, keys)

    # ------------------------------------------------------------------
    # 13. 先中招后修复
    # ------------------------------------------------------------------
    @needs_new_way
    def test_a_task_that_lived_through_the_problem_heals_when_the_newcomer_has_not_voted(self):
        with mock.patch.object(runtime_switches, "COMPLETION_RECORDS_FINDABLE", False):
            task_id = self.team_of_two("damaged-unvoted", records=5)
            keys = self.first_keys(task_id, 2)
            self.settle(task_id, keys, (self.b, self.owner))
            self.invite(task_id, self.c)
            self.assertEqual(self.open(self.c, task_id).status_code, 200)
            self.assert_open(task_id, self.c, keys)            # 中招：退回了待办
        self.set_business_role(task_id, self.b, "coder")       # 修复后的第一次名单管理
        self.assert_settled(task_id, (self.owner, self.b, self.c), keys)
        self.assert_refused(task_id, self.c, keys)

    @needs_new_way
    def test_a_library_whose_records_clash_with_visible_ones_is_not_registered_and_reported(self):
        with mock.patch.object(runtime_switches, "COMPLETION_RECORDS_FINDABLE", False):
            task_id = self.team_of_two("damaged-voted", records=5)
            keys = self.first_keys(task_id, 3)
            self.settle(task_id, keys[:2], (self.b, self.owner))
            self.invite(task_id, self.c)
            self.assertEqual(self.open(self.c, task_id).status_code, 200)
            self.settle(task_id, keys[:2], (self.c,))           # 新人已经重筛：同一条文献有了第二份
        # 新人再投一条别的文献：他的库这时登记（当时清单上还没有和它对不上的记录）。
        self.assertEqual(self.vote(self.c, task_id, keys[2]).status_code, 200)
        self.assertIn(self.c.user_id, self.active_registrations(task_id))
        # 负责人的库里那两份和新人库里的对不上：不登记，写进名单管理的结果。
        self.set_business_role(task_id, self.b, "coder")
        self.assertNotIn(self.owner.user_id, self.active_registrations(task_id))
        self.assertEqual(self.management_results(task_id)[-1].get("source_notes"),
                         [{"user_id": self.owner.user_id, "issue": "seal_collision",
                           "item_keys": sorted(keys[:2])}])
        self.assert_settled(task_id, (self.owner, self.b, self.c), keys[:2])
        self.assert_refused(task_id, self.c, keys[:2])

    @needs_new_way
    def test_a_member_write_does_not_register_a_library_whose_records_clash_with_visible_ones(self):
        with mock.patch.object(runtime_switches, "COMPLETION_RECORDS_FINDABLE", False):
            task_id = self.team_of_two("damaged-voted-first", records=5)
            keys = self.first_keys(task_id, 3)
            self.settle(task_id, keys[:2], (self.b, self.owner))
            self.invite(task_id, self.c)
            self.assertEqual(self.open(self.c, task_id).status_code, 200)
            self.settle(task_id, keys[:2], (self.c,))           # 新人已经重筛
        # 修复后先做了一次名单管理：负责人先登记，他的记录已经看得见。
        self.set_business_role(task_id, self.b, "coder")
        self.assertIn(self.owner.user_id, self.active_registrations(task_id))
        # 新人再投一条别的文献：他的库和看得见的对不上，不登记；投票本身照常成功。
        response = self.vote(self.c, task_id, keys[2])
        self.assertEqual(response.status_code, 200, response.text[:300])
        self.assertNotIn(self.c.user_id, self.active_registrations(task_id))
        self.assert_settled(task_id, (self.owner, self.b, self.c), keys[:2])
        self.assert_refused(task_id, self.c, keys[:2])

    # ------------------------------------------------------------------
    # 旧数据的「一个人的一致」记录在裁决那一侧：不让上游算「已定」，也不冒充「已裁决」
    # ------------------------------------------------------------------
    def _page_session(self, who, task_id, stage) -> dict:
        response = self.call(who, "GET",
                             f"/api/tasks/{task_id}/screening-arbitrations/session",
                             params={"stage": stage})
        self.assertEqual(response.status_code, 200, response.text[:300])
        return response.json()

    def page_arbitration(self, task_id, judge, stage, decisions, *, expect=200):
        """逐条裁决会话（页面在用的那套）：暂停开窗、逐条判、finish。

        ``decisions`` 形状 ``{zotero_key: (decision, reason)}``；返回 finish
        的回答。finally 恢复阶段模式（投票被暂停闸挡着，窗口只包住会话请求）。
        """
        self.paused_settings(task_id, "paused")
        try:
            opened = self._page_session(judge, task_id, stage)
            queue = [item["zotero_key"] for item in opened["items"]
                     if item["status"] == "pending"]
            self.assertEqual(sorted(queue), sorted(decisions),
                             (queue, sorted(decisions)))
            for key in sorted(decisions):
                decision, reason = decisions[key]
                decided = self.call(
                    judge, "POST",
                    f"/api/tasks/{task_id}/screening-arbitrations/session/item",
                    json_body={"stage": stage, "zotero_key": key,
                               "decision": decision, "reason": reason})
                self.assertEqual(decided.status_code, 200, decided.text[:300])
            finished = self.call(
                judge, "POST",
                f"/api/tasks/{task_id}/screening-arbitrations/session/finish",
                json_body={"stage": stage})
            self.assertEqual(finished.status_code, expect, finished.text[:400])
            return finished
        finally:
            self.paused_settings(task_id, "all")

    def _collab_seals_of(self, task_id) -> list[dict]:
        return [seal for seal in self.seals_everywhere(task_id)
                if seal["library"] == "collaboration.db"]

    @needs_two_voters
    def test_an_old_one_person_record_does_not_make_the_stage_above_ready_for_adjudication(self):
        task_id = self.owner_with_an_adjudicator("stage-above")      # 负责人一个人筛，b 是裁决员
        key = self.first_keys(task_id, 1)[0]
        with mock.patch.object(runtime_switches, "UNANIMOUS_NEEDS_TWO", False):
            self.settle(task_id, (key,), (self.owner,))               # 规则关着时：一个人的一致算数
            self.invite(task_id, self.c)
            self.assertEqual(self.open(self.c, task_id).status_code, 200)
            self.assertEqual(self.vote(self.owner, task_id, key, "fulltext", "include").status_code, 200)
            self.assertEqual(self.vote(self.c, task_id, key, "fulltext", "exclude").status_code, 200)
        # 规则打开之后初筛对 c 是要筛的；初筛没定下来之前，复筛的分歧裁了也
        # 不生效：逐条会话里判完、finish 把它记进「暂未生效」（upstream_pending），
        # 不写任何完成公章。
        finished = self.page_arbitration(task_id, self.b, "stage2",
                                         {key: ("include", "")})
        workflow = finished.json()["workflow"]
        self.assertEqual(workflow["pending"], {key: "upstream_pending"})
        self.assertEqual(workflow["sealed"], [])
        # 没有为这次裁决写公章：哪个库里都没有「已裁决」的完成记录。
        self.assertEqual([seal for seal in self.seals_everywhere(task_id)
                          if seal["kind"] == "adjudicated"], [])
        self.assertEqual(self.vote(self.c, task_id, key, decision="include").status_code, 200)   # c 补筛初筛，意见一致
        # 初筛定下来了：再打开裁决页，归档过的裁决补签生效。
        self.paused_settings(task_id, "paused")
        try:
            reopened = self._page_session(self.b, task_id, "stage2")
        finally:
            self.paused_settings(task_id, "all")
        self.assertEqual(reopened["workflow"]["sealed"], [key])
        self.assertEqual([(seal["library"], seal["key"]) for seal in self.seals_everywhere(task_id)
                          if seal["kind"] == "adjudicated"],
                         [("collaboration.db", key)])

    @needs_two_voters
    @mock.patch.object(runtime_switches, "SETTLED_RULE_SETTING", False)
    def test_an_old_one_person_record_in_the_common_store_is_not_mistaken_for_an_adjudicated_one(self):
        # 「三档设置」那一步起，这个开关开着的时候，裁决生效会让公共柜里这张旧记录作废、
        # 不再 409（build/tests/test_218_settled_rule.py 里钉）；这里钉的是开关关着时的老做法。
        task_id = self.new_task("common-store")
        self.assertEqual(self.open(self.owner, task_id).status_code, 200)
        self.invite(task_id, self.b, owner_business="reconciler")     # b 一个人筛，负责人是裁决员
        key = self.first_keys(task_id, 1)[0]
        with mock.patch.object(runtime_switches, "UNANIMOUS_NEEDS_TWO", False):
            self.settle(task_id, (key,), (self.b,))                   # b 的库里有了一个人的记录
        self.invite(task_id, self.c)
        self.assertEqual(self.open(self.c, task_id).status_code, 200)
        self.assertEqual(self.vote(self.c, task_id, key, decision="exclude").status_code, 200)
        self.remove(task_id, self.b)                                  # b 被移除：那张记录归档进公共柜
        archived = [seal for seal in self.seals_everywhere(task_id) if seal["library"] == "collaboration.db"]
        self.assertEqual([(seal["key"], seal["required"]) for seal in archived], [(key, [self.b.user_id])])
        self.invite(task_id, self.d)
        self.assertEqual(self.open(self.d, task_id).status_code, 200)
        self.assertEqual(self.vote(self.d, task_id, key).status_code, 200)   # c 排除、d 纳入：有分歧
        # 这条文献没有被当成「已经裁决」：裁决员能裁决它；真要生效时公共柜那张
        # 旧记录让写入被拒，如实报在补签报告里（不静默当作已生效），不写公章。
        finished = self.page_arbitration(task_id, self.owner, "stage1",
                                         {key: ("include", "Settled records test")})
        workflow = finished.json()["workflow"]
        self.assertEqual(workflow["error"], "team_terminal_seal_conflict")
        self.assertEqual(workflow["pending"], {key: "not_sealed"})
        self.assertEqual(workflow["sealed"], [])
        self.assertEqual([(seal["key"], seal["kind"])
                          for seal in self._collab_seals_of(task_id)],
                         [(key, "unanimous")])

    # ------------------------------------------------------------------
    # 14. 桌面模式：靠「裁决员参与开关」改名单
    # ------------------------------------------------------------------
    @needs_two_voters
    def test_on_the_desktop_the_participation_switch_reopens_records_the_owner_screened_alone(self):
        task_id = self.owner_with_an_adjudicator("desktop-alone")
        keys = self.first_keys(task_id, 2)
        self.settle(task_id, keys, (self.owner,))
        with self._mode("desktop"):
            response = self.set_screening(task_id, self.b, True)
            self.assertEqual(response.status_code, 200, response.text)
            self.assert_open(task_id, self.b, keys)
        self.assertEqual(self.vote(self.b, task_id, keys[0]).status_code, 200)

    @needs_new_way
    def test_on_the_desktop_the_participation_switch_keeps_records_the_first_member_finished(self):
        task_id = self.owner_with_an_adjudicator("desktop-member", coders=(self.c,))
        keys = self.first_keys(task_id, 2)
        self.settle(task_id, keys, (self.owner, self.c))       # 首位成员投最后一票
        with self._mode("desktop"):
            response = self.set_screening(task_id, self.b, True)
            self.assertEqual(response.status_code, 200, response.text)
            self.assert_settled(task_id, (self.owner, self.c, self.b), keys)
        self.assert_refused(task_id, self.b, keys[:1])

    # ------------------------------------------------------------------
    # 15. 开关关掉时走原来的做法（这两种环境里都照跑）
    # ------------------------------------------------------------------
    def test_with_the_switch_off_the_owner_casting_the_last_vote_is_not_protected(self):
        with mock.patch.object(runtime_switches, "COMPLETION_RECORDS_FINDABLE", False):
            task_id = self.team_of_two("switch-off")
            keys = self.first_keys(task_id, 2)
            self.settle(task_id, keys, (self.b, self.owner))
            self.assert_settled(task_id, (self.owner, self.b), keys)
            self.assertNotIn(self.owner.user_id, self.active_registrations(task_id))
            self.invite(task_id, self.c)
            self.assertEqual(self.open(self.c, task_id).status_code, 200)
            self.assert_open(task_id, self.c, keys)            # 原来的做法：退回待办
            self.assertEqual(self.vote(self.c, task_id, keys[0]).status_code, 200)

    def test_with_the_rule_off_one_persons_agreement_settles_the_record(self):
        with mock.patch.object(runtime_switches, "UNANIMOUS_NEEDS_TWO", False), \
                mock.patch.object(runtime_switches, "COMPLETION_RECORDS_FINDABLE", True):
            task_id = self.owner_with_an_adjudicator("one-person-counts")
            keys = self.first_keys(task_id, 2)
            self.settle(task_id, keys, (self.owner,))
            self.assertEqual([seal["required"] for seal in self.seals_everywhere(task_id)],
                             [[self.owner.user_id]] * 2, "一个人的一致：写了完成记录")
            self.invite(task_id, self.c)
            self.assertEqual(self.open(self.c, task_id).status_code, 200)
            self.assert_settled(task_id, (self.owner, self.c), keys)
            self.assert_refused(task_id, self.c, keys)


# ---------------------------------------------------------------------------
# 读取计划：一个人的一致记录当作「没有这份记录」
# ---------------------------------------------------------------------------
INSTANCE = "instance-of-a-synthetic-task"
TASK_ID = "task-settled-plan"
SEALED_AT = "2026-12-01T09:00:00.000Z"
OWNER_LIBRARY = "1a" * 16
LIB = {2: "22" * 16, 3: "33" * 16}
KEYS = tuple(f"K{index}" for index in range(40))

#: 成员库身份头（coscreen.team_vote_ledger 里那张表的格式 2）。
META_DDL = (
    "CREATE TABLE team_vote_revision_meta (\n"
    "  singleton INTEGER PRIMARY KEY CHECK(singleton=1),\n"
    "  format_version INTEGER NOT NULL CHECK(format_version=2),\n"
    "  library_id TEXT NOT NULL CHECK(length(library_id)=32),\n"
    "  seeded_stage1 INTEGER NOT NULL CHECK(typeof(seeded_stage1)='integer' AND seeded_stage1>=0),\n"
    "  seeded_stage2 INTEGER NOT NULL CHECK(typeof(seeded_stage2)='integer' AND seeded_stage2>=0),\n"
    "  advances INTEGER NOT NULL CHECK(typeof(advances)='integer' AND advances>=0) DEFAULT 0\n"
    ")"
)


def _participant(uid, name, role, *, owner=False):
    required = role == "coder"
    return {"uid": uid, "username": name, "role": role, "is_owner": owner,
            "screening_enabled": None if role == "coder" else False,
            "required_screener": required, "source": "fixture", "config": "ok"}


#: 只有 alice 一个人应筛时的名单；alice 和 bob 都应筛时的名单。
ONE_PERSON = (_participant(1, "owner", "reconciler", owner=True), _participant(2, "alice", "coder"),
              _participant(3, "bob", "reconciler"))
TWO_PEOPLE = (_participant(1, "owner", "reconciler", owner=True), _participant(2, "alice", "coder"),
              _participant(3, "bob", "coder"))


def seal_payload(*, stage, key, decision, roster):
    """一条合法的观察记录；当时有几个应筛人由 ``roster`` 决定。"""
    required = [entry["uid"] for entry in roster if entry["required_screener"]]
    bindings = [{"source_user_id": uid, "registration_id": "registration-%d" % uid,
                 "generation": 1, "source_library_id": "%032x" % uid}
                for uid in sorted(set(required) | {1})]

    def opinion(uid):
        source_row = {"tags": "", "screened_at": "2026-12-01 03:04:05", "updated_at": None}
        return {"uid": uid, "decision": decision, "exclusion_reason": "", "notes": "",
                "library_id": "%032x" % uid, "revision": 1, "source_row": source_row,
                "opinion_sha256": facts.sha256({"decision": decision, "exclusion_reason": "",
                                                "notes": ""}),
                "source_row_sha256": facts.sha256(source_row)}

    return {
        "schema": facts.OBSERVATION_PAYLOAD_SCHEMA,
        "task": {"task_id": TASK_ID, "task_instance_id": INSTANCE, "owner_user_id": 1,
                 "owner_username": "owner", "owner_library_id": OWNER_LIBRARY},
        "stage": stage, "item_key": key, "round_id": None,
        "kind": "unanimous", "trigger": "current_observation",
        "final_decision": decision, "roster": [dict(entry) for entry in roster],
        "required_uids": required, "opinions": [opinion(uid) for uid in required],
        "arbitration": None,
        "protocol": {"source_registration_id": "registration-1", "roster_revision": 1},
        "source_request": {"operation": "completion_observe",
                           "request_id": "request-%s-%s" % (stage, key), "request_sha256": "b" * 64},
        "sealed_at": SEALED_AT,
        "observation": {"host_operation": "completion_observe", "host_stage": "fulltext",
                        "host_item_keys": [key], "observed_by_user_id": 1,
                        "basis": "current_snapshot"},
        "source_bindings": bindings,
    }


def borrowed(path):
    conn = sqlite3.connect(str(path), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("BEGIN")
    return conn


def release(conn):
    try:
        if conn.in_transaction:
            conn.rollback()
    except sqlite3.Error:
        pass
    conn.close()


def add_seals(path, seals):
    """用产品自己的写入函数往库里写记录；每一项是 (阶段, 键, 结论, 当时名单)。"""
    conn = borrowed(path)
    conn.execute("ROLLBACK")
    conn.execute("BEGIN IMMEDIATE")
    try:
        for stage, key, decision, roster in seals:
            facts.append_seal_on(conn, seal_payload(stage=stage, key=key, decision=decision,
                                                    roster=roster), origin="collab")
        conn.commit()
    finally:
        release(conn)


@contextmanager
def switches(*, bulk, once, two_voters):
    with mock.patch.object(runtime_switches, "SEAL_READS_IN_BULK", bulk), \
            mock.patch.object(runtime_switches, "SEAL_LAYOUT_CHECK_ONCE", once), \
            mock.patch.object(runtime_switches, "UNANIMOUS_NEEDS_TWO", two_voters):
        yield


#: 逐条读 / 整段读 × 结构核对每次做 / 一段里只做一次。
MODES = ((False, False), (True, False), (False, True), (True, True))


class OnePersonRecordReadPlanTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="rf_settled_plan_")
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)

    def build(self):
        """公共柜加两间成员库。公共柜：K0 一个人的记录、K1 两个人的记录、K2 一个人的排除；
        alice 的库：K0 两个人的记录、K1 一个人的记录、K3 一个人的排除；bob 的库：K3 一个人的纳入。"""
        task_dir = self.folder / "task"
        task_dir.mkdir()
        collab = task_dir / "collaboration.db"
        sqlite3.connect(str(collab)).close()
        registry.prepare_team_terminal_registry(collab)
        facts.prepare_team_terminal_facts(collab)
        writer = borrowed(collab)
        writer.execute("ROLLBACK")
        writer.execute("BEGIN IMMEDIATE")
        try:
            registry.register_protocol_on(writer, task_id=TASK_ID, task_instance_id=INSTANCE,
                                          owner_user_id=1, owner_library_id=OWNER_LIBRARY,
                                          creation_path="trusted_new_task")
            for uid in (2, 3):
                member = task_dir / f"member-{uid}.db"
                with closing(sqlite3.connect(str(member))) as conn, conn:
                    conn.execute(META_DDL)
                    conn.execute("INSERT INTO team_vote_revision_meta (singleton, format_version,"
                                 " library_id, seeded_stage1, seeded_stage2, advances)"
                                 " VALUES (1, 2, ?, 0, 0, 0)", (LIB[uid],))
                facts.prepare_team_terminal_facts(member)
                registry.register_source_on(
                    writer, task_instance_id=INSTANCE, source_user_id=uid,
                    source_library_id=LIB[uid],
                    source_path_identity=lifecycle.make_source_identity(
                        task_dir=task_dir, source_path=member, source_user_id=uid,
                        source_library_id=LIB[uid]),
                    registration_id=f"registration-source-{uid}")
            writer.commit()
        finally:
            release(writer)
        stage = "stage1"
        add_seals(collab, [(stage, "K0", "include", ONE_PERSON),
                           (stage, "K1", "include", TWO_PEOPLE),
                           (stage, "K2", "exclude", ONE_PERSON)])
        add_seals(task_dir / "member-2.db", [(stage, "K0", "include", TWO_PEOPLE),
                                             (stage, "K1", "include", ONE_PERSON),
                                             (stage, "K3", "exclude", ONE_PERSON)])
        add_seals(task_dir / "member-3.db", [(stage, "K3", "include", ONE_PERSON)])
        return task_dir, collab

    def plan(self, task_dir, collab):
        ctx = SimpleNamespace(info=SimpleNamespace(task_id=TASK_ID, dir=task_dir))
        conn = borrowed(collab)
        try:
            return team_keyed_inputs.build_keyed_read_plan(
                ctx, collab_conn=conn,
                operation=TeamOperation(name="work_items_read", stage="fulltext"),
                item_keys=KEYS)
        finally:
            release(conn)

    def test_a_one_person_record_counts_as_no_record_in_every_read_mode(self):
        task_dir, collab = self.build()
        plans = []
        for bulk, once in MODES:
            with self.subTest(bulk=bulk, once=once), switches(bulk=bulk, once=once, two_voters=True):
                plans.append(self.plan(task_dir, collab))
        for other in plans[1:]:
            self.assertEqual(other, plans[0])
        plan = plans[0]
        self.assertEqual(plan.issues, {}, "一个人的一致记录不参与「记录打架」")
        alice = task_dir / "member-2.db"
        self.assertEqual(plan.witnesses[("stage1", "K0")].source_path, alice.resolve())   # 公共柜里那个人的记录不算，alice 的算
        self.assertIsNone(plan.witnesses[("stage1", "K1")].source_path)        # alice 的一个人的记录不算，公共柜的算
        for key in ("K2", "K3"):                                              # 只有一个人的记录：当作没有
            self.assertNotIn(("stage1", key), plan.witnesses)
        self.assertIn("K2", plan.live_dependencies[(2, "stage2")])            # 一个人的排除不剪掉复筛
        self.assertIn("K3", plan.live_dependencies[(3, "stage1")])

    def test_with_the_rule_off_the_old_records_count_again(self):
        task_dir, collab = self.build()
        plans = []
        for bulk, once in MODES:
            with self.subTest(bulk=bulk, once=once), switches(bulk=bulk, once=once, two_voters=False):
                plans.append(self.plan(task_dir, collab))
        for other in plans[1:]:
            self.assertEqual(other, plans[0])
        plan = plans[0]
        self.assertEqual(sorted(key for _stage, key in plan.issues), ["K0", "K1", "K3"])
        self.assertTrue(all(issue.reason == "conflicting_seals" for issue in plan.issues.values()))
        self.assertIn(("stage1", "K2"), plan.witnesses)
        self.assertNotIn("K2", plan.live_dependencies.get((2, "stage2"), ()))


if __name__ == "__main__":
    unittest.main()
