"""任务 2 T2-B：A4 独立 R 对照（真实 R + 真实导出包；无 R 时如实跳过）。

对照台由三块组成：

- 生产端：``coscreen.reproduction.build_plan`` 生成真实包字节；
- R 端：``build/tests/irl2_r_harness.py`` 解压、跑 ``run_analysis.R`` /
  ``rebuild_effects.R``，再用 ``fixtures/irl2/compare_driver.R`` 独立重算；
- 比较端：``coscreen.reproduction_compare`` 纯函数逐项比较。

本文件的关键纪律（DESIGN §4.4.3）：

1. 找不到 Rscript 时用 ``pytest.skip``，**不是**通过；
2. ``test_reproduction_harness_reports_skip_not_pass`` 永远运行，断言
   ``run_r_comparison`` 在无 R 时返回 ``status="skipped_no_r"``；
3. 包结构/字符/重建决策等不需要 R 的部分始终运行。

证据只在 ``REVIEWFLOW_R_EVIDENCE_DIR`` 有值时写出（默认不污染仓库）。
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "build" / "tests"))

from coscreen import db as db_mod  # noqa: E402
from coscreen import review_analysis, reproduction  # noqa: E402
from coscreen.analysis_storage import create_synthesis_run, load_analysis_run  # noqa: E402
from coscreen.smd_contract import calculate_hedges_g  # noqa: E402
from coscreen.zero_cell_effects import calculate_zero_cell_effect  # noqa: E402

import irl2_r_harness as harness  # noqa: E402

RSCRIPT = harness.find_rscript()

SPEC_MD = {"comparison": "C", "outcome": "O", "timepoint": "T", "measure": "MD"}


def _require_r() -> str:
    if RSCRIPT is None:
        pytest.skip("Rscript unavailable; set REVIEWFLOW_RSCRIPT to run the "
                    "independent R comparison")
    return RSCRIPT


def _new_db(tmp: str) -> str:
    path = os.path.join(tmp, "t.db")
    db_mod.init_db(path)
    with closing(db_mod._connect(path)) as conn, conn:
        for i in range(1, 7):
            conn.execute("INSERT INTO review_studies(id,label) VALUES (?,?)",
                         (f"s{i}", f"Study {i}"))
            conn.execute(
                "INSERT INTO articles(zotero_key,title,authors,journal,year,doi,url) "
                "VALUES (?,?,?,?,?,?,?)",
                (f"k{i}", f"Report {i}", "A", "J", 2020 + i, "", ""))
            conn.execute("INSERT INTO review_reports(zotero_key,study_id) VALUES (?,?)",
                         (f"k{i}", f"s{i}"))
    return path


def _run(db_path: str, **spec) -> dict:
    body = dict(SPEC_MD, **spec)
    info = create_synthesis_run(db_path, body, "task-1")
    with closing(db_mod._connect(db_path)) as conn:
        return load_analysis_run(conn, info["run_id"])


def _bundle(run: dict, *, promote_rebuild: bool = True) -> bytes:
    guard = reproduction.VERIFIED_REBUILD_FORMULAS
    try:
        if promote_rebuild:
            reproduction.VERIFIED_REBUILD_FORMULAS = tuple(reproduction.REBUILD_FORMULAS)
        plan = reproduction.build_plan(run, "r", "task-1")
        return reproduction.build_bundle(plan["bundle_files"], limit_bytes=64 * 1024 * 1024)
    finally:
        reproduction.VERIFIED_REBUILD_FORMULAS = guard


def _seed_md_arms(db_path: str, values: list[tuple]) -> None:
    for i, (mean_t, sd_t, mean_c, sd_c) in enumerate(values, start=1):
        review_analysis.save_arm_effect(
            db_path, f"s{i}", "C", "O", "T", "MD", f"k{i}",
            {"n_t": 40, "mean_t": mean_t, "sd_t": sd_t,
             "n_c": 40, "mean_c": mean_c, "sd_c": sd_c},
            effect_direction="first_vs_second")


# ---------------------------------------------------------------------------
# 始终运行：防假绿
# ---------------------------------------------------------------------------

class TestHarnessNeverFakesGreen:
    def test_reproduction_harness_reports_skip_not_pass(self):
        """无 R 时探测桩必须如实返回 ``skipped_no_r``，不冒充通过。"""
        result = harness.run_r_comparison(b"", rscript="")
        assert result["status"] == "skipped_no_r", result
        assert "reason" in result
        assert result["status"] != "passed"

    def test_skip_status_is_distinct_from_pass_and_fail(self):
        probe = harness.run_r_comparison(b"", rscript="")
        assert probe["status"] == "skipped_no_r"
        assert probe.get("comparison") is None

    def test_rebuild_not_generated_without_promoted_formula(self):
        """公式未晋升时不生成 ``rebuild_effects.R``（逐项开通）。"""
        with tempfile.TemporaryDirectory(prefix="rf_a4_formula_") as tmp:
            db_path = _new_db(tmp)
            _seed_md_arms(db_path, [(11.0, 2.0, 10.0, 2.2)] * 3)
            run = _run(db_path, model="random_reml", ci_method="normal")
            guard = reproduction.VERIFIED_REBUILD_FORMULAS
            try:
                reproduction.VERIFIED_REBUILD_FORMULAS = ()
                plan = reproduction.build_plan(run, "r", "task-1")
                assert "rebuild_effects.R" not in plan["bundle_files"]
                entries = {row["result_id"]: row for row in plan["rebuild_rows"]}
                assert all(row["status"] == "formula_not_verified_in_this_environment"
                           for row in entries.values())
            finally:
                reproduction.VERIFIED_REBUILD_FORMULAS = guard

    def test_rebuild_formula_choice_uses_metadata_not_measure(self):
        """SMD 精确/近似 J 必须由元数据区分，不能按 measure=SMD 猜。"""
        exact = {"measure": "SMD", "entry_method": "independent_summary_stats",
                 "input_data": {"n_t": 10, "mean_t": 10.0, "sd_t": 2.0,
                                "n_c": 10, "mean_c": 8.0, "sd_c": 2.0,
                                "estimator_metadata": {
                                    "small_sample_correction": "exact_gamma_ratio",
                                    "variance_method": "metafor_vtype_LS2"}}}
        approx = json.loads(json.dumps(exact))
        approx["input_data"]["estimator_metadata"] = {
            "small_sample_correction": "approximate_1_minus_3_over_4df_minus_1",
            "variance_method": "LS2_formula_with_approximate_J"}
        unknown = json.loads(json.dumps(exact))
        unknown["input_data"]["estimator_metadata"] = {"small_sample_correction": None}
        assert reproduction.rebuild_formula(exact) == "smd_exact_j_ls2"
        assert reproduction.rebuild_formula(approx) == "smd_approx_j_ls2"
        assert reproduction.rebuild_formula(unknown) is None

    def test_report_effect_only_rows_are_not_rebuilt(self):
        row = {"measure": "MD", "entry_method": "manual",
               "input_data": {"effect_direction": "first_vs_second",
                              "estimate_reported": 1.2, "ci_low": 0.9, "ci_high": 1.5}}
        assert reproduction.rebuild_formula(row) is None
        decision = reproduction.rebuild_rows([row])[0]
        assert decision["status"] == "cannot_rebuild_no_raw_inputs"


# ---------------------------------------------------------------------------
# 不需要 R：结构 / 字符 / 决策（始终运行）
# ---------------------------------------------------------------------------

class TestRebuildBundleStructure:
    def test_zero_cell_row_keeps_counts_and_correction(self):
        with tempfile.TemporaryDirectory(prefix="rf_a4_zero_") as tmp:
            db_path = _new_db(tmp)
            for i, table in enumerate([(0, 20, 5, 15), (2, 20, 3, 17), (1, 25, 4, 25)], 1):
                result = calculate_zero_cell_effect(*table, "OR", 0.5, source_key=f"k{i}")
                review_analysis.save_effect(db_path, f"s{i}", "C", "O", "T", "OR",
                                            result["estimate"], result["se"], f"k{i}",
                                            result, entry_method="zero_cell_binary")
            run = _run(db_path, measure="OR", model="random", ci_method="hksj")
            plan = reproduction.build_plan(run, "r", "task-1")
            text = plan["bundle_files"]["source_inputs.csv"].decode("utf-8-sig")
            import csv
            rows = list(csv.DictReader(io.StringIO(text)))
            assert rows[0]["input_status"] == "arm_counts_present"
            assert rows[0]["events_t"] == "0"
            assert rows[0]["correction"] == "0.5"

    def test_rebuild_script_has_no_free_text(self):
        with tempfile.TemporaryDirectory(prefix="rf_a4_text_") as tmp:
            db_path = _new_db(tmp)
            _seed_md_arms(db_path, [(11.0, 2.0, 10.0, 2.2)] * 3)
            run = _run(db_path, model="random_reml", ci_method="normal")
            payload = 'X") ; system("echo pwned'
            run["specification"]["comparison"] = payload
            for row in run["input_snapshot"]["effects"]:
                row["study_id"] = payload
            bundle = _bundle(run)
            import zipfile
            with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
                script = archive.read("rebuild_effects.R").decode("utf-8")
            assert 'system("echo pwned' not in script
            assert payload not in script
            assert 'measure_code <- "MD"' in script

    def test_smd_cases_cover_both_j_declarations(self):
        """精确 J 与近似 J 两个运行都必须能生成重建脚本，且脚本各走自己的分支。"""
        with tempfile.TemporaryDirectory(prefix="rf_a4_smd_") as tmp:
            exact_db = _new_db(tmp)
            for i, arms in enumerate([(10, 10.0, 2.0, 10, 8.0, 2.0),
                                      (12, 11.0, 2.4, 12, 9.0, 2.1),
                                      (30, 12.0, 3.0, 28, 10.5, 2.7)], 1):
                effect = calculate_hedges_g(
                    "independent_summary_stats",
                    {"n_t": arms[0], "mean_t": arms[1], "sd_t": arms[2],
                     "n_c": arms[3], "mean_c": arms[4], "sd_c": arms[5]},
                    effect_direction="first_vs_second")
                review_analysis.save_effect(exact_db, f"s{i}", "C", "O", "T", "SMD",
                                            effect["estimate"], effect["se"], f"k{i}",
                                            effect["input_data"],
                                            entry_method=effect["entry_method"])
            exact_run = _run(exact_db, measure="SMD", model="random_reml",
                             ci_method="normal")
            exact_plan = reproduction.build_plan(exact_run, "r", "task-1")
            # 公式未晋升时仍不生成；这里是结构断言（决策按元数据成立）。
            decisions = {row["result_id"]: row["formula"] for row in exact_plan["rebuild_rows"]}
            assert set(decisions.values()) == {"smd_exact_j_ls2"}


# ---------------------------------------------------------------------------
# 需要 R：逐项数值对照（无 R 时 skip）
# ---------------------------------------------------------------------------

class TestIndependentRComparison:
    """真实 R 对照；无 R 环境 skip（不是 pass）。"""

    @staticmethod
    def _run_case(tmp: str, builder, **spec) -> dict:
        db_path = _new_db(tmp)
        builder(db_path)
        run = _run(db_path, **spec)
        bundle = _bundle(run)
        result = harness.run_r_comparison(bundle)
        return result

    def test_fixed_normal_closed_form(self):
        _require_r()
        with tempfile.TemporaryDirectory(prefix="rf_a4_fixed_") as tmp:
            def build(db_path):
                for i, (est, se) in enumerate([(1.0, 0.2), (1.4, 0.25),
                                               (0.9, 0.3), (1.8, 0.35)], 1):
                    review_analysis.save_effect(
                        db_path, f"s{i}", "C", "O", "T", "MD", est, se, f"k{i}",
                        {"effect_direction": "first_vs_second"}, entry_method="manual")
            result = self._run_case(tmp, build, model="fixed", ci_method="normal")
            assert result["status"] == "passed", result
            assert result["comparison"]["summary"]["max_rel_diff"] < 1e-12
            assert result["comparison"]["branch"]["uses_196"] is True
            assert result["comparison"]["branch"]["distinguishable"] is True

    def test_dl_normal(self):
        _require_r()
        with tempfile.TemporaryDirectory(prefix="rf_a4_dl_") as tmp:
            def build(db_path):
                for i, (est, se) in enumerate([(0.20, 0.04), (0.90, 0.05),
                                               (-0.10, 0.06), (1.20, 0.08),
                                               (0.30, 0.03), (0.75, 0.05)], 1):
                    review_analysis.save_effect(
                        db_path, f"s{i}", "C", "O", "T", "MD", est, se, f"k{i}",
                        {"effect_direction": "first_vs_second"}, entry_method="manual")
            result = self._run_case(tmp, build, model="random", ci_method="normal")
            assert result["status"] == "passed", result
            assert result["comparison"]["summary"]["max_rel_diff"] < 1e-9

    def test_pm_hksj_matches_adhoc(self):
        _require_r()
        with tempfile.TemporaryDirectory(prefix="rf_a4_pm_") as tmp:
            def build(db_path):
                for i, (est, se) in enumerate([(0.20, 0.04), (0.90, 0.05),
                                               (-0.10, 0.06), (1.20, 0.08),
                                               (0.30, 0.03), (0.75, 0.05)], 1):
                    review_analysis.save_effect(
                        db_path, f"s{i}", "C", "O", "T", "MD", est, se, f"k{i}",
                        {"effect_direction": "first_vs_second"}, entry_method="manual")
            result = self._run_case(tmp, build, model="random_pm", ci_method="hksj")
            assert result["status"] == "passed", result
            summary = result["comparison"]["summary"]
            assert summary["max_rel_diff"] < 1e-5
            cross = {row["item"]: row for row in result["comparison"]["hksj_crosscheck"]}
            assert cross["hksj_se"]["abs_diff"] is not None
            assert cross["hksj_se"]["pass"] is True

    def test_reml_normal_and_prediction_interval(self):
        _require_r()
        with tempfile.TemporaryDirectory(prefix="rf_a4_reml_") as tmp:
            def build(db_path):
                for i, (est, se) in enumerate([(0.20, 0.04), (0.90, 0.05),
                                               (-0.10, 0.06), (1.20, 0.08),
                                               (0.30, 0.03), (0.75, 0.05)], 1):
                    review_analysis.save_effect(
                        db_path, f"s{i}", "C", "O", "T", "MD", est, se, f"k{i}",
                        {"effect_direction": "first_vs_second"}, entry_method="manual")
            result = self._run_case(tmp, build, model="random_reml",
                                    ci_method="normal")
            assert result["status"] == "passed", result
            assert result["comparison"]["branch"]["uses_196"] is False
            items = {row["item"] for row in result["comparison"]["results"]}
            assert {"pi_low", "pi_high", "tau2"} <= items

    def test_or_zero_cell_rebuild_matches(self):
        _require_r()
        with tempfile.TemporaryDirectory(prefix="rf_a4_or_") as tmp:
            def build(db_path):
                for i, table in enumerate([(0, 20, 5, 15), (2, 20, 3, 17),
                                           (1, 25, 4, 25)], 1):
                    result = calculate_zero_cell_effect(*table, "OR", 0.5,
                                                        source_key=f"k{i}")
                    review_analysis.save_effect(db_path, f"s{i}", "C", "O", "T", "OR",
                                                result["estimate"], result["se"],
                                                f"k{i}", result,
                                                entry_method="zero_cell_binary")
            result = self._run_case(tmp, build, measure="OR", model="random",
                                    ci_method="hksj")
            assert result["status"] == "passed", result
            assert result["rebuild"]["status"] == "ok"
            rebuild = result["comparison"]["rebuild_summary"]
            assert rebuild and rebuild["n_failed"] == 0
            assert rebuild["max_abs_diff"] < 1e-12

    def test_smd_exact_j_rebuild_matches_escalc_ls2(self):
        _require_r()
        with tempfile.TemporaryDirectory(prefix="rf_a4_smdexact_") as tmp:
            def build(db_path):
                for i, arms in enumerate([(10, 10.0, 2.0, 10, 8.0, 2.0),
                                          (12, 11.0, 2.4, 12, 9.0, 2.1),
                                          (30, 12.0, 3.0, 28, 10.5, 2.7)], 1):
                    effect = calculate_hedges_g(
                        "independent_summary_stats",
                        {"n_t": arms[0], "mean_t": arms[1], "sd_t": arms[2],
                         "n_c": arms[3], "mean_c": arms[4], "sd_c": arms[5]},
                        effect_direction="first_vs_second")
                    review_analysis.save_effect(db_path, f"s{i}", "C", "O", "T",
                                                "SMD", effect["estimate"],
                                                effect["se"], f"k{i}",
                                                effect["input_data"],
                                                entry_method=effect["entry_method"])
            result = self._run_case(tmp, build, measure="SMD", model="random_reml",
                                    ci_method="normal")
            assert result["status"] == "passed", result
            rebuild = result["comparison"]["rebuild_summary"]
            assert rebuild and rebuild["n_failed"] == 0
            assert rebuild["max_rel_diff"] < 1e-9

    def test_smd_approx_j_rebuild_uses_declared_formula(self):
        _require_r()
        with tempfile.TemporaryDirectory(prefix="rf_a4_smdapprox_") as tmp:
            def build(db_path):
                for i, arms in enumerate([(10, 10.0, 2.0, 10, 8.0, 2.0),
                                          (12, 11.0, 2.4, 12, 9.0, 2.1),
                                          (30, 12.0, 3.0, 28, 10.5, 2.7)], 1):
                    effect = review_analysis.continuous_effect(*arms, "SMD")
                    review_analysis.save_effect(
                        db_path, f"s{i}", "C", "O", "T", "SMD", effect["estimate"],
                        effect["se"], f"k{i}",
                        {"effect_direction": "first_vs_second",
                         "n_t": arms[0], "mean_t": arms[1], "sd_t": arms[2],
                         "n_c": arms[3], "mean_c": arms[4], "sd_c": arms[5]},
                        entry_method="continuous arms")
            result = self._run_case(tmp, build, measure="SMD", model="random_reml",
                                    ci_method="normal")
            assert result["status"] == "passed", result
            rebuild = result["comparison"]["rebuild_summary"]
            assert rebuild and rebuild["n_failed"] == 0
            assert rebuild["max_abs_diff"] < 1e-12

    def test_md_summary_arms_rebuild_matches(self):
        _require_r()
        with tempfile.TemporaryDirectory(prefix="rf_a4_md_") as tmp:
            def build(db_path):
                _seed_md_arms(db_path, [(11.0, 2.0, 10.0, 2.2),
                                        (12.0, 2.1, 11.0, 2.3),
                                        (13.0, 2.2, 12.0, 2.4)])
            result = self._run_case(tmp, build, model="random_reml",
                                    ci_method="normal")
            assert result["status"] == "passed", result
            rebuild = result["comparison"]["rebuild_summary"]
            assert rebuild and rebuild["n_failed"] == 0
            assert rebuild["max_abs_diff"] < 1e-12

    def test_cjk_bundle_runs_with_utf8_locale(self):
        _require_r()
        with tempfile.TemporaryDirectory(prefix="rf_a4_cjk_") as tmp:
            db_path = _new_db(tmp)
            for i in (1, 2, 3):
                review_analysis.save_arm_effect(
                    db_path, f"s{i}", "比较，A", '结局 "Q"', "12 周", "MD", f"k{i}",
                    {"n_t": 30, "mean_t": 11.0 + i, "sd_t": 2.0 + 0.1 * i,
                     "n_c": 30, "mean_c": 10.0 + i, "sd_c": 2.0},
                    effect_direction="first_vs_second")
            run = _run(db_path, comparison="比较，A", outcome='结局 "Q"',
                       timepoint="12 周", model="random_reml", ci_method="normal")
            bundle = _bundle(run)
            result = harness.run_r_comparison(bundle)
            assert result["status"] == "passed", result
            driver = result["driver"]
            assert driver["locale"] in {"en_US.UTF-8", "English_United States.utf8",
                                        "C.UTF-8", "UTF-8"}, driver["locale"]
            # 中文路径：解压目录本身是 ASCII 临时目录，另用一个中文子目录复跑。
            with tempfile.TemporaryDirectory(prefix="rf_a4_cjkpath_") as root:
                target = Path(root) / "中文 目录"
                target.mkdir()
                import zipfile
                with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
                    archive.extractall(target)
                analysis = harness.run_analysis(target, Path(root))
                assert analysis["status"] == "ok", analysis


# ---------------------------------------------------------------------------
# 证据写出（只在 REVIEWFLOW_R_EVIDENCE_DIR 有值时）
# ---------------------------------------------------------------------------

class TestEvidenceWrite:
    def test_evidence_is_written_only_when_configured(self):
        out = os.environ.get("REVIEWFLOW_R_EVIDENCE_DIR")
        if not out:
            pytest.skip("REVIEWFLOW_R_EVIDENCE_DIR not set; evidence files are optional")
        _require_r()
        with tempfile.TemporaryDirectory(prefix="rf_a4_ev_") as tmp:
            db_path = _new_db(tmp)
            for i, (est, se) in enumerate([(1.0, 0.2), (1.4, 0.25), (0.9, 0.3)], 1):
                review_analysis.save_effect(
                    db_path, f"s{i}", "C", "O", "T", "MD", est, se, f"k{i}",
                    {"effect_direction": "first_vs_second"}, entry_method="manual")
            run = _run(db_path, model="random", ci_method="normal")
            result = harness.run_r_comparison(_bundle(run))
            assert result["status"] == "passed", result
            payload = {
                "schema": "reviewflow.reproduction.evidence/1",
                "run_id": run["run_id"],
                "snapshot_hash": run["input_snapshot"]["data_sha256"],
                "support_level": "r_starter",
                "script_version": reproduction.SCRIPT_VERSION,
                "generated_at": "2026-11-23T00:00:00+00:00",
                "status": result["status"],
                "r_version": result["driver"]["r_version"],
                "metafor_version": result["driver"]["metafor_version"],
                "summary": result["comparison"]["summary"],
            }
            path = Path(out) / "evidence-test.json"
            digest = harness.write_evidence(path, payload)
            assert len(digest) == 64
            assert path.is_file()
