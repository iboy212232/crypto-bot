"""The trade history repository: the data contract and the SQLite implementation (v2).

Specyfikacja ``docs/architecture/TRADE_HISTORY_DB_SPEC.md``. The module is NOT
connected to the bot or the dashboard yet - the CSV remains their data source.

Guarantees:

* one writer at a time (a file lock and ``writer_epoch``);
* ``trade_id`` i ``mode`` are created when the position is opened and never change;
* ``close_position`` is one transaction: the transaction + journal + outbox + version;
* a repeated close does not create a second trade - the first write wins,
  a diverging variant goes to ``conflicts``, correction only through ``correct_trade``;
* LIVE: intent to send (``prepare_execution``) is durable before sending, and on
  at most one execution per position side exists that is not proven failed;
* a missing number is ``None``/NULL, never 0; raw on-chain amounts are TEXT;
* the training export covers only PAPER with a link ``exact``;
* times are UTC epoch seconds.

The repository does not create ledger files: see ``ledger_schema.initialize_ledger``.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Iterable, Optional, Protocol

from .ledger_lock import LedgerWriterLocked, WriterLock
from .ledger_schema import (
    SCHEMA_VERSION,
    UNRESOLVED_STATUSES,
    LedgerError,
    LedgerNotInitialized,
    LedgerSchemaError,
    default_ledger_path,
    initialize_ledger,
    open_sqlite,
    verify_schema,
)

__all__ = [
    "TradeRepository", "SqliteTradeRepository", "PositionOpen", "JournalEntry",
    "TradeClosed", "CloseResult", "TradeRecord", "Filters", "Cursor",
    "Page", "Stats", "RecoveryReport", "LedgerError", "LedgerNotInitialized",
    "LedgerSchemaError", "LedgerValidationError", "LedgerConflict", "UnknownPosition",
    "InvalidTransition", "LedgerUnavailable", "default_ledger_path", "initialize_ledger",
    "new_position_id", "ExecutionIntent", "ExecutionResult", "ExecutionRecord",
    "PrepareResult", "ExecutionBlocked", "LedgerWriterLocked", "UnknownEvent",
    "SORT_COLUMNS",
]

MODES = ("PAPER", "LIVE")
CONFIDENCE = ("exact", "none")   # presumptions: only trade_link_candidates
SIDES = ("BUY", "SELL")
# Allowed execution status changes; confirmed and failed are final.
_EXEC_TRANSITIONS = {
    "prepared": {"submitted", "unknown", "confirmed", "failed"},
    "submitted": {"unknown", "confirmed", "failed"},
    "unknown": {"confirmed", "failed"},
    "confirmed": set(),
    "failed": set(),
}
# The proof required before an execution may be considered failed (and sent again).
# Deliberately there is no proof "not sent": status 'prepared' after a crash does not say whether
# the send happened. An unsent transaction is settled by the blockhash expiring.
# The content of the proof (checking the signature on the chain) is verified by the caller (L1).
FAILURE_PROOFS = ("onchain_error", "blockhash_expired")
# Sort columns: the dashboard table keys -> SQL expressions (allowlist).
SORT_COLUMNS = {
    "exit_ts": "exit_ts",
    "arm": "arm COLLATE NOCASE",
    "name": "name COLLATE NOCASE",
    "pnl_pct": "pnl_pct",
    "pnl_usd": "pnl_usd",
    "reason": "reason COLLATE NOCASE",
    "hold_min": "hold_min",
    "size_sol": "size_sol",
    "sol_out": "(size_sol + pnl_sol)",
    "pnl_sol": "pnl_sol",
}
_MAX_EPOCH = 1e11  # above this it is almost certainly milliseconds


class LedgerValidationError(LedgerError, ValueError):
    """The data does not meet the contract; nothing was written."""


class LedgerConflict(LedgerError):
    """A write that contradicts already recorded data."""


class UnknownPosition(LedgerError):
    """No position in the journal."""


class InvalidTransition(LedgerError):
    """A disallowed position state change."""


class LedgerUnavailable(LedgerError):
    """The database is busy, full, corrupted or unavailable; nothing was committed
    or the result is unknown - every write operation can be safely repeated.
    """


class ExecutionBlocked(InvalidTransition):
    """Preparing a send is not allowed: the previous execution is unresolved."""


class UnknownEvent(LedgerError):
    """No outbox event with the given id."""


# --- data contract -------------------------------------------------------

def new_position_id() -> str:
    return str(uuid.uuid4())


def _text(name, value, required=False):
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise LedgerValidationError(f"pole {name!r} is required")
        return None
    if not isinstance(value, str):
        raise LedgerValidationError(f"pole {name!r} must be text, is {type(value).__name__}")
    return value


def _number(name, value, required=False, minimum=None):
    if value is None:
        if required:
            raise LedgerValidationError(f"pole {name!r} is required")
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LedgerValidationError(f"pole {name!r} must be a number, is {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise LedgerValidationError(f"pole {name!r} must be finite, is {value!r}")
    if minimum is not None and number < minimum:
        raise LedgerValidationError(f"pole {name!r} must not be less than {minimum}")
    return number


def _timestamp(name, value, required=False):
    number = _number(name, value, required)
    if number is not None and not 0 < number < _MAX_EPOCH:
        raise LedgerValidationError(f"pole {name!r} must be UTC epoch seconds, is {value!r}")
    return number


def _raw_amount(name, value, positive=False):
    """A raw integer amount (lamports, token units): ``int`` or a digit string.

    ``float`` is rejected, because it has already lost precision.
    """
    if value is None:
        if positive:
            raise LedgerValidationError(f"pole {name!r} is required")
        return None
    if isinstance(value, str) and value.isascii() and value.isdigit():
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise LedgerValidationError(f"pole {name!r} must be a non-negative integer, "
                                    f"jest {value!r}")
    if positive and value == 0:
        raise LedgerValidationError(f"pole {name!r} must be greater than zero")
    return value


def _integer(name, value):
    if value is not None and (isinstance(value, bool) or not isinstance(value, int)):
        raise LedgerValidationError(f"pole {name!r} must be an integer")
    return value


def _choice(name, value, allowed):
    if value not in allowed:
        raise LedgerValidationError(f"pole {name!r} must be one of {allowed}, is {value!r}")
    return value


def _json(name, value):
    if value is None:
        return None
    if not isinstance(value, dict):
        raise LedgerValidationError(f"pole {name!r} must be a dictionary")
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise LedgerValidationError(f"pole {name!r} cannot be saved as JSON: {exc}") from exc


def _plain(name, value):
    """An independent copy of the dictionary in the form it returns from the database (e.g. tuples -> lists)."""
    encoded = _json(name, value)
    return None if encoded is None else json.loads(encoded)


@dataclass(frozen=True)
class PositionOpen:
    """The position at the time of opening. ``state`` is engine data to restore after a restart."""

    position_id: str
    mode: str
    arm: str
    mint: str
    entry_ts: float
    trade_id: Optional[str] = None
    pool: Optional[str] = None
    name: Optional[str] = None
    entry_price: Optional[float] = None
    qty: Optional[float] = None
    size_usd: Optional[float] = None
    size_sol: Optional[float] = None
    params: Optional[dict] = None
    strategy_version_id: Optional[str] = None
    decision_id: Optional[str] = None
    link_confidence: str = "none"
    state: Optional[dict] = None

    def validated(self) -> "PositionOpen":
        confidence = _choice("link_confidence", self.link_confidence, CONFIDENCE)
        decision_id = _text("decision_id", self.decision_id)
        if (confidence == "none") != (decision_id is None):
            raise LedgerValidationError(
                "decision_id i link_confidence must be consistent: 'none' without decision_id, "
                "'exact' z decision_id")
        return replace(
            self,
            params=_plain("params", self.params),
            state=_plain("state", self.state),
            position_id=_text("position_id", self.position_id, required=True),
            mode=_choice("mode", self.mode, MODES),
            arm=_text("arm", self.arm, required=True),
            mint=_text("mint", self.mint, required=True),
            entry_ts=_timestamp("entry_ts", self.entry_ts, required=True),
            trade_id=_text("trade_id", self.trade_id),
            pool=_text("pool", self.pool),
            name=_text("name", self.name),
            entry_price=_number("entry_price", self.entry_price, minimum=0),
            qty=_number("qty", self.qty, minimum=0),
            size_usd=_number("size_usd", self.size_usd, minimum=0),
            size_sol=_number("size_sol", self.size_sol, minimum=0),
            strategy_version_id=_text("strategy_version_id", self.strategy_version_id),
            decision_id=decision_id,
        )


@dataclass(frozen=True)
class JournalEntry:
    position: PositionOpen
    status: str
    state_changed_at: float


@dataclass(frozen=True)
class TradeClosed:
    """Exit data. The identity and entry of the repository are taken from the journal.

    ``exit_context`` (e.g. liquidity at exit) goes only to the outbox event.
    ``writeoff_evidence`` applies only to LIVE without a confirmed sale
    (e.g. a manual sale outside the bot) and must describe how it was checked.

    Exit results have no thresholds: the slippage model can give a negative price, and
    clock set back ``exit_ts < entry_ts``. Such a transaction still existed, so
    rejecting it would mean losing history. Only non-numbers are rejected.
    """

    position_id: str
    exit_ts: float
    reason: str
    exit_price: Optional[float] = None
    pnl_usd: Optional[float] = None
    pnl_pct: Optional[float] = None
    pnl_sol: Optional[float] = None
    hold_min: Optional[float] = None
    exit_context: Optional[dict] = None
    writeoff_evidence: Optional[dict] = None

    def validated(self) -> "TradeClosed":
        if self.writeoff_evidence is not None and not self.writeoff_evidence:
            raise LedgerValidationError("writeoff_evidence must not be empty")
        return replace(
            self,
            exit_context=_plain("exit_context", self.exit_context),
            writeoff_evidence=_plain("writeoff_evidence", self.writeoff_evidence),
            position_id=_text("position_id", self.position_id, required=True),
            exit_ts=_timestamp("exit_ts", self.exit_ts, required=True),
            reason=_text("reason", self.reason, required=True),
            exit_price=_number("exit_price", self.exit_price),
            pnl_usd=_number("pnl_usd", self.pnl_usd),
            pnl_pct=_number("pnl_pct", self.pnl_pct),
            pnl_sol=_number("pnl_sol", self.pnl_sol),
            hold_min=_number("hold_min", self.hold_min),
        )


_EXIT_FIELDS = ("exit_ts", "reason", "exit_price", "pnl_usd", "pnl_pct", "pnl_sol", "hold_min")


@dataclass(frozen=True)
class CloseResult:
    trade_id: str
    created: bool
    # Fields by which the rejected variant differs from the recorded trade.
    differences: tuple = ()


@dataclass(frozen=True)
class ExecutionIntent:
    """The intent to send a transaction, recorded BEFORE sending.

    Fields needed for a later check on the chain: ``blockhash`` and
    ``request_id`` or ``sig``; the planned amount in raw units.
    """

    exec_id: str
    side: str
    blockhash: str
    request_id: Optional[str] = None
    sig: Optional[str] = None
    last_valid_block_height: Optional[int] = None
    router: Optional[str] = None
    slippage_bps: Optional[int] = None
    planned_sol_lamports: Optional[int] = None
    planned_token_amount: Optional[int] = None

    def validated(self) -> "ExecutionIntent":
        side = _choice("side", self.side, SIDES)
        request_id, sig = _text("request_id", self.request_id), _text("sig", self.sig)
        if request_id is None and sig is None:
            raise LedgerValidationError("request_id or sig required")
        return replace(
            self,
            exec_id=_text("exec_id", self.exec_id, required=True),
            blockhash=_text("blockhash", self.blockhash, required=True),
            request_id=request_id, sig=sig,
            last_valid_block_height=_integer("last_valid_block_height",
                                             self.last_valid_block_height),
            router=_text("router", self.router),
            slippage_bps=_integer("slippage_bps", self.slippage_bps),
            planned_sol_lamports=_raw_amount("planned_sol_lamports", self.planned_sol_lamports,
                                             positive=side == "BUY"),
            planned_token_amount=_raw_amount("planned_token_amount", self.planned_token_amount,
                                             positive=side == "SELL"),
        )


@dataclass(frozen=True)
class ExecutionResult:
    """Knowledge about the fate of the execution. ``failed`` requires ``evidence`` with the field ``type``."""

    status: str
    sig: Optional[str] = None
    router: Optional[str] = None
    sol_lamports: Optional[int] = None
    token_amount: Optional[int] = None
    evidence: Optional[dict] = None

    def validated(self) -> "ExecutionResult":
        status = _choice("status", self.status, tuple(_EXEC_TRANSITIONS))
        evidence = _plain("evidence", self.evidence)
        if status == "failed":
            _choice("evidence.type", (evidence or {}).get("type"), FAILURE_PROOFS)
        return replace(
            self, status=status, evidence=evidence,
            sig=_text("sig", self.sig), router=_text("router", self.router),
            sol_lamports=_raw_amount("sol_lamports", self.sol_lamports),
            token_amount=_raw_amount("token_amount", self.token_amount),
        )


@dataclass(frozen=True)
class ExecutionRecord:
    exec_id: str
    position_id: str
    trade_id: Optional[str]
    side: str
    status: str
    request_id: Optional[str]
    blockhash: str
    last_valid_block_height: Optional[int]
    sig: Optional[str]
    router: Optional[str]
    slippage_bps: Optional[int]
    planned_sol_lamports: Optional[int]
    planned_token_amount: Optional[int]
    sol_lamports: Optional[int]
    token_amount: Optional[int]
    evidence: Optional[dict]
    created_at: float
    updated_at: float


_AMOUNT_FIELDS = ("planned_sol_lamports", "planned_token_amount", "sol_lamports", "token_amount")
_INTENT_FIELDS = ("side", "blockhash", "request_id", "last_valid_block_height",
                  "slippage_bps", "planned_sol_lamports", "planned_token_amount")


@dataclass(frozen=True)
class PrepareResult:
    """``may_submit`` is True only on the FIRST write of the intent.

    A repeat (e.g. after a restart) returns False: the transaction must NOT be sent,
    its fate on the chain has to be checked.
    """

    may_submit: bool
    status: str


@dataclass(frozen=True)
class TradeRecord:
    trade_id: str
    position_id: str
    mode: str
    arm: str
    pool: Optional[str]
    mint: str
    name: Optional[str]
    decision_id: Optional[str]
    link_confidence: str
    strategy_version_id: Optional[str]
    params: Optional[dict]
    entry_ts: Optional[float]
    exit_ts: float
    entry_price: Optional[float]
    exit_price: Optional[float]
    qty: Optional[float]
    size_usd: Optional[float]
    size_sol: Optional[float]
    pnl_usd: Optional[float]
    pnl_pct: Optional[float]
    pnl_sol: Optional[float]
    reason: str
    hold_min: Optional[float]
    closure: Optional[dict]
    seq: int
    source: str
    source_ref: Optional[str]
    import_batch_id: Optional[str]
    legacy_ordinal: Optional[int]
    schema_version: int
    created_at: float


@dataclass(frozen=True)
class Filters:
    mode: Optional[str] = None
    arm: Optional[str] = None
    token: Optional[str] = None      # mint or name, as in the current /api/trades
    date_from: Optional[float] = None
    date_to: Optional[float] = None
    outcome: Optional[str] = None    # win: pnl_pct > 0, loss: pnl_pct <= 0


@dataclass(frozen=True)
class Cursor:
    """A position in a specific order (column and direction)."""

    sort: str
    descending: bool
    value: object
    seq: int


@dataclass(frozen=True)
class Page:
    items: tuple
    total: int
    next_cursor: Optional[Cursor]


@dataclass(frozen=True)
class Stats:
    count: int
    rated: int                        # trades with a known pnl_pct
    wins: int
    win_rate: Optional[float]         # percent of ``rated``
    avg_pnl_pct: Optional[float]
    pnl_usd: Optional[float]
    pnl_sol: Optional[float]


@dataclass
class RecoveryReport:
    reopened: list = field(default_factory=list)      # PAPER -> OPEN
    closed: list = field(default_factory=list)        # the trade already existed
    needs_close: list = field(default_factory=list)   # LIVE with a confirmed sale
    needs_review: list = field(default_factory=list)  # LIVE: check the chain


class TradeRepository(Protocol):
    """The only path for writing and reading trade history."""

    # positions
    def open_position(self, pos: PositionOpen) -> str: ...
    def update_open_position(self, pos: PositionOpen) -> None: ...
    def mark_closing(self, position_id: str) -> str: ...
    def close_position(self, closed: TradeClosed) -> CloseResult: ...
    def abandon_position(self, position_id: str, reason: str) -> None: ...
    def recover_closing(self) -> RecoveryReport: ...
    def reopen_live(self, position_id: str, evidence: dict) -> None: ...
    def load_open_positions(self) -> list: ...
    def position_status(self, position_id: str) -> str: ...
    # LIVE executions
    def prepare_execution(self, position_id: str, intent: ExecutionIntent) -> PrepareResult: ...
    def update_execution(self, exec_id: str, result: ExecutionResult) -> str: ...
    def executions(self, position_id: str) -> list: ...
    def unresolved_executions(self) -> list: ...
    def live_entry_blockers(self) -> list: ...
    # history
    def get(self, trade_id: str) -> Optional[TradeRecord]: ...
    def resolve_legacy(self, ordinal: int, mode: str = "PAPER") -> Optional[TradeRecord]: ...
    def page(self, filters: Filters = Filters(), sort: str = "exit_ts",
             descending: bool = True, limit: Optional[int] = 100,
             cursor: Optional[Cursor] = None, offset: int = 0) -> Page: ...
    def stats(self, filters: Filters = Filters()) -> Stats: ...
    def champion_window(self, arm: str, window: int, mode: str = "PAPER") -> list: ...
    def version(self) -> int: ...
    # corrections, conflicts, ML, outbox
    def correct_trade(self, correction_id: str, trade_id: str, changes: dict,
                      reason: str, conflict_id: Optional[str] = None) -> bool: ...
    def conflicts(self, unresolved_only: bool = True) -> list: ...
    def resolve_conflict(self, conflict_id: str, resolution: str) -> None: ...
    def add_link_candidate(self, trade_id: str, decision_id: str, method: str,
                           score: Optional[float] = None) -> bool: ...
    def link_candidates(self, trade_id: str) -> list: ...
    def export_training_rows(self, since: float = 0.0) -> list: ...
    def pending_events(self, limit: int = 100) -> list: ...
    def mark_event_delivered(self, event_id: str) -> bool: ...
    def mark_event_failed(self, event_id: str, error: str) -> None: ...


# --- SQLite implementation --------------------------------------------------

def _record(row) -> TradeRecord:
    data = dict(row)
    data.pop("_sort", None)
    for column, name in (("params_json", "params"), ("closure_json", "closure")):
        raw = data.pop(column)
        data[name] = None if raw is None else json.loads(raw)
    return TradeRecord(**data)


def _execution(row) -> ExecutionRecord:
    data = dict(row)
    for name in _AMOUNT_FIELDS:
        data[name] = None if data[name] is None else int(data[name])
    raw = data.pop("evidence_json")
    data["evidence"] = None if raw is None else json.loads(raw)
    return ExecutionRecord(**data)


def _legacy_number(value):
    """A number from a CSV field; empty or a non-number is ``None`` (never 0)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _write_archive(archive_dir, now, con, trade_ids, position_ids, events) -> str:
    """A copy of the related rows before deletion. The file is verified after writing."""
    import gzip
    directory = Path(archive_dir)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"paper_prune_{int(now)}_{uuid.uuid4().hex[:8]}.jsonl.gz"
    tmp = target.with_suffix(".tmp")

    def fetch(table, column, keys):
        out = []
        for start in range(0, len(keys), 500):
            part = keys[start:start + 500]
            cur = con.execute(f"SELECT * FROM {table} WHERE {column} IN "
                              f"({','.join('?' * len(part))})", part)
            names = [d[0] for d in cur.description]
            out.extend(dict(zip(names, row)) for row in cur.fetchall())
        return out

    sections = [
        ("position_journal", fetch("position_journal", "position_id", position_ids)),
        ("trades", fetch("trades", "trade_id", trade_ids)),
        ("trade_corrections", fetch("trade_corrections", "trade_id", trade_ids)),
        ("trade_link_candidates", fetch("trade_link_candidates", "trade_id", trade_ids)),
        ("trade_executions", fetch("trade_executions", "position_id", position_ids)),
        ("ledger_outbox", fetch("ledger_outbox", "event_id", events)),
    ]
    expected = 0
    with gzip.open(tmp, "wt", encoding="utf-8") as fh:
        for name, records in sections:
            for record in records:
                fh.write(json.dumps({"table": name, "row": record}, ensure_ascii=False,
                                    default=str) + "\n")
                expected += 1
        fh.flush()
    with open(tmp, "r+b") as raw:      # Windows: fsync requires a handle open for writing
        os.fsync(raw.fileno())
    os.replace(tmp, target)
    with gzip.open(target, "rt", encoding="utf-8") as fh:
        written = sum(1 for _ in fh)
    if written != expected:
        raise LedgerError(f"archive {target} inconsistent: {written} z {expected} rows")
    return str(target)


def _entry(row) -> JournalEntry:
    payload = json.loads(row["payload_json"])
    return JournalEntry(PositionOpen(**payload["position"]), row["state"], row["state_changed_at"])


def _where(filters: Filters):
    clauses, params = [], []
    if filters.mode is not None:
        clauses.append("mode = ?")
        params.append(_choice("mode", filters.mode, MODES))
    if filters.arm is not None:
        clauses.append("arm = ?")
        params.append(filters.arm)
    if filters.token is not None:
        clauses.append("(mint = ? OR name = ?)")
        params.extend([filters.token, filters.token])
    if filters.date_from is not None:
        clauses.append("exit_ts >= ?")
        params.append(_number("date_from", filters.date_from))
    if filters.date_to is not None:
        clauses.append("exit_ts <= ?")
        params.append(_number("date_to", filters.date_to))
    if filters.outcome is not None:
        _choice("outcome", filters.outcome, ("win", "loss"))
        clauses.append("pnl_pct > 0" if filters.outcome == "win" else "pnl_pct <= 0")
    return clauses, params


def _sql_where(clauses):
    return f" WHERE {' AND '.join(clauses)}" if clauses else ""


class SqliteTradeRepository:
    """A ledger in a single SQLite file. Every operation uses its own connection.

    A repository with write access holds the writer lock until ``close()`` (or
    process end). Threads of one process may share an instance.
    """

    def __init__(self, path, *, read_only: bool = False, now=time.time):
        self.path = Path(path)
        self.read_only = read_only
        self._now = now
        self._lock = None
        self._epoch = None
        self._pid = os.getpid()
        if not self.path.is_file():
            raise LedgerNotInitialized(
                f"no ledger file {self.path}; create it explicitly through initialize_ledger()")
        with self._read() as con:
            verify_schema(con)
        if not read_only:
            self._lock = WriterLock(self.path)
            try:
                with self._connection("rw") as con:
                    con.execute("BEGIN IMMEDIATE")
                    con.execute("UPDATE ledger_meta SET value = value + 1 "
                                "WHERE key = 'writer_epoch'")
                    self._epoch = self._read_epoch(con)
                    con.execute("COMMIT")
            except BaseException:
                self._lock.release()
                raise

    def close(self) -> None:
        """Releases the lock; the instance cannot write afterwards."""
        if self._lock is not None:
            self._lock.release()
            self._lock = None

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()
        return False

    @staticmethod
    def _read_epoch(con):
        return con.execute("SELECT value FROM ledger_meta WHERE key='writer_epoch'").fetchone()[0]

    # -- connections and transactions

    @contextmanager
    def _connection(self, mode):
        try:
            con = open_sqlite(self.path, mode)
            try:
                yield con
            finally:
                if con.in_transaction:
                    con.execute("ROLLBACK")
                con.close()
        except sqlite3.IntegrityError as exc:
            raise LedgerConflict(f"ledger constraint violation: {exc}") from exc
        except sqlite3.Error as exc:
            raise LedgerUnavailable(f"ledger unavailable ({self.path}): {exc}") from exc

    @contextmanager
    def _read(self):
        """A consistent snapshot for all queries in the block."""
        with self._connection("ro" if self.read_only else "rw") as con:
            con.execute("BEGIN")
            yield con

    @contextmanager
    def _write(self):
        """BEGIN IMMEDIATE ... COMMIT; every exception (also an interruption) rolls back the whole."""
        if self.read_only:
            raise LedgerError("repository opened read-only")
        if self._lock is None or self._pid != os.getpid():
            raise LedgerWriterLocked("this instance is no longer the writer (closed or forked)")
        with self._connection("rw") as con:
            con.execute("BEGIN IMMEDIATE")
            if self._read_epoch(con) != self._epoch:
                raise LedgerWriterLocked("the ledger was taken over by another writer; write rejected")
            yield con
            con.execute("COMMIT")

    def _fault(self, point: str) -> None:
        """Failure injection point in tests; does nothing in production."""

    @staticmethod
    def _bump(con):
        con.execute("UPDATE ledger_meta SET value = value + 1 WHERE key = 'version'")

    @staticmethod
    def _journal(con, position_id):
        row = con.execute("SELECT * FROM position_journal WHERE position_id = ?",
                          (position_id,)).fetchone()
        if row is None:
            raise UnknownPosition(f"no position {position_id!r} in the journal")
        return row

    def _set_state(self, con, position_id, state):
        con.execute("UPDATE position_journal SET state = ?, state_changed_at = ? "
                    "WHERE position_id = ?", (state, self._now(), position_id))

    def _set_audit(self, con, position_id, entry):
        """Appends an entry to the position decision log (payload.audit)."""
        payload = json.loads(self._journal(con, position_id)["payload_json"])
        payload.setdefault("audit", []).append(dict(entry, at=self._now()))
        con.execute("UPDATE position_journal SET payload_json = ? WHERE position_id = ?",
                    (_json("payload", payload), position_id))

    def _emit(self, con, event_id, kind, payload):
        con.execute("INSERT OR IGNORE INTO ledger_outbox(event_id,kind,payload_json,created_at) "
                    "VALUES (?,?,?,?)", (event_id, kind, _json("event", payload), self._now()))

    def _record_conflict(self, con, kind, position_id, trade_id, payload, differences):
        encoded = _json("conflict", payload)
        digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        conflict_id = f"{kind}:{position_id}:{digest}"
        cur = con.execute(
            "INSERT OR IGNORE INTO conflicts(conflict_id,kind,position_id,trade_id,"
            "payload_json,differences_json,created_at) VALUES (?,?,?,?,?,?,?)",
            (conflict_id, kind, position_id, trade_id, encoded,
             _json("differences", differences), self._now()))
        if cur.rowcount:
            self._emit(con, f"conflict_recorded:{conflict_id}", "conflict_recorded",
                       dict(conflict_id=conflict_id, kind=kind, position_id=position_id,
                            trade_id=trade_id))
            self._bump(con)

    @staticmethod
    def _executions_for(con, position_id):
        return [_execution(row) for row in con.execute(
            "SELECT * FROM trade_executions WHERE position_id = ? "
            "ORDER BY created_at, rowid", (position_id,))]

    # -- positions

    def open_position(self, pos: PositionOpen) -> str:
        """Records a position as OPEN and returns a stable ``trade_id``.

        A repeat with the same data changes nothing. A closed or
        an abandoned position cannot be reopened.
        """
        pos = pos.validated()
        with self._write() as con:
            row = con.execute("SELECT * FROM position_journal WHERE position_id = ?",
                              (pos.position_id,)).fetchone()
            if row is not None:
                if row["state"] in ("CLOSED", "ABANDONED"):
                    raise InvalidTransition(
                        f"position {pos.position_id!r} has state {row['state']}; "
                        "cannot be reopened")
                stored = _entry(row).position
                if replace(pos, trade_id=pos.trade_id or stored.trade_id) != stored:
                    raise LedgerConflict(
                        f"position {pos.position_id!r} already exists with different data")
                return stored.trade_id
            if con.execute("SELECT 1 FROM trades WHERE position_id = ?",
                           (pos.position_id,)).fetchone():
                raise InvalidTransition(f"position {pos.position_id!r} already has a trade")
            pos = replace(pos, trade_id=pos.trade_id or str(uuid.uuid4()))
            if con.execute("SELECT 1 FROM trades WHERE trade_id = ?", (pos.trade_id,)).fetchone():
                raise LedgerConflict(f"trade_id {pos.trade_id!r} is already used")
            now = self._now()
            con.execute(
                "INSERT INTO position_journal(position_id,mode,arm,mint,pool,decision_id,state,"
                "trade_id,opened_at,state_changed_at,payload_json) "
                "VALUES (?,?,?,?,?,?,'OPEN',?,?,?,?)",
                (pos.position_id, pos.mode, pos.arm, pos.mint, pos.pool, pos.decision_id,
                 pos.trade_id, pos.entry_ts, now, _json("position", {"position": asdict(pos)})))
            self._bump(con)
        return pos.trade_id

    def update_open_position(self, pos: PositionOpen) -> None:
        """Updates an open position (e.g. after a LIVE buy or after recording a decision).

        Identity, including ``mode``, is immutable, and an assigned decision cannot
        can be silently replaced.
        """
        pos = pos.validated()
        with self._write() as con:
            row = self._journal(con, pos.position_id)
            if row["state"] != "OPEN":
                raise InvalidTransition(f"an update is possible only for OPEN, it is {row['state']}")
            stored = _entry(row).position
            pos = replace(pos, trade_id=pos.trade_id or stored.trade_id)
            changed = [name for name in ("trade_id", "mode", "arm", "mint", "entry_ts")
                       if getattr(pos, name) != getattr(stored, name)]
            if changed:
                raise LedgerConflict(f"identity fields cannot be changed: {', '.join(changed)}")
            if stored.decision_id is not None and (
                    pos.decision_id, pos.link_confidence) != (stored.decision_id,
                                                              stored.link_confidence):
                raise LedgerConflict("an assigned link to a decision cannot be changed")
            if pos == stored:
                return
            payload = json.loads(row["payload_json"])
            payload["position"] = asdict(pos)
            con.execute(
                "UPDATE position_journal SET pool=?, decision_id=?, payload_json=? "
                "WHERE position_id=?",
                (pos.pool, pos.decision_id, _json("position", payload), pos.position_id))
            self._bump(con)

    def mark_closing(self, position_id: str) -> str:
        """OPEN -> CLOSING before side effects. Returns the state after the operation."""
        with self._write() as con:
            state = self._journal(con, position_id)["state"]
            if state == "ABANDONED":
                raise InvalidTransition(f"position {position_id!r} is abandoned")
            if state != "OPEN":
                return state
            self._set_state(con, position_id, "CLOSING")
            self._bump(con)
        return "CLOSING"

    def close_position(self, closed: TradeClosed) -> CloseResult:
        """Settles a position exactly once, in one transaction."""
        closed = closed.validated()
        with self._write() as con:
            row = self._journal(con, closed.position_id)
            existing = con.execute("SELECT * FROM trades WHERE position_id = ?",
                                   (closed.position_id,)).fetchone()
            if existing is not None:
                return self._repeat_close(con, closed, existing)
            if row["state"] not in ("OPEN", "CLOSING"):
                # CLOSED without a trade means corrupted data - we do not guess.
                raise InvalidTransition(
                    f"the position cannot be closed {closed.position_id!r} in state {row['state']}")
            pos = _entry(row).position
            closure = self._closure(con, row["state"], pos, closed)
            now = self._now()
            columns = dict(
                trade_id=pos.trade_id, position_id=pos.position_id, mode=pos.mode, arm=pos.arm,
                pool=pos.pool, mint=pos.mint, name=pos.name, decision_id=pos.decision_id,
                link_confidence=pos.link_confidence,
                strategy_version_id=pos.strategy_version_id,
                params_json=_json("params", pos.params), entry_ts=pos.entry_ts,
                entry_price=pos.entry_price, qty=pos.qty, size_usd=pos.size_usd,
                size_sol=pos.size_sol, source="bot", schema_version=SCHEMA_VERSION,
                seq=con.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM trades").fetchone()[0],
                closure_json=_json("closure", closure),
                created_at=now, **{name: getattr(closed, name) for name in _EXIT_FIELDS})
            con.execute(
                f"INSERT INTO trades({','.join(columns)}) "
                f"VALUES ({','.join('?' * len(columns))})", tuple(columns.values()))
            self._fault("after_trade_insert")
            self._set_state(con, pos.position_id, "CLOSED")
            con.execute("UPDATE trade_executions SET trade_id = ? WHERE position_id = ?",
                        (pos.trade_id, pos.position_id))
            self._fault("after_journal_update")
            self._emit(con, f"trade_closed:{pos.trade_id}", "trade_closed", dict(
                trade_id=pos.trade_id, position_id=pos.position_id, mode=pos.mode, arm=pos.arm,
                mint=pos.mint, decision_id=pos.decision_id,
                link_confidence=pos.link_confidence,
                training_eligible=pos.mode == "PAPER" and pos.link_confidence == "exact",
                schema_version=SCHEMA_VERSION, exit_context=closed.exit_context,
                **{name: getattr(closed, name) for name in _EXIT_FIELDS}))
            self._bump(con)
            self._fault("before_commit")
        self._fault("after_commit")
        return CloseResult(pos.trade_id, created=True)

    def _closure(self, con, state, pos, closed):
        """Closing rules; for LIVE returns the proof recorded with the trade."""
        if pos.mode == "PAPER":
            if closed.writeoff_evidence is not None:
                raise LedgerValidationError("writeoff_evidence applies to LIVE only")
            return None
        if state != "CLOSING":
            raise InvalidTransition("a LIVE position can be closed only from the CLOSING state")
        executions = self._executions_for(con, pos.position_id)
        pending = [e.exec_id for e in executions if e.status in UNRESOLVED_STATUSES]
        if pending:
            raise ExecutionBlocked(f"unresolved executions: {', '.join(pending)}")
        sale = next((e for e in executions
                     if e.side == "SELL" and e.status == "confirmed"), None)
        if sale is not None:
            if closed.writeoff_evidence is not None:
                raise LedgerConflict("the sale is confirmed - a write-off is not allowed")
            return {"type": "confirmed_sale", "exec_id": sale.exec_id, "sig": sale.sig}
        if closed.writeoff_evidence is None:
            raise InvalidTransition(
                "no confirmed sale; a LIVE close requires a writeoff_evidence")
        return {"type": "writeoff", "evidence": closed.writeoff_evidence}

    def _repeat_close(self, con, closed, existing) -> CloseResult:
        """The first write wins. A diverging variant is kept for review."""
        current = dict(existing)
        # After the correction we also compare with the original: a late repeat
        # of the original close is not a new conflict.
        first = dict(current)
        for row in con.execute("SELECT before_json FROM trade_corrections WHERE trade_id = ? "
                               "ORDER BY rowid DESC", (current["trade_id"],)):
            first.update(json.loads(row[0]))

        def differences_from(stored):
            found = {}
            for name in _EXIT_FIELDS:
                old, new = stored[name], getattr(closed, name)
                same = (math.isclose(old, new, rel_tol=1e-12, abs_tol=1e-12)
                        if isinstance(old, float) and isinstance(new, float) else old == new)
                if not same:
                    found[name] = {"stored": old, "rejected": new}
            return found

        differences = differences_from(current)
        if differences and differences_from(first):
            self._record_conflict(con, "close", closed.position_id, current["trade_id"],
                                  asdict(closed), differences)
        else:
            differences = {}
        return CloseResult(current["trade_id"], created=False,
                           differences=tuple(sorted(differences)))

    def abandon_position(self, position_id: str, reason: str) -> None:
        """Abandoning: PAPER freely; LIVE only when nothing could have been executed."""
        reason = _text("reason", reason, required=True)
        with self._write() as con:
            row = self._journal(con, position_id)
            if row["state"] == "ABANDONED":
                return
            if row["state"] == "CLOSED":
                raise InvalidTransition(f"position {position_id!r} is already settled")
            if row["mode"] == "LIVE":
                live = [e.exec_id for e in self._executions_for(con, position_id)
                        if e.status != "failed"]
                if live:
                    # The tokens may be in the wallet: the position must remain visible.
                    raise ExecutionBlocked(
                        "a LIVE position with an unproven execution cannot be abandoned "
                        f"as failed: {', '.join(live)}")
            self._set_audit(con, position_id, {"action": "abandon", "reason": reason})
            self._set_state(con, position_id, "ABANDONED")
            self._bump(con)

    def recover_closing(self) -> RecoveryReport:
        """Called explicitly after a restart for positions interrupted in CLOSING.

        PAPER without a trade returns to OPEN. LIVE never returns automatically:
        with a confirmed sale requires a close, in other cases
        checking on the chain (then possibly ``reopen_live``).
        """
        report = RecoveryReport()
        with self._write() as con:
            rows = con.execute("SELECT j.position_id, j.mode, t.trade_id AS done "
                               "FROM position_journal j LEFT JOIN trades t "
                               "ON t.position_id = j.position_id WHERE j.state = 'CLOSING' "
                               "ORDER BY j.opened_at, j.position_id").fetchall()
            for row in rows:
                pid = row["position_id"]
                if row["done"] is not None:
                    self._set_state(con, pid, "CLOSED")
                    report.closed.append(pid)
                elif row["mode"] == "PAPER":
                    self._set_state(con, pid, "OPEN")
                    report.reopened.append(pid)
                elif any(e.side == "SELL" and e.status == "confirmed"
                         for e in self._executions_for(con, pid)):
                    report.needs_close.append(pid)
                else:
                    report.needs_review.append(pid)
            if report.closed or report.reopened:
                self._bump(con)
        return report

    def reopen_live(self, position_id: str, evidence: dict) -> None:
        """LIVE CLOSING -> OPEN, when it is proven that no sale went through."""
        if not _plain("evidence", evidence):
            raise LedgerValidationError("a non-empty proof is required")
        with self._write() as con:
            row = self._journal(con, position_id)
            if row["mode"] != "LIVE" or row["state"] != "CLOSING":
                raise InvalidTransition("reopen_live applies only to LIVE positions in CLOSING")
            blocking = [e.exec_id for e in self._executions_for(con, position_id)
                        if e.side == "SELL" and e.status != "failed"]
            if blocking:
                raise ExecutionBlocked(f"sale unresolved or confirmed: "
                                       f"{', '.join(blocking)}")
            self._set_audit(con, position_id, {"action": "reopen_live", "evidence": evidence})
            self._set_state(con, position_id, "OPEN")
            self._bump(con)

    def load_open_positions(self) -> list:
        """OPEN and CLOSING positions (state in ``JournalEntry.status``)."""
        with self._read() as con:
            rows = con.execute("SELECT * FROM position_journal WHERE state IN ('OPEN','CLOSING') "
                               "ORDER BY opened_at, position_id").fetchall()
        return [_entry(row) for row in rows]

    def position_status(self, position_id: str) -> str:
        """Returns the state of a position or reports a missing identifier."""
        with self._read() as con:
            return self._journal(con, position_id)["state"]

    # -- LIVE executions

    def prepare_execution(self, position_id: str, intent: ExecutionIntent) -> PrepareResult:
        """Durably records the intent. It may be sent only when ``may_submit`` is True.

        Every exception (including ``LedgerUnavailable``) means: do NOT send.
        A buy requires an OPEN position, a sale a CLOSING position.
        """
        intent = intent.validated()
        with self._write() as con:
            journal = self._journal(con, position_id)
            if journal["mode"] != "LIVE":
                raise InvalidTransition("executions concern LIVE positions only")
            old = con.execute("SELECT * FROM trade_executions WHERE exec_id = ?",
                              (intent.exec_id,)).fetchone()
            if old is not None:
                stored = _execution(old)
                differs = [n for n in _INTENT_FIELDS
                           if getattr(stored, n) != getattr(intent, n)]
                if stored.position_id != position_id or differs:
                    raise LedgerConflict(
                        f"exec_id {intent.exec_id!r} exists with different data")
                return PrepareResult(False, stored.status)
            required = "OPEN" if intent.side == "BUY" else "CLOSING"
            if journal["state"] != required:
                raise InvalidTransition(
                    f"{intent.side} requires state {required}, is {journal['state']}")
            for other in self._executions_for(con, position_id):
                # Unresolved blocks everything; confirmed - a repeat of this page.
                if other.status in UNRESOLVED_STATUSES or (
                        other.side == intent.side and other.status == "confirmed"):
                    raise ExecutionBlocked(
                        f"execution {other.exec_id!r} ({other.side}, {other.status}) "
                        "blocks a new send; check them on the chain")
            now = self._now()
            data = asdict(intent)
            for name in ("planned_sol_lamports", "planned_token_amount"):
                data[name] = None if data[name] is None else str(data[name])
            columns = dict(data, position_id=position_id, status="prepared",
                           created_at=now, updated_at=now)
            con.execute(
                f"INSERT INTO trade_executions({','.join(columns)}) "
                f"VALUES ({','.join('?' * len(columns))})", tuple(columns.values()))
            self._bump(con)
            self._fault("before_intent_commit")
        self._fault("after_intent_commit")
        return PrepareResult(True, "prepared")

    def update_execution(self, exec_id: str, result: ExecutionResult) -> str:
        """Records knowledge about the execution and returns the effective status. Idempotent.

        A contradiction with the recorded data goes to ``conflicts`` (committed),
        after which it is reported ``LedgerConflict``.
        """
        result = result.validated()
        details = ("sig", "router", "sol_lamports", "token_amount")
        problem = None
        with self._write() as con:
            row = con.execute("SELECT * FROM trade_executions WHERE exec_id = ?",
                              (exec_id,)).fetchone()
            if row is None:
                raise UnknownPosition(f"no execution {exec_id!r}; prepare_execution first")
            old = _execution(row)
            differences, merged = {}, {}
            for name in details:
                stored, new = getattr(old, name), getattr(result, name)
                if stored is not None and new is not None and stored != new:
                    differences[name] = {"stored": stored, "rejected": new}
                merged[name] = stored if new is None else new
            status = old.status
            if result.status != status:
                if result.status in _EXEC_TRANSITIONS[status]:
                    status = result.status
                elif status not in _EXEC_TRANSITIONS[result.status]:
                    differences["status"] = {"stored": status, "rejected": result.status}
                # otherwise a late repeat of an earlier status
            if status == "confirmed" and merged["sig"] is None:
                raise LedgerValidationError("confirmation requires a signature")
            if merged["sig"] is not None and con.execute(
                    "SELECT 1 FROM trade_executions WHERE sig = ? AND exec_id <> ?",
                    (merged["sig"], exec_id)).fetchone():
                differences["sig"] = {"stored": "another execution", "rejected": merged["sig"]}
            if differences:
                self._record_conflict(con, "execution", old.position_id, old.trade_id,
                                      dict(asdict(result), exec_id=exec_id), differences)
                problem = f"conflicting execution data {exec_id!r}: {', '.join(sorted(differences))}"
            elif status != old.status or any(merged[n] != getattr(old, n) for n in details):
                evidence = result.evidence if status == result.status else old.evidence
                for name in ("sol_lamports", "token_amount"):
                    merged[name] = None if merged[name] is None else str(merged[name])
                con.execute(
                    "UPDATE trade_executions SET sig=?,router=?,sol_lamports=?,token_amount=?,"
                    "status=?,evidence_json=COALESCE(?, evidence_json),updated_at=? "
                    "WHERE exec_id=?",
                    (*(merged[n] for n in details), status, _json("evidence", evidence),
                     self._now(), exec_id))
                self._bump(con)
        if problem:
            raise LedgerConflict(problem)
        return status

    def executions(self, position_id: str) -> list:
        with self._read() as con:
            return self._executions_for(con, position_id)

    def unresolved_executions(self) -> list:
        with self._read() as con:
            rows = con.execute(
                "SELECT * FROM trade_executions WHERE status IN (?,?,?) "
                "ORDER BY created_at, rowid", UNRESOLVED_STATUSES).fetchall()
        return [_execution(row) for row in rows]

    def live_entry_blockers(self) -> list:
        """Ledger-side reasons why new LIVE positions must not be opened.

        An empty list is not enough to enter: wallet balances and risk limits
        is checked by the LIVE layer (stages L1-L2).
        """
        reasons = [f"unresolved execution {e.exec_id} ({e.side}, {e.status})"
                   for e in self.unresolved_executions()]
        reasons += [f"LIVE position {e.position.position_id} in state CLOSING"
                    for e in self.load_open_positions()
                    if e.position.mode == "LIVE" and e.status == "CLOSING"]
        reasons += [f"unresolved conflict {c['conflict_id']}" for c in self.conflicts()]
        reasons += [f"inconsistency: {p}" for p in self.check_consistency()]
        return reasons

    # -- read

    def get(self, trade_id: str) -> Optional[TradeRecord]:
        with self._read() as con:
            row = con.execute("SELECT * FROM trades WHERE trade_id = ?", (trade_id,)).fetchone()
        return None if row is None else _record(row)

    def resolve_legacy(self, ordinal: int, mode: str = "PAPER") -> Optional[TradeRecord]:
        _choice("mode", mode, MODES)
        with self._read() as con:
            row = con.execute("SELECT * FROM trades WHERE mode = ? AND legacy_ordinal = ?",
                              (mode, ordinal)).fetchone()
        return None if row is None else _record(row)

    def page(self, filters: Filters = Filters(), sort: str = "exit_ts",
             descending: bool = True, limit: Optional[int] = 100,
             cursor: Optional[Cursor] = None, offset: int = 0) -> Page:
        """Sorting and pagination in the database. ``limit=None`` returns everything.

        Missing values (NULL) are always last. For equal values the
        write order, like the row order in the existing CSV.
        """
        _choice("sort", sort, tuple(SORT_COLUMNS))
        if not isinstance(descending, bool):
            raise LedgerValidationError("descending must be True or False")
        if limit is not None and (not isinstance(limit, int) or limit < 1):
            raise LedgerValidationError("limit must be a positive integer or None")
        if not isinstance(offset, int) or offset < 0:
            raise LedgerValidationError("offset must not be negative")
        if cursor is not None:
            if offset:
                raise LedgerValidationError("give a cursor or an offset, not both")
            if (cursor.sort, cursor.descending) != (sort, descending):
                raise LedgerValidationError("the cursor comes from a different sort")
        key = SORT_COLUMNS[sort]
        clauses, params = _where(filters)
        count_sql, count_params = f"SELECT COUNT(*) FROM trades{_sql_where(clauses)}", list(params)
        if cursor is not None:
            if cursor.value is None:
                clauses.append(f"({key} IS NULL AND seq > ?)")
                params.append(cursor.seq)
            else:
                op = "<" if descending else ">"
                clauses.append(f"({key} {op} ? OR ({key} = ? AND seq > ?) OR {key} IS NULL)")
                params.extend([cursor.value, cursor.value, cursor.seq])
        sql = (f"SELECT *, {key} AS _sort FROM trades{_sql_where(clauses)} "
               f"ORDER BY ({key} IS NULL), {key} {'DESC' if descending else 'ASC'}, seq ASC "
               "LIMIT ? OFFSET ?")
        # One row above the limit tells whether a next page exists.
        params.extend([-1 if limit is None else limit + 1, offset])
        with self._read() as con:
            total = con.execute(count_sql, count_params).fetchone()[0]
            rows = con.execute(sql, params).fetchall()
        more = limit is not None and len(rows) > limit
        rows = rows[:limit] if more else rows
        next_cursor = (Cursor(sort, descending, rows[-1]["_sort"], rows[-1]["seq"])
                       if more else None)
        return Page(tuple(_record(row) for row in rows), total, next_cursor)

    def champion_window(self, arm: str, window: int, mode: str = "PAPER") -> list:
        """``pnl_pct`` of the last ``window`` trades of the arm, from the oldest."""
        _choice("mode", mode, MODES)
        if not isinstance(window, int) or window < 1:
            raise LedgerValidationError("window must be positive")
        with self._read() as con:
            rows = con.execute(
                "SELECT pnl_pct FROM trades WHERE mode = ? AND arm = ? AND pnl_pct IS NOT NULL "
                "ORDER BY exit_ts DESC, seq DESC LIMIT ?", (mode, arm, window)).fetchall()
        return [row[0] for row in reversed(rows)]

    def stats(self, filters: Filters = Filters()) -> Stats:
        """SQL aggregates. No data gives ``None``, not 0."""
        clauses, params = _where(filters)
        with self._read() as con:
            row = con.execute(
                "SELECT COUNT(*), COUNT(pnl_pct), "
                "COALESCE(SUM(CASE WHEN pnl_pct > 0 THEN 1 ELSE 0 END), 0), "
                "AVG(pnl_pct), SUM(pnl_usd), SUM(pnl_sol) "
                f"FROM trades{_sql_where(clauses)}", params).fetchone()
        count, rated, wins, average, usd, sol = row
        rate = 100.0 * wins / rated if rated else None
        return Stats(count, rated, wins, rate, average, usd, sol)

    # -- PAPER history: import from CSV, read in the CSV shape, retention

    def import_legacy_paper(self, rows, ordinals, source_path, source_sha256,
                            rows_rejected=0, source="import", *, before_commit=None) -> dict:
        """Imports validated historical PAPER rows as closed trades.

        ``rows``/``ordinals`` come from ``paper_trades.load_paper_trades``. Row
        with source number (``legacy_ordinal``), which is already in the ledger, is
        skipped: a repeated import does not duplicate history. The import emits no events
        outbox (this is not a new bot trade nor training data).

        ``source="transfer"`` this is an import of a file from another device: repeats after ``trade_id``,
        and the result does not change the balance.
        """
        if before_commit is not None and source != "transfer":
            raise ValueError("before_commit requires a transfer")
        batch_id = str(uuid.uuid4())
        now = self._now()
        imported = present = rejected = 0
        with self._write() as con:
            con.execute(
                "INSERT INTO import_batches(batch_id,source_kind,source_path,source_sha256,"
                "rows_in,rows_imported,rows_already_present,rows_rejected,status,started_at) "
                "VALUES (?,?,?,?,?,0,0,0,'running',?)",
                (batch_id, "paper_csv", source_path, source_sha256, len(rows) + rows_rejected, now))
            transfer = source == "transfer"
            for row, ordinal in zip(rows, ordinals or [None] * len(rows)):
                if transfer and not (row.get("trade_id") and row.get("arm") and row.get("mint")):
                    rejected += 1
                    continue
                if con.execute(
                        "SELECT 1 FROM trades WHERE trade_id=? UNION SELECT 1 FROM position_journal "
                        "WHERE trade_id=?" if transfer else
                        "SELECT 1 FROM trades WHERE mode='PAPER' AND legacy_ordinal=?",
                        (row["trade_id"],) * 2 if transfer else (ordinal,)).fetchone():
                    present += 1
                    continue
                exit_ts = _legacy_number(row.get("ts"))
                if exit_ts is None or exit_ts <= 0 or not row.get("reason"):
                    rejected += 1
                    continue
                entry_ts = _legacy_number(row.get("entry_ts"))
                hold = _legacy_number(row.get("hold_min"))
                opened = entry_ts if entry_ts and entry_ts > 0 else (
                    exit_ts - hold * 60 if hold and exit_ts - hold * 60 > 0 else exit_ts)
                position_id = str(uuid.uuid4())
                trade_id = row["trade_id"] if transfer else str(uuid.uuid4())
                pool = row.get("pool") or None
                name = row.get("name") or None
                entry_price = _legacy_number(row.get("entry_price"))
                exit_price = _legacy_number(row.get("exit_price"))
                qty = _legacy_number(row.get("qty"))
                usd = _legacy_number(row.get("usd"))
                pnl_usd = _legacy_number(row.get("pnl_usd"))
                pnl_pct = _legacy_number(row.get("pnl_pct"))
                position = PositionOpen(position_id=position_id, mode="PAPER", arm=row["arm"],
                                        mint=row["mint"], entry_ts=opened, trade_id=trade_id,
                                        pool=pool, name=name, entry_price=entry_price,
                                        qty=qty, size_usd=usd)
                con.execute(
                    "INSERT INTO position_journal(position_id,mode,arm,mint,pool,decision_id,state,"
                    "trade_id,opened_at,state_changed_at,payload_json) "
                    "VALUES (?,?,?,?,?,NULL,'CLOSED',?,?,?,?)",
                    (position_id, "PAPER", row["arm"], row["mint"], pool, trade_id, opened, now,
                     _json("position", {"position": asdict(position)})))
                seq = con.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM trades").fetchone()[0]
                con.execute(
                    "INSERT INTO trades(trade_id,seq,position_id,mode,arm,pool,mint,name,"
                    "decision_id,link_confidence,entry_ts,exit_ts,entry_price,exit_price,qty,"
                    "size_usd,pnl_usd,pnl_pct,reason,hold_min,source,import_batch_id,"
                    "legacy_ordinal,schema_version,created_at) "
                    "VALUES (?,?,?,?,?,?,?,?,NULL,'none',?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (trade_id, seq, position_id, "PAPER", row["arm"], pool, row["mint"], name,
                     entry_ts if entry_ts and entry_ts > 0 else None, exit_ts, entry_price,
                     exit_price, qty, usd, pnl_usd, pnl_pct, row["reason"], hold,
                     source, batch_id, ordinal, SCHEMA_VERSION, now))
                imported += 1
            con.execute(
                "UPDATE import_batches SET rows_imported=?, rows_already_present=?, "
                "rows_rejected=?, status='done', finished_at=? WHERE batch_id=?",
                (imported, present, rows_rejected + rejected, self._now(), batch_id))
            if transfer and rejected:
                raise ValueError("invalid trades in the file")
            if before_commit is not None:
                before_commit(con)
            self._bump(con)
        return dict(batch_id=batch_id, rows_in=len(rows) + rows_rejected, imported=imported,
                    already_present=present, rejected=rejected + rows_rejected)

    def history_rows(self, mode="PAPER") -> list:
        """Closed trades in the shape of an old CSV row, from the oldest.

        Used by the engine (history at startup) and the dashboard. Missing ones stay ``None``.
        """
        items = self.page(Filters(mode=mode), sort="exit_ts", descending=False, limit=None).items
        return [dict(trade_id=t.trade_id, position_id=t.position_id, ts=t.exit_ts,
                     arm=t.arm, name=t.name, mint=t.mint, pool=t.pool,
                     entry_ts=t.entry_ts, entry_price=t.entry_price, exit_price=t.exit_price,
                     qty=t.qty, usd=t.size_usd, pnl_usd=t.pnl_usd, pnl_pct=t.pnl_pct,
                     reason=t.reason, hold_min=t.hold_min, source=t.source, params=t.params)
                for t in items]

    def known_trade_ids(self) -> set:
        with self._read() as con:
            return {r[0] for r in con.execute("SELECT trade_id FROM trades")}

    def paper_realized_pnl(self) -> float:
        """PAPER buying power includes trades moved to the retention archive."""
        with self._read() as con:
            row = con.execute(
                "SELECT COALESCE(SUM(pnl_usd), 0) + COALESCE(("
                "SELECT value FROM ledger_meta WHERE key='archived_paper_pnl_usd'), 0) "
                "FROM trades WHERE mode='PAPER' AND pnl_pct IS NOT NULL AND source != 'transfer'"
            ).fetchone()
        return float(row[0])

    def prune_paper(self, cutoff_ts, archive_dir, apply=False, *, reset_pnl=False) -> dict:
        """Removes closed PAPER trades from ``exit_ts`` before ``cutoff_ts``.

        First it writes a copy (JSONL.gz in ``archive_dir``) of all related
        rows, then deletes them in one transaction. Without ``apply`` it only counts.
        Conflicts and LIVE trades stay.
        """
        report = dict(cutoff_ts=cutoff_ts, selected=0, applied=False, archive=None, deleted=0)
        with self._write() as con:
            found = con.execute("SELECT trade_id, position_id, pnl_usd, pnl_pct, source FROM trades "
                                "WHERE mode='PAPER' AND exit_ts < ? ORDER BY seq",
                                (cutoff_ts,)).fetchall()
            # Outbox events go to the archive together with the trade. Undelivered
            # do not block retention: the stage 7 consumer does not exist yet, and the copy
            # keeps the event.
            report["selected"] = len(found)
            if not apply:
                return report
            if reset_pnl:
                cleared = con.execute("DELETE FROM ledger_meta WHERE key='archived_paper_pnl_usd'")
                if cleared.rowcount:
                    self._bump(con)
            if not found:
                return report
            trade_ids = [row[0] for row in found]
            position_ids = [row[1] for row in found]
            events = [f"trade_closed:{t}" for t in trade_ids]
            archive = _write_archive(archive_dir, self._now(), con, trade_ids, position_ids,
                                     events)
            report["archive"] = archive
            if not reset_pnl:
                archived_pnl = sum(pnl for _, _, pnl, pct, source in found
                                   if pnl is not None and pct is not None and source != "transfer")
                con.execute(
                    "INSERT INTO ledger_meta(key,value) VALUES ('archived_paper_pnl_usd',?) "
                    "ON CONFLICT(key) DO UPDATE SET value = value + excluded.value",
                    (archived_pnl,))
            for table, column, keys in (
                    ("trade_corrections", "trade_id", trade_ids),
                    ("trade_link_candidates", "trade_id", trade_ids),
                    ("trade_executions", "position_id", position_ids),
                    ("ledger_outbox", "event_id", events),
                    ("trades", "trade_id", trade_ids),
                    ("position_journal", "position_id", position_ids)):
                for start in range(0, len(keys), 500):
                    part = keys[start:start + 500]
                    cur = con.execute(
                        f"DELETE FROM {table} WHERE {column} IN ({','.join('?' * len(part))})",
                        part)
                    if table == "trades":
                        report["deleted"] += cur.rowcount
            report["applied"] = True
            self._bump(con)
        return report

    def version(self) -> int:
        with self._read() as con:
            return con.execute("SELECT value FROM ledger_meta WHERE key='version'").fetchone()[0]

    # -- corrections and conflicts

    def correct_trade(self, correction_id: str, trade_id: str, changes: dict,
                      reason: str, conflict_id: Optional[str] = None) -> bool:
        """An auditable correction of the exit fields. False when this correction already exists."""
        correction_id = _text("correction_id", correction_id, required=True)
        reason = _text("reason", reason, required=True)
        unknown = sorted(set(changes or {}) - set(_EXIT_FIELDS))
        if not changes or unknown:
            raise LedgerValidationError(f"only the exit fields can be corrected; wrong: {unknown}")
        with self._write() as con:
            row = con.execute("SELECT * FROM trades WHERE trade_id = ?", (trade_id,)).fetchone()
            if row is None:
                raise UnknownPosition(f"no trades {trade_id!r}")
            merged = {name: row[name] for name in _EXIT_FIELDS}
            merged.update(changes)
            checked = TradeClosed(position_id=row["position_id"], **merged).validated()
            clean = {name: getattr(checked, name) for name in changes}
            encoded = _json("changes", clean)
            old = con.execute("SELECT * FROM trade_corrections WHERE correction_id = ?",
                              (correction_id,)).fetchone()
            if old is not None:
                if (old["trade_id"], old["changes_json"], old["reason"]) != (
                        trade_id, encoded, reason):
                    raise LedgerConflict(f"correction_id {correction_id!r} has different data")
                return False
            if conflict_id is not None:
                self._resolve(con, conflict_id, f"correction:{correction_id}", trade_id)
            before = {name: row[name] for name in clean}
            con.execute(
                "INSERT INTO trade_corrections(correction_id,trade_id,reason,changes_json,"
                "before_json,created_at) VALUES (?,?,?,?,?,?)",
                (correction_id, trade_id, reason, encoded, _json("before", before), self._now()))
            con.execute(
                f"UPDATE trades SET {','.join(f'{n} = ?' for n in clean)} WHERE trade_id = ?",
                (*clean.values(), trade_id))
            self._emit(con, f"trade_corrected:{correction_id}", "trade_corrected", dict(
                trade_id=trade_id, correction_id=correction_id, mode=row["mode"],
                decision_id=row["decision_id"], link_confidence=row["link_confidence"],
                training_eligible=(row["mode"] == "PAPER"
                                   and row["link_confidence"] == "exact"),
                changes=clean, before=before, reason=reason, schema_version=SCHEMA_VERSION))
            self._bump(con)
        return True

    def conflicts(self, unresolved_only: bool = True) -> list:
        where = " WHERE resolved_at IS NULL" if unresolved_only else ""
        with self._read() as con:
            rows = con.execute(f"SELECT * FROM conflicts{where} ORDER BY created_at, rowid")
            result = []
            for row in rows:
                data = dict(row)
                data["payload"] = json.loads(data.pop("payload_json"))
                data["differences"] = json.loads(data.pop("differences_json"))
                result.append(data)
        return result

    def _resolve(self, con, conflict_id, resolution, trade_id=None):
        row = con.execute("SELECT * FROM conflicts WHERE conflict_id = ?",
                          (conflict_id,)).fetchone()
        if row is None:
            raise UnknownEvent(f"no conflict {conflict_id!r}")
        if trade_id is not None and row["trade_id"] != trade_id:
            raise LedgerConflict("the conflict concerns a different trade")
        if row["resolved_at"] is not None:
            if row["resolution"] != resolution:
                raise LedgerConflict(f"conflict {conflict_id!r} is already resolved differently")
            return False
        con.execute("UPDATE conflicts SET resolved_at = ?, resolution = ? WHERE conflict_id = ?",
                    (self._now(), resolution, conflict_id))
        return True

    def resolve_conflict(self, conflict_id: str, resolution: str) -> None:
        resolution = _text("resolution", resolution, required=True)
        with self._write() as con:
            if self._resolve(con, conflict_id, resolution):
                self._bump(con)

    # -- ML

    def add_link_candidate(self, trade_id: str, decision_id: str, method: str,
                           score: Optional[float] = None) -> bool:
        """A presumed historical link; does not change the trade."""
        decision_id = _text("decision_id", decision_id, required=True)
        method = _text("method", method, required=True)
        score = _number("score", score)
        with self._write() as con:
            row = con.execute("SELECT link_confidence FROM trades WHERE trade_id = ?",
                              (trade_id,)).fetchone()
            if row is None:
                raise UnknownPosition(f"no trades {trade_id!r}")
            if row["link_confidence"] == "exact":
                raise InvalidTransition("the trade already has a firm link")
            cur = con.execute(
                "INSERT OR IGNORE INTO trade_link_candidates(trade_id,decision_id,method,score,"
                "created_at) VALUES (?,?,?,?,?)",
                (trade_id, decision_id, method, score, self._now()))
            if cur.rowcount:
                self._bump(con)
        return bool(cur.rowcount)

    def link_candidates(self, trade_id: str) -> list:
        with self._read() as con:
            return [dict(row) for row in con.execute(
                "SELECT * FROM trade_link_candidates WHERE trade_id = ? "
                "ORDER BY created_at, rowid", (trade_id,))]

    def export_training_rows(self, since: float = 0.0) -> list:
        """PAPER only with a link ``exact``. There is no parameter that extends it.

        The existence ``decision_id`` in the ML database is checked by the consumer (a separate file).
        """
        with self._read() as con:
            rows = con.execute(
                "SELECT trade_id, decision_id, link_confidence, mode, arm, mint, params_json, "
                "entry_ts, exit_ts, pnl_pct, reason, hold_min FROM trades "
                "WHERE mode = 'PAPER' AND link_confidence = 'exact' AND pnl_pct IS NOT NULL "
                "AND exit_ts >= ? ORDER BY exit_ts, seq",
                (_number("since", since, required=True),)).fetchall()
        result = []
        for row in rows:
            data = dict(row)
            raw = data.pop("params_json")
            data["params"] = None if raw is None else json.loads(raw)
            result.append(data)
        return result

    # -- outbox (the consumer will appear in stage 7; runs in the writer process)

    def pending_events(self, limit: int = 100) -> list:
        """Undelivered events in write order. Delivery: at least once."""
        with self._read() as con:
            rows = con.execute(
                "SELECT * FROM ledger_outbox WHERE delivered_at IS NULL ORDER BY rowid LIMIT ?",
                (limit,)).fetchall()
        return [dict(event_id=r["event_id"], kind=r["kind"], created_at=r["created_at"],
                     attempts=r["attempts"], last_error=r["last_error"],
                     payload=json.loads(r["payload_json"])) for r in rows]

    def _event(self, con, event_id):
        row = con.execute("SELECT delivered_at FROM ledger_outbox WHERE event_id = ?",
                          (event_id,)).fetchone()
        if row is None:
            raise UnknownEvent(f"no event {event_id!r}")
        return row

    def mark_event_delivered(self, event_id: str) -> bool:
        """True on the first acknowledgement, False when it was already delivered."""
        with self._write() as con:
            if self._event(con, event_id)["delivered_at"] is not None:
                return False
            con.execute("UPDATE ledger_outbox SET delivered_at = ?, last_error = NULL "
                        "WHERE event_id = ?", (self._now(), event_id))
        return True

    def mark_event_failed(self, event_id: str, error: str) -> None:
        error = _text("error", error, required=True)
        with self._write() as con:
            if self._event(con, event_id)["delivered_at"] is None:
                con.execute("UPDATE ledger_outbox SET attempts = attempts + 1, last_error = ? "
                            "WHERE event_id = ?", (error[:500], event_id))

    # -- check and copy

    def check_consistency(self) -> list:
        """Returns a list of problems (empty = a consistent ledger). Read-only."""
        problems = []
        with self._read() as con:
            result = [r[0] for r in con.execute("PRAGMA integrity_check")]
            if result != ["ok"]:
                problems.extend(f"integrity_check: {line}" for line in result)
            for row in con.execute("PRAGMA foreign_key_check"):
                problems.append(f"foreign key violated in {row[0]} (rowid {row[1]})")
            checks = {
                "CLOSED position without a trade":
                    "SELECT j.position_id FROM position_journal j LEFT JOIN trades t "
                    "ON t.position_id=j.position_id AND t.trade_id=j.trade_id "
                    "WHERE j.state='CLOSED' AND t.trade_id IS NULL",
                "bot trade without a CLOSED position":
                    "SELECT t.position_id FROM trades t LEFT JOIN position_journal j "
                    "ON j.position_id=t.position_id AND j.state='CLOSED' "
                    "WHERE t.source='bot' AND j.position_id IS NULL",
                "a closed LIVE trade without a confirmed sale and without a write-off":
                    "SELECT t.position_id FROM trades t WHERE t.mode='LIVE' AND t.source='bot' "
                    "AND t.closure_json NOT LIKE '%\"type\": \"writeoff\"%' "
                    "AND NOT EXISTS (SELECT 1 FROM trade_executions e "
                    "WHERE e.position_id=t.position_id AND e.side='SELL' "
                    "AND e.status='confirmed')",
                "unresolved execution on a closed or abandoned position":
                    "SELECT e.exec_id FROM trade_executions e JOIN position_journal j "
                    "ON j.position_id=e.position_id WHERE j.state IN ('CLOSED','ABANDONED') "
                    "AND e.status IN ('prepared','submitted','unknown')",
                "the trade count of the import batch differs from rows_imported":
                    "SELECT b.batch_id FROM import_batches b WHERE b.status='done' "
                    "AND b.rows_imported <> (SELECT COUNT(*) FROM trades t "
                    "WHERE t.import_batch_id=b.batch_id)",
            }
            for label, sql in checks.items():
                problems.extend(f"{label}: {row[0]}" for row in con.execute(sql))
        return problems

    def backup(self, destination) -> Path:
        """An online copy (the SQLite backup API). It does not overwrite an existing file."""
        destination = Path(destination)
        try:
            with open(destination, "xb"):
                pass
        except FileExistsError as exc:
            raise LedgerError(f"the copy file already exists: {destination}") from exc
        try:
            with self._connection("ro" if self.read_only else "rw") as con:
                target = sqlite3.connect(str(destination))
                try:
                    con.backup(target)
                finally:
                    target.close()
        except BaseException:
            destination.unlink(missing_ok=True)  # only a file created by us
            raise
        return destination
