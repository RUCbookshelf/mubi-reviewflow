"""Real-browser gate: importing runs in the background and the page watches by job number.

Starts one isolated server-mode instance (build.launcher.build_app, the same entry as
production), waits for /api/health, hands the address and the scratch data folder to
test_218_import_in_background_browser.cjs and stops the instance and removes its data
folder however the run ends. Without the Playwright environment the test skips honestly
instead of pretending to pass:

    REVIEWFLOW_PLAYWRIGHT=<playwright package>
    PLAYWRIGHT_BROWSERS_PATH=<browser cache>

It can also be run by hand against an instance started separately:

    REVIEWFLOW_MODE=server python build/tests/report_evidence_instance.py --port 19782 --data-dir <scratch>/data
    REVIEWFLOW_IMPORTBG_URL=http://127.0.0.1:19782 \\
    REVIEWFLOW_IMPORTBG_DATA=<scratch>/data \\
    node build/tests/test_218_import_in_background_browser.cjs

Covered: the import page takes the file and shows the progress while the import runs
behind; reloading the page while it runs shows the progress again without going back;
the finished report is the report of the synchronous import of the same file; reloading
again does not show the result a second time; a file that cannot be parsed is announced
with the sentence of the synchronous import; cancelling only stops watching and the import
is found again after a reload; in English the same import speaks English; deleting the task
while the import runs is announced with one sentence; no uncaught page error.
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
CJS = REPO / "build" / "tests" / "test_218_import_in_background_browser.cjs"
SERVER_PORT = 19782
READY_TIMEOUT = 90.0
EXPECTED_CHECKS = 10


def _node_exe() -> str | None:
    found = shutil.which("node")
    return found if found and Path(found).is_file() else None


def _free_port(start: int) -> int:
    for port in range(start, start + 20):
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise unittest.SkipTest(f"{start}-{start + 19} has no free port (another suite may be running)")


def _healthy(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError):
        return False


def _spawn(port: int, data_dir: Path) -> subprocess.Popen:
    env = {**os.environ, "COBOOKSHELF_DATA_DIR": str(data_dir),
           "REVIEWFLOW_MODE": "server", "PYTHONDONTWRITEBYTECODE": "1"}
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


class ImportInBackgroundBrowserTests(unittest.TestCase):
    """Isolated instance: the background import changes work through the pages."""

    @unittest.skipUnless(os.environ.get("REVIEWFLOW_PLAYWRIGHT") and os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
                         "playwright runtime not configured")
    def test_import_in_background_browser_acceptance(self):
        node = _node_exe()
        if node is None:
            self.skipTest("node is not available")
        data_dir = Path(tempfile.mkdtemp(prefix="rf_218_importbg_server_"))
        artifacts = Path(tempfile.mkdtemp(prefix="rf_218_importbg_artifacts_"))
        port = _free_port(SERVER_PORT)
        server = _spawn(port, data_dir)
        try:
            deadline = time.monotonic() + READY_TIMEOUT
            while not _healthy(port):
                if server.poll() is not None:
                    err = server.stderr.read().decode("utf-8", "replace")[-2500:] if server.stderr else ""
                    self.fail(f"the isolated instance exited early (port {port}):\n{err}")
                if time.monotonic() > deadline:
                    self.fail(f"the isolated instance was not ready within {READY_TIMEOUT}s (port {port})")
                time.sleep(0.3)
            env = {**os.environ,
                   "REVIEWFLOW_IMPORTBG_URL": f"http://127.0.0.1:{port}",
                   "REVIEWFLOW_IMPORTBG_DATA": str(data_dir),
                   "REVIEWFLOW_IMPORTBG_ARTIFACTS": str(artifacts)}
            result = subprocess.run([node, str(CJS)], cwd=str(REPO), env=env,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                                    timeout=1500)
            output = (result.stdout or "") + (result.stderr or "")
            self.assertEqual(result.returncode, 0,
                             "import-in-background browser acceptance failed:\n" + output[-8000:])
            self.assertIn(f'"checks":{EXPECTED_CHECKS}', output,
                          f"all {EXPECTED_CHECKS} browser checks must run:\n" + output[-4000:])
        finally:
            _stop(server)
            shutil.rmtree(data_dir, ignore_errors=True)
            shutil.rmtree(artifacts, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
