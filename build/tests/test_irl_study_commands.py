# -*- coding: utf-8 -*-
"""IRL-1 B3b-1｜研究图命令与分析依赖底座。

覆盖任务书 §4 / 验收矩阵：
  L01 两份报告（各有 PDF 与效应）经 ``edit_study_links`` 挂同一研究
  L04 一份报告经 ``split_study``(also_link) 同时挂两研究，各带 locator；移除其一另一仍在
  L06 三份报告 A~B、B~C（同研究）、A~C（不同研究）→ ``conflicts[]`` 待裁决，不自动折叠
  L07 建综合运行 → ``merge_studies`` → 依赖精确列出受影响运行、旧运行仍可读、
      ``review_status='requires_review'`` → 确认端点回 ``current`` → 重算新运行 current
  团队 成员无裁决权 403 / 有权限但阶段未全暂停 409 stage_locked / 成员库运行也标 requires_review
  归档交叉 对已归档报告 ``edit_study_links add`` → 拒绝
  只读  降级任务 → 409 task_read_only
  迁移  12/17 在属主库、成员库、单人库到位；回填幂等（二跑零行）；缺表读路径不 500
  context_version 参数化：新建研究/改研究名/改关系角色/合并/新增运行 → 提交 409 stale_preview
  不复制数据 合并/拆分后 ``review_effects`` 行数与 ``source_key`` 集合不变

全部合成数据、临时任务目录、真实 HTTP 端点与真实 SQLite 断言。
运行：``pytest build/tests/test_irl_study_commands.py -q``。
"""
from __future__ import annotations

import gc
import importlib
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

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_irl1_b3b1_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402
from coscreen import db as db_mod  # noqa: E402
from coscreen import review_analysis as analysis  # noqa: E402
from coscreen import review_corrections as corrections  # noqa: E402
from coscreen import review_imports as store_mod  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from coscreen.models import Article  # noqa: E402

WORKTREE = str(Path(__file__).resolve().parents[2])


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
            name = "b3b1-shared-" + uuid.uuid4().hex[:6]
            user = auth_mod.create_user(name, "B3b1-Study-Commands-2026")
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

    def studies(self, base, query=""):
        response = self.client.get(base + "/analysis/studies" + query,
                                   headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["studies"]

    def migrate(self, db):
        store_mod.migrate(db)


# ---------------------------------------------------------------------------
# 迁移 12/17
# ---------------------------------------------------------------------------

class MigrationTests(UserMixin, unittest.TestCase):
    """迁移 12（aliases）/17（依赖+复核状态）在各类库到位；回填幂等。"""

    def _versions(self, db):
        with closing(sqlite3.connect(db)) as conn:
            return [row[0] for row in conn.execute(
                "SELECT version FROM workflow_migrations ORDER BY version")]

    def _tables(self, db):
        with closing(sqlite3.connect(db)) as conn:
            return {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}

    def test_versions_registered_exactly(self):
        """迁移号段是精确集合：新版本 12/15/17 显式登记（不是放宽）。"""
        self.assertIn(12, corrections.VERSIONS)
        self.assertIn(15, corrections.VERSIONS)
        self.assertIn(17, corrections.VERSIONS)
        self.assertEqual(sorted(corrections.VERSIONS), [12, 14, 15, 17])

    def test_single_owner_library_has_all_three_tables(self):
        task_id, base, db = self.new_task("mig-solo")
        self.migrate(db)
        versions = self._versions(db)
        self.assertIn(12, versions)
        self.assertIn(17, versions)
        tables = self._tables(db)
        self.assertIn("review_study_aliases", tables)
        self.assertIn("analysis_run_report_dependencies", tables)
        self.assertIn("analysis_run_review_status", tables)

    def test_backfill_is_idempotent(self):
        """迁移 17 回填幂等：二跑零行。"""
        task_id, base, db = self.new_task("mig-backfill")
        analysis.save_study(db, "S1", "Study 1", ["R1", "R2"])
        analysis.save_effect(db, "S1", "A vs B", "pain", "12w", "MD", 0.2, 0.1, "R1")
        analysis.save_effect(db, "S1", "A vs B", "pain", "12w", "MD", 0.3, 0.1, "R2")
        self.migrate(db)
        with closing(sqlite3.connect(db)) as conn:
            first = conn.execute(
                "SELECT COUNT(*) FROM analysis_run_report_dependencies").fetchone()[0]
            # 手工删除版本 17 行再跑：回填应重新补齐，且第二次再删再跑行数稳定。
            conn.execute("DELETE FROM workflow_migrations WHERE version=17")
            conn.commit()
        self.migrate(db)
        with closing(sqlite3.connect(db)) as conn:
            second = conn.execute(
                "SELECT COUNT(*) FROM analysis_run_report_dependencies").fetchone()[0]
            # 直接重跑回填函数（不经迁移）应零新增。
            from coscreen import review_workflow as wf
            with closing(wf.connect(db)) as conn2, conn2:
                added = corrections._backfill_run_dependencies(conn2)
        self.assertEqual(added, 0, "二跑回填必须零行")
        self.assertEqual(first, second)

    def test_read_paths_tolerate_missing_tables(self):
        """缺表时读路径不 500：旧库（仅分析域 schema）run 读取给 current。"""
        task_id, base, db = self.new_task("mig-missing")
        # 只有分析域 schema、无 17 表：直接读 run 列表/单 run 不应 500。
        response = self.client.get(base + "/analysis/runs/nonexistent-run",
                                   headers=self.headers)
        self.assertEqual(response.status_code, 404, response.text)
        # report-evidence?catalogue=true 也不应因缺 12/17 表 500。
        cat = self.client.get(base + "/report-evidence?catalogue=true",
                              headers=self.headers)
        self.assertEqual(cat.status_code, 200, cat.text)
        self.assertIn("conflicts", cat.json())


# ---------------------------------------------------------------------------
# L01 / L04
# ---------------------------------------------------------------------------

class StudyLinkCommandTests(UserMixin, unittest.TestCase):

    def test_l01_two_reports_one_study(self):
        task_id, base, db = self.new_task("l01")
        with closing(sqlite3.connect(db)) as conn, conn:
            for key in ("R1", "R2"):
                conn.execute(
                    "INSERT INTO fulltexts(zotero_key,filename,path,sha256,n_pages,added_at) "
                    "VALUES(?,?,?,?,1,'t')",
                    (key, f"{key}.pdf", f"pdfs/{key}.pdf", "sha-" + key))
        # 建研究并挂 R1，再挂 R2。
        _, receipt = self.do(base, {
            "kind": "edit_study_links", "scope": {"new_study_label": "Study 1"},
            "options": {"add": [{"report_id": "R1", "role": "primary", "locator": "p.1"}]}},
            "l01-create")
        study_id = receipt["created_study_ids"][0]
        self.do(base, {
            "kind": "edit_study_links", "scope": {"study_id": study_id},
            "options": {"add": [{"report_id": "R2", "role": "supplementary",
                                 "locator": "App A"}]}}, "l01-add2")
        studies = self.studies(base)
        self.assertEqual(len(studies), 1)
        self.assertEqual(sorted(studies[0]["reports"]), ["R1", "R2"])
        links = {item["report_id"]: item for item in studies[0]["links"]}
        self.assertEqual(links["R1"]["role"], "primary")
        self.assertEqual(links["R2"]["role"], "supplementary")
        self.assertEqual(links["R2"]["locator"], "App A")
        # 两份效应各自 source_key，互不覆盖；PDF 仍可定位。
        analysis.save_effect(db, study_id, "A vs B", "pain", "12w", "MD", 0.2, 0.1, "R1")
        analysis.save_effect(db, study_id, "A vs B", "pain", "24w", "MD", 0.3, 0.1, "R2")
        with closing(sqlite3.connect(db)) as conn:
            keys = {row[0] for row in conn.execute("SELECT source_key FROM review_effects")}
            self.assertEqual(keys, {"R1", "R2"})
            paths = dict(conn.execute("SELECT zotero_key,path FROM fulltexts"))
        self.assertEqual(paths, {"R1": "pdfs/R1.pdf", "R2": "pdfs/R2.pdf"})

    def test_l04_one_report_two_studies_split_also_link(self):
        task_id, base, db = self.new_task("l04")
        analysis.save_study(db, "S1", "Study 1", ["R1"])
        analysis.save_effect(db, "S1", "A vs B", "pain", "12w", "MD", 0.2, 0.1, "R1")
        # split_study also_link：R1 同时挂 S1 与新建研究。
        _, receipt = self.do(base, {
            "kind": "split_study", "scope": {"study_id": "S1"},
            "options": {"new_study_label": "Study 2",
                        "report_links": [{"report_id": "R1", "action": "also_link",
                                          "role": "other", "locator": "sub-study 2"}],
                        "resolutions": []}}, "l04-split")
        new_id = receipt["created_study_ids"][0]
        with closing(sqlite3.connect(db)) as conn:
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM review_reports WHERE zotero_key='R1'"
            ).fetchone()[0], 2)
        links = {item["study_id"]: item for item in self.studies(base)
                 for item in item["links"] if item["report_id"] == "R1"}
        self.assertEqual(links["S1"]["locator"], "")
        self.assertEqual(links[new_id]["locator"], "sub-study 2")
        # 从新研究移除 R1，S1 关系仍在。
        self.do(base, {
            "kind": "edit_study_links", "scope": {"study_id": new_id},
            "options": {"remove": [{"report_id": "R1"}]}}, "l04-remove")
        with closing(sqlite3.connect(db)) as conn:
            self.assertEqual(conn.execute(
                "SELECT study_id FROM review_reports WHERE zotero_key='R1'"
            ).fetchall(), [("S1",)])

    def test_l04b_no_data_copied_on_merge(self):
        """E.6：合并不在报告之间复制数据（effects 行数/source_key 集合不变）。"""
        task_id, base, db = self.new_task("ncopy")
        analysis.save_study(db, "S1", "Study 1", ["R1"])
        analysis.save_study(db, "S2", "Study 2", ["R2"])
        analysis.save_effect(db, "S1", "A vs B", "pain", "12w", "MD", 0.2, 0.1, "R1")
        analysis.save_effect(db, "S2", "A vs B", "pain", "24w", "MD", 0.3, 0.1, "R2")
        with closing(sqlite3.connect(db)) as conn:
            before_rows = conn.execute("SELECT COUNT(*) FROM review_effects").fetchone()[0]
            before_keys = sorted(row[0] for row in conn.execute(
                "SELECT source_key FROM review_effects"))
        self.do(base, {
            "kind": "merge_studies", "scope": {"study_id": "S1"},
            "options": {"source_study_ids": ["S2"], "resolutions": []}}, "ncopy-merge")
        with closing(sqlite3.connect(db)) as conn:
            after_rows = conn.execute("SELECT COUNT(*) FROM review_effects").fetchone()[0]
            after_keys = sorted(row[0] for row in conn.execute(
                "SELECT source_key FROM review_effects"))
        self.assertEqual(after_rows, before_rows, "合并不得增删效应行")
        self.assertEqual(after_keys, before_keys, "合并不得改 source_key 集合")


# ---------------------------------------------------------------------------
# L06 冲突
# ---------------------------------------------------------------------------

class ConflictTests(UserMixin, unittest.TestCase):

    def test_l06_conflicts_surface_not_folded(self):
        task_id, base, db = self.new_task("l06")
        # 直接写共享确认工作区：A~B same、B~C same、A~C independent。
        links = [
            {"id": "l-ab", "a": "A", "b": "B", "type": "study", "same": True,
             "evidence": "e1", "locator": "", "status": "agreed"},
            {"id": "l-bc", "a": "B", "b": "C", "type": "study", "same": True,
             "evidence": "e2", "locator": "", "status": "agreed"},
            {"id": "l-ac", "a": "A", "b": "C", "type": "independent", "same": False,
             "evidence": "e3", "locator": "", "status": "agreed"},
        ]
        state = {"links": links, "drafts": [], "method": "jbi", "review": "quant",
                 "interpretations": {}, "confidence": {}, "duplicatePairs": {},
                 "question": {}, "appraisals": {}, "appraisalTool": "jbi",
                 "analysisChoices": {}}
        # 先 GET 一次让 report_evidence 惰性建表，再直写共享确认工作区。
        warm = self.client.get(base + "/report-evidence", headers=self.headers)
        self.assertEqual(warm.status_code, 200, warm.text)
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO report_evidence_state(actor,revision,state,"
                "previous,previous_stage) VALUES('*',1,?,NULL,NULL)",
                (json.dumps(state),))
        response = self.client.get(base + "/report-evidence", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertTrue(body["conflicts"], "相互矛盾关系必须给出 conflicts[]")
        # 既有关系原样保留（不自动折叠、不抹除证据）。
        confirmed = {item["id"]: item for item in body["confirmed"]}
        self.assertEqual(set(confirmed), {"l-ab", "l-bc", "l-ac"})
        self.assertEqual(confirmed["l-ac"]["status"], "agreed")
        ac = next(item for item in body["conflicts"]
                  if set(item["reports"]) == {"A", "C"})
        self.assertIn("l-ac", ac["link_ids"])


# ---------------------------------------------------------------------------
# L07 分析依赖与复核
# ---------------------------------------------------------------------------

class RunReviewTests(UserMixin, unittest.TestCase):

    def setUp(self):
        self.task_id, self.base, self.db = self.new_task("l07")
        analysis.save_study(self.db, "S1", "Study 1", ["R1", "R2"])
        analysis.save_study(self.db, "S2", "Study 2", ["R3"])
        analysis.save_effect(self.db, "S1", "A vs B", "pain", "12w", "MD", 0.2, 0.1, "R1")
        analysis.save_effect(self.db, "S2", "A vs B", "pain", "12w", "MD", 0.4, 0.12, "R3")
        created = self.client.post(self.base + "/analysis/runs", headers=self.headers,
                                   json={"comparison": "A vs B", "outcome": "pain",
                                         "timepoint": "12w", "measure": "MD",
                                         "model": "random", "ci_method": "normal"})
        self.assertEqual(created.status_code, 200, created.text)
        self.run_id = created.json()["run_id"]
        self.migrate(self.db)

    def _deps(self):
        with closing(sqlite3.connect(self.db)) as conn:
            return conn.execute(
                "SELECT run_id,report_id,study_id FROM analysis_run_report_dependencies "
                "ORDER BY report_id").fetchall()

    def test_l07_dependencies_list_exact_affected_runs(self):
        deps = self._deps()
        self.assertEqual({row[1] for row in deps}, {"R1", "R3"})
        self.assertTrue(all(row[0] == self.run_id for row in deps))

    def test_l07_alias_resolution_on_later_edit(self):
        """合并后再改图：历史依赖的源研究 id 经 aliases 归到目标才命中（D1-47）。

        构造一条**只依赖 S2** 的旧运行（直插运行+依赖行，D1-47 历史事实）；
        merge S2→S1 后依赖行仍写 S2；随后的「只涉及 S1」编辑必须经 aliases
        把 S2 归到 S1 才命中。变异「命中不解析 aliases」→ 该运行不被重新
        标 requires_review → 本用例红。
        """
        snapshot = {"effects": [{"source_key": "R3", "study_id": "S2",
                                 "effect_version_id": 1}]}
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute(
                "INSERT INTO analysis_runs(run_id,created_at,specification_json,"
                "input_snapshot_json,result_json,software_version) "
                "VALUES('only-s2', 't', '{}', ?, '{}', 'x')", (json.dumps(snapshot),))
            conn.execute(
                "INSERT OR REPLACE INTO analysis_run_report_dependencies("
                "run_id,report_id,study_id,evidence_version) "
                "VALUES('only-s2','R3','S2',1)")
        effect_id = self._effect_id("S2")
        self.do(self.base, {
            "kind": "merge_studies", "scope": {"study_id": "S1"},
            "options": {"source_study_ids": ["S2"],
                        "resolutions": [{"object_kind": "effect",
                                         "object_id": effect_id,
                                         "action": "review_required"}]}},
            "l07-alias-merge")
        # 清掉第一次标记（合并本身当然命中 only-s2），验证后续纯 S1 编辑。
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("DELETE FROM analysis_run_review_status WHERE run_id='only-s2'")
        preview, _ = self.do(self.base, {
            "kind": "edit_study_links", "scope": {"study_id": "S1"},
            "options": {"add": [{"report_id": "R2", "role": "supplementary"}]}},
            "l07-alias-edit")
        self.assertGreaterEqual(preview["counts"]["analysis_runs"], 1)
        with closing(sqlite3.connect(self.db)) as conn:
            row = conn.execute(
                "SELECT status FROM analysis_run_review_status WHERE run_id='only-s2'"
            ).fetchone()
        self.assertEqual(row, ("requires_review",),
                         "只依赖 S2 的运行须经 aliases 归到 S1 后被重新标记")

    def test_work_counts_counts_dependencies_and_requires_review(self):
        """§3.4：报告在依赖表有行、或所在研究有待复核运行，都算「有工作」。"""
        from coscreen import review_workflow as workflow
        # 先造出依赖行与 requires_review 标记（run 已由 setUp 建好）。
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO analysis_run_review_status("
                "run_id,status,marked_at,reason,cleared_at,cleared_by,operation_id) "
                "VALUES(?, 'requires_review', 't', 'studies_merged', '', '', 'op')",
                (self.run_id,))
        with closing(workflow.connect(self.db)) as conn:
            counts = corrections.work_counts(conn, "R1")
            self.assertTrue(corrections.has_work(conn, "R1"))
        self.assertGreaterEqual(counts.get("run_dependency", 0), 1)
        self.assertGreaterEqual(counts.get("run_requires_review", 0), 1)

    def test_new_run_records_dependencies(self):
        """新运行（迁移 17 之后创建）也必须写依赖行（save_analysis_run 内联）。"""
        from coscreen import review_workflow as workflow
        created = self.client.post(self.base + "/analysis/runs", headers=self.headers,
                                   json={"comparison": "A vs B", "outcome": "pain",
                                         "timepoint": "12w", "measure": "MD",
                                         "model": "random", "ci_method": "normal"})
        self.assertEqual(created.status_code, 200, created.text)
        new_id = created.json()["run_id"]
        with closing(workflow.connect(self.db)) as conn:
            rows = conn.execute(
                "SELECT report_id,study_id FROM analysis_run_report_dependencies "
                "WHERE run_id=? ORDER BY report_id", (new_id,)).fetchall()
        self.assertEqual([tuple(r) for r in rows],
                         [("R1", "S1"), ("R3", "S2")],
                         "新运行必须写入与快照一致的依赖行")

    def test_remove_linked_report_with_analysis_is_blocked(self):
        """移除有分析数据的报告：预览列依赖、未给处置则 can_commit:false。"""
        preview = self.preview(self.base, {
            "kind": "edit_study_links", "scope": {"study_id": "S1"},
            "options": {"remove": [{"report_id": "R1"}]}})
        self.assertEqual(preview.status_code, 200, preview.text)
        body = preview.json()
        self.assertFalse(body["can_commit"], body)
        self.assertTrue(any(issue["code"] == "analysis_dependency"
                            for issue in body["issues"]), body["issues"])
        self.assertTrue(any(effect["effect"] == "requires_review"
                            for effect in body["effects"]), body["effects"])

    def test_selection_collision_blocks_merge_move(self):
        """合并 move 源效应撞目标选层唯一约束 → block（不得静默丢），不建运行。"""
        # 让 S2 的效应与 S1 的效应落在同一选层且都为 selected。
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("UPDATE review_effects SET comparison='A vs B', outcome='pain', "
                         "timepoint='12w' WHERE study_id='S2'")
        effect_id = self._effect_id("S2")
        preview = self.preview(self.base, {
            "kind": "merge_studies", "scope": {"study_id": "S1"},
            "options": {"source_study_ids": ["S2"],
                        "resolutions": [{"object_kind": "effect",
                                         "object_id": effect_id,
                                         "action": "move",
                                         "target_study_id": "S1"}]}})
        self.assertEqual(preview.status_code, 200, preview.text)
        body = preview.json()
        self.assertFalse(body["can_commit"], body)
        self.assertTrue(any(issue["code"] == "selection_collision"
                            for issue in body["issues"]), body["issues"])

    def test_l07_requires_review_then_confirm_then_recompute(self):
        before = self.client.get(f"{self.base}/analysis/runs/{self.run_id}",
                                  headers=self.headers).json()
        self.assertEqual(before["review_status"], "current")
        # merge S2 -> S1：R3/S2 的运行受影响（显式 review_required 处置，避免选层撞）。
        effect_id = self._effect_id("S2")
        preview, _ = self.do(self.base, {
            "kind": "merge_studies", "scope": {"study_id": "S1"},
            "options": {"source_study_ids": ["S2"],
                        "resolutions": [{"object_kind": "effect",
                                         "object_id": effect_id,
                                         "action": "review_required"}]}},
            "l07-merge")
        self.assertEqual(preview["counts"]["analysis_runs"], 1)
        # 依赖不改写（历史事实，D1-47）。
        self.assertEqual({row[1] for row in self._deps()}, {"R1", "R3"})
        after = self.client.get(f"{self.base}/analysis/runs/{self.run_id}",
                                headers=self.headers)
        self.assertEqual(after.status_code, 200, after.text)
        self.assertEqual(after.json()["review_status"], "requires_review")
        self.assertTrue(after.json()["review_reason"])
        # 旧运行内容不变（除附加的复核字段）。
        self.assertEqual(after.json()["result"], before["result"])
        # 确认端点：回到 current。
        confirm = self.client.post(
            f"{self.base}/review-corrections/runs/{self.run_id}/review",
            headers={**self.headers, "Idempotency-Key": "l07-confirm"},
            json={"verdict": "still_valid"})
        self.assertEqual(confirm.status_code, 200, confirm.text)
        self.assertEqual(confirm.json()["review_status"], "current")
        self.assertEqual(confirm.json()["note"], "人工确认（未附说明）")
        cleared = self.client.get(f"{self.base}/analysis/runs/{self.run_id}",
                                  headers=self.headers).json()
        self.assertEqual(cleared["review_status"], "current")
        # 重算（新运行）为 current，旧运行仍不变。
        again = self.client.post(self.base + "/analysis/runs", headers=self.headers,
                                  json={"comparison": "A vs B", "outcome": "pain",
                                        "timepoint": "12w", "measure": "MD",
                                        "model": "random", "ci_method": "normal"})
        self.assertEqual(again.status_code, 200, again.text)
        new_id = again.json()["run_id"]
        self.assertNotEqual(new_id, self.run_id)
        new_run = self.client.get(f"{self.base}/analysis/runs/{new_id}",
                                   headers=self.headers).json()
        self.assertEqual(new_run["review_status"], "current")

    def test_l07_archived_report_add_rejected(self):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute(
                "INSERT INTO review_correction_report_archive"
                "(report_id,operation_id,basis,archived_at) VALUES('R4','op-a','x','t')")
        preview = self.preview(self.base, {
            "kind": "edit_study_links", "scope": {"study_id": "S1"},
            "options": {"add": [{"report_id": "R4", "role": "supplementary"}]}})
        self.assertEqual(preview.status_code, 200, preview.text)
        body = preview.json()
        self.assertFalse(body["can_commit"], body)
        self.assertTrue(any(issue["code"] == "report_archived"
                            for issue in body["issues"]), body["issues"])

    def _effect_id(self, study_id):
        with closing(sqlite3.connect(self.db)) as conn:
            return str(conn.execute(
                "SELECT result_id FROM review_effects WHERE study_id=?",
                (study_id,)).fetchone()[0])


# ---------------------------------------------------------------------------
# 只读 / 降级
# ---------------------------------------------------------------------------

class ReadOnlyTests(UserMixin, unittest.TestCase):

    def test_degraded_task_is_task_read_only(self):
        task_id, base, db = self.new_task("ro")
        # task.json 损坏 → TaskInfo.degraded=True（tasks._degraded_info）。
        task_dir = tasks_mod.find_task(task_id, main_mod.DATA_DIR).dir
        (Path(task_dir) / "task.json").write_text("{not json", encoding="utf-8")
        preview = self.preview(base, {
            "kind": "edit_study_links", "scope": {"new_study_label": "X"},
            "options": {"add": [{"report_id": "R1", "role": "primary"}]}})
        self.assertEqual(preview.status_code, 409, preview.text)
        self.assertEqual(preview.json()["detail"]["code"], "task_read_only")


# ---------------------------------------------------------------------------
# context_version 参数化（§3.4）
# ---------------------------------------------------------------------------

class ContextVersionParameterizedTests(UserMixin, unittest.TestCase):

    def _base_command(self):
        return {"kind": "edit_study_links", "scope": {"study_id": "S1"},
                "options": {"add": [{"report_id": "R2", "role": "supplementary"}]}}

    def _setup(self):
        task_id, base, db = self.new_task("cv", reports=("R1", "R2", "R3"))
        analysis.save_study(db, "S1", "Study 1", ["R1"])
        analysis.save_study(db, "S2", "Study 2", ["R3"])
        self.migrate(db)
        return task_id, base, db

    def _assert_stale(self, base, mutate):
        preview = self.preview(base, self._base_command())
        self.assertEqual(preview.status_code, 200, preview.text)
        body = preview.json()
        self.assertTrue(body["can_commit"], body)
        mutate()
        commit = self.commit(base, body, "cv-" + uuid.uuid4().hex[:8])
        self.assertEqual(commit.status_code, 409, commit.text)
        self.assertEqual(commit.json()["detail"]["code"], "stale_preview")

    def test_new_study_invalidates(self):
        _, base, db = self._setup()
        def mutate():
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute("INSERT INTO review_studies(id,label,updated_at) "
                             "VALUES('NEW','New','2026-01-01T00:00:00')")
        self._assert_stale(base, mutate)

    def test_rename_study_invalidates(self):
        _, base, db = self._setup()
        def mutate():
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute("UPDATE review_studies SET label='Renamed' WHERE id='S1'")
        self._assert_stale(base, mutate)

    def test_link_role_change_invalidates(self):
        _, base, db = self._setup()
        def mutate():
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute("UPDATE review_reports SET role='other', "
                             "effective_version=effective_version+1 "
                             "WHERE study_id='S1' AND zotero_key='R1'")
        self._assert_stale(base, mutate)

    def test_new_analysis_run_invalidates(self):
        _, base, db = self._setup()
        analysis.save_effect(db, "S1", "A vs B", "pain", "12w", "MD", 0.2, 0.1, "R1")
        analysis.save_effect(db, "S2", "A vs B", "pain", "12w", "MD", 0.4, 0.1, "R3")
        def mutate():
            created = self.client.post(base + "/analysis/runs", headers=self.headers,
                                       json={"comparison": "A vs B", "outcome": "pain",
                                             "timepoint": "12w", "measure": "MD",
                                             "model": "random", "ci_method": "normal"})
            self.assertEqual(created.status_code, 200, created.text)
        self._assert_stale(base, mutate)

    def test_merge_invalidates(self):
        _, base, db = self._setup()
        def mutate():
            self.do(base, {"kind": "merge_studies", "scope": {"study_id": "S1"},
                           "options": {"source_study_ids": ["S2"], "resolutions": []}},
                    "cv-merge-mutate")
        self._assert_stale(base, mutate)


# ---------------------------------------------------------------------------
# 团队（真实建队；成员 403 / 阶段未暂停 409 stage_locked / 成员库运行标 requires_review）
# ---------------------------------------------------------------------------

class TeamStudyCommandTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.users = {}
        for name in ("b3b1owner", "b3b1member"):
            user = auth_mod.create_user(name + "-" + uuid.uuid4().hex[:5],
                                        "B3b1-Team-2026-xyz")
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
        wf = importlib.import_module("coscreen.review_workflow")
        tasks = importlib.import_module("coscreen.tasks")
        owner = cls.users["b3b1owner"]
        cls.task_id = cls.client.post(
            "/api/tasks", json={"name": "b3b1team-" + uuid.uuid4().hex[:6]},
            headers=cls._auth("b3b1owner")).json()["task_id"]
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
        member_uid = cls.users["b3b1member"]["user_id"]
        collab.grant_role(cls.collab_path, actor_user_id=owner["user_id"],
                          user_id=member_uid, role="coder", task_id=cls.task_id)
        collab.set_business_role(cls.collab_path, actor_user_id=owner["user_id"],
                                 user_id=member_uid, business_role="coder",
                                 task_id=cls.task_id)
        for name, path in cls.user_db.items():
            cdb.init_db(path)
            wf.migrate(path)
            store_mod.migrate(path)
            with closing(sqlite3.connect(str(path))) as conn:
                import coscreen.review_report_links as link_mod
                link_mod.ensure_composite(conn, path)
            with closing(sqlite3.connect(str(path))) as conn, conn:
                conn.execute("INSERT INTO articles(zotero_key,title,is_duplicate_of,"
                             "import_order) VALUES('R1','Report 1',NULL,0),('R2','Report 2',NULL,1)")
                if name == "b3b1owner":
                    conn.execute("UPDATE workflow_state SET team_latched=1 "
                                 "WHERE singleton=1")
        # 属主库建共享研究图（直写属主库 = 权威图）。
        owner_db = cls.user_db["b3b1owner"]
        with closing(sqlite3.connect(str(owner_db))) as conn, conn:
            conn.execute("INSERT OR REPLACE INTO review_studies(id,label,updated_at) "
                         "VALUES('S1','Shared Study','t')")
            conn.execute("INSERT OR REPLACE INTO review_reports(zotero_key,study_id,role,"
                         "locator,basis,effective_version) VALUES('R1','S1','primary','','',1)")

    def _preview(self, name, command):
        return self.client.post(f"/api/tasks/{self.task_id}/review-corrections/preview",
                                headers=self._auth(name), json=command)

    def _owner_db(self):
        return self.user_db["b3b1owner"]

    def _set_stages_paused(self, paused: bool):
        mode = "paused" if paused else "all"
        stages = {stage: {"mode": mode, "source_ids": []}
                  for stage in ("screen", "fulltext", "coding")}
        with closing(sqlite3.connect(str(self._owner_db()))) as conn, conn:
            conn.execute("UPDATE workflow_state SET stages_json=? WHERE singleton=1",
                         (json.dumps(stages),))

    def _add_command(self):
        return {"kind": "edit_study_links", "scope": {"study_id": "S1"},
                "options": {"add": [{"report_id": "R2", "role": "supplementary"}]}}

    def test_member_without_adjudication_is_forbidden(self):
        self._set_stages_paused(True)
        response = self._preview("b3b1member", self._add_command())
        self.assertEqual(response.status_code, 403, response.text)
        # 团队按有效业务角色拒绝，给结构化 team.role.* 403（与主仓角色门同形）。
        self.assertEqual(response.json()["detail"]["error_code"], "team.role.denied")
        self.assertEqual(response.json()["detail"]["params"]["required_role"],
                         "reconciler")

    def test_owner_stage_not_paused_is_stage_locked(self):
        self._set_stages_paused(False)
        response = self._preview("b3b1owner", self._add_command())
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["code"], "stage_locked")

    def test_owner_with_all_paused_can_preview(self):
        self._set_stages_paused(True)
        response = self._preview("b3b1owner", self._add_command())
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["can_commit"], response.text)

    def test_member_run_marked_requires_review_in_member_library(self):
        """成员库里的运行也会被标 requires_review（D1-44：跟着运行所在库）。"""
        self._set_stages_paused(True)
        member_db = self.user_db["b3b1member"]
        # 成员库建一条分析运行，快照 effects[] 指向 R1/S1，并回填依赖。
        snapshot = {"effects": [{"source_key": "R1", "study_id": "S1",
                                 "effect_version_id": 1}]}
        with closing(sqlite3.connect(str(member_db))) as conn, conn:
            conn.execute(
                "INSERT INTO analysis_runs(run_id,created_at,specification_json,"
                "input_snapshot_json,result_json,software_version) "
                "VALUES('member-run', 't', '{}', ?, '{}', 'x')",
                (json.dumps(snapshot),))
            conn.execute(
                "INSERT OR REPLACE INTO analysis_run_report_dependencies("
                "run_id,report_id,study_id,evidence_version) "
                "VALUES('member-run','R1','S1',1)")
        # 属主提交合并/改图（R2 加挂）→ 跨库扫描应命中成员库的 member-run。
        preview = self._preview("b3b1owner", self._add_command())
        self.assertEqual(preview.status_code, 200, preview.text)
        body = preview.json()
        self.assertTrue(body["can_commit"], body)
        commit = self.client.post(
            f"/api/tasks/{self.task_id}/review-corrections/commit",
            headers={**self._auth("b3b1owner"), "Idempotency-Key": "team-mark"},
            json={"preview_id": body["preview_id"],
                  "context_version": body["context_version"]})
        self.assertEqual(commit.status_code, 200, commit.text)
        with closing(sqlite3.connect(str(member_db))) as conn:
            rows = conn.execute("SELECT run_id,status FROM analysis_run_review_status").fetchall()
        self.assertEqual(rows, [("member-run", "requires_review")],
                         "成员库运行必须被标 requires_review")


if __name__ == "__main__":
    unittest.main()