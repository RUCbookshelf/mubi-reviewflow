#!/usr/bin/env python3
"""Regenerate the A4 independent-R comparison evidence (task 2).

This is the tool behind ``build/tests/fixtures/irl2/r-evidence/*.json``. It is
committed so that anyone holding the repository can reproduce the evidence that
the promotion tables (``coscreen.reproduction.VERIFIED_PROFILES`` and
``VERIFIED_REBUILD_FORMULAS``) point at.

Usage (paths are always arguments; nothing about this machine is hard-coded)::

    python -X utf8 -I -B build/tests/irl2_make_evidence.py \
        --repo <path-to-this-checkout> --out <empty-output-directory>

``--repo`` defaults to the checkout this file lives in; ``--out`` defaults to a
fresh temporary directory so a plain run never writes into the repository.
``--keep`` keeps the per-case scratch databases and bundle directories under
``--out`` for inspection.

Behaviour:

- each case builds a real bundle with ``coscreen.reproduction.build_plan``,
  runs it in the **local R** (``REVIEWFLOW_RSCRIPT`` or the harness discovery),
  and compares the shipped script, the independent driver and the rebuild script
  against the saved pilot result;
- a case whose comparison fails is written with ``status`` ``failed`` and the
  run keeps going (the evidence records the truth; it is not silently dropped);
- ``index.json`` records each file's SHA-256 and whether the shape is referenced
  by the current promotion table (``promoted``);
- ``run_id`` and ``generated_at`` are the only intentionally volatile fields.

The generator promotes every registered rebuild formula for the duration of the
run so that ``rebuild_effects.R`` executes for each shape it can express; the
shipping table is reviewed separately and each id must trace to a passing
``rebuild_summary`` in the evidence (see ``test_irl2_r_evidence.py``).
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import tempfile
import zipfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=None,
                        help="checkout root (default: the repository containing this file)")
    parser.add_argument("--out", type=Path, default=None,
                        help="output directory (default: a fresh temporary directory)")
    parser.add_argument("--keep", action="store_true",
                        help="keep per-case scratch data under the output directory")
    parser.add_argument("--only", default=None,
                        help="comma-separated case names to regenerate")
    return parser.parse_args(argv)


ARGS = _parse_args(sys.argv[1:] if __name__ == "__main__" else [])
REPO = (ARGS.repo or Path(__file__).resolve().parents[2]).resolve()
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "build" / "tests"))

from coscreen import db, review_analysis, reproduction  # noqa: E402
from coscreen.analysis_storage import create_synthesis_run, load_analysis_run  # noqa: E402
from coscreen.smd_contract import calculate_hedges_g  # noqa: E402
from coscreen.zero_cell_effects import calculate_zero_cell_effect  # noqa: E402

import irl2_r_harness as harness  # noqa: E402


def evidence_review(run: dict) -> dict:
    """证据记录里的复核状态块（D2-29 联验）。

    证据文件由保存运行的字段生成：review_status / review_reason 原样
    带出；旧运行缺键按 ``current``；读复核状态表出错（``review_status_unknown``）
    如实标 ``unknown``，不写成 ``current``。"""
    from coscreen.reproduction import review_fields
    return review_fields(run)


def new_db(tmp: str) -> str:
    path = os.path.join(tmp, "t.db")
    db.init_db(path)
    with closing(db._connect(path)) as conn, conn:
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


def run_for(db_path: str, spec: dict) -> dict:
    info = create_synthesis_run(db_path, dict(spec), "task-1")
    with closing(db._connect(db_path)) as conn:
        return load_analysis_run(conn, info["run_id"])


def build(run: dict) -> tuple[bytes, dict]:
    plan = reproduction.build_plan(run, "r", "task-1")
    return reproduction.build_bundle(plan["bundle_files"],
                                     limit_bytes=64 * 1024 * 1024), plan


def md_manual(db_path: str, values) -> None:
    for i, (est, se) in enumerate(values, 1):
        review_analysis.save_effect(db_path, f"s{i}", "C", "O", "T", "MD", est, se,
                                    f"k{i}", {"effect_direction": "first_vs_second"},
                                    entry_method="manual")


def md_arms(db_path: str, values) -> None:
    for i, (mt, sdt, mc, sdc) in enumerate(values, 1):
        review_analysis.save_arm_effect(
            db_path, f"s{i}", "C", "O", "T", "MD", f"k{i}",
            {"n_t": 40, "mean_t": mt, "sd_t": sdt, "n_c": 40, "mean_c": mc,
             "sd_c": sdc}, effect_direction="first_vs_second")


def or_zero(db_path: str, tables) -> None:
    for i, table in enumerate(tables, 1):
        result = calculate_zero_cell_effect(*table, "OR", 0.5, source_key=f"k{i}")
        review_analysis.save_effect(db_path, f"s{i}", "C", "O", "T", "OR",
                                    result["estimate"], result["se"], f"k{i}",
                                    result, entry_method="zero_cell_binary")


def rr_zero(db_path: str, tables) -> None:
    for i, table in enumerate(tables, 1):
        result = calculate_zero_cell_effect(*table, "RR", 0.5, source_key=f"k{i}")
        review_analysis.save_effect(db_path, f"s{i}", "C", "O", "T", "RR",
                                    result["estimate"], result["se"], f"k{i}",
                                    result, entry_method="zero_cell_binary")


def binary_plain(db_path: str, tables, measure: str) -> None:
    """No zero cells, no continuity correction: the plain ``binary_<m>_iv`` path."""
    for i, (a, n1, c, n2) in enumerate(tables, 1):
        review_analysis.save_arm_effect(
            db_path, f"s{i}", "C", "O", "T", measure, f"k{i}",
            {"events_t": a, "total_t": n1, "events_c": c, "total_c": n2},
            effect_direction="first_vs_second")


def smd_exact(db_path: str, arms) -> None:
    for i, arm in enumerate(arms, 1):
        effect = calculate_hedges_g(
            "independent_summary_stats",
            {"n_t": arm[0], "mean_t": arm[1], "sd_t": arm[2],
             "n_c": arm[3], "mean_c": arm[4], "sd_c": arm[5]},
            effect_direction="first_vs_second")
        review_analysis.save_effect(db_path, f"s{i}", "C", "O", "T", "SMD",
                                    effect["estimate"], effect["se"], f"k{i}",
                                    effect["input_data"],
                                    entry_method=effect["entry_method"])


def smd_approx(db_path: str, arms) -> None:
    for i, arm in enumerate(arms, 1):
        effect = review_analysis.continuous_effect(*arm, "SMD")
        review_analysis.save_effect(
            db_path, f"s{i}", "C", "O", "T", "SMD", effect["estimate"], effect["se"],
            f"k{i}", {"effect_direction": "first_vs_second", "n_t": arm[0],
                      "mean_t": arm[1], "sd_t": arm[2], "n_c": arm[3],
                      "mean_c": arm[4], "sd_c": arm[5]},
            entry_method="continuous arms")


SIX = [(0.20, 0.04), (0.90, 0.05), (-0.10, 0.06), (1.20, 0.08),
       (0.30, 0.03), (0.75, 0.05)]
# High between-study heterogeneity: HKSJ s2 = 5.35 > 1, so the upward scaling
# actually fires and the prediction interval uses the scaled standard error.
# (Symmetrical +/-1.5 data with equal variances yields s2 == 1 exactly, which
# would make the scaling indistinguishable from the floor.)
HETERO = [(0.0, 0.1), (0.2, 0.1), (0.4, 0.15), (0.6, 0.2), (4.0, 0.6)]
# One study's weight dwarfs the other (variance ratio 1e16): the plain
# c = W - sum(w^2)/W cancels away, so the script must take the branch that forms
# the largest weight's share from the other weights. metafor's own DL estimate
# drifts here; it is kept in the record as driver.metafor.tau2. Where it drifts
# to depends on the platform and its BLAS, and so do the values metafor derives
# from it, so the regeneration check only asks whether metafor's own fit values
# there are numbers (test_irl2_r_evidence.py).
CONCENTRATED = [(0.0, 1e-8), (2.0, 1.0)]
SMD_ARMS = [(10, 10.0, 2.0, 10, 8.0, 2.0), (12, 11.0, 2.4, 12, 9.0, 2.1),
            (30, 12.0, 3.0, 28, 10.5, 2.7)]
ZERO_OR = [(0, 20, 5, 15), (2, 20, 3, 17), (1, 25, 4, 25)]
PLAIN_OR = [(5, 20, 3, 18), (8, 25, 4, 21), (11, 30, 7, 28), (6, 22, 2, 20)]
PLAIN_RR = [(4, 30, 3, 30), (7, 32, 5, 31), (9, 40, 6, 40)]

CASES = [
    ("fixed-normal", lambda p: md_manual(p, [(1.0, 0.2), (1.4, 0.25), (0.9, 0.3),
                                            (1.8, 0.35)]),
     {"model": "fixed", "ci_method": "normal"}, "MD"),
    ("dl-normal", lambda p: md_manual(p, SIX), {"model": "random", "ci_method": "normal"}, "MD"),
    ("pm-normal", lambda p: md_manual(p, SIX), {"model": "random_pm", "ci_method": "normal"}, "MD"),
    ("reml-normal", lambda p: md_manual(p, SIX),
     {"model": "random_reml", "ci_method": "normal"}, "MD"),
    ("dl-hksj", lambda p: md_manual(p, SIX), {"model": "random", "ci_method": "hksj"}, "MD"),
    ("pm-hksj", lambda p: md_manual(p, SIX), {"model": "random_pm", "ci_method": "hksj"}, "MD"),
    ("reml-hksj", lambda p: md_manual(p, SIX),
     {"model": "random_reml", "ci_method": "hksj"}, "MD"),
    ("dl-hksj-hetero", lambda p: md_manual(p, HETERO),
     {"model": "random", "ci_method": "hksj"}, "MD"),
    ("dl-normal-concentrated", lambda p: md_manual(p, CONCENTRATED),
     {"model": "random", "ci_method": "normal"}, "MD"),
    ("smd-exact-reml", lambda p: smd_exact(p, SMD_ARMS),
     {"measure": "SMD", "model": "random_reml", "ci_method": "normal"}, "SMD"),
    ("smd-approx-reml", lambda p: smd_approx(p, SMD_ARMS),
     {"measure": "SMD", "model": "random_reml", "ci_method": "normal"}, "SMD"),
    ("or-zero-cell-dl-hksj", lambda p: or_zero(p, ZERO_OR),
     {"measure": "OR", "model": "random", "ci_method": "hksj"}, "OR"),
    ("or-zero-cell-pm-normal", lambda p: or_zero(p, ZERO_OR),
     {"measure": "OR", "model": "random_pm", "ci_method": "normal"}, "OR"),
    ("or-no-zero-cell-dl-hksj", lambda p: binary_plain(p, PLAIN_OR, "OR"),
     {"measure": "OR", "model": "random", "ci_method": "hksj"}, "OR"),
    ("rr-zero-cell-reml-normal", lambda p: rr_zero(p, [(0, 30, 4, 30), (3, 30, 7, 30),
                                                       (5, 40, 6, 40)]),
     {"measure": "RR", "model": "random_reml", "ci_method": "normal"}, "RR"),
    ("rr-no-zero-cell-reml-normal", lambda p: binary_plain(p, PLAIN_RR, "RR"),
     {"measure": "RR", "model": "random_reml", "ci_method": "normal"}, "RR"),
    ("md-summary-arms-reml", lambda p: md_arms(p, [(11.0, 2.0, 10.0, 2.2),
                                                   (12.0, 2.1, 11.0, 2.3),
                                                   (13.0, 2.2, 12.0, 2.4)]),
     {"model": "random_reml", "ci_method": "normal"}, "MD"),
]


def case_cjk(db_path: str) -> None:
    for i in (1, 2, 3):
        review_analysis.save_arm_effect(
            db_path, f"s{i}", "比较，A", '结局 "Q"', "12 周", "MD", f"k{i}",
            {"n_t": 30, "mean_t": 11.0 + i, "sd_t": 2.0 + 0.1 * i, "n_c": 30,
             "mean_c": 10.0 + i, "sd_c": 2.0},
            effect_direction="first_vs_second")


CASES.append(("cjk-md-reml", case_cjk, {"model": "random_reml", "ci_method": "normal"},
              "MD"))


def strip_driver(payload: dict) -> dict:
    """Drop the bundle-directory basename so evidence is path-free."""
    payload = dict(payload)
    payload.pop("bundle_dir_basename", None)
    return payload


def promoted_for(case_name: str) -> bool:
    target = f"{case_name}.json"
    return any(Path(entry[10]).name == target for entry in reproduction.VERIFIED_PROFILES)


def rebuild_formulas_for(run: dict) -> list[str]:
    rows = reproduction.rebuild_rows(run["input_snapshot"]["effects"])
    return sorted({row["formula"] for row in rows if row.get("formula")})


def main() -> int:
    out_dir = (ARGS.out or Path(tempfile.mkdtemp(prefix="irl2_evidence_"))).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    scratch_root = out_dir / "_scratch"
    scratch_root.mkdir(exist_ok=True)
    requested = ({name.strip() for name in ARGS.only.split(",") if name.strip()}
                 if ARGS.only else None)

    # Generation promotes every registered rebuild formula so the shipped
    # rebuild script runs for each expressible shape; promotion in the product
    # table is a separate review step justified by the evidence written here.
    guard = reproduction.VERIFIED_REBUILD_FORMULAS
    reproduction.VERIFIED_REBUILD_FORMULAS = tuple(reproduction.REBUILD_FORMULAS)
    index: list[dict] = []
    failures: list[str] = []
    try:
        for name, seed, spec, measure in CASES:
            if requested is not None and name not in requested:
                continue
            tmp = tempfile.mkdtemp(prefix="a4ev_", dir=str(scratch_root))
            db_path = new_db(tmp)
            seed(db_path)
            base = {"comparison": "C", "outcome": "O", "timepoint": "T"}
            if "measure" not in spec:
                base["measure"] = measure
            base.update(spec)
            if name == "cjk-md-reml":
                base.update({"comparison": "比较，A", "outcome": '结局 "Q"',
                             "timepoint": "12 周"})
            run = run_for(db_path, base)
            bundle, plan = build(run)
            archive = Path(tmp) / "b.zip"
            archive.write_bytes(bundle)
            with zipfile.ZipFile(archive) as handle:
                handle.extractall(Path(tmp) / "dir")
            result = harness.run_r_comparison(bundle)
            status = result["status"]
            if status != "passed":
                failures.append(f"{name}: {status}")

            comparison = result.get("comparison") or {}
            evidence = {
                "schema": "reviewflow.reproduction.evidence/1",
                "case": name,
                "run_id": run["run_id"],
                "snapshot_hash": run["input_snapshot"].get("data_sha256"),
                "support_level": plan["support_level"],
                "algorithm_version": run["specification"]["algorithm_version"],
                "measure": base["measure"],
                "model": base["model"],
                "ci_method": base["ci_method"],
                # Evidence shape, derived from the run snapshot, not from the
                # promotion table: this is what a promotion key must match.
                "shape": reproduction.run_shape(run),
                "script_version": reproduction.SCRIPT_VERSION,
                "rebuild_script_version": (reproduction.REBUILD_SCRIPT_VERSION
                                           if "rebuild_effects.R" in plan["bundle_files"]
                                           else None),
                "rebuild_formulas": rebuild_formulas_for(run),
                "promoted": promoted_for(name),
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "environment": {
                    "r": (result.get("driver") or {}).get("r_version"),
                    "metafor": (result.get("driver") or {}).get("metafor_version"),
                    "locale": (result.get("driver") or {}).get("locale"),
                    "os": f"{platform.system()} ({platform.machine()})",
                },
                "status": status,
                "summary": comparison.get("summary"),
                "driver_summary": comparison.get("driver_summary"),
                "rebuild_summary": comparison.get("rebuild_summary"),
                "hksj_crosscheck": ([{key: row[key] for key in
                                      ("item", "abs_diff", "rel_diff",
                                       "tolerance_profile", "pass")}
                                     for row in (comparison.get("hksj_crosscheck") or [])]
                                    or None),
                "branch": comparison.get("branch"),
                # D2-29：复核状态随证据记录带出（待复核/未知如实标）。
                "review": evidence_review(run),
                "items": [{key: row[key] for key in
                           ("item", "abs_diff", "rel_diff", "tolerance_profile",
                            "tolerance_abs", "tolerance_rel", "pass", "status")}
                          for row in (comparison.get("results") or [])],
                "driver_items": [{key: row[key] for key in
                                  ("item", "abs_diff", "rel_diff", "tolerance_profile",
                                   "pass", "status")}
                                 for row in (comparison.get("driver") or [])],
                "driver": strip_driver(result.get("driver") or {}),
            }
            path = out_dir / f"{name}.json"
            digest = harness.write_evidence(path, evidence)
            index.append({"case": name, "path": path.name, "sha256": digest,
                          "status": status, "promoted": evidence["promoted"],
                          "shape": evidence["shape"],
                          "summary": evidence["summary"]})
            print("ok" if status == "passed" else "FAILED", name, status,
                  "max_rel", (evidence["summary"] or {}).get("max_rel_diff"))
    finally:
        reproduction.VERIFIED_REBUILD_FORMULAS = guard

    index_path = out_dir / "index.json"
    index_path.write_bytes(
        (json.dumps({"schema": "reviewflow.reproduction.evidence-index/1",
                     "generated_at": datetime.now(timezone.utc).isoformat(),
                     "cases": index}, ensure_ascii=False, indent=2,
                    sort_keys=True) + "\n").encode("utf-8"))

    if not ARGS.keep:
        import shutil

        shutil.rmtree(scratch_root, ignore_errors=True)
    if failures:
        print("FAILURES:", "; ".join(failures), file=sys.stderr)
        return 1
    print(f"wrote {len(index)} evidence files to {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
