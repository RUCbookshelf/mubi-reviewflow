"""Real-browser gate: the page of the team consensus review of risk of bias (its shell).

Starts an isolated server-mode instance (build.launcher.build_app, the same
entry as production), waits for /api/health, hands the address to
test_218_team_rob_browser.cjs and stops the instance and removes its data
folder however the run ends. Without the Playwright environment the test skips
honestly instead of pretending to pass:

    REVIEWFLOW_PLAYWRIGHT=<playwright package>
    PLAYWRIGHT_BROWSERS_PATH=<browser cache>

It can also be run by hand against an instance started separately:

    REVIEWFLOW_MODE=server python build/launcher.py --port 19731 --data-dir <scratch>/data \\
    REVIEWFLOW_TEAM_ROB_URL=http://127.0.0.1:19731 \\
    REVIEWFLOW_TEAM_ROB_DATA=<scratch>/data \\
    node build/tests/test_218_team_rob_browser.cjs

Covered (what the .cjs says at its top): a task that is not a team task does
not list the review, does not count it, and the address of the review leads to
the personal tool (typed into the window as well); the step of the home page
opens the personal tool there; the appraisal workspace has no button of the
review there; in a team task the review is listed right after the personal
tool, the coder, the adjudicator, the owner without a role and a member with
no role each see their banner and their tabs (the owner sees the banner of the
adjudicator once the owner takes that role); the personal tool says on top
that its records are personal and its button opens the review; the appraisal
workspace has the button next to the way to the personal tool; no script
error; the same on an English interface; the name of the review in Arabic; an
older server whose /api/runtime has no item for the switch shows the review;
the card of the adjudicator and of the coder in French, Russian, Spanish,
Japanese, Portuguese, German, Serbian, Korean and Arabic.

The coder's assessments (the second segment of the page): the coder sees the
list of the coder's own assessments (the result scope on screen, every study
of it), opens the form of a new assessment from the row of a study with the
current results linked, is told of every empty field (marked red, the focus on
the first, nothing sent), saves the assessment (revision 1 listed) and revises
it from the list (revision 2, which the adjudicator's account is answered by
the records route); a second assessment for the same result scope and tool is
refused by the form; an assessment linked to an older version of its result
says so and is updated to the current version as its next revision; a form
that was not saved is put back after the page is reloaded and can be given
up; the same on an English interface. The studies and the results are made
through the API as the owner: the catalog of the review reads the owner's
library.

The blind review (the third segment of the page, a hard gate): a second coder is invited to the
team; the first coder records an assessment whose rationale holds a word of its own; on the page
of the second coder neither that word nor that record is to be found (not in the card, not in
what the fields hold, not in the browser storage of the tab, not in the answers the review routes
gave the page), the list of the records answers the second coder the second coder's own
assessment and nobody else's with an empty list of legacy records (the owner keeps one, so the
empty list is a real answer), the page asks the catalog and the list and no other route of the
review, and there is no tab of the adjudicator; in the second coder's own session (the token of
that page) the first coder's record, the chart, the consensus, the sensitivity analysis, the
saved analyses and their export all answer 403, and the routes of the personal tool (which read
the library of the one who asks) answer the coder nothing of the team's records; the
adjudicator's session is answered the first coder's assessment with the word. The list of the
records itself is answered to a coder with the coder's own assessments only (the route filters; it
does not refuse). While the page of the second coder is open, the first coder revises the
assessment with another word and the server pushes a change in the team to every member; when
the page leaves the review and comes back to it, so that it asks everything again, neither word
is in anything the server answered that page since it was opened nor in anything it pushed to
it. Five checks.

The progress and the comparison (the fourth segment of the page): the adjudicator enters the
card afresh in the adjudicator's own session and sees the progress (the summary line, a row per
study, a column per assessor, the state of each row); after the second coder revises one
judgement, the adjudicator leaves the card and comes back to it and sees the two assessments
side by side with the judgement in the words of the review and the reason under it, the one line
that differs marked, and only that line when asked; the owner who is an assessor as well sees
the owner's own assessments only in the progress and the comparison until the owner asks for
everyone's (the server's answer to the owner holds every assessment already; the page shows none
of the others until then); the same on an English interface; the page of a coder keeps its one
tab and asks the catalog and the list only; asked again while on screen, what the progress and
the comparison show stays and the focus comes back to its control (read from the browser). The
search for a coder's word looks in the markup, in what the fields hold, in what the select
controls show as chosen, in the storage of the tab and in the local storage of the origin.
Five checks.

The consensus records and the form that records or revises one (the fifth segment of the
page): while a row of the progress has too few assessments the way to a consensus is grey on
the progress and on the comparison and says how many there are, and nothing opens; the
adjudicator records a consensus from the row of the progress (a source as the draft, one source
for one domain, what is left empty marked red with the focus on it and nothing sent, one request
whose body is exactly an assessment and the ids of its sources, the list and the focus on its
row, the progress saying it); the owner who is not an adjudicator sees the consensus but every
way to record or revise one is grey and says why in the words of the banner, and the server
refuses the owner's own request; once a source assessment changed, the progress and the list say
the consensus is out of date with the revisions, and the adjudicator's revision is saved as the
next revision of the same consensus with its sources in their order; the same on an English
interface; after all of it the page of a coder asked nothing of the routes of the consensus and
holds nothing of the note. A revision that met a consensus changed in another window is said
with the way to read again; what was typed stays, and is given up for the consensus as it is
now only on the owner's word. Seven checks.

The other languages (the translations of the sentences of the review): in French, Russian,
Spanish, Japanese, Portuguese, German, Serbian, Korean and Arabic the card of the adjudicator (the
progress with its summary line, the comparison, the list of the consensus records, the chart of one
coder) and the card of the coder (the list and the form of an assessment) say what the dictionary
says for that language (the banner, the tabs, the heads, the buttons, the options, the states);
nothing on either card is an English sentence of the review, a key of the review or Chinese, and
the Arabic page is laid out from right to left. One check for a language, nine checks; the pages
of a language are closed with its check.

The second test starts the instance with the switch really off
(REVIEWFLOW_TEAM_ROB_PAGE=off) and runs the two checks the .cjs has for that:
nothing of the review is offered on a team task and its address leads to the
personal tool; no script error.

When RF_TEAM_ROB_KEEP names a folder, the screenshots are copied there.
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
CJS = REPO / "build" / "tests" / "test_218_team_rob_browser.cjs"
SERVER_PORT = 19791
READY_TIMEOUT = 90.0
# Four accounts are registered up front and a fifth (the second coder of the blind review) some
# minutes later. Allow time for rate limits and all 72 checks on slower Windows runners.
GATE_TIMEOUT = 2400 if os.name == "nt" else 1200
EXPECTED_CHECKS = 72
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
    # The error output of the server goes to a file, read when the run is red. Left in a pipe that
    # nobody reads, it fills after some kilobytes; a thread of the server that then writes to it stops
    # for good, holding what it held at that moment (a transaction, a lock): a request that never
    # gets its answer, and every request behind it.
    log = open(data_dir / "server-stderr.log", "ab")
    proc = subprocess.Popen([sys.executable, "-c", launch], cwd=str(REPO), env=env,
                            stdout=subprocess.DEVNULL, stderr=log)
    proc.stderr_log = log
    return proc


def _server_said(data_dir: Path) -> str:
    """The tail of what the server wrote to its error output."""
    path = data_dir / "server-stderr.log"
    try:
        return path.read_bytes()[-6000:].decode("utf-8", "replace")
    except OSError:
        return ""


def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)
    log = getattr(proc, "stderr_log", None)
    if log:
        log.close()


class TeamRobBrowserTests(unittest.TestCase):
    """Isolated instances: the page of the team consensus review."""

    @unittest.skipUnless(os.environ.get("REVIEWFLOW_PLAYWRIGHT") and os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
                         "playwright runtime not configured")
    def _gate(self, expected_checks: int, server_env: dict | None = None, gate_env: dict | None = None) -> None:
        node = _node_exe()
        if node is None:
            self.skipTest("node is not available")
        data_dir = Path(tempfile.mkdtemp(prefix="rf_218_team_rob_server_"))
        artifacts = Path(tempfile.mkdtemp(prefix="rf_218_team_rob_artifacts_"))
        port = _free_port(SERVER_PORT)
        server = _spawn(port, data_dir, server_env)
        try:
            deadline = time.monotonic() + READY_TIMEOUT
            while not _healthy(port):
                if server.poll() is not None:
                    err = _server_said(data_dir)[-2500:]
                    self.fail(f"the isolated instance exited early (port {port}):\n{err}")
                if time.monotonic() > deadline:
                    self.fail(f"the isolated instance was not ready within {READY_TIMEOUT}s (port {port})")
                time.sleep(0.3)
            # Another suite may be starting an instance on the same range of ports at the same
            # moment: when one of them won the port, this process could not bind and left. A healthy
            # answer alone would then be the other suite's instance, and the gate would write its
            # synthetic accounts and tasks there.
            time.sleep(1.0)
            self.assertIsNone(server.poll(),
                               f"the isolated instance of this run left port {port} (another instance answers there?)")
            env = {**os.environ,
                   "REVIEWFLOW_TEAM_ROB_URL": f"http://127.0.0.1:{port}",
                   "REVIEWFLOW_TEAM_ROB_DATA": str(data_dir),
                   "REVIEWFLOW_TEAM_ROB_ARTIFACTS": str(artifacts),
                   **(gate_env or {})}
            if os.environ.get("RF_TEAM_ROB_KEEP"):
                env["REVIEWFLOW_TEAM_ROB_KEEP"] = os.environ["RF_TEAM_ROB_KEEP"]
            # Windows subprocess timeouts can discard all buffered stdout.
            # Keep the last scenario and screenshot available for diagnosis.
            with (data_dir / "browser.log").open("wb") as log:
                try:
                    result = subprocess.run([node, str(CJS)], cwd=str(REPO), env=env,
                                            stdout=log, stderr=subprocess.STDOUT, timeout=GATE_TIMEOUT)
                except subprocess.TimeoutExpired:
                    tail = (data_dir / "browser.log").read_text(encoding="utf-8", errors="replace")[-4000:]
                    self.fail(f"team review timed out after {GATE_TIMEOUT}s\n{tail}")
            output = (data_dir / "browser.log").read_text(encoding="utf-8", errors="replace")
            # The names of the checks that went red are said before the last line, one long summary
            # that would push them out of the tail kept below; what each one said follows its name.
            lines = output.splitlines()
            red = []
            for at, line in enumerate(lines):
                if line.startswith("FAIL "):
                    # The scene of every page follows the name, then the stack: both are kept, up to
                    # what the next check prints.
                    kept = [line]
                    for follow in lines[at + 1:at + 41]:
                        if follow.startswith(("PASS ", "FAIL ", "NOTE ", "shot ")):
                            break
                        kept.append(follow)
                    red.extend(kept)
            self.assertEqual(result.returncode, 0,
                             "team review browser acceptance failed:\n" + "\n".join(red) + "\n"
                             + output[-8000:] + "\n--- the tail of the server's error output ---\n"
                             + _server_said(data_dir))
            self.assertIn(f'"checks":{expected_checks}', output,
                          f"all {expected_checks} browser checks must run:\n" + output[-4000:])
        finally:
            _stop(server)
            keep = os.environ.get("RF_TEAM_ROB_KEEP")
            if keep:
                # What the server said on its error output, kept with the screenshots: how much a run
                # writes (it used to go into a pipe that nobody read).
                os.makedirs(keep, exist_ok=True)
                said = data_dir / "server-stderr.log"
                if said.exists():
                    mode = "disabled" if (gate_env or {}).get("REVIEWFLOW_TEAM_ROB_OFF") == "1" else "enabled"
                    with said.open("rb") as source, (Path(keep) / "server-stderr.log").open("ab") as output:
                        output.write(f"\n--- team review {mode} ---\n".encode("ascii"))
                        shutil.copyfileobj(source, output)
            shutil.rmtree(data_dir, ignore_errors=True)
            shutil.rmtree(artifacts, ignore_errors=True)

    def test_team_rob_browser_acceptance(self):
        self._gate(EXPECTED_CHECKS)

    def test_team_rob_browser_server_switch_off(self):
        """The switch really off on the server: no entry, and the address leads to the personal tool."""
        self._gate(EXPECTED_CHECKS_SWITCH_OFF, server_env={"REVIEWFLOW_TEAM_ROB_PAGE": "off"},
                   gate_env={"REVIEWFLOW_TEAM_ROB_OFF": "1"})


if __name__ == "__main__":
    unittest.main()
