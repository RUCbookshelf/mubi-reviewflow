"""A4 harness: run an exported bundle through R, then compare with a saved run.

This module is the glue between the product's pure-function generator and the
independent R environment. It never reads a product database: the only inputs
are the files produced by ``coscreen.reproduction.build_plan`` and the files R
writes next to them. That is what makes the comparison independent of a live
ReviewFlow instance.

``run_r_comparison`` returns a stable dict with a ``status`` field so callers can
distinguish "the environment could not run R" from "R ran and agreed/failed":

- ``{"status": "skipped_no_r", "reason": ...}`` — no Rscript found;
- ``{"status": "passed", ...}`` / ``{"status": "failed", ...}``;
- ``{"status": "error", "reason": ...}`` — R ran but exited non-zero.

Tests must treat ``skipped_no_r`` as not verified, never as a pass (DESIGN
§4.4.3). The evidence writer appends exactly what happened.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

__all__ = [
    "find_rscript",
    "run_analysis",
    "run_rebuild",
    "run_driver",
    "compare_bundle",
    "run_r_comparison",
    "write_evidence",
]

_REPO = Path(__file__).resolve().parents[1]
_DRIVER = Path(__file__).resolve().parent / "fixtures" / "irl2" / "compare_driver.R"


def find_rscript() -> str | None:
    """按 DESIGN §4.4.3 顺序定位 Rscript，不写死私人路径。

    ``REVIEWFLOW_RSCRIPT`` 是显式声明：设了它就只认它——指向不存在的文件时
    返回 ``None``（调用方据此如实跳过），而不是悄悄回退到本机别处的 R。
    这样「无 R 环境」的行为可被确定性地验证。
    """
    configured = os.environ.get("REVIEWFLOW_RSCRIPT")
    if configured is not None:
        return configured if configured and Path(configured).is_file() else None
    found = shutil.which("Rscript")
    if found:
        return found
    for candidate in (r"D:/R-4.6.1/bin/Rscript.exe", r"C:/Program Files/R/R-4.6.1/bin/Rscript.exe"):
        if Path(candidate).is_file():
            return candidate
    return None


def _temp_env(root: Path) -> dict:
    env = dict(os.environ)
    env["TEMP"] = str(root)
    env["TMP"] = str(root)
    return env


def _run(command: list[str], cwd: Path, root: Path, timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(command, cwd=str(cwd), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout,
                          env=_temp_env(root))


def run_analysis(bundle_dir: Path, root: Path, rscript: str | None = None) -> dict:
    rscript = rscript or find_rscript()
    if rscript is None:
        return {"status": "skipped_no_r", "reason": "Rscript unavailable"}
    proc = _run([rscript, "--vanilla", "run_analysis.R"], bundle_dir, root)
    return {"status": "ok" if proc.returncode == 0 else "error",
            "returncode": proc.returncode,
            "stdout": proc.stdout, "stderr": proc.stderr}


def run_rebuild(bundle_dir: Path, root: Path, rscript: str | None = None) -> dict:
    rscript = rscript or find_rscript()
    if rscript is None:
        return {"status": "skipped_no_r", "reason": "Rscript unavailable"}
    script = bundle_dir / "rebuild_effects.R"
    if not script.is_file():
        return {"status": "absent", "reason": "no rebuild_effects.R in this bundle"}
    proc = _run([rscript, "--vanilla", "rebuild_effects.R"], bundle_dir, root)
    return {"status": "ok" if proc.returncode == 0 else "error",
            "returncode": proc.returncode,
            "stdout": proc.stdout, "stderr": proc.stderr}


def run_driver(bundle_dir: Path, root: Path, rscript: str | None = None) -> dict:
    rscript = rscript or find_rscript()
    if rscript is None:
        return {"status": "skipped_no_r", "reason": "Rscript unavailable"}
    output = bundle_dir / "independent_check.json"
    proc = _run([rscript, "--vanilla", str(_DRIVER), str(bundle_dir), str(output)],
                bundle_dir, root)
    if proc.returncode != 0 or not output.is_file():
        return {"status": "error", "returncode": proc.returncode,
                "stdout": proc.stdout, "stderr": proc.stderr}
    return {"status": "ok", "returncode": 0,
            "payload": json.loads(output.read_text(encoding="utf-8"))}


def compare_bundle(bundle_dir: Path) -> dict:
    """用纯函数比较器比较 R 写出的结果与保存的试算结果。"""
    from coscreen.reproduction_compare import (
        compare_branch,
        compare_driver,
        compare_hksj_crosscheck,
        compare_rebuild,
        compare_results,
        read_json,
        summarise,
    )

    spec = read_json((bundle_dir / "specification.json").read_text(encoding="utf-8"))
    pilot = read_json((bundle_dir / "pilot_result.json").read_text(encoding="utf-8"))
    r_results = (bundle_dir / "r_results.csv").read_text(encoding="utf-8")
    model = spec["design"]["model"]
    ci_method = spec["design"]["ci_method"]
    rows = compare_results(pilot, r_results, model=model, ci_method=ci_method)
    # The independent driver recomputes the same quantities on a second path;
    # its values must agree with the bundle's own script, otherwise a drifted
    # driver would silently still "pass" (审核发现 V4/V6/V7).
    driver_rows = compare_driver(
        read_json((bundle_dir / "independent_check.json").read_text(encoding="utf-8")),
        r_results, model=model, ci_method=ci_method)
    rebuild_rows = []
    rebuild_path = bundle_dir / "rebuild_comparison.csv"
    if rebuild_path.is_file():
        rebuild_rows = compare_rebuild(rebuild_path.read_text(encoding="utf-8"),
                                       (bundle_dir / "analysis_input.csv").read_text(
                                           encoding="utf-8"))
    driver = read_json((bundle_dir / "independent_check.json").read_text(encoding="utf-8"))
    return {
        "results": rows,
        "driver": driver_rows,
        "rebuild": rebuild_rows,
        "summary": summarise(rows),
        "driver_summary": summarise(driver_rows),
        "rebuild_summary": summarise(rebuild_rows) if rebuild_rows else None,
        "hksj_crosscheck": (compare_hksj_crosscheck(driver, model=model)
                            if ci_method == "hksj" else None),
        "branch": compare_branch(driver),
    }


def verdict(comparison: dict) -> str:
    """把比较结果压成一个稳定判定；**驱动器的值参与判定**（复审 V4/V6/V7）。

    ``passed`` 要求：逐项结果无失败、独立驱动重算至少有一项被比较且无失败、
    分支可分辨（不能靠容差掩盖 1.96 与精确分位数的差异）、重建逐行无失败。
    """
    summary = comparison.get("summary") or {}
    driver = comparison.get("driver_summary") or {}
    branch = comparison.get("branch") or {}
    rebuild = comparison.get("rebuild_summary") or {}
    if summary.get("n_failed", 0) > 0:
        return "failed"
    if driver.get("n_failed", 0) > 0 or driver.get("n_compared", 0) == 0:
        return "failed"
    if not branch.get("distinguishable"):
        return "failed"
    if rebuild and rebuild.get("n_failed", 0) > 0:
        return "failed"
    return "passed"


def run_r_comparison(bundle: bytes | Path, *, workspace: Path | None = None,
                     rscript: str | None = None, keep: bool = False) -> dict:
    """完整跑一遍：解压 → run_analysis.R → rebuild_effects.R → 独立驱动 → 比较。

    ``bundle`` 可以是 ZIP 字节（API 响应的形态）或已解压目录。返回稳定字典，
    ``status`` ∈ ``skipped_no_r`` / ``passed`` / ``failed`` / ``error``。
    ``rscript=""``（显式空串）表示“本环境没有 R”，供防假绿探测桩使用；
    ``None`` 才走自动发现。
    """
    if rscript == "":
        return {"status": "skipped_no_r",
                "reason": "Rscript unavailable; set REVIEWFLOW_RSCRIPT to run the "
                          "independent comparison"}
    rscript = rscript or find_rscript()
    if rscript is None:
        return {"status": "skipped_no_r",
                "reason": "Rscript unavailable; set REVIEWFLOW_RSCRIPT to run the "
                          "independent comparison"}

    owned = workspace is None
    root = Path(tempfile.mkdtemp(prefix="rf_a4_", dir=str(workspace) if workspace else None))
    try:
        bundle_dir = root / "bundle"
        if isinstance(bundle, (bytes, bytearray)):
            archive = root / "bundle.zip"
            archive.write_bytes(bytes(bundle))
            with zipfile.ZipFile(archive) as handle:
                handle.extractall(bundle_dir)
        else:
            source = Path(bundle)
            if source.is_dir():
                shutil.copytree(source, bundle_dir)
            else:
                with zipfile.ZipFile(source) as handle:
                    handle.extractall(bundle_dir)

        analysis = run_analysis(bundle_dir, root, rscript)
        if analysis["status"] != "ok":
            return {"status": "error", "stage": "run_analysis", **analysis}
        rebuild = run_rebuild(bundle_dir, root, rscript)
        if rebuild["status"] == "error":
            return {"status": "error", "stage": "rebuild_effects", **rebuild}
        driver = run_driver(bundle_dir, root, rscript)
        if driver["status"] != "ok":
            return {"status": "error", "stage": "driver", **driver}

        comparison = compare_bundle(bundle_dir)
        payload = {
            "status": verdict(comparison),
            "analysis": {key: analysis[key] for key in ("status", "returncode")},
            "rebuild": {key: rebuild[key] for key in
                        ("status", "returncode", "reason") if key in rebuild},
            "driver": driver["payload"],
            "comparison": comparison,
        }
        if keep:
            payload["bundle_dir"] = str(bundle_dir)
        return payload
    finally:
        if owned and not keep:
            shutil.rmtree(root, ignore_errors=True)


def write_evidence(path: Path, payload: dict) -> str:
    """写证据 JSON 并返回**文件字节**的 SHA-256（索引里的值与磁盘一致）。"""
    import hashlib

    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True,
                      allow_nan=False)
    data = (text + "\n").encode("utf-8")
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()
