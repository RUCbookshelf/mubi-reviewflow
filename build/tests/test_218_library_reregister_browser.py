"""Real-browser gate: a replaced team library is named on the team panel and the owner
can confirm its re-registration.

Starts one isolated server-mode instance (build.launcher.build_app, the same entry as
production), waits for /api/health, hands the address and the scratch data folder to
test_218_library_reregister_browser.cjs and stops the instance and removes its data
folder however the run ends. Without the Playwright environment the test skips honestly
instead of pretending to pass:

    REVIEWFLOW_PLAYWRIGHT=<playwright package>
    PLAYWRIGHT_BROWSERS_PATH=<browser cache>

It can also be run by hand against an instance started separately:

    REVIEWFLOW_MODE=server python build/tests/report_evidence_instance.py --port 19725 --data-dir <scratch>/data
    REVIEWFLOW_LIBRARY_REREGISTER_URL=http://127.0.0.1:19725 \\
    REVIEWFLOW_LIBRARY_REREGISTER_DATA=<scratch>/data \\
    node build/tests/test_218_library_reregister_browser.cjs

Covered: the owner's library file is replaced by another valid library (done in the
scratch data folder, the way a wrong copy does it), the owner's team panel names it and
offers the button, cancelling the question sends nothing, confirming re-registers the
file and the toast says the team workflow resumed; the member's page shows the same
notice without a button, a vote from that page is refused before the fix and goes
through after it; the English interface shows the notice, the button and the question; when
a library file is missing the owner's panel names it and offers no button (the exit does
not handle that).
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
CJS = REPO / "build" / "tests" / "test_218_library_reregister_browser.cjs"
SERVER_PORT = 19725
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


class LibraryReregisterBrowserTests(unittest.TestCase):
    """Isolated instance: the replaced-library exit works through the pages."""

    @unittest.skipUnless(os.environ.get("REVIEWFLOW_PLAYWRIGHT") and os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
                         "playwright runtime not configured")
    def test_library_reregister_browser_acceptance(self):
        node = _node_exe()
        if node is None:
            self.skipTest("node is not available")
        data_dir = Path(tempfile.mkdtemp(prefix="rf_218_reregister_server_"))
        artifacts = Path(tempfile.mkdtemp(prefix="rf_218_reregister_artifacts_"))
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
                   "REVIEWFLOW_LIBRARY_REREGISTER_URL": f"http://127.0.0.1:{port}",
                   "REVIEWFLOW_LIBRARY_REREGISTER_DATA": str(data_dir),
                   "REVIEWFLOW_LIBRARY_REREGISTER_ARTIFACTS": str(artifacts)}
            result = subprocess.run([node, str(CJS)], cwd=str(REPO), env=env,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                                    timeout=1500)
            output = (result.stdout or "") + (result.stderr or "")
            self.assertEqual(result.returncode, 0,
                             "library re-registration browser acceptance failed:\n" + output[-8000:])
            self.assertIn(f'"checks":{EXPECTED_CHECKS}', output,
                          f"all {EXPECTED_CHECKS} browser checks must run:\n" + output[-4000:])
        finally:
            _stop(server)
            shutil.rmtree(data_dir, ignore_errors=True)
            shutil.rmtree(artifacts, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
