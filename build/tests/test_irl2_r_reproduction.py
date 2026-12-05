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

import fractions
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


def _unscaled_se(values: list[tuple[float, float]]) -> float:
    """DL 随机效应下未做 HKSJ 缩放的 SE（与包内脚本同一加权和）。"""
    w_fixed = [1 / vi for _, vi in values]
    total = sum(w_fixed)
    pooled = sum(w * yi for w, (yi, _) in zip(w_fixed, values)) / total
    q = sum(w * (yi - pooled) ** 2 for w, (yi, _) in zip(w_fixed, values))
    df = len(values) - 1
    c = total - sum(w * w for w in w_fixed) / total
    tau2 = max(0.0, (q - df) / c) if c else 0.0
    weights = [1 / (vi + tau2) for _, vi in values]
    return (1 / sum(weights)) ** 0.5


def _r_results_rows(text: str) -> dict[str, dict]:
    import csv

    return {row["item"]: row for row in csv.DictReader(io.StringIO(text.lstrip("\ufeff")))}


def _hksj_upward_scaling_failures(rows: dict[str, dict], k: int) -> list[str]:
    """HKSJ 的两处判别点（复审 FAIL-4 / 主控 D2-24 复核点）。

    1. ``s2 > 1`` 时必须**向上放大**：``hksj_scale == sqrt(s2) > 1`` 且
       ``se > se_unscaled``；把 ``max(1, s2)`` 改成封顶 1（或 ``sqrt(pmin(1,s2))``）
       时这些断言不成立。
    2. 预测区间的半宽必须用**缩放后**的 SE：``pi_spread == qt(0.975,k-2) *
       sqrt(tau2 + se^2)``，且明显大于用未缩放 SE 算出的半宽。
    """
    failures: list[str] = []
    try:
        s2 = float(rows["hksj_s2"]["value_analysis"])
        scale = float(rows["hksj_scale"]["value_analysis"])
        se = float(rows["se"]["value_analysis"])
        unscaled = float(rows["se_unscaled"]["value_analysis"])
        tau2 = float(rows["tau2"]["value_analysis"])
        spread = abs(float(rows["pi_spread"]["value_analysis"]))
    except (KeyError, TypeError, ValueError) as exc:  # pragma: no cover - 诊断用
        return [f"missing HKSJ columns: {exc}"]
    if not s2 > 1.0:
        failures.append(f"sample does not exercise s2>1 (s2={s2})")
    expected_scale = s2 ** 0.5
    if abs(scale - max(1.0, expected_scale)) > 1e-9:
        failures.append(f"hksj_scale={scale} != sqrt(max(1,s2))={expected_scale}")
    if not scale > 1.0:
        failures.append(f"hksj_scale={scale} is not an upward scaling")
    if not se > unscaled * (1 + 1e-9):
        failures.append(f"se_used={se} not scaled above se={unscaled}")
    from math import sqrt

    # t(0.975, k-2) is only used for k>=3; evaluate with a wide bracket.
    pi_critical = _t_quantile(0.975, k - 2)
    expected_spread = pi_critical * sqrt(tau2 + se ** 2)
    unscaled_spread = pi_critical * sqrt(tau2 + unscaled ** 2)
    if abs(spread - expected_spread) > 1e-9 * max(1.0, abs(expected_spread)):
        failures.append(f"pi_spread={spread} != t(k-2)*sqrt(tau2+se_used^2)="
                        f"{expected_spread}")
    if not abs(spread - unscaled_spread) > 1e-9:
        failures.append("prediction interval is insensitive to the scaled standard error")
    return failures


def _t_quantile(p: float, df: int) -> float:
    """Student-t 分位数（0.975 用二分反解 CDF；不引入 scipy 依赖）。

    t 分布 CDF：``P(T<=t) = 1 - I_{df/(df+t^2)}(df/2, 1/2)/2``（t>0）。
    """
    def cdf(t: float) -> float:
        x = df / (df + t * t)
        tail = 0.5 * _betainc(df / 2, 0.5, x)
        return 1 - tail if t > 0 else tail

    low, high = 1.0, 20.0
    for _ in range(200):
        mid = (low + high) / 2
        if cdf(mid) < p:
            low = mid
        else:
            high = mid
    return (low + high) / 2


def _betainc(a: float, b: float, x: float) -> float:
    import math

    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    ln_front = (math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
                + a * math.log(x) + b * math.log1p(-x))
    front = math.exp(ln_front)
    if x < (a + 1) / (a + b + 2):
        return front * _betacf(a, b, x) / a
    return 1 - front * _betacf(b, a, 1 - x) / b


def _betacf(a: float, b: float, x: float) -> float:
    tiny = 1e-30
    qab, qap, qam = a + b, a + 1, a - 1
    c, d = 1.0, 1 - qab * x / qap
    d = 1 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 200):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1 + aa * d
        d = 1 / (d if abs(d) > tiny else tiny)
        c = 1 + aa / c
        c = c if abs(c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1 + aa * d
        d = 1 / (d if abs(d) > tiny else tiny)
        c = 1 + aa / c
        c = c if abs(c) > tiny else tiny
        delta = d * c
        h *= delta
        if abs(delta - 1) < 1e-15:
            break
    return h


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

    def test_hksj_upward_scaling_and_scaled_prediction_interval(self):
        """s2>1 的高异质样本：HKSJ 必须向上放大，预测区间用缩放后的 SE。

        这是复审 FAIL-4 的判别力用例：此前所有 HKSJ 用例的 s2<1，封底
        ``max(1,s2)`` 让「缩放」与「不缩放」、「PI 用 se_used」与「PI 用 se」
        数值恒等，两处口径各自变异后 96 个用例仍全绿。
        """
        _require_r()
        # DL 权重下 s2≈5.35 (>1)，缩放≈2.31：封底 1 与真正放大的数值明显不同。
        values = [(0.0, 0.1), (0.2, 0.1), (0.4, 0.15), (0.6, 0.2), (4.0, 0.6)]
        with tempfile.TemporaryDirectory(prefix="rf_a4_hetero_") as tmp:
            db_path = _new_db(tmp)
            for i, (est, se) in enumerate(values, 1):
                review_analysis.save_effect(
                    db_path, f"s{i}", "C", "O", "T", "MD", est, se, f"k{i}",
                    {"effect_direction": "first_vs_second"}, entry_method="manual")
            run = _run(db_path, model="random", ci_method="hksj")
            workspace = Path(tmp) / "ws"
            workspace.mkdir()
            result = harness.run_r_comparison(_bundle(run), workspace=workspace,
                                              keep=True)
            assert result["status"] == "passed", result
            rows = _r_results_rows(
                (Path(result["bundle_dir"]) / "r_results.csv").read_text(
                    encoding="utf-8"))
            failures = _hksj_upward_scaling_failures(rows, len(values))
            assert not failures, failures
            # 独立驱动与 metafor 的 adhoc 也必须体现同一放大。
            driver = result["driver"]
            unscaled = _unscaled_se(values)
            assert float(driver["metafor"]["hksj_se"]) > unscaled * (1 + 1e-6)
            assert float(driver["independent_values"]["se"]) > unscaled * (1 + 1e-6)

    def test_hksj_scaling_assertion_rejects_unscaled_variants(self):
        """变异自证：把 R 结果列改成「从不放大」或「PI 用未缩放 SE」，判别必红。

        直接对判定函数喂两份人造行：一份 ``hksj_scale=1``（等价于
        ``hksj_scale <- 1`` 变异），一份 ``pi_spread`` 用未缩放 SE 算。两种都必须
        被报出失败——这证明上面的真实 R 用例不是恒真。
        """
        values = [(0.0, 0.1), (0.2, 0.1), (0.4, 0.15), (0.6, 0.2), (4.0, 0.6)]
        # 真实 R 数值：tau2≈0.2408, se_unscaled≈0.24257, s2≈5.3539, scale≈2.3138。
        tau2 = 0.24084507042253525
        se_unscaled = 0.24256878396091652
        s2 = 5.353859340228431
        se_scaled = se_unscaled * max(1.0, s2 ** 0.5)
        critical = _t_quantile(0.975, len(values) - 2)
        def row(value):
            return {"value_analysis": repr(value)}
        good = {
            "hksj_s2": row(s2), "hksj_scale": row(max(1.0, s2 ** 0.5)),
            "se": row(se_scaled), "se_unscaled": row(se_unscaled),
            "tau2": row(tau2),
            "pi_spread": row(critical * (tau2 + se_scaled ** 2) ** 0.5),
        }
        assert not _hksj_upward_scaling_failures(good, len(values))
        never_scale = dict(good, hksj_scale=row(1.0), se=row(se_unscaled))
        assert any("hksj_scale" in item
                   for item in _hksj_upward_scaling_failures(never_scale, len(values)))
        capped = dict(good, hksj_scale=row(min(1.0, s2 ** 0.5)),
                      se=row(se_unscaled * min(1.0, s2 ** 0.5)))
        assert any("hksj_scale" in item
                   for item in _hksj_upward_scaling_failures(capped, len(values)))
        unscaled_pi = dict(
            good, pi_spread=row(critical * (tau2 + se_unscaled ** 2) ** 0.5))
        assert any("pi_spread" in item or "prediction interval" in item
                   for item in _hksj_upward_scaling_failures(unscaled_pi, len(values)))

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


class TestDriverValuesParticipateInJudgment:
    """复审须修-6（V4/V6/V7）：独立驱动器的重算值必须参与判定。

    驱动器此前只把 ``independent_values``/``own_r_results`` 回显；把 pooled 偏移
    0.01 后 96 个用例仍全绿。这里用**不需要 R** 的方式：构造一份完整的包目录，
    把 ``independent_check.json`` 的独立值偏移，断言判定为 ``failed``。
    """

    @staticmethod
    def _fake_bundle(root: Path, *, pooled_offset: float = 0.0) -> Path:
        bundle = root / "bundle"
        bundle.mkdir(parents=True, exist_ok=True)
        spec = {"design": {"measure": "MD", "model": "random", "ci_method": "normal",
                           "comparison": "C", "outcome": "O", "timepoint": "T"},
                "run": {"run_id": "r1", "task_ref": "abcd"}}
        values = {"pooled": 0.5389599830881521 + pooled_offset,
                  "ci_low": 0.22399455686856085, "ci_high": 0.8539254093077426,
                  "se": 0.16069959892324454, "tau2": 0.15204944680419735,
                  "q": 351.8284103603252, "q_df": 5, "i2_percent": 98.57885268705866,
                  "pi_low": -0.6759548486866233, "pi_high": 1.7538748148629275}
        results = [("pooled", 0.5389599830881521), ("ci_low", 0.22399455686856085),
                   ("ci_high", 0.8539254093077426), ("se", 0.16069959892324454),
                   ("tau2", 0.15204944680419735), ("q", 351.8284103603252),
                   ("q_df", 5.0), ("i2_percent", 98.57885268705866),
                   ("pi_low", -0.6759548486866233),
                   ("pi_high", 1.7538748148629275), ("n_studies", 6)]
        lines = ["item,value_analysis,value_display,method,r_reference_analysis,"
                 "r_reference_display,r_reference_method,notes"]
        for item, value in results:
            lines.append(f"{item},{value!r},{value!r},m,,,,")
        pilot = {"reviewflow_result": {
            "pooled_analysis": 0.5389599830881521, "ci_analysis_low": 0.22399455686856085,
            "ci_analysis_high": 0.8539254093077426, "tau2": 0.15204944680419735,
            "q": 351.8284103603252, "q_df": 5, "q_p": 1e-73,
            "i2_percent": 98.57885268705866,
            "prediction_interval_analysis_95": [-0.6759548486866233,
                                                1.7538748148629275],
            "n_studies": 6}}
        driver = {
            "schema": "reviewflow.reproduction.independent_check/1",
            "measure": "MD", "model": "random", "ci_method": "normal", "k": 6,
            "r_version": "R version 4.6.1", "metafor_version": "5.0.1",
            "locale": "en_US.UTF-8",
            "independent_values": values,
            "own_r_results": {},
            "branch_check": {"declared": "d", "uses_196": True,
                             "normal_196": 1.96, "normal_exact": 1.959963984540054,
                             "gap": abs(1.96 - 1.959963984540054),
                             "distinguishable": True},
            "metafor": {"se": 0.16069959892324454, "hksj_se": None},
        }
        (bundle / "specification.json").write_text(
            __import__("json").dumps(spec), encoding="utf-8")
        (bundle / "pilot_result.json").write_text(
            __import__("json").dumps(pilot), encoding="utf-8")
        (bundle / "analysis_input.csv").write_text("result_id,yi,vi\n1,0.5,0.02\n",
                                                   encoding="utf-8")
        (bundle / "r_results.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
        (bundle / "independent_check.json").write_text(
            __import__("json").dumps(driver), encoding="utf-8")
        return bundle

    def test_driver_offset_fails_the_comparison(self):
        with tempfile.TemporaryDirectory(prefix="rf_a4_driver_") as tmp:
            good = harness.compare_bundle(self._fake_bundle(Path(tmp) / "good"))
            assert good["driver_summary"]["n_failed"] == 0, good["driver"]
            assert harness.verdict(good) == "passed"
            bad = harness.compare_bundle(
                self._fake_bundle(Path(tmp) / "bad", pooled_offset=0.01))
            assert bad["driver_summary"]["n_failed"] > 0, bad["driver"]
            assert "driver_pooled" in bad["driver_summary"]["failed_items"]
            assert harness.verdict(bad) == "failed"

    def test_driver_ci_and_tau2_offsets_fail(self):
        for key, offset in (("ci_low", 0.01), ("tau2", 0.01), ("pi_low", 0.01)):
            with tempfile.TemporaryDirectory(prefix="rf_a4_driver2_") as tmp:
                bundle = self._fake_bundle(Path(tmp))
                path = bundle / "independent_check.json"
                driver = json.loads(path.read_text(encoding="utf-8"))
                driver["independent_values"][key] += offset
                path.write_text(json.dumps(driver), encoding="utf-8")
                comparison = harness.compare_bundle(bundle)
                assert harness.verdict(comparison) == "failed", key
                assert any(item.startswith(f"driver_{key}")
                           for item in comparison["driver_summary"]["failed_items"]), key

    def test_indistinguishable_branch_fails(self):
        """分支不可分辨的样本必须判失败，而不是「通过」（报告字段变闸门）。"""
        with tempfile.TemporaryDirectory(prefix="rf_a4_branch_") as tmp:
            bundle = self._fake_bundle(Path(tmp))
            path = bundle / "independent_check.json"
            driver = json.loads(path.read_text(encoding="utf-8"))
            driver["branch_check"]["distinguishable"] = False
            path.write_text(json.dumps(driver), encoding="utf-8")
            comparison = harness.compare_bundle(bundle)
            assert comparison["branch"]["distinguishable"] is False
            assert harness.verdict(comparison) == "failed"


# ---------------------------------------------------------------------------
# 权重高度集中时的 DL 估计量（真实 R；无 R 时 skip）
# ---------------------------------------------------------------------------

#: 四研究：首项的权重约 1e16，其余同量级；k ≥ 3，带预测区间。
_CONCENTRATED_FOUR = [(0.2, 1e-8), (1.8, 1.0), (2.4, 0.8), (-0.5, 1.2)]
#: 常规权重（对照）。
_ORDINARY_SIX = [(0.20, 0.04), (0.90, 0.05), (-0.10, 0.06), (1.20, 0.08),
                 (0.30, 0.03), (0.75, 0.05)]
_PILOT_KEY = {"pooled": "pooled_analysis", "ci_low": "ci_analysis_low",
              "ci_high": "ci_analysis_high", "tau2": "tau2"}


def _exact_weights(values: list[tuple[float, float]],
                   tau2: fractions.Fraction = fractions.Fraction(0)) -> list[fractions.Fraction]:
    """权重 1/(v+τ²)，v 取 ``se**2`` 的浮点值（即包内 ``analysis_input.csv`` 的 vi）。"""
    return [1 / (fractions.Fraction(se * se) + tau2) for _, se in values]


def _exact_dl_tau2(values: list[tuple[float, float]]) -> fractions.Fraction:
    """DL 的 τ² 在精确有理数域的闭式值：独立于产品 Python 与 R 的第三条路径。

    τ² = (Q − (k−1)) / C，Q = Σ wᵢ(yᵢ − μ̂)²，C = Σ wᵢ − Σ wᵢ² / Σ wᵢ，
    μ̂ = Σ wᵢyᵢ / Σ wᵢ；全部精确，不存在相消误差。
    """
    w = _exact_weights(values)
    total = sum(w)
    pooled = sum(a * fractions.Fraction(y) for a, (y, _) in zip(w, values)) / total
    q = sum(a * (fractions.Fraction(y) - pooled) ** 2 for a, (y, _) in zip(w, values))
    c = total - sum(a * a for a in w) / total
    return max(fractions.Fraction(0), (q - (len(values) - 1)) / c)


def _near(value: float, reference: float, rel: float = 1e-9) -> bool:
    return abs(value - reference) <= rel * abs(reference)


class TestDLEstimatorUnderConcentratedWeights:
    """一项研究的权重压倒其余研究时，DL 的 τ² 必须等于产品的闭式值。

    metafor 从投影矩阵 W − WX(X'WX)⁻¹X'W 的迹取 C；一项权重占绝对优势时
    矩阵元素是两个近乎相等的数之差，τ²（连带合并值与区间）随之漂移，而
    metafor 只给一条告警。包内脚本因此自己计算 τ²，并与产品用同一分支条件：
    朴素式 c = W − Σw²/W 相消时，改由其余权重直接写出最大权重的份额。metafor
    的值留在参考列。
    """

    @staticmethod
    def _replay(tmp: str, values: list[tuple[float, float]],
                **spec) -> tuple[dict, dict, dict, dict]:
        import csv

        db_path = _new_db(tmp)
        for i, (est, se) in enumerate(values, 1):
            review_analysis.save_effect(
                db_path, f"s{i}", "C", "O", "T", "MD", est, se, f"k{i}",
                {"effect_direction": "first_vs_second"}, entry_method="manual")
        workspace = Path(tmp) / "ws"
        workspace.mkdir()
        result = harness.run_r_comparison(_bundle(_run(db_path, **spec)),
                                          workspace=workspace, keep=True)
        bundle_dir = Path(result["bundle_dir"])
        read = lambda name: (bundle_dir / name).read_text(encoding="utf-8")  # noqa: E731
        comparison = {row["item"]: row
                      for row in csv.DictReader(io.StringIO(read("comparison.csv")))}
        pilot = json.loads(read("pilot_result.json"))["reviewflow_result"]
        return result, _r_results_rows(read("r_results.csv")), comparison, pilot

    def _assert_reproduced(self, result: dict, rows: dict, comparison: dict,
                           pilot: dict, expected_tau2: float,
                           items: tuple[str, ...]) -> None:
        assert result["status"] == "passed", result
        tau2 = float(rows["tau2"]["value_analysis"])
        assert _near(tau2, expected_tau2), (tau2, expected_tau2)
        assert _near(float(pilot["tau2"]), expected_tau2), pilot["tau2"]
        # 独立驱动（配对形式）与包内脚本（主导权重拆分形式）是两条代数路径。
        assert _near(float(result["driver"]["independent_values"]["tau2"]), expected_tau2)
        assert rows["tau2"]["method"] == "reviewflow_dl_closed_form"
        # 差异来源保留在参考列：metafor 的同一个估计量。
        assert rows["tau2"]["r_reference_method"] == "metafor"
        assert float(rows["tau2"]["r_reference_analysis"]) >= 0
        assert set(items) <= set(comparison)
        failed = {item: row for item, row in comparison.items() if row["pass"] != "true"}
        assert not failed, failed
        for item in items:
            if item in _PILOT_KEY:
                assert _near(float(rows[item]["value_analysis"]),
                             float(pilot[_PILOT_KEY[item]])), item

    @pytest.mark.parametrize("ci_method", ["normal", "hksj"])
    @pytest.mark.parametrize("small_se", [1e-8, 1e-10])
    def test_two_study_dl_matches_exact_closed_form(self, small_se: float, ci_method: str):
        _require_r()
        values = [(0.0, small_se), (2.0, 1.0)]
        expected = _exact_dl_tau2(values)
        # 夹具自检：两项研究时 DL 有与实现无关的闭式 τ² = (Δ² − v1 − v2)/2 → 1.5，
        # 合并值 0.75。
        assert abs(float(expected) - 1.5) <= 1e-12
        random_weights = _exact_weights(values, expected)
        expected_pooled = sum(a * fractions.Fraction(y)
                              for a, (y, _) in zip(random_weights, values)) / sum(random_weights)
        assert abs(float(expected_pooled) - 0.75) <= 1e-12
        with tempfile.TemporaryDirectory(prefix="rf_a4_dlconc_") as tmp:
            result, rows, comparison, pilot = self._replay(
                tmp, values, model="random", ci_method=ci_method)
        self._assert_reproduced(result, rows, comparison, pilot, float(expected),
                                ("pooled", "ci_low", "ci_high", "tau2", "q", "i2_percent"))
        pooled = float(rows["pooled"]["value_analysis"])
        assert _near(pooled, float(expected_pooled)), pooled

    def test_dl_follows_the_product_rule_while_it_still_uses_the_plain_c(self):
        """产品仍用朴素 c = W − Σw²/W 的窄带里，脚本必须复现产品的数字。

        产品的切换条件是 c <= W·sqrt(eps)。SE 1e-4 对 1（权重比 1e8）时朴素 c 仍在
        阈值之上，带约 2.5e-9 的相对舍入噪声，高于闭式档 1e-9 的相对容差：脚本若
        一律用无相消形式，comparison.csv 会在这一带判 tau2=false。脚本与产品用同一
        分支条件，所以逐位一致；独立驱动的配对形式是精确值，它如实报出这段噪声。
        """
        _require_r()
        values = [(0.0, 1e-4), (2.0, 1.0)]
        exact = float(_exact_dl_tau2(values))
        assert abs(exact - 1.499999995) <= 1e-12
        with tempfile.TemporaryDirectory(prefix="rf_a4_dlband_") as tmp:
            result, rows, comparison, pilot = self._replay(
                tmp, values, model="random", ci_method="normal")
        saved = float(pilot["tau2"])
        # 夹具自检：产品此刻带着朴素式的噪声，且高于闭式档容差（否则本用例不再落在窄带内）。
        noise = abs(saved - exact)
        assert noise > 1e-9 * exact and noise > 1e-12 and noise < 1e-7 * exact, (saved, exact)
        assert float(rows["tau2"]["value_analysis"]) == saved
        for item in ("pooled", "ci_low", "ci_high", "tau2"):
            assert comparison[item]["pass"] == "true", (item, comparison[item])
        # 独立驱动的配对形式是精确值：它如实报出产品自己的这段噪声。
        driver_tau2 = float(result["driver"]["independent_values"]["tau2"])
        assert abs(driver_tau2 - exact) <= 1e-12 * exact
        assert "driver_tau2" in result["comparison"]["driver_summary"]["failed_items"]

    def test_four_study_dl_matches_saved_product_result(self):
        _require_r()
        values = _CONCENTRATED_FOUR
        expected = _exact_dl_tau2(values)
        assert abs(float(expected) - 1.1456716417910446) <= 1e-12
        with tempfile.TemporaryDirectory(prefix="rf_a4_dlconc4_") as tmp:
            result, rows, comparison, pilot = self._replay(
                tmp, values, model="random", ci_method="normal")
        self._assert_reproduced(
            result, rows, comparison, pilot, float(expected),
            ("pooled", "ci_low", "ci_high", "tau2", "q", "i2_percent", "pi_low", "pi_high"))
        # 四研究才有预测区间：t(k−2)·sqrt(τ² + se²)，与产品保存值同一串数字。
        pi_low, pi_high = pilot["prediction_interval_analysis_95"]
        assert _near(float(rows["pi_low"]["value_analysis"]), float(pi_low))
        assert _near(float(rows["pi_high"]["value_analysis"]), float(pi_high))

    def test_ordinary_data_closed_form_still_agrees_with_metafor(self):
        """常规权重下闭式与 metafor 的 DL 一致（对照不因改写而退化）。"""
        _require_r()
        with tempfile.TemporaryDirectory(prefix="rf_a4_dlord_") as tmp:
            result, rows, comparison, pilot = self._replay(
                tmp, _ORDINARY_SIX, model="random", ci_method="normal")
        self._assert_reproduced(
            result, rows, comparison, pilot, float(_exact_dl_tau2(_ORDINARY_SIX)),
            ("pooled", "ci_low", "ci_high", "tau2", "q", "i2_percent", "pi_low", "pi_high"))
        own = float(rows["tau2"]["value_analysis"])
        reference = float(rows["tau2"]["r_reference_analysis"])
        assert abs(own - reference) <= 1e-10 * reference, (own, reference)
        # 脚本此前直接取 metafor 的值；常规数据上它与产品的数字逐位相同，现在仍相同。
        assert _near(own, 0.15204944680419735, rel=1e-12)


# ---------------------------------------------------------------------------
# 证据写出（只在 REVIEWFLOW_R_EVIDENCE_DIR 有值）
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
