# -*- coding: utf-8 -*-
"""IRL-1 B4b-2｜四个跨阶段组合（DESIGN §10.5 用例名，验收矩阵「跨阶段组合
与计数基准」）。全部走真实 HTTP 接口（TestClient）；团队场景按派单要求
在本文件的**每个测试类**上设 ``REVIEWFLOW_MODE=server``（类作用域
``setUpClass`` 里 ``mock.patch.dict``，``tearDownClass`` 自动恢复；不在
模块级赋值——复审 R1 的 M-3：模块级 env 污染同进程后续套件）。

  test_i02_i04_l01_order_independent
      I02×I04×L01：同 DOI 的学位论文与期刊颠倒顺序、再合批；人工确认分别
      保留；全文纳入同一研究；两个报告 ID 各自可经来源追溯；统计结果与
      顺序无关（两种上传顺序的 cells 逐格相同）。
  test_c02_c03_p02_keep_other_source_and_manual_fields
      C02×C03×P02：同一报告从两库导入，补过人工字段后撤回一份错批 RIS；
      另一数据库的贡献与人工字段保留；流程图只按实际处置调整（裁定 D1-83：
      该处置的来源行直接离开识别数、去重各减一）。默认路径（不传
      ``report_resolutions``）另有一条变体。
  test_c04_c05_c06_stale_preview_then_replay
      C04×C05×C06（团队）：历史误并按 occurrence 拆出（C05），已有筛选
      工作在预览里如实列依赖（C04）；成员预览后**改写自己的决定**（同一键
      include→exclude，B4a R2 起对决定值内容敏感）→ 提交拒绝旧预览
      （stale_preview），重取版本后同一幂等键重放同一回执、新报告
      只生成一次（C06）；操作历史完整。
  test_s01_s02_p06_unresolved_blocks_final
      S01×S02×P06（团队）：两个筛选员按顺序补齐；初筛排除 / 拟获取未
      获取 / 已获取待评估 / 全文排除并存；未完时不能确认最终图表（冻结
      被拒、纳入格 null），完整后确认的零可核查、冻结成功。

断言写数字与 id 集合；关键步骤之间重取 ``context_version``。
运行：``pytest build/tests/test_irl_cross_stage.py -q``（REVIEWFLOW_MODE=server
由本模块自设）。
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
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_b4b2_cross_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend import main as main_mod  # noqa: E402

from _irl_b4b2_common import Base, ris  # noqa: E402

MERGED_TITLE = "Dual venue merged synthetic report"
SHARED_DOI = "10.b4b2/cross"


def _combo1_files():
    """组合 1 的两份上传（同 DOI 的期刊 + 学位论文），供重试幂等复用。"""
    return [
        ("journal.ris", ris("JOUR", MERGED_TITLE, "J1", doi=SHARED_DOI)),
        ("thesis.ris", ris("THES", MERGED_TITLE, "T1", doi=SHARED_DOI,
                           journal="University Theses Repository")),
    ]


def tearDownModule():
    _FIXTURE.cleanup()


class CrossStageBase(Base):
    """组合用例的共用辅助（批量上传 / 身份候选 / 团队阶段门）。

    ``REVIEWFLOW_MODE=server`` 用**类作用域**的 ``mock.patch.dict`` 设置：
    ``setUpClass`` 进入、``tearDownClass`` 退出（复用
    ``test_216_owner_auto_prepare.py`` 的既有写法）。模块级赋值会让服务器
    模式漏给同进程里后收集的套件（复审 R1 的 M-3）。
    """

    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(
            mock.patch.dict(os.environ, {"REVIEWFLOW_MODE": "server"}))
        super().setUpClass()

    def upload_batch(self, base: str, files) -> dict:
        response = self.client.post(
            base + "/import-batch", headers=self.headers,
            files=[("files", (name, payload, "text/plain"))
                   for name, payload in files])
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def candidates(self, base: str, batch_id: str) -> list[dict]:
        response = self.client.get(
            f"{base}/import-batches/{batch_id}/candidates?view=all",
            headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["candidates"]

    def decide_candidate(self, base: str, batch_id: str, candidate_id: str,
                         status: str):
        version = self.client.get(base + "/workflow-settings",
                                  headers=self.headers).json()["version"]
        return self.client.post(
            f"{base}/import-batches/{batch_id}/candidates/{candidate_id}",
            headers=self.headers,
            json={"status": status, "expected_policy_version": version})

    def activate(self, base: str, batch_id: str):
        version = self.client.get(base + "/workflow-settings",
                                  headers=self.headers).json()["version"]
        response = self.client.post(
            f"{base}/import-batches/{batch_id}/activate",
            headers=self.headers, json={"expected_policy_version": version})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def cell_values(self, payload: dict) -> dict:
        return {cell["cell_id"]: cell["value"] for cell in payload["cells"]}

    def set_stages_paused(self, owner_db, paused: bool = True) -> None:
        mode = "paused" if paused else "all"
        stages = {stage: {"mode": mode, "source_ids": []}
                  for stage in ("screen", "fulltext", "coding")}
        with closing(sqlite3.connect(str(owner_db))) as conn, conn:
            conn.execute("UPDATE workflow_state SET stages_json=? WHERE singleton=1",
                         (json.dumps(stages),))

    def assert_preview_matches_actual(self, base: str, preview: dict,
                                      key: str) -> dict:
        """组合层双向对账：预览 ``metric_changes`` == 提交后实测逐格变化。

        与 ``test_irl_common_counts.py`` 的辅助同一口径（``null`` 明确失败；
        R2 落地后识别/去重会随撤回变化，届时改这里的期望数字而不是对账）。
        """
        announced = preview.get("metric_changes")
        self.assertNotIn(
            "metric_changes_unavailable",
            {issue["code"] for issue in preview.get("issues") or ()},
            "预览报告 metric_changes_unavailable（算不出来）——本组合场景应当算得出来")
        self.assertIsNotNone(
            announced, "预览 metric_changes 为 null——本组合场景应当算得出来")
        announced_pairs = {item["cell_id"]: (item["before"], item["after"])
                           for item in announced}
        self.assertEqual(len(announced_pairs), len(announced),
                         "预览重复宣布同一格: %s" % announced)
        before = self.cell_values(self.metrics(base))
        receipt = self.commit(base, preview, key)
        self.assertEqual(receipt.status_code, 200, receipt.text)
        after = self.cell_values(self.metrics(base))
        actual_pairs = {cell_id: (before.get(cell_id), after.get(cell_id))
                        for cell_id in set(before) | set(after)
                        if before.get(cell_id) != after.get(cell_id)}
        self.assertEqual(set(announced_pairs), set(actual_pairs),
                         "预览宣布的变化格集合必须等于提交后实际变化的格集合")
        for cell_id in actual_pairs:
            self.assertEqual(announced_pairs[cell_id], actual_pairs[cell_id],
                             cell_id)
        return receipt.json()


class Combo1OrderIndependentTests(CrossStageBase):
    """I02×I04×L01：同 DOI 的学位论文与期刊，顺序无关，合并归组可追溯。"""

    def _seed(self, base: str, *, mode: str):
        """同 DOI 的期刊 + 学位论文三种上传顺序之一；人工确认分别保留后
        恰好两份独立报告。``mode``: journal_first / thesis_first / batch。

        注：两份报告确认「分别保留」后，DOI 被两个有效报告持有——再导入
        同 DOI 的新行按 D1-2 属于歧义、必须人工裁决（不自动归并），故
        「合批」变体是把两行放同一个多文件批次上传，而不是第三次重传。
        """
        journal, thesis = _combo1_files()
        if mode == "batch":
            uploaded = self.upload_batch(base, [journal, thesis])
            batch_id = uploaded["batch_id"]
            self.set_source_type(base, "journal.ris", "database")
            self.set_source_type(base, "thesis.ris", "database")
        else:
            first, second = ((journal, thesis) if mode == "journal_first"
                             else (thesis, journal))
            uploaded = self.upload(base, first[0], first[1])
            self.assertEqual(uploaded["identity_summary"]["awaiting_identity_review_count"],
                             0, uploaded)
            self.set_source_type(base, first[0], "database")
            uploaded = self.upload(base, second[0], second[1])
            batch_id = uploaded["batch_id"]
            self.set_source_type(base, second[0], "database")
        # 异类型同 DOI → 新候选待核（I02）；确认「不同报告，分别保留」
        conflicts = [c for c in self.candidates(base, batch_id)
                     if c["kind"] == "identity_conflict"]
        self.assertGreaterEqual(len(conflicts), 1, conflicts)
        for candidate in conflicts:
            decided = self.decide_candidate(base, batch_id, candidate["id"],
                                            "not_duplicate")
            self.assertEqual(decided.status_code, 200, decided.text)
        self.activate(base, batch_id)
        keys = self.article_keys(base)
        self.assertEqual(len(keys), 2, keys)
        return sorted(keys)

    def _screen_and_group(self, base: str, keys):
        for key in keys:
            self.decide(base, key, "include")
        for key in keys:
            self.decide(base, key, "include", "stage2")
        version = self.context_version(base)
        self.assertIsNotNone(version)
        return self.link_study(base, "Dual venue study", list(keys),
                               "cs1-link-" + uuid.uuid4().hex[:4])

    def test_i02_i04_l01_order_independent(self):
        variants = {}
        for mode in ("journal_first", "thesis_first", "batch"):
            _, base, db = self.new_task("cs1-" + mode)
            keys = self._seed(base, mode=mode)
            study = self._screen_and_group(base, keys)
            variants[mode] = (base, db, keys, study)
        # I02/I04：三种顺序（含颠倒与合批）都收敛到两份独立报告 {J1, T1}
        keys_a = variants["journal_first"][2]
        keys_b = variants["thesis_first"][2]
        self.assertEqual(keys_a, ["J1", "T1"], keys_a)
        self.assertEqual(keys_b, ["J1", "T1"], keys_b)
        payloads = {}
        for mode, (base, db, keys, study) in variants.items():
            payloads[mode] = self.metrics(base)
        # 统计结果与顺序无关：cells 逐格相同（数字比较）
        values = {mode: self.cell_values(payload) for mode, payload in payloads.items()}
        self.assertEqual(values["journal_first"], values["thesis_first"],
                         "颠倒上传顺序不得改变统计结果")
        self.assertEqual(values["journal_first"], values["batch"],
                         "单独上传与合批不得改变统计结果")
        cells = self.cells(payloads["journal_first"])
        self.assertEqual(cells["records_identified.db_registry"]["value"], 2)
        self.assertEqual(cells["records_identified.unclassified"]["value"], 0)
        self.assertEqual(cells["records_screened.db_registry"]["value"], 2)
        self.assertEqual(cells["reports_sought.db_registry"]["value"], 2)
        self.assertEqual(cells["reports_assessed.db_registry"]["value"], 2)
        # L01 的数字本体：2 份纳入报告、1 项纳入研究（值与 id 集合）
        self.assertEqual(cells["included_reports.all"]["value"], 2)
        self.assertEqual(cells["included_studies.all"]["value"], 1)
        # L01：两份报告纳入同一研究 → 2 纳入报告、1 研究（id 集合逐任务对账）
        for mode, (base, db, keys, study) in variants.items():
            self.assertEqual(self.cell_ids(base, "included_reports.all"),
                             {"J1", "T1"})
            self.assertEqual(self.cell_ids(base, "included_studies.all"), {study})
            studies = self.studies(base)
            self.assertEqual(len(studies), 1)
            self.assertEqual({item["report_id"] for item in studies[0]["links"]},
                             {"J1", "T1"})
        # 两个报告 ID 各自可经来源追溯（每份报告都能对到自己的导入来源）
        for mode, (base, db, keys, study) in variants.items():
            rows = self.db_rows(
                db, "SELECT zotero_key,source_id FROM workflow_article_sources")
            traced = {}
            for row in rows:
                traced.setdefault(row["zotero_key"], set()).add(row["source_id"])
            for key in ("J1", "T1"):
                self.assertGreaterEqual(len(traced.get(key, ())), 1, traced)
            self.assertEqual(len({row["source_id"] for row in rows}), 2, rows)

    def test_retry_same_import_is_idempotent(self):
        """I04 的「原请求重试幂等」：同一文件原样再传一次，计数不变。

        （复审 R1 顺带项：组合 1 此前只有「顺序无关」，没有钉「原请求重试
        计数幂等」。重发的是**同一批字节**，按来源行幂等，不得复活或新增。）
        """
        _, base, db = self.new_task("cs1-retry")
        keys = self._seed(base, mode="journal_first")
        self._screen_and_group(base, keys)
        before_payload = self.metrics(base)
        before = self.cell_values(before_payload)
        before_certain = {cell["cell_id"]: cell["certain"]
                          for cell in before_payload["cells"]}
        # 原样重传两份文件（同一批字节 → 同一来源行）
        for name, payload in _combo1_files():
            again = self.client.post(
                base + "/import", headers=self.headers,
                files={"file": (name, payload, "text/plain")})
            self.assertEqual(again.status_code, 200, again.text)
            body = again.json()
            self.assertEqual(body["pending_records"], 0, body)
            self.assertEqual(body["awaiting_identity_review_count"], 0, body)
            self.assertEqual(body["identity_summary"]
                             ["awaiting_identity_review_count"], 0, body)
        after_payload = self.metrics(base)
        # 识别/去重/初筛/拟获取/评估/纳入逐格与 certain 不变
        self.assertEqual(self.cell_values(after_payload), before,
                         "重试同一请求不得改变任何计数")
        self.assertEqual(
            {cell["cell_id"]: cell["certain"] for cell in after_payload["cells"]},
            before_certain)
        # 报告集合不变（仍是 J1、T1 两份，归同一研究）
        self.assertEqual(self.cell_ids(base, "included_reports.all"),
                         {"J1", "T1"})
        self.assertEqual(len(self.article_keys(base)), 2)


class Combo2WithdrawKeepsSourceTests(CrossStageBase):
    """C02×C03×P02：两库同一报告 + 人工字段，撤一份错批后贡献保留。"""

    def test_c02_c03_p02_keep_other_source_and_manual_fields(self):
        """显式 ``retain_active`` 路径：用户自己选「保留」时的报告与字段留存。"""
        task_id, base, db = self._two_library_report("cs2")
        before, preview, report = self._preview_withdraw_b_library(
            base, db, report_resolution="retain_active")
        receipt = self.assert_preview_matches_actual(base, preview, "cs2-withdraw")
        # C04 口径：已有筛选与人工字段工作在预览里如实列出
        self.assertGreaterEqual(preview["counts"]["decisions"], 1, preview)
        self.assertEqual(receipt["counts"]["occurrences"], 1, receipt)
        self.assertEqual(receipt["counts"]["reports_retained"], 1, receipt)
        self._assert_report_and_work_kept(base, db, report)
        self._assert_only_withdrawal_cells_changed(base, before)

    def test_c02_c03_p02_default_path_keeps_report(self):
        """**默认路径**（不传 ``report_resolutions``）：产品自己判定仍有来源。

        复审 M-1：P02 的承诺是产品默认行为——撤回 B 库来源行、R1 在 A 库
        仍有有效来源时，不得要求调用方补 ``retain_active`` 才能保住报告。
        """
        task_id, base, db = self._two_library_report("cs2d")
        before, preview, report = self._preview_withdraw_b_library(
            base, db, report_resolution=None)
        self.assertNotIn(
            "report_resolution_required",
            {issue["code"] for issue in preview["issues"]},
            "默认路径下另一库仍有有效来源，不得要求报告处置")
        receipt = self.assert_preview_matches_actual(
            base, preview, "cs2d-withdraw")
        self.assertEqual(receipt["counts"]["occurrences"], 1, receipt)
        self.assertEqual(receipt["counts"]["reports_retained"], 1, receipt)
        self.assertEqual(receipt["counts"]["reports_archived"], 0, receipt)
        self._assert_report_and_work_kept(base, db, report)
        self._assert_only_withdrawal_cells_changed(base, before)

    # -- 共用造数与断言 ---------------------------------------------------
    def _two_library_report(self, name: str):
        """两库同 DOI 的同一报告 + 人工编码值（C02×C03 夹具）。"""
        task_id, base, db = self.new_task(name)
        self.upload(base, "lib-a.ris", ris("JOUR", "Cross library coded report",
                                           "C1", doi="10.b4b2/c2"))
        self.upload(base, "lib-b.ris", ris("JOUR", "Cross library coded report",
                                           "C2", doi="10.b4b2/c2"))
        self.set_source_type(base, "lib-a.ris", "database")
        self.set_source_type(base, "lib-b.ris", "database")
        keys = sorted(self.article_keys(base))
        self.assertEqual(len(keys), 1, keys)
        report = keys[0]
        self.decide(base, report, "include")
        # C03：来源参与字段填充后，人工修订一个字段（编码值）
        with closing(sqlite3.connect(str(db))) as conn, conn:
            conn.execute(
                "INSERT INTO coding_dimensions(name,dtype,options_json,multi_select,"
                "unit,description,section,position,created_at) "
                "VALUES('Region','text','[]',0,'','','',1,'t')")
            conn.execute(
                "INSERT INTO coding_values(dimension_id,zotero_key,value,updated_at) "
                "VALUES(1,?,'manual region','t')", (report,))
        return task_id, base, db

    def _preview_withdraw_b_library(self, base: str, db, *,
                                    report_resolution: str | None):
        """撤回 B 库那条来源行；``report_resolution=None`` = 产品默认路径。"""
        report = sorted(self.article_keys(base))[0]
        before = self.metrics(base)
        version = self.context_version(base)
        self.assertIsNotNone(version)
        file_b = next(item for item in self.files(base)
                      if item["filename"] == "lib-b.ris")
        target = next(row["occurrence_id"] for row in self.all_occurrences(base)
                      if row["file_id"] == file_b["file_id"])
        options = {"count_disposition": "import_error_outside_scope"}
        if report_resolution is not None:
            options["report_resolutions"] = [
                {"report_id": report, "action": report_resolution,
                 "basis": "库 A 仍是同一报告的有效来源"}]
        body = self.preview(base, {
            "kind": "withdraw", "scope": {"occurrence_ids": [target]},
            "options": options})
        self.assertEqual(body.status_code, 200, body.text)
        preview = body.json()
        self.assertTrue(preview["can_commit"], preview)
        return before, preview, report

    def _assert_report_and_work_kept(self, base: str, db, report: str) -> None:
        """C02：另一数据库的贡献与报告保留；C03：人工字段保留。"""
        self.assertIn(report, self.article_keys(base))
        rows = self.db_rows(db, "SELECT source_id FROM workflow_article_sources "
                                "WHERE zotero_key=?", (report,))
        source_a = self.source_id_of(base, "lib-a.ris")
        source_b = self.source_id_of(base, "lib-b.ris")
        self.assertEqual({row["source_id"] for row in rows} - {source_b},
                         {source_a}, rows)
        coding = self.db_rows(db, "SELECT value FROM coding_values WHERE zotero_key=?",
                              (report,))
        self.assertEqual(coding[0]["value"], "manual region")
        decisions = self.db_rows(db, "SELECT decision FROM decisions WHERE zotero_key=?",
                                 (report,))
        self.assertEqual(decisions[0]["decision"], "include")
        self.assertEqual(self.catalogue(base)[report]["lifecycle_state"], "live")

    def _assert_only_withdrawal_cells_changed(self, base: str,
                                              before: dict) -> None:
        """P02 + D1-83：撤一条 ``import_error_outside_scope`` 来源行后，流程图
        只动这四个格——识别 db 与去重各减一（该处置的行直接离开识别数，
        不参与减法，B4a 整改 R2 / 裁定 D1-83）、撤回去向两格各 +1。"""
        before_cells = self.cell_values(before)
        after_cells = self.cell_values(self.metrics(base))
        self.assertEqual(after_cells["records_removed_before_screening."
                                     "import_error_outside_scope"], 1)
        self.assertEqual(after_cells["records_withdrawn.total"], 1)
        self.assertEqual(after_cells["records_identified.db_registry"],
                         before_cells["records_identified.db_registry"] - 1)
        self.assertEqual(after_cells["duplicates_removed.db_registry"],
                         before_cells["duplicates_removed.db_registry"] - 1)
        # 初筛面不变（撤的是未进筛的重复行）
        self.assertEqual(after_cells["records_screened.db_registry"],
                         before_cells["records_screened.db_registry"])
        removed = self.cells(self.metrics(base))[
            "records_removed_before_screening.import_error_outside_scope"]
        self.assertIs(removed["subtracted_from_identified"], False, removed)
        changed = {cell_id for cell_id in after_cells
                   if after_cells[cell_id] != before_cells.get(cell_id)}
        self.assertEqual(changed, {
            "records_identified.db_registry",
            "duplicates_removed.db_registry",
            "records_removed_before_screening.import_error_outside_scope",
            "records_withdrawn.total"}, changed)


class Combo3SplitStaleReplayTests(CrossStageBase):
    """C04×C05×C06（团队）：拆分误并、成员并发写入、陈旧预览与幂等重放。"""

    def test_c04_c05_c06_stale_preview_then_replay(self):
        team = self.team_task("cs3", reports=())
        base = team["base"]
        owner_db = team["owner_db"]
        # 历史误并夹具：两个文件同一报告（同 DOI 同载体 → 自动并成一份）
        self.upload(base, "merged-1.ris",
                    ris("JOUR", MERGED_TITLE, "M1", doi=SHARED_DOI))
        second = self.upload(base, "merged-2.ris",
                             ris("JOUR", MERGED_TITLE, "M2", doi=SHARED_DOI))
        self.assertEqual(second["identity_summary"]["confirmed_duplicate_count"], 1,
                         second)
        self.set_source_type(base, "merged-1.ris", "database")
        self.set_source_type(base, "merged-2.ris", "database")
        # 一份独立报告（成员并发写入用的未决键；键控写按注册库找键）
        solo = self.upload(base, "solo.ris",
                           ris("JOUR", "Solo probe synthetic report", "S1",
                               doi="10.b4b2/s1"))
        self.set_source_type(base, "solo.ris", "database")
        report = sorted(self.article_keys(base))[0]
        # C04：已有筛选工作（成员写入；键控写按注册库找键）→ 拆分预览必须
        # 如实列出依赖；属主侧另有编码值（人工字段）也进依赖清单
        saved = self.client.post(
            base + "/decisions",
            json={"zotero_key": report, "decision": "include", "reason": "",
                  "notes": "", "tags": None},
            headers=team["member_headers"])
        self.assertEqual(saved.status_code, 200, saved.text)
        with closing(sqlite3.connect(str(owner_db))) as conn, conn:
            conn.execute(
                "INSERT INTO coding_dimensions(name,dtype,options_json,"
                "multi_select,unit,description,section,position,created_at) "
                "VALUES('Split guard','text','[]',0,'','','',1,'t')")
            conn.execute(
                "INSERT INTO coding_values(dimension_id,zotero_key,value,"
                "updated_at) VALUES(1,?,'manual check','t')", (report,))
        occurrences = [row for row in self.all_occurrences(base)
                       if row.get("title") == MERGED_TITLE]
        self.assertEqual(len(occurrences), 2, occurrences)
        file2 = next(item for item in self.files(base)
                     if item["filename"] == "merged-2.ris")
        occ2 = next(row["occurrence_id"] for row in occurrences
                    if row["file_id"] == file2["file_id"])
        command = {"kind": "split_report", "scope": {"report_id": report},
                   "options": {"occurrence_ids": [occ2]}}
        body = self.preview(base, command)
        self.assertEqual(body.status_code, 200, body.text)
        preview = body.json()
        self.assertTrue(preview["can_commit"], preview)
        # C04 依赖清单按属主库计：编码值（人工字段）入清单；成员票在成员库，
        # 但它抬高 context_version——下面的旧预览提交就是被它拒绝的。
        # 预览与回执同一口径：``coding_values`` 是实际迁到新报告的数（这里
        # 为 0——该值留在原报告待复核），涉及数在 ``coding_values_affected``。
        self.assertEqual(preview["counts"]["coding_values"], 0, preview)
        self.assertGreaterEqual(preview["counts"]["coding_values_affected"], 1, preview)
        self.assertIn("coding_value", {item["object_kind"] for item in preview["effects"]},
                      preview)
        stale_key = "cs3-split-stale"
        version_before = self.context_version(base)
        # C06（整改续作恢复的触发方式）：成员在预览后**改写自己的决定**
        # （同一键 include → exclude）。B4a R2 的摘要对决定值内容敏感，改写
        # 也会抬高 context_version → 旧预览提交必须被拒。这正是 D-1 的
        # 修复面（复审者实测过修前 4/4 轮全部 200 接受）。
        saved2 = self.client.post(
            base + "/decisions",
            json={"zotero_key": report, "decision": "exclude",
                  "exclusion_reason": "member flipped after preview",
                  "notes": "", "tags": None},
            headers=team["member_headers"])
        self.assertEqual(saved2.status_code, 200, saved2.text)
        version_after = self.context_version(base)
        self.assertIsNotNone(version_after)
        self.assertNotEqual(version_before, version_after,
                            "成员改写已决定键后 context_version 必须变（D-1 修复）")
        rejected = self.commit(base, preview, stale_key)
        self.assertEqual(rejected.status_code, 409, rejected.text)
        self.assertEqual(rejected.json()["detail"]["code"], "stale_preview")
        # 旧预览被拒 = 库里没有任何更正发生（误并报告仍是两份 occurrence）
        self.assertEqual(
            len([row for row in self.all_occurrences(base)
                 if row.get("title") == MERGED_TITLE]), 2)
        self.assertEqual(self.client.get(
            base + "/review-corrections/operations",
            headers=self.headers).json()["items"], [])
        # 核对归属后重新预览：occurrence 仍指原报告；重放同一幂等键
        body = self.preview(base, command)
        preview = body.json()
        self.assertTrue(preview["can_commit"], preview)
        self.assertEqual(preview["counts"]["occurrences"], 1, preview)
        receipt = self.assert_preview_matches_actual(base, preview, stale_key)
        created = receipt["created_report_ids"]
        self.assertEqual(len(created), 1, receipt)
        # 同键重放：同一回执、新报告只生成一次
        replay = self.commit(base, preview, stale_key)
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertEqual(replay.json()["operation_id"], receipt["operation_id"])
        keys = self.article_keys(base)
        # 误并原报告仍在、拆出新报告、外加独立报告 S1
        self.assertEqual(len(keys), 3, keys)
        self.assertIn(created[0], keys)
        self.assertIn("M1", keys)
        self.assertIn("S1", keys)
        # 历史记录完整：操作列表里有这次拆分，occurrence 已改指新报告
        operations = self.client.get(base + "/review-corrections/operations",
                                     headers=self.headers).json()["items"]
        splits = [item for item in operations
                  if item["kind"] == "split_report"
                  and item["operation_id"] == receipt["operation_id"]]
        self.assertEqual(len(splits), 1, operations)
        rows = [row for row in self.all_occurrences(base)
                if row.get("title") == MERGED_TITLE
                and row["file_id"] == file2["file_id"]]
        self.assertEqual(rows[0]["report_id"], created[0], rows)
        events = self.db_rows(owner_db,
                              "SELECT action FROM workflow_import_identity_events "
                              "WHERE action LIKE 'correction%'")
        actions = {row["action"] for row in events}
        self.assertIn("correction_split_report", actions)


class Combo4TeamUnresolvedBlocksFinalTests(CrossStageBase):
    """S01×S02×P06（团队）：四态并存、两筛选员按顺序补齐、未完不能确认。

    阶段门时序：legacy 决定（初筛/全文排除）要在阶段活动时写；B3b 报告
    状态命令（检索）与冻结在团队任务里要求裁决权 + 独立阶段全暂停；
    补齐 B/C 的全文决定再短暂恢复阶段。三次暂停/恢复都用产品同一开关。
    """

    def _vote(self, base: str, headers: dict, key: str, decision: str,
              stage: str = "screen", reason: str = ""):
        route = "/decisions" if stage == "screen" else "/stage2/decisions"
        version = self.client.get(base + "/workflow-settings",
                                  headers=headers).json()["version"]
        body = {"zotero_key": key, "decision": decision, "reason": reason,
                "notes": "", "tags": None}
        if stage != "screen":
            body = {"zotero_key": key, "decision": decision,
                    "exclusion_reason": reason, "notes": "", "tags": None}
        response = self.client.post(base + route, json=body, headers=headers)
        self.assertEqual(response.status_code, 200, response.text)

    def test_s01_s02_p06_unresolved_blocks_final(self):
        team = self.team_task("cs4", reports=("A", "B", "C", "D"))
        base = team["base"]
        owner_db = team["owner_db"]
        owner = self.headers
        member = team["member_headers"]
        # S01 四态的初筛 + S02：两个筛选员先后给出一致意见
        for key, decision in (("A", "exclude"), ("B", "include"),
                              ("C", "include"), ("D", "include")):
            self._vote(base, owner, key, decision)
        for key, decision in (("A", "exclude"), ("B", "include"),
                              ("C", "include"), ("D", "include")):
            self._vote(base, member, key, decision)
        # D 全文排除（两票一致；仍在阶段活动期）
        for headers in (owner, member):
            self._vote(base, headers, "D", "exclude", "fulltext",
                       reason="wrong population")
        # 暂停独立阶段 → B3b 检索命令可提交（裁决权 + 全暂停）
        self.set_stages_paused(owner_db, paused=True)
        self.set_retrieval(base, "B", "not_retrieved", "cs4-retr-b")
        self.set_retrieval(base, "C", "retrieved", "cs4-retr-c")
        self.set_retrieval(base, "D", "retrieved", "cs4-retr-d")
        payload = self.metrics(base, mode="team")
        cells = self.cells(payload)
        # S01：四种状态各有对应格；未决为 null、待评估不伪零
        self.assertEqual(cells["records_excluded_screening.db_registry"]["value"], 1)
        self.assertEqual(cells["reports_sought.db_registry"]["value"], 3)
        self.assertEqual(cells["reports_not_retrieved.db_registry"]["value"], 1)
        self.assertEqual(cells["reports_excluded_fulltext.db_registry"]["value"], 1)
        self.assertEqual(cells["reports_assessed.db_registry"]["value"], 1)
        # P06：B（未获取）、C（待评估）未完 → 纳入格 null，冻结被拒
        self.assertIsNone(cells["included_reports.all"]["value"])
        self.assertEqual(payload["review_status"], "incomplete", payload["pending"])
        frozen = self.client.post(
            base + "/prisma-metrics/snapshots",
            headers={**owner, "Idempotency-Key": "cs4-freeze-early"},
            json={"context_version": self.context_version(base),
                  "mode": "team", "manual_cells": []})
        self.assertEqual(frozen.status_code, 409, frozen.text)
        self.assertEqual(frozen.json()["detail"]["code"], "snapshot_requires_review")
        # 按顺序补齐：B 按协议排除（确实无法取得），C 纳入 → 恢复阶段写票
        self.set_stages_paused(owner_db, paused=False)
        for key, decision, reason in (("B", "exclude", "not retrievable"),
                                      ("C", "include", "")):
            for headers in (owner, member):
                self._vote(base, headers, key, decision, "fulltext", reason=reason)
        self.set_stages_paused(owner_db, paused=True)
        # 完整后：1 纳入报告（C）；确认的零可核查（certain 的 0）
        payload = self.metrics(base, mode="team")
        cells = self.cells(payload)
        self.assertEqual(cells["included_reports.all"]["value"], 1)
        self.assertEqual(self.cell_ids(base, "included_reports.all"), {"C"})
        self.assertEqual(cells["reports_sought.other_sources"]["value"], 0)
        self.assertTrue(cells["reports_sought.other_sources"]["certain"])
        self.assertEqual(cells["reports_excluded_fulltext.other_sources"]["value"], 0)
        self.assertEqual(cells["records_excluded_screening.other_sources"]["value"], 0)
        self.assertTrue(cells["records_excluded_screening.other_sources"]["certain"])
        self.assertEqual(cells["records_identified.unclassified"]["value"], 0)
        # 归组（团队 B3 命令：裁决权 + 全暂停）→ 纳入研究 1
        study_c = self.link_study(base, "Team included study", ["C"], "cs4-link")
        self.assertEqual(self.cell_ids(base, "included_studies.all"), {study_c})
        payload = self.metrics(base, mode="team")
        self.assertEqual(payload["review_status"], "requires_review",
                         "未冻结前不得自称 current")
        frozen = self.client.post(
            base + "/prisma-metrics/snapshots",
            headers={**owner, "Idempotency-Key": "cs4-freeze-final"},
            json={"context_version": self.context_version(base),
                  "mode": "team", "manual_cells": []})
        self.assertEqual(frozen.status_code, 200, frozen.text)
        self.assertEqual(frozen.json()["review_status"], "current")
        cells_frozen = self.cells(frozen.json())
        self.assertEqual(cells_frozen["included_reports.all"]["value"], 1)
        self.assertEqual(cells_frozen["reports_excluded_fulltext.db_registry"]["value"], 2)
        self.assertEqual(self.cell_ids(base, "reports_excluded_fulltext.db_registry"),
                         {"B", "D"})


if __name__ == "__main__":
    unittest.main()
