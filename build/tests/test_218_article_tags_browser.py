"""Real-browser gate: the article tags on the screening pages.

Starts one isolated server-mode instance (build.launcher.build_app, the same
entry as production), waits for /api/health, hands the address to
test_218_article_tags_browser.cjs and stops the instance and removes its data
folder however the run ends. Without the Playwright environment the test skips
honestly instead of pretending to pass:

    REVIEWFLOW_PLAYWRIGHT=<playwright package>
    PLAYWRIGHT_BROWSERS_PATH=<browser cache>

It can also be run by hand against an instance started separately:

    REVIEWFLOW_MODE=server python build/launcher.py --port 19890 --data-dir <scratch>/data
    REVIEWFLOW_TAGS_URL=http://127.0.0.1:19890 REVIEWFLOW_TAGS_DATA=<scratch>/data \\
    node build/tests/test_218_article_tags_browser.cjs

Covered (what the .cjs says at its top): the tag block on the title/abstract
card and on the full-text page, ticking, a one-choice group, undo, a refused
tick, the stage paused while the card is open (a tick is refused with the code
alone and the block says the sentence of the page for it, in Chinese, English
and Arabic), the keyboard, the tag groups of the filter panel with counts, a report
leaving a list narrowed by tags, many groups, a tag out of use that the report
carries (a grey box that can only be unticked), a remembered tag condition
whose tag was stopped, the page that manages the groups (a new group, a tag
added, renamed, stopped and enabled again, a group renamed and moved, what the
server refuses, a member of a team task against the owner, 800 and 390
pixels), the option "export the tags" of the export page, the two tag records
of the trace page, 800 and 390 pixels, the Arabic interface, a server that
does not report the switch, leaving the page, switching to a task without
tag groups and back, and that the read of the tags of the rows (a POST
because its keys do not fit in the address) does not count as a save on its
way: while its answer is held back a report of the list can be opened and
the leave guard lets it pass.

The second test starts the instance with the switch really off
(REVIEWFLOW_ARTICLE_TAGS=off) and runs the two checks the .cjs has for that:
nothing of the tags in the page, not one request of them, and a decision
saved as before.

The third and the fourth test run test_218_article_tags_browser_arbitration.cjs
against their own instance: the tags on the conflict adjudication page of a team
task that two screeners tagged and voted on (what that .cjs says at its top),
once with the switch on and once with the switch really off.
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
CJS = REPO / "build" / "tests" / "test_218_article_tags_browser.cjs"
#: The same tags on the conflict adjudication page, on a real team task.
CJS_ARBITRATION = REPO / "build" / "tests" / "test_218_article_tags_browser_arbitration.cjs"
SERVER_PORT = 19890
READY_TIMEOUT = 90.0
EXPECTED_CHECKS = 28
EXPECTED_CHECKS_SWITCH_OFF = 2
EXPECTED_CHECKS_ARBITRATION = 20
EXPECTED_CHECKS_ARBITRATION_SWITCH_OFF = 1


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


def _spawn(port: int, data_dir: Path, server_env: dict | None = None) -> subprocess.Popen:
    env = {**os.environ, "COBOOKSHELF_DATA_DIR": str(data_dir),
           "REVIEWFLOW_MODE": "server", "PYTHONDONTWRITEBYTECODE": "1", **(server_env or {})}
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


class ArticleTagsBrowserTests(unittest.TestCase):
    """Isolated instance: the article tags on the screening pages."""

    @unittest.skipUnless(os.environ.get("REVIEWFLOW_PLAYWRIGHT") and os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
                         "playwright runtime not configured")
    def _gate(self, expected_checks: int, server_env: dict | None = None, gate_env: dict | None = None,
              script: Path = CJS) -> None:
        node = _node_exe()
        if node is None:
            self.skipTest("node is not available")
        data_dir = Path(tempfile.mkdtemp(prefix="rf_218_article_tags_server_"))
        artifacts = Path(tempfile.mkdtemp(prefix="rf_218_article_tags_artifacts_"))
        port = _free_port(SERVER_PORT)
        server = _spawn(port, data_dir, server_env)
        try:
            deadline = time.monotonic() + READY_TIMEOUT
            while not _healthy(port):
                if server.poll() is not None:
                    self.fail(f"the isolated instance exited early (port {port})")
                if time.monotonic() > deadline:
                    self.fail(f"the isolated instance was not ready within {READY_TIMEOUT}s (port {port})")
                time.sleep(0.3)
            env = {**os.environ,
                   "REVIEWFLOW_TAGS_URL": f"http://127.0.0.1:{port}",
                   "REVIEWFLOW_TAGS_DATA": str(data_dir),
                   "REVIEWFLOW_TAGS_ARTIFACTS": str(artifacts),
                   **(gate_env or {})}
            result = subprocess.run([node, str(script)], cwd=str(REPO), env=env,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                                    timeout=600)
            output = (result.stdout or "") + (result.stderr or "")
            # Later geometry reports can otherwise push an early failure out of the CI log.
            failure = output.find("FAIL ")
            diagnostic = output[failure:failure + 8000] if failure >= 0 else output[-8000:]
            self.assertEqual(result.returncode, 0,
                             "article tags browser acceptance failed:\n" + diagnostic)
            self.assertIn(f'"checks":{expected_checks}', output,
                          f"all {expected_checks} browser checks must run:\n" + output[-4000:])
        finally:
            _stop(server)
            _gate_instance.collect_stderr(data_dir)
            shutil.rmtree(data_dir, ignore_errors=True)
            shutil.rmtree(artifacts, ignore_errors=True)

    def test_article_tags_browser_acceptance(self):
        self._gate(EXPECTED_CHECKS)

    def test_article_tags_browser_server_switch_off(self):
        """The switch really off on the server: the page has nothing of the tags."""
        self._gate(EXPECTED_CHECKS_SWITCH_OFF, server_env={"REVIEWFLOW_ARTICLE_TAGS": "off"},
                   gate_env={"REVIEWFLOW_TAGS_OFF": "1"})

    def test_article_tags_browser_arbitration(self):
        """The tags on the conflict adjudication page of a real team task."""
        self._gate(EXPECTED_CHECKS_ARBITRATION, script=CJS_ARBITRATION)

    def test_article_tags_browser_arbitration_server_switch_off(self):
        """The switch really off: the adjudication page has nothing of the tags."""
        self._gate(EXPECTED_CHECKS_ARBITRATION_SWITCH_OFF, server_env={"REVIEWFLOW_ARTICLE_TAGS": "off"},
                   gate_env={"REVIEWFLOW_TAGS_OFF": "1"}, script=CJS_ARBITRATION)


if __name__ == "__main__":
    unittest.main()
