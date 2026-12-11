"""Real-browser gate: decisions switch to the next record first and are saved in the background.

Starts one isolated server-mode instance (build.launcher.build_app, the same entry as
production), waits for /api/health, hands the address and the scratch data folder to
test_218_switch_then_save_browser.cjs and stops the instance and removes its data folder
however the run ends. Without the Playwright environment the test skips honestly instead of
pretending to pass:

    REVIEWFLOW_PLAYWRIGHT=<playwright package>
    PLAYWRIGHT_BROWSERS_PATH=<browser cache>

It can also be run by hand against an instance started separately:

    REVIEWFLOW_MODE=server python build/tests/report_evidence_instance.py --port 19801 --data-dir <scratch>/data
    REVIEWFLOW_SWITCH_URL=http://127.0.0.1:19801 \\
    REVIEWFLOW_SWITCH_DATA=<scratch>/data \\
    node build/tests/test_218_switch_then_save_browser.cjs

Covered on a task of 20000 synthetic references: thirty decisions in a row while every save is
held back; the time from a click to the next record that can be decided; a save that keeps
failing (the page goes back to that record) and the same while a note is being written on
another record (no jump, a lasting notice, the note is kept); a save refused with 409
workflow_version_conflict (back on the record, the box to review the policy and its steps); a
reload right after a click; Skip for now, a jump from the list and the switch of page right
after a click; Skip for now without a request for the whole queue; the English interface; an
older server without the item for the switch; a save that reached the server while its
answers were lost (checked against the server, and before "Discard"); a 403 and a 500 that
both send the page back to the record.

With the switch for saving in the background off on the instance (REVIEWFLOW_FAST_PATHS=off or
REVIEWFLOW_DECISION_SAVE_IN_BACKGROUND=off) only the checks of the way the page worked before
the change run: a decision waits for its answer, Skip for now loads the whole queue again.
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
CJS = REPO / "build" / "tests" / "test_218_switch_then_save_browser.cjs"
SERVER_PORT = 19801
READY_TIMEOUT = 90.0
CHECKS_SWITCH_ON = 17     # the new way of working, and the checks of the switch and of lost answers
CHECKS_SWITCH_OFF = 5     # the switch is off on the instance: the page works as before the change


def _switch_off() -> bool:
    """The instance inherits the environment of the test: is the switch off in it?"""
    return any(os.environ.get(name, "").strip().lower() == "off"
               for name in ("REVIEWFLOW_FAST_PATHS", "REVIEWFLOW_DECISION_SAVE_IN_BACKGROUND"))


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


def _spawn(port: int, data_dir: Path, switch_off: bool = False) -> subprocess.Popen:
    env = {**os.environ, "COBOOKSHELF_DATA_DIR": str(data_dir),
           "REVIEWFLOW_MODE": "server", "PYTHONDONTWRITEBYTECODE": "1"}
    if switch_off:
        # Only the switch of this change is turned off for this instance (the master switch may be off already).
        env["REVIEWFLOW_DECISION_SAVE_IN_BACKGROUND"] = "off"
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


class SwitchThenSaveBrowserTests(unittest.TestCase):
    """Isolated instances: the screening page switches first and saves in the background; with the switch off,
    the page works as before the change."""

    @unittest.skipUnless(os.environ.get("REVIEWFLOW_PLAYWRIGHT") and os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
                         "playwright runtime not configured")
    def test_switch_then_save_browser_acceptance(self):
        self._gate(switch_off=False)

    @unittest.skipUnless(os.environ.get("REVIEWFLOW_PLAYWRIGHT") and os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
                         "playwright runtime not configured")
    def test_switch_off_browser_acceptance(self):
        self._gate(switch_off=True)

    def _gate(self, switch_off: bool):
        node = _node_exe()
        if node is None:
            self.skipTest("node is not available")
        data_dir = Path(tempfile.mkdtemp(prefix="rf_218_switch_server_"))
        artifacts = Path(tempfile.mkdtemp(prefix="rf_218_switch_artifacts_"))
        port = _free_port(SERVER_PORT)
        server = _spawn(port, data_dir, switch_off)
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
                   "REVIEWFLOW_SWITCH_URL": f"http://127.0.0.1:{port}",
                   "REVIEWFLOW_SWITCH_DATA": str(data_dir),
                   "REVIEWFLOW_SWITCH_ARTIFACTS": str(artifacts)}
            env.pop("REVIEWFLOW_SWITCH_BASE_URL", None)
            result = subprocess.run([node, str(CJS)], cwd=str(REPO), env=env,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                                    timeout=2400)
            output = (result.stdout or "") + (result.stderr or "")
            self.assertEqual(result.returncode, 0,
                             "switch-then-save browser acceptance failed:\n" + output[-12000:])
            # With the master switch off in the environment of this test, the first instance is off as well.
            expected = CHECKS_SWITCH_OFF if (switch_off or _switch_off()) else CHECKS_SWITCH_ON
            self.assertIn(f'"checks":{expected}', output,
                          f"all {expected} browser checks must run:\n" + output[-6000:])
        finally:
            _stop(server)
            shutil.rmtree(data_dir, ignore_errors=True)
            shutil.rmtree(artifacts, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
