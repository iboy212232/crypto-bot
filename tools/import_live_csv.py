#!/usr/bin/env python3
"""Import LIVE trades from dex_live_trades.csv into SqliteTradeRepository.

This is a one-time migration tool for Stage 1 (P0): eliminate dual persistence.
Run with a COPY of the CSV file, not the live file.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
import sqlite3
import sys
import time
import uuid
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ml.ml_base.trade_repository import (
    SqliteTradeRepository,
    PositionOpen,
    TradeClosed,
    ExecutionIntent,
    ExecutionResult,
    LedgerError,
    LedgerNotInitialized,
    default_ledger_path,
    initialize_ledger,
    new_position_id,
    SCHEMA_VERSION,
    Filters,
)
from ml.ml_base.ledger_schema import open_sqlite

LIVE_MODES = ("live", "quote")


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


def parse_live_csv(path):
    """Parse LIVE CSV into a list of trade dicts.
    
    Expected columns (from Engine._write_live):
    - ts, arm, name, mint, sol_in, sol_out, pnl_sol, reason, sig, router, slippage_bps
    """
    text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    rows = [row for row in reader if row]
    return rows


def import_live_csv(csv_path, ledger_path, dry_run=False):
    """Import LIVE CSV trades into the ledger.
    
    Each CSV row becomes:
    1. A position_journal entry (mode=LIVE, state=CLOSED)
    2. A trades entry (mode=LIVE, source='live_csv_import')
    3. Two trade_executions entries (BUY prepared->confirmed, SELL prepared->confirmed)
    
    Since we don't have the original execution details (blockhash, request_id, etc.),
    we synthesize minimal valid executions.
    """
    import io
    
    rows = parse_live_csv(csv_path)
    if not rows:
        return {"imported": 0, "skipped": 0, "errors": ["No rows in CSV"]}
    
    # Initialize ledger if needed
    if not Path(ledger_path).is_file():
        if dry_run:
            return {"imported": 0, "skipped": 0, "errors": ["Ledger does not exist (dry run)"]}
        initialize_ledger(ledger_path)
    
    repo = SqliteTradeRepository(ledger_path)
    imported = 0
    skipped = 0
    errors = []
    
    # Group by mint to handle buy/sell pairs
    # LIVE CSV only has sell rows (exits). We need to reconstruct the buy.
    # Strategy: create one position per row, with synthetic buy execution.
    
    for row in rows:
        try:
            ts = int(float(row.get("ts", 0)))
            arm = row.get("arm", "unknown")
            name = row.get("name", "")
            mint = row.get("mint", "")
            sol_in = float(row.get("sol_in", 0))
            sol_out = float(row.get("sol_out", 0))
            pnl_sol = float(row.get("pnl_sol", 0))
            reason = row.get("reason", "unknown")
            sig = row.get("sig", "")
            router = row.get("router", "")
            slippage_bps = row.get("slippage_bps", "")
            
            if not mint:
                errors.append(f"Row missing mint: {row}")
                skipped += 1
                continue
            
            position_id = new_position_id()
            trade_id = str(uuid.uuid4())
            exec_buy_id = str(uuid.uuid4())
            exec_sell_id = str(uuid.uuid4())
            now_ts = time.time()
            
            if dry_run:
                imported += 1
                continue
            
            # 1. Open position (LIVE, state=CLOSED since trade is done)
            pos = PositionOpen(
                position_id=position_id,
                mode="LIVE",
                arm=arm,
                mint=mint,
                entry_ts=ts,  # approximate entry time as exit time - hold
                trade_id=trade_id,
                pool=None,
                name=name,
                entry_price=None,
                qty=None,
                size_usd=None,
                size_sol=sol_in,
                params=None,
                strategy_version_id=None,
                decision_id=None,
                link_confidence="none",
                state=None,
            ).validated()
            
            repo.open_position(pos)
            
            # 2. Mark closing
            repo.mark_closing(position_id)
            
            # 3. Prepare BUY execution (synthetic)
            buy_intent = ExecutionIntent(
                exec_id=exec_buy_id,
                side="BUY",
                blockhash="migrated",
                request_id="migrated_buy",
                sig=sig if sig else None,
                last_valid_block_height=None,
                router=router,
                slippage_bps=None,
                planned_sol_lamports=int(sol_in * 1e9) if sol_in else None,
                planned_token_amount=None,
            ).validated()
            
            buy_prepare = repo.prepare_execution(position_id, buy_intent)
            if not buy_prepare.may_submit:
                errors.append(f"Buy prepare failed for {position_id}: {buy_prepare.status}")
            
            buy_result = ExecutionResult(
                status="confirmed",
                sig=sig if sig else "migrated_buy",
                router=router,
                sol_lamports=int(sol_in * 1e9) if sol_in else None,
                token_amount=None,
                evidence=None,
            ).validated()
            
            repo.update_execution(exec_buy_id, buy_result)
            
            # 4. Prepare SELL execution (from CSV data)
            sell_intent = ExecutionIntent(
                exec_id=exec_sell_id,
                side="SELL",
                blockhash="migrated",
                request_id="migrated_sell",
                sig=sig if sig else None,
                last_valid_block_height=None,
                router=router,
                slippage_bps=int(slippage_bps) if slippage_bps and slippage_bps.isdigit() else None,
                planned_sol_lamports=None,
                planned_token_amount=None,  # unknown
            ).validated()
            
            sell_prepare = repo.prepare_execution(position_id, sell_intent)
            if not sell_prepare.may_submit:
                errors.append(f"Sell prepare failed for {position_id}: {sell_prepare.status}")
            
            sell_result = ExecutionResult(
                status="confirmed",
                sig=sig if sig else "migrated_sell",
                router=router,
                sol_lamports=int(sol_out * 1e9) if sol_out else None,
                token_amount=None,
                evidence=None,
            ).validated()
            
            repo.update_execution(exec_sell_id, sell_result)
            
            # 5. Close position with trade data
            closed = TradeClosed(
                position_id=position_id,
                exit_ts=float(ts),
                reason=reason,
                exit_price=None,
                pnl_usd=None,
                pnl_pct=None,
                pnl_sol=pnl_sol,
                hold_min=None,
                exit_context={"migrated_from_csv": True, "original_sig": sig},
                writeoff_evidence=None,
            ).validated()
            
            result = repo.close_position(closed)
            if not result.created:
                errors.append(f"Close position conflict for {position_id}: {result.differences}")
            
            imported += 1
            
        except Exception as e:
            errors.append(f"Row {row}: {e}")
            skipped += 1
    
    repo.close()
    return {"imported": imported, "skipped": skipped, "errors": errors}


def main():
    parser = argparse.ArgumentParser(description="Import LIVE CSV trades into SqliteTradeRepository")
    parser.add_argument("--csv", required=True, help="Path to dex_live_trades.csv (use a COPY)")
    parser.add_argument("--ledger", default=None, help="Path to trades.sqlite3 (default: DEX_LEDGER_DB or auto)")
    parser.add_argument("--dry-run", action="store_true", help="Validate only, do not write")
    parser.add_argument("--verify", action="store_true", help="Verify ledger after import")
    args = parser.parse_args()
    
    csv_path = Path(args.csv)
    if not csv_path.is_file():
        print(f"CSV not found: {csv_path}", file=sys.stderr)
        return 1
    
    ledger_path = Path(args.ledger) if args.ledger else default_ledger_path()
    
    print(f"Importing LIVE trades from {csv_path}")
    print(f"Ledger: {ledger_path}")
    print(f"Dry run: {args.dry_run}")
    
    # Baseline report
    before = file_info(csv_path)
    print(f"CSV SHA256: {before.get('sha256', 'N/A')}")
    print(f"CSV size: {before.get('bytes', 0)} bytes")
    
    report = import_live_csv(csv_path, ledger_path, dry_run=args.dry_run)
    
    print(f"\nImported: {report['imported']}")
    print(f"Skipped: {report['skipped']}")
    if report['errors']:
        print(f"Errors: {len(report['errors'])}")
        for e in report['errors'][:10]:
            print(f"  - {e}")
    
    if args.verify and not args.dry_run:
        print("\nVerifying ledger...")
        repo = SqliteTradeRepository(ledger_path)
        live_trades = repo.page(Filters(mode="LIVE"), limit=None).items
        print(f"LIVE trades in ledger: {len(live_trades)}")
        total_pnl = sum(t.pnl_sol or 0 for t in live_trades)
        print(f"Total PnL SOL: {total_pnl:.6f}")
        repo.close()
    
    return 0 if report['imported'] > 0 or args.dry_run else 1


if __name__ == "__main__":
    sys.exit(main())