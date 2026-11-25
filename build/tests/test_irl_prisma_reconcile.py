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
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_irl1_b4a_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402
from coscreen import db as db_mod  # noqa: E402
from coscreen import review_analysis as analysis  # noqa: E402
from coscreen import review_prisma_snapshots as snapshots  # noqa: E402
from coscreen import review_workflow as workflow  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from coscreen.models import Article  # noqa: E402

STAMP = "2026-11-25T00:00:00"


def tearDownModule():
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
            client.__enter__()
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
        self.command(base, {
            "kind": "withdraw",
            "scope": {"occurrence_ids": [occ_d1]},
            "options": {"count_disposition": "correction_after_screening",
                        "report_resolutions": [
                            {"report_id": "D1", "action": "retain_active",
                             "basis": "历史仍在视图"}]}},
            "p02-withdraw-c")
        payload = self.metrics(base)
        self.assertEqual(
            self.cells(payload)["records_removed_before_screening.correction_after_screening"]["value"],
            1)
        frozen = self.metrics(base, snapshot_id=snapshot_id)
        self.assertEqual(self.cells(frozen), old_cells, "旧快照数字必须不变")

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
        if with_member:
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
        with closing(sqlite3.connect(str(db), timeout=15)) as conn:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute(
                "INSERT INTO team_vote_revision_meta (singleton, format_version,"
                " library_id, seeded_stage1, seeded_stage2, advances)"
                " VALUES (1, 2, ?, 0, 0, 0) ON CONFLICT(singleton) DO UPDATE SET"
                " library_id=excluded.library_id", ("%032x" % owner["user_id"],))
            conn.execute("UPDATE workflow_state SET team_latched=1 WHERE singleton=1")
            conn.commit()
        self.coding_evidence.ensure_fields(db)
        self.tr.prepare_team_terminal_registry(collab_path)
        with closing(sqlite3.connect(str(collab_path))) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT task_instance_id FROM main.team_task_protocol"
                               " LIMIT 1").fetchone()
        self.assertIsNotNone(row)
        self.tf.prepare_team_terminal_facts(collab_path)
        base = f"/api/tasks/{task_id}"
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
            self.assertIsNotNone(member, "投票需要 with_member=True")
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


if __name__ == "__main__":
    unittest.main()
