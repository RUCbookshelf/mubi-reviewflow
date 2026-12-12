"""Real-browser gate: the small conflict-adjudication page work.

Starts one isolated server-mode instance (build.launcher.build_app, the same entry as
production) on a team task that the harness seeds before the boot (accounts, the
collaboration store with an owner-reconciler and a member-coder, screening left
unpaused while the other stages are paused), hands the address and the scratch data
folder to test_218_arbitration_page_browser.cjs and stops the instance and removes
its data folder however the run ends. Without the Playwright environment the test
skips honestly instead of pretending to pass:

    REVIEWFLOW_PLAYWRIGHT=<playwright package>
    PLAYWRIGHT_BROWSERS_PATH=<browser cache>

Covered by the script: the owner sees the entry and the page named conflict
adjudication with the disclosure line; while screening is not paused the page
guides (the open stage is named, only the owner can pause, the check-again button)
instead of alerting; after the owner pauses the stage the check-again button enters
the reader; in English and in Arabic the page speaks those languages; a member who
is not an arbitrator gets one sentence plus a back button instead of an error; no
uncaught page error. (The team-panel bracket is covered by the page-script suite;
synthesizing an archived-but-not-in-effect adjudication needs the full conflict
chain and is not part of this gate.)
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
CJS = REPO / "build" / "tests" / "test_218_arbitration_page_browser.cjs"
SERVER_PORT = 19860
READY_TIMEOUT = 90.0
SCRIPT_TIMEOUT = 900.0
OWNER_NAME = "arbgateowner"
MEMBER_NAME = "arbgatemember"
PASSWORD = "Arb-Gate-2026"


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


SEED = (
    "import os, sys;\n"
    "sys.path.insert(0, %r)\n"
    "from custom_backend import auth as auth_mod\n"
    "from custom_backend import main as main_mod\n"
    "from fastapi.testclient import TestClient\n"
    "import importlib\n"
    "owner = auth_mod.create_user(%r, %r)\n"
    "member = auth_mod.create_user(%r, %r)\n"
    "client = TestClient(main_mod.app)\n"
    "token = auth_mod.create_access_token(owner['id'], owner['username'])\n"
    "name = 'arbgate-' + owner['username']\n"
    "task_id = client.post('/api/tasks', json={'name': name},\n"
    "                      headers={'Authorization': 'Bearer ' + token}).json()['task_id']\n"
    "tasks = importlib.import_module('coscreen.tasks')\n"
    "collab = importlib.import_module('coscreen.task_collaboration')\n"
    "info = tasks.find_task(task_id, main_mod.DATA_DIR)\n"
    "path = collab.shared_store_path(info.dir)\n"
    "assert path.is_file(), 'the new task has no shared store: %%s' %% path\n"
    "collab.set_business_role(path, actor_user_id=owner['id'], user_id=owner['id'],\n"
    "                         business_role='reconciler', task_id=task_id)\n"
    "collab.grant_role(path, actor_user_id=owner['id'], user_id=member['id'],\n"
    "                  role='coder', task_id=task_id)\n"
    "collab.set_business_role(path, actor_user_id=owner['id'], user_id=member['id'],\n"
    "                         business_role='coder', task_id=task_id)\n"
    "base = '/api/tasks/' + task_id\n"
    "auth = {'Authorization': 'Bearer ' + token}\n"
    "settings = client.get(base + '/workflow-settings', headers=auth).json()\n"
    "settings['stages']['fulltext']['mode'] = 'paused'\n"
    "settings['stages']['coding']['mode'] = 'paused'\n"
    "answer = client.put(base + '/workflow-settings', headers=auth,\n"
    "                    json={'expected_version': settings['version'],\n"
    "                          'stages': settings['stages'],\n"
    "                          'evidence_required_field_ids': []})\n"
    "assert answer.status_code == 200, answer.text[:300]\n"
    "print(task_id)\n"
) % (str(REPO), OWNER_NAME, PASSWORD, MEMBER_NAME, PASSWORD)


def _seed(data_dir: Path) -> str:
    env = {**os.environ, "COBOOKSHELF_DATA_DIR": str(data_dir),
           "REVIEWFLOW_MODE": "server", "PYTHONDONTWRITEBYTECODE": "1"}
    result = subprocess.run([sys.executable, "-c", SEED], cwd=str(REPO), env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace", timeout=180)
    if result.returncode != 0:
        raise AssertionError("the team task could not be seeded:\n" + result.stdout[-2500:])
    return result.stdout.strip().splitlines()[-1]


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


class ArbitrationPageBrowserTests(unittest.TestCase):
    """Isolated instance: the small conflict-adjudication page work in a real browser."""

    @unittest.skipUnless(os.environ.get("REVIEWFLOW_PLAYWRIGHT") and os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
                         "playwright runtime not configured")
    def test_arbitration_page_browser_acceptance(self):
        node = _node_exe()
        if node is None:
            self.skipTest("node is not available")
        data_dir = Path(tempfile.mkdtemp(prefix="rf_arbpage_server_"))
        artifacts = Path(tempfile.mkdtemp(prefix="rf_arbpage_artifacts_"))
        port = _free_port(SERVER_PORT)
        task_id = _seed(data_dir)
        self.server = _spawn(port, data_dir)
        script = None
        try:
            deadline = time.monotonic() + READY_TIMEOUT
            while not _healthy(port):
                if self.server.poll() is not None:
                    err = self.server.stderr.read().decode("utf-8", "replace")[-2500:] if self.server.stderr else ""
                    self.fail(f"the isolated instance exited early (port {port}):\n{err}")
                if time.monotonic() > deadline:
                    self.fail(f"the isolated instance was not ready within {READY_TIMEOUT}s (port {port})")
                time.sleep(0.3)
            env = {**os.environ,
                   "REVIEWFLOW_ARBPAGE_URL": f"http://127.0.0.1:{port}",
                   "REVIEWFLOW_ARBPAGE_TASK": task_id,
                   "REVIEWFLOW_ARBPAGE_OWNER": OWNER_NAME,
                   "REVIEWFLOW_ARBPAGE_MEMBER": MEMBER_NAME,
                   "REVIEWFLOW_ARBPAGE_PASSWORD": PASSWORD,
                   "REVIEWFLOW_ARBPAGE_ARTIFACTS": str(artifacts)}
            log_path = artifacts / "script.log"
            with open(log_path, "w", encoding="utf-8") as log:
                script = subprocess.Popen([node, str(CJS)], cwd=str(REPO), env=env,
                                          stdout=log, stderr=subprocess.STDOUT)
                script.wait(timeout=SCRIPT_TIMEOUT)
            output = log_path.read_text(encoding="utf-8", errors="replace")
            self.assertEqual(script.returncode, 0,
                             "arbitration page browser acceptance failed:\n" + output[-8000:])
            # The script prints its report one key per line, so the number is read rather than pinned
            # together with its spacing.
            report = output[output.rfind('"checks": '):]
            self.assertEqual(report.split(",", 1)[0], '"checks": 7',
                             "all 7 browser checks must run:\n" + output[-4000:])
        finally:
            if script is not None and script.poll() is None:
                script.kill()
                script.wait(timeout=10)
            _stop(self.server)
            keep = os.environ.get("REVIEWFLOW_ARBPAGE_KEEP")
            if keep:
                Path(keep).mkdir(parents=True, exist_ok=True)
                shutil.copytree(artifacts, keep, dirs_exist_ok=True)
            shutil.rmtree(data_dir, ignore_errors=True)
            shutil.rmtree(artifacts, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
