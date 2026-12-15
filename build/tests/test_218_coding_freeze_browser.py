"""Real-browser gate: the coding review desk of a team task.

Starts isolated server-mode instances (build.launcher.build_app, the same
entry as production), waits for /api/health, hands the address to
test_218_coding_freeze_browser.cjs and stops the instance and removes its data
folder however the run ends. Without the Playwright environment the test skips
honestly instead of pretending to pass:

    REVIEWFLOW_PLAYWRIGHT=<playwright package>
    PLAYWRIGHT_BROWSERS_PATH=<browser cache>

It can also be run by hand against an instance started separately:

    REVIEWFLOW_MODE=server python build/launcher.py --port 19761 --data-dir <scratch>/data \\
    REVIEWFLOW_CODING_REVIEW_URL=http://127.0.0.1:19761 \\
    REVIEWFLOW_CODING_REVIEW_DATA=<scratch>/data \\
    node build/tests/test_218_coding_freeze_browser.cjs

Covered (what the .cjs says at its top): the entry button on the coding page
for the adjudicator of a team task, right after the personal worklist button;
the desk opens, says what is empty and closes; the desk on a window 390
pixels wide; the English interface; a coder who sees no entry button; the
owner who is not an adjudicator (button marked read-only, the sentence for the
owner); a task that is not a team task; a coder whose account cannot be found;
an older server whose /api/runtime has no item for the switch; no script error.
Then the whole path on a team task whose coding is under way, built through
the API alone (two coders include every report at both stages and save
values): the fetch and its result, the filter and the pages of the list,
reviewing a cell (reason required, a coder's value taken, the request body),
a value typed by hand and "save and go to next", a save refused because a
coder changed the value meanwhile, keeping the previous result of a cell the
coders changed after its review; the same desk in English, in Arabic (right to
left) and in French, and as cards on a phone. Then what works on many cells
at once: the fetch takes the whole queue even under a filter of the list;
taking every cell the coders agree on (the question first, only those cells
written, the reason on the server); the keys of the desk (Tab order, Alt and a
coder's number, Alt+S, Esc asking before a typed reason is lost); the freeze
dialog (counts, warning, the version found on the server, a lost answer;
a lost answer when more versions exist than one page of their list holds);
the same in English and the freeze dialog on a phone. What the page hides
stays hidden is looked at on both widths. Then the fourth part, first half:
the keys of the queue from the bare keys endpoint, the taking over the whole
queue (agreed cells inside a report the coders differ on elsewhere), the
search of the titles (pause in the typing, with the state, nothing found,
kept through a fetch, on a phone); the question and the freeze dialog in
Arabic (right to left) and in French with nothing left in Chinese, and the
line of the keys in Arabic at 1440 and on a phone. Then the fourth part,
second half: the frozen versions — the list grouped by name with the latest
marked, one version with the value and the reason of its cells and the way
to the version before it, and two versions compared (the four numbers, the
difference listed, two versions that hold the same); in Chinese, in English,
in Arabic (right to left, with the arrow of a difference pointing the other
way and the range of the desk's pager in Arabic) and on a phone. Then the
fifth part: on the analysis page, saving the synthesis offers the frozen
versions of the task above the save button ("none", the names by the version
frozen last, the newest version of a name first, the newest one chosen to
begin with), a version that is not the newest of its name says so, the
number of the version chosen goes with the save, the preview of the saved
run ends with the version it cites and the server keeps it; in Chinese, in
English ("None" saves without a version), in Arabic (right to left) and on a
phone. The effects the synthesis needs are made through the API (two studies,
one mean difference each). Then the shared mode of the coding worklist: the
adjudicator is offered it with the button that opens the desk, a record of
its second page opens the desk on that record, the button opens the desk; a
coder of the team and a task that is not a team task have neither. The sixth
part: the panels that save the two models taking effects with a design (the
dependent GLS and the multilevel model) offer the frozen versions right above
the row of their save button, the run saved cites the version chosen (in
Chinese) or nothing when "None" is chosen (in English); the choice speaks
Arabic from right to left and stays inside a phone's window. Then the role
of the reviewer is taken away while a panel is open with its choice: the
save that cites a version is refused with 403 and the choice goes from the
panel, the same save goes on without a version, and nothing of the desk is
offered any more — for a member, the entry button, the desk, the shared mode
of the worklist and the choice on the analysis page are not visible; for the
owner, the button is marked read-only, the desk has nothing to write, the
shared mode stays and there is no choice on the analysis page. The effects
with a design are made through the API (three studies, two outcomes each).

The second test starts the instance with the switch really off
(REVIEWFLOW_CODING_REVIEW_PAGE=off) and runs the two checks the .cjs has for
that: no entry button, the desk does not open, nothing is asked of the review
routes; the coding worklist offers its shared mode as before the desk
existed, without the button of the desk, and the desk is not opened from it.

By hand, REVIEWFLOW_CODING_REVIEW_ONLY runs the checks whose names contain
one of its pieces (separated by commas); this wrapper refuses to run with it.

When RF_CODING_REVIEW_KEEP names a folder, the screenshots are copied there.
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
CJS = REPO / "build" / "tests" / "test_218_coding_freeze_browser.cjs"
SERVER_PORT = 19761
READY_TIMEOUT = 90.0
# The forty-six checks took about nine minutes on a quiet machine and fourteen while other work
# was running on it, and the forty-eighth makes a hundred and one versions through the interface
# first: the gate is given twenty-five minutes before it counts as hung.
GATE_TIMEOUT = 1500
EXPECTED_CHECKS = 48
EXPECTED_CHECKS_SWITCH_OFF = 2


def _node_exe() -> str | None:
    found = shutil.which("node")
    return found if found and Path(found).is_file() else None


def _free_port(start: int) -> int:
    for port in range(start, start + 9):
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise unittest.SkipTest(f"{start}-{start + 8} has no free port (another suite may be running)")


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


class CodingReviewBrowserTests(unittest.TestCase):
    """Isolated instances: the coding review desk."""

    @unittest.skipUnless(os.environ.get("REVIEWFLOW_PLAYWRIGHT") and os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
                         "playwright runtime not configured")
    def _gate(self, expected_checks: int, server_env: dict | None = None, gate_env: dict | None = None) -> None:
        self.assertNotIn("REVIEWFLOW_CODING_REVIEW_ONLY", os.environ,
                         "a formal run goes through every check: unset REVIEWFLOW_CODING_REVIEW_ONLY")
        node = _node_exe()
        if node is None:
            self.skipTest("node is not available")
        data_dir = Path(tempfile.mkdtemp(prefix="rf_218_coding_review_server_"))
        artifacts = Path(tempfile.mkdtemp(prefix="rf_218_coding_review_artifacts_"))
        port = _free_port(SERVER_PORT)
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
                   "REVIEWFLOW_CODING_REVIEW_URL": f"http://127.0.0.1:{port}",
                   "REVIEWFLOW_CODING_REVIEW_DATA": str(data_dir),
                   "REVIEWFLOW_CODING_REVIEW_ARTIFACTS": str(artifacts),
                   **(gate_env or {})}
            if os.environ.get("RF_CODING_REVIEW_KEEP"):
                env["REVIEWFLOW_CODING_REVIEW_KEEP"] = os.environ["RF_CODING_REVIEW_KEEP"]
            result = subprocess.run([node, str(CJS)], cwd=str(REPO), env=env,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                                    timeout=GATE_TIMEOUT)
            output = (result.stdout or "") + (result.stderr or "")
            self.assertEqual(result.returncode, 0,
                             "coding review browser acceptance failed:\n" + output[-8000:])
            self.assertIn(f'"checks":{expected_checks}', output,
                          f"all {expected_checks} browser checks must run:\n" + output[-4000:])
        finally:
            _stop(server)
            shutil.rmtree(data_dir, ignore_errors=True)
            shutil.rmtree(artifacts, ignore_errors=True)

    def test_coding_review_browser_acceptance(self):
        self._gate(EXPECTED_CHECKS)

    def test_coding_review_browser_server_switch_off(self):
        """The switch really off on the server: no entry button and no desk."""
        self._gate(EXPECTED_CHECKS_SWITCH_OFF, server_env={"REVIEWFLOW_CODING_REVIEW_PAGE": "off"},
                   gate_env={"REVIEWFLOW_CODING_REVIEW_OFF": "1"})


if __name__ == "__main__":
    unittest.main()
