"""Shared data and database of the ledger tests. Every test has its own temporary file."""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from ml.ml_base.trade_repository import (
    ExecutionIntent,
    ExecutionResult,
    PositionOpen,
    SqliteTradeRepository,
    TradeClosed,
    initialize_ledger,
)

ROOT = Path(__file__).resolve().parents[1]


def position(pid="p1", **changes):
    data = dict(position_id=pid, mode="PAPER", arm="momentum_fast", mint="mint-1",
                entry_ts=1000.0, pool="pool-1", name="TOK", entry_price=1.0, qty=10.0,
                size_usd=10.0, params={"tp": 0.1, "sl": 0.1, "max_min": 15},
                state={"ref": 1.0, "mem": {"liq": 5000}})
    data.update(changes)
    return PositionOpen(**data)


def live(pid="L1", **changes):
    return position(pid, mode="LIVE", size_usd=None, size_sol=0.05, **changes)


def closed(pid="p1", **changes):
    data = dict(position_id=pid, exit_ts=1100.0, reason="target", exit_price=1.1,
                pnl_usd=1.0, pnl_pct=10.0, hold_min=1.7)
    data.update(changes)
    return TradeClosed(**data)


def intent(exec_id="e1", side="BUY", **changes):
    data = dict(exec_id=exec_id, side=side, blockhash=f"bh-{exec_id}",
                request_id=f"req-{exec_id}", last_valid_block_height=500)
    data["planned_sol_lamports" if side == "BUY" else "planned_token_amount"] = 50_000_000
    data.update(changes)
    return ExecutionIntent(**data)


def confirmed(exec_id, **changes):
    return ExecutionResult("confirmed", sig=f"sig-{exec_id}", **changes)


def failed(kind="blockhash_expired"):
    return ExecutionResult("failed", evidence={"type": kind, "checked": "test"})


class LedgerTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.path = self.dir / "trades.sqlite3"
        initialize_ledger(self.path)
        self.repo = self.writer()

    def writer(self, path=None):
        repo = SqliteTradeRepository(path or self.path)
        self.addCleanup(repo.close)
        return repo

    def restart(self):
        """Simulates a new process: the previous writer disappears, a new one appears."""
        self.repo.close()
        self.repo = self.writer()
        return self.repo

    def reader(self):
        return SqliteTradeRepository(self.path, read_only=True)

    def sql(self, query, params=()):
        con = sqlite3.connect(self.path)
        try:
            rows = con.execute(query, params).fetchall()
            con.commit()
            return rows
        finally:
            con.close()

    def count(self, table):
        return self.sql(f"SELECT COUNT(*) FROM {table}")[0][0]

    def trade(self, pid, opening=None, **exit_changes):
        self.repo.open_position(position(pid, **(opening or {})))
        return self.repo.close_position(closed(pid, **exit_changes)).trade_id

    def live_with_buy(self, pid="L1"):
        self.repo.open_position(live(pid))
        self.repo.prepare_execution(pid, intent(f"{pid}-buy"))
        self.repo.update_execution(f"{pid}-buy", confirmed(f"{pid}-buy", token_amount=1000))

    def prepare_sell(self, pid="L1", exec_id=None):
        exec_id = exec_id or f"{pid}-sell"
        self.repo.mark_closing(pid)
        return self.repo.prepare_execution(pid, intent(exec_id, "SELL"))


def use_temp_ledger(testcase):
    """Sets ``DEX_LEDGER_DB`` to an empty temporary file for the whole test.

    The engine with ``persist=True`` opens the ledger from this path, so the test never
    touches the real history.
    """
    import os
    from unittest.mock import patch

    tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    testcase.addCleanup(tmp.cleanup)
    path = Path(tmp.name) / "trades.sqlite3"
    initialize_ledger(path)
    patcher = patch.dict(os.environ, {"DEX_LEDGER_DB": str(path)})
    patcher.start()
    testcase.addCleanup(patcher.stop)
    return path
