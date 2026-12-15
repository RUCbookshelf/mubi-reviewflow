# -*- coding: utf-8 -*-
"""「记录打架」处理写回执失败时，什么都不落盘（服务器这一头）。

回执里有被作废记录的全文，是这条记录唯一的留痕；处理的任何一步失败时，
所有库都必须和动手之前一个字节一样，重新清点这一条还在清单里。这里照
test_218_record_conflicts.py 的造法走真实接口，把写回执那一步换成抛错：

- 接口回一个明确的错误，不是 200；
- 任务目录里每个库文件（含伴生文件）字节数和摘要与处理之前相同；
- 重新清点，这一条还在、两份记录都读得出来；
- 回执写成功时（正常处理），回执里带着被作废那份的全文。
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
from contextlib import closing
from pathlib import Path
from unittest import mock

fixture = tempfile.TemporaryDirectory(prefix="rf_record_receipt_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import runtime_switches  # noqa: E402
from coscreen import task_collaboration, tasks as tasks_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import app, DATA_DIR  # noqa: E402

PASSWORD = "Record-Receipt-2026"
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
                  "AU  - Receipt, Author", f"PY  - 202{index % 10}",
                  f"JO  - {_JOURNALS[(index - 1) % len(_JOURNALS)]}", "ER  - ", ""]
    return ("\n".join(lines)).encode("utf-8")


def file_hashes(task_dir: Path) -> dict[str, tuple[int, str]]:
    """任务目录里每个 .db 文件的字节数和摘要（伴生 -wal/-shm 是临时文件）。"""
    out: dict[str, tuple[int, str]] = {}
    for path in sorted(task_dir.glob("*.db")):
        if path.is_file():
            raw = path.read_bytes()
            out[path.name] = (len(raw), hashlib.sha256(raw).hexdigest())
    return out


class Actor:
    def __init__(self, user):
        self.user_id = user["id"]
        self.username = user["username"]
        self.token = auth_mod.create_access_token(user["id"], user["username"])


class ReceiptFailureTests(unittest.TestCase):
    """处理失败＝零落盘；处理成功＝回执带全文。"""

    maxDiff = None

    @classmethod
    def setUpClass(cls):
        # raise_server_exceptions=False：注入的回执失败要作为接口的明确错误
        # 状态回来，而不是把异常直接抛进测试。
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.client.__enter__()
        cls.owner, cls.b, cls.c = (
            Actor(auth_mod.create_user(name, PASSWORD))
            for name in ("receiptown", "receiptb", "receiptc"))

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()
        fixture.cleanup()

    def call(self, who, method, path, *, json_body=None, params=None, files=None):
        headers = {}
        if who is not None:
            headers["Authorization"] = "Bearer " + who.token
        if method.upper() != "GET":
            headers["X-Request-ID"] = str(uuid.uuid4())
        return self.client.request(method, path, json=json_body, params=params,
                                   files=files, headers=headers)

    def new_task(self) -> str:
        name = f"receipt-{uuid.uuid4().hex[:6]}"
        response = self.call(self.owner, "POST", "/api/tasks",
                             json_body={"name": name, "description": "receipt"})
        self.assertEqual(response.status_code, 201, response.text)
        task_id = response.json()["task_id"]
        imported = self.call(self.owner, "POST", f"/api/tasks/{task_id}/import",
                             files={"file": (name + ".ris", ris(6), "text/plain")})
        self.assertEqual(imported.status_code, 200, imported.text)
        return task_id

    def invite(self, task_id, member, *, role="coder", business="coder",
               owner_business=None):
        response = self.call(self.owner, "POST",
                             f"/api/tasks/{task_id}/collaboration/invite",
                             json_body={"username": member.username, "role": role})
        self.assertEqual(response.status_code, 201, response.text)
        if owner_business is not None:
            response = self.call(self.owner, "PUT",
                                 f"/api/tasks/{task_id}/collaboration/business-role/"
                                 f"{self.owner.user_id}",
                                 json_body={"business_role": owner_business})
            self.assertEqual(response.status_code, 200, response.text)
        response = self.call(self.owner, "PUT",
                             f"/api/tasks/{task_id}/collaboration/business-role/"
                             f"{member.user_id}",
                             json_body={"business_role": business})
        self.assertEqual(response.status_code, 200, response.text)

    def open(self, who, task_id):
        return self.call(who, "GET", f"/api/tasks/{task_id}/team-progress")

    def vote(self, who, task_id, key, decision="include", reason=None):
        opened = self.call(who, "GET",
                           f"/api/tasks/{task_id}/workflow-settings")
        self.assertEqual(opened.status_code, 200, opened.text)
        queue = self.call(who, "GET", f"/api/tasks/{task_id}/work-queue/screen",
                          params={"order": "import"})
        self.assertEqual(queue.status_code, 200, queue.text)
        if reason is None:
            reason = "Not relevant" if decision == "exclude" else ""
        return self.call(who, "POST", f"/api/tasks/{task_id}/decisions",
                         json_body={"zotero_key": key, "decision": decision,
                                    "reason": reason,
                                    "expected_policy_version":
                                        queue.json()["policy_version"]})

    def set_rule(self, task_id, rule):
        response = self.call(self.owner, "PUT",
                             f"/api/tasks/{task_id}/collaboration/settled-rule",
                             json_body={"settled_rule": rule})
        self.assertEqual(response.status_code, 200, response.text)

    def stocktake(self, who, task_id):
        return self.call(who, "GET", ROUTE.format(task_id=task_id))

    def resolve(self, who, task_id, *, version, decisions):
        return self.call(who, "POST", ROUTE.format(task_id=task_id),
                         json_body={"version": version, "reason": "Keep the fuller one",
                                    "decisions": decisions})

    def task_dir(self, task_id) -> Path:
        return tasks_mod.find_task(task_id, DATA_DIR).dir

    def collab(self, task_id) -> Path:
        return task_collaboration.shared_store_path(self.task_dir(task_id))

    def receipts(self, task_id) -> list[dict]:
        with closing(sqlite3.connect(
                self.collab(task_id).resolve().as_uri() + "?mode=ro",
                uri=True)) as conn:
            return [json.loads(row[0]) for row in conn.execute(
                "SELECT payload_json FROM team_flow_receipts ORDER BY rowid")]

    def _conflicted_task(self):
        """负责人一份一人记录、成员 c 补筛一份更全的：最松档下打架。"""
        task_id = self.new_task()
        self.assertEqual(self.open(self.owner, task_id).status_code, 200)
        self.invite(task_id, self.b, role="reconciler", business="reconciler",
                    owner_business="coder")
        key = self.call(self.owner, "GET",
                        f"/api/tasks/{task_id}/work-queue/screen",
                        params={"order": "import"}).json()["queue"][0]["key"]
        with mock.patch.object(runtime_switches, "UNANIMOUS_NEEDS_TWO", False):
            voted = self.vote(self.owner, task_id, key)
            self.assertEqual(voted.status_code, 200, voted.text)
        self.invite(task_id, self.c)
        self.assertEqual(self.open(self.c, task_id).status_code, 200)
        self.assertEqual(self.vote(self.c, task_id, key).status_code, 200)
        self.set_rule(task_id, "any_screener")
        stock = self.stocktake(self.owner, task_id)
        self.assertEqual(stock.status_code, 200, stock.text)
        body = stock.json()
        self.assertEqual([row["item_key"] for row in body["items"]], [key])
        return task_id, body["items"][0], body["version"]

    @unittest.skipUnless(TOOL_ON, "记录打架的开关关着")
    def test_receipt_write_failure_leaves_every_byte_in_place(self):
        task_id, row, version = self._conflicted_task()
        keep = row["records"][0]["seal_id"]
        voided = row["records"][1]["seal_id"]
        before = file_hashes(self.task_dir(task_id))
        self.assertTrue(before)
        with mock.patch("custom_backend.team_record_conflicts.append_receipt_on",
                        side_effect=RuntimeError("receipt write failed")):
            response = self.resolve(self.owner, task_id, version=version,
                                    decisions=[{"stage": row["stage"],
                                                "item_key": row["item_key"],
                                                "keep": keep}])
        self.assertGreaterEqual(response.status_code, 400,
                                (response.status_code, response.text[:200]))
        body = response.json()
        if isinstance(body, dict):
            self.assertNotEqual(body.get("outcome"), "committed")
        # 回执那一步失败：所有库和动手之前一个字节一样。
        self.assertEqual(file_hashes(self.task_dir(task_id)), before)
        # 重新清点：这一条还在清单里，两份记录都读得出来。
        again = self.stocktake(self.owner, task_id)
        self.assertEqual(again.status_code, 200, again.text)
        body = again.json()
        self.assertEqual([item["item_key"] for item in body["items"]],
                         [row["item_key"]])
        self.assertEqual({record["seal_id"] for record in body["items"][0]["records"]},
                         {keep, voided})

    @unittest.skipUnless(TOOL_ON, "记录打架的开关关着")
    def test_successful_resolve_keeps_the_voided_full_text_in_the_receipt(self):
        task_id, row, version = self._conflicted_task()
        keep = row["records"][0]["seal_id"]
        voided = row["records"][1]["seal_id"]
        response = self.resolve(self.owner, task_id, version=version,
                                decisions=[{"stage": row["stage"],
                                            "item_key": row["item_key"],
                                            "keep": keep}])
        self.assertEqual(response.status_code, 200, response.text)
        done = [receipt for receipt in self.receipts(task_id)
                if receipt.get("operation", "").endswith("record_conflicts")]
        self.assertEqual(len(done), 1)
        evidence = done[-1]["internal_evidence"]["voided_seals"]
        self.assertEqual([item["seal_id"] for item in evidence], [voided])
        # 全文留痕：被作废记录的结论、库存人、理由都在回执里。
        self.assertEqual(evidence[0]["payload"]["final_decision"],
                         row["records"][1]["final_decision"])
        self.assertEqual(evidence[0]["reason"], "Keep the fuller one")
        self.assertTrue(evidence[0]["holders"])
