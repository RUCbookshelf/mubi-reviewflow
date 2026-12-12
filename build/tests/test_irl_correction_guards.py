# -*- coding: utf-8 -*-
"""导入更正模块的守卫与回执口径（HTTP 端点 + 真实 SQLite 断言，合成数据）。

覆盖四组行为：

* 永久清理的原件共用保护：条目级清理不得把同文件在用记录的原件列为清理
  目标；预览与执行同一判据；提交事务重验引用；清理重试同样拒绝。
* 可恢复标志：从最新操作与当前状态派生，并给出冲突原因。
* 预览与回执的 ``counts`` 同义：``<对象>`` 是实际新建/迁移/标记数，
  ``<对象>_affected`` 是涉及的对象数。
* 人工补录的来源：补录时可选择任务来源；历史未记录行经预览 → 提交补记；
  真正未知时保持未记录并如实提示。

运行：``pytest build/tests/test_irl_correction_guards.py -q``。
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
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_correction_guards_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend.main import app  # noqa: E402
from coscreen import review_corrections as corrections  # noqa: E402
from coscreen import review_workflow as workflow  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend.security import login_limiter, rate_limit_key  # noqa: E402

_REGISTER_PEER_KEY = rate_limit_key("register", "testclient", None)
UNASSIGNED = "00000000-0000-0000-0000-000000000000"
DEDUP_CELLS = ("duplicates_removed.db_registry", "duplicates_removed.other_sources")


def _reset_register_limit() -> None:
    login_limiter.reset(_REGISTER_PEER_KEY)


def ris(records) -> bytes:
    lines = []
    for index, (title, key) in enumerate(records, 1):
        lines += ["TY  - JOUR", f"TI  - {title}", "AU  - Tanner, Mei", "PY  - 2024",
                  "JO  - Journal G", f"DO  - 10.5555/guard.{key}", f"ID  - {key}", "ER  - ", ""]
    return "\n".join(lines).encode("utf-8")


def records(prefix: str, count: int) -> list[tuple[str, str]]:
    return [(f"Guard {prefix} record {index}", f"{prefix}{index}") for index in range(1, count + 1)]


class Helpers:
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.username = f"guards-{cls.__name__.lower()}@example.test"
        _reset_register_limit()
        result = cls.client.post("/api/auth/register",
                                 json={"username": cls.username, "password": "Guards-Tests-2026"})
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

    def task_dir(self, task_id: str) -> Path:
        from custom_backend.main import DATA_DIR
        return Path(tasks_mod.find_task(task_id, DATA_DIR).dir)

    def owner_db(self, task_id: str) -> Path:
        return self.task_dir(task_id) / (tasks_mod.slugify_screener(self.user["username"]) + ".db")

    def rows(self, task_id: str, sql: str, params=()) -> list[dict]:
        with closing(sqlite3.connect(self.owner_db(task_id))) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute(sql, params)]

    def upload(self, base: str, name: str, payload: bytes, **data) -> dict:
        response = self.client.post(base + "/import", headers=self.headers,
                                    files={"file": (name, payload, "text/plain")}, data=data or None)
        self.assertEqual(response.status_code == 200, True, response.text)
        return response.json()

    def occurrences(self, task_id: str, batch_id: str) -> list[dict]:
        response = self.client.get(
            f"/api/tasks/{task_id}/import-batches/{batch_id}/occurrences?limit=100", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["items"]

    def article_keys(self, task_id: str) -> list[str]:
        response = self.client.get(f"/api/tasks/{task_id}/articles", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return sorted(a["zotero_key"] for a in response.json()["articles"])

    def preview(self, base: str, command: dict):
        return self.client.post(base + "/review-corrections/preview", headers=self.headers, json=command)

    def commit(self, base: str, preview: dict, key: str):
        return self.client.post(base + "/review-corrections/commit",
                                headers={**self.headers, "Idempotency-Key": key},
                                json={"preview_id": preview["preview_id"],
                                      "context_version": preview["context_version"]})

    def run_command(self, base: str, command: dict, key: str):
        response = self.preview(base, command)
        self.assertEqual(response.status_code, 200, response.text)
        preview = response.json()
        self.assertTrue(preview["can_commit"], preview)
        receipt = self.commit(base, preview, key)
        self.assertIn(receipt.status_code, (200, 202), receipt.text)
        return preview, receipt.json()

    def withdraw(self, base: str, occurrence_ids: list[str], key: str):
        return self.run_command(base, {"kind": "withdraw", "scope": {"occurrence_ids": occurrence_ids},
                               "reason": {"code": "wrong_language_limit", "note": "synthetic"},
                               "options": {"count_disposition": "import_error_outside_scope"}}, key)

    def restore(self, base: str, operation_id: str, key: str):
        return self.run_command(base, {"kind": "restore", "scope": {"operation_id": operation_id},
                               "options": {}}, key)

    def purge_command(self, occurrence_ids: list[str]) -> dict:
        return {"kind": "purge_withdrawn", "scope": {"occurrence_ids": occurrence_ids},
                "reason": {"code": "synthetic", "note": "guard"},
                "options": {"acknowledged": True, "include_unreferenced_attachments": False}}

    def operations(self, base: str) -> list[dict]:
        response = self.client.get(base + "/review-corrections/operations?limit=100", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["items"]

    def original(self, task_id: str, history_id: str):
        response = self.client.get(f"/api/tasks/{task_id}/import-history/{history_id}/files/0",
                                   headers=self.headers)
        return response.status_code, hashlib.sha256(response.content).hexdigest()

    def settings(self, base: str) -> dict:
        return self.client.get(base + "/workflow-settings", headers=self.headers).json()

    def type_source(self, base: str, filename: str, source_type: str) -> str:
        settings = self.settings(base)
        source = next(s for s in settings["sources"] if s["name"] == filename)
        response = self.client.put(base + "/sources/" + source["id"], headers=self.headers,
                                   json={"name": filename, "active": True, "source_type": source_type,
                                         "expected_version": settings["version"]})
        self.assertEqual(response.status_code, 200, response.text)
        return source["id"]

    def cells(self, base: str) -> dict:
        response = self.client.get(base + "/prisma-metrics?mode=reviewer", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return {cell["cell_id"]: cell for cell in response.json()["cells"]}

    def dedup_values(self, base: str) -> tuple:
        cells = self.cells(base)
        return tuple(cells[cell]["value"] for cell in DEDUP_CELLS)

    def decide(self, base: str, key: str, decision: str = "include") -> None:
        version = self.settings(base)["version"]
        response = self.client.post(base + "/decisions", headers=self.headers,
                                    json={"zotero_key": key, "decision": decision, "reason": "",
                                          "notes": "", "tags": None, "expected_policy_version": version})
        self.assertEqual(response.status_code, 200, response.text)

    def recovery(self, base: str, report_id: str, key: str, **extra):
        return self.client.post(base + "/review-corrections/recovery-occurrences",
                                headers={**self.headers, "Idempotency-Key": key},
                                json={"report_id": report_id, "title": "Recovered synthetic report",
                                      "authors": "Tanner, Mei", "year": 2019, "item_type": "THES",
                                      "doi": None, "basis": "Original file lost; typed from print", **extra})


def same_counts(preview: dict, receipt: dict) -> bool:
    """回执在预览的每个计数键上取值相同（回执可另带只属于提交后的键）。"""
    return all(receipt["counts"].get(key) == value for key, value in preview["counts"].items())


def file_effects(preview: dict) -> list[tuple[str, str]]:
    return [(item["effect"], item["label"]) for item in preview["effects"] if item["object_kind"] == "file"]


class SharedOriginalPurgeTests(Helpers, unittest.TestCase):
    def test_entry_purge_keeps_original_still_used_by_other_rows(self):
        task, base = self.new_task("guard-shared-original")
        payload = ris(records("shared", 9))
        batch = self.upload(base, "shared.ris", payload)
        rows = self.occurrences(task, batch["batch_id"])
        self.assertEqual(len(rows), 9)
        self.assertEqual(self.original(task, batch["history_id"])[0], 200)
        self.withdraw(base, [rows[0]["occurrence_id"]], "shared-withdraw")
        response = self.preview(base, self.purge_command([rows[0]["occurrence_id"]]))
        self.assertEqual(response.status_code, 200, response.text)
        preview = response.json()
        self.assertTrue(preview["can_commit"], preview)
        self.assertFalse([i for i in preview["issues"] if i["severity"] == "block"], preview)
        # 原件不在清理目标内；共享文件的字节计 0，并说明在用数。
        self.assertEqual(file_effects(preview), [("keep", "shared_original")], preview["effects"])
        self.assertEqual(preview["counts"]["purge_bytes"], 0, preview["counts"])
        self.assertEqual(preview["counts"]["payloads_removed"], 0)
        self.assertEqual(preview["counts"]["payloads_kept"], 1)
        kept = [i for i in preview["issues"] if i["code"] == "shared_original_kept"]
        self.assertEqual([i["params"]["in_use"] for i in kept], [8], preview["issues"])
        receipt = self.commit(base, preview, "shared-purge").json()
        self.assertEqual(receipt["counts"]["purge_bytes"], 0, receipt)
        self.assertEqual(receipt["counts"]["payloads_removed"], 0, receipt)
        self.assertIsNone(receipt.get("cleanup_targets"), receipt)
        # 8 条在用记录与原件下载的 SHA-256 均保持。
        self.assertEqual(len(self.article_keys(task)), 8)
        self.assertEqual(self.original(task, batch["history_id"]), (200, hashlib.sha256(payload).hexdigest()))
        self.assertEqual(self.rows(task, "SELECT COUNT(*) AS n FROM review_correction_purge_queue")[0]["n"], 0)
        self.assertEqual(
            self.rows(task, "SELECT archive_state FROM workflow_import_file_meta")[0]["archive_state"],
            "available")

    def test_whole_file_withdrawable_removes_payload(self):
        task, base = self.new_task("guard-all-withdrawable")
        batch = self.upload(base, "solo.ris", ris(records("solo", 2)))
        rows = self.occurrences(task, batch["batch_id"])
        ids = [row["occurrence_id"] for row in rows]
        self.withdraw(base, ids, "solo-withdraw")
        preview = self.preview(base, self.purge_command(ids)).json()
        self.assertTrue(preview["can_commit"], preview)
        self.assertEqual(file_effects(preview), [("remove_payload", "")], preview["effects"])
        self.assertEqual(preview["counts"]["payloads_removed"], 1)
        self.assertGreater(preview["counts"]["purge_bytes"], 0)
        receipt = self.commit(base, preview, "solo-purge").json()
        self.assertTrue(same_counts(preview, receipt), (receipt["counts"], preview["counts"]))
        self.assertEqual(self.original(task, batch["history_id"])[0], 410)
        self.assertEqual(self.article_keys(task), [])

    def test_mixed_files_only_removes_the_unshared_payload(self):
        task, base = self.new_task("guard-two-files")
        first = self.upload(base, "mix-a.ris", ris(records("mixa", 3)))
        second = self.upload(base, "mix-b.ris", ris(records("mixb", 2)))
        a = self.occurrences(task, first["batch_id"])
        b = self.occurrences(task, second["batch_id"])
        self.withdraw(base, [a[0]["occurrence_id"]], "mix-a-withdraw")
        self.withdraw(base, [row["occurrence_id"] for row in b], "mix-b-withdraw")
        scope = [a[0]["occurrence_id"]] + [row["occurrence_id"] for row in b]
        preview = self.preview(base, self.purge_command(scope)).json()
        self.assertTrue(preview["can_commit"], preview)
        self.assertEqual(sorted(file_effects(preview)), [("keep", "shared_original"), ("remove_payload", "")])
        self.assertEqual(preview["counts"]["payloads_removed"], 1)
        self.assertEqual(preview["counts"]["payloads_kept"], 1)
        receipt = self.commit(base, preview, "mix-purge").json()
        self.assertTrue(same_counts(preview, receipt), (receipt["counts"], preview["counts"]))
        self.assertEqual(self.original(task, first["history_id"])[0], 200)
        self.assertEqual(self.original(task, second["history_id"])[0], 410)
        self.assertEqual(len(self.article_keys(task)), 2)

    def test_restore_after_preview_rejects_stale_purge_and_keeps_original(self):
        task, base = self.new_task("guard-preview-then-restore")
        batch = self.upload(base, "stale.ris", ris(records("stale", 2)))
        ids = [row["occurrence_id"] for row in self.occurrences(task, batch["batch_id"])]
        _, first = self.withdraw(base, ids[:1], "stale-withdraw-a")
        self.withdraw(base, ids[1:], "stale-withdraw-b")
        preview = self.preview(base, self.purge_command(ids)).json()
        self.assertTrue(preview["can_commit"], preview)
        self.restore(base, first["operation_id"], "stale-restore")
        stale = self.commit(base, preview, "stale-purge")
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertEqual(stale.json()["detail"]["code"], "stale_preview")
        fresh = self.preview(base, self.purge_command(ids[1:])).json()
        self.assertTrue(fresh["can_commit"], fresh)
        self.assertEqual(file_effects(fresh), [("keep", "shared_original")], fresh["effects"])
        self.commit(base, fresh, "stale-purge-2")
        self.assertEqual(self.original(task, batch["history_id"])[0], 200)

    def test_retry_cleanup_refuses_a_still_shared_original(self):
        task, base = self.new_task("guard-retry-shared")
        batch = self.upload(base, "shared.ris", ris(records("retry", 3)))
        rows = self.occurrences(task, batch["batch_id"])
        self.withdraw(base, [rows[0]["occurrence_id"]], "retry-withdraw")
        _, purged = self.run_command(base, self.purge_command([rows[0]["occurrence_id"]]), "retry-purge")
        # 模拟修复前的操作留下的待办：把共享原件排进该次永久清理的清理队列。
        with closing(sqlite3.connect(self.owner_db(task))) as conn, conn:
            conn.execute(
                "INSERT INTO review_correction_purge_queue(operation_id,target_kind,target_id,state,"
                "attempts,last_error,updated_at) VALUES(?,'history_blob',?,'pending',0,'',?)",
                (purged["operation_id"], "%s:0" % batch["history_id"], corrections.now()))
            conn.execute("UPDATE review_correction_operations SET status='cleanup_pending' WHERE operation_id=?",
                         (purged["operation_id"],))
        retried = self.client.post(
            base + f"/review-corrections/operations/{purged['operation_id']}/retry-cleanup", headers=self.headers)
        self.assertEqual(retried.status_code, 409, retried.text)
        detail = retried.json()["detail"]
        self.assertEqual(detail["code"], "purge_blocked")
        self.assertEqual(detail["params"]["in_use"]["%s:0" % batch["history_id"]], 2, detail)
        self.assertEqual(self.original(task, batch["history_id"])[0], 200)
        self.assertEqual(len(self.article_keys(task)), 2)

    def test_commit_revalidation_rejects_changed_references(self):
        files = [("b", 0, "f")]
        current = [{"batch_id": "b", "file_index": 0, "file_id": "f", "in_use": 0, "remove": True,
                    "fingerprint": "now"}]
        previewed = [{"batch_id": "b", "file_index": 0, "file_id": "f", "in_use": 2, "remove": False,
                      "fingerprint": "then"}]
        with closing(sqlite3.connect(":memory:")) as conn:
            corrections._check_previewed_purge_plan(current, None)  # 旧预览：由 context_version 把关
            with self.assertRaises(corrections.CommandError) as raised:
                corrections._check_previewed_purge_plan(current, previewed)
        self.assertEqual(raised.exception.status, 409)
        self.assertEqual(raised.exception.code, "purge_blocked")
        self.assertEqual(raised.exception.params["reason"], "references_changed")


class RestoreStateTests(Helpers, unittest.TestCase):
    def chain(self, name: str):
        """一次撤回；返回 (task, base, batch_id, occurrence_id, 撤回回执)。"""
        task, base = self.new_task(name)
        batch = self.upload(base, "flag.ris", ris(records("flag", 1)))
        occurrence = self.occurrences(task, batch["batch_id"])[0]["occurrence_id"]
        _, first = self.withdraw(base, [occurrence], name + "-w1")
        self.assertTrue(first["restore_available"])
        return task, base, batch["batch_id"], occurrence, first

    def operation(self, base: str, operation_id: str) -> dict:
        return self.client.get(base + f"/review-corrections/operations/{operation_id}",
                               headers=self.headers).json()

    def test_restored_withdrawal_is_not_offered_for_restore_again(self):
        task, base, batch_id, occurrence, first = self.chain("guard-restore-flag")
        self.restore(base, first["operation_id"], "flag-restore-1")
        _, second = self.withdraw(base, [occurrence], "flag-w2")
        by_id = {item["operation_id"]: item for item in self.operations(base)}
        old, new = by_id[first["operation_id"]], by_id[second["operation_id"]]
        self.assertFalse(old["restore_available"], old)
        self.assertEqual(old["restore_conflicts"], [
            {"code": "superseded", "occurrences": 1, "operation_id": second["operation_id"]}], old)
        self.assertTrue(new["restore_available"], new)
        self.assertEqual(new["restore_conflicts"], [], new)
        detail = self.client.get(base + f"/review-corrections/operations/{first['operation_id']}",
                                 headers=self.headers).json()
        self.assertEqual(detail["restore_available"], False, detail)
        # 打开旧操作：预览即拦下，不可提交。
        response = self.preview(base, {"kind": "restore", "scope": {"operation_id": first["operation_id"]},
                                       "options": {}}).json()
        self.assertFalse(response["can_commit"], response)
        self.assertIn("restore_conflict", [issue["code"] for issue in response["issues"]])
        refused = self.commit(base, response, "flag-restore-old")
        self.assertEqual(refused.status_code, 409, refused.text)
        # 新一次撤回的事实不被覆盖：来源行仍是已撤回。
        self.assertEqual(self.occurrences(task, batch_id)[0]["disposition"], "withdrawn")

    def test_restored_chain_reports_restored(self):
        task, base, batch_id, occurrence, first = self.chain("guard-restore-done")
        self.restore(base, first["operation_id"], "done-restore")
        old = self.operation(base, first["operation_id"])
        self.assertEqual(old["kind"], "withdraw")
        self.assertFalse(old["restore_available"], old)
        self.assertEqual([c["code"] for c in old["restore_conflicts"]], ["restored"], old)
        self.assertEqual(self.occurrences(task, batch_id)[0]["disposition"], "active")

    def test_purged_rows_report_purged(self):
        task, base, batch_id, occurrence, first = self.chain("guard-restore-purged")
        self.run_command(base, self.purge_command([occurrence]), "purged-purge")
        old = self.operation(base, first["operation_id"])
        self.assertEqual(old["kind"], "withdraw")
        self.assertFalse(old["restore_available"], old)
        self.assertEqual([c["code"] for c in old["restore_conflicts"]], ["purged"], old)

    def test_stale_restore_preview_cannot_overwrite_newer_withdrawal(self):
        task, base, batch_id, occurrence, first = self.chain("guard-restore-stale")
        stale = self.preview(base, {"kind": "restore", "scope": {"operation_id": first["operation_id"]},
                                    "options": {}}).json()
        self.assertTrue(stale["can_commit"], stale)
        _, restored = self.restore(base, first["operation_id"], "stale-restore-1")
        _, second = self.withdraw(base, [occurrence], "stale-w2")
        refused = self.commit(base, stale, "stale-restore-2")
        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(refused.json()["detail"]["code"], "stale_preview", refused.text)
        self.assertEqual(self.occurrences(task, batch_id)[0]["disposition"], "withdrawn")
        # 重复点击（同键重放）只取回首次回执，不会再执行一次恢复。
        replay = self.commit(base, stale, "stale-restore-1")
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertEqual(replay.json()["operation_id"], restored["operation_id"])
        self.assertEqual(self.occurrences(task, batch_id)[0]["disposition"], "withdrawn")
        by_id = {item["operation_id"]: item for item in self.operations(base)}
        self.assertFalse(by_id[first["operation_id"]]["restore_available"])
        self.assertTrue(by_id[second["operation_id"]]["restore_available"])


class CountSemanticsTests(Helpers, unittest.TestCase):
    def two_reports(self, name: str):
        task, base = self.new_task(name)
        self.upload(base, "links.ris", ris(records(name, 2)))
        return task, base, self.article_keys(task)

    def test_edit_study_links_counts_mean_the_same_in_preview_and_receipt(self):
        task, base, keys = self.two_reports("guard-count-links")
        saved = self.client.post(base + "/analysis/studies", headers=self.headers,
                                 json={"id": "S1", "label": "Synthetic study", "reports": [keys[0]]})
        self.assertEqual(saved.status_code, 200, saved.text)
        preview, receipt = self.run_command(base, {"kind": "edit_study_links", "scope": {"study_id": "S1"},
                                           "options": {"add": [{"report_id": keys[1], "role": "supplementary"}]}},
                                     "count-links")
        # 涉及一个研究，但新建 0 个：两层各自可读，且预览与回执逐键相等。
        self.assertEqual(preview["counts"]["studies"], 0)
        self.assertEqual(preview["counts"]["studies_affected"], 1)
        self.assertTrue(same_counts(preview, receipt), (receipt["counts"], preview["counts"]))
        # 已存在的关系再提交一次：计入 links_updated，不算新增。
        again = self.preview(base, {"kind": "edit_study_links", "scope": {"study_id": "S1"},
                                    "options": {"add": [{"report_id": keys[1], "role": "primary"}]}}).json()
        self.assertEqual((again["counts"]["links_added"], again["counts"]["links_updated"]), (0, 1), again["counts"])
        self.assertEqual(again["counts"]["reports"], 0, again["counts"])

    def test_split_report_separates_moved_from_involved_work(self):
        task, base = self.new_task("guard-count-split")
        self.upload(base, "split.ris", ris(records("spl", 1)))
        key = self.article_keys(task)[0]
        self.decide(base, key)
        recovered = self.recovery(base, key, "count-recovery").json()
        preview, receipt = self.run_command(base, {"kind": "split_report", "scope": {"report_id": key},
                                           "options": {"recovery_occurrence_id": recovered["occurrence_id"]}},
                                     "count-split")
        # 原报告上有 1 条决定（涉及），默认留在原报告 → 实际迁移 0 条。
        self.assertEqual(preview["counts"]["decisions_affected"], 1, preview["counts"])
        self.assertEqual(preview["counts"]["decisions"], 0, preview["counts"])
        self.assertTrue(same_counts(preview, receipt), (receipt["counts"], preview["counts"]))

    def test_set_retrieval_lists_and_counts_every_marked_run(self):
        task, base, keys = self.two_reports("guard-count-retrieval")
        for index, key in enumerate(keys, 1):
            self.client.post(base + "/analysis/studies", headers=self.headers,
                             json={"id": f"S{index}", "label": f"Synthetic study {index}", "reports": [key]})
            for outcome, estimate in (("pain", 0.2), ("function", 0.4)):
                saved = self.client.post(base + "/analysis/effects", headers=self.headers, json={
                    "study_id": f"S{index}", "comparison": "A vs B", "outcome": outcome, "timepoint": "12w",
                    "measure": "MD", "estimate": estimate * index, "se": 0.1, "source_key": key,
                    "effect_direction": "first_vs_second"})
                self.assertEqual(saved.status_code, 200, saved.text)
        runs = []
        for outcome in ("pain", "function"):
            created = self.client.post(base + "/analysis/runs", headers=self.headers, json={
                "comparison": "A vs B", "outcome": outcome, "timepoint": "12w", "measure": "MD",
                "model": "random", "ci_method": "normal"})
            self.assertEqual(created.status_code, 200, created.text)
            runs.append(created.json()["run_id"])
        preview, receipt = self.run_command(base, {"kind": "set_retrieval", "scope": {"report_id": keys[0]},
                                           "options": {"status": "sought"}}, "count-retrieval")
        # 预览列出将被标记的每个运行，计数与回执相等，回执后逐运行可对账。
        listed = sorted(item["object_id"] for item in preview["effects"]
                        if item["object_kind"] == "analysis_run")
        self.assertEqual(listed, sorted(runs), preview["effects"])
        self.assertEqual(preview["counts"]["analysis_runs"], 2, preview["counts"])
        self.assertEqual(receipt["counts"]["analysis_runs"], 2, receipt["counts"])
        self.assertEqual(receipt["review_marking"]["marked"], {Path(self.owner_db(task)).name: 2}, receipt)
        # 单条读取接口撤掉后，复核状态直接从属主库读回。
        from coscreen.analysis_storage import _run_review_status
        for run_id in runs:
            with closing(sqlite3.connect(str(self.owner_db(task)))) as conn:
                status = _run_review_status(conn, run_id)
            self.assertEqual(status["review_status"], "requires_review", status)


class RecoverySourceTests(Helpers, unittest.TestCase):
    def typed_task(self, name: str):
        task, base = self.new_task(name)
        batch = self.upload(base, "merged.ris", ris(records(name, 1)))
        source_id = self.type_source(base, "merged.ris", "database")
        return task, base, batch, self.article_keys(task)[0], source_id

    def test_recovery_with_task_source_keeps_dedup_cells_computable(self):
        task, base, batch, key, source_id = self.typed_task("guard-recovery-explicit")
        recovered = self.recovery(base, key, "explicit-recovery", source_id=source_id)
        self.assertEqual(recovered.status_code, 200, recovered.text)
        self.run_command(base, {"kind": "split_report", "scope": {"report_id": key},
                        "options": {"recovery_occurrence_id": recovered.json()["occurrence_id"]}}, "explicit-split")
        self.assertEqual(self.dedup_values(base), (0, 0), self.cells(base))
        stored = self.rows(task, "SELECT source_id FROM workflow_source_records WHERE filename='recovery.ris'")
        self.assertEqual([row["source_id"] for row in stored], [source_id], stored)

    def test_recovery_rejects_unknown_and_foreign_sources(self):
        task, base, batch, key, source_id = self.typed_task("guard-recovery-foreign")
        other_task, other_base = self.new_task("guard-recovery-other")
        self.upload(other_base, "other.ris", ris(records("other", 1)))
        foreign = self.settings(other_base)["sources"][0]["id"]
        for source in ("not-a-task-source", foreign):
            refused = self.recovery(base, key, "refused-" + source[:8], source_id=source)
            self.assertEqual(refused.status_code, 400, refused.text)
            self.assertEqual(refused.json()["detail"]["code"], "unknown_source", refused.json())
        # 不带来源的旧请求照常：来源保持「未记录」。
        legacy = self.recovery(base, key, "legacy-recovery")
        self.assertEqual(legacy.status_code, 200, legacy.text)
        self.assertEqual(len(self.rows(task, "SELECT id FROM workflow_source_records")), 2)

    def test_legacy_recovery_source_is_recorded_through_preview_and_commit(self):
        task, base, batch, key, source_id = self.typed_task("guard-recovery-legacy")
        recovered = self.recovery(base, key, "legacy-recovery").json()
        _, split = self.run_command(base, {"kind": "split_report", "scope": {"report_id": key},
                                   "options": {"recovery_occurrence_id": recovered["occurrence_id"]}},
                            "legacy-split")
        new_key = split["created_report_ids"][0]
        # 来源真正未知：两格不可算，并如实给出原因。
        cells = self.cells(base)
        self.assertEqual(tuple(cells[cell]["value"] for cell in DEDUP_CELLS), (None, None))
        self.assertIn("provenance_incomplete", cells[DEDUP_CELLS[0]]["issue_codes"])
        capabilities = self.client.get(base + "/review-corrections/capabilities", headers=self.headers).json()
        self.assertEqual([item["report_id"] for item in capabilities["source_unrecorded"]["items"]], [new_key])
        command = {"kind": "set_report_source", "scope": {"report_id": new_key},
                   "reason": {"code": "typed_from_print", "note": "typed from the printed thesis"},
                   "options": {"source_id": source_id}}
        preview, receipt = self.run_command(base, command, "legacy-source-fix")
        self.assertEqual(preview["counts"], {"reports": 1, "occurrences": 1}, preview["counts"])
        self.assertTrue(same_counts(preview, receipt), (receipt["counts"], preview["counts"]))
        self.assertEqual(self.dedup_values(base), (0, 0), self.cells(base))
        self.assertEqual(
            self.rows(task, "SELECT source_id FROM workflow_source_records WHERE canonical_key=?", (new_key,))[0]["source_id"],
            source_id)
        self.assertEqual(
            self.rows(task, "SELECT source_id FROM workflow_article_sources WHERE zotero_key=?", (new_key,)),
            [{"source_id": source_id}])
        events = self.rows(task, "SELECT action,reason_codes,conflict_fields FROM workflow_import_identity_events "
                                 "WHERE action='correction_set_source'")
        self.assertEqual(len(events), 1, events)
        # 原值「未记录」与操作者的理由码一起留在身份事件里。
        self.assertEqual(json.loads(events[0]["reason_codes"]), ["source_unrecorded", "typed_from_print"])
        self.assertEqual(json.loads(events[0]["conflict_fields"]), ["source_id"])
        # 重复补记：预览拦下；清单里不再有这份报告。
        again = self.preview(base, command).json()
        self.assertFalse(again["can_commit"], again)
        self.assertIn("source_already_recorded", [issue["params"].get("reason") for issue in again["issues"]])
        capabilities = self.client.get(base + "/review-corrections/capabilities", headers=self.headers).json()
        self.assertEqual(capabilities["source_unrecorded"]["items"], [])
        # 原报告自己的来源关联不动。
        self.assertEqual(len(self.rows(task, "SELECT source_id FROM workflow_article_sources WHERE zotero_key=?",
                                       (key,))), 1)

    def test_source_correction_rejects_reserved_unknown_and_foreign_targets(self):
        task, base, batch, key, source_id = self.typed_task("guard-source-targets")
        other_task, other_base = self.new_task("guard-source-targets-other")
        self.upload(other_base, "other.ris", ris(records("other", 1)))
        foreign = self.settings(other_base)["sources"][0]["id"]
        for target, status, code in ((UNASSIGNED, 422, "invalid_command"),
                                     ("not-a-task-source", 400, "unknown_source"),
                                     (foreign, 400, "unknown_source")):
            response = self.preview(base, {"kind": "set_report_source", "scope": {"report_id": key},
                                           "options": {"source_id": target}})
            self.assertEqual(response.status_code, status, response.text)
            self.assertEqual(response.json()["detail"]["code"], code, response.json())

    def test_split_sources_offer_the_only_report_source_as_inheritance(self):
        task, base, batch, key, source_id = self.typed_task("guard-inherit-single")
        picker = self.client.get(base + f"/review-corrections/reports/{key}/split-sources", headers=self.headers)
        self.assertEqual(picker.status_code, 200, picker.text)
        report = picker.json()["report"]
        self.assertEqual(report["inherited_source"], {"id": source_id, "name": "merged.ris",
                                                      "basis": "single_report_source"}, report)
        # 同一报告另有一条别的来源：无法准确继承，不预选。
        self.upload(base, "second.ris", ris([(title, key) for title, key in records("guard-inherit-single", 1)]))
        picker = self.client.get(base + f"/review-corrections/reports/{key}/split-sources", headers=self.headers).json()
        self.assertIsNone(picker["report"]["inherited_source"], picker["report"])
        self.assertEqual(len(picker["report"]["sources"]), 2, picker["report"])


if __name__ == "__main__":
    unittest.main()
