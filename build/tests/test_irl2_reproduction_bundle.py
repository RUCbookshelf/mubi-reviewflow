"""任务 2 T2-A：复算评估、支持等级、包内文件与确定性 ZIP 的合同钉。

对应 DESIGN §4.5 属于本阶段的用例（接口形状层由
``test_irl2_reproduction_api.py`` 覆盖；逐项数值的 R 对照留给 T2-B）：

- 四档支持等级判定（``reproducible_pilot`` / ``r_starter`` / ``data_only`` /
  ``unavailable``）与 ``support_reasons`` 稳定码；
- 损坏快照（JSON 不可解析、摘要缺失/不符）；
- 旧运行缺输入（无版本号、方向未确认、effects 为空）；
- 归组修订后的两个运行版本：两个 ``run_id``、旧包内容不随新运行变化、
  ``selection.csv`` 不补当前决策；
- 团队角色范围之外的鉴权在 API 层钉（本文件只钉纯函数不泄露其它任务数据）；
- 中文/特殊字符的 CSV（逗号、引号、换行、前导零、长整数）；
- 包的确定性与 8 MiB 上限；
- 脚本模板只替换枚举、无自由文本插值。

全部用合成 run 字典或临时库，不触碰真实任务数据。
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

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from coscreen import review_analysis  # noqa: E402
from coscreen import reproduction  # noqa: E402
from coscreen.analysis_storage import create_synthesis_run, load_analysis_run  # noqa: E402
from coscreen.db import _connect, init_db  # noqa: E402
from coscreen.reproduction_bundle import (  # noqa: E402
    MAX_BUNDLE_BYTES,
    BundleTooLarge,
    build_bundle,
)

_SPEC = {"comparison": "Treatment vs Control", "outcome": "Pain score",
         "timepoint": "12 weeks", "measure": "MD", "model": "random_reml",
         "ci_method": "normal"}


def _run_from_db(db_path: str, spec: dict | None = None, project_id: str = "task-1") -> dict:
    info = create_synthesis_run(db_path, dict(spec or _SPEC), project_id)
    with closing(_connect(db_path)) as conn:
        run = load_analysis_run(conn, info["run_id"])
    assert run is not None
    return run


class _DbCase(unittest.TestCase):
    """自建临时库（三研究、带方向的 MD 效应）。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="rf_irl2_rep_")
        self.db = os.path.join(self._tmp.name, "t.db")
        init_db(self.db)
        with closing(_connect(self.db)) as conn, conn:
            for i in (1, 2, 3):
                conn.execute("INSERT INTO review_studies(id,label) VALUES (?,?)",
                             (f"s{i}", f"Study {i}"))
                conn.execute(
                    "INSERT INTO articles(zotero_key,title,authors,journal,year,doi,url) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (f"k{i}", f"Synthetic report {i}", "Author A", "Journal", 2020 + i, "", ""))
                conn.execute("INSERT INTO review_reports(zotero_key,study_id) VALUES (?,?)",
                             (f"k{i}", f"s{i}"))
        for i in (1, 2, 3):
            review_analysis.save_effect(
                self.db, f"s{i}", _SPEC["comparison"], _SPEC["outcome"], _SPEC["timepoint"],
                "MD", 1.0 + 0.5 * i, 0.2, f"k{i}",
                {"effect_direction": "first_vs_second", "n_t": 40, "mean_t": 10.0 + i,
                 "sd_t": 2.0, "n_c": 40, "mean_c": 9.0 + i, "sd_c": 2.2},
                entry_method="continuous arms", source_locator=f"Table {i}")

    def tearDown(self) -> None:
        self._tmp.cleanup()


class SupportLevelTests(_DbCase):
    """四档等级 + 理由码。"""

    def test_complete_run_without_verified_profile_is_r_starter(self):
        """``VERIFIED_PROFILES`` 本阶段为空：即使输入完整也只能是 R 起步脚本。"""
        run = _run_from_db(self.db)
        assessment = reproduction.assess_run(run)
        self.assertEqual("complete", assessment["input_status"])
        self.assertEqual("verified", assessment["digest_status"])
        level, reasons = reproduction.support_level(run, assessment)
        self.assertEqual("r_starter", level)
        codes = {reason["code"] for reason in reasons}
        self.assertIn("profile_not_verified", codes)
        self.assertIn("digest_verified", codes)

    def test_verified_profile_promotes_only_complete_runs(self):
        """把该 profile 临时登记进已验证表，完整运行才升为 ``reproducible_pilot``。"""
        run = _run_from_db(self.db)
        assessment = reproduction.assess_run(run)
        key = (assessment["algorithm_version"], assessment["measure"],
               assessment["model"], assessment["ci_method"],
               reproduction.SCRIPT_VERSION)
        saved = reproduction.VERIFIED_PROFILES
        try:
            reproduction.VERIFIED_PROFILES = (key,)
            level, reasons = reproduction.support_level(run, assessment)
            self.assertEqual("reproducible_pilot", level)
            self.assertIn("profile_verified", {r["code"] for r in reasons})

            partial = json.loads(json.dumps(run))
            partial["input_snapshot"]["data_sha256"] = "0" * 64
            p_assess = reproduction.assess_run(partial)
            self.assertEqual("partial", p_assess["input_status"])
            downgraded, reasons = reproduction.support_level(partial, p_assess)
            self.assertEqual("r_starter", downgraded)
            self.assertIn("digest_mismatch", {r["code"] for r in reasons})
        finally:
            reproduction.VERIFIED_PROFILES = saved

    def test_missing_effect_versions_downgrade_and_flag_inexact(self):
        """缺 ``effect_version_id``/``revision`` 的旧运行：``r_starter`` + ``version_exact`` 假。"""
        run = _run_from_db(self.db)
        for row in run["input_snapshot"]["effects"]:
            row.pop("effect_version_id", None)
            row.pop("revision", None)
        assessment = reproduction.assess_run(run)
        self.assertFalse(assessment["version_exact"])
        level, reasons = reproduction.support_level(run, assessment)
        self.assertEqual("r_starter", level)
        codes = {reason["code"] for reason in reasons}
        self.assertIn("version_inexact", codes)
        plan = reproduction.build_plan(run, "r", "task-1")
        selection = plan["bundle_files"]["selection.csv"].decode("utf-8-sig")
        self.assertIn("not_recorded_in_run_schema", selection)

    def test_direction_unverified_downgrades(self):
        """方向未确认 → ``r_starter``（DESIGN 裁定 3）。"""
        run = _run_from_db(self.db)
        for row in run["input_snapshot"]["effects"]:
            row.pop("input_data", None)
        assessment = reproduction.assess_run(run)
        self.assertFalse(assessment["direction_confirmed"])
        level, reasons = reproduction.support_level(run, assessment)
        self.assertEqual("r_starter", level)
        self.assertIn("direction_unverified", {r["code"] for r in reasons})

    def test_missing_effects_is_data_only(self):
        run = _run_from_db(self.db)
        run["input_snapshot"]["effects"] = []
        run["input_snapshot"]["n_effects"] = 0
        assessment = reproduction.assess_run(run)
        self.assertEqual("missing", assessment["input_status"])
        level, reasons = reproduction.support_level(run, assessment)
        self.assertEqual("data_only", level)
        self.assertIn("effects_missing", {r["code"] for r in reasons})
        plan = reproduction.build_plan(run, "r", "task-1")
        self.assertIsNone(plan["script"])
        self.assertNotIn("run_analysis.R", plan["bundle_files"])

    def test_corrupt_snapshot_is_unavailable_and_refuses(self):
        run = _run_from_db(self.db)
        run["input_snapshot"] = "{not json"
        run["load_error"] = "stored analysis run has unparsable JSON in: input_snapshot"
        assessment = reproduction.assess_run(run)
        self.assertEqual(["input_snapshot"], assessment["unreadable"])
        level, _ = reproduction.support_level(run, assessment)
        self.assertEqual("unavailable", level)
        with self.assertRaises(reproduction.ReproductionUnavailable) as ctx:
            reproduction.build_plan(run, "r", "task-1")
        self.assertEqual({"unreadable": ["input_snapshot"]}, ctx.exception.params)

    def test_complex_model_family_is_data_only(self):
        """GLS 运行只给数据与参数（DESIGN 裁定 7）。"""
        run = _run_from_db(self.db)
        run["specification"]["model_scope"] = \
            "fixed_gls_with_supplied_total_covariance"
        run["specification"]["algorithm_version"] = "fixed_gls_cluster_robust_v1"
        assessment = reproduction.assess_run(run)
        self.assertEqual("dependent_gls", assessment["model_family"])
        level, reasons = reproduction.support_level(run, assessment)
        self.assertEqual("data_only", level)
        self.assertIn("model_out_of_phase1", {r["code"] for r in reasons})
        plan = reproduction.build_plan(run, "r", "task-1")
        self.assertIsNone(plan["script"])

    def test_measure_outside_phase1_is_data_only(self):
        run = _run_from_db(self.db)
        run["specification"]["measure"] = "RD"
        level, reasons = reproduction.support_level(run)
        self.assertEqual("data_only", level)
        self.assertIn("measure_out_of_phase1", {r["code"] for r in reasons})

    def test_scope_mismatch_raises(self):
        run = _run_from_db(self.db, project_id="other-task")
        with self.assertRaises(reproduction.ReproductionScopeMismatch) as ctx:
            reproduction.build_plan(run, "r", "task-1")
        self.assertEqual("analysis_run_scope_mismatch", ctx.exception.code)

    def test_missing_project_id_is_accepted_with_unverified_scope(self):
        """rob_v2 历史运行没有 ``project_id``：接受并标 ``scope_verified=false``。"""
        run = _run_from_db(self.db)
        run["specification"].pop("project_id")
        plan = reproduction.build_plan(run, "r", "task-1")
        spec = json.loads(plan["bundle_files"]["specification.json"])
        self.assertFalse(spec["run"]["scope_verified"])
        self.assertFalse(spec["run"]["project_id_present"])

    def test_unsupported_language_rejected(self):
        run = _run_from_db(self.db)
        with self.assertRaises(reproduction.ReproductionLanguageUnsupported) as ctx:
            reproduction.build_plan(run, "python", "task-1")
        self.assertEqual({"language": "python"}, ctx.exception.params)


class BundleContractTests(_DbCase):
    """包内文件的逐列合同与字符处理。"""

    def test_required_files_and_roles(self):
        run = _run_from_db(self.db)
        plan = reproduction.build_plan(run, "r", "task-1")
        self.assertEqual(
            {"README.md", "manifest.json", "analysis_input.csv", "source_inputs.csv",
             "data_dictionary.csv", "selection.csv", "specification.json",
             "pilot_result.json", "run_analysis.R"},
            set(plan["bundle_files"]))
        roles = {entry["path"]: entry["role"] for entry in plan["files"]}
        self.assertEqual("data", roles["analysis_input.csv"])
        self.assertEqual("script", roles["run_analysis.R"])
        manifest = json.loads(plan["bundle_files"]["manifest.json"])
        self.assertEqual("reviewflow.reproduction.bundle/1", manifest["schema"])
        self.assertEqual(plan["support_level"], manifest["support_level"])
        listed = {entry["path"] for entry in manifest["files"]}
        # manifest.json cannot hash itself (its own bytes carry generated_at).
        self.assertEqual(set(plan["bundle_files"]) - {"manifest.json"}, listed)

    def test_specification_is_byte_stable_without_timestamp(self):
        """``specification.json`` 只放冻结内容：无 ``generated_at``，两次生成字节相同。"""
        run = _run_from_db(self.db)
        first = reproduction.build_plan(run, "r", "task-1")
        second = reproduction.build_plan(run, "r", "task-1")
        self.assertEqual(first["bundle_files"]["specification.json"],
                         second["bundle_files"]["specification.json"])
        spec = json.loads(first["bundle_files"]["specification.json"])
        self.assertNotIn("generated_at", json.dumps(spec))
        self.assertEqual("r", spec["language"])
        self.assertEqual("t_{0.975,k-2}", spec["method"]["critical_value"]["prediction"])
        manifest = json.loads(first["bundle_files"]["manifest.json"])
        self.assertIn("generated_at", manifest)

    def test_analysis_input_declares_both_scales(self):
        run = _run_from_db(self.db)
        plan = reproduction.build_plan(run, "r", "task-1")
        rows = plan["bundle_files"]["analysis_input.csv"].decode("utf-8-sig").splitlines()
        header = rows[0].split(",")
        for column in ("estimate_stored", "se_stored", "se_scale", "yi", "vi", "sei",
                       "analysis_scale", "data_sha256"):
            self.assertIn(column, header)
        self.assertEqual(4, len(rows), "header + three studies")

    def test_ratio_measure_uses_log_scale(self):
        db = os.path.join(self._tmp.name, "ratio.db")
        init_db(db)
        with closing(_connect(db)) as conn, conn:
            for i in (1, 2):
                conn.execute("INSERT INTO review_studies(id,label) VALUES (?,?)",
                             (f"r{i}", f"R{i}"))
                conn.execute("INSERT INTO articles(zotero_key,title) VALUES (?,?)",
                             (f"rk{i}", f"T{i}"))
                conn.execute("INSERT INTO review_reports(zotero_key,study_id) VALUES (?,?)",
                             (f"rk{i}", f"r{i}"))
        for i in (1, 2):
            review_analysis.save_effect(
                db, f"r{i}", "C", "O", "T", "RR", 1.5 + 0.1 * i, 0.3, f"rk{i}",
                {"effect_direction": "first_vs_second"}, entry_method="binary arms")
        run = _run_from_db(db, {"comparison": "C", "outcome": "O", "timepoint": "T",
                                "measure": "RR", "model": "random", "ci_method": "hksj"})
        plan = reproduction.build_plan(run, "r", "task-1")
        import csv
        import io as _io
        text = plan["bundle_files"]["analysis_input.csv"].decode("utf-8-sig")
        rows = list(csv.DictReader(_io.StringIO(text)))
        self.assertEqual("log", rows[0]["analysis_scale"])
        self.assertEqual("log", rows[0]["se_scale"])
        import math
        self.assertAlmostEqual(math.log(float(rows[0]["estimate_stored"])),
                               float(rows[0]["yi"]), places=15)
        spec = json.loads(plan["bundle_files"]["specification.json"])
        self.assertEqual("exp", spec["method"]["display_transform"])
        self.assertEqual("adhoc", spec["method"]["hksj_r_equivalent"].split("'")[1])

    def test_source_inputs_always_present(self):
        """无原始字段时仍写 ``no_raw_inputs`` 行（DESIGN 裁定 12）。"""
        db = os.path.join(self._tmp.name, "manual.db")
        init_db(db)
        with closing(_connect(db)) as conn, conn:
            for i in (1, 2):
                conn.execute("INSERT INTO review_studies(id,label) VALUES (?,?)",
                             (f"m{i}", f"M{i}"))
                conn.execute("INSERT INTO articles(zotero_key,title) VALUES (?,?)",
                             (f"mk{i}", f"T{i}"))
                conn.execute("INSERT INTO review_reports(zotero_key,study_id) VALUES (?,?)",
                             (f"mk{i}", f"m{i}"))
        for i in (1, 2):
            review_analysis.save_effect(
                db, f"m{i}", "C", "O", "T", "MD", 1.0 + i, 0.3, f"mk{i}",
                {"effect_direction": "first_vs_second"}, entry_method="manual")
        run = _run_from_db(db, {"comparison": "C", "outcome": "O", "timepoint": "T",
                                "measure": "MD", "model": "fixed", "ci_method": "normal"})
        plan = reproduction.build_plan(run, "r", "task-1")
        text = plan["bundle_files"]["source_inputs.csv"].decode("utf-8-sig")
        self.assertIn("no_raw_inputs", text)
        limitations = " ".join(plan["limitations"])
        self.assertIn("cannot be rebuilt", limitations)

    def test_special_characters_roundtrip(self):
        """中文/逗号/引号/换行/前导零/长整数在 CSV 中逐字保留。"""
        run = _run_from_db(self.db)
        tricky = {
            "study_id": "研究，一号",
            "source_key": 'k"quoted',
            "result_id": "0012",
            "source_locator": "Table 1\n第二行",
        }
        row = run["input_snapshot"]["effects"][0]
        row.update(tricky)
        row.update({"result_id": "0012", "study_id": "研究，一号",
                    "source_key": 'k"quoted', "source_locator": "Table 1\n第二行"})
        # 摘要会因此失配（这正是“快照被改写”的真实情形），仍必须能导出数据。
        plan = reproduction.build_plan(run, "r", "task-1")
        import csv
        import io as _io
        text = plan["bundle_files"]["analysis_input.csv"].decode("utf-8-sig")
        rows = list(csv.DictReader(_io.StringIO(text)))
        self.assertEqual("0012", rows[0]["result_id"])
        self.assertEqual("研究，一号", rows[0]["study_id"])
        self.assertEqual('k"quoted', rows[0]["source_key"])
        self.assertEqual("Table 1\n第二行", rows[0]["source_locator"])
        self.assertTrue(plan["bundle_files"]["analysis_input.csv"].startswith(b"\xef\xbb\xbf"))

    def test_script_has_no_free_text_and_only_enums(self):
        payload = 'X") ; system("echo pwned'
        run = _run_from_db(self.db)
        run["specification"]["comparison"] = payload
        for row in run["input_snapshot"]["effects"]:
            row["comparison"] = payload
            row["study_id"] = payload
        plan = reproduction.build_plan(run, "r", "task-1")
        script = plan["script"]
        self.assertNotIn('system("echo pwned', script)
        self.assertNotIn('X")', script)
        self.assertIn('measure_code <- "MD"', script)
        self.assertIn('model_code <- "REML"', script)
        self.assertIn('ci_mode <- "normal"', script)
        self.assertIn('pi_mode <- "t_k_minus_2"', script)
        # 分层标签只在数据文件里（规格 JSON/CSV），不进可执行代码。
        import csv
        import io as _io
        rows = list(csv.DictReader(_io.StringIO(
            plan["bundle_files"]["analysis_input.csv"].decode("utf-8-sig"))))
        self.assertEqual(payload, rows[0]["comparison"])
        self.assertEqual(payload, rows[0]["study_id"])
        spec = json.loads(plan["bundle_files"]["specification.json"])
        self.assertEqual(payload, spec["design"]["comparison"])

    def test_two_runs_after_regroup_keep_old_bundle(self):
        """归组修订产生第二个运行：旧 ``run_id``/摘要不变，旧包内容不受新运行影响。"""
        first = _run_from_db(self.db)
        first_plan = reproduction.build_plan(first, "r", "task-1")
        first_bytes = dict(first_plan["bundle_files"])
        review_analysis.save_effect(self.db, "s2", _SPEC["comparison"], _SPEC["outcome"],
                                    _SPEC["timepoint"], "MD", 4.5, 0.35, "k2",
                                    {"effect_direction": "first_vs_second"},
                                    entry_method="manual")
        second = _run_from_db(self.db)
        second_plan = reproduction.build_plan(second, "r", "task-1")
        self.assertNotEqual(first["run_id"], second["run_id"])
        self.assertNotEqual(first_plan["snapshot_hash"], second_plan["snapshot_hash"])
        # 旧运行重新生成仍得到同一批字节（除 manifest 的生成时间）。
        replay = reproduction.build_plan(first, "r", "task-1")
        for path in ("analysis_input.csv", "specification.json", "selection.csv"):
            self.assertEqual(first_bytes[path], replay["bundle_files"][path])
        old_selection = first_bytes["selection.csv"].decode("utf-8-sig")
        new_selection = second_plan["bundle_files"]["selection.csv"].decode("utf-8-sig")
        self.assertNotEqual(old_selection, new_selection)


class DeterministicZipTests(unittest.TestCase):
    """ZIP 字节稳定性、STORED、路径序与上限。"""

    def test_same_input_same_bytes(self):
        files = {"b.txt": b"beta", "a.txt": b"alpha"}
        self.assertEqual(build_bundle(files), build_bundle(files))

    def test_entries_sorted_and_stored_with_fixed_time(self):
        payload = build_bundle({"z.csv": b"1", "a.csv": b"2", "m.json": b"{}"})
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            infos = archive.infolist()
            self.assertEqual(["a.csv", "m.json", "z.csv"], [i.filename for i in infos])
            for info in infos:
                self.assertEqual(zipfile.ZIP_STORED, info.compress_type)
                self.assertEqual((1980, 1, 1, 0, 0, 0), info.date_time)
                self.assertEqual(0o600 << 16, info.external_attr)

    def test_limit_enforced(self):
        with self.assertRaises(BundleTooLarge) as ctx:
            build_bundle({"big.bin": b"x" * 4096}, limit_bytes=128)
        self.assertGreater(ctx.exception.total_bytes, ctx.exception.limit_bytes)

    def test_default_limit_is_eight_mebibytes(self):
        self.assertEqual(8 * 1024 * 1024, MAX_BUNDLE_BYTES)

    def test_path_escape_rejected(self):
        for bad in ("../evil.txt", "/abs.txt", "a/../../b"):
            with self.assertRaises(ValueError):
                build_bundle({bad: b"x"})

    def test_non_bytes_rejected(self):
        with self.assertRaises(TypeError):
            build_bundle({"a.txt": "text"})


if __name__ == "__main__":
    unittest.main()
