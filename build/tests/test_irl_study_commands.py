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
import time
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
        self.assertEqual(sorted(corrections.VERSIONS), [12, 14, 15, 17, 20])
        # B4a：迁移 16（PRISMA 快照）由独立模块拥有，号段全仓唯一。
        from coscreen import review_package_exports, review_prisma_snapshots
        self.assertEqual(review_prisma_snapshots.VERSIONS, (16,))
        self.assertNotIn(16, corrections.VERSIONS)
        # B4b-1：迁移 18（任务包导出记录）同样由独立模块拥有、同链应用。
        self.assertEqual(review_package_exports.VERSIONS, (18,))
        self.assertNotIn(18, corrections.VERSIONS)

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

    def test_split_and_merge_move_effect_to_command_destination(self):
        _, base, db = self.new_task("move-effect")
        analysis.save_study(db, "S1", "Study 1", ["R1", "R2"])
        analysis.save_effect(db, "S1", "A vs B", "pain", "12w", "MD", 0.2, 0.1, "R2")
        with closing(sqlite3.connect(db)) as conn:
            effect_id = conn.execute("SELECT result_id FROM review_effects").fetchone()[0]
        resolutions = [{"object_kind": "effect", "object_id": str(effect_id), "action": "move"}]

        _, split = self.do(base, {
            "kind": "split_study", "scope": {"study_id": "S1"},
            "options": {"new_study_label": "Follow-up study",
                        "report_links": [{"report_id": "R2", "action": "move"}],
                        "resolutions": resolutions},
        }, "effect-split")
        split_id, = split["created_study_ids"]
        with closing(sqlite3.connect(db)) as conn:
            self.assertEqual(conn.execute(
                "SELECT result_id, study_id, source_key FROM review_effects"
            ).fetchall(), [(effect_id, split_id, "R2")])

        self.do(base, {
            "kind": "merge_studies", "scope": {"study_id": "S1"},
            "options": {"source_study_ids": [split_id], "resolutions": resolutions},
        }, "effect-merge")
        with closing(sqlite3.connect(db)) as conn:
            self.assertEqual(conn.execute(
                "SELECT result_id, study_id, source_key FROM review_effects"
            ).fetchall(), [(effect_id, "S1", "R2")])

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

    def test_work_counts_cleared_run_not_counted(self):
        """B-3 / 变异 r5：已确认（current）的运行不得计入 run_requires_review。"""
        from coscreen import review_workflow as workflow
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO analysis_run_review_status("
                "run_id,status,marked_at,reason,cleared_at,cleared_by,operation_id) "
                "VALUES(?, 'current', '', '', '2026-01-01T00:00:00', '1', '')",
                (self.run_id,))
        with closing(workflow.connect(self.db)) as conn:
            counts = corrections.work_counts(conn, "R1")
        self.assertEqual(counts.get("run_requires_review", 0), 0,
                         "已确认运行不得计入 run_requires_review")
        # 依赖行仍在（历史事实）→ run_dependency 仍 >0。
        self.assertGreaterEqual(counts.get("run_dependency", 0), 1)

    def test_link_role_change_via_command_bumps_and_invalidates(self):
        """B-3 / 变异 r6：命令改同一关联角色 → effective_version+1，旧预览 409。"""
        from coscreen import review_workflow as workflow
        # 预览一个后续命令（挂 R2），再用命令改 R1 的角色 → 旧预览必须 stale。
        preview = self.preview(self.base, {
            "kind": "edit_study_links", "scope": {"study_id": "S2"},
            "options": {"add": [{"report_id": "R3", "role": "supplementary"}]}})
        self.assertEqual(preview.status_code, 200, preview.text)
        body = preview.json()
        self.assertTrue(body["can_commit"], body)
        with closing(workflow.connect(self.db)) as conn:
            before = conn.execute(
                "SELECT effective_version FROM review_reports "
                "WHERE study_id='S1' AND zotero_key='R1'").fetchone()[0]
        # 用命令改 S1/R1 的角色（primary → other）。
        _, _receipt = self.do(self.base, {
            "kind": "edit_study_links", "scope": {"study_id": "S1"},
            "options": {"add": [{"report_id": "R1", "role": "other",
                                 "locator": "rev"}]}}, "r6-role-change")
        with closing(workflow.connect(self.db)) as conn:
            after = conn.execute(
                "SELECT effective_version FROM review_reports "
                "WHERE study_id='S1' AND zotero_key='R1'").fetchone()[0]
        self.assertEqual(after, before + 1,
                         "命令改角色必须让 effective_version 递增")
        # 旧预览（角色改动前算的 context_version）必须 409 stale_preview。
        stale = self.commit(self.base, body, "r6-stale")
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertEqual(stale.json()["detail"]["code"], "stale_preview")

    def test_remove_report_with_rob_data_blocked(self):
        """B-3 / 变异 r10：移除只有 RoB 数据的报告未给处置 → can_commit:false。

        用 R2（setUp 里 R1 有效应、R2 无任何分析数据）——只挂 RoB 行，确保
        阻挡来自 RoB 依赖而非效应依赖；变异删 `_STUDY_ANALYSIS_ROWS['rob']`
        时本用例必红。
        """
        with closing(sqlite3.connect(str(self.db))) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO review_rob(study_id,comparison,outcome,"
                "timepoint,framework,reviewer,domains_json,overall,overall_rationale,"
                "source_key,source_locator,updated_at) "
                "VALUES('S1','A vs B','pain','12w','RoB2','me','{}','low','x',"
                "'R2','','t')")
        preview = self.preview(self.base, {
            "kind": "edit_study_links", "scope": {"study_id": "S1"},
            "options": {"remove": [{"report_id": "R2"}]}})
        self.assertEqual(preview.status_code, 200, preview.text)
        body = preview.json()
        self.assertFalse(body["can_commit"], body)
        self.assertTrue(any(issue["code"] == "analysis_dependency"
                            for issue in body["issues"]), body["issues"])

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


class CatalogueArchivedTests(UserMixin, unittest.TestCase):
    """S-1（应修）：``catalogue=true&include_archived=true`` 必须保留归档项。

    四格：归档前/后 × 缺省/false 与 true。归档前两格都用例覆盖；归档用 B2 归档表。
    """

    def _catalogue(self, base, query=""):
        response = self.client.get(base + "/report-evidence?catalogue=true" + query,
                                   headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return {item["zotero_key"]: item for item in response.json()["reports"]}

    def test_before_and_after_archive_default_and_true(self):
        task_id, base, db = self.new_task("cat", reports=("R1", "R2"))
        # 归档走 B2 的归档表（唯一事实源）；先跑迁移链建表。
        store_mod.migrate(db)
        # 归档前：缺省与 true 都含 R1/R2，均 lifecycle_state=live。
        before_default = self._catalogue(base)
        before_true = self._catalogue(base, "&include_archived=true")
        self.assertEqual(set(before_default), {"R1", "R2"})
        self.assertEqual(set(before_true), {"R1", "R2"})
        self.assertEqual(before_default["R1"]["lifecycle_state"], "live")
        self.assertEqual(before_true["R1"]["lifecycle_state"], "live")
        # 归档 R2（B2 归档表是唯一事实源）。
        with closing(sqlite3.connect(str(db))) as conn, conn:
            conn.execute("INSERT INTO review_correction_report_archive"
                         "(report_id,operation_id,basis,archived_at) "
                         "VALUES('R2','op-cat','test','t')")
        # 归档后 + 缺省：不含 R2。
        after_default = self._catalogue(base)
        self.assertEqual(set(after_default), {"R1"})
        # 归档后 + true：含 R2，逐项 lifecycle_state=archived。
        after_true = self._catalogue(base, "&include_archived=true")
        self.assertEqual(set(after_true), {"R1", "R2"})
        self.assertEqual(after_true["R2"]["lifecycle_state"], "archived")
        self.assertEqual(after_true["R1"]["lifecycle_state"], "live")
        # 归档项仍带 study_ids（空数组=未归组）与两个 null 未知字段。
        self.assertEqual(after_true["R2"]["study_ids"], [])
        self.assertIsNone(after_true["R2"]["retrieval_state"])
        self.assertIsNone(after_true["R2"]["full_text_disposition"])


class RunReviewIdempotencyTests(UserMixin, unittest.TestCase):
    """S-2（应修）：确认端点 ``Idempotency-Key`` 参与幂等 + 审计操作行。"""

    def setUp(self):
        task_id, base, db = self.new_task("cfidem")
        analysis.save_study(db, "S1", "Study 1", ["R1", "R2"])
        analysis.save_study(db, "S2", "Study 2", ["R3"])
        analysis.save_effect(db, "S1", "A vs B", "pain", "12w", "MD", 0.2, 0.1, "R1")
        analysis.save_effect(db, "S2", "A vs B", "pain", "12w", "MD", 0.4, 0.12, "R3")
        created = self.client.post(base + "/analysis/runs", headers=self.headers,
                                   json={"comparison": "A vs B", "outcome": "pain",
                                         "timepoint": "12w", "measure": "MD",
                                         "model": "random", "ci_method": "normal"})
        self.assertEqual(created.status_code, 200, created.text)
        self.task_id, self.base, self.db = task_id, base, db
        self.run_id = created.json()["run_id"]
        store_mod.migrate(db)
        with closing(sqlite3.connect(str(db))) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO analysis_run_review_status(run_id,status,"
                "marked_at,reason,cleared_at,cleared_by,operation_id) "
                "VALUES(?, 'requires_review','t','study_graph_changed','','','op')",
                (self.run_id,))

    def _confirm(self, key):
        return self.client.post(
            f"{self.base}/review-corrections/runs/{self.run_id}/review",
            headers={**self.headers, "Idempotency-Key": key},
            json={"verdict": "still_valid"})

    def test_same_key_replays_first_receipt(self):
        first = self._confirm("cf-same")
        self.assertEqual(first.status_code, 200, first.text)
        second = self._confirm("cf-same")
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(first.json(), second.json(), "同键重放必须返回首次回执")
        self.assertEqual(first.json()["cleared_at"], second.json()["cleared_at"],
                         "同键重放不得刷新 cleared_at")

    def test_different_key_does_not_refresh_cleared_at(self):
        first = self._confirm("cf-k1")
        self.assertEqual(first.status_code, 200, first.text)
        second = self._confirm("cf-k2")
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["cleared_at"], first.json()["cleared_at"],
                         "不同键重复确认不得刷新 cleared_at（幂等空操作）")
        with closing(sqlite3.connect(str(self.db))) as conn:
            row = conn.execute("SELECT status,cleared_at FROM analysis_run_review_status "
                               "WHERE run_id=?", (self.run_id,)).fetchone()
        self.assertEqual(row, ("current", first.json()["cleared_at"]))

    def test_audit_operation_row_written(self):
        first = self._confirm("cf-audit")
        self.assertEqual(first.status_code, 200, first.text)
        with closing(sqlite3.connect(str(self.db))) as conn:
            rows = conn.execute(
                "SELECT kind,status FROM review_correction_operations "
                "WHERE kind='run_review'").fetchall()
        self.assertEqual(rows, [("run_review", "completed")],
                         "确认端点必须落一条 run_review 审计操作行")


class RunReviewStatusFaultTests(unittest.TestCase):
    """B-1：``load_analysis_run`` 附加字段的三态口径（缺表/无行/读故障）。

    * 状态表缺失 → ``review_status: current`` 且**不带** ``review_status_unknown``；
    * 表在但无行 → 同上（不带 unknown）；
    * 读字段出错 → ``review_status: current`` + ``review_status_unknown: true``。
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="rf_b3b1_b1_")
        self.addCleanup(self.tmp.cleanup)

    def _db_with_run(self, *, with_status_table: bool):
        db = str(Path(self.tmp.name) / (uuid.uuid4().hex[:8] + ".db"))
        db_mod.init_db(db)
        from coscreen import analysis_storage
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(
                "INSERT INTO analysis_runs(run_id,created_at,specification_json,"
                "input_snapshot_json,result_json,software_version) "
                "VALUES('r1','t','{}','{}','{}','x')")
            if with_status_table:
                conn.execute(
                    "CREATE TABLE analysis_run_review_status(run_id TEXT PRIMARY KEY,"
                    " status TEXT NOT NULL, marked_at TEXT NOT NULL DEFAULT '',"
                    " reason TEXT NOT NULL DEFAULT '', cleared_at TEXT NOT NULL DEFAULT '',"
                    " cleared_by TEXT NOT NULL DEFAULT '', operation_id TEXT NOT NULL DEFAULT '')")
        return db

    def _load(self, db):
        from coscreen import analysis_storage
        with closing(sqlite3.connect(db)) as conn:
            return analysis_storage.load_analysis_run(conn, 'r1')

    def test_missing_table_is_current_without_unknown(self):
        db = self._db_with_run(with_status_table=False)
        record = self._load(db)
        self.assertEqual(record["review_status"], "current")
        self.assertNotIn("review_status_unknown", record,
                         "缺表是真实空集，不是未知——不得带 unknown 标记")

    def test_table_without_row_is_current_without_unknown(self):
        db = self._db_with_run(with_status_table=True)
        record = self._load(db)
        self.assertEqual(record["review_status"], "current")
        self.assertNotIn("review_status_unknown", record,
                         "表在但无行是真实 current，不是未知")

    def test_read_error_is_current_with_unknown(self):
        db = self._db_with_run(with_status_table=True)
        from coscreen import analysis_storage
        with closing(sqlite3.connect(db)) as conn:
            # 删掉 status 列制造读故障（SELECT status 报 no such column）。
            conn.execute("ALTER TABLE analysis_run_review_status RENAME TO _tmp")
            conn.execute("CREATE TABLE analysis_run_review_status(run_id TEXT PRIMARY KEY)")
            conn.commit()
            record = analysis_storage.load_analysis_run(conn, 'r1')
        self.assertEqual(record["review_status"], "current")
        self.assertTrue(record.get("review_status_unknown"),
                        "读故障必须带 review_status_unknown 标记（未知≠确认有效）")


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


class PreviewDetailsGateTests(unittest.TestCase):
    """D1-86：details 的读门 = 该预览所属命令的**角色门**，不含阶段门。

    缺陷（INT-D）：团队任务里非属主的裁决成员能预览、能提交研究图 / 报告状态类
    命令（写门 ``_require_study_write``），却读不了自己这份预览的 details
    （读门一律 ``_require_manage`` → 403）。权限只增不减：除「非属主裁决成员读
    自己的研究图 / 报告状态类预览 details 403 → 200」外，所有人的结果不变。

    夹具：真实团队任务（属主 + 一个非属主 reconciler + 一个 coder），
    三个独立阶段可暂停/恢复；成员各自真实筛选库。
    """

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.users = {}
        for name in ("pdg-own", "pdg-rec", "pdg-coder"):
            user = auth_mod.create_user(name + "-" + uuid.uuid4().hex[:5],
                                        "B3b1-PDG-2026-xyz")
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
        links = importlib.import_module("coscreen.review_report_links")
        owner = cls.users["pdg-own"]
        cls.task_id = cls.client.post(
            "/api/tasks", json={"name": "pdg-" + uuid.uuid4().hex[:6]},
            headers=cls._auth("pdg-own")).json()["task_id"]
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
        for member, role in (("pdg-rec", "reconciler"), ("pdg-coder", "coder")):
            uid = cls.users[member]["user_id"]
            collab.grant_role(cls.collab_path, actor_user_id=owner["user_id"],
                              user_id=uid, role=role, task_id=cls.task_id)
            collab.set_business_role(cls.collab_path, actor_user_id=owner["user_id"],
                                     user_id=uid, business_role=role,
                                     task_id=cls.task_id)
        for name, path in cls.user_db.items():
            cdb.init_db(path)
            wf.migrate(path)
            store_mod.migrate(path)
            with closing(sqlite3.connect(str(path))) as conn:
                links.ensure_composite(conn, path)
            with closing(sqlite3.connect(str(path))) as conn, conn:
                conn.execute("INSERT INTO articles(zotero_key,title,is_duplicate_of,"
                             "import_order) VALUES('R1','Report 1',NULL,0),"
                             "('R2','Report 2',NULL,1)")
                if name == "pdg-own":
                    conn.execute("UPDATE workflow_state SET team_latched=1 "
                                 "WHERE singleton=1")
        owner_db = cls.user_db["pdg-own"]
        with closing(sqlite3.connect(str(owner_db))) as conn, conn:
            conn.execute("INSERT OR REPLACE INTO review_studies(id,label,updated_at) "
                         "VALUES('S1','Shared Study','t')")
            conn.execute("INSERT OR REPLACE INTO review_reports(zotero_key,study_id,"
                         "role,locator,basis,effective_version) "
                         "VALUES('R1','S1','primary','','',1)")

    # -- helpers -----------------------------------------------------------
    def _owner_db(self):
        return self.user_db["pdg-own"]

    def _set_stages_paused(self, paused: bool):
        mode = "paused" if paused else "all"
        stages = {stage: {"mode": mode, "source_ids": []}
                  for stage in ("screen", "fulltext", "coding")}
        with closing(sqlite3.connect(str(self._owner_db()))) as conn, conn:
            conn.execute("UPDATE workflow_state SET stages_json=? WHERE singleton=1",
                         (json.dumps(stages),))

    def _add_command(self, report: str = "R2"):
        return {"kind": "edit_study_links", "scope": {"study_id": "S1"},
                "options": {"add": [{"report_id": report, "role": "supplementary"}]}}

    def _preview(self, name, command):
        return self.client.post(f"/api/tasks/{self.task_id}/review-corrections/preview",
                                headers=self._auth(name), json=command)

    def _details(self, name, preview_id, **params):
        return self.client.get(
            f"/api/tasks/{self.task_id}/review-corrections/preview/{preview_id}/details",
            headers=self._auth(name), params=params or None)

    def _commit(self, name, body, key):
        return self.client.post(
            f"/api/tasks/{self.task_id}/review-corrections/commit",
            headers={**self._auth(name), "Idempotency-Key": key},
            json={"preview_id": body["preview_id"],
                  "context_version": body["context_version"]})

    def _preview_ok(self, name, command):
        response = self._preview(name, command)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertTrue(body["can_commit"], body)
        return body

    # 1) 非属主 reconciler（阶段全暂停）：预览 200 → details 200（条数=total）→ 提交 200
    def test1_non_owner_reconciler_reads_own_details_and_commits(self):
        self._set_stages_paused(True)
        body = self._preview_ok("pdg-rec", self._add_command())
        details = self._details("pdg-rec", body["preview_id"])
        self.assertEqual(details.status_code, 200, details.text)
        payload = details.json()
        self.assertEqual(len(payload["items"]), body["details_total"], payload)
        self.assertEqual(payload["context_version"], body["context_version"])
        commit = self._commit("pdg-rec", body,
                              "pdg1-" + uuid.uuid4().hex[:8])
        self.assertEqual(commit.status_code, 200, commit.text)

    # 2) 同一成员读属主创建的预览 details → 403 forbidden
    def test2_reconciler_cannot_read_owner_preview(self):
        self._set_stages_paused(True)
        body = self._preview_ok("pdg-own", self._add_command())
        response = self._details("pdg-rec", body["preview_id"])
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(response.json()["detail"]["code"], "forbidden")

    # 3) 普通成员（无裁决权）读任意预览 details → 403 forbidden
    def test3_coder_cannot_read_any_details(self):
        self._set_stages_paused(True)
        owner_preview = self._preview_ok("pdg-own", self._add_command())
        response = self._details("pdg-coder", owner_preview["preview_id"])
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(response.json()["detail"]["code"], "forbidden")
        # 自己（没有）研究图预览：先确认他连预览都拿不到，再读一个他「像作者」
        # 的行——直插一行 actor_id=自己、kind=coder 无权创建的 withdraw，仍 403。
        self.assertEqual(
            self._preview("pdg-coder", self._add_command()).status_code, 403)
        stray = self._insert_preview("pdg-coder", "withdraw")
        response = self._details("pdg-coder", stray)
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(response.json()["detail"]["code"], "forbidden")

    # 4) 属主读别人的预览 → 404；读不存在的 → 404
    def test4_owner_reading_foreign_or_missing_preview_is_404(self):
        self._set_stages_paused(True)
        body = self._preview_ok("pdg-rec", self._add_command())
        foreign = self._details("pdg-own", body["preview_id"])
        self.assertEqual(foreign.status_code, 404, foreign.text)
        self.assertEqual(foreign.json()["detail"]["code"], "not_found")
        missing = self._details("pdg-own", "no-such-preview")
        self.assertEqual(missing.status_code, 404, missing.text)
        self.assertEqual(missing.json()["detail"]["code"], "not_found")

    # 5) 角色门的两条 403：①角色被收回（不再是参与者）；②仍是参与者但业务角色
    #    不满足 consensus:write → 结构化 team.role.denied（与写门同一载荷）。
    def test5_role_gate_payload_for_revoked_and_wrong_role(self):
        self._set_stages_paused(True)
        body = self._preview_ok("pdg-rec", self._add_command())
        collab = importlib.import_module("coscreen.task_collaboration")
        owner = self.users["pdg-own"]["user_id"]
        rec = self.users["pdg-rec"]["user_id"]
        collab.revoke_role(self.collab_path, actor_user_id=owner, user_id=rec,
                           role="reconciler", task_id=self.task_id)
        try:
            revoked = self._details("pdg-rec", body["preview_id"])
            # 收回后已非参与者：任务可见性层先拒绝（与预览/提交端点同一条 403，
            # 早于角色门；文案由 runtime.context 给出）。
            self.assertEqual(revoked.status_code, 403, revoked.text)
            self.assertIn("参与者", revoked.json()["detail"], revoked.text)
        finally:
            # 复原：重新授予，避免影响后续用例（同进程内类级夹具共享）。
            collab.grant_role(self.collab_path, actor_user_id=owner, user_id=rec,
                              role="reconciler", task_id=self.task_id)
            collab.set_business_role(self.collab_path, actor_user_id=owner,
                                     user_id=rec, business_role="reconciler",
                                     task_id=self.task_id)
        # 仍是参与者（coder）但业务角色不是 reconciler：作者本人 + 研究图预览
        # → 角色门给结构化 team.role.denied（与 _require_study_write 同一调用）。
        coder_preview = self._insert_preview("pdg-coder", "edit_study_links")
        denied = self._details("pdg-coder", coder_preview)
        self.assertEqual(denied.status_code, 403, denied.text)
        detail = denied.json()["detail"]
        self.assertEqual(detail["error_code"], "team.role.denied", detail)
        self.assertEqual(detail["message_key"], "team.role.denied", detail)
        self.assertEqual(detail["params"]["required_role"], "reconciler", detail)
        self.assertEqual(detail["params"]["action"], "consensus:write", detail)

    # 6) 预览后恢复阶段（未全停）：details 200；提交 409 stage_locked
    def test6_details_ignores_stage_gate_but_commit_still_locks(self):
        self._set_stages_paused(True)
        body = self._preview_ok("pdg-rec", self._add_command())
        self._set_stages_paused(False)
        details = self._details("pdg-rec", body["preview_id"])
        self.assertEqual(details.status_code, 200, details.text)
        commit = self._commit("pdg-rec", body, "pdg6-" + uuid.uuid4().hex[:8])
        self.assertEqual(commit.status_code, 409, commit.text)
        self.assertEqual(commit.json()["detail"]["code"], "stage_locked")

    # 7) 非属主 reconciler 读「撤回类」预览 details → 403 forbidden
    def test7_non_task_fact_preview_still_requires_owner(self):
        self._set_stages_paused(True)
        stray = self._insert_preview("pdg-rec", "withdraw")
        response = self._details("pdg-rec", stray)
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(response.json()["detail"]["code"], "forbidden")

    # 8) 降级任务：details → 409 task_read_only
    def test8_degraded_task_is_task_read_only(self):
        self._set_stages_paused(True)
        body = self._preview_ok("pdg-rec", self._add_command())
        task_json = Path(self.info.dir) / "task.json"
        original = task_json.read_bytes()
        task_json.write_text("{not json", encoding="utf-8")
        try:
            response = self._details("pdg-rec", body["preview_id"])
        finally:
            task_json.write_bytes(original)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["code"], "task_read_only")

    # 9) O-1（收尾 R1）：降级任务里**属主**读**别人**的预览 → 409（恢复修前口径）
    def test9_degraded_owner_reading_foreign_preview_is_409(self):
        self._set_stages_paused(True)
        foreign = self._insert_preview("pdg-rec", "withdraw")
        task_json = Path(self.info.dir) / "task.json"
        original = task_json.read_bytes()
        task_json.write_text("{not json", encoding="utf-8")
        try:
            response = self._details("pdg-own", foreign)
        finally:
            task_json.write_bytes(original)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["code"], "task_read_only")

    # -- 直插预览行（API 不让他创建这类预览的场合） ----------------------
    def _insert_preview(self, name: str, kind: str) -> str:
        preview_id = "pdg-" + uuid.uuid4().hex[:10]
        with closing(sqlite3.connect(str(self._owner_db()))) as conn, conn:
            conn.execute(
                """INSERT INTO review_correction_previews(preview_id,task_id,actor_id,kind,
                   command_json,request_sha256,context_version,base_version,
                   base_catalog_revision,expires_at,can_commit,issues_json,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (preview_id, self.task_id, str(self.users[name]["user_id"]), kind,
                 json.dumps({"kind": kind, "scope": {}, "options": {}}),
                 "0" * 64, "v2.0.0.0", 0, 0,
                 "2999-01-01T00:00:00+00:00", 0, "[]",
                 "2026-01-01T00:00:00+00:00"))
            conn.execute(
                "INSERT INTO review_correction_preview_details(preview_id,seq,"
                "object_kind,object_id,effect,label) VALUES(?,1,'report','R1','keep','')",
                (preview_id,))
        return preview_id


class PersonalRoleGatePinTests(UserMixin, unittest.TestCase):
    """W-1（复审应修）：``_require_study_role`` 个人任务分支的钉子。

    HTTP 层造不出「个人任务里的非属主参与者」（``_context`` 的可见性/参与者
    判定先拒），所以用白盒：属主自己创建一份研究图预览，调用 details 时把上下文
    的 ``can_manage`` 置 False（``dataclasses.replace`` 只改这一个字段，其余——
    含 ``task_kind='personal'``——不变），断言 details → 403 ``forbidden``。

    这钉的是「``_require_study_role`` 的个人分支真的会拒」——若将来 ``_context``
    的参与者判定顺序调整、这条路径变得可达，本用例仍要求它 403。
    """

    def test_personal_owner_preview_with_can_manage_false_is_forbidden(self):
        import dataclasses
        from unittest import mock

        task_id, base, db = self.new_task("w1")
        analysis.save_study(db, "S1", "Study 1", ["R1"])
        self.migrate(db)
        preview = self.preview(base, {
            "kind": "edit_study_links", "scope": {"study_id": "S1"},
            "options": {"add": [{"report_id": "R2", "role": "supplementary"}]}})
        self.assertEqual(preview.status_code, 200, preview.text)
        body = preview.json()

        runtime = main_mod.app.state.review_workflow
        original_context = runtime.context

        def _context_without_manage(task_id_arg, user_arg):
            ctx = original_context(task_id_arg, user_arg)
            self.assertEqual(ctx.task_kind, "personal", ctx.task_kind)
            self.assertTrue(ctx.can_manage, "夹具前提：属主即管理者")
            return dataclasses.replace(ctx, can_manage=False)

        endpoint = (f"{base}/review-corrections/preview/{body['preview_id']}/details")
        with mock.patch.object(runtime, "context", _context_without_manage):
            response = self.client.get(endpoint, headers=self.headers)
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(response.json()["detail"]["code"], "forbidden")


class MemberRunReviewGateTests(unittest.TestCase):
    """D1-87：成员确认**自己库**里的运行（复核状态清回 ``current``）。

    缺陷（INT-D 补充）：成员私有运行被属主的研究图命令标成 ``requires_review``
    之后，成员读得到（200）却确认不了（端点一律 ``_require_manage`` → 403）；
    属主对同一端点 404（运行不在属主库）——谁也没法清。

    权限只增不减：除「团队成员确认自己库里的运行 403 → 200」外，
    其余结果与修改前相同（属主确认成员运行 404、成员确认共享运行 403、
    降级任务 409）。
    """

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.users = {}
        for name in ("rrg-own", "rrg-mem"):
            user = auth_mod.create_user(name + "-" + uuid.uuid4().hex[:5],
                                        "B3b1-RRG-2026-xyz")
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
        links = importlib.import_module("coscreen.review_report_links")
        owner = cls.users["rrg-own"]
        cls.task_id = cls.client.post(
            "/api/tasks", json={"name": "rrg-" + uuid.uuid4().hex[:6]},
            headers=cls._auth("rrg-own")).json()["task_id"]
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
        mem_uid = cls.users["rrg-mem"]["user_id"]
        collab.grant_role(cls.collab_path, actor_user_id=owner["user_id"],
                          user_id=mem_uid, role="coder", task_id=cls.task_id)
        collab.set_business_role(cls.collab_path, actor_user_id=owner["user_id"],
                                 user_id=mem_uid, business_role="coder",
                                 task_id=cls.task_id)
        for name, path in cls.user_db.items():
            cdb.init_db(path)
            wf.migrate(path)
            store_mod.migrate(path)
            with closing(sqlite3.connect(str(path))) as conn:
                links.ensure_composite(conn, path)
            with closing(sqlite3.connect(str(path))) as conn, conn:
                conn.execute("INSERT INTO articles(zotero_key,title,is_duplicate_of,"
                             "import_order) VALUES('R1','Report 1',NULL,0),"
                             "('R2','Report 2',NULL,1)")
                if name == "rrg-own":
                    conn.execute("UPDATE workflow_state SET team_latched=1 "
                                 "WHERE singleton=1")
        owner_db = cls.user_db["rrg-own"]
        with closing(sqlite3.connect(str(owner_db))) as conn, conn:
            conn.execute("INSERT OR REPLACE INTO review_studies(id,label,updated_at) "
                         "VALUES('S1','Shared Study','t')")
            conn.execute("INSERT OR REPLACE INTO review_reports(zotero_key,study_id,"
                         "role,locator,basis,effective_version) "
                         "VALUES('R1','S1','primary','','',1)")

    # -- helpers -----------------------------------------------------------
    def _owner_db(self):
        return self.user_db["rrg-own"]

    def _member_db(self):
        return self.user_db["rrg-mem"]

    def _set_stages_paused(self, paused: bool):
        mode = "paused" if paused else "all"
        stages = {stage: {"mode": mode, "source_ids": []}
                  for stage in ("screen", "fulltext", "coding")}
        with closing(sqlite3.connect(str(self._owner_db()))) as conn, conn:
            conn.execute("UPDATE workflow_state SET stages_json=? WHERE singleton=1",
                         (json.dumps(stages),))

    def _insert_run(self, path, run_id: str, *, marked: bool = True) -> None:
        with closing(sqlite3.connect(str(path))) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO analysis_runs(run_id,created_at,"
                "specification_json,input_snapshot_json,result_json,software_version) "
                "VALUES(?, 't', '{}', '{}', '{}', 'x')", (run_id,))
            if marked:
                conn.execute(
                    "INSERT OR REPLACE INTO analysis_run_review_status(run_id,status,"
                    "marked_at,reason,cleared_at,cleared_by,operation_id) "
                    "VALUES(?, 'requires_review','t','study_graph_changed','','','op')",
                    (run_id,))

    def _confirm(self, name, run_id, key):
        return self.client.post(
            f"/api/tasks/{self.task_id}/review-corrections/runs/{run_id}/review",
            headers={**self._auth(name), "Idempotency-Key": key},
            json={"verdict": "still_valid"})

    def _run(self, name, run_id):
        return self.client.get(
            f"/api/tasks/{self.task_id}/analysis/runs/{run_id}",
            headers=self._auth(name))

    def _status_row(self, path, run_id):
        with closing(sqlite3.connect(str(path))) as conn:
            return conn.execute(
                "SELECT status,cleared_at,cleared_by FROM analysis_run_review_status "
                "WHERE run_id=?", (run_id,)).fetchone()

    def _owner_ops_count(self):
        with closing(sqlite3.connect(str(self._owner_db()))) as conn:
            try:
                return conn.execute(
                    "SELECT COUNT(*) FROM review_correction_operations").fetchone()[0]
            except sqlite3.OperationalError:
                return 0

    # 9) 成员确认自己库里的运行 → 200；回执/读回 current；属主库审计行数不变
    def test9_member_confirms_own_run(self):
        self._set_stages_paused(True)
        self._insert_run(self._member_db(), "rrg-mem-run")
        before_ops = self._owner_ops_count()
        response = self._confirm("rrg-mem", "rrg-mem-run", "rrg9-" + uuid.uuid4().hex[:8])
        self.assertEqual(response.status_code, 200, response.text)
        receipt = response.json()
        self.assertEqual(receipt["review_status"], "current", receipt)
        self.assertEqual(receipt["cleared_by"], str(self.users["rrg-mem"]["user_id"]))
        self.assertTrue(receipt["cleared_at"], receipt)
        current = self._run("rrg-mem", "rrg-mem-run")
        self.assertEqual(current.status_code, 200, current.text)
        self.assertEqual(current.json()["review_status"], "current")
        self.assertEqual(self._owner_ops_count(), before_ops,
                         "成员路径不得往属主库写审计行")

    # 10) 成员用不同的键重复确认 → 200，cleared_at 与第一次相同
    def test10_member_repeat_confirm_keeps_cleared_at(self):
        self._set_stages_paused(True)
        self._insert_run(self._member_db(), "rrg-mem-run-2")
        first = self._confirm("rrg-mem", "rrg-mem-run-2", "rrg10a")
        self.assertEqual(first.status_code, 200, first.text)
        second = self._confirm("rrg-mem", "rrg-mem-run-2", "rrg10b")
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["cleared_at"], first.json()["cleared_at"],
                         "重复确认不得刷新 cleared_at")

    # 11) 成员确认属主库里的共享运行 → 403 forbidden
    def test11_member_cannot_confirm_shared_run(self):
        self._set_stages_paused(True)
        self._insert_run(self._owner_db(), "rrg-owner-run")
        response = self._confirm("rrg-mem", "rrg-owner-run", "rrg11")
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(response.json()["detail"]["code"], "forbidden")

    # 12) 属主确认成员库里的运行 → 404 not_found
    def test12_owner_cannot_confirm_member_run(self):
        self._set_stages_paused(True)
        self._insert_run(self._member_db(), "rrg-mem-run-3")
        response = self._confirm("rrg-own", "rrg-mem-run-3", "rrg12")
        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(response.json()["detail"]["code"], "not_found")

    # 13) 串起来：属主研究图命令把成员运行标 requires_review → 成员清回 current
    def test13_owner_marks_member_run_then_member_clears(self):
        self._set_stages_paused(True)
        member_db = self._member_db()
        snapshot = {"effects": [{"source_key": "R1", "study_id": "S1",
                                 "effect_version_id": 1}]}
        with closing(sqlite3.connect(str(member_db))) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO analysis_runs(run_id,created_at,"
                "specification_json,input_snapshot_json,result_json,software_version) "
                "VALUES('rrg-mem-run-4','t','{}', ?, '{}','x')",
                (json.dumps(snapshot),))
            conn.execute(
                "INSERT OR REPLACE INTO analysis_run_report_dependencies("
                "run_id,report_id,study_id,evidence_version) "
                "VALUES('rrg-mem-run-4','R1','S1',1)")
        preview = self.client.post(
            f"/api/tasks/{self.task_id}/review-corrections/preview",
            headers=self._auth("rrg-own"),
            json={"kind": "edit_study_links", "scope": {"study_id": "S1"},
                  "options": {"add": [{"report_id": "R2",
                                       "role": "supplementary"}]}})
        self.assertEqual(preview.status_code, 200, preview.text)
        body = preview.json()
        commit = self.client.post(
            f"/api/tasks/{self.task_id}/review-corrections/commit",
            headers={**self._auth("rrg-own"),
                     "Idempotency-Key": "rrg13-" + uuid.uuid4().hex[:8]},
            json={"preview_id": body["preview_id"],
                  "context_version": body["context_version"]})
        self.assertEqual(commit.status_code, 200, commit.text)
        self.assertEqual(self._status_row(member_db, "rrg-mem-run-4")[0],
                         "requires_review")
        cleared = self._confirm("rrg-mem", "rrg-mem-run-4", "rrg13-clear")
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.assertEqual(cleared.json()["review_status"], "current")
        self.assertEqual(self._status_row(member_db, "rrg-mem-run-4")[0], "current")

    # 14) 降级任务：成员确认 → 409 task_read_only
    def test14_degraded_task_is_task_read_only(self):
        self._set_stages_paused(True)
        self._insert_run(self._member_db(), "rrg-mem-run-5")
        task_json = Path(self.info.dir) / "task.json"
        original = task_json.read_bytes()
        task_json.write_text("{not json", encoding="utf-8")
        try:
            response = self._confirm("rrg-mem", "rrg-mem-run-5", "rrg14")
        finally:
            task_json.write_bytes(original)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["code"], "task_read_only")


class CrossLibraryMarkingTests(unittest.TestCase):
    """M-1（复审必须修）：跨库 requires_review 标记失败不得静默；回执如实报。

    真实团队任务 + 真实 HTTP；成员库直插运行/依赖行；成员库 `BEGIN EXCLUSIVE`
    模拟「成员在线筛选持写锁」。类内每条用例自建独立任务，避免顺序耦合。
    """

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.users = {}
        for name in ("clm-own", "clm-mem"):
            user = auth_mod.create_user(name + "-" + uuid.uuid4().hex[:5],
                                        "B3b1-CLM-2026-xyz")
            cls.users[name] = {
                "user_id": user["id"], "username": user["username"],
                "token": auth_mod.create_access_token(user["id"], user["username"])}

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()

    def _auth(self, name):
        return {"Authorization": "Bearer " + self.users[name]["token"]}

    def _make_team(self) -> dict:
        collab = importlib.import_module("coscreen.task_collaboration")
        cdb = importlib.import_module("coscreen.db")
        wf = importlib.import_module("coscreen.review_workflow")
        links = importlib.import_module("coscreen.review_report_links")
        tasks = importlib.import_module("coscreen.tasks")
        owner = self.users["clm-own"]
        task_id = self.client.post(
            "/api/tasks", json={"name": "clm-" + uuid.uuid4().hex[:6]},
            headers=self._auth("clm-own")).json()["task_id"]
        info = tasks.find_task(task_id, main_mod.DATA_DIR)
        task_dir = info.dir
        cdb_path = collab.shared_store_path(task_dir)
        if not cdb_path.is_file():
            collab.initialize_task_store(
                task_dir, task_id=task_id, owner_user_id=owner["user_id"],
                owner_username=owner["username"])
        collab.set_business_role(cdb_path, actor_user_id=owner["user_id"],
                                 user_id=owner["user_id"],
                                 business_role="reconciler", task_id=task_id)
        slug = tasks.slugify_screener
        user_db = {name: task_dir / f"{slug(u['username'])}.db"
                   for name, u in self.users.items()}
        member_uid = self.users["clm-mem"]["user_id"]
        collab.grant_role(cdb_path, actor_user_id=owner["user_id"],
                          user_id=member_uid, role="coder", task_id=task_id)
        collab.set_business_role(cdb_path, actor_user_id=owner["user_id"],
                                 user_id=member_uid, business_role="coder",
                                 task_id=task_id)
        for name, path in user_db.items():
            cdb.init_db(path)
            wf.migrate(path)
            store_mod.migrate(path)
            with closing(sqlite3.connect(str(path))) as conn:
                links.ensure_composite(conn, path)
            with closing(sqlite3.connect(str(path))) as conn, conn:
                conn.execute("INSERT INTO articles(zotero_key,title,is_duplicate_of,"
                             "import_order) VALUES('R1','Report 1',NULL,0),"
                             "('R2','Report 2',NULL,1),('R3','Report 3',NULL,2)")
                if name == "clm-own":
                    conn.execute("UPDATE workflow_state SET team_latched=1 "
                                 "WHERE singleton=1")
        owner_db = user_db["clm-own"]
        member_db = user_db["clm-mem"]
        with closing(sqlite3.connect(str(owner_db))) as conn, conn:
            conn.execute("INSERT OR REPLACE INTO review_studies(id,label,updated_at) "
                         "VALUES('S1','Shared','t')")
            conn.execute("INSERT OR REPLACE INTO review_reports(zotero_key,study_id,"
                         "role,locator,basis,effective_version) "
                         "VALUES('R1','S1','primary','','',1)")
            stages = {s: {"mode": "paused", "source_ids": []}
                      for s in ("screen", "fulltext", "coding")}
            conn.execute("UPDATE workflow_state SET stages_json=? WHERE singleton=1",
                         (json.dumps(stages),))
        snapshot = {"effects": [{"source_key": "R1", "study_id": "S1",
                                 "effect_version_id": 1}]}
        with closing(sqlite3.connect(str(member_db))) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO analysis_runs(run_id,created_at,"
                "specification_json,input_snapshot_json,result_json,software_version) "
                "VALUES('member-run','t','{}', ?, '{}','x')",
                (json.dumps(snapshot),))
            conn.execute(
                "INSERT OR REPLACE INTO analysis_run_report_dependencies("
                "run_id,report_id,study_id,evidence_version) "
                "VALUES('member-run','R1','S1',1)")
        return {'task_id': task_id, 'owner_db': owner_db, 'member_db': member_db}

    def _commit(self, task_id, key, report="R2"):
        command = {"kind": "edit_study_links", "scope": {"study_id": "S1"},
                   "options": {"add": [{"report_id": report,
                                        "role": "supplementary"}]}}
        preview = self.client.post(
            f"/api/tasks/{task_id}/review-corrections/preview",
            headers=self._auth("clm-own"), json=command)
        self.assertEqual(preview.status_code, 200, preview.text)
        body = preview.json()
        self.assertTrue(body["can_commit"], body)
        return self.client.post(
            f"/api/tasks/{task_id}/review-corrections/commit",
            headers={**self._auth("clm-own"), "Idempotency-Key": key},
            json={"preview_id": body["preview_id"],
                  "context_version": body["context_version"]})

    def _member_status(self, member_db):
        with closing(sqlite3.connect(str(member_db))) as conn:
            return conn.execute("SELECT run_id,status FROM analysis_run_review_status"
                                ).fetchall()

    def test_baseline_marks_member_and_counts_cross_library(self):
        """无障碍基线：回执 review_marking.marked[成员库文件名]==1，counts.analysis_runs 含跨库命中。

        D1-78：键必须是库**文件名**，回执里不得出现任何服务器绝对路径。
        """
        team = self._make_team()
        commit = self._commit(team['task_id'], "clm-base", report="R2")
        self.assertEqual(commit.status_code, 200, commit.text)
        receipt = commit.json()
        marked = receipt["review_marking"]["marked"]
        member_name = team['member_db'].name
        self.assertEqual(marked.get(member_name), 1,
                         f"marked 键必须是库文件名 {member_name}，实际={receipt['review_marking']}")
        self.assertNotIn(str(team['member_db']), json.dumps(receipt, ensure_ascii=False),
                         "回执不得出现成员库绝对路径")
        self.assertNotIn(str(team['owner_db']), json.dumps(receipt, ensure_ascii=False),
                         "回执不得出现属主库绝对路径")
        self.assertGreaterEqual(receipt["counts"]["analysis_runs"], 1,
                                "counts.analysis_runs 必须含跨库命中")
        self.assertEqual(self._member_status(team['member_db']),
                         [("member-run", "requires_review")])

    def test_locked_member_library_is_reported_not_silent(self):
        """成员库持独占锁提交 → 200，回执 unavailable 非空、issues 含 library_unavailable、操作记录落库。"""
        team = self._make_team()
        member_db = team['member_db']
        lock = sqlite3.connect(str(member_db), timeout=2)
        lock.execute("PRAGMA busy_timeout=1000")
        acquired = False
        try:
            for _ in range(10):
                try:
                    lock.execute("BEGIN EXCLUSIVE")
                    acquired = True
                    break
                except sqlite3.OperationalError:
                    gc.collect()
                    time.sleep(0.2)
            self.assertTrue(acquired, "无法取得成员库独占锁")
            commit = self._commit(team['task_id'], "clm-lock", report="R2")
        finally:
            try:
                lock.rollback()
            except sqlite3.Error:
                pass
            lock.close()
        self.assertEqual(commit.status_code, 200, commit.text)
        receipt = commit.json()
        self.assertTrue(receipt["review_marking"]["unavailable"],
                        f"锁住成员库必须报 unavailable，实际={receipt['review_marking']}")
        # 写标记失败的原因码是 library_locked（与读扫描失败 library_unreadable 分开）。
        self.assertTrue(any(i["code"] == "library_locked"
                            for i in receipt["review_marking"]["unavailable"]))
        # D1-78：unavailable 的标识是库文件名 library，不得是绝对路径。
        self.assertEqual({item["library"] for item in
                          receipt["review_marking"]["unavailable"]},
                         {member_db.name})
        self.assertNotIn(str(member_db), json.dumps(receipt, ensure_ascii=False),
                         "回执不得出现成员库绝对路径")
        # 回执 issues 用统一 issue code library_unavailable（与预览同口径），
        # params 只用库文件名 library（D1-78）。
        issue = next(i for i in receipt["issues"]
                     if i["code"] == "library_unavailable")
        self.assertEqual(issue["params"]["library"], member_db.name)
        self.assertIn("reason_code", issue["params"])
        self.assertNotIn("path", issue["params"],
                         "issue 参数不得带 path（D1-78 不泄露路径）")
        self.assertTrue(receipt["review_required"],
                        "有库不可检查时 review_required 也必须为 true（未知≠没有）")
        # 冻结期成员库运行未被标（锁下写不进去）——如实保持 current/无行。
        self.assertNotIn(("member-run", "requires_review"),
                         self._member_status(member_db))
        # 操作记录落库 review_marking（不静默），且同样只用库文件名。
        with closing(sqlite3.connect(str(team['owner_db']))) as conn:
            row = conn.execute(
                "SELECT review_marking_json FROM review_correction_operations "
                "WHERE operation_id=?", (receipt["operation_id"],)).fetchone()
        self.assertIsNotNone(row)
        stored = json.loads(row[0])
        self.assertTrue(stored["unavailable"])
        self.assertEqual({item["library"] for item in stored["unavailable"]},
                         {member_db.name})
        self.assertNotIn(str(member_db), row[0],
                         "操作记录不得出现成员库绝对路径")

    def test_recovery_after_unlock_backfills_member_run(self):
        """解锁后对同一研究再提交一次合法研究图命令 → 成员库运行被补标。"""
        team = self._make_team()
        member_db = team['member_db']
        lock = sqlite3.connect(str(member_db), timeout=2)
        lock.execute("PRAGMA busy_timeout=1000")
        try:
            acquired = False
            for _ in range(10):
                try:
                    lock.execute("BEGIN EXCLUSIVE")
                    acquired = True
                    break
                except sqlite3.OperationalError:
                    gc.collect()
                    time.sleep(0.2)
            self.assertTrue(acquired)
            committed = self._commit(team['task_id'], "clm-lock2", report="R2")
            self.assertEqual(committed.status_code, 200, committed.text)
        finally:
            try:
                lock.rollback()
            except sqlite3.Error:
                pass
            lock.close()
        self.assertNotIn(("member-run", "requires_review"),
                         self._member_status(member_db))
        # 解锁后对同一研究再提交（换成 R3 的空-新增，图确有变化；标记幂等）。
        commit2 = self._commit(team['task_id'], "clm-recover", report="R3")
        self.assertEqual(commit2.status_code, 200, commit2.text)
        self.assertEqual(self._member_status(member_db),
                         [("member-run", "requires_review")],
                         "解锁后的恢复提交必须补标成员库运行")


if __name__ == "__main__":
    unittest.main()
