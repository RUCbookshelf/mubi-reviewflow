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

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_irl1_b3c_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name
os.environ["REVIEWFLOW_MODE"] = "server"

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


class GuardUnitTests(unittest.TestCase):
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

    def test_seam_same_report_two_studies_still_runs(self):
        """接缝（D1-49(a) 本阶段不做）：同一报告为两个研究各贡献选中效应。

        按任务书 §3.1，(a) 依赖「独立子研究声明」机制（后续阶段的样本范围
        表）；本用例钉住现状：不拦、照常运行——接缝在
        ``check_dependent_selected_inputs`` 内（同报告键不两两比较）。
        """
        db = _guard_db(self.tmp.name, third=False)
        # r1 同时挂 S1 与 S2（B3a 复合键能力）；S2 选层追加 r1 的变体并把
        # 选中行切换过去（同选层仍恰一个选中效应）。
        analysis.save_study(db, "S2", "Study 2", ["r1", "r2"])
        variant = analysis.save_effect(db, "S2", *STRATUM, "MD", 0.62, 0.24, "r1",
                                       append=True)
        analysis.select_effect(db, variant)
        run = create_synthesis_run(db, _spec(), "proj")
        snapshot = run["input_snapshot"]
        self.assertEqual(snapshot["n_studies"], 2)
        self.assertEqual([item["source_key"] for item in snapshot["effects"]],
                         ["r1", "r1"])


class GuardHttpTests(UserMixin, unittest.TestCase):
    """经真实 HTTP：409 结构化信封、(c) 原形状、私有建议、选择理由。"""

    @classmethod
    def setUpClass(cls):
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


class ReasonStorageUnitTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
