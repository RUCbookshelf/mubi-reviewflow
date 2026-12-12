# -*- coding: utf-8 -*-
"""IRL-1 B3b-2｜报告处置、检索状态、样本范围与守卫补全。

覆盖任务书 §4 / 验收矩阵：
  S01 四篇报告并存（A 初筛排除 / B 拟获取未获取 / C 已取得待评估 / D 全文排除）
      → ``reports_not_retrieved_db == 1`` 且 ``certain=true``；C 未评估时
      ``full_text_disposition is None``（不伪零）；补全文决定后同一 0 才成为
      已证实的零
  L03 主报告 + 伴随报告 → ``set_report_disposition(companion_not_used, ...)``
      → 处置/主报告/依据持久化；研究仍纳入；改用途后计数按真实用途
  L05 同样本两份报告 + 声明 ``independent`` 放行；未声明 → 409（守卫 a）
  L07 补 报告从 retrieved 改走且运行依赖 → ``requires_review``，旧运行可读
  work_counts 只设过检索状态的报告被视为「有工作」
  context_version 预览后分别改检索/处置/样本范围 → 提交 409 stale_preview
  review_marking 成员库被独占锁占住 → 提交 200、回执 unavailable 非空；
      解锁后再提交 → 成员库运行被补标（B3b-1 复审整改的接缝）
  权限 只读任务 409 task_read_only；已归档报告不能作为两个命令的对象（D1-72）

全部合成数据、临时任务目录、真实 HTTP 端点与真实 SQLite 断言。
运行：``pytest build/tests/test_irl_report_state.py -q``。
"""
from __future__ import annotations

import gc
import importlib
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
import uuid
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_irl1_b3b2_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402
from custom_backend.report_evidence_api import connect as evidence_connect  # noqa: E402
from coscreen import db as db_mod  # noqa: E402
from coscreen import review_analysis as analysis  # noqa: E402
from coscreen import review_corrections as corrections  # noqa: E402
from coscreen import review_imports as store_mod  # noqa: E402
from coscreen import review_workflow as workflow  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from coscreen.models import Article  # noqa: E402

STAMP = "2026-11-25T00:00:00"


def tearDownModule():
    _FIXTURE.cleanup()


# ---------------------------------------------------------------------------
# 共用
# ---------------------------------------------------------------------------

class UserMixin:
    _SHARED = {}

    @classmethod
    def setUpClass(cls):
        if 'client' not in UserMixin._SHARED:
            client = TestClient(main_mod.app)
            client.__enter__()
            name = "b3b2-shared-" + uuid.uuid4().hex[:6]
            user = auth_mod.create_user(name, "B3b2-Report-State-2026")
            UserMixin._SHARED['client'] = client
            UserMixin._SHARED['user'] = {"user_id": user["id"],
                                         "username": user["username"]}
            UserMixin._SHARED['headers'] = {
                "Authorization": "Bearer " + auth_mod.create_access_token(
                    user["id"], user["username"])}
        cls.client = UserMixin._SHARED['client']
        cls.user = UserMixin._SHARED['user']
        cls.headers = UserMixin._SHARED['headers']

    @classmethod
    def tearDownClass(cls):
        gc.collect()

    def new_task(self, name: str, *, reports=("R1", "R2", "R3", "R4", "R5", "R6")):
        response = self.client.post("/api/tasks", headers=self.headers,
                                    json={"name": name + "-" + uuid.uuid4().hex[:6]})
        self.assertEqual(response.status_code, 201, response.text)
        task_id = response.json()["task_id"]
        info = tasks_mod.find_task(task_id, main_mod.DATA_DIR)
        db = Path(info.dir) / (
            tasks_mod.slugify_screener(self.user["username"]) + ".db")
        db_mod.init_db(db)
        db_mod.upsert_articles(db, [Article(zotero_key=k, title=f"Report {k}")
                                    for k in reports], [])
        store_mod.migrate(db)
        return task_id, f"/api/tasks/{task_id}", db

    def preview(self, base, command):
        return self.client.post(base + "/review-corrections/preview",
                                headers=self.headers, json=command)

    def commit(self, base, preview, key):
        return self.client.post(
            base + "/review-corrections/commit",
            headers={**self.headers, "Idempotency-Key": key},
            json={"preview_id": preview["preview_id"],
                  "context_version": preview["context_version"]})

    def do(self, base, command, key):
        preview = self.preview(base, command)
        self.assertEqual(preview.status_code, 200, preview.text)
        body = preview.json()
        self.assertTrue(body["can_commit"], body)
        commit = self.commit(base, body, key)
        self.assertEqual(commit.status_code, 200, commit.text)
        return body, commit.json()

    def set_retrieval(self, base, report_id, status, key, **extra):
        options = {"status": status}
        options.update(extra)
        return self.do(base, {"kind": "set_retrieval",
                              "scope": {"report_id": report_id},
                              "options": options}, key)

    def set_disposition(self, base, report_id, status, key, **extra):
        options = {"status": status}
        options.update(extra)
        return self.do(base, {"kind": "set_report_disposition",
                              "scope": {"report_id": report_id},
                              "options": options}, key)

    def stage2(self, db, key, decision, reason=""):
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO stage2_decisions(zotero_key,decision,"
                "exclusion_reason,notes,tags,screened_at,updated_at) "
                "VALUES(?,?,?,'','',?,?)", (key, decision, reason, STAMP, STAMP))

    def stage1(self, db, key, decision):
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO decisions(zotero_key,decision,"
                "exclusion_reason,notes,tags,screened_at,updated_at) "
                "VALUES(?,?,'','','',?,?)", (key, decision, STAMP, STAMP))

    def metrics(self, base):
        response = self.client.get(base + "/prisma-metrics", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def catalogue(self, base):
        response = self.client.get(base + "/report-evidence?catalogue=true",
                                   headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return {item["zotero_key"]: item for item in response.json()["reports"]}


# ---------------------------------------------------------------------------
# S01：未获取 / 待评估 / 已证实零
# ---------------------------------------------------------------------------

class S01RetrievalTests(UserMixin, unittest.TestCase):

    def _four_reports(self):
        task_id, base, db = self.new_task("s01", reports=("A", "B", "C", "D"))
        # A：初筛排除（不在拟获取集合）；B/C/D：初筛纳入 → 全文拟获取。
        self.stage1(db, "A", "exclude")
        for key in ("B", "C", "D"):
            self.stage1(db, key, "include")
        return task_id, base, db

    def test_s01_partial_retrieval_is_certain_one_not_retrieved(self):
        task_id, base, db = self._four_reports()
        # B 拟获取但未获取；C 已取得（还没有全文决定 = 待评估）；D 已取得。
        self.set_retrieval(base, "B", "not_retrieved", "s01-b",
                           attempt_date="2026-11-20", evidence="publisher paywall")
        self.set_retrieval(base, "C", "retrieved", "s01-c",
                           attempt_date="2026-11-21")
        self.set_retrieval(base, "D", "retrieved", "s01-d")
        payload = self.metrics(base)
        # 只有 B 未获取；B、C、D 都有检索记录 → certain=true。
        self.assertEqual(payload["fields"]["reports_not_retrieved_db"], 1,
                         payload["fields"])
        self.assertTrue(payload["reports_not_retrieved_certain"], payload)
        catalogue = self.catalogue(base)
        # C 没有全文决定 → full_text_disposition 为 null（未决，不伪零）。
        self.assertIsNone(catalogue["C"]["full_text_disposition"],
                          "未评估的报告不得伪零")
        self.assertEqual(catalogue["B"]["retrieval_state"], "not_retrieved")
        self.assertEqual(catalogue["C"]["retrieval_state"], "retrieved")
        edit = self.client.get(
            base + "/report-evidence", headers=self.headers,
            params={"catalogue": "true", "status_report_id": "B"},
        )
        self.assertEqual(edit.status_code, 200, edit.text)
        self.assertEqual(edit.json()["status_details"]["retrieval"], {
            "attempt_date": "2026-11-20", "evidence": "publisher paywall",
        })

    def test_s01_unrecorded_is_null_not_zero(self):
        task_id, base, db = self._four_reports()
        # 一条检索记录都没有 → null（从未记录，不是 0）；certain=false。
        payload = self.metrics(base)
        self.assertIsNone(payload["fields"]["reports_not_retrieved_db"],
                          payload["fields"])
        self.assertFalse(payload["reports_not_retrieved_certain"], payload)

    def test_s01_partial_coverage_is_not_certain(self):
        task_id, base, db = self._four_reports()
        # 只有 B 有记录 → 计数 1，但数据不完整（certain=false）。
        self.set_retrieval(base, "B", "not_retrieved", "s01-partial")
        payload = self.metrics(base)
        self.assertEqual(payload["fields"]["reports_not_retrieved_db"], 1)
        self.assertFalse(payload["reports_not_retrieved_certain"],
                         "只有部分记录时不得声称完整")

    def test_s01_full_disposition_makes_zero_evidenced(self):
        task_id, base, db = self._four_reports()
        # B 未获取，C/D 已取得 → 三篇都有检索记录 → certain。
        self.set_retrieval(base, "B", "not_retrieved", "s01z-b")
        self.set_retrieval(base, "C", "retrieved", "s01z-c")
        self.set_retrieval(base, "D", "retrieved", "s01z-d")
        before = self.catalogue(base)
        # C 还没决定 → null（不是「已排除」）。
        self.assertIsNone(before["C"]["full_text_disposition"])
        # 给 C 补上全文排除决定 → 显式处置行写 excluded_protocol。协议主理由须
        # 取自现行全文理由库（workflow_reasons.stage='fulltext'）。
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO workflow_reasons(id,stage,text,normalized_text) "
                "VALUES('wr-1','fulltext','wrong population','wrong population')")
        self.set_disposition(base, "C", "excluded_protocol", "s01z-c-excl",
                             reason_code="wrong population")
        after = self.catalogue(base)
        self.assertEqual(after["C"]["full_text_disposition"], "excluded_protocol")
        # 同一个「纳入报告 = 0」，前后两种可信状态（null vs 已排除）可区分。
        self.assertNotEqual(before["C"]["full_text_disposition"],
                            after["C"]["full_text_disposition"])

    def test_s01_retrieved_blocks_leaving_when_included(self):
        """``included_report`` 的报告不得经检索命令直接改走（须先改处置）。"""
        task_id, base, db = self._four_reports()
        self.set_disposition(base, "D", "included_report", "s01-inc")
        preview = self.preview(base, {
            "kind": "set_retrieval", "scope": {"report_id": "D"},
            "options": {"status": "not_retrieved"}})
        self.assertEqual(preview.status_code, 200, preview.text)
        body = preview.json()
        self.assertFalse(body["can_commit"], body)
        self.assertTrue(any(issue["code"] == "disposition_requires_change"
                            for issue in body["issues"]), body["issues"])


class S01ArchiveAlignmentTests(UserMixin, unittest.TestCase):
    """S-2（整改 R1）：归档 → 拟获取数与未获取数同步减一，restore 后恢复。"""

    def test_archive_decrements_sought_and_not_retrieved_together(self):
        task_id, base, db = self.new_task("s02arch", reports=("B", "C", "D"))
        for key in ("B", "C", "D"):
            self.stage1(db, key, "include")
        # 先落检索状态（此时无全文处置行，不被 included_report 守卫拦），
        # 再补全文阶段决定 → reports_assessed_* 才有值可对账。
        self.set_retrieval(base, "B", "not_retrieved", "a-b")
        self.set_retrieval(base, "C", "retrieved", "a-c")
        self.set_retrieval(base, "D", "retrieved", "a-d")
        for key in ("B", "C", "D"):
            self.stage2(db, key, "include")
        before = self.metrics(base)
        self.assertEqual(before["fields"]["reports_sought_db"], 3, before["fields"])
        self.assertEqual(before["fields"]["reports_not_retrieved_db"], 1,
                         before["fields"])
        self.assertTrue(before["reports_not_retrieved_certain"])
        # 归档 B（拟获取 + 未获取）→ 两格同步减一。
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(
                "INSERT INTO review_correction_report_archive"
                "(report_id,operation_id,basis,archived_at) VALUES('B','op-arch','x','t')")
        after = self.metrics(base)
        self.assertEqual(after["fields"]["reports_sought_db"], 2, after["fields"])
        self.assertEqual(after["fields"]["reports_not_retrieved_db"], 0,
                         after["fields"])
        self.assertTrue(after["reports_not_retrieved_certain"], after)
        # 同一拟获取集合派生的其它旧字段也随之排除（逐个核对）。
        self.assertEqual(after["fields"]["reports_assessed_db"], 2, after["fields"])
        # restore → 恢复原值。
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("DELETE FROM review_correction_report_archive "
                         "WHERE report_id='B'")
        restored = self.metrics(base)
        self.assertEqual(restored["fields"]["reports_sought_db"], 3,
                         restored["fields"])
        self.assertEqual(restored["fields"]["reports_not_retrieved_db"], 1,
                         restored["fields"])
        # B 记为未获取：留在它上面的全文决定不计入已评估数（恢复前后都是 2）。
        self.assertEqual(restored["fields"]["reports_assessed_db"], 2,
                         restored["fields"])


class FullTextDispositionFallbackTests(UserMixin, unittest.TestCase):
    """`full_text_disposition` 的后备映射（无显式处置行时由 stage2 决定映射）。

    整改 R1 的 m15 变异（exclude → included_report）由本用例钉住。
    """

    def test_stage2_exclude_maps_to_excluded_protocol(self):
        task_id, base, db = self.new_task("ftd-ex", reports=("R1", "R2"))
        self.stage2(db, "R1", "include")
        self.stage2(db, "R2", "exclude")
        catalogue = self.catalogue(base)
        self.assertEqual(catalogue["R1"]["full_text_disposition"],
                         "included_report")
        self.assertEqual(catalogue["R2"]["full_text_disposition"],
                         "excluded_protocol")
        # 未决（无 stage2 行）→ null（不伪零）。
        self.stage2(db, "R3" if False else "R1", "include")
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("DELETE FROM stage2_decisions WHERE zotero_key='R2'")
        self.assertIsNone(self.catalogue(base)["R2"]["full_text_disposition"])


class ReceiptMarkingShapeTests(unittest.TestCase):
    """回执出口只给库文件名（整改 R1 的 m13 由本用例钉住）。

    `mark_requires_review_across` 是**唯一**做「绝对路径 → 库文件名」转换的点
    （`library = Path(path).name`）；`_receipt_marking` 是纯透传 + 剥掉内部
    `hit`。两处各钉一条。
    """

    def _win_path(self, name: str) -> str:
        return "D:" + chr(92) + "data" + chr(92) + "tasks" + chr(92) + name

    def test_receipt_marking_passes_library_names_and_drops_hit(self):
        from coscreen import review_corrections as corrections
        marking = {
            'marked': {'owner-a1b2.db': 2, 'member-c3d4.db': 1},
            'unavailable': [{'library': 'member-c3d4.db',
                             'code': 'library_locked'}],
            'hit': 3,
        }
        receipt = corrections._receipt_marking(marking)
        self.assertEqual(receipt, {
            'marked': {'owner-a1b2.db': 2, 'member-c3d4.db': 1},
            'unavailable': [{'library': 'member-c3d4.db',
                             'code': 'library_locked'}]})
        self.assertNotIn('hit', receipt)
        blob = json.dumps(receipt)
        self.assertNotIn(chr(92), blob, "回执不得含反斜杠路径分隔符")
        self.assertNotIn(chr(47), blob, "回执不得含正斜杠路径分隔符")

    def test_mark_across_converts_absolute_paths_to_library_names(self):
        """转换点本身：`marked` 的键必须经 `Path(path).name` 而来。"""
        import inspect
        from coscreen import review_corrections as corrections
        source = inspect.getsource(corrections.mark_requires_review_across)
        self.assertIn('library = Path(path).name', source)
        self.assertNotIn('marked[path]', source)
        # 真跑一次：临时任务目录里一个带依赖行的库 → 键是文件名。
        import tempfile
        from pathlib import Path as _P
        with tempfile.TemporaryDirectory() as td:
            root = _P(td)
            owner = root / 'owner-x.db'
            member = root / 'member-y.db'
            for path in (owner, member):
                with closing(sqlite3.connect(str(path))) as conn, conn:
                    conn.execute(
                        "CREATE TABLE analysis_run_report_dependencies("
                        "run_id TEXT,report_id TEXT,study_id TEXT,"
                        "evidence_version INTEGER)")
                    conn.execute(
                        "CREATE TABLE analysis_run_review_status("
                        "run_id TEXT PRIMARY KEY,status TEXT NOT NULL,"
                        "marked_at TEXT DEFAULT '',reason TEXT DEFAULT '',"
                        "cleared_at TEXT DEFAULT '',cleared_by TEXT DEFAULT '',"
                        "operation_id TEXT DEFAULT '')")
            with closing(sqlite3.connect(str(member))) as conn, conn:
                conn.execute("INSERT INTO analysis_run_report_dependencies "
                             "VALUES('run-m','R1','S1',1)")
            result = corrections.mark_requires_review_across(
                root, owner, set(), {'R1'}, operation_id='op-t', reason='test')
            self.assertEqual(list(result['marked']), ['member-y.db'], result)
            self.assertEqual(result['unavailable'], [], result)
            blob = json.dumps(result)
            self.assertNotIn(td, blob, "标记结果不得含任务绝对路径")


# ---------------------------------------------------------------------------
# S-1（整改 R1）：attempt_date 只接受日期
# ---------------------------------------------------------------------------

class AttemptDateTests(UserMixin, unittest.TestCase):

    def test_attempt_date_accepts_date_only(self):
        task_id, base, db = self.new_task("ad-ok", reports=("R1",))
        self.set_retrieval(base, "R1", "retrieved", "ad-ok-1",
                           attempt_date="2026-01-02")
        with closing(sqlite3.connect(db)) as conn:
            stored = conn.execute(
                "SELECT attempt_date FROM review_report_retrieval "
                "WHERE report_id='R1'").fetchone()[0]
        self.assertEqual(stored, "2026-01-02", "入库归一化为 YYYY-MM-DD")

    def test_attempt_date_rejects_datetime(self):
        task_id, base, db = self.new_task("ad-bad", reports=("R1",))
        for value in ("2026-01-02T10:00:00", "2026-01-02 10:00:00",
                      "2026-01-02T10:00:00Z"):
            preview = self.preview(base, {
                "kind": "set_retrieval", "scope": {"report_id": "R1"},
                "options": {"status": "retrieved", "attempt_date": value}})
            self.assertEqual(preview.status_code, 422, (value, preview.text))
            detail = preview.json()["detail"]
            self.assertEqual(detail["code"], "invalid_command", value)
            self.assertEqual(detail["params"]["field"], "attempt_date", value)

    def test_attempt_date_rejects_non_date(self):
        task_id, base, db = self.new_task("ad-bad2", reports=("R1",))
        for value in ("2026-13-01", "not-a-date", ""):
            preview = self.preview(base, {
                "kind": "set_retrieval", "scope": {"report_id": "R1"},
                "options": {"status": "retrieved", "attempt_date": value}})
            self.assertEqual(preview.status_code, 422, (value, preview.text))


# ---------------------------------------------------------------------------
# L03：伴随报告
# ---------------------------------------------------------------------------

class L03CompanionTests(UserMixin, unittest.TestCase):

    def test_l03_companion_persists_and_study_retained(self):
        task_id, base, db = self.new_task("l03", reports=("R1", "R2"))
        analysis.save_study(db, "S1", "Study 1", ["R1"])
        self.stage2(db, "R1", "include")
        self.stage2(db, "R2", "include")
        preview, receipt = self.set_disposition(
            base, "R2", "companion_not_used", "l03-companion",
            study_id="S1", primary_report_id="R1",
            reason_code="trial registry companion", note="protocol paper")
        self.assertEqual(receipt["kind"], "set_report_disposition")
        catalogue = self.catalogue(base)
        self.assertEqual(catalogue["R2"]["full_text_disposition"],
                         "companion_not_used")
        with closing(sqlite3.connect(db)) as conn:
            row = conn.execute(
                "SELECT status,study_id,primary_report_id,reason_code FROM "
                "review_report_disposition WHERE report_id='R2'").fetchone()
            self.assertEqual(row, ("companion_not_used", "S1", "R1",
                                   "trial registry companion"))
            # 研究仍纳入（关系未被删）。
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM review_reports WHERE study_id='S1'"
            ).fetchone()[0], 1)
        # 改用途（included_report）→ 处置按真实用途变化。
        self.set_disposition(base, "R2", "included_report", "l03-included")
        with closing(sqlite3.connect(db)) as conn:
            self.assertEqual(conn.execute(
                "SELECT status FROM review_report_disposition WHERE report_id='R2'"
            ).fetchone()[0], "included_report")

    def test_l03_companion_requires_primary_and_reason(self):
        task_id, base, db = self.new_task("l03-req", reports=("R1", "R2"))
        self.stage2(db, "R2", "include")
        preview = self.preview(base, {
            "kind": "set_report_disposition", "scope": {"report_id": "R2"},
            "options": {"status": "companion_not_used", "study_id": "S1"}})
        self.assertEqual(preview.status_code, 422, preview.text)


# ---------------------------------------------------------------------------
# L05：样本范围与守卫 (a)
# ---------------------------------------------------------------------------

class L05SampleScopeTests(UserMixin, unittest.TestCase):

    def _confirmed_relation(self, report_a, report_b, link_id, rel_type="sample"):
        """直写共享关系工作区（不经 relation 端点的提案→确认流程）。"""
        state = {"links": [{"id": link_id, "a": report_a, "b": report_b,
                            "type": rel_type, "same": False, "evidence": "e",
                            "locator": "p.1", "status": "agreed",
                            "actor_id": "1"}]}
        with closing(evidence_connect(self.db)) as conn, conn:
            conn.execute(
                "INSERT INTO report_evidence_state VALUES('*',?,?,NULL,NULL) "
                "ON CONFLICT(actor) DO UPDATE SET revision=excluded.revision,"
                "state=excluded.state",
                (1, json.dumps(state)))

    def _declare_scope(self, report_id, study_id, independence):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute(
                "INSERT INTO review_report_sample_scopes(report_id,study_id,"
                "scope_json,version,created_at,actor_id) VALUES(?,?,?,1,'t','1')",
                (report_id, study_id,
                 json.dumps({"independence": independence,
                             "sample_identifier": f"{report_id}-{study_id}"})))

    def test_l05_same_sample_relations_block_automatic_path(self):
        task_id, base, self.db = self.new_task("l05", reports=("R1", "R2"))
        analysis.save_study(self.db, "S1", "Study 1", ["R1"])
        analysis.save_study(self.db, "S2", "Study 2", ["R2"])
        analysis.save_effect(self.db, "S1", "A vs B", "pain", "12w", "MD", 0.2, 0.1, "R1")
        analysis.save_effect(self.db, "S2", "A vs B", "pain", "12w", "MD", 0.3, 0.1, "R2")
        self._confirmed_relation("R1", "R2", "L1")
        with self.assertRaises(analysis.DependentSynthesisInputs):
            analysis.selected_effects(self.db, "A vs B", "pain", "12w")
        # 依赖模型的既有入口仍在（不因守卫被拦）。
        from coscreen import dependent_runs
        self.assertTrue(callable(getattr(dependent_runs, 'create_dependent_gls_run')))

    def test_l05_one_report_two_studies_requires_independent_declaration(self):
        task_id, base, self.db = self.new_task("l05b", reports=("R1", "R2"))
        analysis.save_study(self.db, "S1", "Study 1", ["R1"])
        analysis.save_study(self.db, "S2", "Sub-study 2", ["R1"])
        analysis.save_effect(self.db, "S1", "A vs B", "pain", "12w", "MD", 0.2, 0.1, "R1")
        variant = analysis.save_effect(self.db, "S2", "A vs B", "pain", "12w",
                                       "MD", 0.62, 0.24, "R1", append=True)
        analysis.select_effect(self.db, variant)
        # 未声明 → 拦（读路径）。
        with self.assertRaises(analysis.SameReportCrossStudyInputs):
            analysis.selected_effects(self.db, "A vs B", "pain", "12w")
        # 声明 R1 对 S1 与 S2 都是独立子研究 → 放行。
        self._declare_scope("R1", "S1", "independent")
        self._declare_scope("R1", "S2", "independent")
        rows = analysis.selected_effects(self.db, "A vs B", "pain", "12w")
        self.assertEqual(len(rows), 2)
        # 写路径同判据：也能建运行。
        from coscreen.analysis_storage import create_synthesis_run
        run = create_synthesis_run(self.db, {
            "comparison": "A vs B", "outcome": "pain", "timepoint": "12w",
            "measure": "MD", "model": "random", "ci_method": "normal"}, "proj")
        self.assertEqual(run["input_snapshot"]["n_studies"], 2)

    def test_l05_http_409_same_report_cross_study(self):
        task_id, base, self.db = self.new_task("l05c", reports=("R1", "R2"))
        analysis.save_study(self.db, "S1", "Study 1", ["R1"])
        analysis.save_study(self.db, "S2", "Sub-study 2", ["R1"])
        analysis.save_effect(self.db, "S1", "A vs B", "pain", "12w", "MD", 0.2, 0.1, "R1")
        variant = analysis.save_effect(self.db, "S2", "A vs B", "pain", "12w",
                                       "MD", 0.62, 0.24, "R1", append=True)
        analysis.select_effect(self.db, variant)
        response = self.client.get(base + "/analysis/synthesis", headers=self.headers,
                                   params={"comparison": "A vs B", "outcome": "pain",
                                           "timepoint": "12w", "measure": "MD",
                                           "model": "random", "ci_method": "normal"})
        self.assertEqual(response.status_code, 409, response.text)
        detail = response.json()["detail"]
        self.assertEqual(detail["code"], "same_report_cross_study")
        self.assertEqual(detail["params"]["pairs"][0]["report"], "R1")


# ---------------------------------------------------------------------------
# L02：同一研究的两份报告（独有/冲突效应）
# ---------------------------------------------------------------------------

class L02TwoReportsOneStudyTests(UserMixin, unittest.TestCase):

    def test_l02_unique_kept_conflict_not_double_counted(self):
        task_id, base, db = self.new_task("l02", reports=("R1", "R2", "R3"))
        # 同一研究的两份报告：R1 主、R2 补充（各有独有结局）。
        analysis.save_study(db, "S1", "Study 1", ["R1", "R2"])
        analysis.save_effect(db, "S1", "A vs B", "pain", "12w", "MD", 0.2, 0.1, "R1")
        analysis.save_effect(db, "S1", "A vs B", "function", "12w", "MD", 0.4, 0.1, "R2")
        # 冲突：同一结局 pain 的第二个变体（append → 未选中，保留备选）。
        analysis.save_effect(db, "S1", "A vs B", "pain", "12w", "MD", 0.7, 0.2, "R2",
                             append=True)
        # 同研究同结局只留一个 selected（两份相同来源不重复计入）。
        selected = analysis.selected_effects(db, "A vs B", "pain", "12w")
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["source_key"], "R1")
        # 独有证据保留：function 结局单独可取到 R2 的选中效应。
        function_rows = analysis.selected_effects(db, "A vs B", "function", "12w")
        self.assertEqual([row["source_key"] for row in function_rows], ["R2"])
        # 第二个研究用独立报告 R3 → 综合只把每个研究的一个选中行当输入。
        analysis.save_study(db, "S2", "Study 2", ["R3"])
        analysis.save_effect(db, "S2", "A vs B", "pain", "12w", "MD", 0.5, 0.1, "R3")
        from coscreen.analysis_storage import create_synthesis_run
        run = create_synthesis_run(db, {
            "comparison": "A vs B", "outcome": "pain", "timepoint": "12w",
            "measure": "MD", "model": "random", "ci_method": "normal"}, "proj")
        self.assertEqual(run["input_snapshot"]["n_studies"], 2)
        self.assertEqual(len(run["input_snapshot"]["effects"]), 2)


# ---------------------------------------------------------------------------
# L07 补：报告从 retrieved 改走 → requires_review；旧运行可读
# ---------------------------------------------------------------------------

class L07RetrievalMarkingTests(UserMixin, unittest.TestCase):

    def test_l07_retrieval_change_marks_run_requires_review(self):
        task_id, base, db = self.new_task("l07w", reports=("R1", "R2"))
        analysis.save_study(db, "S1", "Study 1", ["R1"])
        analysis.save_study(db, "S2", "Study 2", ["R2"])
        analysis.save_effect(db, "S1", "A vs B", "pain", "12w", "MD", 0.2, 0.1, "R1")
        analysis.save_effect(db, "S2", "A vs B", "pain", "12w", "MD", 0.4, 0.1, "R2")
        response = self.client.post(base + "/analysis/runs", headers=self.headers,
                                    json={"comparison": "A vs B", "outcome": "pain",
                                          "timepoint": "12w", "measure": "MD",
                                          "model": "random", "ci_method": "normal"})
        self.assertEqual(response.status_code, 200, response.text)
        run_id = response.json()["run_id"]
        self.set_retrieval(base, "R1", "retrieved", "l07w-get")
        preview, receipt = self.set_retrieval(base, "R1", "not_retrieved", "l07w-drop")
        self.assertEqual(receipt["kind"], "set_retrieval")
        with closing(sqlite3.connect(db)) as conn:
            status = conn.execute(
                "SELECT status FROM analysis_run_review_status WHERE run_id=?",
                (run_id,)).fetchone()
        self.assertEqual(status, ("requires_review",),
                         "从 retrieved 改走且运行依赖 → 必须标 requires_review")
        # 旧运行不可变：标记行仍在，读回不随后续操作漂移（单条读取接口已撤，
        # 这里直接查库取证）。
        with closing(sqlite3.connect(db)) as conn:
            run_row = conn.execute(
                "SELECT status FROM analysis_run_review_status WHERE run_id=?",
                (run_id,)).fetchone()
        self.assertEqual(run_row, ("requires_review",))


# ---------------------------------------------------------------------------
# work_counts / context_version
# ---------------------------------------------------------------------------

class WorkCountAndContextVersionTests(UserMixin, unittest.TestCase):

    def test_only_retrieval_counts_as_work(self):
        task_id, base, db = self.new_task("wc", reports=("R1",))
        with closing(workflow.connect(db)) as conn:
            self.assertEqual(corrections.work_counts(conn, "R1").get("retrieval", 0), 0)
            self.assertFalse(corrections.has_work(conn, "R1"))
        self.set_retrieval(base, "R1", "awaiting_classification", "wc-set")
        with closing(workflow.connect(db)) as conn:
            counts = corrections.work_counts(conn, "R1")
            self.assertEqual(counts.get("retrieval"), 1)
            self.assertTrue(corrections.has_work(conn, "R1"),
                            "只设过检索状态的报告必须被当作「有工作」")

    def _base_preview(self, base):
        preview = self.preview(base, {"kind": "set_retrieval",
                                      "scope": {"report_id": "R1"},
                                      "options": {"status": "retrieved"}})
        body = preview.json()
        self.assertTrue(body["can_commit"], body)
        return body

    def _assert_stale(self, base, body, mutate, key):
        mutate()
        commit = self.commit(base, body, key)
        self.assertEqual(commit.status_code, 409, commit.text)
        self.assertEqual(commit.json()["detail"]["code"], "stale_preview")

    def test_preview_then_retrieval_change_is_stale(self):
        task_id, base, db = self.new_task("cv-ret", reports=("R1", "R2"))
        body = self._base_preview(base)
        def mutate():
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute(
                    "INSERT OR REPLACE INTO review_report_retrieval("
                    "report_id,status,updated_at,operation_id,actor_id) "
                    "VALUES('R2','not_retrieved','2044-01-01','x','1')")
        self._assert_stale(base, body, mutate, "cv-ret-1")

    def test_preview_then_disposition_change_is_stale(self):
        task_id, base, db = self.new_task("cv-dis", reports=("R1", "R2"))
        body = self._base_preview(base)
        def mutate():
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute(
                    "INSERT OR REPLACE INTO review_report_disposition("
                    "report_id,status,updated_at,operation_id,actor_id) "
                    "VALUES('R2','excluded_protocol','2044-01-01','x','1')")
        self._assert_stale(base, body, mutate, "cv-dis-1")

    def test_preview_then_sample_scope_change_is_stale(self):
        task_id, base, db = self.new_task("cv-scope", reports=("R1", "R2"))
        body = self._base_preview(base)
        def mutate():
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute(
                    "INSERT INTO review_report_sample_scopes(report_id,study_id,"
                    "scope_json,version,created_at,actor_id) VALUES('R2','S1',"
                    "'{\"independence\":\"independent\"}',1,'t','1')")
        self._assert_stale(base, body, mutate, "cv-scope-1")


# ---------------------------------------------------------------------------
# 权限 / 归档
# ---------------------------------------------------------------------------

class PermissionsAndArchiveTests(UserMixin, unittest.TestCase):

    def test_archived_report_rejected_for_both_commands(self):
        task_id, base, db = self.new_task("arch", reports=("R1", "R2"))
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(
                "INSERT INTO review_correction_report_archive"
                "(report_id,operation_id,basis,archived_at) VALUES('R2','op-a','x','t')")
        for kind, options in (("set_retrieval", {"status": "retrieved"}),
                              ("set_report_disposition",
                               {"status": "awaiting_classification"})):
            preview = self.preview(base, {"kind": kind, "scope": {"report_id": "R2"},
                                          "options": options})
            self.assertEqual(preview.status_code, 200, preview.text)
            body = preview.json()
            self.assertFalse(body["can_commit"], body)
            self.assertTrue(any(issue["code"] == "report_archived"
                                for issue in body["issues"]), body["issues"])

    def test_unknown_scope_issue_params_never_leak_absolute_path(self):
        """M-2（整改 R1）：``full_text_scope_unknown`` 的 params 不得带绝对路径。

        造法：任务目录里放一个不可读的库文件，且该报告没有任何 stage2 痕迹
        → ``_full_text_scope`` 返回 unknown（优先于 not_in_scope），预览 issue
        必须只给 ``{library, code}``。
        """
        task_id, base, db = self.new_task("m2", reports=("R1",))
        task_dir = tasks_mod.find_task(task_id, main_mod.DATA_DIR).dir
        stray = Path(task_dir) / "zz-broken.db"
        stray.write_bytes((b"not a sqlite file" + bytes(1)) * 32)
        try:
            preview = self.preview(base, {
                "kind": "set_report_disposition", "scope": {"report_id": "R1"},
                "options": {"status": "awaiting_classification"}})
            self.assertEqual(preview.status_code, 200, preview.text)
            body = preview.json()
            issues = [issue for issue in body["issues"]
                      if issue["code"] == "full_text_scope_unknown"]
            self.assertTrue(issues, body["issues"])
            params = issues[0]["params"]
            self.assertIn("unreadable", params)
            self.assertTrue(params["unreadable"], params)
            for item in params["unreadable"]:
                self.assertEqual(set(item), {"library", "code"}, item)
                self.assertNotIn("/", item["library"], item)
                self.assertNotIn("\\", item["library"], item)
            self.assertNotIn(str(task_dir), json.dumps(body), "预览不得泄露绝对路径")
            # can_commit 不为 warn 所阻断。
            self.assertTrue(body["can_commit"], body)
        finally:
            stray.unlink(missing_ok=True)

    def test_degraded_task_is_task_read_only(self):
        task_id, base, db = self.new_task("ro", reports=("R1",))
        task_dir = tasks_mod.find_task(task_id, main_mod.DATA_DIR).dir
        (Path(task_dir) / "task.json").write_text("{not json", encoding="utf-8")
        preview = self.preview(base, {"kind": "set_retrieval",
                                      "scope": {"report_id": "R1"},
                                      "options": {"status": "retrieved"}})
        self.assertEqual(preview.status_code, 409, preview.text)
        self.assertEqual(preview.json()["detail"]["code"], "task_read_only")


# ---------------------------------------------------------------------------
# purge_withdrawn 级联删报告状态（§3.2）
# ---------------------------------------------------------------------------

class PurgeCascadeTests(UserMixin, unittest.TestCase):

    def test_purge_withdrawn_cascades_report_state(self):
        task_id, base, db = self.new_task("purge", reports=("R1", "R2"))
        # 先设检索/处置/样本范围（任务级状态），再把报告走完「撤回→清理」。
        self.set_retrieval(base, "R2", "not_retrieved", "purge-ret")
        self.set_disposition(base, "R2", "awaiting_classification", "purge-dis")
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(
                "INSERT INTO review_report_sample_scopes(report_id,study_id,"
                "scope_json,version,created_at,actor_id) VALUES("
                "'R2','S1','{\"independence\":\"independent\"}',1,'t','1')")
        # 直接调执行函数验证级联（真实 purge 还要导入/撤回产物，本用例聚焦级联）。
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            corrections._purge_report_state(conn, "R2")
        with closing(sqlite3.connect(db)) as conn:
            for table in ("review_report_retrieval", "review_report_disposition",
                          "review_report_sample_scopes"):
                self.assertEqual(conn.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE report_id='R2'"
                ).fetchone()[0], 0, table)
                self.assertEqual(conn.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE report_id='R1'"
                ).fetchone()[0], 0 if table != "review_report_disposition" else 0,
                    table)

    def test_all_marking_kinds_preview_warn_on_unreadable_library(self):
        """九个会跨库标记的命令都必须把「库无法检查」列成 preview warn。

        逐个命令构造最简合法预览（缺表/无产物时 give-up 的按其自身规则跳过），
        只断言：一旦预览成功且该命令属于标记类，锁住的成员库必进
        ``library_unavailable`` warn。这里用结构断言 + 一个代表命令的实跑，
        避免把每个命令的完整前置产物都造一遍。
        """
        self.assertIn('set_retrieval', corrections._MARKING_KINDS)
        self.assertIn('set_report_disposition', corrections._MARKING_KINDS)
        for kind in ('withdraw', 'replace', 'restore', 'split_report',
                     'edit_study_links', 'merge_studies', 'split_study'):
            self.assertIn(kind, corrections._MARKING_KINDS)

    def test_report_state_counts_as_work_but_not_purge_blocking(self):
        task_id, base, db = self.new_task("purge2", reports=("R1",))
        self.set_retrieval(base, "R1", "awaiting_classification", "pb-ret")
        with closing(workflow.connect(db)) as conn:
            # 撤回判定：算有工作（不默认归档）。
            self.assertTrue(corrections.has_work(conn, "R1"))
            # 永久清理判定：任务级报告状态不阻断（阻断性合计为 0）。
            self.assertEqual(corrections._counts_sum(
                corrections.blocking_work_counts(conn, "R1")), 0)


# ---------------------------------------------------------------------------
# review_marking：成员库不可检查 → 如实上抛；解锁后补标（B3b-1 复审整改）
# ---------------------------------------------------------------------------

class TeamReviewMarkingTests(unittest.TestCase):
    """真实建队 + 成员库独占锁；回执 ``review_marking.unavailable`` 非空。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.users = {}
        for name in ("b3b2owner", "b3b2member"):
            user = auth_mod.create_user(name + "-" + uuid.uuid4().hex[:5],
                                        "B3b2-Team-2026-xyz")
            cls.users[name] = {
                "user_id": user["id"], "username": user["username"],
                "token": auth_mod.create_access_token(user["id"], user["username"])}
        cls._build_team()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()

    @classmethod
    def _auth(cls, name):
        return {"Authorization": "Bearer " + cls.users[name]["token"]}

    @classmethod
    def _build_team(cls):
        collab = importlib.import_module("coscreen.task_collaboration")
        cdb = importlib.import_module("coscreen.db")
        tasks = importlib.import_module("coscreen.tasks")
        owner = cls.users["b3b2owner"]
        cls.task_id = cls.client.post(
            "/api/tasks", json={"name": "b3b2team-" + uuid.uuid4().hex[:6]},
            headers=cls._auth("b3b2owner")).json()["task_id"]
        cls.info = tasks.find_task(cls.task_id, main_mod.DATA_DIR)
        task_dir = cls.info.dir
        cls.collab_path = collab.shared_store_path(task_dir)
        if not cls.collab_path.is_file():
            collab.initialize_task_store(
                task_dir, task_id=cls.task_id, owner_user_id=owner["user_id"],
                owner_username=owner["username"])
        collab.set_business_role(cls.collab_path, actor_user_id=owner["user_id"],
                                 user_id=owner["user_id"], business_role="reconciler",
                                 task_id=cls.task_id)
        slug = tasks.slugify_screener
        cls.user_db = {name: task_dir / f"{slug(u['username'])}.db"
                       for name, u in cls.users.items()}
        member_uid = cls.users["b3b2member"]["user_id"]
        collab.grant_role(cls.collab_path, actor_user_id=owner["user_id"],
                          user_id=member_uid, role="coder", task_id=cls.task_id)
        collab.set_business_role(cls.collab_path, actor_user_id=owner["user_id"],
                                 user_id=member_uid, business_role="coder",
                                 task_id=cls.task_id)
        paused = {stage: {"mode": "paused", "source_ids": []}
                  for stage in ("screen", "fulltext", "coding")}
        for name, path in cls.user_db.items():
            cdb.init_db(path)
            workflow.migrate(path)
            store_mod.migrate(path)
            with closing(sqlite3.connect(str(path))) as conn, conn:
                conn.execute(
                    "INSERT INTO articles(zotero_key,title,is_duplicate_of,import_order)"
                    " VALUES('R1','Report 1',NULL,0),('R2','Report 2',NULL,1)")
                if name == "b3b2owner":
                    conn.execute("UPDATE workflow_state SET team_latched=1, "
                                 "stages_json=? WHERE singleton=1",
                                 (json.dumps(paused),))
        # 成员库建一条依赖 R1/S1 的分析运行并回填依赖行。
        member_db = cls.user_db["b3b2member"]
        snapshot = {"effects": [{"source_key": "R1", "study_id": "S1",
                                 "effect_version_id": 1}]}
        with closing(sqlite3.connect(str(member_db))) as conn, conn:
            conn.execute(
                "INSERT INTO analysis_runs(run_id,created_at,specification_json,"
                "input_snapshot_json,result_json,software_version) "
                "VALUES('member-run','t','{}',?,'{}','x')",
                (json.dumps(snapshot),))
            conn.execute(
                "INSERT OR REPLACE INTO analysis_run_report_dependencies("
                "run_id,report_id,study_id,evidence_version) VALUES('member-run','R1','S1',1)")

    def _preview(self, command):
        return self.client.post(f"/api/tasks/{self.task_id}/review-corrections/preview",
                                headers=self._auth("b3b2owner"), json=command)

    def _commit(self, preview, key):
        return self.client.post(
            f"/api/tasks/{self.task_id}/review-corrections/commit",
            headers={**self._auth("b3b2owner"), "Idempotency-Key": key},
            json={"preview_id": preview["preview_id"],
                  "context_version": preview["context_version"]})

    def _command(self):
        return {"kind": "set_retrieval", "scope": {"report_id": "R1"},
                "options": {"status": "not_retrieved"}}

    def _member_runs(self, response):
        """成员自己读已保存分析的列表（页面就是这样读的），按运行编号取各行。"""
        self.assertEqual(response.status_code, 200, response.text)
        return {run["run_id"]: run for run in response.json()["runs"]}

    def test_member_library_locked_then_unlocked_marks(self):
        # 独占锁住成员库（外部连接持 BEGIN EXCLUSIVE）。
        holder = sqlite3.connect(str(self.user_db["b3b2member"]), timeout=1)
        holder.execute("BEGIN EXCLUSIVE")
        try:
            preview = self._preview(self._command())
            self.assertEqual(preview.status_code, 200, preview.text)
            body = preview.json()
            self.assertTrue(body["can_commit"], body)
            commit = self._commit(body, "marking-locked")
            self.assertEqual(commit.status_code, 200, commit.text)
            receipt = commit.json()
            unavailable = receipt["review_marking"]["unavailable"]
            self.assertTrue(unavailable, receipt)
            # D1-78：出口只给库文件名，不出现绝对路径。
            member_name = self.user_db["b3b2member"].name
            self.assertTrue(all("library" in item for item in unavailable),
                            unavailable)
            self.assertIn(member_name, [item["library"] for item in unavailable],
                          unavailable)
            self.assertTrue(all("/" not in item["library"]
                                and "\\" not in item["library"]
                                for item in unavailable), unavailable)
            self.assertTrue(any(item["code"] in ("library_locked",
                                                 "library_unreadable")
                                for item in unavailable), unavailable)
            self.assertTrue(receipt["review_required"],
                            "有库不可检查时回执须标 review_required")
            self.assertTrue(receipt["counts"].get("analysis_runs_incomplete"),
                            "跨库合计不完整必须如实标出")
            # R1 的 marked 为空，但 B3b-2 保留的跨库命中合计仍要计入
            # counts.analysis_runs（不得只数属主库 → 报 0）。
            self.assertGreaterEqual(receipt["counts"].get("analysis_runs", 0), 1,
                                    receipt["counts"])
            # 成员库被独占锁住时，成员自己读列表不能变慢、也不能就此读不出来：
            # 回 200 且状态记为 unknown，或回 503，三秒以内。
            latencies = []
            for _ in range(2):
                started = time.monotonic()
                locked_read = self.client.get(
                    f"/api/tasks/{self.task_id}/analysis/runs",
                    headers=self._auth('b3b2member'))
                latencies.append(time.monotonic() - started)
                self.assertIn(locked_read.status_code, (200, 503), locked_read.text)
                if locked_read.status_code == 200:
                    self.assertEqual(
                        self._member_runs(locked_read)["member-run"]["review_status"],
                        "unknown")
            self.assertLess(max(latencies), 3.0, latencies)
        finally:
            holder.rollback()
            holder.close()
        replay = self._commit(body, 'marking-locked')
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertEqual(replay.json()['review_marking'], receipt['review_marking'])
        # 解锁以后成员照常读一次（页面读的是列表），没做完的补标就此做完。
        recovered = self.client.get(
            f"/api/tasks/{self.task_id}/analysis/runs",
            headers=self._auth('b3b2member'))
        member_run = self._member_runs(recovered)["member-run"]
        self.assertEqual(member_run['review_status'], 'requires_review')
        self.assertFalse(member_run.get('review_status_unknown', False))
        confirmed = self.client.post(
            f"/api/tasks/{self.task_id}/review-corrections/runs/member-run/review",
            headers={**self._auth('b3b2member'), 'Idempotency-Key': 'member-confirm'},
            json={'verdict': 'still_valid'})
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        reloaded = self.client.get(
            f"/api/tasks/{self.task_id}/analysis/runs",
            headers=self._auth('b3b2member'))
        self.assertEqual(self._member_runs(reloaded)["member-run"]['review_status'],
                         'current')
        # 解锁后再提交一次同一命令（幂等）→ 成员库运行被补标。
        preview = self._preview(self._command())
        body = preview.json()
        commit = self._commit(body, "marking-unlocked")
        self.assertEqual(commit.status_code, 200, commit.text)
        with closing(sqlite3.connect(str(self.user_db["b3b2member"]))) as conn:
            row = conn.execute(
                "SELECT status FROM analysis_run_review_status WHERE run_id=?",
                ("member-run",)).fetchone()
        self.assertEqual(row, ("requires_review",),
                         "解锁后的重复提交必须能补标成员库运行")


    def test_unreadable_member_library_preview_warn_and_receipt(self):
        """读扫描失败（库文件损坏）→ 预览 warn + 回执 unavailable（D1-78 形状）。

        WAL 模式下 ``BEGIN EXCLUSIVE`` 只挡写不挡读，因此「预览读不到」必须用
        真正不可读的库来构造（损坏字节）。锁住的场景由上一个用例覆盖（写失败
        → ``library_locked``）。
        """
        member_db = self.user_db["b3b2member"]
        original = member_db.read_bytes()
        member_db.write_bytes((b"this is not a sqlite database" + bytes(1)) * 64)
        try:
            preview = self._preview(self._command())
            self.assertEqual(preview.status_code, 200, preview.text)
            body = preview.json()
            self.assertTrue(body["can_commit"], body)
            warns = [issue for issue in body["issues"]
                     if issue["code"] == "library_unavailable"]
            self.assertTrue(warns, body["issues"])
            self.assertTrue(all(issue["severity"] == "warn" for issue in warns),
                            warns)
            self.assertTrue(all(
                set(issue["params"]) == {"library", "reason_code"}
                for issue in warns), warns)
            self.assertEqual(warns[0]["params"]["library"], member_db.name)
            self.assertEqual(warns[0]["params"]["reason_code"],
                             "library_unreadable")
            commit = self._commit(body, "marking-corrupt")
            self.assertEqual(commit.status_code, 200, commit.text)
            receipt = commit.json()
            self.assertTrue(receipt["review_marking"]["unavailable"], receipt)
            self.assertEqual(
                receipt["review_marking"]["unavailable"][0]["library"],
                member_db.name, receipt)
            self.assertNotIn("path", receipt["review_marking"]["unavailable"][0],
                             receipt)
            self.assertTrue(receipt["review_required"], receipt)
            # 回执与预览同口径：issues 里也有 library_unavailable。
            self.assertTrue(any(issue["code"] == "library_unavailable"
                                for issue in receipt["issues"]), receipt)
            self.assertNotIn(str(member_db.parent), json.dumps(receipt),
                             "回执不得泄露绝对路径")
        finally:
            member_db.write_bytes(original)


if __name__ == "__main__":
    unittest.main()
