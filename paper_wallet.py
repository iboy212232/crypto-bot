"""Portfel quote (USD) dla papieru: saldo startowe + wpłaty - otwarte pozycje + wynik zamkniętych.

Wspólne dla bota (blokada wejść ponad saldo) i panelu (wyświetlanie, wpłaty).
Wpłaty to dopisywane linie JSON (dex_wallet.jsonl obok pliku stanu): dwa procesy
nie nadpisują się nawzajem, a historia wpłat zostaje.
"""
import json
import os
import time

MAX_DEPOSIT_USD = 1e9  # ochrona przed literówką w panelu


def wallet_file(state_file):
    return os.getenv("DEX_WALLET_FILE") or os.path.join(
        os.path.dirname(os.path.abspath(state_file)), "dex_wallet.jsonl")


def deposits_total(path):
    total = 0.0
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    total += float(json.loads(line)["usd"])
                except (ValueError, KeyError, TypeError):
                    continue  # uszkodzona linia nie może zablokować bota
    except FileNotFoundError:
        pass
    return total


def add_deposit(path, usd, note=""):
    """Dopisuje wpłatę. Zwraca (ok, komunikat)."""
    try:
        if isinstance(usd, bool):
            raise TypeError
        usd = float(usd)
    except (TypeError, ValueError):
        return False, "kwota musi być liczbą"
    if not (0 < usd <= MAX_DEPOSIT_USD):
        return False, f"kwota musi być w zakresie (0, {MAX_DEPOSIT_USD:g}]"
    line = json.dumps({"ts": int(time.time()), "usd": usd, "note": str(note)[:80]}) + "\n"
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(line)
        fh.flush()
        os.fsync(fh.fileno())
    return True, f"wpłacono ${usd:g}"


def free_cash(start_usd, deposits_usd, open_cost_usd, realized_pnl_usd):
    # shortcut: wynik zamkniętych liczony z historii w pamięci; po włączeniu retencji
    # transakcji (TRADE_RETENTION_DAYS>0) trzeba przenieść sumę do pliku portfela.
    return start_usd + deposits_usd - open_cost_usd + realized_pnl_usd
