# -*- coding: utf-8 -*-
"""IRL-1 B4b-2｜共同计数基准：一份夹具、四次输出，数字与 id 集合逐项对账。

夹具（B4b-2 任务书 §2.1 更正版）：数据库 A ``search-a.ris`` 3 行（R1 期刊
DOI d1、R2 学位论文 DOI d2、R3 期刊 DOI d3）；数据库 B ``search-b.ris``
2 行（R1、R3 各一条跨库重复来源行，同 DOI 同载体 → 自动确认重复）；其他
来源经 API 导入单行 RIS（R5）。``POST /sources`` 在产品里固定拒绝（来源
只能由导入创建），故「其他来源」按 B4a P03 的既有口径：导入后经
``PUT /sources/{id}`` 把来源类型设为 ``other``。

四次输出（同一夹具配方，各自独立任务实例）：
  1  原始基准 6 识别 / 2 去重 / 4 初筛 / 1 初筛排除 / 3 拟获取 /
     1 未获取 / 2 评估 / 0 全文排除 / 1 项研究（两份纳入报告）；
  2  给 R2 另建独立子研究——真实语义：未获取的报告不进纳入集合，它的
     研究不计入纳入研究；另演示「两篇已纳入报告分挂两项研究」= 2 报告
     2 研究的诚实达成；
  3  撤回 R1 在 B 库的那条来源行（``import_error_outside_scope``）：
     ``ThirdOutputTests`` 显式 retain_active（用户自己选保留），
     ``ThirdOutputDefaultPathTests`` **不传** ``report_resolutions``（P02
     的产品默认路径——产品自己判定 A 库仍有来源、不丢报告）。
     裁定 D1-83 之后：识别 6→5（db 5→4）、去重 2→1，去向格 +1 且
     ``subtracted_from_identified == false``；其余格与 id 集合不变；
  4  （D1-72）归档 R1（撤回 A/B 两库全部来源行 + ``archive_with_history``）
     → 纳入集合减一、研究仍在；再归档 R3 → 清零；每一步 ``cells`` 的
     变化与更正预览的 ``metric_changes`` **双向一致**（集合相等 + 逐键
     前后值相等，见 ``assert_changes_match_cells``）；归档报告仍能按 id
     读到（``lifecycle_state: "archived"``）；逐篇 restore 回到基准。

口径说明（与任务书期望的差异以实测为准、报告单列）：识别总数用三格之
和（B4a 报告 §13）；R2 拟获取、已记录为未获取——这份记录本身就让它处理
完毕，不需要全文决定（含 ``included_report`` 处置的报告不得经检索命令
改走未获取），故计数完整：纳入报告 2、纳入研究 1；任务从未冻结，状态为
``requires_review``，id 集合经格 items、``study_ids`` 与
``analysis/studies`` 对账。
运行：``pytest build/tests/test_irl_common_counts.py -q``。
"""
from __future__ import annotations

import copy
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_b4b2_counts_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend import main as main_mod  # noqa: E402

from _irl_b4b2_common import Base, ris  # noqa: E402

TITLE_R1 = "Common counts baseline report one"
TITLE_R2 = "Common counts baseline thesis"
TITLE_R3 = "Common counts baseline report three"
TITLE_R5 = "Common counts other source report"

#: 验收矩阵的基准数（三格之和凑识别总数；来源行 3 + 2 + 1 = 6）。
BASELINE = {
    "identified": 6, "identified_db": 5, "identified_other": 1,
    "duplicates": 2,
    "screened_db": 3, "screened_other": 1,
    "excluded_screening_db": 0, "excluded_screening_other": 1,
    "sought_db": 3, "sought_other": 0,
    "not_retrieved": 1,
    "assessed_db": 2, "assessed_other": 0,
    "excluded_fulltext_db": 0, "excluded_fulltext_other": 0,
}


def tearDownModule():
    _FIXTURE.cleanup()


class CommonCountsBase(Base):
    """共同计数基准的造数与对账辅助。"""

    def build_baseline(self, name: str):
        """任务书 §2.1 的基准步骤：导入 → 初筛 → 检索 → 全文 → 归组。"""
        task_id, base, db = self.new_task(name)
        self.upload(base, "search-a.ris", self.fixture_payload("search-a.ris"))
        self.upload(base, "search-b.ris", self.fixture_payload("search-b.ris"))
        self.set_source_type(base, "search-a.ris", "database")
        self.set_source_type(base, "search-b.ris", "database")
        # 其他来源：单行 RIS 经 API 导入（来源由导入创建，类型后设为 other）
        self.upload(base, "other-source.ris",
                    ris("JOUR", TITLE_R5, "R5", doi="10.b4b2/d5",
                        journal="Other Source Digest"))
        self.set_source_type(base, "other-source.ris", "other")
        # 初筛：R1、R2、R3 纳入，R5 排除
        for key in ("R1", "R2", "R3"):
            self.decide(base, key, "include")
        self.decide(base, "R5", "exclude")
        # 检索：R1/R3 取得，R2 未获取（未获取必须在纳入处置之前记录——
        # D1-13：included_report 的报告不得经检索命令改走）
        self.set_retrieval(base, "R1", "retrieved", "cc-retr-r1")
        self.set_retrieval(base, "R2", "not_retrieved", "cc-retr-r2",
                           evidence="publisher paywall")
        self.set_retrieval(base, "R3", "retrieved", "cc-retr-r3")
        # 全文：R1、R3 评估并纳入；R2 未获取、没有全文决定
        for key in ("R1", "R3"):
            self.decide(base, key, "include", "stage2")
            self.set_disposition(base, key, "included_report", "cc-dsp-" + key)
        # 研究：R1、R3 挂同一研究（D1-43：处置不自动挂研究）
        study_id = self.link_study(base, "Common study", ["R1", "R3"],
                                   "cc-link-s1")
        return task_id, base, db, study_id

    def assert_baseline_stable(self, base: str, payload: dict,
                               study_id: str | None = None, *,
                               identified_db: int | None = None,
                               duplicates: int | None = None):
        """四次输出里保持不变的格（数字 + id 集合 + 与旧 fields 对账）。

        ``identified_db`` / ``duplicates`` 供 D1-83 之后的输出三覆盖：撤回一条
        ``import_error_outside_scope`` 的来源行会让识别 db 与去重**都减一**
        （裁定 D1-83：该处置的行直接离开识别数，不参与减法），而其余格与 id
        集合不变。输出一/二/四用基准值（默认），输出三传覆盖值。
        """
        identified_db = (BASELINE["identified_db"] if identified_db is None
                         else identified_db)
        duplicates = (BASELINE["duplicates"] if duplicates is None
                      else duplicates)
        cells = self.cells(payload)
        self.assertEqual(cells["records_identified.db_registry"]["value"],
                         identified_db)
        self.assertEqual(cells["records_identified.other_sources"]["value"],
                         BASELINE["identified_other"])
        self.assertEqual(cells["records_identified.unclassified"]["value"], 0)
        self.assertEqual(
            cells["records_identified.db_registry"]["value"]
            + cells["records_identified.other_sources"]["value"]
            + cells["records_identified.unclassified"]["value"],
            identified_db + BASELINE["identified_other"])
        self.assertEqual(cells["duplicates_removed.db_registry"]["value"],
                         duplicates)
        self.assertEqual(cells["records_screened.db_registry"]["value"],
                         BASELINE["screened_db"])
        self.assertEqual(cells["records_screened.other_sources"]["value"],
                         BASELINE["screened_other"])
        self.assertEqual(cells["records_excluded_screening.db_registry"]["value"],
                         BASELINE["excluded_screening_db"])
        self.assertEqual(
            cells["records_excluded_screening.other_sources"]["value"],
            BASELINE["excluded_screening_other"])
        self.assertEqual(cells["reports_sought.db_registry"]["value"],
                         BASELINE["sought_db"])
        self.assertEqual(cells["reports_sought.other_sources"]["value"],
                         BASELINE["sought_other"])
        self.assertEqual(cells["reports_not_retrieved.db_registry"]["value"],
                         BASELINE["not_retrieved"])
        self.assertTrue(cells["reports_not_retrieved.db_registry"]["certain"])
        self.assertEqual(cells["reports_assessed.db_registry"]["value"],
                         BASELINE["assessed_db"])
        self.assertEqual(cells["reports_assessed.other_sources"]["value"],
                         BASELINE["assessed_other"])
        self.assertEqual(cells["reports_excluded_fulltext.db_registry"]["value"],
                         BASELINE["excluded_fulltext_db"])
        self.assertEqual(cells["reports_excluded_fulltext.other_sources"]["value"],
                         BASELINE["excluded_fulltext_other"])
        # 初筛集合的 id：R1、R2、R3 在库分支，R5 在其他来源分支
        self.assertEqual(self.cell_ids(base, "records_screened.db_registry"),
                         {"R1", "R2", "R3"})
        self.assertEqual(self.cell_ids(base, "records_screened.other_sources"),
                         {"R5"})
        self.assertEqual(self.cell_ids(base, "records_excluded_screening.other_sources"),
                         {"R5"})
        self.assertEqual(self.cell_ids(base, "reports_sought.db_registry"),
                         {"R1", "R2", "R3"})
        self.assertEqual(self.cell_ids(base, "reports_not_retrieved.db_registry"),
                         {"R2"})
        self.assertEqual(self.cell_ids(base, "reports_assessed.db_registry"),
                         {"R1", "R3"})
        # 旧 fields 与格逐项同数（B4a §3.1 的不变量在本夹具上仍成立）
        fields = payload["fields"]
        self.assertEqual(fields["records_screened"], BASELINE["screened_db"])
        self.assertEqual(fields["records_excluded_screening"],
                         BASELINE["excluded_screening_db"])
        self.assertEqual(fields["reports_sought_db"], BASELINE["sought_db"])
        self.assertEqual(fields["reports_sought_other"], BASELINE["sought_other"])
        self.assertEqual(fields["reports_assessed_db"], BASELINE["assessed_db"])
        self.assertEqual(fields["reports_not_retrieved_db"],
                         BASELINE["not_retrieved"])
        self.assertEqual(fields["duplicates_removed"], duplicates)
        self.assertEqual(fields["reports_excluded_fulltext"] if
                         "reports_excluded_fulltext" in fields else
                         cells["reports_excluded_fulltext.db_registry"]["value"],
                         BASELINE["excluded_fulltext_db"])
        # 解析行数 = 三份导入的原始行合计
        self.assertEqual(cells["records_parsed"]["value"], 6)
        if study_id is not None:
            # R2 记为未获取即已处理完毕 → 计数完整；从未冻结时状态为
            # requires_review，payload 层给出纳入研究的 id 集合。
            self.assertEqual(payload["study_ids"], [study_id])
            self.assertEqual(self.cell_ids(base, "included_studies.all"),
                             {study_id})

    def records_for_cell(self, base: str, cell_id: str) -> set:
        response = self.client.get(
            base + "/prisma-metrics/records", headers=self.headers,
            params={"cell_id": cell_id, "limit": 100})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertIsNone(body["next_cursor"], cell_id)
        return {item.get("report_id") or item.get("record_id")
                or item.get("object_id") for item in body["items"]}

    def cell_values(self, payload: dict) -> dict:
        return {cell["cell_id"]: cell["value"] for cell in payload["cells"]}

    def assert_metric_changes_available(self, preview: dict) -> list:
        """预览必须有可用的 ``metric_changes``（B4a R2 起可为 ``null``）。

        ``null`` 表示「算不出来」（另带 ``metric_changes_unavailable``
        issue）；本文件的场景都应当算得出来，所以这里**明确失败**而不是
        把 ``null`` 当空清单静默跳过（否则一个恒 ``null`` 的产品回归会全绿）。
        返回清单，供调用点直接遍历。
        """
        self.assertNotIn(
            "metric_changes_unavailable",
            {issue["code"] for issue in preview.get("issues") or ()},
            "预览报告 metric_changes_unavailable（算不出来）——本用例场景应当算得出来")
        announced = preview.get("metric_changes")
        self.assertIsNotNone(
            announced,
            "预览 metric_changes 为 null（算不出来）——本用例场景应当算得出来")
        return announced

    def assert_changes_match_cells(self, base: str, preview: dict, key: str) -> dict:
        """**双向**对账：预览 ``metric_changes`` 与提交后的实测逐格变化集合相等。

        提交前记 ``before``、提交后记 ``after``，算出真实变化集
        ``{cell_id: (before, after)}``（值为 ``None`` 的格照常参与比较），与
        预览宣布的集合断言「键集合相等 **且** 每个键的前后值相等」——既钉
        「预览报了的都对得上」，也钉「该报的都报了」（复审 M-2：只做
        ``preview ⊆ actual`` 会让 P7「预览整段置空」/ P9「少报一格」全绿）。

        主线 B4a R2 的两处预留位（本轮不改）：
        * ``metric_changes`` 为 ``null`` 表示预览算不出来（另带
          ``metric_changes_unavailable`` issue）——本文件场景都应能算，遇到
          ``null`` 明确失败，不静默跳过；
        * R2 落地后撤回一条错批重复行会让识别 6→5、去重 2→1：届时只改本
          文件的 ``BASELINE``/硬编码期望，**不要**改这里的对账逻辑。
        """
        announced = self.assert_metric_changes_available(preview)
        announced_pairs = {}
        for item in announced:
            cell_id = item["cell_id"]
            self.assertNotIn(cell_id, announced_pairs,
                             "预览重复宣布同一格 %s" % cell_id)
            announced_pairs[cell_id] = (item["before"], item["after"])
        before_cells = self.cell_values(self.metrics(base))
        receipt = self.commit(base, preview, key)
        self.assertEqual(receipt.status_code, 200, receipt.text)
        after_cells = self.cell_values(self.metrics(base))
        actual_pairs = {
            cell_id: (before_cells.get(cell_id), after_cells.get(cell_id))
            for cell_id in set(before_cells) | set(after_cells)
            if before_cells.get(cell_id) != after_cells.get(cell_id)}
        self.assertEqual(
            set(announced_pairs), set(actual_pairs),
            "预览宣布的变化格集合必须等于提交后实际变化的格集合")
        for cell_id in actual_pairs:
            self.assertEqual(announced_pairs[cell_id], actual_pairs[cell_id],
                             cell_id)
        return receipt.json()


class BaselineOutputTests(CommonCountsBase):
    """输出一：原始基准（数字、id 集合、三路对账）。"""

    def test_baseline_counts_and_ids(self):
        task_id, base, db, study_id = self.build_baseline("cc-base")
        payload = self.metrics(base)
        self.assert_baseline_stable(base, payload, study_id)
        cells = self.cells(payload)
        # 纳入集合：R2 记为未获取即已处理完毕，计数完整——两份纳入报告
        # R1、R3 与一项研究；任务从未冻结 → requires_review。
        self.assertEqual(cells["included_reports.all"]["value"], 2)
        self.assertEqual(self.cell_ids(base, "included_reports.all"),
                         {"R1", "R3"})
        self.assertEqual(cells["included_studies.all"]["value"], 1)
        self.assertEqual(self.cell_ids(base, "included_studies.all"),
                         {study_id})
        self.assertEqual(sorted(payload["report_ids"]), ["R1", "R3"])
        self.assertEqual(payload["study_ids"], [study_id])
        self.assertEqual(payload["fields"]["reports_of_included_studies"], 2)
        self.assertEqual(payload["fields"]["studies_included"], 1)
        self.assertEqual(payload["review_status"], "requires_review")
        self.assertTrue(payload["complete"], payload.get("pending"))
        self.assertEqual(payload["pending"]["fulltext_unresolved"], 0)
        # 记录端点：每格列出的对象与计数一致（识别格按「行」计、对象 id 是
        # 原始键，故只对行数；报告格直接对键集合）
        self.assertEqual(len(self.records_for_cell(
            base, "records_identified.db_registry")), BASELINE["identified_db"])
        self.assertEqual(self.records_for_cell(base, "records_screened.other_sources"),
                         {"R5"})
        self.assertEqual(self.records_for_cell(base, "reports_not_retrieved.db_registry"),
                         {"R2"})
        self.assertEqual(self.records_for_cell(base, "reports_assessed.db_registry"),
                         {"R1", "R3"})
        self.assertEqual(self.records_for_cell(base, "included_reports.all"),
                         {"R1", "R3"})
        # analysis/studies 的 links 与格一致（R1+R3 → 同一研究）
        studies = self.studies(base)
        self.assertEqual(len(studies), 1)
        self.assertEqual({item["report_id"] for item in studies[0]["links"]},
                         {"R1", "R3"})
        # 目录：显式处置与检索状态可查；R5 未获取字段为空
        catalogue = self.catalogue(base)
        self.assertEqual(catalogue["R1"]["full_text_disposition"], "included_report")
        self.assertEqual(catalogue["R3"]["full_text_disposition"], "included_report")
        self.assertEqual(catalogue["R2"]["retrieval_state"], "not_retrieved")
        self.assertIsNone(catalogue["R2"]["full_text_disposition"])
        self.assertEqual(catalogue["R5"]["retrieval_state"], None)


class SecondOutputTests(CommonCountsBase):
    """输出二：给 R2 另建独立子研究——真实语义 + 诚实达成 2 报告 2 研究。"""

    def test_r2_substudy_real_semantics_then_two_studies(self):
        task_id, base, db, study_id = self.build_baseline("cc-out2")
        version = self.context_version(base)
        # 第一步：给 R2 的报告另建一项独立子研究。
        study_r2 = self.link_study(base, "R2 pending substudy", ["R2"],
                                   "cc-link-s2")
        self.assertNotEqual(study_r2, study_id)
        payload = self.metrics(base)
        # 真实语义（任务书口径）：R2 未获取、不是纳入报告 → 它的研究**不**
        # 计入纳入研究；纳入报告集合不变。
        self.assertEqual(self.cell_ids(base, "included_reports.all"),
                         {"R1", "R3"})
        self.assertEqual(self.cell_ids(base, "included_studies.all"),
                         {study_id})
        self.assertEqual(payload["study_ids"], [study_id])
        studies = self.studies(base)
        by_id = {study["id"]: study for study in studies}
        self.assertEqual({item["report_id"] for item in by_id[study_r2]["links"]},
                         {"R2"})
        # 第二步：把 R1、R3 分挂两项研究（L01/L04 的诚实路径）——
        # 仍是两份纳入报告、变为两项研究。
        self.unlink_report(base, study_id, "R3", "cc-unlink-r3")
        study_r3 = self.link_study(base, "Second included study", ["R3"],
                                   "cc-link-s3")
        payload = self.metrics(base)
        self.assertEqual(self.cell_ids(base, "included_reports.all"),
                         {"R1", "R3"})
        # 2 项纳入研究的 id 集合：记录端点与 payload 层一致
        self.assertEqual(set(payload["study_ids"]), {study_id, study_r3})
        self.assertEqual(self.cell_ids(base, "included_studies.all"),
                         {study_id, study_r3})
        links = {}
        for study in self.studies(base):
            links[study["id"]] = {item["report_id"] for item in study["links"]}
        self.assertEqual(links[study_id], {"R1"})
        self.assertEqual(links[study_r3], {"R3"})
        self.assertEqual(links[study_r2], {"R2"})


class ThirdOutputTests(CommonCountsBase):
    """输出三：撤回 R1 在 B 库的那条来源行；别处仍有效的报告不丢。

    裁定 D1-83（B4a 整改 R2）：``import_error_outside_scope`` 的来源行**直接
    离开识别数**（信息格，不参与「Σ识别 = Σ去重 + Σ去向格 + 活动报告数」的
    减法）→ 识别 db 5→4（合计 6→5）、去重 2→1；去向格 +1 且
    ``subtracted_from_identified == false``。其余格与 id 集合不变。
    """

    def test_withdraw_one_cross_library_source(self):
        task_id, base, db, study_id = self.build_baseline("cc-out3")
        baseline_cells = copy.deepcopy(self.cells(self.metrics(base)))
        file_b = next(item for item in self.files(base)
                      if item["filename"] == "search-b.ris")
        target = next(row for row in self.occurrences_of_title(base, TITLE_R1)
                      if row["file_id"] == file_b["file_id"])
        body = self.preview(base, {
            "kind": "withdraw",
            "scope": {"occurrence_ids": [target["occurrence_id"]]},
            "options": {"count_disposition": "import_error_outside_scope",
                        "report_resolutions": [
                            {"report_id": "R1", "action": "retain_active",
                             "basis": "库 A 仍有同一报告的有效来源"}]}})
        self.assertEqual(body.status_code, 200, body.text)
        preview = body.json()
        self.assertTrue(preview["can_commit"], preview)
        # 预览宣布的格变化（D1-83 口径）：识别/去重各减一 + 撤回去向两格
        announced = {item["cell_id"]: (item["before"], item["after"])
                     for item in self.assert_metric_changes_available(preview)}
        self.assertEqual(announced, {
            "records_identified.db_registry": (5, 4),
            "duplicates_removed.db_registry": (2, 1),
            "records_removed_before_screening.import_error_outside_scope":
                (0, 1),
            "records_withdrawn.total": (0, 1)}, announced)
        receipt = self.assert_changes_match_cells(base, preview, "cc-wd-b1")
        self.assertEqual(receipt["counts"]["occurrences"], 1, receipt)
        self.assertEqual(receipt["counts"]["reports_retained"], 1, receipt)
        self.assertEqual(receipt["counts"]["reports_archived"], 0, receipt)
        payload = self.metrics(base)
        cells = self.cells(payload)
        # 撤回去向：import_error_outside_scope 处置格 +1、撤回合计 +1，
        # 该处置**不参与**减法（D1-83）
        removed = cells[
            "records_removed_before_screening.import_error_outside_scope"]
        self.assertEqual(removed["value"], 1)
        self.assertIs(removed["subtracted_from_identified"], False, removed)
        self.assertEqual(cells["records_withdrawn.total"]["value"], 1)
        self.assertEqual(cells["records_staged.pending_activation"]["value"], 0)
        # D1-83：识别 db 5→4（合计 6→5）、去重 2→1；其余格与 id 集合不变，
        # 报告不因从一库撤回而丢失。
        self.assertEqual(cells["records_identified.db_registry"]["value"], 4)
        self.assertEqual(cells["duplicates_removed.db_registry"]["value"], 1)
        self.assert_baseline_stable(base, payload, study_id,
                                    identified_db=4, duplicates=1)
        self.assertEqual(self.cell_ids(base, "included_reports.all"),
                         {"R1", "R3"})
        # R1 仍在活动目录（不因从一库撤回而丢）
        self.assertIn("R1", self.article_keys(base))
        # 未变的格与基准逐格相同（除识别/去重与撤回去向两格）
        changed = {
            "records_identified.db_registry",
            "duplicates_removed.db_registry",
            "records_removed_before_screening.import_error_outside_scope",
            "records_withdrawn.total"}
        for cell_id, before in baseline_cells.items():
            if cell_id in changed:
                continue
            self.assertEqual(cells[cell_id]["value"], before["value"], cell_id)


class ThirdOutputDefaultPathTests(CommonCountsBase):
    """M-1（复审 R1）：**不传** ``report_resolutions`` 的默认路径也不丢报告。

    输出三显式传 ``retain_active`` 是「用户自己选保留」的路径；P02 的实质
    承诺是**产品自己**在默认路径上判定「别处仍有有效来源 → 保留」，而不是
    靠调用方补 ``retain_active`` 才成立。撤回 R1 在 B 库的重复行（R1 在 A
    库仍有已激活来源）时：预览可提交、**不**要求报告处置；提交后
    ``reports_retained == 1`` / ``reports_archived == 0``、报告仍在活动目录、
    纳入报告 id 集合不变。

    变异 P1（``_remaining_reports`` 恒返回空集）下本用例必须变红。
    """

    def test_withdraw_one_cross_library_source_default_path(self):
        task_id, base, db, study_id = self.build_baseline("cc-out3d")
        before_cells = self.cell_values(self.metrics(base))
        included_before = self.cell_ids(base, "included_reports.all")
        self.assertEqual(included_before, {"R1", "R3"})
        file_b = next(item for item in self.files(base)
                      if item["filename"] == "search-b.ris")
        target = next(row for row in self.occurrences_of_title(base, TITLE_R1)
                      if row["file_id"] == file_b["file_id"])
        # 默认路径：只给 count_disposition，**不给** report_resolutions
        body = self.preview(base, {
            "kind": "withdraw",
            "scope": {"occurrence_ids": [target["occurrence_id"]]},
            "options": {"count_disposition": "import_error_outside_scope"}})
        self.assertEqual(body.status_code, 200, body.text)
        preview = body.json()
        self.assertTrue(preview["can_commit"], preview)
        self.assertNotIn(
            "report_resolution_required",
            {issue["code"] for issue in preview["issues"]},
            "R1 在库 A 仍有有效来源，默认路径不得要求报告处置")
        receipt = self.assert_changes_match_cells(base, preview, "cc-wd-b1-def")
        self.assertEqual(receipt["counts"]["occurrences"], 1, receipt)
        self.assertEqual(receipt["counts"]["reports_retained"], 1, receipt)
        self.assertEqual(receipt["counts"]["reports_archived"], 0, receipt)
        self.assertEqual(
            receipt["counts"]["active_queue_removed"], 0, receipt)
        # 报告仍在活动目录、纳入报告集合不变
        self.assertIn("R1", self.article_keys(base))
        self.assertEqual(self.cell_ids(base, "included_reports.all"),
                         included_before)
        self.assertEqual(self.catalogue(base)["R1"]["lifecycle_state"], "live")
        # 流程图按 D1-83 只多这几格：识别/去重各减一 + 撤回去向两格
        after_cells = self.cell_values(self.metrics(base))
        self.assertEqual(
            after_cells[
                "records_removed_before_screening.import_error_outside_scope"], 1)
        self.assertEqual(after_cells["records_withdrawn.total"], 1)
        self.assertEqual(after_cells["records_identified.db_registry"], 4)
        self.assertEqual(after_cells["duplicates_removed.db_registry"], 1)
        changed = {cell_id for cell_id in after_cells
                   if after_cells[cell_id] != before_cells.get(cell_id)}
        self.assertEqual(changed, {
            "records_identified.db_registry",
            "duplicates_removed.db_registry",
            "records_removed_before_screening.import_error_outside_scope",
            "records_withdrawn.total"}, changed)


class FourthOutputTests(CommonCountsBase):
    """输出四（D1-72）：归档 R1 → 归档 R3 → 逐篇 restore 回基准。

    R1/R3 各有两条来源行且阶段不同（A 库行已筛选、B 库行是未进筛的重复
    行）：单命令混 scope 撤回被拒（``scope_requires_split``），按实际处置
    分两次撤回——A 行 ``correction_after_screening`` + 归档，B 行
    ``import_error_outside_scope``（先撤 B 行时报告仍有 A 行 → 显式
    ``retain_active``）。
    """

    def _occ_pairs(self, base: str, title: str):
        file_a = next(item for item in self.files(base)
                      if item["filename"] == "search-a.ris")
        file_b = next(item for item in self.files(base)
                      if item["filename"] == "search-b.ris")
        rows = self.occurrences_of_title(base, title)
        occ_a = next(row["occurrence_id"] for row in rows
                     if row["file_id"] == file_a["file_id"])
        occ_b = next(row["occurrence_id"] for row in rows
                     if row["file_id"] == file_b["file_id"])
        return occ_a, occ_b

    def _archive_report(self, base: str, report_id: str, title: str, key: str,
                        *, last_report_of_study: bool = False):
        """撤回两行来源并归档 ``report_id``。

        ``last_report_of_study``：该报告是其所属研究仅剩的一份纳入报告，
        归档后纳入研究数随之减一。
        """
        occ_a, occ_b = self._occ_pairs(base, title)
        resolutions = [{"report_id": report_id, "action": "archive_with_history",
                        "basis": "合成数据：归档一篇纳入报告"}]
        before_b = self.cell_values(self.metrics(base))
        # 钉「按实际处置分格」的门：单命令混两阶段的撤回被拒
        body = self.preview(base, {
            "kind": "withdraw", "scope": {"occurrence_ids": [occ_a, occ_b]},
            "options": {"count_disposition": "correction_after_screening",
                        "report_resolutions": resolutions}})
        self.assertEqual(body.status_code, 200, body.text)
        mixed = body.json()
        self.assertFalse(mixed["can_commit"], mixed)
        self.assertIn("scope_requires_split",
                      {issue["code"] for issue in mixed["issues"]}, mixed)
        # 先撤 B 库的重复行（未进筛 → import_error_outside_scope）。
        # D1-83：这一处置的行直接离开识别数 → 识别 db 与去重各减一。
        body = self.preview(base, {
            "kind": "withdraw", "scope": {"occurrence_ids": [occ_b]},
            "options": {"count_disposition": "import_error_outside_scope",
                        "report_resolutions": [
                            {"report_id": report_id, "action": "retain_active",
                             "basis": "库 A 仍有同一报告的有效来源"}]}})
        self.assertEqual(body.status_code, 200, body.text)
        preview_b = body.json()
        self.assertTrue(preview_b["can_commit"], preview_b)
        announced_b = {item["cell_id"]: (item["before"], item["after"])
                       for item in self.assert_metric_changes_available(preview_b)}
        self.assertEqual(announced_b, {
            "records_identified.db_registry":
                (before_b["records_identified.db_registry"],
                 before_b["records_identified.db_registry"] - 1),
            "duplicates_removed.db_registry":
                (before_b["duplicates_removed.db_registry"],
                 before_b["duplicates_removed.db_registry"] - 1),
            "records_removed_before_screening.import_error_outside_scope":
                (before_b["records_removed_before_screening."
                          "import_error_outside_scope"],
                 before_b["records_removed_before_screening."
                          "import_error_outside_scope"] + 1),
            "records_withdrawn.total":
                (before_b["records_withdrawn.total"],
                 before_b["records_withdrawn.total"] + 1)}, announced_b)
        self.assertNotIn("included_reports.all", announced_b)
        receipt_b = self.assert_changes_match_cells(base, preview_b, key + "-b")
        self.assertEqual(receipt_b["counts"]["occurrences"], 1, receipt_b)
        after_b = self.cell_values(self.metrics(base))
        self.assertEqual(after_b["records_identified.db_registry"],
                         before_b["records_identified.db_registry"] - 1)
        self.assertEqual(after_b["duplicates_removed.db_registry"],
                         before_b["duplicates_removed.db_registry"] - 1)
        removed_b = self.cells(self.metrics(base))[
            "records_removed_before_screening.import_error_outside_scope"]
        self.assertIs(removed_b["subtracted_from_identified"], False, removed_b)
        # 再撤 A 库的已筛选行并归档（correction_after_screening）。
        # D1-83：这一处置的行留在识别数、离开筛选面，去向格参与减法。
        body = self.preview(base, {
            "kind": "withdraw", "scope": {"occurrence_ids": [occ_a]},
            "options": {"count_disposition": "correction_after_screening",
                        "report_resolutions": resolutions}})
        self.assertEqual(body.status_code, 200, body.text)
        preview_a = body.json()
        self.assertTrue(preview_a["can_commit"], preview_a)
        announced_a = {item["cell_id"]: (item["before"], item["after"])
                       for item in self.assert_metric_changes_available(preview_a)}
        # 归档的是一篇纳入报告 → 纳入报告数减一
        expected_a = {
            "included_reports.all":
                (after_b["included_reports.all"],
                 after_b["included_reports.all"] - 1),
            "records_removed_before_screening.correction_after_screening":
                (after_b["records_removed_before_screening."
                         "correction_after_screening"],
                 after_b["records_removed_before_screening."
                         "correction_after_screening"] + 1),
            "records_screened.db_registry":
                (after_b["records_screened.db_registry"],
                 after_b["records_screened.db_registry"] - 1),
            "records_withdrawn.total":
                (after_b["records_withdrawn.total"],
                 after_b["records_withdrawn.total"] + 1),
            "reports_assessed.db_registry":
                (after_b["reports_assessed.db_registry"],
                 after_b["reports_assessed.db_registry"] - 1),
            "reports_sought.db_registry":
                (after_b["reports_sought.db_registry"],
                 after_b["reports_sought.db_registry"] - 1)}
        if last_report_of_study:
            expected_a["included_studies.all"] = (
                after_b["included_studies.all"], after_b["included_studies.all"] - 1)
        self.assertEqual(announced_a, expected_a)
        receipt_a = self.assert_changes_match_cells(base, preview_a, key + "-a")
        self.assertEqual(receipt_a["counts"]["reports_archived"], 1, receipt_a)
        self.assertEqual(receipt_a["counts"]["occurrences"], 1, receipt_a)
        # A 行撤回不再改识别/去重（它们已在 B 行那一步减过）
        after_a = self.cell_values(self.metrics(base))
        self.assertEqual(after_a["records_identified.db_registry"],
                         after_b["records_identified.db_registry"])
        self.assertEqual(after_a["duplicates_removed.db_registry"],
                         after_b["duplicates_removed.db_registry"])
        removed_a = self.cells(self.metrics(base))[
            "records_removed_before_screening.correction_after_screening"]
        self.assertIs(removed_a["subtracted_from_identified"], True, removed_a)
        return receipt_a, receipt_b

    def test_archive_then_restore_returns_to_baseline(self):
        task_id, base, db, study_id = self.build_baseline("cc-out4")
        baseline_values = {cell_id: cell["value"]
                           for cell_id, cell in self.cells(self.metrics(base)).items()}
        # 归档 R1 → 纳入集合 2→1、研究仍在
        (receipt_r1a, receipt_r1b) = self._archive_report(
            base, "R1", TITLE_R1, "cc-arch-r1")
        payload = self.metrics(base)
        cells = self.cells(payload)
        # D1-83 步进：B 行（import_error）让识别 db 5→4、去重 2→1；
        # A 行（correction_after_screening）只动筛选面与去向格。
        self.assertEqual(cells["records_identified.db_registry"]["value"], 4)
        self.assertEqual(cells["duplicates_removed.db_registry"]["value"], 1)
        self.assertEqual(
            cells["records_removed_before_screening.correction_after_screening"]["value"], 1)
        self.assertEqual(
            cells["records_removed_before_screening.import_error_outside_scope"]["value"], 1)
        self.assertEqual(cells["records_withdrawn.total"]["value"], 2)
        self.assertEqual(self.cell_ids(base, "included_reports.all"), {"R3"})
        self.assertEqual(self.cell_ids(base, "included_studies.all"), {study_id})
        # 归档的报告仍能按 id 历史读到（D1-42：include_archived + lifecycle）
        live = self.catalogue(base)
        self.assertNotIn("R1", live)
        self.assertIn("R3", live)
        full = self.catalogue(base, include_archived=True)
        self.assertIn("R1", full)
        self.assertEqual(full["R1"]["lifecycle_state"], "archived")
        self.assertEqual(full["R3"]["lifecycle_state"], "live")
        # 再归档 R3 → 纳入报告 0、纳入研究 0（R3 是该研究仅剩的一份报告）
        (receipt_r3a, receipt_r3b) = self._archive_report(
            base, "R3", TITLE_R3, "cc-arch-r3", last_report_of_study=True)
        payload = self.metrics(base)
        self.assertEqual(self.cell_ids(base, "included_reports.all"), set())
        self.assertEqual(self.cell_ids(base, "included_studies.all"), set())
        cells = self.cells(payload)
        self.assertEqual(
            cells["records_removed_before_screening.correction_after_screening"]["value"], 2)
        self.assertEqual(
            cells["records_removed_before_screening.import_error_outside_scope"]["value"], 2)
        self.assertEqual(cells["records_withdrawn.total"]["value"], 4)
        full = self.catalogue(base, include_archived=True)
        self.assertEqual(full["R3"]["lifecycle_state"], "archived")
        # 恢复第一条有效来源时报告重新生效；恢复另一来源只增加来源记录。
        for operation_id, expect_reports, included in (
                (receipt_r3b["operation_id"], 1, {"R3"}),
                (receipt_r3a["operation_id"], 0, {"R3"}),
                (receipt_r1b["operation_id"], 1, {"R3", "R1"}),
                (receipt_r1a["operation_id"], 0, {"R3", "R1"})):
            receipt = self._restore_operation(base, operation_id,
                                              "cc-restore-" + operation_id)
            self.assertEqual(receipt["counts"]["reports_restored"], expect_reports,
                             receipt)
            self.assertEqual(receipt["counts"]["occurrences"], 1, receipt)
            self.assertEqual(receipt["counts"]["unrestorable"], 0, receipt)
            self.assertEqual(self.cell_ids(base, "included_reports.all"), included)
        payload = self.metrics(base)
        self.assert_baseline_stable(base, payload, study_id)
        restored_values = {cell_id: cell["value"]
                           for cell_id, cell in self.cells(payload).items()}
        self.assertEqual(restored_values, baseline_values, "逐篇 restore 后必须回到基准")
        live = self.catalogue(base)
        self.assertIn("R1", live)
        self.assertIn("R3", live)
        self.assertEqual(live["R1"]["lifecycle_state"], "live")
        self.assertEqual(live["R3"]["lifecycle_state"], "live")

    def _restore_operation(self, base: str, operation_id: str, key: str) -> dict:
        body = self.preview(base, {"kind": "restore",
                                   "scope": {"operation_id": operation_id},
                                   "options": {}})
        self.assertEqual(body.status_code, 200, body.text)
        preview = body.json()
        self.assertTrue(preview["can_commit"], preview)
        # 输出四的 restore 步同样走双向对账（预览宣布的变化 == 实测变化）
        return self.assert_changes_match_cells(base, preview, key)


if __name__ == "__main__":
    unittest.main()
