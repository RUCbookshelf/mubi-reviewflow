"""A4 对照台的 Python 侧比较器（纯函数，无 I/O）。

输入永远是「导出的包文件」与「独立 R 环境写出的结果文件」的**文本内容**：
不连数据库、不读产品实例、不依赖 ``analysis_runs``。这样对照可以在一台只
有导出 ZIP 的机器上复跑。

两个层次：

1. ``compare_results(...)``：逐项比较 R 脚本自算的 ReviewFlow 口径结果
   （``r_results.csv``）与保存运行里的试算结果（``pilot_result.json``）；
2. ``compare_rebuild(...)``：逐行比较 ``rebuild_comparison.csv`` 里的
   ``yi_rebuilt/vi_rebuilt`` 与 ``analysis_input.csv`` 的 ``yi/vi``。

门槛按 DESIGN §4.4.2 分档：闭式量（固定/DL 权重和、HKSJ、重建效应）用
1e-12 绝对或 1e-9 相对；含优化器或含 τ² 的量（PM/REML 的 pooled/τ²/区间/
预测区间）用 1e-6~1e-5 相对，并在行里写明 ``tolerance_profile`` 与理由。
任何放宽都返回在 ``notes`` 里，不静默。

纯函数：行结构是稳定的字符串/浮点字典，方便写 JSON 证据与断言。
"""

from __future__ import annotations

import csv
import io
import json
import math

__all__ = [
    "TOLERANCE_PROFILES",
    "compare_branch",
    "compare_hksj_crosscheck",
    "compare_results",
    "compare_rebuild",
    "compare_rows",
    "read_csv_rows",
    "read_json",
    "normalise_r_results",
    "summarise",
]

#: 容差档。``abs`` 与 ``rel`` 都是「任一满足即通过」（与包内 comparison.csv
#: 同口径）：接近 0 的量用绝对差，远离 0 的量用相对差。
TOLERANCE_PROFILES: dict[str, dict] = {
    "closed_form": {
        "abs": 1e-12, "rel": 1e-9,
        "reason": "Same weighted sum written in a different order; float64 noise only.",
    },
    "closed_form_heterogeneity": {
        "abs": 1e-12, "rel": 1e-9,
        "reason": "Fixed inverse-variance Q and its I-squared transform are closed form.",
    },
    "hksj": {
        "abs": 1e-12, "rel": 1e-8,
        "reason": "One scaling formula; metafor rma(test='adhoc') agrees digit for digit.",
    },
    "estimator_root": {
        "abs": 1e-9, "rel": 1e-5,
        "reason": "Paule-Mandel/REML tau-squared comes from a different optimiser; the "
                  "point estimate and its interval inherit that root difference. "
                  "Relaxed from the design's 1e-6 for intervals because the interval "
                  "contains tau-squared: measured worst case among promoted profiles is "
                  "1.54e-6 (pm-normal ci_low). The 1.96-versus-qnorm(0.975) branch would "
                  "move ci_low by 4.8e-5 or more in these cases, i.e. above this band, "
                  "and compare_branch() pins that choice explicitly per case.",
    },
    "prediction_interval": {
        "abs": 1e-6, "rel": 1e-6,
        "reason": "t(k-2) spread carries tau-squared and the standard error actually used.",
    },
    "rebuild_effect": {
        "abs": 1e-12, "rel": 1e-9,
        "reason": "Same formula from the same arm-level fields; SMD must pick the J "
                  "declared in estimator_metadata.",
    },
}

#: ``r_results.csv`` 里的 item -> 容差档（默认等于 ``closed_form``）。
_ITEM_PROFILES = {
    "pooled": "closed_form",
    "ci_low": "closed_form",
    "ci_high": "closed_form",
    "se": "closed_form",
    "tau2": "closed_form_heterogeneity",
    "q": "closed_form_heterogeneity",
    "q_df": "closed_form_heterogeneity",
    "q_p": "closed_form_heterogeneity",
    "i2_percent": "closed_form_heterogeneity",
    "pi_low": "prediction_interval",
    "pi_high": "prediction_interval",
    "n_studies": "closed_form_heterogeneity",
}

_ESTIMATOR_MODELS = frozenset({"random_pm", "random_reml"})
_CI_HKSJ = "hksj"


def read_csv_rows(text: str) -> list[dict[str, str]]:
    """按 UTF-8 文本读 CSV（容忍 BOM），空文件返回空表。"""
    if not text or not text.strip():
        return []
    return list(csv.DictReader(io.StringIO(text.lstrip("\ufeff"))))


def read_json(text: str) -> dict:
    return json.loads(text.lstrip("\ufeff"))


def _float(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = float(text)
    except ValueError:
        return None
    return parsed if math.isfinite(parsed) else None


def _diff_row(item: str, python_value: float | None, r_value: float | None,
              profile: str, method_note: str) -> dict:
    tolerance = TOLERANCE_PROFILES[profile]
    abs_diff = rel_diff = None
    passed = None
    status = "compared"
    if python_value is None or r_value is None:
        status = "not_comparable"
        if python_value is None and r_value is None:
            status = "not_applicable"
            passed = True
        elif r_value is None:
            # R 侧为空（如 fixed 模型的 tau2）与试算为空是同一语义。
            passed = python_value is None
        else:
            passed = False
    else:
        abs_diff = abs(r_value - python_value)
        rel_diff = abs_diff if python_value == 0 else abs_diff / abs(python_value)
        passed = abs_diff <= tolerance["abs"] or rel_diff <= tolerance["rel"]
    return {
        "item": item,
        "python_value": python_value,
        "r_value": r_value,
        "abs_diff": abs_diff,
        "rel_diff": rel_diff,
        "tolerance_profile": profile,
        "tolerance_abs": tolerance["abs"],
        "tolerance_rel": tolerance["rel"],
        "pass": passed,
        "status": status,
        "method_note": method_note,
    }


def normalise_r_results(text: str) -> dict[str, dict]:
    """``r_results.csv`` -> ``{item: {"analysis": float|None, "display": float|None,
    "method": str, "reference": float|None}}``。

    ``r_results.csv`` 由包内模板写出（列：item, value_analysis, value_display,
    method, r_reference_analysis, ...）；这里只读，不重排。
    """
    result: dict[str, dict] = {}
    for row in read_csv_rows(text):
        item = (row.get("item") or "").strip()
        if not item:
            continue
        result[item] = {
            "analysis": _float(row.get("value_analysis")),
            "display": _float(row.get("value_display")),
            "method": (row.get("method") or "").strip(),
            "reference": _float(row.get("r_reference_analysis")),
            "reference_method": (row.get("r_reference_method") or "").strip(),
        }
    return result


def _profile_for(item: str, model: str, ci_method: str) -> str:
    estimator = model in _ESTIMATOR_MODELS
    if item in {"pooled", "ci_low", "ci_high"}:
        # PM/REML point estimates and their intervals contain tau-squared, so
        # they inherit the optimiser-root tolerance even when the interval rule
        # is HKSJ. HKSJ's own scaling is checked separately against metafor's
        # adhoc test (see compare_driver.R: metafor.hksj_se).
        if estimator:
            return "estimator_root"
        return "hksj" if ci_method == _CI_HKSJ else "closed_form"
    if item in {"tau2"}:
        return "estimator_root" if estimator else "closed_form_heterogeneity"
    if item in {"pi_low", "pi_high"}:
        return "estimator_root" if estimator else "prediction_interval"
    return _ITEM_PROFILES.get(item, "closed_form")


def compare_results(pilot_result: dict, r_results_text: str,
                    *, model: str, ci_method: str) -> list[dict]:
    """逐项比较保存运行的试算结果与 R 自算的 ReviewFlow 口径结果。

    ``pilot_result`` 是 ``pilot_result.json`` 解析后的字典；缺失
    ``reviewflow_result`` 时返回一行 ``pilot_result_unavailable``。
    """
    saved = pilot_result.get("reviewflow_result") if isinstance(pilot_result, dict) else None
    if not isinstance(saved, dict):
        return [{
            "item": "pilot_result_unavailable", "python_value": None, "r_value": None,
            "abs_diff": None, "rel_diff": None, "tolerance_profile": "none",
            "tolerance_abs": None, "tolerance_rel": None, "pass": False,
            "status": "not_comparable",
            "method_note": "pilot_result.json has no reviewflow_result object",
        }]
    r_values = normalise_r_results(r_results_text)
    rows = []
    mapping = (
        ("pooled", saved.get("pooled_analysis")),
        ("ci_low", saved.get("ci_analysis_low")),
        ("ci_high", saved.get("ci_analysis_high")),
        ("tau2", saved.get("tau2")),
        ("q", saved.get("q")),
        ("q_df", saved.get("q_df")),
        ("q_p", saved.get("q_p")),
        ("i2_percent", saved.get("i2_percent")),
    )
    for item, python_value in mapping:
        r_row = r_values.get(item)
        r_value = r_row["analysis"] if r_row else None
        method = r_row["method"] if r_row else "missing_in_r_results"
        if item == "tau2" and model == "fixed":
            # A fixed-effect model has no between-study variance; the R script
            # writes 0 while the saved result stores None. Same meaning.
            rows.append({
                "item": "tau2", "python_value": None, "r_value": r_value,
                "abs_diff": None, "rel_diff": None,
                "tolerance_profile": "closed_form_heterogeneity",
                "tolerance_abs": None, "tolerance_rel": None, "pass": True,
                "status": "not_applicable",
                "method_note": "fixed-effect model does not estimate tau-squared",
            })
            continue
        rows.append(_diff_row(item, _float(python_value), r_value,
                              _profile_for(item, model, ci_method), method))
    saved_pi = saved.get("prediction_interval_analysis_95")
    if isinstance(saved_pi, list) and len(saved_pi) == 2:
        for item, python_value in (("pi_low", saved_pi[0]), ("pi_high", saved_pi[1])):
            r_row = r_values.get(item)
            rows.append(_diff_row(item, _float(python_value),
                                  r_row["analysis"] if r_row else None,
                                  "prediction_interval",
                                  r_row["method"] if r_row else "missing_in_r_results"))
    saved_n = saved.get("n_studies")
    r_row = r_values.get("n_studies")
    rows.append(_diff_row("n_studies", _float(saved_n),
                          r_row["analysis"] if r_row else None,
                          "closed_form_heterogeneity",
                          r_row["method"] if r_row else "missing_in_r_results"))
    return rows


def compare_rebuild(rebuild_text: str, analysis_text: str) -> list[dict]:
    """逐行比较 ``rebuild_comparison.csv`` 的重建值与 ``analysis_input.csv``。

    只比较 ``status == "rebuilt"`` 的行；其余行保留为不可重建证据（不判通过）。
    """
    rebuild_rows = read_csv_rows(rebuild_text)
    analysis_rows = read_csv_rows(analysis_text)
    by_id: dict[str, dict[str, str]] = {}
    order: list[str] = []
    for row in analysis_rows:
        key = (row.get("result_id") or "").strip()
        if key:
            by_id[key] = row
            order.append(key)
    rows = []
    for index, row in enumerate(rebuild_rows):
        result_id = (row.get("result_id") or "").strip()
        status = (row.get("status") or "").strip()
        source = by_id.get(result_id)
        if source is None and index < len(order):
            source = by_id.get(order[index])
        if status != "rebuilt":
            rows.append({
                "item": f"rebuild:{result_id or index}", "python_value": None,
                "r_value": None, "abs_diff": None, "rel_diff": None,
                "tolerance_profile": "rebuild_effect", "tolerance_abs": None,
                "tolerance_rel": None, "pass": None, "status": status or "not_rebuilt",
                "method_note": (row.get("note") or "").strip(),
            })
            continue
        yi_rebuilt = _float(row.get("yi_rebuilt"))
        vi_rebuilt = _float(row.get("vi_rebuilt"))
        yi_input = _float((source or {}).get("yi"))
        vi_input = _float((source or {}).get("vi"))
        rows.append(_diff_row(f"rebuild_yi:{result_id}", yi_input, yi_rebuilt,
                              "rebuild_effect", (row.get("note") or "").strip()))
        rows.append(_diff_row(f"rebuild_vi:{result_id}", vi_input, vi_rebuilt,
                              "rebuild_effect", (row.get("note") or "").strip()))
    return rows


def compare_hksj_crosscheck(driver: dict, *, model: str = "random") -> list[dict]:
    """HKSJ：比较独立公式得到的 se 与 metafor ``rma(test="adhoc")`` 的 se。

    ``compare_results`` 比较的是「R 自算 vs 保存试算」；这一项额外确认 R 侧
    的 HKSJ 缩放与 metafor 的 adhoc 实现一致（DESIGN §4.4.1 第 c 项交叉核对）。
    PM/REML 的 se 里含 τ²，而 ``adhoc`` 用 metafor 自己的 τ²，所以该情形按
    估计器根差档比较；DL 情形两者应逐位相同。
    """
    values = driver.get("independent_values") or {}
    metafor = driver.get("metafor") or {}
    profile = "estimator_root" if model in _ESTIMATOR_MODELS else "hksj"
    note = ("reviewflow formula vs metafor rma(test='adhoc')"
            + (" (tau-squared from a different root)" if profile == "estimator_root" else ""))
    rows = []
    for item, independent_key, metafor_key in (
            ("hksj_se", "se", "hksj_se"),
            ("hksj_ci_low", "ci_low", "hksj_ci_low"),
            ("hksj_ci_high", "ci_high", "hksj_ci_high")):
        r_value = _float(metafor.get(metafor_key))
        independent = _float(values.get(independent_key))
        rows.append(_diff_row(item, independent, r_value, profile, note))
    return rows


def compare_branch(driver: dict) -> dict:
    """检查 1.96 与精确分位数分支在本样本上可分辨（不能靠容差掩盖）。

    ``distinguishable`` 表示两种临界值的差异乘上 SE 后大于 1e-9；若为假，
    这个样本不足以区分分支，结果必须如实标为 not_run 而不是通过。
    """
    branch = driver.get("branch_check") or {}
    gap = _float(branch.get("gap"))
    se = _float((driver.get("independent_values") or {}).get("se"))
    if gap is None or se is None:
        return {"distinguishable": False, "gap_effect": None,
                "declared": branch.get("declared")}
    return {"distinguishable": bool(branch.get("distinguishable")),
            "gap_effect": gap * abs(se),
            "declared": branch.get("declared"),
            "uses_196": bool(branch.get("uses_196"))}


def compare_rows(rows: list[dict]) -> dict:
    """把逐项结果压成可写进证据的摘要（总数、失败项、最大差）。"""
    return summarise(rows)


def summarise(rows: list[dict]) -> dict:
    compared = [row for row in rows if row.get("status") == "compared"]
    failed = [row for row in compared if row.get("pass") is False]
    not_comparable = [row for row in rows
                      if row.get("status") not in {"compared", "not_applicable"}]
    max_abs = max((row["abs_diff"] for row in compared
                   if row.get("abs_diff") is not None), default=None)
    max_rel = max((row["rel_diff"] for row in compared
                   if row.get("rel_diff") is not None), default=None)
    return {
        "n_rows": len(rows),
        "n_compared": len(compared),
        "n_failed": len(failed),
        "n_not_comparable": len(not_comparable),
        "max_abs_diff": max_abs,
        "max_rel_diff": max_rel,
        "passed": not failed,
        "failed_items": [row["item"] for row in failed],
        "not_comparable_items": [row["item"] for row in not_comparable],
    }
