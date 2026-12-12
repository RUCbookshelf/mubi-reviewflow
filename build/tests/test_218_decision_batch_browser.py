"""Real-browser gate: decisions ticked in the list of the reading workspace go out in one request.

Starts one isolated server-mode instance (build.launcher.build_app, the same
entry as production), waits for /api/health, hands the address to
test_218_decision_batch_browser.cjs and stops the instance and removes its data
folder however the run ends. Without the Playwright environment the test skips
honestly instead of pretending to pass:

    REVIEWFLOW_PLAYWRIGHT=<playwright package>
    PLAYWRIGHT_BROWSERS_PATH=<browser cache>

It can also be run by hand against an instance started separately:

    REVIEWFLOW_MODE=server python build/launcher.py --port 19840 --data-dir <scratch>/data
    REVIEWFLOW_DECISION_BATCH_URL=http://127.0.0.1:19840 \\
    node build/tests/test_218_decision_batch_browser.cjs

Covered: three reports ticked in the screening list, previewed and confirmed go
out as exactly one batch request, each row says it is saved, closing the dialog
does not reload the page and the list and the counts are up to date; one of them
is taken back from the page; no script error; the same dialog on an English
interface; a decision made again with the same decision and the same reason
keeps its criterion on the page and on the server, a decision that changes
loses it.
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
CJS = REPO / "build" / "tests" / "test_218_decision_batch_browser.cjs"
SERVER_PORT = 19840
READY_TIMEOUT = 90.0
EXPECTED_CHECKS = 7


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


class DecisionBatchBrowserTests(unittest.TestCase):
    """Isolated instance: the batch decision dialog of the reading workspace."""

    @unittest.skipUnless(os.environ.get("REVIEWFLOW_PLAYWRIGHT") and os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
                         "playwright runtime not configured")
    def test_decision_batch_browser_acceptance(self):
        node = _node_exe()
        if node is None:
            self.skipTest("node is not available")
        data_dir = Path(tempfile.mkdtemp(prefix="rf_218_decision_batch_server_"))
        artifacts = Path(tempfile.mkdtemp(prefix="rf_218_decision_batch_artifacts_"))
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
                   "REVIEWFLOW_DECISION_BATCH_URL": f"http://127.0.0.1:{port}",
                   "REVIEWFLOW_DECISION_BATCH_DATA": str(data_dir),
                   "REVIEWFLOW_DECISION_BATCH_ARTIFACTS": str(artifacts)}
            result = subprocess.run([node, str(CJS)], cwd=str(REPO), env=env,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                                    timeout=600)
            output = (result.stdout or "") + (result.stderr or "")
            self.assertEqual(result.returncode, 0,
                             "decision batch browser acceptance failed:\n" + output[-8000:])
            self.assertIn(f'"checks":{EXPECTED_CHECKS}', output,
                          f"all {EXPECTED_CHECKS} browser checks must run:\n" + output[-4000:])
        finally:
            _stop(server)
            shutil.rmtree(data_dir, ignore_errors=True)
            shutil.rmtree(artifacts, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
