"""A single-writer lock for the ledger.

File ``<ledger>.writer.lock`` is locked by the operating system for the duration
the lifetime of a repository with write access. The lock disappears with the process (also after
``SIGKILL``), so it needs no manual cleanup. The file is not deleted.

The lock is advisory and assumes a local filesystem. The second layer is
``writer_epoch`` in the database (see ``trade_repository``): even when the lock
fails, the older writer is cut off.
"""

from __future__ import annotations

import os
import weakref
from pathlib import Path

from .ledger_schema import LedgerError

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None
    import msvcrt


class LedgerWriterLocked(LedgerError):
    """Another writer holds the ledger or this writer was cut off."""


def lock_path(ledger_path) -> Path:
    # resolve(): different writes to the same path (also links) -> a single lock.
    resolved = Path(ledger_path).resolve()
    return resolved.with_name(resolved.name + ".writer.lock")


def _try_lock(fd) -> None:
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    else:  # pragma: no cover - Windows
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)


class WriterLock:
    def __init__(self, ledger_path):
        self.path = lock_path(ledger_path)
        try:
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)
        except OSError as exc:
            raise LedgerWriterLocked(f"cannot open the lock file {self.path}: {exc}") from exc
        try:
            _try_lock(fd)
        except OSError as exc:
            os.close(fd)
            raise LedgerWriterLocked(
                f"the ledger already has an active writer (lock {self.path})") from exc
        # Closing the descriptor releases the lock; the finalizer also works without close().
        self._finalizer = weakref.finalize(self, os.close, fd)

    def release(self) -> None:
        self._finalizer()
