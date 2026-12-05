"""An in-app restart applies the data-folder move queued in Settings.

The desktop launcher applied a queued move on a cold start only. Its restart
loop relaunched the backend with the environment it had before, so "Restart
app" brought the old folder back and the move stayed queued, although the
Settings panel says the new location takes effect after a restart.
"""
from __future__ import annotations

import hashlib
import importlib
import os
import subprocess
import sys
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest
import sqlite3

from coscreen import local_storage
from coscreen.data_directory_lease import LOCK_FILENAME

REPO = Path(__file__).resolve().parents[2]
BUILD = REPO / "build"
sys.path.insert(0, str(BUILD))
sys.path.insert(0, str(REPO))


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """Every user-scoped path points at the test folder (standard desktop start)."""
    local = tmp_path / "localappdata"
    local.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("REVIEWFLOW_STORAGE_CONFIG", str(tmp_path / "config" / "local-storage.json"))
    monkeypatch.setenv("REVIEWFLOW_MODE", "desktop")
    monkeypatch.setenv(local_storage.ENABLED_ENV, "1")
    monkeypatch.delenv("COBOOKSHELF_DATA_DIR", raising=False)
    for name in ("REVIEWFLOW_PORT", "REVIEWFLOW_HOST", "REVIEWFLOW_PORT_FILE",
                 "REVIEWFLOW_RUNTIME_OVERLAY", "REVIEWFLOW_RESTART_REQUEST_FILE"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "config").mkdir()
    return tmp_path


@pytest.fixture
def notices(monkeypatch):
    """Collect the launcher's message boxes instead of showing them."""
    shown: list[str] = []
    if sys.platform == "win32":
        import ctypes

        monkeypatch.setattr(ctypes.windll.user32, "MessageBoxW",
                            lambda *_args: shown.append(_args[1]) or 1)
    return shown


_LEASE_HOLDER = r"""
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[2])
from coscreen.data_directory_lease import hold_data_directory
with hold_data_directory(Path(sys.argv[1])):
    print("HELD", flush=True)
    sys.stdin.readline()  # returns when the supervisor lets the worker exit
"""


class _Backend:
    """Stand-in for the uvicorn child.

    Like the real worker it holds the data-directory lease from the moment it
    starts until it exits. ``wait()`` is that exit; the request it leaves in
    the restart file is what the supervisor acts on.
    """

    def __init__(self, desktop, folder: Path, restart_file: Path):
        self.desktop, self.folder = desktop, folder
        self.restart_file = restart_file
        self.returncode = 0
        self.holder = None
        if not any(backend.holds(folder) for backend in desktop.backends):
            self.holder = subprocess.Popen(
                [sys.executable, "-B", "-c", _LEASE_HOLDER, str(folder), str(REPO)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            assert self.holder.stdout.readline().strip() == "HELD"

    def holds(self, folder: Path) -> bool:
        return self.folder == folder and self.holder is not None and self.holder.poll() is None

    def wait(self) -> int:
        if self.desktop.requests:
            self.restart_file.write_text(self.desktop.requests.pop(0), encoding="ascii")
        if self.desktop.on_exit:
            self.desktop.on_exit.pop(0)()
        self.desktop.journal.append(("exit", self.folder))
        if not self.desktop.lease_outlives_worker:
            self.release()
        return 0

    def release(self) -> None:
        if self.holder is not None and self.holder.poll() is None:
            self.holder.stdin.close()  # the worker exits, and the lease with it
            try:
                self.holder.wait(timeout=30)
            except subprocess.TimeoutExpired:
                subprocess.run(["taskkill", "/PID", str(self.holder.pid), "/T", "/F"],
                               capture_output=True)
                self.holder.wait(timeout=30)


class _Desktop:
    """Runs ``launcher.main()`` against stand-in backend processes."""

    def __init__(self):
        self.launcher = importlib.reload(importlib.import_module("launcher"))
        self.folders: list[Path] = []   # where each backend was started from
        self.journal: list[tuple] = []  # resolve / start / exit / wait, in order
        self.requests: list[str] = []   # what each exiting backend asks the supervisor for
        self.on_start: list = []        # runs when the next backend is started
        self.on_exit: list = []         # runs when the next backend exits
        self.lease_outlives_worker = False
        self.backends: list[_Backend] = []
        self.errors: list[str] = []
        self.ports = [8613]

    def events(self) -> list[tuple]:
        """The journal without readiness waits, which run on their own thread."""
        return [event for event in self.journal if event[0] != "wait"]

    def start(self) -> int:
        return self.launcher.main()


@pytest.fixture
def desktop(sandbox, monkeypatch, notices):
    run = _Desktop()
    launcher = run.launcher
    monkeypatch.setattr(launcher, "default_data_dir", lambda: sandbox / "unused-default")
    monkeypatch.setattr(launcher, "find_free_port",
                        lambda *_: run.ports.pop(0) if len(run.ports) > 1 else run.ports[0])
    monkeypatch.setattr(launcher, "reuse_or_reopen_running_app", lambda: False)
    monkeypatch.setattr(launcher, "open_browser", lambda url: None)
    monkeypatch.setattr(launcher, "_say", lambda *_a, **_k: None)
    monkeypatch.setattr(launcher, "_notify_error", run.errors.append)
    monkeypatch.setattr(launcher, "wait_and_open",
                        lambda url, port: run.journal.append(("wait", port)))

    def spawn(port, restart_file):
        # What the real child inherits: the parent's environment at spawn time.
        folder = Path(os.environ["COBOOKSHELF_DATA_DIR"])
        run.folders.append(folder)
        run.journal.append(("start", folder))
        if run.on_start:
            run.on_start.pop(0)()
        backend = _Backend(run, folder, restart_file)
        run.backends.append(backend)
        return backend

    initialize = local_storage.initialize_data_dir

    def tracked_initialize(*args, **kwargs):
        folder = initialize(*args, **kwargs)
        run.journal.append(("resolve", folder))
        return folder

    monkeypatch.setattr(launcher, "_spawn_server", spawn)
    monkeypatch.setattr(local_storage, "initialize_data_dir", tracked_initialize)
    yield run
    for backend in run.backends:
        backend.release()


def _library(root: Path) -> None:
    """A small research library: a database with a decision and an attached PDF."""
    task = root / "tasks" / "study"
    (task / "pdfs").mkdir(parents=True)
    with closing(sqlite3.connect(task / "library.sqlite3")) as db, db:
        db.execute("CREATE TABLE decisions (value TEXT NOT NULL)")
        db.execute("INSERT INTO decisions VALUES ('include')")
    (task / "pdfs" / "paper.pdf").write_bytes(b"%PDF-1.4\nsynthetic full text\n%%EOF\n")


def _hashes(root: Path) -> dict:
    return {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob("*"))
            if path.is_file() and path.name != LOCK_FILENAME}


def _use(sandbox: Path, library: Path) -> None:
    """A machine that has started before: the library is the configured folder."""
    _library(library)
    local_storage._write_config({"version": 1, "current_path": str(library), "pending": None})


def _status(folder: Path) -> dict:
    return local_storage.state(folder, enabled=True)


def _queue_move_from_the_running_app(desktop, source: Path, destination: Path) -> None:
    """Settings queues the move while the backend is up, as the API does."""
    desktop.on_start.append(lambda: local_storage.schedule_migration(source, str(destination)))


def test_in_app_restart_applies_the_queued_move(desktop, sandbox, notices):
    source, destination = sandbox / "old library", sandbox / "new library"
    _use(sandbox, source)
    _queue_move_from_the_running_app(desktop, source, destination)
    desktop.requests = ["restart"]

    assert desktop.start() == 0

    # The relaunched backend starts from the destination once the old worker
    # has exited: the move needs the lease the worker used to hold.
    assert desktop.folders == [source, destination]
    assert desktop.events() == [("resolve", source), ("start", source), ("exit", source),
                                ("resolve", destination), ("start", destination),
                                ("exit", destination)]
    status = _status(destination)
    assert status["current_path"] == str(destination)
    assert status["migration_pending"] is False
    assert status["last_error"] is None
    assert status["backup_path"] == str(source)
    assert _hashes(source) == _hashes(destination)  # database and PDF, byte for byte
    # The user is told before the copy starts, as on a cold start.
    assert len(notices) == (1 if sys.platform == "win32" else 0)
    assert all("迁移研究数据" in text for text in notices)


def test_restart_without_a_queued_move_is_unchanged(desktop, sandbox, notices):
    source = sandbox / "old library"
    _use(sandbox, source)
    settings = Path(os.environ[local_storage.CONFIG_ENV]).read_bytes()
    desktop.requests = ["restart"]

    assert desktop.start() == 0

    assert desktop.folders == [source, source]
    assert desktop.events() == [("resolve", source), ("start", source), ("exit", source),
                                ("start", source), ("exit", source)]
    assert Path(os.environ[local_storage.CONFIG_ENV]).read_bytes() == settings
    assert notices == []


def test_unavailable_destination_keeps_the_current_folder_and_reports_why(desktop, sandbox):
    source, destination = sandbox / "old library", sandbox / "removable" / "library"
    _use(sandbox, source)
    (sandbox / "removable").mkdir()
    _queue_move_from_the_running_app(desktop, source, destination)
    after_failed_move: list[dict] = []
    desktop.on_start.append(lambda: after_failed_move.append(_status(source)))
    desktop.on_exit = [lambda: (sandbox / "removable").rmdir(),   # target goes away
                       lambda: (sandbox / "removable").mkdir()]  # ... and is back
    desktop.requests = ["restart", "restart"]

    assert desktop.start() == 0

    # First restart: the move fails, the old folder stays active and the reason
    # is waiting in Settings. Second restart: the move completes.
    assert desktop.folders == [source, source, destination]
    assert desktop.events() == [("resolve", source), ("start", source), ("exit", source),
                                ("resolve", source), ("start", source), ("exit", source),
                                ("resolve", destination), ("start", destination),
                                ("exit", destination)]
    assert len(after_failed_move) == 1
    failed = after_failed_move[0]
    assert failed["current_path"] == str(source)
    assert failed["migration_pending"] is True
    assert failed["last_error"] == "The destination's parent folder must already exist."
    assert desktop.errors == []
    done = _status(destination)
    assert done["migration_pending"] is False
    assert done["last_error"] is None
    assert _hashes(source) == _hashes(destination)


def test_move_waits_for_the_old_worker_to_release_the_folder(desktop, sandbox):
    source, destination = sandbox / "old library", sandbox / "new library"
    _use(sandbox, source)
    _queue_move_from_the_running_app(desktop, source, destination)
    desktop.requests = ["restart"]
    desktop.lease_outlives_worker = True

    assert desktop.start() == 0

    # Something still holds the old folder: nothing is copied, the old folder
    # stays active and Settings names the holder.
    assert desktop.folders == [source, source]
    assert not destination.exists()
    status = _status(source)
    assert status["current_path"] == str(source)
    assert status["migration_pending"] is True
    assert "already in use by another ReviewFlow backend" in status["last_error"]
    assert desktop.errors == []


def test_slow_move_delays_the_relaunch_and_the_readiness_wait(desktop, sandbox, monkeypatch):
    source, destination = sandbox / "old library", sandbox / "new library"
    _use(sandbox, source)
    _queue_move_from_the_running_app(desktop, source, destination)
    desktop.requests = ["restart"]
    desktop.ports = [8613, 8614]  # the old port is taken during the move, so it changes
    copying, finish = threading.Event(), threading.Event()
    copytree = local_storage._copytree

    def slow_copytree(*args):
        copying.set()
        assert finish.wait(60)
        copytree(*args)

    monkeypatch.setattr(local_storage, "_copytree", slow_copytree)
    exit_codes = []
    worker = threading.Thread(target=lambda: exit_codes.append(desktop.start()))
    worker.start()
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not copying.is_set() and len(desktop.folders) < 2:
            time.sleep(0.05)
        assert copying.is_set(), (
            f"the backend was relaunched without waiting for the copy: {desktop.journal} "
            f"{_status(source)}")
        # Nothing is relaunched and no readiness countdown has started while the
        # copy is still running: the countdown must not run out during a move.
        time.sleep(1.5)
        assert desktop.folders == [source]
        assert ("wait", 8614) not in desktop.journal
    finally:
        finish.set()
        worker.join(120)
    assert exit_codes == [0]
    assert desktop.folders == [source, destination]
    assert desktop.events() == [("resolve", source), ("start", source), ("exit", source),
                                ("resolve", destination), ("start", destination),
                                ("exit", destination)]
    # The readiness wait for the new port starts only after the move has finished.
    journal = desktop.journal
    assert (journal.index(("resolve", destination))
            < journal.index(("wait", 8614)) < journal.index(("start", destination)))
    assert _status(destination)["current_path"] == str(destination)


def test_shutdown_leaves_the_queued_move_for_the_next_start(desktop, sandbox):
    source, destination = sandbox / "old library", sandbox / "new library"
    _use(sandbox, source)
    _queue_move_from_the_running_app(desktop, source, destination)
    desktop.requests = ["shutdown"]

    assert desktop.start() == 0

    # Closing the app from its menu is not a restart: the move waits for the next start.
    assert desktop.folders == [source]
    assert desktop.events() == [("resolve", source), ("start", source), ("exit", source)]
    assert _status(source)["migration_pending"] is True
    assert not destination.exists()
