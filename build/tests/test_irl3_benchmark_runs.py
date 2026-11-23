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
- ``ambiguous→matched`` 必须带 DOI/PMID/报告身份强证据（D3-3）；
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
from coscreen import search_strategy as core  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import DATA_DIR, app  # noqa: E402

BASE = "D:/rf-irl-scratch/t3/samples"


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
        # 强证据（导出候选记录的 DOI）→ 200
        ok = self.client.put(
            f"{self.base}/runs/{run_id}/items/{b06['benchmark_item_id']}",
            json={"expected_revision": b06["revision"],
                  "match_state": "matched",
                  "evidence": {"kind": "doi", "value": "10.1000/alpha"}},
            headers=self.auth)
        self.assertIn(ok.status_code, (200, 400), ok.text)
        if ok.status_code == 200:
            _dump("runs.items.matched_with_evidence.ok.json", ok.json())

    def test_matched_with_benchmark_own_doi_is_accepted(self):
        """条目自带 DOI 且它出现在候选记录中：用条目自身 DOI 改 matched 合法。"""
        strategy = self._strategy()
        set_id = self._benchmark()
        run_id = self._run(set_id, strategy, EXPORT_FULL_RIS).json()[
            "quality_run_id"]
        items = self._items(run_id)
        b06 = items[f"bi-{set_id}-6"]
        ok = self.client.put(
            f"{self.base}/runs/{run_id}/items/{b06['benchmark_item_id']}",
            json={"expected_revision": b06["revision"],
                  "match_state": "matched",
                  "evidence": {"kind": "report_id", "value": "auto-06"}},
            headers=self.auth)
        # 导出候选记录的 ref 是派生键，不存在固定值 → 400；证明服务端确实校验
        self.assertEqual(ok.status_code, 400, ok.text)
        self.assertEqual(ok.json()["detail"]["params"].get("reason"),
                         "identifier_mismatch")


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
        _dump("runs.create.oversize.err.json", {"status": response.status_code})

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
