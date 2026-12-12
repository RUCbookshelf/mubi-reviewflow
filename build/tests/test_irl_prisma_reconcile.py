# -*- coding: utf-8 -*-
"""IRL-1 B4a｜PRISMA 对账：逐格计数、记录清单与冻结快照。

覆盖任务书 §3 与验收矩阵 P01/P02/P03/P04/P06：

  P01  检索命中/导出（人工填报）与成功解析、识别分流各有格；差异单列；
       流程图的识别数**不**等于网页命中数
  P02  跨库来源重复 + 错误批次撤回 + 真实筛选前移除并存：原始题录各有阶段
       处置；两次快照可对比；从一库撤回不丢别处仍有效的报告
  P03  数据库/注册与其他来源混合 + 来源未知/待决定：未知显式（null + 原因
       码）；手填理由与版本可查；不产生伪确认数字（冻结被拒）
  P04  更新综述为旧研究加一份报告、另加一项新研究：旧研究不重复计为新研究；
       旧快照仍可读且数字不变
  P06  归组未知 vs 经确认的零：含未核对数据只能算草稿；冻结返回具体阻碍
  记录端点  cell_id 分页翻到尽头、id 集合与计数一致；游标过期 409；
        CSV 模式表头与语义不变
  幂等与并发  同键重放同一快照；预览后成员写入 → 冻结 409
  归档（§3.3c）  两篇纳入报告挂同一研究 → 归档其一：报告减一、研究不变；
        `cells` 与更正预览的 `metric_changes` 一致；再归档另一篇：研究减一

全部合成数据、真实 HTTP 端点与真实 SQLite 断言。
运行：``pytest build/tests/test_irl_prisma_reconcile.py -q``。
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

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_CLIENTS = ExitStack()
_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_irl1_b4a_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402
from coscreen import db as db_mod  # noqa: E402
from coscreen import review_analysis as analysis  # noqa: E402
from coscreen import review_imports as store_mod  # noqa: E402
from coscreen import review_prisma_snapshots as snapshots  # noqa: E402
from coscreen import review_workflow as workflow  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from coscreen.models import Article  # noqa: E402

STAMP = "2026-11-25T00:00:00"


def tearDownModule():
    try:
        _CLIENTS.close()
    finally:
        _FIXTURE.cleanup()


def ris(kind: str, title: str, key: str, *, doi: str = "",
        journal: str = "Journal of Synthetic Reports") -> bytes:
    lines = [f"TY  - {kind}", f"TI  - {title}", "AU  - Tanner, Mei", "PY  - 2024",
             f"JO  - {journal}", f"ID  - {key}"]
    if doi:
        lines.append(f"DO  - {doi}")
    return ("\n".join(lines) + "\nER  - \n").encode("utf-8")


class Helpers(unittest.TestCase):
    _SHARED = {}

    @classmethod
    def setUpClass(cls):
        if 'client' not in Helpers._SHARED:
            client = TestClient(main_mod.app)
            _CLIENTS.enter_context(client)
            name = "b4a-" + uuid.uuid4().hex[:6]
            user = auth_mod.create_user(name, "B4a-Prisma-Reconcile-2026")
            Helpers._SHARED['client'] = client
            Helpers._SHARED['user'] = {"user_id": user["id"],
                                       "username": user["username"]}
            Helpers._SHARED['headers'] = {
                "Authorization": "Bearer " + auth_mod.create_access_token(
                    user["id"], user["username"])}
        cls.client = Helpers._SHARED['client']
        cls.user = Helpers._SHARED['user']
        cls.headers = Helpers._SHARED['headers']

    @classmethod
    def tearDownClass(cls):
        gc.collect()

    # -- 夹具 ---------------------------------------------------------
    def new_task(self, name: str):
        response = self.client.post("/api/tasks", headers=self.headers,
                                    json={"name": name + "-" + uuid.uuid4().hex[:6]})
        self.assertEqual(response.status_code, 201, response.text)
        task_id = response.json()["task_id"]
        info = tasks_mod.find_task(task_id, main_mod.DATA_DIR)
        db = Path(info.dir) / (
            tasks_mod.slugify_screener(self.user["username"]) + ".db")
        db_mod.init_db(db)
        return task_id, f"/api/tasks/{task_id}", db

    def import_ris(self, base: str, name: str, entries) -> dict:
        """一次上传一个 RIS 文件；``entries`` = [(key, title, doi)]。"""
        payload = "".join(ris("JOUR", title, key, doi=doi).decode("utf-8")
                          for key, title, doi in entries)
        response = self.client.post(
            base + "/import", headers=self.headers,
            files={"file": (name, payload.encode("utf-8"), "text/plain")})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def source_of(self, base: str, filename: str) -> str:
        body = self.client.get(base + "/workflow-settings",
                               headers=self.headers).json()
        for source in body["sources"]:
            if source["name"] == filename:
                return source["id"]
        raise AssertionError("source not found for %r: %r" % (filename, body["sources"]))

    def set_source_type(self, base: str, filename: str, source_type: str) -> None:
        source_id = self.source_of(base, filename)
        version = self.client.get(base + "/workflow-settings",
                                  headers=self.headers).json()["version"]
        response = self.client.put(base + "/sources/" + source_id,
                                   headers=self.headers,
                                   json={"name": filename, "active": True,
                                         "source_type": source_type,
                                         "expected_version": version})
        self.assertEqual(response.status_code, 200, response.text)

    def decide(self, base: str, key: str, decision: str, stage: str = "screen") -> None:
        route = "/decisions" if stage == "screen" else "/stage2/decisions"
        version = self.client.get(base + "/workflow-settings",
                                  headers=self.headers).json()["version"]
        response = self.client.post(base + route, headers=self.headers,
                                    json={"zotero_key": key, "decision": decision,
                                          "reason": "", "notes": "", "tags": None,
                                          "expected_policy_version": version})
        self.assertEqual(response.status_code, 200, response.text)

    def set_retrieval(self, base: str, report_id: str, status: str, key: str,
                      evidence: str = "synthetic") -> None:
        self.command(base, {"kind": "set_retrieval",
                            "scope": {"report_id": report_id},
                            "options": {"status": status,
                                        "attempt_date": None,
                                        "evidence": evidence}}, key)

    def command(self, base: str, command: dict, key: str):
        preview = self.client.post(base + "/review-corrections/preview",
                                   headers=self.headers, json=command)
        self.assertEqual(preview.status_code, 200, preview.text)
        body = preview.json()
        self.assertTrue(body["can_commit"], body)
        commit = self.client.post(
            base + "/review-corrections/commit",
            headers={**self.headers, "Idempotency-Key": key},
            json={"preview_id": body["preview_id"],
                  "context_version": body["context_version"]})
        self.assertEqual(commit.status_code, 200, commit.text)
        return body, commit.json()

    def metrics(self, base: str, **params):
        response = self.client.get(base + "/prisma-metrics", headers=self.headers,
                                   params=params or None)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def cells(self, payload: dict) -> dict:
        return {cell["cell_id"]: cell for cell in payload["cells"]}

    def context_version(self, base: str) -> str:
        return self.client.get(base + "/review-corrections/capabilities",
                               headers=self.headers).json()["context_version"]

    def freeze(self, base: str, key: str, **body):
        payload = {"context_version": self.context_version(base),
                   "mode": "reviewer", "manual_cells": [], **body}
        return self.client.post(
            base + "/prisma-metrics/snapshots",
            headers={**self.headers, "Idempotency-Key": key}, json=payload)

    def occurrences(self, base: str) -> dict:
        """``(filename, report_id) -> [occurrence_id, ...]``（B 库的行用来撤）。"""
        out: dict = {}
        for batch in self.client.get(base + "/import-batches",
                                     headers=self.headers).json()["batches"]:
            body = self.client.get(f"{base}/import-batches/{batch['id']}",
                                   headers=self.headers).json()
            names = {item["file_id"]: item["filename"] for item in body["files"]}
            rows = self.client.get(
                f"{base}/import-batches/{batch['id']}/occurrences?limit=100",
                headers=self.headers).json()["items"]
            for item in rows:
                out.setdefault((names.get(item["file_id"]), item["report_id"]),
                               []).append(item["occurrence_id"])
        return out

    def cell_ids(self, base: str, cell_id: str) -> list:
        response = self.client.get(base + "/prisma-metrics/records",
                                   headers=self.headers,
                                   params={"cell_id": cell_id, "limit": 100})
        self.assertEqual(response.status_code, 200, response.text)
        return sorted(item["object_id"] for item in response.json()["items"])

    def ready_fixture(self, name: str, *, reports=("K1", "K2"),
                      study: str | None = "S1"):
        """两篇数据库来源报告：初筛纳入、全文纳入、检索已取得、已归组。"""
        task_id, base, db = self.new_task(name)
        self.import_ris(base, "search-a.ris",
                        [(key, "Synthetic " + key, "10.1/" + key.lower())
                         for key in reports])
        self.set_source_type(base, "search-a.ris", "database")
        for key in reports:
            self.decide(base, key, "include")
            self.decide(base, key, "include", "stage2")
            self.set_retrieval(base, key, "retrieved", "retr-" + key + name)
        if study:
            analysis.save_study(db, study, "Synthetic study", list(reports))
        return task_id, base, db


class P01IdentificationChainTests(Helpers):
    """P01：每个数字有来源格；人工填报与解析差异单列；识别数 ≠ 网页命中。"""

    def test_identified_export_parsed_dedup_chain(self):
        task_id, base, db = self.new_task("p01")
        self.import_ris(base, "pubmed.ris",
                        [("H1", "第一份报告 synthetic", "10.9/h1"),
                         ("H2", "第二份报告 synthetic", "10.9/h2")])
        self.set_source_type(base, "pubmed.ris", "database")
        payload = self.metrics(base)
        cells = self.cells(payload)
        # 每个数字都有来源格，旧 fields 的每个数字都有对应格
        self.assertEqual(sum(row["n"] for row in payload["fields"]["identified_rows_db"]),
                         cells["records_identified.db_registry"]["value"])
        self.assertEqual(cells["records_identified.db_registry"]["origin"], "derived")
        self.assertEqual(cells["records_identified.unclassified"]["value"], 0)
        self.assertEqual(cells["records_parsed"]["value"], 2)
        # 人工填报前是未知（不是 0），且不阻断
        self.assertIsNone(cells["search_hits_reported"]["value"])
        self.assertEqual(cells["search_hits_reported"]["origin"], "unavailable")
        self.assertIn("manual_value_missing", cells["search_hits_reported"]["issue_codes"])
        self.assertIsNone(cells["records_exported"]["value"])
        # 人工填报后：命中 500 / 导出 300 / 解析 2 → 差异单列
        frozen = self.freeze(base, "p01-freeze", manual_cells=[
            {"cell_id": "search_hits_reported", "value": 500, "basis": "检索记录截图"},
            {"cell_id": "records_exported", "value": 300, "basis": "导出文件行数"}])
        # 该任务尚未筛选完 → 未对账，冻结被拒（不产生伪确认数字）
        self.assertEqual(frozen.status_code, 409, frozen.text)
        self.assertEqual(frozen.json()["detail"]["code"], "snapshot_requires_review")
        payload = self.metrics(base)
        cells = self.cells(payload)
        self.assertIsNone(cells["search_hits_reported"]["value"],
                          "未冻结的人工值不写入当前格")
        # 用模块级派生检查人工叠加后的形状（不落快照）
        from custom_backend import prisma_task_metrics as ptm
        ctx = main_mod.app.state.review_workflow.context(
            task_id, {"user_id": self.user["user_id"],
                      "username": self.user["username"]})
        with main_mod.app.state.review_workflow.lock(task_id):
            manual = ptm.summary(ctx, "reviewer", manual_cells=[
                {"cell_id": "search_hits_reported", "value": 500, "basis": "检索记录截图"},
                {"cell_id": "records_exported", "value": 300, "basis": "导出文件行数"}])
        mcells = self.cells(manual)
        self.assertEqual(mcells["search_hits_reported"]["value"], 500)
        self.assertEqual(mcells["search_hits_reported"]["origin"], "reviewed_manual")
        self.assertEqual(mcells["records_exported"]["value"], 300)
        self.assertEqual(mcells["records_parsed.difference_from_exported"]["value"], 298)
        # 流程图识别数不得由网页命中数静默填充
        self.assertEqual(mcells["records_identified.db_registry"]["value"], 2)
        self.assertNotEqual(mcells["records_identified.db_registry"]["value"],
                            mcells["search_hits_reported"]["value"])

    def test_parse_failed_unknown_stays_null(self):
        """D1-24：解析器数不出来时 parse_failed 是 null，不是 0。"""
        task_id, base, db = self.new_task("p01-parse")
        self.import_ris(base, "parse.ris", [("P1", "Parse synthetic", "")])
        payload = self.metrics(base)
        cells = self.cells(payload)
        self.assertIsNone(cells["parse_failed"]["value"])
        self.assertEqual(cells["parse_failed"]["origin"], "unavailable")
        self.assertEqual(cells["parse_failed"]["certain"], False)


class P02CorrectionDispositionTests(Helpers):
    """P02：跨库重复 / 错误批次撤回 / 筛选前移除并存；两次快照可对比。"""

    def test_duplicate_source_withdrawal_revises_identification(self):
        task_id, base, db = self.new_task("p02")
        # 两个库各贡献同一份报告（同 DOI 跨库来源重复）
        self.import_ris(base, "lib-a.ris", [("D1", "Cross library report", "10.7/d1")])
        self.import_ris(base, "lib-b.ris", [("D1b", "Cross library report", "10.7/d1")])
        # 第三个库的错误批次：筛选前即应移除
        self.import_ris(base, "lib-c.ris", [("X1", "Wrong batch report", "")])
        for filename, kind in (("lib-a.ris", "database"), ("lib-b.ris", "database"),
                               ("lib-c.ris", "register")):
            self.set_source_type(base, filename, kind)
        payload = self.metrics(base)
        cells = self.cells(payload)
        self.assertEqual(cells["records_identified.db_registry"]["value"], 3)
        self.assertEqual(cells["records_identified.unclassified"]["value"], 0)
        before = dict(cells)
        # 撤回错误批次（筛选前移除）
        batches = self.client.get(base + "/import-batches",
                                  headers=self.headers).json()["batches"]
        by_file = {}
        for batch in batches:
            body = self.client.get(f"{base}/import-batches/{batch['id']}",
                                  headers=self.headers).json()
            for item in body["files"]:
                by_file[item["filename"]] = item["file_id"]
        preview, receipt = self.command(base, {
            "kind": "withdraw",
            "scope": {"file_ids": [by_file["lib-c.ris"]]},
            "options": {"count_disposition": "eligible_search_removed_before_screening"}},
            "p02-withdraw")
        self.assertEqual(receipt["counts"]["occurrences"], 1)
        payload = self.metrics(base)
        cells = self.cells(payload)
        # PRISMA 识别数含「筛选前移除」的行（移除是识别之后的一格），旧
        # fields 同口径；撤回的去向落在处置格，不从识别数里静默蒸发。
        self.assertEqual(cells["records_identified.db_registry"]["value"], 3)
        self.assertEqual(
            cells["records_removed_before_screening.eligible_search_removed_before_screening"]["value"],
            1)
        self.assertEqual(cells["records_withdrawn.total"]["value"], 1)
        # 暂存/待激活不含已撤回行
        self.assertEqual(cells["records_staged.pending_activation"]["value"], 0)
        # 撤回一库的同 DOI 来源不丢另一库仍有效的报告
        occurrence = self._occurrence(base, by_file["lib-b.ris"])
        self.command(base, {
            "kind": "withdraw",
            "scope": {"occurrence_ids": [occurrence]},
            "options": {"count_disposition": "import_error_outside_scope",
                        "report_resolutions": [
                            {"report_id": "D1", "action": "retain_active",
                             "basis": "库 A 仍有同一报告的有效来源"}]}},
            "p02-withdraw-b")
        payload = self.metrics(base)
        cells = self.cells(payload)
        self.assertEqual(
            cells["records_removed_before_screening.import_error_outside_scope"]["value"], 1)
        self.assertEqual(cells["records_withdrawn.total"]["value"], 2)
        # 报告仍在活动目录（不因从一库撤回而丢失）
        keys = {a["zotero_key"] for a in
                self.client.get(base + "/articles", headers=self.headers).json()["articles"]}
        self.assertTrue(keys & {"D1", "D1b"}, keys)
        # 两次快照可对比：先冻结一次（把筛选补齐），撤回后旧快照仍可读
        self.decide(base, "D1", "include")
        self.decide(base, "D1", "include", "stage2")
        self.set_retrieval(base, "D1", "retrieved", "p02-retr")
        analysis.save_study(db, "S1", "Cross library study", ["D1"])
        first = self.freeze(base, "p02-freeze-1")
        self.assertEqual(first.status_code, 200, first.text)
        snapshot_id = first.json()["snapshot_id"]
        self.assertEqual(first.json()["review_status"], "current")
        old_cells = self.cells(first.json())
        # 再撤回一条已筛选来源（更正口径）→ 当前数字变化，旧快照不变
        occ_d1 = self._occurrence(base, by_file["lib-a.ris"])
        _, last_withdraw = self.command(base, {
            "kind": "withdraw",
            "scope": {"occurrence_ids": [occ_d1]},
            "options": {"count_disposition": "correction_after_screening",
                        "report_resolutions": [
                            {"report_id": "D1", "action": "retain_active",
                             "basis": "历史仍在视图"}]}},
            "p02-withdraw-c")
        payload = self.metrics(base)
        cells = self.cells(payload)
        # D1-83：这次撤回的是报告 D1 在识别行里的**最后一行**且显式
        # `retain_active`（报告仍留在活动集合）→ 不进去向格（correction 格应
        # 为 0，审计看 records_withdrawn.total）。
        self.assertEqual(
            cells["records_removed_before_screening.correction_after_screening"]["value"],
            0, cells["records_removed_before_screening.correction_after_screening"])
        self.assertEqual(cells["records_withdrawn.total"]["value"], 3)
        frozen = self.metrics(base, snapshot_id=snapshot_id)
        self.assertEqual(self.cells(frozen), old_cells, "旧快照数字必须不变")
        second = self.freeze(base, "p02-freeze-2")
        self.assertEqual(second.status_code, 200, second.text)
        second_id, second_cells = second.json()["snapshot_id"], self.cells(second.json())
        self.command(base, {"kind": "restore",
                            "scope": {"operation_id": last_withdraw["operation_id"]},
                            "options": {}}, "p02-restore-c")
        restored = self.cells(self.metrics(base))
        self.assertEqual(restored["records_withdrawn.total"]["value"], 2)
        self.assertEqual(self.cells(self.metrics(base, snapshot_id=snapshot_id)), old_cells)
        self.assertEqual(self.cells(self.metrics(base, snapshot_id=second_id)), second_cells)

    def _occurrence(self, base: str, file_id: str) -> str:
        batches = self.client.get(base + "/import-batches",
                                  headers=self.headers).json()["batches"]
        for batch in batches:
            response = self.client.get(
                f"{base}/import-batches/{batch['id']}/occurrences?limit=100",
                headers=self.headers)
            self.assertEqual(response.status_code, 200, response.text)
            for item in response.json()["items"]:
                if item["file_id"] == file_id:
                    return item["occurrence_id"]
        raise AssertionError("occurrence not found for file %s" % file_id)


class P03MixedSourcesAndUnknownTests(Helpers):
    """P03：数据库/注册与其他来源混合；来源未知显式；不产生伪确认数字。"""

    def test_registry_mix_and_unknown_null(self):
        task_id, base, db = self.new_task("p03")
        self.import_ris(base, "medline.ris", [("M1", "Medline synthetic", "")])
        self.import_ris(base, "search-reg.ris", [("G1", "Registry synthetic", "")])
        self.import_ris(base, "citation.ris", [("C1", "Citation synthetic", "")])
        # 只有两份确认类型，第三份保持未知 → 未分类格 = 1，识别列不得吞掉它
        self.set_source_type(base, "medline.ris", "database")
        self.set_source_type(base, "search-reg.ris", "register")
        payload = self.metrics(base)
        cells = self.cells(payload)
        self.assertEqual(cells["records_identified.db_registry"]["value"], 2)
        self.assertEqual(cells["records_identified.other_sources"]["value"], 0)
        self.assertEqual(cells["records_identified.unclassified"]["value"], 1)
        self.assertIn("source_type_unknown",
                      cells["records_identified.unclassified"]["issue_codes"])
        self.assertFalse(cells["records_identified.unclassified"]["certain"])
        # 三格之和 == 活跃导入行合计（可对账）
        self.assertEqual(
            cells["records_identified.db_registry"]["value"]
            + cells["records_identified.other_sources"]["value"]
            + cells["records_identified.unclassified"]["value"], 3)
        self.assertIn("source_type_unknown",
                      [issue["code"] for issue in payload["issues"]])
        self.assertNotEqual(payload["review_status"], "current")
        # 有未知时冻结被拒，且给出待处理事项（不产生伪确认数字）
        frozen = self.freeze(base, "p03-freeze")
        self.assertEqual(frozen.status_code, 409, frozen.text)
        detail = frozen.json()["detail"]
        self.assertEqual(detail["code"], "snapshot_requires_review")
        codes = {item["code"] for item in detail["params"]["blockers"]}
        self.assertIn("screening_incomplete", codes)
        # 其他来源分支单独成格（确认类型后 other 计入）
        self.set_source_type(base, "citation.ris", "website")
        payload = self.metrics(base)
        cells = self.cells(payload)
        self.assertEqual(cells["records_identified.other_sources"]["value"], 1)
        self.assertEqual(cells["records_identified.unclassified"]["value"], 0)

    def test_manual_basis_and_version_traceable(self):
        task_id, base, db = self.ready_fixture("p03-manual")
        version_before = self.context_version(base)
        frozen = self.freeze(base, "p03-manual-freeze", manual_cells=[
            {"cell_id": "search_hits_reported", "value": 40,
             "basis": "数据库检索界面显示 40 条命中"}])
        self.assertEqual(frozen.status_code, 200, frozen.text)
        body = frozen.json()
        cells = self.cells(body)
        self.assertEqual(cells["search_hits_reported"]["origin"], "reviewed_manual")
        self.assertEqual(cells["search_hits_reported"]["basis"],
                         "数据库检索界面显示 40 条命中")
        self.assertTrue(cells["search_hits_reported"]["certain"])
        # 人工值随快照可查，且绑定冻结时（写入前）的 context_version
        self.assertEqual(body["context_version"], version_before)
        replay = self.metrics(base, snapshot_id=body["snapshot_id"])
        self.assertEqual(self.cells(replay)["search_hits_reported"]["value"], 40)
        # 快照后数据不变 → 当前状态是 current 且引用同一快照
        current = self.metrics(base)
        self.assertEqual(current["review_status"], "current", current["issues"])
        self.assertEqual(current["snapshot_id"], body["snapshot_id"])


    def test_same_second_freezes_select_last_inserted(self):
        from unittest.mock import patch

        _, base, _ = self.ready_fixture("same-second")
        with patch.object(snapshots, "now", return_value="2026-11-28T00:00:00+00:00"), \
             patch.object(snapshots, "new_snapshot_id", side_effect=[
                 "ps-ffffffffffffffffffff", "ps-00000000000000000000"]):
            for value in (40, 41):
                frozen = self.freeze(base, f"same-second-{value}", manual_cells=[
                    {"cell_id": "search_hits_reported", "value": value,
                     "basis": f"confirmed {value}"}])
                self.assertEqual(frozen.status_code, 200, frozen.text)
            latest = self.metrics(base)
        self.assertEqual(latest["snapshot_id"], "ps-00000000000000000000")
        self.assertEqual(latest["review_status"], "current")
        self.assertEqual(self.cells(latest)["search_hits_reported"]["value"], 41)
        self.assertEqual(self.cells(self.metrics(
            base, snapshot_id="ps-ffffffffffffffffffff"))["search_hits_reported"]["value"], 40)


class P04UpdateReviewTests(Helpers):
    """P04：旧研究加报告 + 新增研究；旧研究不重复计为新研究；旧快照不变。"""

    def test_update_review_counts_new_report_not_new_study(self):
        task_id, base, db = self.new_task("p04")
        self.import_ris(base, "update-a.ris",
                        [("U1", "Update base report", "10.4/u1"),
                         ("U2", "Update follow-up report", "10.4/u2")])
        self.set_source_type(base, "update-a.ris", "database")
        self.decide(base, "U1", "include")
        self.decide(base, "U1", "include", "stage2")
        self.set_retrieval(base, "U1", "retrieved", "p04-retr-u1")
        # 暂时：U2 全文阶段排除（更新后再纳入）；检索状态仍要如实记录
        self.decide(base, "U2", "include")
        self.decide(base, "U2", "exclude", "stage2")
        self.set_retrieval(base, "U2", "retrieved", "p04-retr-u2a")
        analysis.save_study(db, "S1", "Old study", ["U1"])
        payload = self.metrics(base)
        cells = self.cells(payload)
        self.assertEqual(cells["included_reports.all"]["value"], 1)
        self.assertEqual(cells["included_studies.all"]["value"], 1)
        self.assertEqual(payload["study_ids"], ["S1"])
        first = self.freeze(base, "p04-freeze-1")
        self.assertEqual(first.status_code, 200, first.text)
        old_snapshot = first.json()
        # 更新综述：为旧研究增加一份报告（U2 纳入并挂 S1），另新增一项研究
        self.decide(base, "U2", "include", "stage2")
        self.set_retrieval(base, "U2", "retrieved", "p04-retr-u2b")
        analysis.save_study(db, "S1", "Old study", ["U1", "U2"])
        # 更新综述新增一项研究：直接落库一份新报告（已激活、无导入批次，
        # 与 2.1.3 直插的 legacy 场景同形），避免第二次导入的暂存门干扰。
        new_key = "U3"
        db_source = self.source_of(base, "update-a.ris")
        db_mod.upsert_articles(db, [Article(zotero_key=new_key,
                                            title="Update new report")], [])
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO workflow_source_records(id,source_id,digest,"
                "row_index,filename,original_json,article_json,incoming_key,staged_key,"
                "canonical_key,outcome,state,created_at) VALUES('rec-U3',?,'d-u3',0,"
                "'manual.ris','{\"title\": \"Update new report\"}','{}','U3','U3','U3',"
                "'accepted','active','t')", (db_source,))
        self.decide(base, new_key, "include")
        self.decide(base, new_key, "include", "stage2")
        self.set_retrieval(base, new_key, "retrieved", "p04-retr-u3")
        analysis.save_study(db, "S2", "New study", [new_key])
        payload = self.metrics(base)
        cells = self.cells(payload)
        self.assertEqual(cells["included_reports.all"]["value"], 3)
        # 旧研究不重复计为新研究：S1 仍在，多出的是 S2
        self.assertEqual(cells["included_studies.all"]["value"], 2)
        self.assertEqual(sorted(payload["study_ids"]), ["S1", "S2"])
        # 数据变了 → 不再是 current（旧快照不能伪装成当前）
        self.assertEqual(payload["review_status"], "requires_review", payload["pending"])
        self.assertIsNone(payload["snapshot_id"])
        # 旧快照仍可读且数字不变
        frozen = self.metrics(base, snapshot_id=old_snapshot["snapshot_id"])
        self.assertEqual(self.cells(frozen)["included_studies.all"]["value"], 1)
        self.assertEqual(self.cells(frozen)["included_reports.all"]["value"], 1)
        self.assertEqual(frozen["review_status"], "current")
        # 再冻结一版：两版可对比
        second = self.freeze(base, "p04-freeze-2")
        self.assertEqual(second.status_code, 200, second.text)
        self.assertNotEqual(second.json()["snapshot_id"], old_snapshot["snapshot_id"])
        self.assertEqual(self.cells(second.json())["included_studies.all"]["value"], 2)


class P06UnknownVsZeroTests(Helpers):
    """P06：归组未知 vs 经确认的零；未核对只能算草稿；冻结给具体阻碍。"""

    def test_study_correction_preview_matches_prisma_after_commit(self):
        _, base, db = self.new_task("study-preview")
        titles = [("Z1", "Report for two studies", ""),
                  ("Z2", "Thesis report", ""),
                  ("Z3", "Third study report", "")]
        self.import_ris(base, "study-preview.ris", titles)
        self.set_source_type(base, "study-preview.ris", "database")
        for report, _, _ in titles:
            self.decide(base, report, "include")
            self.decide(base, report, "include", "stage2")
            self.set_retrieval(base, report, "retrieved", "retr-" + report)
        analysis.save_study(db, "S1", "First study", ["Z1", "Z2"])
        analysis.save_study(db, "S2", "Second study", ["Z1"])
        reports_cell = "included_reports.all"
        studies_cell = "included_studies.all"

        def check_change(command, key, before, after):
            original = self.cells(self.metrics(base))
            self.assertEqual(original[studies_cell]["value"], before)
            preview, receipt = self.command(base, command, key)
            self.assertEqual(preview["metric_changes"], [
                {"cell_id": studies_cell, "before": before, "after": after},
            ])
            updated = self.cells(self.metrics(base))
            self.assertEqual(updated[studies_cell]["value"], after)
            self.assertEqual(updated[reports_cell]["value"], 3)
            return receipt

        check_change({
            "kind": "edit_study_links", "scope": {"new_study_label": "Third study"},
            "options": {"add": [{"report_id": "Z3", "role": "primary"}]},
        }, "link-study", None, 3)
        split = check_change({
            "kind": "split_study", "scope": {"study_id": "S1"},
            "options": {"new_study_label": "Thesis cohort",
                        "report_links": [{"report_id": "Z2", "action": "move"}]},
        }, "split-study", 3, 4)
        check_change({
            "kind": "merge_studies", "scope": {"study_id": "S1"},
            "options": {"source_study_ids": split["created_study_ids"]},
        }, "merge-study", 4, 3)

    def test_unresolved_grouping_is_not_confirmed_zero(self):
        task_id, base, db = self.new_task("p06")
        self.import_ris(base, "p06.ris", [("Z1", "Zero candidate report", ""),
                                          ("Z2", "Ungrouped report", "")])
        self.set_source_type(base, "p06.ris", "database")
        for key in ("Z1", "Z2"):
            self.decide(base, key, "include")
            self.decide(base, key, "include", "stage2")
            self.set_retrieval(base, key, "retrieved", "p06-retr-" + key)
        # 只有 Z1 归组；Z2 归组待确认 → 纳入研究数是 null（不是 0、不是 1）
        analysis.save_study(db, "S1", "Grouped study", ["Z1"])
        payload = self.metrics(base)
        cells = self.cells(payload)
        self.assertEqual(cells["included_reports.all"]["value"], 2)
        self.assertIsNone(cells["included_studies.all"]["value"])
        self.assertIn("included_study_pending_confirmation",
                      cells["included_studies.all"]["issue_codes"])
        self.assertIsNone(payload["fields"]["studies_included"])
        frozen = self.freeze(base, "p06-freeze-unknown")
        self.assertEqual(frozen.status_code, 409, frozen.text)
        blockers = frozen.json()["detail"]["params"]["blockers"]
        self.assertIn("included_studies.all",
                      [item["params"].get("cell_id") for item in blockers
                       if item["code"] == "cell_unknown"])
        # 归组补齐 → 经确认的 1（与「未知」区分）
        analysis.save_study(db, "S2", "Second study", ["Z2"])
        payload = self.metrics(base)
        cells = self.cells(payload)
        self.assertEqual(cells["included_studies.all"]["value"], 2)
        self.assertEqual(cells["included_studies.all"]["issue_codes"], [])
        frozen = self.freeze(base, "p06-freeze-ok")
        self.assertEqual(frozen.status_code, 200, frozen.text)

    def test_confirmed_zero_is_zero_not_null(self):
        """「实际零」必须给 0（确定），不能保持 null。"""
        task_id, base, db = self.ready_fixture("p06-zero")
        payload = self.metrics(base)
        cells = self.cells(payload)
        self.assertEqual(cells["records_excluded_screening.db_registry"]["value"], 0)
        self.assertTrue(cells["records_excluded_screening.db_registry"]["certain"])
        self.assertEqual(cells["reports_excluded_fulltext.db_registry"]["value"], 0)
        self.assertEqual(cells["reports_not_retrieved.db_registry"]["value"], 0)
        self.assertTrue(cells["reports_not_retrieved.db_registry"]["certain"])

    def test_missing_fulltext_blocks_freeze(self):
        """未获取全文导致筛选未完成 → 冻结被拒并列出阻碍。"""
        task_id, base, db = self.new_task("p06-missing")
        self.import_ris(base, "missing.ris", [("F1", "Missing fulltext report", "")])
        self.set_source_type(base, "missing.ris", "database")
        self.decide(base, "F1", "include")
        # 全文阶段没有任何决定 → fulltext 待定
        frozen = self.freeze(base, "p06-missing-freeze")
        self.assertEqual(frozen.status_code, 409, frozen.text)
        self.assertEqual(frozen.json()["detail"]["code"], "snapshot_requires_review")
        self.assertEqual(self.metrics(base)["review_status"], "incomplete")


class RecordsEndpointTests(Helpers):
    """记录端点：cell_id 分页、游标与 CSV 模式。"""

    def test_cell_records_paginate_and_match_count(self):
        task_id, base, db = self.new_task("records")
        entries = [(f"R{i}", f"Record {i}", "") for i in range(1, 6)]
        self.import_ris(base, "records.ris", entries)
        self.set_source_type(base, "records.ris", "database")
        payload = self.metrics(base)
        expected = payload["fields"]["identified_rows_db"][0]["n"]
        seen, cursor, pages = set(), None, 0
        while True:
            params = {"cell_id": "records_identified.db_registry", "limit": 2}
            if cursor:
                params["cursor"] = cursor
            response = self.client.get(base + "/prisma-metrics/records",
                                       headers=self.headers, params=params)
            self.assertEqual(response.status_code, 200, response.text)
            body = response.json()
            self.assertIn("snapshot_id", body)
            self.assertIn("items", body)
            self.assertIn("next_cursor", body)
            for item in body["items"]:
                self.assertIn("counted", item)
                seen.add(item["record_id"])
            pages += 1
            cursor = body["next_cursor"]
            if cursor is None:
                break
            self.assertLess(pages, 10, "分页必须在有限页内结束")
        self.assertEqual(len(seen), expected, (seen, expected))
        self.assertGreater(pages, 1, "该格超过一页时必须分页")

    def test_stale_cursor_409(self):
        task_id, base, db = self.new_task("records-stale")
        self.import_ris(base, "stale.ris",
                        [(f"S{i}", f"Stale {i}", "") for i in range(1, 5)])
        self.set_source_type(base, "stale.ris", "database")
        first = self.client.get(base + "/prisma-metrics/records", headers=self.headers,
                                params={"cell_id": "records_identified.db_registry",
                                        "limit": 1})
        self.assertEqual(first.status_code, 200, first.text)
        cursor = first.json()["next_cursor"]
        self.assertIsNotNone(cursor)
        # 数据变化（导入新报告）→ 旧游标 409 stale_cursor
        self.import_ris(base, "stale2.ris", [("S9", "Stale extra", "")])
        stale = self.client.get(base + "/prisma-metrics/records", headers=self.headers,
                                params={"cell_id": "records_identified.db_registry",
                                        "limit": 1, "cursor": cursor})
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertEqual(stale.json()["detail"]["code"], "stale_cursor")

    def test_csv_mode_unchanged(self):
        task_id, base, db = self.new_task("records-csv")
        self.import_ris(base, "csv.ris", [("V1", "CSV report", "")])
        response = self.client.get(base + "/prisma-metrics/records",
                                   headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["content-disposition"],
                         'attachment; filename="prisma-task-records.csv"')
        lines = response.content.decode("utf-8-sig").splitlines()
        self.assertEqual(
            lines[0],
            "source_record_id,source_id,source_name,source_type,filename,"
            "row_index,state,canonical_key,original_title,initial_outcome,"
            "fulltext_outcome,metric_mode")
        self.assertEqual(len(lines), 2, lines)

    def test_snapshot_records_readable(self):
        task_id, base, db = self.ready_fixture("records-snap")
        frozen = self.freeze(base, "records-snap-freeze")
        self.assertEqual(frozen.status_code, 200, frozen.text)
        snapshot_id = frozen.json()["snapshot_id"]
        response = self.client.get(
            base + "/prisma-metrics/records", headers=self.headers,
            params={"cell_id": "included_reports.all", "snapshot_id": snapshot_id})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["snapshot_id"], snapshot_id)
        self.assertEqual({item["report_id"] for item in body["items"]},
                         {"K1", "K2"})
        # 取一个翻页游标（绑定当前的 context_version）
        page = self.client.get(
            base + "/prisma-metrics/records", headers=self.headers,
            params={"cell_id": "included_reports.all", "snapshot_id": snapshot_id,
                    "limit": 1})
        cursor = page.json()["next_cursor"]
        self.assertIsNotNone(cursor)
        # 快照后数据变化不影响已冻结清单
        analysis.save_study(db, "S3", "Third study", ["K1"])
        again = self.client.get(
            base + "/prisma-metrics/records", headers=self.headers,
            params={"cell_id": "included_reports.all", "snapshot_id": snapshot_id})
        self.assertEqual({item["report_id"] for item in again.json()["items"]},
                         {"K1", "K2"})
        # 游标绑定 context_version：数据变了 → 409 stale_cursor
        changed = self.client.get(
            base + "/prisma-metrics/records", headers=self.headers,
            params={"cell_id": "included_reports.all", "snapshot_id": snapshot_id,
                    "limit": 1, "cursor": cursor})
        self.assertEqual(changed.status_code, 409, changed.text)
        self.assertEqual(changed.json()["detail"]["code"], "stale_cursor")


class EmptyTaskSnapshotTests(Helpers):
    def test_empty_task_freeze_and_replay(self):
        created = self.client.post("/api/tasks", headers=self.headers,
                                   json={"name": "empty-snapshot-" + uuid.uuid4().hex[:6]})
        self.assertEqual(created.status_code, 201, created.text)
        base = "/api/tasks/" + created.json()["task_id"]
        live = self.metrics(base)
        self.assertEqual(live["context_version"], self.metrics(base)["context_version"])
        payload = {"context_version": live["context_version"],
                   "mode": "reviewer", "manual_cells": []}
        headers = {**self.headers, "Idempotency-Key": "empty-freeze"}
        response = self.client.post(base + "/prisma-metrics/snapshots", headers=headers, json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        snapshot_id = response.json()["snapshot_id"]
        replay = self.client.post(base + "/prisma-metrics/snapshots", headers=headers, json=payload)
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertEqual(replay.json()["snapshot_id"], snapshot_id)
        self.assertEqual(self.metrics(base, snapshot_id=snapshot_id)["snapshot_id"], snapshot_id)


class SnapshotIdempotencyTests(Helpers):
    """幂等、并发与只追加。"""

    def test_same_key_replays_same_snapshot(self):
        task_id, base, db = self.ready_fixture("idem")
        version = self.context_version(base)
        body = {"context_version": version, "mode": "reviewer", "manual_cells": []}
        first = self.client.post(
            base + "/prisma-metrics/snapshots",
            headers={**self.headers, "Idempotency-Key": "idem-1"}, json=body)
        self.assertEqual(first.status_code, 200, first.text)
        second = self.client.post(
            base + "/prisma-metrics/snapshots",
            headers={**self.headers, "Idempotency-Key": "idem-1"}, json=body)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(first.json()["snapshot_id"], second.json()["snapshot_id"])
        # 同键不同请求 → idempotency_conflict
        conflict = self.client.post(
            base + "/prisma-metrics/snapshots",
            headers={**self.headers, "Idempotency-Key": "idem-1"},
            json={**body, "manual_cells": [{"cell_id": "search_hits_reported",
                                            "value": 7, "basis": "changed"}]})
        self.assertEqual(conflict.status_code, 409, conflict.text)
        self.assertEqual(conflict.json()["detail"]["code"], "idempotency_conflict")
        # 只追加：三张表的 UPDATE / DELETE 都由库级触发器拒绝（六条触发器）
        guard_sql = (
            "UPDATE prisma_metric_snapshots SET review_status='incomplete'",
            "DELETE FROM prisma_metric_snapshots",
            "UPDATE prisma_snapshot_cells SET value=value+1",
            "DELETE FROM prisma_snapshot_cells",
            "UPDATE prisma_snapshot_records SET counted=0",
            "DELETE FROM prisma_snapshot_records",
        )
        with closing(sqlite3.connect(db)) as conn:
            for statement in guard_sql:
                with self.assertRaises(sqlite3.DatabaseError, msg=statement):
                    conn.execute(statement)
                conn.rollback()

    def test_data_change_after_preview_blocks_or_stales(self):
        """预览后发生成员写入 → 冻结 409（context_version 已变）。"""
        task_id, base, db = self.ready_fixture("stale")
        version = self.context_version(base)
        # 预览（读版本）后写入：新增一篇文章
        db_mod.upsert_articles(db, [Article(zotero_key="K9", title="Late report")],
                               [])
        response = self.client.post(
            base + "/prisma-metrics/snapshots",
            headers={**self.headers, "Idempotency-Key": "stale-freeze"},
            json={"context_version": version, "mode": "reviewer",
                  "manual_cells": []})
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["code"], "stale_preview")

    def test_freeze_requires_idempotency_key(self):
        task_id, base, db = self.ready_fixture("nokey")
        response = self.client.post(
            base + "/prisma-metrics/snapshots", headers=self.headers,
            json={"context_version": self.context_version(base),
                  "mode": "reviewer", "manual_cells": []})
        self.assertEqual(response.status_code, 422, response.text)

    def test_snapshot_missing_or_wrong_mode_is_explicit(self):
        task_id, base, db = self.ready_fixture("missing-snap")
        response = self.client.get(base + "/prisma-metrics", headers=self.headers,
                                   params={"snapshot_id": "ps-doesnotexist"})
        self.assertEqual(response.status_code, 404, response.text)
        frozen = self.freeze(base, "missing-snap-freeze")
        self.assertEqual(frozen.status_code, 200, frozen.text)
        wrong_mode = self.client.get(base + "/prisma-metrics", headers=self.headers,
                                     params={"snapshot_id": frozen.json()["snapshot_id"],
                                             "mode": "team"})
        # 单人任务请求 team 模式：快照模式不匹配 → 404（绝不换成当前版本）
        self.assertEqual(wrong_mode.status_code, 404, wrong_mode.text)


class ArchiveAlignmentTests(Helpers):
    """§3.3c：已归档报告不计入当前格；cells 与 metric_changes 一致。"""

    def test_archive_one_of_two_reports_on_same_study(self):
        task_id, base, db = self.ready_fixture("archive")
        payload = self.metrics(base)
        cells = self.cells(payload)
        self.assertEqual(cells["included_reports.all"]["value"], 2)
        self.assertEqual(cells["included_studies.all"]["value"], 1)
        batches = self.client.get(base + "/import-batches",
                                  headers=self.headers).json()["batches"]
        files = {}
        for batch in batches:
            body = self.client.get(f"{base}/import-batches/{batch['id']}",
                                  headers=self.headers).json()
            for item in body["files"]:
                files[item["filename"]] = item["file_id"]
        occurrence = None
        for batch in batches:
            rows = self.client.get(
                f"{base}/import-batches/{batch['id']}/occurrences?limit=100",
                headers=self.headers).json()["items"]
            for item in rows:
                if item["report_id"] == "K1":
                    occurrence = item["occurrence_id"]
        if occurrence is None:
            for batch in batches:
                rows = self.client.get(
                    f"{base}/import-batches/{batch['id']}/occurrences?limit=100",
                    headers=self.headers).json()["items"]
                for item in rows:
                    if item["title"] and "K1" in item["title"]:
                        occurrence = item["occurrence_id"]
        self.assertIsNotNone(occurrence)
        # 归档 K1（撤回其唯一来源 + 归档）
        preview, receipt = self.command(base, {
            "kind": "withdraw",
            "scope": {"occurrence_ids": [occurrence]},
            "options": {"count_disposition": "correction_after_screening",
                        "report_resolutions": [
                            {"report_id": "K1", "action": "archive_with_history",
                             "basis": "合成数据：归档一篇纳入报告"}]}},
            "archive-1")
        self.assertEqual(receipt["counts"]["reports_archived"], 1)
        payload = self.metrics(base)
        cells = self.cells(payload)
        # 纳入报告数减一；纳入研究数不变（同一研究仍有 K2）
        self.assertEqual(cells["included_reports.all"]["value"], 1)
        self.assertEqual(cells["included_studies.all"]["value"], 1)
        # 旧字段同口径
        self.assertEqual(payload["fields"]["reports_of_included_studies"], 1)
        self.assertEqual(payload["fields"]["studies_included"], 1)
        # 已归档报告不在任何当前格
        self.assertEqual(payload["report_ids"], ["K2"])
        # cells 与更正预览的 metric_changes 逐项对得上：预览宣布的每格
        # 「after」必须等于提交后的实际格值；研究数未变（1 → 1）故不宣布。
        changes = {item["cell_id"]: item for item in preview["metric_changes"]}
        self.assertEqual(changes["included_reports.all"]["before"], 2)
        self.assertEqual(changes["included_reports.all"]["after"],
                         cells["included_reports.all"]["value"])
        self.assertNotIn("included_studies.all", changes,
                         "研究数没有变化，不应出现在变化的格里")
        for cell_id, change in changes.items():
            self.assertEqual(change["after"], cells[cell_id]["value"], cell_id)
        # 再归档 K2 → 纳入研究数减一
        occurrence2 = None
        for batch in batches:
            rows = self.client.get(
                f"{base}/import-batches/{batch['id']}/occurrences?limit=100",
                headers=self.headers).json()["items"]
            for item in rows:
                if item["occurrence_id"] != occurrence and item["title"] \
                        and "K2" in item["title"]:
                    occurrence2 = item["occurrence_id"]
        self.assertIsNotNone(occurrence2)
        self.command(base, {
            "kind": "withdraw",
            "scope": {"occurrence_ids": [occurrence2]},
            "options": {"count_disposition": "correction_after_screening",
                        "report_resolutions": [
                            {"report_id": "K2", "action": "archive_with_history",
                             "basis": "合成数据：归档第二篇纳入报告"}]}},
            "archive-2")
        payload = self.metrics(base)
        cells = self.cells(payload)
        self.assertEqual(cells["included_reports.all"]["value"], 0)
        self.assertEqual(cells["included_studies.all"]["value"], 0)
        self.assertEqual(payload["fields"]["studies_included"], 0)

    def test_archive_keeps_prior_snapshot(self):
        task_id, base, db = self.ready_fixture("archive-snap")
        first = self.freeze(base, "archive-snap-1")
        self.assertEqual(first.status_code, 200, first.text)
        old = first.json()
        batches = self.client.get(base + "/import-batches",
                                  headers=self.headers).json()["batches"]
        occurrence = None
        for batch in batches:
            rows = self.client.get(
                f"{base}/import-batches/{batch['id']}/occurrences?limit=100",
                headers=self.headers).json()["items"]
            for item in rows:
                if item["report_id"] == "K1":
                    occurrence = item["occurrence_id"]
        self.command(base, {
            "kind": "withdraw",
            "scope": {"occurrence_ids": [occurrence]},
            "options": {"count_disposition": "correction_after_screening",
                        "report_resolutions": [
                            {"report_id": "K1", "action": "archive_with_history",
                             "basis": "合成数据：归档"}]}},
            "archive-snap-2")
        replay = self.metrics(base, snapshot_id=old["snapshot_id"])
        self.assertEqual(replay["snapshot_id"], old["snapshot_id"])
        self.assertEqual(self.cells(replay)["included_reports.all"]["value"], 2)


class MigrationAndCellInvariantTests(Helpers):
    """迁移 16 与「旧 fields 的每个数字都有格且逐项相同」。"""

    def test_migration_16_tables_and_version(self):
        task_id, base, db = self.new_task("mig16")
        self.import_ris(base, "mig.ris", [("M1", "Migration report", "")])
        # 触发一次读路径（迁移链）
        self.metrics(base)
        with closing(sqlite3.connect(db)) as conn:
            tables = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            versions = {row[0] for row in conn.execute(
                "SELECT version FROM workflow_migrations")}
        self.assertTrue({"prisma_metric_snapshots", "prisma_snapshot_cells",
                         "prisma_snapshot_records"} <= tables, tables)
        self.assertIn(16, versions)
        self.assertEqual(snapshots.VERSIONS, (16,))
        # 幂等：二跑零写入、不报错
        snapshots.migrate(db)
        snapshots.migrate(db)

    def test_every_old_field_number_has_matching_cell(self):
        task_id, base, db = self.ready_fixture("invariant")
        payload = self.metrics(base)
        cells = self.cells(payload)
        fields = payload["fields"]
        self.assertEqual(cells["records_screened.db_registry"]["value"],
                         fields["records_screened"])
        self.assertEqual(cells["records_excluded_screening.db_registry"]["value"],
                         fields["records_excluded_screening"])
        self.assertEqual(cells["reports_sought.db_registry"]["value"],
                         fields["reports_sought_db"])
        self.assertEqual(cells["reports_sought.other_sources"]["value"],
                         fields["reports_sought_other"])
        self.assertEqual(cells["reports_assessed.db_registry"]["value"],
                         fields["reports_assessed_db"])
        self.assertEqual(cells["reports_assessed.other_sources"]["value"],
                         fields["reports_assessed_other"])
        self.assertEqual(cells["reports_not_retrieved.db_registry"]["value"],
                         fields["reports_not_retrieved_db"])
        self.assertEqual(cells["included_reports.all"]["value"],
                         fields["reports_of_included_studies"])
        self.assertEqual(cells["included_studies.all"]["value"],
                         fields["studies_included"])
        self.assertEqual(cells["duplicates_removed.db_registry"]["value"],
                         fields["duplicates_removed"])
        # 每个格的值是非负整数或 null（未知不写 0）
        for cell in payload["cells"]:
            self.assertIn(cell["origin"],
                          ("derived", "reviewed_manual", "unavailable"))
            value = cell["value"]
            self.assertTrue(value is None or (isinstance(value, int) and value >= 0),
                            cell)
            self.assertIsInstance(cell["certain"], bool)
            self.assertIsInstance(cell["issue_codes"], list)
            self.assertIn("basis", cell)
        self.assertIn(payload["review_status"],
                      ("current", "requires_review", "incomplete"))
        self.assertIn("context_version", payload)


class TeamFixtureMixin:
    """团队任务夹具（整改 R1 起多个团队用例类共用）。

    真实建队：owner=reconciler、可选 coder 成员、团队 F1/F2 记录、属主库
    team_latched。不继承 ``Helpers``——由使用方以 ``(TeamFixtureMixin, Helpers)``
    组合，避免同一用例被子类重复收集。
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        import importlib
        cls.collab = importlib.import_module("coscreen.task_collaboration")
        cls.tf = importlib.import_module("coscreen.team_terminal_facts")
        cls.tr = importlib.import_module("coscreen.team_terminal_registry")
        cls.receipts = importlib.import_module("coscreen.team_flow_receipts")
        cls.tsl = importlib.import_module("custom_backend.team_source_lifecycle")
        cls.coding_evidence = importlib.import_module("coscreen.coding_evidence")

    def team_task(self, name: str, *, reports=("T1", "T2"), paused=True,
                  with_member=False, with_member_votes=False):
        response = self.client.post("/api/tasks", headers=self.headers,
                                    json={"name": name + "-" + uuid.uuid4().hex[:6]})
        self.assertEqual(response.status_code, 201, response.text)
        task_id = response.json()["task_id"]
        info = tasks_mod.find_task(task_id, main_mod.DATA_DIR)
        task_dir = Path(info.dir)
        owner = self.user
        collab_path = self.collab.shared_store_path(task_dir)
        if not collab_path.is_file():
            self.collab.initialize_task_store(
                task_dir, task_id=task_id, owner_user_id=owner["user_id"],
                owner_username=owner["username"])
        self.collab.set_business_role(
            collab_path, actor_user_id=owner["user_id"], user_id=owner["user_id"],
            business_role="reconciler", task_id=task_id)
        member = None
        base = f"/api/tasks/{task_id}"
        if with_member and not with_member_votes:
            # 只授 coder：冻结需要 consensus:write（裁决角色）。
            account = auth_mod.create_user("b4a-r1m-" + uuid.uuid4().hex[:6],
                                           "B4a-R1-Member-2026")
            member = {"user_id": account["id"], "username": account["username"],
                      "headers": {"Authorization": "Bearer "
                                  + auth_mod.create_access_token(
                                      account["id"], account["username"])}}
            self.collab.grant_role(collab_path, actor_user_id=owner["user_id"],
                                   user_id=member["user_id"], role="coder",
                                   task_id=task_id)
            self.collab.set_business_role(collab_path, actor_user_id=owner["user_id"],
                                          user_id=member["user_id"],
                                          business_role="coder", task_id=task_id)
        db = task_dir / (tasks_mod.slugify_screener(owner["username"]) + ".db")
        db_mod.init_db(db)
        workflow.migrate(db)
        self.tf.prepare_team_terminal_facts(db)
        self.receipts.prepare_team_flow_receipts(db)
        # 库的身份用产品给的那个：下面的来源清单按它登记，两者对不上时投票一律被拒。
        with closing(sqlite3.connect(str(db), timeout=15)) as conn, conn:
            conn.execute("UPDATE workflow_state SET team_latched=1 WHERE singleton=1")
        self.coding_evidence.ensure_fields(db)
        self.tr.prepare_team_terminal_registry(collab_path)
        with closing(sqlite3.connect(str(collab_path))) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT task_instance_id FROM main.team_task_protocol"
                               " LIMIT 1").fetchone()
        self.assertIsNotNone(row)
        self.tf.prepare_team_terminal_facts(collab_path)
        # 冻结/更正命令要求独立阶段全暂停；成员投票必须在阶段开启时进行，
        # 所以先投票、再按需暂停。
        self.import_ris(base, "team.ris",
                        [(key, "Team synthetic " + key, "10.6/" + key.lower())
                         for key in reports])
        self.set_source_type(base, "team.ris", "database")
        db_mod.upsert_articles(db, [Article(zotero_key=key, title="Team " + key)
                                    for key in reports], [])
        if with_member_votes:
            # 成员（唯一 coder）两阶段都投票 → 团队投影有结论，而属主个人
            # （reconciler）decisions 为空：两种口径必然不同。
            # 投票只能来自团队登记过的库：成员走真实的邀请接口进队，再打开一次
            # 任务（库文件建出来、登记进来源清单）。直接往协作库里写角色不算进队。
            account = auth_mod.create_user("b4a-r1m-" + uuid.uuid4().hex[:6],
                                           "B4a-R1-Member-2026")
            member = {"user_id": account["id"], "username": account["username"],
                      "headers": {"Authorization": "Bearer "
                                  + auth_mod.create_access_token(
                                      account["id"], account["username"])}}
            invited = self.client.post(base + "/collaboration/invite", headers=self.headers,
                                       json={"username": member["username"], "role": "coder"})
            self.assertEqual(invited.status_code, 201, invited.text)
            listed = self.client.get("/api/tasks", headers=member["headers"],
                                     params={"include_archived": "true"})
            self.assertEqual(listed.status_code, 200, listed.text[:300])
            progress = self.client.get(base + "/team-progress", headers=member["headers"])
            self.assertEqual(progress.status_code, 200, progress.text[:300])
            for key in reports:
                self._cast_vote(base, member["headers"], key, "/decisions")
                self._cast_vote(base, member["headers"], key, "/stage2/decisions")
        # 冻结核对要求独立阶段全暂停（与更正命令同一道门）。
        if paused:
            self.set_stages_paused(db, True)
        return task_id, base, db, member

    def _cast_vote(self, base, headers, key, route, decision="include") -> None:
        version = self.client.get(base + "/workflow-settings",
                                  headers=self.headers).json()["version"]
        response = self.client.post(
            base + route, headers=headers,
            json={"zotero_key": key, "decision": decision, "reason": "",
                  "notes": "", "tags": None, "expected_policy_version": version})
        self.assertEqual(response.status_code, 200, response.text)

    def set_stages_paused(self, db, paused: bool) -> None:
        mode = "paused" if paused else "all"
        stages = {stage: {"mode": mode, "source_ids": []}
                  for stage in ("screen", "fulltext", "coding")}
        with closing(sqlite3.connect(str(db))) as conn, conn:
            conn.execute("UPDATE workflow_state SET stages_json=? WHERE singleton=1",
                         (json.dumps(stages),))

class TeamModeTests(TeamFixtureMixin, Helpers):
    """团队模式的 cells / review_status / 快照读写（两种模式都覆盖）。"""

    def test_current_team_outputs_use_team_included_reports(self):
        _, base, db, _ = self.team_task(
            'team-current-outputs', with_member=True, with_member_votes=True)
        team = self.metrics(base, mode='team')
        self.assertEqual(team['report_ids'], ['T1', 'T2'])
        self.assertEqual(self.metrics(base)['report_ids'], None)
        preview = self.client.get(base + '/analysis/manuscript/preview', headers=self.headers,
                                  params={'mode': 'team'})
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()['included_report_ids'], team['report_ids'])
        evidence = self.client.get(base + '/evidence-map', headers=self.headers,
            params={'mode': 'team', 'x': 'year', 'y': 'journal'})
        self.assertEqual(evidence.status_code, 200, evidence.text)
        self.assertEqual(evidence.json()['included_report_ids'], team['report_ids'])
        for key in ('T1', 'T2'):
            self.set_retrieval(base, key, 'retrieved', 'team-output-retr-' + key)
        analysis.save_study(db, 'S1', 'Team study', ['T1', 'T2'])
        frozen = self.freeze(base, 'team-output-freeze', mode='team')
        self.assertEqual(frozen.status_code, 200, frozen.text)
        snapshot_id = frozen.json()['snapshot_id']
        for path, params in (('/analysis/manuscript/preview', {'mode': 'team'}),
                             ('/evidence-map', {'mode': 'team', 'x': 'year', 'y': 'journal'})):
            live = self.client.get(base + path, headers=self.headers, params=params)
            self.assertEqual(live.status_code, 200, live.text)
            self.assertEqual(live.json()['snapshot_id'], snapshot_id)
            self.assertEqual(live.json()['included_report_ids'], team['report_ids'])
            response = self.client.get(base + path, headers=self.headers,
                                       params={**params, 'snapshot_id': snapshot_id})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['included_report_ids'], team['report_ids'])
        occurrence = self.occurrences(base)[('team.ris', 'T1')][0]
        self.command(base, {'kind': 'withdraw', 'scope': {'occurrence_ids': [occurrence]},
            'options': {'count_disposition': 'correction_after_screening',
                        'report_resolutions': [{'report_id': 'T1',
                            'action': 'archive_with_history', 'basis': 'test archive'}]}},
            'team-output-archive')
        changed = self.metrics(base, mode='team')
        for path, params in (('/analysis/manuscript/preview', {'mode': 'team'}),
                             ('/evidence-map', {'mode': 'team', 'x': 'year', 'y': 'journal'})):
            live = self.client.get(base + path, headers=self.headers, params=params)
            if changed['report_ids'] is None:
                self.assertEqual(live.status_code, 409, live.text)
            else:
                self.assertEqual(live.status_code, 200, live.text)
                self.assertEqual(live.json()['included_report_ids'], changed['report_ids'])
                self.assertIsNone(live.json()['snapshot_id'])
            old = self.client.get(base + path, headers=self.headers,
                                  params={**params, 'snapshot_id': snapshot_id})
            self.assertEqual(old.status_code, 200, old.text)
            self.assertEqual(old.json()['included_report_ids'], team['report_ids'])

    def test_completed_team_empty_set_is_not_unavailable(self):
        _, base, _, member = self.team_task('team-empty-output', reports=('T1',),
                                            with_member=True, paused=False)
        self._cast_vote(base, member['headers'], 'T1', '/decisions', decision='exclude')
        self.assertEqual(self.metrics(base, mode='team')['report_ids'], [])
        for path, params in (('/analysis/manuscript/preview', {'mode': 'team'}),
                             ('/evidence-map', {'mode': 'team', 'x': 'year', 'y': 'journal'})):
            response = self.client.get(base + path, headers=self.headers, params=params)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['included_report_ids'], [])

    def test_team_library_scope_retains_excluded_library_reference(self):
        _, base, db, member = self.team_task('team-library-output',
            reports=('T1', 'T2', 'T3'), with_member=True, paused=False)
        for key in ('T1', 'T2', 'T3'):
            self._cast_vote(base, member['headers'], key, '/decisions')
            self._cast_vote(base, member['headers'], key, '/stage2/decisions',
                            decision='exclude' if key == 'T3' else 'include')
        self.set_stages_paused(db, True)
        team = self.metrics(base, mode='team')
        self.assertEqual(team['report_ids'], ['T1', 'T2'])
        preview = self.client.get(base + '/analysis/manuscript/preview', headers=self.headers,
            params={'mode': 'team', 'articles_scope': 'library'})
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()['included_report_ids'], ['T1', 'T2'])
        self.assertEqual(preview.json()['articles_scope'], 'library')
        self.assertIn('Team T3.', preview.json()['markdown'])
        selected = self.client.get(base + '/analysis/manuscript/preview', headers=self.headers,
                                   params={'mode': 'team'})
        self.assertEqual(selected.status_code, 200, selected.text)
        self.assertNotIn('Team T3.', selected.json()['markdown'])

    def test_incomplete_team_set_does_not_use_personal_decisions(self):
        _, base, db, _ = self.team_task('team-incomplete')
        db_mod.save_decision(db, 'T1', 'include')
        from coscreen import fulltext
        fulltext.save_stage2(db, 'T1', 'include')
        self.assertIsNone(self.metrics(base, mode='team')['report_ids'])
        reviewer = self.client.get(base + '/analysis/manuscript/preview',
                                   headers=self.headers, params={'mode': 'reviewer'})
        self.assertEqual(reviewer.status_code, 200, reviewer.text)
        self.assertEqual(reviewer.json()['included_report_ids'], ['T1'])
        for path, params in (('/analysis/manuscript/preview', {'mode': 'team'}),
                             ('/evidence-map', {'mode': 'team', 'x': 'year', 'y': 'journal'})):
            response = self.client.get(base + path, headers=self.headers, params=params)
            self.assertEqual(response.status_code, 409, response.text)
            self.assertEqual(response.json()['detail']['error_code'], 'team_included_set_unavailable')

    def test_team_cells_and_freeze(self):
        task_id, base, db, _member = self.team_task("team-cells")
        team = self.metrics(base, mode="team")
        self.assertEqual(team["mode"], "team")
        self.assertIn("current_team", team)
        self.assertIn("cells", team)
        self.assertIn(team["review_status"], ("incomplete", "requires_review", "current"))
        # 团队统计未对账（全员未筛）→ 冻结被拒并给阻碍
        frozen = self.freeze(base, "team-freeze-early", mode="team")
        self.assertEqual(frozen.status_code, 409, frozen.text)
        self.assertEqual(frozen.json()["detail"]["code"], "snapshot_requires_review")
        # reviewer 视图的格仍在（两种模式都要覆盖）
        reviewer = self.metrics(base, mode="reviewer")
        self.assertIn("cells", reviewer)
        self.assertNotIn("current_team", reviewer)


class TeamPermissionTests(TeamFixtureMixin, Helpers):
    """整改 R1 应修 1.2 / 1.3：团队冻结门三个权限分支与预览口径一致性。

    复审权限矩阵记为「行为正确、但作者套件零用例」——这里补成正式钉子：
    coder（无裁决权）403 ``team.role.denied``、阶段未全暂停 409
    ``stage_locked``、只读/降级 409 ``task_read_only``。
    """

    def test_member_without_adjudication_is_forbidden(self):
        task_id, base, db, member = self.team_task("team-forbid", with_member=True)
        version = self.context_version(base)
        response = self.client.post(
            base + "/prisma-metrics/snapshots",
            headers={**member["headers"], "Idempotency-Key": "team-forbid-1"},
            json={"context_version": version, "mode": "team", "manual_cells": []})
        self.assertEqual(response.status_code, 403, response.text)
        detail = response.json()["detail"]
        code = detail.get("error_code") or detail.get("code")
        self.assertEqual(code, "team.role.denied", detail)
        self.assertEqual((detail.get("params") or {}).get("required_role"),
                         "reconciler", detail)
        # 团队读也拒绝（同一道读门）
        read = self.client.get(base + "/prisma-metrics", headers=member["headers"],
                               params={"mode": "team"})
        self.assertEqual(read.status_code, 403, read.text)
        for path, params in (("/analysis/manuscript/preview", {"mode": "team"}),
                             ("/evidence-map", {"mode": "team", "x": "year", "y": "journal"})):
            output = self.client.get(base + path, headers=member["headers"], params=params)
            self.assertEqual(output.status_code, 403, output.text)

    def test_owner_stage_not_paused_is_stage_locked(self):
        task_id, base, db, _member = self.team_task("team-lock", paused=False)
        response = self.client.post(
            base + "/prisma-metrics/snapshots",
            headers={**self.headers, "Idempotency-Key": "team-lock-1"},
            json={"context_version": self.context_version(base), "mode": "team",
                  "manual_cells": []})
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["code"], "stage_locked",
                         response.text)

    def test_degraded_task_is_task_read_only(self):
        task_id, base, db, _member = self.team_task("team-degraded")
        info = tasks_mod.find_task(task_id, main_mod.DATA_DIR)
        task_json = Path(info.dir) / "task.json"
        original = task_json.read_bytes()
        try:
            task_json.write_bytes(b"{not-json!!")
            response = self.client.post(
                base + "/prisma-metrics/snapshots",
                headers={**self.headers, "Idempotency-Key": "team-degraded-1"},
                json={"context_version": "irrelevant", "mode": "team",
                      "manual_cells": []})
            self.assertEqual(response.status_code, 409, response.text)
            self.assertEqual(response.json()["detail"]["code"], "task_read_only",
                             response.text)
        finally:
            task_json.write_bytes(original)

    def test_team_preview_metric_changes_match_team_cells(self):
        """整改 R1 建议 2：团队任务的撤回预览按 team 投影推算。

        夹具里属主个人 decisions 为空（团队结论来自投影），personal 口径
        `records_screened`=0 而 team=2——按 personal 推算会让预览与实际
        不符。这里断言预览宣布的 `after` 与 team 模式 `cells` 逐项一致。
        """
        task_id, base, db, _member = self.team_task(
            "team-changes", with_member=True, with_member_votes=True)
        team = self.metrics(base, mode="team")
        team_cells = self.cells(team)
        personal = self.metrics(base, mode="reviewer")
        personal_cells = self.cells(personal)
        # 夹具的前提：两种口径确实不同（否则本用例没有判别力）
        self.assertNotEqual(
            team_cells["records_screened.db_registry"]["value"],
            personal_cells["records_screened.db_registry"]["value"],
            "夹具应让 team 与 personal 口径不同")
        files = []
        for batch in self.client.get(base + "/import-batches",
                                     headers=self.headers).json()["batches"]:
            body = self.client.get(f"{base}/import-batches/{batch['id']}",
                                   headers=self.headers).json()
            for item in body["files"]:
                files.append(item["file_id"])
        preview = self.client.post(
            base + "/review-corrections/preview", headers=self.headers,
            json={"kind": "withdraw", "scope": {"file_ids": [files[0]]},
                  "options": {"count_disposition": "correction_after_screening",
                              "report_resolutions": [
                                  {"report_id": "T1", "action": "retain_active",
                                   "basis": "合成数据：保留活动"}]}})
        self.assertEqual(preview.status_code, 200, preview.text)
        changes = preview.json()["metric_changes"]
        self.assertTrue(changes, "团队预览必须给出格变化（team 口径可算）")
        # 预览宣布的 before 必须等于 team 口径的当前值（不是 personal 的 0）
        announced = {item["cell_id"]: item for item in changes}
        for cell_id, item in announced.items():
            if cell_id in team_cells and item["before"] is not None:
                self.assertEqual(item["before"], team_cells[cell_id]["value"],
                                 (cell_id, item, team_cells.get(cell_id)))


class CsvSnapshotRejectionTests(TeamFixtureMixin, Helpers):
    """D1-88：CSV 导出模式（不带 ``cell_id``）不得静默忽略 ``snapshot_id``。

    冻结快照只存了每格的记录清单（供 ``cell_id`` JSON 分页用），没有 CSV 的
    十二列，无法按快照重放；因此带 ``snapshot_id`` 的 CSV 请求一律 422，
    绝不悄悄换成当前数据。团队任务先过团队读门（无权读者仍 403，且不泄露
    快照是否存在），再判 422——后者不依赖快照存在性。
    """

    @staticmethod
    def _assert_csv_snapshot_422(test: unittest.TestCase, response) -> None:
        test.assertEqual(response.status_code, 422, response.text)
        detail = response.json()["detail"]
        test.assertEqual(detail["code"], "invalid_command", detail)
        test.assertEqual(detail["params"], {
            "field": "snapshot_id",
            "reason": "csv_export_not_available_for_snapshot"}, detail)
        # 载荷里不放自然语言文案（只有 code + params）。
        test.assertEqual(set(detail), {"code", "params"}, detail)

    # 1) 不存在的 snapshot_id + CSV → 422（修前 200 + 当前数据 CSV）
    def test1_csv_with_unknown_snapshot_is_422(self):
        task_id, base, db = self.ready_fixture("csv-snap-unknown")
        response = self.client.get(
            base + "/prisma-metrics/records", headers=self.headers,
            params={"snapshot_id": "no-such-snapshot"})
        self._assert_csv_snapshot_422(self, response)

    # 2) 存在且冻结成功的 snapshot_id + CSV → 422（同样不能重放）
    def test2_csv_with_existing_frozen_snapshot_is_422(self):
        task_id, base, db = self.ready_fixture("csv-snap-frozen")
        frozen = self.freeze(base, "csv-snap-frozen-key")
        self.assertEqual(frozen.status_code, 200, frozen.text)
        snapshot_id = frozen.json()["snapshot_id"]
        response = self.client.get(
            base + "/prisma-metrics/records", headers=self.headers,
            params={"snapshot_id": snapshot_id})
        self._assert_csv_snapshot_422(self, response)

    # 3) 不带 snapshot_id 的 CSV → 200，与修前逐字节相同（表头 + 行 + BOM）
    def test3_csv_without_snapshot_is_byte_identical(self):
        task_id, base, db = self.ready_fixture("csv-snap-plain")
        response = self.client.get(base + "/prisma-metrics/records",
                                   headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["content-disposition"],
                         'attachment; filename="prisma-task-records.csv"')
        self.assertEqual(response.headers["cache-control"], "no-store")
        body = response.content
        self.assertTrue(body.startswith("\ufeff".encode("utf-8")), body[:8])
        lines = body.decode("utf-8-sig").splitlines()
        self.assertEqual(
            lines[0],
            "source_record_id,source_id,source_name,source_type,filename,"
            "row_index,state,canonical_key,original_title,initial_outcome,"
            "fulltext_outcome,metric_mode")
        self.assertEqual(len(lines), 3, lines)

    # 4) 团队任务：无权读团队数字的成员带 snapshot_id 的 CSV → 403（读门先于 422）
    def test4_team_member_without_read_gets_403_before_422(self):
        task_id, base, db, member = self.team_task("csv-snap-team", with_member=True)
        self.assertIsNotNone(member)
        response = self.client.get(
            base + "/prisma-metrics/records", headers=member["headers"],
            params={"mode": "team", "snapshot_id": "no-such-snapshot"})
        self.assertEqual(response.status_code, 403, response.text)
        # 读门形状沿用既有团队读门（不是 422、也不是快照 404）。
        self.assertNotEqual(response.status_code, 422, response.text)

    # 5) cell_id + snapshot_id 的 JSON 分支不变（快照可读、分页正常）
    def test5_json_branch_with_snapshot_unchanged(self):
        task_id, base, db = self.ready_fixture("csv-snap-json")
        frozen = self.freeze(base, "csv-snap-json-key")
        self.assertEqual(frozen.status_code, 200, frozen.text)
        snapshot_id = frozen.json()["snapshot_id"]
        response = self.client.get(
            base + "/prisma-metrics/records", headers=self.headers,
            params={"cell_id": "included_reports.all", "snapshot_id": snapshot_id})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["snapshot_id"], snapshot_id)
        self.assertEqual({item["report_id"] for item in body["items"]},
                         {"K1", "K2"})
        # 不存在的快照在 JSON 分支仍是 404（与 D1-88 无关，保持不变）。
        missing = self.client.get(
            base + "/prisma-metrics/records", headers=self.headers,
            params={"cell_id": "included_reports.all",
                    "snapshot_id": "no-such-snapshot"})
        self.assertEqual(missing.status_code, 404, missing.text)
        self.assertEqual(missing.json()["detail"]["code"], "not_found")

    # 6) 团队任务 × 属主与非属主 reconciler × CSV + snapshot_id → 422
    def test6_team_csv_with_snapshot_is_422_after_read_gate(self):
        """复审建议 S-1：团队读门**放行后**确实落到 422。

        现有第 1/2 条是单人任务、第 4 条只钉了无权成员的 403——「团队读门
        通过 → 422」这一格此前只由代码顺序保证。这里用团队属主与一个非属主
        reconciler 各验一次（`mode=team` / `mode=reviewer`，不存在的快照与
        真实冻结快照）：载荷必须与单人任务逐键相同（不含团队专属字段，也
        不泄露快照是否存在）。
        """
        task_id, base, db, member = self.team_task("csv-snap-team-owner",
                                                   with_member=True)
        self.assertIsNotNone(member)
        # 团队夹具的筛选尚未完成，冻结会被 409 拒（同 TeamModeTests）——本用例
        # 只钉「读门放行 → 422」，422 本就不依赖快照存在性，故用两个不存在的
        # id（存在的真实快照已在单人任务的 test2 覆盖）。
        snapshot_ids = ("no-such-snapshot", "also-missing-snapshot")
        # 非属主 reconciler（业务角色 = consensus/coding 读侧）。
        account = auth_mod.create_user("csv-rec-" + uuid.uuid4().hex[:6],
                                       "B4a-CSV-Rec-2026")
        reconciler = {"user_id": account["id"], "username": account["username"],
                      "headers": {"Authorization": "Bearer "
                                  + auth_mod.create_access_token(
                                      account["id"], account["username"])}}
        collab_path = self.collab.shared_store_path(
            Path(tasks_mod.find_task(task_id, main_mod.DATA_DIR).dir))
        self.collab.grant_role(collab_path, actor_user_id=self.user["user_id"],
                               user_id=reconciler["user_id"], role="reconciler",
                               task_id=task_id)
        self.collab.set_business_role(
            collab_path, actor_user_id=self.user["user_id"],
            user_id=reconciler["user_id"], business_role="reconciler",
            task_id=task_id)
        for label, headers in (("owner", self.headers),
                               ("reconciler", reconciler["headers"])):
            for mode in ("team", "reviewer"):
                for value in snapshot_ids:
                    response = self.client.get(
                        base + "/prisma-metrics/records", headers=headers,
                        params={"mode": mode, "snapshot_id": value})
                    self._assert_csv_snapshot_422(self, response)


class ReviewStatusRuleTests(Helpers):
    """整改 R1 应修 1.3：规则表自身的判别力（复审探针 q1 / q3 / n6 移植）。

    q1：必填格未知 → ``incomplete``（与 ``requires_review`` 明确区分）；
    q3/n6：必填格有数但 ``certain=false`` → 冻结被拒且 blockers 逐项给出。
    """

    def _complete_screening(self, name, *, with_retrieval=True, with_group=True):
        task_id, base, db = self.new_task(name)
        self.import_ris(base, "rs.ris", [("W1", "Rep W1", ""), ("W2", "Rep W2", "")])
        self.set_source_type(base, "rs.ris", "database")
        for key in ("W1", "W2"):
            self.decide(base, key, "include")
            self.decide(base, key, "include", "stage2")
            if with_retrieval:
                self.set_retrieval(base, key, "retrieved", "r-" + key + name)
        if with_group:
            analysis.save_study(db, "S1", "Study", ["W1", "W2"])
        return task_id, base, db

    def test_unknown_required_cell_is_incomplete_not_requires_review(self):
        # q1-a：全筛完但检索从未记录 → 必填格未知 → incomplete
        task_id, base, db = self._complete_screening("q1-noret",
                                                     with_retrieval=False)
        body = self.metrics(base)
        self.assertEqual(body["review_status"], "incomplete", body["issues"])
        self.assertIsNone(self.cells(body)["reports_not_retrieved.db_registry"]["value"])
        # q1-b：全筛完 + 归组缺失 → 必填格未知 → incomplete
        task_id, base, db = self._complete_screening("q1-nogroup",
                                                     with_group=False)
        body = self.metrics(base)
        self.assertEqual(body["review_status"], "incomplete", body["issues"])
        self.assertIsNone(self.cells(body)["included_studies.all"]["value"])
        # 对照：全知全确定、从未冻结 → requires_review（不是 incomplete）
        task_id, base, db = self._complete_screening("q1-known")
        self.assertEqual(self.metrics(base)["review_status"], "requires_review")

    def test_uncertain_required_cell_blocks_freeze(self):
        """q3 = n6：检索覆盖不全 → 该格有数但 certain=false → 冻结 409。"""
        task_id, base, db = self._complete_screening("q3-partret")
        # 追加第三个报告：直接落库（已激活、无批次），已检索但没记检索状态
        db_source = self.source_of(base, "rs.ris")
        db_mod.upsert_articles(db, [Article(zotero_key="W3", title="Rep W3")], [])
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO workflow_source_records(id,source_id,digest,"
                "row_index,filename,original_json,article_json,incoming_key,staged_key,"
                "canonical_key,outcome,state,created_at) VALUES('rec-w3',?,'d-w3',0,"
                "'manual.ris','{\"title\": \"Rep W3\"}','{}','W3','W3','W3',"
                "'accepted','active','t')", (db_source,))
        self.decide(base, "W3", "include")
        self.decide(base, "W3", "include", "stage2")
        analysis.save_study(db, "S2", "W3 study", ["W3"])
        body = self.metrics(base)
        self.assertEqual(body["review_status"], "requires_review", body["issues"])
        cell = self.cells(body)["reports_not_retrieved.db_registry"]
        self.assertEqual(cell["value"], 0)
        self.assertFalse(cell["certain"])
        frozen = self.freeze(base, "q3-partret-freeze")
        self.assertEqual(frozen.status_code, 409, frozen.text)
        self.assertEqual(frozen.json()["detail"]["code"], "snapshot_requires_review")
        blockers = frozen.json()["detail"]["params"]["blockers"]
        codes = {(item["code"], (item.get("params") or {}).get("cell_id"))
                 for item in blockers}
        self.assertIn(("cell_uncertain", "reports_not_retrieved.db_registry"),
                      codes, blockers)


class StagedRecordsDraftTests(Helpers):
    """整改 R1 应修 1.1：含未核对数据（待激活暂存行）只能算草稿。"""

    def test_staged_rows_force_incomplete_and_block_freeze(self):
        task_id, base, db = self.ready_fixture("r1-staged")
        # 筛选已完成后经 HTTP 导入新批次：记录停 staged、文章不激活
        self.import_ris(base, "late.ris", [("L1", "Late report", "")])
        body = self.metrics(base)
        self.assertEqual(body["pending"]["staged_records"], 1)
        self.assertEqual(body["review_status"], "incomplete", body["issues"])
        frozen = self.freeze(base, "r1-staged-freeze")
        self.assertEqual(frozen.status_code, 409, frozen.text)
        self.assertEqual(frozen.json()["detail"]["code"], "snapshot_requires_review")
        blockers = frozen.json()["detail"]["params"]["blockers"]
        staged = [item for item in blockers if item["code"] == "staged_records_pending"]
        self.assertEqual(len(staged), 1, blockers)
        self.assertEqual(staged[0]["params"]["staged_records"], 1)
        # 被拒不得落快照：三表零新增
        with closing(sqlite3.connect(db)) as conn:
            for table in ("prisma_metric_snapshots", "prisma_snapshot_cells",
                          "prisma_snapshot_records"):
                n = conn.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0]
                self.assertEqual(n, 0, table)


class SnapshotStoreFaultTests(Helpers):
    """整改 R1 建议 5：最近快照读失败 → 503（不得把存储错误变成 200）。"""

    def test_latest_snapshot_read_failure_is_503(self):
        task_id, base, db = self.ready_fixture("r1-storefault")
        from unittest import mock
        from custom_backend import prisma_task_metrics as ptm
        failing = sqlite3.DatabaseError("disk I/O error")
        # 第一次读（?snapshot_id= 以外的当前派生）就会读最近快照
        with mock.patch.object(ptm.snapshots, "latest_snapshot",
                               side_effect=failing):
            response = self.client.get(base + "/prisma-metrics", headers=self.headers)
        self.assertEqual(response.status_code, 503, response.text)
        detail = response.json()["detail"]
        self.assertEqual(detail["error_code"], "prisma_metrics_storage_unavailable")


class CursorBindingTests(Helpers):
    """整改 R1 应修 1.3（n4）：游标必须绑定 cell_id。"""

    def test_cursor_from_one_cell_rejected_on_another(self):
        task_id, base, db = self.ready_fixture("r1-cursor")
        first = self.client.get(base + "/prisma-metrics/records", headers=self.headers,
                                params={"cell_id": "included_reports.all", "limit": 1})
        self.assertEqual(first.status_code, 200, first.text)
        cursor = first.json()["next_cursor"]
        self.assertIsNotNone(cursor, "该格超过一页才有判别力")
        reuse = self.client.get(
            base + "/prisma-metrics/records", headers=self.headers,
            params={"cell_id": "records_identified.db_registry", "limit": 1,
                    "cursor": cursor})
        self.assertEqual(reuse.status_code, 409, reuse.text)
        self.assertEqual(reuse.json()["detail"]["code"], "stale_cursor")


class FingerprintValueTests(Helpers):
    """整改 R1 应修 1.3（q5）：只改格值（ids 不变）也必须脱离 current。"""

    def test_value_only_change_leaves_current(self):
        task_id, base, db = self.ready_fixture("r1-q5")
        frozen = self.freeze(base, "r1-q5-freeze")
        self.assertEqual(frozen.status_code, 200, frozen.text)
        before = self.metrics(base)
        self.assertEqual(before["review_status"], "current")
        # 新增一条指向 K1 的重复来源行：duplicates_removed 0→1、
        # records_identified.db_registry 2→3；study_ids/report_ids 不变。
        source_id = self.source_of(base, "search-a.ris")
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO workflow_source_records(id,source_id,digest,"
                "row_index,filename,original_json,article_json,incoming_key,staged_key,"
                "canonical_key,outcome,state,created_at) VALUES('rec-q5r1',?,'d-q5r1',9,"
                "'dup.ris','{\"title\": \"Dup row\"}','{}','K1b','K1b','K1',"
                "'accepted','active','t')", (source_id,))
        after = self.metrics(base)
        cells = self.cells(after)
        self.assertEqual(cells["duplicates_removed.db_registry"]["value"], 1)
        self.assertEqual(cells["records_identified.db_registry"]["value"], 3)
        self.assertEqual(after["study_ids"], before["study_ids"])
        self.assertEqual(after["report_ids"], before["report_ids"])
        self.assertEqual(after["review_status"], "requires_review",
                         after.get("issues"))
        self.assertIsNone(after["snapshot_id"])


class ArchiveFieldAlignmentTests(Helpers):
    """整改 R1 应修 1.3（n2）：归档后 cells 与旧 fields 两侧同步减一。"""

    def test_archive_decrements_cells_and_fields_together(self):
        task_id, base, db = self.ready_fixture("r1-n2")
        before = self.metrics(base)
        before_cells = self.cells(before)
        before_fields = before["fields"]
        self.assertEqual(before_cells["records_screened.db_registry"]["value"],
                         before_fields["records_screened"])
        files = []
        for batch in self.client.get(base + "/import-batches",
                                     headers=self.headers).json()["batches"]:
            body = self.client.get(f"{base}/import-batches/{batch['id']}",
                                   headers=self.headers).json()
            for item in body["files"]:
                files.append(item["file_id"])
        # 找到 K1 的 occ（files[0] 只有一个文件含 K1/K2 → 用 occurrence 更精确）
        occurrences = self.client.get(
            f"{base}/import-batches/"
            f"{self.client.get(base + '/import-batches', headers=self.headers).json()['batches'][0]['id']}"
            "/occurrences?limit=100", headers=self.headers).json()["items"]
        occ = next(item["occurrence_id"] for item in occurrences
                   if item["report_id"] == "K1")
        preview, receipt = self.command(base, {
            "kind": "withdraw", "scope": {"occurrence_ids": [occ]},
            "options": {"count_disposition": "correction_after_screening",
                        "report_resolutions": [
                            {"report_id": "K1", "action": "archive_with_history",
                             "basis": "合成数据：归档"}]}},
            "r1-n2-archive")
        self.assertEqual(receipt["counts"]["reports_archived"], 1)
        after = self.metrics(base)
        after_cells = self.cells(after)
        after_fields = after["fields"]
        for cell_id, field, old_cell in (
                ("records_screened.db_registry", "records_screened",
                 before_cells["records_screened.db_registry"]["value"]),
                ("reports_sought.db_registry", "reports_sought_db",
                 before_cells["reports_sought.db_registry"]["value"]),
                ("reports_assessed.db_registry", "reports_assessed_db",
                 before_cells["reports_assessed.db_registry"]["value"])):
            self.assertEqual(after_cells[cell_id]["value"], old_cell - 1, cell_id)
            self.assertEqual(after_fields[field], old_cell - 1, field)
            self.assertEqual(after_cells[cell_id]["value"], after_fields[field],
                             cell_id)
        # 预览宣布的 after 与提交后一致
        changes = {item["cell_id"]: item for item in preview["metric_changes"]}
        for cell_id, item in changes.items():
            if item["after"] is not None and cell_id in after_cells:
                self.assertEqual(item["after"], after_cells[cell_id]["value"],
                                 cell_id)


class FlowArithmeticTests(TeamFixtureMixin, Helpers):
    """整改 R2 第 I 部分（D1-83）：撤回后的流程图口径与算术自检。

    夹具（自建，不依赖 B4b-2 的 `irl_common_counts`）：数据库 A 3 行（R1、R2、
    R3）+ 数据库 B 2 行（R1、R3 各一条同 DOI 的跨库重复来源行）+ 其他来源 1 行
    R5 = 6 识别行；去重 2（B 库两条）；初筛 4（R1/R2/R3/R5）；1 排除（R5）；
    拟获取 3（R1/R2/R3）；未获取 1（R2）；评估 2（R1/R3）；全文排除 0；
    纳入报告 2（R1/R3）；纳入研究 1。
    """

    BASELINE = {
        'records_identified.db_registry': 5,
        'records_identified.other_sources': 1,
        'duplicates_removed.db_registry': 2,
        'records_screened.db_registry': 3,
        'records_screened.other_sources': 1,
        'records_excluded_screening.other_sources': 1,
        'reports_sought.db_registry': 3,
        'reports_not_retrieved.db_registry': 1,
        'reports_assessed.db_registry': 2,
        'reports_excluded_fulltext.db_registry': 0,
    }

    def common_counts_fixture(self, name: str):
        task_id, base, db = self.new_task(name)
        self.import_ris(base, "a-db.ris",
                        [("R1", "Rep R1", "10.9/r1"),
                         ("R2", "Rep R2", "10.9/r2"),
                         ("R3", "Rep R3", "10.9/r3")])
        self.import_ris(base, "b-db.ris",
                        [("R1", "Rep R1", "10.9/r1"),
                         ("R3", "Rep R3", "10.9/r3")])
        self.import_ris(base, "c-other.ris", [("R5", "Rep R5", "10.9/r5")])
        self.set_source_type(base, "a-db.ris", "database")
        self.set_source_type(base, "b-db.ris", "database")
        self.set_source_type(base, "c-other.ris", "website")
        for key in ("R1", "R2", "R3"):
            self.decide(base, key, "include")
        self.decide(base, "R5", "exclude")
        for key in ("R1", "R3"):
            self.decide(base, key, "include", "stage2")
        for key in ("R1", "R2", "R3"):
            self.set_retrieval(base, key, "retrieved", "cc-retr-" + key)
        self.set_retrieval(base, "R2", "not_retrieved", "cc-nr-R2")
        analysis.save_study(db, "S1", "Study one", ["R1", "R3"])
        return task_id, base, db

    def values(self, payload: dict) -> dict:
        return {cell["cell_id"]: cell["value"] for cell in payload["cells"]}

    def assert_baseline(self, payload: dict) -> None:
        values = self.values(payload)
        for cell_id, expected in self.BASELINE.items():
            self.assertEqual(values[cell_id], expected, cell_id)
        self.assertEqual(payload["flow_arithmetic"]["status"], "ok",
                         payload["flow_arithmetic"])

    # 1. 共同计数基准：撤 B 库的 R1 来源行（import_error + retain_active）
    def test_resolution_for_still_active_report_warns(self):
        """整改 R3 建议 2：对「仍有其它活动来源」的报告给归档选择 → warn 不静默。

        撤 B 库那条行（`import_error`）时给同报告的 `archive_with_history`：
        报告另一来源仍活动 → 归档不会发生；预览必须明说（warn，不阻断）。
        """
        task_id, base, db = self.common_counts_fixture("fa-res-warn")
        occ = self.occurrences(base)[("b-db.ris", "R1")][0]
        preview = self.client.post(
            base + "/review-corrections/preview", headers=self.headers,
            json={"kind": "withdraw", "scope": {"occurrence_ids": [occ]},
                  "options": {"count_disposition": "import_error_outside_scope",
                              "report_resolutions": [
                                  {"report_id": "R1",
                                   "action": "archive_with_history",
                                   "basis": "合成数据：要求归档"}]}})
        self.assertEqual(preview.status_code, 200, preview.text)
        body = preview.json()
        self.assertTrue(body["can_commit"], body)
        issues = [i for i in body["issues"]
                  if i["code"] == "report_resolution_not_applicable"]
        self.assertEqual(len(issues), 1, body["issues"])
        self.assertEqual(issues[0]["severity"], "warn")
        self.assertEqual(issues[0]["params"]["report_id"], "R1")
        self.assertEqual(issues[0]["params"]["requested_action"],
                         "archive_with_history")
        # 提交也确实没有归档（与 warn 一致）
        commit = self.client.post(
            base + "/review-corrections/commit",
            headers={**self.headers, "Idempotency-Key": "fa-res-warn-1"},
            json={"preview_id": body["preview_id"],
                  "context_version": body["context_version"]})
        self.assertEqual(commit.status_code, 200, commit.text)
        self.assertEqual(commit.json()["counts"]["reports_archived"], 0)
        with closing(sqlite3.connect(db)) as conn:
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM review_correction_report_archive").fetchone()[0], 0)

    def test_import_error_row_leaves_identification(self):
        task_id, base, db = self.common_counts_fixture("fa-import-error")
        before = self.metrics(base)
        self.assert_baseline(before)
        baseline_ids = {
            cell_id: self.cell_ids(base, cell_id)
            for cell_id in ("records_screened.db_registry",
                            "reports_sought.db_registry",
                            "reports_assessed.db_registry",
                            "included_reports.all", "included_studies.all")}
        occ = self.occurrences(base)[("b-db.ris", "R1")][0]
        preview, _receipt = self.command(base, {
            "kind": "withdraw", "scope": {"occurrence_ids": [occ]},
            "options": {"count_disposition": "import_error_outside_scope",
                        "report_resolutions": [
                            {"report_id": "R1", "action": "retain_active",
                             "basis": "库 A 仍有同一报告的有效来源"}]}},
            "fa-ie-1")
        after = self.metrics(base)
        values = self.values(after)
        # 识别 6 → 5（db 5 → 4）、去重 2 → 1
        self.assertEqual(values["records_identified.db_registry"], 4)
        self.assertEqual(values["records_identified.other_sources"], 1)
        self.assertEqual(values["duplicates_removed.db_registry"], 1)
        # 后续阶段全部不变（值与 id 集合）
        for cell_id, expected in (
                ("records_screened.db_registry", 3),
                ("reports_sought.db_registry", 3),
                ("reports_assessed.db_registry", 2)):
            self.assertEqual(values[cell_id], expected, cell_id)
            self.assertEqual(self.cell_ids(base, cell_id), baseline_ids[cell_id],
                             cell_id)
        # 纳入两格在「有一篇未获取」时是 null（旧口径）；改用 id 集合对账。
        self.assertEqual(
            len(self.cell_ids(base, "included_reports.all")), 2)
        self.assertEqual(
            self.cell_ids(base, "included_reports.all"),
            baseline_ids["included_reports.all"])
        self.assertEqual(
            len(self.cell_ids(base, "included_studies.all")), 1)
        # 去向信息格 0 → 1，且不参与减法
        dest = next(cell for cell in after["cells"]
                    if cell["cell_id"] ==
                    "records_removed_before_screening.import_error_outside_scope")
        self.assertEqual(dest["value"], 1)
        self.assertIs(dest["subtracted_from_identified"], False)
        self.assertEqual(after["flow_arithmetic"]["status"], "ok", after["flow_arithmetic"])
        # 预览的 metric_changes 与提交后实际变化的格**集合相等**（双向）
        before_values = self.values(before)
        changed = {cell_id for cell_id in set(before_values) | set(values)
                   if before_values.get(cell_id) != values.get(cell_id)
                   and cell_id != "records_parsed"}
        announced = {item["cell_id"] for item in preview["metric_changes"]}
        self.assertEqual(announced, changed,
                         (announced ^ changed, announced, changed))
        # 记录端点：被撤回的错批行不在识别格清单里
        identified_ids = self.cell_ids(base, "records_identified.db_registry")
        self.assertNotIn(occ, identified_ids)
        self.assertEqual(len(identified_ids), 4)

    # 2. 同一行改按 eligible_search_removed_before_screening 撤回
    def test_eligible_row_stays_identified_leaves_dedup(self):
        task_id, base, db = self.common_counts_fixture("fa-eligible")
        occ = self.occurrences(base)[("b-db.ris", "R1")][0]
        self.command(base, {
            "kind": "withdraw", "scope": {"occurrence_ids": [occ]},
            "options": {"count_disposition":
                        "eligible_search_removed_before_screening",
                        "report_resolutions": [
                            {"report_id": "R1", "action": "retain_active",
                             "basis": "库 A 仍有有效来源"}]}},
            "fa-el-1")
        after = self.metrics(base)
        values = self.values(after)
        self.assertEqual(values["records_identified.db_registry"], 5)
        self.assertEqual(values["duplicates_removed.db_registry"], 1)
        self.assertEqual(
            values["records_removed_before_screening.eligible_search_removed_before_screening"],
            1)
        cell = next(cell for cell in after["cells"]
                    if cell["cell_id"] ==
                    "records_removed_before_screening.eligible_search_removed_before_screening")
        self.assertIs(cell["subtracted_from_identified"], True)
        self.assertEqual(values["records_screened.db_registry"], 3)
        self.assertEqual(after["flow_arithmetic"]["status"], "ok",
                         after["flow_arithmetic"])

    # 3. 最后一行按更正口径撤回 + retain_active：correction 格 0
    def test_retained_last_row_not_in_destination(self):
        task_id, base, db = self.common_counts_fixture("fa-retained")
        occs = self.occurrences(base)
        # R2 只有 A 库一条来源行 → 撤它就是「最后一行」
        before = self.metrics(base)
        self.assert_baseline(before)
        occ = occs[("a-db.ris", "R2")][0]
        self.command(base, {
            "kind": "withdraw", "scope": {"occurrence_ids": [occ]},
            "options": {"count_disposition": "correction_after_screening",
                        "report_resolutions": [
                            {"report_id": "R2", "action": "retain_active",
                             "basis": "历史报告仍在视图"}]}},
            "fa-rl-1")
        after = self.metrics(base)
        values = self.values(after)
        self.assertEqual(values["records_identified.db_registry"], 5)
        self.assertEqual(values["duplicates_removed.db_registry"], 2)
        self.assertEqual(
            values["records_removed_before_screening.correction_after_screening"], 0)
        self.assertEqual(values["records_withdrawn.total"], 1)
        self.assertEqual(values["records_screened.db_registry"], 3)
        self.assertEqual(after["flow_arithmetic"]["status"], "ok",
                         after["flow_arithmetic"])

    # 4. 归档 R1（A、B 两行分两次按更正口径撤回）：6 = 1 + 2 + 3
    def test_archive_keeps_arithmetic_balanced(self):
        task_id, base, db = self.common_counts_fixture("fa-archive")
        occs = self.occurrences(base)
        # 先撤 B 库那条跨库重复来源行（它已被判为 confirmed_duplicate，
        # 阶段是「未识别」→ 只能按 import_error 撤回，进信息格）。
        self.command(base, {
            "kind": "withdraw", "scope": {"occurrence_ids": [occs[("b-db.ris", "R1")][0]]},
            "options": {"count_disposition": "import_error_outside_scope",
                        "report_resolutions": [
                            {"report_id": "R1", "action": "retain_active",
                             "basis": "A 库仍有来源"}]}},
            "fa-ar-1")
        # 再撤 A 库那条有效来源行（R1 的最后一行）并按更正口径归档 → 进
        # correction 格（报告离开活动集合，这一行确实被移出筛选）。
        self.command(base, {
            "kind": "withdraw", "scope": {"occurrence_ids": [occs[("a-db.ris", "R1")][0]]},
            "options": {"count_disposition": "correction_after_screening",
                        "report_resolutions": [
                            {"report_id": "R1", "action": "archive_with_history",
                             "basis": "归档 R1"}]}},
            "fa-ar-2")
        after = self.metrics(base)
        values = self.values(after)
        # 第一次是 import_error（信息格），第二次是 correction（参与减法）。
        self.assertEqual(
            values["records_removed_before_screening.correction_after_screening"], 1,
            values)
        self.assertEqual(
            values["records_removed_before_screening.import_error_outside_scope"], 1,
            values)
        self.assertEqual(after["flow_arithmetic"]["status"], "ok",
                         after["flow_arithmetic"])
        # 本夹具的 B 库 R1 行在导入时已被判 confirmed_duplicate（阶段=未识别），
        # 只能按 import_error 撤回 → 离开识别数、进信息格；随后 A 库 R1 的最后
        # 一行按更正口径归档 → 留在识别数、进参与减法的格。故 5 = 1 + 1 + 3
        # （任务书 §2.2 第 4 条给的 6 = 1 + 2 + 3 对应两行都按更正口径的夹具）。
        self.assertEqual(after["flow_arithmetic"]["left"], 5)
        self.assertEqual(after["flow_arithmetic"]["right"], 5)
        self.assertEqual(after["flow_arithmetic"]["identified"], 5)
        self.assertEqual(after["flow_arithmetic"]["deduplicated"], 1)
        self.assertEqual(after["flow_arithmetic"]["removed_participating"], 1)
        self.assertEqual(after["flow_arithmetic"]["active_reports"], 3)

    # 5. 唯一来源、尚未筛选的行按 import_error 撤回：识别 −1，初筛不变
    def test_unique_unverified_row_leaves_identification_only(self):
        task_id, base, db = self.new_task("fa-unique")
        self.import_ris(base, "a-db.ris",
                        [("U1", "Rep U1", "10.9/u1"), ("U2", "Rep U2", "10.9/u2")])
        self.set_source_type(base, "a-db.ris", "database")
        self.decide(base, "U1", "include")
        occ = self.occurrences(base)[("a-db.ris", "U2")][0]
        before = self.metrics(base)
        self.command(base, {
            "kind": "withdraw", "scope": {"occurrence_ids": [occ]},
            "options": {"count_disposition": "import_error_outside_scope"}},
            "fa-un-1")
        after = self.metrics(base)
        before_values = self.values(before)
        values = self.values(after)
        self.assertEqual(values["records_identified.db_registry"],
                         before_values["records_identified.db_registry"] - 1)
        self.assertEqual(values["records_screened.db_registry"],
                         before_values["records_screened.db_registry"])

    # 6. 人为制造不闭合 → flow_arithmetic_mismatch 为 block，冻结 409
    #
    # 完整来路下来源行与目录必然一致（恒等式由派生保证），所以「真实」不闭合只能
    # 来自本模块的重复计数缺陷。这里用两条互补的钉子：
    #   (a) 直接调自检函数：给一组「同一条行既在去重基数又在参与减法的去向格」的
    #       格（D1-83 要防的双重计数），必须判 mismatch；
    #   (b) HTTP 侧注入一次 mismatch，断言 issue 形状、review_status、冻结 409 与
    #       阻碍清单（覆盖「去掉自检 → 本用例变红」）。
    def test_flow_arithmetic_selfcheck_unit(self):
        from custom_backend import prisma_task_metrics as ptm
        cells = [
            {'cell_id': 'records_identified.db_registry', 'value': 3, 'certain': True},
            {'cell_id': 'records_identified.other_sources', 'value': 0, 'certain': True},
            {'cell_id': 'records_identified.unclassified', 'value': 0, 'certain': True},
            {'cell_id': 'duplicates_removed.db_registry', 'value': 1, 'certain': True},
            {'cell_id': 'duplicates_removed.other_sources', 'value': 0, 'certain': True},
            {'cell_id': 'records_removed_before_screening.eligible_search_removed_before_screening',
             'value': 1, 'certain': True},
            {'cell_id': 'records_removed_before_screening.correction_after_screening',
             'value': 0, 'certain': True},
            {'cell_id': 'records_removed_before_screening.import_error_outside_scope',
             'value': 0, 'certain': True},
        ]
        # 3 识别 = 1 去重 + 1 去向格 + 1 活动报告 → 双重计数（合计 3 vs 3？）
        # 这里构造真正的不闭合：右侧 = 1 + 1 + 2 = 4 ≠ 3。
        check = ptm._flow_arithmetic(cells, active_reports=2,
                                     complete_provenance=True, unidentified=False)
        self.assertEqual(check['status'], 'mismatch', check)
        self.assertNotEqual(check['params']['left'], check['params']['right'])
        # 闭合的一组 → ok
        closed = ptm._flow_arithmetic(cells, active_reports=1,
                                      complete_provenance=True, unidentified=False)
        self.assertEqual(closed['status'], 'ok', closed)
        # 判不了的一组 → not_checkable（不得报 mismatch）
        not_checkable = ptm._flow_arithmetic(
            cells, active_reports=None, complete_provenance=False,
            unidentified=False)
        self.assertEqual(not_checkable['status'], 'not_checkable', not_checkable)

    def test_mismatch_blocks_freeze_over_http(self):
        task_id, base, db = self.ready_fixture("fa-mismatch")
        from unittest import mock
        from custom_backend import prisma_task_metrics as ptm
        original = ptm._flow_arithmetic

        def broken(*args, **kwargs):
            result = original(*args, **kwargs)
            if result['status'] == 'ok':
                result = {'status': 'mismatch',
                          'params': {'identified': 2, 'deduplicated': 1,
                                     'removed_participating': 0,
                                     'active_reports': 2, 'left': 2, 'right': 3}}
            return result

        with mock.patch.object(ptm, '_flow_arithmetic', side_effect=broken):
            payload = self.metrics(base)
        codes = [issue["code"] for issue in payload["issues"]]
        self.assertIn("flow_arithmetic_mismatch", codes, payload["issues"])
        mismatch = next(issue for issue in payload["issues"]
                        if issue["code"] == "flow_arithmetic_mismatch")
        self.assertEqual(mismatch["severity"], "block")
        self.assertEqual(mismatch["params"]["left"], 2)
        self.assertEqual(mismatch["params"]["right"], 3)
        self.assertNotEqual(payload["review_status"], "current")
        with mock.patch.object(ptm, '_flow_arithmetic', side_effect=broken):
            frozen = self.freeze(base, "fa-mismatch-freeze")
        self.assertEqual(frozen.status_code, 409, frozen.text)
        self.assertEqual(frozen.json()["detail"]["code"], "snapshot_requires_review")
        blockers = frozen.json()["detail"]["params"]["blockers"]
        self.assertIn("flow_arithmetic_mismatch",
                      [item["code"] for item in blockers], blockers)

    # 7. 旧库（没有来源记录）→ not_checkable 为 info，冻结行为不变
    def test_legacy_task_not_checkable_does_not_change_freeze(self):
        task_id, base, db = self.new_task("fa-legacy")
        db_mod.upsert_articles(db, [Article(zotero_key="L1", title="Legacy L1"),
                                    Article(zotero_key="L2", title="Legacy L2")], [])
        self.decide(base, "L1", "include")
        self.decide(base, "L1", "include", "stage2")
        self.decide(base, "L2", "exclude")
        payload = self.metrics(base)
        codes = [issue["code"] for issue in payload["issues"]]
        self.assertIn("flow_arithmetic_not_checkable", codes, payload["issues"])
        check = next(issue for issue in payload["issues"]
                     if issue["code"] == "flow_arithmetic_not_checkable")
        self.assertEqual(check["severity"], "info")
        self.assertNotIn("flow_arithmetic_mismatch", codes)
        # 判不了不改变冻结行为：该任务的冻结结果由**其它**既有门（provenance /
        # 归组 / 未获取）决定，与加入自检前的行为一致——这里只断言自检本身
        # 不额外阻断（不出现 flow_arithmetic_mismatch 阻碍）。
        frozen = self.freeze(base, "fa-legacy-freeze")
        blockers = (frozen.json().get("detail") or {}).get("params", {}).get(
            "blockers") or []
        self.assertNotIn("flow_arithmetic_mismatch",
                         [item["code"] for item in blockers], blockers)
        self.assertEqual(frozen.status_code, 409, frozen.text)

    # 8. 团队任务：第 1 条的 team 口径行为与 metric_changes 一致
    def test_team_flow_arithmetic_and_preview(self):
        task_id, base, db, _member = self.team_task(
            "fa-team", with_member=True, with_member_votes=True)
        team = self.metrics(base, mode="team")
        self.assertEqual(team["flow_arithmetic"]["status"], "ok",
                         team["flow_arithmetic"])
        files = []
        for batch in self.client.get(base + "/import-batches",
                                     headers=self.headers).json()["batches"]:
            body = self.client.get(f"{base}/import-batches/{batch['id']}",
                                   headers=self.headers).json()
            files.extend(item["file_id"] for item in body["files"])
        self.assertEqual(len(files), 1)
        before_team = self.values(team)
        preview = self.client.post(
            base + "/review-corrections/preview", headers=self.headers,
            json={"kind": "withdraw", "scope": {"file_ids": [files[0]]},
                  "options": {"count_disposition": "correction_after_screening",
                              "report_resolutions": [
                                  {"report_id": "T1", "action": "retain_active",
                                   "basis": "合成数据：保留活动"}]}})
        self.assertEqual(preview.status_code, 200, preview.text)
        changes = {item["cell_id"]: item for item in preview.json()["metric_changes"]}
        team_cells = self.cells(team)
        for cell_id, item in changes.items():
            if item["before"] is not None and cell_id in team_cells:
                self.assertEqual(item["before"], team_cells[cell_id]["value"],
                                 (cell_id, item, team_cells.get(cell_id)))
        self.assertEqual(before_team["records_identified.db_registry"], 2)

    # 9. 记录端点：错批撤回行在信息格里
    def test_withdrawn_row_in_information_cell_not_identification(self):
        task_id, base, db = self.common_counts_fixture("fa-records")
        occ = self.occurrences(base)[("b-db.ris", "R1")][0]
        self.command(base, {
            "kind": "withdraw", "scope": {"occurrence_ids": [occ]},
            "options": {"count_disposition": "import_error_outside_scope",
                        "report_resolutions": [
                            {"report_id": "R1", "action": "retain_active",
                             "basis": "A 库仍有来源"}]}},
            "fa-rc-1")
        identified = self.cell_ids(base, "records_identified.db_registry")
        self.assertNotIn(occ, identified)
        information = self.cell_ids(
            base, "records_removed_before_screening.import_error_outside_scope")
        self.assertEqual(information, [occ])


class DigestContentSensitivityTests(Helpers):
    """整改 R2 第 II 部分（D-1）：任何存储的任何写入都让 context_version 变。

    通用用例遍历 ``_DIGEST_SQL`` 的每一张表（含新加的 ``coding_dimensions``）：
    插入 → 原地改（时间列保持原值，等价同秒）→ 删除，每一步都必须变版本。
    """

    DIGEST_STAMP = "2026-11-25T00:00:00"

    def _write(self, db, statements):
        with closing(sqlite3.connect(str(db))) as conn, conn:
            conn.execute("PRAGMA foreign_keys=OFF")
            for sql, params in statements:
                conn.execute(sql, params)

    def _digest(self, task_id):
        from coscreen import review_corrections as corrections
        info = tasks_mod.find_task(task_id, main_mod.DATA_DIR)
        return corrections._member_revision_digest(
            Path(info.dir), Path(info.dir) / (
                tasks_mod.slugify_screener(self.user["username"]) + ".db"))

    def _table_writes(self, db, key):
        """每张表：``(setup, insert, update, delete)`` 四段（真实 schema）。

        ``setup`` 是满足外键 / 结构前置的行（如先建 review_studies），不进断言；
        后三段才是「插入 / 原地改（时间列保持原值）/ 删除」。``update`` 为
        ``None`` 表示追加型表（``analysis_runs`` 有不可变触发器）。
        """
        stamp = self.DIGEST_STAMP
        study = (("INSERT OR REPLACE INTO review_studies(id,label) "
                  "VALUES('R2S','s')", ()),)

        def dim(dim_id, name):
            return (("INSERT OR REPLACE INTO coding_dimensions(id,name,dtype,"
                     "options_json,multi_select,unit,description,section,position,"
                     "created_at) VALUES(?,?,'text','[]',0,'','','',?,?)",
                     (dim_id, name, dim_id, stamp)),)

        td = (("INSERT OR REPLACE INTO title_duplicate_reviews(review_id,"
               "normalized_title,status,members_json,keeper_key,decision_by,"
               "created_at,updated_at) VALUES('R2TD','t','not_duplicate','[]',?,"
               "'me',?,?)", (key, stamp, stamp)),)
        return {
            "decisions": ((),
                ("INSERT OR REPLACE INTO decisions(zotero_key,decision,"
                 "exclusion_reason,notes,tags,screened_at,updated_at) "
                 "VALUES(?,?,?,?,?,?,?)",
                 (key, "include", "", "", "", stamp, stamp)),
                ("UPDATE decisions SET decision='exclude', updated_at=? "
                 "WHERE zotero_key=?", (stamp, key)),
                ("DELETE FROM decisions WHERE zotero_key=?", (key,))),
            "stage2_decisions": ((),
                ("INSERT OR REPLACE INTO stage2_decisions(zotero_key,decision,"
                 "exclusion_reason,notes,tags,screened_at,updated_at) "
                 "VALUES(?,?,?,?,?,?,?)", (key, "include", "", "", "", stamp, stamp)),
                ("UPDATE stage2_decisions SET decision='maybe', updated_at=? "
                 "WHERE zotero_key=?", (stamp, key)),
                ("DELETE FROM stage2_decisions WHERE zotero_key=?", (key,))),
            "highlights": ((),
                ("INSERT INTO highlights(zotero_key,page,text,color,note,created_at) "
                 "VALUES(?,1,'t','jade','',?)", (key, stamp)),
                ("UPDATE highlights SET note='changed' WHERE zotero_key=?", (key,)),
                ("DELETE FROM highlights WHERE zotero_key=?", (key,))),
            "fulltexts": ((),
                ("INSERT OR REPLACE INTO fulltexts(zotero_key,filename,path,sha256,"
                 "n_pages,added_at) VALUES(?,'x.pdf','p','s1',0,?)", (key, stamp)),
                ("UPDATE fulltexts SET sha256='s2', added_at=? WHERE zotero_key=?",
                 (stamp, key)),
                ("DELETE FROM fulltexts WHERE zotero_key=?", (key,))),
            "coding_values": (dim(101, "R2CV"),
                ("INSERT OR REPLACE INTO coding_values(dimension_id,zotero_key,value,"
                 "updated_at) VALUES(101,?, 'v',?)", (key, stamp)),
                ("UPDATE coding_values SET value='w', updated_at=? "
                 "WHERE dimension_id=101 AND zotero_key=?", (stamp, key)),
                ("DELETE FROM coding_values WHERE dimension_id=101 AND zotero_key=?",
                 (key,))),
            "coding_notes": (dim(102, "R2CN"),
                ("INSERT OR REPLACE INTO coding_notes(id,dimension_id,zotero_key,text,"
                 "created_at,updated_at) VALUES(9001,102,?,'n',?,?)",
                 (key, stamp, stamp)),
                ("UPDATE coding_notes SET text='m', updated_at=? WHERE id=9001",
                 (stamp,)),
                ("DELETE FROM coding_notes WHERE id=9001", ())),
            "coding_dimensions": ((),
                ("INSERT OR REPLACE INTO coding_dimensions(id,name,dtype,options_json,"
                 "multi_select,unit,description,section,position,created_at) "
                 "VALUES(103,'R2Dim','text','[]',0,'','','',103,?)", (stamp,)),
                ("UPDATE coding_dimensions SET name='R2Dim2', options_json='[\"a\"]' "
                 "WHERE id=103", ()),
                ("DELETE FROM coding_dimensions WHERE id=103", ())),
            "review_reports": (study,
                ("INSERT OR REPLACE INTO review_reports(zotero_key,study_id,role,"
                 "locator,basis,effective_version) VALUES(?,'R2S','primary','','',1)",
                 (key,)),
                ("UPDATE review_reports SET locator='p12' WHERE zotero_key=?", (key,)),
                ("DELETE FROM review_reports WHERE zotero_key=?", (key,))),
            "review_studies": ((),
                ("INSERT OR REPLACE INTO review_studies(id,label) "
                 "VALUES('R2SS','l1')", ()),
                ("UPDATE review_studies SET label='l2' WHERE id='R2SS'", ()),
                ("DELETE FROM review_studies WHERE id='R2SS'", ())),
            "review_study_aliases": (study,
                ("INSERT INTO review_study_aliases(study_id,merged_from,split_to,"
                 "operation_id,created_at) VALUES('R2S','R2X',NULL,'op1',?)", (stamp,)),
                ("UPDATE review_study_aliases SET merged_from='R2Y' "
                 "WHERE operation_id='op1'", ()),
                ("DELETE FROM review_study_aliases WHERE operation_id='op1'", ())),
            "review_effects": (study,
                ("INSERT INTO review_effects(study_id,comparison,outcome,timepoint,"
                 "measure,estimate,se,source_key,input_json,entry_method,selected,"
                 "source_locator) VALUES('R2S','c','o','t','RR',1,1,?,'{}','manual',1,'')",
                 (key,)),
                ("UPDATE review_effects SET estimate=2.5, se=0.9, selected=0 "
                 "WHERE study_id='R2S'", ()),
                ("DELETE FROM review_effects WHERE study_id='R2S'", ())),
            "review_rob": (study,
                ("INSERT OR REPLACE INTO review_rob(study_id,comparison,outcome,"
                 "timepoint,framework,reviewer,domains_json,overall,overall_rationale,"
                 "source_key,source_locator,updated_at) VALUES('R2S','c','o','t',"
                 "'RoB2','me','{}','low','x',?,'',?)", (key, stamp)),
                ("UPDATE review_rob SET overall='high', updated_at=? "
                 "WHERE study_id='R2S'", (stamp,)),
                ("DELETE FROM review_rob WHERE study_id='R2S'", ())),
            "review_dta_results": (study,
                ("INSERT OR REPLACE INTO review_dta_results(study_id,index_test,"
                 "target_condition,threshold,reference_standard,tp,fp,fn,tn,"
                 "source_key,source_locator) "
                 "VALUES('R2S','i','t','th','r',1,0,0,0,?,'')", (key,)),
                ("UPDATE review_dta_results SET tp=9, fp=3, source_locator='p3' "
                 "WHERE study_id='R2S'", ()),
                ("DELETE FROM review_dta_results WHERE study_id='R2S'", ())),
            "review_qual_findings": (study,
                ("INSERT INTO review_qual_findings(study_id,source_key,finding,"
                 "illustration,locator,credibility,reviewer,created_at) "
                 "VALUES('R2S',?,'f','i','l','credible','me',?)", (key, stamp)),
                ("UPDATE review_qual_findings SET finding='f2' "
                 "WHERE study_id='R2S'", ()),
                ("DELETE FROM review_qual_findings WHERE study_id='R2S'", ())),
            "analysis_runs": ((),
                ("INSERT INTO analysis_runs(run_id,created_at,specification_json,"
                 "input_snapshot_json,result_json,software_version) "
                 "VALUES('R2RUN',?,'{}','{}','{}','x')", (stamp,)),
                None, None),
            "analysis_run_report_dependencies": ((),
                ("INSERT OR REPLACE INTO analysis_run_report_dependencies("
                 "run_id,report_id,study_id,evidence_version) "
                 "VALUES('R2RUN2','R2R','R2S',1)", ()),
                ("UPDATE analysis_run_report_dependencies SET evidence_version=2 "
                 "WHERE run_id='R2RUN2'", ()),
                ("DELETE FROM analysis_run_report_dependencies "
                 "WHERE run_id='R2RUN2'", ())),
            "analysis_run_review_status": ((),
                ("INSERT OR REPLACE INTO analysis_run_review_status(run_id,status,"
                 "marked_at,reason,cleared_at,cleared_by,operation_id) "
                 "VALUES('R2RUN3','requires_review',?,'r','','','op')", (stamp,)),
                ("UPDATE analysis_run_review_status SET reason='r2' "
                 "WHERE run_id='R2RUN3'", ()),
                ("DELETE FROM analysis_run_review_status WHERE run_id='R2RUN3'", ())),
            "review_report_retrieval": ((),
                ("INSERT OR REPLACE INTO review_report_retrieval(report_id,status,"
                 "attempt_date,evidence,updated_at,operation_id,actor_id) "
                 "VALUES(?, 'sought', NULL, '', ?, 'op', 'me')", (key, stamp)),
                ("UPDATE review_report_retrieval SET status='retrieved', updated_at=? "
                 "WHERE report_id=?", (stamp, key)),
                ("DELETE FROM review_report_retrieval WHERE report_id=?", (key,))),
            "review_report_disposition": ((),
                ("INSERT OR REPLACE INTO review_report_disposition(report_id,status,"
                 "study_id,primary_report_id,reason_code,note,updated_at,operation_id,"
                 "actor_id) VALUES(?, 'awaiting_classification', NULL, NULL, "
                 "'', '', ?, 'op', 'me')", (key, stamp)),
                ("UPDATE review_report_disposition SET status='included_report', "
                 "updated_at=? WHERE report_id=?", (stamp, key)),
                ("DELETE FROM review_report_disposition WHERE report_id=?", (key,))),
            "review_report_sample_scopes": (study,
                ("INSERT INTO review_report_sample_scopes(report_id,study_id,"
                 "scope_json,version,created_at,actor_id) VALUES(?, 'R2S', "
                 "'{\"independence\":\"independent\"}', 1, ?, 'me')", (key, stamp)),
                ("UPDATE review_report_sample_scopes SET scope_json="
                 "'{\"independence\":\"same\"}' WHERE report_id=?", (key,)),
                ("DELETE FROM review_report_sample_scopes WHERE report_id=?",
                 (key,))),
            "title_duplicate_reviews": ((),
                ("INSERT OR REPLACE INTO title_duplicate_reviews(review_id,"
                 "normalized_title,status,members_json,keeper_key,decision_by,"
                 "created_at,updated_at) VALUES('R2TD','t','not_duplicate','[]',?,"
                 "'me',?,?)", (key, stamp, stamp)),
                ("UPDATE title_duplicate_reviews SET status='duplicate', "
                 "updated_at=? WHERE review_id='R2TD'", (stamp,)),
                ("DELETE FROM title_duplicate_reviews WHERE review_id='R2TD'", ())),
            "title_duplicate_members": (td,
                ("INSERT OR REPLACE INTO title_duplicate_members(review_id,"
                 "zotero_key,imported_in_batch) VALUES('R2TD',?,0)", (key,)),
                ("UPDATE title_duplicate_members SET imported_in_batch=1 "
                 "WHERE review_id='R2TD'", ()),
                ("DELETE FROM title_duplicate_members WHERE review_id='R2TD'", ())),
        }

    def test_every_digest_table_detects_insert_update_delete(self):
        from coscreen import review_corrections as corrections
        task_id, base, db = self.new_task("r2-digest")
        store_mod.migrate(db)
        db_mod.upsert_articles(db, [Article(zotero_key="DG1", title="Digest DG1")], [])
        # review_reports 的复合布局（role/locator/basis）是惰性升级：先升一次，
        # 否则旧布局没有这些列，内容敏感 SQL 会走 _DIGEST_FALLBACK（仍对内容
        # 敏感，但通用用例要覆盖完整列）。
        from coscreen import review_report_links as link_mod
        with closing(sqlite3.connect(str(db))) as conn, conn:
            link_mod.ensure_composite(conn, db)
        writes = self._table_writes(db, "DG1")
        covered = {table for table, _c, _m in corrections._DIGEST_SQL}
        self.assertEqual(set(writes), covered,
                         "通用用例必须覆盖 _DIGEST_SQL 的每一张表")
        self.assertIn("coding_dimensions", covered)
        cleanup_tables = (
            "review_effects", "review_dta_results", "review_qual_findings",
            "review_study_aliases", "review_reports", "review_rob",
            "review_report_sample_scopes", "title_duplicate_members",
            "coding_values", "coding_notes", "decisions", "stage2_decisions",
            "highlights", "fulltexts", "review_report_retrieval",
            "review_report_disposition", "title_duplicate_reviews",
            "analysis_run_report_dependencies", "analysis_run_review_status",
        )
        for table in sorted(covered):
            setup, insert, update, delete = writes[table]
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute("PRAGMA foreign_keys=OFF")
                for name in cleanup_tables:
                    conn.execute("DELETE FROM %s" % name)
            if setup:
                self._write(db, list(setup))
            previous = self._digest(task_id)
            self._write(db, [insert])
            after_insert = self._digest(task_id)
            self.assertNotEqual(after_insert, previous, "%s 插入未改摘要" % table)
            if update is None:
                # 追加型表（analysis_runs 有不可变触发器）：插入进摘要即钉住。
                continue
            self._write(db, [update])
            after_update = self._digest(task_id)
            self.assertNotEqual(after_update, after_insert,
                                "%s 原地改写未改摘要（同秒/内容盲区）" % table)
            self._write(db, [delete])
            after_delete = self._digest(task_id)
            self.assertNotEqual(after_delete, after_update,
                                "%s 删除未改摘要" % table)

    def test_analysis_runs_stays_append_only(self):
        """``analysis_runs`` 的摘要只取 COUNT + MAX(created_at)，**不拼 JSON 内容**
        （R2 补充：单行 `result_json` 可达数 MB，拼进 GROUP_CONCAT 会让每次
        context_version 计算多等零点几秒）。

        这条摘要之所以安全，唯一依据是「库层两个不可变触发器 + 产品无
        UPDATE/DELETE」。将来谁去掉触发器，本用例会红，提醒重新评估摘要。
        """
        task_id, base, db = self.new_task("r2-append-only")
        store_mod.migrate(db)
        with closing(sqlite3.connect(str(db))) as conn:
            triggers = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger' "
                "AND tbl_name='analysis_runs'")}
        self.assertIn("analysis_runs_no_update", triggers, triggers)
        self.assertIn("analysis_runs_no_delete", triggers, triggers)
        # 触发器体确实是 RAISE(ABORT)（不只是同名空触发器）。
        with closing(sqlite3.connect(str(db))) as conn:
            for name in ("analysis_runs_no_update", "analysis_runs_no_delete"):
                sql = conn.execute(
                    "SELECT COALESCE(sql,'') FROM sqlite_master WHERE type='trigger' "
                    "AND name=?", (name,)).fetchone()[0]
                self.assertIn("RAISE(ABORT", sql.replace(" ", ""), (name, sql))
        # 摘要 SQL 本身也不再拼内容列。
        from coscreen import review_corrections as corrections
        entry = dict((table, (count_sql, max_sql))
                     for table, count_sql, max_sql in corrections._DIGEST_SQL)
        count_sql, max_sql = entry["analysis_runs"]
        self.assertIn("COUNT(*)", count_sql)
        for forbidden in ("specification_json", "input_snapshot_json", "result_json"):
            self.assertNotIn(forbidden, max_sql,
                             "analysis_runs 摘要不得拼 %s" % forbidden)

    def test_unbounded_json_columns_are_concatenated_whole(self):
        """整改 R3 须修 1.1：三列恢复**整列拼接**（不得用 length/前 512）。

        R2 补充曾把这三列改成 ``length()`` + ``substr(...,1,512)``，复审实测
        第 513 字节之后的「总长度不变」改写不可检出（``DimensionIn.options``
        的元素无长度上限，经真实接口可达）。这三表的行数与单行体积都很小，
        整列拼接的成本与 ``analysis_runs`` 的 500 KB × 100 场景不是一个量级，
        所以恢复整列，并在此钉住「不得再退化成长度/前缀」。
        """
        from coscreen import review_corrections as corrections
        entry = dict((table, max_sql)
                     for table, _count, max_sql in corrections._DIGEST_SQL)
        for table, column in (("coding_dimensions", "options_json"),
                              ("review_rob", "domains_json"),
                              ("title_duplicate_reviews", "members_json")):
            max_sql = entry[table]
            self.assertIn("%s||" % column, max_sql,
                          "%s 摘要应整列拼接 %s" % (table, column))
            self.assertNotIn("length(%s)" % column, max_sql,
                             "%s 不得用 length(%s) 代替内容" % (table, column))
            self.assertNotIn("substr(%s," % column, max_sql,
                             "%s 不得只取 %s 的前缀" % (table, column))


    def test_no_write_means_stable_version(self):
        task_id, base, db = self.new_task("r2-stable")
        self.assertEqual(self._digest(task_id), self._digest(task_id),
                         "无写入时摘要必须稳定（防「永远变」）")

    def test_same_second_decision_flip_is_stale(self):
        """真实接口：预览 → 同键 include 翻 exclude（同秒）→ 提交旧预览 409。"""
        task_id, base, db = self.ready_fixture("r2-samesecond")
        files = []
        for batch in self.client.get(base + "/import-batches",
                                     headers=self.headers).json()["batches"]:
            body = self.client.get(f"{base}/import-batches/{batch['id']}",
                                   headers=self.headers).json()
            files.extend(item["file_id"] for item in body["files"])
        preview = self.client.post(
            base + "/review-corrections/preview", headers=self.headers,
            json={"kind": "withdraw", "scope": {"file_ids": [files[0]]},
                  "options": {"count_disposition": "correction_after_screening",
                              "report_resolutions": [
                                  {"report_id": "K1", "action": "retain_active",
                                   "basis": "合成数据：保留"},
                                  {"report_id": "K2", "action": "retain_active",
                                   "basis": "合成数据：保留"}]}})
        self.assertEqual(preview.status_code, 200, preview.text)
        preview = preview.json()
        self.assertTrue(preview["can_commit"], preview)
        # 决定原地翻转，updated_at 固定为同一秒（模拟同秒第二次写）
        with closing(sqlite3.connect(db)) as conn, conn:
            stamp = conn.execute(
                "SELECT updated_at FROM decisions WHERE zotero_key='K1'").fetchone()[0]
            conn.execute("UPDATE decisions SET decision='exclude', updated_at=? "
                         "WHERE zotero_key='K1'", (stamp,))
        stale = self.client.post(
            base + "/review-corrections/commit",
            headers={**self.headers, "Idempotency-Key": "r2-ss-1"},
            json={"preview_id": preview["preview_id"],
                  "context_version": preview["context_version"]})
        self.assertEqual(stale.status_code, 409, stale.text)
        # 主要防线是 stale_preview；预览本身因同秒翻转被复核判为
        # dependencies_changed 也是「拒绝旧预览」的合法形状之一。
        self.assertIn(stale.json()["detail"]["code"],
                      ("stale_preview", "dependencies_changed"), stale.text)
        with closing(sqlite3.connect(db)) as conn:
            archived = conn.execute(
                "SELECT COUNT(*) FROM review_correction_report_archive").fetchone()[0]
            withdrawn = conn.execute(
                "SELECT COUNT(*) FROM workflow_import_occurrences "
                "WHERE disposition='withdrawn'").fetchone()[0]
        self.assertEqual(archived, 0)
        self.assertEqual(withdrawn, 0)

    def test_highlight_note_patch_changes_version(self):
        """真实 PATCH /highlights/{id} 改批注内容两次（跨秒）→ 版本变。"""
        task_id, base, db = self.ready_fixture("r2-highlight")
        added = self.client.post(
            base + "/highlights", headers=self.headers,
            json={"zotero_key": "K1",
                  "events": [{"page": 1, "text": "quote", "color": "jade",
                              "rects": [[0.1, 0.1, 0.2, 0.2]]}]})
        self.assertEqual(added.status_code, 200, added.text)
        with closing(sqlite3.connect(db)) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT id,note FROM highlights WHERE zotero_key='K1'").fetchone()
        highlight_id, note = row["id"], row["note"] or ""
        version = self.context_version(base)
        for index, text in enumerate(("first note", "second note")):
            response = self.client.patch(
                f"{base}/highlights/{highlight_id}", headers=self.headers,
                json={"zotero_key": "K1", "note": text, "expected_note": note,
                      "expected_policy_version": self.client.get(
                          base + "/workflow-settings",
                          headers=self.headers).json()["version"]})
            self.assertEqual(response.status_code, 200, response.text)
            refreshed = self.context_version(base)
            self.assertNotEqual(refreshed, version,
                                "批注第 %d 次改写未抬 context_version" % (index + 1))
            version, note = refreshed, text

    def test_effect_dta_scope_inplace_update_changes_version(self):
        """效应 / DTA 结果 / 样本范围的原地改写各一条：版本变。"""
        from coscreen import review_corrections as corrections
        task_id, base, db = self.new_task("r2-inplace")
        store_mod.migrate(db)
        db_mod.upsert_articles(db, [Article(zotero_key="IP1", title="Ip IP1")], [])
        info = tasks_mod.find_task(task_id, main_mod.DATA_DIR)
        task_dir = Path(info.dir)

        def digest():
            return corrections._member_revision_digest(task_dir, db)

        cases = [
            ("review_effects",
             ("INSERT OR REPLACE INTO review_studies(id,label) VALUES('IS','s')", ()),
             ("INSERT INTO review_effects(study_id,comparison,outcome,timepoint,measure,"
              "estimate,se,source_key,input_json,entry_method,selected,source_locator) "
              "VALUES('IS','c','o','t','RR',1,1,'IP1','{}','manual',1,'')", ()),
             ("UPDATE review_effects SET estimate=3.5 WHERE study_id='IS'", ())),
            ("review_dta_results",
             ("INSERT OR REPLACE INTO review_studies(id,label) VALUES('IS','s')", ()),
             ("INSERT INTO review_dta_results(study_id,index_test,target_condition,"
              "threshold,reference_standard,tp,fp,fn,tn,source_key,source_locator) "
              "VALUES('IS','i','t','th','r',1,0,0,0,'IP1','')", ()),
             ("UPDATE review_dta_results SET tp=7 WHERE study_id='IS'", ())),
            ("review_report_sample_scopes",
             (),
             ("INSERT INTO review_report_sample_scopes(report_id,study_id,scope_json,"
              "version,created_at,actor_id) VALUES('IP1','IS',"
              "'{\"independence\":\"independent\"}',1,'t','me')", ()),
             ("UPDATE review_report_sample_scopes SET scope_json="
              "'{\"independence\":\"same\"}' WHERE report_id='IP1'", ())),
        ]
        for table, *steps in cases:
            before = digest()
            for entry in steps:
                if not entry:
                    continue
                statement, params = entry
                with closing(sqlite3.connect(db)) as conn, conn:
                    conn.execute(statement, params)
            after = digest()
            self.assertNotEqual(after, before, "%s 原地改写未改摘要" % table)
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute("PRAGMA foreign_keys=OFF")
                for cleanup in ("DELETE FROM review_effects WHERE study_id='IS'",
                                "DELETE FROM review_dta_results WHERE study_id='IS'",
                                "DELETE FROM review_report_sample_scopes "
                                "WHERE report_id='IP1'",
                                "DELETE FROM review_studies WHERE id='IS'"):
                    conn.execute(cleanup)


class PreviewCellValuesShapeTests(TeamFixtureMixin, Helpers):
    """整改 R2 第 III 部分：预览里 metric_changes「算不出来」的形状。"""

    def _withdraw_preview(self, base, headers=None):
        files = []
        for batch in self.client.get(base + "/import-batches",
                                     headers=self.headers).json()["batches"]:
            body = self.client.get(f"{base}/import-batches/{batch['id']}",
                                   headers=self.headers).json()
            files.extend(item["file_id"] for item in body["files"])
        return self.client.post(
            base + "/review-corrections/preview",
            headers=headers or self.headers,
            json={"kind": "withdraw", "scope": {"file_ids": [files[0]]},
                  "options": {"count_disposition": "import_error_outside_scope",
                              "report_resolutions": [
                                  {"report_id": "K1", "action": "retain_active",
                                   "basis": "合成数据：保留"}]}})

    def test_storage_fault_makes_preview_503(self):
        task_id, base, db = self.ready_fixture("r2-pcv-fault")
        from unittest import mock
        from custom_backend import prisma_task_metrics as ptm
        with mock.patch.object(ptm, 'summary',
                               side_effect=sqlite3.DatabaseError("disk I/O error")):
            response = self._withdraw_preview(base)
        self.assertEqual(response.status_code, 503, response.text)
        detail = response.json()["detail"]
        self.assertIn("storage_unavailable", detail["error_code"])

    def test_no_permission_degrades_to_null_with_issue(self):
        """无权读团队数字 → 200 + metric_changes null + issue（不是 []）。"""
        task_id, base, db, _member = self.team_task("r2-pcv-forbidden")
        from unittest import mock
        from fastapi import HTTPException
        from custom_backend import prisma_task_metrics as ptm

        # 让**真实**的 preview_cell_values 走到「无权读团队数字」分支：mock
        # summary 抛 403（读门的真形状），由 preview_cell_values 收窄成 None。
        def forbidden(*args, **kwargs):
            raise HTTPException(403, 'Team PRISMA metrics require the task owner '
                                     'or Adjudicator.')

        with mock.patch.object(ptm, 'summary', side_effect=forbidden):
            response = self._withdraw_preview(base)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertIsNone(body["metric_changes"], body["metric_changes"])
        codes = [issue["code"] for issue in body["issues"]]
        self.assertIn("metric_changes_unavailable", codes, body["issues"])
        issue = next(i for i in body["issues"]
                     if i["code"] == "metric_changes_unavailable")
        self.assertEqual(issue["severity"], "warn")
        self.assertEqual(issue["params"]["reason"], "forbidden")

    def test_normal_preview_gives_list(self):
        task_id, base, db = self.ready_fixture("r2-pcv-normal")
        response = self._withdraw_preview(base)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsInstance(response.json()["metric_changes"], list)
        self.assertTrue(response.json()["metric_changes"])

    def test_no_change_gives_empty_list(self):
        """确无变化 → ``[]``（与不可用的 ``None`` 区分）。

        撤回类命令总会改 ``records_withdrawn.total``，HTTP 层难有「零格变化」的
        合法命令；因此这一条在 ``_metric_changes_or_mark`` 这一层精确断言形状：
        求值器两次结果相同 → ``[]`` 且不加 issue；求值器返回 ``None``（无权）→
        ``None`` 且加 `metric_changes_unavailable`。HTTP 侧的两端（可用→list、
        不可用→null+issue）由本类其余用例与 ``test_normal_preview_gives_list`` /
        ``test_no_permission_degrades_to_null_with_issue`` 覆盖。
        """
        from coscreen import review_corrections as corrections
        same = {'a': 1, 'b': None}
        issues: list = []
        result = corrections._metric_changes_or_mark(
            None, issues=issues, cell_values=lambda simulate: dict(same))
        self.assertEqual(result, [])
        self.assertEqual(issues, [])

        issues = []
        result = corrections._metric_changes_or_mark(
            None, issues=issues, cell_values=lambda simulate: None)
        self.assertIsNone(result)
        self.assertEqual([i["code"] for i in issues],
                         ["metric_changes_unavailable"])
        self.assertEqual(issues[0]["params"]["reason"], "forbidden")


class SnapshotProbeParityTests(TeamFixtureMixin, Helpers):
    """整改 R2 第 III 部分顺手的钉子（R1 遗留）：无权成员用存在 / 不存在的
    snapshot_id 请求记录端点，必须得到**同一个**状态码。"""

    def test_forbidden_member_same_status_for_known_and_unknown_snapshot(self):
        task_id, base, db, member = self.team_task("r2-parity", with_member=True)
        # 直接落一行合法的冻结快照（团队任务在夹具里尚未对账，真实冻结会被拒；
        # 本用例只关心「存在 vs 不存在」的状态码是否一致）。
        snapshots.migrate(db)
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(
                "INSERT INTO prisma_metric_snapshots(snapshot_id,context_version,mode,"
                "review_status,cells_json,issues_json,study_ids_json,report_ids_json,"
                "created_by,created_at,frozen,metrics_json) VALUES('ps-parity','t',"
                "'team','current','[]','[]',NULL,NULL,'x','2026-01-01',1,'{}')")
        snapshot_id = "ps-parity"
        known = self.client.get(
            base + "/prisma-metrics/records", headers=member["headers"],
            params={"cell_id": "included_reports.all", "snapshot_id": snapshot_id,
                    "mode": "team"})
        unknown = self.client.get(
            base + "/prisma-metrics/records", headers=member["headers"],
            params={"cell_id": "included_reports.all",
                    "snapshot_id": "ps-doesnotexist", "mode": "team"})
        self.assertEqual(known.status_code, unknown.status_code,
                         (known.status_code, known.text,
                          unknown.status_code, unknown.text))
        self.assertEqual(known.status_code, 403, (known.text, unknown.text))


class DigestDeepEditTests(Helpers):
    """整改 R3 须修 1.1：三列整列拼接 —— 第 513 字节之后的**同长深部改写**也检出。

    R2 补充曾把 ``coding_dimensions.options_json`` / ``review_rob.domains_json`` /
    ``title_duplicate_reviews.members_json`` 改成 ``length()`` + 前 512 字节，
    复审实测「第 513 字节后总长不变」的改写摘要不变且经真实接口可达。
    """

    def _digest(self, task_id, db):
        from coscreen import review_corrections as corrections
        info = tasks_mod.find_task(task_id, main_mod.DATA_DIR)
        return corrections._member_revision_digest(Path(info.dir), db)

    def _write(self, db, sql, params=()):
        with closing(sqlite3.connect(str(db))) as conn, conn:
            conn.execute("PRAGMA foreign_keys=OFF")
            conn.execute(sql, params)

    def _long_json(self, items):
        return json.dumps(items, ensure_ascii=False)

    def test_coding_dimensions_deep_same_length_edit_detected(self):
        task_id, base, db = self.new_task("r3-dim-deep")
        store_mod.migrate(db)
        # 60 个选项、每个 20 字符 → 远超 1024 字节，改写点落在第 513 字节之后。
        options = ["OPT%02d-%s" % (i, "x" * 14) for i in range(60)]
        self._write(
            db,
            "INSERT INTO coding_dimensions(id,name,dtype,options_json,multi_select,"
            "unit,description,section,position,created_at) "
            "VALUES(301,'DeepDim','choice',?,0,'','','',301,'t')",
            (self._long_json(options),))
        before = self._digest(task_id, db)
        self.assertGreater(len(self._long_json(options)), 1024)
        # 改第 55 个选项（远在第 513 字节之后），保持总长不变。
        edited = list(options)
        edited[55] = edited[55][:-1] + "y"
        self.assertEqual(len(self._long_json(edited)), len(self._long_json(options)))
        self._write(db, "UPDATE coding_dimensions SET options_json=? WHERE id=301",
                    (self._long_json(edited),))
        after = self._digest(task_id, db)
        self.assertNotEqual(after, before,
                            "coding_dimensions.options_json 深部同长改写未改摘要")

    def test_review_rob_deep_same_length_edit_detected(self):
        task_id, base, db = self.new_task("r3-rob-deep")
        store_mod.migrate(db)
        db_mod.upsert_articles(db, [Article(zotero_key="RD1", title="Rob Deep")], [])
        self._write(db, "INSERT OR REPLACE INTO review_studies(id,label) VALUES('RS','s')")
        domains = {"d%d" % i: {"judgement": "low", "note": "n%02d-%s" % (i, "x" * 20)}
                   for i in range(40)}
        payload = json.dumps(domains, ensure_ascii=False, sort_keys=True)
        self.assertGreater(len(payload), 1024)
        self._write(
            db,
            "INSERT INTO review_rob(study_id,comparison,outcome,timepoint,framework,"
            "reviewer,domains_json,overall,overall_rationale,source_key,source_locator,"
            "updated_at) VALUES('RS','c','o','t','RoB2','me',?,'low','x','RD1','','t')",
            (payload,))
        before = self._digest(task_id, db)
        edited = json.loads(payload)
        edited["d39"]["note"] = edited["d39"]["note"][:-1] + "y"
        edited_payload = json.dumps(edited, ensure_ascii=False, sort_keys=True)
        self.assertEqual(len(edited_payload), len(payload))
        self._write(db, "UPDATE review_rob SET domains_json=? WHERE study_id='RS'",
                    (edited_payload,))
        after = self._digest(task_id, db)
        self.assertNotEqual(after, before,
                            "review_rob.domains_json 深部同长改写未改摘要")

    def test_title_duplicate_members_deep_same_length_edit_detected(self):
        task_id, base, db = self.new_task("r3-members-deep")
        store_mod.migrate(db)
        db_mod.upsert_articles(db, [Article(zotero_key="MD1", title="Members Deep")], [])
        members = ["KEY%03d-%s" % (i, "x" * 16) for i in range(50)]
        payload = json.dumps(members, ensure_ascii=False)
        self.assertGreater(len(payload), 1024)
        self._write(
            db,
            "INSERT INTO title_duplicate_reviews(review_id,normalized_title,status,"
            "members_json,keeper_key,decision_by,created_at,updated_at) "
            "VALUES('RTD','t','not_duplicate',?,'MD1','me','t','t')", (payload,))
        before = self._digest(task_id, db)
        edited = list(members)
        edited[45] = edited[45][:-1] + "y"
        edited_payload = json.dumps(edited, ensure_ascii=False)
        self.assertEqual(len(edited_payload), len(payload))
        self._write(db, "UPDATE title_duplicate_reviews SET members_json=? "
                        "WHERE review_id='RTD'", (edited_payload,))
        after = self._digest(task_id, db)
        self.assertNotEqual(after, before,
                            "title_duplicate_reviews.members_json 深部同长改写未改摘要")

    def test_real_http_dimension_option_rename_same_length_changes_version(self):
        """真实接口：改一个选项、保持总长 → ``context_version`` 变。"""
        task_id, base, db = self.new_task("r3-dim-http")
        options = ["OPT%02d-%s" % (i, "x" * 14) for i in range(60)]
        created = self.client.post(
            base + "/coding/dimensions", headers=self.headers,
            json={"name": "HttpDeepDim", "dtype": "choice", "options": options,
                  "multi_select": False, "unit": "", "description": "",
                  "section": ""})
        self.assertEqual(created.status_code, 201, created.text)
        dim_id = created.json()["id"]
        before = self.context_version(base)
        # 重命名第 55 个选项，保持总长（末字符 x → y）。
        edited = list(options)
        edited[55] = edited[55][:-1] + "y"
        self.assertEqual(sum(map(len, edited)), sum(map(len, options)))
        response = self.client.put(
            base + "/coding/dimensions/%d" % dim_id, headers=self.headers,
            json={"options": edited})
        self.assertEqual(response.status_code, 200, response.text)
        after = self.context_version(base)
        self.assertNotEqual(after, before,
                            "经真实接口改选项后 context_version 未变")
        # 库里确实落在第 513 字节之后
        with closing(sqlite3.connect(str(db))) as conn:
            stored = conn.execute(
                "SELECT options_json FROM coding_dimensions WHERE id=?",
                (dim_id,)).fetchone()[0]
        self.assertGreater(len(stored), 1024)
        self.assertIn(edited[55], stored)
        self.assertNotIn(options[55] + '"', stored)


class StagedRowWithdrawalTests(Helpers):
    """整改 R3 建议 4（m04）：撤回时还停在暂存的行**不进去向格**。

    复审变异 m04（暂存行进去向格）在作者套件上全绿——夹具从未撤过 staged 行。
    """

    def test_staged_row_withdrawal_lands_in_no_destination_cell(self):
        task_id, base, db = self.new_task("r3-staged")
        # 第一份文件直接激活（R1），第二份文件停在暂存（S1）。
        self.import_ris(base, "live.ris", [("R1", "Rep R1", "10.5/r1")])
        self.set_source_type(base, "live.ris", "database")
        self.decide(base, "R1", "include")
        # 未激活批：上传后不进候选确认即保持 staged（held 或暂存）。
        staged = self.import_ris(base, "staged.ris", [("S1", "Rep S1", "")])
        # 找到仍为 staged 的来源行 / occurrence。
        with closing(sqlite3.connect(str(db))) as conn:
            conn.row_factory = sqlite3.Row
            rows = [dict(r) for r in conn.execute(
                "SELECT id,state FROM workflow_source_records ORDER BY filename")]
        staged_records = [r["id"] for r in rows if r["state"] == "staged"]
        self.assertTrue(staged_records, rows)
        before = self._snapshot(base)
        # 撤回该暂存批（import_error，用户对暂存批的常见处置）。
        self.command(base, {
            "kind": "withdraw",
            "scope": {"batch_id": staged["batch_id"]},
            "options": {"count_disposition": "import_error_outside_scope"}},
            "r3-staged-1")
        after = self._snapshot(base)
        # 三个去向格都是 +0
        for cell_id in ("records_removed_before_screening.import_error_outside_scope",
                        "records_removed_before_screening."
                        "eligible_search_removed_before_screening",
                        "records_removed_before_screening.correction_after_screening"):
            self.assertEqual(after[cell_id], before[cell_id],
                             "%s 不得因撤回暂存行而增加" % cell_id)
        # records_withdrawn.total +1
        self.assertEqual(after["records_withdrawn.total"],
                         before["records_withdrawn.total"] + 1)
        # 识别数不变
        self.assertEqual(after["records_identified.db_registry"],
                         before["records_identified.db_registry"])
        # 撤回时的来源行状态确实是 withdrawn（不是 active）
        with closing(sqlite3.connect(str(db))) as conn:
            states = {r[0] for r in conn.execute(
                "SELECT state FROM workflow_source_records WHERE id IN (%s)"
                % ",".join("?" * len(staged_records)), staged_records)}
        self.assertEqual(states, {"withdrawn"}, states)

    def _snapshot(self, base):
        payload = self.metrics(base)
        return {cell["cell_id"]: cell["value"] for cell in payload["cells"]}


class OtherSourceDuplicateTests(Helpers):
    """整改 R3 建议 4（nE）：其它来源分支的去重基数也排除已撤回行。

    复审变异 nE（other 分支去重仍含已撤回行）在作者套件上全绿——所有夹具都
    没有「其它来源的重复行」。
    """

    def test_other_source_duplicate_withdrawal_updates_dedup_and_arithmetic(self):
        task_id, base, db = self.new_task("r3-otherdup")
        # 同一篇报告的**两条**其它来源行（website）：同题同 DOI。
        self.import_ris(base, "web.ris", [("O1", "Rep O1", "10.8/o1")])
        self.import_ris(base, "web2.ris", [("O1b", "Rep O1", "10.8/o1")])
        self.set_source_type(base, "web.ris", "website")
        self.set_source_type(base, "web2.ris", "website")
        self.decide(base, "O1", "include")
        self.decide(base, "O1", "include", "stage2")
        self.set_retrieval(base, "O1", "retrieved", "r3-od-retr")
        analysis.save_study(db, "OS", "Other study", ["O1"])
        before = self.metrics(base)
        before_cells = self.cells(before)
        # 两条 other 识别行 → 去重 1（同一报告两条来源）
        self.assertEqual(before_cells["records_identified.other_sources"]["value"], 2)
        self.assertEqual(before_cells["duplicates_removed.other_sources"]["value"], 1)
        self.assertEqual(before["flow_arithmetic"]["status"], "ok",
                         before["flow_arithmetic"])
        # 撤回其中一条 other 来源行，按「筛选前移除」处置（行**留在识别数**、
        # 但必须离开去重基数——这正是 nE 变异要区分的规则）。
        occs = self.occurrences(base)
        # 第二条同 DOI 来源行在导入时被并入同一报告，其 report_id 是主报告键。
        occ = occs[("web2.ris", "O1")][0]
        self.command(base, {
            "kind": "withdraw", "scope": {"occurrence_ids": [occ]},
            "options": {
                "count_disposition": "eligible_search_removed_before_screening",
                "report_resolutions": [
                    {"report_id": "O1", "action": "retain_active",
                     "basis": "web.ris 仍有同报告来源"}]}},
            "r3-otherdup-1")
        after = self.metrics(base)
        after_cells = self.cells(after)
        # 识别 other 仍 2（行留在识别数）；去重 other 1 → 0（行离开去重基数）
        self.assertEqual(after_cells["records_identified.other_sources"]["value"], 2)
        self.assertEqual(after_cells["duplicates_removed.other_sources"]["value"], 0)
        self.assertEqual(
            after_cells["records_removed_before_screening."
                        "eligible_search_removed_before_screening"]["value"], 1)
        self.assertEqual(after["flow_arithmetic"]["status"], "ok",
                         after["flow_arithmetic"])
        # 识别格 id 清单仍是两条**来源记录**（撤回的这条仍留在识别数）
        with closing(sqlite3.connect(str(db))) as conn:
            withdrawn_record = conn.execute(
                "SELECT record_id FROM workflow_import_occurrences "
                "WHERE occurrence_id=?", (occ,)).fetchone()[0]
        ids = self.cell_ids(base, "records_identified.other_sources")
        self.assertEqual(len(ids), 2, ids)
        self.assertIn(withdrawn_record, ids)
        # 去重格的清单里不再含它
        dedup_ids = self.cell_ids(base, "duplicates_removed.other_sources")
        self.assertNotIn(withdrawn_record, dedup_ids)


class SnapshotPrivacyTests(Helpers):
    """整改 R3 建议 5：冻结快照不得包含令牌 / 口令 / 服务器绝对路径。"""

    FORBIDDEN = (
        "Bearer ", "eyJhbGciOi", "password", "passwd", "secret",
        "C:\\", "D:\\", "E:\\", "/home/", "/Users/", "/var/", "/tmp/",
        "access_token", "refresh_token", "api_key",
    )

    def test_snapshot_tables_and_response_have_no_secrets_or_paths(self):
        task_id, base, db = self.ready_fixture("r3-privacy")
        frozen = self.freeze(base, "r3-privacy-freeze")
        self.assertEqual(frozen.status_code, 200, frozen.text)
        snapshot_id = frozen.json()["snapshot_id"]
        # 1) 逐表逐列读原文
        blobs = []
        with closing(sqlite3.connect(str(db))) as conn:
            conn.row_factory = sqlite3.Row
            for table in ("prisma_metric_snapshots", "prisma_snapshot_cells",
                          "prisma_snapshot_records"):
                for row in conn.execute(
                        "SELECT * FROM %s WHERE snapshot_id=?" % table,
                        (snapshot_id,)):
                    blobs.append((table, dict(row)))
            created_by = conn.execute(
                "SELECT created_by FROM prisma_metric_snapshots WHERE snapshot_id=?",
                (snapshot_id,)).fetchone()[0]
        self.assertEqual(created_by, str(self.user["user_id"]),
                         "created_by 必须是用户 id，不是用户名/令牌")
        for table, row in blobs:
            for column, value in row.items():
                text = "" if value is None else str(value)
                for needle in self.FORBIDDEN:
                    self.assertNotIn(needle, text,
                                     "%s.%s 含禁止串 %r" % (table, column, needle))
        # 2) GET 响应同样检查
        response = self.metrics(base, snapshot_id=snapshot_id)
        serialized = json.dumps(response, ensure_ascii=False)
        for needle in ("Bearer ", "eyJhbGciOi", "password", "secret",
                       "C:\\\\", "D:\\\\", "E:\\\\", "/home/", "/Users/"):
            self.assertNotIn(needle, serialized,
                             "GET ?snapshot_id= 响应含 %r" % needle)


if __name__ == "__main__":
    unittest.main()
