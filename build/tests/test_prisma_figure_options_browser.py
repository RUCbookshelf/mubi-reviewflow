"""The flow figure options of a task, in a real browser.

Starts one isolated instance (desktop mode, ``build.launcher.build_app``, the
same entry as the product), lets ``prisma_figure_options_browser.cjs`` prepare
two synthetic tasks with a frozen snapshot each through the API and drive the
real page, then stops the instance and removes its data directory. Without a
configured playwright runtime the test is skipped; it never reports a pass it
did not observe.

    REVIEWFLOW_PLAYWRIGHT=<path>/node_modules/playwright
    PLAYWRIGHT_BROWSERS_PATH=<ms-playwright>
"""
from __future__ import annotations

import os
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

REPO = Path(__file__).resolve().parents[2]
CJS = REPO / "build" / "tests" / "prisma_figure_options_browser.cjs"
PORT = 19443
READY_TIMEOUT = 90.0
EXPECTED_CHECKS = 16


def _free_port(start: int) -> int:
    for port in range(start, start + 20):
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise unittest.SkipTest(f"no free port in {start}-{start + 19}")


def _healthy(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError):
        return False


def _spawn(port: int, data_dir: Path) -> subprocess.Popen:
    env = {**os.environ, "COBOOKSHELF_DATA_DIR": str(data_dir), "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("REVIEWFLOW_MODE", None)
    launch = (
        "import sys; sys.path.insert(0, %r)\n"
        "import uvicorn\n"
        "from build.launcher import build_app\n"
        "uvicorn.run(build_app(), host='127.0.0.1', port=%d, log_level='warning')\n"
    ) % (str(REPO), port)
    return subprocess.Popen([sys.executable, "-c", launch], cwd=str(REPO), env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)
    if proc.stderr:
        proc.stderr.close()


class PrismaFigureOptionsBrowserTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("REVIEWFLOW_PLAYWRIGHT") and os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
                         "playwright runtime not configured")
    def test_the_figure_options_of_the_page_preview_downloads_and_manuscript(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not available")
        data_dir = Path(tempfile.mkdtemp(prefix="rf_figs_data_"))
        artifacts = Path(tempfile.mkdtemp(prefix="rf_figs_files_"))
        port = _free_port(PORT)
        server = _spawn(port, data_dir)
        try:
            deadline = time.monotonic() + READY_TIMEOUT
            while not _healthy(port):
                if server.poll() is not None:
                    err = server.stderr.read().decode("utf-8", "replace")[-2500:] if server.stderr else ""
                    self.fail(f"the isolated instance left early (port {port}):\n{err}")
                if time.monotonic() > deadline:
                    self.fail(f"the isolated instance was not ready within {READY_TIMEOUT}s (port {port})")
                time.sleep(0.3)
            env = {**os.environ, "REVIEWFLOW_FIGURE_URL": f"http://127.0.0.1:{port}",
                   "REVIEWFLOW_FIGURE_FILES": str(artifacts)}
            result = subprocess.run([node, str(CJS)], cwd=str(REPO), env=env, capture_output=True,
                                    text=True, encoding="utf-8", errors="replace", timeout=900)
            output = (result.stdout or "") + (result.stderr or "")
            self.assertEqual(result.returncode, 0, "the browser run failed:\n" + output[-8000:])
            self.assertIn(f'"checks":{EXPECTED_CHECKS}', output,
                          f"all {EXPECTED_CHECKS} browser checks must run:\n" + output[-4000:])
            self.assertIn('"errors":0', output, "no browser check may fail:\n" + output[-4000:])
        finally:
            _stop(server)
            shutil.rmtree(data_dir, ignore_errors=True)
            shutil.rmtree(artifacts, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
