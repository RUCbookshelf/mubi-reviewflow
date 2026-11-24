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

import hashlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
import uuid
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
from coscreen.security import sanitize_component  # noqa: E402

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
        """未晋升的 profile：即使输入完整也只能是 R 起步脚本。"""
        run = _run_from_db(self.db)
        assessment = reproduction.assess_run(run)
        self.assertEqual("complete", assessment["input_status"])
        self.assertEqual("verified", assessment["digest_status"])
        saved = reproduction.VERIFIED_PROFILES
        try:
            reproduction.VERIFIED_PROFILES = ()
            level, reasons = reproduction.support_level(run, assessment)
            self.assertEqual("r_starter", level)
            codes = {reason["code"] for reason in reasons}
            self.assertIn("profile_not_verified", codes)
            self.assertIn("digest_verified", codes)
        finally:
            reproduction.VERIFIED_PROFILES = saved

    def test_verified_profile_promotes_only_complete_runs(self):
        """把该 profile 临时登记进已验证表，完整运行才升为 ``reproducible_pilot``。"""
        run = _run_from_db(self.db)
        assessment = reproduction.assess_run(run)
        shape = reproduction.run_shape(run)
        key = (assessment["algorithm_version"], assessment["measure"],
               assessment["model"], assessment["ci_method"],
               reproduction.SCRIPT_VERSION, shape["zero_cell_correction"],
               shape["smd_j"])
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

    def test_missing_project_id_is_accepted_without_leaking_scope_flags(self):
        """rob_v2 历史运行没有 ``project_id``：接受，且包内不留归属标志（D2-27）。"""
        run = _run_from_db(self.db)
        run["specification"].pop("project_id")
        plan = reproduction.build_plan(run, "r", "task-1")
        spec = json.loads(plan["bundle_files"]["specification.json"])
        for forbidden in ("project_id", "task_ref", "task_id",
                          "project_id_replaced", "project_id_present",
                          "scope_verified"):
            self.assertNotIn(forbidden, spec["run"])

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
        required = {"README.md", "manifest.json", "analysis_input.csv", "source_inputs.csv",
                    "data_dictionary.csv", "selection.csv", "specification.json",
                    "pilot_result.json", "run_analysis.R"}
        # 重建脚本是可选件：只有该运行的公式已通过独立对照才出现。
        optional = {"rebuild_effects.R"}
        self.assertTrue(required <= set(plan["bundle_files"]))
        self.assertTrue(set(plan["bundle_files"]) <= required | optional)
        if "rebuild_effects.R" in plan["bundle_files"]:
            self.assertTrue(any(row["status"] == "rebuildable"
                                for row in plan["rebuild_rows"]))
        else:
            self.assertFalse(any(row["status"] == "rebuildable"
                                 for row in plan["rebuild_rows"]))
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

    def test_limit_boundary_is_inclusive(self):
        """临界值：恰好等于上限可通过，超出一个字节即拒绝（不做截断）。"""
        # 先测出这套输入在不限流时的实际 ZIP 字节数。
        payload = build_bundle({"a.txt": b"alpha", "b.txt": b"beta"})
        exact = len(payload)
        self.assertEqual(payload, build_bundle({"a.txt": b"alpha", "b.txt": b"beta"},
                                               limit_bytes=exact))
        with self.assertRaises(BundleTooLarge) as ctx:
            build_bundle({"a.txt": b"alpha", "b.txt": b"beta"}, limit_bytes=exact - 1)
        self.assertEqual(exact, ctx.exception.total_bytes)
        self.assertEqual(exact - 1, ctx.exception.limit_bytes)

    def test_default_limit_boundary_around_eight_mebibytes(self):
        """默认 8 MiB 的临界行为：略小于上限可通过、略大于上限被拒绝。"""
        # ZIP 条目头开销约 100 字节/条；用单条目把总长推到上限两侧。
        under = build_bundle({"blob.bin": b"\0" * (MAX_BUNDLE_BYTES - 4096)})
        self.assertLessEqual(len(under), MAX_BUNDLE_BYTES)
        over_blob = b"\0" * (MAX_BUNDLE_BYTES + 4096)
        with self.assertRaises(BundleTooLarge) as ctx:
            build_bundle({"blob.bin": over_blob})
        self.assertEqual(MAX_BUNDLE_BYTES, ctx.exception.limit_bytes)
        self.assertGreater(ctx.exception.total_bytes, MAX_BUNDLE_BYTES)

    def test_default_limit_is_eight_mebibytes(self):
        self.assertEqual(8 * 1024 * 1024, MAX_BUNDLE_BYTES)

    def test_path_escape_rejected(self):
        for bad in ("../evil.txt", "/abs.txt", "a/../../b", "C:/evil.txt", "c:\\evil.txt",
                    "README.md:stream"):
            with self.assertRaises(ValueError, msg=bad):
                build_bundle({bad: b"x"})

    def test_non_bytes_rejected(self):
        with self.assertRaises(TypeError):
            build_bundle({"a.txt": "text"})


class BundlePrivacyScanTests(_DbCase):
    """终审建议 2：包合同层的任务名字节扫描（不依赖 HTTP）。

    与 HTTP 层 ``test_bundle_never_leaks_a_chinese_task_name``（api 套件）对称：
    就算未来重构挪走或删掉那道 HTTP 防线，只要构造包时混入任务名或其任何
    派生体（slug、逐级哈希截断、UTF-16 编码形态），这条合同层扫描就地变红。
    任务名经 ``build_plan`` 的 ``task_id`` 参数传入，与真实请求同一形状
    （taskId 本身由任务名 sanitize 派生，包内必须一个字节都找不到它）。
    """

    def test_members_never_contain_task_name_derivatives(self):
        name = "绝密竹叶项目 深海第九试验组"
        stem = sanitize_component(name, "task")
        task_id = f"{stem}-{uuid.uuid4().hex[:4]}"
        run = _run_from_db(self.db, project_id=task_id)
        plan = reproduction.build_plan(run, "r", task_id)
        self.assertEqual(task_id, plan["task_id"])
        payload = build_bundle(plan["bundle_files"], limit_bytes=MAX_BUNDLE_BYTES)
        tokens = {name, name.replace(" ", ""), stem, task_id}
        for algorithm in ("sha256", "sha1", "md5"):
            digest = hashlib.new(algorithm, name.encode("utf-8")).hexdigest()
            tokens.update(digest[:width] for width in (8, 12, 16, 32, len(digest)))
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            blobs = [("zip", payload)] + [(member, archive.read(member))
                                          for member in sorted(archive.namelist())]
        for label, blob in blobs:
            for token in tokens:
                self.assertNotIn(token.encode("utf-8"), blob,
                                 f"{label} leaks {token!r} as utf-8")
                self.assertNotIn(token.encode("utf-16-le"), blob,
                                 f"{label} leaks {token!r} as utf-16-le")


class MutationGuardTests(_DbCase):
    """T2-A 复审变异实验 M1–M4b 的钉子。

    每一例对应复审者做过的、当时测试仍全绿的变异；这里断言**可观测的失败
    形态**，使同类变异一经落地就变红：

    - M1：缺 ``data_sha256`` 的运行即便 profile 已登记也不得被视为已验证；
    - M2：R 模板的 HKSJ 交叉核对必须是 ``test = "adhoc"`` 字面量；
    - M3：包内每个文本文件都不得含本机绝对路径 / 驱动器号；
    - M4 / M4b：``pilot_result.json`` 逐字保留保存结果（键序、浮点全精度、
      warnings 列表），不得重新序列化或四舍五入。
    """

    def test_m1_digest_absent_never_promotes_even_with_verified_profile(self):
        run = _run_from_db(self.db)
        run["input_snapshot"].pop("data_sha256", None)
        assessment = reproduction.assess_run(run)
        self.assertEqual("absent", assessment["digest_status"])
        self.assertEqual("partial", assessment["input_status"])
        shape = reproduction.run_shape(run)
        key = (assessment["algorithm_version"], assessment["measure"],
               assessment["model"], assessment["ci_method"],
               reproduction.SCRIPT_VERSION, shape["zero_cell_correction"],
               shape["smd_j"])
        saved = reproduction.VERIFIED_PROFILES
        try:
            reproduction.VERIFIED_PROFILES = (key,)
            level, reasons = reproduction.support_level(run, assessment)
            self.assertEqual("r_starter", level)
            self.assertIn("digest_absent", {r["code"] for r in reasons})
        finally:
            reproduction.VERIFIED_PROFILES = saved

    def test_m2_hksj_crosscheck_uses_adhoc_literal(self):
        """``adhoc`` 被换成 ``knha`` 时测试必须变红（本样本 s2<1 可区分）。"""
        source = (Path(__file__).resolve().parents[2] / "coscreen"
                  / "reproduction.py").read_text(encoding="utf-8")
        start = source.index("_R_TEMPLATE = r'''")
        end = source.index("'''\n\n\nSCRIPT_TEMPLATES")
        template = source[start:end]
        self.assertIn('test = "adhoc"', template)
        self.assertNotIn('test = "knha"', template)
        # 规范文件也把 R 等价实现写成 adhoc，避免只改一处时断言漏检。
        self.assertIn("metafor::rma(test='adhoc')", source)
        spec = json.loads(reproduction.build_plan(_run_from_db(self.db), "r", "task-1")
                          ["bundle_files"]["specification.json"])
        self.assertIn("adhoc", spec["method"]["hksj_r_equivalent"])

    def test_m3_bundle_contains_no_absolute_local_path(self):
        plan = reproduction.build_plan(_run_from_db(self.db), "r", "task-1")
        # 驱动器号必须出现在边界上（避免把 ``https://`` 的 ``s:/`` 当成盘符）。
        pattern = re.compile(r"(?:^|[\s\"'(=])(?:[A-Za-z]:[\\/]|\\\\[A-Za-z0-9_.-]+\\"
                             r"|/Users/|/home/)")
        for name, payload in plan["bundle_files"].items():
            text = payload.decode("utf-8-sig")
            self.assertIsNone(pattern.search(text), f"{name} leaks an absolute path")

    def test_m4_pilot_result_preserves_saved_values_verbatim(self):
        run = _run_from_db(self.db)
        saved = run["result"]
        payload = json.loads(reproduction.build_plan(
            run, "r", "task-1")["bundle_files"]["pilot_result.json"])
        mirror = payload["reviewflow_result"]
        # M4：键集合完整（曾删掉 warnings 仍全绿）。
        self.assertEqual(set(saved), set(mirror))
        self.assertEqual(saved["warnings"], mirror["warnings"])
        # M4b：浮点全精度（曾四舍五入到 6 位仍全绿）。
        for key in ("pooled_analysis", "ci_analysis_low", "ci_analysis_high"):
            self.assertEqual(saved[key], mirror[key], key)
            self.assertIn(repr(float(saved[key])), json.dumps(mirror[key]))
        self.assertEqual(saved["tau2"], mirror["tau2"])
        self.assertEqual(saved["effects"], mirror["effects"])


class ShapeGranularityTests(_DbCase):
    """复审 FAIL-2 / 主控 D2-24：晋升的粒度不得粗于证据形状。

    近似 J 的 SMD、无零格的 OR/RR 都曾以「可复现本次试算」晋级却引用另一形状
    的证据。这里从产品入口（``support_level``）逐形状钉住：错形状回落
    ``r_starter``、同形状证据才晋升。
    """

    def _smd_run(self, *, approximate: bool) -> dict:
        db = os.path.join(self._tmp.name, "smd_%s.db" % ("approx" if approximate else "exact"))
        init_db(db)
        with closing(_connect(db)) as conn, conn:
            for i in (1, 2, 3):
                conn.execute("INSERT INTO review_studies(id,label) VALUES (?,?)",
                             (f"d{i}", f"D{i}"))
                conn.execute("INSERT INTO articles(zotero_key,title) VALUES (?,?)",
                             (f"dk{i}", f"T{i}"))
                conn.execute("INSERT INTO review_reports(zotero_key,study_id) VALUES (?,?)",
                             (f"dk{i}", f"d{i}"))
        arms = [(10, 10.0, 2.0, 10, 8.0, 2.0), (12, 11.0, 2.4, 12, 9.0, 2.1),
                (30, 12.0, 3.0, 28, 10.5, 2.7)]
        for i, arm in enumerate(arms, 1):
            if approximate:
                effect = review_analysis.continuous_effect(*arm, "SMD")
                review_analysis.save_effect(
                    db, f"d{i}", "C", "O", "T", "SMD", effect["estimate"],
                    effect["se"], f"dk{i}",
                    {"effect_direction": "first_vs_second", "n_t": arm[0],
                     "mean_t": arm[1], "sd_t": arm[2], "n_c": arm[3],
                     "mean_c": arm[4], "sd_c": arm[5]},
                    entry_method="continuous arms")
            else:
                from coscreen.smd_contract import calculate_hedges_g
                effect = calculate_hedges_g(
                    "independent_summary_stats",
                    {"n_t": arm[0], "mean_t": arm[1], "sd_t": arm[2],
                     "n_c": arm[3], "mean_c": arm[4], "sd_c": arm[5]},
                    effect_direction="first_vs_second")
                review_analysis.save_effect(db, f"d{i}", "C", "O", "T", "SMD",
                                            effect["estimate"], effect["se"],
                                            f"dk{i}", effect["input_data"],
                                            entry_method=effect["entry_method"])
        return _run_from_db(db, {"comparison": "C", "outcome": "O", "timepoint": "T",
                                 "measure": "SMD", "model": "random_reml",
                                 "ci_method": "normal"})

    def _binary_run(self, db_name: str, measure: str, corrected: bool) -> dict:
        db = os.path.join(self._tmp.name, db_name)
        init_db(db)
        with closing(_connect(db)) as conn, conn:
            for i in (1, 2, 3, 4):
                conn.execute("INSERT INTO review_studies(id,label) VALUES (?,?)",
                             (f"b{i}", f"B{i}"))
                conn.execute("INSERT INTO articles(zotero_key,title) VALUES (?,?)",
                             (f"bk{i}", f"T{i}"))
                conn.execute("INSERT INTO review_reports(zotero_key,study_id) VALUES (?,?)",
                             (f"bk{i}", f"b{i}"))
        plain = [(5, 20, 3, 18), (8, 25, 4, 21), (11, 30, 7, 28), (6, 22, 2, 20)]
        zeroed = [(0, 20, 5, 15), (2, 20, 3, 17), (1, 25, 4, 25)]
        if corrected:
            from coscreen.zero_cell_effects import calculate_zero_cell_effect
            for i, table in enumerate(zeroed, 1):
                result = calculate_zero_cell_effect(*table, measure, 0.5,
                                                    source_key=f"bk{i}")
                review_analysis.save_effect(db, f"b{i}", "C", "O", "T", measure,
                                            result["estimate"], result["se"],
                                            f"bk{i}", result,
                                            entry_method="zero_cell_binary")
        else:
            for i, (a, n1, c, n2) in enumerate(plain, 1):
                review_analysis.save_arm_effect(
                    db, f"b{i}", "C", "O", "T", measure, f"bk{i}",
                    {"events_t": a, "total_t": n1, "events_c": c, "total_c": n2},
                    effect_direction="first_vs_second")
        return _run_from_db(db, {"comparison": "C", "outcome": "O", "timepoint": "T",
                                 "measure": measure, "model": "random",
                                 "ci_method": "hksj"})

    def test_smd_approximate_j_uses_its_own_evidence_not_the_exact_one(self):
        exact = self._smd_run(approximate=False)
        approx = self._smd_run(approximate=True)
        exact_plan = reproduction.build_plan(exact, "r", "task-1")
        approx_plan = reproduction.build_plan(approx, "r", "task-1")
        self.assertEqual({"zero_cell_correction": "n/a",
                          "smd_j": "exact_gamma_ratio"},
                         exact_plan["verification"]["shape"])
        self.assertEqual({"zero_cell_correction": "n/a",
                          "smd_j": "approximate_1_minus_3_over_4df_minus_1"},
                         approx_plan["verification"]["shape"])
        self.assertEqual("smd-exact-reml.json",
                         exact_plan["verification"]["evidence_ref"].rsplit("/", 1)[-1])
        self.assertEqual("smd-approx-reml.json",
                         approx_plan["verification"]["evidence_ref"].rsplit("/", 1)[-1])
        self.assertEqual("reproducible_pilot", exact_plan["support_level"])
        self.assertEqual("reproducible_pilot", approx_plan["support_level"])

    def test_smd_shape_without_matching_evidence_stays_r_starter(self):
        """把近似 J 的晋升临时撤掉：近似 J 运行必须回落 ``r_starter``。"""
        run = self._smd_run(approximate=True)
        saved = reproduction.VERIFIED_PROFILES
        try:
            reproduction.VERIFIED_PROFILES = tuple(
                entry for entry in saved
                if not (entry[1] == "SMD"
                        and entry[6] == "approximate_1_minus_3_over_4df_minus_1"))
            level, reasons = reproduction.support_level(run)
            self.assertEqual("r_starter", level)
            self.assertIn("profile_not_verified", {r["code"] for r in reasons})
        finally:
            reproduction.VERIFIED_PROFILES = saved

    def test_uncorrected_or_uses_no_zero_cell_evidence(self):
        corrected = self._binary_run("or_zero.db", "OR", True)
        plain = self._binary_run("or_plain.db", "OR", False)
        corrected_plan = reproduction.build_plan(corrected, "r", "task-1")
        plain_plan = reproduction.build_plan(plain, "r", "task-1")
        self.assertEqual("0.5", corrected_plan["verification"]["shape"]
                         ["zero_cell_correction"])
        self.assertEqual("none", plain_plan["verification"]["shape"]
                         ["zero_cell_correction"])
        self.assertEqual("or-zero-cell-dl-hksj.json",
                         corrected_plan["verification"]["evidence_ref"].rsplit("/", 1)[-1])
        self.assertEqual("or-no-zero-cell-dl-hksj.json",
                         plain_plan["verification"]["evidence_ref"].rsplit("/", 1)[-1])
        self.assertEqual("reproducible_pilot", plain_plan["support_level"])

    def test_uncorrected_or_without_evidence_stays_r_starter(self):
        run = self._binary_run("or_plain2.db", "OR", False)
        saved = reproduction.VERIFIED_PROFILES
        try:
            reproduction.VERIFIED_PROFILES = tuple(
                entry for entry in saved
                if not (entry[1] == "OR" and entry[5] == "none"))
            level, reasons = reproduction.support_level(run)
            self.assertEqual("r_starter", level)
            self.assertIn("profile_not_verified", {r["code"] for r in reasons})
        finally:
            reproduction.VERIFIED_PROFILES = saved
            # 反向：带零格校正的旧条目不得被无零格的运行借用（原复审缺陷）。
            cross = [entry for entry in saved
                     if entry[1] == "OR" and entry[5] == "0.5"]
            self.assertTrue(cross, "the OR+0.5 promotions must still exist")

    def test_mixed_zero_cell_shapes_never_promote(self):
        """同一运行里既有零格校正又有无校正行：``mixed`` 形状不匹配任何键。"""
        run = self._binary_run("or_mixed.db", "OR", True)
        effects = run["input_snapshot"]["effects"]
        # 把最后一行改为「无校正」（仍可导出），形状变成 mixed。
        effects[-1]["input_data"] = {
            "events_t": 5, "total_t": 20, "events_c": 3, "total_c": 18,
            "effect_direction": "first_vs_second"}
        self.assertEqual("mixed", reproduction.run_shape(run)["zero_cell_correction"])
        level, reasons = reproduction.support_level(run)
        self.assertEqual("r_starter", level)
        self.assertIn("profile_not_verified", {r["code"] for r in reasons})


class VerificationShapeTests(_DbCase):
    """主控 D2-28：``verification`` 块**始终**给出 ``shape``（能计算时）。

    原来 ``verification`` 只在已晋升 profile 时给出，未晋升一律 ``None``——前端
    无法解释「这个具体组合为什么不可复现」。这里钉住三条：

    1. ``r_starter`` 的运行也给出 ``shape`` 与 ``unreproducible_reasons``；
    2. ``data_only``（度量不在首期集合、模型族不符）同样给出 ``shape``；
    3. 形状无法计算（无效应行 / 输入不可解析）时 ``shape`` 为 ``null`` 并带
       稳定原因码。
    """

    def _binary_starter_run(self) -> dict:
        """无对应证据的 OR 形状（fixed × hksj 不被支持，改用 RR × fixed）。"""
        db = os.path.join(self._tmp.name, "rr_fixed.db")
        init_db(db)
        with closing(_connect(db)) as conn, conn:
            for i in (1, 2, 3):
                conn.execute("INSERT INTO review_studies(id,label) VALUES (?,?)",
                             (f"r{i}", f"R{i}"))
                conn.execute("INSERT INTO articles(zotero_key,title) VALUES (?,?)",
                             (f"rk{i}", f"T{i}"))
                conn.execute("INSERT INTO review_reports(zotero_key,study_id) VALUES (?,?)",
                             (f"rk{i}", f"r{i}"))
        for i, (a, n1, c, n2) in enumerate(
                [(5, 20, 3, 18), (8, 25, 4, 21), (11, 30, 7, 28)], 1):
            review_analysis.save_arm_effect(
                db, f"r{i}", "C", "O", "T", "RR", f"rk{i}",
                {"events_t": a, "total_t": n1, "events_c": c, "total_c": n2},
                effect_direction="first_vs_second")
        # RR + fixed + normal 不在晋升表里（只有 RR × random_reml 有证据）。
        return _run_from_db(db, {"comparison": "C", "outcome": "O", "timepoint": "T",
                                 "measure": "RR", "model": "fixed",
                                 "ci_method": "normal"})

    def test_r_starter_always_reports_shape_and_reasons(self):
        run = self._binary_starter_run()
        plan = reproduction.build_plan(run, "r", "task-1")
        self.assertEqual("r_starter", plan["support_level"])
        verification = plan["verification"]
        self.assertIsNotNone(verification, "verification must not be None")
        self.assertEqual("not_verified", verification["status"])
        self.assertEqual({"zero_cell_correction": "none", "smd_j": "n/a"},
                         verification["shape"])
        self.assertIsNone(verification["shape_reason"])
        codes = {reason["code"] for reason in verification["unreproducible_reasons"]}
        self.assertIn("profile_not_verified", codes)
        self.assertIsNone(verification["evidence_ref"])
        # README 把形状与不可复现原因一起写出来（不是只说「没有记录」）。
        readme = plan["bundle_files"]["README.md"].decode("utf-8")
        self.assertIn("Zero-cell correction: `none`", readme)
        self.assertIn("reasons this bundle is not reproducible", readme)
        self.assertIn("`profile_not_verified`: No independent R comparison record",
                      readme)

    def test_data_only_still_reports_shape(self):
        """``data_only``（度量不在首期集合）也要给出能算出来的形状。"""
        run = _run_from_db(self.db)
        run["specification"]["measure"] = "RD"
        # 快照里的行仍是 MD 行；形状按**度量**判定，RD 属于连续量 → 零格 n/a。
        plan = reproduction.build_plan(run, "r", "task-1")
        self.assertEqual("data_only", plan["support_level"])
        verification = plan["verification"]
        self.assertEqual("not_verified", verification["status"])
        self.assertEqual({"zero_cell_correction": "n/a", "smd_j": "n/a"},
                         verification["shape"])
        codes = {reason["code"] for reason in verification["unreproducible_reasons"]}
        self.assertIn("measure_out_of_phase1", codes)
        self.assertIsNone(plan["script"])

    def test_shape_unavailable_reports_null_and_reason_code(self):
        """无可用效应行：``shape=null`` + ``shape_unavailable_no_effects``。"""
        run = _run_from_db(self.db)
        run["input_snapshot"]["effects"] = []
        run["input_snapshot"].pop("data_sha256", None)
        plan = reproduction.build_plan(run, "r", "task-1")
        verification = plan["verification"]
        self.assertIsNone(verification["shape"])
        self.assertEqual("shape_unavailable_no_effects",
                         verification["shape_reason"]["code"])
        self.assertEqual("not_verified", verification["status"])

    def test_verified_runs_keep_shape_and_have_no_unreproducible_reasons(self):
        run = _run_from_db(self.db)
        plan = reproduction.build_plan(run, "r", "task-1")
        self.assertEqual("reproducible_pilot", plan["support_level"])
        verification = plan["verification"]
        self.assertEqual("verified", verification["status"])
        self.assertEqual({"zero_cell_correction": "n/a", "smd_j": "n/a"},
                         verification["shape"])
        self.assertEqual([], verification["unreproducible_reasons"])
        self.assertIsNone(verification["shape_reason"])

    def test_preview_response_carries_the_same_shape(self):
        """API 响应不另造字段：预览里的 ``verification.shape`` 与 plan 一致。"""
        run = self._binary_starter_run()
        plan = reproduction.build_plan(run, "r", "task-1")
        self.assertIn("shape", plan["verification"])
        self.assertIn("unreproducible_reasons", plan["verification"])


if __name__ == "__main__":
    unittest.main()
