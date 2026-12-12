"""任务 2 T2-A：复算交接 HTTP 合同钉（真实 app + 真实库，零 mock）。

覆盖 DESIGN §4.5 中属于本阶段的接口层用例：

- 端点形状：``GET .../analysis/runs/{run_id}/reproduction?language=r`` 的响应键
  与 ``.../reproduction/bundle`` 的 ZIP 头（支持等级、包内清单、摘要）；
- 鉴权与隔离：未登录 401；非参与者 403；他人运行/不存在的运行 404；
  同一 ``run_id`` 在另一个人自己的任务里也查不到（筛选员库物理隔离）；
- 错误信封：语言 400、范围 409、损坏输入 409、413 上限；
- ``run_id`` 只读参数：``/analysis/synthesis`` 与 ``/analysis/report`` 给出
  一致范围时返回保存结果、不一致时 409（不静默取其一）；
- 归组修订后的两个运行版本：旧包内容不随新运行变化。

不触碰真实任务数据；测试数据目录由 conftest/环境变量隔离。
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

fixture = tempfile.TemporaryDirectory(prefix="rf_irl2_api_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import db as db_mod  # noqa: E402
from coscreen import reproduction, review_analysis, tasks as tasks_mod  # noqa: E402
from coscreen.analysis_storage import save_analysis_run  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import main as backend_main  # noqa: E402
from custom_backend.main import app  # noqa: E402

SPEC = {"comparison": "C", "outcome": "O", "timepoint": "T",
        "measure": "MD", "model": "random", "ci_method": "normal"}


def _account(tag: str) -> dict:
    user = auth_mod.create_user(f"irl2{tag}@e.dev", "Irl2-Repro-2026")
    token = auth_mod.create_access_token(user["id"], user["username"])
    return {"user_id": user["id"], "username": user["username"],
            "headers": {"Authorization": "Bearer " + token}}


class ReproductionApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.client.__enter__()
        cls.owner = _account("own")
        cls.other = _account("oth")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client.__exit__(None, None, None)

    # -- fixtures -----------------------------------------------------------
    def _new_task(self, account: dict, name: str) -> str:
        response = self.client.post("/api/tasks", json={"name": name},
                                    headers=account["headers"])
        self.assertEqual(201, response.status_code, response.text)
        return response.json()["task_id"]

    def _seed(self, task_id: str, account: dict, outcomes=("O",)) -> dict:
        info = tasks_mod.find_task(task_id, backend_main.DATA_DIR)
        path = backend_main._screener_db(info, account["username"])
        with closing(db_mod._connect(path)) as conn, conn:
            for i in (1, 2, 3):
                conn.execute("INSERT OR IGNORE INTO review_studies(id,label) VALUES (?,?)",
                             (f"s{i}", f"Study {i}"))
                conn.execute("INSERT OR IGNORE INTO articles(zotero_key,title) VALUES (?,?)",
                             (f"k{i}", f"Report {i}"))
                conn.execute("INSERT OR IGNORE INTO review_reports(zotero_key,study_id) "
                             "VALUES (?,?)", (f"k{i}", f"s{i}"))
        for outcome in outcomes:
            for i in (1, 2, 3):
                review_analysis.save_effect(
                    path, f"s{i}", "C", outcome, "T", "MD", 1.0 + 0.5 * i, 0.2, f"k{i}",
                    {"effect_direction": "first_vs_second"}, entry_method="manual")
        return {"path": path, "info": info}

    def _create_run(self, task_id: str, account: dict, **overrides) -> str:
        body = dict(SPEC, **overrides)
        response = self.client.post(f"/api/tasks/{task_id}/analysis/runs", json=body,
                                    headers=account["headers"])
        self.assertEqual(200, response.status_code, response.text)
        return response.json()["run_id"]

    def _preview(self, task_id: str, run_id: str, account: dict, **params):
        return self.client.get(
            f"/api/tasks/{task_id}/analysis/runs/{run_id}/reproduction",
            params=params or None, headers=account["headers"])

    def _bundle(self, task_id: str, run_id: str, account: dict):
        return self.client.get(
            f"/api/tasks/{task_id}/analysis/runs/{run_id}/reproduction/bundle",
            headers=account["headers"])

    # -- response shape -----------------------------------------------------
    def test_preview_shape_and_files(self):
        task = self._new_task(self.owner, "irl2-shape")
        self._seed(task, self.owner)
        run_id = self._create_run(task, self.owner)
        response = self._preview(task, run_id, self.owner, language="r")
        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual("no-store", response.headers.get("cache-control"))
        payload = response.json()
        for key in ("language", "support_level", "support_reasons", "script",
                    "script_version", "run_id", "snapshot_hash", "created_at",
                    "software_version", "analysis", "limitations", "files",
                    "can_download", "verification"):
            self.assertIn(key, payload)
        self.assertEqual("r", payload["language"])
        # 该用例是 MD / DL / normal（零格与 J 形状均为 n/a），已有同形状证据，
        # 因此精确期望 ``reproducible_pilot``（不再接受「晋升前后都成立」）。
        self.assertEqual("reproducible_pilot", payload["support_level"])
        self.assertEqual("verified", payload["verification"]["status"])
        # 终审建议 3：evidence_ref 只回文件名，不带仓库内相对路径。
        self.assertEqual("dl-normal.json", payload["verification"]["evidence_ref"])
        self.assertNotIn("/", payload["verification"]["evidence_ref"])
        self.assertEqual({"zero_cell_correction": "n/a", "smd_j": "n/a"},
                         payload["verification"]["shape"])
        self.assertTrue(payload["can_download"])
        self.assertEqual("reviewflow.reproduction.r.v2", payload["script_version"])
        self.assertIn("metafor", payload["script"])
        self.assertEqual(3, payload["analysis"]["n_effects"])
        roles = {entry["path"]: entry["role"] for entry in payload["files"]}
        self.assertEqual("script", roles["run_analysis.R"])
        self.assertEqual("data", roles["analysis_input.csv"])
        for entry in payload["files"]:
            self.assertEqual(64, len(entry["sha256"]))
            self.assertGreater(entry["bytes"], 0)
        # 响应里不出现绝对路径
        self.assertNotIn(str(backend_main.DATA_DIR), response.text)

    def test_preview_shape_is_present_even_when_not_verified(self):
        """D2-28：``r_starter`` 的预览同样给出 ``verification.shape`` 与原因码。

        用 RR + fixed（晋升表里只有 RR × random_reml 有证据）构造未晋升运行。
        """
        task = self._new_task(self.owner, "irl2-shape-starter")
        seeded = self._seed(task, self.owner)
        # 把三条 MD 效应换成 RR（无零格），再用 fixed 模型运行。
        with closing(db_mod._connect(seeded["path"])) as conn, conn:
            conn.execute("DELETE FROM review_effects")
        for i in (1, 2, 3):
            review_analysis.save_arm_effect(
                seeded["path"], f"s{i}", "C", "O", "T", "RR", f"k{i}",
                {"events_t": 5 + i, "total_t": 20 + i, "events_c": 3,
                 "total_c": 18 + i}, effect_direction="first_vs_second")
        response = self.client.post(
            f"/api/tasks/{task}/analysis/runs",
            json=dict(SPEC, measure="RR", model="fixed"), headers=self.owner["headers"])
        self.assertEqual(200, response.status_code, response.text)
        run_id = response.json()["run_id"]
        preview = self._preview(task, run_id, self.owner)
        self.assertEqual(200, preview.status_code, preview.text)
        payload = preview.json()
        self.assertEqual("r_starter", payload["support_level"])
        verification = payload["verification"]
        self.assertIsNotNone(verification)
        self.assertEqual("not_verified", verification["status"])
        self.assertEqual({"zero_cell_correction": "none", "smd_j": "n/a"},
                         verification["shape"])
        self.assertIsNone(verification["shape_reason"])
        codes = {reason["code"] for reason in verification["unreproducible_reasons"]}
        self.assertIn("profile_not_verified", codes)
        self.assertIsNone(verification["evidence_ref"])

    def test_language_case_insensitive_and_unsupported(self):
        task = self._new_task(self.owner, "irl2-lang")
        self._seed(task, self.owner)
        run_id = self._create_run(task, self.owner)
        self.assertEqual(200, self._preview(task, run_id, self.owner,
                                            language="R").status_code)
        bad = self._preview(task, run_id, self.owner, language="python")
        self.assertEqual(400, bad.status_code)
        detail = bad.json()["detail"]
        self.assertEqual("analysis_reproduction_language_unsupported", detail["error_code"])
        self.assertEqual({"language": "python"}, detail["params"])

    # -- auth / isolation ---------------------------------------------------
    def test_requires_login(self):
        task = self._new_task(self.owner, "irl2-anon")
        self._seed(task, self.owner)
        run_id = self._create_run(task, self.owner)
        response = self.client.get(
            f"/api/tasks/{task}/analysis/runs/{run_id}/reproduction")
        self.assertEqual(401, response.status_code)
        response = self.client.get(
            f"/api/tasks/{task}/analysis/runs/{run_id}/reproduction/bundle")
        self.assertEqual(401, response.status_code)

    def test_unknown_run_is_404(self):
        task = self._new_task(self.owner, "irl2-missing")
        self._seed(task, self.owner)
        response = self._preview(task, "00000000-0000-0000-0000-000000000000", self.owner)
        self.assertEqual(404, response.status_code)
        self.assertEqual("analysis_run_not_found", response.json()["detail"]["error_code"])
        response = self._bundle(task, "00000000-0000-0000-0000-000000000000", self.owner)
        self.assertEqual(404, response.status_code)

    def test_non_participant_cannot_read(self):
        """非参与者被既有鉴权闸挡住：精确断言 403（不泄露运行存在性）。

        实际实现经 ``_task_or_404`` 判「非参与者」返回 403「当前账号不是该任务
        的参与者」；此前的 ``assertIn((403, 404))`` 过宽（复审建议-10），这里钉住
        唯一期望值，同时确认不返回运行内容。
        """
        task = self._new_task(self.owner, "irl2-scope")
        self._seed(task, self.owner)
        run_id = self._create_run(task, self.owner)
        response = self._preview(task, run_id, self.other)
        self.assertEqual(403, response.status_code, response.text)
        self.assertNotIn("script", response.json())
        bundle = self._bundle(task, run_id, self.other)
        self.assertEqual(403, bundle.status_code, bundle.text)
        self.assertNotEqual(b"PK", bundle.content[:2])

    def test_run_is_invisible_inside_another_users_task(self):
        """筛选员库物理隔离：同一 run_id 在他人任务里查不到（不泄露存在性）。"""
        task = self._new_task(self.owner, "irl2-iso-a")
        self._seed(task, self.owner)
        run_id = self._create_run(task, self.owner)
        other_task = self._new_task(self.other, "irl2-iso-b")
        self._seed(other_task, self.other)
        response = self._preview(other_task, run_id, self.other)
        self.assertEqual(404, response.status_code)
        self.assertEqual("analysis_run_not_found", response.json()["detail"]["error_code"])

    def test_read_only_team_member_can_preview_and_download(self):
        """团队角色范围：被邀请的只读成员可预览/下载，但看不到属主私人运行。"""
        from coscreen import task_collaboration as collab

        task = self._new_task(self.owner, "irl2-team")
        self._seed(task, self.owner)
        run_id = self._create_run(task, self.owner)
        info = tasks_mod.find_task(task, backend_main.DATA_DIR)
        store = collab.shared_store_path(info.dir)
        collab.grant_role(store, actor_user_id=self.owner["user_id"],
                          user_id=self.other["user_id"], role="coder",
                          task_id=task)
        # 属主私人的筛选员库仍隔离：成员看不到属主的 run。
        blocked = self._preview(task, run_id, self.other)
        self.assertEqual(404, blocked.status_code)
        # 成员自己的运行在属主端点仍可读（团队可见性），下载同一权限。
        self._seed(task, self.other)
        own_run = self._create_run(task, self.other)
        visible = self._preview(task, own_run, self.other)
        self.assertEqual(200, visible.status_code, visible.text)
        bundle = self._bundle(task, own_run, self.other)
        self.assertEqual(200, bundle.status_code)
        self.assertEqual(own_run, bundle.headers["x-reproduction-run-id"])

    # -- error envelopes ----------------------------------------------------
    def test_corrupt_snapshot_report_replay_is_409(self):
        """P1①：损坏快照经 ``/analysis/report?run_id=`` 回放不得 500。"""
        task = self._new_task(self.owner, "irl2-corrupt-report")
        seeded = self._seed(task, self.owner)
        run_id = "22222222-3333-4444-5555-666666666666"
        with closing(db_mod._connect(seeded["path"])) as conn, conn:
            conn.execute(
                "INSERT INTO analysis_runs VALUES (?,?,?,?,?,?)",
                (run_id, "2026-01-01T00:00:00+00:00", json.dumps(dict(SPEC, project_id=task)),
                 "{broken", json.dumps({"pooled_analysis": 1.0,
                                        "ci_analysis_low": 0.5,
                                        "ci_analysis_high": 1.5,
                                        "effects": []}),
                 "2.1.5"))
        response = self.client.get(
            f"/api/tasks/{task}/analysis/report",
            params={**SPEC, "format": "docx", "run_id": run_id},
            headers=self.owner["headers"])
        self.assertEqual(409, response.status_code, response.text)
        detail = response.json()["detail"]
        self.assertEqual("analysis_run_input_unreadable", detail["error_code"])
        self.assertEqual(["input_snapshot"], detail["params"]["unreadable"])

    def test_non_numeric_estimate_is_409_on_both_endpoints(self):
        """P1②：效应行 ``estimate`` 非数字时不得 500，降级为 409。"""
        task = self._new_task(self.owner, "irl2-badnum")
        seeded = self._seed(task, self.owner)
        effects = [dict(result_id=str(i), study_id=f"s{i}", source_key="k1",
                        measure="MD", estimate=1.0, se=0.2,
                        comparison="C", outcome="O", timepoint="T",
                        input_data={"effect_direction": "first_vs_second"})
                   for i in range(1, 4)]
        effects[1]["estimate"] = "not-a-number"
        with closing(db_mod._connect(seeded["path"])) as conn, conn:
            run_id = save_analysis_run(
                conn, dict(SPEC, project_id=task),
                {"effects": effects, "n_effects": 3},
                {"pooled_analysis": 1.0, "ci_analysis_low": 0.5,
                 "ci_analysis_high": 1.5}, "2.1.5")
        preview = self._preview(task, run_id, self.owner)
        self.assertEqual(409, preview.status_code, preview.text)
        detail = preview.json()["detail"]
        self.assertEqual("analysis_run_input_unreadable", detail["error_code"])
        self.assertIn("2", detail["params"]["unreadable_effects"])
        bundle = self._bundle(task, run_id, self.owner)
        self.assertEqual(409, bundle.status_code, bundle.text)
        self.assertEqual("analysis_run_input_unreadable",
                         bundle.json()["detail"]["error_code"])

    def test_complex_models_return_data_only_bundles_not_500(self):
        """P0：真实 GLS 与多层 REML 运行必须稳定给 ``data_only`` 包。"""
        task = self._new_task(self.owner, "irl2-complex")
        path = self._seed(task, self.owner)["path"]
        for run_id, pooling, estimator in (
            (self._create_gls_run(task, path), "fixed_generalized_least_squares", None),
            (self._create_multilevel_run(task, path),
             "three_level_random_intercept_meta_regression", "restricted_maximum_likelihood"),
        ):
            preview = self._preview(task, run_id, self.owner)
            self.assertEqual(200, preview.status_code, preview.text)
            payload = preview.json()
            self.assertEqual("data_only", payload["support_level"])
            self.assertIsNone(payload["script"])
            bundle = self._bundle(task, run_id, self.owner)
            self.assertEqual(200, bundle.status_code, bundle.text)
            with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
                names = set(archive.namelist())
                self.assertIn("analysis_input.csv", names)
                self.assertNotIn("run_analysis.R", names)
                self.assertIn("run_complex_analysis.R", names)
                method = json.loads(archive.read("specification.json"))["method"]
                self.assertEqual(pooling, method["pooling"])
                self.assertEqual(estimator, method["tau2_estimator"])
                self.assertNotIn("hksj_rule", method)
                inputs = json.loads(archive.read("model_inputs.json"))
                ids = inputs["design_effect_ids"]
                self.assertEqual(ids, inputs["covariance_effect_ids"])
                self.assertEqual(len(ids), len(inputs["design_matrix"]))
                self.assertEqual(len(ids), len(inputs["working_covariance"]))
                self.assertTrue(all(len(row) == len(ids) for row in inputs["working_covariance"]))

    # -- complex-run fixtures (真实保存入口，非手拼 JSON) --------------------
    def test_complex_bundle_r_replays_saved_coefficients_and_standard_errors(self):
        rscript = os.environ.get("REVIEWFLOW_RSCRIPT")
        if not rscript or not Path(rscript).is_file():
            self.skipTest("Set REVIEWFLOW_RSCRIPT with jsonlite and metafor installed")
        task = self._new_task(self.owner, "irl2-complex-r")
        path = self._seed(task, self.owner)["path"]
        run_ids = [self._create_gls_run(task, path)]
        review_analysis.save_effect(
            path, "s1", "C", "O", "T", "MD", 1.5, 0.2, "k1",
            {"effect_direction": "second_vs_first"}, entry_method="manual")
        run_ids.append(self._create_gls_run(task, path, recode_directions=True))
        run_ids.append(self._create_multilevel_run(task, path))
        for run_id in run_ids:
            response = self._bundle(task, run_id, self.owner)
            self.assertEqual(200, response.status_code, response.text)
            with zipfile.ZipFile(io.BytesIO(response.content)) as archive, tempfile.TemporaryDirectory() as directory:
                for name in ("model_inputs.json", "analysis_input.csv", "run_complex_analysis.R"):
                    (Path(directory) / name).write_bytes(archive.read(name))
                saved = json.loads(archive.read("pilot_result.json"))["reviewflow_result"]
                output = subprocess.run(
                    [rscript, "--vanilla", "run_complex_analysis.R"], cwd=directory,
                    check=True, capture_output=True, text=True, timeout=45,
                ).stdout
            rows = list(csv.DictReader(io.StringIO(output)))
            for actual, expected in zip(rows, saved["coefficients"], strict=True):
                expected_se = expected.get("model_based_se", expected.get("se"))
                self.assertAlmostEqual(float(actual["estimate"]), expected["estimate"], delta=1e-7)
                self.assertAlmostEqual(float(actual["model_standard_error"]), expected_se, delta=1e-7)

    def _effect_versions(self, path: Path, result_ids) -> dict:
        with closing(db_mod._connect(path)) as conn:
            return {result_id: conn.execute(
                "SELECT effect_version_id FROM review_effect_versions WHERE result_id=? "
                "ORDER BY revision DESC LIMIT 1", (result_id,)).fetchone()[0]
                for result_id in result_ids}

    def test_complex_bundle_keeps_recoded_estimate_separate_from_source(self):
        task = self._new_task(self.owner, "irl2-recoded")
        path = self._seed(task, self.owner)["path"]
        review_analysis.save_effect(
            path, "s1", "C", "O", "T", "MD", 1.5, 0.2, "k1",
            {"effect_direction": "second_vs_first"}, entry_method="manual")
        run_id = self._create_gls_run(task, path, recode_directions=True)
        response = self._bundle(task, run_id, self.owner)
        self.assertEqual(200, response.status_code, response.text)
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            inputs = json.loads(archive.read("model_inputs.json"))
            rows = csv.DictReader(io.StringIO(archive.read("analysis_input.csv").decode("utf-8-sig")))
            source = next(row for row in rows if row["study_id"] == "s1")
        fitted = {row["effect_id"]: row["estimate"] for row in inputs["effect_estimates"]}
        self.assertEqual(1.5, float(source["yi"]))
        self.assertEqual(-1.5, fitted[source["result_id"]])

    def _create_gls_run(self, task: str, path: Path, *, recode_directions=False) -> str:
        from coscreen.analysis_storage import set_effect_design
        from coscreen.dependent_runs import create_dependent_gls_run
        with closing(db_mod._connect(path)) as conn:
            result_ids = [row[0] for row in conn.execute(
                "SELECT result_id FROM review_effects ORDER BY result_id").fetchall()]
        for index, result_id in enumerate(result_ids, 1):
            with closing(db_mod._connect(path)) as conn, conn:
                set_effect_design(conn, result_id, f"c{index}", f"p{index}", "independent")
        versions = self._effect_versions(path, result_ids)
        body = {"construct_confirmed": True, "measure": "MD",
                "recode_directions": recode_directions,
                "effect_refs": [{"result_id": result_id,
                                 "effect_version_id": versions[result_id]}
                                for result_id in result_ids],
                "design_effect_ids": [str(result_id) for result_id in result_ids],
                "design_matrix": [[1.0, 0.0], [0.0, 1.0], [1.0, 1.0]],
                "design_columns": ["intercept", "grp"]}
        return create_dependent_gls_run(path, task, body)["run_id"]

    def _create_multilevel_run(self, task: str, path: Path) -> str:
        from coscreen.analysis_storage import set_effect_design
        from coscreen.multilevel_runs import create_multilevel_run
        # 多层 REML 需要至少三个研究各贡献多个效应（同研究同 cluster）。
        with closing(db_mod._connect(path)) as conn, conn:
            for index in (1, 2, 3):
                conn.execute("INSERT OR IGNORE INTO review_studies(id,label) VALUES (?,?)",
                             (f"ml{index}", f"ML study {index}"))
                conn.execute("INSERT OR IGNORE INTO articles(zotero_key,title) VALUES (?,?)",
                             (f"km{index}", f"ML report {index}"))
                conn.execute("INSERT OR IGNORE INTO review_reports(zotero_key,study_id) "
                             "VALUES (?,?)", (f"km{index}", f"ml{index}"))
        for index, arms in ((1, 2), (2, 2), (3, 1)):
            for arm in range(1, arms + 1):
                # 同一研究的不同效应必须落在不同层（comparison），否则会被
                # save_effect 的「同层覆盖」语义替换掉。
                review_analysis.save_effect(
                    path, f"ml{index}", f"C{index}-{arm}", "O", "T", "MD",
                    1.0 + 0.2 * index + 0.1 * arm, 0.2, f"km{index}",
                    {"effect_direction": "first_vs_second"}, entry_method="manual")
        with closing(db_mod._connect(path)) as conn:
            result_ids = [row[0] for row in conn.execute(
                "SELECT result_id FROM review_effects WHERE study_id LIKE 'ml%' "
                "ORDER BY result_id").fetchall()]
        for result_id in result_ids:
            with closing(db_mod._connect(path)) as conn, conn:
                study = conn.execute("SELECT study_id FROM review_effects WHERE result_id=?",
                                     (result_id,)).fetchone()[0]
                set_effect_design(conn, result_id, study, study, "shared sample within study")
        versions = self._effect_versions(path, result_ids)
        body = {"construct_confirmed": True, "measure": "MD",
                "effect_refs": [{"result_id": result_id,
                                 "effect_version_id": versions[result_id]}
                                for result_id in result_ids],
                "moderators": [], "inference": {}}
        return create_multilevel_run(path, task, body)["run_id"]

    def test_complex_run_inputs_bind_displayed_effect_and_design_versions(self):
        task = self._new_task(self.owner, "irl2-complex-form")
        path = self._seed(task, self.owner, outcomes=("O1", "O2"))["path"]
        review_analysis.save_effect(path, "s1", "C", "O2", "T", "MD", 1.8, 0.31, "k1",
                                    {"effect_direction": "first_vs_second"}, entry_method="manual")
        base = f"/api/tasks/{task}/analysis"
        headers = self.owner["headers"]
        inputs = self.client.get(base + "/complex-run-inputs", headers=headers,
                                 params={"comparison": "C", "measure": "MD"})
        self.assertEqual(inputs.status_code, 200, inputs.text)
        rows = inputs.json()["effects"]
        self.assertEqual(len(rows), 6)
        self.assertTrue(all(row["design"] is None and row["effect_version_id"] for row in rows))
        changed = next(row for row in rows if row["study_id"] == "s1" and row["outcome"] == "O2")
        self.assertEqual(changed["estimate"], 1.8)
        self.assertGreater(changed["effect_revision"], 1)

        def set_design(row, revision, basis):
            result = self.client.put(f"{base}/effects/{row['result_id']}/design", headers=headers,
                                     json={"cluster_id": row["study_id"], "sample_id": row["study_id"],
                                           "structure_note": basis, "expected_revision": revision})
            self.assertEqual(result.status_code, 200, result.text)

        for row in rows:
            set_design(row, 0, "Same sample for effects from one study")
        refs = [{key: row[key] for key in ("result_id", "effect_version_id")} for row in rows]
        revisions = {str(row["result_id"]): 1 for row in rows}
        body = {"construct_confirmed": True, "measure": "MD", "effect_refs": refs,
                "expected_design_revisions": revisions, "working_covariance": {"kind": "independent"}}
        gls = {**body, "design_effect_ids": list(revisions), "design_columns": ["Intercept"],
               "design_matrix": [[1.0] for _ in rows]}
        set_design(rows[0], 1, "Updated sample rationale in another tab")
        for endpoint, request in (("dependent-gls", gls), ("multilevel-reml", body)):
            rejected = self.client.post(f"{base}/{endpoint}/runs", headers=headers, json=request)
            self.assertEqual(rejected.status_code, 409, rejected.text)
            self.assertEqual(rejected.json()["detail"]["error_code"], "effect_design_conflict")
        self.assertEqual(self.client.get(base + "/runs", headers=headers).json()["runs"], [])

        revisions[str(rows[0]["result_id"])] = 2
        for endpoint, request in (("dependent-gls", gls), ("multilevel-reml", body)):
            saved = self.client.post(f"{base}/{endpoint}/runs", headers=headers, json=request)
            self.assertEqual(saved.status_code, 200, saved.text)
            result = saved.json()
            self.assertEqual([row["effect_version_id"] for row in result["input_snapshot"]["effects"]],
                             [row["effect_version_id"] for row in rows])
            self.assertEqual(result["input_snapshot"]["effect_designs"][0]["revision"], 2)
            if endpoint == "multilevel-reml":
                self.assertEqual(result["result"]["sampling_error_assumption"],
                                 "independent_within_studies")
            preview = self._preview(task, result["run_id"], self.owner)
            self.assertEqual(preview.status_code, 200, preview.text)
            self.assertEqual(preview.json()["run_id"], result["run_id"])
            self.assertEqual(preview.json()["snapshot_hash"], result["input_snapshot"]["data_sha256"])

    def test_scope_mismatch_is_409(self):
        task = self._new_task(self.owner, "irl2-mismatch")
        seeded = self._seed(task, self.owner)
        with closing(db_mod._connect(seeded["path"])) as conn, conn:
            run_id = save_analysis_run(
                conn, dict(SPEC, project_id="a-different-task"), {"effects": []},
                {"pooled_analysis": 1.0, "ci_analysis_low": 0.5,
                 "ci_analysis_high": 1.5}, "2.1.5")
        response = self._preview(task, run_id, self.owner)
        self.assertEqual(409, response.status_code)
        detail = response.json()["detail"]
        self.assertEqual("analysis_run_scope_mismatch", detail["error_code"])
        self.assertEqual(task, detail["params"]["expected_task_id"])

    def test_corrupt_snapshot_is_409_with_unreadable(self):
        task = self._new_task(self.owner, "irl2-corrupt")
        seeded = self._seed(task, self.owner)
        run_id = "11111111-2222-3333-4444-555555555555"
        with closing(db_mod._connect(seeded["path"])) as conn, conn:
            # 不可变表的 UPDATE 被触发器拒绝（analysis runs are immutable），
            # 因此损坏行按真实损坏形态直接 INSERT（这一行代表磁盘损坏）。
            conn.execute(
                "INSERT INTO analysis_runs VALUES (?,?,?,?,?,?)",
                (run_id, "2026-01-01T00:00:00+00:00",
                 json.dumps(SPEC), "{broken", json.dumps({"pooled_analysis": 1.0}),
                 "2.1.5"))
        response = self._preview(task, run_id, self.owner)
        self.assertEqual(409, response.status_code)
        detail = response.json()["detail"]
        self.assertEqual("analysis_run_input_unreadable", detail["error_code"])
        self.assertEqual(["input_snapshot"], detail["params"]["unreadable"])
        self.assertEqual(409, self._bundle(task, run_id, self.owner).status_code)

    def test_too_many_effects_is_413(self):
        from coscreen.reproduction import MAX_EFFECTS
        task = self._new_task(self.owner, "irl2-big")
        seeded = self._seed(task, self.owner)
        effects = [dict(result_id=str(i), study_id=f"s{i}", source_key="k1",
                        measure="MD", estimate=1.0, se=0.2,
                        comparison="C", outcome="O", timepoint="T")
                   for i in range(MAX_EFFECTS + 1)]
        with closing(db_mod._connect(seeded["path"])) as conn, conn:
            run_id = save_analysis_run(
                conn, dict(SPEC, project_id=task),
                {"effects": effects, "n_effects": len(effects)},
                {"pooled_analysis": 1.0, "ci_analysis_low": 0.5,
                 "ci_analysis_high": 1.5}, "2.1.5")
        response = self._preview(task, run_id, self.owner)
        self.assertEqual(413, response.status_code)
        detail = response.json()["detail"]
        self.assertEqual("analysis_reproduction_too_large", detail["error_code"])
        self.assertEqual(MAX_EFFECTS, detail["params"]["limit_effects"])
        self.assertEqual(MAX_EFFECTS + 1, detail["params"]["total_effects"])

    def test_exactly_max_effects_is_downloadable(self):
        """边界：恰好 ``MAX_EFFECTS`` 行（合成行，不起 R）必须可预览且可下载。"""
        from coscreen.reproduction import MAX_EFFECTS
        task = self._new_task(self.owner, "irl2-edge")
        seeded = self._seed(task, self.owner)
        effects = [dict(result_id=str(i), study_id="s1", source_key="k1",
                        measure="MD", estimate=1.0, se=0.2,
                        comparison="C", outcome="O", timepoint="T")
                   for i in range(MAX_EFFECTS)]
        with closing(db_mod._connect(seeded["path"])) as conn, conn:
            run_id = save_analysis_run(
                conn, dict(SPEC, project_id=task),
                {"effects": effects, "n_effects": len(effects)},
                {"pooled_analysis": 1.0, "ci_analysis_low": 0.5,
                 "ci_analysis_high": 1.5}, "2.1.5")
        preview = self._preview(task, run_id, self.owner)
        self.assertEqual(200, preview.status_code, preview.text[:400])
        self.assertEqual(MAX_EFFECTS, preview.json()["analysis"]["n_effects"])
        bundle = self._bundle(task, run_id, self.owner)
        self.assertEqual(200, bundle.status_code, bundle.text[:400])
        with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
            rows = archive.read("analysis_input.csv").decode("utf-8-sig").splitlines()
        self.assertEqual(MAX_EFFECTS + 1, len(rows))  # 含表头

    def test_bundle_over_size_limit_is_structured_413(self):
        """边界：包体超过 8 MiB → 结构化 413（``limit_bytes``/``total_bytes``）。"""
        from coscreen.reproduction import MAX_EFFECTS
        from coscreen.reproduction_bundle import MAX_BUNDLE_BYTES
        task = self._new_task(self.owner, "irl2-fat")
        seeded = self._seed(task, self.owner)
        # 每行的额外输入字段原样进 ``source_inputs.csv``，用它把包体撑过 8 MiB。
        padding = "p" * 4600
        effects = [dict(result_id=str(i), study_id="s1", source_key="k1",
                        measure="MD", estimate=1.0, se=0.2,
                        comparison="C", outcome="O", timepoint="T",
                        input_data={"effect_direction": "first_vs_second",
                                    "padding_note": padding})
                   for i in range(MAX_EFFECTS)]
        with closing(db_mod._connect(seeded["path"])) as conn, conn:
            run_id = save_analysis_run(
                conn, dict(SPEC, project_id=task),
                {"effects": effects, "n_effects": len(effects)},
                {"pooled_analysis": 1.0, "ci_analysis_low": 0.5,
                 "ci_analysis_high": 1.5}, "2.1.5")
        preview = self._preview(task, run_id, self.owner)
        self.assertEqual(200, preview.status_code, preview.text[:400])
        response = self._bundle(task, run_id, self.owner)
        self.assertEqual(413, response.status_code)
        detail = response.json()["detail"]
        self.assertEqual("analysis_reproduction_too_large", detail["error_code"])
        self.assertEqual(MAX_BUNDLE_BYTES, detail["params"]["limit_bytes"])
        self.assertGreater(detail["params"]["total_bytes"], MAX_BUNDLE_BYTES)
        # 拒绝是结构化的 JSON 信封，不是半个 ZIP。
        self.assertNotEqual("application/zip", response.headers.get("content-type"))

    # -- bundle -------------------------------------------------------------
    def test_bundle_headers_and_contents(self):
        task = self._new_task(self.owner, "irl2-bundle")
        self._seed(task, self.owner)
        run_id = self._create_run(task, self.owner)
        response = self._bundle(task, run_id, self.owner)
        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual("application/zip", response.headers["content-type"])
        disposition = response.headers["content-disposition"]
        self.assertIn(f"reviewflow-reproduction-{run_id}.zip", disposition)
        self.assertEqual("no-store", response.headers["cache-control"])
        self.assertEqual(run_id, response.headers["x-reproduction-run-id"])
        self.assertEqual(64, len(response.headers["x-reproduction-snapshot-sha256"]))
        self.assertEqual(hashlib.sha256(response.content).hexdigest(),
                         response.headers["x-package-sha256"])
        self.assertEqual(str(len(response.content)), response.headers["content-length"])
        self.assertIn(response.headers["x-reproduction-support-level"],
                      {"reproducible_pilot"})
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            names = set(archive.namelist())
            self.assertEqual(
                {"README.md", "manifest.json", "analysis_input.csv", "source_inputs.csv",
                 "data_dictionary.csv", "selection.csv", "specification.json",
                 "pilot_result.json", "run_analysis.R"}, names)
            manifest = json.loads(archive.read("manifest.json"))
            self.assertEqual("reviewflow.reproduction.bundle/1", manifest["schema"])
            self.assertEqual(run_id, manifest["run"]["run_id"])
            # D2-27：包内不出现任何任务级标识——manifest 没有 task 对象。
            self.assertNotIn("task", manifest)
            for entry in manifest["files"]:
                self.assertEqual(hashlib.sha256(archive.read(entry["path"])).hexdigest(),
                                 entry["sha256"], entry["path"])
            # 包内任何文件都不得出现任务名（D2-27）：任务 slug 直接由用户填写的
            # 任务名派生，因此它同样属于任务名。
            self.assertNotIn(task.encode("utf-8"), response.content)
            self.assertNotIn(task.encode("utf-8"),
                             archive.read("manifest.json") + archive.read(
                                 "specification.json") + archive.read("README.md"))
            spec = json.loads(archive.read("specification.json"))
            self.assertEqual({"run_id", "created_at", "software_version", "snapshot_hash",
                              "analysis_type", "algorithm_version", "model_scope"},
                             set(spec["run"]))
            self.assertEqual(run_id, spec["run"]["run_id"])
            for forbidden in ("project_id", "task_ref", "task_id",
                              "project_id_replaced", "project_id_present",
                              "scope_verified"):
                self.assertNotIn(forbidden, spec["run"])

    def test_bundle_never_leaks_a_chinese_task_name(self):
        """醒目中文任务名：全量扫描包内每个文件，逐字节断言零出现（D2-27）。"""
        secret = "高度机密 阿尔茨海默 试验"
        task = self._new_task(self.owner, secret)
        self._seed(task, self.owner)
        run_id = self._create_run(task, self.owner)
        preview = self._preview(task, run_id, self.owner)
        self.assertEqual(200, preview.status_code, preview.text)
        # 预览本身是对已鉴权调用者的回显，允许出现任务标识；下载包不允许。
        response = self._bundle(task, run_id, self.owner)
        self.assertEqual(200, response.status_code, response.text)
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            names = archive.namelist()
            self.assertTrue(names)
            raw_secret_variants = {secret, secret.replace(" ", ""), task}
            for name in names:
                payload = archive.read(name)
                for variant in raw_secret_variants:
                    self.assertNotIn(variant.encode("utf-8"), payload,
                                     f"{name} leaks the task name")
                text = payload.decode("utf-8-sig", errors="replace")
                for variant in raw_secret_variants:
                    self.assertNotIn(variant, text, f"{name} leaks the task name")
        # README 明写包内不带任务级标识，且以 run_id + 内容哈希定位。
        readme = zipfile.ZipFile(io.BytesIO(response.content)).read("README.md").decode()
        self.assertIn("carries no task-level identifier", readme)
        self.assertIn(run_id, readme)
        self.assertNotIn("Task reference", readme)

    def test_same_saved_run_produces_identical_archive_across_downloads(self):
        """The saved run provides a stable timestamp for repeated exports."""
        task = self._new_task(self.owner, "irl2-stable")
        self._seed(task, self.owner)
        run_id = self._create_run(task, self.owner)
        first = self._bundle(task, run_id, self.owner)
        second = self._bundle(task, run_id, self.owner)
        self.assertEqual(200, first.status_code, first.text)
        self.assertEqual(200, second.status_code, second.text)
        self.assertTrue(first.content == second.content, "same saved run yielded different archive bytes")
        with zipfile.ZipFile(io.BytesIO(first.content)) as archive:
            manifest = json.loads(archive.read("manifest.json"))
        self.assertEqual(manifest["run"]["created_at"], manifest["generated_at"])
        package_hash = hashlib.sha256(first.content).hexdigest()
        self.assertEqual(first.headers["X-Package-Sha256"], package_hash)
        self.assertEqual(second.headers["X-Package-Sha256"], package_hash)

    def test_old_bundle_survives_a_new_run(self):
        """归组修订后两个运行版本并存：旧运行下载内容不变。"""
        task = self._new_task(self.owner, "irl2-versions")
        seeded = self._seed(task, self.owner)
        first_id = self._create_run(task, self.owner)
        first = zipfile.ZipFile(io.BytesIO(self._bundle(task, first_id, self.owner).content))
        stored_first = {name: first.read(name) for name in first.namelist()}
        review_analysis.save_effect(seeded["path"], "s2", "C", "O", "T", "MD", 9.0, 0.4,
                                    "k2", {"effect_direction": "first_vs_second"},
                                    entry_method="manual")
        second_id = self._create_run(task, self.owner)
        self.assertNotEqual(first_id, second_id)
        again = zipfile.ZipFile(io.BytesIO(self._bundle(task, first_id, self.owner).content))
        for name in ("analysis_input.csv", "specification.json", "selection.csv"):
            self.assertEqual(stored_first[name], again.read(name))
        newer = zipfile.ZipFile(io.BytesIO(self._bundle(task, second_id, self.owner).content))
        self.assertNotEqual(stored_first["analysis_input.csv"],
                            newer.read("analysis_input.csv"))

    # -- run_id read-only parameters ---------------------------------------
    def test_synthesis_with_run_id_returns_saved_result(self):
        task = self._new_task(self.owner, "irl2-replay")
        self._seed(task, self.owner)
        run_id = self._create_run(task, self.owner)
        # 单条读取接口撤掉后，保存值直接从筛选员库读回。
        from coscreen.analysis_storage import load_analysis_run
        from coscreen import review_workflow as workflow
        with closing(workflow.connect(self._screener_path(task), read_only=True)) as conn:
            stored = load_analysis_run(conn, run_id)
        replay = self.client.get(f"/api/tasks/{task}/analysis/synthesis",
                                 params={**SPEC, "run_id": run_id},
                                 headers=self.owner["headers"])
        self.assertEqual(200, replay.status_code, replay.text)
        self.assertEqual(stored["result"]["pooled_analysis"],
                         replay.json()["pooled_analysis"])
        for key in ("pooled", "ci_low", "ci_high",
                    "ci_analysis_low", "ci_analysis_high"):
            self.assertEqual(stored["result"][key], replay.json()[key], key)
        # 改选层后再读同一 run_id：仍是保存结果（不重算）
        review_analysis.save_effect(self._screener_path(task), "s1", "C", "O", "T",
                                    "MD", 7.0, 0.3, "k1",
                                    {"effect_direction": "first_vs_second"},
                                    entry_method="manual")
        replay_again = self.client.get(f"/api/tasks/{task}/analysis/synthesis",
                                       params={**SPEC, "run_id": run_id},
                                       headers=self.owner["headers"])
        self.assertEqual(stored["result"]["pooled_analysis"],
                         replay_again.json()["pooled_analysis"])
        recalculated = self.client.get(f"/api/tasks/{task}/analysis/synthesis",
                                       params=SPEC, headers=self.owner["headers"])
        self.assertNotEqual(stored["result"]["pooled_analysis"],
                            recalculated.json()["pooled_analysis"])

    def _screener_path(self, task_id: str) -> Path:
        info = tasks_mod.find_task(task_id, backend_main.DATA_DIR)
        return backend_main._screener_db(info, self.owner["username"])

    def test_synthesis_run_id_scope_mismatch_is_409(self):
        task = self._new_task(self.owner, "irl2-replay-bad")
        self._seed(task, self.owner)
        run_id = self._create_run(task, self.owner)
        response = self.client.get(
            f"/api/tasks/{task}/analysis/synthesis",
            params={**SPEC, "outcome": "OTHER", "run_id": run_id},
            headers=self.owner["headers"])
        self.assertEqual(409, response.status_code)
        detail = response.json()["detail"]
        self.assertEqual("analysis_run_scope_mismatch", detail["error_code"])
        self.assertIn("outcome", detail["params"]["mismatch_fields"])

    def test_report_run_id_returns_saved_labels(self):
        task = self._new_task(self.owner, "irl2-report")
        self._seed(task, self.owner)
        run_id = self._create_run(task, self.owner)
        response = self.client.get(
            f"/api/tasks/{task}/analysis/report",
            params={**SPEC, "format": "docx", "run_id": run_id},
            headers=self.owner["headers"])
        self.assertEqual(200, response.status_code, response.text)
        self.assertTrue(response.content.startswith(b"PK"))
        bad = self.client.get(
            f"/api/tasks/{task}/analysis/report",
            params={**SPEC, "format": "docx", "run_id": run_id, "measure": "SMD"},
            headers=self.owner["headers"])
        self.assertEqual(409, bad.status_code)
        self.assertEqual("analysis_run_scope_mismatch",
                         bad.json()["detail"]["error_code"])

    def test_report_run_id_is_frozen_when_library_changes(self):
        """终审应修 1：report 回放是冻结的已保存运行，不重算当前库。

        终审 M5 变异（回放处 ``dict(run["result"])`` 换成 ``synthesize(...)``）
        曾让全部旧用例仍绿：既有用例都在「保存后库未变」场景下断言，重算与
        保存值恰好相等，区分不了两种实现。本用例把「保存 → 改库 → 回放逐字
        等于保存值、且不等于当前库重算」钉成回归红线。tex 报告是纯文本且无
        生成时间戳，可做字节级比较。
        """
        task = self._new_task(self.owner, "irl2-report-frozen")
        self._seed(task, self.owner)
        run_id = self._create_run(task, self.owner)
        # 单条读取接口撤掉后，保存值直接从筛选员库读回。
        from coscreen.analysis_storage import load_analysis_run
        from coscreen import review_workflow as workflow
        with closing(workflow.connect(self._screener_path(task), read_only=True)) as conn:
            saved = load_analysis_run(conn, run_id)["result"]
        params = {**SPEC, "format": "tex", "run_id": run_id}
        frozen = self.client.get(f"/api/tasks/{task}/analysis/report",
                                 params=params, headers=self.owner["headers"])
        self.assertEqual(200, frozen.status_code, frozen.text)
        # 改库：s1 的效应值换掉，保存值与当前库重算从此分道扬镳。
        review_analysis.save_effect(self._screener_path(task), "s1", "C", "O", "T",
                                    "MD", 7.0, 0.3, "k1",
                                    {"effect_direction": "first_vs_second"},
                                    entry_method="manual")
        replay = self.client.get(f"/api/tasks/{task}/analysis/report",
                                 params=params, headers=self.owner["headers"])
        self.assertEqual(200, replay.status_code, replay.text)
        # 冻结：回放与改库前逐字节相同（pooled / CI 等全部取自保存结果）。
        self.assertEqual(frozen.content, replay.content)
        text = replay.content.decode("utf-8").replace(r"\allowbreak{}", "")
        self.assertIn(f"Pooled estimate & {float(saved['pooled']):.4g}", text)
        # tex 里 % 被转义成 \%（_latex_escape）。
        self.assertIn(f"95\\% CI & {float(saved['ci_low']):.4g} to "
                      f"{float(saved['ci_high']):.4g}", text)
        # 且确实不等于按当前库重算的值（变异落地时这里必红）。
        recalculated = self.client.get(
            f"/api/tasks/{task}/analysis/report",
            params={**SPEC, "format": "tex"}, headers=self.owner["headers"])
        self.assertEqual(200, recalculated.status_code, recalculated.text)
        self.assertNotEqual(recalculated.content, replay.content)
        recalc = self.client.get(f"/api/tasks/{task}/analysis/synthesis",
                                 params=SPEC, headers=self.owner["headers"]).json()
        self.assertNotEqual(saved["pooled"], recalc["pooled"])
        recalc_text = (recalculated.content.decode("utf-8")
                       .replace(r"\allowbreak{}", ""))
        self.assertIn(f"Pooled estimate & {float(recalc['pooled']):.4g}", recalc_text)
        self.assertNotIn(f"Pooled estimate & {float(saved['pooled']):.4g}",
                         recalc_text)

    def test_preview_and_bundle_are_frozen_when_library_changes(self):
        """终审应修 1（复算侧）：预览与 ZIP 同样只回放保存的那次运行。

        改库后预览响应逐字节不变；ZIP 逐成员不变（掩掉 manifest 的
        ``generated_at``）；``pilot_result.json`` 逐字保留保存的 pooled / CI；
        ``analysis_input.csv`` 与保存快照一致，而与按当前库新跑的运行不同
        （保证「冻结」不是恒真：改动在新运行里可见）。
        """
        task = self._new_task(self.owner, "irl2-handoff-frozen")
        self._seed(task, self.owner)
        run_id = self._create_run(task, self.owner)
        # 单条读取接口撤掉后，保存值直接从筛选员库读回。
        from coscreen.analysis_storage import load_analysis_run
        from coscreen import review_workflow as workflow
        with closing(workflow.connect(self._screener_path(task), read_only=True)) as conn:
            saved = load_analysis_run(conn, run_id)["result"]
        preview_before = self._preview(task, run_id, self.owner)
        bundle_before = self._bundle(task, run_id, self.owner)
        self.assertEqual(200, preview_before.status_code, preview_before.text)
        self.assertEqual(200, bundle_before.status_code, bundle_before.text)
        review_analysis.save_effect(self._screener_path(task), "s1", "C", "O", "T",
                                    "MD", 7.0, 0.3, "k1",
                                    {"effect_direction": "first_vs_second"},
                                    entry_method="manual")
        preview_after = self._preview(task, run_id, self.owner)
        bundle_after = self._bundle(task, run_id, self.owner)
        # 预览：响应字节冻结（预览载荷不含请求时时间戳）。
        self.assertEqual(preview_before.content, preview_after.content)
        # ZIP：逐成员冻结（只掩 manifest.json 的 generated_at 这一已知差异源）。
        with zipfile.ZipFile(io.BytesIO(bundle_before.content)) as first, \
                zipfile.ZipFile(io.BytesIO(bundle_after.content)) as second:
            self.assertEqual(sorted(first.namelist()), sorted(second.namelist()))
            for name in first.namelist():
                self.assertEqual(
                    self._normalize_member(name, first.read(name), run_id),
                    self._normalize_member(name, second.read(name), run_id),
                    f"{name} changed after the library moved on")
            pilot = json.loads(second.read("pilot_result.json"))["reviewflow_result"]
            for key in ("pooled_analysis", "ci_analysis_low", "ci_analysis_high"):
                self.assertEqual(saved[key], pilot[key], key)
            self.assertEqual(saved["effects"], pilot["effects"])
            replay_input = second.read("analysis_input.csv")
        # 冻结不是恒真：按当前库新跑的运行能看到改动。
        new_run_id = self._create_run(task, self.owner)
        self.assertNotEqual(run_id, new_run_id)
        self.assertNotEqual(
            preview_before.content,
            self._preview(task, new_run_id, self.owner).content)
        with zipfile.ZipFile(io.BytesIO(
                self._bundle(task, new_run_id, self.owner).content)) as fresh:
            self.assertNotEqual(replay_input, fresh.read("analysis_input.csv"))
            fresh_pilot = json.loads(
                fresh.read("pilot_result.json"))["reviewflow_result"]
        self.assertNotEqual(saved["pooled_analysis"],
                            fresh_pilot["pooled_analysis"])

    def test_report_without_run_id_is_unchanged(self):
        """回归：不传 run_id 时沿用既有的重算+当前标签路径。"""
        task = self._new_task(self.owner, "irl2-report-legacy")
        self._seed(task, self.owner)
        response = self.client.get(
            f"/api/tasks/{task}/analysis/report",
            params={**SPEC, "format": "docx"}, headers=self.owner["headers"])
        self.assertEqual(200, response.status_code, response.text)
        self.assertTrue(response.content.startswith(b"PK"))

    # -- task-level identifiers --------------------------------------------
    _ISO_TS = re.compile(rb"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}"
                         rb"(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?")
    _SHA256_HEX = re.compile(rb"\b[0-9a-f]{64}\b")

    def _normalize_member(self, name: str, payload: bytes, run_id: str) -> bytes:
        """掩去运行标识与**由它派生的**摘要，不掩无关字节。

        只做三件事：把 ``run_id`` 换成占位符、把 ISO 时间戳换成占位符、把
        ``manifest.json`` 里逐文件 ``sha256``/``content_sha256`` 与 README 文件表
        里由它们派生的 64 位十六进制行换成占位符。``specification.json`` 的
        ``snapshot_hash`` **保持原样**——它是内容哈希，两份数据相同的运行本应
        相同；若某任务名真的混进快照，这里会如实变红。

        「任务名派生值」因此没有任何被埋掉的余地：除上述【已知与 run_id /
        时间戳绑定】的字段外，任何多出来的字节差异都会让断言失败。
        """
        text = payload.replace(run_id.encode("utf-8"), b"<RUN_ID>")
        text = self._ISO_TS.sub(b"<TIMESTAMP>", text)
        if name == "manifest.json":
            document = json.loads(text)
            document["generated_at"] = "<TIMESTAMP>"
            document["content_sha256"] = "<SHA256>"
            for entry in document.get("files", []):
                entry["sha256"] = "<SHA256>"
            return json.dumps(document, ensure_ascii=False, sort_keys=True,
                              indent=2).encode("utf-8")
        if name == "README.md":
            # 文件表里的 SHA-256 列（每行第 3 列）随 run_id 变化。
            return self._SHA256_HEX.sub(b"<SHA256>", text)
        return text

    @staticmethod
    def _json_keys(value: object) -> set[str]:
        keys: set[str] = set()
        if isinstance(value, dict):
            for key, child in value.items():
                keys.add(str(key))
                keys |= ReproductionApiTests._json_keys(child)
        elif isinstance(value, list):
            for child in value:
                keys |= ReproductionApiTests._json_keys(child)
        return keys

    def test_two_tasks_with_identical_data_produce_byte_identical_bundles(self):
        """D2-27 强判别：任务名完全不同的两个任务、同一份分析数据 → 掩掉
        ``run_id`` 与时间戳后，两个包的**每个成员文件逐字节相同**。

        这条一次性排除任何形式的「任务名派生」（哈希截断、slug、前缀、编号…）：
        只要包内存在由任务名派生的字节，两个包就会不同。
        """
        names = ("机密 肿瘤 免疫 试验", "公开 心血管 观察 研究")
        tasks = []
        for name in names:
            task = self._new_task(self.owner, name)
            if task in tasks:  # 同一进程内任务名唯一；防御性去重
                raise AssertionError(f"task name collision: {name}")
            tasks.append(task)
        self.assertNotEqual(tasks[0], tasks[1])
        payloads = []
        for task, name in zip(tasks, names):
            self._seed(task, self.owner)
            run_id = self._create_run(task, self.owner)
            response = self._bundle(task, run_id, self.owner)
            self.assertEqual(200, response.status_code, response.text)
            # 任务名与派生 slug 均不得出现在包的原始字节里。
            for token in (name, name.replace(" ", ""), task):
                self.assertNotIn(token.encode("utf-8"), response.content,
                                 f"bundle for {task!r} leaks {token!r}")
            with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                members = {entry: archive.read(entry) for entry in archive.namelist()}
            payloads.append((run_id, members))

        (first_id, first), (second_id, second) = payloads
        self.assertEqual(set(first), set(second))
        for name in sorted(first):
            normalized_a = self._normalize_member(name, first[name], first_id)
            normalized_b = self._normalize_member(name, second[name], second_id)
            self.assertEqual(normalized_a, normalized_b,
                             f"{name} differs between the two tasks after masking")

    def test_bundle_contains_no_task_level_identifier_keys(self):
        """D2-27：包内任何文件都没有名为 task_id/task_ref/project_id 的键。"""
        forbidden = {"task_id", "task_ref", "project_id", "project_id_replaced",
                     "project_id_present", "scope_verified"}
        task = self._new_task(self.owner, "irl2-key-scan")
        self._seed(task, self.owner)
        run_id = self._create_run(task, self.owner)
        response = self._bundle(task, run_id, self.owner)
        self.assertEqual(200, response.status_code, response.text)
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            for name in archive.namelist():
                payload = archive.read(name)
                if name.endswith(".json"):
                    keys = self._json_keys(json.loads(payload))
                    self.assertFalse(keys & forbidden, f"{name} has {keys & forbidden}")
                elif name.endswith(".csv"):
                    header = payload.decode("utf-8-sig").splitlines()[0]
                    columns = {column.strip().strip('"')
                               for column in header.split(",")}
                    self.assertFalse(columns & forbidden,
                                     f"{name} has {columns & forbidden}")
            manifest = json.loads(archive.read("manifest.json"))
            self.assertNotIn("task", manifest)
            spec = json.loads(archive.read("specification.json"))
            self.assertEqual({"run_id", "created_at", "software_version",
                              "snapshot_hash", "analysis_type", "algorithm_version",
                              "model_scope"}, set(spec["run"]))


if __name__ == "__main__":
    unittest.main()
