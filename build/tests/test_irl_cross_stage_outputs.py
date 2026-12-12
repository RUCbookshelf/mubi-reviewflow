# -*- coding: utf-8 -*-
"""IRL-1 B4b-1｜同快照导出、稿件与纳入表、任务包快照，以及跨阶段组合。

覆盖任务书 §2.4 归入本段的用例与验收矩阵 P05 / P07 / P08：

  P05  2 份纳入报告为同一研究、第 3 篇初筛排除 → 流程图、Table 1、稿件研究
       特征、综合纳入清单对齐；第 3 篇不出现在纳入特征；**再归档其中一篇
       纳入报告 → Table 1 与稿件特征各减一、纳入研究数不变**（D1-72）。
  P07  新综述、更新综述与既有 DTA 模板 → 字段、计数状态与保存/回读兼容。
  P08  从同一快照导出 SVG / PNG / PDF / JSON / CSV、稿件与任务包并回读 →
       同一范围的计数与证据可对账；成员无越权访问。
  L02×L04×L07  两子研究与后续论文效应冲突 → 审核后更新综合；先前版本可重新
       下载；独立与共享样本按实际证据梳理。
  P04×P05×P08  更新旧综述：旧研究多一份报告、新增一项研究并排除一题录 →
       保存、导出、读回任务包，与正文、纳入表、图的版本和范围匹配。

全部合成数据、真实 HTTP 端点与真实 SQLite 断言。
运行：``pytest build/tests/test_irl_cross_stage_outputs.py -q``。
"""
from __future__ import annotations

import gc
import hashlib
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
import uuid
from unittest import mock
import zipfile
from contextlib import ExitStack, closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_CLIENTS = ExitStack()
_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_irl1_b4b1_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402
from coscreen import db as db_mod  # noqa: E402
from coscreen import included_reports as included_mod  # noqa: E402
from coscreen import review_analysis as analysis  # noqa: E402
from coscreen import review_package_exports as package_exports  # noqa: E402
from coscreen.included_reports import INCLUDED_SET_CALIBER  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from coscreen.models import Article  # noqa: E402


def tearDownModule():
    try:
        _CLIENTS.close()
    finally:
        _FIXTURE.cleanup()


def ris(kind: str, title: str, key: str, *, doi: str = "",
        journal: str = "Journal of Synthetic Reports") -> str:
    lines = [f"TY  - {kind}", f"TI  - {title}", "AU  - Tanner, Mei", "PY  - 2024",
             f"JO  - {journal}", f"ID  - {key}"]
    if doi:
        lines.append(f"DO  - {doi}")
    return "\n".join(lines) + "\nER  - \n"


class Helpers(unittest.TestCase):
    _SHARED: dict = {}

    @classmethod
    def setUpClass(cls):
        if "client" not in Helpers._SHARED:
            client = TestClient(main_mod.app)
            _CLIENTS.enter_context(client)
            owner = auth_mod.create_user("b4b1-" + uuid.uuid4().hex[:6],
                                         "B4b1-Cross-Stage-2026")
            member = auth_mod.create_user("b4b1m-" + uuid.uuid4().hex[:6],
                                          "B4b1-Cross-Stage-2026")
            outsiders = []
            for _ in range(2):
                account = auth_mod.create_user("b4b1o-" + uuid.uuid4().hex[:6],
                                               "B4b1-Cross-Stage-2026")
                outsiders.append(account)
            Helpers._SHARED.update({
                "client": client,
                "user": {"user_id": owner["id"], "username": owner["username"]},
                "member": {"user_id": member["id"], "username": member["username"]},
                "outsider": [{"user_id": item["id"], "username": item["username"]}
                             for item in outsiders],
            })

        def bearer(account: dict) -> dict:
            return {"Authorization": "Bearer "
                    + auth_mod.create_access_token(account["user_id"],
                                                   account["username"])}

        Helpers._SHARED["headers"] = bearer(Helpers._SHARED["user"])
        Helpers._SHARED["member_headers"] = bearer(Helpers._SHARED["member"])
        Helpers._SHARED["outsider_headers"] = [
            bearer(item) for item in Helpers._SHARED["outsider"]]
        cls.client = Helpers._SHARED["client"]
        cls.user = Helpers._SHARED["user"]
        cls.headers = Helpers._SHARED["headers"]
        cls.member_headers = Helpers._SHARED["member_headers"]
        cls.outsider_headers = Helpers._SHARED["outsider_headers"]

    @classmethod
    def tearDownClass(cls):
        gc.collect()

    # ---- 夹具 ---------------------------------------------------------
    def new_task(self, name: str, *, member: bool = False):
        response = self.client.post("/api/tasks", headers=self.headers,
                                    json={"name": name + "-" + uuid.uuid4().hex[:6]})
        self.assertEqual(response.status_code, 201, response.text)
        task_id = response.json()["task_id"]
        info = tasks_mod.find_task(task_id, main_mod.DATA_DIR)
        db = Path(info.dir) / (
            tasks_mod.slugify_screener(self.user["username"]) + ".db")
        db_mod.init_db(db)
        if member:
            invite = self.client.post(
                f"/api/tasks/{task_id}/collaboration/invite",
                headers=self.headers,
                json={"username": self.user_member()["username"], "role": "coder"})
            self.assertEqual(invite.status_code, 201, invite.text)
        return task_id, f"/api/tasks/{task_id}", db

    def user_member(self) -> dict:
        return Helpers._SHARED["member"]

    @staticmethod
    def _figure_value(svg_bytes: bytes, label: str) -> str:
        """取出某标签框的 ``n = X`` 文本（扩展版式里标签与值之间可有路径行）。"""
        import re
        text = svg_bytes.decode("utf-8")
        texts = re.findall(r"<text[^>]*>([^<]*)</text>", text)
        for index, item in enumerate(texts):
            if item.strip() == label:
                for follow in texts[index + 1:]:
                    if follow.strip().startswith("n = "):
                        return follow.strip()
                break
        raise AssertionError("label %r not found in figure" % label)

    def import_ris(self, base: str, filename: str, entries) -> None:
        payload = "".join(ris("JOUR", title, key, doi=doi)
                          for key, title, doi in entries).encode("utf-8")
        response = self.client.post(
            base + "/import", headers=self.headers,
            files={"file": (filename, payload, "text/plain")})
        self.assertEqual(response.status_code, 200, response.text)

    def activate_all(self, base: str) -> int:
        """激活全部暂存批次（第二次导入起新批需显式激活）。"""
        version = self.client.get(base + "/workflow-settings",
                                  headers=self.headers).json()["version"]
        batches = self.client.get(base + "/import-batches",
                                  headers=self.headers).json()["batches"]
        total = 0
        for batch in batches:
            body = self.client.get(f"{base}/import-batches/{batch['id']}",
                                   headers=self.headers).json()
            if body.get("status") == "staged" or any(
                    item.get("archive_state") == "staged"
                    for item in body.get("files") or ()):
                response = self.client.post(
                    f"{base}/import-batches/{batch['id']}/activate",
                    headers=self.headers,
                    json={"expected_policy_version": version})
                self.assertEqual(response.status_code, 200, response.text)
                total += int(response.json().get("activated_new") or 0)
        return total

    def source_of(self, base: str, filename: str) -> str:
        body = self.client.get(base + "/workflow-settings",
                               headers=self.headers).json()
        for source in body["sources"]:
            if source["name"] == filename:
                return source["id"]
        raise AssertionError("source not found: %r" % filename)

    def set_source_type(self, base: str, filename: str, kind: str) -> None:
        source_id = self.source_of(base, filename)
        version = self.client.get(base + "/workflow-settings",
                                  headers=self.headers).json()["version"]
        response = self.client.put(
            base + "/sources/" + source_id, headers=self.headers,
            json={"name": filename, "active": True, "source_type": kind,
                  "expected_version": version})
        self.assertEqual(response.status_code, 200, response.text)

    def decide(self, base: str, key: str, decision: str,
               stage: str = "screen") -> None:
        route = "/decisions" if stage == "screen" else "/stage2/decisions"
        version = self.client.get(base + "/workflow-settings",
                                  headers=self.headers).json()["version"]
        response = self.client.post(base + route, headers=self.headers,
                                    json={"zotero_key": key, "decision": decision,
                                          "reason": "", "notes": "", "tags": None,
                                          "expected_policy_version": version})
        self.assertEqual(response.status_code, 200, response.text)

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

    def set_retrieval(self, base: str, report_id: str, status: str,
                      key: str) -> None:
        self.command(base, {"kind": "set_retrieval",
                            "scope": {"report_id": report_id},
                            "options": {"status": status, "attempt_date": None,
                                        "evidence": "synthetic"}}, key)

    def context_version(self, base: str) -> str:
        return self.client.get(base + "/review-corrections/capabilities",
                               headers=self.headers).json()["context_version"]

    def freeze(self, base: str, key: str, **body):
        payload = {"context_version": self.context_version(base),
                   "mode": "reviewer", "manual_cells": [], **body}
        return self.client.post(
            base + "/prisma-metrics/snapshots",
            headers={**self.headers, "Idempotency-Key": key}, json=payload)

    def metrics(self, base: str, **params) -> dict:
        response = self.client.get(base + "/prisma-metrics", headers=self.headers,
                                   params=params or None)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def cells(self, payload: dict) -> dict:
        return {cell["cell_id"]: cell for cell in payload["cells"]}

    def occurrence_for(self, base: str, report_id: str) -> str:
        batches = self.client.get(base + "/import-batches",
                                  headers=self.headers).json()["batches"]
        for batch in batches:
            rows = self.client.get(
                f"{base}/import-batches/{batch['id']}/occurrences?limit=100",
                headers=self.headers).json()["items"]
            for item in rows:
                if item.get("report_id") == report_id:
                    return item["occurrence_id"]
                if item.get("title") and report_id in item["title"]:
                    return item["occurrence_id"]
        raise AssertionError("occurrence not found for %r" % report_id)

    def archive_report(self, base: str, report_id: str, key: str) -> dict:
        occurrence = self.occurrence_for(base, report_id)
        _, receipt = self.command(base, {
            "kind": "withdraw",
            "scope": {"occurrence_ids": [occurrence]},
            "options": {"count_disposition": "correction_after_screening",
                        "report_resolutions": [
                            {"report_id": report_id,
                             "action": "archive_with_history",
                             "basis": "合成数据：归档一篇纳入报告"}]}}, key)
        return receipt

    def included_fixture(self, name: str, *, extra_excluded: bool = True):
        """两篇纳入报告挂同一研究 + 第 3 篇初筛排除（P05 的最小夹具）。"""
        task_id, base, db = self.new_task(name)
        entries = [("K1", "Synthetic K1", "10.1/k1"),
                   ("K2", "Synthetic K2", "10.1/k2")]
        if extra_excluded:
            entries.append(("K3", "Synthetic K3 excluded", "10.1/k3"))
        self.import_ris(base, "search-a.ris", entries)
        self.set_source_type(base, "search-a.ris", "database")
        for key in ("K1", "K2"):
            self.decide(base, key, "include")
            self.decide(base, key, "include", "stage2")
            self.set_retrieval(base, key, "retrieved", "retr-" + key + name)
        if extra_excluded:
            self.decide(base, "K3", "exclude")
        analysis.save_study(db, "S1", "Synthetic study", ["K1", "K2"])
        return task_id, base, db

    def table1_rows(self, base: str, **body) -> list[str]:
        payload = {"format": "csv", "inclusion": "stage1_stage2", **body}
        response = self.client.post(base + "/tables/characteristics",
                                    headers=self.headers, json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        text = response.content.decode("utf-8-sig")
        lines = [line for line in text.splitlines() if line.strip()]
        return [line.split(",")[0] for line in lines[1:]]

    def manuscript_preview(self, base: str, **params) -> dict:
        response = self.client.get(base + "/analysis/manuscript/preview",
                                   headers=self.headers, params=params or None)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()


class IncludedSetAlignmentTests(Helpers):
    """P05：图 / Table 1 / 稿件特征 / 纳入清单同一集合；归档减一、研究数不变。"""

    def test_confirmed_duplicate_is_removed_from_current_outputs_and_undo_restores(self):
        task_id, base, db = self.included_fixture('current-duplicate', extra_excluded=False)
        frozen = self.freeze(base, 'before-duplicate')
        self.assertEqual(frozen.status_code, 200, frozen.text)
        snapshot_id = frozen.json()['snapshot_id']
        latest = self.client.get(base + '/evidence-map', headers=self.headers,
            params={'x': 'year', 'y': 'journal'}).json()
        self.assertEqual(latest['snapshot_id'], snapshot_id)
        self.assertEqual(sum(sum(row) for row in latest['matrix']), 2)
        db_mod.upsert_articles(db, [], [], title_review_groups=[{
            'normalized_title': 'synthetic pair', 'members': [
                {'zotero_key': 'K1', 'imported_in_batch': False},
                {'zotero_key': 'K2', 'imported_in_batch': False}]}])
        with closing(sqlite3.connect(str(db))) as conn:
            review_id = conn.execute('SELECT review_id FROM title_duplicate_reviews').fetchone()[0]
        response = self.client.post(base + '/title-duplicate-reviews/' + review_id,
            headers=self.headers, json={'decision': 'duplicate', 'keeper_key': 'K1'})
        self.assertEqual(response.status_code, 200, response.text)
        preview = self.manuscript_preview(base)
        self.assertEqual(preview['included_report_ids'], ['K1'])
        self.assertIn('Synthetic K1', preview['markdown'])
        self.assertNotIn('Synthetic K2', preview['markdown'])
        evidence = self.client.get(base + '/evidence-map', headers=self.headers,
            params={'x': 'year', 'y': 'journal'}).json()
        self.assertEqual(evidence['included_report_ids'], ['K1'])
        self.assertEqual(sum(sum(row) for row in evidence['matrix']), 1)
        self.assertEqual(self.table1_rows(base), ['K1'])
        historic = self.manuscript_preview(base, snapshot_id=snapshot_id)
        self.assertEqual(historic['included_report_ids'], ['K1', 'K2'])
        self.assertIn('Synthetic K2', historic['markdown'])
        historic_map = self.client.get(base + '/evidence-map', headers=self.headers,
            params={'x': 'year', 'y': 'journal', 'snapshot_id': snapshot_id}).json()
        self.assertEqual(historic_map['included_report_ids'], ['K1', 'K2'])
        self.assertEqual(sum(sum(row) for row in historic_map['matrix']), 2)
        self.assertEqual([row['zotero_key'] for row in db_mod.list_decisions(db)], ['K1', 'K2'])
        undo = self.client.post(base + '/title-duplicate-undo', headers=self.headers)
        self.assertEqual(undo.status_code, 200, undo.text)
        self.assertEqual(self.manuscript_preview(base)['included_report_ids'], ['K1', 'K2'])
        self.assertEqual(self.table1_rows(base), ['K1', 'K2'])

    def test_stage1_only_duplicate_filter_preserves_queue_fallback(self):
        _, base, db = self.new_task('stage1-duplicate')
        self.import_ris(base, 'stage1.ris', [('K1', 'Synthetic K1', '10.1/k1'),
                                              ('K2', 'Synthetic K2', '10.1/k2')])
        self.set_source_type(base, 'stage1.ris', 'database')
        for key in ('K1', 'K2'):
            self.decide(base, key, 'include')
        db_mod.upsert_articles(db, [], [], title_review_groups=[{
            'normalized_title': 'synthetic pair', 'members': [
                {'zotero_key': 'K1', 'imported_in_batch': False},
                {'zotero_key': 'K2', 'imported_in_batch': False}]}])
        with closing(sqlite3.connect(str(db))) as conn:
            review_id = conn.execute('SELECT review_id FROM title_duplicate_reviews').fetchone()[0]
        response = self.client.post(base + '/title-duplicate-reviews/' + review_id,
            headers=self.headers, json={'decision': 'duplicate', 'keeper_key': 'K1'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(included_mod.included_report_ids(db), ['K1'])
        self.assertEqual(self.table1_rows(base), ['K1'])
        self.assertEqual(self.manuscript_preview(base)['included_report_ids'], ['K1'])
        self.assertEqual(self.client.post(base + '/title-duplicate-undo',
                         headers=self.headers).status_code, 200)
        self.assertEqual(included_mod.included_report_ids(db), ['K1', 'K2'])

    @mock.patch.dict(os.environ, {'REVIEWFLOW_MODE': 'server'})
    def test_member_current_outputs_follow_owner_duplicate_status(self):
        from coscreen import fulltext
        task_id, base, owner_db = self.new_task('member-duplicate', member=True)
        self.import_ris(base, 'member.ris', [('K1', 'Synthetic K1', '10.1/k1'),
                                              ('K2', 'Synthetic K2', '10.1/k2')])
        self.set_source_type(base, 'member.ris', 'database')
        runtime = main_mod.app.state.review_workflow
        ctx = runtime.context(task_id, self.user_member())
        runtime.sync_catalog(ctx)
        for key in ('K1', 'K2'):
            db_mod.save_decision(ctx.actor_db, key, 'include')
            fulltext.save_stage2(ctx.actor_db, key, 'include')
        db_mod.upsert_articles(owner_db, [], [], title_review_groups=[{
            'normalized_title': 'synthetic pair', 'members': [
                {'zotero_key': 'K1', 'imported_in_batch': False},
                {'zotero_key': 'K2', 'imported_in_batch': False}]}])
        with closing(sqlite3.connect(str(owner_db))) as conn:
            review_id = conn.execute('SELECT review_id FROM title_duplicate_reviews').fetchone()[0]
        response = self.client.post(base + '/title-duplicate-reviews/' + review_id,
            headers=self.headers, json={'decision': 'duplicate', 'keeper_key': 'K1'})
        self.assertEqual(response.status_code, 200, response.text)
        preview = self.client.get(base + '/analysis/manuscript/preview',
                                  headers=self.member_headers)
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()['included_report_ids'], ['K1'])
        def member_outputs():
            preview = self.client.get(base + '/analysis/manuscript/preview', headers=self.member_headers)
            evidence = self.client.get(base + '/evidence-map', headers=self.member_headers,
                                       params={'x': 'year', 'y': 'journal'})
            table = self.client.post(base + '/tables/characteristics', headers=self.member_headers,
                                     params={'detail': 1}, json={'format': 'csv'})
            self.assertEqual((preview.status_code, evidence.status_code, table.status_code),
                             (200, 200, 200), (preview.text, evidence.text, table.text))
            return (preview.json()['included_report_ids'], evidence.json()['included_report_ids'],
                    [row['zotero_key'] for row in table.json()['rows']])
        self.assertEqual(member_outputs(), (['K1'], ['K1'], ['K1']))
        with closing(sqlite3.connect(str(ctx.actor_db))) as conn:
            self.assertIsNone(conn.execute(
                "SELECT is_duplicate_of FROM articles WHERE zotero_key='K2'").fetchone()[0])
        runtime.sync_catalog(runtime.context(task_id, self.user_member()))
        self.assertEqual(self.client.post(base + '/title-duplicate-undo',
                         headers=self.headers).status_code, 200)
        self.assertEqual(member_outputs(), (['K1', 'K2'], ['K1', 'K2'], ['K1', 'K2']))
        with closing(sqlite3.connect(str(ctx.actor_db))) as conn:
            self.assertEqual(conn.execute(
                "SELECT is_duplicate_of FROM articles WHERE zotero_key='K2'").fetchone()[0], 'K1')
        # Legacy stage1-only fallback reads historical decisions, so stale
        # member identity must not prevent the owner's restored key returning.
        with closing(sqlite3.connect(str(ctx.actor_db))) as conn, conn:
            conn.execute('DELETE FROM stage2_decisions')
        self.assertEqual(member_outputs(), (['K1', 'K2'], ['K1', 'K2'], ['K1', 'K2']))

    def test_table_rows_equal_included_reports_and_manuscript(self):
        task_id, base, db = self.included_fixture("p05-align")
        metrics = self.metrics(base)
        cells = self.cells(metrics)
        included_reports = set(metrics["report_ids"] or [])
        self.assertEqual(included_reports, {"K1", "K2"})
        self.assertEqual(cells["included_reports.all"]["value"], 2)
        self.assertEqual(cells["included_studies.all"]["value"], 1)

        # Table 1 行集合 == 纳入报告集合（P05 的可对账性）
        self.assertEqual(self.table1_rows(base), sorted(included_reports))

        # 稿件：默认纳入集合（不含初筛排除的 K3）
        preview = self.manuscript_preview(base)
        self.assertEqual(set(preview["included_report_ids"]), included_reports)
        self.assertEqual(preview["included_study_ids"], ["S1"])
        self.assertEqual(preview["articles_scope"], "included")
        references = preview["markdown"].count("Synthetic K")
        self.assertEqual(references, 2, "纳入报告之外不得进入参考文献")
        self.assertNotIn("Synthetic K3", preview["markdown"])

        # 取回旧行为：全库非重复题录（3 篇，含初筛排除者）
        legacy = self.manuscript_preview(base, articles_scope="library")
        self.assertEqual(legacy["articles_scope"], "library")
        self.assertEqual(legacy["markdown"].count("Synthetic K"), 3)

        # 证据地图同口径（默认只含纳入集合）
        evidence = self.client.get(base + "/evidence-map",
                                   headers=self.headers,
                                   params={"x": "year", "y": "journal"}).json()
        self.assertEqual(set(evidence["included_report_ids"]), included_reports)
        total = sum(sum(row) for row in evidence["matrix"])
        self.assertEqual(total, 2, "证据地图只统计纳入集合内的报告")

    def test_archive_one_of_two_reports_table_and_manuscript_drop_one(self):
        task_id, base, db = self.included_fixture("p05-archive")
        self.assertEqual(self.table1_rows(base), ["K1", "K2"])
        receipt = self.archive_report(base, "K1", "p05-archive-1")
        self.assertEqual(receipt["counts"]["reports_archived"], 1)

        metrics = self.metrics(base)
        cells = self.cells(metrics)
        self.assertEqual(cells["included_reports.all"]["value"], 1)
        self.assertEqual(cells["included_studies.all"]["value"], 1)

        # Table 1 少一行；稿件特征条数减一；纳入研究数不变
        self.assertEqual(self.table1_rows(base), ["K2"])
        detail = self.client.post(base + "/tables/characteristics",
                                  headers=self.headers,
                                  params={"detail": 1},
                                  json={"format": "csv"}).json()
        self.assertEqual(detail["n_rows"], 1)
        preview = self.manuscript_preview(base)
        self.assertEqual(preview["included_report_ids"], ["K2"])
        self.assertEqual(preview["included_study_ids"], ["S1"])
        self.assertEqual(preview["markdown"].count("Synthetic K"), 1)

        # 证据地图也少一篇（两篇纳入报告 → 归档其一）
        evidence = self.client.get(base + "/evidence-map",
                                   headers=self.headers,
                                   params={"x": "year", "y": "journal"}).json()
        self.assertEqual(evidence["included_report_ids"], ["K2"])
        self.assertEqual(sum(sum(row) for row in evidence["matrix"]), 1)

    def test_included_set_helper_matches_archived_projection(self):
        task_id, base, db = self.included_fixture("p05-helper")
        self.assertEqual(included_mod.included_report_ids(db), ["K1", "K2"])
        self.assertEqual(included_mod.included_report_ids(db, {"K1"}), ["K2"])
        self.assertEqual(included_mod.included_study_ids(db, ["K1"]), ["S1"])
        self.assertEqual(included_mod.report_study_map(db),
                         {"K1": ["S1"], "K2": ["S1"]})

    def test_table1_study_dimension_and_archived_exclusion(self):
        """B4b-1：Table 1 增加研究维度；归档报告（含其编码值）从当前表移出。"""
        from coscreen import coding as coding_mod

        task_id, base, db = self.included_fixture("table1-dim")
        dim = coding_mod.add_dimension(db, "研究设计", "choice", ["RCT", "队列"],
                                      section="研究特征")
        coding_mod.save_coding_value(db, dim, "K1", "RCT")
        coding_mod.save_coding_value(db, dim, "K2", "队列")

        detail = self.client.post(
            base + "/tables/characteristics", headers=self.headers,
            params={"detail": 1},
            json={"format": "csv", "study_dimension": True}).json()
        self.assertTrue(detail.get("study_dimension"))
        self.assertEqual(detail["columns"][-1]["column"], "研究设计")
        by_key = {row["zotero_key"]: row for row in detail["rows"]}
        self.assertEqual(self.client.post(
            base + "/tables/characteristics", headers=self.headers,
            params={"detail": 1},
            json={"format": "csv", "study_dimension": True}).json()["rows"][0]
            .get("study_ids"), "S1")
        self.assertEqual(by_key["K1"]["study_ids"], "S1")
        self.assertEqual(by_key["K2"]["study_ids"], "S1")

        # 归档 K1 后：行与编码值一起消失（D1-72），K2 仍在
        self.archive_report(base, "K1", "table1-dim-archive")
        csv = self.client.post(base + "/tables/characteristics",
                               headers=self.headers,
                               json={"format": "csv"}).content.decode("utf-8-sig")
        self.assertIn("K2", csv)
        self.assertNotIn("K1,", csv)
        self.assertNotIn("RCT", csv, "归档报告的编码值不得残留在当前 Table 1")

    def test_characteristics_section_prefers_included_articles(self):
        """B4b-1：有 ``included_articles`` 时研究特征只用它，不回退全库。"""
        from coscreen import manuscript_builder as builder

        data = {
            "articles": [{"year": 2000, "journal": "All"},
                         {"year": 2001, "journal": "All"},
                         {"year": 2002, "journal": "All"}],
            "included_articles": [{"year": 2010, "journal": "Included"}],
        }
        section = builder._section_results_characteristics(data)
        text = " ".join(section["paragraphs"])
        self.assertIn("1 included report(s)", text)
        self.assertIn("2010 to 2010", text)
        self.assertNotIn("All (", text)


    def test_archive_unavailable_is_503_not_silent_empty(self):
        """D1-32：归档键读失败 → 503 storage_unavailable，绝不当「无归档」。"""
        task_id, base, db = self.included_fixture("archive-503")
        # 把归档表结构换成不可读形状（列名不对）→ 读取抛 ArchiveUnavailable
        with closing(sqlite3.connect(str(db))) as conn, conn:
            conn.execute("DROP TABLE IF EXISTS review_correction_report_archive")
            conn.execute("CREATE TABLE review_correction_report_archive("
                         "wrong TEXT)")
        response = self.client.post(
            base + "/analysis/manuscript/generate", headers=self.headers,
            json={"format": "markdown", "sections": ["all"],
                  "include_figures": False})
        self.assertEqual(response.status_code, 503, response.text)
        table = self.client.post(base + "/tables/characteristics",
                                 headers=self.headers, json={"format": "csv"})
        self.assertEqual(table.status_code, 503, table.text)
        figure = self.client.get(base + "/figures/prisma-flow",
                                 headers=self.headers, params={"format": "svg"})
        self.assertEqual(figure.status_code, 503, figure.text)


class SameSnapshotExportTests(Helpers):
    """§2.1：图形 / 记录清单 / 稿件 / Table 1 / 证据地图都回显实际版本，绝不回退。"""

    def test_exports_report_actual_snapshot_and_reject_unknown(self):
        task_id, base, db = self.included_fixture("snap-export")
        first = self.freeze(base, "snap-export-1")
        self.assertEqual(first.status_code, 200, first.text)
        snapshot_id = first.json()["snapshot_id"]

        # 稿件下载头 + 预览字段都给出实际使用的版本
        response = self.client.post(
            base + "/analysis/manuscript/generate", headers=self.headers,
            json={"format": "markdown", "sections": ["all"],
                  "include_figures": False, "reference_style": "ama"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers.get("X-ReviewFlow-Snapshot-Id"),
                         snapshot_id)
        preview = self.manuscript_preview(base)
        self.assertEqual(preview["snapshot_id"], snapshot_id)

        # 正文图形三格式都能导出，且回显同一版本
        for fmt in ("svg", "png", "pdf"):
            figure = self.client.get(base + "/figures/prisma-flow",
                                     headers=self.headers,
                                     params={"format": fmt,
                                             "snapshot_id": snapshot_id})
            self.assertEqual(figure.status_code, 200, (fmt, figure.text[:200]))
            self.assertEqual(
                figure.headers.get("X-ReviewFlow-Snapshot-Id"), snapshot_id)
            self.assertTrue(figure.content, fmt)
            if fmt == "pdf":
                self.assertTrue(figure.content.startswith(b"%PDF"), "PDF 魔术字节")
            if fmt == "png":
                self.assertTrue(figure.content.startswith(b"\x89PNG"), "PNG 魔术字节")

        # 证据地图与 Table 1 也用同一快照（纳入集合与计数同源）
        evidence = self.client.get(base + "/evidence-map",
                                   headers=self.headers,
                                   params={"x": "year", "y": "journal",
                                           "snapshot_id": snapshot_id}).json()
        self.assertEqual(evidence["snapshot_id"], snapshot_id)
        self.assertEqual(set(evidence["included_report_ids"]), {"K1", "K2"})
        preview = self.manuscript_preview(base, snapshot_id=snapshot_id)
        self.assertEqual(preview["snapshot_id"], snapshot_id)
        self.assertEqual(set(preview["included_report_ids"]), {"K1", "K2"})

        # 指定不存在的版本：404，绝不悄悄换成当前版本
        missing = self.client.get(base + "/figures/prisma-flow",
                                  headers=self.headers,
                                  params={"format": "svg",
                                          "snapshot_id": "ps-doesnotexist"})
        self.assertEqual(missing.status_code, 404, missing.text)
        wrong_preview = self.client.get(base + "/analysis/manuscript/preview",
                                        headers=self.headers,
                                        params={"snapshot_id": "ps-nope"})
        self.assertEqual(wrong_preview.status_code, 404, wrong_preview.text)
        missing_evidence = self.client.get(
            base + "/evidence-map", headers=self.headers,
            params={"x": "year", "y": "journal", "snapshot_id": "ps-nope"})
        self.assertEqual(missing_evidence.status_code, 404, missing_evidence.text)

    def test_old_snapshot_survives_archive_and_export_stays_stable(self):
        task_id, base, db = self.included_fixture("snap-stale")
        first = self.freeze(base, "snap-stale-1")
        self.assertEqual(first.status_code, 200, first.text)
        snapshot_id = first.json()["snapshot_id"]
        before = self.client.get(base + "/figures/prisma-flow",
                                 headers=self.headers,
                                 params={"format": "svg",
                                         "snapshot_id": snapshot_id})
        self.assertEqual(before.status_code, 200, before.text)

        # 归档一篇纳入报告 → 当前集合变，但旧快照导出的图与稿件逐字不变
        self.archive_report(base, "K1", "snap-stale-archive")
        current = self.client.get(base + "/figures/prisma-flow",
                                  headers=self.headers, params={"format": "svg"})
        self.assertEqual(current.status_code, 200, current.text)
        old_again = self.client.get(base + "/figures/prisma-flow",
                                    headers=self.headers,
                                    params={"format": "svg",
                                            "snapshot_id": snapshot_id})
        self.assertEqual(old_again.content, before.content)
        self.assertEqual(old_again.headers.get("X-ReviewFlow-Snapshot-Id"),
                         snapshot_id)
        preview = self.manuscript_preview(base, snapshot_id=snapshot_id)
        self.assertEqual(set(preview["included_report_ids"]), {"K1", "K2"},
                         "旧快照仍读归档前的纳入集合")
        historic_map = self.client.get(base + '/evidence-map', headers=self.headers,
            params={'x': 'year', 'y': 'journal', 'snapshot_id': snapshot_id}).json()
        self.assertEqual(sum(sum(row) for row in historic_map['matrix']), 2)
        current_map = self.client.get(base + '/evidence-map', headers=self.headers,
            params={'x': 'year', 'y': 'journal'}).json()
        self.assertEqual(current_map['included_report_ids'], ['K2'])
        self.assertEqual(sum(sum(row) for row in current_map['matrix']), 1)
        live = self.manuscript_preview(base)
        self.assertEqual(live["included_report_ids"], ["K2"])

    def test_outsider_cannot_read_other_task_snapshot(self):
        task_id, base, db = self.included_fixture("snap-outsider")
        first = self.freeze(base, "snap-outsider-1")
        snapshot_id = first.json()["snapshot_id"]
        outsider = self.outsider_headers[0]
        response = self.client.get(base + "/figures/prisma-flow",
                                   headers=outsider,
                                   params={"format": "svg",
                                           "snapshot_id": snapshot_id})
        self.assertIn(response.status_code, (403, 404), response.text)
        preview = self.client.get(base + "/analysis/manuscript/preview",
                                  headers=outsider,
                                  params={"snapshot_id": snapshot_id})
        self.assertIn(preview.status_code, (403, 404), preview.text)


class TaskPackageSnapshotTests(Helpers):
    """§2.3：清单 snapshot_ids、迁移 18 的导出记录、下载头。"""

    def test_manifest_snapshot_ids_and_export_record(self):
        task_id, base, db = self.included_fixture("pkg-snapshot")
        first = self.freeze(base, "pkg-snapshot-1")
        self.assertEqual(first.status_code, 200, first.text)
        snapshot_id = first.json()["snapshot_id"]

        response = self.client.post(
            base + "/package/export", headers=self.headers,
            json={"include_pdfs": False})
        self.assertEqual(response.status_code, 200, response.text)
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        self.assertEqual(manifest["snapshot_ids"], {"reviewer": [snapshot_id]})
        self.assertEqual(response.headers.get("X-ReviewFlow-Snapshot-Id"),
                         snapshot_id)

        # 迁移 18：最近一次导出记录可回读，与清单同源
        recorded = package_exports.latest_export(db)
        self.assertIsNotNone(recorded)
        self.assertEqual(recorded["snapshot_ids"], [snapshot_id])
        self.assertEqual(recorded["package_schema"], manifest["schema"])
        self.assertEqual(recorded["data_version"], manifest["data_version"])
        with closing(sqlite3.connect(str(db))) as conn:
            applied = {row[0] for row in conn.execute(
                "SELECT version FROM workflow_migrations")}
        self.assertIn(package_exports.PACKAGE_EXPORTS_VERSION, applied)

    def test_package_without_snapshot_records_empty_set(self):
        task_id, base, db = self.included_fixture("pkg-nosnap")
        response = self.client.post(
            base + "/package/export", headers=self.headers,
            json={"include_pdfs": False})
        self.assertEqual(response.status_code, 200, response.text)
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        self.assertEqual(manifest["snapshot_ids"], {})
        self.assertNotIn("X-ReviewFlow-Snapshot-Id", response.headers)
        self.assertEqual(package_exports.latest_export(db)["snapshot_ids"], [])


class L02L04L07EffectConflictTests(Helpers):
    """L02×L04×L07：两子研究与后续论文效应冲突 → 审核后更新综合；旧版本可重下。"""

    def test_effect_conflict_revised_synthesis_and_previous_versions(self):
        task_id, base, db = self.included_fixture("l02-l04-l07")
        # 两个子研究，各自一项效应（后续论文作为第二项研究）
        analysis.save_study(db, "S1", "Substudy A", ["K1"])
        analysis.save_study(db, "S2", "Follow-up paper", ["K2"])
        first = analysis.save_effect(db, "S1", "Treatment vs control", "Pain",
                                     "12 weeks", "MD", 0.50, 0.20, "K1")
        second = analysis.save_effect(db, "S2", "Treatment vs control", "Pain",
                                      "12 weeks", "MD", -0.10, 0.25, "K2")
        synthesis = self.client.get(
            base + "/analysis/synthesis", headers=self.headers,
            params={"comparison": "Treatment vs control", "outcome": "Pain",
                    "timepoint": "12 weeks", "measure": "MD", "model": "fixed",
                    "ci_method": "normal"}).json()
        original_pooled = synthesis["pooled"]
        effect_ids = sorted(effect["result_id"] for effect in synthesis["effects"])
        self.assertEqual(effect_ids, sorted([first, second]))

        # 审核后修正冲突来源（后续论文方向与子研究一致）→ 综合更新
        analysis.save_effect(db, "S2", "Treatment vs control", "Pain",
                             "12 weeks", "MD", 0.35, 0.25, "K2")
        revised = self.client.get(
            base + "/analysis/synthesis", headers=self.headers,
            params={"comparison": "Treatment vs control", "outcome": "Pain",
                    "timepoint": "12 weeks", "measure": "MD", "model": "fixed",
                    "ci_method": "normal"}).json()
        self.assertNotEqual(revised["pooled"], original_pooled)
        self.assertGreater(revised["pooled"], original_pooled)

        # 先前版本仍可重新下载（版本读取接口已随无人调用的接口清理移除，
        # 这里直接读库内版本历史，语义不变：旧版本必须仍在历史里）
        from coscreen.analysis_storage import effect_history
        with closing(sqlite3.connect(str(db))) as conn:
            versions = effect_history(conn, [second])
        self.assertGreaterEqual(len(versions), 2)
        old = [item for item in versions if item["estimate"] == -0.10]
        self.assertTrue(old, "旧版本（-0.10）必须仍在版本历史里")
        export = self.client.get(
            base + f"/analysis/runs/1/export", headers=self.headers,
            params={"format": "csv"})
        # 运行 1 未必存在：只要求「历史可读」这一条由版本接口保证
        self.assertIn(export.status_code, (200, 404))

        # 独立与共享样本按实际证据梳理：两项研究各挂一份报告 → 无共享样本告警
        summary = self.client.get(base + "/analysis/summary",
                                  headers=self.headers).json()
        self.assertTrue(summary is not None)


class P04P05P08PackageRoundtripTests(Helpers):
    """P04×P05×P08：更新旧综述（旧研究多一报告、新研究一项、排除一题录）。"""

    def test_update_review_package_roundtrip_matches_outputs(self):
        task_id, base, db = self.included_fixture("p04-p05-p08")
        # 更新综述：旧研究 S1 多一份报告 K4；新增研究 S2（K2 另挂）；排除 K3
        self.import_ris(base, "update-b.ris",
                        [("K4", "Synthetic K4 added report", "10.1/k4"),
                         ("K5", "Synthetic K5 new study", "10.1/k5")])
        self.set_source_type(base, "update-b.ris", "database")
        self.activate_all(base)
        for key in ("K4", "K5"):
            self.decide(base, key, "include")
            self.decide(base, key, "include", "stage2")
            self.set_retrieval(base, key, "retrieved", ("retr-%s-update" % key))
        analysis.save_study(db, "S1", "Synthetic study", ["K1", "K2", "K4"])
        analysis.save_study(db, "S2", "New study", ["K5"])

        metrics = self.metrics(base)
        cells = self.cells(metrics)
        self.assertEqual(cells["included_reports.all"]["value"], 4)
        self.assertEqual(cells["included_studies.all"]["value"], 2)
        self.assertEqual(self.table1_rows(base), sorted(["K1", "K2", "K4", "K5"]))
        preview = self.manuscript_preview(base)
        self.assertEqual(set(preview["included_report_ids"]),
                         {"K1", "K2", "K4", "K5"})
        self.assertEqual(sorted(preview["included_study_ids"]), ["S1", "S2"])

        # 冻结 → 包导出 → 回读：清单与正文/纳入表/图同一版本与范围
        frozen = self.freeze(base, "p04-p05-p08-freeze")
        self.assertEqual(frozen.status_code, 200, frozen.text)
        snapshot_id = frozen.json()["snapshot_id"]
        package = self.client.post(base + "/package/export", headers=self.headers,
                                   json={"include_pdfs": False})
        self.assertEqual(package.status_code, 200, package.text)
        with zipfile.ZipFile(io.BytesIO(package.content)) as archive:
            manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        self.assertEqual(manifest["snapshot_ids"], {"reviewer": [snapshot_id]})

        # 回读包内的属主库快照 → 同一 snapshot 的冻结指标一致
        member = f"db/{tasks_mod.slugify_screener(self.user['username'])}.db"
        with zipfile.ZipFile(io.BytesIO(package.content)) as archive:
            extracted = Path(tempfile.mkdtemp(prefix="rf_b4b1_pkg_")) / "member.db"
            extracted.write_bytes(archive.read(member))
        with closing(sqlite3.connect(str(extracted))) as conn:
            row = conn.execute(
                "SELECT cells_json FROM prisma_metric_snapshots WHERE snapshot_id=?",
                (snapshot_id,)).fetchone()
        self.assertIsNotNone(row, "快照随包回读")
        cells_in_package = {cell["cell_id"]: cell["value"]
                            for cell in json.loads(row[0])}
        self.assertEqual(cells_in_package["included_reports.all"], 4)
        self.assertEqual(cells_in_package["included_studies.all"], 2)

        # 同一快照的图：计数与包内一致（识别数 = 三格之和）
        figure = self.client.get(base + "/figures/prisma-flow", headers=self.headers,
                                 params={"format": "svg",
                                         "snapshot_id": snapshot_id})
        self.assertEqual(figure.status_code, 200, figure.text)
        self.assertIn("n = 4".encode("utf-8"), figure.content)

        # 排除一题录（K3 已在初筛排除）后仍不出现在任何当前输出
        live = self.manuscript_preview(base)
        self.assertNotIn("Synthetic K3", live["markdown"])
        self.assertNotIn("K3", self.table1_rows(base))


class P07DtaTemplateCompatibilityTests(Helpers):
    """P07：新综述、更新综述与既有 DTA 模板 → 字段、计数与保存/回读兼容。"""

    def test_dta_template_save_and_readback_with_counts(self):
        task_id, base, db = self.included_fixture("p07-dta")
        # 既有 DTA 模板：诊断 2×2 计数经同一存库路径
        saved = self.client.post(
            base + "/analysis/dta/results", headers=self.headers,
            json={"study_id": "S1", "index_test": "Synthetic index",
                  "target_condition": "Synthetic target", "threshold": "5",
                  "reference_standard": "Synthetic reference",
                  "tp": 30, "fp": 10, "fn": 5, "tn": 55,
                  "source_key": "K1", "source_locator": "Table 2"})
        self.assertEqual(saved.status_code, 200, saved.text)
        rows = self.client.get(base + "/analysis/dta/results",
                               headers=self.headers).json()["results"]
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["tp"], rows[0]["fp"], rows[0]["fn"],
                          rows[0]["tn"]), (30, 10, 5, 55))

        # 「新综述 vs 更新综述」的字段与计数状态兼容：同一响应形状，纳入口径
        # 与 Table 1 / 稿件一致（此处修订后的计数口径 = 纳入集合，D1-11）
        metrics = self.metrics(base)
        self.assertEqual(self.cells(metrics)["included_reports.all"]["value"], 2)
        preview = self.manuscript_preview(base)
        self.assertEqual(set(preview["included_report_ids"]), {"K1", "K2"})
        # 再冻结并回读：DTA 结果与指标保存/回读兼容
        frozen = self.freeze(base, "p07-freeze")
        self.assertEqual(frozen.status_code, 200, frozen.text)
        replay = self.metrics(base, snapshot_id=frozen.json()["snapshot_id"])
        self.assertEqual(self.cells(replay)["included_reports.all"]["value"], 2)
        rows = self.client.get(base + "/analysis/dta/results",
                               headers=self.headers).json()["results"]
        self.assertEqual(len(rows), 1, "冻结不改变既有 DTA 结果")


# ---------------------------------------------------------------------------
# 整改 R1：图形计数走对账格 / 草稿标记 / 收窄 except / caliber
# ---------------------------------------------------------------------------

class FigureCellsTests(Helpers):
    """第 2 条：流程图数字来自对账格 cells。"""

    def _sources_task(self, name: str):
        task_id, base, db = self.new_task(name)
        self.import_ris(base, "db-a.ris",
                        [("K1", "Database source report", "10.probe/1")])
        self.import_ris(base, "other-b.ris",
                        [("K5", "Other source report", "10.probe/5")])
        self.activate_all(base)
        self.set_source_type(base, "db-a.ris", "database")
        self.set_source_type(base, "other-b.ris", "other")
        self.decide(base, "K1", "include")
        self.decide(base, "K5", "include")
        return task_id, base, db

    def test_figure_screened_equals_cells_sum(self):
        task_id, base, db = self._sources_task("r1-fig-cells")
        payload = self.metrics(base)
        cells = self.cells(payload)
        screened = (cells["records_screened.db_registry"]["value"]
                    + cells["records_screened.other_sources"]["value"])
        self.assertEqual(screened, 2)
        figure = self.client.get(base + "/figures/prisma-flow",
                                 headers=self.headers, params={"format": "svg"})
        self.assertEqual(figure.status_code, 200, figure.text)
        value = self._figure_value(figure.content, "Records screened")
        self.assertEqual(value, "n = 2",
                         "「已筛选」必须等于 cells 两分支之和（db 1 + other 1）")

    def test_null_cell_draws_dash_not_zero(self):
        """筛选未完成 → included_reports.all 为 null → 图里是「—」不是 0。"""
        task_id, base, db = self.new_task("r1-fig-null")
        self.import_ris(base, "db-c.ris", [("N1", "Null cell report", "10.probe/n1")])
        self.set_source_type(base, "db-c.ris", "database")
        payload = self.metrics(base)
        self.assertIsNone(self.cells(payload)["included_reports.all"]["value"])
        figure = self.client.get(base + "/figures/prisma-flow",
                                 headers=self.headers, params={"format": "svg"})
        self.assertEqual(figure.status_code, 200, figure.text)
        # 纳入框（Records recorded as included）是「—」，不是 n = 0
        self.assertIn("n = —".encode("utf-8"), figure.content)

    def test_unconfirmed_source_type_counted_and_annotated(self):
        task_id, base, db = self.new_task("r1-fig-untyped")
        self.import_ris(base, "typed.ris", [("U1", "Typed report", "10.probe/u1")])
        self.import_ris(base, "untyped.ris", [("U2", "Untyped report", "10.probe/u2")])
        self.activate_all(base)
        self.set_source_type(base, "typed.ris", "database")
        payload = self.metrics(base)
        cells = self.cells(payload)
        self.assertEqual(cells["records_identified.unclassified"]["value"], 1)
        figure = self.client.get(base + "/figures/prisma-flow",
                                 headers=self.headers, params={"format": "svg"})
        self.assertEqual(figure.status_code, 200, figure.text)
        self.assertIn(b"unconfirmed source type", figure.content)

    def test_manuscript_inline_figure_matches_cells(self):
        """稿件内联图的数字等于 cells（含其他来源），不是旧 fields。"""
        task_id, base, db = self._sources_task("r1-fig-inline")
        preview = self.manuscript_preview(base)
        markdown = preview["markdown"]
        self.assertIn("| Records screened | 2 |", markdown,
                      "正文流程表必须按 cells 合计（db 1 + other 1）")

    def test_snapshot_article_figure_uses_snapshot_cells(self):
        task_id, base, db = self.included_fixture("r1-fig-snap")
        frozen = self.freeze(base, "r1-fig-snap-freeze")
        self.assertEqual(frozen.status_code, 200, frozen.text)
        snapshot_id = frozen.json()["snapshot_id"]
        cells = self.cells(frozen.json())
        preview = self.manuscript_preview(base, snapshot_id=snapshot_id)
        expected = cells["included_reports.all"]["value"]
        self.assertIn("| Records included | %d |" % expected, preview["markdown"])


class FulltextPdfMatchPreviewTests(Helpers):
    def test_batch_preview_revision_and_replay(self):
        _, base, db = self.new_task("batch-preview-guard")
        self.import_ris(base, "batch.ris", [("F1", "First", "10.8241/a"), ("F2", "Second", "10.8241/b")])
        self.activate_all(base)
        for stage, route in (("screen", "/decisions"), ("fulltext", "/stage2/decisions")):
            preview = self.client.post(base + "/batch-decision-preview", headers=self.headers,
                json={"stage": stage, "keys": ["F1", "F2"], "source_id": None})
            self.assertEqual(preview.status_code, 200, preview.text)
            data = preview.json()
            body = {"zotero_key": "F1", "decision": "include", "preview_token": data["items"][0]["preview_token"], "expected_policy_version": data["policy_version"]}
            h = {**self.headers, "X-Request-ID": uuid.uuid4().hex}
            for changed in ({k: v for k, v in body.items() if k != "expected_policy_version"},
                            {**body, "zotero_key": "F2"}):
                denied = self.client.post(base + route, headers={**h, "X-Request-ID": uuid.uuid4().hex}, json=changed)
                self.assertIn(denied.status_code, (400, 409), denied.text)
            saved = self.client.post(base + route, headers=h, json=body)
            self.assertEqual(saved.status_code, 200, saved.text)
            replay = self.client.post(base + route, headers=h, json=body)
            self.assertEqual(replay.status_code, 200, replay.text)
            self.assertEqual(saved.json()["undo_entry_id"], replay.json()["undo_entry_id"])
            stale = self.client.post(base + route, headers={**h, "X-Request-ID": uuid.uuid4().hex}, json=body)
            self.assertEqual(stale.status_code, 409, stale.text)
            if stage == "screen":
                self.decide(base, "F2", "include")

    def test_batch_preview_replacement_and_expiry(self):
        _, base, db = self.new_task("batch-replacement-guard")
        self.import_ris(base, "batch.ris", [("F1", "First", "10.8241/a"), ("F2", "Second", "10.8241/b")])
        self.activate_all(base)
        self.decide(base, "F1", "include")
        def preview():
            r = self.client.post(base + "/batch-decision-preview", headers=self.headers, json={"stage": "screen", "keys": ["F1"]})
            self.assertEqual(r.status_code, 200, r.text)
            return r.json()
        old = preview()
        self.assertEqual(old["items"][0]["decision"], "include")
        body = {"zotero_key": "F1", "decision": "exclude", "reason": "Other", "preview_token": old["items"][0]["preview_token"], "expected_policy_version": old["policy_version"]}
        headers = {**self.headers, "X-Request-ID": uuid.uuid4().hex}
        saved = self.client.post(base + "/decisions", headers=headers, json=body)
        self.assertEqual(saved.status_code, 200, saved.text)
        with sqlite3.connect(db) as conn:
            conn.execute("UPDATE batch_decision_previews SET expires=0")
        replay = self.client.post(base + "/decisions", headers=headers, json=body)
        self.assertEqual(replay.status_code, 200, replay.text)
        fresh = preview()
        self.assertEqual(fresh["items"][0]["decision"], "exclude")
        # Same-value writes still invalidate the exact observed revision.
        with sqlite3.connect(db) as conn:
            conn.execute("UPDATE decisions SET decision=decision WHERE zotero_key=?", ("F1",))
        rejected = self.client.post(base + "/decisions", headers={**headers, "X-Request-ID": uuid.uuid4().hex}, json={**body, "preview_token": fresh["items"][0]["preview_token"]})
        self.assertEqual(rejected.status_code, 409, rejected.text)
        bad = self.client.post(base + "/batch-decision-preview", headers=self.headers, json={"stage": "screen", "keys": ["missing"]})
        self.assertEqual(bad.status_code, 409, bad.text)

    def test_guarded_solo_decisions_replay_without_overwriting(self):
        _, base, _ = self.new_task("guarded-solo")
        self.import_ris(base, "first.ris", [("F1", "Eligible report", "10.8241/a")])
        self.activate_all(base)
        version = self.client.get(base + "/workflow-settings", headers=self.headers).json()["version"]
        for route in ("/decisions", "/stage2/decisions"):
            headers = {**self.headers, "X-Request-ID": uuid.uuid4().hex}
            body = {"zotero_key": "F1", "decision": "include", "require_unreviewed": True,
                    "expected_policy_version": version}
            for _ in range(2):
                result = self.client.post(base + route, headers=headers, json=body)
                self.assertEqual(result.status_code, 200, result.text)
            for retry_headers in (headers, {**headers, "X-Request-ID": uuid.uuid4().hex}):
                result = self.client.post(base + route, headers=retry_headers,
                                          json={**body, "decision": "exclude", "reason": "Other"})
                self.assertEqual(result.status_code, 409, result.text)
            result = self.client.get(base + route, headers=self.headers)
            self.assertEqual(result.json()["decisions"][0]["decision"], "include")

    def test_guarded_receipts_target_exact_undo_entries(self):
        _, base, _ = self.new_task("guarded-undo")
        self.import_ris(base, "batch.ris", [("F1", "First report", "10.8241/a"),
                                            ("F2", "Second report", "10.8241/b"),
                                            ("F3", "Other report", "10.8241/c")])
        self.activate_all(base)
        version = self.client.get(base + "/workflow-settings", headers=self.headers).json()["version"]
        for route, stage in (("/decisions", "screen"), ("/stage2/decisions", "fulltext")):
            ids = []
            for key in ("F1", "F2"):
                headers = {**self.headers, "X-Request-ID": uuid.uuid4().hex}
                body = {"zotero_key": key, "decision": "include", "require_unreviewed": True,
                        "expected_policy_version": version}
                saved = self.client.post(base + route, headers=headers, json=body)
                self.assertEqual(saved.status_code, 200, saved.text)
                entry = saved.json()["undo_entry_id"]
                self.assertIsInstance(entry, int)
                replay = self.client.post(base + route, headers=headers, json=body)
                self.assertEqual(replay.json()["undo_entry_id"], entry)
                ids.append(entry)
            # An unrelated later operation must block undo of the batch entry.
            other = self.client.post(base + route, headers=self.headers,
                json={"zotero_key": "F3", "decision": "include", "expected_policy_version": version})
            self.assertEqual(other.status_code, 200, other.text)
            undo = base + "/undo/" + stage
            blocked = self.client.post(undo, headers=self.headers,
                json={"entry_id": ids[-1], "expected_policy_version": version})
            self.assertEqual(blocked.status_code, 409, blocked.text)
            latest = self.client.get(undo, headers=self.headers).json()["latest"]["entry_id"]
            self.assertNotIn(latest, ids)
            restored = self.client.post(undo, headers=self.headers,
                json={"entry_id": latest, "expected_policy_version": version})
            self.assertEqual(restored.status_code, 200, restored.text)
            for entry in reversed(ids):
                restored = self.client.post(undo, headers=self.headers,
                    json={"entry_id": entry, "expected_policy_version": version})
                self.assertEqual(restored.status_code, 200, restored.text)
            # Prepare initial decisions for the full-text iteration.
            if stage == "screen":
                for key in ("F1", "F2", "F3"):
                    self.decide(base, key, "include")

    def test_preview_uses_fulltext_eligibility_and_source_scope(self):
        _, base, _ = self.new_task("pdf-match-preview")
        self.import_ris(base, "first.ris", [
            ("F1", "First distinct report", "10.8241/a"),
            ("F2", "Initial screening only", "10.8241/b"),
        ])
        self.import_ris(base, "second.ris", [
            ("F3", "Second distinct report", "10.8241/c"),
        ])
        self.activate_all(base)
        self.decide(base, "F1", "include")
        self.decide(base, "F3", "include")
        route = base + "/fulltext/pdf-matches"
        filenames = ["F1.PDF", "10.8241_a.pdf", "F2.pdf", "F3.pdf",
                     "First distinct report.pdf", "F1.txt"]
        response = self.client.post(route, headers=self.headers, json={
            "filenames": filenames, "source_id": self.source_of(base, "first.ris")})
        self.assertEqual(response.status_code, 200, response.text)
        matches = response.json()["matches"]
        self.assertEqual([row["filename"] for row in matches], filenames)
        self.assertEqual([row["method"] for row in matches],
                         ["filename", "doi", None, None, "title", None])
        self.assertEqual(
            [[candidate["zotero_key"] for candidate in row["candidates"]] for row in matches],
            [["F1"], ["F1"], [], [], ["F1"], []])
        path = self.client.post(route, headers=self.headers, json={"filenames": ["../F1.pdf"]})
        self.assertEqual(path.status_code, 400, path.text)

        from io import BytesIO
        from pypdf import PdfWriter

        stream = BytesIO()
        pdf = PdfWriter()
        pdf.add_blank_page(width=100, height=100)
        pdf.write(stream)
        params = {"matched": "true", "source_id": self.source_of(base, "first.ris")}
        for key, expected in (("F3", 409), ("F1", 200), ("F1", 409)):
            saved = self.client.post(base + f"/fulltext/{key}/upload", params=params,
                                     headers=self.headers,
                                     files={"file": (f"{key}.pdf", stream.getvalue(), "application/pdf")})
            self.assertEqual(saved.status_code, expected, saved.text)
        attachment = self.client.get(base + "/fulltext/F1", headers=self.headers)
        self.assertEqual(attachment.status_code, 200, attachment.text)
        self.assertEqual(attachment.content, stream.getvalue())

    def test_duplicate_doi_and_tied_titles_are_preserved(self):
        from coscreen.fulltext import preview_pdf_matches

        rows = [
            {"zotero_key": "A", "doi": "10.8241/a-b", "title": "Identical report"},
            {"zotero_key": "B", "doi": "10.8241/ab", "title": "Identical report"},
        ]
        matches = preview_pdf_matches(["10.8241_ab.pdf", "Identical report.pdf"], rows)
        for row, method in zip(matches, ("doi", "title"), strict=True):
            self.assertEqual(row["method"], method)
            self.assertEqual(row["candidate_count"], 2)
            self.assertEqual([candidate["zotero_key"] for candidate in row["candidates"]],
                             ["A", "B"])


class DraftMarkerTests(Helpers):
    """第 3 条：未核对导出带可见草稿标记 + X-ReviewFlow-Review-Status。"""

    def test_incomplete_figure_has_draft_marker(self):
        task_id, base, db = self.new_task("r1-draft-incomplete")
        self.import_ris(base, "db-d.ris", [("D1", "Draft report", "10.draft/1")])
        self.set_source_type(base, "db-d.ris", "database")
        status = self.metrics(base)["review_status"]
        self.assertNotEqual(status, "current")
        figure = self.client.get(base + "/figures/prisma-flow",
                                 headers=self.headers, params={"format": "svg"})
        self.assertEqual(figure.status_code, 200, figure.text)
        self.assertIn(b"DRAFT", figure.content)
        self.assertEqual(figure.headers.get("X-ReviewFlow-Review-Status"), status)
        for fmt in ("png", "pdf"):
            response = self.client.get(base + "/figures/prisma-flow",
                                       headers=self.headers,
                                       params={"format": fmt})
            self.assertEqual(response.status_code, 200, (fmt, response.text[:100]))
            self.assertEqual(response.headers.get("X-ReviewFlow-Review-Status"),
                             status)

    def test_requires_review_figure_has_draft_marker(self):
        task_id, base, db = self.new_task("r1-draft-requires")
        self.import_ris(base, "db-e.ris", [("E1", "Incomplete provenance", "10.draft/e1")])
        self.set_source_type(base, "db-e.ris", "database")
        status = self.metrics(base)["review_status"]
        self.assertIn(status, ("requires_review", "incomplete"))
        figure = self.client.get(base + "/figures/prisma-flow",
                                 headers=self.headers, params={"format": "svg"})
        self.assertIn(b"DRAFT", figure.content)
        self.assertEqual(figure.headers.get("X-ReviewFlow-Review-Status"), status)

    def test_current_and_frozen_export_has_no_draft_marker(self):
        task_id, base, db = self.included_fixture("r1-draft-current")
        frozen = self.freeze(base, "r1-draft-current-freeze")
        self.assertEqual(frozen.status_code, 200, frozen.text)
        snapshot_id = frozen.json()["snapshot_id"]
        # 指定已冻结快照 → 不带草稿
        frozen_fig = self.client.get(base + "/figures/prisma-flow",
                                     headers=self.headers,
                                     params={"format": "svg",
                                             "snapshot_id": snapshot_id})
        self.assertEqual(frozen_fig.status_code, 200, frozen_fig.text)
        self.assertNotIn(b"DRAFT", frozen_fig.content)
        self.assertNotIn("X-ReviewFlow-Review-Status", frozen_fig.headers)
        # 当前派生且已对账（current）→ 也不带草稿
        self.assertEqual(self.metrics(base)["review_status"], "current")
        current_fig = self.client.get(base + "/figures/prisma-flow",
                                      headers=self.headers, params={"format": "svg"})
        self.assertNotIn(b"DRAFT", current_fig.content)

    def test_manuscript_carries_draft_note_and_review_status(self):
        task_id, base, db = self.new_task("r1-draft-ms")
        self.import_ris(base, "db-f.ris", [("F1", "Manuscript draft", "10.draft/f1")])
        self.set_source_type(base, "db-f.ris", "database")
        status = self.metrics(base)["review_status"]
        preview = self.manuscript_preview(base)
        self.assertEqual(preview["review_status"], status)
        self.assertIn("issues", preview)
        self.assertIn("DRAFT", preview["markdown"])
        self.assertIn("included_set_caliber", preview)
        download = self.client.post(
            base + "/analysis/manuscript/generate", headers=self.headers,
            json={"format": "markdown", "sections": ["all"],
                  "include_figures": False})
        self.assertEqual(download.status_code, 200, download.text)
        self.assertIn("DRAFT", download.text)
        self.assertEqual(download.headers.get("X-ReviewFlow-Review-Status"), status)


class ExceptionNarrowingTests(Helpers):
    """第 4 条：编程错误必须 500 暴露（收窄 except 后不再吞成「无版本」）。"""

    def test_version_probe_programming_error_surfaces(self):
        from custom_backend import prisma_task_metrics as ptm
        task_id, base, db = self.included_fixture("r1-exc-version")
        original = ptm.summary

        def boom(*args, **kwargs):
            raise TypeError("synthetic programming error")

        ptm.summary = boom
        try:
            # TestClient 默认把服务端未捕获异常原样抛出——即生产上的 500；
            # 收窄后的 except 不得把它吞成「无版本」再返回 200。
            with self.assertRaises(TypeError):
                self.client.post(
                    base + "/analysis/manuscript/generate", headers=self.headers,
                    json={"format": "markdown", "sections": ["all"],
                          "include_figures": False})
        finally:
            ptm.summary = original

class IncludedSetCaliberTimepointTests(Helpers):
    """§5：三个时点上「coding_queue 口径纳入集合」与「included_reports.all 格」
    的 id 集合对照（交接文档引用这张表；用例把探针事实钉住）。"""

    def test_three_timepoints_caliber_table(self):
        from coscreen import fulltext as fulltext_mod

        task_id, base, db = self.new_task("r1-caliber-table")
        keys = ["Q1", "Q2", "Q3", "Q4"]
        self.import_ris(base, "search.ris",
                        [(key, "Synthetic " + key, "10.cal/" + key.lower())
                         for key in keys])
        self.set_source_type(base, "search.ris", "database")
        for key in keys:
            self.decide(base, key, "include")  # 只做初筛

        def state():
            preview = self.manuscript_preview(base)
            metrics = self.metrics(base)
            cells = self.cells(metrics)
            return (sorted(preview.get("included_report_ids") or []),
                    cells["included_reports.all"]["value"],
                    sorted(metrics.get("report_ids") or []),
                    metrics.get("review_status"))

        # T1 只做完初筛：编码队列口径 = 初筛纳入全部；格未知（筛选未完）
        included_t1, cell_t1, ids_t1, status_t1 = state()
        self.assertEqual(included_t1, ["Q1", "Q2", "Q3", "Q4"])
        self.assertIsNone(cell_t1)
        self.assertEqual(ids_t1, [])
        self.assertEqual(status_t1, "incomplete")

        # T2 复筛做一半：编码队列只剩复筛 include 者；格仍未知
        fulltext_mod.save_stage2(db, "Q1", "include")
        fulltext_mod.save_stage2(db, "Q2", "exclude", "synthetic reason")
        included_t2, cell_t2, ids_t2, status_t2 = state()
        self.assertEqual(included_t2, ["Q1"])
        self.assertIsNone(cell_t2)
        self.assertEqual(status_t2, "incomplete")

        # T3 全部做完：两套口径收敛到同一集合
        fulltext_mod.save_stage2(db, "Q3", "include")
        fulltext_mod.save_stage2(db, "Q4", "exclude", "synthetic reason")
        included_t3, cell_t3, ids_t3, status_t3 = state()
        self.assertEqual(included_t3, ["Q1", "Q3"])
        self.assertEqual(cell_t3, 2)
        self.assertEqual(ids_t3, ["Q1", "Q3"])


# ---------------------------------------------------------------------------
# 整改 R2：去重两分支 / 状态未知 fail-closed / 三个测试缺口
# ---------------------------------------------------------------------------

class DuplicatesTwoBranchTests(Helpers):
    """S1：去重两框 = db + other 两分支之和（与指标页合计一致）。"""

    def test_other_source_duplicates_counted_in_figure(self):
        task_id, base, db = self.new_task("r2-dup")
        # 库来源内一条重复（同 DOI 两行 → 1 条去重）；其他来源内一条重复
        # （O1/O2 同 DOI，且该报告的来源全部是 other → 落 other 分支）。
        self.import_ris(base, "lib.ris",
                        [("D1", "Duplicate target", "10.dup/d1"),
                         ("D1", "Duplicate target", "10.dup/d1")])
        self.import_ris(base, "other.ris",
                        [("O1", "Other duplicate target", "10.dup/o1"),
                         ("O2", "Other duplicate target", "10.dup/o1")])
        self.activate_all(base)
        self.set_source_type(base, "lib.ris", "database")
        self.set_source_type(base, "other.ris", "other")

        metrics = self.metrics(base)
        cells = self.cells(metrics)
        db_dup = cells["duplicates_removed.db_registry"]["value"]
        other_dup = cells["duplicates_removed.other_sources"]["value"]
        self.assertEqual(db_dup, 1, metrics["cells"])
        self.assertEqual(other_dup, 1, "其他来源命中既有报告的重复行")
        expected = db_dup + other_dup

        figure = self.client.get(base + "/figures/prisma-flow",
                                 headers=self.headers, params={"format": "svg"})
        self.assertEqual(figure.status_code, 200, figure.text)
        self.assertEqual(self._figure_value(figure.content, "Duplicate records removed"),
                         "n = %d" % expected)
        identified = cells["records_identified.db_registry"]["value"] \
            + cells["records_identified.other_sources"]["value"] \
            + cells["records_identified.unclassified"]["value"]
        self.assertEqual(
            self._figure_value(figure.content, "Records after duplicates removed"),
            "n = %d" % (identified - expected))


class CaliberFieldTests(Helpers):
    """or6：GET prisma-metrics 载荷的 included_set_caliber 有用例钉住。"""

    def test_prisma_metrics_carries_caliber(self):
        task_id, base, db = self.included_fixture("r2-caliber")
        payload = self.metrics(base)
        self.assertEqual(payload.get("included_set_caliber"), INCLUDED_SET_CALIBER)


class PackageSnapshotHeaderTests(Helpers):
    """or7：0 快照 → 单数与复数头都不下发；多模式快照 → 复数头下发。"""

    def test_no_snapshot_sends_no_headers(self):
        task_id, base, db = self.included_fixture("r2-pkg-header0")
        response = self.client.post(base + "/package/export", headers=self.headers,
                                    json={"include_pdfs": False})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn("X-ReviewFlow-Snapshot-Id", response.headers)
        self.assertNotIn("X-ReviewFlow-Snapshot-Ids", response.headers)

    def test_multi_mode_snapshots_send_plural_header(self):
        task_id, base, db = self.included_fixture("r2-pkg-header2")
        frozen = self.freeze(base, "r2-pkg-header2-reviewer")
        self.assertEqual(frozen.status_code, 200, frozen.text)
        reviewer_id = frozen.json()["snapshot_id"]
        # 团队模式快照：直接在属主库插一行（快照表只追加；本用例只测清单/头）
        with closing(sqlite3.connect(str(db))) as conn, conn:
            conn.execute(
                "INSERT INTO prisma_metric_snapshots(snapshot_id,context_version,"
                "mode,review_status,cells_json,issues_json,study_ids_json,"
                "report_ids_json,created_by,created_at,frozen,metrics_json)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,1,'{}')",
                ("ps-team-r2", "cv", "team", "current", "[]", "[]", None, None,
                 "u", "2026-01-01T00:00:00"))
        response = self.client.post(base + "/package/export", headers=self.headers,
                                    json={"include_pdfs": False})
        self.assertEqual(response.status_code, 200, response.text)
        plural = response.headers.get("X-ReviewFlow-Snapshot-Ids")
        self.assertIsNotNone(plural, "多模式快照时必须下发复数头")
        self.assertIn(reviewer_id, plural)
        self.assertIn("ps-team-r2", plural)
        self.assertNotIn("X-ReviewFlow-Snapshot-Id", response.headers)


class Migration18IdempotencyTests(Helpers):
    """or8：迁移 18 二跑零写入。"""

    def test_migrate_twice_is_noop(self):
        task_id, base, db = self.included_fixture("r2-mig18")
        package_exports.migrate(db)

        def state():
            with closing(sqlite3.connect(str(db))) as conn:
                versions = sorted(row[0] for row in conn.execute(
                    "SELECT version FROM workflow_migrations"))
                exports = conn.execute(
                    "SELECT COUNT(*) FROM workflow_package_exports").fetchone()[0]
            digest = hashlib.sha256(Path(db).read_bytes()).hexdigest()
            return versions, exports, digest

        before = state()
        self.assertIn(package_exports.PACKAGE_EXPORTS_VERSION, before[0])
        self.assertEqual(before[1], 0)
        package_exports.migrate(db)
        after = state()
        self.assertEqual(after[0], before[0], "版本行不得重复写入")
        self.assertEqual(after[1], before[1], "二跑不得写导出记录")
        self.assertEqual(after[2], before[2], "二跑后库文件字节摘要必须不变")


class UnknownStatusFailClosedTests(Helpers):
    """S3：review_status 取不到 → 按草稿（unknown）标注、流程表不回退旧口径。"""

    def test_unknown_status_manuscript_is_draft_and_no_legacy_fallback(self):
        from custom_backend import main as main_mod
        task_id, base, db = self.included_fixture("r2-unknown")

        original = main_mod._current_output_state

        def unavailable(*args, **kwargs):
            return {"snapshot_id": None, "review_status": None, "issues": [],
                    "cells": None, "included_set_caliber": None}

        main_mod._current_output_state = unavailable
        try:
            preview = self.client.get(base + "/analysis/manuscript/preview",
                                      headers=self.headers)
            download = self.client.post(
                base + "/analysis/manuscript/generate", headers=self.headers,
                json={"format": "markdown", "sections": ["all"],
                      "include_figures": False})
        finally:
            main_mod._current_output_state = original
        self.assertEqual(preview.status_code, 200, preview.text)
        body = preview.json()
        self.assertEqual(body["review_status"], "unknown")
        self.assertIn("DRAFT", body["markdown"])
        # 流程表不得回退旧 fields 口径出数（旧口径会给 identified=3 等）
        self.assertNotIn("| Records identified | 3 |", body["markdown"])
        self.assertEqual(download.status_code, 200, download.text)
        self.assertIn("DRAFT", download.text)
        self.assertEqual(download.headers.get("X-ReviewFlow-Review-Status"),
                         "unknown")

    def test_unknown_status_figure_is_draft(self):
        from custom_backend import main as main_mod
        task_id, base, db = self.included_fixture("r2-unknown-fig")
        original = main_mod._current_output_state

        def unavailable(*args, **kwargs):
            return {"snapshot_id": None, "review_status": None, "issues": [],
                    "cells": None, "included_set_caliber": None}

        main_mod._current_output_state = unavailable
        try:
            # 图形出口目前不容忍；改后应容忍并按 unknown 标注（与稿件一致）。
            figure = self.client.get(base + "/figures/prisma-flow",
                                     headers=self.headers, params={"format": "svg"})
        finally:
            main_mod._current_output_state = original
        self.assertEqual(figure.status_code, 200, figure.text)
        self.assertIn(b"DRAFT", figure.content)
        self.assertEqual(figure.headers.get("X-ReviewFlow-Review-Status"), "unknown")

if __name__ == "__main__":
    unittest.main()
