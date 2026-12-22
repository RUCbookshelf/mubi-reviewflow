"""Real-browser gate: the merge arbitration page locks references whose adjudication is in effect,
"two identical decision packages" is said in the language of the interface, and the team panel tells
the owner whether adjudication can start and what is missing.

Starts one isolated server-mode instance (build.launcher.build_app, the same
entry as production), waits for /api/health, hands the address to
frontend_merge_page_locking_browser.cjs and stops the instance and removes its
data folder however the run ends. Without the Playwright environment the test
skips honestly instead of pretending to pass:

    REVIEWFLOW_PLAYWRIGHT=<playwright package>
    PLAYWRIGHT_BROWSERS_PATH=<browser cache>

The screenshots go to the folder named by REVIEWFLOW_MERGE_LOCK_SHOTS (kept);
without it they go to a scratch folder that is removed with the instance. The
output of the browser run is written next to them as browser-output.log.

It can also be run by hand against an instance started separately:

    REVIEWFLOW_MODE=server python build/launcher.py --port 19847 --data-dir <scratch>/data
    REVIEWFLOW_MERGE_LOCK_URL=http://127.0.0.1:19847 \\
    REVIEWFLOW_MERGE_LOCK_DATA=<scratch>/data \\
    node build/tests/frontend_merge_page_locking_browser.cjs

Covered: the reference in effect is locked in the table with its conclusion and
the note, the other conflict is saved and not refused with the locked one left
out, and with every conflict in effect the save button says there is nothing to
save; two identical decision files are refused naming both screeners on an
English interface; the line of the team panel under each way something is
missing and when everything is there, with its way to the stage controls; with
the check not offered and no marks on the rows the page has nothing new; the
Russian and the Arabic interface; no script error.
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

import _gate_instance

REPO = Path(__file__).resolve().parents[2]
CJS = REPO / "build" / "tests" / "frontend_merge_page_locking_browser.cjs"
SERVER_PORT = 19847
READY_TIMEOUT = 90.0
EXPECTED_CHECKS = 14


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
    # Exercise the original merge table and its locking contract with the unified page off.
    env["REVIEWFLOW_ARBITRATION_HUB"] = "off"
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


class MergePageLockingBrowserTests(unittest.TestCase):
    """Isolated instance: the locked rows of the merge arbitration page and the line of the team panel."""

    @unittest.skipUnless(os.environ.get("REVIEWFLOW_PLAYWRIGHT") and os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
                         "playwright runtime not configured")
    def test_merge_page_locking_browser_acceptance(self):
        node = _node_exe()
        if node is None:
            self.skipTest("node is not available")
        data_dir = Path(tempfile.mkdtemp(prefix="rf_merge_page_locking_server_"))
        keep_shots = bool(os.environ.get("REVIEWFLOW_MERGE_LOCK_SHOTS"))
        shots = (Path(os.environ["REVIEWFLOW_MERGE_LOCK_SHOTS"]) if keep_shots
                 else Path(tempfile.mkdtemp(prefix="rf_merge_page_locking_shots_")))
        shots.mkdir(parents=True, exist_ok=True)
        port = _free_port(SERVER_PORT)
        server = _spawn(port, data_dir)
        try:
            deadline = time.monotonic() + READY_TIMEOUT
            while not _healthy(port):
                if server.poll() is not None:
                    self.fail(f"the isolated instance exited early (port {port})")
                if time.monotonic() > deadline:
                    self.fail(f"the isolated instance was not ready within {READY_TIMEOUT}s (port {port})")
                time.sleep(0.3)
            env = {**os.environ,
                   "REVIEWFLOW_MERGE_LOCK_URL": f"http://127.0.0.1:{port}",
                   "REVIEWFLOW_MERGE_LOCK_DATA": str(data_dir),
                   "REVIEWFLOW_MERGE_LOCK_SHOTS": str(shots)}
            result = subprocess.run([node, str(CJS)], cwd=str(REPO), env=env,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                                    timeout=600)
            output = (result.stdout or "") + (result.stderr or "")
            (shots / "browser-output.log").write_text(output, encoding="utf-8")
            self.assertEqual(result.returncode, 0,
                             "merge page locking browser acceptance failed:\n" + output[-8000:])
            self.assertIn(f'"checks":{EXPECTED_CHECKS}', output,
                          f"all {EXPECTED_CHECKS} browser checks must run:\n" + output[-4000:])
        finally:
            _stop(server)
            _gate_instance.collect_stderr(data_dir, os.environ.get("REVIEWFLOW_MERGE_LOCK_SHOTS"))
            shutil.rmtree(data_dir, ignore_errors=True)
            if not keep_shots:
                shutil.rmtree(shots, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
