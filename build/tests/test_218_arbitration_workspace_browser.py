"""Real-browser gate: the conflict adjudication page wearing the reading workspace.

Starts one isolated server-mode instance (build.launcher.build_app, the same
entry as production), waits for /api/health, hands the address to
test_218_arbitration_workspace_browser.cjs and stops the instance and removes
its data directory however the run ends. The script prepares everything over
the product's own HTTP API (accounts, a team task, two screeners with dozens
of conflicting first-stage decisions, a second stage with two conflicts, all
screening stages paused) and then drives the page as the arbitrator. Without
the Playwright environment the test skips honestly instead of pretending to
pass:

    REVIEWFLOW_PLAYWRIGHT=<playwright package>
    PLAYWRIGHT_BROWSERS_PATH=<browser cache>

Covered by the script: the list is open on a desktop and one row per conflict
is drawn; clicking a row jumps and the highlight follows; the top row's
position badge and the remaining count follow; the stage switch turns to the
full-text adjudication stage; the status narrowing holds the arbitrator's own
three views with their counts and moves the list; a DOI search finds its one
reference; the condition groups combine any value within a group with all
groups together, each value counted, and clearing brings the whole session
back, while the full-text stage gains the availability group; on a narrow
window the list starts collapsed and opens from the toggle; the count of
archived adjudications that have not taken effect yet opens into a panel of
the references grouped by reason, each group saying what to do, with the way
back to the reference whose screening votes changed; the panel speaks English
and Arabic from right to left on a wide, a medium and a narrow window without
running past an edge; screenshots are kept; no uncaught page error; and
before the arbitrator decides, nothing of the two screeners is on the page.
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
CJS = REPO / "build" / "tests" / "test_218_arbitration_workspace_browser.cjs"
SERVER_PORT = 19900
READY_TIMEOUT = 90.0
EXPECTED_CHECKS = 20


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


class ArbitrationWorkspaceBrowserTests(unittest.TestCase):
    """Isolated instance: the conflict page with its reading workspace in a real browser."""

    @unittest.skipUnless(os.environ.get("REVIEWFLOW_PLAYWRIGHT") and os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
                         "playwright runtime not configured")
    def test_arbitration_workspace_browser_acceptance(self):
        node = _node_exe()
        if node is None:
            self.skipTest("node is not available")
        data_dir = Path(tempfile.mkdtemp(prefix="rf_arbws_server_"))
        artifacts = Path(tempfile.mkdtemp(prefix="rf_arbws_artifacts_"))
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
                   "REVIEWFLOW_ARBWS_URL": f"http://127.0.0.1:{port}",
                   "REVIEWFLOW_ARBWS_ARTIFACTS": str(artifacts)}
            result = subprocess.run([node, str(CJS)], cwd=str(REPO), env=env,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                                    timeout=1500)
            output = (result.stdout or "") + (result.stderr or "")
            self.assertEqual(result.returncode, 0,
                             "arbitration workspace browser acceptance failed:\n" + output[-8000:])
            self.assertIn(f'"checks":{EXPECTED_CHECKS}', output,
                          f"all {EXPECTED_CHECKS} browser checks must run:\n" + output[-4000:])
            self.assertIn('"failed":0', output, "no check may fail:\n" + output[-4000:])
        finally:
            _stop(server)
            keep = os.environ.get("REVIEWFLOW_ARBWS_KEEP")
            if keep:
                Path(keep).mkdir(parents=True, exist_ok=True)
                shutil.copytree(artifacts, keep, dirs_exist_ok=True)
            shutil.rmtree(data_dir, ignore_errors=True)
            shutil.rmtree(artifacts, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
