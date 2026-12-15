"""Real-browser gate: arbitration done on the pages takes effect in the team workflow.

Starts one isolated server-mode instance (build.launcher.build_app, the same
entry as production), waits for /api/health, hands the address to
test_2_1_7_page_arbitration_browser.cjs and stops the instance and removes its
data directory however the run ends. Without the Playwright environment the
test skips honestly instead of pretending to pass:

    REVIEWFLOW_PLAYWRIGHT=<playwright package>
    PLAYWRIGHT_BROWSERS_PATH=<browser cache>

It can also be run by hand against an instance started separately:

    REVIEWFLOW_MODE=server python build/tests/report_evidence_instance.py --port 19721 --data-dir <scratch>/data
    REVIEWFLOW_PAGE_ARBITRATION_URL=http://127.0.0.1:19721 \\
    node build/tests/test_2_1_7_page_arbitration_browser.cjs
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))

import _gate_instance  # noqa: E402

CJS = REPO / "build" / "tests" / "test_2_1_7_page_arbitration_browser.cjs"
SERVER_PORT = 19721
READY_TIMEOUT = 90.0
EXPECTED_CHECKS = 11


def _node_exe() -> str | None:
    found = shutil.which("node")
    return found if found and Path(found).is_file() else None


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


class PageArbitrationBrowserTests(unittest.TestCase):
    """Isolated instance: the merge page and the blind page make arbitration final."""

    @unittest.skipUnless(os.environ.get("REVIEWFLOW_PLAYWRIGHT") and os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
                         "playwright runtime not configured")
    def test_page_arbitration_browser_acceptance(self):
        node = _node_exe()
        if node is None:
            self.skipTest("node is not available")
        data_dir = Path(tempfile.mkdtemp(prefix="rf_217b_server_"))
        artifacts = Path(tempfile.mkdtemp(prefix="rf_217b_artifacts_"))
        # The port is claimed for this gate alone (no other process can bind it) and the bound
        # socket is the one the instance serves on: the instance answered here is our own.
        sock, port = _gate_instance.claim_port(SERVER_PORT)
        server = _gate_instance.spawn(REPO, sock, data_dir)
        try:
            try:
                _gate_instance.wait_healthy(server, port, READY_TIMEOUT,
                                            read_error=lambda: server.stderr.read().decode("utf-8", "replace")[-2500:] if server.stderr else "")
            except RuntimeError as failure:
                self.fail(str(failure))
            env = {**os.environ,
                   "REVIEWFLOW_PAGE_ARBITRATION_URL": f"http://127.0.0.1:{port}",
                   "REVIEWFLOW_PAGE_ARBITRATION_ARTIFACTS": str(artifacts)}
            result = subprocess.run([node, str(CJS)], cwd=str(REPO), env=env,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                                    timeout=1500)
            output = (result.stdout or "") + (result.stderr or "")
            self.assertEqual(result.returncode, 0,
                             "page arbitration browser acceptance failed:\n" + output[-8000:])
            self.assertIn(f'"checks":{EXPECTED_CHECKS}', output,
                          f"all {EXPECTED_CHECKS} browser checks must run:\n" + output[-4000:])
            self.assertIn('"errors":0', output, "no check may fail:\n" + output[-4000:])
        finally:
            _stop(server)
            sock.close()
            shutil.rmtree(data_dir, ignore_errors=True)
            shutil.rmtree(artifacts, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
