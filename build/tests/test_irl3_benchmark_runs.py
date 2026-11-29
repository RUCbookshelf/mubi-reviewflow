# -*- coding: utf-8 -*-
"""IRL-3 检索质检 M1 · 基准集与回测 API 钉子（任务书 §3.1 / 设计 §10）。

覆盖：

- 10 项合成基准得到 ``7/8``、待核 1、不适用 1（完整导出）；
- 截断导出 → ``completeness=partial`` + ``result_set_incomplete`` +
  ``ratio_kind=lower_bound``，且未出现的条目不得被判 ``not_matched``；
- 仅命中数（``count_only``）→ ``hit_ratio=null`` + 全部 ``not_evaluable``；
- 重复来源 → ``evidence.duplicate_records==2`` 且只算 1 篇；
- 无 DOI/PMID 条目永不自动 ``matched``；
- 学位论文/期刊冲突 → ``ambiguous`` + ``type_conflict``；
- 过期游标 → 409 ``stale_cursor``；修订冲突 → 409 ``revision_conflict``；
- 上传超限 413 / 类型不符 415；无权限 403；
- ``ambiguous→matched`` 必须带 DOI/PMID/报告身份强证据，且证据必须命中
  **本次上传结果集**里的记录；基准条目自身标识永远不足以自证（D3-3/D3-16）；
- 跨类型（THES vs JOUR）即使同 DOI/同 PMID 也一律 ``type_conflict``（F-5）；
- 非整数的 id/游标 → 结构化 4xx（F-3）；413 信封自洽（F-6）；
- 基准集/运行列表游标绑定数据快照，变更后 409 ``stale_cursor``（F-4）；
- 非截断解析告警不降级完整性（F-2）；
- **回测不写活动筛选与 PRISMA**（设计 §5.6，负向哨兵 + 目录指纹）。

夹具全部由测试代码内嵌字符串生成（不新增二进制夹具）。
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

fixture = tempfile.TemporaryDirectory(prefix="rf_irl3_goal_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import db as db_mod  # noqa: E402
from coscreen import search_quality as quality  # noqa: E402
from coscreen import search_strategy as core  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import DATA_DIR, app  # noqa: E402

# D3-19（规程 §3/§4）：测试只写各自的隔离临时目录，不写硬编码共享目录。
# 交付时若需收集请求/响应样例，显式设置 RF_IRL3_SAMPLES 指向目标目录。
BASE = os.environ.get("RF_IRL3_SAMPLES") or str(
    Path(fixture.name) / "samples")


# ---------------------------------------------------------------------------
# 合成夹具（RIS 文本）
# ---------------------------------------------------------------------------

#: 完整导出：B01–B07 各一行（B07 重复一行）+ 1 条无关记录。
EXPORT_FULL_RIS = """\
TY  - JOUR
TI  - Alpha study of screening tools
AU  - Smith, John
PY  - 2021
AN  - PMID-11111111
ER  - 
TY  - JOUR
TI  - Beta review of methods
AU  - Doe, Jane
PY  - 2020
DO  - 10.1000/beta
ER  - 
TY  - JOUR
TI  - Gamma report on outcomes
AU  - Lee, Ann
PY  - 2019
DO  - 10.1000/gamma
ER  - 
TY  - JOUR
TI  - Delta trial report
AU  - Kim, Bo
PY  - 2018
AN  - KEY4
ER  - 
TY  - JOUR
TI  - Epsilon cohort
AU  - Ray, Cy
PY  - 2017
DO  - 10.1000/epsilon
ER  - 
TY  - JOUR
TI  - Zeta identical title
AU  - Fox, Di
PY  - 2016
ER  - 
TY  - JOUR
TI  - Eta shared identifier
AU  - Ngo, Ed
PY  - 2015
DO  - 10.1000/eta
ER  - 
TY  - JOUR
TI  - Eta shared identifier
AU  - Ngo, Ed
PY  - 2015
DO  - 10.1000/eta
ER  - 
TY  - JOUR
TI  - Unrelated record entirely
AU  - Zed, Al
PY  - 2014
DO  - 10.9999/unrelated
ER  - 
"""

#: 截断导出：只含 B01–B03，末条缺 ER（触发解析器截断告警）。
EXPORT_TRUNCATED_RIS = """\
TY  - JOUR
TI  - Alpha study of screening tools
AU  - Smith, John
PY  - 2021
DO  - 10.1000/alpha
ER  - 
TY  - JOUR
TI  - Beta review of methods
AU  - Doe, Jane
PY  - 2020
DO  - 10.1000/beta
ER  - 
TY  - JOUR
TI  - Gamma report on outcomes
AU  - Lee, Ann
PY  - 2019
DO  - 10.1000/gamma
"""


def benchmark_items() -> list[dict]:
    """B01–B10 合成基准（8 适用：7 检出 + 1 漏项；1 不适用；1 待核）。"""
    return [
        {"pmid": "11111111", "title": "Alpha study of screening tools",
         "authors": "Smith, John", "year": 2021, "item_type": "JOUR",
         "provenance": "数据库导出", "expected_eligibility": "eligible"},
        {"doi": "10.1000/beta", "title": "Beta review of methods",
         "authors": "Doe, Jane", "year": 2020, "item_type": "JOUR",
         "provenance": "数据库导出", "expected_eligibility": "eligible"},
        {"doi": "10.1000/gamma", "title": "Gamma report on outcomes",
         "authors": "Lee, Ann", "year": 2019, "item_type": "JOUR",
         "provenance": "作者提供", "expected_eligibility": "eligible"},
        {"report_id": "KEY4", "title": "Delta trial report",
         "authors": "Kim, Bo", "year": 2018, "item_type": "JOUR",
         "provenance": "手工录入", "expected_eligibility": "eligible"},
        {"doi": "10.1000/epsilon", "title": "Epsilon cohort",
         "authors": "Ray, Cy", "year": 2017, "item_type": "JOUR",
         "provenance": "数据库导出", "expected_eligibility": "eligible"},
        {"title": "Zeta identical title", "authors": "Fox, Di", "year": 2016,
         "item_type": "JOUR", "provenance": "手工录入",
         "expected_eligibility": "eligible"},
        {"doi": "10.1000/eta", "title": "Eta shared identifier",
         "authors": "Ngo, Ed", "year": 2015, "item_type": "JOUR",
         "provenance": "数据库导出", "expected_eligibility": "eligible"},
        {"doi": "10.1000/theta", "title": "Theta missing entirely",
         "authors": "Poe, Fi", "year": 2013, "item_type": "JOUR",
         "provenance": "作者提供", "expected_eligibility": "eligible"},
        {"title": "Iota thesis not in scope", "authors": "Quo, Gi",
         "year": 2012, "item_type": "THES", "provenance": "手工录入",
         "expected_eligibility": "ineligible"},
        {"title": "Kappa unknown study", "authors": "Roe, Hi", "year": 2011,
         "item_type": "JOUR", "provenance": "作者提供",
         "expected_eligibility": "unknown"},
    ]


def _make_user(prefix: str) -> tuple[dict, dict]:
    username = f"{prefix}@example.test"
    user = auth_mod.create_user(username, f"{prefix}-Pass-2026!")
    return user, {"Authorization": "Bearer " +
                  auth_mod.create_access_token(user["id"], user["username"])}


def snapshot_dir(task_dir: Path) -> dict[str, tuple[int, int]]:
    out = {}
    for path in sorted(task_dir.rglob("*")):
        if path.is_file():
            stat = path.stat()
            out[str(path.relative_to(task_dir))] = (stat.st_size, stat.st_mtime_ns)
    return out


def _dump(name: str, payload: object) -> None:
    """把一次真实请求/响应落盘到样例目录（不含令牌/真实用户数据）。"""
    try:
        target = Path(BASE)
        target.mkdir(parents=True, exist_ok=True)
        (target / name).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8")
    except OSError:  # 样例目录不可写不应使测试失败
        pass


class QualityBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.client.__enter__()
        prefix = f"irl3q{cls.__name__.lower()}x"
        cls.owner, cls.auth = _make_user(f"{prefix}-owner")
        cls.member, cls.member_auth = _make_user(f"{prefix}-member")
        cls.outsider, cls.outsider_auth = _make_user(f"{prefix}-outsider")

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def setUp(self):
        response = self.client.post(
            "/api/tasks", json={"name": f"irl3-q-{self._testMethodName}"},
            headers=self.auth)
        self.assertIn(response.status_code, (200, 201), response.text)
        self.task = response.json()["task_id"]
        self.info = tasks_mod.find_task(self.task, DATA_DIR)
        self.task_dir = Path(self.info.dir)
        self.base = f"/api/tasks/{self.task}/search-strategy/quality"
        self.sbase = f"/api/tasks/{self.task}/search-strategy"

    # ---- 共享构造 ------------------------------------------------------
    def _strategy(self) -> int:
        response = self.client.post(
            f"{self.sbase}/strategies",
            json={"title": "main", "database": "pubmed",
                  "query_text": "screening[tiab]"},
            headers=self.auth)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["strategy"]["id"]

    def _benchmark(self, items=None, purpose="term_development") -> int:
        response = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "bench", "purpose": purpose,
                  "items": items if items is not None else benchmark_items()},
            headers=self.auth)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["set_id"]

    def _run(self, set_id: int, strategy_id: int, ris: str | None = None,
             *, completeness="complete", counted_total=None,
             extra: dict | None = None):
        payload = {"strategy_id": strategy_id, "set_id": set_id,
                   "database": "pubmed", "executed_at": "2026-11-01",
                   "completeness": completeness}
        if counted_total is not None:
            payload["counted_total"] = counted_total
        payload.update(extra or {})
        body = json.dumps(payload)
        if ris is None:
            # 仅 payload 字段的 multipart（不产生 file part）——overview 端点
            # 只接受 multipart，纯 form-urlencoded 会被 415 预检拒。
            return self.client.post(
                f"{self.base}/runs",
                files={"payload": (None, body)}, headers=self.auth)
        return self.client.post(
            f"{self.base}/runs",
            files={"payload": (None, body),
                   "file": ("export.ris", ris.encode("utf-8"), "text/plain")},
            headers=self.auth)

    def _items(self, run_id: int) -> dict[str, dict]:
        response = self.client.get(f"{self.base}/runs/{run_id}/items?limit=100",
                                   headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        return {row["benchmark_item_id"]: row for row in response.json()["items"]}

    def _confirm_all_eligible(self, run_id: int) -> None:
        """确认适用性；B06 的弱匹配由用户带强证据人工改 matched。

        B01–B08 标 ``confirmed_eligible``，B09 ``confirmed_ineligible``，
        B10 留 ``unknown``（待核）。B06 仅标题+作者+年份弱匹配 → 必须由用户
        用候选记录的 ``report_id`` 作强证据人工改 ``matched``（D3-3）。
        """
        items = self._items(run_id)
        for item_id in sorted(items):
            ordinal = int(item_id.rsplit("-", 1)[-1])
            row = items[item_id]
            if ordinal <= 8:
                payload = {"expected_revision": row["revision"],
                           "index_status": "confirmed_eligible",
                           "evidence": {"kind": "report_id",
                                        "value": f"ev-{ordinal}"}}
                if ordinal == 6:
                    refs = row.get("candidate_refs") or []
                    self.assertTrue(refs, "B06 应有弱匹配候选记录")
                    payload["match_state"] = "matched"
                    payload["evidence"] = {"kind": "report_id",
                                           "value": refs[0]["ref"]}
            elif ordinal == 9:
                payload = {"expected_revision": row["revision"],
                           "index_status": "confirmed_ineligible",
                           "evidence": {"kind": "report_id",
                                        "value": f"ev-{ordinal}"}}
            else:
                continue
            response = self.client.put(
                f"{self.base}/runs/{run_id}/items/{item_id}", json=payload,
                headers=self.auth)
            self.assertEqual(response.status_code, 200, response.text)


# ---------------------------------------------------------------------------
# 1. 10 项基准 · 完整导出
# ---------------------------------------------------------------------------

class FullExportPins(QualityBase):
    def test_ten_item_benchmark_reports_seven_of_eight(self):
        strategy = self._strategy()
        set_id = self._benchmark()
        created = self._run(set_id, strategy, EXPORT_FULL_RIS)
        self.assertEqual(created.status_code, 201, created.text)
        run_id = created.json()["quality_run_id"]
        self._confirm_all_eligible(run_id)

        detail = self.client.get(f"{self.base}/runs/{run_id}",
                                 headers=self.auth)
        self.assertEqual(detail.status_code, 200, detail.text)
        summary = detail.json()["summary"]
        _dump("runs.create.full_export.ok.json",
              {"status": created.status_code,
               "summary": summary,
               "quality_run_id": run_id})
        self.assertEqual(summary["matched"], 7)
        self.assertEqual(summary["eligible"], 8)
        self.assertEqual(summary["not_matched"], 1)      # B08 确认漏项
        self.assertEqual(summary["ineligible"], 1)       # B09 不适用
        self.assertEqual(summary["unknown"], 1)          # B10 待核
        self.assertEqual(summary["pending"], 1)
        self.assertEqual(summary["hit_ratio"],
                         {"numerator": 7, "denominator": 8, "text": "7/8"})
        self.assertEqual(summary["ratio_kind"], "confirmed")
        self.assertFalse(summary["result_set_incomplete"])
        self.assertEqual(summary["completeness"], "complete")

    def test_repeat_source_counts_once_with_duplicate_evidence(self):
        strategy = self._strategy()
        set_id = self._benchmark()
        run_id = self._run(set_id, strategy, EXPORT_FULL_RIS).json()[
            "quality_run_id"]
        items = self._items(run_id)
        # B07（ordinal 7）在导出里出现两行同一 DOI。
        b07 = items[f"bi-{set_id}-7"]
        self.assertEqual(b07["match_state"], "matched")
        self.assertEqual(b07["reason_code"], "doi_equal")
        self.assertEqual(b07["evidence"]["duplicate_records"], 2)
        matched = [row for row in items.values() if row["match_state"] == "matched"]
        self.assertEqual(len(matched), 6)  # 未确认适用前 matched 仅逐篇状态汇总
        # B01 只有 PMID 命中（导出记录无 DOI），必须 pmid_equal
        b01 = items[f"bi-{set_id}-1"]
        self.assertEqual(b01["match_state"], "matched")
        self.assertEqual(b01["reason_code"], "pmid_equal")

    def test_title_only_item_is_ambiguous_never_matched(self):
        strategy = self._strategy()
        set_id = self._benchmark()
        run_id = self._run(set_id, strategy, EXPORT_FULL_RIS).json()[
            "quality_run_id"]
        items = self._items(run_id)
        b06 = items[f"bi-{set_id}-6"]  # 仅标题+作者+年份，无 DOI/PMID
        self.assertEqual(b06["match_state"], "ambiguous")
        self.assertEqual(b06["reason_code"], "title_author_year_match")
        # B10 无 DOI/PMID，标题与导出近似但不同 → 绝不 matched
        b10 = items[f"bi-{set_id}-10"]
        self.assertNotEqual(b10["match_state"], "matched")


# ---------------------------------------------------------------------------
# 2. 截断导出 / 仅命中数
# ---------------------------------------------------------------------------

class IncompleteExportPins(QualityBase):
    def test_truncated_export_is_lower_bound_and_never_not_matched(self):
        strategy = self._strategy()
        set_id = self._benchmark()
        created = self._run(set_id, strategy, EXPORT_TRUNCATED_RIS)
        self.assertEqual(created.status_code, 201, created.text)
        payload = created.json()
        summary = payload["summary"]
        self.assertEqual(summary["completeness"], "partial")
        self.assertTrue(summary["result_set_incomplete"])
        self.assertIn("search_quality.result_set_incomplete",
                      [issue["code"] for issue in summary["issues"]])
        items = self._items(payload["quality_run_id"])
        for item_id, row in items.items():
            ordinal = int(item_id.rsplit("-", 1)[-1])
            if ordinal >= 4:
                self.assertNotEqual(
                    row["match_state"], "not_matched",
                    f"{item_id} 在部分导出中不得判 not_matched")
        # 确认适用性后再看比例：部分导出 → 下限语义
        for item_id in sorted(items):
            ordinal = int(item_id.rsplit("-", 1)[-1])
            row = items[item_id]
            if ordinal > 8:
                continue
            response = self.client.put(
                f"{self.base}/runs/{payload['quality_run_id']}/items/{item_id}",
                json={"expected_revision": row["revision"],
                      "index_status": "confirmed_eligible"
                      if ordinal <= 8 else "confirmed_ineligible",
                      "evidence": {"kind": "report_id", "value": f"ev-{ordinal}"}},
                headers=self.auth)
            self.assertEqual(response.status_code, 200, response.text)
        after = self.client.get(
            f"{self.base}/runs/{payload['quality_run_id']}",
            headers=self.auth).json()["summary"]
        _dump("runs.create.truncated.ok.json",
              {"summary_before_confirm": summary, "summary_after_confirm": after})
        self.assertEqual(after["ratio_kind"], "lower_bound")
        self.assertTrue(after["result_set_incomplete"])
        self.assertIsNotNone(after["hit_ratio"])
        self.assertLess(after["eligible"], 8, "the truncated export has unevaluable references")
        self.assertEqual(after["hit_ratio"]["denominator"], 8)
        self.assertEqual(after["hit_ratio"]["numerator"], after["matched"])

    def test_non_truncation_warning_does_not_downgrade_completeness(self):
        """来源键降级等非截断告警不得把完整导出降为 partial（A 的 F-2）。

        完整 RIS，仅一条 ``AN`` 是 Zotero 自由文本 → 解析器报「来源键降级」；
        完整性仍须是 ``complete``、``ratio_kind=confirmed``，真实漏项 B08 仍判
        ``not_matched``（而不是被吞成 ``not_evaluable``）。
        """
        strategy = self._strategy()
        set_id = self._benchmark()
        ris = EXPORT_FULL_RIS.replace(
            "AU  - Smith, John\nPY  - 2021\nAN  - PMID-11111111",
            "AU  - Smith, John\nPY  - 2021\n"
            "AN  - Zotero archive location free text")
        body = self._run(set_id, strategy, ris)
        self.assertEqual(body.status_code, 201, body.text)
        payload = body.json()
        summary = payload["summary"]
        _dump("runs.create.non_truncation_warning.ok.json", payload)
        self.assertEqual(summary["completeness"], "complete")
        self.assertEqual(summary["ratio_kind"], "confirmed")
        self.assertFalse(summary["result_set_incomplete"])
        # 非截断告警如实附带（不改变判定）
        warning_issues = [issue for issue in summary["issues"]
                          if issue["code"] == "search_quality.parse_warning"]
        self.assertTrue(warning_issues, summary["issues"])
        self.assertGreaterEqual(warning_issues[0]["params"]["count"], 1)
        items = self._items(payload["quality_run_id"])
        b08 = items[f"bi-{set_id}-8"]
        self.assertEqual(b08["match_state"], "not_matched")
        run_id = payload["quality_run_id"]
        self._confirm_all_eligible(run_id)
        updated = self.client.get(f"{self.base}/runs/{run_id}", headers=self.auth).json()
        self.assertEqual([issue for issue in updated["summary"]["issues"]
                          if issue["code"] == "search_quality.parse_warning"], warning_issues)

    def test_truncation_marker_still_downgrades(self):
        """截断告警仍降级（F-2 的边界：只有截断类才降级）。"""
        from coscreen import search_quality as quality_mod

        self.assertTrue(quality_mod._is_truncation_warning(
            "x.ris 第 3 条记录（自第 9 行起）缺少结束标签 ER（正确写法为两个空格: "
            "\"ER  -\"），该条记录未被导入；前面已完整的记录照常入库。"))
        self.assertTrue(quality_mod._is_truncation_warning(
            "x.ris 第 4 行出现新的 TY 标签，但第 1 行起的记录尚未以 \"ER  -\" 结束"))
        self.assertFalse(quality_mod._is_truncation_warning(
            "RIS 第 1 条记录：来源键 'Zotero archive location free text' "
            "为自由文本/序号形态（含空白或短纯数字），不是全局稳定标识"))

    def test_count_only_run_yields_null_ratio_and_not_evaluable(self):
        strategy = self._strategy()
        set_id = self._benchmark()
        created = self._run(set_id, strategy, None, completeness="count_only",
                            counted_total=42)
        self.assertEqual(created.status_code, 201, created.text)
        payload = created.json()
        _dump("runs.create.count_only.ok.json", payload)
        summary = payload["summary"]
        self.assertIsNone(summary["hit_ratio"])
        self.assertEqual(summary["ratio_kind"], "unavailable")
        self.assertEqual(summary["completeness"], "count_only")
        self.assertEqual(summary["counted_total"], 42)
        items = self._items(payload["quality_run_id"])
        self.assertTrue(items)
        for row in items.values():
            self.assertEqual(row["match_state"], "not_evaluable")
            self.assertEqual(row["reason_code"], "result_set_not_provided")

    def test_count_only_requires_counted_total(self):
        strategy = self._strategy()
        set_id = self._benchmark()
        response = self._run(set_id, strategy, None, completeness="count_only")
        self.assertEqual(response.status_code, 400, response.text)
        _dump("runs.create.count_only_missing_total.err.json", response.json())
        self.assertEqual(response.json()["detail"]["error_code"],
                         "counted_total_required")


# ---------------------------------------------------------------------------
# 3. 类型冲突 / 无标识符
# ---------------------------------------------------------------------------

class ConflictPins(QualityBase):
    def test_thesis_versus_journal_same_title_is_type_conflict(self):
        strategy = self._strategy()
        items = [{"title": "Shared doctoral title", "authors": "Moss, Ivy",
                  "year": 2014, "item_type": "THES",
                  "expected_eligibility": "eligible"}]
        set_id = self._benchmark(items)
        ris = ("TY  - JOUR\nTI  - Shared doctoral title\nAU  - Moss, Ivy\n"
               "PY  - 2014\nDO  - 10.1000/journal\nER  - \n")
        run_id = self._run(set_id, strategy, ris).json()["quality_run_id"]
        item = self._items(run_id)[f"bi-{set_id}-1"]
        self.assertEqual(item["match_state"], "ambiguous")
        self.assertEqual(item["reason_code"], "type_conflict")
        # 类型冲突不进分子：确认适用后 hit_ratio 仍是 0/1
        put = self.client.put(
            f"{self.base}/runs/{run_id}/items/bi-{set_id}-1",
            json={"expected_revision": item["revision"],
                  "index_status": "confirmed_eligible",
                  "evidence": {"kind": "report_id", "value": "ev-1"}},
            headers=self.auth)
        self.assertEqual(put.status_code, 200, put.text)
        _dump("runs.items.type_conflict.ok.json", put.json())
        self.assertEqual(put.json()["summary"]["hit_ratio"],
                         {"numerator": 0, "denominator": 1, "text": "0/1"})


# ---------------------------------------------------------------------------
# 4. 人工确认与强证据（D3-3）
# ---------------------------------------------------------------------------

class EvidencePins(QualityBase):
    def test_ambiguous_to_matched_requires_strong_evidence(self):
        strategy = self._strategy()
        set_id = self._benchmark()
        run_id = self._run(set_id, strategy, EXPORT_FULL_RIS).json()[
            "quality_run_id"]
        items = self._items(run_id)
        b06 = items[f"bi-{set_id}-6"]
        # 无证据 → 400 evidence_required
        missing = self.client.put(
            f"{self.base}/runs/{run_id}/items/{b06['benchmark_item_id']}",
            json={"expected_revision": b06["revision"],
                  "match_state": "matched"}, headers=self.auth)
        self.assertEqual(missing.status_code, 400, missing.text)
        _dump("runs.items.evidence_required.err.json", missing.json())
        self.assertEqual(missing.json()["detail"]["error_code"],
                         "evidence_required")
        # 非强证据（attachment）→ 400
        weak = self.client.put(
            f"{self.base}/runs/{run_id}/items/{b06['benchmark_item_id']}",
            json={"expected_revision": b06["revision"],
                  "match_state": "matched",
                  "evidence": {"kind": "attachment", "value": "file.pdf"}},
            headers=self.auth)
        self.assertEqual(weak.status_code, 400, weak.text)
        self.assertEqual(weak.json()["detail"]["error_code"],
                         "evidence_required")
        # 强证据但身份对不上 → 400
        mismatch = self.client.put(
            f"{self.base}/runs/{run_id}/items/{b06['benchmark_item_id']}",
            json={"expected_revision": b06["revision"],
                  "match_state": "matched",
                  "evidence": {"kind": "doi", "value": "10.1000/not-here"}},
            headers=self.auth)
        self.assertEqual(mismatch.status_code, 400, mismatch.text)
        # 无关联记录的自证（PMID-11111111 属于同集合的 B01，不是 B06 的标识，
        # 且不是 B06 的候选记录）→ 400（D3-26：只命中别的记录不能抬分子）
        foreign = self.client.put(
            f"{self.base}/runs/{run_id}/items/{b06['benchmark_item_id']}",
            json={"expected_revision": b06["revision"],
                  "match_state": "matched",
                  "evidence": {"kind": "pmid", "value": "11111111"}},
            headers=self.auth)
        self.assertEqual(foreign.status_code, 400, foreign.text)
        self.assertEqual(foreign.json()["detail"]["error_code"],
                         "evidence_required")
        self.assertEqual(foreign.json()["detail"]["params"].get("reason"),
                         "identifier_mismatch")
        # 强证据走「候选确认」：B06 的弱匹配候选记录 REPORT 身份 → 200
        candidates = b06.get("candidate_refs") or []
        self.assertTrue(candidates, "B06 应有弱匹配候选记录")
        ok = self.client.put(
            f"{self.base}/runs/{run_id}/items/{b06['benchmark_item_id']}",
            json={"expected_revision": b06["revision"],
                  "match_state": "matched",
                  "evidence": {"kind": "report_id",
                               "value": candidates[0]["ref"]}},
            headers=self.auth)
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(ok.json()["item"]["match_state"], "matched")
        _dump("runs.items.matched_with_evidence.ok.json", ok.json())

    def test_matched_with_benchmark_own_doi_is_rejected(self):
        """基准条目**自身**的 DOI 不足以证明已找回（D3-16 / A 的 F-1）。

        最危险路径：条目的 DOI 在本次导出里根本没出现（``not_matched``），
        人工用条目自己的 DOI 提交 → 必须 400，且分子不得因此抬高。
        """
        strategy = self._strategy()
        set_id = self._benchmark()
        run_id = self._run(set_id, strategy, EXPORT_FULL_RIS).json()[
            "quality_run_id"]
        items = self._items(run_id)
        b08 = items[f"bi-{set_id}-8"]        # DOI 10.1000/theta，导出中没有
        self.assertEqual(b08["match_state"], "not_matched")
        rejected = self.client.put(
            f"{self.base}/runs/{run_id}/items/{b08['benchmark_item_id']}",
            json={"expected_revision": b08["revision"],
                  "match_state": "matched",
                  "evidence": {"kind": "doi", "value": "10.1000/theta"}},
            headers=self.auth)
        self.assertEqual(rejected.status_code, 400, rejected.text)
        self.assertEqual(rejected.json()["detail"]["error_code"],
                         "evidence_required")
        self.assertEqual(rejected.json()["detail"]["params"].get("reason"),
                         "identifier_mismatch")
        _dump("runs.items.own_doi_rejected.err.json", rejected.json())
        # 确认适用后分子仍为 0（自证没有把 0/N 抬成 1/N）
        confirmed = self.client.put(
            f"{self.base}/runs/{run_id}/items/{b08['benchmark_item_id']}",
            json={"expected_revision": b08["revision"],
                  "index_status": "confirmed_eligible",
                  "evidence": {"kind": "report_id", "value": "ev-8"}},
            headers=self.auth)
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertEqual(confirmed.json()["summary"]["hit_ratio"]["numerator"], 0)

    def test_ambiguous_item_own_doi_is_rejected_but_record_doi_accepted(self):
        """弱匹配条目：自身 DOI 被拒；**条目自身标识且结果集确有该记录**才可。"""
        strategy = self._strategy()
        # 条目标题与导出 Alpha 一致，但自带一个导出里没有的 DOI → doi_conflict
        items = [{"doi": "10.8000/own-only",
                  "title": "Alpha study of screening tools",
                  "authors": "Smith, John", "year": 2021, "item_type": "JOUR",
                  "expected_eligibility": "eligible"}]
        set_id = self._benchmark(items)
        run_id = self._run(set_id, strategy, EXPORT_FULL_RIS).json()[
            "quality_run_id"]
        row = self._items(run_id)[f"bi-{set_id}-1"]
        self.assertEqual(row["match_state"], "ambiguous")
        own = self.client.put(
            f"{self.base}/runs/{run_id}/items/{row['benchmark_item_id']}",
            json={"expected_revision": row["revision"],
                  "match_state": "matched",
                  "evidence": {"kind": "doi", "value": "10.8000/own-only"}},
            headers=self.auth)
        self.assertEqual(own.status_code, 400, own.text)
        self.assertEqual(own.json()["detail"]["params"].get("reason"),
                         "identifier_mismatch")
        # 导出里确实存在但**不是该条目自身标识**、也不是其候选记录的 DOI
        # （B02 记录 10.1000/beta）→ 仍 400
        foreign = self.client.put(
            f"{self.base}/runs/{run_id}/items/{row['benchmark_item_id']}",
            json={"expected_revision": row["revision"],
                  "match_state": "matched",
                  "evidence": {"kind": "doi", "value": "10.1000/beta"}},
            headers=self.auth)
        self.assertEqual(foreign.status_code, 400, foreign.text)
        self.assertEqual(foreign.json()["detail"]["params"].get("reason"),
                         "identifier_mismatch")
        # 弱匹配候选记录的报告身份（服务端算出的候选）→ 200（候选确认路径）
        candidates = row.get("candidate_refs") or []
        self.assertTrue(candidates, "该条目应有弱匹配候选记录")
        real = self.client.put(
            f"{self.base}/runs/{run_id}/items/{row['benchmark_item_id']}",
            json={"expected_revision": row["revision"],
                  "match_state": "matched",
                  "evidence": {"kind": "report_id",
                               "value": candidates[0]["ref"]}},
            headers=self.auth)
        self.assertEqual(real.status_code, 200, real.text)
        self.assertEqual(real.json()["item"]["match_state"], "matched")
        _dump("runs.items.record_evidence.ok.json", real.json())

    def test_cross_type_same_doi_is_never_auto_matched(self):
        """同 DOI / 同 PMID 但类型不同（THES vs JOUR）→ 一律 type_conflict（A 的 F-5）。"""
        strategy = self._strategy()
        items = [{"doi": "10.1200/same", "pmid": "90909090",
                  "title": "Cross type dissertation",
                  "authors": "Lund, Kai", "year": 2015, "item_type": "THES",
                  "expected_eligibility": "eligible"}]
        set_id = self._benchmark(items)
        for label, ris in (
            ("doi", "TY  - JOUR\nTI  - Cross type dissertation\n"
                    "AU  - Lund, Kai\nPY  - 2015\nDO  - 10.1200/same\nER  - \n"),
            ("pmid", "TY  - JOUR\nTI  - Cross type dissertation\n"
                     "AU  - Lund, Kai\nPY  - 2015\nAN  - PMID-90909090\nER  - \n"),
        ):
            with self.subTest(kind=label):
                run_id = self._run(set_id, strategy, ris).json()[
                    "quality_run_id"]
                row = self._items(run_id)[f"bi-{set_id}-1"]
                self.assertEqual(row["match_state"], "ambiguous", row)
                self.assertEqual(row["reason_code"], "type_conflict", row)
                _dump(f"runs.items.cross_type_{label}.ok.json", row)


class StrongEvidenceIdentityPins(QualityBase):
    """D3-26/N3：强证据必须能与**条目自身标识**对上，不能靠无关记录抬高分子。"""

    #: 两个完全未出现在导出里的条目（0/2 起点）。
    GHOST_ITEMS = [
        {"doi": "10.8888/ghost", "title": "Ghost record one",
         "authors": "Able, Ann", "year": 2001, "item_type": "JOUR",
         "expected_eligibility": "eligible"},
        {"doi": "10.7777/ghost-two", "title": "Ghost record two",
         "authors": "Baker, Bob", "year": 2002, "item_type": "JOUR",
         "expected_eligibility": "eligible"},
    ]

    def test_unrelated_record_identifiers_cannot_lift_absent_items(self):
        """无关记录的 DOI/PMID 提交给未出现条目 → 400，分子仍 0/2（红→绿）。"""
        strategy = self._strategy()
        set_id = self._benchmark(self.GHOST_ITEMS)
        run_id = self._run(set_id, strategy, EXPORT_FULL_RIS).json()[
            "quality_run_id"]
        items = self._items(run_id)
        first = items[f"bi-{set_id}-1"]
        second = items[f"bi-{set_id}-2"]
        self.assertEqual(first["match_state"], "not_matched")
        self.assertEqual(second["match_state"], "not_matched")
        # 先确认适用，让它们进入分母
        for row in (first, second):
            confirmed = self.client.put(
                f"{self.base}/runs/{run_id}/items/{row['benchmark_item_id']}",
                json={"expected_revision": row["revision"],
                      "index_status": "confirmed_eligible",
                      "evidence": {"kind": "report_id",
                                   "value": f"ev-{row['benchmark_item_id']}"}},
                headers=self.auth)
            self.assertEqual(confirmed.status_code, 200, confirmed.text)
        baseline = self.client.get(f"{self.base}/runs/{run_id}",
                                   headers=self.auth).json()["summary"]
        self.assertEqual(baseline["hit_ratio"]["text"], "0/2")
        # 导出里一条无关记录的 DOI（10.9999/unrelated）→ 400
        doi_attempt = self.client.put(
            f"{self.base}/runs/{run_id}/items/{first['benchmark_item_id']}",
            json={"expected_revision": 2, "match_state": "matched",
                  "evidence": {"kind": "doi", "value": "10.9999/unrelated"}},
            headers=self.auth)
        self.assertEqual(doi_attempt.status_code, 400, doi_attempt.text)
        self.assertEqual(doi_attempt.json()["detail"]["error_code"],
                         "evidence_required")
        self.assertEqual(doi_attempt.json()["detail"]["params"].get("reason"),
                         "identifier_mismatch")
        _dump("runs.items.unrelated_doi_rejected.err.json",
              doi_attempt.json())
        # 导出里另一条无关记录的 PMID（11111111，属于 B01）→ 400
        pmid_attempt = self.client.put(
            f"{self.base}/runs/{run_id}/items/{second['benchmark_item_id']}",
            json={"expected_revision": 2, "match_state": "matched",
                  "evidence": {"kind": "pmid", "value": "11111111"}},
            headers=self.auth)
        self.assertEqual(pmid_attempt.status_code, 400, pmid_attempt.text)
        self.assertEqual(pmid_attempt.json()["detail"]["params"].get("reason"),
                         "identifier_mismatch")
        # 条目自身的 DOI 也不在结果集里（未出现）→ 400（强证据路径 ② 要求
        # 结果集确有该标识）
        own_attempt = self.client.put(
            f"{self.base}/runs/{run_id}/items/{first['benchmark_item_id']}",
            json={"expected_revision": 2, "match_state": "matched",
                  "evidence": {"kind": "doi", "value": "10.8888/ghost"}},
            headers=self.auth)
        self.assertEqual(own_attempt.status_code, 400, own_attempt.text)
        self.assertEqual(own_attempt.json()["detail"]["params"].get("reason"),
                         "identifier_mismatch")
        # 计数不变：仍 0/2
        after = self.client.get(f"{self.base}/runs/{run_id}",
                                headers=self.auth).json()["summary"]
        self.assertEqual(after["hit_ratio"], {"numerator": 0, "denominator": 2,
                                              "text": "0/2"})
        self.assertEqual(after["matched"], 0)

    def test_normalized_own_identifier_confirmed_by_result_set(self):
        """条目自身标识只因规范化形态不同而漏配 → 人工确认后 matched，分子 +1。

        自动匹配的报告号比较是**精确字符串**（``KEY-Z`` vs 导出记录的
        ``key-z``），因此该条目落在 ``ambiguous``；人工强证据按规范化（折叠
        空白 + casefold）比较，条目自身报告号与结果集记录命中 → 路径 ② 成立。
        """
        strategy = self._strategy()
        items = [{"report_id": "  KEY-Z ", "title": "Whitespace identity study",
                  "authors": "Coder, Cam", "year": 2013, "item_type": "JOUR",
                  "expected_eligibility": "eligible"}]
        set_id = self._benchmark(items)
        ris = ("TY  - JOUR\nTI  - Whitespace identity study\n"
               "AU  - Coder, Cam\nPY  - 2013\n"
               "AN  - key-z\nER  - \n")
        run_id = self._run(set_id, strategy, ris).json()["quality_run_id"]
        row = self._items(run_id)[f"bi-{set_id}-1"]
        # 自动匹配因报告号大小写不同而未命中（弱匹配 → 待核）
        self.assertEqual(row["match_state"], "ambiguous", row)
        confirmed = self.client.put(
            f"{self.base}/runs/{run_id}/items/{row['benchmark_item_id']}",
            json={"expected_revision": row["revision"],
                  "index_status": "confirmed_eligible",
                  "match_state": "matched",
                  "evidence": {"kind": "report_id", "value": "KEY-Z"}},
            headers=self.auth)
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertEqual(confirmed.json()["item"]["match_state"], "matched")
        self.assertEqual(confirmed.json()["summary"]["hit_ratio"]["text"],
                         "1/1")
        _dump("runs.items.normalized_own_identifier.ok.json",
              confirmed.json())

    def test_own_identifier_absent_from_result_set_stays_rejected(self):
        """条目自身标识规范化后仍不在结果集 → 400（路径 ② 的第二条件）。"""
        strategy = self._strategy()
        items = [{"doi": "10.5000/NotInExport", "item_type": "JOUR",
                  "title": "Absent DOI study", "year": 2020,
                  "expected_eligibility": "eligible"}]
        set_id = self._benchmark(items)
        ris = ("TY  - JOUR\nTI  - Absent DOI study\nAU  - Someone, Sam\n"
               "PY  - 2020\nDO  - 10.6000/other\nER  - \n")
        run_id = self._run(set_id, strategy, ris).json()["quality_run_id"]
        row = self._items(run_id)[f"bi-{set_id}-1"]
        result = self.client.put(
            f"{self.base}/runs/{run_id}/items/{row['benchmark_item_id']}",
            json={"expected_revision": row["revision"],
                  "match_state": "matched",
                  "evidence": {"kind": "doi", "value": "https://doi.org/10.5000/notinexport"}},
            headers=self.auth)
        self.assertEqual(result.status_code, 400, result.text)
        self.assertEqual(result.json()["detail"]["params"].get("reason"),
                         "identifier_mismatch")

    # ---- D3-29：标识冲突的候选记录永不可确认（第四次复审 N3-A） ----------
    @staticmethod
    def _ris(*records: tuple) -> str:
        """(title, authors, year, doi, pmid) 或 (title, authors, year, doi,
        pmid, item_type) → RIS 文本。"""
        return "".join(
            f"TY  - {record[5] if len(record) > 5 else 'JOUR'}\n"
            f"TI  - {record[0]}\nAU  - {record[1]}\nPY  - {record[2]}\n"
            + (f"DO  - {record[3]}\n" if record[3] else "")
            + (f"AN  - {record[4]}\n" if record[4] else "") + "ER  - \n"
            for record in records)

    def _ghost_row(self, set_id: int, run_id: int, ordinal: int = 1) -> dict:
        row = self._items(run_id)[f"bi-{set_id}-{ordinal}"]
        confirmed = self.client.put(
            f"{self.base}/runs/{run_id}/items/{row['benchmark_item_id']}",
            json={"expected_revision": row["revision"],
                  "index_status": "confirmed_eligible",
                  "evidence": {"kind": "report_id",
                               "value": f"ev-{row['benchmark_item_id']}"}},
            headers=self.auth)
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        return self._items(run_id)[f"bi-{set_id}-{ordinal}"]

    def _attempt_match(self, run_id: int, row: dict, kind: str, value: str):
        return self.client.put(
            f"{self.base}/runs/{run_id}/items/{row['benchmark_item_id']}",
            json={"expected_revision": row["revision"],
                  "match_state": "matched",
                  "evidence": {"kind": kind, "value": value}},
            headers=self.auth)

    def _assert_ratio(self, run_id: int, numerator: int,
                      denominator: int) -> None:
        summary = self.client.get(f"{self.base}/runs/{run_id}",
                                  headers=self.auth).json()["summary"]
        self.assertEqual(summary["hit_ratio"],
                         {"numerator": numerator, "denominator": denominator,
                          "text": f"{numerator}/{denominator}"})
        self.assertEqual(summary["matched"], numerator)

    def test_pmid_conflict_candidate_cannot_confirm_absent_item(self):
        """夹具 A：条目 PMID 与候选记录 PMID 相异 → 用候选 PMID 确认必须 400。

        「两边都有 PMID 但不同」恰是标识相异的证据；旧实现把它算作候选并放行
        （0/1 → 1/1）。D3-29：带 ``pmid_conflict`` 的记录永不可确认。
        """
        strategy = self._strategy()
        items = [{"pmid": "33333333", "title": "Ghost pmid study",
                  "authors": "Able, Ann", "year": 2001, "item_type": "JOUR",
                  "expected_eligibility": "eligible"}]
        set_id = self._benchmark(items)
        ris = self._ris(("Unrelated record entirely", "Zed, Al", 2014,
                         "10.9999/unrelated", "PMID-22222222"))
        run_id = self._run(set_id, strategy, ris).json()["quality_run_id"]
        row = self._ghost_row(set_id, run_id)
        self.assertEqual(row["match_state"], "ambiguous", row)
        self.assertEqual(row["reason_code"], "pmid_conflict", row)
        attempt = self._attempt_match(run_id, row, "pmid", "22222222")
        self.assertEqual(attempt.status_code, 400, attempt.text)
        self.assertEqual(attempt.json()["detail"]["error_code"],
                         "evidence_required")
        self.assertEqual(attempt.json()["detail"]["params"].get("reason"),
                         "identifier_conflict")
        self.assertEqual(attempt.json()["detail"]["params"].get("field"),
                         "pmid")
        self._assert_ratio(run_id, 0, 1)

    def test_pmid_only_ghosts_cannot_be_confirmed_by_export_pmid(self):
        """夹具 B：条目只有 PMID、导出只有无关记录 → 无关 PMID 不得确认 0/2。"""
        strategy = self._strategy()
        items = [{"pmid": "33333333", "title": "Ghost only pmid one",
                  "authors": "Able, Ann", "year": 2001, "item_type": "JOUR",
                  "expected_eligibility": "eligible"},
                 {"pmid": "44444444", "title": "Ghost only pmid two",
                  "authors": "Baker, Bob", "year": 2002, "item_type": "JOUR",
                  "expected_eligibility": "eligible"}]
        set_id = self._benchmark(items)
        ris = self._ris(("Wholly unrelated entry", "Zed, Al", 2014, "",
                         "PMID-99999999"))
        run_id = self._run(set_id, strategy, ris).json()["quality_run_id"]
        first = self._ghost_row(set_id, run_id, 1)
        second = self._ghost_row(set_id, run_id, 2)
        self.assertEqual(first["reason_code"], "pmid_conflict", first)
        self.assertEqual(second["reason_code"], "pmid_conflict", second)
        for row in (first, second):
            attempt = self._attempt_match(run_id, row, "pmid", "99999999")
            self.assertEqual(attempt.status_code, 400, attempt.text)
            self.assertEqual(attempt.json()["detail"]["params"].get("reason"),
                             "identifier_conflict")
        self._assert_ratio(run_id, 0, 2)

    def test_wide_conflict_candidate_pool_does_not_leak_a_confirmable_doi(self):
        """夹具 C：候选池 5 条无关记录，用其中一条的 DOI 也不得确认。"""
        strategy = self._strategy()
        items = [{"pmid": "55555555", "title": "Ghost wide pool study",
                  "authors": "Able, Ann", "year": 2001, "item_type": "JOUR",
                  "expected_eligibility": "eligible"}]
        set_id = self._benchmark(items)
        ris = self._ris(*(("Unrelated pool record %d" % index, "Zed, Al", 2014,
                           "10.7000/unrel%d" % index, "PMID-9000000%d" % index)
                          for index in range(1, 6)))
        run_id = self._run(set_id, strategy, ris).json()["quality_run_id"]
        row = self._ghost_row(set_id, run_id)
        self.assertEqual(row["reason_code"], "pmid_conflict", row)
        self.assertEqual(len(row.get("candidate_refs") or []), 5, row)
        attempt = self._attempt_match(run_id, row, "doi", "10.7000/unrel4")
        self.assertEqual(attempt.status_code, 400, attempt.text)
        self.assertEqual(attempt.json()["detail"]["params"].get("reason"),
                         "identifier_conflict")
        self._assert_ratio(run_id, 0, 1)

    def test_doi_conflict_candidate_cannot_confirm_same_title_item(self):
        """夹具 D：标题相同但 DOI 相异 → 候选 DOI 不得确认（doi_conflict）。"""
        strategy = self._strategy()
        items = [{"doi": "10.9000/same", "title": "Shared title study",
                  "authors": "Able, Ann", "year": 2001, "item_type": "JOUR",
                  "expected_eligibility": "eligible"}]
        set_id = self._benchmark(items)
        ris = self._ris(("Shared title study", "Zed, Al", 2014,
                         "10.9000/different", ""))
        run_id = self._run(set_id, strategy, ris).json()["quality_run_id"]
        row = self._ghost_row(set_id, run_id)
        self.assertEqual(row["match_state"], "ambiguous", row)
        self.assertEqual(row["reason_code"], "doi_conflict", row)
        attempt = self._attempt_match(run_id, row, "doi", "10.9000/different")
        self.assertEqual(attempt.status_code, 400, attempt.text)
        self.assertEqual(attempt.json()["detail"]["params"].get("reason"),
                         "identifier_conflict")
        self.assertEqual(attempt.json()["detail"]["params"].get("field"),
                         "doi")
        self._assert_ratio(run_id, 0, 1)

    def test_weak_match_without_conflicts_stays_confirmable(self):
        """D3-29 正向控制：无冲突标识的弱匹配候选仍可人工确认（路径 ii）。

        条目不带任何标识，导出记录题名+第一作者+年份一致（服务端判定
        ``title_author_year_match``）→ 用候选记录的报告号确认 → 200 matched。
        """
        strategy = self._strategy()
        items = [{"title": "Title author year only study",
                  "authors": "Mallory, Mia", "year": 1999, "item_type": "JOUR",
                  "expected_eligibility": "eligible"}]
        set_id = self._benchmark(items)
        ris = self._ris(("Title author year only study", "Mallory, Mia", 1999,
                         "", ""))
        run_id = self._run(set_id, strategy, ris).json()["quality_run_id"]
        row = self._ghost_row(set_id, run_id)
        self.assertEqual(row["match_state"], "ambiguous", row)
        self.assertEqual(row["reason_code"], "title_author_year_match", row)
        refs = row.get("candidate_refs") or []
        self.assertTrue(refs, "弱匹配候选必须存在")
        attempt = self._attempt_match(run_id, row, "report_id", refs[0]["ref"])
        self.assertEqual(attempt.status_code, 200, attempt.text)
        self.assertEqual(attempt.json()["item"]["match_state"], "matched")
        self._assert_ratio(run_id, 1, 1)

    # ---- D3-35：同一 key 的全部候选必须都相容（第五次复审 补A/应修5） ----
    def test_same_ref_with_any_conflicting_record_is_not_confirmable(self):
        """同 ref 下一条弱匹配、一条 type_conflict → 用该 ref 确认必须 400。

        旧实现取「第一条匹配 ref 的 verdict」，冲突记录被同 ref 的弱匹配
        记录代表（200 → 1/1）。D3-35：同一 key 下所有候选记录必须全部
        相容才放行；任一冲突即拒（指出冲突的那条），计数不变。
        """
        strategy = self._strategy()
        items = [{"title": "Shared ref mixed study",
                  "authors": "Mallory, Mia", "year": 1999, "item_type": "JOUR",
                  "expected_eligibility": "eligible"}]
        set_id = self._benchmark(items)
        ris = self._ris(("Shared ref mixed study", "Mallory, Mia", 1999, "",
                         "KEY-M"),
                        ("Shared ref mixed study", "Mallory, Mia", 1999, "",
                         "KEY-M", "THES"))
        run_id = self._run(set_id, strategy, ris).json()["quality_run_id"]
        row = self._ghost_row(set_id, run_id)
        refs = row.get("candidate_refs") or []
        self.assertEqual(len(refs), 2, row)
        self.assertEqual(refs[0].get("verdict"), "title_author_year_match",
                         refs)
        self.assertEqual(refs[1].get("verdict"), "type_conflict", refs)
        attempt = self._attempt_match(run_id, row, "report_id", "KEY-M")
        self.assertEqual(attempt.status_code, 400, attempt.text)
        self.assertEqual(attempt.json()["detail"]["params"].get("reason"),
                         "identifier_conflict")
        self.assertEqual(attempt.json()["detail"]["params"].get("conflict"),
                         "type_conflict")
        self._assert_ratio(run_id, 0, 1)

    # ---- 第五次复审缺口 7a/7d：D3-29 判据的回归兜底 ----------------------
    def test_cross_type_same_doi_candidate_cannot_confirm(self):
        """跨类型同 DOI 候选 → 用候选 DOI 确认必须 400（钉住 type_conflict）。"""
        strategy = self._strategy()
        items = [{"doi": "10.2000/x-type", "title": "Cross type study",
                  "authors": "Able, Ann", "year": 2001, "item_type": "THES",
                  "expected_eligibility": "eligible"}]
        set_id = self._benchmark(items)
        ris = self._ris(("Cross type study", "Able, Ann", 2001,
                         "10.2000/x-type", ""))
        run_id = self._run(set_id, strategy, ris).json()["quality_run_id"]
        row = self._ghost_row(set_id, run_id)
        self.assertEqual(row["match_state"], "ambiguous", row)
        self.assertEqual(row["reason_code"], "type_conflict", row)
        attempt = self._attempt_match(run_id, row, "doi", "10.2000/x-type")
        self.assertEqual(attempt.status_code, 400, attempt.text)
        self.assertEqual(attempt.json()["detail"]["params"].get("reason"),
                         "identifier_conflict")
        self.assertEqual(attempt.json()["detail"]["params"].get("conflict"),
                         "type_conflict")
        self._assert_ratio(run_id, 0, 1)

    def test_metadata_conflict_candidate_cannot_confirm(self):
        """弱匹配不成立（作者/年份冲突）的候选 → 确认必须 400 mismatch。"""
        strategy = self._strategy()
        items = [{"title": "Metadata conflict study",
                  "authors": "Able, Ann", "year": 2001, "item_type": "JOUR",
                  "expected_eligibility": "eligible"}]
        set_id = self._benchmark(items)
        ris = self._ris(("Metadata conflict study", "Baker, Bob", 2001,
                         "", ""))
        run_id = self._run(set_id, strategy, ris).json()["quality_run_id"]
        row = self._ghost_row(set_id, run_id)
        self.assertEqual(row["match_state"], "ambiguous", row)
        self.assertEqual(row["reason_code"], "metadata_conflict", row)
        refs = row.get("candidate_refs") or []
        self.assertTrue(refs, "metadata_conflict 候选必须存在")
        attempt = self._attempt_match(run_id, row, "report_id",
                                      refs[0]["ref"])
        self.assertEqual(attempt.status_code, 400, attempt.text)
        self.assertEqual(attempt.json()["detail"]["params"].get("reason"),
                         "identifier_mismatch")
        self._assert_ratio(run_id, 0, 1)

    def test_candidate_confirmable_identity_and_multi_ref_units(self):
        """单元口径钉住路径 i 的类别冲突检查与 D3-35 的全体相容规则。

        ``_candidate_confirmable`` 的「路径 i 查类别冲突」分支在同源运行里
        不可达（任一类别相等都会被判成 matched 或冲突判定），这里用手造
        候选形态钉住（m8/m7 变异的判别用例）。
        """
        # 路径 i：DOI 相等但 PMID 相异 → 必须拒绝并指出冲突类别
        refs = [{"ref": "K1", "doi": "10.1/a", "pmid": "22222222",
                 "title": "t", "verdict": ""}]
        own = quality._record_identity_keys("K1", "10.1/A", "33333333")
        confirmable, detail = quality._candidate_confirmable(
            refs, "doi:" + quality._identity_doi("10.1/A"), own)
        self.assertFalse(confirmable)
        self.assertEqual(detail[1], "pmid")
        # 同 key 两条候选：一条可确认、一条冲突 → 全体拒，报冲突那条（D3-35）
        weak = [{"ref": "K2", "doi": "", "pmid": "", "title": "t",
                 "verdict": "title_author_year_match"}]
        own_empty = quality._record_identity_keys("", "", "")
        key = "report_id:k2"
        self.assertTrue(quality._candidate_confirmable(weak, key, own_empty)[0])
        mixed = weak + [{"ref": "K2", "doi": "", "pmid": "", "title": "t",
                         "verdict": "type_conflict",
                         "conflict_field": "item_type",
                         "conflict_value": "THES",
                         "entry_value": "JOUR"}]
        confirmable, detail = quality._candidate_confirmable(
            mixed, key, own_empty)
        self.assertFalse(confirmable)
        self.assertEqual(detail[0], "type_conflict")


# ---------------------------------------------------------------------------
# 5. 修订冲突 / 游标过期
# ---------------------------------------------------------------------------

class RevisionPins(QualityBase):
    def test_benchmark_set_update_requires_expected_revision(self):
        strategy = self._strategy()
        set_id = self._benchmark()
        missing = self.client.put(
            f"{self.base}/benchmark-sets/{set_id}",
            json={"name": "renamed"}, headers=self.auth)
        self.assertEqual(missing.status_code, 400, missing.text)
        _dump("benchmark_sets.update.missing_revision.err.json",
              missing.json())
        self.assertEqual(missing.json()["detail"]["error_code"],
                         "expected_revision_required")

    def test_benchmark_set_revision_conflict_and_new_revision(self):
        self._strategy()
        set_id = self._benchmark()
        first = self.client.put(
            f"{self.base}/benchmark-sets/{set_id}",
            json={"expected_revision": 1,
                  "items": benchmark_items() + [
                      {"doi": "10.1000/new", "title": "New item",
                       "expected_eligibility": "eligible"}]},
            headers=self.auth)
        self.assertEqual(first.status_code, 200, first.text)
        _dump("benchmark_sets.update.new_revision.ok.json", first.json())
        self.assertEqual(first.json()["revision"], 2)
        self.assertEqual(first.json()["item_count"], 11)
        # 旧修订仍可回读
        old = self.client.get(
            f"{self.base}/benchmark-sets/{set_id}?revision=1", headers=self.auth)
        self.assertEqual(old.status_code, 200, old.text)
        self.assertEqual(old.json()["item_count"], 10)
        # 用过期 expected_revision 再改 → 409
        conflict = self.client.put(
            f"{self.base}/benchmark-sets/{set_id}",
            json={"expected_revision": 1, "name": "stale"}, headers=self.auth)
        self.assertEqual(conflict.status_code, 409, conflict.text)
        _dump("benchmark_sets.update.revision_conflict.err.json",
              conflict.json())
        self.assertEqual(conflict.json()["detail"]["error_code"],
                         "revision_conflict")
        self.assertEqual(conflict.json()["detail"]["params"]["actual_revision"], 2)

    def test_run_item_revision_conflict(self):
        strategy = self._strategy()
        set_id = self._benchmark()
        run_id = self._run(set_id, strategy, EXPORT_FULL_RIS).json()[
            "quality_run_id"]
        items = self._items(run_id)
        b08 = items[f"bi-{set_id}-8"]
        first = self.client.put(
            f"{self.base}/runs/{run_id}/items/{b08['benchmark_item_id']}",
            json={"expected_revision": b08["revision"],
                  "index_status": "confirmed_eligible",
                  "evidence": {"kind": "report_id", "value": "x"}},
            headers=self.auth)
        self.assertEqual(first.status_code, 200, first.text)
        stale = self.client.put(
            f"{self.base}/runs/{run_id}/items/{b08['benchmark_item_id']}",
            json={"expected_revision": b08["revision"],
                  "index_status": "confirmed_ineligible",
                  "evidence": {"kind": "report_id", "value": "y"}},
            headers=self.auth)
        self.assertEqual(stale.status_code, 409, stale.text)
        _dump("runs.items.revision_conflict.err.json", stale.json())
        self.assertEqual(stale.json()["detail"]["error_code"],
                         "revision_conflict")

    def test_parallel_item_reviews_advance_distinct_run_revisions(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from unittest.mock import patch

        strategy = self._strategy()
        set_id = self._benchmark()
        run_id = self._run(set_id, strategy, EXPORT_FULL_RIS).json()["quality_run_id"]
        items = self._items(run_id)
        ready = Barrier(2)
        validate = quality._validate_evidence

        def prepare(*args, **kwargs):
            result = validate(*args, **kwargs)
            ready.wait(timeout=10)
            return result

        def review(number):
            item = items[f"bi-{set_id}-{number}"]
            return self.client.put(
                f"{self.base}/runs/{run_id}/items/{item['benchmark_item_id']}", headers=self.auth,
                json={"expected_revision": item["revision"], "index_status": "confirmed_eligible",
                      "evidence": {"kind": "attachment", "value": f"Index evidence {number}"}})

        with patch.object(quality, "_validate_evidence", prepare), ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(review, (8, 9)))
        self.assertEqual([reply.status_code for reply in replies], [200, 200])
        self.assertEqual({reply.json()["revision"] for reply in replies}, {2, 3})
        latest = self.client.get(f"{self.base}/runs/{run_id}", headers=self.auth).json()
        self.assertEqual(latest["revision"], 3)
        self.assertEqual(latest["summary"]["eligible"], 2)

    def test_stale_cursor_after_item_update(self):
        strategy = self._strategy()
        set_id = self._benchmark()
        run_id = self._run(set_id, strategy, EXPORT_FULL_RIS).json()[
            "quality_run_id"]
        page = self.client.get(f"{self.base}/runs/{run_id}/items?limit=3",
                               headers=self.auth)
        self.assertEqual(page.status_code, 200, page.text)
        cursor = page.json()["next_cursor"]
        self.assertIsNotNone(cursor)
        # 推进一次逐篇修订 → 运行修订号变化 → 旧游标过期
        items = self._items(run_id)
        target = items[f"bi-{set_id}-9"]
        put = self.client.put(
            f"{self.base}/runs/{run_id}/items/{target['benchmark_item_id']}",
            json={"expected_revision": target["revision"],
                  "index_status": "confirmed_ineligible",
                  "evidence": {"kind": "report_id", "value": "z"}},
            headers=self.auth)
        self.assertEqual(put.status_code, 200, put.text)
        stale = self.client.get(
            f"{self.base}/runs/{run_id}/items?limit=3&cursor={cursor}",
            headers=self.auth)
        self.assertEqual(stale.status_code, 409, stale.text)
        _dump("runs.items.stale_cursor.err.json", stale.json())
        self.assertEqual(stale.json()["detail"]["error_code"], "stale_cursor")


# ---------------------------------------------------------------------------
# 6. 上传限制 / 权限
# ---------------------------------------------------------------------------

class UploadAndPermissionPins(QualityBase):
    def test_upload_wrong_extension_is_415(self):
        strategy = self._strategy()
        set_id = self._benchmark()
        payload = {"strategy_id": strategy, "set_id": set_id,
                   "database": "pubmed", "executed_at": "2026-11-01",
                   "completeness": "complete"}
        response = self.client.post(
            f"{self.base}/runs", data={"payload": json.dumps(payload)},
            files={"file": ("evil.pdf", b"%PDF-1.4 nope", "application/pdf")},
            headers=self.auth)
        self.assertEqual(response.status_code, 415, response.text)
        _dump("runs.create.wrong_extension.err.json", response.json())
        self.assertEqual(response.json()["detail"]["error_code"],
                         "export_unreadable")

    def test_upload_oversize_is_413(self):
        strategy = self._strategy()
        set_id = self._benchmark()
        payload = {"strategy_id": strategy, "set_id": set_id,
                   "database": "pubmed", "executed_at": "2026-11-01",
                   "completeness": "complete"}
        # 超过 security.MAX_UPLOAD_BYTES（100MB）+ 中间件 1MB 余量 → 预检 413
        blob = b"a" * (101 * 1024 * 1024)
        response = self.client.post(
            f"{self.base}/runs", data={"payload": json.dumps(payload)},
            files={"file": ("big.ris", blob, "text/plain")},
            headers=self.auth)
        self.assertEqual(response.status_code, 413, response.text)
        _dump("runs.create.oversize_middleware.err.json", response.json())

    def test_endpoint_413_envelope_is_self_consistent(self):
        """100MiB+1 .. 101MiB 区间由端点自身 check_size 拒：信封必须自洽（A 的 F-6）。"""
        strategy = self._strategy()
        set_id = self._benchmark()
        payload = {"strategy_id": strategy, "set_id": set_id,
                   "database": "pubmed", "executed_at": "2026-11-01",
                   "completeness": "complete"}
        # 刚过 security.MAX_UPLOAD_BYTES，但仍在中间件 1MiB 余量内 → 到端点
        blob = b"a" * (100 * 1024 * 1024 + 4096)
        response = self.client.post(
            f"{self.base}/runs", data={"payload": json.dumps(payload)},
            files={"file": ("big.ris", blob, "text/plain")},
            headers=self.auth)
        self.assertEqual(response.status_code, 413, response.text)
        _dump("runs.create.oversize.err.json", response.json())
        detail = response.json()["detail"]
        self.assertEqual(detail["error_code"], "export_too_large")
        self.assertEqual(detail["message_key"],
                         "search_quality.export_too_large")
        self.assertEqual(detail["message_key"],
                         "search_quality." + detail["error_code"])

    def test_non_integer_payload_fields_are_structured_4xx(self):
        """body 里非整数的 strategy_id/set_id/set_revision/snapshot_id → 400，绝不 500（A 的 F-3）。"""
        strategy = self._strategy()
        set_id = self._benchmark()
        base = {"strategy_id": strategy, "set_id": set_id,
                "database": "pubmed", "executed_at": "2026-11-01",
                "completeness": "count_only", "counted_total": 3}
        cases = {
            "strategy_id": "abc",
            "set_id": "abc",
            "set_revision": "abc",
            "snapshot_id": "abc",
        }
        for field, value in cases.items():
            with self.subTest(field=field):
                payload = dict(base, **{field: value})
                response = self.client.post(
                    f"{self.base}/runs",
                    files={"payload": (None, json.dumps(payload))},
                    headers=self.auth)
                self.assertEqual(response.status_code, 400, response.text)
                _dump(f"runs.create.non_int_{field}.err.json", response.json())
                self.assertEqual(response.json()["detail"]["error_code"],
                                 "benchmark_items_invalid")

    #: D3-25 的参数化矩阵：每个数值字段 × 这些非法值都必须是结构化 4xx。
    BAD_NUMBERS = {
        "string": "abc",
        "float": 1.5,
        "bool": True,
        "list": [1],
        "dict": {"a": 1},
        "null": None,
        "negative": -1,
        "huge": 10 ** 30,
    }

    def test_numeric_body_fields_never_500(self):
        """D3-25：create_run 的数值入参全部严格整数 → 400，绝不 500。

        覆盖 ``export_bytes`` / ``counted_total`` / ``strategy_id`` /
        ``set_id`` / ``set_revision`` / ``snapshot_id``。``null`` 对可选字段
        是合法「未提供」，对其余仍是 400；这里对 ``export_bytes`` 的 null 按
        0 处理（与显式缺省同义）。
        """
        strategy = self._strategy()
        set_id = self._benchmark()
        base = {"strategy_id": strategy, "set_id": set_id,
                "database": "pubmed", "executed_at": "2026-11-01",
                "completeness": "count_only", "counted_total": 3,
                "export_bytes": 10}
        #: 字段 → 允许 null（可选）的集合。
        optional = {"set_revision", "snapshot_id", "export_bytes"}
        for field in ("export_bytes", "counted_total", "strategy_id", "set_id",
                      "set_revision", "snapshot_id"):
            for label, value in self.BAD_NUMBERS.items():
                if label == "null" and field in optional:
                    continue
                with self.subTest(field=field, bad=label):
                    payload = dict(base, **{field: value})
                    response = self.client.post(
                        f"{self.base}/runs",
                        files={"payload": (None, json.dumps(payload))},
                        headers=self.auth)
                    self.assertLess(
                        response.status_code, 500,
                        f"{field}={label!r} → {response.status_code} "
                        f"{response.text}")
                    self.assertGreaterEqual(response.status_code, 400,
                                            response.text)
                    detail = response.json()["detail"]
                    self.assertIsInstance(detail, dict, response.text)
                    self.assertTrue(detail.get("error_code"), response.text)

    def test_numeric_query_params_never_500(self):
        """D3-25：列表查询串里的 strategy_id/set_id/version 超大值 → 400。"""
        big = 10 ** 30
        for path, param in (
            (f"{self.base}/runs", "strategy_id"),
            (f"{self.base}/runs", "set_id"),
            (f"{self.base}/press-reviews", "strategy_id"),
            (f"{self.base}/press-reviews", "version"),
        ):
            with self.subTest(path=path, param=param):
                response = self.client.get(
                    path, params={param: big}, headers=self.auth)
                self.assertLess(response.status_code, 500, response.text)
                self.assertGreaterEqual(response.status_code, 400)
                self.assertEqual(response.json()["detail"]["error_code"],
                                 "benchmark_items_invalid")

    #: 第四次复审 N2-A：``isdigit()`` 真但非 ASCII 整数字面量的形态。
    #: ``"²"`` 旧实现 ``int()`` 直接抛 ``ValueError`` → 500；``"１２"`` /
    #: ``"١٢"`` 旧实现被静默接受为合法值。数值入参只认 ASCII（D3-25/裁定）。
    UNICODE_NUMBERS = {
        "superscript": "²",
        "superscript_double": "²²",
        "superscript_signed": "+²",
        "fullwidth": "１２",
        "arabic_indic": "١٢",
    }

    def _assert_structured_4xx(self, response, *, tag: str) -> None:
        self.assertLess(
            response.status_code, 500,
            f"{tag} → {response.status_code} {response.text}")
        self.assertGreaterEqual(response.status_code, 400, response.text)
        detail = response.json()["detail"]
        # 业务信封（dict + error_code）或框架 422 清单（list）都是结构化 4xx。
        if isinstance(detail, dict):
            self.assertTrue(detail.get("error_code"), response.text)

    def test_unicode_digit_forms_are_structured_4xx(self):
        """N2-A：上标/全角/阿拉伯-印度数字形态一律结构化 400，绝不 500。

        覆盖 create_run 的 6 个数值 body 字段、基准条目的 ``year`` /
        ``ordinal``、terms 的 3 个数值参数与 ``expected_revision``。
        """
        strategy = self._strategy()
        set_id = self._benchmark()
        base = {"strategy_id": strategy, "set_id": set_id,
                "database": "pubmed", "executed_at": "2026-11-01",
                "completeness": "count_only", "counted_total": 3,
                "export_bytes": 10}
        for field in ("strategy_id", "set_id", "set_revision", "snapshot_id",
                      "counted_total", "export_bytes"):
            for label, value in self.UNICODE_NUMBERS.items():
                with self.subTest(endpoint="runs", field=field, bad=label):
                    payload = dict(base, **{field: value})
                    response = self.client.post(
                        f"{self.base}/runs",
                        files={"payload": (None, json.dumps(payload))},
                        headers=self.auth)
                    self._assert_structured_4xx(
                        response, tag=f"runs.{field}={label}")
        for field in ("year", "ordinal"):
            for label, value in self.UNICODE_NUMBERS.items():
                with self.subTest(endpoint="benchmark-sets", field=field,
                                  bad=label):
                    item = {"title": "Unicode numeric probe", "doi":
                            f"10.4000/{label}", "expected_eligibility":
                            "eligible", field: value}
                    response = self.client.post(
                        f"{self.base}/benchmark-sets",
                        json={"name": f"uni-{field}-{label}",
                              "purpose": "term_development",
                              "items": [item]},
                        headers=self.auth)
                    self._assert_structured_4xx(
                        response, tag=f"items.{field}={label}")
        for field in ("min_document_count", "max_terms", "n_max"):
            for label, value in self.UNICODE_NUMBERS.items():
                with self.subTest(endpoint="terms", field=field, bad=label):
                    response = self.client.post(
                        f"{self.base}/terms",
                        json={"sources": {"manual_terms": ["screening"]},
                              "params": {field: value}},
                        headers=self.auth)
                    self._assert_structured_4xx(
                        response, tag=f"terms.{field}={label}")
        for label, value in self.UNICODE_NUMBERS.items():
            with self.subTest(endpoint="expected_revision", bad=label):
                payload = dict(base, completeness="count_only")
                run_id = self.client.post(
                    f"{self.base}/runs",
                    files={"payload": (None, json.dumps(payload))},
                    headers=self.auth).json()["quality_run_id"]
                items = self._items(run_id)
                row = next(iter(items.values()))
                response = self.client.put(
                    f"{self.base}/runs/{run_id}/items/"
                    f"{row['benchmark_item_id']}",
                    json={"expected_revision": value},
                    headers=self.auth)
                self._assert_structured_4xx(
                    response, tag=f"expected_revision={label}")

    def test_overlong_digit_strings_are_structured_4xx(self):
        """D3-36：超长 ASCII 数字串一律结构化 400，绝不 500。

        复审「必须修 1」（N2-B）：``_as_int`` fullmatch 通过后裸 ``int()``，
        4301 位撞 Python 3.12 的 4300 位上限 → 500，覆盖 11 类入口；与
        ``_sql_id`` 判据不一致。现在统一：≤18 位才进入转换。
        """
        huge = "9" * 4301
        strategy = self._strategy()
        set_id = self._benchmark()
        base = {"strategy_id": strategy, "set_id": set_id,
                "database": "pubmed", "executed_at": "2026-11-01",
                "completeness": "count_only", "counted_total": 3,
                "export_bytes": 10}
        for field in ("strategy_id", "set_id", "set_revision", "snapshot_id",
                      "counted_total", "export_bytes"):
            with self.subTest(endpoint="runs", field=field):
                payload = dict(base, **{field: huge})
                response = self.client.post(
                    f"{self.base}/runs",
                    files={"payload": (None, json.dumps(payload))},
                    headers=self.auth)
                self._assert_structured_4xx(response, tag=f"runs.{field}")
        for field in ("year", "ordinal"):
            with self.subTest(endpoint="benchmark-sets", field=field):
                item = {"title": "Overlong numeric probe",
                        "doi": "10.4000/overlong",
                        "expected_eligibility": "eligible", field: huge}
                response = self.client.post(
                    f"{self.base}/benchmark-sets",
                    json={"name": "overlong", "purpose": "term_development",
                          "items": [item]},
                    headers=self.auth)
                self._assert_structured_4xx(response, tag=f"items.{field}")
        for field in ("min_document_count", "max_terms", "n_max"):
            with self.subTest(endpoint="terms", field=field):
                response = self.client.post(
                    f"{self.base}/terms",
                    json={"sources": {"manual_terms": ["screening"]},
                          "params": {field: huge}},
                    headers=self.auth)
                self._assert_structured_4xx(response, tag=f"terms.{field}")
        for field in ("set_id", "revision"):
            with self.subTest(endpoint="terms-sources", field=field):
                sources = {"benchmark_sets": [{"set_id": set_id,
                                               "revision": 1}]}
                sources["benchmark_sets"][0][field] = huge
                response = self.client.post(
                    f"{self.base}/terms",
                    json={"sources": sources},
                    headers=self.auth)
                self._assert_structured_4xx(response, tag=f"sources.{field}")
        with self.subTest(endpoint="expected_revision"):
            payload = dict(base)
            run_id = self.client.post(
                f"{self.base}/runs",
                files={"payload": (None, json.dumps(payload))},
                headers=self.auth).json()["quality_run_id"]
            row = next(iter(self._items(run_id).values()))
            response = self.client.put(
                f"{self.base}/runs/{run_id}/items/{row['benchmark_item_id']}",
                json={"expected_revision": huge},
                headers=self.auth)
            self._assert_structured_4xx(response, tag="expected_revision")
        # 游标内 run_id/revision 与 _sql_id 同判据（单元口径）
        with self.subTest(endpoint="cursor-unit"):
            with self.assertRaises(quality.QualityError):
                quality._as_int(huge, field="run_id", code="stale_cursor")
            with self.assertRaises(quality.QualityError):
                quality._sql_id(huge, code="benchmark_items_invalid",
                                field="run_id")

    def test_huge_path_ids_are_structured_404_not_500(self):
        """D3-25：路径 id 超出 SQLite INTEGER → 结构化 404，绝不 500。"""
        big = 10 ** 30
        for path in (f"{self.base}/benchmark-sets/{big}",
                     f"{self.base}/runs/{big}",
                     f"{self.base}/runs/{big}/items",
                     f"{self.base}/runs/{big}/export",
                     f"{self.base}/terms/{big}",
                     f"{self.base}/press-reviews/{big}"):
            with self.subTest(path=path):
                response = self.client.get(path, headers=self.auth)
                self.assertLess(response.status_code, 500, response.text)
                self.assertGreaterEqual(response.status_code, 400)
                self.assertIsInstance(response.json()["detail"], dict)

    def test_negative_offset_cursor_is_stale_409(self):
        """D3-27/N5：负 offset 游标 → 409 stale_cursor（不再静默钳 0）。"""
        import base64

        strategy = self._strategy()
        set_id = self._benchmark()
        run_id = self._run(set_id, strategy, EXPORT_FULL_RIS).json()[
            "quality_run_id"]

        def _cursor(payload: dict) -> str:
            raw = json.dumps(payload).encode("utf-8")
            return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

        # 运行逐篇列表
        items_cursor = _cursor({"kind": "run_items", "run_id": run_id,
                                "revision": 1, "filters": "|", "offset": -3})
        response = self.client.get(
            f"{self.base}/runs/{run_id}/items",
            params={"cursor": items_cursor}, headers=self.auth)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["error_code"],
                         "stale_cursor")
        self.assertEqual(response.json()["detail"]["params"].get("reason"),
                         "offset")
        _dump("runs.items.negative_offset.err.json", response.json())

    def test_malformed_cursor_offset_is_stale_cursor_not_500(self):
        """游标内 offset/run_id/revision 非整数 → 409 stale_cursor（A 的 F-3）。"""
        import base64

        strategy = self._strategy()
        set_id = self._benchmark()
        run_id = self._run(set_id, strategy, EXPORT_FULL_RIS).json()[
            "quality_run_id"]

        def _cursor(payload: dict) -> str:
            raw = json.dumps(payload).encode("utf-8")
            return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

        for payload in (
            {"kind": "run_items", "run_id": run_id, "revision": 1,
             "filters": "|", "offset": "abc"},
            {"kind": "run_items", "run_id": None, "revision": 1,
             "filters": "|", "offset": 0},
            {"kind": "run_items", "run_id": run_id, "revision": "x",
             "filters": "|", "offset": 0},
        ):
            with self.subTest(payload=payload):
                response = self.client.get(
                    f"{self.base}/runs/{run_id}/items",
                    params={"cursor": _cursor(payload)}, headers=self.auth)
                self.assertEqual(response.status_code, 409, response.text)
                self.assertEqual(response.json()["detail"]["error_code"],
                                 "stale_cursor")

    def test_list_cursors_go_stale_when_sets_change(self):
        """基准集列表游标绑定数据快照：更新集合后旧游标 → 409（A 的 F-4）。"""
        for index in range(3):
            created = self.client.post(
                f"{self.base}/benchmark-sets",
                json={"name": f"pinned-{index}",
                      "purpose": "term_development",
                      "items": [{"doi": f"10.1000/p{index}", "title": "t"}]},
                headers=self.auth)
            set_ids = created.json()["set_id"]
        page1 = self.client.get(f"{self.base}/benchmark-sets?limit=2",
                                headers=self.auth)
        self.assertEqual(page1.status_code, 200, page1.text)
        cursor = page1.json()["next_cursor"]
        self.assertIsNotNone(cursor)
        # 更新其中一个集合 → 快照变化 → 旧游标过期（不再返回漂移的分页）
        updated = self.client.put(
            f"{self.base}/benchmark-sets/{set_ids}",
            json={"expected_revision": 1, "name": "pinned-renamed"},
            headers=self.auth)
        self.assertEqual(updated.status_code, 200, updated.text)
        stale = self.client.get(
            f"{self.base}/benchmark-sets?limit=2&cursor={cursor}",
            headers=self.auth)
        self.assertEqual(stale.status_code, 409, stale.text)
        _dump("benchmark_sets.list.stale_cursor.err.json", stale.json())
        self.assertEqual(stale.json()["detail"]["error_code"], "stale_cursor")

    def test_run_list_cursor_goes_stale_when_run_added(self):
        """运行列表游标绑定数据快照：新增运行后旧游标 → 409（A 的 F-4）。"""
        strategy = self._strategy()
        set_id = self._benchmark()
        for _ in range(2):
            created = self._run(set_id, strategy, EXPORT_FULL_RIS)
            self.assertEqual(created.status_code, 201, created.text)
        page1 = self.client.get(f"{self.base}/runs?limit=1", headers=self.auth)
        self.assertEqual(page1.status_code, 200, page1.text)
        cursor = page1.json()["next_cursor"]
        self.assertIsNotNone(cursor)
        extra = self._run(set_id, strategy, EXPORT_FULL_RIS)
        self.assertEqual(extra.status_code, 201, extra.text)
        stale = self.client.get(f"{self.base}/runs?limit=1&cursor={cursor}",
                                headers=self.auth)
        self.assertEqual(stale.status_code, 409, stale.text)
        _dump("runs.list.stale_cursor.err.json", stale.json())
        self.assertEqual(stale.json()["detail"]["error_code"], "stale_cursor")

    def test_missing_file_for_complete_run_is_400(self):
        strategy = self._strategy()
        set_id = self._benchmark()
        payload = {"strategy_id": strategy, "set_id": set_id,
                   "database": "pubmed", "executed_at": "2026-11-01",
                   "completeness": "complete"}
        # 真客户端恒发 multipart；这里以「空文件字段」制造 file=None。
        response = self.client.post(
            f"{self.base}/runs", data={"payload": json.dumps(payload)},
            files={"file": ("", b"", "text/plain")}, headers=self.auth)
        self.assertEqual(response.status_code, 400, response.text)
        _dump("runs.create.upload_required.err.json", response.json())
        self.assertEqual(response.json()["detail"]["error_code"],
                         "run_upload_required")

    def test_member_cannot_write_but_can_read(self):
        strategy = self._strategy()
        set_id = self._benchmark()
        invite = self.client.post(
            f"/api/tasks/{self.task}/collaboration/invite",
            json={"username": self.member["username"], "role": "coder"},
            headers=self.auth)
        self.assertEqual(invite.status_code, 201, invite.text)
        # 成员读 200
        read = self.client.get(f"{self.base}/benchmark-sets",
                               headers=self.member_auth)
        self.assertEqual(read.status_code, 200, read.text)
        # 成员写基准集 → 403 write_forbidden
        write = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "member", "purpose": "term_development",
                  "items": benchmark_items()}, headers=self.member_auth)
        self.assertEqual(write.status_code, 403, write.text)
        _dump("benchmark_sets.create.forbidden.err.json", write.json())
        self.assertEqual(write.json()["detail"]["error_code"], "write_forbidden")
        # 非参与者读 → 403 task_forbidden
        outside = self.client.get(f"{self.base}/benchmark-sets",
                                  headers=self.outsider_auth)
        self.assertEqual(outside.status_code, 403, outside.text)
        self.assertEqual(outside.json()["detail"]["error_code"],
                         "task_forbidden")


# ---------------------------------------------------------------------------
# 7. 导出（截断导出场景下逐篇全量可下载）
# ---------------------------------------------------------------------------

class ExportPins(QualityBase):
    def test_csv_export_has_bom_and_formula_guard(self):
        strategy = self._strategy()
        items = [{"title": "=cmd|calc", "authors": "Ward, Eve", "year": 2010,
                  "item_type": "JOUR", "expected_eligibility": "eligible"}]
        set_id = self._benchmark(items)
        ris = ("TY  - JOUR\nTI  - =cmd|calc\nAU  - Ward, Eve\nPY  - 2010\n"
               "DO  - 10.1000/formula\nER  - \n")
        run_id = self._run(set_id, strategy, ris).json()["quality_run_id"]
        response = self.client.get(
            f"{self.base}/runs/{run_id}/export?format=csv", headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        text = response.content.decode("utf-8")
        self.assertTrue(text.startswith("\ufeff"))
        self.assertIn("benchmark_item_id", text)
        json_export = self.client.get(
            f"{self.base}/runs/{run_id}/export?format=json", headers=self.auth)
        self.assertEqual(json_export.status_code, 200, json_export.text)
        body = json.loads(json_export.text)
        self.assertEqual(body["quality_run_id"], run_id)
        _dump("runs.export.csv.ok.json",
              {"status": response.status_code,
               "first_line": text.lstrip("\ufeff").splitlines()[0],
               "rows": len(text.strip().splitlines())})

    def test_export_format_invalid(self):
        strategy = self._strategy()
        set_id = self._benchmark()
        run_id = self._run(set_id, strategy, EXPORT_FULL_RIS).json()[
            "quality_run_id"]
        response = self.client.get(
            f"{self.base}/runs/{run_id}/export?format=xml", headers=self.auth)
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["detail"]["error_code"],
                         "export_format_invalid")


# ---------------------------------------------------------------------------
# 8. 不写活动筛选与 PRISMA（设计 §5.6）
# ---------------------------------------------------------------------------

class NoScreeningWritesPins(QualityBase):
    def test_quality_run_does_not_touch_screening_or_prisma(self):
        strategy = self._strategy()
        set_id = self._benchmark()
        # 导入 3 篇合成文章到筛选员库，做 1 个 include 决策
        ris = EXPORT_FULL_RIS
        imported = self.client.post(
            f"/api/tasks/{self.task}/import",
            files={"file": ("seed.ris", ris.encode("utf-8"), "text/plain")},
            headers=self.auth)
        self.assertIn(imported.status_code, (200, 201, 207), imported.text)
        # 筛选员库文件名由用户名清洗而来，且任务目录里还有协作库；按「有
        # articles 表且非协作库」挑选。
        screener_db = None
        for candidate in sorted(self.task_dir.glob("*.db")):
            if candidate.name == "collaboration.db":
                continue
            try:
                with closing(sqlite3.connect(str(candidate))) as probe:
                    probe.execute("SELECT 1 FROM articles LIMIT 1").fetchone()
                screener_db = candidate
                break
            except sqlite3.DatabaseError:
                continue
        self.assertIsNotNone(screener_db, "导入后应有筛选员库")
        with closing(sqlite3.connect(str(screener_db))) as conn:
            keys = [row[0] for row in conn.execute(
                "SELECT zotero_key FROM articles ORDER BY import_order LIMIT 3")]
        self.assertTrue(keys)
        decision = self.client.post(
            f"/api/tasks/{self.task}/decisions",
            json={"zotero_key": keys[0], "decision": "include",
                  "reason": "", "notes": "", "tags": None},
            headers=self.auth)
        self.assertIn(decision.status_code, (200, 201), decision.text)

        prisma_before = self.client.get(
            f"/api/tasks/{self.task}/prisma-metrics", headers=self.auth)
        self.assertEqual(prisma_before.status_code, 200, prisma_before.text)

        def screener_fingerprint() -> dict:
            """在主库副本上取指纹——避免测试自身的只读连接产生/刷新 WAL 边车。"""
            import shutil

            with tempfile.TemporaryDirectory(prefix="rf_irl3_fp_") as tmp:
                copy = Path(tmp) / "screener.db"
                shutil.copy2(screener_db, copy)
                with closing(sqlite3.connect(str(copy))) as conn:
                    articles = conn.execute(
                        "SELECT COUNT(*) FROM articles").fetchone()[0]
                    decisions = conn.execute(
                        "SELECT COUNT(*) FROM decisions").fetchone()[0]
                    schema_version = conn.execute(
                        "PRAGMA schema_version").fetchone()[0]
            return {
                "sha256": hashlib.sha256(screener_db.read_bytes()).hexdigest(),
                "articles": articles, "decisions": decisions,
                "schema_version": schema_version,
            }

        before = screener_fingerprint()
        dir_before = snapshot_dir(self.task_dir)

        # 整条 M1 流程（负向哨兵：任何借道写入都触发 AssertionError）
        run_id = None
        with mock.patch.object(db_mod, "upsert_articles",
                               side_effect=AssertionError("upsert_articles")), \
             mock.patch.object(db_mod, "save_decision",
                               side_effect=AssertionError("save_decision")):
            created = self._run(set_id, strategy, EXPORT_FULL_RIS)
            self.assertEqual(created.status_code, 201, created.text)
            run_id = created.json()["quality_run_id"]
            items = self._items(run_id)
            target = items[f"bi-{set_id}-8"]
            put = self.client.put(
                f"{self.base}/runs/{run_id}/items/{target['benchmark_item_id']}",
                json={"expected_revision": target["revision"],
                      "index_status": "confirmed_eligible",
                      "evidence": {"kind": "report_id", "value": "evidence-1"}},
                headers=self.auth)
            self.assertEqual(put.status_code, 200, put.text)

        after = screener_fingerprint()
        self.assertEqual(after, before, "M1 不得写入筛选员库")
        prisma_after = self.client.get(
            f"/api/tasks/{self.task}/prisma-metrics", headers=self.auth)
        self.assertEqual(prisma_after.status_code, 200, prisma_after.text)
        self.assertEqual(prisma_after.content, prisma_before.content,
                         "M1 不得改变 PRISMA 指标")

        dir_after = snapshot_dir(self.task_dir)
        # SQLite 的 -wal/-shm 边车是连接生命周期产物（PRISMA 读也会刷新），
        # 不属于业务写；主库文件本身的不变性由上面的 sha256 指纹钉住。
        def _business_files(snapshot: dict) -> dict:
            return {name: value for name, value in snapshot.items()
                    if not name.endswith(("-wal", "-shm", "-journal"))}

        before_files = _business_files(dir_before)
        after_files = _business_files(dir_after)
        changed = {name for name in set(after_files) | set(before_files)
                   if before_files.get(name) != after_files.get(name)}
        self.assertEqual(changed, {"search_strategies.sqlite3"},
                         f"只允许策略库变化：{changed}")


if __name__ == "__main__":
    unittest.main()
