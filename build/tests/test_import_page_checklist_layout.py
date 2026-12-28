# -*- coding: utf-8 -*-
"""导入页页签、任务信息和导入待办的静态检查及隔离实例浏览器测试。

浏览器测试覆盖中文、英文、阿拉伯语和手机宽度。使用本机 Playwright：
    REVIEWFLOW_PLAYWRIGHT=<path>/node_modules/playwright
    PLAYWRIGHT_BROWSERS_PATH=<ms-playwright>
"""
from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import _gate_instance

REPO = Path(__file__).resolve().parents[2]
FRONTEND = REPO / "custom_frontend"
CJS = REPO / "build" / "tests" / "test_import_page_checklist_layout_browser.cjs"
INSTANCE_PORT = 19831
READY_TIMEOUT = 90.0
BROWSER_TESTS = 6
TOKEN_BEFORE_LAYOUT_RULE = "20261228-tags-link"


def _read(name: str) -> str:
    return (FRONTEND / name).read_text(encoding="utf-8")


class ImportChecklistLayoutTests(unittest.TestCase):
    def test_import_header_groups_tabs_and_task_context(self):
        workspace = _read("import_export_workspace.js")
        for name in ("rf-import-head", "io-import-tabs", "rf-import-task-info", "rf-import-info-body",
                     "context-bar", "io-import-mode", "io-import-read-only", "rfImportGuide"):
            self.assertIn(name, workspace)
        self.assertNotIn("page-heading", workspace)
        self.assertIn("rf-import-mode-label", workspace)

    def test_guide_does_not_reserve_a_floating_column(self):
        css = _read("import_export_workspace.css")
        self.assertIn(".rf-import-head", css)
        self.assertNotIn("rf-import-guide-open", css)
        self.assertNotIn("rf-import-guide-open", _read("import_guide.js"))
        self.assertNotRegex(css, r"#rfImportGuide\s*\{[^}]*position\s*:\s*fixed")

    def test_checklist_keeps_its_disclosure_and_keyboard_behaviour(self):
        script = _read("import_guide.js")
        self.assertRegex(script, r"el\('details',\{[^}]*id:'rfImportGuide'")
        self.assertRegex(script, r"el\('summary'")
        self.assertIn("rf-guide-body", script)
        self.assertNotRegex(script, r"el\('details',\{[^}]*\bopen\s*:")

    def test_stylesheet_token_follows_the_content(self):
        html = _read("index.html")
        tokens = set(re.findall(r"import_export_workspace\.css\?v=([^\"]+)", html))
        self.assertEqual(len(tokens), 1, f"令牌引用异常：{tokens}")
        self.assertNotEqual(tokens, {TOKEN_BEFORE_LAYOUT_RULE}, "改了样式内容必须上调 index.html 里的 ?v= 令牌")


def _free_port(start: int) -> int:
    for port in range(start, start + 20):
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise unittest.SkipTest(f"{start}-{start + 19} 没有空闲端口（其他泳道可能正占用）")


def _healthy(port: int) -> bool:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/api/health", timeout=2) as response:
            return response.status == 200
    except (urllib.error.URLError, OSError):
        return False


def _spawn(port: int, data_dir: Path) -> subprocess.Popen:
    env = {**os.environ, "COBOOKSHELF_DATA_DIR": str(data_dir), "REVIEWFLOW_MODE": "server",
           "PYTHONDONTWRITEBYTECODE": "1", "NO_PROXY": "127.0.0.1,localhost"}
    launch = (
        "import sys; sys.path.insert(0, %r)\n"
        "import uvicorn\n"
        "from build.launcher import build_app\n"
        "uvicorn.run(build_app(), host='127.0.0.1', port=%d, log_level='warning')\n"
    ) % (str(REPO), port)
    return _gate_instance.start_logged(data_dir, [sys.executable, "-c", launch],
                                       cwd=str(REPO), env=env, stdout=subprocess.DEVNULL)


def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)


@unittest.skipIf(os.environ.get("CI") == "true", "真实浏览器钉需本地图形会话")
class ImportChecklistLayoutBrowserNailTests(unittest.TestCase):
    """真浏览器钉子（未配置 playwright 时如实 skip，不冒充通过）。"""

    @unittest.skipUnless(os.environ.get("REVIEWFLOW_PLAYWRIGHT") and os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
                         "playwright runtime not configured")
    def test_checklist_and_tab_row_in_browser(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node 不可用")
        data_dir = Path(tempfile.mkdtemp(prefix="rf_import_checklist_"))
        port = _free_port(INSTANCE_PORT)
        instance = _spawn(port, data_dir)
        try:
            deadline = time.monotonic() + READY_TIMEOUT
            while not _healthy(port):
                if instance.poll() is not None:
                    self.fail(f"隔离实例提前退出（端口 {port}）")
                if time.monotonic() > deadline:
                    self.fail(f"隔离实例 {READY_TIMEOUT}s 内未就绪（端口 {port}）")
                time.sleep(0.3)
            proc = subprocess.run(
                [node, "--test", "--test-reporter=tap", str(CJS)], cwd=REPO, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=900,
                env={**os.environ, "REVIEWFLOW_IMPORT_GUIDE_URL": f"http://127.0.0.1:{port}"})
            output = proc.stdout[-6000:] + proc.stderr[-2000:]
            self.assertEqual(proc.returncode, 0, output)
            self.assertIn(f"# pass {BROWSER_TESTS}", proc.stdout, output)
            self.assertIn("# fail 0", proc.stdout, output)
        finally:
            _stop(instance)
            _gate_instance.collect_stderr(data_dir)
            shutil.rmtree(data_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
