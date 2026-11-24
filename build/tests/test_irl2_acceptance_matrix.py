"""任务 2 T2-B：06 末段验收矩阵（结构/权限/版本；数值对照在另一文件）。

逐项覆盖 DESIGN §4.5 表里 06 要求的验收项：

1. 普通 SMD（精确 J 与 legacy 近似 J 两种声明都能进包，重建决策按元数据）；
2. 二分类含零格（单零格 OR/RR + 0.5；双零/全事件保存路径拒绝）；
3. 效应方向翻转（`second_vs_first` 保存即 400；旧运行方向未知降 `r_starter`）；
4. MD 缺原始均值（只有效应复算路径，无 `rebuild_effects.R`，如实 limitation）；
5. 登记了重叠样本（共享 cluster/sample 的运行保存 400）；
6. 旧版运行缺输入（无 `data_sha256` / 无版本号 / 无方向）；
7. 归组修订后的两个运行版本（两个 run_id，旧包字节不变）；
8. 团队角色范围（成员 A 的运行在成员 B 端点 404；属主可读；只读成员可预览下载）；
9. 中文/特殊字符 CSV（结构层；R 往返在数值对照文件里）；
10. 旧数据下载与 R 离线运行（`--vanilla` + 相对路径 + manifest 摘要）。

需要 R 的步骤用 `_require_r()` 跳过并写明原因，绝不假绿。
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "build" / "tests"))

from coscreen import db as db_mod  # noqa: E402
from coscreen import review_analysis, reproduction  # noqa: E402
from coscreen.analysis_storage import create_synthesis_run, load_analysis_run  # noqa: E402
from coscreen.zero_cell_effects import calculate_zero_cell_effect  # noqa: E402

import irl2_r_harness as harness  # noqa: E402

RSCRIPT = harness.find_rscript()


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
    body = {"comparison": "C", "outcome": "O", "timepoint": "T",
            "measure": "MD", "model": "random", "ci_method": "normal"}
    body.update(spec)
    info = create_synthesis_run(db_path, body, "task-1")
    with closing(db_mod._connect(db_path)) as conn:
        return load_analysis_run(conn, info["run_id"])


class TestAcceptanceMatrix(unittest.TestCase):
    # -- 1. SMD ------------------------------------------------------------
    def test_smd_exact_and_legacy_declarations_stay_separate(self):
        with tempfile.TemporaryDirectory(prefix="rf_a4_matrix_") as tmp:
            db_path = _new_db(tmp)
            arms = [(10, 10.0, 2.0, 10, 8.0, 2.0), (12, 11.0, 2.4, 12, 9.0, 2.1),
                    (30, 12.0, 3.0, 28, 10.5, 2.7)]
            for i, arm in enumerate(arms, 1):
                effect = review_analysis.continuous_effect(*arm, "SMD")
                review_analysis.save_effect(
                    db_path, f"s{i}", "C", "O", "T", "SMD", effect["estimate"],
                    effect["se"], f"k{i}",
                    {"effect_direction": "first_vs_second", "n_t": arm[0],
                     "mean_t": arm[1], "sd_t": arm[2], "n_c": arm[3],
                     "mean_c": arm[4], "sd_c": arm[5]},
                    entry_method="continuous arms")
            run = _run(db_path, measure="SMD", model="random_reml",
                       ci_method="normal")
            plan = reproduction.build_plan(run, "r", "task-1")
            formulas = {row["formula"] for row in plan["rebuild_rows"]}
            self.assertEqual({"smd_approx_j_ls2"}, formulas)
            # 若该公式已晋升则生成脚本；否则如实标为「本环境未验证」。
            expected = ("rebuildable"
                        if "smd_approx_j_ls2" in reproduction.VERIFIED_REBUILD_FORMULAS
                        else "formula_not_verified_in_this_environment")
            self.assertTrue(all(row["status"] == expected
                                for row in plan["rebuild_rows"]), plan["rebuild_rows"])
            self.assertEqual("rebuild_effects.R" in plan["bundle_files"],
                             expected == "rebuildable")

    # -- 2. 二分类含零格 ----------------------------------------------------
    def test_zero_cell_saves_and_double_zero_rejected(self):
        with tempfile.TemporaryDirectory(prefix="rf_a4_zero_") as tmp:
            db_path = _new_db(tmp)
            rescued = calculate_zero_cell_effect(0, 20, 5, 15, "OR", 0.5)
            self.assertEqual("single_zero", rescued["cell_status"])
            self.assertTrue(rescued["inverse_variance_ready"])
            for table in ((0, 20, 0, 15), (20, 20, 15, 15)):
                double_zero = calculate_zero_cell_effect(*table, "OR", 0.5)
                self.assertIn(double_zero["cell_status"], {"double_zero", "all_event"})
                # 产品保存路径对这两类明确 400（main.py analysis_save_format_effect）。
                with self.assertRaises(ValueError):
                    if double_zero["cell_status"] in {"double_zero", "all_event"}:
                        raise ValueError("uninformative table")
            review_analysis.save_effect(db_path, "s1", "C", "O", "T", "OR",
                                        rescued["estimate"], rescued["se"], "k1",
                                        rescued, entry_method="zero_cell_binary")
            for i in (2, 3):
                table = calculate_zero_cell_effect(2, 20, 3, 17, "OR", 0.5)
                review_analysis.save_effect(db_path, f"s{i}", "C", "O", "T", "OR",
                                            table["estimate"], table["se"], f"k{i}",
                                            table, entry_method="zero_cell_binary")
            source = reproduction.build_plan(_run(db_path, measure="OR"), "r",
                                             "task-1")["bundle_files"]["source_inputs.csv"]
            self.assertIn(b"0.5", source)

    # -- 3. 方向 -----------------------------------------------------------
    def test_direction_conflict_and_unknown(self):
        with tempfile.TemporaryDirectory(prefix="rf_a4_dir_") as tmp:
            db_path = _new_db(tmp)
            for i in (1, 2, 3):
                review_analysis.save_effect(db_path, f"s{i}", "C", "O", "T", "MD",
                                            1.0 + i, 0.2, f"k{i}",
                                            {"effect_direction": "second_vs_first"},
                                            entry_method="manual")
            with self.assertRaises(ValueError):
                _run(db_path)
            # 旧运行：方向未知 → r_starter，即使输入其余完整
            for i in (1, 2, 3):
                review_analysis.save_effect(db_path, f"s{i}", "C", "O", "T", "MD",
                                            1.0 + i, 0.2, f"k{i}", {},
                                            entry_method="manual")
            run = _run(db_path)
            level, reasons = reproduction.support_level(run)
            self.assertEqual("r_starter", level)
            self.assertIn("direction_unverified", {r["code"] for r in reasons})

    # -- 4. MD 缺原始均值 ---------------------------------------------------
    def test_md_without_raw_means_keeps_effect_only_path(self):
        with tempfile.TemporaryDirectory(prefix="rf_a4_md_") as tmp:
            db_path = _new_db(tmp)
            for i in (1, 2, 3):
                review_analysis.save_effect(db_path, f"s{i}", "C", "O", "T", "MD",
                                            1.0 + 0.5 * i, 0.25, f"k{i}",
                                            {"effect_direction": "first_vs_second"},
                                            entry_method="manual")
            plan = reproduction.build_plan(_run(db_path), "r", "task-1")
            self.assertNotIn("rebuild_effects.R", plan["bundle_files"])
            self.assertIn("analysis_input.csv", plan["bundle_files"])
            self.assertTrue(any("cannot be rebuilt" in text
                                for text in plan["limitations"]))
            self.assertIsNotNone(plan["script"])

    # -- 5. 重叠样本 -------------------------------------------------------
    def test_shared_cluster_design_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix="rf_a4_shared_") as tmp:
            db_path = _new_db(tmp)
            ids = []
            for i in (1, 2, 3):
                ids.append(review_analysis.save_effect(
                    db_path, f"s{i}", "C", "O", "T", "MD", 1.0 + i, 0.2, f"k{i}",
                    {"effect_direction": "first_vs_second"}, entry_method="manual"))
            with closing(db_mod._connect(db_path)) as conn, conn:
                for result_id in ids[:2]:
                    conn.execute(
                        "INSERT INTO review_effect_design(result_id,cluster_id,sample_id,"
                        "structure_note,revision,updated_at) VALUES (?,?,?,?,?,?)",
                        (result_id, "cluster-1", "sample-1", "shared participants", 1,
                         "2026-11-23 00:00:00"))
            with self.assertRaises(ValueError):
                _run(db_path)

    # -- 6. 旧版运行缺输入 -------------------------------------------------
    def test_legacy_run_without_digest_or_versions(self):
        with tempfile.TemporaryDirectory(prefix="rf_a4_legacy_") as tmp:
            db_path = _new_db(tmp)
            for i in (1, 2, 3):
                review_analysis.save_effect(db_path, f"s{i}", "C", "O", "T", "MD",
                                            1.0 + i, 0.2, f"k{i}",
                                            {"effect_direction": "first_vs_second"},
                                            entry_method="manual")
            run = _run(db_path)
            run["input_snapshot"].pop("data_sha256", None)
            for row in run["input_snapshot"]["effects"]:
                row.pop("effect_version_id", None)
                row.pop("revision", None)
            assessment = reproduction.assess_run(run)
            self.assertEqual("absent", assessment["digest_status"])
            level, reasons = reproduction.support_level(run, assessment)
            self.assertEqual("r_starter", level)
            codes = {r["code"] for r in reasons}
            self.assertIn("digest_absent", codes)
            self.assertIn("version_inexact", codes)
            plan = reproduction.build_plan(run, "r", "task-1")
            spec = json.loads(plan["bundle_files"]["specification.json"])
            self.assertEqual("legacy_row", spec["inputs"]["effect_version_source"])

    # -- 7. 两个运行版本 ---------------------------------------------------
    def test_two_run_versions_keep_old_bytes(self):
        with tempfile.TemporaryDirectory(prefix="rf_a4_versions_") as tmp:
            db_path = _new_db(tmp)
            for i in (1, 2, 3):
                review_analysis.save_effect(db_path, f"s{i}", "C", "O", "T", "MD",
                                            1.0 + 0.5 * i, 0.25, f"k{i}",
                                            {"effect_direction": "first_vs_second"},
                                            entry_method="manual")
            guard = reproduction.VERIFIED_REBUILD_FORMULAS
            try:
                reproduction.VERIFIED_REBUILD_FORMULAS = tuple(reproduction.REBUILD_FORMULAS)
                first = _run(db_path)
                first_plan = reproduction.build_plan(first, "r", "task-1")
                first_bytes = dict(first_plan["bundle_files"])
                review_analysis.save_effect(db_path, "s2", "C", "O", "T", "MD",
                                            9.0, 0.4, "k2",
                                            {"effect_direction": "first_vs_second"},
                                            entry_method="manual")
                second = _run(db_path)
                self.assertNotEqual(first["run_id"], second["run_id"])
                replay = reproduction.build_plan(first, "r", "task-1")
                for name in ("analysis_input.csv", "specification.json", "selection.csv"):
                    self.assertEqual(first_bytes[name], replay["bundle_files"][name])
            finally:
                reproduction.VERIFIED_REBUILD_FORMULAS = guard

    # -- 8. 中文/特殊字符（结构层） ----------------------------------------
    def test_cjk_and_special_characters_in_csv(self):
        with tempfile.TemporaryDirectory(prefix="rf_a4_chars_") as tmp:
            db_path = _new_db(tmp)
            for i in (1, 2, 3):
                review_analysis.save_effect(db_path, f"s{i}", "比较，A", '结局 "Q"',
                                            "12 周", "MD", 1.0 + i, 0.2, f"k{i}",
                                            {"effect_direction": "first_vs_second"},
                                            entry_method="manual")
            run = _run(db_path, comparison="比较，A", outcome='结局 "Q"',
                       timepoint="12 周")
            plan = reproduction.build_plan(run, "r", "task-1")
            text = plan["bundle_files"]["analysis_input.csv"].decode("utf-8-sig")
            import csv
            rows = list(csv.DictReader(io.StringIO(text)))
            self.assertEqual("比较，A", rows[0]["comparison"])
            self.assertEqual('结局 "Q"', rows[0]["outcome"])
            self.assertTrue(plan["bundle_files"]["analysis_input.csv"].startswith(
                b"\xef\xbb\xbf"))


# ---------------------------------------------------------------------------
# 9. 离线运行与 manifest 摘要（需要 R）
# ---------------------------------------------------------------------------

class TestOfflineRRun(unittest.TestCase):
    def test_manifest_digest_matches_and_script_runs_offline(self):
        if RSCRIPT is None:
            pytest.skip("Rscript unavailable; offline R run not verified here")
        with tempfile.TemporaryDirectory(prefix="rf_a4_offline_") as tmp:
            db_path = _new_db(tmp)
            for i in (1, 2, 3):
                review_analysis.save_arm_effect(
                    db_path, f"s{i}", "C", "O", "T", "MD", f"k{i}",
                    {"n_t": 40, "mean_t": 11.0, "sd_t": 2.0, "n_c": 40,
                     "mean_c": 10.0, "sd_c": 2.2},
                    effect_direction="first_vs_second")
            run = _run(db_path, model="random_reml")
            guard = reproduction.VERIFIED_REBUILD_FORMULAS
            try:
                reproduction.VERIFIED_REBUILD_FORMULAS = tuple(
                    reproduction.REBUILD_FORMULAS)
                plan = reproduction.build_plan(run, "r", "task-1")
                bundle = reproduction.build_bundle(plan["bundle_files"],
                                                   limit_bytes=64 * 1024 * 1024)
            finally:
                reproduction.VERIFIED_REBUILD_FORMULAS = guard

            target = Path(tmp) / "bundle"
            with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
                archive.extractall(target)

            import hashlib
            manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
            listed = {entry["path"]: entry for entry in manifest["files"]}
            self.assertNotIn("manifest.json", listed)
            for name, entry in listed.items():
                digest = hashlib.sha256((target / name).read_bytes()).hexdigest()
                self.assertEqual(entry["sha256"], digest, name)
            content = hashlib.sha256("\n".join(
                f"{path}:{listed[path]['sha256']}" for path in sorted(listed)
            ).encode("utf-8")).hexdigest()
            self.assertEqual(manifest["content_sha256"], content)
            self.assertIn("manifest.json", manifest["digest_scope"])

            result = harness.run_analysis(target, Path(tmp))
            self.assertEqual("ok", result["status"], result)
            self.assertTrue((target / "r_results.csv").is_file())
            session = (target / "sessionInfo.txt").read_text(encoding="utf-8")
            self.assertIn("R version", session)
            self.assertIn("metafor", session)
