# -*- coding: utf-8 -*-
"""PRISMA 计数与「来源行—报告—重复分区」当前状态的一致性。

三组场景（全部合成数据、真实 HTTP 端点）：

  同名组成员的唯一来源行被撤回
        3+2 两个同名组判重 + 2 条散件 = 7 条识别行、3 条重复、4 个活动报告。
        撤回保留条或非保留条的唯一来源后，流程等式必须闭合（7 = 2 + 1 + 4），
        不得报 ``flow_arithmetic_mismatch``，也不得拦截冻结。
  已归档报告不再承担来路
        以「导入错误/范围外」撤回一份未筛选报告的唯一来源（默认归档）后，
        去重两格仍是整数、归档报告不在 ``missing`` 里、可以冻结；恢复后还原。
        真正无来路的活动报告仍须暴露。
  重新核验期间不计早先的决定
        同名组完成后保存纳入决定，再重新打开核验：PRISMA 的已筛 / 待筛与
        ``/progress`` 同口径（都是 0），不能拿早先的决定冻结；旧快照内容不变；
        核验按保留关系完成后重新计入。

运行：``pytest build/tests/test_prisma_source_report_consistency.py -q``。
"""
from __future__ import annotations

from contextlib import closing
import sqlite3
import unittest
import uuid

from custom_backend.prisma_task_metrics import identification_provenance
from test_irl_prisma_reconcile import Helpers, TeamFixtureMixin

G1_TITLE = "Writing feedback in school"
G2_TITLE = "Teacher portfolios"
SINGLES = (("S1", "Peer assessment in primary schools"),
           ("S2", "Reading comprehension interventions"))


class GroupFixtureMixin(Helpers):
    """同名组夹具：导入 → 确认来源 → 任务级同名核验判重（保留首条）。"""

    def command_key(self, prefix: str) -> str:
        """每条更正命令 / 冻结一个全新的幂等键。"""
        return prefix + "-" + uuid.uuid4().hex[:10]

    def values(self, payload: dict) -> dict:
        return {cell["cell_id"]: cell["value"] for cell in payload["cells"]}

    def import_seven(self, base: str) -> dict:
        self.import_ris(base, "same-title.ris", [
            ("G11", G1_TITLE, "10.7/g11"), ("G12", G1_TITLE, "10.7/g12"),
            ("G13", G1_TITLE, "10.7/g13"), ("G21", G2_TITLE, "10.7/g21"),
            ("G22", G2_TITLE, "10.7/g22")])
        self.import_ris(base, "distinct.ris", [
            (key, title, "10.7/" + key.lower()) for key, title in SINGLES])
        self.set_source_type(base, "same-title.ris", "database")
        self.set_source_type(base, "distinct.ris", "database")
        return self.own_occurrences(base)

    def own_occurrences(self, base: str) -> dict:
        """文章键 → 它自己那条来源行的 occurrence（在同名组裁决前读取）。"""
        out: dict = {}
        for batch in self.client.get(base + "/import-batches",
                                     headers=self.headers).json()["batches"]:
            offset = 0
            while True:
                rows = self.client.get(
                    f"{base}/import-batches/{batch['id']}/occurrences",
                    headers=self.headers,
                    params={"limit": 100, "offset": offset}).json()["items"]
                for item in rows:
                    out.setdefault(item["report_id"], item["occurrence_id"])
                if len(rows) < 100:
                    break
                offset += 100
        return out

    def confirm_duplicates(self, base: str) -> dict:
        """两组各判为重复（保留首条成员）；返回 {review_id: [成员键]}。"""
        groups = self.client.get(base + "/title-duplicate-reviews", headers=self.headers,
                                 params={"view": "all"}).json()["groups"]
        self.assertEqual(len(groups), 2, groups)
        for group in groups:
            members = [m["zotero_key"] for m in group["members"]]
            response = self.client.post(
                base + "/title-duplicate-reviews/" + group["review_id"],
                headers=self.headers,
                json={"decision": "duplicate", "keeper_key": members[0]})
            self.assertEqual(response.status_code, 200, response.text)
        return {g["review_id"]: [m["zotero_key"] for m in g["members"]] for g in groups}

    def withdraw_source(self, base: str, occurrence: str, disposition: str, key: str,
                        resolutions=None):
        options = {"count_disposition": disposition}
        if resolutions:
            options["report_resolutions"] = resolutions
        return self.command(base, {"kind": "withdraw",
                                   "scope": {"occurrence_ids": [occurrence]},
                                   "options": options}, self.command_key(key))

    def restore_operation(self, base: str, operation_id: str, key: str):
        return self.command(base, {"kind": "restore",
                                   "scope": {"operation_id": operation_id},
                                   "options": {}}, self.command_key(key))

    def finish_reports(self, base: str, db, keys) -> None:
        for key in keys:
            self.decide(base, key, "include")
            self.decide(base, key, "include", "stage2")
            self.set_retrieval(base, key, "retrieved",
                               self.command_key("retr-" + key))
        from coscreen import review_analysis as analysis
        analysis.save_study(db, "S1", "Synthetic study", list(keys))

    def flow(self, base: str) -> dict:
        return self.metrics(base)["flow_arithmetic"]


class WithdrawnGroupMemberSourceTests(GroupFixtureMixin, unittest.TestCase):
    """同名组任一成员的唯一来源行被撤回：去重与流程等式。"""

    def seven(self, name: str, *, screened: bool):
        task_id, base, db = self.new_task(name)
        occ = self.import_seven(base)
        groups = self.confirm_duplicates(base)
        members = sorted(groups.values(), key=lambda keys: keys[0])
        self.assertEqual(members, [["G11", "G12", "G13"], ["G21", "G22"]], members)
        active = [keys[0] for keys in members] + [key for key, _ in SINGLES]
        if screened:
            self.finish_reports(base, db, active)
        return base, db, occ, members

    def assert_flow(self, base: str, identified: int, dedup: int, participating: int,
                    active: int) -> None:
        flow = self.flow(base)
        self.assertEqual(flow["status"], "ok", flow)
        self.assertEqual((flow["identified"], flow["deduplicated"],
                          flow["removed_participating"], flow["active_reports"]),
                         (identified, dedup, participating, active), flow)

    def test_member_source_withdrawn_before_screening_keeps_flow_balanced(self):
        for label, member in (("keeper", "G11"), ("non-keeper", "G12"),
                              ("second-group-keeper", "G21"),
                              ("second-group-non-keeper", "G22")):
            with self.subTest(label=label):
                base, db, occ, _members = self.seven("grp-source-eligible-" + label,
                                                     screened=False)
                self.assert_flow(base, 7, 3, 0, 4)
                before = self.metrics(base)
                preview, receipt = self.withdraw_source(
                    base, occ[member], "eligible_search_removed_before_screening",
                    "grp-eligible-" + label)
                # 报告还有别的活动来源行：不归档，这一行进去向格。
                self.assertEqual(receipt["counts"]["reports_archived"], 0, receipt)
                after = self.metrics(base)
                self.assert_flow(base, 7, 2, 1, 4)
                cells = self.cells(after)
                self.assertEqual(cells["duplicates_removed.db_registry"]["value"], 2)
                self.assertEqual(cells["records_removed_before_screening."
                    "eligible_search_removed_before_screening"]["value"], 1)
                codes = [issue["code"] for issue in after["issues"]]
                self.assertNotIn("flow_arithmetic_mismatch", codes, after["issues"])
                # 预览宣布的格变化与提交后逐格一致。
                announced = {item["cell_id"]: item["after"]
                             for item in preview["metric_changes"]}
                before_values = self.values(before)
                after_values = self.values(after)
                self.assertEqual({k: v for k, v in after_values.items()
                                  if v != before_values.get(k)}, announced)
                self.restore_operation(base, receipt["operation_id"],
                                       "grp-eligible-restore-" + label)
                self.assert_flow(base, 7, 3, 0, 4)

    def test_member_source_withdrawn_after_screening_allows_freeze(self):
        for label, member in (("keeper", "G11"), ("non-keeper", "G12")):
            with self.subTest(label=label):
                base, db, occ, _members = self.seven("grp-source-correction-" + label,
                                                     screened=True)
                self.assert_flow(base, 7, 3, 0, 4)
                frozen = self.freeze(base, "grp-correction-baseline-" + label)
                self.assertEqual(frozen.status_code, 200, frozen.text)
                _preview, receipt = self.withdraw_source(
                    base, occ[member], "correction_after_screening",
                    "grp-correction-" + label)
                self.assert_flow(base, 7, 2, 1, 4)
                after = self.metrics(base)
                codes = [issue["code"] for issue in after["issues"]]
                self.assertNotIn("flow_arithmetic_mismatch", codes, after["issues"])
                frozen = self.freeze(base, "grp-correction-withdrawn-" + label)
                self.assertEqual(frozen.status_code, 200, frozen.text)
                self.restore_operation(base, receipt["operation_id"],
                                       "grp-correction-restore-" + label)
                self.assert_flow(base, 7, 3, 0, 4)
                frozen = self.freeze(base, "grp-correction-restored-" + label)
                self.assertEqual(frozen.status_code, 200, frozen.text)

    def test_member_source_withdrawn_as_import_error_leaves_identification(self):
        """交叉对照：按「导入错误/范围外」撤回时这一行离开识别数（6 = 2 + 0 + 4）。"""
        for label, member in (("keeper", "G11"), ("non-keeper", "G12")):
            with self.subTest(label=label):
                base, db, occ, _members = self.seven("grp-source-import-" + label,
                                                     screened=False)
                _preview, receipt = self.withdraw_source(
                    base, occ[member], "import_error_outside_scope",
                    "grp-import-" + label)
                self.assert_flow(base, 6, 2, 0, 4)
                cells = self.cells(self.metrics(base))
                self.assertEqual(cells["records_removed_before_screening."
                    "import_error_outside_scope"]["value"], 1)
                self.restore_operation(base, receipt["operation_id"],
                                       "grp-import-restore-" + label)
                self.assert_flow(base, 7, 3, 0, 4)


class ArchivedReportProvenanceTests(GroupFixtureMixin, unittest.TestCase):
    """来路完整性只检查仍应承担来路的报告。"""

    ROWS = (("K1", "Cohort study of therapy alpha"),
            ("K2", "Randomised trial of therapy beta"),
            ("K3", "Cross sectional survey of therapy gamma"))

    def three_reports(self, name: str, *, finish: int = 2):
        task_id, base, db = self.new_task(name)
        self.import_ris(base, "reports.ris", [
            (key, title, "10.6/" + key.lower()) for key, title in self.ROWS])
        self.set_source_type(base, "reports.ris", "database")
        occ = self.own_occurrences(base)
        self.assertEqual(sorted(occ), ["K1", "K2", "K3"], occ)
        if finish:
            self.finish_reports(base, db, ["K1", "K2"][:finish])
        return base, db, occ

    def provenance_issue(self, payload: dict):
        return next((issue for issue in payload["issues"]
                     if issue["code"] == "provenance_incomplete"), None)

    def test_archived_report_without_source_is_not_missing_provenance(self):
        base, db, occ = self.three_reports("archived-last-source")
        baseline = self.metrics(base)
        # K3 尚未筛选：撤回唯一来源、不给处置选择 → 默认归档。
        _preview, receipt = self.withdraw_source(
            base, occ["K3"], "import_error_outside_scope", "archived-last-source-1")
        self.assertEqual(receipt["counts"]["reports_archived"], 1, receipt)
        after = self.metrics(base)
        cells = self.cells(after)
        for cell_id in ("duplicates_removed.db_registry",
                        "duplicates_removed.other_sources"):
            self.assertIsInstance(cells[cell_id]["value"], int, cells[cell_id])
            self.assertTrue(cells[cell_id]["certain"], cells[cell_id])
        self.assertIsNone(self.provenance_issue(after), after["issues"])
        self.assertNotIn("K3", after["report_ids"] or [])
        flow = after["flow_arithmetic"]
        self.assertEqual(flow["status"], "ok", flow)
        self.assertEqual((flow["identified"], flow["deduplicated"],
                          flow["removed_participating"], flow["active_reports"]),
                         (2, 0, 0, 2), flow)
        frozen = self.freeze(base, self.command_key("archived-last-source-freeze"))
        self.assertEqual(frozen.status_code, 200, frozen.text)
        self.restore_operation(base, receipt["operation_id"], "archived-last-source-2")
        restored = self.metrics(base)
        self.assertEqual(self.values(restored), self.values(baseline))

    def test_provenance_reader_skips_archived_reports(self):
        base, db, occ = self.three_reports("archived-last-source-reader")
        self.withdraw_source(base, occ["K3"], "import_error_outside_scope",
                             "archived-reader-1")
        with closing(sqlite3.connect(str(db))) as conn:
            archived = {row[0] for row in conn.execute(
                "SELECT report_id FROM review_correction_report_archive")}
        self.assertEqual(archived, {"K3"}, archived)
        provenance = identification_provenance(db)
        self.assertTrue(provenance["complete_provenance"], provenance)
        self.assertIsInstance(provenance["duplicate_count"], int)
        # 读取端与汇总端对「来路是否完整」给出同一结论。
        self.assertEqual(provenance["complete_provenance"],
                         self.metrics(base)["coverage_complete"])

    def test_report_kept_active_without_source_is_reported_missing(self):
        """对照：最后一行被撤但显式保留活动 → 活动报告无来路，仍须暴露。"""
        base, db, occ = self.three_reports("retained-active-without-source")
        self.withdraw_source(
            base, occ["K3"], "import_error_outside_scope", "retained-active-1",
            resolutions=[{"report_id": "K3", "action": "retain_active",
                          "basis": "合成数据：报告保留在活动集合"}])
        payload = self.metrics(base)
        issue = self.provenance_issue(payload)
        self.assertIsNotNone(issue, payload["issues"])
        self.assertEqual(issue["params"]["missing"], ["K3"], issue)
        self.assertIsNone(self.cells(payload)["duplicates_removed.db_registry"]["value"])

    def test_report_keeping_one_source_stays_complete(self):
        """对照：同一报告两条来源只撤一条 → 报告仍有来路。"""
        task_id, base, db = self.new_task("two-sources-one-withdrawn")
        self.import_ris(base, "a-db.ris", [("K1", self.ROWS[0][1], "10.6/k1")])
        self.import_ris(base, "b-db.ris", [("K1b", self.ROWS[0][1], "10.6/k1")])
        self.set_source_type(base, "a-db.ris", "database")
        self.set_source_type(base, "b-db.ris", "database")
        occurrences = self.occurrences(base)
        self.withdraw_source(base, occurrences[("b-db.ris", "K1")][0],
                             "import_error_outside_scope", "two-sources-1")
        payload = self.metrics(base)
        self.assertIsNone(self.provenance_issue(payload), payload["issues"])
        cells = self.cells(payload)
        self.assertEqual(cells["records_identified.db_registry"]["value"], 1)
        self.assertEqual(cells["duplicates_removed.db_registry"]["value"], 0)


class ReopenedGroupScreeningTests(GroupFixtureMixin, unittest.TestCase):
    """同名组重新核验期间：PRISMA 已筛 / 待筛与 /progress 同口径。"""

    def completed_pair(self, name: str):
        task_id, base, db = self.new_task(name)
        self.import_ris(base, "pair.ris", [
            ("A1", "Orchards and yields", "10.5/a1"),
            ("A2", "Orchards and yields", "10.5/a2")])
        self.set_source_type(base, "pair.ris", "database")
        occ = self.own_occurrences(base)
        groups = self.client.get(base + "/title-duplicate-reviews", headers=self.headers,
                                 params={"view": "all"}).json()["groups"]
        self.assertEqual(len(groups), 1, groups)
        review_id = groups[0]["review_id"]
        # 完成一组、无分区：两条都保留为各自独立的报告。
        response = self.client.post(base + "/title-duplicate-reviews/" + review_id,
                                    headers=self.headers,
                                    json={"decision": "not_duplicate"})
        self.assertEqual(response.status_code, 200, response.text)
        self.finish_reports(base, db, ["A1", "A2"])
        return base, db, review_id

    def progress(self, base: str) -> dict:
        response = self.client.get(base + "/progress", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["stage1"]

    def ris_included(self, base: str, source: str) -> int:
        response = self.client.get(base + "/export/ris", headers=self.headers,
                                   params={"decision": "include", "source": source})
        self.assertEqual(response.status_code, 200, response.text)
        return response.text.count("ER  - ")

    def test_reopened_group_decisions_are_not_counted_as_current(self):
        base, db, review_id = self.completed_pair("reopened-group")
        before = self.metrics(base)
        self.assertEqual(self.cells(before)["records_screened.db_registry"]["value"], 2)
        self.assertEqual(self.progress(base)["screened"], 2)
        frozen = self.freeze(base, self.command_key("reopened-group-baseline"))
        self.assertEqual(frozen.status_code, 200, frozen.text)
        snapshot_id = frozen.json()["snapshot_id"]
        old = self.client.get(base + "/prisma-metrics", headers=self.headers,
                              params={"snapshot_id": snapshot_id}).json()

        response = self.client.post(base + "/title-duplicate-reviews/" + review_id,
                                    headers=self.headers, json={"decision": "reopen"})
        self.assertEqual(response.status_code, 200, response.text)
        stage1 = self.progress(base)
        self.assertEqual((stage1["total"], stage1["screened"], stage1["remaining"]),
                         (0, 0, 0), stage1)
        after = self.metrics(base)
        cells = self.cells(after)
        # 早先的两条 include 不再计入当前已筛；待筛与 /progress 一致（都是 0）。
        self.assertEqual(cells["records_screened.db_registry"]["value"], 0,
                         cells["records_screened.db_registry"])
        self.assertEqual(after["pending"]["unscreened"], 0, after["pending"])
        # 决定本身仍在（可审计），只是不进入当前数字。
        with closing(sqlite3.connect(str(db))) as conn:
            kept = conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0]
        self.assertEqual(kept, 2)
        # 重新核验期间是草稿：不能拿早先的决定冻结。
        self.assertFalse(after["complete"], after)
        self.assertEqual(self.ris_included(base, "stage1"), 0)
        self.assertEqual(self.ris_included(base, "stage2"), 0)
        refused = self.freeze(base, self.command_key("reopened-group-open"))
        self.assertEqual(refused.status_code, 409, refused.text)
        # 早已冻结的快照内容保持。
        reread = self.client.get(base + "/prisma-metrics", headers=self.headers,
                                 params={"snapshot_id": snapshot_id}).json()
        self.assertEqual(reread["cells"], old["cells"])
        self.assertEqual(reread["report_ids"], old["report_ids"])
        self.assertEqual(reread["study_ids"], old["study_ids"])

        # 核验按保留关系完成：A2 并入 A1，只有保留条计入当前数字。
        response = self.client.post(base + "/title-duplicate-reviews/" + review_id,
                                    headers=self.headers,
                                    json={"decision": "duplicate", "keeper_key": "A1"})
        self.assertEqual(response.status_code, 200, response.text)
        done = self.metrics(base)
        values = self.values(done)
        self.assertEqual((values["duplicates_removed.db_registry"],
                          values["records_screened.db_registry"],
                          values["included_reports.all"], values["included_studies.all"]),
                         (1, 1, 1, 1), values)
        self.assertEqual(self.progress(base)["screened"], 1)
        self.assertEqual(self.ris_included(base, "stage2"), 1)
        self.assertEqual(done["flow_arithmetic"]["status"], "ok", done["flow_arithmetic"])


class ReopenedGroupTeamModeTests(TeamFixtureMixin, GroupFixtureMixin, Helpers):
    """团队模式：重新核验中的同名组成员同样不进入当前团队数字。"""

    def test_team_mode_ignores_earlier_votes_of_reopened_group(self):
        task_id, base, db, member = self.team_task(
            "team-reopened-group", reports=("T1",), with_member=True)
        # 同名组在任务建队之后经正常导入产生。
        self.import_ris(base, "pair.ris", [("A1", "Orchards and yields", "10.4/a1"),
                                           ("A2", "Orchards and yields", "10.4/a2")])
        self.set_source_type(base, "pair.ris", "database")
        groups = self.client.get(base + "/title-duplicate-reviews", headers=self.headers,
                                 params={"view": "all"}).json()["groups"]
        review_id = next(group["review_id"] for group in groups
                         if "A1" in [m["zotero_key"] for m in group["members"]])
        # 核验期间成员不可筛：先完成核验（判不同），再让成员投票。
        response = self.client.post(base + "/title-duplicate-reviews/" + review_id,
                                    headers=self.headers,
                                    json={"decision": "not_duplicate"})
        self.assertEqual(response.status_code, 200, response.text)
        self.set_stages_paused(db, False)
        for key in ("A1", "A2"):
            self._cast_vote(base, member["headers"], key, "/decisions")
            self._cast_vote(base, member["headers"], key, "/stage2/decisions")
        team = self.metrics(base, mode="team")
        self.assertEqual(self.cells(team)["records_screened.db_registry"]["value"], 2, team)
        # 夹具自带的 T1 尚未筛选：待筛只有它一条。
        self.assertEqual(team["pending"]["unscreened"], 1, team["pending"])
        response = self.client.post(base + "/title-duplicate-reviews/" + review_id,
                                    headers=self.headers, json={"decision": "reopen"})
        self.assertEqual(response.status_code, 200, response.text)
        self.set_stages_paused(db, True)
        team = self.metrics(base, mode="team")
        cells = self.cells(team)
        self.assertEqual(cells["records_screened.db_registry"]["value"], 0,
                         cells["records_screened.db_registry"])
        # 重新核验的两条既不算已筛也不算待筛：待筛仍只有 T1。
        self.assertEqual(team["pending"]["unscreened"], 1, team["pending"])
        self.assertEqual(team["pending"]["title_review_pending_records"], 2, team["pending"])
        self.assertFalse(team["complete"], team)
        frozen = self.client.post(
            base + "/prisma-metrics/snapshots",
            headers={**self.headers, "Idempotency-Key": self.command_key("team-reopened")},
            json={"context_version": self.context_version(base), "mode": "team",
                  "manual_cells": []})
        self.assertEqual(frozen.status_code, 409, frozen.text)
        blockers = [item["code"] for item in
                    frozen.json()["detail"]["params"]["blockers"]]
        self.assertIn("title_review_pending", blockers, blockers)

if __name__ == "__main__":
    unittest.main()
