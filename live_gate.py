"""Blokada NOWYCH wejść LIVE (etap L0).

Obowiązuje do ukończenia i zatwierdzenia etapu L3. Celowo nie da się jej
zdjąć zmienną środowiskową ani przez .env: zmiana wymaga edycji tego pliku
i przeglądu kodu.

Blokada dotyczy wyłącznie kupna. Zarządzanie istniejącymi pozycjami LIVE
(wycena, uzgadnianie, próby sprzedaży, limity strat) działa jak dotąd.
"""

import os
from pathlib import Path

LIVE_ENTRIES_APPROVED = False

BLOCK_REASON = ("nowe wejścia LIVE są zablokowane do ukończenia i zatwierdzenia etapu L3 "
                "(live_gate.py)")


def stop_file():
    return Path(os.getenv("DEX_STATE_FILE", "dex_state.json")).with_name("live_buys.stop")


def emergency_stopped():
    try:
        stop_file().stat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return True


def live_entries_allowed() -> bool:
    return LIVE_ENTRIES_APPROVED is True and not emergency_stopped()
