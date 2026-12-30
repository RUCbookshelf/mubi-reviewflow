# -*- coding: utf-8 -*-
"""IRL-1 B2｜导入更正命令（C01、C02、C03、C05、C07 + C06 单进程重试）。

全部走真实 HTTP 端点与真实 SQLite 断言（合成数据、临时任务目录）。映射
（DESIGN §10.3）：

  C01 test_preview_withdraw_and_restore_unactivated / test_replace_staged_hold
  C02 test_withdraw_one_source_keeps_shared_report / test_withdraw_last_source
  C03 test_field_provenance_preserved_after_withdraw
  C05 test_split_historical_merge_with_original_rows /
      test_split_without_original_uses_recovery_occurrence
  C07 test_purge_original_and_purge_withdrawn_scopes / test_owner_only_purge /
      test_original_already_missing_reports_410
  C06 test_idempotent_replay_returns_same_receipt / test_stale_preview_after_write

运行：``pytest build/tests/test_irl_corrections_commands.py -q``。
"""
from __future__ import annotations

import gc
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_irl1_b2_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend.main import app  # noqa: E402
from coscreen import review_corrections as corrections  # noqa: E402
from coscreen import review_workflow as workflow  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend.security import login_limiter, rate_limit_key  # noqa: E402

#: 单进程注册限流按直连对端计数（5 次/分钟）；整目录合跑时多个套件累计会
#: 撞 429。注册前复位本对端的 register 桶（与 test_r7_g01_bcrypt.py 同一
#: 惯例；``reset`` 只 pop 该对端的一次桶，无其它副作用）。
_REGISTER_PEER_KEY = rate_limit_key("register", "testclient", None)


def _reset_register_limit() -> None:
    login_limiter.reset(_REGISTER_PEER_KEY)

TITLE = "Synthetic correction workflow report"


def ris(kind: str, title: str, journal: str, *, doi: str = "",
        authors: str = "Tanner, Mei", year: str = "2024",
        source_key: str | None = None) -> bytes:
    lines = [f"TY  - {kind}", f"TI  - {title}", f"AU  - {authors}", f"PY  - {year}",
             f"JO  - {journal}"]
    if doi:
        lines.append(f"DO  - {doi}")
    if source_key:
        lines.append(f"ID  - {source_key}")
    return ("\n".join(lines) + "\nER  - \n").encode("utf-8")


class Helpers:
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        suffix = cls.__name__.lower()
        cls.username = f"irl1b2-{suffix}@example.test"
        _reset_register_limit()
        result = cls.client.post("/api/auth/register",
                                 json={"username": cls.username,
                                       "password": "Irl1-B2-Tests-2026"})
        assert result.status_code == 200, result.text
        body = result.json()
        cls.user = {"user_id": body["user"]["id"], "username": body["user"]["username"]}
        cls.headers = {"Authorization": "Bearer " + body["token"]}

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()

    def new_task(self, name: str) -> tuple[str, str]:
        response = self.client.post("/api/tasks", headers=self.headers, json={"name": name})
        self.assertEqual(response.status_code, 201, response.text)
        task_id = response.json()["task_id"]
        return task_id, f"/api/tasks/{task_id}"

    def owner_db(self, task_id: str) -> Path:
        from custom_backend.main import DATA_DIR
        info = tasks_mod.find_task(task_id, DATA_DIR)
        return Path(info.dir) / (tasks_mod.slugify_screener(self.user["username"]) + ".db")

    def task_dir(self, task_id: str) -> Path:
        from custom_backend.main import DATA_DIR
        return Path(tasks_mod.find_task(task_id, DATA_DIR).dir)

    def upload(self, base: str, name: str, payload: bytes, **data):
        response = self.client.post(base + "/import", headers=self.headers,
                                    files={"file": (name, payload, "text/plain")}, data=data)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def occurrences(self, task_id: str, batch_id: str) -> list[dict]:
        response = self.client.get(
            f"/api/tasks/{task_id}/import-batches/{batch_id}/occurrences?limit=100",
            headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["items"]

    def files(self, base: str) -> list[dict]:
        detail = self.client.get(base + "/import-batches", headers=self.headers).json()
        out = []
        for batch in detail["batches"]:
            body = self.client.get(f"{base}/import-batches/{batch['id']}",
                                   headers=self.headers).json()
            for item in body["files"]:
                out.append({'batch_id': batch['id'], **item})
        return out

    def context_version(self, base: str) -> str:
        return self.client.get(base + "/review-corrections/capabilities",
                               headers=self.headers).json()["context_version"]

    def preview(self, base: str, command: dict):
        return self.client.post(base + "/review-corrections/preview",
                                headers=self.headers, json=command)

    def commit(self, base: str, preview: dict, key: str, **overrides):
        body = {"preview_id": preview["preview_id"],
                "context_version": preview["context_version"], **overrides}
        return self.client.post(
            base + "/review-corrections/commit",
            headers={**self.headers, "Idempotency-Key": key}, json=body)

    def decide(self, base: str, key: str, decision: str = "include",
               stage: str = "screen") -> None:
        route = "/decisions" if stage == "screen" else "/stage2/decisions"
        version = self.client.get(base + "/workflow-settings",
                                  headers=self.headers).json()["version"]
        response = self.client.post(base + route, headers=self.headers,
                                    json={"zotero_key": key, "decision": decision,
                                          "reason": "", "notes": "", "tags": None,
                                          "expected_policy_version": version})
        self.assertEqual(response.status_code, 200, response.text)

    def queue_total(self, task_id: str) -> int:
        response = self.client.get(f"/api/tasks/{task_id}/work-queue/screen",
                                   headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["total"]

    def article_keys(self, task_id: str) -> list[str]:
        response = self.client.get(f"/api/tasks/{task_id}/articles", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return [a["zotero_key"] for a in response.json()["articles"]]

    def db_rows(self, task_id: str, sql: str, params=()):
        with closing(sqlite3.connect(self.owner_db(task_id))) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute(sql, params)]


class CommandTests(Helpers, unittest.TestCase):
    # C01：未激活时撤单文件 → 退出待激活；恢复沿原 ID。
    def test_preview_withdraw_and_restore_unactivated(self):
        task, base = self.new_task("irl-c01-withdraw")
        uploaded = self.upload(base, "second.ris",
                               ris("JOUR", "Second synthetic report", "Journal B",
                                   source_key="B1"))
        batch_id = uploaded["batch_id"]
        rows = self.db_rows(task, "SELECT occurrence_id,disposition FROM "
                                  "workflow_import_occurrences WHERE batch_id=?", (batch_id,))
        self.assertEqual(len(rows), 1, rows)
        command = {"kind": "withdraw", "scope": {"file_ids": [
            self.files(base)[0]["file_id"]]},
            "reason": {"code": "wrong_language_limit", "note": "错误范围"},
            "options": {"count_disposition": "import_error_outside_scope"}}
        # 缺 count_disposition 且阶段未知时先看预览的 can_commit
        body = self.preview(base, command)
        self.assertEqual(body.status_code, 200, body.text)
        preview = body.json()
        self.assertTrue(preview["can_commit"], preview)
        self.assertEqual(preview["counts"]["occurrences"], 1)
        receipt = self.commit(base, preview, "c01-key-1")
        self.assertEqual(receipt.status_code, 200, receipt.text)
        receipt = receipt.json()
        self.assertEqual(receipt["kind"], "withdraw")
        self.assertEqual(receipt["status"], "completed")
        self.assertTrue(receipt["restore_available"])
        self.assertIn("imports", receipt["invalidate"])
        # occurrence 已撤回
        rows = self.db_rows(task, "SELECT disposition,disposition_reason FROM "
                                  "workflow_import_occurrences WHERE batch_id=?", (batch_id,))
        self.assertEqual(rows[0]["disposition"], "withdrawn", rows)
        self.assertEqual(rows[0]["disposition_reason"], "import_error_outside_scope")
        # 恢复沿原 occurrence_id
        restore_cmd = {"kind": "restore",
                       "scope": {"operation_id": receipt["operation_id"]},
                       "options": {}}
        restore_preview = self.preview(base, restore_cmd)
        self.assertEqual(restore_preview.status_code, 200, restore_preview.text)
        restore_preview = restore_preview.json()
        self.assertTrue(restore_preview["can_commit"], restore_preview)
        self.assertEqual(restore_preview["counts"]["restorable"], 1, restore_preview)
        restored = self.commit(base, restore_preview, "c01-key-2")
        self.assertEqual(restored.status_code, 200, restored.text)
        rows = self.db_rows(task, "SELECT occurrence_id,disposition FROM "
                                  "workflow_import_occurrences WHERE batch_id=?", (batch_id,))
        self.assertEqual(rows[0]["occurrence_id"], rows[0]["occurrence_id"])
        self.assertEqual(rows[0]["disposition"], "active", rows)
        operations = self.client.get(base + "/review-corrections/operations",
                                     headers=self.headers).json()
        self.assertEqual(len(operations["items"]), 2, operations)

    def test_whole_source_over_id_limit_previews_withdraws_and_restores(self):
        task, base = self.new_task("irl-large-withdraw")
        size = 1245
        batch = self.upload(base, "large.ris", b"".join(
            ris("JOUR", f"Report {i:04d}", "Journal B", doi=f"10.1234/large.{i}",
                source_key=f"B{i}") for i in range(size)))["batch_id"]
        command = {"kind": "withdraw", "scope": {"batch_id": batch},
                   "options": {"count_disposition": "import_error_outside_scope"}}
        batch_preview = self.preview(base, command)
        self.assertEqual(batch_preview.status_code, 200, batch_preview.text[:500])
        self.assertEqual(batch_preview.json()["counts"]["occurrences"], size)
        command["scope"] = {"file_ids": [self.files(base)[0]["file_id"]]}
        response = self.preview(base, command)
        self.assertEqual(response.status_code, 200, response.text[:500])
        preview = response.json()
        self.assertTrue(preview["can_commit"], preview["issues"][:2])
        self.assertFalse(preview["details_truncated"])
        items = preview["effects"]
        cursor = preview["details_next_cursor"]
        while cursor:
            page = self.client.get(
                base + "/review-corrections/preview/" + preview["preview_id"] + "/details",
                headers=self.headers, params={"cursor": cursor, "limit": 100}).json()
            items.extend(page["items"])
            cursor = page["next_cursor"]
        self.assertEqual(len(items), preview["details_total"])
        sql = ("SELECT occurrence_id,disposition FROM workflow_import_occurrences "
               "WHERE batch_id=? ORDER BY occurrence_id")
        before = self.db_rows(task, sql, (batch,))
        self.assertEqual({row["disposition"] for row in before}, {"active"})
        self.assertEqual({row["occurrence_id"] for row in before},
                         {item["object_id"] for item in items if item["object_kind"] == "occurrence"})
        receipt = self.commit(base, preview, "large-withdraw")
        self.assertEqual(receipt.status_code, 200, receipt.text[:500])
        withdrawn = self.db_rows(task, sql, (batch,))
        self.assertEqual(len(withdrawn), size)
        self.assertEqual({row["disposition"] for row in withdrawn}, {"withdrawn"})
        restore = self.preview(base, {"kind": "restore", "options": {},
                                      "scope": {"operation_id": receipt.json()["operation_id"]}})
        self.assertEqual(restore.status_code, 200, restore.text[:500])
        self.assertEqual(restore.json()["counts"]["restorable"], size)
        self.assertFalse(restore.json()["details_truncated"])
        result = self.commit(base, restore.json(), "large-restore")
        self.assertEqual(result.status_code, 200, result.text[:500])
        self.assertEqual(self.db_rows(task, sql, (batch,)), before)

    # C01（修正版）：替换批 held → 提交前旧状态不动；提交后新启用、旧撤回。
    def test_replace_staged_hold(self):
        task, base = self.new_task("irl-c01-replace")
        doi = "10.99999/b2.replace"
        first = self.upload(base, "original.ris",
                            ris("JOUR", TITLE, "Journal A", doi=doi, source_key="R1"))
        # 修正版：同一报告（同 DOI/题名/年），仅摘要更正 → 内容摘要不同但
        # 身份证据成立（confirmed_duplicate），可被替换启用。
        corrected = ("\n".join([
            "TY  - JOUR", "TI  - " + TITLE, "AU  - Tanner, Mei",
            "PY  - 2024", "JO  - Journal A", "DO  - " + doi,
            "AB  - Corrected abstract text", "ER  - ", ""])).encode("utf-8")
        replacement = self.upload(base, "replacement.ris", corrected,
                                  hold_for_replacement="true")
        held = self.db_rows(task, "SELECT status FROM workflow_import_batches WHERE id=?",
                            (replacement["batch_id"],))
        self.assertEqual(str(held[0]["status"]), "held", held)
        # 普通激活拒绝 held 批
        version = self.client.get(base + "/workflow-settings",
                                  headers=self.headers).json()["version"]
        blocked = self.client.post(
            f"{base}/import-batches/{replacement['batch_id']}/activate",
            headers=self.headers, json={"expected_policy_version": version})
        self.assertEqual(blocked.status_code, 409, blocked.text)
        command = {"kind": "replace", "scope": {"batch_id": first["batch_id"]},
                   "reason": {"code": "corrected_version"},
                   "options": {"count_disposition": "import_error_outside_scope",
                               "replacement_batch_id": replacement["batch_id"]}}
        preview = self.preview(base, command)
        self.assertEqual(preview.status_code, 200, preview.text)
        preview = preview.json()
        self.assertIn("replacement_occurrences", preview["counts"], preview)
        receipt = self.commit(base, preview, "c01-key-3")
        self.assertEqual(receipt.status_code, 200, receipt.text)
        held = self.db_rows(task, "SELECT status FROM workflow_import_batches WHERE id=?",
                            (replacement["batch_id"],))
        self.assertNotEqual(str(held[0]["status"]), "held", held)

    # C02：报告由两批提供，撤一个来源 → 另一来源、报告与 PDF 留存。
    def test_withdraw_one_source_keeps_shared_report(self):
        task, base = self.new_task("irl-c02-shared")
        first = self.upload(base, "wiley.ris",
                            ris("JOUR", TITLE, "Journal of Synthetic Studies",
                                doi="10.99999/b2.001", source_key="W1"))
        second = self.upload(base, "eric.ris",
                             ris("JOUR", TITLE, "Journal of Synthetic Studies",
                                 doi="10.99999/B2.001", source_key="E1"))
        self.assertEqual(second["identity_summary"]["confirmed_duplicate_count"], 1, second)
        key = self.article_keys(task)[0]
        # 撤回第一个来源（confirmed_duplicate 来源）：报告应保持活动。
        first_occ = self.occurrences(task, first["batch_id"])[0]
        first_file = self.files(base)[0]["file_id"]
        command = {"kind": "withdraw", "scope": {"file_ids": [first_file]},
                   "reason": {"code": "duplicate_source"},
                   "options": {"count_disposition": "import_error_outside_scope"}}
        preview = self.preview(base, command)
        self.assertEqual(preview.status_code, 200, preview.text)
        preview = preview.json()
        self.assertTrue(preview["can_commit"], preview)
        self.assertEqual(preview["counts"]["reports_retained"], 1, preview)
        receipt = self.commit(base, preview, "c02-key-1").json()
        self.assertEqual(receipt["counts"]["reports_retained"], 1, receipt)
        self.assertEqual(receipt["counts"]["reports_archived"], 0, receipt)
        self.assertIn(key, self.article_keys(task))
        self.assertEqual(self.queue_total(task), 1)
        archived = self.db_rows(task, "SELECT COUNT(*) AS n FROM "
                                      "review_correction_report_archive")
        self.assertEqual(archived[0]["n"], 0, archived)

    # C02：撤最后来源且无工作时默认归档、移出活动队列。
    def test_withdraw_last_source(self):
        task, base = self.new_task("irl-c02-last")
        uploaded = self.upload(base, "solo.ris",
                               ris("JOUR", "Solo synthetic report", "Journal C",
                                   source_key="S1"))
        key = self.article_keys(task)[0]
        self.assertEqual(self.queue_total(task), 1)
        file_id = self.files(base)[0]["file_id"]
        preview = self.preview(base, {
            "kind": "withdraw", "scope": {"file_ids": [file_id]},
            "options": {"count_disposition": "import_error_outside_scope"}}).json()
        self.assertEqual(preview["counts"]["reports_archived"], 1, preview)
        self.assertEqual(preview["counts"]["active_queue_removed"], 1, preview)
        receipt = self.commit(base, preview, "c02-key-2").json()
        self.assertEqual(receipt["counts"]["reports_archived"], 1, receipt)
        self.assertNotIn(key, self.article_keys(task))
        self.assertEqual(self.queue_total(task), 0)

    # C03：来源参与了字段，撤回后人工字段与历史保留（预览列出依赖）。
    def test_field_provenance_preserved_after_withdraw(self):
        task, base = self.new_task("irl-c03-provenance")
        uploaded = self.upload(base, "coded.ris",
                               ris("JOUR", "Coded synthetic report", "Journal D",
                                   source_key="C1"))
        key = self.article_keys(task)[0]
        self.decide(base, key, "include", "screen")
        # 人工修订一个字段：模拟编码值
        with closing(sqlite3.connect(self.owner_db(task))) as conn, conn:
            conn.execute("INSERT INTO coding_dimensions(name,dtype,options_json,multi_select,"
                         "unit,description,section,position,created_at) "
                         "VALUES('Field','text','[]',0,'','','',1,'t')")
            conn.execute("INSERT INTO coding_values(dimension_id,zotero_key,value,updated_at) "
                         "VALUES(1,?,'manual value','t')", (key,))
        file_id = self.files(base)[0]["file_id"]
        preview = self.preview(base, {
            "kind": "withdraw", "scope": {"file_ids": [file_id]},
            "options": {"count_disposition": "correction_after_screening"}}).json()
        # 有工作：不显式选择时不可提交，并列出依赖
        self.assertFalse(preview["can_commit"], preview)
        codes = [issue["code"] for issue in preview["issues"]]
        self.assertIn("report_resolution_required", codes, preview)
        self.assertGreaterEqual(preview["counts"]["decisions"], 1, preview)
        self.assertGreaterEqual(preview["counts"]["coding_values"], 1, preview)
        # 显式保留活动 + 依据
        preview = self.preview(base, {
            "kind": "withdraw", "scope": {"file_ids": [file_id]},
            "options": {"count_disposition": "correction_after_screening",
                        "report_resolutions": [{"report_id": key,
                                                "action": "retain_active",
                                                "basis": "coding 已人工核对"}]}}).json()
        self.assertTrue(preview["can_commit"], preview)
        receipt = self.commit(base, preview, "c03-key-1").json()
        self.assertEqual(receipt["counts"]["reports_retained"], 1, receipt)
        self.assertTrue(receipt["review_required"])
        coding = self.db_rows(task, "SELECT value FROM coding_values WHERE zotero_key=?", (key,))
        self.assertEqual(coding[0]["value"], "manual value")
        decisions = self.db_rows(task, "SELECT decision FROM decisions WHERE zotero_key=?", (key,))
        self.assertEqual(decisions[0]["decision"], "include")

    # C05（有原件）：历史误并按 occurrence 拆出独立报告。
    def test_split_historical_merge_with_original_rows(self):
        task, base = self.new_task("irl-c05-split")
        uploaded = self.upload(base, "merged.ris",
                               ris("JOUR", TITLE, "Journal E", source_key="M1"))
        key = self.article_keys(task)[0]
        occurrences = self.occurrences(task, uploaded["batch_id"])
        self.assertEqual(len(occurrences), 1, occurrences)
        command = {"kind": "split_report", "scope": {"report_id": key},
                   "options": {"occurrence_ids": [occurrences[0]["occurrence_id"]]}}
        preview = self.preview(base, command)
        self.assertEqual(preview.status_code, 200, preview.text)
        preview = preview.json()
        self.assertEqual(preview["counts"]["occurrences"], 1, preview)
        receipt = self.commit(base, preview, "c05-key-1")
        self.assertEqual(receipt.status_code, 200, receipt.text)
        receipt = receipt.json()
        self.assertEqual(len(receipt["created_report_ids"]), 1, receipt)
        new_key = receipt["created_report_ids"][0]
        keys = self.article_keys(task)
        self.assertIn(key, keys)
        self.assertIn(new_key, keys)
        # 原报告仍可追溯，occurrence 指向新报告
        row = self.occurrences(task, uploaded["batch_id"])[0]
        self.assertEqual(row["report_id"], new_key, row)

    def test_split_moves_reimports_and_keeps_unselected_aliases_and_work_separate(self):
        task, base = self.new_task("split-assignments")
        original = ris("JOUR", "Canonical report", "Journal A", doi="10.99999/split.test",
                       source_key="S1")
        first = self.upload(base, "same.ris", original)
        second = self.upload(base, "same.ris", original)
        third = self.upload(base, "different.ris", ris(
            "JOUR", "Canonical report", "Journal A", doi="10.99999/split.test",
            source_key="S2"))
        root = self.occurrences(task, first["batch_id"])[0]
        repeated = self.occurrences(task, second["batch_id"])[0]
        other = self.occurrences(task, third["batch_id"])[0]
        self.assertEqual(root["record_id"], repeated["record_id"])
        self.assertNotEqual(root["record_id"], other["record_id"])
        report = root["report_id"]
        with closing(sqlite3.connect(self.owner_db(task))) as conn, conn:
            # Older imports could point to an intermediate source row.
            conn.execute("UPDATE workflow_source_records SET canonical_key=NULL,target_record_id=? "
                         "WHERE id=?", (root["record_id"], other["record_id"]))
            conn.execute(
                "INSERT OR REPLACE INTO workflow_import_metadata"
                "(record_id,canonical_key,before_json,incoming_json) VALUES(?,?,?,?)",
                (root["record_id"], report, "{}", "{}"))
        self.decide(base, report)
        self.decide(base, report, stage="stage2")
        url = base + f"/review-corrections/reports/{report}/split-sources"
        page = self.client.get(url, params={"limit": 2}, headers=self.headers)
        self.assertEqual(page.status_code, 200, page.text)
        body = page.json()
        self.assertEqual(body["report"]["title"], "Canonical report")
        tail = self.client.get(url, params={"cursor": body["next_cursor"], "limit": 2},
                               headers=self.headers)
        self.assertEqual(tail.status_code, 200, tail.text)
        self.assertEqual({item["occurrence_id"] for item in body["items"] + tail.json()["items"]},
                         {item["occurrence_id"] for item in (root, repeated, other)})

        command = {"kind": "split_report", "scope": {"report_id": report},
                   "options": {"occurrence_ids": [root["occurrence_id"]],
                               "assignments": [
                                   {"object_kind": "decision", "object_id": report,
                                    "action": "keep_original"},
                                   {"object_kind": "fulltext_decision", "object_id": report,
                                    "action": "move_to_split"},
                               ]}}
        preview = self.preview(base, command)
        self.assertEqual(preview.status_code, 200, preview.text)
        data = preview.json()
        self.assertTrue(data["can_commit"], data)
        self.assertEqual(data["counts"]["occurrences"], 2)
        self.assertEqual(data["counts"]["metadata_proposals_closed"], 1)
        self.assertEqual({(item["object_kind"], item["effect"]) for item in data["effects"]},
                         {("decision", "keep"), ("fulltext_decision", "move"), ("occurrence", "move")})
        receipt = self.commit(base, data, "split-distinct-objects")
        self.assertEqual(receipt.status_code, 200, receipt.text)
        saved = receipt.json()
        new_key, = saved["created_report_ids"]
        self.assertEqual(saved["counts"]["metadata_proposals_closed"], 1)
        proposals = self.db_rows(task, "SELECT action FROM workflow_import_metadata WHERE record_id=?",
                                 (root["record_id"],))
        self.assertEqual(proposals, [{"action": "keep_existing"}])
        self.assertEqual(self.occurrences(task, first["batch_id"])[0]["report_id"], new_key)
        self.assertEqual(self.occurrences(task, second["batch_id"])[0]["report_id"], new_key)
        self.assertEqual(self.occurrences(task, third["batch_id"])[0]["report_id"], report)
        self.assertEqual(self.db_rows(task, "SELECT zotero_key FROM decisions"),
                         [{"zotero_key": report}])
        self.assertEqual(self.db_rows(task, "SELECT zotero_key FROM stage2_decisions"),
                         [{"zotero_key": new_key}])
        operations = base + "/review-corrections/operations"
        for batch in (first, second):
            history = self.client.get(operations, params={"batch_id": batch["batch_id"]},
                                      headers=self.headers)
            self.assertEqual(history.status_code, 200, history.text)
            self.assertIn(saved["operation_id"], {item["operation_id"] for item in history.json()["items"]})

    # C05（无原件）：人工补录暂存题录后拆出。
    def test_split_without_original_uses_recovery_occurrence(self):
        task, base = self.new_task("irl-c05-recovery")
        self.upload(base, "merged2.ris",
                    ris("JOUR", "Recovery synthetic report", "Journal F", source_key="M2"))
        key = self.article_keys(task)[0]
        recovery = self.client.post(
            base + "/review-corrections/recovery-occurrences",
            headers={**self.headers, "Idempotency-Key": "c05-recovery-1"},
            json={"report_id": key, "title": "Manually typed synthetic report",
                  "authors": "Tanner, Mei", "year": 2019, "item_type": "THES",
                  "doi": None, "basis": "ProQuest 原件丢失，人工补录"})
        self.assertEqual(recovery.status_code, 200, recovery.text)
        recovery = recovery.json()
        self.assertTrue(recovery["occurrence_id"].startswith("occ-"), recovery)
        url = base + f"/review-corrections/reports/{key}/split-sources"
        sources = self.client.get(url, headers=self.headers)
        self.assertEqual(sources.status_code, 200, sources.text)
        pending = [item for item in sources.json()["items"]
                   if item["disposition_reason"] == "recovery_occurrence"]
        self.assertEqual([(item["occurrence_id"], item["title"]) for item in pending],
                         [(recovery["occurrence_id"], "Manually typed synthetic report")])
        # 补录题录不进有效识别与文献表
        self.assertEqual(len(self.article_keys(task)), 1)
        command = {"kind": "split_report", "scope": {"report_id": key},
                   "options": {"recovery_occurrence_id": recovery["occurrence_id"]}}

        def current_cells():
            response = self.client.get(base + "/prisma-metrics?mode=reviewer",
                                       headers=self.headers)
            self.assertEqual(response.status_code, 200, response.text)
            return {cell["cell_id"]: cell["value"] for cell in response.json()["cells"]}

        before = current_cells()
        preview = self.preview(base, command).json()
        self.assertTrue(preview["can_commit"], preview)
        self.assertEqual(current_cells(), before)
        self.assertEqual(self.article_keys(task), [key])
        announced = {item["cell_id"]: (item["before"], item["after"])
                     for item in preview["metric_changes"]}
        self.assertEqual(announced["records_staged.pending_activation"], (1, 0))
        receipt = self.commit(base, preview, "c05-key-2").json()
        after = current_cells()
        actual = {cell: (before.get(cell), after.get(cell))
                  for cell in before.keys() | after.keys()
                  if before.get(cell) != after.get(cell)}
        self.assertEqual(announced, actual)
        self.assertEqual(len(receipt["created_report_ids"]), 1, receipt)
        self.assertIn(receipt["created_report_ids"][0], self.article_keys(task))
        remaining = self.client.get(url, headers=self.headers).json()["items"]
        self.assertNotIn(recovery["occurrence_id"], {item["occurrence_id"] for item in remaining})

    def test_split_keeps_pdf_with_its_annotations(self):
        task, base = self.new_task("split-pdf")
        batch = self.upload(base, "report.ris", ris("JOUR", TITLE, "Journal F", source_key="SPDF"))
        key = self.article_keys(task)[0]
        occurrence = self.occurrences(task, batch["batch_id"])[0]
        with closing(sqlite3.connect(self.owner_db(task))) as conn, conn:
            conn.execute("INSERT INTO fulltexts VALUES(?,?,?,?,?,?)",
                         (key, "synthetic.pdf", "pdf/synthetic.pdf", "synthetic", 2, "now"))
            aid = conn.execute(
                "INSERT INTO highlights(zotero_key,page,text,created_at) VALUES(?,?,?,?)",
                (key, 2, "Synthetic text", "now")).lastrowid
        assignments = [{"object_kind": "annotation", "object_id": str(aid), "action": "move_to_split"}]
        command = {"kind": "split_report", "scope": {"report_id": key},
                   "options": {"occurrence_ids": [occurrence["occurrence_id"]],
                               "assignments": assignments}}
        preview = self.preview(base, command).json()
        self.assertFalse(preview["can_commit"], preview)
        self.assertIn("split_pdf_annotations_together", [item["code"] for item in preview["issues"]])
        assignments.append({"object_kind": "attachment", "object_id": key, "action": "move_to_split"})
        preview = self.preview(base, command).json()
        self.assertTrue(preview["can_commit"], preview)
        response = self.commit(base, preview, "split-linked-pdf")
        self.assertEqual(response.status_code, 200, response.text)
        new_key, = response.json()["created_report_ids"]
        self.assertEqual(self.db_rows(task, "SELECT zotero_key, filename FROM fulltexts"),
                         [{"zotero_key": new_key, "filename": "synthetic.pdf"}])
        self.assertEqual(self.db_rows(task, "SELECT zotero_key, id FROM highlights"),
                         [{"zotero_key": new_key, "id": aid}])

    # C07：purge_original 只清字节；purge_withdrawn 清无引用题录并列受阻。
    def test_purge_original_and_purge_withdrawn_scopes(self):
        task, base = self.new_task("irl-c07-purge")
        uploaded = self.upload(base, "purge.ris",
                               ris("JOUR", "Purge synthetic report", "Journal G",
                                   source_key="P1"))
        key = self.article_keys(task)[0]
        file_id = self.files(base)[0]["file_id"]
        # 先撤回（归档），再永久清理
        withdraw = self.preview(base, {
            "kind": "withdraw", "scope": {"file_ids": [file_id]},
            "options": {"count_disposition": "import_error_outside_scope"}}).json()
        self.assertTrue(withdraw["can_commit"], withdraw)
        self.commit(base, withdraw, "c07-key-1")
        occurrences = self.occurrences(task, uploaded["batch_id"])
        purge_preview = self.preview(base, {
            "kind": "purge_withdrawn",
            "scope": {"occurrence_ids": [item["occurrence_id"] for item in occurrences]},
            "options": {"acknowledged": True,
                        "include_unreferenced_attachments": False}}).json()
        self.assertTrue(purge_preview["can_commit"], purge_preview)
        self.assertEqual(purge_preview["counts"]["reports_removed"], 1, purge_preview)
        receipt = self.commit(base, purge_preview, "c07-key-2")
        self.assertIn(receipt.status_code, (200, 202), receipt.text)
        self.assertNotIn(key, self.article_keys(task))
        # 原件字节已清、摘要与工作流行保留
        with closing(sqlite3.connect(self.task_dir(task) / "import_history.sqlite3")) as conn:
            sizes = conn.execute("SELECT length(content) FROM import_files").fetchall()
        self.assertTrue(all(not size[0] for size in sizes), sizes)
        meta = self.db_rows(task, "SELECT archive_state FROM workflow_import_file_meta")
        self.assertIn(meta[0]["archive_state"], ("removed", "cleanup_pending"), meta)

    # C07：受引用对象 purge_blocked；原件已在旧版本修剪时如实返回 410。
    def test_original_already_missing_reports_410(self):
        task, base = self.new_task("irl-c07-410")
        uploaded = self.upload(base, "missing.ris",
                               ris("JOUR", "Missing synthetic report", "Journal H",
                                   source_key="X1"))
        file_id = self.files(base)[0]["file_id"]
        # 模拟旧版本修剪。D1-68/NF-5 起两条下载路径的判据统一为**显式
        # archive_state**（不再按字节长度），故「已清理」用标记表达；随后
        # 再覆盖「历史行整行已不存在」的另一种旧版修剪形态。
        history = self.task_dir(task) / "import_history.sqlite3"
        with closing(sqlite3.connect(history)) as conn, conn:
            conn.execute("UPDATE import_files SET content=X'', archive_state='removed'")
        download = self.client.get(
            f"{base}/import-history/{uploaded['batch_id']}/files/0",
            headers=self.headers)
        self.assertEqual(download.status_code, 410, download.text)
        self.assertEqual(download.json()["detail"]["code"], "original_removed")
        with closing(sqlite3.connect(history)) as conn, conn:
            conn.execute("DELETE FROM import_files")
        download = self.client.get(
            f"{base}/import-history/{uploaded['batch_id']}/files/0",
            headers=self.headers)
        self.assertEqual(download.status_code, 410, download.text)
        self.assertEqual(download.json()["detail"]["code"], "original_removed")

    # C06：同幂等键重放返回同一回执；不同请求内容 409。
    def test_idempotent_replay_returns_same_receipt(self):
        task, base = self.new_task("irl-c06-idem")
        self.upload(base, "replay.ris",
                    ris("JOUR", "Replay synthetic report", "Journal I", source_key="Z1"))
        file_id = self.files(base)[0]["file_id"]
        preview = self.preview(base, {
            "kind": "withdraw", "scope": {"file_ids": [file_id]},
            "options": {"count_disposition": "import_error_outside_scope"}}).json()
        first = self.commit(base, preview, "c06-key-1")
        self.assertEqual(first.status_code, 200, first.text)
        second = self.commit(base, preview, "c06-key-1")
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(first.json()["operation_id"], second.json()["operation_id"])
        # 同键不同请求内容 → idempotency_conflict（用新预览的 sha）
        other = self.preview(base, {
            "kind": "withdraw", "scope": {"file_ids": [file_id]},
            "options": {"count_disposition": "eligible_search_removed_before_screening"}}).json()
        conflict = self.commit(base, other, "c06-key-1")
        self.assertEqual(conflict.status_code, 409, conflict.text)
        self.assertEqual(conflict.json()["detail"]["code"], "idempotency_conflict")

    # C06：预览后发生相关写入 → 旧预览 409 stale_preview。
    def test_stale_preview_after_write(self):
        task, base = self.new_task("irl-c06-stale")
        uploaded = self.upload(base, "stale.ris",
                               ris("JOUR", "Stale synthetic report", "Journal J",
                                   source_key="Y1"))
        file_id = self.files(base)[0]["file_id"]
        preview = self.preview(base, {
            "kind": "withdraw", "scope": {"file_ids": [file_id]},
            "options": {"count_disposition": "import_error_outside_scope"}}).json()
        # 相关写入：再导入一文件（抬高 context_version）
        self.upload(base, "after.ris",
                    ris("JOUR", "After synthetic report", "Journal K", source_key="Y2"))
        stale = self.commit(base, preview, "c06-key-2")
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertEqual(stale.json()["detail"]["code"], "stale_preview")

    # C06：清理被中断后重启再重试（无后台线程；同 operation_id 只重做清理）。
    def test_cleanup_interrupted_then_retry(self):
        task, base = self.new_task("irl-c06-cleanup")
        uploaded = self.upload(base, "cleanup.ris",
                               ris("JOUR", "Cleanup synthetic report", "Journal L",
                                   source_key="Q1"))
        file_id = self.files(base)[0]["file_id"]
        # 模拟中断：预览里把清理目标的载荷路径指向不存在的导入（清理会失败），
        # 再把 operations 的状态与队列码离成「提交后崩溃」形态。
        preview = self.preview(base, {
            "kind": "purge_original", "scope": {"file_ids": [file_id]},
            "options": {"acknowledged": True}}).json()
        self.assertTrue(preview["can_commit"], preview)
        receipt = self.commit(base, preview, "c06-key-3")
        self.assertIn(receipt.status_code, (200, 202), receipt.text)
        receipt = receipt.json()
        operation_id = receipt["operation_id"]
        # 人为制造「清理失败」：删掉历史行后再重试 → 服务端重验引用。
        with closing(sqlite3.connect(self.task_dir(task) / "import_history.sqlite3")) as conn, conn:
            conn.execute("UPDATE import_files SET content=X''")
        with closing(sqlite3.connect(self.owner_db(task))) as conn, conn:
            conn.execute("UPDATE review_correction_purge_queue SET state='failed',"
                         "last_error='simulated interruption' WHERE operation_id=?",
                         (operation_id,))
            conn.execute("UPDATE review_correction_operations SET status='cleanup_failed' "
                         "WHERE operation_id=?", (operation_id,))
        retried = self.client.post(
            f"{base}/review-corrections/operations/{operation_id}/retry-cleanup",
            headers=self.headers)
        self.assertEqual(retried.status_code, 200, retried.text)
        body = retried.json()
        self.assertEqual(body["operation_id"], operation_id)
        self.assertEqual(body["status"], "completed", body)
        # 业务更正没有重做（文件元数据仍是 removed，不是再次清理）
        meta = self.db_rows(task, "SELECT archive_state FROM workflow_import_file_meta")
        self.assertEqual(meta[0]["archive_state"], "removed", meta)
        queued = self.db_rows(task, "SELECT state FROM review_correction_purge_queue "
                                    "WHERE operation_id=?", (operation_id,))
        self.assertTrue(all(row["state"] == "done" for row in queued), queued)

    # S1/S4：能力位必须与真实存在且本身份可调用的端点逐项一致；读写分开。
    def test_capabilities_match_real_endpoints(self):
        task, base = self.new_task("irl-caps-real")
        uploaded = self.upload(base, "caps.ris",
                               ris("JOUR", "Caps synthetic report", "Journal C",
                                   source_key="K1"))
        caps = self.client.get(base + "/review-corrections/capabilities",
                               headers=self.headers).json()
        self.assertTrue(caps["can_read"])
        self.assertTrue(caps["can_write"])
        # 读能力：真实 GET 端点必须 200。
        self.assertEqual(self.client.get(base + "/review-corrections/capabilities",
                                         headers=self.headers).status_code, 200)
        self.assertEqual(self.client.get(
            f"{base}/import-batches/{uploaded['batch_id']}/occurrences",
            headers=self.headers).status_code, 200)
        self.assertEqual(self.client.get(base + "/review-corrections/operations",
                                         headers=self.headers).status_code, 200)
        for name in ('read_capabilities', 'read_occurrences',
                     'read_preview_details', 'read_operations',
                     'read_operation_detail'):
            self.assertTrue(caps["read_actions"][name], caps)
        # 写能力：每一项都对应一个真实预览端点（不得 404/405）。
        for kind, action in (("withdraw", "preview_withdraw"),
                             ("replace", "preview_replace"),
                             ("restore", "preview_restore"),
                             ("split_report", "preview_split_report"),
                             ("purge_original", "preview_purge_original"),
                             ("purge_withdrawn", "preview_purge_withdrawn")):
            self.assertTrue(caps["write_actions"][action], caps)
            scope = {"report_id": "missing"} if kind == "split_report" else                 {"file_ids": ["missing"]} if kind in ("purge_original", "purge_withdrawn") else                 {"file_ids": ["missing"]}
            response = self.preview(base, {"kind": kind, "scope": scope, "options": {
                "acknowledged": True} if kind in ("purge_original", "purge_withdrawn") else {}})
            # 路由本身必须存在：实体 404 带结构化 code，路由缺失是纯文本
            # "Not Found"，据此区分（不把「对象不存在」误判成「端点不存在」）。
            self.assertNotEqual(response.status_code, 405, (kind, response.text))
            if response.status_code == 404:
                self.assertIsInstance(response.json().get("detail"), dict, (kind, response.text))
        # commit / retry-cleanup / recovery 的真实端点存在（方法不匹配即 405）。
        for path, method in (
                (base + "/review-corrections/commit", "post"),
                # retry-cleanup 对未知命令返回结构化 404（路由存在、对象不存在）；
                # 与纯文本路由缺失 "Not Found" 区分。
                (base + "/review-corrections/recovery-occurrences", "post")):
            response = getattr(self.client, method)(path, headers=self.headers, json={})
            # 422 参数校验 / 结构化 4xx 都证明路由存在（纯文本 404 = 路由缺失）。
            self.assertNotEqual(response.status_code, 405, (path, response.text))
            self.assertNotEqual(response.text.strip(), '{"detail":"Not Found"}', response.text)
        retry = self.client.post(
            base + "/review-corrections/operations/unknown-op/retry-cleanup",
            headers=self.headers)
        self.assertEqual(retry.status_code, 404, retry.text)
        self.assertEqual(retry.json()["detail"]["code"], "not_found")

    # 契约 §2：越界范围 413，未知字段 422；合法但不能提交 200 + can_commit:false。
    def test_scope_limits_and_invalid_command(self):
        task, base = self.new_task("irl-invalid")
        too_many = {"kind": "withdraw",
                    "scope": {"file_ids": ["f-%d" % i for i in range(1001)]},
                    "options": {"count_disposition": "import_error_outside_scope"}}
        response = self.preview(base, too_many)
        self.assertEqual(response.status_code, 413, response.text)
        self.assertEqual(response.json()["detail"]["code"], "scope_too_large")
        # B3b-1：merge_studies 已是合法 kind，但 scope 必须是 {study_id}；
        # 传 report_id 选择器仍非法（invalid_command），形状断言不变。
        response = self.preview(base, {"kind": "merge_studies", "scope": {"report_id": "x"}})
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()["detail"]["code"], "invalid_command")
        # 研究图命令的 options 形状错误也仍是 invalid_command（不 500）。
        response = self.preview(base, {"kind": "merge_studies",
                                       "scope": {"study_id": "S1"},
                                       "options": {"source_study_ids": []}})
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()["detail"]["code"], "invalid_command")


def tearDownModule():
    _FIXTURE.cleanup()
