"""Blokada jednego piszącego dla ledgera.

Plik ``<ledger>.writer.lock`` jest blokowany przez system operacyjny na czas
życia repozytorium z prawem zapisu. Blokada znika razem z procesem (także po
``SIGKILL``), więc nie wymaga ręcznego sprzątania. Pliku się nie kasuje.

Blokada jest doradcza i zakłada lokalny system plików. Drugą warstwą jest
``writer_epoch`` w bazie (patrz ``trade_repository``): nawet gdy blokada
zawiedzie, starszy piszący zostaje odcięty.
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
    """Inny piszący trzyma ledger albo ten piszący został odcięty."""


def lock_path(ledger_path) -> Path:
    # resolve(): różne zapisy tej samej ścieżki (także dowiązania) -> jedna blokada.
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
            raise LedgerWriterLocked(f"nie można otworzyć pliku blokady {self.path}: {exc}") from exc
        try:
            _try_lock(fd)
        except OSError as exc:
            os.close(fd)
            raise LedgerWriterLocked(
                f"ledger ma już aktywnego piszącego (blokada {self.path})") from exc
        # Zamknięcie deskryptora zwalnia blokadę; finalizer działa też bez close().
        self._finalizer = weakref.finalize(self, os.close, fd)

    def release(self) -> None:
        self._finalizer()
