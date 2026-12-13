"""Real-browser gate: the task library tidying on the pages.

Starts one isolated server-mode instance (build.launcher.build_app, the same entry as
production), waits for /api/health, hands the address to test_218_library_compaction_browser.cjs
and stops the instance and removes its data folder however the run ends. Without the Playwright
environment the test skips honestly instead of pretending to pass:

    REVIEWFLOW_PLAYWRIGHT=<playwright package>
    PLAYWRIGHT_BROWSERS_PATH=<browser cache>

It can also be run by hand against an instance started separately (see the .cjs for what it
needs from the environment of that instance).

Covered (what the .cjs says at its top): the block in the task settings for the owner and not
for a member of a team task, every state put in the way of the status answer with screenshots
at 1280, 800 and 390 pixels, the real pass started from the button over records that came in
through the real import, an import refused by a running pass (the synchronous answer and the
background job; then the pass ending done, failed or interrupted), leaving the page, a server that
does not report the switch, and the Arabic interface.

The second test starts the instance with the switch really off
(REVIEWFLOW_COMPACT_LIBRARY_ON_OPEN=off) and runs the checks the .cjs has for that: nothing of
the tidying in the page and not one request of it.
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
CJS = REPO / "build" / "tests" / "test_218_library_compaction_browser.cjs"
PORTS = (19741, 19742, 19743, 19744, 19745, 19746)
READY_TIMEOUT = 90.0
EXPECTED_CHECKS = 18      # 15 + the pass ending failed / interrupted / failed on the Arabic page
EXPECTED_CHECKS_SWITCH_OFF = 2
# The test suite starts with the tidying switch off (conftest); the instance of the first test
# needs it on. Records imported while the activated copies are kept stand for the libraries of
# older versions: they hold something to tidy after the import.
SWITCH_ON = {"REVIEWFLOW_COMPACT_LIBRARY_ON_OPEN": "on",
             "REVIEWFLOW_ACTIVATED_COPIES_NOT_STORED": "off"}
SWITCH_OFF = {"REVIEWFLOW_COMPACT_LIBRARY_ON_OPEN": "off"}


def _node_exe() -> str | None:
    found = shutil.which("node")
    return found if found and Path(found).is_file() else None


def _free_port() -> int:
    for port in PORTS:
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise unittest.SkipTest(f"none of {PORTS[0]}-{PORTS[-1]} is free (another suite may be running)")


def _healthy(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError):
        return False


def _spawn(port: int, data_dir: Path, server_env: dict) -> subprocess.Popen:
    env = {**os.environ, "COBOOKSHELF_DATA_DIR": str(data_dir),
           "REVIEWFLOW_MODE": "server", "PYTHONDONTWRITEBYTECODE": "1", **server_env}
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


class LibraryCompactionBrowserTests(unittest.TestCase):
    """Isolated instance: the task library tidying on the pages."""

    @unittest.skipUnless(os.environ.get("REVIEWFLOW_PLAYWRIGHT") and os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
                         "playwright runtime not configured")
    def _gate(self, expected_checks: int, server_env: dict, gate_env: dict) -> None:
        node = _node_exe()
        if node is None:
            self.skipTest("node is not available")
        data_dir = Path(tempfile.mkdtemp(prefix="rf_218_libcomp_server_"))
        artifacts = Path(tempfile.mkdtemp(prefix="rf_218_libcomp_artifacts_"))
        port = _free_port()
        server = _spawn(port, data_dir, server_env)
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
                   "REVIEWFLOW_LIBCOMP_URL": f"http://127.0.0.1:{port}",
                   "REVIEWFLOW_LIBCOMP_DATA": str(data_dir),
                   "REVIEWFLOW_LIBCOMP_ARTIFACTS": str(artifacts),
                   **gate_env}
            result = subprocess.run([node, str(CJS)], cwd=str(REPO), env=env,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                                    timeout=1500)
            output = (result.stdout or "") + (result.stderr or "")
            self.assertEqual(result.returncode, 0,
                             "library compaction browser acceptance failed:\n" + output[-8000:])
            self.assertIn(f'"checks":{expected_checks}', output,
                          f"all {expected_checks} browser checks must run:\n" + output[-4000:])
        finally:
            _stop(server)
            shutil.rmtree(data_dir, ignore_errors=True)
            shutil.rmtree(artifacts, ignore_errors=True)

    def test_library_compaction_browser_acceptance(self):
        self._gate(EXPECTED_CHECKS, SWITCH_ON, {})

    def test_library_compaction_browser_switch_off(self):
        """The switch really off on the server: the page has nothing of the tidying."""
        self._gate(EXPECTED_CHECKS_SWITCH_OFF, SWITCH_OFF, {"REVIEWFLOW_LIBCOMP_OFF": "1"})


if __name__ == "__main__":
    unittest.main()
