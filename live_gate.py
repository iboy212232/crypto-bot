"""Blokada NOWYCH wejść LIVE (etap L0).

Obowiązuje do ukończenia i zatwierdzenia etapu L3. Celowo nie da się jej
zdjąć zmienną środowiskową ani przez .env: zmiana wymaga edycji tego pliku
i przeglądu kodu.

Blokada dotyczy wyłącznie kupna. Zarządzanie istniejącymi pozycjami LIVE
(wycena, uzgadnianie, próby sprzedaży, limity strat) działa jak dotąd.

UWAGA (błąd B0, nienaprawiony): ``dex_bot`` woła ``Jupiter.sell_all`` z
niezgodną sygnaturą, więc automatyczna sprzedaż LIVE się nie powiedzie.
"""

LIVE_ENTRIES_APPROVED = False

BLOCK_REASON = ("nowe wejścia LIVE są zablokowane do ukończenia i zatwierdzenia etapu L3 "
                "(live_gate.py)")


def live_entries_allowed() -> bool:
    return LIVE_ENTRIES_APPROVED is True
