# -*- coding: utf-8 -*-
"""IRL-1 合并步骤｜**合并后才成立**的组合场景（任务书 §2 第 6 项）。

这些场景横跨三条旁支，任何一条单独存在时都测不到（T1-E 的入口统一 ×
T1-D 的撤回/归档语义 × B3a 的研究关联与版本号）：

  S1  withdraw 撤回的暂存行经任一入口重导同一内容不得复活（只有 restore 能恢复）
  S2  withdraw 撤回的**待核**行同样不得被重导放回待核或激活
  S3  身份待核记录在 list_articles / 各队列 / 待激活计数 / n_duplicates /
      disposition_counts 里口径一致（含成员视角）
  S4  save_study 在归档语义下工作：已归档报告被拒（登录视图不含）、
      include_archived 的过滤与 D1-32「失败即关闭」一致
  S5  legacy 任务（无 workflow_state 表）对所有计算 context_version 的端点
      首次请求不得 500（更正命令端点在列）
  S6  review_analysis.list_studies 复用调用方连接读归档键，读失败仍 503

全部合成数据、临时任务目录、真实 HTTP 与真实 SQLite。逐文件跑：
``pytest build/tests/test_irl_merge_scenarios.py -q``。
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
from contextlib import ExitStack, closing
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_CLIENTS = ExitStack()
_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_irl1_merge_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402
from coscreen import db as db_mod  # noqa: E402
from coscreen import review_analysis as analysis_mod  # noqa: E402
from coscreen import review_corrections as corrections  # noqa: E402
from coscreen import review_imports as store_mod  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from coscreen.models import Article  # noqa: E402

CSV_HEADER = '"KEY","Title","Authors","Year","Journal","Type","DOI"\n'


def _busy_detail():
    """「可能正被占用」那句 503 的统一形状（所有回这句的地方同形）。"""
    from custom_backend import team_http_errors
    return {"error_code": team_http_errors.SCREENER_LIBRARY_BUSY_CODE,
            "message": team_http_errors.SCREENER_LIBRARY_UNAVAILABLE_MESSAGE,
            "message_key": team_http_errors.SCREENER_LIBRARY_BUSY_MESSAGE_KEY,
            "retryable": True}


def ris(kind: str, title: str, journal: str, *, doi: str = "",
        authors: str = "Tanner, Mei", year: str = "2024",
        source_key: str | None = None) -> bytes:
    lines = [f"TY  - {kind}", f"TI  - {title}", f"AU  - {authors}",
             f"PY  - {year}", f"JO  - {journal}"]
    if doi:
        lines.append(f"DO  - {doi}")
    if source_key:
        lines.append(f"ID  - {source_key}")
    return ("\n".join(lines) + "\nER  - \n").encode("utf-8")


def csv_row(key: str, title: str, journal: str, *, kind: str = "JOUR",
            doi: str = "", authors: str = "Tanner, Mei", year: str = "2024") -> bytes:
    return (CSV_HEADER
            + f'"{key}","{title}","{authors}","{year}","{journal}","{kind}","{doi}"\n'
            ).encode("utf-8")


def tearDownModule():
    try:
        _CLIENTS.close()
    finally:
        _FIXTURE.cleanup()


class _Base(unittest.TestCase):
    """共享账号 + 每个用例一个全新任务目录（真实 HTTP）。"""

    _SHARED = {}

    @classmethod
    def setUpClass(cls):
        if "client" not in cls._SHARED:
            client = TestClient(main_mod.app, raise_server_exceptions=False)
            _CLIENTS.enter_context(client)
            user = auth_mod.create_user(
                "irl1merge@example.test", "Irl1-Merge-2026")
            cls._SHARED.update({
                "client": client,
                "user": {"user_id": user["id"], "username": user["username"]},
                "headers": {"Authorization": "Bearer "
                            + auth_mod.create_access_token(
                                user["id"], user["username"])},
            })
        cls.client = cls._SHARED["client"]
        cls.user = cls._SHARED["user"]
        cls.headers = cls._SHARED["headers"]

    @classmethod
    def tearDownClass(cls):
        gc.collect()

    def new_task(self, name: str) -> tuple[str, str]:
        response = self.client.post("/api/tasks", headers=self.headers,
                                    json={"name": name})
        self.assertEqual(response.status_code, 201, response.text)
        task_id = response.json()["task_id"]
        return task_id, f"/api/tasks/{task_id}"

    def owner_db(self, task_id: str) -> Path:
        info = tasks_mod.find_task(task_id, main_mod.DATA_DIR)
        return Path(info.dir) / (
            tasks_mod.slugify_screener(self.user["username"]) + ".db")

    def task_dir(self, task_id: str) -> Path:
        return Path(tasks_mod.find_task(task_id, main_mod.DATA_DIR).dir)

    def rows(self, task_id: str, sql: str, params=()):
        with closing(sqlite3.connect(self.owner_db(task_id))) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute(sql, params)]

    def upload(self, base: str, name: str, payload: bytes,
               ctype: str = "text/plain") -> dict:
        response = self.client.post(base + "/import", headers=self.headers,
                                    files={"file": (name, payload, ctype)})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def files(self, base: str) -> list[dict]:
        out: list[dict] = []
        batches = self.client.get(base + "/import-batches",
                                  headers=self.headers).json()["batches"]
        for batch in batches:
            body = self.client.get(f"{base}/import-batches/{batch['id']}",
                                   headers=self.headers).json()
            out.extend({"batch_id": batch["id"], **item} for item in body["files"])
        return out

    def make_protected(self, base: str) -> None:
        """给任务一条真实决定，使后续导入走暂存/待核（受保护）路径。"""
        self.upload(base, "seed.ris",
                    ris("JOUR", "Protected seed report", "Journal P",
                        doi="10.99999/irl1merge.seed", source_key="SEED0"))
        key = self.client.get(base + "/articles", headers=self.headers
                              ).json()["articles"][0]["zotero_key"]
        version = self.client.get(base + "/workflow-settings",
                                  headers=self.headers).json()["version"]
        response = self.client.post(
            base + "/decisions", headers=self.headers,
            json={"zotero_key": key, "decision": "include", "reason": "",
                  "notes": "", "tags": None, "expected_policy_version": version})
        self.assertEqual(response.status_code, 200, response.text)

    def withdraw_file(self, base: str, filename: str) -> str:
        target = [item for item in self.files(base)
                  if item["filename"] == filename][-1]
        preview = self.client.post(
            base + "/review-corrections/preview", headers=self.headers,
            json={"kind": "withdraw", "scope": {"file_ids": [target["file_id"]]},
                  "options": {"count_disposition": "import_error_outside_scope"}}
        ).json()
        self.assertTrue(preview["can_commit"], preview)
        receipt = self.client.post(
            base + "/review-corrections/commit",
            headers={**self.headers, "Idempotency-Key": "merge-" + uuid.uuid4().hex[:8]},
            json={"preview_id": preview["preview_id"],
                  "context_version": preview["context_version"]})
        self.assertEqual(receipt.status_code, 200, receipt.text)
        return receipt.json()["operation_id"]

    def restore(self, base: str, operation_id: str) -> dict:
        preview = self.client.post(
            base + "/review-corrections/preview", headers=self.headers,
            json={"kind": "restore", "scope": {"operation_id": operation_id},
                  "options": {}}).json()
        self.assertTrue(preview["can_commit"], preview)
        receipt = self.client.post(
            base + "/review-corrections/commit",
            headers={**self.headers, "Idempotency-Key": "merge-r-" + uuid.uuid4().hex[:8]},
            json={"preview_id": preview["preview_id"],
                  "context_version": preview["context_version"]})
        self.assertEqual(receipt.status_code, 200, receipt.text)
        return receipt.json()

    def states(self, task_id: str, key: str) -> list[str]:
        return [row["state"] for row in self.rows(
            task_id,
            "SELECT state FROM workflow_source_records WHERE incoming_key=? "
            "ORDER BY created_at,id", (key,))]


class WithdrawReimportTests(_Base):
    """S1 / S2：撤回的行不得被重导放回；只有 restore 能恢复。

    口径说明（如实）：重导交付的是**同一来源行**（同 ``source_id``/``digest``/
    ``row_index``）时按记录幂等——只登记本次批次的 occurrence，记录状态不变；
    换格式重发（RIS→CSV）是另一条来源行，会产生一条**新的**源记录，这本身是
    合法的新导入。两条路径共同的硬约束是：**被撤回的那条记录永远不复活**，
    且重发不会把撤回报告放回文献表或活动队列。
    """

    def withdrawn_rows(self, task_id: str, key: str) -> list[dict]:
        """该来源键下**已被撤回**的那些源记录（按 id 定位，重发会新增行）。"""
        return self.rows(
            task_id,
            "SELECT id, state FROM workflow_source_records "
            "WHERE incoming_key=? AND state='withdrawn'", (key,))

    def test_old_restore_cannot_reverse_a_later_withdrawal(self):
        task, base = self.new_task("irl-old-restore")
        self.upload(base, "once.ris", ris("JOUR", "Restore history", "Journal R",
                                        source_key="OLD-RESTORE"))
        first = self.withdraw_file(base, "once.ris")
        self.restore(base, first)
        second = self.withdraw_file(base, "once.ris")
        preview = self.client.post(
            base + "/review-corrections/preview", headers=self.headers,
            json={"kind": "restore", "scope": {"operation_id": first},
                  "options": {}}).json()
        self.assertFalse(preview["can_commit"], preview)
        self.assertEqual(self.client.get(base + "/articles", headers=self.headers)
                         .json()["articles"], [])
        self.restore(base, second)
        self.assertEqual(len(self.client.get(base + "/articles", headers=self.headers)
                             .json()["articles"]), 1)

    def test_restore_earlier_source_unarchives_shared_report(self):
        task, base = self.new_task("irl-shared-restore")
        self.upload(base, "a.ris", ris("JOUR", "Shared report", "Journal R",
                                      doi="10.99999/shared.restore", source_key="SRC-A"))
        self.upload(base, "b.ris", ris("JOUR", "Shared report", "Journal R",
                                      doi="10.99999/shared.restore", source_key="SRC-B"))
        self.assertEqual(len(self.client.get(base + "/articles", headers=self.headers)
                             .json()["articles"]), 1)
        first = self.withdraw_file(base, "a.ris")
        second = self.withdraw_file(base, "b.ris")
        self.assertEqual(self.client.get(base + "/articles", headers=self.headers)
                         .json()["articles"], [])
        p = self.client.post(base + "/review-corrections/preview", headers=self.headers,
                             json={"kind": "restore", "scope": {"operation_id": first},
                                   "options": {}}).json()
        receipt = self.client.post(base + "/review-corrections/commit",
                                   headers={**self.headers, "Idempotency-Key": uuid.uuid4().hex},
                                   json={"preview_id": p["preview_id"],
                                         "context_version": p["context_version"]})
        self.assertEqual(receipt.status_code, 200, receipt.text)
        metrics = self.client.get(base + "/prisma-metrics", headers=self.headers).json()
        cells = {cell["cell_id"]: cell["value"] for cell in metrics["cells"]}
        for change in p["metric_changes"]:
            self.assertEqual(cells[change["cell_id"]], change["after"], change)
        self.assertEqual(len(self.client.get(base + "/articles", headers=self.headers)
                             .json()["articles"]), 1)
        self.restore(base, second)
        self.assertEqual(len(self.client.get(base + "/articles", headers=self.headers)
                             .json()["articles"]), 1)

    def test_restore_keeps_newer_withdrawal_in_partially_overlapping_batch(self):
        task, base = self.new_task("irl-partial-restore")
        self.upload(base, "both.ris", ris("JOUR", "Report One", "Journal R", source_key="ONE")
                    + ris("JOUR", "Report Two", "Journal R", source_key="TWO"))
        first = self.withdraw_file(base, "both.ris")
        self.restore(base, first)
        rows = self.rows(task, "SELECT o.occurrence_id, r.incoming_key FROM "
                         "workflow_import_occurrences o JOIN workflow_source_records r "
                         "ON r.id=o.record_id ORDER BY r.incoming_key")
        command = {"kind": "withdraw", "scope": {"occurrence_ids": [rows[0]["occurrence_id"]]},
                   "options": {"count_disposition": "import_error_outside_scope"}}
        p = self.client.post(base + "/review-corrections/preview", headers=self.headers,
                             json=command).json()
        result = self.client.post(base + "/review-corrections/commit",
                                  headers={**self.headers, "Idempotency-Key": uuid.uuid4().hex},
                                  json={"preview_id": p["preview_id"],
                                        "context_version": p["context_version"]})
        self.assertEqual(result.status_code, 200, result.text)
        # The other source has already been restored, so an old restore has
        # nothing left to do and must not reactivate the newer withdrawal.
        p = self.client.post(base + "/review-corrections/preview", headers=self.headers,
                             json={"kind": "restore", "scope": {"operation_id": first},
                                   "options": {}}).json()
        self.assertFalse(p["can_commit"], p)
        articles = self.client.get(base + "/articles", headers=self.headers).json()["articles"]
        self.assertEqual([item["zotero_key"] for item in articles], ["TWO"])

    def test_restore_last_withdrawn_shared_source_first(self):
        task, base = self.new_task("irl-shared-restore-last")
        self.upload(base, "a.ris", ris("JOUR", "Shared reverse", "Journal R",
                                      doi="10.99999/shared.reverse", source_key="REV-A"))
        self.upload(base, "b.ris", ris("JOUR", "Shared reverse", "Journal R",
                                      doi="10.99999/shared.reverse", source_key="REV-B"))
        first = self.withdraw_file(base, "a.ris")
        second = self.withdraw_file(base, "b.ris")
        self.restore(base, second)
        self.assertEqual(len(self.client.get(base + "/articles", headers=self.headers)
                             .json()["articles"]), 1)
        self.restore(base, first)
        self.assertEqual(len(self.client.get(base + "/articles", headers=self.headers)
                             .json()["articles"]), 1)

    def test_withdrawn_staged_row_survives_both_entries(self):
        task, base = self.new_task("merge-s1-" + uuid.uuid4().hex[:6])
        self.make_protected(base)
        self.upload(base, "staged.ris",
                    ris("JOUR", "Withdraw across entries", "Journal S",
                        doi="10.99999/irl1merge.s1", source_key="S1K"))
        self.assertEqual(self.states(task, "S1K"), ["staged"])
        operation_id = self.withdraw_file(base, "staged.ris")
        withdrawn = self.withdrawn_rows(task, "S1K")
        self.assertEqual(len(withdrawn), 1, withdrawn)
        withdrawn_id = withdrawn[0]["id"]

        # M4 不变量（合并复审缺口补锁）：撤回之后对**原批次**调普通激活——
        # 撤回行不得被复活：状态不变、不进 active、activated_new=0、批次
        # 汇总的待激活面（view_total）不含撤回行。
        version_now = self.client.get(base + "/workflow-settings",
                                      headers=self.headers).json()["version"]
        batch_id0 = [item["batch_id"] for item in self.files(base)
                     if item["filename"] == "staged.ris"][0]
        activated0 = self.client.post(
            f"{base}/import-batches/{batch_id0}/activate", headers=self.headers,
            json={"expected_policy_version": version_now})
        self.assertEqual(activated0.status_code, 200, activated0.text)
        self.assertEqual(activated0.json().get("activated_new"), 0, activated0.text)
        self.assertEqual(self.states(task, "S1K"), ["withdrawn"],
                         "普通激活不得复活撤回行")
        still0 = self.rows(task, "SELECT state FROM workflow_source_records "
                                 "WHERE id=?", (withdrawn_id,))
        self.assertEqual([row["state"] for row in still0], ["withdrawn"], still0)
        detail0 = self.client.get(f"{base}/import-batches/{batch_id0}",
                                  headers=self.headers).json()
        self.assertEqual(detail0.get("view_total"), 0, detail0)
        # M4（批次汇总不过滤 withdrawn）：raw_source_records 只数未撤回记录
        self.assertEqual(detail0.get("raw_source_records"), 0, detail0)

        # 同一份文件按字节重发：按记录幂等，撤回行保持 withdrawn、不进待激活。
        again = self.upload(base, "staged.ris",
                            ris("JOUR", "Withdraw across entries", "Journal S",
                                doi="10.99999/irl1merge.s1", source_key="S1K"))
        self.assertEqual(again["pending_records"], 0, again)
        self.assertEqual(again["awaiting_identity_review_count"], 0, again)
        self.assertEqual(again["disposition_counts"]["staged"], 0, again)
        self.assertEqual(self.states(task, "S1K"), ["withdrawn"],
                         "同字节重发不得复活撤回行")

        # 换格式重发（CSV 是另一条来源行）：撤回的那条记录仍不得复活。
        self.upload(base, "staged.csv",
                    csv_row("S1K", "Withdraw across entries",
                            "Journal S", doi="10.99999/irl1merge.s1"),
                    "text/csv")
        still = self.rows(task, "SELECT state FROM workflow_source_records "
                               "WHERE id=?", (withdrawn_id,))
        self.assertEqual([row["state"] for row in still], ["withdrawn"], still)
        self.assertEqual(self.client.get(base + "/articles", headers=self.headers
                                         ).json()["total"], 1,
                         "重发不得把撤回报告放回文献表")

        # restore 是唯一回逆路径：**被撤回的那条记录**回到可激活（staged）。
        self.restore(base, operation_id)
        revived = self.rows(task, "SELECT state FROM workflow_source_records "
                                  "WHERE id=?", (withdrawn_id,))
        self.assertEqual([row["state"] for row in revived], ["staged"], revived)
        version = self.client.get(base + "/workflow-settings",
                                  headers=self.headers).json()["version"]
        batch_id = [item["batch_id"] for item in self.files(base)
                    if item["filename"] == "staged.ris"][0]
        activated = self.client.post(
            f"{base}/import-batches/{batch_id}/activate", headers=self.headers,
            json={"expected_policy_version": version})
        self.assertEqual(activated.status_code, 200, activated.text)
        self.assertEqual(activated.json()["activated_new"], 1, activated.text)

    def test_withdrawn_awaiting_row_is_not_resurrected(self):
        """待核行（identity_conflict）撤回后重导：既不放回待核也不激活。"""
        task, base = self.new_task("merge-s2-" + uuid.uuid4().hex[:6])
        self.upload(base, "base.ris",
                    ris("JOUR", "Awaiting withdrawn report", "Journal A",
                        source_key="S2A"))
        conflict = self.upload(base, "clash.ris",
                               ris("THES", "Awaiting withdrawn report", "Journal A",
                                   source_key="S2B"))
        self.assertEqual(conflict["awaiting_identity_review_count"], 1, conflict)
        operation_id = self.withdraw_file(base, "clash.ris")
        withdrawn = self.withdrawn_rows(task, "S2B")
        self.assertEqual(len(withdrawn), 1, withdrawn)
        withdrawn_id = withdrawn[0]["id"]
        self.assertEqual(self.rows(
            task, "SELECT outcome FROM workflow_source_records WHERE id=?",
            (withdrawn_id,))[0]["outcome"], "identity_conflict")

        again = self.upload(base, "clash.ris",
                            ris("THES", "Awaiting withdrawn report", "Journal A",
                                source_key="S2B"))
        self.assertEqual(again["awaiting_identity_review_count"], 0, again)
        self.assertEqual(again["pending_records"], 0, again)
        self.assertEqual(self.states(task, "S2B"), ["withdrawn"],
                         "同字节重发不得把待核行放回待核")

        # restore 把撤回记录还原成待核（不是静默激活）。
        self.restore(base, operation_id)
        restored = self.rows(
            task,
            "SELECT r.state, o.disposition FROM workflow_source_records r "
            "JOIN workflow_import_occurrences o ON o.record_id=r.id "
            "WHERE r.id=? AND o.batch_id IS NOT NULL "
            "AND o.disposition!='withdrawn'", (withdrawn_id,))
        self.assertEqual([dict(row) for row in restored],
                         [{"state": "staged",
                           "disposition": "awaiting_identity_review"}], restored)


class AwaitingConsistencyTests(_Base):
    """S3：身份待核记录在各视图里的口径一致。"""

    def test_awaiting_row_is_consistent_across_views(self):
        task, base = self.new_task("merge-s3-" + uuid.uuid4().hex[:6])
        self.upload(base, "a.ris", ris("JOUR", "Awaiting consistency report",
                                       "Journal A", source_key="S3A"))
        pending = self.upload(base, "b.ris",
                              ris("THES", "Awaiting consistency report", "Journal A",
                                  source_key="S3B"))
        # 导入回执自洽：待核 1、已激活 0、重复 0、无暂存代表。
        self.assertEqual(pending["awaiting_identity_review_count"], 1, pending)
        self.assertEqual(pending["identity_summary"]["awaiting_identity_review_count"],
                         1, pending)
        self.assertEqual(pending["identity_summary"]["activated_count"], 0, pending)
        self.assertEqual(pending["n_duplicates"], 0, pending)
        self.assertEqual(pending["disposition_counts"]["awaiting_identity_review"],
                         1, pending)
        self.assertEqual(pending["disposition_counts"]["staged"], 0, pending)

        # 文献表：只有活跃报告，待核不在其中。
        articles = self.client.get(base + "/articles", headers=self.headers).json()
        self.assertEqual([item["zotero_key"] for item in articles["articles"]],
                         ["S3A"], articles)

        # 队列：待核不进入任何工作队列（不是「待筛」，是「待核身份」）。
        for path in ("/work-queue/screen", "/work-queue/fulltext"):
            body = self.client.get(base + path, headers=self.headers).json()
            self.assertEqual(body["total"], 1 if path.endswith("screen") else 0,
                             (path, body))
        self.assertEqual(self.client.get(base + "/coding/queue",
                                         headers=self.headers).json()["total"], 0)

        # 待激活计数与批次详情口径一致。
        detail = self.client.get(f"{base}/import-batches/{pending['batch_id']}",
                                 headers=self.headers).json()
        self.assertEqual(detail["pending_records"], 1, detail)
        self.assertEqual(detail["disposition_counts"]["awaiting_identity_review"],
                         1, detail)
        self.assertEqual(detail["review_counts"]["attention"], 1, detail)
        self.assertEqual(self.client.get(base + "/import-history",
                                         headers=self.headers
                                         ).json()["pending_import_records"], 1)

        # 更正能力查询与进度同口径。
        caps = self.client.get(base + "/review-corrections/capabilities",
                               headers=self.headers).json()
        self.assertEqual(caps["pending_identity_review"], 1, caps)

        # 身份候选只有 identity_conflict，不混入标题/模糊组（C-B4 口径）。
        awaiting_id = self.rows(
            task, "SELECT r.id FROM workflow_source_records r "
                  "JOIN workflow_import_occurrences o ON o.record_id=r.id "
                  "WHERE o.disposition='awaiting_identity_review'")[0]["id"]
        kinds = {row["kind"] for row in self.rows(
            task, "SELECT c.kind FROM workflow_import_candidate_members m "
                  "JOIN workflow_import_candidates c ON c.id=m.candidate_id "
                  "WHERE m.ref_type='record' AND m.ref_id=?", (awaiting_id,))}
        self.assertEqual(kinds, {"identity_conflict"}, kinds)
        self.assertEqual(self.rows(
            task, "SELECT COUNT(*) AS n FROM title_duplicate_reviews "
                  "WHERE status IN ('pending','undecided')")[0]["n"], 0)


class SaveStudyArchiveTests(_Base):
    """S4：B3a 的 save_study 在 T1-D 归档语义下工作正常。"""

    def _seed(self, task: str) -> Path:
        db = self.owner_db(task)
        db_mod.init_db(db)
        store_mod.migrate(db)
        corrections.migrate(db)
        db_mod.upsert_articles(db, [
            Article(zotero_key="LIVE1", title="Live report"),
            Article(zotero_key="ARCH1", title="Archived report"),
        ], [])
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(
                "INSERT INTO review_correction_report_archive"
                "(report_id,operation_id,basis,archived_at) "
                "VALUES('ARCH1','op-s4','withdrawn last source','t')")
        return db

    def test_save_study_respects_archive_semantics(self):
        task, base = self.new_task("merge-s4-" + uuid.uuid4().hex[:6])
        db = self._seed(task)

        # 保存含归档报告的研究：关联写入成功，但登录视图不含该报告
        # （D1-46「reports[] 恒为在用报告」），links[] 标 archived。
        saved = self.client.post(base + "/analysis/studies", headers=self.headers,
                                 json={"id": "S1", "label": "Study 1",
                                       "reports": ["LIVE1", "ARCH1"]})
        self.assertEqual(saved.status_code, 200, saved.text)
        studies = saved.json()["studies"]
        self.assertEqual(studies[0]["reports"], ["LIVE1"], studies)
        states = {item["report_id"]: item["lifecycle_state"]
                  for item in studies[0]["links"]}
        self.assertEqual(states, {"LIVE1": "live", "ARCH1": "archived"}, states)
        # links[] 按报告键排序（B3a 的确定性口径），故顺序是 ARCH1、LIVE1。
        self.assertEqual([item["report_id"] for item in studies[0]["links"]],
                         ["ARCH1", "LIVE1"], studies)

        # include_archived=false（缺省）与 =true 的差别只在 links[]。
        default = self.client.get(base + "/analysis/studies",
                                  headers=self.headers).json()["studies"][0]
        self.assertEqual([item["report_id"] for item in default["links"]],
                         ["LIVE1"], default)
        with_archived = self.client.get(
            base + "/analysis/studies?include_archived=true",
            headers=self.headers).json()["studies"][0]
        self.assertEqual(sorted(item["report_id"] for item in with_archived["links"]),
                         ["ARCH1", "LIVE1"], with_archived)
        self.assertEqual(with_archived["reports"], ["LIVE1"], with_archived)

        # 已归档报告不能作为 IPD 研究来源（D1-62 documenting：reports[] 收紧）。
        rows = [{"study_id": "S1", "duration": 1.0 + i,
                 "event": 1 if i in (0, 1) else 0, "treatment": i % 2}
                for i in range(4)]
        rejected = self.client.post(
            base + "/analysis/ipd/survival/stratified-cox",
            headers=self.headers,
            json={"participants": rows, "study_sources": {"S1": "ARCH1"},
                  "ties": "efron"})
        self.assertEqual(rejected.status_code, 400, rejected.text)
        accepted = self.client.post(
            base + "/analysis/ipd/survival/stratified-cox",
            headers=self.headers,
            json={"participants": rows, "study_sources": {"S1": "LIVE1"},
                  "ties": "efron"})
        self.assertEqual(accepted.status_code, 200, accepted.text)

        # 归档键读失败 → 「失败即关闭」：研究图读路径 503，绝不当成无归档。
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("ALTER TABLE review_correction_report_archive "
                         "RENAME TO archive_intact")
            conn.execute("CREATE TABLE review_correction_report_archive(wrong TEXT)")
        broken = self.client.get(base + "/analysis/studies", headers=self.headers)
        self.assertEqual(broken.status_code, 503, broken.text)
        self.assertEqual(broken.json()["detail"], _busy_detail())


class LegacyContextVersionTests(_Base):
    """S5：没有 workflow_state 表的库，所有算 context_version 的端点不得 500。

    端点分两类：更正命令族要求已登记属主（legacy 任务 403 是权限口径，不是
    500）；研究图端点对 legacy 任务可用。两类都必须「首个请求不 500」。

    **本文件不设 ``REVIEWFLOW_MODE``**（复审 R1 的 M-3：其它模块在收集期把
    server 模式留下了，本文件必须两种模式都自保）。产品在 server 模式下对
    legacy（无协作属主记录）任务的写入/协作类请求一律 fail-closed 409
    ``collaboration_owner_unset``（``main.py`` 的全局闸门）；desktop 模式下
    这类任务可见可用（403 权限口径 / 200 可读）。两条路径共同的硬不变量是
    **绝不 5xx**，各模式的期望分别断言。
    """

    def _server_mode(self) -> bool:
        return os.environ.get("REVIEWFLOW_MODE") == "server"

    def _legacy_task(self) -> tuple[str, Path]:
        """只有 task.json 的 legacy 任务（无属主记录、无筛选库）。"""
        task_id = "merge-legacy-" + uuid.uuid4().hex[:8]
        root = Path(main_mod.DATA_DIR) / "tasks" / task_id
        root.mkdir(parents=True, exist_ok=True)
        (root / "task.json").write_text(
            json.dumps({"task_id": task_id, "name": "merge legacy ctx"}),
            encoding="utf-8")
        return task_id, root

    def test_legacy_first_requests_never_500(self):
        task_id, root = self._legacy_task()
        base = f"/api/tasks/{task_id}"
        server = self._server_mode()
        # 研究图：desktop 首次 200 且 context_version 为 null（不是空串）；
        # server 下 legacy 任务被协作属主闸门先拦成 409（fail-closed 设计）。
        first = self.client.get(base + "/analysis/studies", headers=self.headers)
        self.assertLess(first.status_code, 500, first.text)
        if server:
            self.assertEqual(first.status_code, 409, first.text)
            self.assertEqual(first.json()["detail"]["error_code"],
                             "collaboration_owner_unset", first.text)
        else:
            self.assertEqual(first.status_code, 200, first.text)
            self.assertIsNone(first.json()["context_version"],
                              "无 workflow_state 必须如实给 null")
        # 更正命令族：desktop 权限口径 403；server 下同一 fail-closed 409。
        for path in ("/review-corrections/capabilities",
                     "/review-corrections/operations",
                     "/import-batches"):
            response = self.client.get(base + path, headers=self.headers)
            self.assertLess(response.status_code, 500,
                            (path, response.status_code, response.text))
            if server:
                self.assertEqual(response.status_code, 409,
                                 (path, response.status_code, response.text))
                self.assertEqual(response.json()["detail"]["error_code"],
                                 "collaboration_owner_unset",
                                 (path, response.text))
            else:
                self.assertEqual(response.status_code, 403,
                                 (path, response.status_code, response.text))
        # 第二次请求同样不 5xx（desktop 下库已被上一次懒建，仍可读）。
        again = self.client.get(base + "/analysis/studies", headers=self.headers)
        self.assertLess(again.status_code, 500, again.text)
        if not server:
            self.assertEqual(again.status_code, 200, again.text)
        self.assertIsNotNone(root, "legacy 目录仍在")

    def test_context_version_returns_unavailable_without_state_table(self):
        """根治点在 ``review_corrections.context_version`` 本身：无表给 None。

        构造「半迁移库」：迁移账本已有版本行（``workflow.migrate`` 会早返回、
        不会补建表），但 ``workflow_state`` 被删掉——这正是 B3a 复审 M-1 与
        裁定 D1-60 的共同根源（下游每个算版本的端点都会踩）。
        """
        task, _base = self.new_task("merge-s5b-" + uuid.uuid4().hex[:6])
        db = self.owner_db(task)
        db_mod.init_db(db)
        store_mod.migrate(db)
        corrections.migrate(db)
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("DROP TABLE workflow_state")
            present = conn.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
                "AND name='workflow_state'").fetchone()[0]
            self.assertEqual(present, 0)
        from coscreen import review_workflow as workflow
        with closing(workflow.connect(db)) as wf_conn:
            version = corrections.context_version(
                wf_conn, self.task_dir(task), db)
        self.assertEqual(version, {"token": None, "version": None,
                                   "catalog_revision": None}, version)
        # 对照：正常任务（已迁移）给不透明串，不是 None。
        normal, normal_base = self.new_task("merge-s5c-" + uuid.uuid4().hex[:6])
        self.upload(normal_base, "seed.ris",
                    ris("JOUR", "Version probe", "Journal V", source_key="V0"))
        caps = self.client.get(normal_base + "/review-corrections/capabilities",
                               headers=self.headers).json()
        self.assertIsInstance(caps["context_version"], str, caps)
        self.assertTrue(caps["context_version"], caps)


class ListStudiesConnectionTests(_Base):
    """S6：list_studies 复用调用方连接读归档键；读失败仍 503（失败即关闭）。"""

    def _seeded(self) -> tuple[str, Path]:
        task, base = self.new_task("merge-s6-" + uuid.uuid4().hex[:6])
        db = self.owner_db(task)
        db_mod.init_db(db)
        store_mod.migrate(db)
        corrections.migrate(db)
        db_mod.upsert_articles(db, [
            Article(zotero_key="R1", title="Report 1"),
            Article(zotero_key="R2", title="Report 2"),
        ], [])
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("INSERT INTO review_studies(id,label) VALUES('S1','Study 1')")
            conn.execute(
                "INSERT INTO review_reports(zotero_key,study_id) VALUES('R1','S1')")
            conn.execute("INSERT INTO review_reports(zotero_key,study_id) "
                         "VALUES('R2','S1')")
            conn.execute(
                "INSERT INTO review_correction_report_archive"
                "(report_id,operation_id,basis,archived_at) "
                "VALUES('R2','op-s6','withdrawn last source','t')")
        return task, db

    def test_list_studies_does_not_open_a_second_connection(self):
        task, db = self._seeded()
        opens = []
        real_connect = corrections.workflow.connect

        def counting_connect(path, **kwargs):
            opens.append((str(path), kwargs.get("read_only")))
            return real_connect(path, **kwargs)

        with mock.patch.object(corrections.workflow, "connect", counting_connect):
            studies = analysis_mod.list_studies(str(db), include_archived=False)
        self.assertEqual(len(opens), 0, opens)
        self.assertEqual([item["report_id"] for item in studies[0]["links"]],
                         ["R1"], studies)
        # 库缺表/读失败时**不得**多开连接去找归档（那样会绕过失败即关闭）。
        with mock.patch.object(corrections.workflow, "connect", counting_connect):
            archived = analysis_mod.list_studies(str(db), include_archived=True)
        self.assertEqual(len(opens), 0, opens)
        self.assertEqual(sorted(item["report_id"] for item in archived[0]["links"]),
                         ["R1", "R2"], archived)
        self.assertEqual(archived[0]["reports"], ["R1"], archived)

    def test_archive_read_failure_still_raises(self):
        task, db = self._seeded()
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("ALTER TABLE review_correction_report_archive "
                         "RENAME TO archive_intact")
            conn.execute("CREATE TABLE review_correction_report_archive(wrong TEXT)")
        with self.assertRaises(corrections.ArchiveUnavailable):
            analysis_mod.list_studies(str(db))


if __name__ == "__main__":
    unittest.main()
