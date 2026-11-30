"""Etap 0: raport bazowy źródeł historii (tylko odczyt) do porównań po migracji.

    python tools/ledger_baseline.py --paper dex_trades.csv \\
        [--live dex_live_trades.csv] [--memory dex_memory.jsonl] \\
        [--state dex_state.json] [--ml-db ml/data/ml_events.sqlite3]

Wypisuje JSON na stdout. Plików źródłowych nie modyfikuje. Brakujący plik jest
raportowany jako ``exists: false``. Baza ML jest otwierana w trybie ``ro``.
Sumy SHA-256 i liczby odpowiadają chwili odczytu: przy działającym bocie pliki
mogą się zmieniać, więc do migracji używaj kopii.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import sqlite3
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paper_trades import load_paper_trades  # noqa: E402


def file_info(path):
    path = Path(path)
    if not path.is_file():
        return {"path": str(path), "exists": False}
    digest, size = hashlib.sha256(), 0
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
            size += len(chunk)
    return {"path": str(path), "exists": True, "bytes": size, "sha256": digest.hexdigest()}


def paper_report(path):
    info = file_info(path)
    if not info["exists"]:
        return info
    result = load_paper_trades(path)
    groups = Counter((r["arm"], r["mint"], r["ts"]) for r in result.rows)
    ids = Counter(r["trade_id"] for r in result.rows if r["trade_id"])
    info.update(
        rows_valid=len(result.rows),
        rows_legacy=result.legacy_count,
        rows_canonical=result.canonical_count,
        rows_rejected=len(result.errors),
        errors=result.errors,
        sum_pnl_usd=round(math.fsum(float(r["pnl_usd"]) for r in result.rows), 6),
        duplicate_arm_mint_ts=sum(1 for n in groups.values() if n > 1),
        duplicate_trade_ids=sum(1 for n in ids.values() if n > 1),
    )
    return info


def live_report(path):
    info = file_info(path)
    if not info["exists"]:
        return info
    text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    reader = csv.reader(io.StringIO(text))
    header = next(reader, [])
    rows = [row for row in reader if row]
    info.update(header=header, rows=len(rows),
                rows_wrong_width=sum(1 for row in rows if len(row) != len(header)))
    if "pnl_sol" in header:
        values, bad = [], 0
        for row in rows:
            try:
                values.append(float(row[header.index("pnl_sol")]))
            except (ValueError, IndexError):
                bad += 1
        info.update(sum_pnl_sol=round(math.fsum(values), 9), rows_bad_pnl_sol=bad)
    return info


def jsonl_report(path):
    info = file_info(path)
    if not info["exists"]:
        return info
    good = bad = 0
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if not line.strip():
                continue
            try:
                json.loads(line)
                good += 1
            except ValueError:
                bad += 1
    info.update(lines_valid=good, lines_invalid=bad)
    return info


def state_report(path):
    info = file_info(path)
    if not info["exists"]:
        return info
    try:
        state = json.loads(Path(path).read_text(encoding="utf-8"))
        positions = list(state.get("pos", {}).values())
        info.update(open_positions=len(positions),
                    open_live=sum(1 for p in positions if p.get("real")),
                    done=len(state.get("done", [])))
    except (ValueError, AttributeError, TypeError) as exc:
        info["error"] = f"nie można odczytać stanu: {exc}"
    return info


def ml_report(path):
    """Tylko liczby wierszy; bez sumy SHA-256, bo baza bywa bardzo duża."""
    path = Path(path)
    if not path.is_file():
        return {"path": str(path), "exists": False}
    info = {"path": str(path), "exists": True, "bytes": path.stat().st_size}
    try:
        con = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=10)
        try:
            for table, column in (("decisions", "ts"), ("decision_audits", "created_at")):
                count, newest = con.execute(
                    f"SELECT COUNT(*), MAX({column}) FROM {table}").fetchone()
                info[table] = {"rows": count, "newest_ts": newest}
        finally:
            con.close()
    except sqlite3.Error as exc:
        info["error"] = str(exc)
    return info


def main(argv=None):
    parser = argparse.ArgumentParser(description="Raport bazowy historii transakcji (read-only).")
    parser.add_argument("--paper", default="dex_trades.csv")
    parser.add_argument("--live", default="dex_live_trades.csv")
    parser.add_argument("--memory", default="dex_memory.jsonl")
    parser.add_argument("--state", default="dex_state.json")
    parser.add_argument("--ml-db", help="opcjonalnie: baza ML (otwierana tylko do odczytu)")
    args = parser.parse_args(argv)
    report = {
        "paper": paper_report(args.paper),
        "live": live_report(args.live),
        "memory": jsonl_report(args.memory),
        "state": state_report(args.state),
    }
    if args.ml_db:
        report["ml"] = ml_report(args.ml_db)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
