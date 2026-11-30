"""Które portfele powodują przyrost ``wallet_snapshots``. Tylko odczyt.

Samodzielny (sama biblioteka standardowa), więc można go podać na stdin
działającego kontenera bez kopiowania plików:

    python wallet_growth_report.py --db ml_events.sqlite3 [--hours 1] [--json]

Czyta listy tokenów tylko z zadanego okna (na serwerze ok. 250 MB na godzinę).
"Duplikat" to migawka o tej samej zawartości (mint, amount, decimals) co
poprzednia tego samego portfela - dokładnie to, czego deduplikacja nie zapisze.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path


def _content_key(raw):
    try:
        items = json.loads(raw) if raw else []
        core = sorted([str(h.get("mint")), str(h.get("amount")), str(h.get("decimals"))]
                      for h in items if isinstance(h, dict))
    except (ValueError, TypeError, AttributeError):
        return "unreadable:" + hashlib.sha256((raw or "").encode()).hexdigest()
    return hashlib.sha256(json.dumps(core).encode()).hexdigest()


def _tables(con):
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def build_report(con, hours=1.0, now=None):
    now = time.time() if now is None else float(now)
    since, day = now - hours * 3600, now - 86400
    tables = _tables(con)
    wallets = defaultdict(lambda: dict(rows=0, bytes=0, kept_rows=0, kept_bytes=0,
                                       holdings=0, last_key=None, first_ts=None, last_ts=None))
    cursor = con.execute(
        "SELECT address, ts, holding_count, holdings_json FROM wallet_snapshots "
        "WHERE ts >= ? ORDER BY ts", (since,))
    for address, ts, holding_count, raw in cursor:
        w = wallets[address]
        size = len((raw or "").encode())
        key = _content_key(raw)
        w["rows"] += 1
        w["bytes"] += size
        if key != w["last_key"]:        # pierwsza w oknie liczy się jako zmiana
            w["kept_rows"] += 1
            w["kept_bytes"] += size
        w["last_key"], w["holdings"], w["last_ts"] = key, holding_count, ts
        w["first_ts"] = ts if w["first_ts"] is None else w["first_ts"]

    def grouped(table, query, params):
        result = defaultdict(Counter)
        if table in tables:
            for address, name, count in con.execute(query, params):
                result[address][str(name)] += count
        return result

    watch = {}
    if "copy_watchlist" in tables:
        for address, label, enabled in con.execute(
                "SELECT address, label, enabled FROM copy_watchlist"):
            watch[address] = (label, bool(enabled))
    signals = grouped("copy_signals", "SELECT address, action, COUNT(*) FROM copy_signals "
                      "WHERE ts >= ? GROUP BY address, action", (day,))
    decisions = grouped("copy_decisions", "SELECT address, decision, COUNT(*) FROM copy_decisions "
                        "WHERE created_at >= ? GROUP BY address, decision", (day,))
    positions = grouped("copy_paper_positions", "SELECT address, status, COUNT(*) "
                        "FROM copy_paper_positions GROUP BY address, status", ())

    total_bytes = sum(w["bytes"] for w in wallets.values())
    result = []
    for address in sorted(set(wallets) | set(watch),
                          key=lambda a: -wallets[a]["bytes"] if a in wallets else 0):
        w = wallets[address] if address in wallets else wallets.default_factory()
        label, enabled = watch.get(address, (None, None))
        open_positions = sum(n for status, n in positions[address].items() if status != "CLOSED")
        result.append(dict(
            address=address, label=label, on_watchlist=address in watch, enabled=enabled,
            holdings=w["holdings"], snapshots=w["rows"],
            snapshots_per_hour=round(w["rows"] / hours, 2),
            mb_in_window=round(w["bytes"] / 1e6, 3),
            gb_per_day=round(w["bytes"] / hours * 24 / 1e9, 4),
            share_of_bytes_pct=round(100 * w["bytes"] / total_bytes, 1) if total_bytes else 0.0,
            duplicate_pct=round(100 * (1 - w["kept_rows"] / w["rows"]), 1) if w["rows"] else None,
            gb_per_day_after_dedupe=round(w["kept_bytes"] / hours * 24 / 1e9, 4),
            signals_24h=dict(signals[address]), decisions_24h=dict(decisions[address]),
            open_paper_positions=open_positions))
    return {"window_hours": hours, "generated_at": now, "snapshots": sum(
        w["rows"] for w in wallets.values()), "gb_per_day": round(
        total_bytes / hours * 24 / 1e9, 3), "wallets": result}


def render(report):
    lines = [f"okno {report['window_hours']} h, migawek {report['snapshots']}, "
             f"~{report['gb_per_day']} GB/dobę",
             "adres | etykieta | wł. | pozycji | mig./h | GB/d | % danych | duplikaty % | "
             "GB/d po dedupe | sygnały 24h | decyzje 24h | otwarte poz. papier"]
    for w in report["wallets"]:
        enabled = "-" if w["enabled"] is None else ("tak" if w["enabled"] else "nie")
        lines.append(" | ".join(str(x) for x in (
            w["address"], w["label"] or "-", enabled, w["holdings"], w["snapshots_per_hour"],
            w["gb_per_day"], w["share_of_bytes_pct"], w["duplicate_pct"],
            w["gb_per_day_after_dedupe"], w["signals_24h"] or "-", w["decisions_24h"] or "-",
            w["open_paper_positions"])))
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Raport przyrostu wallet_snapshots (read-only).")
    parser.add_argument("--db", required=True)
    parser.add_argument("--hours", type=float, default=1.0)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if not 0 < args.hours <= 48:
        parser.error("--hours musi być z zakresu (0, 48]")
    path = Path(args.db)
    if not path.is_file():
        parser.error(f"brak pliku: {path}")
    con = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=10)
    try:
        con.execute("PRAGMA query_only=ON")
        report = build_report(con, args.hours)
    finally:
        con.close()
    print(json.dumps(report, indent=2, ensure_ascii=False) if args.json else render(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
