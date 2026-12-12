# -*- coding: utf-8 -*-
"""IRL-1 B3c｜综合输入守卫（D1-49 b/c/d）与效应选择理由（D1-48）。

守卫：两份选中效应的来源报告存在**已确认**共享关系（report_evidence_state
中 actor='*' 的 study/sample/partial 任一）却挂在不同研究时，标准独立综合
必须拒绝——读路径 ``selected_effects`` 与写路径 ``create_synthesis_run`` 共
用同一判据（``check_dependent_selected_inputs``），HTTP 层译结构化 409
``dependent_inputs_undeclared``。私有建议只 warn；没有任何关系的报告行为
不变（D1-49d，存量任务照常运行）；已登记同 cluster/sample 的拒绝保持原
400 形状（(c)）。同一份报告跨两研究的守卫 (a) 留接缝（后续阶段）。

选择理由：旁表 ``review_result_selection_reasons`` 惰性建表；``select_effect``
keyword-only ``reason``/``chosen_by``；端点可选接受 ``reason``；效应列表追
加 ``selection_reason``/``selection_reason_required``；运行快照追加
``selection_gaps``（理由可选、不阻止运行）。

全部合成数据、临时任务目录、真实 HTTP 端点与真实 SQLite 断言。
运行：``pytest build/tests/test_irl_analysis_guard.py -q``。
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

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_irl1_b3c_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend import main as main_mod  # noqa: E402
from custom_backend.report_evidence_api import DEFAULT, connect as evidence_connect  # noqa: E402
from coscreen import db as db_mod  # noqa: E402
from coscreen import review_analysis as analysis  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from coscreen.analysis_storage import create_synthesis_run, set_effect_design  # noqa: E402
from coscreen.dependent_runs import create_dependent_gls_run  # noqa: E402
from coscreen.models import Article  # noqa: E402

STRATUM = ("C", "O", "T")


def _spec() -> dict:
    return {"comparison": STRATUM[0], "outcome": STRATUM[1], "timepoint": STRATUM[2],
            "measure": "MD", "model": "fixed", "ci_method": "normal"}


def _link(link_id: str, a: str, b: str, rel_type: str = "sample",
          status: str = "agreed", actor_id: str | None = None) -> dict:
    """与 report_evidence_api.validate 同形的一条关系。"""
    link = {"id": link_id, "a": a, "b": b, "type": rel_type, "same": False,
            "evidence": "shared participants", "locator": "p.4", "status": status}
    if actor_id:
        link["actor_id"] = actor_id
    return link


def _set_relations(db: str, *, confirmed: list[dict] | None = None,
                   suggested: list[dict] | None = None) -> None:
    """库层直写关系工作区（共享裁决 actor='*'；个人行 actor 为数字串）。"""
    with closing(evidence_connect(db)) as conn, conn:
        for actor, links in (("*", confirmed or []), ("77", suggested or [])):
            if not links:
                continue
            state = json.loads(json.dumps(DEFAULT))
            state["links"] = links
            conn.execute(
                "INSERT INTO report_evidence_state VALUES(?,?,?,?,?) "
                "ON CONFLICT(actor) DO UPDATE SET revision=revision+1, state=excluded.state",
                (actor, 1, json.dumps(state), None, None))


def _guard_db(tmp: str | Path, *, third: bool = True) -> str:
    """两份报告挂两项研究、同一选层各一个选中效应（可再加无关第三项）。"""
    db = str(Path(tmp) / f"guard-{uuid.uuid4().hex[:8]}.db")
    db_mod.init_db(db)
    keys = ["r1", "r2"] + (["r3"] if third else [])
    db_mod.upsert_articles(db, [Article(zotero_key=key, title=f"Report {key}")
                                for key in keys], [])
    with closing(sqlite3.connect(db)) as conn, conn:
        for sid in ("S1", "S2") + (("S3",) if third else ()):
            conn.execute("INSERT INTO review_studies(id,label) VALUES(?,?)",
                         (sid, f"Study {sid}"))
        conn.execute("INSERT INTO review_reports(zotero_key,study_id) VALUES('r1','S1')")
        conn.execute("INSERT INTO review_reports(zotero_key,study_id) VALUES('r2','S2')")
        if third:
            conn.execute("INSERT INTO review_reports(zotero_key,study_id) VALUES('r3','S3')")
    analysis.save_effect(db, "S1", *STRATUM, "MD", 0.5, 0.2, "r1")
    analysis.save_effect(db, "S2", *STRATUM, "MD", 0.6, 0.25, "r2")
    if third:
        analysis.save_effect(db, "S3", *STRATUM, "MD", 0.7, 0.3, "r3")
    return db


class _ServerModeClassEnv:
    """类作用域 ``REVIEWFLOW_MODE=server``（续作 §3：只改设置方式，断言不动）。

    模块级赋值会在**收集期**就把 server 模式留给同进程后续模块；这里改成
    每个测试类进入时 ``mock.patch.dict``、类清理时自动恢复。
    """

    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(
            mock.patch.dict(os.environ, {"REVIEWFLOW_MODE": "server"}))
        super().setUpClass()


class UserMixin:
    """建独立账号（直接走 auth 模块，避开 /register 的对端限流）。"""

    @classmethod
    def _register(cls, suffix: str) -> dict:
        from custom_backend import auth as auth_mod

        name = f"b3c-{suffix}-{uuid.uuid4().hex[:6]}"
        user = auth_mod.create_user(name, "B3c-Guard-Reasons-2026")
        return {"user": {"user_id": user["id"], "username": user["username"]},
                "headers": {"Authorization": "Bearer " + auth_mod.create_access_token(
                    user["id"], user["username"])}}


class GuardUnitTests(_ServerModeClassEnv, unittest.TestCase):
    """库层判据：读/写路径同判据、(b) 拦、(c) 旧形状、(d) 行为不变、warn。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="rf_b3c_guard_")
        self.addCleanup(self.tmp.cleanup)

    def test_confirmed_relation_blocks_read_and_write_paths(self):
        """(b) 已确认 sample 关系跨研究：读路径与写路径给同一结论。"""
        db = _guard_db(self.tmp.name)
        _set_relations(db, confirmed=[_link("L1", "r1", "r2", "sample")])
        with self.assertRaises(analysis.DependentSynthesisInputs) as read_caught:
            analysis.selected_effects(db, *STRATUM)
        with self.assertRaises(analysis.DependentSynthesisInputs) as write_caught:
            create_synthesis_run(db, _spec(), "proj")
        self.assertEqual(read_caught.exception.pairs, write_caught.exception.pairs)
        pair = read_caught.exception.pairs[0]
        self.assertEqual(pair["report_a"], "r1")
        self.assertEqual(pair["report_b"], "r2")
        self.assertEqual({pair["study_a"], pair["study_b"]}, {"S1", "S2"})
        self.assertEqual(pair["relation_type"], "sample")
        self.assertEqual(pair["relation_id"], "L1")
        # 库层异常不是 ValueError：不会混入既有 400 信封。
        self.assertFalse(isinstance(read_caught.exception, ValueError))

    def test_confirmed_relation_types_study_and_partial_block_too(self):
        for rel_type in ("study", "partial"):
            fresh = _guard_db(self.tmp.name)
            _set_relations(fresh, confirmed=[_link("L1", "r1", "r2", rel_type)])
            with self.assertRaises(analysis.DependentSynthesisInputs):
                create_synthesis_run(fresh, _spec(), "proj")

    def test_uncertain_and_independent_types_do_not_block(self):
        """拦截面只有 study/sample/partial；uncertain/independent 不拦。"""
        for rel_type in ("uncertain", "independent"):
            db = _guard_db(self.tmp.name)
            _set_relations(db, confirmed=[_link("L1", "r1", "r2", rel_type)])
            run = create_synthesis_run(db, _spec(), "proj")
            self.assertEqual(run["input_snapshot"]["n_studies"], 3)

    def test_relation_with_non_selected_report_is_ignored(self):
        """关系对端不在本选层选中效应里 → 不拦。"""
        db = _guard_db(self.tmp.name)
        db_mod.upsert_articles(db, [Article(zotero_key="r9", title="Report r9")], [])
        _set_relations(db, confirmed=[_link("L1", "r1", "r9", "sample")])
        run = create_synthesis_run(db, _spec(), "proj")
        self.assertEqual(run["input_snapshot"]["n_studies"], 3)

    def test_same_study_relation_not_crossed(self):
        """两份报告归同一研究后（同选层只留一个选中效应）不再有跨研究对。"""
        db = _guard_db(self.tmp.name, third=False)
        _set_relations(db, confirmed=[_link("L1", "r1", "r2", "sample")])
        # 模拟 B3b-1 的 merge_studies（产品路径为命令）：r2 的效应移入 S1 并
        # 退为未选中变体（唯一索引只允许 S1 选层一个选中效应），关系行同步。
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("UPDATE review_effects SET study_id='S1', selected=0 "
                         "WHERE source_key='r2'")
            conn.execute("DELETE FROM review_reports WHERE study_id='S2' AND zotero_key='r2'")
        with self.assertRaises(ValueError) as caught:
            create_synthesis_run(db, _spec(), "proj")
        self.assertIn("at least two independent studies", str(caught.exception))

    def test_merged_into_one_study_run_succeeds_with_variant_kept(self):
        """任务书 §3.1 测试 2：归到同一研究 + 无关第三研究 → 运行成功。

        归并后相关报告同属一项研究（研究图里 1 项），每个选层恰一个选中
        效应，独有证据保留为未选中变体；标准运行需要 ≥2 项研究，故夹具含
        无关的 r3/S3（此时快照 n_studies==2）。
        """
        db = _guard_db(self.tmp.name)
        _set_relations(db, confirmed=[_link("L1", "r1", "r2", "sample")])
        # 归并三步（模拟 B3b-1 merge_studies 的最终状态）：
        # ① save_study 把 r2 挂到 S1（顺带惰性升级复合键布局）；
        # ② r2 的效应移入 S1 并退为未选中变体（唯一索引：每选层恰一个选中）；
        # ③ 删除 (S2, r2) 关系行。
        analysis.save_study(db, "S1", "Study 1", ["r1", "r2"])
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("UPDATE review_effects SET study_id='S1', selected=0 "
                         "WHERE source_key='r2'")
            conn.execute("DELETE FROM review_reports WHERE study_id='S2' AND zotero_key='r2'")
        run = create_synthesis_run(db, _spec(), "proj")
        snapshot = run["input_snapshot"]
        self.assertEqual(snapshot["n_studies"], 2)
        self.assertEqual(snapshot["cluster_assumption"],
                         "one independent study per selected effect")
        source_ids = sorted(item["source_key"] for item in snapshot["effects"])
        self.assertEqual(source_ids, ["r1", "r3"], "r2 的独有证据是未选中变体，不入综合")
        variants = analysis.list_effects(db)
        self.assertEqual(len(variants), 3)
        unselected = [item for item in variants if not item["selected"]]
        self.assertEqual([item["source_key"] for item in unselected], ["r2"])
        self.assertEqual([item["study_id"] for item in unselected], ["S1"])
        # 研究图：相关报告对同属一项研究。
        studies = {s["id"]: s for s in analysis.list_studies(db)}
        self.assertEqual(sorted(studies["S1"]["reports"]), ["r1", "r2"])

    def test_no_relations_behavior_unchanged_without_state_table(self):
        """(d) 没有 report_evidence_state 表的存量库：行为逐项不变。"""
        db = _guard_db(self.tmp.name)
        run = create_synthesis_run(db, _spec(), "proj")
        snapshot = run["input_snapshot"]
        self.assertEqual(snapshot["n_studies"], 3)
        self.assertEqual(snapshot["cluster_assumption"],
                         "one independent study per selected effect")
        self.assertEqual(snapshot["issues"], [])
        self.assertEqual(snapshot["selection_gaps"],
                         sorted(item["result_id"] for item in snapshot["effects"]))
        effects = analysis.selected_effects(db, *STRATUM)
        self.assertEqual([item["study_id"] for item in effects], ["S1", "S2", "S3"])

    def test_no_relations_behavior_unchanged_with_state_table(self):
        """(d) 表存在但没有涉及选中报告的已确认关系：行为不变。"""
        db = _guard_db(self.tmp.name)
        db_mod.upsert_articles(db, [Article(zotero_key="r9", title="Report r9")], [])
        _set_relations(db, confirmed=[_link("L1", "r1", "r9", "study")],
                       suggested=[_link("L2", "r2", "r9", "uncertain", status="mine")])
        run = create_synthesis_run(db, _spec(), "proj")
        self.assertEqual(run["input_snapshot"]["n_studies"], 3)
        self.assertEqual(run["input_snapshot"]["issues"], [])

    def test_private_suggestion_warns_but_does_not_block(self):
        """私有建议（actor≠'*'）只 warn：可运行，快照 issues 记 warn。"""
        db = _guard_db(self.tmp.name)
        _set_relations(db, suggested=[_link("L9", "r1", "r2", "sample",
                                            status="mine", actor_id="77")])
        run = create_synthesis_run(db, _spec(), "proj")
        snapshot = run["input_snapshot"]
        self.assertEqual(snapshot["n_studies"], 3, "私有建议不得阻止运行")
        issues = snapshot["issues"]
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0]["code"], "suggested_dependent_inputs")
        self.assertEqual(issues[0]["severity"], "warn")
        pair = issues[0]["pairs"][0]
        self.assertEqual({pair["report_a"], pair["report_b"]}, {"r1", "r2"})
        self.assertEqual(pair["relation_type"], "sample")
        # 读路径同样不拦。
        self.assertEqual(len(analysis.selected_effects(db, *STRATUM)), 3)

    def test_recorded_design_rejection_shape_unchanged(self):
        """(c) 已登记同 cluster/sample：ValueError 文案与信封逐字不变。"""
        db = _guard_db(self.tmp.name, third=False)
        with closing(db_mod._connect(db)) as conn, conn:
            rows = conn.execute("SELECT result_id FROM review_effects ORDER BY result_id").fetchall()
            for (result_id,) in rows:
                set_effect_design(conn, result_id, "c1", "p1", "same cohort")
        with self.assertRaises(ValueError) as caught:
            create_synthesis_run(db, _spec(), "proj")
        self.assertEqual(
            str(caught.exception),
            "selected effects share a recorded cluster or sample; use a dependent-effects analysis")
        with self.assertRaises(ValueError) as read_caught:
            analysis.selected_effects(db, *STRATUM)
        self.assertEqual(str(read_caught.exception), str(caught.exception))

    def test_recorded_design_takes_precedence_over_new_guard(self):
        """既有 (c) 判定先于新守卫：两者同时命中时错误仍是旧 ValueError。"""
        db = _guard_db(self.tmp.name, third=False)
        _set_relations(db, confirmed=[_link("L1", "r1", "r2", "sample")])
        with closing(db_mod._connect(db)) as conn, conn:
            rows = conn.execute("SELECT result_id FROM review_effects ORDER BY result_id").fetchall()
            for (result_id,) in rows:
                set_effect_design(conn, result_id, "c1", "p1", "same cohort")
        with self.assertRaises(ValueError) as caught:
            create_synthesis_run(db, _spec(), "proj")
        self.assertIn("recorded cluster or sample", str(caught.exception))
        self.assertNotIsInstance(caught.exception, analysis.DependentSynthesisInputs)

    def test_dependent_model_path_still_works_with_confirmed_relation(self):
        """任务书 §3.1 测试 3：登记效应设计走既有依赖模型 → 可创建。"""
        db = _guard_db(self.tmp.name, third=False)
        _set_relations(db, confirmed=[_link("L1", "r1", "r2", "sample")])
        with closing(db_mod._connect(db)) as conn, conn:
            rows = conn.execute("SELECT result_id FROM review_effects ORDER BY result_id").fetchall()
            ids = [row[0] for row in rows]
            for result_id in ids:
                set_effect_design(conn, result_id, "c1", "p1", "same cohort")
            versions = {row[0]: row[1] for row in conn.execute(
                "SELECT result_id,effect_version_id FROM review_effect_versions "
                "WHERE effect_version_id IN (SELECT MAX(effect_version_id) "
                "FROM review_effect_versions GROUP BY result_id)").fetchall()}
        body = {"construct_confirmed": True, "measure": "MD",
                "effect_refs": [{"result_id": result_id,
                                 "effect_version_id": versions[result_id]} for result_id in ids],
                "design_effect_ids": [str(result_id) for result_id in ids],
                "design_matrix": [[1.0, 0.0], [0.0, 1.0]],
                "design_columns": ["intercept", "grp"]}
        result = create_dependent_gls_run(db, "T1", body)
        self.assertIn("run_id", result)
        # 依赖模型路径不受标准独立综合守卫影响（它是依赖性的显式声明路径）。

    def test_seam_same_report_two_studies_blocks_without_declaration(self):
        """接缝已实现（B3b-2 / D1-49(a)）：同一报告为两个研究各贡献选中效应。

        没有 ``sample_scope.independence="independent"`` 声明时拦（L02 的重复
        计入）；声明独立子研究后放行（L04 的合法双研究）。本用例覆盖「未声明
        → 拦」；声明放行见 ``test_irl_report_state.py`` 的 L05 用例。
        """
        db = _guard_db(self.tmp.name, third=False)
        # r1 同时挂 S1 与 S2（B3a 复合键能力）；S2 选层追加 r1 的变体并把
        # 选中行切换过去（同选层仍恰一个选中效应）。
        analysis.save_study(db, "S2", "Study 2", ["r1", "r2"])
        variant = analysis.save_effect(db, "S2", *STRATUM, "MD", 0.62, 0.24, "r1",
                                       append=True)
        analysis.select_effect(db, variant)
        with self.assertRaises(analysis.SameReportCrossStudyInputs) as read_caught:
            analysis.selected_effects(db, *STRATUM)
        with self.assertRaises(analysis.SameReportCrossStudyInputs) as write_caught:
            create_synthesis_run(db, _spec(), "proj")
        self.assertEqual(read_caught.exception.pairs, write_caught.exception.pairs)
        pair = read_caught.exception.pairs[0]
        self.assertEqual(pair["report"], "r1")
        self.assertEqual({pair["study_a"], pair["study_b"]}, {"S1", "S2"})


class GuardHttpTests(_ServerModeClassEnv, UserMixin, unittest.TestCase):
    """经真实 HTTP：409 结构化信封、(c) 原形状、私有建议、选择理由。"""

    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(
            mock.patch.dict(os.environ, {"REVIEWFLOW_MODE": "server"}))
        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.account = cls._register("http")

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()

    def _task(self, keys=("r1", "r2", "r3")) -> tuple[str, str]:
        task = self.client.post("/api/tasks", json={"name": "b3c-" + uuid.uuid4().hex[:8]},
                                headers=self.account["headers"]).json()
        info = tasks_mod.find_task(task["task_id"], main_mod.DATA_DIR)
        db = info.dir / (tasks_mod.slugify_screener(self.account["user"]["username"]) + ".db")
        db_mod.init_db(db)
        db_mod.upsert_articles(db, [Article(zotero_key=key, title=f"Report {key}")
                                    for key in keys], [])
        return task["task_id"], str(db)

    def _confirm_relation(self, task_id: str, a: str = "r1", b: str = "r2",
                          rel_type: str = "sample") -> None:
        state = json.loads(json.dumps(DEFAULT))
        state["links"] = [_link("L1", a, b, rel_type, status="mine")]
        saved = self.client.put(
            f"/api/tasks/{task_id}/report-evidence",
            json={"expected_revision": 0, "operation_id": str(uuid.uuid4()),
                  "state": state, "label": "Save evidence"},
            headers=self.account["headers"])
        self.assertEqual(saved.status_code, 200, saved.text)
        confirmed = self.client.post(
            f"/api/tasks/{task_id}/report-evidence/relations",
            json={"expected_revision": 0, "actor_id": str(self.account["user"]["user_id"]),
                  "link_id": "L1", "action": "confirm"},
            headers=self.account["headers"])
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertEqual(confirmed.json()["confirmed"][0]["status"], "agreed")

    def _fixture(self, *, confirm: bool = True, third: bool = True) -> tuple[str, str]:
        task_id, db = self._task(keys=("r1", "r2") + (("r3",) if third else ()))
        analysis.save_study(db, "S1", "Study 1", ["r1"])
        analysis.save_study(db, "S2", "Study 2", ["r2"])
        if third:
            analysis.save_study(db, "S3", "Study 3", ["r3"])
        analysis.save_effect(db, "S1", *STRATUM, "MD", 0.5, 0.2, "r1")
        analysis.save_effect(db, "S2", *STRATUM, "MD", 0.6, 0.25, "r2")
        if third:
            analysis.save_effect(db, "S3", *STRATUM, "MD", 0.7, 0.3, "r3")
        if confirm:
            self._confirm_relation(task_id)
        return task_id, db

    def test_create_run_returns_structured_409_with_pairs(self):
        """任务书 §3.1 测试 1：POST 创建综合运行 → 结构化 409 + pairs。"""
        task_id, db = self._fixture()
        result = self.client.post(f"/api/tasks/{task_id}/analysis/runs",
                                  json=_spec(), headers=self.account["headers"])
        self.assertEqual(result.status_code, 409, result.text)
        detail = result.json()["detail"]
        self.assertEqual(detail["code"], "dependent_inputs_undeclared")
        self.assertTrue(detail["params"]["guidance"])
        pairs = detail["params"]["pairs"]
        self.assertEqual(len(pairs), 1)
        pair = pairs[0]
        self.assertEqual({pair["report_a"], pair["report_b"]}, {"r1", "r2"})
        self.assertEqual({pair["study_a"], pair["study_b"]}, {"S1", "S2"})
        self.assertEqual(pair["relation_type"], "sample")
        self.assertEqual(pair["relation_id"], "L1")
        self.assertNotEqual(pair["result_id_a"], pair["result_id_b"])
        # 库未落任何运行：拒绝必须发生在持久化之前。
        with closing(sqlite3.connect(db)) as conn:
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM analysis_runs").fetchone()[0], 0)
        # 读路径给同样结论（同一判据函数的同一 pairs）。
        with self.assertRaises(analysis.DependentSynthesisInputs) as caught:
            analysis.selected_effects(db, *STRATUM)
        self.assertEqual(caught.exception.pairs, pairs)

    def test_read_endpoint_synthesis_maps_to_same_409(self):
        """读端点（GET /analysis/synthesis）同一守卫 → 同一 409 信封。"""
        task_id, _ = self._fixture()
        result = self.client.get(
            f"/api/tasks/{task_id}/analysis/synthesis",
            params={"comparison": STRATUM[0], "outcome": STRATUM[1],
                    "timepoint": STRATUM[2], "measure": "MD",
                    "model": "fixed", "ci_method": "normal"},
            headers=self.account["headers"])
        self.assertEqual(result.status_code, 409, result.text)
        self.assertEqual(result.json()["detail"]["code"], "dependent_inputs_undeclared")

    def test_no_relations_run_unchanged(self):
        """任务书 §3.1 测试 4：没有任何关系 → 行为与现状逐项相同。"""
        task_id, _ = self._fixture(confirm=False)
        result = self.client.post(f"/api/tasks/{task_id}/analysis/runs",
                                  json=_spec(), headers=self.account["headers"])
        self.assertEqual(result.status_code, 200, result.text)
        body = result.json()
        self.assertEqual(body["input_snapshot"]["n_studies"], 3)
        self.assertEqual(body["input_snapshot"]["cluster_assumption"],
                         "one independent study per selected effect")
        self.assertEqual(body["input_snapshot"]["issues"], [])

    def test_private_suggestion_run_warns_only(self):
        """任务书 §3.1 测试 5：私有建议 → 只 warn，不阻止。"""
        task_id, db = self._fixture(confirm=False)
        _set_relations(db, suggested=[_link("L9", "r1", "r2", "sample",
                                            status="mine", actor_id="77")])
        result = self.client.post(f"/api/tasks/{task_id}/analysis/runs",
                                  json=_spec(), headers=self.account["headers"])
        self.assertEqual(result.status_code, 200, result.text)
        issues = result.json()["input_snapshot"]["issues"]
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0]["severity"], "warn")

    def test_recorded_design_rejection_bytes_identical(self):
        """任务书 §3.1 测试 6：已登记同 cluster/sample 的 400 响应逐字节相同。"""
        task_id, db = self._fixture(confirm=False, third=False)
        with closing(db_mod._connect(db)) as conn, conn:
            rows = conn.execute("SELECT result_id FROM review_effects ORDER BY result_id").fetchall()
            for (result_id,) in rows:
                set_effect_design(conn, result_id, "c1", "p1", "same cohort")
        result = self.client.post(f"/api/tasks/{task_id}/analysis/runs",
                                  json=_spec(), headers=self.account["headers"])
        self.assertEqual(result.status_code, 400, result.text)
        expected_detail = {
            "error_code": "analysis_invalid_spec",
            "message_key": "analysis.invalid_spec",
            "params": {},
            "details": "selected effects share a recorded cluster or sample; "
                       "use a dependent-effects analysis",
            "message": "selected effects share a recorded cluster or sample; "
                       "use a dependent-effects analysis",
        }
        self.assertEqual(result.json()["detail"], expected_detail)
        self.assertEqual(
            result.content,
            b'{"detail":{"error_code":"analysis_invalid_spec",'
            b'"message_key":"analysis.invalid_spec","params":{},'
            b'"details":"selected effects share a recorded cluster or sample; '
            b'use a dependent-effects analysis",'
            b'"message":"selected effects share a recorded cluster or sample; '
            b'use a dependent-effects analysis"}}')

    def test_select_reason_roundtrip_and_reselect_replaces(self):
        """带理由选择 → 回读一致；重新选择 → 新选中行写入新理由。"""
        task_id, db = self._fixture(confirm=False, third=False)
        # S2 只有一个效应；再追加一个变体形成同选层备选。
        analysis.save_effect(db, "S2", *STRATUM, "MD", 0.61, 0.26, "r2",
                             append=True)
        effects = self.client.get(f"/api/tasks/{task_id}/analysis/effects",
                                  headers=self.account["headers"]).json()["effects"]
        first, second = sorted(item["result_id"] for item in effects if item["study_id"] == "S2")
        variant, selected = second, first  # 选中行在前（selected=1 的是先保存的）
        selected_row = next(item for item in effects if item["result_id"] == selected)
        self.assertEqual(selected_row["selected"], 1)
        chosen = self.client.post(
            f"/api/tasks/{task_id}/analysis/effects/{variant}/select",
            json={"reason": "follow-up paper reports the same outcome at t1"},
            headers=self.account["headers"])
        self.assertEqual(chosen.status_code, 200, chosen.text)
        after = {item["result_id"]: item
                 for item in chosen.json()["effects"]}
        self.assertEqual(after[variant]["selection_reason"],
                         "follow-up paper reports the same outcome at t1")
        self.assertFalse(after[variant]["selection_reason_required"])
        self.assertFalse(after[selected]["selection_reason_required"])
        # 重新选择回原行并给新理由 → 旁表按 result_id 各自一行（替换语义）。
        back = self.client.post(
            f"/api/tasks/{task_id}/analysis/effects/{selected}/select",
            json={"reason": "original report preferred (longer follow-up)"},
            headers=self.account["headers"])
        self.assertEqual(back.status_code, 200, back.text)
        after = {item["result_id"]: item for item in back.json()["effects"]}
        self.assertEqual(after[selected]["selection_reason"],
                         "original report preferred (longer follow-up)")
        self.assertEqual(after[variant]["selection_reason"],
                         "follow-up paper reports the same outcome at t1")
        with closing(sqlite3.connect(db)) as conn:
            rows = conn.execute(
                "SELECT result_id,reason,chosen_by FROM review_result_selection_reasons "
                "ORDER BY result_id").fetchall()
        self.assertEqual(rows, [
            (selected, "original report preferred (longer follow-up)",
             self.account["user"]["username"]),
            (variant, "follow-up paper reports the same outcome at t1",
             self.account["user"]["username"]),
        ])

    def test_selection_rationale_rejects_a_stale_editor(self):
        task_id, db = self._fixture(confirm=False, third=False)
        variant = analysis.save_effect(db, "S2", *STRATUM, "MD", 0.61, 0.26, "r2",
                                       append=True)
        base = f"/api/tasks/{task_id}/analysis/effects"
        headers = self.account["headers"]
        rows = self.client.get(base, headers=headers).json()["effects"]
        selected = next(item["result_id"] for item in rows
                        if item["study_id"] == "S2" and item["selected"])
        initial = {"expected_selected_result_id": selected, "expected_selected_reason": None}
        reply = self.client.post(f"{base}/{selected}/select", headers=headers,
                                 json={**initial, "reason": "Primary report"})
        self.assertEqual(reply.status_code, 200, reply.text)
        stale = self.client.post(f"{base}/{variant}/select", headers=headers,
                                 json={**initial, "reason": "Stale editor"})
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertEqual(stale.json()["detail"]["code"], "effect_selection_changed")
        rows = self.client.get(base, headers=headers).json()["effects"]
        row = next(item for item in rows if item["result_id"] == selected)
        self.assertEqual((row["selected"], row["selection_reason"]), (1, "Primary report"))
        switched = self.client.post(
            f"{base}/{variant}/select", headers=headers,
            json={**initial, "expected_selected_reason": "Primary report", "reason": "Complete outcome"})
        self.assertEqual(switched.status_code, 200, switched.text)
        stale_switch = self.client.post(f"{base}/{selected}/select", headers=headers,
                                        json={**initial, "reason": "Stale selection"})
        self.assertEqual(stale_switch.status_code, 409, stale_switch.text)

    def test_sample_scope_edits_exact_link_and_guards_analysis(self):
        task_id, db = self._fixture(confirm=False, third=False)
        analysis.save_study(db, "S2", "Study 2", ["r1", "r2"])
        variant = analysis.save_effect(db, "S2", *STRATUM, "MD", 0.62, 0.24, "r1",
                                       append=True)
        analysis.select_effect(db, variant)
        base = f"/api/tasks/{task_id}"
        headers = self.account["headers"]

        def run():
            return self.client.post(base + "/analysis/runs", headers=headers, json=_spec())

        def preview(study_id, identifier, version=0, independence="independent"):
            response = self.client.post(
                base + "/review-corrections/preview", headers=headers,
                json={"kind": "edit_study_links", "scope": {"study_id": study_id},
                      "options": {"sample_scope": {
                          "report_id": "r1", "expected_version": version,
                          "independence": independence, "sample_identifier": identifier,
                          "group": "", "timepoint": "T", "locator": "Table 2",
                          "source_restoration": "", "basis": "Separate recruitment"}}})
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()

        def commit(plan):
            self.assertTrue(plan["can_commit"], plan)
            response = self.client.post(
                base + "/review-corrections/commit",
                headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
                json={"preview_id": plan["preview_id"], "context_version": plan["context_version"]})
            self.assertEqual(response.status_code, 200, response.text)

        self.assertEqual(run().json()["detail"]["code"], "same_report_cross_study")
        commit(preview("S1", "Cohort A"))
        studies = self.client.get(base + "/analysis/studies", headers=headers).json()["studies"]
        scopes = {(study["id"], link["report_id"]): link.get("sample_scope")
                  for study in studies for link in study["links"]}
        self.assertEqual(scopes["S1", "r1"]["_version"], 1)
        self.assertEqual(scopes["S1", "r1"]["sample_identifier"], "Cohort A")
        self.assertIsNone(scopes["S2", "r1"])
        self.assertEqual(run().status_code, 409)
        for plan, code in [(preview("S2", " cohort a "), "sample_scope_duplicate_identifier"),
                           (preview("S1", "Cohort A"), "sample_scope_changed")]:
            self.assertFalse(plan["can_commit"], plan)
            self.assertIn(code, [issue["code"] for issue in plan["issues"]])
        commit(preview("S2", "Cohort B"))
        valid = run()
        self.assertEqual(valid.status_code, 200, valid.text)
        run_id = valid.json()["run_id"]
        commit(preview("S2", "Cohort B", version=1, independence="partially_overlapping"))
        self.assertEqual(run().json()["detail"]["code"], "same_report_cross_study")
        # 单条读取接口撤掉后，复核状态直接从筛选员库读回。
        from coscreen.analysis_storage import _run_review_status
        with closing(sqlite3.connect(str(db))) as conn:
            saved_status = _run_review_status(conn, run_id)
        self.assertEqual(saved_status["review_status"], "requires_review")

    def test_missing_reason_flags_required_and_selection_gaps(self):
        """不传理由 → required 标记 + 快照 selection_gaps 含该 id；不阻止运行。"""
        task_id, db = self._fixture(confirm=False, third=False)
        analysis.save_effect(db, "S2", *STRATUM, "MD", 0.61, 0.26, "r2", append=True)
        effects = self.client.get(f"/api/tasks/{task_id}/analysis/effects",
                                  headers=self.account["headers"]).json()["effects"]
        selected_rows = [item for item in effects if item["selected"]]
        self.assertEqual(len(selected_rows), 2)
        for item in effects:
            self.assertIsNone(item["selection_reason"])
            expected_required = bool(item["selected"]) and item["study_id"] == "S2"
            self.assertEqual(item["selection_reason_required"], expected_required,
                             f"result {item['result_id']}（S2 选层有未选中备选才为 true）")
        result = self.client.post(f"/api/tasks/{task_id}/analysis/runs",
                                  json=_spec(), headers=self.account["headers"])
        # 理由可选、不阻止运行。
        self.assertEqual(result.status_code, 200, result.text)
        snapshot = result.json()["input_snapshot"]
        self.assertEqual(snapshot["selection_gaps"],
                         sorted(item["result_id"] for item in selected_rows))
        # 补理由后缺口清空。
        for item in selected_rows:
            given = self.client.post(
                f"/api/tasks/{task_id}/analysis/effects/{item['result_id']}/select",
                json={"reason": "documented choice"},
                headers=self.account["headers"])
            self.assertEqual(given.status_code, 200, given.text)
        again = self.client.post(f"/api/tasks/{task_id}/analysis/runs",
                                 json=_spec(), headers=self.account["headers"])
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json()["input_snapshot"]["selection_gaps"], [])

    def test_effect_without_alternatives_is_not_required(self):
        """没有未选中备选 → selection_reason_required=false。"""
        task_id, _ = self._fixture(confirm=False, third=False)
        effects = self.client.get(f"/api/tasks/{task_id}/analysis/effects",
                                  headers=self.account["headers"]).json()["effects"]
        self.assertEqual(len(effects), 2)
        for item in effects:
            self.assertIsNone(item["selection_reason"])
            self.assertFalse(item["selection_reason_required"])

    def test_select_without_body_keeps_legacy_behavior(self):
        """旧前端不传 body：照常工作，旁表不写行。"""
        task_id, db = self._fixture(confirm=False, third=False)
        effects = self.client.get(f"/api/tasks/{task_id}/analysis/effects",
                                  headers=self.account["headers"]).json()["effects"]
        target = next(item for item in effects if item["study_id"] == "S1")
        result = self.client.post(
            f"/api/tasks/{task_id}/analysis/effects/{target['result_id']}/select",
            headers=self.account["headers"])
        self.assertEqual(result.status_code, 200, result.text)
        with closing(sqlite3.connect(db)) as conn:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='review_result_selection_reasons'").fetchone()
            self.assertIsNone(exists, "不传理由时不得建旁表")
        body = result.json()["effects"]
        self.assertIn("selection_reason", body[0])

    def test_blank_reason_is_a_structured_400(self):
        task_id, _ = self._fixture(confirm=False, third=False)
        effects = self.client.get(f"/api/tasks/{task_id}/analysis/effects",
                                  headers=self.account["headers"]).json()["effects"]
        target = effects[0]["result_id"]
        result = self.client.post(
            f"/api/tasks/{task_id}/analysis/effects/{target}/select",
            json={"reason": "   "}, headers=self.account["headers"])
        self.assertEqual(result.status_code, 400, result.text)

    def test_empty_reason_string_rejected_by_model(self):
        """min_length=1：空字符串理由是 422 校验错误，不落库。"""
        task_id, _ = self._fixture(confirm=False, third=False)
        effects = self.client.get(f"/api/tasks/{task_id}/analysis/effects",
                                  headers=self.account["headers"]).json()["effects"]
        target = effects[0]["result_id"]
        result = self.client.post(
            f"/api/tasks/{task_id}/analysis/effects/{target}/select",
            json={"reason": ""}, headers=self.account["headers"])
        self.assertEqual(result.status_code, 422, result.text)


class ReasonStorageUnitTests(_ServerModeClassEnv, unittest.TestCase):
    """旁表读路径容忍：表不存在 / 直接库调用与 HTTP 一致。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="rf_b3c_reason_")
        self.addCleanup(self.tmp.cleanup)

    def test_read_paths_tolerate_missing_table(self):
        """表不存在：selection_reasons={}、list_effects 正常、守卫不受影响。"""
        db = _guard_db(self.tmp.name)
        with closing(db_mod._connect(db)) as conn:
            self.assertEqual(analysis.selection_reasons(conn), {})
        effects = analysis.list_effects(db)
        self.assertEqual(len(effects), 3)
        for item in effects:
            self.assertIsNone(item["selection_reason"])
            self.assertFalse(item["selection_reason_required"])
        run = create_synthesis_run(db, _spec(), "proj")
        self.assertEqual(run["input_snapshot"]["selection_gaps"],
                         sorted(item["result_id"] for item in run["input_snapshot"]["effects"]))

    def test_select_effect_library_call_writes_and_replaces(self):
        """库层 keyword-only：写入与替换；位置参数调用不变。"""
        db = _guard_db(self.tmp.name, third=False)
        # S1 选层追加一个未选中变体（备选存在性才参与 required 判定）。
        analysis.save_effect(db, "S1", *STRATUM, "MD", 0.52, 0.22, "r1", append=True)
        with closing(db_mod._connect(db)) as conn:
            ids = [row[0] for row in conn.execute(
                "SELECT result_id FROM review_effects ORDER BY result_id")]
        analysis.select_effect(db, ids[1], reason="  follow-up value preferred  ",
                               chosen_by="  tester  ")
        analysis.select_effect(db, ids[1], reason="replaced reason")
        analysis.select_effect(db, ids[0])
        with closing(db_mod._connect(db)) as conn:
            rows = conn.execute(
                "SELECT result_id,reason,chosen_by FROM review_result_selection_reasons "
                "ORDER BY result_id").fetchall()
        self.assertEqual(rows, [(ids[1], "replaced reason", "")])
        effects = {item["result_id"]: item for item in analysis.list_effects(db)}
        self.assertEqual(effects[ids[1]]["selection_reason"], "replaced reason")
        self.assertIsNone(effects[ids[0]]["selection_reason"])
        # S1 选层：选中行有未选中备选且无理由 → required=true；有理由的行 false。
        self.assertTrue(effects[ids[0]]["selection_reason_required"])
        self.assertFalse(effects[ids[1]]["selection_reason_required"])
        self.assertFalse(effects[ids[2]]["selection_reason_required"])

    def test_reason_rows_do_not_block_effect_schema_rebuild(self):
        """D1-65：旁表对 ``review_effects`` **无外键**——measure 码注册表追加
        触发整表重建时，有理由行的库必须照常打开。

        修前旁表带 ``REFERENCES review_effects(result_id)``：``db.py`` 的
        ``_ensure_effect_schema`` 整表重建（DROP 前不关 foreign_keys，
        db.py 禁改）→ 一条理由行即 ``IntegrityError`` → ``_connect`` 失败，
        该任务所有分析端点 503 且产品内无修复入口。孤儿语义：效应行重建
        换新 result_id 后旧理由行不参与查找、留表供审计（表注释 D1-65）。"""
        db = _guard_db(self.tmp.name, third=False)
        with closing(db_mod._connect(db)) as conn:
            rid = conn.execute(
                "SELECT result_id FROM review_effects ORDER BY result_id").fetchone()[0]
        analysis.select_effect(db, rid, reason="documented choice", chosen_by="tester")
        # 模拟下一版注册表追加一个 measure 码（review67 M-04 的同一条路径）。
        fake = "NEWMEASURE9"
        orig_codes, orig_sql = db_mod.MEASURE_CODES, db_mod._MEASURE_CHECK_SQL
        db_mod.MEASURE_CODES = tuple(orig_codes) + (fake,)
        db_mod._MEASURE_CHECK_SQL = ("measure TEXT NOT NULL CHECK(measure IN ("
                                     + ",".join(f"'{c}'" for c in db_mod.MEASURE_CODES)
                                     + "))")
        try:
            with closing(db_mod._connect(db)) as conn:
                schema = conn.execute(
                    "SELECT sql FROM sqlite_master WHERE name='review_effects'"
                ).fetchone()[0]
                self.assertIn(fake, schema, "重建必须完成（新码进 CHECK）")
                rows = conn.execute(
                    "SELECT result_id,reason FROM review_result_selection_reasons"
                ).fetchall()
                self.assertEqual(rows, [(rid, "documented choice")], "理由行保留")
        finally:
            db_mod.MEASURE_CODES, db_mod._MEASURE_CHECK_SQL = orig_codes, orig_sql
        effects = {item["result_id"]: item for item in analysis.list_effects(db)}
        self.assertEqual(effects[rid]["selection_reason"], "documented choice")


class UnreadableRelationUnitTests(_ServerModeClassEnv, unittest.TestCase):
    """D1-58：关系行 state 不是合法 JSON → 不拦运行，判据明示 warn。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="rf_b3c_unread_")
        self.addCleanup(self.tmp.cleanup)
        self.db = _guard_db(self.tmp.name, third=False)

    def _corrupt(self, db: str, actor: str = "*") -> None:
        with closing(evidence_connect(db)) as conn, conn:
            conn.execute("UPDATE report_evidence_state SET state='{oops' WHERE actor=?", (actor,))

    def test_corrupted_confirmed_row_skipped_and_flagged(self):
        """损坏前必拦（钉住前提）；损坏后同一选层照常放行且给 unreadable warn。"""
        _set_relations(self.db, confirmed=[_link("L1", "r1", "r2")])
        with self.assertRaises(analysis.DependentSynthesisInputs):
            analysis.selected_effects(self.db, *STRATUM)
        self._corrupt(self.db)
        effects = analysis.selected_effects(self.db, *STRATUM)
        self.assertEqual(len(effects), 2)  # 不拦运行（关系工作区没有修复入口）
        with closing(sqlite3.connect(self.db)) as conn:
            index = analysis.report_relation_index(conn)
        self.assertEqual(index["confirmed"], {})
        self.assertEqual(index["unreadable"], 1)
        issues = analysis.check_dependent_selected_inputs(index, effects)
        self.assertEqual(issues, [{"code": "relations_unreadable", "severity": "warn", "rows": 1}])

    def test_links_not_a_list_counts_unreadable(self):
        """state 是合法 JSON 但 links 不是列表 → 同样计入 unreadable。"""
        with closing(evidence_connect(self.db)) as conn, conn:
            conn.execute(
                "INSERT INTO report_evidence_state VALUES(?,?,?,?,?)",
                ("*", 1, json.dumps({"links": "oops"}), None, None))
        with closing(sqlite3.connect(self.db)) as conn:
            index = analysis.report_relation_index(conn)
        self.assertEqual(index["unreadable"], 1)

    def test_unreadable_warn_appended_after_suggested(self):
        """私有建议 warn 与 unreadable warn 并存：顺序稳定（建议在前）。"""
        _set_relations(self.db, confirmed=[_link("L1", "r1", "r2")],
                       suggested=[_link("L9", "r1", "r2", actor_id="77")])
        self._corrupt(self.db, actor="*")  # 只损坏共享行；个人行照常给出建议 warn
        effects = analysis.selected_effects(self.db, *STRATUM)
        with closing(sqlite3.connect(self.db)) as conn:
            index = analysis.report_relation_index(conn)
        issues = analysis.check_dependent_selected_inputs(index, effects)
        self.assertEqual([issue["code"] for issue in issues],
                         ["suggested_dependent_inputs", "relations_unreadable"])

    def test_relation_index_issues_pure_helper(self):
        self.assertEqual(analysis.relation_index_issues({}), [])
        self.assertEqual(analysis.relation_index_issues({"unreadable": 0}), [])
        self.assertEqual(analysis.relation_index_issues({"unreadable": 2}),
                         [{"code": "relations_unreadable", "severity": "warn", "rows": 2}])


class SnapshotStabilityTests(_ServerModeClassEnv, unittest.TestCase):
    """D1-67：warn/confirmed pairs 稳定排序；``data_sha256`` 哈希键集合与基线一致。

    F3：suggested pairs 未排序时，仅调换证据工作区 JSON 里 links 的顺序，
    ``issues[0].pairs`` 与 ``data_sha256`` 都会变。F4：``selection_gaps``/
    ``issues`` 是提示性附加字段，不进哈希体——同输入必须得到与改动前
    （基线键集合）相同的摘要，任务 2 的复算导出以它做跨版本比对。
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="rf_b3c_snap_")
        self.addCleanup(self.tmp.cleanup)

    @staticmethod
    def _reverse_row(db: str, actor: str) -> None:
        with closing(evidence_connect(db)) as conn, conn:
            row = conn.execute(
                "SELECT state FROM report_evidence_state WHERE actor=?", (actor,)).fetchone()
            state = json.loads(row[0])
            state["links"].reverse()
            conn.execute(
                "UPDATE report_evidence_state SET revision=revision+1, state=? "
                "WHERE actor=?", (json.dumps(state), actor))

    def test_suggested_pairs_and_sha256_invariant_under_links_order(self):
        import hashlib

        # 两条关系落在**同一报告对**（同一桶）：桶内 pair 顺序由 links 顺序
        # 决定——没有稳定键排序的变异会让 issues 顺序变化（跨桶顺序会被
        # 有序的键对迭代掩盖，抓不到该变异）。
        db = _guard_db(self.tmp.name)
        _set_relations(db, suggested=[_link("L1", "r1", "r2", "sample", actor_id="77"),
                                      _link("L2", "r1", "r2", "study", actor_id="77")])
        first = create_synthesis_run(db, _spec(), "p")["input_snapshot"]
        self._reverse_row(db, "77")
        second = create_synthesis_run(db, _spec(), "p")["input_snapshot"]
        self.assertEqual(first["issues"], second["issues"],
                         "仅调换 JSON links 顺序不得改动 issues")
        keys = [(p["result_id_a"], p["result_id_b"], p["relation_id"])
                for p in second["issues"][0]["pairs"]]
        self.assertEqual(keys, sorted(keys), "warn pairs 必须按稳定键排序")
        self.assertEqual(first["data_sha256"], second["data_sha256"],
                         "同输入的运行摘要不得随 links 顺序变化")
        body = {key: value for key, value in second.items()
                if key not in ("selection_gaps", "issues", "data_sha256")}
        recomputed = hashlib.sha256(json.dumps(
            body, ensure_ascii=False, allow_nan=False,
            sort_keys=True).encode("utf-8")).hexdigest()
        self.assertEqual(recomputed, second["data_sha256"],
                         "哈希键集合必须等于基线键集合（剔除提示性键后重算即摘要本身）")

    def test_confirmed_pairs_sorted_regardless_of_json_link_order(self):
        """F5：confirmed pairs 的显式排序用例钉住（去掉 sort 的变异必须红）。

        同一报告对挂两条已确认关系：桶内顺序只由 JSON links 顺序决定。"""
        db = _guard_db(self.tmp.name)
        _set_relations(db, confirmed=[_link("L2", "r1", "r2", "study"),
                                      _link("L1", "r1", "r2", "sample")])
        with self.assertRaises(analysis.DependentSynthesisInputs) as first:
            create_synthesis_run(db, _spec(), "p")
        self._reverse_row(db, "*")
        with self.assertRaises(analysis.DependentSynthesisInputs) as second:
            create_synthesis_run(db, _spec(), "p")
        self.assertEqual(first.exception.pairs, second.exception.pairs,
                         "仅调换 JSON links 顺序不得改动 confirmed pairs")
        keys = [(p["result_id_a"], p["result_id_b"], p["relation_id"])
                for p in second.exception.pairs]
        self.assertEqual(keys, sorted(keys))

    def test_selection_gaps_is_ascending(self):
        """F6（改升序）：selection_gaps 按 result_id 升序，不依赖 SQL 行序。"""
        db = _guard_db(self.tmp.name)
        run = create_synthesis_run(db, _spec(), "p")
        gaps = run["input_snapshot"]["selection_gaps"]
        self.assertEqual(gaps, sorted(gaps))


class TeamGuardTests(_ServerModeClassEnv, UserMixin, unittest.TestCase):
    """D1-59：真实团队任务（属主≠成员）——关系来源固定为属主库。

    report_evidence_state（个人行与 actor='*' 共享行）一律存属主库；此前守卫
    读「调用方传入的库」，成员跑综合时看不到共享裁决，等同不设防。
    """

    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(
            mock.patch.dict(os.environ, {"REVIEWFLOW_MODE": "server"}))
        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.owner = cls._register("own")
        cls.member = cls._register("mem")

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()

    def _team(self) -> dict:
        """产品路径：属主建任务 → 邀请成员；成员库建 r1→S1、r2→S2 选中效应。"""
        task = self.client.post("/api/tasks", json={"name": "b3c-team-" + uuid.uuid4().hex[:8]},
                                headers=self.owner["headers"]).json()
        task_id = task["task_id"]
        invited = self.client.post(
            f"/api/tasks/{task_id}/collaboration/invite",
            json={"username": self.member["user"]["username"], "role": "coder"},
            headers=self.owner["headers"])
        self.assertEqual(invited.status_code, 201, invited.text)
        info = tasks_mod.find_task(task_id, main_mod.DATA_DIR)
        slug = tasks_mod.slugify_screener
        owner_db = info.dir / f"{slug(self.owner['user']['username'])}.db"
        member_db = info.dir / f"{slug(self.member['user']['username'])}.db"
        for db in (owner_db, member_db):
            db_mod.init_db(db)
            db_mod.upsert_articles(db, [Article(zotero_key=key, title=f"Report {key}")
                                        for key in ("r1", "r2")], [])
            analysis.save_study(db, "S1", "Study 1", ["r1"])
            analysis.save_study(db, "S2", "Study 2", ["r2"])
            analysis.save_effect(db, "S1", *STRATUM, "MD", 0.5, 0.2, "r1")
            analysis.save_effect(db, "S2", *STRATUM, "MD", 0.6, 0.25, "r2")
        return {"task_id": task_id, "owner_db": str(owner_db), "member_db": str(member_db)}

    def _confirm_in_owner_db(self, team: dict) -> None:
        """属主库里的已确认 sample 关系 r1-r2（actor='*' 共享行，agreed）。

        用与 report_evidence_api 同一连接工厂直写属主库：产品路径的 HTTP 确认
        还要求团队任务先暂停独立阶段（裁定门），与本用例的被测事实（关系存放
        位置=属主库）无关；行形状与产品确认产物一致（actor='*'、agreed）。
        """
        _set_relations(team["owner_db"],
                       confirmed=[_link("L1", "r1", "r2", "sample", status="agreed")])
        with closing(evidence_connect(team["owner_db"])) as conn:
            row = conn.execute(
                "SELECT state FROM report_evidence_state WHERE actor='*'").fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(json.loads(row[0])["links"][0]["status"], "agreed")

    def test_member_run_409_from_owner_confirmed_relation(self):
        """派单核心用例：成员库有选中效应、属主库有已确认关系 → 成员 409。"""
        team = self._team()
        self._confirm_in_owner_db(team)
        result = self.client.post(f"/api/tasks/{team['task_id']}/analysis/runs",
                                  json=_spec(), headers=self.member["headers"])
        self.assertEqual(result.status_code, 409, result.text)
        detail = result.json()["detail"]
        self.assertEqual(detail["code"], "dependent_inputs_undeclared")
        pairs = detail["params"]["pairs"]
        self.assertEqual(len(pairs), 1)
        pair = pairs[0]
        self.assertEqual({pair["report_a"], pair["report_b"]}, {"r1", "r2"})
        self.assertEqual({pair["study_a"], pair["study_b"]}, {"S1", "S2"})
        self.assertEqual(pair["relation_type"], "sample")
        self.assertEqual(pair["relation_id"], "L1")
        # 拒绝发生在持久化之前：成员库零落行。
        with closing(sqlite3.connect(team["member_db"])) as conn:
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM analysis_runs").fetchone()[0], 0)
        # 属主自己同样 409（属主库=自己的筛选员库，行为不变）。
        owner_result = self.client.post(f"/api/tasks/{team['task_id']}/analysis/runs",
                                        json=_spec(), headers=self.owner["headers"])
        self.assertEqual(owner_result.status_code, 409, owner_result.text)
        self.assertEqual(owner_result.json()["detail"]["code"], "dependent_inputs_undeclared")

    def test_member_private_suggestion_in_owner_db_warns_only(self):
        """属主库里成员/个人的私有建议 → 只 warn，不拦成员运行。"""
        team = self._team()
        _set_relations(team["owner_db"],
                       suggested=[_link("L9", "r1", "r2", "sample", status="mine",
                                        actor_id="77")])
        result = self.client.post(f"/api/tasks/{team['task_id']}/analysis/runs",
                                  json=_spec(), headers=self.member["headers"])
        self.assertEqual(result.status_code, 200, result.text)
        issues = result.json()["input_snapshot"]["issues"]
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0]["code"], "suggested_dependent_inputs")
        self.assertEqual(issues[0]["severity"], "warn")

    def test_member_library_relations_do_not_affect_owner_guard(self):
        """成员库里残存的旧关系行不参与判定（关系来源只认属主库）。"""
        team = self._team()
        _set_relations(team["member_db"],
                       confirmed=[_link("LX", "r1", "r2")])
        result = self.client.post(f"/api/tasks/{team['task_id']}/analysis/runs",
                                  json=_spec(), headers=self.member["headers"])
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["input_snapshot"]["issues"], [])


class GuardEndpointMatrixTests(_ServerModeClassEnv, UserMixin, unittest.TestCase):
    """逐端点：守卫命中时所有触守卫的读端点返回同一结构化 409（D1-59 全传参）。

    living-review/check-now 不在本矩阵内：其合成段在受保护导入（需真实外部
    拉取）之后；同一异常不经 ValueError 捕获、由全局 DependentSynthesisInputs
    处理器译同一 409（代码路径与下述端点完全一致）。
    """

    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(
            mock.patch.dict(os.environ, {"REVIEWFLOW_MODE": "server"}))
        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.account = cls._register("matrix")

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()

    def _fixture(self) -> str:
        task = self.client.post("/api/tasks", json={"name": "b3c-matrix-" + uuid.uuid4().hex[:8]},
                                headers=self.account["headers"]).json()
        task_id = task["task_id"]
        info = tasks_mod.find_task(task_id, main_mod.DATA_DIR)
        db = info.dir / (tasks_mod.slugify_screener(self.account["user"]["username"]) + ".db")
        db_mod.init_db(db)
        db_mod.upsert_articles(db, [Article(zotero_key=key, title=f"Report {key}")
                                    for key in ("r1", "r2")], [])
        analysis.save_study(db, "S1", "Study 1", ["r1"])
        analysis.save_study(db, "S2", "Study 2", ["r2"])
        analysis.save_effect(db, "S1", *STRATUM, "MD", 0.5, 0.2, "r1")
        analysis.save_effect(db, "S2", *STRATUM, "MD", 0.6, 0.25, "r2")
        # 已确认关系（产品路径，同 GuardHttpTests._confirm_relation）。
        state = json.loads(json.dumps(DEFAULT))
        state["links"] = [_link("L1", "r1", "r2", "sample", status="mine")]
        saved = self.client.put(
            f"/api/tasks/{task_id}/report-evidence",
            json={"expected_revision": 0, "operation_id": str(uuid.uuid4()),
                  "state": state, "label": "Save evidence"},
            headers=self.account["headers"])
        self.assertEqual(saved.status_code, 200, saved.text)
        confirmed = self.client.post(
            f"/api/tasks/{task_id}/report-evidence/relations",
            json={"expected_revision": 0, "actor_id": str(self.account["user"]["user_id"]),
                  "link_id": "L1", "action": "confirm"},
            headers=self.account["headers"])
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        # meta-regression/multiple 的 moderators 需要一个真实维度（端点先于
        # 守卫校验维度存在）；建维度不写编码值即可，守卫在特征读取前命中。
        from coscreen import coding as coding_mod

        coding_mod.add_dimension(str(db), "Year", "numeric", [])
        # grade/export 先查 grade_assessments（无行 404，先于守卫）：补一条
        # 命中本选层的评估行，使守卫在该端点同样先于计算命中。
        with closing(sqlite3.connect(str(db))) as conn, conn:
            conn.execute(
                "INSERT INTO grade_assessments(task_id,comparison,outcome,timepoint,"
                "outcome_type,rob_downgrade,inconsistency_downgrade,indirectness_downgrade,"
                "imprecision_downgrade,publication_bias_downgrade,large_effect_upgrade,"
                "dose_response_upgrade,plausible_confounding_upgrade,signal_sources,"
                "override_notes,assessor,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (task_id, STRATUM[0], STRATUM[1], STRATUM[2], "critical",
                 "none", "none", "none", "none", "none", "none", "none", "none",
                 "{}", "", "tester", "2026-01-01T00:00:00"))
        return task_id

    def test_every_guard_reaching_endpoint_returns_same_409(self):
        task_id = self._fixture()
        base = {"comparison": STRATUM[0], "outcome": STRATUM[1], "timepoint": STRATUM[2],
                "measure": "MD"}
        get_cases = {
            "synthesis": {**base, "model": "fixed", "ci_method": "normal"},
            "report": {**base, "model": "fixed", "ci_method": "normal", "format": "docx"},
            "leave-one-out": {**base, "model": "fixed", "ci_method": "normal"},
            "influence": {**base, "model": "fixed"},
            "tau2/profile-interval": base,
            "advanced/subgroup": {**base, "dimension_id": 1},
            "advanced/cumulative": {**base, "dimension_id": 1, "model": "fixed"},
            "publication-bias": {**base, "method": "rank_correlation"},
            "publication-bias/pet-peese": base,
            "network": {"outcome": STRATUM[1], "timepoint": STRATUM[2], "measure": "MD",
                        "reference": "A"},
            "grade/auto-suggest": {"comparison": STRATUM[0], "outcome": STRATUM[1],
                                   "timepoint": STRATUM[2]},
            # grade/export 不在 409 矩阵（D1-66：派生导出走逐行降级，见下）。
        }
        post_cases = {
            "bayesian/normal-meta": {**base, "mu_prior_mean": 0.0, "mu_prior_sd": 1.0,
                                     "tau_prior_scale": 1.0},
            "publication-bias/orwin": {**base, "target_effect": 0.0, "missing_effect": 0.0},
            "publication-bias/trim-fill": {**base, "side": "left", "estimator": "L0",
                                           "pooling_method": "FE"},
            "meta-regression/multiple": {**base, "moderators": [{"dimension_id": 1,
                                                                 "kind": "continuous"}],
                                         "ci_method": "normal"},
            "risk-of-bias/sensitivity": {**base, "framework": "RoB 2",
                                         "exclude_judgements": [sorted(analysis.ROB["RoB 2"][1])[0]],
                                         "model": "fixed", "ci_method": "normal"},
            # sensitivity-view 不在 409 矩阵（D1-66：派生视图按节降级，见下）。
        }
        results = {}
        for path, params in get_cases.items():
            resp = self.client.get(f"/api/tasks/{task_id}/analysis/{path}",
                                   params=params, headers=self.account["headers"])
            results[f"GET {path}"] = resp.status_code
            self.assertEqual(resp.status_code, 409,
                             f"GET {path}: {resp.status_code} {resp.text[:200]}")
            self.assertEqual(resp.json()["detail"]["code"], "dependent_inputs_undeclared",
                             f"GET {path}")
        for path, body in post_cases.items():
            resp = self.client.post(f"/api/tasks/{task_id}/analysis/{path}",
                                    json=body, headers=self.account["headers"])
            results[f"POST {path}"] = resp.status_code
            self.assertEqual(resp.status_code, 409,
                             f"POST {path}: {resp.status_code} {resp.text[:200]}")
            self.assertEqual(resp.json()["detail"]["code"], "dependent_inputs_undeclared",
                             f"POST {path}")
        print("\nendpoint->status:", results)

    # --- D1-66：派生输出端点守卫命中走既有逐节降级，不整端点 409 ----------
    def test_derived_output_endpoints_degrade_instead_of_409(self):
        """SoF 表 / 敏感性视图 / 稿件 / GRADE 导出：200 + 受影响节待复核标记。

        修前：这些端点只 ``except ValueError``，捕获不到
        ``DependentSynthesisInputs``（非 ValueError 子类）→ 整端点 409，
        从「降级出表」变成「拒出」。修后走既有逐格/逐节/逐行降级路径。
        """
        task_id = self._fixture()
        headers = self.account["headers"]
        sof = self.client.post(f"/api/tasks/{task_id}/tables/sof",
                               json={"outcomes": [STRATUM[1]], "format": "csv"},
                               headers=headers)
        self.assertEqual(sof.status_code, 200, sof.text)
        self.assertIn("待复核：同一样本的报告被挂在不同研究", sof.text,
                      "SoF 受影响格子必须标待复核")
        view = self.client.post(f"/api/tasks/{task_id}/analysis/sensitivity-view",
                                json={"comparison": STRATUM[0], "outcome": STRATUM[1],
                                      "timepoint": STRATUM[2], "measure": "MD"},
                                headers=headers)
        self.assertEqual(view.status_code, 200, view.text)
        body = view.json()
        self.assertTrue(body["review_required"])
        self.assertIn("dependent_inputs_undeclared", body["review_reason"])
        self.assertEqual(body["cells"], [])
        preview = self.client.get(f"/api/tasks/{task_id}/analysis/manuscript/preview",
                                  headers=self.account["headers"])
        self.assertEqual(preview.status_code, 200, preview.text)
        markdown = preview.json()["markdown"]
        self.assertIn("待复核：同一样本的报告被挂在不同研究", markdown,
                      "稿件合成节必须标待复核（其余节照常渲染）")
        # D1-71/M-1：稿件 GRADE 节不得渲染成"看似正常"的表——Comments 列带待复核。
        self.assertGreaterEqual(markdown.count("待复核"), 3,
                                "合成节+Egger 节+GRADE 节至少三处待复核")
        self.assertIn("待复核", markdown.split("Results: GRADE", 1)[-1],
                      "稿件 GRADE 节必须带待复核（复审 M6 变异红）")
        grade = self.client.get(f"/api/tasks/{task_id}/analysis/grade/export",
                                headers=self.account["headers"])
        self.assertEqual(grade.status_code, 200, grade.text)
        gbody = grade.json()
        row = gbody["assessments"][0]
        self.assertIsNone(row["n_studies"], "守卫命中的行研究数留空")
        self.assertIn("dependent_inputs_undeclared", row["review_note"])
        # D1-71：行级 review_required + 原因码；SoF 行 Comments 列带待复核。
        self.assertTrue(row["review_required"])
        self.assertEqual(row["review_reason_code"], "dependent_inputs_undeclared")
        self.assertTrue(any("待复核" in sof_row[-1] for sof_row in gbody["rows"]),
                         f"GRADE SoF 行 Comments 列须带待复核：{gbody['rows']}")
        sof_detail = self.client.post(f"/api/tasks/{task_id}/tables/sof",
                                      json={"outcomes": [STRATUM[1]], "format": "csv",
                                            "model": "fixed"},
                                      params={"detail": 1},
                                      headers=self.account["headers"])
        self.assertEqual(sof_detail.status_code, 200, sof_detail.text)
        hit_rows = [item for item in sof_detail.json()["rows"]
                    if item.get("review_required")]
        self.assertTrue(hit_rows, "守卫命中的 SoF 行必须带 review_required（D1-71）")
        self.assertEqual(hit_rows[0]["review_reason_code"], "dependent_inputs_undeclared")
        self.assertEqual(hit_rows[0]["cells"]["effect"], "")

    def test_derived_output_endpoints_clean_without_relations(self):
        """无关系时派生端点照常出表/出稿，无任何待复核标记（逐字节口径）。"""
        task = self.client.post("/api/tasks", json={"name": "b3c-clean-" + uuid.uuid4().hex[:8]},
                                headers=self.account["headers"]).json()
        info = tasks_mod.find_task(task["task_id"], main_mod.DATA_DIR)
        db = info.dir / (tasks_mod.slugify_screener(
            self.account["user"]["username"]) + ".db")
        db_mod.init_db(db)
        db_mod.upsert_articles(db, [Article(zotero_key=key, title=f"Report {key}")
                                    for key in ("r1", "r2")], [])
        analysis.save_study(db, "S1", "Study 1", ["r1"])
        analysis.save_study(db, "S2", "Study 2", ["r2"])
        analysis.save_effect(db, "S1", *STRATUM, "MD", 0.5, 0.2, "r1")
        analysis.save_effect(db, "S2", *STRATUM, "MD", 0.6, 0.25, "r2")
        headers = self.account["headers"]
        sof = self.client.post(f"/api/tasks/{task['task_id']}/tables/sof",
                               json={"outcomes": [STRATUM[1]], "format": "csv"},
                               headers=headers)
        self.assertEqual(sof.status_code, 200, sof.text)
        self.assertNotIn("待复核", sof.text)
        view = self.client.post(f"/api/tasks/{task['task_id']}/analysis/sensitivity-view",
                                json={"comparison": STRATUM[0], "outcome": STRATUM[1],
                                      "timepoint": STRATUM[2], "measure": "MD"},
                                headers=headers)
        self.assertEqual(view.status_code, 200, view.text)
        self.assertNotIn("review_required", view.json())
        self.assertTrue(view.json()["cells"])
        preview = self.client.get(f"/api/tasks/{task['task_id']}/analysis/manuscript/preview",
                                  headers=headers)
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertNotIn("待复核", preview.text)

    def test_binary_pooling_same_409(self):
        """binary-pooling 校验 RR/OR/RD 与二元臂录入：单独夹具验同一 409。"""
        task = self.client.post("/api/tasks", json={"name": "b3c-bin-" + uuid.uuid4().hex[:8]},
                                headers=self.account["headers"]).json()
        task_id = task["task_id"]
        info = tasks_mod.find_task(task_id, main_mod.DATA_DIR)
        db = info.dir / (tasks_mod.slugify_screener(self.account["user"]["username"]) + ".db")
        db_mod.init_db(db)
        db_mod.upsert_articles(db, [Article(zotero_key=key, title=f"Report {key}")
                                    for key in ("r1", "r2")], [])
        analysis.save_study(db, "S1", "Study 1", ["r1"])
        analysis.save_study(db, "S2", "Study 2", ["r2"])
        analysis.save_effect(db, "S1", "C", "O", "T", "OR", 0.5, 0.2, "r1")
        analysis.save_effect(db, "S2", "C", "O", "T", "OR", 0.6, 0.25, "r2")
        _set_relations(str(db), confirmed=[_link("L1", "r1", "r2", "sample", status="agreed")])
        resp = self.client.get(f"/api/tasks/{task_id}/analysis/binary-pooling",
                               params={"comparison": "C", "outcome": "O", "timepoint": "T",
                                       "measure": "OR", "method": "mh"},
                               headers=self.account["headers"])
        self.assertEqual(resp.status_code, 409, resp.text[:200])
        self.assertEqual(resp.json()["detail"]["code"], "dependent_inputs_undeclared")

    def test_corrupted_owner_row_read_response_carries_warn(self):
        """D1-58 HTTP：损坏行 → 读端点 200 且响应带 relations_unreadable。"""
        task_id = self._fixture()
        # 把共享行改坏（同库直写；产品路径写不进非法 JSON，这正是其防护）。
        info = tasks_mod.find_task(task_id, main_mod.DATA_DIR)
        db = info.dir / (tasks_mod.slugify_screener(self.account["user"]["username"]) + ".db")
        with closing(evidence_connect(str(db))) as conn, conn:
            conn.execute("UPDATE report_evidence_state SET state='{oops' WHERE actor='*'")
        read = self.client.get(
            f"/api/tasks/{task_id}/analysis/synthesis",
            params={"comparison": STRATUM[0], "outcome": STRATUM[1],
                    "timepoint": STRATUM[2], "measure": "MD",
                    "model": "fixed", "ci_method": "normal"},
            headers=self.account["headers"])
        self.assertEqual(read.status_code, 200, read.text)
        # 夹具经产品路径保存过个人行（同为有效 JSON）：共享行损坏 → 除建议
        # warn 外必有 unreadable warn（rows=1，仅 actor='*' 一行读不了）。
        self.assertEqual(
            [issue for issue in read.json()["issues"]
             if issue["code"] == "relations_unreadable"],
            [{"code": "relations_unreadable", "severity": "warn", "rows": 1}])
        run = self.client.post(f"/api/tasks/{task_id}/analysis/runs",
                               json=_spec(), headers=self.account["headers"])
        self.assertEqual(run.status_code, 200, run.text)
        self.assertEqual(
            [issue for issue in run.json()["input_snapshot"]["issues"]
             if issue["code"] == "relations_unreadable"],
            [{"code": "relations_unreadable", "severity": "warn", "rows": 1}])


class TeamGuardEndpointMatrixTests(_ServerModeClassEnv, UserMixin, unittest.TestCase):
    """D1-70：真实团队下**每一个**触守卫端点都读到属主库关系索引。

    R3 前 main.py 内 20 个路由已传参，但独立路由模块（rosenberg/subgroup/
    bayesian_robust）与 tables_api（SoF、判定采纳）未传——成员调这 5 处得
    200/400 而非 409（复审 M10/M11 全绿即此缺口）。本矩阵在真实团队（属主
    ≠成员、属主库确认关系、效应在成员库）下逐端点断言：计算端点 409；
    派生端点 200 + 待复核标记。全量表见 REPORT-R4。
    """

    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(
            mock.patch.dict(os.environ, {"REVIEWFLOW_MODE": "server"}))
        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.owner = cls._register("tmx-own")
        cls.member = cls._register("tmx-mem")

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()

    def _team_with_guard_fixture(self) -> dict:
        task = self.client.post("/api/tasks", json={"name": "b3c-tmx-" + uuid.uuid4().hex[:8]},
                                headers=self.owner["headers"]).json()
        task_id = task["task_id"]
        invited = self.client.post(
            f"/api/tasks/{task_id}/collaboration/invite",
            json={"username": self.member["user"]["username"], "role": "coder"},
            headers=self.owner["headers"])
        self.assertEqual(invited.status_code, 201, invited.text)
        info = tasks_mod.find_task(task_id, main_mod.DATA_DIR)
        slug = tasks_mod.slugify_screener
        owner_db = info.dir / f"{slug(self.owner['user']['username'])}.db"
        member_db = info.dir / f"{slug(self.member['user']['username'])}.db"
        for db in (owner_db, member_db):
            db_mod.init_db(db)
            db_mod.upsert_articles(db, [Article(zotero_key=key, title=f"Report {key}")
                                        for key in ("r1", "r2")], [])
            analysis.save_study(db, "S1", "Study 1", ["r1"])
            analysis.save_study(db, "S2", "Study 2", ["r2"])
            analysis.save_effect(db, "S1", *STRATUM, "MD", 0.5, 0.2, "r1")
            analysis.save_effect(db, "S2", *STRATUM, "MD", 0.6, 0.25, "r2")
        # 属主库确认关系（actor='*' 共享行）+ 成员库一条 GRADE 评估行（grade/
        # export 与稿件 GRADE 节的 404 门），comparison 与守卫命中的选层一致。
        # meta-regression/subgroup 的维度存在性校验先于守卫 → 成员库补维度。
        from coscreen import coding as coding_mod

        coding_mod.add_dimension(str(member_db), "Year", "numeric", [])
        _set_relations(str(owner_db),
                       confirmed=[_link("L1", "r1", "r2", "sample", status="agreed")])
        with closing(sqlite3.connect(str(member_db))) as conn, conn:
            conn.execute(
                "INSERT INTO grade_assessments(task_id,comparison,outcome,timepoint,"
                "outcome_type,rob_downgrade,inconsistency_downgrade,indirectness_downgrade,"
                "imprecision_downgrade,publication_bias_downgrade,large_effect_upgrade,"
                "dose_response_upgrade,plausible_confounding_upgrade,signal_sources,"
                "override_notes,assessor,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (task_id, STRATUM[0], STRATUM[1], STRATUM[2], "critical",
                 "none", "none", "none", "none", "none", "none", "none", "none",
                 "{}", "", "tester", "2026-01-01T00:00:00"))
        return {"task_id": task_id, "owner_db": str(owner_db), "member_db": str(member_db)}

    def test_every_guard_endpoint_reads_owner_relations_in_team_mode(self):
        team = self._team_with_guard_fixture()
        task_id = team["task_id"]
        mem = self.member["headers"]
        base = {"comparison": STRATUM[0], "outcome": STRATUM[1], "timepoint": STRATUM[2],
                "measure": "MD"}
        prior = {"mu_prior_family": "normal", "mu_prior_mean": 0.0,
                 "mu_prior_scale": 1.0, "mu_prior_df": None,
                 "tau_prior_family": "half_normal", "tau_prior_scale": 0.5,
                 "tau_prior_df": None}
        get_409 = {
            "synthesis": {**base, "model": "fixed", "ci_method": "normal"},
            "report": {**base, "model": "fixed", "ci_method": "normal", "format": "docx"},
            "leave-one-out": {**base, "model": "fixed", "ci_method": "normal"},
            "influence": {**base, "model": "fixed"},
            "tau2/profile-interval": base,
            "advanced/subgroup": {**base, "dimension_id": 1},
            "advanced/cumulative": {**base, "dimension_id": 1, "model": "fixed"},
            "publication-bias": {**base, "method": "rank_correlation"},
            "publication-bias/pet-peese": base,
            "network": {"outcome": STRATUM[1], "timepoint": STRATUM[2], "measure": "MD",
                        "reference": "A"},
            "grade/auto-suggest": {"comparison": STRATUM[0], "outcome": STRATUM[1],
                                   "timepoint": STRATUM[2]},
        }
        post_409 = {
            "runs": _spec(),
            "bayesian/normal-meta": {**base, "mu_prior_mean": 0.0, "mu_prior_sd": 1.0,
                                     "tau_prior_scale": 1.0},
            "publication-bias/orwin": {**base, "target_effect": 0.0, "missing_effect": 0.0},
            "publication-bias/trim-fill": {**base, "side": "left", "estimator": "L0",
                                           "pooling_method": "FE"},
            "publication-bias/rosenberg": {**base, "test": "z", "target_alpha": 0.05},
            "subgroup-random": {**base, "dimension_id": 1, "tau2_policy": "pooled"},
            "bayesian/robust-meta": {**base, "prior": prior},
            "bayesian/prior-grid": {**base, "priors": [prior]},
            "meta-regression/multiple": {**base, "moderators": [{"dimension_id": 1,
                                                                 "kind": "continuous"}],
                                         "ci_method": "normal"},
            "risk-of-bias/sensitivity": {**base, "framework": "RoB 2",
                                         "exclude_judgements": [sorted(analysis.ROB["RoB 2"][1])[0]],
                                         "model": "fixed", "ci_method": "normal"},
        }
        results = {}
        for path, params in get_409.items():
            resp = self.client.get(f"/api/tasks/{task_id}/analysis/{path}",
                                   params=params, headers=mem)
            results[f"GET {path}"] = resp.status_code
            self.assertEqual(resp.status_code, 409,
                             f"GET {path}: {resp.status_code} {resp.text[:200]}")
            self.assertEqual(resp.json()["detail"]["code"], "dependent_inputs_undeclared",
                             f"GET {path}")
        for path, body in post_409.items():
            resp = self.client.post(f"/api/tasks/{task_id}/analysis/{path}",
                                    json=body, headers=mem)
            results[f"POST {path}"] = resp.status_code
            self.assertEqual(resp.status_code, 409,
                             f"POST {path}: {resp.status_code} {resp.text[:200]}")
            self.assertEqual(resp.json()["detail"]["code"], "dependent_inputs_undeclared",
                             f"POST {path}")
        # --- 派生端点：200 + 待复核（D1-70 接线后团队口径与单用户一致）------
        sof = self.client.post(f"/api/tasks/{task_id}/tables/sof",
                               json={"outcomes": [STRATUM[1]], "format": "csv",
                                     "model": "fixed"},
                               params={"detail": 1}, headers=mem)
        self.assertEqual(sof.status_code, 200, sof.text)
        payload = sof.json()
        hit_rows = [row for row in payload["rows"] if row.get("review_required")]
        self.assertTrue(hit_rows, "守卫命中的 SoF 行必须带 review_required")
        self.assertEqual(hit_rows[0]["review_reason_code"], "dependent_inputs_undeclared")
        self.assertEqual(hit_rows[0]["cells"]["effect"], "", "受影响行效应格置空")
        results["POST tables/sof"] = sof.status_code
        grade = self.client.get(f"/api/tasks/{task_id}/analysis/grade/export",
                                headers=mem)
        self.assertEqual(grade.status_code, 200, grade.text)
        gbody = grade.json()
        self.assertTrue(gbody["assessments"][0]["review_required"])
        self.assertEqual(gbody["assessments"][0]["review_reason_code"],
                         "dependent_inputs_undeclared")
        self.assertTrue(any("待复核" in row[-1] for row in gbody["rows"]),
                         f"GRADE SoF 行 Comments 列须带待复核：{gbody['rows']}")
        results["GET grade/export"] = grade.status_code
        view = self.client.post(f"/api/tasks/{task_id}/analysis/sensitivity-view",
                                json=base, headers=mem)
        self.assertEqual(view.status_code, 200, view.text)
        self.assertTrue(view.json()["review_required"])
        results["POST sensitivity-view"] = view.status_code
        preview = self.client.get(f"/api/tasks/{task_id}/analysis/manuscript/preview",
                                  headers=mem)
        self.assertEqual(preview.status_code, 200, preview.text)
        markdown = preview.json()["markdown"]
        self.assertGreaterEqual(markdown.count("待复核"), 3,
                                "稿件合成节+Egger 节+GRADE 节至少三处待复核")
        grade_section = markdown.split("Results: GRADE", 1)[-1]
        self.assertIn("待复核", grade_section, "稿件 GRADE 节必须带待复核（M6 变异红）")
        results["GET manuscript/preview"] = preview.status_code
        print("\nteam endpoint->status:", results)


if __name__ == "__main__":
    unittest.main()
