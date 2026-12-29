"""Real-browser gate: on any task page you can see that another task is importing.

Starts one isolated server-mode instance (build.launcher.build_app, the same entry as
production), waits for /api/health, hands the address and the scratch data folder to
test_218_import_notice_browser.cjs and stops the instance and removes its data folder
however the run ends. Without the Playwright environment the test skips honestly instead
of pretending to pass:

    REVIEWFLOW_PLAYWRIGHT=<playwright package>
    PLAYWRIGHT_BROWSERS_PATH=<browser cache>

It can also be run by hand against an instance started separately:

    REVIEWFLOW_MODE=server python build/tests/report_evidence_instance.py --port 19784 --data-dir <scratch>/data
    REVIEWFLOW_IMPORTNOTICE_URL=http://127.0.0.1:19784 \\
    REVIEWFLOW_IMPORTNOTICE_DATA=<scratch>/data \\
    node build/tests/test_218_import_notice_browser.cjs
    (by hand the restart of the server is done by hand too: only this file looks after
    the file RESTART_SERVER in the data folder)

Covered: while task A imports, task B's screening page says so and the percentage moves;
clicking the line opens task A's import page with the same progress; when it has finished
task B says the import is complete, clicking shows the report and reloading does not show
the line again; a failed import is announced with its reason; in English the lines speak
English; no uncaught page error. And of an import that is going on: the progress card does
not keep the person from changing the task (task selector in the sidebar, task list, back
button of the browser); the notice that the earlier import is finished comes before the
review list was read and comes also when the list cannot be read; entering the page asks for
the import notices before the task list; after a real restart of the server the import
history shows the sentence the server wrote on the row of the import that was cut off;
the report of an import that has just finished stays while the import history is read
slowly or cannot be read.

The script can ask for a real restart: it writes the file RESTART_SERVER into the data
folder of the instance. This file then stops the instance (the import it was working on is
cut off the way a restart cuts it), starts it again on the same port and data folder, and
writes RESTARTED once the new instance answers. Login tokens survive such a restart (the
signing key is kept in the data folder).

REVIEWFLOW_IMPORTNOTICE_KEEP names a folder: what the script wrote (screenshots,
result.json and its log) is copied there as evidence. Without it nothing is kept.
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
CJS = REPO / "build" / "tests" / "test_218_import_notice_browser.cjs"
SERVER_PORT = 19784
READY_TIMEOUT = 90.0
SCRIPT_TIMEOUT = 1500.0
EXPECTED_CHECKS = 11
#: Two files in the data folder: the script asks for a restart with the first, this file says with
#: the second that the instance was started again.
RESTART_REQUEST = "RESTART_SERVER"
RESTART_DONE = "RESTARTED"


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


def _serve(port: int) -> None:
    import uvicorn
    from build.launcher import build_app

    app = build_app()
    runtime = app.state.review_imports
    progress = runtime.fuzzy_progress
    hold = Path(os.environ["COBOOKSHELF_DATA_DIR"]) / "HOLD_NOTICE_IMPORT"

    def report(job_id, task_id, user_id, stage, done, total):
        progress(job_id, task_id, user_id, stage, done, total)
        # The worker has released the task directory during comparison.
        # Let the browser exercise the real running job even on fast hosts.
        if stage != "exact" and done >= total and hold.is_file():
            deadline = time.monotonic() + 150
            while hold.is_file():
                if time.monotonic() >= deadline:
                    raise TimeoutError("Browser did not release the running import")
                time.sleep(0.1)

    runtime.fuzzy_progress = report
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


def _spawn(port: int, data_dir: Path) -> subprocess.Popen:
    env = {**os.environ, "COBOOKSHELF_DATA_DIR": str(data_dir),
           "REVIEWFLOW_MODE": "server", "PYTHONDONTWRITEBYTECODE": "1"}
    launch = (
        "import sys; sys.path[:0] = [%r, %r]\n"
        "from test_218_import_notice_browser import _serve\n"
        "_serve(%d)\n"
    ) % (str(REPO), str(CJS.parent), port)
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


class ImportNoticeBrowserTests(unittest.TestCase):
    """Isolated instance: the block that says another task is importing works through the pages."""

    def _wait_ready(self, port: int) -> None:
        deadline = time.monotonic() + READY_TIMEOUT
        while not _healthy(port):
            if self.server.poll() is not None:
                self.fail(f"the isolated instance exited early (port {port})")
            if time.monotonic() > deadline:
                self.fail(f"the isolated instance was not ready within {READY_TIMEOUT}s (port {port})")
            time.sleep(0.3)

    def _restart(self, port: int, data_dir: Path) -> None:
        """A real restart: the instance that runs is stopped and a new one is started on the same
        port and data folder. The end of the test stops whatever is the current one."""
        _stop(self.server)
        self.server = _spawn(port, data_dir)
        self._wait_ready(port)
        (data_dir / RESTART_DONE).write_text("restarted\n", encoding="utf-8")

    @unittest.skipUnless(os.environ.get("REVIEWFLOW_PLAYWRIGHT") and os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
                         "playwright runtime not configured")
    def test_import_notice_browser_acceptance(self):
        node = _node_exe()
        if node is None:
            self.skipTest("node is not available")
        data_dir = Path(tempfile.mkdtemp(prefix="rf_218_importnotice_server_"))
        artifacts = Path(tempfile.mkdtemp(prefix="rf_218_importnotice_artifacts_"))
        port = _free_port(SERVER_PORT)
        self.server = _spawn(port, data_dir)
        script = None
        try:
            self._wait_ready(port)
            env = {**os.environ,
                   "REVIEWFLOW_IMPORTNOTICE_URL": f"http://127.0.0.1:{port}",
                   "REVIEWFLOW_IMPORTNOTICE_DATA": str(data_dir),
                   "REVIEWFLOW_IMPORTNOTICE_ARTIFACTS": str(artifacts)}
            # What the script prints goes to a file: while it runs, this test watches for a
            # request to restart the instance.
            log_path = artifacts / "script.log"
            with open(log_path, "w", encoding="utf-8") as log:
                script = subprocess.Popen([node, str(CJS)], cwd=str(REPO), env=env,
                                          stdout=log, stderr=subprocess.STDOUT)
                deadline = time.monotonic() + SCRIPT_TIMEOUT
                while script.poll() is None:
                    if (data_dir / RESTART_REQUEST).exists():
                        (data_dir / RESTART_REQUEST).unlink()
                        self._restart(port, data_dir)
                    if time.monotonic() > deadline:
                        self.fail(f"the browser script did not end within {SCRIPT_TIMEOUT:.0f}s")
                    time.sleep(0.3)
            output = log_path.read_text(encoding="utf-8", errors="replace")
            self.assertEqual(script.returncode, 0,
                             "import notice browser acceptance failed:\n" + output[-8000:])
            self.assertIn(f'"checks":{EXPECTED_CHECKS}', output,
                          f"all {EXPECTED_CHECKS} browser checks must run:\n" + output[-4000:])
        finally:
            if script is not None and script.poll() is None:
                script.kill()
                script.wait(timeout=10)
            _stop(self.server)
            _gate_instance.collect_stderr(data_dir, os.environ.get("REVIEWFLOW_IMPORTNOTICE_KEEP"))
            keep = os.environ.get("REVIEWFLOW_IMPORTNOTICE_KEEP")
            if keep:
                Path(keep).mkdir(parents=True, exist_ok=True)
                shutil.copytree(artifacts, keep, dirs_exist_ok=True)
            shutil.rmtree(data_dir, ignore_errors=True)
            shutil.rmtree(artifacts, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
