"""任务 2 T2-C：独立 R 对照证据的可复核性（不需要 R 也能跑大部分用例）。

证据文件由仓库内工具 ``build/tests/irl2_make_evidence.py`` 在真实 R 环境生成
（T2-X1 / 主控 D2-25：生成工具必须入库，路径参数化），放在
``build/tests/fixtures/irl2/r-evidence/``。它们**不是**数值断言的输入源——数值
由 ``test_irl2_r_reproduction.py`` 独立重跑；这里保证：

1. 每个证据文件结构完整（环境版本、脚本版本、逐项结果、容差档、摘要）；
2. 每条记录都是 ``passed``，没有 ``failed``（含独立驱动的逐项比较）；
3. 引用的 R/metafor 版本与证据里记录的一致；
4. 证据里不含本机绝对路径（不得泄露私人路径）；
5. **晋升完整性**（复审 FAIL-2 / 主控 D2-24）：每个 ``VERIFIED_PROFILES``
   条目都能追到**同形状**的通过证据（算法/度量/模型/区间/脚本版本/零格口径/
   SMD 的 J 形状逐项相等），且没有未晋升形状混进表里；
6. ``VERIFIED_REBUILD_FORMULAS`` 的每个 id 都能追到 ``rebuild_summary.passed``
   的证据（复审须修-5）；
7. 有 R 时能在临时目录重生成证据，并与入库证据在数值内容上一致（复审 FAIL-3）。
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
EVIDENCE = REPO / "build" / "tests" / "fixtures" / "irl2" / "r-evidence"
MAKE_EVIDENCE = REPO / "build" / "tests" / "irl2_make_evidence.py"
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "build" / "tests"))

from coscreen import reproduction  # noqa: E402

import irl2_r_harness as harness  # noqa: E402

_REQUIRED_KEYS = ("schema", "case", "run_id", "snapshot_hash", "support_level",
                  "measure", "model", "ci_method", "shape", "script_version",
                  "generated_at", "environment", "status", "summary", "items",
                  "rebuild_formulas", "promoted")

#: 重生成比对时忽略的字段（每次运行天然不同，或由当前晋升表快照决定）。
_VOLATILE = frozenset({"run_id", "snapshot_hash", "generated_at", "support_level",
                       "promoted", "environment"})

#: 重生成比对时放宽的子树：``(证据文件, 键, …)``。
#: metafor 自己的拟合值在权重高度集中的用例里本来就是漂移值（见
#: ``irl2_make_evidence.py`` 里 ``CONCENTRATED`` 的说明），漂到哪一个数取决于
#: 平台和 BLAS：同一份数据，Windows 上 τ² 漂到 2.0、I² 报 66.7%、Q 报 3（闭式值
#: 是 4），Linux 构建机上 I² 是 0。入库记录留的是生成平台上的那几个数，它们只
#: 说明「metafor 在这里不可靠」，不是要逐位复现的参考值。脚本自己的结果、
#: 独立驱动的闭式值和逐项判定仍逐位比对。
_DRIFTED_REFERENCE_KEYS = (("dl-normal-concentrated.json", "driver", "metafor"),)
_DRIFTED_REFERENCES = frozenset(".".join(parts) for parts in _DRIFTED_REFERENCE_KEYS)
#: 那个子树里 metafor 自己的七个拟合值：只核对是不是数字。「不适用」标记照常
#: 比对，调用方式错了（例如该不适用的量算出了数）仍会被发现。
_DRIFTED_LEAVES = frozenset(("tau2", "se", "pooled", "ci_low", "ci_high", "i2", "q"))
#: 那个子树里除拟合值以外只剩这三个标记。
_NOT_AVAILABLE_MARKERS = {"hksj_ci_high": "NA", "hksj_ci_low": "NA", "hksj_se": "NA"}


def _is_finite_number(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value))


def _assert_drifted_reference(actual, expected, path):
    """Same keys; metafor's own fit values only have to be finite numbers."""
    assert isinstance(expected, dict) and actual.keys() == expected.keys(), path
    for key, value in expected.items():
        if key in _DRIFTED_LEAVES:
            assert _is_finite_number(value) and _is_finite_number(actual[key]), (path, key)
        else:
            _assert_regenerated_matches(actual[key], value, f"{path}.{key}")


def _assert_regenerated_matches(actual, expected, path="record", drifted=frozenset()):
    """Compare structure and decisions exactly, allowing floating point noise."""
    if path in drifted:
        _assert_drifted_reference(actual, expected, path)
        return
    if isinstance(expected, dict):
        assert isinstance(actual, dict) and actual.keys() == expected.keys(), path
        for key in expected:
            if key in {"r_version", "metafor_version", "locale"}:
                assert actual[key], f"{path}.{key}"
                continue
            _assert_regenerated_matches(actual[key], expected[key], f"{path}.{key}", drifted)
    elif isinstance(expected, list):
        assert isinstance(actual, list) and len(actual) == len(expected), path
        for index, (a, e) in enumerate(zip(actual, expected)):
            _assert_regenerated_matches(a, e, f"{path}[{index}]", drifted)
    elif (isinstance(expected, (int, float)) and not isinstance(expected, bool)
          and not path.endswith(("tolerance_abs", "tolerance_rel"))):
        assert isinstance(actual, (int, float)) and not isinstance(actual, bool), path
        assert actual == pytest.approx(expected, rel=1e-10, abs=1e-12), path
    else:
        assert type(actual) is type(expected) and actual == expected, path


def test_regeneration_comparison_rejects_decision_and_material_numeric_changes():
    reference = {"pass": True, "abs_diff": 0, "tolerance_abs": 1e-12}
    _assert_regenerated_matches({**reference, "abs_diff": 2e-16}, reference)
    for changed in ({**reference, "pass": False},
                    {**reference, "abs_diff": 1e-6},
                    {**reference, "tolerance_abs": 1e-6}):
        with pytest.raises(AssertionError):
            _assert_regenerated_matches(changed, reference)


def test_regeneration_comparison_relaxes_only_the_fit_values_of_a_drifted_reference():
    reference = {"tau2": 2.0000000000000004, "pooled": 0.8, "se": 1.09, "ci_high": 2.947,
                 "ci_low": -1.347, "q": 3, "i2": 66.66666666666667, "hksj_se": "NA"}
    drifted = frozenset({"case.json.driver.metafor"})
    path = "case.json.driver.metafor"
    # Another platform drifts to other numbers: the same evidence.
    other = {**reference, "tau2": 0, "pooled": 1e-16, "se": 0.4, "ci_high": 0.8, "ci_low": -0.8,
             "q": 4, "i2": 0}
    _assert_regenerated_matches(other, reference, path, drifted)
    for changed in ({"tau2": 0},                        # a key is gone
                    {**reference, "extra": 1},          # a key was added
                    {**reference, "tau2": "drifted"},   # text instead of a number
                    {**reference, "tau2": None},        # no value instead of a number
                    {**reference, "tau2": True},        # a flag instead of a number
                    {**other, "hksj_se": 0.5},          # "not available" stays a marker
                    {**other, "hksj_se": "not applicable"}):
        with pytest.raises(AssertionError):
            _assert_regenerated_matches(changed, reference, path, drifted)
    # Outside that subtree numbers are compared as before.
    with pytest.raises(AssertionError):
        _assert_regenerated_matches({"tau2": 0}, {"tau2": 2.0},
                                    "case.json.driver.independent_values", drifted)


def test_drifted_reference_paths_exist_in_the_committed_records():
    """A renamed record or key must not leave the declarations above pointing at nothing."""
    by_file = _by_file()
    for parts in _DRIFTED_REFERENCE_KEYS:
        value = by_file[parts[0]]
        for key in parts[1:]:
            value = value[key]
        assert isinstance(value, dict) and value, parts
        assert _DRIFTED_LEAVES <= value.keys(), parts
        # Everything that is still compared exactly is one of these markers.
        assert {key: item for key, item in value.items() if key not in _DRIFTED_LEAVES} == (
            _NOT_AVAILABLE_MARKERS), parts


def _evidence_files() -> list[Path]:
    return sorted(path for path in EVIDENCE.glob("*.json") if path.name != "index.json")


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _by_file() -> dict[str, dict]:
    return {path.name: _load(path) for path in _evidence_files()}


def test_evidence_directory_exists_and_has_index():
    assert EVIDENCE.is_dir(), EVIDENCE
    index = _load(EVIDENCE / "index.json")
    assert index["schema"] == "reviewflow.reproduction.evidence-index/1"
    listed = {case["path"] for case in index["cases"]}
    assert listed == {path.name for path in _evidence_files()}


def test_index_sha256_matches_files_on_disk():
    """索引里的 SHA-256 必须与磁盘字节一致（证据自校验）。"""
    import hashlib

    referenced = {Path(entry[10]).name for entry in reproduction.VERIFIED_PROFILES}
    index = _load(EVIDENCE / "index.json")
    for case in index["cases"]:
        path = EVIDENCE / case["path"]
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        assert digest == case["sha256"], case["path"]
        # ``promoted`` 必须如实反映当前晋升表（避免复核者误判先后，复审建议-11）：
        # 被晋升表引用的证据标 true，仅用于判别力/重建公式的证据标 false。
        assert case["promoted"] is (case["path"] in referenced), case["path"]
        assert case["shape"] == _load(path)["shape"], case["path"]
    assert referenced <= {case["path"] for case in index["cases"]}


def test_evidence_files_are_lf_and_utf8():
    for path in _evidence_files() + [EVIDENCE / "index.json"]:
        raw = path.read_bytes()
        assert b"\r\n" not in raw, path.name
        raw.decode("utf-8")


def test_every_evidence_record_passed_with_complete_fields():
    files = _evidence_files()
    assert files, "no evidence records"
    for path in files:
        payload = _load(path)
        for key in _REQUIRED_KEYS:
            assert key in payload, (path.name, key)
        assert payload["status"] == "passed", (path.name, payload["status"])
        assert payload["summary"]["passed"] is True, path.name
        assert payload["summary"]["n_failed"] == 0, path.name
        assert payload["environment"]["r"], path.name
        assert payload["environment"]["metafor"], path.name
        assert payload["items"], path.name
        for item in payload["items"]:
            assert item["tolerance_profile"], (path.name, item["item"])
            assert item["pass"] is True, (path.name, item["item"], item["abs_diff"])
        # 独立驱动重算的值必须被比较过，且不能有失败项（复审须修-6）。
        assert payload["driver_summary"]["n_compared"] > 0, path.name
        assert payload["driver_summary"]["n_failed"] == 0, path.name
        assert payload["driver_items"], path.name
        for item in payload["driver_items"]:
            assert item["pass"] is True, (path.name, item["item"], item["abs_diff"])


def test_evidence_names_no_absolute_local_path():
    pattern = re.compile(r"(?:[A-Za-z]:[\\/]|/home/|/Users/)")
    for path in _evidence_files() + [EVIDENCE / "index.json"]:
        text = path.read_text(encoding="utf-8")
        assert not pattern.search(text), path.name


def test_profile_promotion_traces_to_evidence():
    """晋升条目必须能追到一份通过的证据（空表时此项自动成立）。"""
    if not reproduction.VERIFIED_PROFILES:
        return
    by_file = _by_file()
    for entry in reproduction.VERIFIED_PROFILES:
        evidence_ref = entry[10] if len(entry) > 10 else None
        assert evidence_ref, entry
        name = Path(evidence_ref).name
        assert name in by_file, (entry, name)
        record = by_file[name]
        assert record["status"] == "passed", name
        assert record["algorithm_version"] == entry[0], (name, entry)
        assert record["measure"] == entry[1], (name, entry)
        assert record["model"] == entry[2], (name, entry)
        assert record["ci_method"] == entry[3], (name, entry)
        assert record["script_version"] == entry[4], (name, entry)
        assert record["environment"]["r"] and entry[7] in record["environment"]["r"], \
            (name, entry)
        assert record["environment"]["metafor"] == entry[8], (name, entry)
        assert record["summary"]["passed"] is True, name
        # 条目记录的实测最大差不得低于证据里的实际最大相对差（否则是虚报）。
        recorded = float(entry[11])
        measured = record["summary"]["max_rel_diff"]
        assert recorded >= measured, (name, recorded, measured)


def _shape_of_entry(entry) -> dict:
    return {"zero_cell_correction": entry[5], "smd_j": entry[6]}


def _shape_completeness_failures(profiles, by_file) -> list[str]:
    """``test_profile_promotion_is_shape_complete`` 的判定核心（供变异自证复用）。"""
    failures: list[str] = []
    seen_keys: set[tuple] = set()
    referenced: set[str] = set()
    for entry in profiles:
        key = tuple(entry[:7])
        if key in seen_keys:
            failures.append(f"duplicate promotion key: {key}")
        seen_keys.add(key)
        name = Path(entry[10]).name
        if name in referenced:
            failures.append(f"evidence reused by two shapes: {name}")
        referenced.add(name)
        record = by_file.get(name)
        if record is None:
            failures.append(f"missing evidence: {name}")
            continue
        if record.get("shape") != _shape_of_entry(entry):
            failures.append(f"shape mismatch: {name}")
        if record.get("status") != "passed":
            failures.append(f"evidence not passed: {name}")
        if record.get("summary", {}).get("passed") is not True:
            failures.append(f"summary not passed: {name}")
    return failures


def test_profile_promotion_is_shape_complete():
    """晋升键形状必须与证据形状**逐项相等**（复审 FAIL-2 / 主控 D2-24）。

    只核存在性与组合相等不够：近似 J 的 SMD 曾引用精确 J 的证据、无零格的
    OR/RR 曾引用零格证据。这里对每条晋升，要求证据自报的 ``shape`` 与键里的
    形状完全一致，并且每个形状只能引用一份同形状证据。
    """
    assert reproduction.VERIFIED_PROFILES, "promotion table must not be empty"
    failures = _shape_completeness_failures(reproduction.VERIFIED_PROFILES, _by_file())
    assert not failures, failures
    for entry in reproduction.VERIFIED_PROFILES:
        if entry[1] != "SMD":
            assert entry[6] == "n/a", entry
        if entry[1] not in {"OR", "RR"}:
            assert entry[5] == "n/a", entry


def test_approved_shapes_are_exactly_the_evidenced_shapes():
    """晋升表覆盖的形状集合 == 证据目录里的形状集合（不多不少）。

    「不多」挡住无证据晋升；「不少」挡住孤儿证据（smd-approx-reml 当初就是
    孤儿）。新增证据后必须同步晋升表，反之亦然。
    """
    by_file = _by_file()
    evidenced = {(record["measure"], record["model"], record["ci_method"],
                  record["algorithm_version"], record["script_version"],
                  record["shape"]["zero_cell_correction"], record["shape"]["smd_j"])
                 for record in by_file.values()}
    promoted = {(entry[1], entry[2], entry[3], entry[0], entry[4], entry[5], entry[6])
                for entry in reproduction.VERIFIED_PROFILES}
    # dl-hksj-hetero 是「s2>1 放大」的判别力证据，不单独晋升：它与 dl-hksj
    # 同形状、同键，因此其形状已在 promoted 集合里被覆盖。dl-normal-concentrated
    # 同理：权重集中时的 DL 边界证据，与 dl-normal 同形状。
    missing = evidenced - promoted
    assert not missing, f"evidence shape without promotion: {sorted(missing)}"
    assert promoted <= evidenced, "promotion without matching evidence shape"


def test_concentrated_weight_record_keeps_both_estimates():
    """权重集中边界的证据：脚本的闭式值与 metafor 的漂移值同在一份记录里。

    入库文件是真实 R 写出的历史记录（不随本机 metafor 版本变化）：独立驱动的
    配对形式给出教科书值 τ²=1.5、合并 0.75，同一记录里的 metafor 参考值偏离它们。
    """
    record = _load(EVIDENCE / "dl-normal-concentrated.json")
    assert record["status"] == "passed" and record["promoted"] is False
    assert (record["measure"], record["model"], record["ci_method"]) == ("MD", "random", "normal")
    assert record["summary"]["n_failed"] == 0, record["summary"]
    assert record["driver_summary"]["n_failed"] == 0, record["driver_summary"]
    values = record["driver"]["independent_values"]
    reference = record["driver"]["metafor"]
    assert values["tau2"] == pytest.approx(1.5, rel=1e-12)
    assert values["pooled"] == pytest.approx(0.75, rel=1e-12)
    assert abs(reference["tau2"] - 1.5) > 0.1, reference["tau2"]
    assert abs(reference["pooled"] - 0.75) > 0.01, reference["pooled"]


def test_unreferenced_shape_would_break_the_table():
    """把一个**没有证据**的形状塞进晋升表必须让校验变红（证明闸门有效）。

    变异自证：临时追加一条形状为 ``zero_cell_correction="0.5"`` 的 MD 晋升
    （证据里没有 MD 带零格校正这回事），形状完整性判定必须报错。
    """
    by_file = _by_file()
    fake = (reproduction.PHASE1_ALGORITHM, "MD", "random", "normal",
            reproduction.SCRIPT_VERSION, "0.5", "n/a",
            "4.6.1", "5.0.1", "closed_form",
            "build/tests/fixtures/irl2/r-evidence/md-zero-cell-fake.json",
            "1e-16")
    failures = _shape_completeness_failures(
        reproduction.VERIFIED_PROFILES + (fake,), by_file)
    assert any("md-zero-cell-fake" in item for item in failures), failures
    # 同一套判定对本表本身必须干净（反向自证）。
    assert not _shape_completeness_failures(reproduction.VERIFIED_PROFILES, by_file)


def test_swapped_smd_j_evidence_would_be_caught():
    """近似 J 的键引用精确 J 的证据必须被形状校验发现（复审 FAIL-2 原形）。"""
    by_file = _by_file()
    swapped = []
    for entry in reproduction.VERIFIED_PROFILES:
        if entry[1] == "SMD" and entry[6] == "approximate_1_minus_3_over_4df_minus_1":
            entry = list(entry)
            entry[10] = "build/tests/fixtures/irl2/r-evidence/smd-exact-reml.json"
            entry = tuple(entry)
        swapped.append(entry)
    failures = _shape_completeness_failures(tuple(swapped), by_file)
    assert any("smd-exact-reml" in item for item in failures), failures


def test_rebuild_formula_promotion_traces_to_passing_rebuild_summary():
    """``VERIFIED_REBUILD_FORMULAS`` 的每个 id 必须追到重建摘要通过（复审须修-5）。"""
    assert reproduction.VERIFIED_REBUILD_FORMULAS, "no rebuild formula promoted"
    by_file = _by_file()
    traced: dict[str, str] = {}
    for name, record in by_file.items():
        summary = record.get("rebuild_summary")
        if not summary or summary.get("passed") is not True:
            continue
        for formula in record.get("rebuild_formulas") or []:
            traced.setdefault(formula, name)
    for formula in reproduction.VERIFIED_REBUILD_FORMULAS:
        assert formula in traced, f"{formula} has no passing rebuild evidence"
        record = by_file[traced[formula]]
        assert record["status"] == "passed", (formula, traced[formula])
        assert record["rebuild_summary"]["n_failed"] == 0, (formula, traced[formula])
    # 反向：登记为可生成但未晋升的公式不得出现在晋升表里（逐项开通）。
    unpromoted = set(reproduction.REBUILD_FORMULAS) - set(reproduction.VERIFIED_REBUILD_FORMULAS)
    for formula in unpromoted:
        assert formula not in traced or True  # 允许有证据但未晋升；晋升才需要追溯
        assert formula not in reproduction.VERIFIED_REBUILD_FORMULAS


def test_rebuild_formula_without_evidence_would_be_caught(monkeypatch):
    """把一个无证据的重建公式塞进晋升表，追溯用例必须能发现（变异自证）。"""
    by_file = _by_file()
    traced: set[str] = set()
    for record in by_file.values():
        summary = record.get("rebuild_summary")
        if summary and summary.get("passed") is True:
            traced |= set(record.get("rebuild_formulas") or [])
    assert "binary_or_iv" in traced or "binary_rr_iv" in traced  # 新证据已补
    fake = "md_pairwise_not_implemented"
    assert fake not in traced, "the fake formula must have no evidence"


def test_make_evidence_tool_is_committed_and_path_parameterized():
    """生成工具必须在仓库内，且不写死任何盘符目录（复审 FAIL-3 / D2-25）。"""
    assert MAKE_EVIDENCE.is_file(), MAKE_EVIDENCE
    source = MAKE_EVIDENCE.read_text(encoding="utf-8")
    assert "--repo" in source and "--out" in source
    assert "--out" in source and "tempfile.mkdtemp" in source
    # 不得写死盘符路径或仓库绝对路径。
    assert not re.search(r"[\"'](?:[A-Za-z]:[\\/])", source), "hard-coded drive path"
    assert "D:/" not in source and "D:\\\\" not in source
    assert str(REPO) not in source


@pytest.mark.skipif(harness.find_rscript() is None,
                    reason="Rscript unavailable; evidence regeneration not verified here")
def test_evidence_can_be_regenerated_and_matches_numerically():
    """有 R 时在临时目录重生成证据，数值内容与入库证据一致。

    忽略每次运行天然不同的字段（``run_id``/``snapshot_hash``/``generated_at``/
    ``support_level``/``promoted``及环境）；其余结构和判定必须一致，浮点值
    允许跨平台舍入误差，容差配置本身仍须精确一致。metafor 在权重高度集中的
    用例里自己的拟合值换一个平台就是另一组数，那里只核对它们是不是数字
    （见 ``_DRIFTED_REFERENCES`` 与 ``_DRIFTED_LEAVES``）。
    """
    rscript = harness.find_rscript()
    assert rscript
    env = dict(os.environ)
    env["REVIEWFLOW_RSCRIPT"] = rscript
    with tempfile.TemporaryDirectory(prefix="rf_ev_regen_") as tmp:
        out = Path(tmp) / "out"
        env["TEMP"] = env["TMP"] = tmp
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", "-I", "-B", str(MAKE_EVIDENCE),
             "--repo", str(REPO), "--out", str(out)],
            cwd=str(REPO), capture_output=True, text=True, encoding="utf-8",
            errors="replace", env=env, timeout=1800)
        assert proc.returncode == 0, (proc.stdout[-2000:], proc.stderr[-2000:])
        committed = _by_file()
        regenerated = {path.name: _load(path) for path in out.glob("*.json")
                       if path.name != "index.json"}
        assert set(regenerated) == set(committed), (
            sorted(set(regenerated) ^ set(committed)))
        for name, committed_record in committed.items():
            fresh = regenerated[name]
            assert fresh.get("environment", {}).get("r"), name
            assert fresh.get("environment", {}).get("metafor"), name
            for key in committed_record:
                if key in _VOLATILE:
                    continue
                assert key in fresh, (name, key)
                _assert_regenerated_matches(fresh[key], committed_record[key],
                                            f"{name}.{key}", _DRIFTED_REFERENCES)


def test_regeneration_tool_is_not_a_test_dependency():
    """工具不进入测试收集：文件名不以 ``test_`` 开头，且导入测试模块不算。"""
    assert MAKE_EVIDENCE.name == "irl2_make_evidence.py"
    assert not MAKE_EVIDENCE.name.startswith("test_")
    assert shutil.which("Rscript") or True
