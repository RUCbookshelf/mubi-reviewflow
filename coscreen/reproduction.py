"""保存运行 -> 复算交接（评估、支持等级、脚本与包内文件生成）。

纯函数模块：不读磁盘、不连数据库、不做 I/O。输入永远是
``load_analysis_run`` 返回的 run 字典（``run_id/created_at/specification/
input_snapshot/result/software_version``），输出是等级判定、R 起始脚本与
包内各文件字节。API 层（``custom_backend/reproduction_api.py``）只负责鉴权
与序列化。

设计依据：``06-analysis-r-handoff-plan.md`` A1/A2 与侦察 DESIGN §4。
首期只覆盖普通独立效应合并（``legacy_inverse_variance_v1``）的
SMD/MD/OR/RR；其余模型族（GLS、多层 REML、RoB v2 排除敏感性）只给
``data_only`` 的数据与参数。

硬约束（不可在生成阶段回查当前库）：

- 只信 ``analysis_runs`` 的三份 JSON；不按当前 ``review_effects`` 补历史；
- 脚本里没有自由文本插值，模板只替换枚举字面量；
- ``specification.json`` 只放冻结内容（无时间戳），SHA-256 与
  ``generated_at`` 只进 ``manifest.json`` / ``README.md``；
- 可复现声明只能来自 ``VERIFIED_PROFILES``（本阶段为空表，A4 后人工晋升）。
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
from pathlib import Path

from coscreen.measure_registry import MEASURE_REGISTRY
from coscreen.pool_compatibility import NON_DIRECTIONAL_MEASURES as _NON_DIRECTIONAL

__all__ = [
    "SCRIPT_VERSION",
    "SCRIPT_TEMPLATES",
    "TEMPLATE_VERSION_BY_ALGORITHM",
    "PHASE1_ALGORITHM",
    "PHASE1_MEASURES",
    "PHASE1_MODELS",
    "PHASE1_CI_METHODS",
    "VERIFIED_PROFILES",
    "MAX_EFFECTS",
    "SUPPORT_LEVELS",
    "ReproductionError",
    "ReproductionUnavailable",
    "ReproductionScopeMismatch",
    "ReproductionTooLarge",
    "ReproductionLanguageUnsupported",
    "assess_run",
    "support_level",
    "build_plan",
    "build_bundle",
    "run_shape",
]

#: 模板版本即包合同版本；改脚本必须新增版本键，旧运行继续用旧模板。
SCRIPT_VERSION = "reviewflow.reproduction.r.v2"
TEMPLATE_VERSION_BY_ALGORITHM = {"legacy_inverse_variance_v1": SCRIPT_VERSION}

PHASE1_ALGORITHM = "legacy_inverse_variance_v1"
PHASE1_MEASURES = frozenset({"SMD", "MD", "OR", "RR"})
PHASE1_MODELS = frozenset({"fixed", "random", "random_pm", "random_reml"})
PHASE1_CI_METHODS = frozenset({"normal", "hksj"})

#: 已验证 profile 注册表。每个条目的前 7 项是**匹配键**，后 5 项是引用信息：
#:
#:   (algorithm_version, measure, model, ci_method, script_version,
#:    zero_cell_correction, smd_j,
#:    r_version, metafor_version, tolerance_profile, evidence_ref,
#:    max_relative_difference)
#:
#: 键的粒度必须**不粗于**证据的形状（主控 D2-24）：
#:
#: - ``zero_cell_correction`` ∈ {``"none"``, ``"0.5"``, ``"n/a"``, ``"mixed"``}：
#:   二分类效应是「不带零格校正」还是「0.5 连续性校正（add=0.5, to=only0）」；
#:   ``"n/a"`` 用于连续效应；混合口径的键永远不匹配（如实回落 ``r_starter``）。
#: - ``smd_j`` ∈ {``"exact_gamma_ratio"``, ``"approximate_1_minus_3_over_4df_minus_1"``,
#:   ``"reported_g_no_recorrection"``, ``"none"``, ``"n/a"``, ``"mixed"``}：
#:   SMD 的小样本修正公式；非 SMD 一律 ``"n/a"``。
#:
#: 每条只引用**同形状**的证据文件（``build/tests/fixtures/irl2/r-evidence/``），
#: 由 ``test_profile_promotion_is_shape_complete`` 逐条校验。本表**不自动扫描
#: 证据目录**：晋升是人工复核后的代码 review 事件。
_R_EVIDENCE = "build/tests/fixtures/irl2/r-evidence/"
_R_VERSION = "4.6.1"
_METAFOR_VERSION = "5.0.1"

_SHAPE_NA = "n/a"
_SHAPE_NONE = "none"
_SHAPE_HALF = "0.5"

VERIFIED_PROFILES: tuple[tuple[str, ...], ...] = (
    (PHASE1_ALGORITHM, "MD", "fixed", "normal", SCRIPT_VERSION,
     _SHAPE_NA, _SHAPE_NA, _R_VERSION,
     _METAFOR_VERSION, "closed_form", _R_EVIDENCE + "fixed-normal.json",
     "2.070455658813546e-16"),
    (PHASE1_ALGORITHM, "MD", "random", "normal", SCRIPT_VERSION,
     _SHAPE_NA, _SHAPE_NA, _R_VERSION,
     _METAFOR_VERSION, "closed_form", _R_EVIDENCE + "dl-normal.json",
     "1.3553038121063604e-14"),
    (PHASE1_ALGORITHM, "MD", "random_pm", "normal", SCRIPT_VERSION,
     _SHAPE_NA, _SHAPE_NA, _R_VERSION,
     _METAFOR_VERSION, "estimator_root", _R_EVIDENCE + "pm-normal.json",
     "1.5388910934191034e-06"),
    (PHASE1_ALGORITHM, "MD", "random_reml", "normal", SCRIPT_VERSION,
     _SHAPE_NA, _SHAPE_NA, _R_VERSION,
     _METAFOR_VERSION, "estimator_root", _R_EVIDENCE + "reml-normal.json",
     "1.775300704595013e-08"),
    (PHASE1_ALGORITHM, "MD", "random", "hksj", SCRIPT_VERSION,
     _SHAPE_NA, _SHAPE_NA, _R_VERSION,
     _METAFOR_VERSION, "hksj", _R_EVIDENCE + "dl-hksj.json",
     "1.3553038121063604e-14"),
    (PHASE1_ALGORITHM, "MD", "random_pm", "hksj", SCRIPT_VERSION,
     _SHAPE_NA, _SHAPE_NA, _R_VERSION,
     _METAFOR_VERSION, "estimator_root", _R_EVIDENCE + "pm-hksj.json",
     "1.2116744598887023e-06"),
    (PHASE1_ALGORITHM, "MD", "random_reml", "hksj", SCRIPT_VERSION,
     _SHAPE_NA, _SHAPE_NA, _R_VERSION,
     _METAFOR_VERSION, "estimator_root", _R_EVIDENCE + "reml-hksj.json",
     "1.4108691001668623e-08"),
    # SMD 的精确 Γ 比 J 与近似 J 是两个形状，各用自己的证据晋升（D2-24）。
    (PHASE1_ALGORITHM, "SMD", "random_reml", "normal", SCRIPT_VERSION,
     _SHAPE_NA, "exact_gamma_ratio", _R_VERSION,
     _METAFOR_VERSION, "estimator_root", _R_EVIDENCE + "smd-exact-reml.json",
     "3.8231825170708616e-16"),
    (PHASE1_ALGORITHM, "SMD", "random_reml", "normal", SCRIPT_VERSION,
     _SHAPE_NA, "approximate_1_minus_3_over_4df_minus_1", _R_VERSION,
     _METAFOR_VERSION, "estimator_root", _R_EVIDENCE + "smd-approx-reml.json",
     "1.911559527203456e-16"),
    # 二分类：0.5 零格校正（add=0.5, to=only0）与「无校正且无零格」分开。
    (PHASE1_ALGORITHM, "OR", "random", "hksj", SCRIPT_VERSION,
     _SHAPE_HALF, _SHAPE_NA, _R_VERSION,
     _METAFOR_VERSION, "hksj", _R_EVIDENCE + "or-zero-cell-dl-hksj.json",
     "2.7037617196781995e-16"),
    (PHASE1_ALGORITHM, "OR", "random_pm", "normal", SCRIPT_VERSION,
     _SHAPE_HALF, _SHAPE_NA, _R_VERSION,
     _METAFOR_VERSION, "estimator_root", _R_EVIDENCE + "or-zero-cell-pm-normal.json",
     "2.7037617196781995e-16"),
    (PHASE1_ALGORITHM, "OR", "random", "hksj", SCRIPT_VERSION,
     _SHAPE_NONE, _SHAPE_NA, _R_VERSION,
     _METAFOR_VERSION, "hksj", _R_EVIDENCE + "or-no-zero-cell-dl-hksj.json",
     "1.196405620673129e-16"),
    (PHASE1_ALGORITHM, "RR", "random_reml", "normal", SCRIPT_VERSION,
     _SHAPE_HALF, _SHAPE_NA, _R_VERSION,
     _METAFOR_VERSION, "estimator_root", _R_EVIDENCE + "rr-zero-cell-reml-normal.json",
     "1.67984611310037e-12"),
    (PHASE1_ALGORITHM, "RR", "random_reml", "normal", SCRIPT_VERSION,
     _SHAPE_NONE, _SHAPE_NA, _R_VERSION,
     _METAFOR_VERSION, "estimator_root", _R_EVIDENCE + "rr-no-zero-cell-reml-normal.json",
     "8.02470100994861e-16"),
)

#: 效应重建公式注册表（``rebuild_effects.R`` 的逐条口径）。
#: 键是稳定的公式 id；值为该公式对 ``source_inputs.csv`` 字段的要求与 R 侧实现。
#: 只有登记在 ``VERIFIED_REBUILD_FORMULAS`` 里的公式才会生成重建脚本，且只有
#: 通过独立 R 对照（见 ``build/tests/fixtures/irl2/r-evidence/``）后才可登记。
REBUILD_FORMULAS: dict[str, dict] = {
    "binary_or_iv": {"measure": "OR", "kind": "binary", "correction": "none"},
    "binary_rr_iv": {"measure": "RR", "kind": "binary", "correction": "none"},
    "binary_or_add_half": {"measure": "OR", "kind": "binary", "correction": "0.5"},
    "binary_rr_add_half": {"measure": "RR", "kind": "binary", "correction": "0.5"},
    "md_summary_arms": {"measure": "MD", "kind": "summary", "correction": "none"},
    "smd_exact_j_ls2": {"measure": "SMD", "kind": "summary",
                        "small_sample_correction": "exact_gamma_ratio",
                        "variance_method": "metafor_vtype_LS2"},
    "smd_approx_j_ls2": {"measure": "SMD", "kind": "summary",
                         "small_sample_correction":
                             "approximate_1_minus_3_over_4df_minus_1",
                         "variance_method": "LS2_formula_with_approximate_J"},
}

#: 已独立对照通过的重建公式 id（每个都能追到
#: ``build/tests/fixtures/irl2/r-evidence/`` 里的重建摘要）。
#:
#: - ``binary_or_iv`` / ``binary_rr_iv``：``escalc(add=0, to="none")`` 与
#:   ``binary_effect`` 逐位一致（or-no-zero-cell-dl-hksj、
#:   rr-no-zero-cell-reml-normal；T2-X3 补的独立对照）。
#: - ``binary_or_add_half`` / ``binary_rr_add_half``：``escalc(add=0.5,to="only0")``
#:   与 ``zero_cell_effects`` 逐位一致（or-zero-cell-*、rr-zero-cell-*）。
#: - ``md_summary_arms``：``escalc(measure="MD")``（md-summary-arms-reml）。
#: - ``smd_exact_j_ls2``：``escalc(measure="SMD", vtype="LS2")``（smd-exact-reml）。
#: - ``smd_approx_j_ls2``：手写近似 J + LS2 方差（smd-approx-reml）。
VERIFIED_REBUILD_FORMULAS: tuple[str, ...] = (
    "binary_or_iv",
    "binary_rr_iv",
    "binary_or_add_half",
    "binary_rr_add_half",
    "md_summary_arms",
    "smd_exact_j_ls2",
    "smd_approx_j_ls2",
)

#: 输入侧包体保护上限（与 DESIGN §4.2.3 一致）。
MAX_EFFECTS = 2000

SUPPORT_LEVELS = ("reproducible_pilot", "r_starter", "data_only", "unavailable")

_RATIOS = frozenset({"RR", "OR", "HR", "RATE_RATIO"})
_SNAPSHOT_FIELDS = ("specification", "input_snapshot", "result")
_REQUIRED_SPEC_KEYS = ("comparison", "outcome", "timepoint", "measure", "model", "ci_method")
_REQUIRED_EFFECT_KEYS = ("result_id", "study_id", "measure", "estimate", "se", "source_key")

_FAMILY_BY_SCOPE = {
    "fixed_gls_with_supplied_total_covariance": "dependent_gls",
    "three_level_random_intercept_meta_regression": "multilevel_reml",
}

_FILE_ROLES = {
    "analysis_input.csv": "data",
    "source_inputs.csv": "data",
    "data_dictionary.csv": "dictionary",
    "selection.csv": "selection",
    "model_inputs.json": "data",
    "run_complex_analysis.R": "script",
    "specification.json": "specification",
    "pilot_result.json": "result",
    "run_analysis.R": "script",
    "rebuild_effects.R": "script",
}


class ReproductionError(Exception):
    """复算生成的基础错误（API 层转结构化信封）。"""

    code = "analysis_reproduction_error"
    status = 400

    def __init__(self, message: str, params: dict | None = None) -> None:
        super().__init__(message)
        self.params = params or {}


class ReproductionUnavailable(ReproductionError):
    """specification/input_snapshot 不可解析：不生成脚本或包。"""

    code = "analysis_run_input_unreadable"
    status = 409


class ReproductionScopeMismatch(ReproductionError):
    """运行归属与任务不一致（不静默取其一）。"""

    code = "analysis_run_scope_mismatch"
    status = 409


class ReproductionTooLarge(ReproductionError):
    code = "analysis_reproduction_too_large"
    status = 413

    def __init__(self, message: str, limit_bytes: int | None = None,
                 total_bytes: int | None = None,
                 limit_effects: int | None = None,
                 total_effects: int | None = None) -> None:
        params: dict = {}
        if limit_bytes is not None:
            params.update({"limit_bytes": limit_bytes, "total_bytes": total_bytes})
        if limit_effects is not None:
            params.update({"limit_effects": limit_effects,
                           "total_effects": total_effects})
        super().__init__(message, params)


class ReproductionLanguageUnsupported(ReproductionError):
    code = "analysis_reproduction_language_unsupported"
    status = 400

    def __init__(self, language: str) -> None:
        super().__init__(f"unsupported reproduction language: {language}",
                         {"language": language})


# ---------------------------------------------------------------------------
# 摘要与格式
# ---------------------------------------------------------------------------

def _canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True)


#: 提示性附加字段：保存端（D1-67②）**明确排除**在哈希体之外。复算端必须用
#: 同一键集合，否则每个新运行都会被判 ``digest_mismatch``（INT-A 联验发现）。
_DIGEST_EXCLUDED_KEYS = frozenset({"data_sha256", "selection_gaps", "issues", "source_catalog_revision"})


def snapshot_digest(snapshot: dict) -> str:
    """按保存时同一口径重算 ``data_sha256``。

    口径与 ``coscreen.analysis_storage.create_synthesis_run`` 完全一致：去掉
    ``data_sha256`` 与两个提示性键（``selection_gaps`` / ``issues``，D1-67②）
    后再 canonical dumps。只去 ``data_sha256`` 会把**每个**新运行判成
    ``digest_mismatch`` 并降级为 ``r_starter``——任务 2 的 `data_sha256` 口径
    由任务 1 保存端定义，联验（D2-29）时按保存端口径对齐。
    """
    body = {key: value for key, value in snapshot.items()
            if key not in _DIGEST_EXCLUDED_KEYS}
    return hashlib.sha256(_canonical_json(body).encode("utf-8")).hexdigest()


def _fmt(value: object) -> str:
    """CSV 数值：最短往返表示；空值写空串；``-0.0`` 规范化为 ``0``。"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if number == 0:
        return "0"
    return repr(number)


def _text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return _canonical_json(value)
    return str(value)


def _csv_bytes(header: tuple[str, ...], rows: list[list[object]]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow([_text(cell) for cell in row])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def _json_bytes(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                       indent=2) + "\n").encode("utf-8")


# ---------------------------------------------------------------------------
# A1：输入状态 / 摘要 / 方向 / 版本
# ---------------------------------------------------------------------------

def _unreadable_fields(run: dict) -> list[str]:
    message = run.get("load_error")
    if not isinstance(message, str) or "unparsable JSON in: " not in message:
        return []
    raw = message.split("unparsable JSON in: ", 1)[1].strip()
    wanted = {field.strip() for field in raw.split(",")}
    return [field for field in _SNAPSHOT_FIELDS if field in wanted]


def _effects(snapshot: object) -> list[dict]:
    if not isinstance(snapshot, dict):
        return []
    effects = snapshot.get("effects")
    if not isinstance(effects, list):
        return []
    return [row for row in effects if isinstance(row, dict)]


def _key_text(value: object) -> str:
    """行键的文本形式：快照里 ``result_id`` 是整数，CSV 里一律按字符串落地。"""
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, (int, str)):
        return str(value).strip()
    return ""


def _effect_scalars_ok(row: dict) -> bool:
    if not all(_key_text(row.get(key))
               for key in ("result_id", "study_id", "source_key")):
        return False
    if not isinstance(row.get("measure"), str) or not row["measure"].strip():
        return False
    return _effect_scalar_values(row) is not None


def _unreadable_effect_ids(effects: list[dict], measure: str | None) -> list[str]:
    """``estimate/se`` 不足以落到分析尺度的行键（供 409 的 ``unreadable_effects``）。

    与 ``assess_run`` 的 ``partial`` 不同，这里只收「数值本身不可用」的行：
    ``estimate``/``se`` 非数、非有限、``se<=0``，或比值类度量在 log 尺度上
    ``estimate<=0``（``math.log`` 会直接抛错）。键缺行另按 ``missing`` 处理，
    两件事的对外语义不同。
    """
    unreadable = []
    for row in effects:
        values = _effect_scalar_values(row)
        if values is None or (measure in _RATIOS and values[0] <= 0):
            identity = _key_text(row.get("result_id")) or _key_text(row.get("source_key"))
            unreadable.append(identity or "unknown")
    return unreadable


def _direction_confirmed(effects: list[dict], measure: str) -> bool:
    """方向已确认 = 非方向性指标，或每行都显式 ``first_vs_second``。"""
    if measure in _NON_DIRECTIONAL:
        return True
    for row in effects:
        data = row.get("input_data")
        if not isinstance(data, dict) or data.get("effect_direction") != "first_vs_second":
            return False
    return True


def _version_exact(effects: list[dict]) -> bool:
    return all(row.get("effect_version_id") not in (None, "")
               and row.get("revision") not in (None, "")
               for row in effects)


def assess_run(run: dict) -> dict:
    """判定一个保存运行的输入完整度、摘要状态、方向与版本精度。

    纯函数；只读 run 字典，返回稳定的判定字典（供支持等级与响应复用）。
    """
    unreadable = _unreadable_fields(run)
    specification = run.get("specification")
    snapshot = run.get("input_snapshot")
    result = run.get("result")

    assessment: dict = {
        "run_id": run.get("run_id"),
        "created_at": run.get("created_at"),
        "software_version": run.get("software_version"),
        "unreadable": list(unreadable),
        "input_status": "corrupt",
        "digest_status": "unavailable",
        "pilot_result_status": "unreadable" if "result" in unreadable else "ok",
        "version_exact": False,
        "direction_confirmed": False,
        "model_family": "unknown",
        "algorithm_version": None,
        "analysis_type": None,
        "model_scope": None,
        "measure": None,
        "model": None,
        "ci_method": None,
        "n_effects": 0,
        "n_studies": 0,
        "snapshot_hash": None,
    }
    if "specification" in unreadable or "input_snapshot" in unreadable:
        return assessment

    if not isinstance(specification, dict) or not isinstance(snapshot, dict):
        assessment["unreadable"] = ["specification" if not isinstance(specification, dict)
                                    else "input_snapshot"]
        return assessment

    analysis_type = specification.get("analysis_type")
    model_scope = specification.get("model_scope")
    algorithm = specification.get("algorithm_version")
    measure = specification.get("measure")
    model = specification.get("model")
    ci_method = specification.get("ci_method")

    if analysis_type == "rob_v2_exclusion_sensitivity":
        family = "rob_v2_exclusion_sensitivity"
    elif model_scope in _FAMILY_BY_SCOPE:
        family = _FAMILY_BY_SCOPE[model_scope]
    elif algorithm == PHASE1_ALGORITHM:
        family = "inverse_variance"
    else:
        family = "other"

    effects = _effects(snapshot)
    n_effects = snapshot.get("n_effects")
    digest = snapshot.get("data_sha256")
    digest_status = "unavailable"
    if isinstance(digest, str) and digest:
        digest_status = "verified" if digest == snapshot_digest(snapshot) else "mismatch"
    elif "data_sha256" in snapshot or isinstance(digest, str):
        digest_status = "absent"
    else:
        digest_status = "absent"

    version_exact = _version_exact(effects) if effects else False
    direction_confirmed = _direction_confirmed(effects, measure) if effects else False

    if not effects or n_effects != len(effects):
        input_status = "missing"
    elif not all(_effect_scalars_ok(row) for row in effects):
        input_status = "partial"
    elif not all(specification.get(key) for key in _REQUIRED_SPEC_KEYS):
        input_status = "partial"
    elif not isinstance(result, dict) or "pooled_analysis" not in result or \
            "ci_analysis_low" not in result or "ci_analysis_high" not in result:
        input_status = "partial"
    elif digest_status != "verified":
        input_status = "partial"
    elif not version_exact:
        input_status = "partial"
    elif not isinstance(snapshot.get("source_articles"), dict) or \
            not snapshot.get("method_sources") or "coding_freeze" not in snapshot:
        input_status = "partial"
    else:
        input_status = "complete"

    assessment.update({
        "input_status": input_status,
        "digest_status": digest_status,
        "version_exact": version_exact,
        "direction_confirmed": direction_confirmed,
        "model_family": family,
        "algorithm_version": algorithm,
        "analysis_type": analysis_type,
        "model_scope": model_scope,
        "measure": measure,
        "model": model,
        "ci_method": ci_method,
        "n_effects": len(effects),
        "n_studies": len({row.get("study_id") for row in effects}),
        "snapshot_hash": digest if isinstance(digest, str) else None,
    })
    return assessment


def _shape_zero_cell(effects: list[dict], measure: str | None) -> str:
    """零格口径形状：``none`` / ``0.5`` / ``n/a``；行间不一致时 ``mixed``。

    只有二分类比值量（OR/RR）才有零格问题；连续量一律 ``n/a``。**声明了 0.5
    的运行只认 0.5 的证据**（保守方向：不会把「带零格校正」的运行按「无校正」
    证据晋升）。缺 ``input_data`` 的旧行无法判定，按 ``unknown``（不匹配任何
    晋升键，回落 ``r_starter``）。
    """
    if measure not in {"OR", "RR"}:
        return "n/a"
    labels: set[str] = set()
    for row in effects:
        data = row.get("input_data")
        if not isinstance(data, dict):
            return "unknown"
        correction = _nested_input(data, "correction")
        if correction is None or (isinstance(correction, str) and not correction.strip()):
            labels.add("none")
        else:
            labels.add(str(correction).strip())
    if len(labels) != 1:
        return "mixed"
    label = labels.pop()
    return label if label in {_SHAPE_NONE, _SHAPE_HALF} else label


def _shape_smd_j(effects: list[dict], measure: str | None) -> str:
    """SMD 小样本修正形状（读 ``estimator_metadata.small_sample_correction``）。

    非 SMD 一律 ``n/a``；行间不一致或元数据缺失时 ``mixed`` / ``unknown``，
    两者都不匹配任何晋升键。
    """
    if measure != "SMD":
        return "n/a"
    labels: set[str] = set()
    for row in effects:
        data = _input_data(row)
        metadata = data.get("estimator_metadata")
        if not isinstance(metadata, dict):
            return "unknown"
        label = metadata.get("small_sample_correction")
        if not isinstance(label, str) or not label.strip():
            return "unknown"
        labels.add(label.strip())
    return labels.pop() if len(labels) == 1 else "mixed"


def _profile_shape(assessment: dict, effects: list[dict]) -> tuple[str, str]:
    measure = assessment.get("measure")
    return (_shape_zero_cell(effects, measure), _shape_smd_j(effects, measure))


def run_shape(run: dict) -> dict:
    """运行的**证据形状**：``{"zero_cell_correction": ..., "smd_j": ...}``。

    晋升键必须不粗于证据形状（D2-24）；证据生成工具与晋升校验都读这里，
    避免两边各写一份判定。
    """
    assessment = assess_run(run)
    zero, smd = _profile_shape(assessment, _effects(run.get("input_snapshot")))
    return {"zero_cell_correction": zero, "smd_j": smd}


def _profile_entry(assessment: dict, effects: list[dict]) -> tuple[str, ...] | None:
    """返回匹配的已验证 profile 条目（含证据引用与容差档），无则 ``None``。

    匹配键是前 7 项：算法、度量、模型、区间、脚本版本、零格口径、SMD 的 J
    形状（D2-24）。缺任一形状（``unknown``/``mixed``）的运行**不晋升**。
    """
    if not VERIFIED_PROFILES:
        return None
    key = (assessment.get("algorithm_version"), assessment.get("measure"),
           assessment.get("model"), assessment.get("ci_method"), SCRIPT_VERSION,
           *_profile_shape(assessment, effects))
    for candidate in VERIFIED_PROFILES:
        if tuple(candidate[:7]) == key:
            return candidate
    return None


def _profile_matches(assessment: dict, effects: list[dict]) -> bool:
    return _profile_entry(assessment, effects) is not None


def _reason(code: str, detail: str) -> dict:
    return {"code": code, "detail": detail}


def support_level(run: dict, assessment: dict | None = None) -> tuple[str, list[dict]]:
    """四档支持等级 + 可读理由（对外稳定码）。"""
    assessment = assessment or assess_run(run)
    reasons: list[dict] = []
    effects = _effects(run.get("input_snapshot"))

    if assessment["unreadable"]:
        labels = ", ".join(assessment["unreadable"])
        reasons.append(_reason("input_unreadable",
                               f"Stored JSON cannot be parsed: {labels}."))
        return "unavailable", reasons

    family = assessment["model_family"]
    measure = assessment["measure"]
    model = assessment["model"]
    ci_method = assessment["ci_method"]
    if assessment["input_status"] == "missing":
        reasons.append(_reason("effects_missing",
                               "The saved run has no usable effect rows."))
    if family != "inverse_variance":
        reasons.append(_reason("model_out_of_phase1",
                               "This model family is exported as data and settings only."))
    elif measure not in PHASE1_MEASURES:
        reasons.append(_reason("measure_out_of_phase1",
                               f"Measure {measure!r} is outside the first-phase set "
                               "(SMD, MD, OR, RR)."))
    elif model not in PHASE1_MODELS or ci_method not in PHASE1_CI_METHODS:
        reasons.append(_reason("model_out_of_phase1",
                               "The saved model/interval combination is outside the "
                               "first-phase set."))

    if family != "inverse_variance" or measure not in PHASE1_MEASURES or \
            assessment["input_status"] == "missing":
        return "data_only", reasons

    if assessment["input_status"] == "partial":
        reasons.append(_reason("input_partial",
                               "The saved inputs are usable but incomplete or carry a "
                               "digest that does not match."))
    if assessment["digest_status"] == "absent":
        reasons.append(_reason("digest_absent",
                               "This legacy run has no data_sha256 digest."))
    elif assessment["digest_status"] == "mismatch":
        reasons.append(_reason("digest_mismatch",
                               "The stored snapshot does not match its data_sha256."))
    elif assessment["digest_status"] == "verified":
        reasons.append(_reason("digest_verified", "Snapshot digest matches."))
    if not assessment["version_exact"]:
        reasons.append(_reason("version_inexact",
                               "The run predates exact effect versions "
                               "(effect_version_id/revision missing)."))
    if not assessment["direction_confirmed"]:
        reasons.append(_reason("direction_unverified",
                               "Effect direction is not confirmed for every effect."))
    if assessment["pilot_result_status"] != "ok":
        reasons.append(_reason("pilot_result_unreadable",
                               "The saved result JSON is unreadable; comparison output is "
                               "unavailable."))

    verified = _profile_matches(assessment, effects)
    if verified:
        reasons.append(_reason("profile_verified",
                               "This profile has an independent R comparison record."))
    else:
        reasons.append(_reason("profile_not_verified",
                               "No independent R comparison record exists for this "
                               "profile yet."))

    if (assessment["input_status"] == "complete" and verified
            and assessment["digest_status"] == "verified"
            and assessment["direction_confirmed"]
            and assessment["version_exact"]
            and assessment["model"] in PHASE1_MODELS
            and assessment["ci_method"] in PHASE1_CI_METHODS):
        return "reproducible_pilot", reasons
    return "r_starter", reasons


# ---------------------------------------------------------------------------
# A2：包内文件
# ---------------------------------------------------------------------------

def _analysis_scale(measure: str) -> str:
    entry = MEASURE_REGISTRY.get(measure)
    return entry["scale"] if entry else "natural"


def _se_scale(measure: str) -> str:
    return "log" if measure in _RATIOS else "natural"


def _analysis_effect(row: dict, measure: str) -> float:
    estimate = float(row["estimate"])
    return math.log(estimate) if measure in _RATIOS else estimate


def _effect_scalar_values(row: dict) -> tuple[float, float] | None:
    """把一行的 ``estimate/se`` 解析成有限浮点；不可读返回 ``None``。

    ``assess_run`` 与包体渲染共用这一入口：判定为 ``partial`` 的行若仍被渲染，
    会在 CSV/脚本里生成 ``nan``/``inf`` 或直接抛类型错误（复算端点 500）。
    """
    try:
        estimate = float(row.get("estimate"))
        se = float(row.get("se"))
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(estimate) and math.isfinite(se)) or se <= 0:
        return None
    return estimate, se


def _input_data(row: dict) -> dict:
    data = row.get("input_data")
    return data if isinstance(data, dict) else {}


_INPUT_FIELDS = {
    "events_t": "events_t", "total_t": "total_t", "events_c": "events_c",
    "total_c": "total_c", "n_t": "n_t", "mean_t": "mean_t", "sd_t": "sd_t",
    "n_c": "n_c", "mean_c": "mean_c", "sd_c": "sd_c", "r": "r", "n": "n",
    "hr": "hr", "estimate_reported": "estimate_reported", "ci_low": "ci_low",
    "ci_high": "ci_high", "confidence_level": "confidence_level",
    "ci_method": "ci_method", "ci_scale": "ci_scale", "p": "p",
    "events_rate_t": "events_rate_t", "time_t": "time_t",
    "events_rate_c": "events_rate_c", "time_c": "time_c",
    "correction": "correction",
}

#: 提取模板把字段放在 ``input_data["values"]``；零格计算器放在
#: ``input_data["original_counts"]``。两处都要看，否则模板行与零格行会被
#: 误判成 ``no_raw_inputs``（重建脚本就不会生成）。
_NESTED_INPUT_KEYS = ("values", "original_counts")


def _nested_input(data: dict, key: str) -> object:
    """按顶层 → 嵌套(``values``/``original_counts``) → ``estimated_summary_arms`` 取值。"""
    if key in data:
        return data.get(key)
    for nested_key in _NESTED_INPUT_KEYS:
        nested = data.get(nested_key)
        if isinstance(nested, dict) and key in nested:
            return nested.get(key)
    arms = data.get("estimated_summary_arms")
    if isinstance(arms, dict) and key in arms:
        return arms.get(key)
    return None


def _field_present(value: object) -> bool:
    return value is not None and not (isinstance(value, str) and not value.strip())


def _source_values(row: dict) -> dict:
    data = _input_data(row)
    return {column: _nested_input(data, key) for column, key in _INPUT_FIELDS.items()}


def _source_status(row: dict) -> str:
    data = _input_data(row)
    values = _source_values(row)
    arms = data.get("estimated_summary_arms")
    arms = arms if isinstance(arms, dict) else {}
    binary = all(_field_present(values[key]) for key in
                 ("events_t", "total_t", "events_c", "total_c"))
    continuous = all(_field_present(values[key]) for key in
                     ("n_t", "mean_t", "sd_t", "n_c", "mean_c", "sd_c"))
    if not continuous and all(_field_present(arms.get(key)) for key in
                              ("n_t", "mean_t", "sd_t", "n_c", "mean_c", "sd_c")):
        continuous = True
    reported = any(_field_present(data.get(key)) for key in
                   ("estimate_reported", "ci_low", "ci_high", "p", "hr", "r"))
    if binary:
        return "arm_counts_present"
    if continuous:
        return "summary_arms_present"
    if reported:
        return "reported_effect_only"
    return "no_raw_inputs"


def _source_row(run_id: str, row: dict) -> list[object]:
    data = _input_data(row)
    metadata = data.get("estimator_metadata")
    metadata = metadata if isinstance(metadata, dict) else {}
    values = _source_values(row)
    status = _source_status(row)
    arms = data.get("estimated_summary_arms")
    consumed = set(_INPUT_FIELDS.values()) | {"estimator_metadata", "effect_direction",
                                              "estimated_summary", "estimated_summary_arms"}
    extra = {key: value for key, value in data.items() if key not in consumed}
    return [
        run_id, row.get("result_id"), row.get("study_id"), row.get("source_key"),
        row.get("entry_method") or "", data.get("template_id") or "", status,
        _fmt(values["events_t"]), _fmt(values["total_t"]), _fmt(values["events_c"]),
        _fmt(values["total_c"]), _fmt(values["n_t"]), _fmt(values["mean_t"]),
        _fmt(values["sd_t"]), _fmt(values["n_c"]), _fmt(values["mean_c"]),
        _fmt(values["sd_c"]), _fmt(values["r"]), _fmt(values["n"]),
        _fmt(values["hr"]), _fmt(values["estimate_reported"]), _fmt(values["ci_low"]),
        _fmt(values["ci_high"]), _fmt(values["confidence_level"]),
        _fmt(values["ci_method"]), _fmt(values["ci_scale"]), _fmt(values["p"]),
        _fmt(values["events_rate_t"]), _fmt(values["time_t"]),
        _fmt(values["events_rate_c"]), _fmt(values["time_c"]),
        _fmt(values["correction"]), _fmt(metadata.get("standardizer")),
        _fmt(metadata.get("small_sample_correction")),
        _fmt(metadata.get("variance_method")), _fmt(data.get("effect_direction")),
        _fmt(row.get("source_locator")),
        _canonical_json(metadata) if metadata else "",
        "true" if data.get("estimated_summary") or arms else "",
        _canonical_json(extra) if extra else "",
    ]


_SOURCE_HEADER = (
    "run_id", "result_id", "study_id", "source_key", "entry_method", "template_id",
    "input_status", "events_t", "total_t", "events_c", "total_c", "n_t", "mean_t",
    "sd_t", "n_c", "mean_c", "sd_c", "r", "n", "hr", "estimate_reported", "ci_low",
    "ci_high", "confidence_level", "ci_method", "ci_scale", "p", "events_rate_t",
    "time_t", "events_rate_c", "time_c", "correction", "standardizer",
    "bias_correction", "variance_method", "effect_direction", "source_locator",
    "estimator_metadata_json", "estimated_summary", "extra_input_json",
)

_DATA_DICTIONARY = (
    ("csv", "run_id", "string", "", "", "run input_snapshot", "none",
     "Saved analysis run key; never a display label."),
    ("csv", "result_id", "string", "", "", "run input_snapshot", "none",
     "Kept as text so leading zeros and long integers survive."),
    ("csv", "study_id", "string", "", "", "run input_snapshot", "none", "Study key."),
    ("csv", "source_key", "string", "", "", "run input_snapshot", "none", "Report key."),
    ("csv", "effect_version_id", "string", "", "", "run input_snapshot", "none",
     "Exact effect version; empty on legacy runs."),
    ("csv", "effect_revision", "string", "", "", "run input_snapshot", "none",
     "Exact effect revision; empty on legacy runs."),
    ("csv", "comparison", "string", "", "first vs second", "run specification", "none",
     "Stratum label as stored."),
    ("csv", "outcome", "string", "", "", "run specification", "none", "Stratum label."),
    ("csv", "timepoint", "string", "", "", "run specification", "none", "Stratum label."),
    ("csv", "measure", "string", "", "", "run specification", "none", "Measure code."),
    ("csv", "analysis_scale", "string", "", "", "measure registry", "none",
     "Scale the model works on: log or natural."),
    ("csv", "estimate_stored", "number", "", "", "run input_snapshot", "none",
     "Estimate as stored: natural scale for ratios, log scale for LOG_* codes."),
    ("csv", "se_stored", "number", "", "", "run input_snapshot", "none",
     "Standard error as stored."),
    ("csv", "se_scale", "string", "", "", "measure registry", "none",
     "Declares the scale of se_stored: log for ratios."),
    ("csv", "yi", "number", "", "", "run input_snapshot", "log",
     "Modelling-scale effect; ln(estimate_stored) for ratios."),
    ("csv", "vi", "number", "", "", "run input_snapshot", "se squared",
     "Sampling variance on the modelling scale."),
    ("csv", "sei", "number", "", "", "run input_snapshot", "none",
     "Redundant standard error for checking."),
    ("csv", "entry_method", "string", "", "", "run input_snapshot", "none",
     "Extraction path; decides whether effects can be rebuilt."),
    ("csv", "effect_direction", "string", "", "first vs second", "run input_snapshot",
     "none", "Empty means direction was never confirmed."),
    ("csv", "source_locator", "string", "", "", "run input_snapshot", "none",
     "Where the value came from."),
    ("csv", "data_sha256", "string", "", "", "run input_snapshot", "none",
     "Snapshot digest, repeated on every row for offline checking."),
    ("source_inputs.csv", "input_status", "string", "", "",
     "effect input_data", "none", "arm_counts_present / summary_arms_present / "
     "reported_effect_only / no_raw_inputs."),
    ("source_inputs.csv", "estimated_summary", "boolean", "", "",
     "effect input_data", "none", "true means means/SDs were reconstructed and are "
     "not observed values."),
    ("source_inputs.csv", "extra_input_json", "json", "", "", "effect input_data",
     "none", "Remaining input keys, verbatim, so nothing is dropped."),
)

#: ``source_inputs.csv`` 的逐列说明（除上面已列出的三列外全部覆盖）。
#: 40 列全部有字典行，避免「字典只解释 3 列」的合同偏差。
_SOURCE_COLUMN_NOTES = {
    "run_id": "Saved analysis run key.",
    "result_id": "Effect key as text; joins to analysis_input.csv.",
    "study_id": "Study key as stored in the run snapshot.",
    "source_key": "Report key as stored in the run snapshot.",
    "entry_method": "Extraction path that produced the effect.",
    "template_id": "Extraction template id when the row came from a template.",
    "events_t": "Treatment arm event count (binary measures).",
    "total_t": "Treatment arm total (binary measures).",
    "events_c": "Control arm event count (binary measures).",
    "total_c": "Control arm total (binary measures).",
    "n_t": "Treatment arm sample size (continuous measures).",
    "mean_t": "Treatment arm mean; reconstructed values are flagged in "
              "estimated_summary.",
    "sd_t": "Treatment arm standard deviation.",
    "n_c": "Control arm sample size.",
    "mean_c": "Control arm mean.",
    "sd_c": "Control arm standard deviation.",
    "r": "Correlation coefficient (correlation inputs).",
    "n": "Sample size for the correlation input.",
    "hr": "Hazard ratio as reported.",
    "estimate_reported": "Effect exactly as reported by the source.",
    "ci_low": "Reported confidence interval lower bound.",
    "ci_high": "Reported confidence interval upper bound.",
    "confidence_level": "Level of the reported interval.",
    "ci_method": "Interval method declared with the reported CI.",
    "ci_scale": "Scale of the reported interval: natural or log.",
    "p": "Reported p-value.",
    "events_rate_t": "Treatment events for rate measures.",
    "time_t": "Treatment person-time for rate measures.",
    "events_rate_c": "Control events for rate measures.",
    "time_c": "Control person-time for rate measures.",
    "correction": "Continuity correction actually used (0.5) or none.",
    "standardizer": "SMD standardiser declared in estimator metadata.",
    "bias_correction": "Small-sample correction declared in estimator metadata.",
    "variance_method": "Variance formula declared in estimator metadata.",
    "effect_direction": "Direction of the effect; empty means never confirmed.",
    "source_locator": "Where in the report the value came from.",
    "estimator_metadata_json": "Full estimator metadata, canonical JSON.",
}

_DATA_DICTIONARY = _DATA_DICTIONARY + tuple(
    ("source_inputs.csv", column, "string", "", "", "run input_snapshot", "none", note)
    for column, note in _SOURCE_COLUMN_NOTES.items()
)


def _analysis_rows(run_id: str, effects: list[dict], measure: str,
                   snapshot_hash: str) -> list[list[object]]:
    rows = []
    for row in effects:
        rows.append([
            run_id, row.get("result_id"), row.get("study_id"), row.get("source_key"),
            row.get("effect_version_id") or "", row.get("revision") or "",
            row.get("comparison") or "", row.get("outcome") or "",
            row.get("timepoint") or "", row.get("measure") or "",
            _analysis_scale(measure), _fmt(row.get("estimate")), _fmt(row.get("se")),
            _se_scale(measure), _fmt(_analysis_effect(row, measure)),
            _fmt(float(row["se"]) ** 2), _fmt(row.get("se")),
            row.get("entry_method") or "", _input_data(row).get("effect_direction") or "",
            row.get("source_locator") or "", snapshot_hash,
        ])
    return rows


_ANALYSIS_HEADER = (
    "run_id", "result_id", "study_id", "source_key", "effect_version_id",
    "effect_revision", "comparison", "outcome", "timepoint", "measure",
    "analysis_scale", "estimate_stored", "se_stored", "se_scale", "yi", "vi", "sei",
    "entry_method", "effect_direction", "source_locator", "data_sha256",
)


def _selection_rows(run_id: str, effects: list[dict]) -> list[list[object]]:
    rows = []
    for row in effects:
        rows.append([
            run_id, row.get("result_id"), row.get("study_id"), row.get("source_key"),
            row.get("effect_version_id") or "", row.get("revision") or "",
            row.get("comparison") or "", row.get("outcome") or "",
            row.get("timepoint") or "", row.get("measure") or "",
            "selected", "", "not_recorded_in_run_schema", "", "unknown", "unknown",
            "The run snapshot holds only selected rows; the version table's changed_at "
            "has no timezone and is not comparable to the run timestamp, so no "
            "historical alternatives are inferred.",
        ])
    return rows


_SELECTION_HEADER = (
    "run_id", "result_id", "study_id", "source_key", "effect_version_id",
    "effect_revision", "comparison", "outcome", "timepoint", "measure",
    "selection_state", "selection_reason", "selection_reason_status",
    "stratum_variants_at_run", "stratum_variants_status", "alternative_versions_known",
    "alternative_versions_note",
)


def _smd_correction_label(effects: list[dict]) -> str:
    labels = set()
    for row in effects:
        metadata = _input_data(row).get("estimator_metadata")
        if isinstance(metadata, dict):
            labels.add(str(metadata.get("small_sample_correction") or "unknown"))
    if not labels:
        return "not_applicable"
    return " | ".join(sorted(labels))


def _zero_cell_policy(effects: list[dict]) -> str:
    corrections = {str(_input_data(row).get("correction")) for row in effects}
    corrections.discard("None")
    if "0.5" in corrections:
        return "0.5 continuity correction where a cell was zero (add=0.5, to=only0)"
    return "none (no correction in this run)"


def _tau2_estimator(model: str | None) -> str:
    """τ² 估计器标签。复杂模型（GLS/多层）的 spec 没有 ``model`` 键。

    ``data_only`` 档必须稳定交付数据与参数，不得因缺键 500；未知/缺失一律
    ``not_applicable``，与 DESIGN §4.2.4 的“复杂模型只导出数据与设置”一致。
    """
    return {"fixed": "none", "random": "DL", "random_pm": "PM",
            "random_reml": "REML"}.get(model, "not_applicable")


def _model_label(model: str | None) -> str:
    return {"fixed": "FE", "random": "DL", "random_pm": "PM",
            "random_reml": "REML"}.get(model, "not_applicable")


#: 复核状态值（与 ``coscreen.analysis_storage._run_review_status`` 同口径）。
_REVIEW_STATUSES = ("current", "requires_review")


def review_fields(run: dict) -> dict:
    """运行的复核状态附加字段（D2-29，只读附加，不影响支持等级判定）。

    ``load_analysis_run`` 已把 ``review_status`` / ``review_reason`` /
    ``review_marked_at`` 附在运行上；旧运行缺这些键时按「无待复核」给
    ``current``。读复核状态表出错时它给 ``current`` + ``review_status_unknown``
    ——「未知」不能当成「确认有效」：这里如实改标 ``unknown`` 并保留该标记。
    """
    if run.get("review_status_unknown"):
        return {"review_status": "unknown",
                "review_reason": None,
                "review_marked_at": None,
                "review_status_unknown": True}
    status = run.get("review_status") or "current"
    return {"review_status": status,
            "review_reason": run.get("review_reason") or None,
            "review_marked_at": run.get("review_marked_at") or None}


def review_pending_text(fields: dict) -> str:
    """README / specification 用的「输入待复核」说明；无标记时返回空串。"""
    status = fields.get("review_status")
    if status == "requires_review":
        reason = fields.get("review_reason") or ""
        detail = f" Reason: {reason}." if reason else ""
        return ("The saved analysis inputs are pending review: the study graph "
                "changed after this run was saved." + detail)
    if status == "unknown":
        return ("The review status of this saved run could not be read "
                "(unknown, not confirmed current).")
    return ""


def _review_block(run: dict) -> dict:
    """包内/预览共用的复核状态块（附加字段，不影响支持等级判定）。"""
    fields = review_fields(run)
    block = dict(fields)
    block["input_pending_review"] = fields["review_status"] in {
        "requires_review", "unknown"}
    block["note"] = review_pending_text(fields)
    return block


def _specification(assessment: dict, run: dict, effects: list[dict]) -> dict:
    """冻结的包内规格。只放与模型无关的冻结内容。

    包内**不出现任何任务级标识**（主控 D2-27）：``run`` 只有随机 ``run_id``、
    保存时间/软件版本与内容哈希 ``snapshot_hash``，足以把包对应到具体运行。
    ``project_id`` 与派生值一律不进包；任务归属校验在服务端用存储里的原值完成
    （见 ``build_plan`` 的 ``ReproductionScopeMismatch`` 分支），不落进任何导出文件。
    """
    specification = run["specification"]
    snapshot = run["input_snapshot"]
    measure = assessment["measure"]
    model = assessment["model"]
    ci_method = assessment["ci_method"]
    family = _FAMILY_BY_SCOPE.get(specification.get("model_scope"))
    complex_methods = {
        "dependent_gls": {
            "pooling": "fixed_generalized_least_squares",
            "tau2_estimator": None,
            "covariance": "saved_total_working_covariance",
        },
        "multilevel_reml": {
            "pooling": "three_level_random_intercept_meta_regression",
            "tau2_estimator": "restricted_maximum_likelihood",
            "variance_components": ["study", "effect_within_study"],
        },
    }
    return {
        "schema": "reviewflow.reproduction.specification/1",
        "language": "r",
        "run": {
            "run_id": run.get("run_id"),
            "created_at": run.get("created_at"),
            "software_version": run.get("software_version"),
            "snapshot_hash": assessment["snapshot_hash"],
            "analysis_type": specification.get("analysis_type"),
            "algorithm_version": specification.get("algorithm_version"),
            "model_scope": specification.get("model_scope"),
        },
        "design": {
            "comparison": specification.get("comparison"),
            "outcome": specification.get("outcome"),
            "timepoint": specification.get("timepoint"),
            "measure": measure,
            "model": model,
            "ci_method": ci_method,
        },
        "method": complex_methods.get(family, {
            "pooling": "inverse_variance",
            "tau2_estimator": _tau2_estimator(model),
            "tau2_detail": {
                "fixed": "not estimated",
                "random": "DerSimonian-Laird: max(0,(Q-df)/c)",
                "random_pm": "Paule-Mandel estimation equation root",
                "random_reml": "profile restricted maximum likelihood",
            }.get(model, "not estimated"),
            "i2_basis": "fixed inverse-variance Q: max(0,(Q-df)/Q)*100, 0 when Q=0",
            "ci_rule": ("hksj: se*sqrt(max(1,s2)), t(df=k-1); normal: 1.96 except "
                        "REML qnorm(0.975)"),
            "critical_value": {
                "normal_non_reml": 1.96,
                "normal_reml": 1.959963984540054,
                "hksj": "t_{0.975,k-1}",
                "prediction": "t_{0.975,k-2}",
            },
            "hksj_rule": "s2=sum(w*(y-pooled)^2)/(k-1); scale=sqrt(max(1,s2)); se*=scale",
            "hksj_r_equivalent": "metafor::rma(test='adhoc')",
            "prediction_interval_rule": ("random & k>=3: pooled +/- t(0.975,k-2)*"
                                         "sqrt(tau2+se_used^2)"),
            "display_transform": "exp" if measure in _RATIOS else "none",
            "zero_cell_policy": _zero_cell_policy(effects),
            "smd_correction": _smd_correction_label(effects) if measure == "SMD"
            else "not_applicable",
            "direction_policy": ("pooled_as_stored_first_vs_second"
                                 if assessment["direction_confirmed"]
                                 else "direction_unconfirmed_no_reorientation"),
        }),
        "inputs": {
            "n_effects": snapshot.get("n_effects"),
            "n_studies": snapshot.get("n_studies"),
            "n_clusters": snapshot.get("n_clusters"),
            "cluster_assumption": snapshot.get("cluster_assumption"),
            "effect_version_source": "review_effect_versions" if assessment["version_exact"]
            else "legacy_row",
            "digest_status": assessment["digest_status"],
        },
        "provenance": {
            "method_sources": snapshot.get("method_sources") or [],
            "method_source_refs": snapshot.get("method_source_refs") or [],
            "coding_freeze": snapshot.get("coding_freeze"),
        },
        "warnings": list(run["result"].get("warnings") or [])
        if isinstance(run.get("result"), dict) else [],
        # D2-29：输入复核状态（附加字段；不含任何任务级标识）。``review`` 是
        # 运行自身的只读属性，不影响支持等级与脚本内容。
        "review": _review_block(run),
    }


# ---------------------------------------------------------------------------
# R 模板（只替换枚举字面量）
# ---------------------------------------------------------------------------

_R_COMPLEX_STARTER = r'''#!/usr/bin/env Rscript
# Exploratory model replay using the saved design and covariance.
# Run from the extracted bundle directory: Rscript run_complex_analysis.R
m <- jsonlite::fromJSON("model_inputs.json")
d <- read.csv("analysis_input.csv", colClasses = c(result_id = "character", study_id = "character"))
idx <- match(m$design_effect_ids, d$result_id)
if (anyNA(idx) || anyDuplicated(d$result_id) ||
    !identical(m$design_effect_ids, m$covariance_effect_ids)) {
  stop("Effect identifiers do not align with the saved matrices.")
}
y <- d$yi[idx]
if (length(m$effect_estimates)) {
  fitted_idx <- match(m$design_effect_ids, m$effect_estimates$effect_id)
  if (anyNA(fitted_idx)) stop("Fitted effect estimates are incomplete.")
  y <- m$effect_estimates$estimate[fitted_idx]
}
X <- m$design_matrix
V <- m$working_covariance
if (m$model_family == "dependent_gls") {
  L <- t(chol(V))
  X_white <- forwardsolve(L, X)
  fit <- lm(forwardsolve(L, y) ~ 0 + X_white)
  model_se <- sqrt(diag(summary(fit)$cov.unscaled))
} else if (m$model_family == "multilevel_reml") {
  groups <- data.frame(study = d$study_id[idx], effect = m$design_effect_ids)
  fit <- metafor::rma.mv(y, V, mods = X, intercept = FALSE,
                        random = ~ 1 | study/effect, data = groups, method = "REML",
                        control = list(optimizer = "optim", optmethod = "L-BFGS-B", factr = 10))
  model_se <- fit$se
} else {
  stop("Unsupported model family.")
}
write.csv(data.frame(term = m$design_columns, estimate = unname(coef(fit)),
                     model_standard_error = unname(model_se)), stdout(), row.names = FALSE)
'''


_R_TEMPLATE = r'''#!/usr/bin/env Rscript
# ReviewFlow reproduction script, template __SCRIPT_VERSION__.
# ReviewFlow results are exploratory. This script recomputes the saved run from
# its frozen inputs and is a starting point for a formal analysis in R.

options(stringsAsFactors = FALSE, warn = 1)

script_version <- "__SCRIPT_VERSION__"
measure_code <- "__MEASURE__"
model_code <- "__METHOD__"
ci_mode <- "__CI_MODE__"
pi_mode <- "__PI_MODE__"
alpha <- __ALPHA__

locale_candidates <- c("en_US.UTF-8", "English_United States.utf8", "C.UTF-8", "UTF-8")
locale_ok <- FALSE
for (candidate in locale_candidates) {
  attempt <- tryCatch(Sys.setlocale("LC_CTYPE", candidate), error = function(e) "")
  if (!is.na(attempt) && nzchar(attempt) && attempt != "C") {
    locale_ok <- TRUE
    break
  }
}
if (!locale_ok) {
  warning("Could not set a UTF-8 LC_CTYPE; non-ASCII paths or fields may fail.")
}

script_dir <- local({
  args <- commandArgs(trailingOnly = FALSE)
  file_arg <- grep("^--file=", args, value = TRUE)
  if (length(file_arg) > 0) {
    return(dirname(normalizePath(sub("^--file=", "", file_arg[[1]]), mustWork = FALSE)))
  }
  normalizePath(getwd())
})

input_path <- file.path(script_dir, "analysis_input.csv")
spec_path <- file.path(script_dir, "specification.json")
pilot_path <- file.path(script_dir, "pilot_result.json")
results_path <- file.path(script_dir, "r_results.csv")
comparison_path <- file.path(script_dir, "comparison.csv")
session_path <- file.path(script_dir, "sessionInfo.txt")

stopifnot(file.exists(input_path), file.exists(spec_path))
if (!requireNamespace("metafor", quietly = TRUE)) {
  stop("metafor is required: install.packages('metafor')")
}

# specification.json is read (not eval'd) and used as a consistency check: the
# enums baked into this script must match the declared design. Unknown/missing
# fields only warn, so a bundle can still be inspected.
if (requireNamespace("jsonlite", quietly = TRUE)) {
  spec_doc <- tryCatch(jsonlite::fromJSON(spec_path, simplifyVector = TRUE),
                       error = function(e) NULL)
  if (!is.null(spec_doc) && !is.null(spec_doc$design)) {
    declared <- spec_doc$design
    # specification.json stores the ReviewFlow model family; the script carries
    # the R method code. Compare through the same mapping used to render it.
    declared_model <- switch(as.character(declared$model),
                             "fixed" = "FE", "random" = "DL", "random_pm" = "PM",
                             "random_reml" = "REML", as.character(declared$model))
    for (pair in list(list("measure", measure_code, declared$measure),
                      list("model", model_code, declared_model),
                      list("ci_method", ci_mode, declared$ci_method))) {
      field <- pair[[1]]
      expected <- pair[[2]]
      actual <- pair[[3]]
      if (!is.null(actual) && !identical(as.character(actual), expected)) {
        stop(paste("specification.json disagrees with the script on", field, ":", actual))
      }
    }
  }
}

read_char_table <- function(path) {
  if (requireNamespace("readr", quietly = TRUE)) {
    return(as.data.frame(readr::read_csv(
      path, col_types = readr::cols(.default = "c"),
      na = character(), progress = FALSE)))
  }
  utils::read.csv(path, colClasses = "character", fileEncoding = "UTF-8-BOM",
                  check.names = FALSE, na.strings = character())
}

dat <- read_char_table(input_path)
required <- c("result_id", "study_id", "source_key", "measure", "yi", "vi")
missing_columns <- setdiff(required, names(dat))
if (length(missing_columns) > 0) {
  stop(paste("analysis_input.csv is missing columns:",
             paste(missing_columns, collapse = ", ")))
}
if (nrow(dat) < 2) {
  stop("analysis_input.csv must contain at least two effects")
}
if (any(is.na(dat$result_id) | !nzchar(dat$result_id))) {
  stop("Empty result_id after reading analysis_input.csv; check locale and encoding.")
}
if (any(is.na(dat$study_id) | !nzchar(dat$study_id))) {
  stop("Empty study_id after reading analysis_input.csv; check locale and encoding.")
}
if (length(unique(dat$measure)) != 1 || unique(dat$measure) != measure_code) {
  stop("analysis_input.csv measures do not match the specification")
}

yi <- suppressWarnings(as.numeric(dat$yi))
vi <- suppressWarnings(as.numeric(dat$vi))
if (any(!is.finite(yi)) || any(!is.finite(vi)) || any(vi <= 0)) {
  stop("yi must be finite and vi must be finite and positive")
}

k <- length(yi)
df <- k - 1

fit <- if (model_code == "FE") {
  metafor::rma.uni(yi = yi, vi = vi, method = "FE")
} else if (model_code == "DL") {
  metafor::rma.uni(yi = yi, vi = vi, method = "DL")
} else if (model_code == "PM") {
  metafor::rma.uni(yi = yi, vi = vi, method = "PM")
} else if (model_code == "REML") {
  metafor::rma.uni(yi = yi, vi = vi, method = "REML",
                   control = list(threshold = 1e-12, maxiter = 1000))
} else {
  stop("unknown model code")
}

w_fixed <- 1 / vi
fixed_effect <- sum(w_fixed * yi) / sum(w_fixed)
q_value <- sum(w_fixed * (yi - fixed_effect)^2)
q_df <- df
q_p <- stats::pchisq(q_value, q_df, lower.tail = FALSE)
i2_percent <- if (q_value > 0) max(0, (q_value - q_df) / q_value) * 100 else 0

tau2 <- if (is.null(fit$tau2) || is.na(fit$tau2)) 0 else as.numeric(fit$tau2)
tau2_method <- "metafor"
if (model_code == "DL") {
  # DerSimonian-Laird as declared in specification.json and as ReviewFlow computes
  # it: c = W - sum(w^2) / W unless that difference lies within sqrt(eps) * W of
  # zero. Beyond that point subtracting nearly equal numbers dominates (and so
  # does the trace of metafor's projection matrix, whose tau2 drifts with it while
  # it only warns); the share of the largest weight, 1 - w_i / W, is then the sum
  # of the other weights over W, formed from those weights directly. metafor's own
  # estimate stays in the reference column of r_results.csv.
  w_total <- sum(w_fixed)
  c_value <- w_total - sum(w_fixed * w_fixed) / w_total
  if (!is.finite(c_value) || c_value <= w_total * sqrt(.Machine$double.eps)) {
    largest <- which.max(w_fixed)
    other <- w_fixed[-largest]
    c_value <- (w_fixed[largest] / w_total) * sum(other)
    c_value <- c_value + sum(other * (1 - other / w_total))
  }
  tau2 <- if (c_value > 0) max(0, (q_value - df) / c_value) else 0
  tau2_method <- "reviewflow_dl_closed_form"
}
if (model_code == "PM") {
  pm_equation <- function(value) {
    weights <- 1 / (vi + value)
    mean_value <- sum(weights * yi) / sum(weights)
    sum(weights * (yi - mean_value)^2) - (k - 1)
  }
  if (q_value - q_df <= 0) {
    tau2 <- 0
  } else {
    upper <- max(1e-8, as.numeric(fit$tau2), max(vi))
    guard <- 0
    while (pm_equation(upper) > 0 && guard < 200) {
      upper <- upper * 2
      guard <- guard + 1
    }
    tau2 <- stats::uniroot(pm_equation, c(0, upper), tol = 1e-12)$root
  }
  tau2_method <- "reviewflow_pm_equation"
}

w_random <- if (model_code == "FE") w_fixed else 1 / (vi + tau2)
pooled <- sum(w_random * yi) / sum(w_random)
se <- sqrt(1 / sum(w_random))
se_used <- se
critical <- if (ci_mode == "hksj") {
  stats::qt(1 - alpha / 2, df)
} else if (model_code == "REML") {
  stats::qnorm(1 - alpha / 2)
} else {
  1.96
}
ci_method_used <- if (ci_mode == "hksj") {
  "reviewflow_hksj_adhoc"
} else if (model_code == "REML") {
  "reviewflow_normal_exact"
} else {
  "reviewflow_normal_1.96"
}

hksj_scale <- NA_real_
hksj_s2 <- NA_real_
if (ci_mode == "hksj") {
  s2 <- sum(w_random * (yi - pooled)^2) / df
  hksj_s2 <- s2
  hksj_scale <- sqrt(max(1, s2))
  se_used <- se * hksj_scale
}
ci_low <- pooled - critical * se_used
ci_high <- pooled + critical * se_used

pi_low <- NA_real_
pi_high <- NA_real_
pi_method <- "none"
pi_spread <- NA_real_
if (pi_mode == "t_k_minus_2" && model_code != "FE" && k >= 3) {
  pi_critical <- stats::qt(1 - alpha / 2, k - 2)
  pi_spread <- pi_critical * sqrt(tau2 + se_used^2)
  pi_low <- pooled - pi_spread
  pi_high <- pooled + pi_spread
  pi_method <- "reviewflow_t_k_minus_2"
}

# Reference values from metafor, kept for comparison only.
ref_pooled <- as.numeric(fit$b)
ref_se <- as.numeric(fit$se)
ref_ci_low <- as.numeric(fit$ci.lb)
ref_ci_high <- as.numeric(fit$ci.ub)
ref_method <- "metafor_rma"
ref_pi_low <- NA_real_
ref_pi_high <- NA_real_
ref_pi_method <- "metafor_predict"
if (model_code != "FE" && k >= 3) {
  prediction <- tryCatch(stats::predict(fit), error = function(e) NULL)
  if (!is.null(prediction)) {
    ref_pi_low <- as.numeric(prediction$pi.lb)
    ref_pi_high <- as.numeric(prediction$pi.ub)
  }
}
if (ci_mode == "hksj") {
  fit_adhoc <- tryCatch(
    metafor::rma.uni(yi = yi, vi = vi, method = model_code, test = "adhoc"),
    error = function(e) NULL)
  if (!is.null(fit_adhoc)) {
    ref_se <- as.numeric(fit_adhoc$se)
    ref_ci_low <- as.numeric(fit_adhoc$ci.lb)
    ref_ci_high <- as.numeric(fit_adhoc$ci.ub)
    ref_method <- "metafor_rma_test_adhoc"
  }
}

# Display transform applies to the effect scale only: the pooled estimate, its
# interval and the prediction interval. Never to se/tau2/q/q_df/q_p/i2/n.
display_value <- function(value) {
  if (!is.finite(value)) {
    return(NA_real_)
  }
  if (measure_code %in% c("RR", "OR", "HR", "RATE_RATIO")) {
    return(tryCatch(exp(value), error = function(e) NA_real_))
  }
  value
}

format_number <- function(value) {
  if (is.null(value) || length(value) != 1 || is.na(value) || !is.finite(value)) {
    return("")
  }
  sprintf("%.17g", as.numeric(value))
}

# Items whose value lives on the effect scale (ratio measures are logged before
# pooling, so their display form is exp(x)). Everything else is reported as-is.
effect_scale_items <- c("pooled", "ci_low", "ci_high", "pi_low", "pi_high")
display_for <- function(item, value) {
  if (item %in% effect_scale_items) {
    return(display_value(value))
  }
  if (!is.finite(value)) {
    return(NA_real_)
  }
  value
}

rows <- list()
add_row <- function(item, value, method, ref_value, ref_method_value, notes) {
  rows[[length(rows) + 1]] <<- data.frame(
    item = item,
    value_analysis = format_number(value),
    value_display = format_number(display_for(item, value)),
    method = method,
    r_reference_analysis = format_number(ref_value),
    r_reference_display = format_number(display_for(item, ref_value)),
    r_reference_method = ref_method_value,
    notes = notes,
    stringsAsFactors = FALSE)
}
add_row("pooled", pooled, "reviewflow_inverse_variance", ref_pooled, ref_method, "")
add_row("ci_low", ci_low, ci_method_used, ref_ci_low, ref_method, "")
add_row("ci_high", ci_high, ci_method_used, ref_ci_high, ref_method, "")
add_row("se", se_used, if (ci_mode == "hksj") "reviewflow_hksj_adhoc" else "reviewflow_normal",
        ref_se, ref_method, "analysis-scale standard error actually used for the interval")
# The two HKSJ quantities that are easy to get wrong silently: the upward
# scaling (s2 > 1 only) and the fact that the prediction interval uses the
# SCALED standard error. Both are exported so an offline checker can assert
# the branch actually ran instead of coinciding with the unscaled value.
add_row("se_unscaled", se, "reviewflow_inverse_variance", NA_real_, "",
        "standard error before HKSJ scaling")
add_row("hksj_s2", hksj_s2, "reviewflow_hksj_s2", NA_real_, "",
        "s2 = sum(w*(y-pooled)^2)/(k-1); scale=sqrt(max(1,s2))")
add_row("hksj_scale", hksj_scale, "reviewflow_hksj_scale", NA_real_, "",
        "sqrt(max(1,s2)); NA when the interval rule is not HKSJ")
add_row("pi_spread", pi_spread, pi_method, NA_real_, "",
        "half-width of the prediction interval (uses se_used)")
add_row("tau2", tau2, tau2_method, as.numeric(fit$tau2), "metafor",
        "reference: metafor's own estimate; DL uses the projection-matrix trace, which drifts")
add_row("q", q_value, "reviewflow_fixed_Q", as.numeric(fit$QE), "metafor_QE", "")
add_row("q_df", q_df, "k_minus_1", as.numeric(fit$k) - 1, "k_minus_1", "")
add_row("q_p", q_p, "reviewflow_chi2_sf", as.numeric(fit$QEp), "metafor_QEp", "")
add_row("i2_percent", i2_percent, "reviewflow_fixed_Q", as.numeric(fit$I2), "metafor_I2",
        "percent, basis is the fixed inverse-variance Q")
add_row("pi_low", pi_low, pi_method, ref_pi_low, ref_pi_method, "")
add_row("pi_high", pi_high, pi_method, ref_pi_high, ref_pi_method, "")
add_row("n_studies", k, "input_rows", as.numeric(fit$k), "metafor", "")

results <- do.call(rbind, rows)
utils::write.table(results, results_path, sep = ",", row.names = FALSE,
                   quote = TRUE, fileEncoding = "UTF-8")

# comparison.csv: item-level differences against the saved ReviewFlow result.
# The tolerance for each item comes from the SAME table the Python comparator
# uses (coscreen.reproduction_compare.TOLERANCE_PROFILES): the block below is
# generated from it at render time, so a bundle cannot carry two different
# thresholds for the same item (主控 D2-26).
__TOLERANCE_BLOCK__

comparison_rows <- list()
format_tolerance <- function(value) {
  if (is.null(value) || length(value) != 1 || is.na(value)) return("")
  sprintf("%.1e", as.numeric(value))
}
add_comparison <- function(item, reviewflow, recomputed, note) {
  abs_tol <- tolerance_abs[[item]]
  rel_tol <- tolerance_rel[[item]]
  numeric_ok <- !is.null(reviewflow) && length(reviewflow) == 1 && is.finite(reviewflow) &&
    !is.null(recomputed) && length(recomputed) == 1 && is.finite(recomputed)
  abs_diff <- if (numeric_ok) abs(recomputed - reviewflow) else NA_real_
  rel_diff <- if (numeric_ok) {
    if (reviewflow == 0) abs_diff else abs_diff / abs(reviewflow)
  } else {
    NA_real_
  }
  passed <- if (!numeric_ok) NA else {
    (abs_diff <= abs_tol) || (!is.na(rel_diff) && rel_diff <= rel_tol)
  }
  comparison_rows[[length(comparison_rows) + 1]] <<- data.frame(
    item = item,
    reviewflow = format_number(reviewflow),
    r_recomputed = format_number(recomputed),
    abs_diff = format_number(abs_diff),
    rel_diff = format_number(rel_diff),
    tolerance_abs = format_tolerance(abs_tol),
    tolerance_rel = format_tolerance(rel_tol),
    tolerance_profile = item_profiles[[item]],
    pass = if (is.na(passed)) "" else if (passed) "true" else "false",
    note = note,
    stringsAsFactors = FALSE)
}

if (file.exists(pilot_path) && requireNamespace("jsonlite", quietly = TRUE)) {
  pilot <- jsonlite::fromJSON(pilot_path, simplifyVector = FALSE)
  saved <- pilot$reviewflow_result
  add_comparison("pooled", as.numeric(saved$pooled_analysis), pooled,
                 "estimator convergence differences are expected")
  add_comparison("ci_low", as.numeric(saved$ci_analysis_low), ci_low,
                 "interval rule declared in specification.json")
  add_comparison("ci_high", as.numeric(saved$ci_analysis_high), ci_high,
                 "interval rule declared in specification.json")
  saved_tau2 <- saved$tau2
  if (!is.null(saved_tau2) && length(saved_tau2) == 1 && is.finite(as.numeric(saved_tau2))) {
    add_comparison("tau2", as.numeric(saved_tau2), tau2, "tau-squared estimator")
  }
  add_comparison("q", as.numeric(saved$q), q_value, "fixed inverse-variance Q")
  add_comparison("i2_percent", as.numeric(saved$i2_percent), i2_percent,
                 "percent, fixed Q basis")
  saved_pi <- saved$prediction_interval_analysis_95
  if (!is.null(saved_pi) && length(saved_pi) == 2) {
    add_comparison("pi_low", as.numeric(saved_pi[[1]]), pi_low,
                   "t(k-2) with the used standard error")
    add_comparison("pi_high", as.numeric(saved_pi[[2]]), pi_high,
                   "t(k-2) with the used standard error")
  }
  comparison <- do.call(rbind, comparison_rows)
} else {
  comparison <- data.frame(
    item = "pilot_result_unavailable",
    reviewflow = "", r_recomputed = "", abs_diff = "", rel_diff = "",
    tolerance_abs = "", tolerance_rel = "", tolerance_profile = "", pass = "",
    note = "pilot_result.json could not be read",
    stringsAsFactors = FALSE)
}
utils::write.table(comparison, comparison_path, sep = ",", row.names = FALSE,
                   quote = TRUE, fileEncoding = "UTF-8")

digest_lines <- character(0)
digest_lines <- c(digest_lines, paste("script_version:", script_version))
digest_lines <- c(digest_lines, paste("locale:", Sys.getlocale("LC_CTYPE")))
digest_lines <- c(digest_lines, paste("R:", R.version.string))
digest_lines <- c(digest_lines, paste("metafor:", as.character(utils::packageVersion("metafor"))))
digest_lines <- c(digest_lines, capture.output(utils::sessionInfo()))
# sha256 first (DESIGN §4.3 step 6); md5 is only a fallback and the line says so.
sha256_text <- NULL
if (requireNamespace("tools", quietly = TRUE) &&
    !is.null(get0("sha256sum", envir = asNamespace("tools")))) {
  sha256_text <- tryCatch(as.character(tools::sha256sum(input_path)),
                          error = function(e) NULL)
}
if (!is.null(sha256_text) && !is.na(sha256_text) && nzchar(sha256_text)) {
  digest_lines <- c(digest_lines, paste("analysis_input.csv sha256:", sha256_text))
} else if (requireNamespace("tools", quietly = TRUE)) {
  digest_lines <- c(digest_lines, paste("analysis_input.csv md5 (sha256 unavailable):",
                                        tools::md5sum(input_path)))
} else {
  digest_lines <- c(digest_lines, "analysis_input.csv digest: unavailable")
}
writeLines(digest_lines, session_path, useBytes = TRUE)

cat("ReviewFlow reproduction finished:", results_path, "\n")
'''


SCRIPT_TEMPLATES = {SCRIPT_VERSION: _R_TEMPLATE}

# ---------------------------------------------------------------------------
# 可选 rebuild_effects.R：从 source_inputs.csv 独立重算效应后再复算
# ---------------------------------------------------------------------------
#
# 设计依据 DESIGN §4.3：只有该行的 ``input_status`` 有原始字段、且该行的公式
# 口径在 ``VERIFIED_REBUILD_FORMULAS`` 里时才生成。逐行按 ``estimator_metadata``
# 选公式（SMD 精确 J 与近似 J 必须分开），不按 measure=SMD 猜。无法重建的行
# 只写状态，绝不臆造。

REBUILD_SCRIPT_VERSION = "reviewflow.reproduction.rebuild.r.v1"


def rebuild_formula(row: dict) -> str | None:
    """返回该行可用的重建公式 id；不可重建时返回 ``None``。

    判定顺序固定：先看输入完整度（``no_raw_inputs``/``reported_effect_only``
    一律不可重建），再按 measure + 元数据匹配。SMD 必须读
    ``small_sample_correction``/``variance_method`` 才能区分精确/近似 J。
    """
    status = _source_status(row)
    if status not in {"arm_counts_present", "summary_arms_present"}:
        return None
    measure = str(row.get("measure") or "")
    data = _input_data(row)
    metadata = data.get("estimator_metadata")
    metadata = metadata if isinstance(metadata, dict) else {}
    correction = _nested_input(data, "correction")
    correction_label = str(correction).strip() if correction is not None else "none"
    if measure in {"OR", "RR"} and status == "arm_counts_present":
        formula = ("binary_" + measure.lower()
                   + ("_add_half" if correction_label == "0.5" else "_iv"))
        return formula if formula in REBUILD_FORMULAS else None
    if measure == "MD" and status == "summary_arms_present":
        return "md_summary_arms"
    if measure == "SMD" and status == "summary_arms_present":
        small = str(metadata.get("small_sample_correction") or "")
        variance = str(metadata.get("variance_method") or "")
        if small == "exact_gamma_ratio" and variance == "metafor_vtype_LS2":
            return "smd_exact_j_ls2"
        if small == "approximate_1_minus_3_over_4df_minus_1" and \
                variance == "LS2_formula_with_approximate_J":
            return "smd_approx_j_ls2"
        return None
    return None


def rebuild_rows(effects: list[dict]) -> list[dict]:
    """逐行决定重建状态（不改数据；供脚本渲染与响应说明复用）。"""
    rows = []
    for row in effects:
        formula = rebuild_formula(row)
        status = _source_status(row)
        entry_method = str(row.get("entry_method") or "")
        if formula is None:
            if status in {"no_raw_inputs", "reported_effect_only"}:
                reason = "cannot_rebuild_no_raw_inputs"
            elif entry_method.startswith("estimated_summary_arms"):
                reason = "cannot_rebuild_estimated_summary"
            elif str(row.get("measure") or "") == "SMD":
                reason = "cannot_rebuild_smd_formula_unconfirmed"
            elif entry_method in {"manual", "living_review", "ipd_two_stage", "binary arms"}:
                reason = "cannot_rebuild_source_kind"
            else:
                reason = "cannot_rebuild_formula_unconfirmed"
        else:
            reason = "rebuildable" if formula in VERIFIED_REBUILD_FORMULAS \
                else "formula_not_verified_in_this_environment"
        rows.append({
            "result_id": row.get("result_id"),
            "study_id": row.get("study_id"),
            "input_status": status,
            "entry_method": entry_method,
            "formula": formula,
            "status": reason,
        })
    return rows


def rebuild_available(effects: list[dict]) -> bool:
    """只要有一行可重建（公式已登记）就生成重建脚本。"""
    return any(row["status"] == "rebuildable" for row in rebuild_rows(effects))


_REBUILD_TEMPLATE = r'''#!/usr/bin/env Rscript
# ReviewFlow rebuild of effect sizes from extracted source fields.
# Template __REBUILD_VERSION__.
#
# This script exists only when the run carries raw extracted fields and the
# effect formula for those rows has an independent R comparison record. It
# recomputes yi/vi from source_inputs.csv, compares them with analysis_input.csv
# row by row, then re-runs the same pooled model so you can see whether the
# saved effects and the raw extraction fields agree.
#
# ReviewFlow results are exploratory. Use this as a check on the handoff data,
# not as a formal analysis.

options(stringsAsFactors = FALSE, warn = 1)

rebuild_version <- "__REBUILD_VERSION__"
measure_code <- "__MEASURE__"

locale_candidates <- c("en_US.UTF-8", "English_United States.utf8", "C.UTF-8", "UTF-8")
locale_ok <- FALSE
for (candidate in locale_candidates) {
  attempt <- tryCatch(Sys.setlocale("LC_CTYPE", candidate), error = function(e) "")
  if (!is.na(attempt) && nzchar(attempt) && attempt != "C") {
    locale_ok <- TRUE
    break
  }
}
if (!locale_ok) {
  warning("Could not set a UTF-8 LC_CTYPE; non-ASCII paths or fields may fail.")
}

script_dir <- local({
  args <- commandArgs(trailingOnly = FALSE)
  file_arg <- grep("^--file=", args, value = TRUE)
  if (length(file_arg) > 0) {
    return(dirname(normalizePath(sub("^--file=", "", file_arg[[1]]), mustWork = FALSE)))
  }
  normalizePath(getwd())
})

source_path <- file.path(script_dir, "source_inputs.csv")
input_path <- file.path(script_dir, "analysis_input.csv")
comparison_path <- file.path(script_dir, "rebuild_comparison.csv")
results_path <- file.path(script_dir, "rebuild_results.csv")
run_script_path <- file.path(script_dir, "run_analysis.R")

stopifnot(file.exists(source_path), file.exists(input_path))
if (!requireNamespace("metafor", quietly = TRUE)) {
  stop("metafor is required: install.packages('metafor')")
}

read_char_table <- function(path) {
  if (requireNamespace("readr", quietly = TRUE)) {
    return(as.data.frame(readr::read_csv(
      path, col_types = readr::cols(.default = "c"),
      na = character(), progress = FALSE)))
  }
  utils::read.csv(path, colClasses = "character", fileEncoding = "UTF-8-BOM",
                  check.names = FALSE, na.strings = character())
}

number_or_na <- function(value) {
  if (is.null(value) || length(value) != 1 || is.na(value) || !nzchar(value)) {
    return(NA_real_)
  }
  suppressWarnings(as.numeric(value))
}

format_number <- function(value) {
  if (is.null(value) || length(value) != 1 || is.na(value) || !is.finite(value)) {
    return("")
  }
  sprintf("%.17g", as.numeric(value))
}

source <- read_char_table(source_path)
input <- read_char_table(input_path)
required_source <- c("result_id", "input_status", "standardizer",
                     "bias_correction", "variance_method")
missing_source <- setdiff(required_source, names(source))
if (length(missing_source) > 0) {
  stop(paste("source_inputs.csv is missing columns:",
             paste(missing_source, collapse = ", ")))
}
if (nrow(source) != nrow(input)) {
  stop("source_inputs.csv and analysis_input.csv row counts differ")
}
if (any(source$result_id != input$result_id)) {
  stop("source_inputs.csv and analysis_input.csv result_id order differs")
}

# Row-level formula choice mirrors the generator: exact/approximate SMD must be
# distinguished by metadata, never inferred from measure=SMD.
rebuild_one <- function(index, row, measure_code) {
  status <- row$input_status
  if (is.na(status) || !(status %in% c("arm_counts_present", "summary_arms_present"))) {
    return(list(yi = NA_real_, vi = NA_real_, status = "cannot_rebuild_no_raw_inputs",
                note = paste("input_status:", status)))
  }
  if (status == "arm_counts_present") {
    ai <- number_or_na(row$events_t)
    bi <- number_or_na(row$total_t) - ai
    ci <- number_or_na(row$events_c)
    di <- number_or_na(row$total_c) - ci
    if (any(is.na(c(ai, bi, ci, di)))) {
      return(list(yi = NA_real_, vi = NA_real_, status = "cannot_rebuild_no_raw_inputs",
                  note = "arm counts incomplete"))
    }
    correction <- if (is.na(row$correction) || !nzchar(row$correction)) "none" else row$correction
    if (measure_code %in% c("OR", "RR")) {
      add <- if (identical(correction, "0.5")) 0.5 else 0
      to <- if (add > 0) "only0" else "none"
      es <- metafor::escalc(measure = measure_code, ai = ai, bi = bi, ci = ci, di = di,
                            add = add, to = to, data = data.frame(ai = ai, bi = bi,
                                                                  ci = ci, di = di))
      return(list(yi = as.numeric(es$yi), vi = as.numeric(es$vi), status = "rebuilt",
                  note = paste("escalc add=", add, " to=", to, sep = "")))
    }
    return(list(yi = NA_real_, vi = NA_real_, status = "cannot_rebuild_formula_unconfirmed",
                note = paste("binary measure not rebuildable:", measure_code)))
  }
  # summary_arms_present
  n1 <- number_or_na(row$n_t)
  m1 <- number_or_na(row$mean_t)
  s1 <- number_or_na(row$sd_t)
  n2 <- number_or_na(row$n_c)
  m2 <- number_or_na(row$mean_c)
  s2 <- number_or_na(row$sd_c)
  if (any(is.na(c(n1, m1, s1, n2, m2, s2)))) {
    return(list(yi = NA_real_, vi = NA_real_, status = "cannot_rebuild_no_raw_inputs",
                note = "summary arms incomplete"))
  }
  if (measure_code == "MD") {
    es <- metafor::escalc(measure = "MD", m1i = m1, sd1i = s1, n1i = n1,
                          m2i = m2, sd2i = s2, n2i = n2,
                          data = data.frame(m1i = m1, sd1i = s1, n1i = n1,
                                            m2i = m2, sd2i = s2, n2i = n2))
    return(list(yi = as.numeric(es$yi), vi = as.numeric(es$vi), status = "rebuilt",
                note = "escalc measure=MD"))
  }
  if (measure_code == "SMD") {
    correction <- if (is.na(row$standardizer) || !nzchar(row$standardizer)) "" else row$standardizer
    small <- if (is.na(row$bias_correction) || !nzchar(row$bias_correction)) "" else row$bias_correction
    variance <- if (is.na(row$variance_method) || !nzchar(row$variance_method)) "" else row$variance_method
    if (identical(small, "exact_gamma_ratio") && identical(variance, "metafor_vtype_LS2")) {
      es <- metafor::escalc(measure = "SMD", m1i = m1, sd1i = s1, n1i = n1,
                            m2i = m2, sd2i = s2, n2i = n2, vtype = "LS2",
                            data = data.frame(m1i = m1, sd1i = s1, n1i = n1,
                                              m2i = m2, sd2i = s2, n2i = n2))
      return(list(yi = as.numeric(es$yi), vi = as.numeric(es$vi), status = "rebuilt",
                  note = "escalc measure=SMD vtype=LS2 (exact gamma J)"))
    }
    if (identical(small, "approximate_1_minus_3_over_4df_minus_1") &&
        identical(variance, "LS2_formula_with_approximate_J")) {
      # metafor has no switch for the approximate J; write the ReviewFlow
      # formula directly (J = 1 - 3/(4df-1); LS2 variance with that J).
      total <- n1 + n2
      df <- total - 2
      pooled_sd <- sqrt(((n1 - 1) * s1^2 + (n2 - 1) * s2^2) / df)
      j <- 1 - 3 / (4 * df - 1)
      d <- (m1 - m2) / pooled_sd
      yi <- j * d
      vi <- j^2 * (total / (n1 * n2) + d^2 / (2 * total))
      return(list(yi = yi, vi = vi, status = "rebuilt",
                  note = "hand-written approximate J (LS2 variance)"))
    }
    return(list(yi = NA_real_, vi = NA_real_,
                status = "cannot_rebuild_smd_formula_unconfirmed",
                note = paste("small_sample_correction:", small, "; variance_method:", variance)))
  }
  list(yi = NA_real_, vi = NA_real_, status = "cannot_rebuild_formula_unconfirmed",
       note = paste("summary measure not rebuildable:", measure_code))
}

yi_input <- suppressWarnings(as.numeric(input$yi))
vi_input <- suppressWarnings(as.numeric(input$vi))
rows <- vector("list", nrow(source))
for (index in seq_len(nrow(source))) {
  rebuilt <- rebuild_one(index, source[index, , drop = FALSE], measure_code)
  rebuilt_yi <- rebuilt$yi
  rebuilt_vi <- rebuilt$vi
  abs_diff <- if (is.finite(rebuilt_yi) && is.finite(yi_input[index])) {
    abs(rebuilt_yi - yi_input[index])
  } else {
    NA_real_
  }
  rel_diff <- if (is.finite(abs_diff)) {
    if (yi_input[index] == 0) abs_diff else abs_diff / abs(yi_input[index])
  } else {
    NA_real_
  }
  rows[[index]] <- data.frame(
    result_id = source$result_id[index],
    study_id = source$study_id[index],
    status = rebuilt$status,
    yi_input = format_number(yi_input[index]),
    vi_input = format_number(vi_input[index]),
    yi_rebuilt = format_number(rebuilt_yi),
    vi_rebuilt = format_number(rebuilt_vi),
    abs_diff = format_number(abs_diff),
    rel_diff = format_number(rel_diff),
    note = rebuilt$note,
    stringsAsFactors = FALSE)
}
rebuild_comparison <- do.call(rbind, rows)
utils::write.table(rebuild_comparison, comparison_path, sep = ",", row.names = FALSE,
                   quote = TRUE, fileEncoding = "UTF-8")

rebuilt_rows <- rebuild_comparison$status == "rebuilt"
summary_rows <- list()
summary_rows[[length(summary_rows) + 1]] <- data.frame(
  item = "n_rows", value = nrow(rebuild_comparison), note = "",
  stringsAsFactors = FALSE)
summary_rows[[length(summary_rows) + 1]] <- data.frame(
  item = "n_rebuilt", value = sum(rebuilt_rows), note = "", stringsAsFactors = FALSE)
max_abs <- suppressWarnings(max(as.numeric(rebuild_comparison$abs_diff), na.rm = TRUE))
if (is.finite(max_abs)) {
  summary_rows[[length(summary_rows) + 1]] <- data.frame(
    item = "max_abs_yi_difference", value = sprintf("%.17g", max_abs),
    note = "analysis scale", stringsAsFactors = FALSE)
}
rebuild_summary <- do.call(rbind, summary_rows)
utils::write.table(rebuild_summary, results_path, sep = ",", row.names = FALSE,
                   quote = TRUE, fileEncoding = "UTF-8")

if (all(rebuilt_rows) && file.exists(run_script_path)) {
  cat("All rows rebuilt; re-running the pooled model with rebuilt yi/vi.\n")
  # Reuse the tested model script instead of duplicating its formulas: copy the
  # bundle into a scratch directory, swap in the rebuilt analysis input, and run
  # run_analysis.R there. The child run is the same script the bundle ships.
  rebuilt_input <- input
  rebuilt_input$yi <- rebuild_comparison$yi_rebuilt
  rebuilt_input$vi <- rebuild_comparison$vi_rebuilt
  rebuilt_input$sei <- sprintf("%.17g", sqrt(as.numeric(rebuild_comparison$vi_rebuilt)))
  child_dir <- tempfile("reviewflow-rebuild-")
  dir.create(child_dir, recursive = TRUE)
  for (name in c("specification.json", "pilot_result.json", "source_inputs.csv",
                 "data_dictionary.csv", "selection.csv", "manifest.json")) {
    source_file <- file.path(script_dir, name)
    if (file.exists(source_file)) {
      file.copy(source_file, file.path(child_dir, name), overwrite = TRUE)
    }
  }
  file.copy(run_script_path, file.path(child_dir, "run_analysis.R"), overwrite = TRUE)
  utils::write.table(rebuilt_input, file.path(child_dir, "analysis_input.csv"),
                     sep = ",", row.names = FALSE, quote = TRUE, fileEncoding = "UTF-8")
  rscript <- file.path(R.home("bin"), "Rscript")
  if (!file.exists(rscript)) {
    rscript <- "Rscript"
  }
  child_output <- tryCatch(
    system2(rscript, c("--vanilla", shQuote(file.path(child_dir, "run_analysis.R"))),
            stdout = TRUE, stderr = TRUE),
    error = function(e) paste("child run failed:", conditionMessage(e)))
  child_results <- file.path(child_dir, "r_results.csv")
  if (file.exists(child_results)) {
    pooled <- read_char_table(child_results)
    pooled_path <- file.path(script_dir, "rebuild_pooled_results.csv")
    utils::write.table(pooled, pooled_path, sep = ",", row.names = FALSE,
                       quote = TRUE, fileEncoding = "UTF-8")
    cat("Rebuilt pooled model written to", pooled_path, "\n")
  } else {
    cat("The rebuilt pooled model could not be run:\n")
    cat(paste(child_output, collapse = "\n"), "\n")
  }
  unlink(child_dir, recursive = TRUE)
} else if (!all(rebuilt_rows)) {
  cat("Not every row could be rebuilt; the pooled re-run is skipped.\n")
} else {
  cat("run_analysis.R is absent; the pooled re-run is skipped.\n")
}

cat("ReviewFlow rebuild finished:", comparison_path, "\n")
'''


def render_rebuild_script(measure: str) -> str:
    """渲染 ``rebuild_effects.R``：只替换枚举（measure）与固定模板版本。"""
    if measure not in PHASE1_MEASURES:
        raise ReproductionError(f"measure outside the first-phase set: {measure}")
    script = _REBUILD_TEMPLATE
    for token, value in (("__REBUILD_VERSION__", REBUILD_SCRIPT_VERSION),
                         ("__MEASURE__", measure)):
        script = script.replace(token, value)
    return script


_METHOD_TO_R = {"fixed": "FE", "random": "DL", "random_pm": "PM", "random_reml": "REML"}


def _tolerance_block(model: str, ci_method: str) -> str:
    """把 Python 侧唯一的容差表译成 R 字面量（渲染时生成，R 侧不另存）。

    覆盖 ``comparison.csv`` 会写出的每个 item；值直接取
    ``coscreen.reproduction_compare``（D2-26）。这也让 R 侧对 PM/REML 的
    预测区间使用与 Python 侧相同的 ``estimator_root`` 档。
    """
    from coscreen.reproduction_compare import TOLERANCE_PROFILES, profile_for

    items = ("pooled", "ci_low", "ci_high", "tau2", "q", "i2_percent",
             "pi_low", "pi_high")
    abs_values, rel_values, profiles = [], [], []
    for item in items:
        profile = profile_for(item, model, ci_method)
        tolerance = TOLERANCE_PROFILES[profile]
        abs_values.append(f'  {item} = {tolerance["abs"]!r}')
        rel_values.append(f'  {item} = {tolerance["rel"]!r}')
        profiles.append(f'  {item} = "{profile}"')
    return (
        "# Generated from coscreen.reproduction_compare.TOLERANCE_PROFILES -- the same\n"
        "# table the offline Python comparator uses. Do not edit here.\n"
        "tolerance_abs <- c(\n" + ",\n".join(abs_values) + "\n)\n"
        "tolerance_rel <- c(\n" + ",\n".join(rel_values) + "\n)\n"
        "item_profiles <- c(\n" + ",\n".join(profiles) + "\n)\n"
    )


def render_script(measure: str, model: str, ci_method: str, k: int) -> str:
    """从固定模板渲染 R 脚本：只替换枚举字面量，无自由文本插值。"""
    if measure not in PHASE1_MEASURES:
        raise ReproductionError(f"measure outside the first-phase set: {measure}")
    if model not in PHASE1_MODELS:
        raise ReproductionError(f"unsupported model: {model}")
    if ci_method not in PHASE1_CI_METHODS:
        raise ReproductionError(f"unsupported interval method: {ci_method}")
    pi_mode = "t_k_minus_2" if model != "fixed" and k >= 3 else "none"
    tokens = {
        "__SCRIPT_VERSION__": SCRIPT_VERSION,
        "__MEASURE__": measure,
        "__METHOD__": _METHOD_TO_R[model],
        "__CI_MODE__": ci_method,
        "__PI_MODE__": pi_mode,
        "__ALPHA__": "0.05",
        "__TOLERANCE_BLOCK__": _tolerance_block(model, ci_method),
    }
    script = SCRIPT_TEMPLATES[SCRIPT_VERSION]
    for token, value in tokens.items():
        script = script.replace(token, value)
    return script


# ---------------------------------------------------------------------------
# README / manifest
# ---------------------------------------------------------------------------

_LEVEL_TEXT = {
    "reproducible_pilot": "Reproducible for this pilot run",
    "r_starter": "R starting script",
    "data_only": "Data and settings only",
    "unavailable": "Unavailable",
}


def _readme(plan: dict, file_entries: list[dict]) -> bytes:
    lines = [
        "# ReviewFlow reproduction bundle",
        "",
        f"- Support level: **{_LEVEL_TEXT[plan['support_level']]}** "
        f"(`{plan['support_level']}`)",
        f"- Run: `{plan['run_id']}`",
        f"- Snapshot SHA-256: `{plan['snapshot_hash']}`",
        f"- Script template: `{plan['script_version']}`",
        f"- ReviewFlow software version: `{plan['software_version']}`",
        "",
        "This bundle carries no task-level identifier. It is identified by the "
        "random run id above and the content hash of the saved snapshot; task "
        "ownership is checked inside ReviewFlow before the download is built and "
        "never travels with the file.",
        "",
        "## Why this level",
        "",
    ]
    for reason in plan["support_reasons"]:
        lines.append(f"- `{reason['code']}`: {reason['detail']}")
    pending = review_pending_text(plan.get("review") or {})
    if pending:
        lines += ["", "## Input pending review", "",
                  f"- Review status: `{plan['review']['review_status']}`",
                  f"- {pending}",
                  "",
                  "The support level and reproducibility verdict above are "
                  "unchanged: they describe the saved inputs, not whether the "
                  "current study graph still matches them."]
    lines += ["", "## How to run", ""]
    if plan["script"] is None:
        lines += [
            "This bundle carries the saved data and settings only. No R script is "
            "generated for this model family because ReviewFlow does not yet have an "
            "independently verified implementation for it.",
            "",
            "Extract the archive and open `specification.json` and "
            "`analysis_input.csv` in your R project.",
        ]
    else:
        lines += [
            "```",
            "Rscript run_analysis.R",
            "```",
            "",
            "Run the command inside the extracted folder. The script writes "
            "`r_results.csv`, `comparison.csv` and `sessionInfo.txt` next to the "
            "inputs. It reads only files from its own folder, uses relative paths, "
            "and requires `metafor` (tested with 5.0-1).",
            "",
            "If the folder path contains non-ASCII characters, make sure the R "
            "session uses a UTF-8 locale; the script tries several locale names "
            "before giving up.",
        ]
        if plan.get("rebuild_script_version"):
            lines += [
                "",
                "This bundle also carries `rebuild_effects.R`. It recomputes `yi`/`vi` "
                "from the raw extracted fields in `source_inputs.csv` for the rows "
                "whose formula has an independent comparison record, writes "
                "`rebuild_comparison.csv`, and then lets you pool the rebuilt effects:",
                "",
                "```",
                "Rscript rebuild_effects.R",
                "```",
                "",
                "Rows that cannot be rebuilt are marked in `rebuild_comparison.csv` "
                "instead of being guessed.",
            ]
    verification = plan["verification"]
    shape = verification["shape"]
    if verification["status"] != "verified":
        lines += ["", "## Effect shape", ""]
        if shape is None:
            reason = verification["shape_reason"] or {}
            lines.append(f"The effect shape could not be derived "
                         f"(`{reason.get('code')}`): {reason.get('detail')}")
        else:
            lines.append(f"- Zero-cell correction: `{shape['zero_cell_correction']}`")
            lines.append(f"- SMD J formula: `{shape['smd_j']}`")
        lines += [
            "",
            "No independent R comparison record exists for this profile yet. The "
            "reasons this bundle is not reproducible as-is:",
            "",
        ]
        for reason in verification["unreproducible_reasons"]:
            lines.append(f"- `{reason['code']}`: {reason['detail']}")
    else:
        environment = verification["environment"]
        lines += [
            "",
            "## Verification environment",
            "",
            f"- R {environment['r']}, metafor {environment['metafor']}",
            f"- Profile shape: zero-cell correction "
            f"`{shape['zero_cell_correction']}`, SMD J `{shape['smd_j']}`",
            f"- Tolerance profile: `{verification['tolerance_profile']}`",
            f"- Evidence: `{Path(verification['evidence_ref']).name}`",
            f"- Maximum relative difference: {verification['max_relative_difference']}",
        ]
    lines += [
        "",
        "## Verified matrix",
        "",
        "This bundle's profile is matched on "
        "`(measure, model, interval, zero-cell correction, SMD J formula)`. "
        "The first-phase promotion table covers:",
        "",
    ]
    for entry in VERIFIED_PROFILES:
        lines.append(f"- {entry[1]} / {entry[2]} / {entry[3]} / zero-cell "
                     f"`{entry[5]}` / J `{entry[6]}` -> `{Path(entry[10]).name}`")
    lines += [
        "",
        "Any other combination, including SMD or binary effects whose zero-cell or "
        "J shape is not listed above, is exported as an **R starting script** "
        "(`r_starter`): the data, settings and reference script are complete, but "
        "the model has no independent R comparison for that exact shape yet. "
        "Shapes with a different zero-cell correction or a different J formula are "
        "never counted as verified by this bundle's evidence.",
    ]
    lines += ["", "## Files and SHA-256", "",
              "| File | Role | SHA-256 | Bytes |", "|---|---|---|---|"]
    if any(entry["path"] == "run_complex_analysis.R" for entry in file_entries):
        lines.extend([
            "",
            "Run `Rscript run_complex_analysis.R` from the extracted directory.",
            "The replay reports coefficients and model-based standard errors.",
            "It requires jsonlite and, for three-level REML, metafor.",
            "REML estimates can differ slightly between optimizers, especially at variance boundaries.",
            "",
        ])
    for entry in file_entries:
        lines.append(f"| {entry['path']} | {entry['role']} | {entry['sha256']} | "
                     f"{entry['bytes']} |")
    lines += [
        "",
        "`manifest.json` lists every bundle file except itself: a file cannot carry "
        "its own SHA-256, and it is the only file with a generation timestamp, so the "
        "remaining files stay byte-stable.",
        "",
        "The digest covers every bundle file except `manifest.json` itself: a file "
        "cannot contain its own SHA-256, and `manifest.json` is the only file that "
        "carries `generated_at`. `content_sha256` is the SHA-256 over the sorted "
        "`path:sha256` lines of the other files, so `README.md` is covered too.",
        "",
        "## Method mapping",
        "",
        "| ReviewFlow rule | R expression |",
        "|---|---|",
        "| Pooling | inverse-variance weights |",
        "| tau-squared | DL: max(0,(Q-df)/c) computed in the script; PM: root of the "
        "Paule-Mandel equation; REML: metafor |",
        "| Heterogeneity | fixed inverse-variance Q: max(0,(Q-df)/Q)*100 |",
        "| Normal interval | 1.96 for fixed/DL/PM, qnorm(0.975) for REML |",
        "| HKSJ | se*sqrt(max(1,s2)) with t(df=k-1); "
        "cross-checked with `rma(test=\"adhoc\")` |",
        "| Prediction interval | t(k-2)*sqrt(tau2+se_used^2) |",
        "",
        "## Known limits",
        "",
    ]
    for limitation in plan["limitations"]:
        lines.append(f"- {limitation}")
    lines += [
        "",
        "These results are not a formal analysis. Save your own script and "
        "environment in your R project for reporting.",
    ]
    return ("\n".join(lines) + "\n").encode("utf-8")


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _file_entry(path: str, payload: bytes) -> dict:
    return {"path": path, "role": _FILE_ROLES.get(path, "support"),
            "sha256": _sha256(payload), "bytes": len(payload)}


def _manifest(plan: dict, entries: list[dict], generated_at: str) -> bytes:
    content = hashlib.sha256("\n".join(
        f"{entry['path']}:{entry['sha256']}" for entry in sorted(
            entries, key=lambda item: item["path"])).encode("utf-8")).hexdigest()
    manifest = {
        "schema": "reviewflow.reproduction.bundle/1",
        "bundle_schema_version": 1,
        "script_version": plan["script_version"],
        "language": plan["language"],
        "support_level": plan["support_level"],
        "generated_at": generated_at,
        "run": {
            "run_id": plan["run_id"],
            "snapshot_hash": plan["snapshot_hash"],
            "software_version": plan["software_version"],
            "created_at": plan["created_at"],
        },
        "environment": (plan["verification"].get("environment") or {}),
        "files": entries,
        "digest_scope": ("content_sha256 covers every file except manifest.json "
                         "(a file cannot hash itself); README.md is covered."),
        "content_sha256": content,
        "limitations": list(plan["limitations"]),
        # D2-29：复核状态（附加字段；不含任务级标识）。
        "review": dict(plan["review"]),
    }
    if plan.get("rebuild_script_version"):
        manifest["rebuild_script_version"] = plan["rebuild_script_version"]
    if plan.get("rebuild_rows"):
        manifest["rebuild_rows"] = plan["rebuild_rows"]
    return _json_bytes(manifest)


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def _limitations(assessment: dict, effects: list[dict]) -> list[str]:
    limitations = []
    if assessment["input_status"] == "complete":
        limitations.append("The saved snapshot is complete and its digest matches.")
    else:
        limitations.append("The saved snapshot is incomplete or its digest does not "
                           "match; treat values as provisional.")
    if assessment["digest_status"] == "absent":
        limitations.append("This legacy run has no data_sha256 digest.")
    elif assessment["digest_status"] == "mismatch":
        limitations.append("The stored snapshot does not match its data_sha256.")
    if not assessment["version_exact"]:
        limitations.append("Exact effect versions are unavailable for this run.")
    if not assessment["direction_confirmed"]:
        limitations.append("Effect direction is not confirmed for every effect.")
    if all(_source_row("", row)[6] == "no_raw_inputs" for row in effects):
        limitations.append("raw arm inputs unavailable; effects cannot be rebuilt")
    elif any(_source_row("", row)[6] == "no_raw_inputs" for row in effects):
        limitations.append("Some effects have no raw arm inputs and cannot be rebuilt.")
    if assessment["input_status"] == "partial":
        limitations.append("The input snapshot is partial; the script uses the stored "
                           "effect values only.")
    if not _profile_matches(assessment, effects):
        shape = _profile_shape(assessment, effects)
        limitations.append(
            "No independent R comparison record exists for this exact profile shape "
            f"(zero-cell correction: {shape[0]}, SMD J: {shape[1]}); this is an R "
            "starting point, not a reproduced result.")
    return limitations


#: 说明「为什么不能复现」的理由码（供 ``verification.unreproducible_reasons``）。
#: 只挑与可复现性直接相关的稳定码；``digest_verified``/``profile_verified`` 等
#: 正向码不在此列。
_UNREPRODUCIBLE_REASON_CODES = frozenset({
    "effects_missing",
    "model_out_of_phase1",
    "measure_out_of_phase1",
    "input_partial",
    "digest_absent",
    "digest_mismatch",
    "version_inexact",
    "direction_unverified",
    "pilot_result_unreadable",
    "profile_not_verified",
})


def _shape_payload(assessment: dict, effects: list[dict]) -> tuple[dict | None, dict | None]:
    """运行的证据形状（供预览解释，不再只对已晋升 profile 给出）。

    返回 ``(shape, reason)``：能计算时 ``shape`` 是
    ``{"zero_cell_correction": ..., "smd_j": ...}``、``reason`` 为 ``None``；
    无法计算时 ``shape`` 为 ``None`` 并给出稳定原因码（D2-28）。所谓「能计算」
    = 快照可读、有可用效应行、且度量已知——三件事缺一都会让形状无从判断。
    """
    if assessment.get("input_status") == "corrupt" or assessment.get("unreadable"):
        return None, _reason("shape_unavailable_unreadable_input",
                             "The stored run JSON is unparsable, so no effect shape "
                             "can be derived.")
    if not effects:
        return None, _reason("shape_unavailable_no_effects",
                             "The saved run has no usable effect rows, so no effect "
                             "shape can be derived.")
    if not assessment.get("measure"):
        return None, _reason("shape_unavailable_no_measure",
                             "The saved specification declares no measure, so the "
                             "zero-cell and SMD J shape cannot be derived.")
    zero, smd = _profile_shape(assessment, effects)
    return {"zero_cell_correction": zero, "smd_j": smd}, None


def _verification(assessment: dict, effects: list[dict],
                  reasons: list[dict], *, review: dict | None = None) -> dict:
    """复算验证块（响应、README、manifest 复用）。

    始终返回对象（D2-28）：``shape`` 在可计算时**总是**给出，即使支持等级只是
    ``r_starter`` 或 ``data_only``——前端要能解释「这个具体组合为什么不可复现」。
    无法计算时 ``shape`` 为 ``null`` 并带 ``shape_reason``。

    已晋升时 ``status="verified"`` 并附证据引用；未晋升时 ``status`` 为
    ``"not_verified"``、证据字段为 ``null``，``unreproducible_reasons`` 列出稳定
    理由码（与 ``support_reasons`` 同源，不另造判定）。

    条目形状（``VERIFIED_PROFILES``）：前 7 项是匹配键 ``(algorithm, measure,
    model, ci_method, script_version, zero_cell_correction, smd_j)``，后 5 项是
    ``(r_version, metafor_version, tolerance_profile, evidence_ref,
    max_relative_difference)``。
    """
    entry = _profile_entry(assessment, effects)
    shape, shape_reason = _shape_payload(assessment, effects)
    # 形状无法计算时不可能有同形状证据可引用：即便晋升键偶然对上（空效应行会
    # 把零格与 J 都算成 ``n/a``），也不得声称已验证。
    verified = entry is not None and shape is not None
    block = {
        "status": "verified" if verified else "not_verified",
        "checked_at": None,
        "environment": None,
        "shape": shape,
        "shape_reason": shape_reason,
        "tolerance_profile": None,
        "max_relative_difference": None,
        "evidence_ref": None,
        "unreproducible_reasons": [],
    }
    if verified:
        r_version = entry[7] if len(entry) > 7 else None
        block["environment"] = {
            "r": f"R version {r_version}" if r_version else None,
            "metafor": entry[8] if len(entry) > 8 else None,
        }
        block["tolerance_profile"] = entry[9] if len(entry) > 9 else None
        # 只回证据文件名，不把仓库内相对路径暴露给前端（终审建议 3）。
        block["evidence_ref"] = (Path(entry[10]).name
                                 if len(entry) > 10 and entry[10] else None)
        block["max_relative_difference"] = entry[11] if len(entry) > 11 else None
    else:
        block["unreproducible_reasons"] = [
            {"code": reason["code"], "detail": reason["detail"]}
            for reason in reasons
            if reason.get("code") in _UNREPRODUCIBLE_REASON_CODES
        ]
    fields = review or review_fields({})
    block["review_status"] = fields["review_status"]
    block["review_reason"] = fields["review_reason"]
    block["review_marked_at"] = fields["review_marked_at"]
    if fields.get("review_status_unknown"):
        block["review_status_unknown"] = True
    return block


def build_plan(run: dict, language: str = "r", task_id: str | None = None,
               generated_at: str | None = None) -> dict:
    """评估运行并生成全部包内文件（内存字节），返回 API 响应所需数据。"""
    if not isinstance(language, str) or language.strip().lower() != "r":
        raise ReproductionLanguageUnsupported(str(language))

    assessment = assess_run(run)
    level, reasons = support_level(run, assessment)
    if level == "unavailable":
        raise ReproductionUnavailable(
            "stored analysis run has unparsable JSON",
            {"unreadable": assessment["unreadable"]})

    specification = run.get("specification") or {}
    project_id = specification.get("project_id")
    if project_id and task_id is not None and project_id != task_id:
        # 归属校验仍在服务端用存储里的原 ``project_id``：值本身不进包。
        raise ReproductionScopeMismatch(
            "analysis run belongs to a different task",
            {"expected_task_id": task_id, "run_project_id_present": True})

    snapshot = run.get("input_snapshot") or {}
    effects = _effects(snapshot)
    if len(effects) > MAX_EFFECTS:
        raise ReproductionTooLarge(
            "too many effect rows for a reproduction bundle",
            limit_effects=MAX_EFFECTS, total_effects=len(effects))

    measure = assessment["measure"]
    unreadable_effects = _unreadable_effect_ids(effects, measure)
    if unreadable_effects:
        # 硬约束：异常输入不得 500。数值不可用的行无法渲染成可校验的
        # analysis_input.csv（``yi`` 会是 nan 或直接抛错），故降级为明确的 409。
        raise ReproductionUnavailable(
            "stored analysis run has effect rows whose estimate or standard error "
            "cannot be used",
            {"unreadable_effects": unreadable_effects})
    model = assessment["model"]
    ci_method = assessment["ci_method"]
    snapshot_hash = assessment["snapshot_hash"] or ""
    run_id = str(run.get("run_id") or "")

    script = None
    if level in {"reproducible_pilot", "r_starter"} and measure in PHASE1_MEASURES \
            and model in PHASE1_MODELS and ci_method in PHASE1_CI_METHODS:
        script = render_script(measure, model, ci_method, len(effects))

    # 包内不出现任何任务级标识（D2-27）：归属校验已在上面用原始 project_id
    # 完成；此后生成的每个文件都只带随机 run_id 与内容哈希。
    spec_doc = _specification(assessment, run, effects)
    files: dict[str, bytes] = {}
    files["analysis_input.csv"] = _csv_bytes(
        _ANALYSIS_HEADER, _analysis_rows(run_id, effects, measure, snapshot_hash))
    files["source_inputs.csv"] = _csv_bytes(
        _SOURCE_HEADER, [_source_row(run_id, row) for row in effects])
    files["data_dictionary.csv"] = _csv_bytes(
        ("table", "column", "type", "unit", "group_direction", "source",
         "transformation", "notes"),
        [list(row) for row in _DATA_DICTIONARY])
    files["selection.csv"] = _csv_bytes(_SELECTION_HEADER, _selection_rows(run_id, effects))
    files["specification.json"] = _json_bytes(spec_doc)
    family = _FAMILY_BY_SCOPE.get(run["specification"].get("model_scope"))
    if family:
        result = run.get("result") or {}
        covariance = (result.get("working_covariance") if family == "dependent_gls"
                      else snapshot.get("working_covariance")) or {}
        files["model_inputs.json"] = _json_bytes({
            "schema": "reviewflow.reproduction.model_inputs/1",
            "model_family": family,
            "design_effect_ids": [str(value) for value in snapshot.get("design_effect_ids") or []],
            "design_columns": snapshot.get("design_columns"),
            "design_matrix": snapshot.get("design_matrix"),
            "covariance_effect_ids": [str(value) for value in covariance.get("effect_ids") or []],
            "working_covariance": covariance.get("matrix"),
            # The generic CSV preserves source directions. Export only the
            # numeric inputs needed to match the fitted covariance here.
            "effect_estimates": [
                {"effect_id": str(row["effect_id"]), "estimate": row["estimate"]}
                for row in snapshot.get("analysis_effects") or []
            ],
        })
        if snapshot.get("design_matrix") and covariance.get("matrix"):
            files["run_complex_analysis.R"] = _R_COMPLEX_STARTER.encode("utf-8")
    if isinstance(run.get("result"), dict):
        files["pilot_result.json"] = _json_bytes({
            "schema": "reviewflow.reproduction.pilot_result/1",
            "run_id": run_id,
            "snapshot_hash": snapshot_hash,
            "software_version": run.get("software_version"),
            "reviewflow_result": run["result"],
        })
    if script is not None:
        files["run_analysis.R"] = script.encode("utf-8")

    rebuild_decisions = rebuild_rows(effects)
    rebuild_script = None
    if script is not None and any(row["status"] == "rebuildable"
                                  for row in rebuild_decisions):
        rebuild_script = render_rebuild_script(measure)
        files["rebuild_effects.R"] = rebuild_script.encode("utf-8")

    limitations = _limitations(assessment, effects)
    plan = {
        "language": "r",
        "support_level": level,
        "support_reasons": reasons,
        "script": script,
        "script_version": SCRIPT_VERSION,
        "run_id": run_id,
        "snapshot_hash": snapshot_hash,
        "created_at": run.get("created_at"),
        "software_version": run.get("software_version"),
        "analysis": {
            "comparison": specification.get("comparison"),
            "outcome": specification.get("outcome"),
            "timepoint": specification.get("timepoint"),
            "model_scope": assessment["model_scope"],
            "analysis_type": assessment["analysis_type"],
            "measure": measure,
            "model": model,
            "ci_method": ci_method,
            "n_effects": assessment["n_effects"],
            "n_studies": assessment["n_studies"],
        },
        "limitations": limitations,
        "can_download": level != "unavailable",
        "review": _review_block(run),
        "verification": _verification(assessment, effects, reasons,
                                      review=review_fields(run)),
        # 预览要说出这次运行引用的编码冻结：与包内 specification.json 的 ``provenance``
        # 是同一块（``method_sources``、``method_source_refs``、``coding_freeze``）。
        "provenance": spec_doc["provenance"],
        # 供 API 层做归属判定（不回填进任何包内文件）；包内不含任务级标识。
        "task_id": task_id,
        "assessment": assessment,
        "rebuild_script_version": REBUILD_SCRIPT_VERSION if rebuild_script else None,
        "rebuild_rows": rebuild_decisions,
    }

    content_entries = [_file_entry(path, payload) for path, payload in files.items()]
    content_entries.sort(key=lambda item: item["path"])

    readme = _readme(plan, content_entries)
    files["README.md"] = readme
    all_entries = content_entries + [_file_entry("README.md", readme)]
    all_entries.sort(key=lambda item: item["path"])
    # 预览的 ``files`` 必须与 manifest 一致（DESIGN §4.2.2）：README 在正文里
    # 才渲染出来，所以先构造 manifest 条目，再把同一份列表同时给预览与 manifest。
    # manifest.json 自身不入列表：文件无法包含自己的 SHA-256。
    plan["files"] = all_entries
    files["manifest.json"] = _manifest(plan, all_entries,
                                       generated_at or "1970-01-01T00:00:00+00:00")
    plan["bundle_files"] = {path: files[path] for path in sorted(files)}
    return plan


def build_bundle(files: dict[str, bytes], *, limit_bytes: int) -> bytes:
    """确定性 ZIP（STORED、固定时间戳、路径字典序）。"""
    from coscreen.reproduction_bundle import build_bundle as _build
    return _build(files, limit_bytes=limit_bytes)
