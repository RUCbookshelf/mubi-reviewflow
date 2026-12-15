"""Real-browser gate: a decision on a report that was settled meanwhile.

Starts one isolated server-mode instance (build.launcher.build_app, the same
entry as production), waits for /api/health, hands the address to
test_218_settled_refusal_browser.cjs and stops the instance and removes its data
folder however the run ends. Without the Playwright environment the test skips
honestly instead of pretending to pass:

    REVIEWFLOW_PLAYWRIGHT=<playwright package>
    PLAYWRIGHT_BROWSERS_PATH=<browser cache>

It can also be run by hand against an instance started separately:

    REVIEWFLOW_MODE=server python build/launcher.py --port 19895 --data-dir <scratch>/data
    REVIEWFLOW_REFUSAL_URL=http://127.0.0.1:19895 REVIEWFLOW_REFUSAL_DATA=<scratch>/data \\
    node build/tests/test_218_settled_refusal_browser.cjs

Covered (what the .cjs says at its top): a member of a team task clicks "Include"
on a report that two other members settled meanwhile. The server refuses it
(stage_completed_read_only); the page takes the report as settled and read-only,
lets go of "being edited", moves on to the next report and draws no clickable
card of it; only the refusal is said (the success toast is said only once the
server has confirmed the save, so a refusal never says it, not even while the
server takes 1.5 seconds to refuse): the sentence about this report while the
member still has reports to settle at this step, the sentence about the step
when everything at this stage is settled; the card of the settled report is
read-only and says the same; 1280, 800 and 390 pixels wide; the Arabic
interface at 1280; nothing of the refused decisions is on the server. The same
hold before an answer of 200 on a task of one's own: nothing is said while the
save is held, the success is said once after the answer (title/abstract page
and full-text page).

The scene needs the default rule (two members have to agree before a report
counts as settled); with that rule switched off the test is skipped.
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
CJS = REPO / "build" / "tests" / "test_218_settled_refusal_browser.cjs"
SERVER_PORT = 19895
READY_TIMEOUT = 90.0
EXPECTED_CHECKS = 14

sys.path.insert(0, str(REPO))

from coscreen import runtime_switches  # noqa: E402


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


class SettledRefusalBrowserTests(unittest.TestCase):
    """Isolated instance: a decision on a report that was settled meanwhile."""

    @unittest.skipUnless(os.environ.get("REVIEWFLOW_PLAYWRIGHT") and os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
                         "playwright runtime not configured")
    @unittest.skipUnless(runtime_switches.COMPLETION_RECORDS_FINDABLE
                         and runtime_switches.UNANIMOUS_NEEDS_TWO,
                         "the default rule (two have to agree) is switched off")
    def test_settled_refusal_browser_acceptance(self) -> None:
        node = _node_exe()
        if node is None:
            self.skipTest("node is not available")
        data_dir = Path(tempfile.mkdtemp(prefix="rf_218_settled_refusal_server_"))
        artifacts = Path(tempfile.mkdtemp(prefix="rf_218_settled_refusal_artifacts_"))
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
                   "REVIEWFLOW_REFUSAL_URL": f"http://127.0.0.1:{port}",
                   "REVIEWFLOW_REFUSAL_DATA": str(data_dir),
                   "REVIEWFLOW_REFUSAL_ARTIFACTS": str(artifacts)}
            result = subprocess.run([node, str(CJS)], cwd=str(REPO), env=env,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                                    timeout=600)
            output = (result.stdout or "") + (result.stderr or "")
            self.assertEqual(result.returncode, 0,
                             "settled refusal browser acceptance failed:\n" + output[-8000:])
            self.assertIn(f'"checks":{EXPECTED_CHECKS}', output,
                          f"all {EXPECTED_CHECKS} browser checks must run:\n" + output[-4000:])
        finally:
            _stop(server)
            shutil.rmtree(data_dir, ignore_errors=True)
            shutil.rmtree(artifacts, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
