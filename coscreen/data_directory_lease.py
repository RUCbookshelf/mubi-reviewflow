"""Exclusive ownership of a ReviewFlow data directory by a backend process."""

from __future__ import annotations

import errno
import os
import threading
from contextlib import contextmanager
from pathlib import Path


LOCK_FILENAME = ".reviewflow-backend.lock"
_guard = threading.Lock()
_leases: dict[Path, tuple[int, int]] = {}


def _acquire(root: Path) -> int:
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Keep the lock file in place so every process locks the same file even
    # across concurrent startup and shutdown.
    descriptor = os.open(root / LOCK_FILENAME, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        os.close(descriptor)
        if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
            raise RuntimeError(
                f"Data directory is already in use by another ReviewFlow backend: {root}. "
                "Stop the other backend or select a different data directory."
            ) from exc
        raise
    return descriptor


@contextmanager
def hold_data_directory(data_dir: Path):
    """Hold the OS lock until the last lifespan in this process has ended."""
    root = data_dir.resolve()
    with _guard:
        descriptor, count = _leases[root] if root in _leases else (_acquire(root), 0)
        _leases[root] = (descriptor, count + 1)

    try:
        yield
    finally:
        with _guard:
            descriptor, count = _leases[root]
            if count == 1:
                del _leases[root]
                os.close(descriptor)
            else:
                _leases[root] = (descriptor, count - 1)
