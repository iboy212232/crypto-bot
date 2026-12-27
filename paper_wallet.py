"""The quote wallet (USD) for paper: the starting balance + deposits - open positions + result of the closed ones.

Shared by the bot (the lock on entries above the balance) and the dashboard (display, deposits).
Deposits are appended JSON lines (dex_wallet.jsonl next to the state file): two processes
do not overwrite each other, and the deposit history stays.
"""
import json
import os
import time

MAX_DEPOSIT_USD = 1e9  # a typo guard in the dashboard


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
                    continue  # a damaged line must not block the bot
    except FileNotFoundError:
        pass
    return total


def add_deposit(path, usd, note=""):
    """Appends a deposit. Returns (ok, message)."""
    try:
        if isinstance(usd, bool):
            raise TypeError
        usd = float(usd)
    except (TypeError, ValueError):
        return False, "the amount must be a number"
    if not (0 < usd <= MAX_DEPOSIT_USD):
        return False, f"the amount must be in the range (0, {MAX_DEPOSIT_USD:g}]"
    line = json.dumps({"ts": int(time.time()), "usd": usd, "note": str(note)[:80]}) + "\n"
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(line)
        fh.flush()
        os.fsync(fh.fileno())
    return True, f"deposited ${usd:g}"


def free_cash(start_usd, deposits_usd, open_cost_usd, realized_pnl_usd):
    return start_usd + deposits_usd - open_cost_usd + realized_pnl_usd
