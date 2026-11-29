"""r13 · W2/W4 测试卫生钉子（登记尾巴⑤）。

W2 仍由模块恢复导入前的环境。W4 从共享根属主借用环境，模块收尾归还借用，
由属主退出时恢复环境。两个用例都验证模块收尾后其使用的数据根仍存在。
两种契约在独立子进程验证，以保证导入期冻结的 ``main.DATA_DIR`` 与当前根一致。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
W2 = REPO / "build" / "tests" / "test_pdf_fetch_api.py"
W4 = REPO / "build" / "tests" / "test_w4_study_design.py"

_SUBPROCESS_SCRIPT = r"""
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

repo = Path(sys.argv[1])
label = sys.argv[2]
sys.path.insert(0, str(repo))
sys.path.insert(0, str(repo / "build" / "tests"))

def load(name):
    spec = importlib.util.spec_from_file_location(name, repo / "build" / "tests" / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def read_env():
    return [os.environ.get("REVIEWFLOW_MODE"), os.environ.get("COBOOKSHELF_DATA_DIR")]

with tempfile.TemporaryDirectory(prefix="r13-sentinel-") as sentinel:
    os.environ["REVIEWFLOW_MODE"] = "r13-sentinel-mode"
    os.environ["COBOOKSHELF_DATA_DIR"] = sentinel
    result = {"entry": read_env()}
    if label == "w2":
        module = load("test_pdf_fetch_api")
        result["fixture_dir"] = module.fixture.name
        result["during"] = read_env()
        module.tearDownModule()
        result["fixture_exists_after_teardown"] = os.path.isdir(module.fixture.name)
    else:
        import _bare_env
        with _bare_env.bare_scope() as owner:
            os.environ["REVIEWFLOW_MODE"] = "r13-lease-mode"
            module = load("test_w4_study_design")
            module.setUpModule()
            result["during"] = read_env()
            result["frozen_root_matches"] = module.main_mod.DATA_DIR.samefile(sentinel)
            result["borrows_before_teardown"] = owner.borrows
            module.tearDownModule()
            result["borrows_after_teardown"] = owner.borrows
            result["env_after_teardown"] = read_env()
            result["fixture_exists_after_teardown"] = os.path.isdir(sentinel)
    result["exit"] = read_env()
    result["sentinel_exists_at_exit"] = os.path.isdir(sentinel)
    print("R13_ENV_JSON:" + json.dumps(result))
"""


class TestHygieneSourceTests(unittest.TestCase):
    def test_w2_saves_restores_env_and_keeps_shared_dir(self):
        source = W2.read_text(encoding="utf-8")
        self.assertIn("_ORIGINAL_ENV", source, "导入期原值必须保存")
        self.assertIn("def tearDownModule(", source, "模块结束必须恢复环境")
        self.assertNotIn("fixture.cleanup()", source, "不得清理共享数据目录")
        self.assertIn("cls._saved_env", source, "类运行期也必须保存/恢复环境")

    def test_w4_saves_restores_env_and_keeps_shared_dir(self):
        source = W4.read_text(encoding="utf-8")
        self.assertIn('_bare_env.acquire(mode="server", prefer_existing=True)', source)
        self.assertIn("_bare_env.ensure_safe_for_execution()", source)
        self.assertIn("def tearDownModule(", source)
        self.assertIn("_bare_env.release(_BARE)", source)
        self.assertNotIn("_fixture.cleanup()", source, "不得清理共享数据目录")
        self.assertIn("cls._saved_env", source)

    def _probe_fixture(self, label):
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        proc = subprocess.run(
            [sys.executable, "-c", _SUBPROCESS_SCRIPT, str(REPO), label],
            cwd=str(REPO), env=env, capture_output=True, text=True, timeout=180)
        self.assertEqual(proc.returncode, 0,
                         f"子进程失败：{proc.stdout}\n{proc.stderr}")
        marker = [line for line in proc.stdout.splitlines()
                  if line.startswith("R13_ENV_JSON:")]
        self.assertEqual(len(marker), 1, proc.stdout)
        return json.loads(marker[0][len("R13_ENV_JSON:"):])

    def test_import_phase_env_is_restored_in_fresh_process(self):
        w2 = self._probe_fixture("w2")
        self.assertEqual(w2["during"], ["server", w2["fixture_dir"]])
        self.assertNotEqual(w2["fixture_dir"], w2["entry"][1])
        self.assertEqual(w2["exit"], w2["entry"])
        self.assertTrue(w2["fixture_exists_after_teardown"])
        self.assertTrue(w2["sentinel_exists_at_exit"])

        w4 = self._probe_fixture("w4")
        self.assertEqual(w4["during"], ["r13-lease-mode", w4["entry"][1]])
        self.assertTrue(w4["frozen_root_matches"])
        self.assertEqual(w4["borrows_before_teardown"], 1)
        self.assertEqual(w4["borrows_after_teardown"], 0)
        self.assertEqual(w4["env_after_teardown"], w4["during"])
        self.assertTrue(w4["fixture_exists_after_teardown"])
        self.assertEqual(w4["exit"], w4["entry"])
        self.assertTrue(w4["sentinel_exists_at_exit"])


if __name__ == "__main__":
    unittest.main()
