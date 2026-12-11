# -*- coding: utf-8 -*-
"""「记录打架」的批量处理：负责人先看清点、确认之后再处理（服务器这一头）。

同一条文献（同一阶段）出现两份都算数、互相矛盾的完成记录（记录编号不同）时，这条
文献对所有人既不算完成、也不能操作；一份所在的库没登记时暂时没事，那间库也一直
登记不上。这里走真实接口把几种打架造出来（照 test_218_settled_records.py 里
「先出问题后修复」的造法），钉住：

- 清点（只读）：一条文献一行，两份记录各在哪、在不在册、哪一种、结论、时间、
  应筛人数或裁决人；分「现在就卡 / 暂时没事」；裁决对一致给「以裁决为准」的建议，
  两份都是裁决或都是一致不给建议；版本号是这批记录的指纹；
  内容相同的归档副本（同一个编号）不算打架；按档位不够数的记录不出现；
  清点前后每个库文件一个字节没变；
- 处理：按清点的版本号提交保留哪份和一句理由；被作废的那份留痕（全文进回执）、
  不再算数；保留的那份让文献恢复成完成 / 只读；版本号过期 409、什么都没改；
  清点之外的文献、不保留任何一份、理由为空 → 400；非负责人 403；
- 原来因为「记录打架」登记不上的库，处理完之后由下一次名单管理按正常路子登记上；
- 开关关掉：两个接口都回 404。
"""
from __future__ import annotations

import gc
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import unittest
import uuid
from contextlib import closing, contextmanager
from copy import deepcopy
from pathlib import Path
from unittest import mock

fixture = tempfile.TemporaryDirectory(prefix="rf_record_conflicts_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import runtime_switches  # noqa: E402
from coscreen import task_collaboration, tasks as tasks_mod  # noqa: E402
from coscreen.team_terminal_facts import append_seal_on  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import app, DATA_DIR  # noqa: E402

PASSWORD = "Record-Conflicts-2026"
#: 「记录打架」工具的开关；关着时接口回 404，靠它的用例跳过。
TOOL_ON = runtime_switches.RECORD_CONFLICTS_SETTING

ROUTE = "/api/tasks/{task_id}/collaboration/repair/record-conflicts"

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


def ris(count: int) -> bytes:
    lines = []
    for index in range(1, count + 1):
        lines += ["TY  - JOUR", f"ID  - SR{index:02d}",
                  f"TI  - {_TITLES[(index - 1) % len(_TITLES)]}",
                  "AU  - Conflicts, Author", f"PY  - 202{index % 10}",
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


def file_hashes(task_dir: Path) -> dict[str, str]:
    """任务目录里每个库文件的字节摘要（含伴生文件），清点前后要比对。"""
    out: dict[str, str] = {}
    for path in sorted(task_dir.glob("*.db*")):
        if path.is_file():
            out[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


class Actor:
    def __init__(self, user):
        self.user_id = user["id"]
        self.username = user["username"]
        self.token = auth_mod.create_access_token(user["id"], user["username"])


class RecordConflictsTests(unittest.TestCase):
    """走真实接口：清点只读、确认之后作废留痕、库接着正常登记。"""

    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.owner, cls.b, cls.c, cls.d = (
            Actor(auth_mod.create_user(name, PASSWORD))
            for name in ("conflictonwer", "conflictb", "conflictc", "conflictd"))

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()
        fixture.cleanup()

    @contextmanager
    def findable(self, value):
        saved = runtime_switches.COMPLETION_RECORDS_FINDABLE
        runtime_switches.COMPLETION_RECORDS_FINDABLE = value
        try:
            yield
        finally:
            runtime_switches.COMPLETION_RECORDS_FINDABLE = saved

    # -- 页面上的动作，一个方法一个 ------------------------------------------
    def call(self, who, method, path, *, json_body=None, params=None, files=None):
        headers = {}
        if who is not None:
            headers["Authorization"] = "Bearer " + who.token
        if method.upper() != "GET":
            headers["X-Request-ID"] = str(uuid.uuid4())
        return self.client.request(method, path, json=json_body, params=params,
                                   files=files, headers=headers)

    def new_task(self, label, records=6) -> str:
        name = f"conflicts-{label}-{uuid.uuid4().hex[:6]}"
        response = self.call(self.owner, "POST", "/api/tasks",
                             json_body={"name": name, "description": "record conflicts"})
        self.assertEqual(response.status_code, 201, response.text)
        task_id = response.json()["task_id"]
        imported = self.call(self.owner, "POST", f"/api/tasks/{task_id}/import",
                             files={"file": (name + ".ris", ris(records), "text/plain")})
        self.assertEqual(imported.status_code, 200, imported.text)
        return task_id

    def open(self, who, task_id):
        listed = self.call(who, "GET", "/api/tasks", params={"include_archived": "true"})
        self.assertEqual(listed.status_code, 200, listed.text)
        return self.call(who, "GET", f"/api/tasks/{task_id}/team-progress")

    def set_business_role(self, task_id, member, role):
        response = self.call(self.owner, "PUT",
                             f"/api/tasks/{task_id}/collaboration/business-role/{member.user_id}",
                             json_body={"business_role": role})
        self.assertEqual(response.status_code, 200, response.text)
        return response

    def invite(self, task_id, member, *, role="coder", business="coder",
               owner_business=None):
        response = self.call(self.owner, "POST", f"/api/tasks/{task_id}/collaboration/invite",
                             json_body={"username": member.username, "role": role})
        self.assertEqual(response.status_code, 201, response.text)
        if owner_business is not None:
            self.set_business_role(task_id, self.owner, owner_business)
        self.set_business_role(task_id, member, business)
        return response.json()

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

    def set_screening(self, task_id, member, enabled):
        return self.call(self.owner, "PUT",
                         f"/api/tasks/{task_id}/collaboration/members/{member.user_id}/screening",
                         json_body={"screening_enabled": enabled})

    def set_rule(self, task_id, rule):
        response = self.call(self.owner, "PUT",
                             f"/api/tasks/{task_id}/collaboration/settled-rule",
                             json_body={"settled_rule": rule})
        self.assertEqual(response.status_code, 200, response.text)
        return response

    def queue(self, who, task_id, stage) -> dict:
        opened = self.call(who, "GET", f"/api/tasks/{task_id}/workflow-settings")
        self.assertEqual(opened.status_code, 200, opened.text)
        response = self.call(who, "GET", f"/api/tasks/{task_id}/work-queue/{stage}",
                             params={"order": "import"})
        self.assertEqual(response.status_code, 200, (who.username, stage, response.text[:300]))
        body = response.json()
        return {"policy_version": body["policy_version"],
                "items": {item["key"]: item for item in body["queue"]}}

    def vote(self, who, task_id, key, stage="screen", decision="include", reason=None):
        policy = self.queue(who, task_id, stage)["policy_version"]
        route = "decisions" if stage == "screen" else "stage2/decisions"
        if reason is None:
            reason = "Not relevant" if decision == "exclude" else ""
        return self.call(who, "POST", f"/api/tasks/{task_id}/{route}",
                         json_body={"zotero_key": key, "decision": decision,
                                    "reason": reason,
                                    "expected_policy_version": policy})

    def settle(self, task_id, keys, voters, stage="screen", decisions=None):
        decisions = decisions or {}
        for key in keys:
            for who in voters:
                response = self.vote(who, task_id, key, stage, decisions.get(key, "include"))
                self.assertEqual(response.status_code, 200,
                                 (who.username, stage, key, response.text[:300]))

    def ordered(self, last, people):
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

    def adjudicate(self, task_id, judge, stage, keys, decision="exclude"):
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
                                                      "rationale": "Record conflicts test"}
                                                     for key in keys],
                                     "votes_seen": votes_seen})
        self.assertEqual(saved.status_code, 201, saved.text[:400])
        self.paused_settings(task_id, "all")

    # -- 清点 / 处理的调用 ----------------------------------------------------
    def stocktake(self, who, task_id):
        return self.call(who, "GET", ROUTE.format(task_id=task_id))

    def resolve(self, who, task_id, *, version, reason="Because it is right",
                decisions):
        return self.call(who, "POST", ROUTE.format(task_id=task_id),
                         json_body={"version": version, "reason": reason,
                                    "decisions": decisions})

    # -- 断言用的尺子 ---------------------------------------------------------
    def assert_settled(self, task_id, people, keys, stage="screen"):
        for person in people:
            items = self.queue(person, task_id, stage)["items"]
            for key in keys:
                self.assertIn(key, items, (person.username, key))
                self.assertTrue(items[key]["completed"], (person.username, key, items[key]))
                self.assertEqual(items[key]["reason"], "stage_completed_read_only",
                                 (person.username, key, items[key]))

    def assert_conflicting(self, task_id, people, keys, stage="screen"):
        for person in people:
            items = self.queue(person, task_id, stage)["items"]
            for key in keys:
                self.assertEqual(items[key]["reason"], "conflicting_seals",
                                 (person.username, key, items[key]))

    # -- 取证（只读） ---------------------------------------------------------
    def task_dir(self, task_id) -> Path:
        return tasks_mod.find_task(task_id, DATA_DIR).dir

    def collab(self, task_id) -> Path:
        return task_collaboration.shared_store_path(self.task_dir(task_id))

    def seals_everywhere(self, task_id) -> list[dict]:
        out = []
        for path in sorted(self.task_dir(task_id).glob("*.db*")):
            if path.name.endswith(("-wal", "-shm", "-journal")):
                continue
            for row in rows_of(path, "team_terminal_seals"):
                payload = json.loads(row["payload_json"])
                out.append({"library": path.name, "seal_id": row["seal_id"],
                            "origin": row["origin"], "archived_at": row["archived_at"],
                            "stage": payload["stage"], "key": payload["item_key"],
                            "kind": payload["kind"], "final": payload["final_decision"],
                            "required": sorted(payload["required_uids"])})
        return out

    def active_registrations(self, task_id) -> set[int]:
        return {row["source_user_id"] for row in rows_of(self.collab(task_id), "team_source_registry")
                if row["status"] == "active"}

    def receipts(self, task_id, operation) -> list[dict]:
        path = self.collab(task_id)
        if not path.is_file():
            return []
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            saved = [json.loads(row[0]) for row in conn.execute(
                "SELECT payload_json FROM team_flow_receipts WHERE origin='collab' ORDER BY rowid")]
        return [receipt for receipt in saved if receipt.get("operation") == operation]

    def lib_of(self, task_id, who) -> Path:
        return (self.task_dir(task_id)
                / f"{tasks_mod.slugify_screener(who.username)}.db")

    # ======================================================================
    # 一致对一致（最松档下两份一人记录都算数）：清点、建议、处理、登记回补
    # ======================================================================
    def _agreement_vs_agreement(self, label):
        """两间已登记的个人库里各有一份不同的记录；拨到最松档后都算数。

        「一个人的一致也算定下来」的总闸关着的年代里，负责人一个人（另一位是
        裁决员、不筛）投了一条文献 → 他库里有一人记录。总闸打开、换了默认档之后
        新成员 c 受邀，把同一条文献**同意地**补筛一遍 → c 的库里有了应筛人更全的
        另一份。拨到「连一个人筛过的也算」，两份都算数 → 现在就卡。
        """
        task_id = self.new_task(label)
        self.assertEqual(self.open(self.owner, task_id).status_code, 200)
        self.invite(task_id, self.b, role="reconciler", business="reconciler",
                    owner_business="coder")
        keys = self.first_keys(task_id, 4)
        with mock.patch.object(runtime_switches, "UNANIMOUS_NEEDS_TWO", False):
            self.assertEqual(self.vote(self.owner, task_id, keys[0]).status_code, 200)
        self.invite(task_id, self.c, owner_business=None)
        self.assertEqual(self.open(self.c, task_id).status_code, 200)
        self.assertEqual(self.vote(self.c, task_id, keys[0]).status_code, 200)  # c 的库这时登记
        # 默认档下，一人记录不够数：清点里不出现（自动作废/待筛那套规矩管）。
        stock = self.stocktake(self.owner, task_id)
        self.assertEqual(stock.status_code, 200, stock.text)
        self.assertEqual([row["item_key"] for row in stock.json()["items"]], [])
        self.set_rule(task_id, "any_screener")     # 最松档：两份都算数
        return task_id, keys

    @unittest.skipUnless(TOOL_ON, "记录打架的开关关着")
    def test_agreement_vs_agreement_is_listed_and_keeping_one_restores_the_task(self):
        task_id, keys = self._agreement_vs_agreement("uni-uni")
        stock = self.stocktake(self.owner, task_id)
        self.assertEqual(stock.status_code, 200, stock.text)
        body = stock.json()
        self.assertEqual([row["item_key"] for row in body["items"]], [keys[0]])
        row = body["items"][0]
        self.assertEqual(row["class"], "stuck_now")
        self.assertIsNone(row["advice"])                       # 都是一致：负责人必须选
        self.assertTrue(row["title"], row)                     # 题名、年份、键都带上
        self.assertTrue(row["year"], row)
        self.assertEqual(len(row["records"]), 2)
        for record in row["records"]:
            self.assertEqual(record["kind"], "unanimous")
            self.assertEqual(len(record["holders"]), 1)
            self.assertTrue(record["holders"][0]["registered"])
        self.assertEqual(sorted(len(record["required"]) for record in row["records"]),
                         [1, 2])                       # 一份一人记录、一份两人记录
        self.assertNotEqual(row["records"][0]["seal_id"], row["records"][1]["seal_id"])
        self.assertIn("version", body)

        # 清点是只读的：前后每个库文件一个字节没变。
        before = file_hashes(self.task_dir(task_id))
        self.assertEqual(self.stocktake(self.owner, task_id).status_code, 200)
        self.assertEqual(file_hashes(self.task_dir(task_id)), before)

        # 队列的症状按档位说话：最松档下「同意人多的那份说了算」，这条文献显示成
        # 已完成（按 c 那份），不是 conflicting_seals——清点仍把它列出来给负责人清。
        items = self.queue(self.owner, task_id, "screen")["items"]
        self.assertEqual(items[keys[0]]["reason"], "stage_completed_read_only")

        keep = row["records"][0]["seal_id"]
        voided = row["records"][1]["seal_id"]
        voided_final = row["records"][1]["final_decision"]
        held_by = row["records"][1]["holders"][0]["library"]
        response = self.resolve(self.owner, task_id, version=body["version"],
                                decisions=[{"stage": row["stage"], "item_key": row["item_key"],
                                            "keep": keep}])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["outcome"], "committed")
        # 被作废的那份从它的库里退场，原库换上保留那份的归档副本（同一个编号）。
        seals = self.seals_everywhere(task_id)
        remaining = {seal["seal_id"] for seal in seals
                     if (seal["stage"], seal["key"]) == ("stage1", row["item_key"])}
        self.assertEqual(remaining, {keep})
        copy = [seal for seal in seals
                if seal["library"] == held_by + ".db"
                and (seal["stage"], seal["key"]) == ("stage1", row["item_key"])]
        self.assertEqual(copy[0]["seal_id"], keep)
        self.assertEqual(copy[0]["origin"], "actor_archive")
        self.assertTrue(copy[0]["archived_at"])
        # 留痕：回执里带着被作废那份的全文和这次处理的理由。
        done = self.receipts(task_id, "team_management:record_conflicts")
        self.assertEqual(len(done), 1)
        evidence = done[-1]["internal_evidence"]["voided_seals"]
        self.assertEqual([item["seal_id"] for item in evidence], [voided])
        self.assertEqual(evidence[0]["payload"]["final_decision"], voided_final)
        self.assertEqual(evidence[0]["reason"], "Because it is right")
        self.assertEqual(evidence[0]["replaced_by"], keep)
        # 保留的那份让文献恢复成完成 / 只读。
        self.assert_settled(task_id, (self.owner, self.b, self.c), keys[:1])
        # 存储层的规矩：已经退场的那份再动作废一次，拒绝。
        from coscreen.team_terminal_facts import (
            TerminalFactsPayloadInvalid,
            prepare_team_terminal_facts,  # noqa: F401 - 连接契约要求已备好的库
            read_seal_on,
            void_seal_on,
        )
        with closing(sqlite3.connect(str(self.task_dir(task_id) / (held_by + ".db")),
                                     timeout=15.0)) as writer:
            writer.row_factory = sqlite3.Row
            writer.execute("BEGIN IMMEDIATE")
            current = read_seal_on(writer, task_instance_id=self._instance(task_id),
                                   stage=row["stage"], item_key=row["item_key"])
            with self.assertRaises(TerminalFactsPayloadInvalid):
                void_seal_on(writer, voided, current)
            writer.rollback()
        return task_id, keys, body["version"], row

    def _instance(self, task_id) -> str:
        from coscreen import team_terminal_registry as registry

        with closing(sqlite3.connect(
                self.collab(task_id).resolve().as_uri() + "?mode=ro", uri=True)) as reader:
            reader.row_factory = sqlite3.Row
            reader.execute("BEGIN")
            protocol = registry.read_protocol_for_task_on(reader, task_id=task_id)
            return protocol["task_instance_id"]

    @unittest.skipUnless(TOOL_ON, "记录打架的开关关着")
    def test_a_stale_version_is_refused_with_409_and_nothing_changes(self):
        task_id, keys, version, row = (
            self.test_agreement_vs_agreement_is_listed_and_keeping_one_restores_the_task())
        seals_before = self.seals_everywhere(task_id)
        keep = row["records"][1]["seal_id"]
        response = self.resolve(self.owner, task_id, version=version,
                                decisions=[{"stage": row["stage"],
                                            "item_key": row["item_key"], "keep": keep}])
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["error_code"], "record_conflicts_version")
        self.assertEqual(self.seals_everywhere(task_id), seals_before)
        # 重新清点：没有要处理的了。
        stock = self.stocktake(self.owner, task_id).json()
        self.assertEqual(stock["items"], [])

    # ======================================================================
    # 裁决对一致：建议给「以裁决为准」；接受建议之后一致的那份退场
    # ======================================================================
    @unittest.skipUnless(TOOL_ON, "记录打架的开关关着")
    def test_adjudication_vs_agreement_suggests_the_adjudication_and_it_is_kept(self):
        task_id = self.new_task("adj-uni", records=6)
        self.assertEqual(self.open(self.owner, task_id).status_code, 200)
        self.invite(task_id, self.c, owner_business="coder")
        self.assertEqual(self.open(self.c, task_id).status_code, 200)
        keys = self.first_keys(task_id, 4)
        # 默认档：两个人一致 → 记录落在投最后一票的 c 的库里（已登记）。
        # 负责人的票带一句不同的理由：两个人的决策包不完全相同，裁决合并读得出来。
        self.assertEqual(self.vote(self.owner, task_id, keys[0],
                                   reason="Owner finds it relevant").status_code, 200)
        self.assertEqual(self.vote(self.c, task_id, keys[0]).status_code, 200)
        self.assertEqual(self.vote(self.owner, task_id, keys[3],
                                   reason="Owner finds it relevant").status_code, 200)
        self.assertEqual(self.vote(self.c, task_id, keys[3]).status_code, 200)
        # 只认裁决过的：一致记录不算数，这条文献回到没投过票的人的待筛；d 补一票反对。
        self.set_rule(task_id, "adjudicated_only")
        self.invite(task_id, self.d)
        self.assertEqual(self.open(self.d, task_id).status_code, 200)
        self.assertEqual(self.vote(self.d, task_id, keys[0], decision="exclude").status_code, 200)
        self.invite(task_id, self.b, role="reconciler", business="reconciler")
        self.adjudicate(task_id, self.b, "screen", (keys[0],), decision="exclude")
        self.set_rule(task_id, "two_in_agreement")     # 换回默认档：c 的旧记录重新算数
        stock = self.stocktake(self.owner, task_id)
        self.assertEqual(stock.status_code, 200, stock.text)
        rows = {r["item_key"]: r for r in stock.json()["items"]}
        self.assertIn(keys[0], rows)
        row = rows[keys[0]]
        self.assertEqual(row["class"], "stuck_now")
        self.assertEqual(sorted(r["kind"] for r in row["records"]),
                         ["adjudicated", "unanimous"])
        self.assertIsNotNone(row["advice"])            # 裁决压过一致：给建议
        adjudicated = next(r for r in row["records"] if r["kind"] == "adjudicated")
        self.assertEqual(row["advice"]["keep"], adjudicated["seal_id"])
        self.assertEqual(adjudicated["arbitrator_user_id"], self.b.user_id)
        unanimous = next(r for r in row["records"] if r["kind"] == "unanimous")
        self.assertEqual(sorted(unanimous["required"]),
                         sorted({self.owner.user_id, self.c.user_id}))
        self.assertEqual(len(row["records"][0]["holders"]) + len(row["records"][1]["holders"]), 2)
        # 接受建议：一致的那份作废、留痕；文献按裁决算完成。
        response = self.resolve(self.owner, task_id, version=stock.json()["version"],
                                decisions=[{"stage": row["stage"], "item_key": row["item_key"],
                                            "keep": adjudicated["seal_id"]}])
        self.assertEqual(response.status_code, 200, response.text)
        seals = [seal for seal in self.seals_everywhere(task_id)
                 if (seal["stage"], seal["key"]) == ("stage1", keys[0])]
        self.assertEqual({seal["seal_id"] for seal in seals}, {adjudicated["seal_id"]})
        self.assert_settled(task_id, (self.owner, self.c, self.d), (keys[0],))
        done = self.receipts(task_id, "team_management:record_conflicts")
        evidence = done[-1]["internal_evidence"]["voided_seals"]
        self.assertEqual([item["seal_id"] for item in evidence], [unanimous["seal_id"]])

    # ======================================================================
    # 暂时没事（一份在没登记的库里）：处理完，登记不上的库接着正常登记上
    # ======================================================================
    @unittest.skipUnless(TOOL_ON, "记录打架的开关关着")
    def test_a_dormant_clash_resolves_and_the_blocked_library_registers_afterwards(self):
        # 「完成记录找得到」关着的年代：负责人投了最后一票，记录在他没登记的库里；
        # 新人受邀后把同几条文献**同意地**重筛一遍 → 新人（已登记）的库里有了
        # 另一份记录。开关打开后负责人的库登记不上（seal_collision）——暂时没事。
        with self.findable(False):
            task_id = self.new_task("dormant", records=6)
            self.assertEqual(self.open(self.owner, task_id).status_code, 200)
            self.invite(task_id, self.b, owner_business="coder")
            self.assertEqual(self.open(self.b, task_id).status_code, 200)
            keys = self.first_keys(task_id, 4)
            self.settle(task_id, keys[:2], (self.b, self.owner))     # 负责人的库（未登记）
            self.invite(task_id, self.c)
            self.assertEqual(self.open(self.c, task_id).status_code, 200)
            self.settle(task_id, keys[:2], (self.c,))                # c 的库（未登记）
        # 开关打开：c 投一条别的文献，他的库登记（那时清单上还没有和它对不上的）。
        self.assertEqual(self.vote(self.c, task_id, keys[3]).status_code, 200)
        self.assertIn(self.c.user_id, self.active_registrations(task_id))
        self.set_business_role(task_id, self.b, "coder")
        self.assertNotIn(self.owner.user_id, self.active_registrations(task_id))
        stock = self.stocktake(self.owner, task_id)
        self.assertEqual(stock.status_code, 200, stock.text)
        rows = {r["item_key"]: r for r in stock.json()["items"]}
        self.assertEqual(sorted(rows), sorted(keys[:2]))
        row = rows[keys[0]]
        self.assertEqual(row["class"], "fine_for_now")     # 一份在没登记的库里
        holders = {holder["registered"]
                   for record in row["records"] for holder in record["holders"]}
        self.assertEqual(holders, {True, False})
        self.assertIsNone(row["advice"])
        # 处理：两条都保留看得见的那份（c 的库），负责人库里的那两份作废。
        decisions = []
        for key in sorted(rows):
            item = rows[key]
            visible = next(record for record in item["records"]
                           if all(holder["registered"] for holder in record["holders"]))
            decisions.append({"stage": item["stage"], "item_key": key,
                              "keep": visible["seal_id"]})
        response = self.resolve(self.owner, task_id, version=stock.json()["version"],
                                decisions=decisions)
        self.assertEqual(response.status_code, 200, response.text)
        # 下一次名单管理：负责人原来登记不上的库，按正常的登记路子登记上。
        self.set_business_role(task_id, self.b, "coder")
        self.assertIn(self.owner.user_id, self.active_registrations(task_id))
        self.assert_settled(task_id, (self.owner, self.b), keys[:2])

    # ======================================================================
    # 裁决对裁决：不给建议，负责人必须选
    # ======================================================================
    @unittest.skipUnless(TOOL_ON, "记录打架的开关关着")
    def test_adjudicated_vs_adjudicated_gives_no_advice_and_the_owner_picks(self):
        task_id = self.new_task("adj-adj", records=6)
        self.assertEqual(self.open(self.owner, task_id).status_code, 200)
        self.invite(task_id, self.c, owner_business="coder")
        self.assertEqual(self.open(self.c, task_id).status_code, 200)
        self.invite(task_id, self.b, role="reconciler", business="reconciler")
        keys = self.first_keys(task_id, 4)
        self.assertEqual(self.vote(self.owner, task_id, keys[0]).status_code, 200)
        self.assertEqual(self.vote(self.c, task_id, keys[0], decision="exclude").status_code, 200)
        self.adjudicate(task_id, self.b, "screen", (keys[0],), decision="exclude")
        # 公共柜里那份裁决记录的全文；换一个结论、换一句理由，用产品自己的存储接口
        # 写进 c 的个人库（v1 的规则里裁决记录只写公共柜，两份裁决只能这样造出来）。
        stored = [row for row in rows_of(self.collab(task_id), "team_terminal_seals")
                  if json.loads(row["payload_json"])["item_key"] == keys[0]]
        self.assertEqual(len(stored), 1)
        payload = deepcopy(json.loads(stored[0]["payload_json"]))
        payload["final_decision"] = "include"
        payload["arbitration"]["rationale"] = "The second ruling says include"
        with closing(sqlite3.connect(str(self.lib_of(task_id, self.c)), timeout=15.0)) as writer:
            writer.row_factory = sqlite3.Row
            writer.execute("BEGIN IMMEDIATE")
            append_seal_on(writer, payload, origin="collab")
            writer.commit()
        stock = self.stocktake(self.owner, task_id)
        self.assertEqual(stock.status_code, 200, stock.text)
        rows = {r["item_key"]: r for r in stock.json()["items"]}
        self.assertIn(keys[0], rows)
        row = rows[keys[0]]
        self.assertEqual(row["class"], "stuck_now")
        self.assertEqual({r["kind"] for r in row["records"]}, {"adjudicated"})
        self.assertIsNone(row["advice"])                   # 两份都是裁决：负责人必须选
        kept = row["records"][0]
        response = self.resolve(self.owner, task_id, version=stock.json()["version"],
                                decisions=[{"stage": row["stage"], "item_key": row["item_key"],
                                            "keep": kept["seal_id"]}])
        self.assertEqual(response.status_code, 200, response.text)
        seals = [seal for seal in self.seals_everywhere(task_id)
                 if (seal["stage"], seal["key"]) == ("stage1", keys[0])]
        self.assertEqual({seal["seal_id"] for seal in seals}, {kept["seal_id"]})
        self.assert_settled(task_id, (self.owner, self.c), (keys[0],))

    # ======================================================================
    # 归档副本（同一个编号）不算打架
    # ======================================================================
    @unittest.skipUnless(TOOL_ON, "记录打架的开关关着")
    def test_an_archived_copy_with_the_same_id_is_not_a_conflict(self):
        task_id = self.new_task("archive-copy", records=6)
        self.assertEqual(self.open(self.owner, task_id).status_code, 200)
        self.invite(task_id, self.b, owner_business="coder")
        self.assertEqual(self.open(self.b, task_id).status_code, 200)
        keys = self.first_keys(task_id, 2)
        self.settle(task_id, keys, self.ordered(self.b, (self.owner, self.b)))
        removed = self.remove(task_id, self.b)             # b 的记录归档进公共柜（同一个编号）
        self.assertTrue(removed["membership_committed"], removed)
        self.invite(task_id, self.b)                       # 再邀回来：同一间库照常登记
        self.assertEqual(self.open(self.b, task_id).status_code, 200)
        ids = {seal["seal_id"] for seal in self.seals_everywhere(task_id)
               if (seal["stage"], seal["key"]) == ("stage1", keys[0])}
        self.assertEqual(len(ids), 1)
        stock = self.stocktake(self.owner, task_id)
        self.assertEqual(stock.status_code, 200, stock.text)
        self.assertEqual([row["item_key"] for row in stock.json()["items"]], [])

    # ======================================================================
    # 拒绝面：非负责人、理由为空、不保留任何一份、清点之外、开关关掉
    # ======================================================================
    @unittest.skipUnless(TOOL_ON, "记录打架的开关关着")
    def test_the_refusals(self):
        task_id, keys = self._agreement_vs_agreement("refusals")
        stock = self.stocktake(self.owner, task_id)
        self.assertEqual(stock.status_code, 200, stock.text)
        body = stock.json()
        row = body["items"][0]
        keep = row["records"][0]["seal_id"]
        # 非负责人：清点和处理都 403。
        for who in (self.b, self.c):
            self.assertEqual(self.stocktake(who, task_id).status_code, 403)
            refused = self.resolve(who, task_id, version=body["version"],
                                   decisions=[{"stage": row["stage"],
                                               "item_key": row["item_key"], "keep": keep}])
            self.assertEqual(refused.status_code, 403, refused.text)
        # 理由为空：400。
        empty = self.resolve(self.owner, task_id, version=body["version"], reason="   ",
                             decisions=[{"stage": row["stage"],
                                         "item_key": row["item_key"], "keep": keep}])
        self.assertEqual(empty.status_code, 400, empty.text)
        self.assertEqual(empty.json()["detail"]["error_code"], "invalid_reason")
        # 都不保留：这一步还不支持，400、什么都不改。
        seals_before = self.seals_everywhere(task_id)
        none_kept = self.resolve(self.owner, task_id, version=body["version"],
                                 decisions=[{"stage": row["stage"],
                                             "item_key": row["item_key"], "keep": None}])
        self.assertEqual(none_kept.status_code, 400, none_kept.text)
        self.assertEqual(none_kept.json()["detail"]["error_code"], "record_conflicts_keep_none")
        # 清点之外的文献：400。
        unknown = self.resolve(self.owner, task_id, version=body["version"],
                               decisions=[{"stage": row["stage"],
                                           "item_key": "SR99", "keep": keep}])
        self.assertEqual(unknown.status_code, 400, unknown.text)
        self.assertEqual(unknown.json()["detail"]["error_code"], "record_conflicts_unknown_item")
        # 保留的编号不是清点里的那份：400。
        wrong = self.resolve(self.owner, task_id, version=body["version"],
                             decisions=[{"stage": row["stage"],
                                         "item_key": row["item_key"], "keep": "0" * 64}])
        self.assertEqual(wrong.status_code, 400, wrong.text)
        self.assertEqual(self.seals_everywhere(task_id), seals_before)

    def test_with_the_switch_off_both_endpoints_answer_unavailable(self):
        task_id = self.new_task("switch-off", records=4)
        self.assertEqual(self.open(self.owner, task_id).status_code, 200)
        with mock.patch.object(runtime_switches, "RECORD_CONFLICTS_SETTING", False):
            stock = self.stocktake(self.owner, task_id)
            self.assertEqual(stock.status_code, 404, stock.text)
            self.assertEqual(stock.json()["detail"]["error_code"], "record_conflicts_off")
            resolved = self.resolve(self.owner, task_id, version="0" * 64,
                                    decisions=[{"stage": "stage1", "item_key": "SR01",
                                                "keep": "1" * 64}])
            self.assertEqual(resolved.status_code, 404, resolved.text)


if __name__ == "__main__":
    unittest.main()
