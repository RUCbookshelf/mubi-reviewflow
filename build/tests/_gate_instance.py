"""An isolated server instance for the browser gates, on a port that is only ours.

Windows lets two processes bind the same port without either of them noticing, so a
gate that only probes a port free and then spawns its instance on it can end up
talking to another gate's instance (the last registration on a clean instance is then
refused as too frequent, and the gate reads red although it is green). The gates share
this module instead: the gate itself binds the port for its exclusive use
(SO_EXCLUSIVEADDRUSE, so no other process can bind it while the gate holds it) and
moves to the next port when the bind is refused; the bound socket is handed to
uvicorn in the spawned instance (uvicorn.Server(...).run(sockets=[sock])), so the
instance serves on the very socket the gate claimed and no second bind can slip in
between; and /api/health only counts once the gate's own process is still alive to
answer for it.
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

SO_EXCLUSIVEADDRUSE = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)

LAUNCH = (
    "import socket, sys\n"
    "sys.path.insert(0, %r)\n"
    "import uvicorn\n"
    "from build.launcher import build_app\n"
    "sock = socket.socket(fileno=int(sys.argv[1]))\n"
    "uvicorn.Server(uvicorn.Config(build_app(), log_level='warning')).run(sockets=[sock])\n"
)


def claim_port(start: int, *, count: int = 20) -> "tuple[socket.socket, int]":
    """Bind one port of the range for this process alone: returns the socket, the port.

    The bind is refused while another process holds the port, and the next port of the
    range is tried then; the socket is marked inheritable so the spawned instance can
    serve on it.
    """
    for port in range(start, start + count):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if SO_EXCLUSIVEADDRUSE is not None:
            sock.setsockopt(socket.SOL_SOCKET, SO_EXCLUSIVEADDRUSE, 1)
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            sock.close()
            continue
        sock.set_inheritable(True)
        return sock, port
    raise OSError(f"no port of {start}-{start + count - 1} could be claimed for this gate alone")


def start_logged(data_dir: Path, command, **options) -> subprocess.Popen:
    """Give the child a real file, even before it answers its first health check.

    No reader runs while the browser waits for the server. A full pipe can
    therefore stop the server mid-request. The child inherits its own handle.
    Append so a restart of an instance does not erase the earlier diagnostics.
    """
    with (data_dir / "server-stderr.log").open("ab") as log:
        return subprocess.Popen(command, stderr=log, **options)


def collect_stderr(data_dir: Path, keep: str | None = None) -> None:
    """Run in the gate's finally block after shutdown and before removing its data."""
    log = data_dir / "server-stderr.log"
    failure = sys.exception()
    destination = os.environ.get("REVIEWFLOW_GATE_LOG_DIR") or keep
    if failure is None and not destination:
        return
    try:
        with log.open("rb") as source:
            if failure is not None:
                source.seek(max(0, log.stat().st_size - 6000))
                tail = source.read().decode("utf-8", "replace")
                failure.add_note(f"--- server-stderr.log ({data_dir.name}) ---\n{tail}")
            if destination:
                target = Path(destination) / log.name
                if target.resolve() != log.resolve():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    source.seek(0)
                    with target.open("ab") as output:
                        shutil.copyfileobj(source, output)
    except OSError as error:
        if failure is None:
            raise
        failure.add_note(f"could not collect server-stderr.log: {error}")


def spawn(repo: Path, sock: socket.socket, data_dir: Path, server_env: "dict | None" = None,
          stderr=None) -> subprocess.Popen:
    """Start the product's own server-mode instance on the socket this process bound.

    On Windows the socket handle reaches the child by inheritance (its handle stays the
    same number there); elsewhere it travels as a passed file descriptor.
    """
    env = {**os.environ, "COBOOKSHELF_DATA_DIR": str(data_dir),
           "REVIEWFLOW_MODE": "server", "PYTHONDONTWRITEBYTECODE": "1", **(server_env or {})}
    extra = {"close_fds": False} if os.name == "nt" else {"pass_fds": (sock.fileno(),)}
    command = [sys.executable, "-c", LAUNCH % (str(repo),), str(sock.fileno())]
    options = dict(cwd=str(repo), env=env, stdout=subprocess.DEVNULL, **extra)
    if stderr is not None:
        return subprocess.Popen(command, stderr=stderr, **options)
    return start_logged(data_dir, command, **options)


def healthy(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError):
        return False


def wait_healthy(proc: subprocess.Popen, port: int, timeout: float, read_error=None) -> None:
    """Wait until the instance answers /api/health, its own process alive the whole time.

    A health answer from a port that our process lost (it exited and another process
    took the port) counts for nothing: an exit is raised, not waited past.
    """
    deadline = time.monotonic() + timeout
    while True:
        if proc.poll() is not None:
            err = read_error() if read_error else ""
            raise RuntimeError(f"the isolated instance exited early (port {port}):\n{err}")
        if healthy(port):
            return
        if time.monotonic() > deadline:
            raise RuntimeError(f"the isolated instance was not ready within {timeout}s (port {port})")
        time.sleep(0.3)
