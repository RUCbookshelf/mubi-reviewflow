"""Real-browser gate: the page asks "not changed since <version>" and keeps its table when the
server answers that nothing changed.

Starts one isolated server-mode instance (build.launcher.build_app, the same
entry as production), waits for /api/health, hands the address to
test_218_decisions_fetch_page_browser.cjs and stops the instance and removes its
data folder however the run ends. Without the Playwright environment the test
skips honestly instead of pretending to pass:

    REVIEWFLOW_PLAYWRIGHT=<playwright package>
    PLAYWRIGHT_BROWSERS_PATH=<browser cache>

It can also be run by hand against an instance started separately:

    REVIEWFLOW_MODE=server python build/launcher.py --port 19860 --data-dir <scratch>/data
    REVIEWFLOW_DECISIONS_FETCH_URL=http://127.0.0.1:19860 \\
    REVIEWFLOW_DECISIONS_FETCH_DATA=<scratch data folder of that instance> \\
    node build/tests/test_218_decisions_fetch_page_browser.cjs

Covered: the first open asks for the whole list and the decided titles bar with
its entry to the full list of decided references is there; switching away and
back asks with the remembered version, the answer carries no rows and nothing on
the page is lost and no reload happens; a decision made on the page makes the
next look-up come back as the whole list; an answer in the old shape (no version
in it) fills the table and the next look-up goes out without a version; a
decided report's title corrected on the server (import review: identity
confirmed with the held report as keeper, incoming metadata accepted) brings
the whole list back on the next look-up with the new title on the page and
settles into "not changed" again after that; the catalog-unreadable answer
shape (intercepted, since the server-side read failure cannot be reached over
HTTP alone) keeps the table as the same object and the held catalog token, and
the next look-up goes out with only the version; asking with only the version
brings the whole list back with the fresh titles of a second corrected report;
a second account (invited with the coder business role) holds its own table
and its own pair and borrows nothing from the first account; on a narrow
window in Arabic (390 and 800 wide) the overlay of all decided references
opens through the folded-away decision history with every row of the account,
in Arabic, without running past the edge; no script error on the way.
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
CJS = REPO / "build" / "tests" / "test_218_decisions_fetch_page_browser.cjs"
SERVER_PORT = 19782
READY_TIMEOUT = 90.0
EXPECTED_CHECKS = 9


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


class DecisionsFetchPageBrowserTests(unittest.TestCase):
    """Isolated instance: the page side of "not changed, nothing to fetch"."""

    @unittest.skipUnless(os.environ.get("REVIEWFLOW_PLAYWRIGHT") and os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
                         "playwright runtime not configured")
    def test_decisions_fetch_page_browser_acceptance(self):
        node = _node_exe()
        if node is None:
            self.skipTest("node is not available")
        data_dir = Path(tempfile.mkdtemp(prefix="rf_218_decisions_fetch_server_"))
        artifacts = Path(tempfile.mkdtemp(prefix="rf_218_decisions_fetch_artifacts_"))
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
                   "REVIEWFLOW_DECISIONS_FETCH_URL": f"http://127.0.0.1:{port}",
                   "REVIEWFLOW_DECISIONS_FETCH_DATA": str(data_dir),
                   "REVIEWFLOW_DECISIONS_FETCH_ARTIFACTS": str(artifacts)}
            result = subprocess.run([node, str(CJS)], cwd=str(REPO), env=env,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                                    timeout=600)
            output = (result.stdout or "") + (result.stderr or "")
            self.assertEqual(result.returncode, 0,
                             "decisions fetch page browser acceptance failed:\n" + output[-8000:])
            self.assertIn(f'"checks":{EXPECTED_CHECKS}', output,
                          f"all {EXPECTED_CHECKS} browser checks must run:\n" + output[-4000:])
        finally:
            _stop(server)
            shutil.rmtree(data_dir, ignore_errors=True)
            shutil.rmtree(artifacts, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
