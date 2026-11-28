# -*- coding: utf-8 -*-
"""IRL-1 集成交付 · INT-B｜一键造数脚本的可复现性测试。

在**全新临时数据目录**上跑 `build/scripts/irl_handoff_seed.py`（进程内模式，
真实 TestClient + 真实 SQLite），断言：

* 十一个场景各建出一个任务，且各自的关键起始状态成立（每场景 ≥2 条语义
  断言，不是「状态码 200」）；
* 清单 JSON 里没有 ``password`` / ``token`` 字段；
* 带 ``--samples`` 运行时：所有样例可解析、全文没有 ``Bearer ``、JWT 形态
  字符串、``"password"``、临时目录绝对路径；
* 护栏：``--data-dir`` 落在 ``build/data/`` 或主检出内时拒绝运行；缺 ``--yes``
  拒绝运行。

运行：``pytest build/tests/test_irl_handoff_seed.py -q``。
"""
from __future__ import annotations

import json
import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "build" / "scripts" / "irl_handoff_seed.py"
PYTHON = sys.executable

#: 独立子进程运行（脚本自己设 COBOOKSHELF_DATA_DIR 并在导入期冻结 DATA_DIR，
#: 不能与本测试进程共用同一个应用实例）。
RUN_TIMEOUT = 900


def run_seed(*args: str, expect_ok: bool = True) -> subprocess.CompletedProcess:
    env = {key: value for key, value in os.environ.items()
           if key not in ("COBOOKSHELF_DATA_DIR", "REVIEWFLOW_MODE")}
    env["PYTHONIOENCODING"] = "utf-8"
    command = [PYTHON, "-X", "utf8", "-I", "-B", str(SCRIPT), *args]
    result = subprocess.run(command, cwd=str(REPO_ROOT), env=env,
                            capture_output=True, text=True, encoding="utf-8",
                            timeout=RUN_TIMEOUT)
    if expect_ok and result.returncode != 0:
        raise AssertionError("seed script failed (%s): %s\n%s"
                             % (result.returncode, result.stdout[-2000:],
                                result.stderr[-4000:]))
    return result


class HandoffSeedTests(unittest.TestCase):
    """整套跑一次（脚本较慢），各用例共享产物。"""

    _SHARED: dict = {}

    @classmethod
    def setUpClass(cls):
        if "data_dir" in cls._SHARED:
            return
        root = Path(tempfile.mkdtemp(prefix="rf_intb_seed_"))
        data_dir = root / "data"
        samples = root / "samples"
        data_dir.mkdir()
        samples.mkdir()
        result = run_seed("--data-dir", str(data_dir), "--samples", str(samples),
                          "--manifest", "--yes")
        cls._SHARED.update({
            "root": root,
            "data_dir": data_dir,
            "samples": samples,
            "stdout": result.stdout,
            "manifest_path": data_dir.parent / "irl_handoff_manifest.json",
        })

    @classmethod
    def tearDownClass(cls):
        root = cls._SHARED.get("root")
        if root is not None:
            import shutil
            shutil.rmtree(root, ignore_errors=True)

    # -- helpers ---------------------------------------------------------
    @classmethod
    def manifest(cls) -> dict:
        if "manifest" not in cls._SHARED:
            cls._SHARED["manifest"] = json.loads(
                cls._SHARED["manifest_path"].read_text(encoding="utf-8"))
        return cls._SHARED["manifest"]

    @classmethod
    def scenario(cls, number: int) -> dict:
        for entry in cls.manifest()["scenarios"]:
            if entry["scenario"] == number:
                return entry
        raise AssertionError("scenario %d missing from manifest" % number)

    @classmethod
    def observed(cls, number: int) -> dict:
        return cls.scenario(number)["observed"]

    # -- 1. 十一个任务都建出来 + 清单形状 --------------------------------
    def test_manifest_lists_all_eleven_scenarios(self):
        manifest = self.manifest()
        self.assertEqual([entry["scenario"] for entry in manifest["scenarios"]],
                         list(range(1, 12)))
        for entry in manifest["scenarios"]:
            self.assertTrue(entry["task_id"], entry)
            self.assertTrue(entry["task_name"], entry)
            self.assertIn(entry["login_as"], {name for name, _, _ in (
                ("irl_owner", "", ""), ("irl_adjudicator", "", ""),
                ("irl_member", "", ""), ("irl_readonly", "", ""))})
            self.assertTrue(entry["next_steps"], entry)
            self.assertTrue(entry["endpoints"], entry)
            self.assertTrue(entry["observed"], entry)

    def test_manifest_has_no_password_or_token_fields(self):
        text = self._SHARED["manifest_path"].read_text(encoding="utf-8")
        # 键名层面：不能出现 password / token 字段
        payload = json.loads(text)
        found = []

        def walk(node, path=""):
            if isinstance(node, dict):
                for key, value in node.items():
                    if key.lower() in ("password", "token", "access_token"):
                        found.append(path + "/" + key)
                    walk(value, path + "/" + key)
            elif isinstance(node, list):
                for index, item in enumerate(node):
                    walk(item, "%s[%d]" % (path, index))

        walk(payload)
        self.assertEqual(found, [], "清单里不得有密码 / 令牌字段：%s" % found)
        self.assertNotIn("Bearer ", text)
        self.assertIsNone(re.search(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.",
                                    text))

    def test_stdout_prints_passwords_once_and_states_server_mode(self):
        stdout = self._SHARED["stdout"]
        # 每个账号各一行密码（只在标准输出出现一次）
        for username in ("irl_owner", "irl_adjudicator", "irl_member",
                         "irl_readonly"):
            self.assertRegex(stdout, r"%s = Irl-[A-Za-z0-9]{10,}" % username)
        self.assertIn("服务器模式", stdout)
        self.assertIn("文档不保存密码", stdout)

    # -- 2. 场景 1–3 -----------------------------------------------------
    def test_scenario_1_identity_review(self):
        observed = self.observed(1)
        self.assertEqual(observed["awaiting_identity_review_count"], 1)
        self.assertIn("identity_conflict", observed["candidate_kinds"])
        self.assertGreaterEqual(observed["identity_candidate_count"], 1)

    def test_scenario_2_withdraw_after_screening(self):
        observed = self.observed(2)
        self.assertEqual(observed["screened_total"], 2)
        self.assertEqual(observed["assessed"], 2)
        self.assertEqual(observed["withdrawable_occurrences"], 1)
        self.assertTrue(observed["withdrawable_batch"])

    def test_scenario_3_restore_after_withdraw(self):
        # 交付的**起始状态**是「已撤回、可恢复」（恢复只在演示任务上执行）
        observed = self.observed(3)
        self.assertEqual(observed["reports_archived"], 1)
        self.assertTrue(observed["report_archived"])
        self.assertEqual(observed["operation_count"], 1)
        self.assertTrue(observed["withdraw_operation_id"].startswith("op-"))
        self.assertNotIn("restore_occurrences", observed,
                         "起始状态任务不应已经恢复（恢复属演示任务）")

    # -- 3. 场景 4–7 -----------------------------------------------------
    def test_scenario_4_split_merged_report(self):
        observed = self.observed(4)
        self.assertEqual(observed["report_count"], 1)
        self.assertEqual(observed["occurrence_count"], 2)
        self.assertEqual(observed["confirmed_duplicate_count"], 1)

    def test_scenario_5_two_reports_one_study(self):
        observed = self.observed(5)
        self.assertEqual(observed["included_reports_value"], 2)
        self.assertEqual(observed["included_studies_value"], 1)
        self.assertEqual(observed["study_links"], 2)

    def test_scenario_6_one_report_two_studies(self):
        observed = self.observed(6)
        self.assertEqual(observed["studies_with_report"], observed["expected"])
        self.assertEqual(len(observed["studies_with_report"]), 2)
        self.assertEqual(observed["study_count"], 3)

    def test_scenario_7_fulltext_not_retrieved(self):
        observed = self.observed(7)
        self.assertEqual(observed["reports_not_retrieved"], 1)
        self.assertTrue(observed["certain"])
        self.assertEqual(observed["catalogue_retrieval"].get("N2"),
                         "not_retrieved")
        self.assertEqual(observed["catalogue_retrieval"].get("N1"), "retrieved")

    # -- 4. 场景 8–11 ----------------------------------------------------
    def test_scenario_8_team_roles_and_conflict(self):
        observed = self.observed(8)
        self.assertEqual(observed["participant_count"], 4)
        self.assertEqual(observed["business_roles"], ["coder", "reconciler"])
        self.assertEqual(observed["stale_commit_status"], 409)
        self.assertEqual(observed["stale_commit_code"], "stale_preview")
        self.assertEqual(observed["member_decision"], "exclude")

    def test_scenario_9_blocked_cleanup(self):
        observed = self.observed(9)
        self.assertEqual(observed["download_status"], 410)
        self.assertEqual(observed["download_code"], "original_removed")
        self.assertFalse(observed["purge_can_commit"])
        self.assertIn("purge_blocked", observed["purge_issues"])
        self.assertEqual(observed["operation_count"], 1)

    def test_scenario_10_field_provenance(self):
        # 起始状态：B 库那条**可撤回**（预览可提交、字段行已列出），
        # 撤回/恢复只发生在演示任务上（见下一条样例用例）。
        observed = self.observed(10)
        self.assertTrue(observed["b_row_withdrawable"])
        self.assertTrue(observed["preview_can_commit"])
        self.assertEqual(observed["fields_recomputed"], 1)
        self.assertEqual(observed["fields_kept_manual"], 0)
        self.assertEqual(observed["fields_needs_review"], 0)
        self.assertEqual(observed["fields_kept_no_source"], 0)
        rows = observed["field_rows"]
        self.assertEqual([row["object_id"] for row in rows], ["FA1/url"])
        self.assertEqual(rows[0]["effect"], "recompute")
        self.assertEqual(observed["details_total"], 3)
        self.assertEqual(observed["capabilities_fields_needs_review"], [])
        # 起始状态任务上**没有**发生撤回（提交/恢复的键只出现在演示任务）
        for key in ("receipt_fields", "receipt_field_changes",
                    "restore_counts", "restore_receipt_fields_restored"):
            self.assertNotIn(key, observed, key)

    def test_scenario_10_samples_show_withdraw_commit_and_restore(self):
        """样例链必须走通 撤回预览 → 提交（字段重算）→ 恢复（字段层逆操作）。"""
        folder = next(path for path in self._SHARED["samples"].iterdir()
                      if path.name.startswith("10-"))
        names = sorted(item.name for item in folder.glob("*.json"))
        self.assertTrue(any("preview-withdraw-library-b" in n for n in names),
                        names)
        self.assertTrue(any("commit-withdraw" in n for n in names), names)
        self.assertTrue(any("preview-restore" in n for n in names), names)
        self.assertTrue(any("commit-restore" in n for n in names), names)
        commit = json.loads((folder / next(
            name for name in names if "commit-withdraw" in name)
        ).read_text(encoding="utf-8"))
        changes = commit["response"]["body"]["field_changes"]
        self.assertEqual([item["field"] for item in changes], ["url"])
        self.assertEqual(changes[0]["action"], "recompute")
        self.assertEqual(changes[0]["after"], "")
        restore = json.loads((folder / next(
            name for name in names if "commit-restore" in name)
        ).read_text(encoding="utf-8"))
        body = restore["response"]["body"]
        self.assertEqual(body["counts"]["fields_restored"], 1)
        self.assertEqual(body["counts"]["fields_restore_conflicts"], 0)
        # 回执把逐字段恢复写进 field_changes；顶层 fields_restored 只在
        # 「本命令还恢复了别的东西」时给明细，这里为 None 属正常。
        self.assertIsNone(body.get("fields_restored"))
        restored = body["field_changes"]
        self.assertEqual([(item["field"], item["action"]) for item in restored],
                         [("url", "restore")])
        self.assertEqual(restored[0]["after"], "https://example.test/field-b")

    def test_scenario_11_prisma_baseline_and_snapshot(self):
        observed = self.observed(11)
        # 六行基准：识别 6、去重 2、初筛 4（db 3 + other 1）、评估 3、纳入 2
        self.assertEqual(observed["identified"], 6)
        self.assertEqual(observed["duplicates"], 2)
        self.assertEqual(observed["screened"], 3)
        self.assertEqual(observed["reports_assessed"], 3)
        self.assertEqual(observed["included_reports"], 2)
        self.assertEqual(observed["freeze_status"], 200)
        self.assertTrue(observed["snapshot_id"].startswith("ps-"))
        self.assertTrue(observed["study_id"].startswith("study-"))
        # 对照任务（只做完初筛、未核对）的导出带草稿标记
        self.assertTrue(observed["draft_task_id"])
        self.assertEqual(observed["draft_preview_status"], 200)
        self.assertEqual(observed["draft_review_status"], "incomplete")

    # -- 5. 样例：可解析 + 无泄漏 ----------------------------------------
    def test_samples_parse_and_are_desensitised(self):
        samples = self._SHARED["samples"]
        files = sorted(samples.rglob("*.json"))
        self.assertGreaterEqual(len(files), 100, "样例文件太少：%d" % len(files))
        # 十一个场景子目录都在（另有任务 2 / 任务 3 两组样例）
        dirs = sorted(item.name for item in samples.iterdir() if item.is_dir())
        scenario_dirs = [name for name in dirs if name[:2].isdigit()
                         and int(name[:2]) <= 11]
        self.assertEqual(len(scenario_dirs), 11, dirs)
        for number in range(1, 12):
            prefix = "%02d-" % number
            self.assertTrue(any(name.startswith(prefix) for name in dirs), dirs)
            self.assertTrue((samples / [d for d in dirs
                                        if d.startswith(prefix)][0]
                             / "README.md").is_file())
        jwt = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.")
        tmp_text = str(self._SHARED["data_dir"])
        tmp_root = str(self._SHARED["root"])
        for path in files:
            text = path.read_text(encoding="utf-8")
            payload = json.loads(text)  # 必须可解析
            self.assertIn("request", payload, path)
            self.assertIn("response", payload, path)
            self.assertNotIn("Bearer ", text, path)
            self.assertNotIn('"password"', text, path)
            self.assertIsNone(jwt.search(text), path)
            self.assertNotIn(tmp_text.replace("\\", "\\\\"), text, path)
            self.assertNotIn(tmp_text, text, path)
            self.assertNotIn(tmp_root, text, path)
            # Authorization 请求头一律不落样例
            headers = payload["request"].get("headers") or {}
            self.assertFalse(any(key.lower() == "authorization"
                                 for key in headers), path)

    def test_every_sample_step_is_a_real_api_operation(self):
        """样例记录的「方法 + 路径」必须是应用真实路由表里的操作。

        只校验「以 /api/ 开头」不够（复审 M4）：这里按与应用同一套归一化把
        具体路径还原成模板，再与 ``main.app.routes`` 的操作集合比对。
        """
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "irl_handoff_seed_mod", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        from custom_backend import main as backend_main
        routes = module.route_templates(backend_main.app)
        by_method = module.route_methods(backend_main.app)
        self.assertTrue(by_method.get("POST"), "路由表为空")
        self.assertIn("/api/tasks/{}/import", by_method.get("POST"))
        unseen = []
        checked = 0
        for path in sorted(self._SHARED["samples"].rglob("*.json")):
            payload = json.loads(path.read_text(encoding="utf-8"))
            method = payload["request"]["method"].upper()
            raw = payload["request"]["path"]
            checked += 1
            if not module.is_real_operation(routes, method, raw):
                unseen.append((str(path.relative_to(self._SHARED["samples"])),
                               method, raw))
        self.assertGreater(checked, 100, checked)
        self.assertEqual(unseen[:10], [],
                         "样例步骤不是真实 API 操作：%s" % unseen[:10])

    def test_task2_bundle_samples_expose_text_members(self):
        """包下载步必须记录包内清单 + 文本成员原文（不能只留有损的字节流）。"""
        folder = self._SHARED["samples"] / "20-task2-reproduction"
        self.assertTrue(folder.is_dir(), folder)
        files = sorted(folder.glob("*.json"))
        bundle = None
        for path in files:
            payload = json.loads(path.read_text(encoding="utf-8"))
            body = payload["response"].get("body")
            if isinstance(body, dict) and "bundle_files" in body:
                bundle = body
                break
        self.assertIsNotNone(bundle, "没有找到包下载步（bundle_files 不在任何响应体里）")
        # 包内清单：成员名 + 未压缩大小
        self.assertTrue(bundle["bundle_files"], bundle["bundle_files"])
        for entry in bundle["bundle_files"]:
            self.assertIn("name", entry, entry)
            self.assertIn("uncompressed_bytes", entry, entry)
            self.assertGreater(entry["uncompressed_bytes"], 0, entry)
        # 文本成员原文：至少这四份
        texts = bundle["text_members"]
        for member in ("manifest.json", "specification.json", "README.md",
                       "run_analysis.R"):
            found = [name for name in texts if name.endswith(member)]
            self.assertTrue(found, "%s 原文缺失：%s" % (member, sorted(texts)))
        # manifest.json 原文里 review 块四个字段都在
        manifest = json.loads(next(value for name, value in texts.items()
                                   if name.endswith("manifest.json")))
        review = manifest.get("review")
        self.assertIsInstance(review, dict, manifest)
        for key in ("review_status", "review_reason", "review_marked_at",
                    "input_pending_review"):
            self.assertIn(key, review, sorted(review))
        # 响应体不再是「字节流按文本」：不含 PNG/PDF 之类的二进制噪声
        raw = json.dumps(bundle, ensure_ascii=False)
        self.assertNotIn("\x00", raw)

    def test_samples_cover_required_task1_stages(self):
        """覆盖面的最低钉子（任务 1 后补阶段都要有样例）。"""
        samples = self._SHARED["samples"]
        corpus = "\n".join(path.read_text(encoding="utf-8")
                           for path in samples.rglob("*.json")).lower()
        # 撤回的字段层
        self.assertIn("field_changes", corpus)
        self.assertIn('"effect": "recompute"', corpus)
        self.assertIn("fields_needs_review", corpus)
        # 撤回后的流程图口径（D1-83 去向格）
        self.assertIn("subtracted_from_identified", corpus)
        self.assertIn("records_removed_before_screening", corpus)
        # 冻结与同快照导出
        self.assertIn("snapshot_id", corpus)
        self.assertIn("x-reviewflow-review-status", corpus)
        # 过期预览 409 与原件缺失 410
        self.assertIn("stale_preview", corpus)
        self.assertIn("original_removed", corpus)
        # 任务 2：同一 run_id 的复算预览与 ZIP（包内清单 / 脚本 / 规格）
        self.assertIn("support_level", corpus)
        self.assertIn("reproduction", corpus)
        self.assertIn("run_analysis.r", corpus)
        # 任务 3：基准集、回测、候选词、语法校验、PRESS 自查
        self.assertIn("quality_run_id", corpus)
        self.assertIn("benchmark_item", corpus)
        self.assertIn("dialect", corpus)
        # 研究图命令的预览 / 提交 / 待复核标记
        self.assertIn("edit_study_links", corpus)
        self.assertIn("created_study_ids", corpus)

    # -- 6. 护栏 ---------------------------------------------------------
    def test_refuses_repository_build_data_dir(self):
        target = REPO_ROOT / "build" / "data" / "intb-should-never-exist"
        result = run_seed("--data-dir", str(target), "--yes", expect_ok=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("拒绝运行", result.stdout + result.stderr)
        self.assertFalse(target.exists(), "护栏必须拒绝且不建目录")

    def test_refuses_without_yes(self):
        root = Path(tempfile.mkdtemp(prefix="rf_intb_noyes_"))
        try:
            target = root / "data"
            target.mkdir()
            result = run_seed("--data-dir", str(target), expect_ok=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("--yes", result.stdout + result.stderr)
            # 拒绝时不建任何任务
            self.assertEqual(list(target.iterdir()), [])
        finally:
            import shutil
            shutil.rmtree(root, ignore_errors=True)

    @unittest.skipUnless(os.name == "nt" and Path("E:/mubi-reviewflow").exists(),
                         "Windows main checkout is unavailable")
    def test_refuses_main_checkout(self):
        result = run_seed("--data-dir", "E:/mubi-reviewflow/build/data/intb-probe",
                          "--yes", expect_ok=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("拒绝运行", result.stdout + result.stderr)

class HandoffSeedGuardTests(unittest.TestCase):
    def test_refuses_configured_forbidden_root_on_any_platform(self):
        spec = importlib.util.spec_from_file_location("irl_handoff_seed_guard", SCRIPT)
        seed = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(seed)
        with tempfile.TemporaryDirectory(prefix="rf_guard_") as tmp:
            root = Path(tmp) / "main-checkout"
            root.mkdir()
            with patch.object(seed, "forbidden_roots", return_value=[root]):
                for target in (root, root / "build" / "data" / "probe"):
                    with self.assertRaisesRegex(SystemExit, "拒绝运行"):
                        seed.validate_data_dir(str(target))
                self.assertEqual(seed.validate_data_dir(str(Path(tmp) / "safe")),
                                 (Path(tmp) / "safe").resolve())


if __name__ == "__main__":
    unittest.main()
